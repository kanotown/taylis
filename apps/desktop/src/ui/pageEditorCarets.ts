/**
 * M228 (WIKI.md §34.3-9, §34.19): the other editors' carets in the 見たまま editor — a thin caret in their colour with
 * their name above it, drawn as ProseMirror widget decorations (never part of the document, so never in the body), from
 * the `caret` of their `wiki_presence` frames (volatile, never stored). Informational only: there is no live co-editing
 * (§22.10, §30); each person's text still arrives through the save loop and the server's merge.
 *
 * The caret travels in the stored body's terms, as a canvas's (CANVAS.md §25): a line of the body as saved (0-based) and
 * a UTF-16 column. Here a top-level block's stored lines are its textblocks' lines (a list's items, a code block's lines
 * after its fence, a callout's lines after its `:::` line), and a column is the line's leading marks (`- `, `1. `,
 * `- [ ] `, `# `, `> `) plus the offset in the words as shown. Approximate on purpose: marks inside a line (`**`, links,
 * mentions) are not counted, and the other person's unsaved typing is not here yet; the column is clamped to the line.
 */
import type { Node as PMNode } from "@tiptap/pm/model";
import { type EditorState, Plugin, PluginKey } from "@tiptap/pm/state";
import { Decoration, DecorationSet } from "@tiptap/pm/view";

import type { CanvasCaret } from "../sync/types";
import { blockStart } from "./pageEditorDoc";
import { editorMarkdown, type SourceMap } from "./pageEditorSchema";

export const caretsKey = new PluginKey<DecorationSet>("pageCarets");

/** Someone else's caret to draw. */
export interface PageCaretMark {
  userId: string;
  name: string;
  color: string;
  caret: CanvasCaret;
}

/** A line's leading marks: list bullets and numbers, a task box, heading hashes, quote arrows. */
const LEADING_MARKS = /^[ \t]*(?:(?:[-*+]|\d{1,9}[.)])[ \t]+(?:\[[ xX]\][ \t]+)?|#{1,6}[ \t]+|>[ \t]?)*/;
/** A container's or a code block's opening line (no words of its own). */
const OPENING_LINE = /^[ \t]*(?:`{3,}|~{3,}|:::)/;

export function leadingMarks(line: string): number {
  return LEADING_MARKS.exec(line)?.[0].length ?? 0;
}

interface Shape {
  starts: number[];
  lines: string[];
}

const shapes = new WeakMap<PMNode, Shape>();

/** The stored body's lines and where each top-level block starts (written once per document). */
function shapeOf(doc: PMNode, sources: SourceMap): Shape {
  let shape = shapes.get(doc);
  if (!shape) {
    const { text, starts } = editorMarkdown(doc, sources);
    shape = { starts, lines: text.split(/\r\n|\r|\n/) };
    shapes.set(doc, shape);
  }
  return shape;
}

/** A line of words as shown: its first character's document position and its text (an inline atom is one character). */
interface ShownLine {
  from: number;
  text: string;
}

/** The lines of words of the top-level node at `nodePos`: its textblocks, each split at its own line breaks. */
function shownLines(node: PMNode, nodePos: number): ShownLine[] {
  const out: ShownLine[] = [];
  node.descendants((child, pos) => {
    if (!child.isTextblock) return true;
    const start = nodePos + 1 + pos + 1;
    let text = "";
    child.forEach((inline) => {
      text += inline.isText ? (inline.text ?? "") : "￼";
    });
    let offset = 0;
    for (const part of text.split("\n")) {
      out.push({ from: start + offset, text: part });
      offset += part.length + 1;
    }
    return false;
  });
  if (node.isTextblock) {
    let text = "";
    node.forEach((inline) => {
      text += inline.isText ? (inline.text ?? "") : "￼";
    });
    let offset = 0;
    for (const part of text.split("\n")) {
      out.push({ from: nodePos + 1 + offset, text: part });
      offset += part.length + 1;
    }
  }
  if (out.length === 0) out.push({ from: nodePos + node.nodeSize, text: "" }); // an image, a rule: after it
  return out;
}

/** The top-level node that holds stored line `line` (by the lines the nodes start on). */
function nodeAtLine(starts: readonly number[], line: number): number {
  let found = 0;
  for (let k = 0; k < starts.length; k++) {
    if (starts[k]! <= line) found = k;
    else break;
  }
  return found;
}

/** The node's stored lines before its words (a fence, a `:::` line). */
function headLines(shape: Shape, index: number): number {
  const first = shape.starts[index] ?? 0;
  return OPENING_LINE.test(shape.lines[first] ?? "") ? 1 : 0;
}

/** My caret (document position `pos`) in the stored body's terms; null in an empty document. */
export function storedCaretAt(doc: PMNode, sources: SourceMap, pos: number): CanvasCaret | null {
  if (doc.childCount === 0) return null;
  const shape = shapeOf(doc, sources);
  const at = Math.max(0, Math.min(pos, doc.content.size));
  const index = Math.min(doc.resolve(at).index(0), doc.childCount - 1);
  const nodePos = blockStart(doc, index);
  const lines = shownLines(doc.child(index), nodePos);
  let k = 0;
  for (let j = 0; j < lines.length; j++) if (lines[j]!.from <= at) k = j;
  const offset = Math.max(0, Math.min(at - lines[k]!.from, lines[k]!.text.length));
  const first = shape.starts[index] ?? 0;
  const last = Math.max(first, (shape.starts[index + 1] ?? shape.lines.length) - 1);
  const line = Math.min(first + headLines(shape, index) + k, last);
  const stored = shape.lines[line] ?? "";
  return { line, column: Math.min(leadingMarks(stored) + offset, stored.length) };
}

/** Someone's caret (stored terms) as a document position here; null when their line is not here (yet). */
export function caretPosition(doc: PMNode, sources: SourceMap, caret: CanvasCaret): number | null {
  if (doc.childCount === 0) return null;
  const shape = shapeOf(doc, sources);
  if (caret.line >= shape.lines.length) return null;
  const index = Math.min(nodeAtLine(shape.starts, caret.line), doc.childCount - 1);
  const nodePos = blockStart(doc, index);
  const lines = shownLines(doc.child(index), nodePos);
  const k = Math.max(0, caret.line - (shape.starts[index] ?? 0) - headLines(shape, index));
  const shown = lines[Math.min(k, lines.length - 1)]!;
  const offset = Math.max(0, Math.min(caret.column - leadingMarks(shape.lines[caret.line] ?? ""), shown.text.length));
  return Math.min(shown.from + offset, doc.content.size);
}

function caretElement(mark: PageCaretMark): HTMLElement {
  const caret = document.createElement("span");
  caret.className = "pe-remote-caret";
  caret.setAttribute("contenteditable", "false");
  caret.setAttribute("aria-hidden", "true");
  caret.setAttribute("data-remote-caret", mark.userId);
  caret.style.setProperty("--caret-color", mark.color);
  const label = document.createElement("span");
  label.className = "pe-remote-caret-name";
  label.textContent = mark.name;
  caret.appendChild(label);
  return caret;
}

/** The decorations of the carets (one per person; a line not here yet draws none). */
export function caretDecorations(doc: PMNode, sources: SourceMap, marks: readonly PageCaretMark[]): DecorationSet {
  if (marks.length === 0 || doc.childCount === 0) return DecorationSet.empty;
  const decorations: Decoration[] = [];
  for (const mark of marks) {
    const pos = caretPosition(doc, sources, mark.caret);
    if (pos === null) continue;
    decorations.push(Decoration.widget(pos, () => caretElement(mark), { key: `${mark.userId}:${mark.color}:${mark.name}`, side: 1, ignoreSelection: true }));
  }
  return DecorationSet.create(doc, decorations);
}

/** The plugin: the carets set by `setRemoteCarets`, mapped through the edits typed since. */
export function caretsPlugin(): Plugin<DecorationSet> {
  return new Plugin<DecorationSet>({
    key: caretsKey,
    state: {
      init: () => DecorationSet.empty,
      apply: (tr, set) => {
        const next = tr.getMeta(caretsKey) as DecorationSet | undefined;
        if (next) return next;
        return tr.docChanged ? set.map(tr.mapping, tr.doc) : set;
      },
    },
    props: { decorations: (state: EditorState) => caretsKey.getState(state) },
  });
}

/** Puts the carets into the editor (outside the undo history; the document does not change). */
export function setRemoteCarets(view: { state: EditorState; dispatch: (tr: EditorState["tr"]) => void; isDestroyed?: boolean }, sources: SourceMap, marks: readonly PageCaretMark[]): void {
  if (view.isDestroyed || !caretsKey.getState(view.state)) return;
  const set = caretDecorations(view.state.doc, sources, marks);
  view.dispatch(view.state.tr.setMeta(caretsKey, set).setMeta("addToHistory", false));
}
