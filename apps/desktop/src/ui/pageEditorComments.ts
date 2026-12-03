/**
 * M226 (WIKI.md §34.11): page comments in the 見たまま editor. The marks are ProseMirror decorations — drawn over the
 * text, never part of the document, so the Markdown written back (and so the body) is the same with or without them.
 * A thread's blocks are the top-level nodes whose body lines (pageEditorSchema.editorMarkdown's `starts`) hold its
 * lines; the quote is looked for in their text (commentAnchors.locateInPieces), else the whole blocks are tinted. The
 * set is built when the threads change and mapped through the edits typed since (the server moves the anchors after the
 * save, and the threads read again build it anew).
 *
 * `selectionAnchor`: the editor's selection as a new thread's anchor (「コメント」 on the floating toolbar, ⌘⇧M).
 */
import type { Editor } from "@tiptap/core";
import type { Node as PMNode } from "@tiptap/pm/model";
import { Plugin, PluginKey } from "@tiptap/pm/state";
import { Decoration, DecorationSet } from "@tiptap/pm/view";

import { anchorText, type CommentMark, locateInPieces, type NewAnchor, type TextPiece } from "./commentAnchors";
import { blockStart } from "./pageEditorDoc";
import { editorMarkdown, type SourceMap } from "./pageEditorSchema";

export const commentsKey = new PluginKey<DecorationSet>("pageComments");

/** What an inline atom reads as (a mention as its @name, a page link as its title); other leaves read as nothing. */
export type LeafText = (node: PMNode) => string;

/** The plugin: the marks set by `setCommentMarks`, mapped through the edits; a click on one opens its thread. */
export function commentsPlugin(onOpen: (threadId: string) => void): Plugin<DecorationSet> {
  return new Plugin<DecorationSet>({
    key: commentsKey,
    state: {
      init: () => DecorationSet.empty,
      apply: (tr, set) => {
        const next = tr.getMeta(commentsKey) as DecorationSet | undefined;
        if (next) return next;
        return tr.docChanged ? set.map(tr.mapping, tr.doc) : set;
      },
    },
    props: {
      decorations: (state) => commentsKey.getState(state),
      handleClick: (_view, _pos, event) => {
        const target = event.target instanceof Element ? event.target.closest("[data-comment-thread]") : null;
        const id = target?.getAttribute("data-comment-thread");
        if (id) onOpen(id);
        return false; // the caret still goes where the click was
      },
    },
  });
}

/** The text of the top-level nodes `first`..`last` in pieces, each at its document position. */
function pieces(doc: PMNode, first: number, last: number, leafText: LeafText): TextPiece<number>[] {
  const from = blockStart(doc, first);
  const to = blockStart(doc, last + 1);
  const out: TextPiece<number>[] = [];
  doc.nodesBetween(from, to, (node, pos) => {
    if (node.isText) out.push({ text: node.text ?? "", at: pos });
    else if (node.isLeaf && node.isInline) {
      const text = leafText(node);
      if (text) out.push({ text, at: pos });
    } else if (node.isTextblock && out.length > 0) out.push({ text: "\n", at: pos }); // blocks never run into each other
    return true;
  });
  return out;
}

/** A piece's offset as a document position (an atom is one position wide whatever it reads as). */
const posOf = (piece: { at: number; offset: number }, doc: PMNode, isEnd: boolean): number => {
  const node = doc.nodeAt(piece.at);
  if (node && !node.isText) return isEnd ? piece.at + node.nodeSize : piece.at;
  return piece.at + piece.offset;
};

/** The top-level node that holds body line `line` (by the lines the nodes start on). */
function nodeAtLine(starts: readonly number[], line: number): number {
  let found = 0;
  for (let k = 0; k < starts.length; k++) {
    if (starts[k]! <= line) found = k;
    else break;
  }
  return found;
}

/** The decorations of the marks: the quote's text, else the whole blocks; `active` stronger. */
export function commentDecorations(doc: PMNode, sources: SourceMap, marks: readonly CommentMark[], active: string | null, leafText: LeafText): DecorationSet {
  if (marks.length === 0 || doc.childCount === 0) return DecorationSet.empty;
  const { starts } = editorMarkdown(doc, sources);
  const decorations: Decoration[] = [];
  for (const mark of marks) {
    const first = Math.min(nodeAtLine(starts, mark.lineStart), doc.childCount - 1);
    const last = Math.max(first, Math.min(nodeAtLine(starts, mark.lineEnd), doc.childCount - 1));
    const cls = mark.threadId === active ? "pe-comment pe-comment-active" : "pe-comment";
    const attrs = { class: cls, "data-comment-thread": mark.threadId };
    const found = locateInPieces(pieces(doc, first, last, leafText), mark.quote, mark.prefix, mark.suffix);
    if (found) {
      const from = posOf(found.start, doc, false);
      const to = posOf(found.end, doc, true);
      if (to > from) {
        decorations.push(Decoration.inline(from, to, attrs));
        continue;
      }
    }
    for (let k = first; k <= last; k++) {
      const at = blockStart(doc, k);
      decorations.push(Decoration.node(at, at + doc.child(k).nodeSize, { class: `${cls} pe-comment-block`, "data-comment-thread": mark.threadId }));
    }
  }
  return DecorationSet.create(doc, decorations);
}

/** Puts the marks into the editor (outside the undo history; the document does not change). */
export function setCommentMarks(editor: Editor, sources: SourceMap, marks: readonly CommentMark[], active: string | null, leafText: LeafText): void {
  if (editor.isDestroyed || !commentsKey.getState(editor.state)) return;
  const set = commentDecorations(editor.state.doc, sources, marks, active, leafText);
  editor.view.dispatch(editor.state.tr.setMeta(commentsKey, set).setMeta("addToHistory", false));
}

/**
 * The selection as a new thread's anchor: the body lines of the top-level blocks it starts and ends in (the server
 * narrows them to the quote's), the words as they read (mentions as @names) and up to 64 characters on each side in
 * those blocks. With no selection, the caret's whole block. Null in an empty block.
 */
export function selectionAnchor(editor: Editor, sources: SourceMap, leafText: LeafText): NewAnchor | null {
  const { doc, selection } = editor.state;
  if (doc.childCount === 0) return null;
  const { starts, text } = editorMarkdown(doc, sources);
  const read = (from: number, to: number) => (to > from ? doc.textBetween(from, to, "\n", leafText) : "");
  let first = selection.$from.index(0);
  let last = selection.$to.index(0);
  // A selection that ends at the very start of a block does not take that block.
  if (last > first && selection.to <= blockStart(doc, last) + 1) last -= 1;
  first = Math.min(first, doc.childCount - 1);
  last = Math.min(Math.max(last, first), doc.childCount - 1);
  const blockFrom = blockStart(doc, first);
  const blockTo = blockStart(doc, last + 1);
  const quote = selection.empty ? read(blockFrom, blockTo) : read(selection.from, selection.to);
  if (!quote.trim()) return null;
  const before = selection.empty ? "" : read(blockFrom, selection.from);
  const after = selection.empty ? "" : read(selection.to, blockTo);
  const lineStart = starts[first] ?? 0;
  const lineEnd = Math.max(lineStart, (starts[last + 1] ?? text.split(/\r\n|\r|\n/).length) - 1);
  return { line_start: lineStart, line_end: lineEnd, ...anchorText(quote, before, after) };
}
