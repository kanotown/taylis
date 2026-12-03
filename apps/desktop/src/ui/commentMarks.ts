/**
 * M226 (WIKI.md §34.11): page comments in the reading view (CanvasBody). Marks are drawn with the CSS Custom Highlight
 * API (`::highlight(taylis-comment)` in app.css): ranges over the text as drawn, never an element or a byte of the page.
 * A thread's block is the top-level block (CanvasBody's `[data-line]` wrappers, in the order of
 * markdown.parseBlocksWithLines) that holds its `line_start`; the quote is looked for in the text of its blocks
 * (commentAnchors.locateInPieces), else the whole block is marked. A WebView without the API marks the block's first
 * element (`data-comment-block`, a tint) instead.
 *
 * Also: what a selection in the reading view becomes as a new thread's anchor (`selectionAnchor`), and which mark a click
 * landed on (`threadAt`).
 */
import type { BlockLines } from "./markdown";
import { anchorText, blockAtLine, type CommentMark, locateInPieces, type NewAnchor, type TextPiece } from "./commentAnchors";

export const HIGHLIGHT = "taylis-comment";
export const HIGHLIGHT_ACTIVE = "taylis-comment-active";

interface Owned {
  all: Range[];
  active: Range[];
}

/** Each screen's ranges (a page and a row's peek beside it may both show marks); the highlights are the union. */
const owners = new Map<object, Owned>();

type HighlightCtor = new (...ranges: Range[]) => unknown;
type Registry = { set(name: string, value: unknown): void; delete(name: string): void };

function registry(): { Highlight: HighlightCtor; highlights: Registry } | null {
  const css = (globalThis as { CSS?: { highlights?: Registry } }).CSS;
  const Highlight = (globalThis as { Highlight?: HighlightCtor }).Highlight;
  return css?.highlights && Highlight ? { Highlight, highlights: css.highlights } : null;
}

/** Whether this WebView draws CSS highlights (Chromium 105+, WebKit 17.2+). */
export const highlightsSupported = (): boolean => registry() !== null;

function publish(): void {
  const api = registry();
  if (!api) return;
  const all: Range[] = [];
  const active: Range[] = [];
  for (const owned of owners.values()) {
    all.push(...owned.all);
    active.push(...owned.active);
  }
  if (all.length) api.highlights.set(HIGHLIGHT, new api.Highlight(...all));
  else api.highlights.delete(HIGHLIGHT);
  if (active.length) api.highlights.set(HIGHLIGHT_ACTIVE, new api.Highlight(...active));
  else api.highlights.delete(HIGHLIGHT_ACTIVE);
}

/** The top-level blocks of a CanvasBody (its root's `[data-line]` wrappers), in order. */
export function topBlocks(root: Element): HTMLElement[] {
  return Array.from(root.children).filter((el): el is HTMLElement => el instanceof HTMLElement && el.hasAttribute("data-line"));
}

/** Text a reader does not read as the page's words: controls, hidden copies (KaTeX's MathML), pictures' code. */
const SKIP = "button, input, select, textarea, svg, style, script, [aria-hidden='true'], .katex-mathml, [data-comment-skip]";

/** The text nodes of the blocks, in reading order. */
export function textPieces(blocks: readonly Element[]): TextPiece<Text>[] {
  const out: TextPiece<Text>[] = [];
  for (const block of blocks) {
    const walker = block.ownerDocument.createTreeWalker(block, NodeFilter.SHOW_TEXT, {
      acceptNode: (node) => (node.parentElement?.closest(SKIP) ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT),
    });
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      const text = node as Text;
      if (text.data) out.push({ text: text.data, at: text });
    }
  }
  return out;
}

/** One thread's range: the quote in its blocks, else the blocks' whole text (null: nothing drawn there). */
export function markRange(root: Element, lines: readonly BlockLines[], mark: CommentMark): Range | null {
  const blocks = topBlocks(root);
  if (blocks.length === 0 || lines.length === 0) return null;
  const first = Math.min(blockAtLine(lines, mark.lineStart), blocks.length - 1);
  const last = Math.max(first, Math.min(blockAtLine(lines, mark.lineEnd), blocks.length - 1));
  const pieces = textPieces(blocks.slice(first, last + 1));
  if (pieces.length === 0) return null;
  const doc = root.ownerDocument;
  const range = doc.createRange();
  const found = locateInPieces(pieces, mark.quote, mark.prefix, mark.suffix);
  if (found) {
    range.setStart(found.start.at, found.start.offset);
    range.setEnd(found.end.at, found.end.offset);
  } else {
    const end = pieces[pieces.length - 1]!;
    range.setStart(pieces[0]!.at, 0);
    range.setEnd(end.at, end.at.data.length);
  }
  return range;
}

export interface DrawnMark {
  threadId: string;
  range: Range;
}

/** The marks of one screen drawn (replacing what it drew before); `active`: the thread shown in the panel. */
export function drawMarks(owner: object, root: Element, lines: readonly BlockLines[], marks: readonly CommentMark[], active: string | null): DrawnMark[] {
  const drawn: DrawnMark[] = [];
  for (const mark of marks) {
    const range = markRange(root, lines, mark);
    if (range) drawn.push({ threadId: mark.threadId, range });
  }
  if (registry()) {
    owners.set(owner, { all: drawn.map((d) => d.range), active: drawn.filter((d) => d.threadId === active).map((d) => d.range) });
    publish();
  } else {
    // No highlights in this WebView: the first element of each marked block is tinted instead.
    for (const el of root.querySelectorAll("[data-comment-block]")) el.removeAttribute("data-comment-block");
    for (const d of drawn) {
      const start = d.range.startContainer;
      const block = (start instanceof Element ? start : start.parentElement)?.closest("[data-line] > *");
      block?.setAttribute("data-comment-block", d.threadId === active ? "active" : "");
    }
  }
  return drawn;
}

export function clearMarks(owner: object, root?: Element | null): void {
  if (owners.delete(owner)) publish();
  if (root) for (const el of root.querySelectorAll("[data-comment-block]")) el.removeAttribute("data-comment-block");
}

/** The thread whose mark is under the point (a click in the reading view), if any. */
export function threadAt(drawn: readonly DrawnMark[], x: number, y: number, target: EventTarget | null): string | null {
  if (target instanceof Element) {
    const block = target.closest("[data-comment-block]");
    if (block) {
      const hit = drawn.find((d) => block.contains(d.range.startContainer));
      if (hit) return hit.threadId;
    }
  }
  const doc = document as Document & { caretPositionFromPoint?: (x: number, y: number) => { offsetNode: Node; offset: number } | null };
  let node: Node | null = null;
  let offset = 0;
  if (typeof doc.caretPositionFromPoint === "function") {
    const at = doc.caretPositionFromPoint(x, y);
    if (at) ({ offsetNode: node, offset } = at);
  } else if (typeof document.caretRangeFromPoint === "function") {
    const at = document.caretRangeFromPoint(x, y);
    if (at) ({ startContainer: node, startOffset: offset } = at);
  }
  if (!node) return null;
  for (const d of drawn) {
    try {
      if (d.range.isPointInRange(node, offset)) return d.threadId;
    } catch {
      // A point in another document part: not this one.
    }
  }
  return null;
}

/** The top-level block (index) an element or text node is in, or -1. */
function blockIndexOf(blocks: readonly HTMLElement[], node: Node): number {
  for (let k = 0; k < blocks.length; k++) if (blocks[k]!.contains(node)) return k;
  return -1;
}

/**
 * A selection in the reading view as a new thread's anchor: the lines of the blocks it starts and ends in (the server
 * narrows them to the quote's), the words selected and up to 64 characters on each side within those blocks. Null when
 * it is empty or not inside the body.
 */
export function selectionAnchor(root: Element, lines: readonly BlockLines[], selection: Selection | null): NewAnchor | null {
  if (!selection || selection.rangeCount === 0 || selection.isCollapsed) return null;
  const range = selection.getRangeAt(0);
  if (!root.contains(range.commonAncestorContainer)) return null;
  const blocks = topBlocks(root);
  const first = blockIndexOf(blocks, range.startContainer);
  const last = blockIndexOf(blocks, range.endContainer);
  if (first < 0 || last < 0 || !lines[first] || !lines[last]) return null;
  // The words as read (a code block's 「コピー」 and the like left out), and the same for the context in those blocks.
  const pieces = textPieces(blocks.slice(first, last + 1));
  const quote = textIn(range, pieces) || range.toString();
  if (!quote.trim()) return null;
  const doc = root.ownerDocument;
  const before = doc.createRange();
  before.setStart(blocks[first]!, 0);
  before.setEnd(range.startContainer, range.startOffset);
  const after = doc.createRange();
  after.setStart(range.endContainer, range.endOffset);
  after.setEnd(blocks[last]!, blocks[last]!.childNodes.length);
  return { line_start: lines[first]!.from, line_end: Math.max(lines[first]!.from, lines[last]!.to - 1), ...anchorText(quote, textIn(before, pieces), textIn(after, pieces)) };
}

/** The part of the pieces' text inside the range. */
function textIn(range: Range, pieces: readonly TextPiece<Text>[]): string {
  let out = "";
  for (const { at } of pieces) {
    if (!range.intersectsNode(at)) continue;
    const start = at === range.startContainer ? range.startOffset : 0;
    const end = at === range.endContainer ? range.endOffset : at.data.length;
    out += at.data.slice(start, end);
  }
  return out;
}
