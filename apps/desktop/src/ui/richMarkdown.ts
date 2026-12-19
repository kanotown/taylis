/**
 * The rich composer's document ⇄ the message Markdown (DATA_MODEL.md 「本文の形式」, 「リッチ入力」). The rich editor
 * (RichEditor.tsx, TipTap / ProseMirror) holds a document; the body, the draft and the edit box keep Markdown. This
 * module converts both ways on the editor's JSON, so it stays out of the TipTap bundle and is unit tested on its own.
 *
 * - Markdown → document reads the body with the renderer's own parser (markdown.ts `parseBlocks`), so the editor shows
 *   what the message shows. One body line is one paragraph (an empty paragraph is an empty line), a quote holds one
 *   paragraph per line and its lists, list items nest by level, a table is a raw Markdown block (edited as text). TeX math
 *   (apps/shared/math.json) keeps its source: an inline `$…$` / `$$…$$` is text with the `math` mark (its TeX, written
 *   back between its dollars as it was), a display block is a raw Markdown block.
 * - Document → Markdown writes the dialect: `**bold**`, `_italic_`, `~~strike~~`, `` `code` ``, `[label](url)` (a URL
 *   that is its own label is written bare), `# ` … `#### ` headings, `> ` quotes, `- ` / `1. ` lists two spaces per level,
 *   ``` fences. Marks never nest in this dialect, so the editor keeps one mark at a time. A character typed as text is
 *   escaped (`\_ \* \~ \` \$`) only where the renderer would otherwise read it as formatting: each line is checked with the
 *   renderer's tokenizer, so `snake_case`, URLs and e-mail addresses stay as typed. `_italic_` against a letter (Japanese
 *   inside a sentence) gets a zero-width space (U+200B) outside its `_`, and a paragraph line the renderer would read as
 *   a block (`- `, `1. `, `> `, `# `, ``` ``` ```, `$$`, a table separator) starts with one. A `$` typed as text that
 *   would open math is written `\$`; nothing inside a formula is ever escaped.
 * - M230 (the page editor, the canvas dialect): the `textColor` mark lies over the others and is written as one
 *   `{red}…{/}` around each run of a colour (a link in it never bare, `\{` for braces that would read as a colour); the
 *   highlight's `color` is `=={red}…==`. A message has no colours.
 */
import { bareUrl, bareUrlsIn, COLOR_SIGN, emphasisPieces, parseBlocks, straightQuotes, TEXT_COLORS, type TextColor, tokenizeInline, type Block, type Token } from "./markdown";
import { findMentions } from "./mentionScan";

/** A ProseMirror node as TipTap's JSON (`editor.getJSON()` / `setContent`). */
export interface RichNode {
  type: string;
  attrs?: Record<string, unknown>;
  content?: RichNode[];
  text?: string;
  marks?: Array<{ type: string; attrs?: Record<string, unknown> }>;
}

const ZWSP = "​";
const HEADING = /^(#{1,4})\s+(\S.*)$/;
const QUOTE = /^>\s?(.*)$/;
const BULLET = /^(\s*)[-*•]\s+(.*)$/;
const NUMBERED = /^(\s*)(\d{1,3})\.\s+(.*)$/;
const FENCE_START = /^```/;
/** A line the renderer may read as the start of display math (`mathBlockAt`). */
const MATH_START = /^\s*\$\$/;
const TABLE_SEPARATOR = /^[ \t]*\|?[ \t]*:?-+:?[ \t]*(?:\|[ \t]*:?-+:?[ \t]*)*\|?[ \t]*$/;
const WORD_CHAR = /[\p{L}\p{N}_]/u;
const BLANK = /^[\s　]*$/;
/**
 * What the renderer never reads emphasis or escapes in: e-mail addresses, the shrug, @handles; and URLs as far as the
 * renderer takes them (markdown.ts bareUrlsIn: not the marks after them, 2026-11-05).
 */
const PROTECTED = [/[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63}){1,8}/g, /¯\\_\(ツ\)_\/¯/g, /(?<![A-Za-z0-9._@<-])@[A-Za-z0-9._-]+/g];
const MARKERS = /[_*~`$]/g;
/** M156: the canvas dialect also escapes `=` (a typed `==x==` that is not a highlight). */
const CANVAS_MARKERS = /[_*~`$=]/g;
const SAFE_URL = /^https?:\/\/[^\s)]+$/;
/** M150: what a link may go to in the canvas dialect (markdown.ts INLINE_CANVAS). */
const CANVAS_URL = /^(?:https?:\/\/[^\s)]+|(?:page|attachment):[0-9a-fA-F-]{36})$/;

// ---------------------------------------------------------------------------------------------------------------------
// Markdown → document

/** The editor's document for a Markdown body (a draft, a message opened for editing, text from the Markdown mode). */
export function markdownToDoc(markdown: string): RichNode {
  const content: RichNode[] = [];
  for (const block of parseBlocks(markdown)) content.push(...blockNodes(block));
  if (content.length === 0) content.push({ type: "paragraph" });
  return { type: "doc", content };
}

function blockNodes(block: Block): RichNode[] {
  switch (block.kind) {
    case "paragraph":
      return block.lines.map((line) => paragraph(inlineNodes(line, true)));
    case "heading":
      return [{ type: "heading", attrs: { level: block.level }, ...withContent(inlineNodes(block.tokens, false)) }];
    case "quote":
      // One paragraph per quoted line; a quoted list (apps/shared/lists.json `quoted`) is a list inside the quote.
      return [{ type: "blockquote", content: block.blocks.flatMap((inner) => (inner.kind === "list" ? listNodes(inner.items, 0, 0).nodes : inner.lines.map((line) => paragraph(inlineNodes(line, false))))) }];
    case "list":
      return listNodes(block.items, 0, 0).nodes;
    case "codeblock":
      return [{ type: "codeBlock", attrs: { language: block.lang }, ...withContent(block.text ? [{ type: "text", text: block.text }] : []) }];
    case "table":
      return [{ type: "rawMarkdown", content: [{ type: "text", text: tableMarkdown(block) }] }];
    case "math": {
      // Display math is edited as its source, like a table (the formula is trimmed: it renders the same).
      const source = block.tex.includes("\n") ? `$$\n${block.tex}\n$$` : `$$${block.tex}$$`;
      return [{ type: "rawMarkdown", content: [{ type: "text", text: source }] }];
    }
    default:
      return []; // tasks, images and rules exist in the canvas dialect only
  }
}

const paragraph = (nodes: RichNode[]): RichNode => ({ type: "paragraph", ...withContent(nodes) });
const withContent = (nodes: RichNode[]) => (nodes.length > 0 ? { content: nodes } : {});

type Item = Extract<Block, { kind: "list" }>["items"][number];

/** The lists at `level` from `from` on, until an item shallower than it: a change of kind starts another list. */
function listNodes(items: readonly Item[], from: number, level: number): { nodes: RichNode[]; next: number } {
  const nodes: RichNode[] = [];
  let current: RichNode | null = null;
  let currentOrdered = false;
  let i = from;
  while (i < items.length && items[i]!.level >= level) {
    const item = items[i]!;
    const last = current?.content?.at(-1);
    if (item.level > level && last) {
      const nested = listNodes(items, i, level + 1);
      last.content!.push(...nested.nodes);
      i = nested.next;
      continue;
    }
    if (!current || currentOrdered !== item.ordered) {
      current = item.ordered ? { type: "orderedList", attrs: { start: item.number }, content: [] } : { type: "bulletList", content: [] };
      currentOrdered = item.ordered;
      nodes.push(current);
    }
    current.content!.push({ type: "listItem", content: [paragraph(inlineNodes(item.tokens, false))] });
    i++;
  }
  return { nodes, next: i };
}

/**
 * M150: what the page editor (ui/pageMarkdown.ts, the canvas dialect) reads as inline atoms instead of text: mentions,
 * `page:` links (chips with the page's current title) and the emoji `:name:` it knows. Each atom keeps its Markdown in
 * `attrs.md` (a page link: `id` and `label`), so it is written back as it was read.
 */
export interface InlineAtoms {
  /** Whether `:name:` is an emoji the renderer draws (a shortcode or a custom emoji). */
  emoji?: (name: string) => boolean;
}

const EMOJI_CODE = /:([a-z0-9][a-z0-9_+-]{0,31}):/g;
const PAGE_URL = /^page:([0-9a-fA-F-]{36})$/;

/**
 * Inline tokens as text nodes with marks; the zero-width spaces this module writes are left out again. `atoms` (the
 * page editor): mentions, page links and emoji as inline atoms.
 */
export function inlineNodes(tokens: readonly Token[], lineStart: boolean, atoms?: InlineAtoms): RichNode[] {
  const nodes: RichNode[] = [];
  const marked = (text: string, type: string, attrs?: Record<string, unknown>): RichNode => ({ type: "text", text, marks: [attrs ? { type, attrs } : { type }] });
  for (const token of tokens) {
    switch (token.kind) {
      case "text":
        nodes.push({ type: "text", text: token.text });
        break;
      case "bold":
      case "italic":
      case "strike":
      case "highlight": {
        // M156: the canvas dialect's `==text==`; M230: a background colour is the highlight's `color`.
        const attrs = token.kind === "highlight" && token.color ? { color: token.color } : undefined;
        if (!atoms) {
          nodes.push(marked(token.text, token.kind, attrs));
          break;
        }
        // M189: a mention inside emphasis (M188 draws it as the mention) is the mention atom, in the emphasis.
        for (const piece of emphasisPieces(token.text)) {
          if (piece.kind === "text") nodes.push(marked(piece.text, token.kind, attrs));
          else nodes.push({ ...mentionAtom(piece), marks: [attrs ? { type: token.kind, attrs } : { type: token.kind }] });
        }
        break;
      }
      case "color":
        // M230: a text colour is the `textColor` mark on what it holds (a highlight in it keeps only its own colour:
        // the editor gives a run one colour, as Notion does).
        for (const node of inlineNodes(token.tokens, false, atoms)) {
          if (node.marks?.some((mark) => mark.type === "highlight")) nodes.push(node);
          else nodes.push({ ...node, marks: [...(node.marks ?? []), { type: "textColor", attrs: { color: token.color } }] });
        }
        break;
      case "code":
        nodes.push(marked(token.text, token.kind));
        break;
      case "link": {
        const page = atoms ? PAGE_URL.exec(token.url) : null;
        if (page) nodes.push({ type: "pageLink", attrs: { id: page[1]!, label: token.label ?? "" } });
        else nodes.push(marked(token.label || token.url, "link", { href: token.url }));
        break;
      }
      case "math":
        nodes.push(marked(token.text, "math", token.display ? { display: true } : undefined));
        break;
      case "mention":
      case "mention_group":
      case "mention_all": {
        const atom = mentionAtom(token);
        nodes.push(atoms ? atom : { type: "text", text: String(atom.attrs!.md) });
        break;
      }
      case "date": {
        // M233: the page editor's date chip (an atom that keeps its Markdown in `md`, written back as it is).
        const md = `<@date:${token.value}>`;
        nodes.push(atoms ? { type: "dateMention", attrs: { md, value: token.value } } : { type: "text", text: md });
        break;
      }
      default:
        break;
    }
  }
  const isItalic = (node: RichNode | undefined) => node?.marks?.[0]?.type === "italic";
  const isMath = (node: RichNode | undefined) => node?.marks?.[0]?.type === "math" && !node.marks[0].attrs?.display;
  nodes.forEach((node, index) => {
    if (node.marks || node.type !== "text") return;
    let text = node.text ?? "";
    if ((index === 0 && lineStart) || isItalic(nodes[index - 1]) || isMath(nodes[index - 1])) text = text.startsWith(ZWSP) ? text.slice(1) : text;
    if (isItalic(nodes[index + 1]) && text.endsWith(ZWSP)) text = text.slice(0, -1);
    node.text = text;
  });
  // Neighbouring plain texts (a mention token beside text) are one node, as the editor keeps them.
  const merged: RichNode[] = [];
  for (const node of nodes) {
    if (node.type !== "text") {
      merged.push(node);
      continue;
    }
    if (!node.text) continue;
    const previous = merged.at(-1);
    if (previous && previous.type === "text" && !previous.marks && !node.marks) previous.text += node.text;
    else merged.push(node);
  }
  // M151: the page editor's inline math is an atom (its TeX, `display` for `$$…$$` within a line).
  const withMath = atoms ? merged.map((node) => (node.marks?.[0]?.type === "math" ? { type: "inlineMath", attrs: { tex: node.text ?? "", display: !!node.marks[0].attrs?.display } } : node)) : merged;
  const emoji = atoms?.emoji;
  if (!emoji) return withMath;
  // Emoji the renderer draws (in plain, bold, italic and struck text) are atoms that keep their `:name:`.
  return withMath.flatMap((node) => {
    const mark = node.marks?.[0]?.type;
    const text = node.text ?? "";
    if (node.type !== "text" || !text.includes(":") || mark === "code" || mark === "math" || mark === "link") return [node];
    const out: RichNode[] = [];
    let last = 0;
    for (const match of text.matchAll(EMOJI_CODE)) {
      if (match.index! < last || !emoji(match[1]!)) continue;
      if (match.index! > last) out.push({ ...node, text: text.slice(last, match.index) });
      out.push(node.marks ? { type: "emoji", attrs: { md: match[0] }, marks: node.marks } : { type: "emoji", attrs: { md: match[0] } });
      last = match.index! + match[0].length;
    }
    if (out.length === 0) return [node];
    if (last < text.length) out.push({ ...node, text: text.slice(last) });
    return out;
  });
}

/** The page editor's mention atom of a mention token (its Markdown kept in `md`). */
function mentionAtom(token: Extract<Token, { kind: "mention" | "mention_group" | "mention_all" }>): RichNode {
  switch (token.kind) {
    case "mention":
      return { type: "mention", attrs: { md: `<@${token.userId}>`, kind: "user", id: token.userId } };
    case "mention_group":
      return { type: "mention", attrs: { md: `<@group:${token.groupId}>`, kind: "group", id: token.groupId } };
    case "mention_all":
      return { type: "mention", attrs: { md: `<!${token.target}>`, kind: "all", id: token.target } };
  }
}

/** A table written back from its cells (the editor edits it as Markdown text). */
function tableMarkdown(block: Extract<Block, { kind: "table" }>): string {
  const cell = (tokens: Token[]) => serializeInline(tokenPieces(tokens)).replace(/\|/g, "\\|");
  const row = (cells: Token[][]) => `| ${cells.map(cell).join(" | ")} |`;
  const align = block.align.map((a) => (a === "center" ? ":-:" : a === "right" ? "--:" : a === "left" ? ":--" : "---"));
  return [row(block.header), `| ${align.join(" | ")} |`, ...block.rows.map(row)].join("\n");
}

// ---------------------------------------------------------------------------------------------------------------------
// Document → Markdown

/** The Markdown body of the editor's document (what is sent, saved as the draft or saved by the edit box). */
export function docToMarkdown(doc: RichNode): string {
  const lines: Array<{ text: string; paragraph: boolean }> = [];
  for (const block of doc.content ?? []) {
    switch (block.type) {
      case "paragraph":
        for (const line of splitLines(block.content)) lines.push({ text: blockSafe(serializeLine(line)), paragraph: true });
        break;
      case "heading": {
        const text = serializeLine(joinLines(block.content));
        const level = Math.min(Math.max(Number(block.attrs?.level) || 1, 1), 4);
        lines.push(BLANK.test(text) ? { text: "", paragraph: true } : { text: `${"#".repeat(level)} ${text.trimStart()}`, paragraph: false });
        break;
      }
      case "blockquote":
        for (const child of block.content ?? []) {
          if (child.type === "bulletList" || child.type === "orderedList") {
            for (const text of listLines(child, 0)) lines.push({ text: `> ${text}`, paragraph: false });
            continue;
          }
          for (const line of splitLines(child.type === "paragraph" ? child.content : [{ type: "text", text: plainOf(child) }])) {
            const text = serializeLine(line);
            // A quoted line typed as "- " / "1. " text stays text (the renderer reads quoted lists too).
            lines.push({ text: text ? `> ${BULLET.test(text) || NUMBERED.test(text) ? ZWSP + text : text}` : ">", paragraph: false });
          }
        }
        break;
      case "bulletList":
      case "orderedList":
        for (const text of listLines(block, 0)) lines.push({ text, paragraph: false });
        break;
      case "codeBlock": {
        const language = typeof block.attrs?.language === "string" && /^[A-Za-z0-9_+#.-]{1,20}$/.test(block.attrs.language) ? block.attrs.language : "";
        lines.push({ text: "```" + language, paragraph: false });
        for (const text of plainOf(block).split("\n")) lines.push({ text, paragraph: false });
        lines.push({ text: "```", paragraph: false });
        break;
      }
      case "rawMarkdown":
        for (const text of plainOf(block).split("\n")) lines.push({ text, paragraph: false });
        break;
      default:
        for (const text of plainOf(block).split("\n")) lines.push({ text: blockSafe(text), paragraph: true });
    }
  }
  // A paragraph line under a line with a pipe would make the two a table.
  for (let i = 1; i < lines.length; i++) {
    const line = lines[i]!;
    if (line.paragraph && TABLE_SEPARATOR.test(line.text) && lines[i - 1]!.text.includes("|") && !line.text.startsWith(ZWSP)) line.text = ZWSP + line.text;
  }
  return lines.map((line) => line.text).join("\n");
}

/** A paragraph line the renderer would read as a block starts with a zero-width space. */
function blockSafe(line: string): string {
  return HEADING.test(line) || QUOTE.test(line) || BULLET.test(line) || NUMBERED.test(line) || FENCE_START.test(line) || MATH_START.test(line) ? ZWSP + line : line;
}

function listLines(list: RichNode, depth: number): string[] {
  const out: string[] = [];
  const ordered = list.type === "orderedList";
  const start = Number(list.attrs?.start ?? 1);
  (list.content ?? []).forEach((item, index) => {
    const marker = ordered ? `${(Number.isFinite(start) ? start : 1) + index}. ` : "- ";
    const parts = item.content ?? [];
    const text = parts.filter((p) => p.type === "paragraph").map((p) => serializeLine(joinLines(p.content))).join(" ");
    out.push("  ".repeat(depth) + marker + text);
    for (const child of parts) if (child.type === "bulletList" || child.type === "orderedList") out.push(...listLines(child, depth + 1));
  });
  return out;
}

/** The inline nodes of a block cut at its hard breaks (each part one body line). */
function splitLines(content: RichNode[] | undefined): RichNode[][] {
  const lines: RichNode[][] = [[]];
  for (const node of content ?? []) {
    if (node.type === "hardBreak") lines.push([]);
    else lines[lines.length - 1]!.push(node);
  }
  return lines;
}

/** One line where the dialect has no line breaks (a heading, a list item): a hard break is a space. */
function joinLines(content: RichNode[] | undefined): RichNode[] {
  return (content ?? []).map((node) => (node.type === "hardBreak" ? { type: "text", text: " " } : node));
}

function plainOf(node: RichNode): string {
  if (node.type === "text") return node.text ?? "";
  if (node.type === "hardBreak") return "\n";
  if (typeof node.attrs?.md === "string") return node.attrs.md; // M150: an inline atom's Markdown
  return (node.content ?? []).map(plainOf).join("");
}

// ---------------------------------------------------------------------------------------------------------------------
// One line of inline Markdown

type PieceKind = "text" | "bold" | "italic" | "strike" | "highlight" | "code" | "math" | "link";
interface Piece {
  kind: PieceKind;
  text: string;
  /** A link's URL; "display" for `$$…$$` math; M230: a highlight's background colour. */
  href?: string;
  /** M230: the text colour around it (the canvas dialect's `{red}…{/}`; never on a highlight). */
  color?: TextColor;
}

const MARK_ORDER: PieceKind[] = ["code", "math", "link", "bold", "italic", "strike", "highlight"];

/** M230: a colour named by a mark's attribute, if it is one of the nine. */
const colorName = (value: unknown): TextColor | undefined => (typeof value === "string" && (TEXT_COLORS as readonly string[]).includes(value) ? (value as TextColor) : undefined);

function nodePieces(nodes: readonly RichNode[]): Piece[] {
  const pieces: Piece[] = [];
  for (const node of nodes) {
    // M230: the `textColor` mark (the page editor's; any node may carry it).
    const color = colorName(node.marks?.find((mark) => mark.type === "textColor")?.attrs?.color);
    const colored = (piece: Piece): Piece => (color && piece.kind !== "highlight" ? { ...piece, color } : piece);
    if (node.type === "pageLink") {
      // M150: a page link's chip, written as the link it was read from (its label never empty).
      const label = String(node.attrs?.label ?? "").replace(/\n/g, " ") || "page";
      pieces.push(colored({ kind: "link", text: label, href: `page:${String(node.attrs?.id ?? "")}` }));
      continue;
    }
    if (node.type === "inlineMath") {
      // M151: inline math as an atom, written between its dollars as its TeX is.
      const tex = String(node.attrs?.tex ?? "");
      if (tex) pieces.push(colored(node.attrs?.display ? { kind: "math", text: tex, href: "display" } : { kind: "math", text: tex }));
      continue;
    }
    const text = node.type === "text" ? node.text ?? "" : plainOf(node);
    if (!text) continue;
    const types = new Set((node.marks ?? []).map((mark) => mark.type));
    const kind = MARK_ORDER.find((k) => types.has(k)) ?? "text";
    const mark = node.marks?.find((m) => m.type === kind);
    const href = kind === "link" ? String(mark?.attrs?.href ?? "") : kind === "math" && mark?.attrs?.display ? "display" : kind === "highlight" ? colorName(mark?.attrs?.color) : undefined;
    pieces.push(colored(href !== undefined ? { kind, text, href } : { kind, text }));
  }
  return mergePieces(pieces);
}

function tokenPieces(tokens: readonly Token[]): Piece[] {
  return nodePieces(inlineNodes(tokens, false));
}

function mergePieces(pieces: Piece[]): Piece[] {
  const out: Piece[] = [];
  for (const piece of pieces) {
    const last = out.at(-1);
    if (last && last.kind === piece.kind && last.href === piece.href && last.color === piece.color) last.text += piece.text;
    else out.push({ ...piece });
  }
  return out;
}

const lineCache = new Map<string, string>();

/**
 * One line of inline nodes as Markdown that the renderer reads back as the same. `canvas` (M150, the page editor): the
 * canvas dialect, whose links may also go to `page:` and `attachment:`.
 */
export function serializeLine(nodes: readonly RichNode[], canvas = false): string {
  if (nodes.length === 0) return "";
  const key = (canvas ? "c" : "m") + JSON.stringify(nodes);
  const hit = lineCache.get(key);
  if (hit !== undefined) return hit;
  const line = serializeInline(nodePieces(nodes), canvas);
  if (lineCache.size > 500) lineCache.clear();
  lineCache.set(key, line);
  return line;
}

/** How a piece is written: plain text, or the marker form the dialect has for it (null: written as plain text). */
interface Emitted {
  /** What the renderer should read here: [kind, text, href]. */
  expect: Piece[];
  /** Plain text: the text and the marker positions that may be escaped. */
  text?: string;
  candidates?: number[];
  /** A mark: its Markdown (`bare` for a link that is its own label). */
  raw?: string;
  bare?: string;
  /** Italic only: needs a word boundary on its left / right. */
  italic?: boolean;
  /** Inline `$…$` math: its closing `$` must not be followed by an ASCII letter or digit. */
  math?: boolean;
}

/**
 * M230: the pieces of a line, runs of one text colour written `{red}…{/}` around what they hold (the canvas dialect; a
 * message has no colours). A run the span cannot hold (a code span, a formula or a link with a colour's sign in it) is
 * written without its colour.
 */
function emitPieces(pieces: readonly Piece[], canvas = false): Emitted[] {
  if (!canvas || !pieces.some((piece) => piece.color)) return emitRun(pieces.map(uncolored), canvas);
  const out: Emitted[] = [];
  for (let from = 0; from < pieces.length; ) {
    const color = pieces[from]!.color;
    let to = from + 1;
    while (to < pieces.length && pieces[to]!.color === color) to++;
    // A URL typed in a span's text is the link the renderer reads there: written as one (never bare, see emitRun).
    const run = color ? pieces.slice(from, to).flatMap(urlPieces) : pieces.slice(from, to);
    if (color && run.every((piece) => !(piece.kind === "code" || piece.kind === "math" || piece.kind === "link") || !(COLOR_SIGN_ANY.test(piece.text) || COLOR_SIGN_ANY.test(piece.href ?? "")))) {
      out.push({ expect: [], raw: `{${color}}` });
      out.push(...emitRun(run, canvas, color));
      out.push({ expect: [], raw: "{/}" });
    } else out.push(...emitRun(run.map(uncolored), canvas));
    from = to;
  }
  return out;
}

const uncolored = (piece: Piece): Piece => (piece.color ? { ...piece, color: undefined } : piece);

/** M230: a text piece with its bare URLs as link pieces (as the renderer reads them), the colour kept. */
function urlPieces(piece: Piece): Piece[] {
  if (piece.kind !== "text" || !piece.text.includes("http")) return [piece];
  const out: Piece[] = [];
  let last = 0;
  for (const { index, url } of bareUrlsIn(piece.text)) {
    if (index > last) out.push({ ...piece, text: piece.text.slice(last, index) });
    out.push({ kind: "link", text: url, href: url, color: piece.color });
    last = index + url.length;
  }
  if (last < piece.text.length) out.push({ ...piece, text: piece.text.slice(last) });
  return out.length > 0 ? out : [piece];
}
/** M230: a colour's sign anywhere in a text (a code span or a formula cannot escape it). */
const COLOR_SIGN_ANY = new RegExp(COLOR_SIGN.source.replace(/^\^/, ""));
/** M230: the `{` of a colour's sign (escaped `\{` inside emphasis and highlights in a span). */
const COLOR_BRACE = new RegExp(`\\{(?=${COLOR_SIGN.source.replace(/^\^\\\{/, "")})`, "g");

/** One run of pieces (`color`: the text colour around it, which the renderer should read on each of them). */
function emitRun(pieces: readonly Piece[], canvas: boolean, color?: TextColor): Emitted[] {
  const out: Emitted[] = [];
  const tint = (piece: Piece): Piece => (color ? { ...piece, color } : piece);
  const plain = (text: string) => {
    if (!text) return;
    out.push({ expect: [tint({ kind: "text", text })], text, candidates: markerPositions(text, canvas) });
  };
  // Inside a span, a colour's sign in emphasis would end it: written `\{` (read back as `{`).
  const signs = (text: string | null) => (text !== null && color ? text.replace(COLOR_BRACE, "\\{") : text);
  for (const piece of pieces) {
    switch (piece.kind) {
      case "text":
        plain(piece.text);
        break;
      case "highlight": {
        // M156: `==text==` is the canvas dialect's (a message keeps the text); spaces at its ends stay outside it (the
        // `==` needs a non-space beside it), an `=` inside is written `\=`. M230: `=={red}text==` for a background
        // colour; a marker's text that starts with a colour's sign starts with `\{`.
        const core = piece.text.trim();
        let inner = canvas && core ? escapeInside(core, "=") : null;
        if (inner === null) {
          plain(piece.text);
          break;
        }
        if (COLOR_SIGN.test(inner)) inner = "\\" + inner;
        plain(piece.text.slice(0, piece.text.length - piece.text.trimStart().length));
        out.push({ expect: [piece.href ? { kind: "highlight", text: core, href: piece.href } : { kind: "highlight", text: core }], raw: piece.href ? `=={${piece.href}}${inner}==` : `==${inner}==` });
        plain(piece.text.slice(piece.text.trimEnd().length));
        break;
      }
      case "bold":
      case "strike": {
        const marker = piece.kind === "bold" ? "**" : "~~";
        const inner = signs(escapeInside(piece.text, marker[0]!));
        if (inner === null) plain(piece.text);
        else out.push({ expect: [tint({ kind: piece.kind, text: piece.text })], raw: marker + inner + marker });
        break;
      }
      case "italic": {
        const core = piece.text.replace(/^[\s　]+/, "").replace(/[\s　]+$/, "");
        const lead = piece.text.slice(0, piece.text.length - piece.text.trimStart().length);
        const trail = piece.text.slice(piece.text.trimEnd().length);
        const inner = signs(core ? escapeInside(core, "_") : null);
        if (inner === null) {
          plain(piece.text);
          break;
        }
        plain(lead);
        out.push({ expect: [tint({ kind: "italic", text: core })], raw: `_${inner}_`, italic: true });
        plain(trail);
        break;
      }
      case "code": {
        const text = piece.text;
        if (!text.includes("`")) out.push({ expect: [tint({ kind: "code", text: straightQuotes(text) })], raw: "`" + text + "`" });
        else if (!text.includes("``") && !text.includes("\n")) out.push({ expect: [tint({ kind: "code", text: straightQuotes(text) })], raw: "`` " + text + " ``" });
        else plain(text);
        break;
      }
      case "math": {
        // The formula as it was typed, between its dollars; never escaped (a `\$` inside is TeX's dollar).
        const fence = piece.href === "display" ? "$$" : "$";
        if (piece.text.includes("\n") || piece.text.trim() === "") plain(piece.text);
        else out.push({ expect: [tint(piece.href ? { kind: "math", text: piece.text, href: piece.href } : { kind: "math", text: piece.text })], raw: fence + piece.text + fence, math: !piece.href });
        break;
      }
      case "link": {
        const href = (piece.href ?? "").replace(/ /g, "%20").replace(/\(/g, "%28").replace(/\)/g, "%29");
        if (!(canvas ? CANVAS_URL : SAFE_URL).test(href)) {
          plain(piece.text);
          break;
        }
        // A label holds no `[` or `]` (markdown.ts INLINE, 2026-11-16 for `[`): the full-width ones stand in.
        const label = piece.text.replace(/\[/g, "［").replace(/\]/g, "］").replace(/\n/g, " ");
        const bracketed = `[${label}](${href})`;
        // M230: inside a span a link is never bare (an older reader's bare URL would run on into the `{/}`).
        if (piece.text === href) out.push({ expect: [tint({ kind: "link", text: href, href })], raw: bracketed, ...(color ? {} : { bare: href }) });
        // A URL written bare with its own parentheses (Wikipedia's `Foo_(bar)`): bare again when it reads back so.
        else if (piece.text === piece.href && bareUrl(piece.text) === piece.text) out.push({ expect: [tint({ kind: "link", text: piece.text, href: piece.text })], raw: bracketed, ...(color ? {} : { bare: piece.text }) });
        else out.push({ expect: [tint({ kind: "link", text: label, href })], raw: bracketed });
        break;
      }
    }
  }
  return out;
}

/** The text inside `**` / `~~` / `_`: its own marker escaped; null when the dialect cannot hold it (a final `\`). */
function escapeInside(text: string, marker: string): string | null {
  if (text.endsWith("\\") || text.includes("\n")) return null;
  return text.split(marker).join("\\" + marker);
}

/** The positions of `_ * ~ \`` (M156, the canvas dialect: and `=`) in plain text, outside URLs, e-mail addresses and @handles. */
function markerPositions(text: string, canvas = false): number[] {
  const guarded = new Set<number>();
  for (const { index, url } of bareUrlsIn(text)) for (let k = index; k < index + url.length; k++) guarded.add(k);
  for (const pattern of PROTECTED) {
    for (const match of text.matchAll(pattern)) {
      // The renderer tries emphasis before an address at its first character: a leading `_` is not protected.
      const lead = match[0].length - match[0].replace(/^_+/, "").length;
      for (let k = match.index! + lead; k < match.index! + match[0].length; k++) guarded.add(k);
    }
  }
  const positions: number[] = [];
  for (const match of text.matchAll(canvas ? CANVAS_MARKERS : MARKERS)) if (!guarded.has(match.index!)) positions.push(match.index!);
  // M230: the `{` of a colour's sign (`{red}`, `{/}`) typed as text in a page, the last first: the writer then leaves out
  // the escapes of closers and keeps the opener's (`\{red}x{/}`).
  if (canvas && text.includes("{")) positions.push(...[...text.matchAll(COLOR_BRACE)].map((match) => match.index!).filter((index) => !guarded.has(index)).reverse());
  return positions;
}

function assemble(parts: readonly Emitted[], escaped: ReadonlySet<string>, bareLinks: boolean): string {
  const strings = parts.map((part, index) => {
    if (part.text !== undefined) {
      let text = part.text;
      const positions = (part.candidates ?? []).filter((p) => escaped.has(`${index}:${p}`)).sort((a, b) => b - a);
      for (const p of positions) text = text.slice(0, p) + "\\" + text.slice(p);
      return text;
    }
    return bareLinks && part.bare !== undefined ? part.bare : part.raw ?? "";
  });
  // `_italic_` next to a letter, digit or `_` is not emphasis: a zero-width space makes the word boundary.
  return strings
    .map((value, index) => {
      // `$x$` right before a letter or digit is not math (prices): a zero-width space ends it.
      if (parts[index]!.math) return /^[0-9A-Za-z]/.test(strings[index + 1] ?? "") ? value + ZWSP : value;
      if (!parts[index]!.italic) return value;
      const before = strings[index - 1]?.slice(-1) ?? "";
      const after = strings[index + 1]?.slice(0, 1) ?? "";
      // After `.` `%` `+` `-` an address that starts the italic would begin at that character and swallow the `_`.
      const intoAddress = /[.%+-]/.test(before) && /^_[A-Za-z0-9._%+-]*@/.test(value);
      return ((before && WORD_CHAR.test(before)) || intoAddress ? ZWSP : "") + value + (after && WORD_CHAR.test(after) ? ZWSP : "");
    })
    .join("");
}

/**
 * Pieces as the renderer reads them back: neighbouring texts merged and zero-width spaces dropped; a URL in plain text
 * is a link (the renderer finds it), and a link written bare stays apart from the text after it, which it would take in.
 */
function signature(pieces: readonly Piece[]): string {
  const merged: Piece[] = [];
  for (const piece of pieces) {
    const text = piece.text.split(ZWSP).join("");
    if (!text) continue;
    const last = merged.at(-1);
    if (piece.kind === "text" && last?.kind === "text" && last.color === piece.color) last.text += text;
    else merged.push({ ...piece, text });
  }
  // M230: each piece with the text colour around it.
  const out: Array<[string, string, string | null, string | null]> = [];
  for (const piece of merged) {
    const color = piece.color ?? null;
    if (piece.kind !== "text") {
      out.push([piece.kind, piece.text, piece.href ?? null, color]);
      continue;
    }
    let last = 0;
    for (const { index, url } of bareUrlsIn(piece.text)) {
      if (index > last) out.push(["text", piece.text.slice(last, index), null, color]);
      out.push(["link", url, url, color]);
      last = index + url.length;
    }
    if (last < piece.text.length) out.push(["text", piece.text.slice(last), null, color]);
  }
  return JSON.stringify(out);
}

function readBack(line: string, canvas = false): string {
  return signature(tokenPiecesOf(tokenizeInline(line, canvas)));
}

/** Tokens as pieces (M230: a text colour's tokens with its colour). */
function tokenPiecesOf(tokens: readonly Token[], color?: TextColor): Piece[] {
  return tokens.flatMap((token): Piece[] => {
    if (token.kind === "color") return tokenPiecesOf(token.tokens, token.color);
    const piece = tokenPiece(token);
    return [color ? { ...piece, color } : piece];
  });
}

function tokenPiece(token: Token): Piece {
  switch (token.kind) {
    case "highlight":
      return token.color ? { kind: "highlight", text: token.text, href: token.color } : { kind: "highlight", text: token.text };
    case "bold":
    case "italic":
    case "strike":
    case "code":
      return { kind: token.kind, text: token.text };
    case "link":
      return { kind: "link", text: token.label || token.url, href: token.url };
    case "math":
      return token.display ? { kind: "math", text: token.text, href: "display" } : { kind: "math", text: token.text };
    case "mention":
      return { kind: "text", text: `<@${token.userId}>` };
    case "mention_group":
      return { kind: "text", text: `<@group:${token.groupId}>` };
    case "mention_all":
      return { kind: "text", text: `<!${token.target}>` };
    case "date":
      return { kind: "text", text: `<@date:${token.value}>` }; // M233: a chip is written as its token
    case "text":
      return { kind: "text", text: token.text };
    default:
      return { kind: "text", text: "" };
  }
}

/** Most marker positions tried one by one; a longer line keeps all its escapes (still correct, just more `\`). */
const MAX_MINIMISED = 200;

/**
 * One line of pieces as Markdown that the renderer reads back as the same pieces, with as few escapes as it can: first
 * none, else every marker in plain text escaped and then each escape left out again where the line still reads the
 * same. M230: a line whose colours do not read back (a backslash typed right before a span) is written without its
 * text colours.
 */
function serializeInline(pieces: readonly Piece[], canvas = false): string {
  const written = writeInline(pieces, canvas);
  if (written.ok || !canvas || !pieces.some((piece) => piece.color)) return written.text;
  return writeInline(pieces.map(uncolored), canvas).text;
}

function writeInline(pieces: readonly Piece[], canvas: boolean): { text: string; ok: boolean } {
  const parts = emitPieces(pieces, canvas);
  const expected = signature(parts.flatMap((part) => part.expect));
  const none = new Set<string>();
  const first = assemble(parts, none, true);
  if (readBack(first, canvas) === expected) return { text: first, ok: true };
  const all = new Set<string>();
  parts.forEach((part, index) => (part.candidates ?? []).forEach((p) => all.add(`${index}:${p}`)));
  let bare = true;
  if (readBack(assemble(parts, all, true), canvas) !== expected) {
    if (readBack(assemble(parts, all, false), canvas) !== expected) return { text: assemble(parts, all, false), ok: false };
    bare = false;
    if (readBack(assemble(parts, none, false), canvas) === expected) return { text: assemble(parts, none, false), ok: true };
  }
  if (all.size > MAX_MINIMISED) return { text: assemble(parts, all, bare), ok: true };
  const kept = new Set(all);
  for (const key of all) {
    kept.delete(key);
    if (readBack(assemble(parts, kept, bare), canvas) !== expected) kept.add(key);
  }
  return { text: assemble(parts, kept, bare), ok: true };
}

// ---------------------------------------------------------------------------------------------------------------------
// Pasted plain text

/** Plain text pasted into the rich editor: literal text, one paragraph per line (never read as Markdown). */
export function plainTextToNodes(text: string): RichNode[] {
  return text.replace(/\r\n?/g, "\n").split("\n").map((line) => paragraph(line ? [{ type: "text", text: line }] : []));
}

// ---------------------------------------------------------------------------------------------------------------------
// M254: mention chips in the rich composer

/**
 * The rich composer's mention chip (RichEditor.tsx): an atom that keeps the composer's `@username` (`attrs.md`, written
 * back as it is: the draft, the Markdown mode and encodeMentions on send stay as they were) and shows the person's name.
 */
export const MENTION_CHIP = "mention";

/** Stands for a change of marks, a line break or another atom in mentionLine: no part of a name, not a letter. */
const NO_NAME = "\u0000";
/** Where a mention never becomes a chip (as in a message, where code and links show their text). */
const CHIPLESS_MARKS = new Set(["code", "link", "math"]);

const marksKey = (node: RichNode) => JSON.stringify(node.marks ?? []);

/**
 * One block's inline nodes as the line encodeMentions reads, near enough: text as typed, a chip as its `@name`, and
 * NO_NAME between nodes marked differently (the Markdown has `**`, `_` or `~~` there) and for anything else. With where
 * each node starts in it.
 */
function mentionLine(nodes: readonly RichNode[]): { line: string; starts: number[] } {
  let line = "";
  const starts: number[] = [];
  nodes.forEach((node, index) => {
    if (index > 0 && marksKey(nodes[index - 1]!) !== marksKey(node)) line += NO_NAME;
    starts.push(line.length);
    line += node.type === "text" ? node.text ?? "" : node.type === MENTION_CHIP ? String(node.attrs?.md ?? "") : NO_NAME;
  });
  return { line, starts };
}

/**
 * The indexes of the chips among one block's inline nodes that no longer stand for a mention: an ASCII letter typed
 * right after one (「@kanox」) or before it (「a@kano」), a name no longer known. The editor turns them back into their
 * text, so that a chip is shown exactly where the message will have a mention.
 */
export function strayChips(nodes: readonly RichNode[], known: (lower: string) => boolean): number[] {
  if (!nodes.some((node) => node.type === MENTION_CHIP)) return [];
  const { line, starts } = mentionLine(nodes);
  const found = findMentions(line, known);
  const stray: number[] = [];
  nodes.forEach((node, index) => {
    if (node.type !== MENTION_CHIP) return;
    const start = starts[index]!;
    const end = start + String(node.attrs?.md ?? "").length;
    if (!found.some((range) => range.start === start && range.end === end)) stray.push(index);
  });
  return stray;
}

/** One block's inline nodes with the `@name`s of someone as chips (not in code, links or math); the marks kept. */
export function chipInline(nodes: readonly RichNode[], known: (lower: string) => boolean): RichNode[] {
  const { line, starts } = mentionLine(nodes);
  const found = findMentions(line, known);
  if (found.length === 0) return [...nodes];
  const out: RichNode[] = [];
  nodes.forEach((node, index) => {
    if (node.type !== "text" || (node.marks ?? []).some((mark) => CHIPLESS_MARKS.has(mark.type))) {
      out.push(node);
      return;
    }
    const text = node.text ?? "";
    const start = starts[index]!;
    let at = 0;
    for (const range of found) {
      const from = range.start - start;
      const to = range.end - start;
      if (from < at || to > text.length) continue;
      if (from > at) out.push({ ...node, text: text.slice(at, from) });
      out.push({ type: MENTION_CHIP, attrs: { md: text.slice(from, to) }, ...(node.marks ? { marks: node.marks } : {}) });
      at = to;
    }
    if (at === 0) out.push(node);
    else if (at < text.length) out.push({ ...node, text: text.slice(at) });
  });
  return out;
}

/** A document (markdownToDoc's) with its mentions as chips: paragraphs and headings anywhere, never code blocks or raw Markdown. */
export function chipMentions(doc: RichNode, known: (lower: string) => boolean): RichNode {
  const walk = (node: RichNode): RichNode => {
    if (node.type === "codeBlock" || node.type === "rawMarkdown" || !node.content) return node;
    if (node.type === "paragraph" || node.type === "heading") return { ...node, content: chipInline(node.content, known) };
    return { ...node, content: node.content.map(walk) };
  };
  return walk(doc);
}

