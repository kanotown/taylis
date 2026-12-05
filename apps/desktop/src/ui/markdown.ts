/**
 * Message body format (DATA_MODEL.md "本文の形式"): plain text with mention tokens plus a light
 * markdown subset shared by the three clients. This is a tokenizer, not an HTML renderer: React
 * escapes everything.
 *
 * Inline: **bold** / *bold*, _italic_ (never inside a word, M107), ~~strike~~, `code`, [label](url), bare https?:// links,
 * e-mail addresses (text, never read for emphasis), \_ \* \~ \` \$ escapes, $TeX$ math (apps/shared/math.json),
 * <@user-id>, <@group:group-id> (M12k), <!channel> / <!here>. Blocks: "# " … "#### " headings, ``` fences (optional language),
 * "> " quotes (of paragraphs and lists), "- " / "* " bullets, "1. " numbered items (nested by indenting 2–4 spaces or a tab, three levels;
 * numbering and markers in `listItems`, apps/shared/lists.json), "$$" display math, and (M15g) GFM tables: a "| a | b |" header, a "| --- | :-: |" separator, then "| … |" rows.
 *
 * The canvas dialect (CANVAS.md §4.2, `{ canvas: true }`) adds tasks ("- [ ] item" / "- [x] item", "*" too, two leading
 * spaces nest), images of the canvas ("![alt](attachment:<uuid>)" on a line of its own; other image URLs stay text) and
 * rules ("---" between blank lines). Messages keep showing all of these as text. apps/shared/canvas_markdown.json holds
 * the cases the three clients share. M80: the hidden task markers (` <!--task:<id>-->`, canvasMarkers.ts) are left out
 * in the canvas dialect. M223: a line that is only `[name](attachment:<uuid>)` is a file block (`m223`).
 * M230 (apps/shared/inline-format.json `color`): the canvas dialect's text colours `{red}…{/}` (the one token that holds
 * tokens: its text is read again) and background colours `=={red}…==` (a highlight's `color`).
 */
import { stripTaskMarkers } from "./canvasMarkers";
import { DATE_MENTION_PATTERN, dateReading, parseDateValue } from "./dateMentions";
import { t } from "../i18n";

export type Token =
  | { kind: "text"; text: string }
  | { kind: "bold"; text: string }
  | { kind: "italic"; text: string }
  | { kind: "strike"; text: string }
  /**
   * M156: `==text==`, the canvas dialect's one marker colour (apps/shared/inline-format.json `highlight`). M230: with
   * `color`, a background colour `=={red}text==` (the `color` section).
   */
  | { kind: "highlight"; text: string; color?: TextColor }
  /** M230: a text colour `{red}…{/}` (the canvas dialect), its text read again as inline tokens (the `color` section). */
  | { kind: "color"; color: TextColor; tokens: Token[] }
  | { kind: "code"; text: string }
  | { kind: "codeblock"; text: string; lang?: string | null }
  | { kind: "link"; url: string; label?: string }
  | { kind: "mention"; userId: string }
  | { kind: "mention_group"; groupId: string }
  | { kind: "mention_all"; target: string }
  /** M233: a date mention `<@date:value>` (the canvas dialect; apps/shared/inline-format.json `date_mention`). */
  | { kind: "date"; value: string }
  /** TeX math (apps/shared/math.json): `text` is the formula as written; `display` for `$$…$$` within a line. */
  | { kind: "math"; text: string; display: boolean }
  | { kind: "newline" };

/** `#` … `####` (h4 since 2026-10-16; five or more #s are a paragraph line). */
export type HeadingLevel = 1 | 2 | 3 | 4;

export type Block =
  | { kind: "heading"; level: HeadingLevel; tokens: Token[]; /** canvas: its line in the body */ line?: number }
  | { kind: "paragraph"; lines: Token[][] }
  /** Quoted lines ("> " / ">" stripped) as paragraphs and lists (apps/shared/lists.json `quoted`). */
  | { kind: "quote"; blocks: QuoteBlock[] }
  /** `ordered` / `start`: the first item's (a top-level item of the other kind starts a new list). */
  | { kind: "list"; ordered: boolean; start: number; items: ListItem[] }
  | { kind: "codeblock"; text: string; lang: string | null }
  /** Display math: `$$…$$` on a line (or lines) of its own (apps/shared/math.json). */
  | { kind: "math"; tex: string }
  | { kind: "table"; align: TableAlign[]; header: Token[][]; rows: Token[][][] }
  // The canvas dialect (CANVAS.md §4.2): `line` is the item's line in the body (0-based), which a tick changes.
  | { kind: "task"; items: TaskItem[] }
  /**
   * M156 (canvas_markdown.json `m156`): `width` (10–100, percent of the text column) and `align` from the fragment
   * `#w=60&align=center` after the id; `fragment` is the fragment as written (without `#`; "" for none).
   */
  | { kind: "image"; alt: string; attachmentId: string; line: number; width: number | null; align: ImageAlign | null; fragment: string }
  | { kind: "hr" }
  /** M156: a URL alone in its paragraph, drawn as a link card (M223: an allowed provider's, a click-to-load embed). */
  | { kind: "bookmark"; url: string; line: number }
  /**
   * M223 (canvas_markdown.json `m223`): a line that is only `[name](attachment:<id>)`, a file of the page drawn by its
   * type (a card, a player, a document's first page). `name` is the label as written.
   */
  | { kind: "file"; name: string; attachmentId: string; line: number }
  /** M156: `[[toc]]` on a line of its own: the page's outline. */
  | { kind: "toc"; line: number }
  /**
   * M149 (WIKI.md §22.5, apps/shared/canvas_markdown.json `containers`): `::: callout [icon]` … `:::` and
   * `::: toggle [title]` … `:::`, their content read as the top level (at most two deep); `line` is the opener's.
   */
  | { kind: "callout"; icon: string | null; tone: CalloutTone; /** M156: the colour written (`tone=`), else null */ color: CalloutTone | null; blocks: Block[]; line: number }
  /** M156: `heading` 1–3 for a toggle heading (`::: toggle ## 見出し`), else null. */
  | { kind: "toggle"; title: Token[]; heading: ToggleHeading | null; blocks: Block[]; line: number }
  /** M149: an embedded database `![label](page:<uuid>#view=<view id>)` on a line of its own (no view: the first). */
  | { kind: "embed"; label: string; pageId: string; viewId: string | null; line: number };

/**
 * A callout's tint (apps/shared/canvas_markdown.json `containers.tones`); M156: Notion's palette, written `tone=<name>`
 * after the icon (`m156.tones`).
 */
export type CalloutTone = "gray" | "brown" | "orange" | "yellow" | "green" | "blue" | "purple" | "pink" | "red";

/** M156: the colours a callout may be given, in the menu's order. */
export const CALLOUT_TONES: readonly CalloutTone[] = ["gray", "brown", "orange", "yellow", "green", "blue", "purple", "pink", "red"];

/**
 * M230 (WIKI.md §34.26, apps/shared/inline-format.json `color`): the colours of text and of a text's background, the
 * callouts' nine in the same order.
 */
export type TextColor = CalloutTone;
export const TEXT_COLORS: readonly TextColor[] = CALLOUT_TONES;
const COLOR_NAMES = "gray|brown|orange|yellow|green|blue|purple|pink|red";
/** M230: a text colour's opener `{red}` or its closer `{/}` at the start of a text. */
export const COLOR_SIGN = new RegExp(String.raw`^\{(?:${COLOR_NAMES}|\/)\}`);
/** M230: a background's name at the start of a highlight's text as written, and after it something that is no space. */
const BACKGROUND_NAME = new RegExp(String.raw`^\{(${COLOR_NAMES})\}(?=\S)`, "u");

/** M156: a toggle heading's level. */
export type ToggleHeading = 1 | 2 | 3;

/** M156: an image's alignment (`#align=`). */
export type ImageAlign = "left" | "center" | "right";

const TONES: Record<"yellow" | "red" | "green" | "blue", readonly string[]> = {
  yellow: ["💡", "⚠", "⭐", "🔔", "✨"],
  red: ["❗", "‼", "🚨", "❌", "⛔", "🚫", "🔥"],
  green: ["✅", "✔", "🌱", "👍", "🎉", "⭕"],
  blue: ["ℹ", "📝", "💬", "📌", "❓", "🔍", "📘"],
};

/** The tint of a callout with this icon: the icon without U+FE0F looked up; anything else (and none) is gray. */
export function calloutTone(icon: string | null): CalloutTone {
  if (!icon) return "gray";
  const bare = icon.replace(/️/g, "");
  for (const [tone, icons] of Object.entries(TONES) as Array<[CalloutTone, readonly string[]]>) if (icons.includes(bare)) return tone;
  return "gray";
}

/** M156: a callout opener's rest and its colour word (`💡 tone=blue` → icon 💡, colour blue; an unknown name is dropped). */
export function calloutParts(rest: string): { icon: string | null; color: CalloutTone | null } {
  const trimmed = rest.trim();
  const match = TONE_WORD.exec(trimmed);
  if (!match) return { icon: trimmed || null, color: null };
  const icon = trimmed.slice(0, match.index).trim();
  const name = match[1] as CalloutTone;
  return { icon: icon || null, color: CALLOUT_TONES.includes(name) ? name : null };
}
const TONE_WORD = /(?:^|[ \t]+)tone=([a-z]+)$/;

/** M156: a toggle's title as a toggle heading (`## 見出し` → level 2, 見出し), else as written. */
export function toggleParts(rest: string): { heading: ToggleHeading | null; title: string } {
  const trimmed = rest.trim();
  const match = TOGGLE_HEADING.exec(trimmed);
  return match ? { heading: match[1]!.length as ToggleHeading, title: match[2]! } : { heading: null, title: trimmed };
}
const TOGGLE_HEADING = /^(#{1,3})[ \t]+(\S.*)$/;

/**
 * M156: an image's fragment (`w=60&align=center`): the first piece with each key counts; a width of 10–100 written
 * without a leading zero and left / center / right are read, anything else is ignored.
 */
export function imageFragment(fragment: string): { width: number | null; align: ImageAlign | null } {
  let width: number | null = null;
  let align: ImageAlign | null = null;
  const seen = new Set<string>();
  for (const piece of fragment.split("&")) {
    const at = piece.indexOf("=");
    if (at <= 0) continue;
    const key = piece.slice(0, at);
    if (seen.has(key)) continue;
    seen.add(key);
    const value = piece.slice(at + 1);
    if (key === "w" && /^[1-9][0-9]{0,2}$/.test(value) && Number(value) >= 10 && Number(value) <= 100) width = Number(value);
    else if (key === "align" && (value === "left" || value === "center" || value === "right")) align = value;
  }
  return { width, align };
}

/** M156: the pieces of an image's fragment other than `w` and `align` (kept when the editor writes the image anew). */
export function otherFragmentPieces(fragment: string): string[] {
  return fragment.split("&").filter((piece) => piece !== "" && piece.indexOf("=") > 0 && !/^(?:w|align)=/.test(piece));
}

/** M156: a line that is only a bare URL (spaces and tabs around it): the URL, else null. */
export function loneUrl(line: string): string | null {
  if (!LONE_URL_START.test(line)) return null;
  const trimmed = line.replace(/^[ \t]+|[ \t]+$/g, "");
  const tokens = tokenizeInline(trimmed, true);
  const only = tokens.length === 1 ? tokens[0]! : null;
  return only && only.kind === "link" && only.label === undefined && only.url === trimmed ? trimmed : null;
}
const LONE_URL_START = /^[ \t]*https?:\/\//;

/** M156: `[[toc]]` on a line of its own (lower case, nothing before it). */
export const TOC_LINE = /^\[\[toc\]\][ \t]*$/;

/** M149: a container's opener (`::: callout 💡`, `::: toggle 見出し`) and its close (`:::`). */
export const CONTAINER_OPEN = /^:::[ \t]*(callout|toggle)(?:[ \t]+(.*?))?[ \t]*$/;
export const CONTAINER_CLOSE = /^:::[ \t]*$/;
/** Containers nest at most this deep (a toggle in a callout; WIKI.md §22.5). */
export const CONTAINER_DEPTH = 2;

/** What a quote holds: its lines as paragraphs, and lists drawn as lists (2026-10-08: "> - item" showed the "-"). */
export type QuoteBlock = Extract<Block, { kind: "paragraph" } | { kind: "list" }>;

/** One list item (apps/shared/lists.json): its level (0–2), its kind, its number (0 for a bullet) and the marker drawn. */
export interface ListItem {
  level: number;
  ordered: boolean;
  number: number;
  marker: string;
  tokens: Token[];
}

export interface TaskItem {
  level: number;
  done: boolean;
  tokens: Token[];
  line: number;
}

export interface ParseOptions {
  /** The canvas dialect: tasks, images and rules. */
  canvas?: boolean;
}

/** A task line, as the server counts it (server/app/modules/canvases/service.py TASK_LINE). */
export const TASK_LINE = /^([ \t]*)[-*] \[([ xX])\](?: (.*))?$/;
// M44: an upper-case id too (Swift writes one). M156: a fragment after the id (`#w=60&align=center`).
const IMAGE_LINE = /^!\[([^\]\n]*)\]\(attachment:([0-9a-f-]{36})(?:#([^)\s]*))?\)\s*$/i;
const RULE_LINE = /^-{3,}\s*$/;
const EMBED_LINE = /^!\[([^\]\n]*)\]\(page:([0-9a-fA-F-]{36})(?:#view=([A-Za-z0-9_-]{1,40}))?\)\s*$/;
/** M223: a link to a file of the page alone on its line (the inline link's label and id; spaces and tabs after it). */
export const FILE_LINE = /^\[([^[\]\n]+)\]\(attachment:([0-9a-fA-F-]{36})\)[ \t]*$/;

/** M15g: a column's alignment from its separator cell (":--" left, ":-:" center, "--:" right). */
export type TableAlign = "left" | "center" | "right" | null;

// M107 (apps/shared/inline-format.json): `_` emphasis follows CommonMark's word rule: the closing `_` is not followed by a
// letter, digit or `_` (the lookahead) and the opening one is not preceded by one (checked in `scan`; no lookbehind for
// older WebKit), so snake_case and e-mail addresses stay as they are. `\_` `\*` `\~` `` \` `` are the literal character
// (also inside emphasis). E-mail addresses (and the shrug ¯\_(ツ)_/¯, which keeps its backslash) are text tokens of
// their own, so emphasis and escapes are never read inside them.
// Linear time (2026-11-16, the shared file's `timing`): inside `_…_` an `_` counts only right after a letter or digit
// (snake_case); one after anything else could open emphasis itself, so the search for the closer stops there. The
// server's `(?:\\.|[^\n\\_]|(?<=[^\W_])_)` without a lookbehind: a letter or digit takes the one `_` after it
// (`[\p{L}\p{N}]_?`, after a backslash too), and the alternatives never overlap, so a failed search does not try a
// line two ways. The last group takes a word's underscores (`snake_case_`) as text: they never open emphasis (`scan`
// would refuse them after the match), and without it each one made the engine search to the end of the line again.
// A link's label holds no `[` either (2026-11-16, the same review): each `[` could start a label, so `[a ` repeated made
// every one search to the end of the line (`[a [b](url)` is `[a ` and the link `b`).
const INLINE =
  /(\*\*((?:\\.|[^*\n\\])+?)\*\*)|(``(?!`)(?:[^`\n]|`(?!`))+?``(?!`)|`([^`\n]+)`)|(\*((?:\\.|[^*\n\\])+)\*)|(_(?![\s\u3000_])((?:\\[\p{L}\p{N}]_?|\\(?![\p{L}\p{N}]).|[\p{L}\p{N}]_?|[^\n\\_\p{L}\p{N}])*?(?:\\.|[^\s\u3000_\\]))_(?![\p{L}\p{N}_]))|(~~((?:\\.|[^~\n\\])+)~~)|(\[([^\[\]\n]+)\]\((https?:\/\/[^\s)]+)\))|(<@group:([0-9a-f-]{36})>)|(<@([0-9a-f-]{36})>)|(<!(channel|here)>)|(https?:\/\/[^\s<>　-〿＀-￯]+)|(\\([_*~`$]))|([A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63}){1,8}|¯\\_\(ツ\)_\/¯)|(\$\$((?:\\.|[^$\n\\])+?)\$\$)|(\$(?![\s$])((?:\\.|[^$\n\\])*?(?:\\.|[^\s$\\]))\$(?![0-9A-Za-z]))|([\p{L}\p{N}]_+)/gu;
const WITH_BLOCKS = new RegExp(`(\`\`\`([\\s\\S]*?)\`\`\`)|${INLINE.source}|(\\n)`, "gu");
/**
 * M121 (WIKI.md §2.3): the canvas dialect (canvases and Docs pages) also links `[label](page:<uuid>)` (a Docs page) and
 * `[label](attachment:<uuid>)` (a file of the page). Messages keep showing these as text. Same groups as INLINE.
 */
const LINK_URL = "(https?:\\/\\/[^\\s)]+)\\)";
/**
 * M156 (apps/shared/inline-format.json `highlight`): the canvas dialect also reads `==text==` (groups 29–30, after every
 * other construct, so the leftmost one wins as everywhere) and `\=` as a literal `=`.
 */
const ESCAPE_GROUP = "(\\\\([_*~`$]))";
const HIGHLIGHT = String.raw`(==(?![\s=])((?:\\.|[^=\n\\])*?(?:\\.|[^\s=\\]))==)`;
/**
 * M233 (apps/shared/inline-format.json `date_mention`): the canvas dialect also reads `<@date:…>` (groups 31–32: no other
 * construct starts with `<@date:`, and one that starts first keeps it as text); a value that is not a real date stays
 * text.
 * M230 (apps/shared/inline-format.json `color`): and a text colour `{red}…{/}` (groups 33–35, the last: only it starts
 * with `{`). No opener may stand between the two (an opener could start a span itself, so the search for the closer
 * stops there: linear, and colours never nest); the text between is read again. The unrolled form, as the phones have
 * it. `\{` before a name and `}` or before `/}` is a literal `{` (the escape group, 21–22).
 */
const COLOR = String.raw`(\{(${COLOR_NAMES})\}(?!\{\/\})([^\\\n{]*(?:(?:\\.|\{(?!(?:${COLOR_NAMES}|\/)\}))[^\\\n{]*)*)\{\/\})`;
const CANVAS_ESCAPE = String.raw`(\\([_*~` + "`" + String.raw`$=]|\{(?=(?:${COLOR_NAMES}|\/)\})))`;
const INLINE_CANVAS = new RegExp(`${INLINE.source.replace(LINK_URL, "(https?:\\/\\/[^\\s)]+|(?:page|attachment):[0-9a-fA-F-]{36})\\)").replace(ESCAPE_GROUP, CANVAS_ESCAPE)}|${HIGHLIGHT}|${DATE_MENTION_PATTERN}|${COLOR}`, "gu");
const WORD_BEFORE = /[\p{L}\p{N}_]$/u;

/**
 * 2026-11-05 (apps/shared/inline-format.json): what of a bare URL match is the URL. The match already stops at a space,
 * `<` `>` and the full-width / CJK marks (「」（）、。！？: Japanese puts them right after a URL); here a link to one of
 * the server's things (`/m/` `/c/` `/p/` `/e/` `/d/` `/eq/` and a UUID) ends with its UUID unless `/` `?` `#` follows
 * (`…/m/<id>を見て`), and closing punctuation (`.` `,` `)` without its `(` …) goes back to the text. Before, those
 * stayed in the URL, so a message link was not recognised as one and opened in the browser (user report 2026-11-05).
 */
export function bareUrl(match: string): string {
  const own = OWN_LINK.exec(match);
  if (own) return own[1]!;
  let url = match;
  for (;;) {
    const last = url[url.length - 1];
    if (last !== undefined && CLOSING.includes(last)) url = url.slice(0, -1);
    else if (last === ")" && count(url, ")") > count(url, "(")) url = url.slice(0, -1);
    else if (last === "]" && count(url, "]") > count(url, "[")) url = url.slice(0, -1);
    else return url;
  }
}
/** The bare URLs of plain text as the renderer finds them (bareUrl's extent): where each starts and the URL. */
export function bareUrlsIn(text: string): Array<{ index: number; url: string }> {
  const found: Array<{ index: number; url: string }> = [];
  const pattern = /https?:\/\/[^\s<>　-〿＀-￯]+/gu;
  for (let match = pattern.exec(text); match !== null; match = pattern.exec(text)) {
    const url = bareUrl(match[0]);
    found.push({ index: match.index, url });
    pattern.lastIndex = match.index + url.length;
  }
  return found;
}
const OWN_LINK = /^(https?:\/\/\S*?\/(?:m|c|p|e|d|eq)\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})(?![/?#])/i;
const CLOSING = ".,:;!?'\"…";
const count = (text: string, char: string) => text.split(char).length - 1;

/**
 * TeX math (apps/shared/math.json, DATA_MODEL.md 「本文の形式」). Inline `$…$` as Pandoc reads it: the opening `$` is
 * followed by a non-space, the closing one preceded by a non-space and not followed by a digit (nor an ASCII letter, so
 * `$HOME and $PATH` stays text), so prices ($5 and $10) are not math. `$$…$$` within a line is math too; on a line (or
 * lines, no blank line between) of its own it is a display block (`mathBlockAt`). `\$` is a dollar; code spans, code
 * blocks and URLs are never read for math; an unmatched `$` stays as it is. A formula longer than this stays text.
 */
export const MATH_MAX_LENGTH = 2000;

/** Display math starting at `lines[index]`: its formula and its last line, or null when the line opens none. */
export function mathBlockAt(lines: readonly string[], index: number): { tex: string; end: number } | null {
  const first = (lines[index] ?? "").trim();
  if (!first.startsWith("$$")) return null;
  const done = (tex: string, end: number) => {
    const trimmed = tex.trim();
    return trimmed === "" || trimmed.length > MATH_MAX_LENGTH ? null : { tex: trimmed, end };
  };
  if (first.length >= 4 && first.endsWith("$$")) {
    const tex = first.slice(2, -2);
    return tex.includes("$$") ? null : done(tex, index);
  }
  const head = first.slice(2);
  if (head.includes("$$")) return null;
  for (let k = index + 1; k < lines.length; k++) {
    const line = lines[k] ?? "";
    const trimmed = line.trim();
    if (trimmed === "") return null; // a blank line ends the search: the $$ was not math
    if (!trimmed.includes("$$")) continue;
    const tail = trimmed.slice(0, -2);
    if (!trimmed.endsWith("$$") || tail.includes("$$")) return null;
    return done([head, ...lines.slice(index + 1, k), tail].join("\n"), k);
  }
  return null;
}
const ESCAPED = /\\([_*~`$])/g;
/** M156: the canvas dialect's escapes (`\=` too; M230: `\{` before a colour's name and `}` or before `/}`). */
const ESCAPED_CANVAS = new RegExp(String.raw`\\([_*~` + "`" + String.raw`$=]|\{(?=(?:${COLOR_NAMES}|\/)\}))`, "g");

/** Whole-body tokens (inline markup, fenced code and newlines); kept for highlighting and old callers. */
export function tokenize(body: string): Token[] {
  return scan(body, new RegExp(WITH_BLOCKS.source, "gu"), true);
}

/** Inline tokens of one line (no fences, no newlines). */
export function tokenizeInline(line: string, canvas = false): Token[] {
  return scan(line, new RegExp((canvas ? INLINE_CANVAS : INLINE).source, "gu"), false, canvas);
}

function scan(body: string, pattern: RegExp, withBlocks: boolean, canvas = false): Token[] {
  const tokens: Token[] = [];
  const text = (value: string) => {
    if (value === "") return;
    const previous = tokens[tokens.length - 1];
    if (previous?.kind === "text") previous.text += value;
    else tokens.push({ kind: "text", text: value });
  };
  const unescape = (value: string) => value.replace(canvas ? ESCAPED_CANVAS : ESCAPED, "$1");
  let last = 0;
  pattern.lastIndex = 0;
  for (let match = pattern.exec(body); match !== null; match = pattern.exec(body)) {
    const index = match.index;
    // The fence groups exist only in WITH_BLOCKS; shift the inline group indices accordingly.
    const groups = match;
    const g = (n: number) => groups[withBlocks ? n + 2 : n];
    if (g(7) !== undefined && WORD_BEFORE.test(body.slice(Math.max(0, index - 2), index))) {
      // An underscore inside a word never opens emphasis: it stays text and the scan goes on after it.
      pattern.lastIndex = index + 1;
      continue;
    }
    text(body.slice(last, index));
    if (withBlocks && match[1] !== undefined) {
      const fenced = splitFence(match[2] ?? "");
      tokens.push({ kind: "codeblock", text: fenced.text, lang: fenced.lang });
    } else if (g(1) !== undefined) tokens.push({ kind: "bold", text: unescape(g(2) ?? "") });
    else if (g(3) !== undefined) tokens.push({ kind: "code", text: codeSpan(g(3) ?? "", g(4)) });
    else if (g(5) !== undefined) tokens.push({ kind: "bold", text: unescape(g(6) ?? "") });
    else if (g(7) !== undefined) tokens.push({ kind: "italic", text: unescape(g(8) ?? "") });
    else if (g(9) !== undefined) tokens.push({ kind: "strike", text: unescape(g(10) ?? "") });
    else if (g(11) !== undefined) tokens.push({ kind: "link", url: g(13) ?? "", label: g(12) ?? "" });
    else if (g(14) !== undefined) tokens.push({ kind: "mention_group", groupId: g(15) ?? "" });
    else if (g(16) !== undefined) tokens.push({ kind: "mention", userId: g(17) ?? "" });
    else if (g(18) !== undefined) tokens.push({ kind: "mention_all", target: g(19) ?? "" });
    else if (g(20) !== undefined) {
      // A bare URL leaves its closing marks to the text, which is read again after it (bareUrl).
      const url = bareUrl(g(20) ?? "");
      tokens.push({ kind: "link", url });
      if (url.length < match[0].length) {
        last = index + url.length;
        pattern.lastIndex = last;
        continue;
      }
    }
    else if (g(21) !== undefined) text(g(22) ?? "");
    else if (g(23) !== undefined) text(g(23) ?? "");
    else if (g(24) !== undefined || g(26) !== undefined) {
      // TeX math: too long or blank, it stays the text it was.
      const tex = g(24) !== undefined ? (g(25) ?? "") : (g(27) ?? "");
      if (tex.length > MATH_MAX_LENGTH || tex.trim() === "") text(match[0]);
      else tokens.push({ kind: "math", text: tex, display: g(24) !== undefined });
    } else if (g(28) !== undefined) text(g(28) ?? ""); // a word's underscores: never an opener (INLINE's comment)
    else if (canvas && g(29) !== undefined) {
      // M230: `=={red}text==` is a background colour (a known name, then no space); else the marker on the text.
      const raw = g(30) ?? "";
      const named = BACKGROUND_NAME.exec(raw);
      if (named) tokens.push({ kind: "highlight", text: unescape(raw.slice(named[0].length)), color: named[1] as TextColor });
      else tokens.push({ kind: "highlight", text: unescape(raw) });
    }
    else if (canvas && g(31) !== undefined) {
      const value = g(32) ?? "";
      if (parseDateValue(value)) tokens.push({ kind: "date", value });
      else text(match[0]);
    }
    // M230: a text colour, its text read again (it holds no opener, so this goes one level down at most).
    else if (canvas && g(33) !== undefined) tokens.push({ kind: "color", color: (g(34) ?? "gray") as TextColor, tokens: tokenizeInline(g(35) ?? "", true) });
    else tokens.push({ kind: "newline" });
    last = index + match[0].length;
  }
  text(body.slice(last));
  return tokens;
}

/** A piece of an emphasis' text (emphasisPieces): text or a mention. */
export type EmphasisPiece = Extract<Token, { kind: "text" | "mention" | "mention_group" | "mention_all" }>;

/** The tokenizer's mention patterns (INLINE's `<@group:…>`, `<@…>`, `<!channel>` / `<!here>`, in its order). */
const MENTION_TOKEN = /<@group:([0-9a-f-]{36})>|<@([0-9a-f-]{36})>|<!(channel|here)>/g;

/**
 * M188 (apps/shared/inline-format.json `emphasis_mentions`): the text of a bold, italic or strike token as text and
 * mention pieces, so that a mention in emphasis (`**確認 <@id>**`) is drawn as the mention, in the emphasis' style,
 * rather than as the raw `<@…>`. Emphasis still holds plain text (it does not nest): only mentions are read in it.
 */
export function emphasisPieces(text: string): EmphasisPiece[] {
  const pieces: EmphasisPiece[] = [];
  let last = 0;
  for (const match of text.matchAll(MENTION_TOKEN)) {
    if (match.index > last) pieces.push({ kind: "text", text: text.slice(last, match.index) });
    if (match[1] !== undefined) pieces.push({ kind: "mention_group", groupId: match[1] });
    else if (match[2] !== undefined) pieces.push({ kind: "mention", userId: match[2] });
    else pieces.push({ kind: "mention_all", target: match[3] ?? "" });
    last = match.index + match[0].length;
  }
  if (last < text.length || pieces.length === 0) pieces.push({ kind: "text", text: text.slice(last) });
  return pieces;
}

/**
 * The text of an inline code span (apps/shared/inline-format.json): `single` is the text between single backticks;
 * otherwise `whole` is a ``double`` span, which may hold a backtick, and loses one space at each end when it has one at
 * both (CommonMark: "`` ` ``" is a backtick).
 */
function codeSpan(whole: string, single: string | undefined): string {
  if (single !== undefined) return straightQuotes(single);
  const inner = whole.slice(2, -2);
  const trimmed = inner.length >= 2 && inner.startsWith(" ") && inner.endsWith(" ") && inner.trim() !== "" ? inner.slice(1, -1) : inner;
  return straightQuotes(trimmed);
}

/**
 * Code shows the quotes a keyboard curled back straight (2026-10-06): iOS's smart punctuation and the Japanese keyboards
 * turn ' and " into ‘ ’ “ ”, so `it's` arrived as `it’s` (apps/shared/inline-format.json, code_blocks too).
 */
export function straightQuotes(text: string): string {
  return /[‘’“”]/.test(text) ? text.replace(/[‘’]/g, "'").replace(/[“”]/g, '"') : text;
}

/** "lang\ncode" → language tag and code; a fence without a language keeps the whole text. */
function splitFence(raw: string): { text: string; lang: string | null } {
  const match = /^([A-Za-z0-9_+#.-]{1,20})?\n([\s\S]*)$/.exec(raw);
  if (match && match[1] !== undefined) return { lang: match[1].toLowerCase(), text: straightQuotes((match[2] ?? "").replace(/\n$/, "")) };
  return { lang: null, text: straightQuotes(raw.replace(/^\n|\n$/g, "")) };
}

const BULLET = /^(\s*)[-*•]\s+(.*)$/;
const NUMBERED = /^(\s*)(\d{1,3})\.\s+(.*)$/;
const QUOTE = /^>\s?(.*)$/;
const TABLE_SEPARATOR = /^[ \t]*\|?[ \t]*:?-+:?[ \t]*(?:\|[ \t]*:?-+:?[ \t]*)*\|?[ \t]*$/;

/** M15g: the cells of a table row; "\|" is a literal pipe, outer pipes are optional. */
export function splitTableRow(line: string): string[] {
  let text = line.trim();
  if (text.startsWith("|")) text = text.slice(1);
  if (text.endsWith("|") && !text.endsWith("\\|")) text = text.slice(0, -1);
  const cells: string[] = [];
  let current = "";
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    if (ch === "\\" && text[i + 1] === "|") {
      current += "|";
      i++;
    } else if (ch === "|") {
      cells.push(current.trim());
      current = "";
    } else {
      current += ch;
    }
  }
  cells.push(current.trim());
  return cells;
}

function tableAlign(cell: string): TableAlign {
  const left = cell.startsWith(":");
  const right = cell.endsWith(":");
  return left && right ? "center" : right ? "right" : left ? "left" : null;
}
const HEADING = /^(#{1,4})\s+(\S.*)$/;

/** Block structure for rendering: paragraphs, quotes, lists and fenced code, in order. */
export function parseBlocks(body: string, options: ParseOptions = {}): Block[] {
  return parseBlocksWithLines(body, options).blocks;
}

/** The lines of the body a block came from: `from` (0-based) up to, not including, `to`. */
export interface BlockLines {
  from: number;
  to: number;
}

/**
 * M150: the source lines of a container's blocks (`containerLines.get(callout)[k]` belongs to `callout.blocks[k]`,
 * lines of the whole body), for the page editor's source map (ui/pageMarkdown.ts).
 */
export const containerLines = new WeakMap<Block, BlockLines[]>();

/**
 * parseBlocks with each block's source lines beside it (`lines[k]` belongs to `blocks[k]`): the canvas editor's
 * scroll sync (ui/canvasScrollSync.ts) matches the preview's blocks to the editor's lines with them. Every line of the
 * body is in exactly one block, in order.
 */
export function parseBlocksWithLines(body: string, options: ParseOptions = {}): { blocks: Block[]; lines: BlockLines[] } {
  const canvas = options.canvas === true;
  // M80 (CANVAS.md §22): a canvas's hidden task markers are never shown (each line keeps its place).
  const lines = body.replace(/\r\n?/g, "\n").split("\n").map((line) => (canvas ? stripTaskMarkers(line) : line));
  return readBlocks(lines, 0, 0, canvas);
}

/**
 * The blocks of `lines` from `begin` to their end. M149: a container's content is read by the same function over the
 * lines up to its close (so nothing inside looks past it), from the line after its opener: every `line` stays the
 * line in the whole body. `depth`: the containers around these lines.
 */
function readBlocks(lines: readonly string[], begin: number, depth: number, canvas: boolean): { blocks: Block[]; lines: BlockLines[] } {
  const blocks: Block[] = [];
  const ranges: BlockLines[] = [];
  const inl = (text: string) => tokenizeInline(text, canvas);
  let i = begin;
  let start = begin;
  /** A block from `from` (the line the construct began on, by default) to the current line. */
  const push = (block: Block, from = start) => {
    blocks.push(block);
    ranges.push({ from, to: i });
  };
  const blank = (index: number) => index < 0 || index >= lines.length || (lines[index] ?? "").trim() === "";
  const isTask = (index: number) => canvas && TASK_LINE.test(lines[index] ?? "");
  const isImage = (index: number) => canvas && IMAGE_LINE.test(lines[index] ?? "");
  const isFile = (index: number) => canvas && FILE_LINE.test(lines[index] ?? "");
  const isRule = (index: number) => canvas && RULE_LINE.test(lines[index] ?? "") && blank(index - 1) && blank(index + 1);
  const FENCE = /^```([A-Za-z0-9_+#.-]{0,20})\s*$/;
  // A fence opens a code block only when a closing ``` line follows; otherwise it is ordinary text.
  const fenceCloseAfter = (index: number) => lines.findIndex((l, k) => k > index && /^```\s*$/.test(l));
  const opensFence = (index: number) => FENCE.test(lines[index] ?? "") && fenceCloseAfter(index) !== -1;
  // M15g: a header row with a pipe, directly followed by a separator with as many cells.
  const opensTable = (index: number) => {
    const header = lines[index] ?? "";
    const separator = lines[index + 1] ?? "";
    return header.includes("|") && TABLE_SEPARATOR.test(separator) && splitTableRow(header).length === splitTableRow(separator).length;
  };
  const isEmbed = (index: number) => canvas && EMBED_LINE.test(lines[index] ?? "");
  const isToc = (index: number) => canvas && TOC_LINE.test(lines[index] ?? "");
  // M149: a container's close, counting the openers and closes below it and skipping fenced code (-1: none).
  const containerCloseAfter = (index: number) => {
    let open = 1;
    for (let k = index + 1; k < lines.length; k++) {
      if (opensFence(k)) {
        k = fenceCloseAfter(k);
        continue;
      }
      const line = lines[k] ?? "";
      if (CONTAINER_OPEN.test(line)) open++;
      else if (CONTAINER_CLOSE.test(line) && --open === 0) return k;
    }
    return -1;
  };
  const opensContainer = (index: number) => canvas && depth < CONTAINER_DEPTH && CONTAINER_OPEN.test(lines[index] ?? "") && containerCloseAfter(index) !== -1;
  while (i < lines.length) {
    start = i;
    const line = lines[i] ?? "";
    if (opensFence(i)) {
      const fence = FENCE.exec(line);
      const close = fenceCloseAfter(i);
      i = close + 1;
      push({ kind: "codeblock", text: straightQuotes(lines.slice(start + 1, close).join("\n")), lang:fence?.[1] ? fence[1].toLowerCase() : null });
      continue;
    }
    if (opensContainer(i)) {
      const open = CONTAINER_OPEN.exec(line)!;
      const close = containerCloseAfter(i);
      const read = readBlocks(lines.slice(0, close), i + 1, depth + 1, canvas);
      const inner = read.blocks;
      const rest = open[2] ?? "";
      i = close + 1;
      let block: Block;
      if (open[1] === "callout") {
        // M156: `tone=<name>` after the icon is the callout's colour.
        const { icon, color } = calloutParts(rest);
        block = { kind: "callout", icon, tone: color ?? calloutTone(icon), color, blocks: inner, line: start };
      } else {
        // M156: `::: toggle ## 見出し` is a toggle heading.
        const { heading, title } = toggleParts(rest);
        block = { kind: "toggle", title: inl(title), heading, blocks: inner, line: start };
      }
      containerLines.set(block, read.lines);
      push(block);
      continue;
    }
    if (isToc(i)) {
      i++;
      push({ kind: "toc", line: start });
      continue;
    }
    if (isEmbed(i)) {
      const m = EMBED_LINE.exec(line)!;
      i++;
      push({ kind: "embed", label: m[1] ?? "", pageId: (m[2] ?? "").toLowerCase(), viewId: m[3] ?? null, line: start });
      continue;
    }
    const math = mathBlockAt(lines, i);
    if (math) {
      i = math.end + 1;
      push({ kind: "math", tex: math.tex });
      continue;
    }
    const heading = HEADING.exec(line);
    if (heading) {
      i++;
      push({ kind: "heading", level: (heading[1] ?? "#").length as HeadingLevel, tokens: inl(heading[2] ?? ""), ...(canvas ? { line: start } : {}) });
      continue;
    }
    if (isTask(i)) {
      const items: TaskItem[] = [];
      while (i < lines.length && isTask(i)) {
        const m = TASK_LINE.exec(lines[i] ?? "")!;
        const indent = (m[1] ?? "").replace(/\t/g, "  ").length;
        items.push({ level: indent >= 2 ? 1 : 0, done: m[2] !== " ", tokens: inl(m[3] ?? ""), line: i });
        i++;
      }
      push({ kind: "task", items });
      continue;
    }
    if (isImage(i)) {
      const m = IMAGE_LINE.exec(line)!;
      i++;
      const fragment = m[3] ?? "";
      push({ kind: "image", alt: m[1] ?? "", attachmentId: (m[2] ?? "").toLowerCase(), line: start, ...imageFragment(fragment), fragment });
      continue;
    }
    if (isFile(i)) {
      const m = FILE_LINE.exec(line)!;
      i++;
      push({ kind: "file", name: m[1] ?? "", attachmentId: (m[2] ?? "").toLowerCase(), line: start });
      continue;
    }
    if (isRule(i)) {
      i++;
      push({ kind: "hr" });
      continue;
    }
    const quote = QUOTE.exec(line);
    if (quote) {
      const quoted: string[] = [];
      while (i < lines.length) {
        const q = QUOTE.exec(lines[i] ?? "");
        if (!q) break; // a line without ">" ends the quote (no lazy continuation: a reply often follows a quote)
        quoted.push(q[1] ?? "");
        i++;
      }
      push({ kind: "quote", blocks: quoteBlocks(quoted, canvas) });
      continue;
    }
    if (opensTable(i)) {
      const header = splitTableRow(line);
      const align = splitTableRow(lines[i + 1] ?? "").map(tableAlign);
      const rows: Token[][][] = [];
      i += 2;
      while (i < lines.length && (lines[i] ?? "").includes("|") && (lines[i] ?? "").trim() !== "") {
        const cells = splitTableRow(lines[i] ?? "");
        rows.push(header.map((_, c) => inl(cells[c] ?? ""))); // short rows pad, long rows are cut (GFM)
        i++;
      }
      push({ kind: "table", align, header: header.map((cell) => inl(cell)), rows });
      continue;
    }
    if (listLine(line)) {
      const rows: ListLine[] = [];
      while (i < lines.length && !isTask(i)) {
        const row = listLine(lines[i] ?? "");
        if (!row) break;
        rows.push(row);
        i++;
      }
      for (const run of listBlocks(rows, canvas)) {
        blocks.push(run.block);
        ranges.push({ from: start + run.from, to: start + run.to }); // one item per line
      }
      continue;
    }
    // Paragraph: consecutive ordinary lines (blank lines stay as empty lines inside it).
    while (i < lines.length) {
      const current = lines[i] ?? "";
      if (i > start && (opensFence(i) || opensTable(i) || HEADING.test(current) || QUOTE.test(current) || BULLET.test(current) || NUMBERED.test(current) || isImage(i) || isFile(i) || isEmbed(i) || isToc(i) || opensContainer(i) || isRule(i) || mathBlockAt(lines, i))) break;
      i++;
    }
    // M156: a URL alone in its paragraph (blank lines or the paragraph's ends around it) is a bookmark: the paragraph is
    // split around it, as around a rule.
    const end = i;
    let from = start;
    for (let k = start; k < end && canvas; k++) {
      if ((k > start && !blank(k - 1)) || (k < end - 1 && !blank(k + 1))) continue;
      const url = loneUrl(lines[k] ?? "");
      if (url === null) continue;
      if (k > from) {
        blocks.push({ kind: "paragraph", lines: lines.slice(from, k).map(inl) });
        ranges.push({ from, to: k });
      }
      blocks.push({ kind: "bookmark", url, line: k });
      ranges.push({ from: k, to: k + 1 });
      from = k + 1;
    }
    if (from < end) {
      blocks.push({ kind: "paragraph", lines: lines.slice(from, end).map(inl) });
      ranges.push({ from, to: end });
    }
  }
  return { blocks, lines: ranges };
}

type ListBlock = Extract<Block, { kind: "list" }>;

/** List lines as list blocks (`from` / `to`: their rows): a top-level item of the other kind starts a new list (as in CommonMark). */
function listBlocks(rows: readonly ListLine[], canvas: boolean): Array<{ block: ListBlock; from: number; to: number }> {
  const items = listItems(rows, canvas);
  const out: Array<{ block: ListBlock; from: number; to: number }> = [];
  let from = 0;
  for (let k = 1; k <= items.length; k++) {
    if (k < items.length && !(items[k]!.level === 0 && items[k]!.ordered !== items[from]!.ordered)) continue;
    const run = items.slice(from, k);
    out.push({ block: { kind: "list", ordered: run[0]!.ordered, start: run[0]!.ordered ? run[0]!.number : 1, items: run }, from, to: k });
    from = k;
  }
  return out;
}

/**
 * A quote's lines (its ">" and one space stripped) as paragraphs and lists, read as at the top level: a run of list
 * lines is a list (nested by indent, numbered, the other kind a new list); any other line, a blank one too, is a
 * paragraph line (apps/shared/lists.json `quoted`, the same in the three clients).
 */
function quoteBlocks(quoted: readonly string[], canvas: boolean): QuoteBlock[] {
  const out: QuoteBlock[] = [];
  let i = 0;
  while (i < quoted.length) {
    const rows: ListLine[] = [];
    for (let row = listLine(quoted[i] ?? ""); row && i < quoted.length; row = listLine(quoted[i] ?? "")) {
      rows.push(row);
      i++;
    }
    if (rows.length > 0) {
      out.push(...listBlocks(rows, canvas).map((run) => run.block));
      continue;
    }
    const paragraph: Token[][] = [];
    while (i < quoted.length && (paragraph.length === 0 || !listLine(quoted[i] ?? ""))) {
      paragraph.push(tokenizeInline(quoted[i] ?? "", canvas));
      i++;
    }
    out.push({ kind: "paragraph", lines: paragraph });
  }
  return out;
}

/** A list line: its indent (a tab is 4 columns), its kind, the number written ("3." → 3) and its text. */
interface ListLine {
  indent: number;
  ordered: boolean;
  written: number;
  text: string;
}

function listLine(line: string): ListLine | null {
  const numbered = NUMBERED.exec(line);
  if (numbered) return { indent: indentWidth(numbered[1] ?? ""), ordered: true, written: Number(numbered[2]), text: numbered[3] ?? "" };
  const bullet = BULLET.exec(line);
  if (bullet) return { indent: indentWidth(bullet[1] ?? ""), ordered: false, written: 0, text: bullet[2] ?? "" };
  return null;
}

const indentWidth = (indent: string) => indent.replace(/\t/g, "    ").length;

/** Three levels: 1. a. i. for numbers, • ◦ ▪ for bullets (apps/shared/lists.json). */
export const LIST_LEVELS = 3;

/**
 * Levels, numbers and markers of consecutive list lines (apps/shared/lists.json, the same in the three clients). An item
 * indented 2 or more columns past the one before nests one level deeper (2–4 spaces or a tab, at most three levels); a
 * smaller indent goes back to the level it matches. Each run of items at one level under one parent is a list of its
 * own: it starts at the number its first item is written with ("3." starts at 3) and counts on from there whatever the
 * others say ("1. 1. 1." is 1, 2, 3); a run of the other kind (bullets among numbers) starts again. Level 1 numbers are
 * 1. 2. 3., level 2 a. b. c., level 3 i. ii. iii.; bullets • ◦ ▪.
 */
function listItems(rows: readonly ListLine[], canvas = false): ListItem[] {
  const indents: number[] = [];
  const counters: Array<{ ordered: boolean; next: number } | undefined> = [];
  return rows.map((row) => {
    if (indents.length === 0) indents.push(row.indent);
    else {
      while (indents.length > 1 && row.indent < indents[indents.length - 1]!) indents.pop();
      if (row.indent >= indents[indents.length - 1]! + 2 && indents.length < LIST_LEVELS) indents.push(row.indent);
    }
    const level = indents.length - 1;
    counters.length = level + 1; // the lists deeper than this item end here
    const counter = counters[level];
    const number = !row.ordered ? 0 : counter?.ordered ? counter.next : row.written;
    counters[level] = { ordered: row.ordered, next: number + 1 };
    return { level, ordered: row.ordered, number, marker: listMarker(row.ordered, level, number), tokens: tokenizeInline(row.text, canvas) };
  });
}

/** "1." / "a." / "i." by level (a number below 1 stays decimal, as CSS does), "•" / "◦" / "▪" for bullets. */
export function listMarker(ordered: boolean, level: number, number: number): string {
  if (!ordered) return ["•", "◦", "▪"][Math.min(level, 2)]!;
  if (level === 1 && number >= 1) return `${alpha(number)}.`;
  if (level >= 2 && number >= 1 && number < 4000) return `${roman(number)}.`;
  return `${number}.`;
}

/** 1 → a, 26 → z, 27 → aa (CSS lower-alpha). */
function alpha(n: number): string {
  let out = "";
  for (let k = n; k > 0; k = Math.floor((k - 1) / 26)) out = String.fromCharCode(97 + ((k - 1) % 26)) + out;
  return out;
}

/** 4 → iv (CSS lower-roman). */
function roman(n: number): string {
  const table: Array<[number, string]> = [[1000, "m"], [900, "cm"], [500, "d"], [400, "cd"], [100, "c"], [90, "xc"], [50, "l"], [40, "xl"], [10, "x"], [9, "ix"], [5, "v"], [4, "iv"], [1, "i"]];
  let out = "";
  let k = n;
  for (const [value, letters] of table) for (; k >= value; k -= value) out += letters;
  return out;
}

/** How a paragraph block is drawn (apps/shared/body-paragraphs.json, the same in the three clients). */
export interface ParagraphLayout {
  /** Blank lines before / after it: a paragraph gap there, separating it from the block before / after. */
  gapBefore: boolean;
  gapAfter: boolean;
  /** The runs of lines between blank lines; empty when the paragraph is only blank lines (then it is one gap). */
  groups: Token[][][];
}

/**
 * 2026-10-05: one newline is a line break; one or more blank lines are a paragraph gap (about 0.4 of a line) rather
 * than empty lines, several blank lines collapsing into one gap (as in Slack and markdown). A line of spaces is blank.
 */
export function paragraphLayout(lines: Token[][]): ParagraphLayout {
  const blank = (tokens: Token[]) => tokens.every((token) => token.kind === "text" && token.text.trim() === "");
  const groups: Token[][][] = [];
  let current: Token[][] = [];
  for (const row of lines) {
    if (blank(row)) {
      if (current.length > 0) groups.push(current);
      current = [];
    } else current.push(row);
  }
  if (current.length > 0) groups.push(current);
  if (groups.length === 0) return { gapBefore: false, gapAfter: false, groups };
  return { gapBefore: blank(lines[0]!), gapAfter: blank(lines[lines.length - 1]!), groups };
}

/** One-line plain text for notifications and previews: markers removed, newlines collapsed. */
export function plainText(body: string, maxLength = 200): string {
  const text = body
    .replace(/^```[A-Za-z0-9_+#.-]*\s*$/gm, "")
    .replace(/^[ \t]*\|?[ \t]*:?-+:?[ \t]*(?:\|[ \t]*:?-+:?[ \t]*)*\|?[ \t]*$/gm, "") // M15g: table separators
    .replace(/^[ \t]*\|(.*)\|[ \t]*$/gm, (_, inner: string) => inner.split("|").map((cell) => cell.trim()).join(" "))
    .replace(/^(#{1,4})\s+/gm, "")
    .replace(/^>\s?/gm, "")
    .replace(/^\s*(?:[-*•]|\d{1,3}\.)\s+/gm, "")
    // M107: the inline markers are those the tokenizer reads (apps/shared/inline-format.json), not patterns of their own.
    .split("\n")
    .map((line) => tokenizeInline(line).map(inlineText).join(""))
    .join("\n")
    .replace(/\s*\n+\s*/g, " ")
    .trim();
  return text.length > maxLength ? text.slice(0, maxLength - 1) + "…" : text;
}

/** What a reader sees of an inline token as text; mention tokens stay as they are (callers name them first). */
function inlineText(token: Token): string {
  switch (token.kind) {
    case "link":
      return token.label || token.url;
    case "mention":
      return `<@${token.userId}>`;
    case "mention_group":
      return `<@group:${token.groupId}>`;
    case "mention_all":
      return `<!${token.target}>`;
    case "date":
      return dateReading(token.value) ?? `<@date:${token.value}>`;
    case "color":
      return token.tokens.map(inlineText).join(""); // M230: a text colour reads as its text
    case "newline":
      return "\n";
    case "math":
      return token.display ? `$$${token.text}$$` : `$${token.text}$`; // the source as written (apps/shared/math.json)
    default:
      return token.text;
  }
}

/**
 * What a message without text sent, for notifications and one-line excerpts (tester, 2026-09-30: 「画像を送信」 rather
 * than 「新しいメッセージ」). The server's push and the phones use the same words. "" without attachments.
 */
export function attachmentText(attachments: ReadonlyArray<{ content_type: string }> | undefined): string {
  const n = attachments?.length ?? 0;
  if (!attachments || n === 0) return "";
  if (attachments.every((a) => a.content_type.startsWith("image/"))) return n === 1 ? t("sent.image") : t("sent.images", { count: n });
  if (attachments.every((a) => a.content_type.startsWith("video/"))) return n === 1 ? t("sent.video") : t("sent.videos", { count: n });
  return n === 1 ? t("sent.file") : t("sent.files", { count: n });
}
