/**
 * M226 (WIKI.md §34.11): where a page comment's words are, as the clients find them. The server places a thread's anchor
 * and moves it when the body changes (server/app/core/doctext/anchors.py); a client only draws it: the block that holds
 * `line_start`, the quote looked for in that block's text as drawn (`locate`), else the whole block. The rules are
 * apps/shared/comment-anchors.json (tests/commentAnchors.test.ts runs its vectors): text is compared loosely — workspace
 * emoji names dropped, each character NFKC-normalised on its own and lower-cased, only letters and digits kept — so
 * marks, spaces and line breaks never stop a match.
 *
 * Pure functions (no DOM, no editor): the reading view (ui/commentMarks.ts) and the 見たまま editor
 * (ui/pageEditorComments.ts) give them their text in pieces and map the answer back.
 */

/** A workspace (or standard) emoji written by name: drawn as a picture, never read as text. */
export const EMOJI_NAME = /:[a-z0-9][a-z0-9_+-]{1,31}:/g;
const LETTER_OR_DIGIT = /[\p{L}\p{N}]/u;
export const MAX_QUOTE = 500;
export const MAX_CONTEXT = 64;

/** The loose form of `text` and, for each of its characters, the UTF-16 offset in `text` of the character it came from. */
export function looseMap(text: string): { chars: string; origin: number[]; size: number[] } {
  const masked = new Uint8Array(text.length);
  for (const match of text.matchAll(EMOJI_NAME)) masked.fill(1, match.index, match.index + match[0].length);
  let chars = "";
  const origin: number[] = [];
  const size: number[] = [];
  for (let i = 0; i < text.length; ) {
    const ch = String.fromCodePoint(text.codePointAt(i)!);
    if (!masked[i]) {
      for (const c of ch.normalize("NFKC").toLowerCase()) {
        if (!LETTER_OR_DIGIT.test(c)) continue;
        chars += c;
        // One entry per UTF-16 unit of `chars` (an astral letter is two), so offsets into it stay aligned.
        for (let unit = 0; unit < c.length; unit++) {
          origin.push(i);
          size.push(ch.length);
        }
      }
    }
    i += ch.length;
  }
  return { chars, origin, size };
}

/** Only the letters and digits of `text` (apps/shared/comment-anchors.json `loose`). */
export function loose(text: string): string {
  return looseMap(text).chars;
}

/** Runs of white space (line breaks too) as one space, trimmed: a quote as it is sent and shown. */
export function squash(text: string): string {
  return text.replace(/\s+/gu, " ").trim();
}

/**
 * The stretch of `text` whose loose form is the quote's (UTF-16 offsets, `end` exclusive): the only hit, else the only
 * one with the prefix right before it and the suffix right after it, else the first; null when there is none (or the
 * quote has no letters).
 */
export function locate(text: string, quote: string, prefix = "", suffix = ""): { start: number; end: number } | null {
  const q = loose(quote);
  if (!q) return null;
  const { chars, origin, size } = looseMap(text);
  const hits: number[] = [];
  for (let at = chars.indexOf(q); at >= 0 && hits.length <= 200; at = chars.indexOf(q, at + 1)) hits.push(at);
  if (hits.length === 0) return null;
  let pick = hits[0]!;
  const before = loose(prefix);
  const after = loose(suffix);
  if (hits.length > 1 && (before || after)) {
    const fitting = hits.filter((h) => (!before || chars.slice(0, h).endsWith(before)) && (!after || chars.startsWith(after, h + q.length)));
    if (fitting.length === 1) pick = fitting[0]!;
  }
  const last = pick + q.length - 1;
  return { start: origin[pick]!, end: origin[last]! + size[last]! };
}

/** A piece of drawn text and what it belongs to (a DOM text node, an editor position). */
export interface TextPiece<T> {
  text: string;
  at: T;
}

/** Where a stretch of the joined pieces starts and ends: the piece and the offset within it (`end` exclusive). */
export interface PieceRange<T> {
  start: { at: T; offset: number; index: number };
  end: { at: T; offset: number; index: number };
}

/** `locate` over pieces of text read one after another (a block's text nodes), the answer as places in the pieces. */
export function locateInPieces<T>(pieces: readonly TextPiece<T>[], quote: string, prefix = "", suffix = ""): PieceRange<T> | null {
  const joined = pieces.map((p) => p.text).join("");
  const found = locate(joined, quote, prefix, suffix);
  if (!found) return null;
  return { start: placeIn(pieces, found.start, false), end: placeIn(pieces, found.end, true) };
}

function placeIn<T>(pieces: readonly TextPiece<T>[], offset: number, isEnd: boolean): { at: T; offset: number; index: number } {
  let base = 0;
  for (let index = 0; index < pieces.length; index++) {
    const piece = pieces[index]!;
    const next = base + piece.text.length;
    // An end on a boundary belongs to the piece before it; a start, to the piece after it.
    if (isEnd ? offset <= next : offset < next) return { at: piece.at, offset: offset - base, index };
    base = next;
  }
  const last = pieces[pieces.length - 1]!;
  return { at: last.at, offset: last.text.length, index: pieces.length - 1 };
}

/** The index of the block (by its body lines `[from, to)`, in order) that holds `line`: the last that starts at or before it. */
export function blockAtLine(ranges: readonly { from: number; to: number }[], line: number): number {
  let found = 0;
  for (let k = 0; k < ranges.length; k++) {
    if (ranges[k]!.from <= line) found = k;
    else break;
  }
  return found;
}

/** What a new thread on a selection sends (lines of the body shown, the words as read, a little context). */
export interface NewAnchor {
  line_start: number;
  line_end: number;
  quote: string;
  prefix: string;
  suffix: string;
}

/** The selected words and their context as sent: squashed, the quote cut to 500, the context to 64 beside it. */
export function anchorText(quote: string, before: string, after: string): { quote: string; prefix: string; suffix: string } {
  return { quote: squash(quote).slice(0, MAX_QUOTE), prefix: squash(before).slice(-MAX_CONTEXT), suffix: squash(after).slice(0, MAX_CONTEXT) };
}

/** A thread's mark to draw: an open thread whose words are still there. */
export interface CommentMark {
  threadId: string;
  lineStart: number;
  lineEnd: number;
  quote: string;
  prefix: string;
  suffix: string;
}

/** The marks of the open threads with a range (orphaned ones and the whole page's have none). */
export function commentMarks(threads: readonly { id: string; resolved_at?: string | null; anchor?: { line_start: number; line_end: number; quote: string; prefix: string; suffix: string; state: string } | null }[]): CommentMark[] {
  const out: CommentMark[] = [];
  for (const thread of threads) {
    const anchor = thread.anchor;
    if (!anchor || thread.resolved_at || anchor.state !== "ok") continue;
    out.push({ threadId: thread.id, lineStart: anchor.line_start, lineEnd: anchor.line_end, quote: anchor.quote, prefix: anchor.prefix, suffix: anchor.suffix });
  }
  return out;
}
