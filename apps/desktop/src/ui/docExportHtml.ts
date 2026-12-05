/**
 * M234 (WIKI.md §34.3-15, §34.23): a Docs page — optionally with the pages below it — as one document of its own, for
 * 「書き出し → PDF（印刷）」 and 「書き出し → HTML」. This is the reader's drawing (CanvasBody: every block of the canvas
 * dialect, markdown.ts) written as static markup: no app chrome (no handles, buttons, comment marks, presence), toggles
 * open, embeds as their link, an embedded database as a table of its current rows, the cover and the title on top, the
 * page's font and small text (M157) kept, light colours always. Everything here is pure: what the server says is
 * gathered first (docExportCollect.ts) into an ExportBundle, and the same bundle draws the print view (inside the app,
 * window.print()) and the HTML file. The file is self-contained: its CSS inline, its pictures data URIs, no script, and
 * a CSP that lets nothing load from anywhere.
 *
 * Every text is escaped; a link becomes `<a href>` only for http(s) and mailto (anything else is its text).
 */
import type { CustomEmojiOut, PageFont, PageItem } from "../api/types";
import { getLocale, intlLocale, t } from "../i18n";
import { formatSize } from "./attachmentLayout";
import { outline, type OutlineEntry } from "./canvasText";
import { codeLanguageLabel } from "./codeLanguages";
import { dateTitle, localZone } from "./dateMentions";
import { splitCustomEmoji } from "./customEmoji";
import { replaceShortcodes } from "./emoji";
import { embedFor, providerName } from "./embeds";
import { hostOf } from "./LinkPreviewCard";
import { type Block, CALLOUT_TONES, emphasisPieces, type EmphasisPiece, paragraphLayout, parseBlocks, type Token } from "./markdown";
import { type ListGroup, listGroups } from "./MessageBody";
import { attachmentRefId, pageLink, pageRefId, parsePageLink, parsePermalink } from "./permalink";
import { colorRules, colorTokens } from "./textColors";
import { textEmojiColors } from "./textEmoji";

type Katex = typeof import("katex").default;

/** What a file or picture of a page became in the export. */
export type ExportFile =
  /** A picture drawn from `src` (a data URI in the file, an object URL while printing). */
  | { state: "inline"; filename: string; contentType: string; size: number; src: string }
  /** A file shown as a card (not a picture, or a picture left out: larger than the export takes, or not fetched). */
  | { state: "card"; filename: string; contentType: string; size: number; reason: "file" | "too_large" | "failed" }
  /** One that cannot be read (gone, another page's, no access). */
  | { state: "unavailable" };

/** An embedded database (or a database page) as a table of its current rows. */
export interface ExportTable {
  /** The database's page (its title and icon from `pageRefs`). */
  databaseId: string;
  viewName: string | null;
  columns: string[];
  rows: string[][];
  /** The rows in the view (more than `rows` when cut). */
  total: number;
}

export type PageKind = PageItem["kind"];

export interface ExportPage {
  id: string;
  parentId: string | null;
  kind: PageKind;
  title: string;
  icon: string | null;
  body: string;
  coverId: string | null;
  /** M157: the cover's vertical position (CSS object-position's y, 0 … 100). */
  coverOffset: number;
  font: PageFont;
  smallText: boolean;
  /** 「最終更新：…」 (a name and an ISO time), or null. */
  updatedBy: string | null;
  updatedAt: string | null;
  /** 0 for the page exported, 1 for its children … */
  depth: number;
  /** A database page: its first view's rows (null: could not be read). */
  table?: ExportTable | null;
  /** A database row: its properties as name and text. */
  properties?: Array<[string, string]> | null;
}

export interface ExportPageRef {
  title: string;
  icon: string | null;
  kind: PageKind | string;
}

export interface ExportEmoji {
  emoji: Pick<CustomEmojiOut, "name" | "label" | "kind" | "color">;
  src: string | null;
}

export interface ExportBundle {
  /** The server (links to the pages there). */
  baseUrl: string;
  /** The page exported first, then the pages below it in the tree's order (depth first). */
  pages: ExportPage[];
  /** Pages below it left out (more than the export takes). */
  skippedPages: number;
  /** By attachment id (images, file blocks, covers). */
  files: ReadonlyMap<string, ExportFile>;
  /** By `tableKey(database, view)`; null: cannot be read. */
  tables: ReadonlyMap<string, ExportTable | null>;
  /** The pages that links and embeds point at, by id (null: one I cannot read). */
  pageRefs: ReadonlyMap<string, ExportPageRef | null>;
  /** Display names by user id; group names by group id. */
  users: ReadonlyMap<string, string>;
  groups: ReadonlyMap<string, string>;
  /** Custom emoji by name: their picture (null: not fetched; text emoji are drawn as their pill). */
  customEmoji: ReadonlyMap<string, ExportEmoji>;
  /** Bookmarks' titles the app already had (link previews), by URL. */
  linkTitles: ReadonlyMap<string, string>;
  /** KaTeX, when a page has math (drawn as MathML, which browsers draw without KaTeX's CSS and fonts). */
  katex: Katex | null;
  /**
   * M236 (WIKI.md §34.25): the public link's page. A page outside the bundle that the reader can still open: its address
   * (`#p=<id>` on that page; null: its title as text, as in an export).
   */
  pageHref?: (pageId: string) => string | null;
  /** M236: a file's own download (the public link's signed address) instead of 「Taylis で開く」; null: none. */
  fileHref?: (attachmentId: string) => string | null;
}

export const tableKey = (databaseId: string, viewId: string | null) => `${databaseId.toLowerCase()}:${viewId ?? ""}`;
export const pageAnchor = (pageId: string) => `page-${pageId.toLowerCase()}`;

export function escapeHtml(text: string): string {
  return text.replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[ch]!);
}
const esc = escapeHtml;

/** A URL a link may point at (http, https, mailto); anything else (javascript:, data:, page: …) is never an href. */
export function safeHref(url: string): string | null {
  return /^(?:https?:\/\/|mailto:)/i.test(url.trim()) ? url.trim() : null;
}

/** M236: an address the bundle's hooks give: a fragment, a path on this origin (never `//host`) or a safe URL. */
function hookHref(url: string | null | undefined): string | null {
  if (!url) return null;
  return /^#[^\s]*$/.test(url) || /^\/(?!\/)\S*$/.test(url) ? url : safeHref(url);
}

/** A file name from a page's title (the characters file systems refuse replaced). */
export function exportFileName(title: string, extension: string): string {
  const base = title.replace(/[\\/:*?"<>|\u0000-\u001f]+/g, "_").trim().slice(0, 120) || "page";
  return `${base}.${extension}`;
}

// --- the stylesheet ------------------------------------------------------------------------------------------------

const MUTED = "#6c6b7a";
const LINE = "#e3e3ea";
const PANEL = "#f6f6f9";
const PANEL_2 = "#ebebf1";
const INK = "#1c1b22";
const ACCENT = "#7a4526";
const ACCENT_SOFT = "#f6ece3";
const TONES: Record<string, string> = { gray: MUTED, brown: "#9a6b4f", orange: "#ea7a1f", yellow: "#e08a00", green: "#2bac76", blue: "#3b82f6", purple: "#8b5cf6", pink: "#e0559b", red: "#d64550" };
const SANS = `-apple-system, BlinkMacSystemFont, "Segoe UI", "Hiragino Sans", "Noto Sans JP Variable", "Noto Sans JP", "Yu Gothic UI", "Yu Gothic", Meiryo, sans-serif`;
const SERIF = `"Noto Serif JP", "Hiragino Mincho ProN", "Yu Mincho", YuMincho, ui-serif, Georgia, serif`;
const MONO = `"JetBrains Mono Variable", ui-monospace, "SF Mono", SFMono-Regular, Menlo, Consolas, "Cascadia Mono", "Liberation Mono", monospace`;

/**
 * The reader's look (app.css `.body`, CanvasBody's classes) for the exported markup, scoped to `.taylis-doc` so the
 * print view inside the app changes nothing else. Light colours only (the app's colour tokens are set to their light
 * values inside it, so an app rule that reaches in stays light in the dark theme); every element's margins are set
 * here (the app's reset and a browser's defaults differ). M236: the colours are the `--d-*` variables (light here), so the
 * public link's page (share.html) can follow the reader's light / dark with DOC_THEMED_CSS.
 */
export const DOC_CSS = `
.taylis-doc { color: var(--d-ink); background: var(--d-bg); font-family: ${SANS}; font-size: 15px; line-height: 1.75rem; -webkit-print-color-adjust: exact; print-color-adjust: exact; color-scheme: light; text-align: left;
  --d-bg: #fff; --d-ink: ${INK}; --d-muted: ${MUTED}; --d-line: ${LINE}; --d-panel: ${PANEL}; --d-panel-2: ${PANEL_2}; --d-accent: ${ACCENT}; --d-accent-soft: ${ACCENT_SOFT}; --d-mark: #ffe58a;
  --canvas: #fff; --panel: ${PANEL}; --panel-2: ${PANEL_2}; --ink: ${INK}; --muted: ${MUTED}; --muted-fg: ${MUTED}; --line: ${LINE}; --accent: ${ACCENT}; --accent-soft: ${ACCENT_SOFT}; --mark: #ffe58a;
  ${colorTokens("light")} }
.taylis-doc *, .taylis-doc *::before, .taylis-doc *::after { box-sizing: border-box; }
.taylis-doc .page { max-width: 48rem; margin: 0 auto; padding: 2rem 1.5rem 3rem; }
.taylis-doc .page + .page { border-top: 1px solid var(--d-line); }
.taylis-doc .cover { height: 200px; margin: 0 0 1.5rem; overflow: hidden; border-radius: 8px; background: var(--d-panel); }
.taylis-doc .cover img { display: block; width: 100%; height: 100%; object-fit: cover; }
.taylis-doc .crumbs { font-size: 12px; line-height: 1.25rem; color: var(--d-muted); margin: 0 0 .25rem; }
.taylis-doc .title-row { display: flex; align-items: center; gap: .5rem; margin: 0 0 .25rem; }
.taylis-doc .title-row .icon { font-size: 30px; line-height: 1; flex: none; }
.taylis-doc .title-row .icon img.emoji { height: 30px; vertical-align: middle; }
.taylis-doc h1.title { font-size: 26px; line-height: 1.25; font-weight: 700; margin: 0; overflow-wrap: anywhere; }
.taylis-doc .meta { font-size: 12px; line-height: 1.25rem; color: var(--d-muted); margin: 0; }
.taylis-doc .page[data-font="serif"] :is(.doc-body, h1.title) { font-family: ${SERIF}; }
.taylis-doc .page[data-font="mono"] :is(.doc-body, h1.title) { font-family: ${MONO}; }
.taylis-doc .doc-body { margin-top: 1.25rem; white-space: pre-wrap; overflow-wrap: anywhere; }
.taylis-doc .page[data-small] .doc-body { font-size: 13.5px; line-height: 1.55rem; }
.taylis-doc :is(h2, h3, h4, h5) { margin: 1rem 0 .25rem; font-weight: 700; line-height: 1.25; }
.taylis-doc .doc-body > :is(h2, h3, h4, h5):first-child { margin-top: 0; }
.taylis-doc .h1 { font-size: 1.5rem; } .taylis-doc .h2 { font-size: 1.25rem; } .taylis-doc .h3 { font-size: 1.125rem; } .taylis-doc .h4 { font-size: 1rem; }
.taylis-doc .page[data-small] .h1 { font-size: 1.3rem; } .taylis-doc .page[data-small] .h2 { font-size: 1.125rem; } .taylis-doc .page[data-small] .h3 { font-size: 1rem; } .taylis-doc .page[data-small] .h4 { font-size: .875rem; }
.taylis-doc p { margin: 0; }
.taylis-doc p.gt { margin-top: .625rem; } .taylis-doc p.gb { margin-bottom: .625rem; }
.taylis-doc .gap { height: .625rem; }
.taylis-doc a { color: var(--d-accent); text-decoration: underline; text-underline-offset: 2px; }
.taylis-doc strong { font-weight: 700; }
.taylis-doc code, .taylis-doc pre { font-family: ${MONO}; font-variant-ligatures: none; }
.taylis-doc code { font-size: .86em; background: var(--d-panel-2); box-shadow: inset 0 0 0 1px var(--d-line); padding: .1em .38em; border-radius: 5px; }
.taylis-doc .code { position: relative; margin: .25rem 0; }
.taylis-doc .code .lang { position: absolute; right: .5rem; top: .25rem; font-family: ${SANS}; font-size: 10px; line-height: 1rem; letter-spacing: .05em; text-transform: uppercase; color: var(--d-muted); }
.taylis-doc pre { font-size: .88em; line-height: 1.6; background: var(--d-panel-2); border: 1px solid var(--d-line); padding: 8px 12px; border-radius: 8px; overflow-x: auto; margin: 0; tab-size: 4; white-space: pre; }
.taylis-doc pre code { background: none; box-shadow: none; padding: 0; font-size: inherit; border-radius: 0; }
.taylis-doc mark.hl { background: var(--d-mark); color: inherit; border-radius: 3px; padding: 0 1px; }
${colorRules(".taylis-doc ")}
.taylis-doc .tc a { color: inherit; }
.taylis-doc .mention { color: var(--d-accent); background: var(--d-accent-soft); border-radius: 4px; padding: 0 3px; font-weight: 500; }
.taylis-doc .page-ref { font-weight: 500; color: inherit; text-decoration: none; border-bottom: 1px solid var(--d-line); }
.taylis-doc a.page-ref:hover { border-bottom-color: var(--d-accent); }
.taylis-doc .page-ref.unavailable { color: var(--d-muted); font-weight: 400; }
.taylis-doc .file-ref { color: inherit; }
.taylis-doc img.emoji { display: inline-block; height: 1.375em; width: auto; vertical-align: -.35em; }
.taylis-doc .emoji-pill { display: inline-block; border-radius: 4px; padding: 0 .3em; font-size: .78em; font-weight: 700; line-height: 1.5; vertical-align: .1em; }
.taylis-doc ul, .taylis-doc ol { margin: .125rem 0; padding-left: 1.5rem; }
.taylis-doc li > :is(ul, ol) { margin: 0; }
.taylis-doc .md-ul { list-style: none; }
.taylis-doc .md-ul > li::before { content: ""; display: inline-block; width: .4em; height: .4em; margin-left: -.95em; margin-right: .55em; vertical-align: middle; position: relative; top: -.04em; border-radius: 50%; background: currentColor; }
.taylis-doc .md-ul[data-marker="circle"] > li::before { width: .42em; height: .42em; margin-left: -.96em; margin-right: .54em; background: transparent; border: max(1.5px, .1em) solid currentColor; }
.taylis-doc .md-ul[data-marker="square"] > li::before { width: .36em; height: .36em; margin-left: -.93em; margin-right: .57em; border-radius: 1px; }
.taylis-doc .md-ol > li::marker { font-variant-numeric: tabular-nums; }
.taylis-doc ul.tasks { list-style: none; padding-left: .125rem; margin: .25rem 0; }
.taylis-doc li.task { display: flex; align-items: flex-start; gap: .5rem; }
.taylis-doc li.task.nested { margin-left: 1.5rem; }
.taylis-doc li.task .check { flex: none; width: 1rem; height: 1rem; margin-top: .375rem; border: 1.5px solid var(--d-muted); border-radius: 4px; font-size: 11px; line-height: .8rem; text-align: center; color: var(--d-bg); }
.taylis-doc li.task.done .check { background: var(--d-accent); border-color: var(--d-accent); }
.taylis-doc li.task.done .text { color: var(--d-muted); text-decoration: line-through; }
.taylis-doc blockquote { margin: .25rem 0; border-left: 3px solid var(--d-line); padding-left: .75rem; color: var(--d-muted); }
.taylis-doc hr { border: 0; border-top: 1px solid var(--d-line); margin: .75rem 0; }
.taylis-doc .table-wrap { margin: .25rem 0; max-width: 100%; overflow-x: auto; }
.taylis-doc table { border-collapse: collapse; font-size: 13.5px; line-height: 1.25rem; white-space: normal; }
.taylis-doc th, .taylis-doc td { border: 1px solid var(--d-line); padding: .25rem .625rem; min-width: 4em; vertical-align: top; text-align: left; }
.taylis-doc th { background: var(--d-panel); font-weight: 600; }
.taylis-doc .image { display: flex; flex-direction: column; align-items: flex-start; margin: .5rem 0; }
.taylis-doc .image[data-align="center"] { align-items: center; } .taylis-doc .image[data-align="right"] { align-items: flex-end; }
.taylis-doc .image .frame { max-width: 100%; }
.taylis-doc .image img { display: block; max-width: 100%; height: auto; max-height: 480px; border: 1px solid var(--d-line); border-radius: 8px; background: var(--d-panel); }
.taylis-doc .image .frame[style] img { width: 100%; max-height: none; }
.taylis-doc .image .caption { display: block; font-size: 12px; line-height: 1rem; color: var(--d-muted); margin-top: .25rem; }
.taylis-doc .image[data-align="center"] .caption { text-align: center; } .taylis-doc .image[data-align="right"] .caption { text-align: right; }
.taylis-doc .card { display: flex; align-items: center; gap: .75rem; max-width: 36rem; margin: .375rem 0; padding: .5rem .75rem; border: 1px solid var(--d-line); border-radius: 8px; background: var(--d-panel); font-size: 14px; line-height: 1.35rem; color: inherit; text-decoration: none; white-space: normal; }
.taylis-doc .card .glyph { flex: none; font-size: 18px; }
.taylis-doc .card .lines { min-width: 0; display: flex; flex-direction: column; }
.taylis-doc .card .name { font-weight: 500; overflow-wrap: anywhere; }
.taylis-doc .card .sub { font-size: 12px; line-height: 1.1rem; color: var(--d-muted); overflow-wrap: anywhere; }
.taylis-doc .card .sub a { color: var(--d-muted); }
.taylis-doc .placeholder { display: flex; align-items: center; gap: .5rem; max-width: 36rem; margin: .5rem 0; padding: .5rem .75rem; border: 1px dashed var(--d-line); border-radius: 8px; color: var(--d-muted); font-size: 14px; line-height: 1.35rem; white-space: normal; }
.taylis-doc .callout { display: flex; gap: .625rem; margin: .5rem 0; padding: .5rem .875rem; border-radius: 8px; background: var(--d-panel); border: 1px solid var(--d-line); }
${CALLOUT_TONES.map((tone) => `.taylis-doc .callout[data-tone="${tone}"] { background: color-mix(in srgb, ${TONES[tone]} 9%, var(--d-bg)); border-color: color-mix(in srgb, ${TONES[tone]} 16%, var(--d-bg)); }`).join("\n")}
.taylis-doc .callout > .icon { flex: none; font-size: 1.15em; line-height: 1.75rem; }
.taylis-doc .callout > .inner { min-width: 0; flex: 1; }
.taylis-doc .callout > .inner > :first-child { margin-top: 0; }
.taylis-doc details.toggle { margin: .25rem 0; }
.taylis-doc details.toggle[data-heading] { margin-top: .75rem; }
.taylis-doc details.toggle > summary { display: flex; align-items: baseline; gap: .375rem; list-style: none; cursor: pointer; font-weight: 500; }
.taylis-doc details.toggle > summary::-webkit-details-marker { display: none; }
.taylis-doc details.toggle > summary::before { content: "▸"; flex: none; width: 1rem; color: var(--d-muted); font-weight: 400; }
.taylis-doc details.toggle[open] > summary::before { content: "▾"; }
.taylis-doc details.toggle > summary :is(h2, h3, h4) { margin: 0; display: inline; }
.taylis-doc details.toggle > .inner { padding-left: 1.375rem; }
.taylis-doc nav.toc { display: flex; flex-direction: column; align-items: flex-start; margin: .5rem 0; white-space: normal; }
.taylis-doc nav.toc a { font-size: 14px; line-height: 1.5rem; color: var(--d-muted); text-decoration-color: var(--d-line); text-underline-offset: 4px; }
.taylis-doc .math-display { margin: .5rem 0; overflow-x: auto; text-align: center; white-space: normal; }
.taylis-doc math { font-family: "STIX Two Math", "Cambria Math", "Latin Modern Math", math; font-size: 1.1em; }
.taylis-doc .math-source { color: var(--d-muted); }
.taylis-doc figure.db { margin: .75rem 0; }
.taylis-doc figure.db figcaption { font-size: 14px; line-height: 1.5rem; font-weight: 600; margin: 0 0 .25rem; white-space: normal; }
.taylis-doc figure.db figcaption .view { font-weight: 400; color: var(--d-muted); }
.taylis-doc figure.db .more { font-size: 12px; line-height: 1.25rem; color: var(--d-muted); margin-top: .25rem; }
.taylis-doc table.props { margin: .75rem 0 0; font-size: 14px; }
.taylis-doc table.props :is(th, td) { border: 0; background: none; padding: .125rem 1rem .125rem 0; }
.taylis-doc table.props th { font-weight: 400; color: var(--d-muted); min-width: 8rem; }
.taylis-doc nav.subpages { margin-top: 2.5rem; border-top: 1px solid var(--d-line); padding-top: 1rem; }
.taylis-doc nav.subpages h2 { font-size: 12px; line-height: 1.25rem; letter-spacing: .05em; text-transform: uppercase; color: var(--d-muted); margin: 0 0 .25rem; }
.taylis-doc nav.subpages ul { list-style: none; padding-left: 0; }
.taylis-doc .skipped { font-size: 12px; color: var(--d-muted); margin-top: 1rem; }
`;

/**
 * M236 (WIKI.md §34.25): the public link's page draws the same markup in the reader's light or dark (`.taylis-doc.themed`
 * inside share.html, whose app.css sets the tokens on :root): the app's tokens are not pinned to light there (`inherit`)
 * and the drawing's colours are taken from them. A full-width page (M157) is wider; a phone's margins are narrower.
 */
export const DOC_THEMED_CSS = `
.taylis-doc.themed { color-scheme: inherit; --canvas: inherit; --panel: inherit; --panel-2: inherit; --ink: inherit; --muted: inherit; --muted-fg: inherit; --line: inherit; --accent: inherit; --accent-soft: inherit; --mark: inherit;
  --d-bg: var(--canvas); --d-ink: var(--ink); --d-muted: var(--muted-fg); --d-line: var(--line); --d-panel: var(--panel); --d-panel-2: var(--panel-2); --d-accent: var(--accent); --d-accent-soft: var(--accent-soft); --d-mark: var(--mark);
  ${colorTokens("light").replace(/: #[0-9A-F]{6};/g, ": inherit;")} }
.taylis-doc.themed.wide .page { max-width: 72rem; }
.taylis-doc.themed .page { padding-top: 1.25rem; }
@media (max-width: 640px) { .taylis-doc.themed .page { padding: 1rem 1rem 2rem; } .taylis-doc.themed .cover { height: 140px; } .taylis-doc.themed h1.title { font-size: 22px; } }
`;

/** A4, the page's number at its foot where the engine draws margin boxes (Chromium 131+), blocks kept whole. */
export const DOC_PRINT_CSS = `
@page { size: A4; margin: 16mm 15mm 18mm; @bottom-center { content: counter(page) " / " counter(pages); font-size: 9pt; color: ${MUTED}; } }
@media print {
  .taylis-doc .page { max-width: none; margin: 0; padding: 0; }
  .taylis-doc .page + .page { border-top: 0; break-before: page; }
  .taylis-doc .cover { height: 45mm; }
  .taylis-doc pre { white-space: pre-wrap; overflow: visible; overflow-wrap: anywhere; }
  .taylis-doc .table-wrap, .taylis-doc .math-display { overflow: visible; }
  .taylis-doc :is(th, td) { overflow-wrap: anywhere; }
  .taylis-doc :is(.callout, .image, .card, .placeholder, .code, blockquote, li, tr, .math-display, .cover, .title-row, table.props) { break-inside: avoid; }
  .taylis-doc :is(h1, h2, h3, h4, h5, summary, figcaption) { break-after: avoid; }
  .taylis-doc .image img { max-height: 230mm; }
  .taylis-doc details.toggle > summary::before { content: "▾"; }
  .taylis-doc a { text-decoration-thickness: 1px; }
}
`;

/** Inside the app: the print view shows only while printing, and while printing only it shows. */
export const PRINT_ROOT_ID = "doc-print-root";
export const PRINT_ROOT_CSS = `
@media screen { #${PRINT_ROOT_ID} { display: none !important; } }
@media print {
  html, body { height: auto !important; min-height: 0 !important; overflow: visible !important; background: #fff !important; color-scheme: light !important; }
  body > *:not(#${PRINT_ROOT_ID}) { display: none !important; }
  #${PRINT_ROOT_ID} { display: block !important; }
}
${DOC_CSS}
${DOC_PRINT_CSS}`;

// --- drawing ---------------------------------------------------------------------------------------------------------

interface Ctx {
  bundle: ExportBundle;
  page: ExportPage;
  /** Pages in this export (links to them are anchors). */
  included: ReadonlySet<string>;
  headings: () => OutlineEntry[];
}

/** The whole HTML file: one document, nothing loaded from anywhere. */
export function renderExportDocument(bundle: ExportBundle): string {
  const root = bundle.pages[0];
  const title = root ? root.title || t("docs.untitled") : t("docs.untitled");
  const lang = getLocale();
  // No script runs and nothing is fetched: pictures are data URIs, the CSS is here.
  const csp = "default-src 'none'; img-src data:; style-src 'unsafe-inline'";
  return `<!doctype html>
<html lang="${esc(lang)}">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="${csp}">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="generator" content="Taylis">
<title>${esc(title)}</title>
<style>html { background: #fff; } body { margin: 0; }${DOC_CSS}${DOC_PRINT_CSS}</style>
</head>
<body>
${renderExportMarkup(bundle)}
</body>
</html>
`;
}

/** The pages as one `<main class="taylis-doc">` (the print view inside the app draws this with PRINT_ROOT_CSS). */
export function renderExportMarkup(bundle: ExportBundle): string {
  const included = new Set(bundle.pages.map((page) => page.id.toLowerCase()));
  const sections = bundle.pages.map((page) => {
    let headings: OutlineEntry[] | undefined;
    const ctx: Ctx = { bundle, page, included, headings: () => (headings ??= outline(page.body)) };
    return renderPage(ctx);
  });
  const skipped = bundle.skippedPages > 0 ? `<p class="skipped">${esc(t("docs.export.skippedPages", { count: bundle.skippedPages }))}</p>` : "";
  return `<main class="taylis-doc">${sections.join("\n")}${skipped}</main>`;
}

/** M236 (WIKI.md §34.25): one page of the bundle as its `<article>` (the public link's page; the caller draws around it). */
export function renderPageArticle(bundle: ExportBundle, index = 0): string {
  const page = bundle.pages[index];
  if (!page) return "";
  const included = new Set(bundle.pages.map((p) => p.id.toLowerCase()));
  let headings: OutlineEntry[] | undefined;
  return renderPage({ bundle, page, included, headings: () => (headings ??= outline(page.body)) });
}

function renderPage(ctx: Ctx): string {
  const { page, bundle } = ctx;
  const attrs = [`class="page"`, `id="${pageAnchor(page.id)}"`];
  if (page.font === "serif" || page.font === "mono") attrs.push(`data-font="${page.font}"`);
  if (page.smallText) attrs.push("data-small");
  let out = `<article ${attrs.join(" ")}>`;
  if (page.coverId) {
    const cover = bundle.files.get(page.coverId.toLowerCase());
    if (cover?.state === "inline") {
      const offset = Number.isFinite(page.coverOffset) ? Math.min(100, Math.max(0, Math.round(page.coverOffset))) : 50;
      out += `<div class="cover"><img src="${esc(cover.src)}" alt="" style="object-position: 50% ${offset}%"></div>`;
    }
  }
  if (page.depth > 0) {
    const path = crumbsOf(bundle, page);
    if (path.length > 0) out += `<div class="crumbs">${path.map((title) => esc(title)).join(" › ")}</div>`;
  }
  const icon = page.icon ? `<span class="icon" aria-hidden="true">${textHtml(page.icon, ctx)}</span>` : "";
  out += `<header><div class="title-row">${icon}<h1 class="title">${esc(page.title || t("docs.untitled"))}</h1></div>`;
  if (page.updatedAt) out += `<p class="meta">${esc(t("canvas.lastUpdated", { who: page.updatedBy ?? t("common.member"), when: dateTime(page.updatedAt) }))}</p>`;
  out += "</header>";
  if (page.properties && page.properties.length > 0) {
    out += `<table class="props"><tbody>${page.properties.map(([name, value]) => `<tr><th scope="row">${esc(name)}</th><td>${esc(value)}</td></tr>`).join("")}</tbody></table>`;
  }
  if (page.body.trim() !== "") out += `<div class="doc-body">${renderBlocks(parseBlocks(page.body, { canvas: true }), ctx)}</div>`;
  if (page.kind === "database") out += databaseTable(page.table ?? null, page.id, ctx, true);
  // Exported with the pages below it: their list, as the reader's 「サブページ」, each an anchor.
  const children = bundle.pages.filter((other) => other.parentId?.toLowerCase() === page.id.toLowerCase());
  if (children.length > 0) {
    out += `<nav class="subpages" aria-label="${esc(t("docs.children"))}"><h2>${esc(t("docs.children"))}</h2><ul>${children.map((child) => `<li>${pageRefHtml(child.id, null, ctx)}</li>`).join("")}</ul></nav>`;
  }
  return `${out}</article>`;
}

/** The titles above a subpage, within the export (the page exported first). */
function crumbsOf(bundle: ExportBundle, page: ExportPage): string[] {
  const byId = new Map(bundle.pages.map((p) => [p.id.toLowerCase(), p]));
  const out: string[] = [];
  let at = page.parentId ? byId.get(page.parentId.toLowerCase()) : undefined;
  for (let guard = 0; at && guard < 50; guard++) {
    out.unshift(at.title || t("docs.untitled"));
    at = at.parentId ? byId.get(at.parentId.toLowerCase()) : undefined;
  }
  return out;
}

function dateTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return new Intl.DateTimeFormat(intlLocale(), { dateStyle: "medium", timeStyle: "short" }).format(date);
}

const headingId = (ctx: Ctx, line: number) => `${pageAnchor(ctx.page.id)}-h${line}`;

export function renderBlocks(blocks: readonly Block[], ctx: Ctx): string {
  return blocks.map((block) => renderBlock(block, ctx)).join("");
}

function renderBlock(block: Block, ctx: Ctx): string {
  switch (block.kind) {
    case "heading": {
      const tag = `h${block.level + 1}`;
      const id = block.line !== undefined ? ` id="${headingId(ctx, block.line)}"` : "";
      return `<${tag} class="h${block.level}"${id}>${inline(block.tokens, ctx)}</${tag}>`;
    }
    case "paragraph": {
      const layout = paragraphLayout(block.lines);
      if (layout.groups.length === 0) return `<div class="gap"></div>`;
      const last = layout.groups.length - 1;
      return layout.groups
        .map((rows, g) => {
          const classes = [(g > 0 || layout.gapBefore) && "gt", g === last && layout.gapAfter && "gb"].filter(Boolean).join(" ");
          return `<p${classes ? ` class="${classes}"` : ""}>${rows.map((tokens) => inline(tokens, ctx)).join("<br>")}</p>`;
        })
        .join("");
    }
    case "quote":
      return `<blockquote>${block.blocks.map((inner) => renderBlock(inner, ctx)).join("")}</blockquote>`;
    case "list":
      return listHtml(listGroups(block.items), ctx);
    case "task":
      return `<ul class="tasks">${block.items
        .map((item) => `<li class="task${item.done ? " done" : ""}${item.level > 0 ? " nested" : ""}"><span class="check" aria-hidden="true">${item.done ? "✓" : ""}</span><span class="text">${inline(item.tokens, ctx)}</span></li>`)
        .join("")}</ul>`;
    case "codeblock": {
      const lang = block.lang ? `<span class="lang">${esc(codeLanguageLabel(block.lang))}</span>` : "";
      return `<div class="code">${lang}<pre><code>${esc(block.text)}</code></pre></div>`;
    }
    case "math":
      return `<div class="math-display">${mathHtml(block.tex, true, ctx) ?? `<pre class="math-source">${esc(`$$${block.tex}$$`)}</pre>`}</div>`;
    case "table":
      return `<div class="table-wrap"><table><thead><tr>${block.header.map((cell, c) => `<th${alignAttr(block.align[c])}>${inline(cell, ctx)}</th>`).join("")}</tr></thead><tbody>${block.rows
        .map((row) => `<tr>${row.map((cell, c) => `<td${alignAttr(block.align[c])}>${inline(cell, ctx)}</td>`).join("")}</tr>`)
        .join("")}</tbody></table></div>`;
    case "hr":
      return "<hr>";
    case "image":
      return imageHtml(block.attachmentId, block.alt, block.width, block.align, ctx);
    case "file":
      return fileHtml(block.attachmentId, block.name, ctx);
    case "bookmark":
      return bookmarkHtml(block.url, ctx);
    case "toc": {
      const entries = ctx.headings();
      if (entries.length === 0) return "";
      return `<nav class="toc" aria-label="${esc(t("docs.toc.label"))}">${entries
        .map((entry) => `<a href="#${headingId(ctx, entry.line)}" style="margin-left: ${((entry.level - 1) * 1.125).toFixed(3)}rem">${esc(entry.text || t("docs.untitled"))}</a>`)
        .join("")}</nav>`;
    }
    case "callout": {
      const icon = block.icon ? `<span class="icon" aria-hidden="true">${textHtml(block.icon, ctx)}</span>` : "";
      return `<div class="callout" data-tone="${CALLOUT_TONES.includes(block.tone) ? block.tone : "gray"}">${icon}<div class="inner">${renderBlocks(block.blocks, ctx)}</div></div>`;
    }
    case "toggle": {
      // Always open (WIKI.md §34.3-15); a toggle heading is its heading (the `[[toc]]` links reach it).
      const heading = block.heading;
      const title = block.title.length > 0 ? inline(block.title, ctx) : `<span class="page-ref unavailable">${esc(t("canvasBody.toggleUntitled"))}</span>`;
      const summary = heading ? `<h${heading + 1} class="h${heading}" id="${headingId(ctx, block.line)}">${title}</h${heading + 1}>` : `<span>${title}</span>`;
      return `<details class="toggle" open${heading ? ` data-heading="${heading}"` : ""}><summary>${summary}</summary><div class="inner">${renderBlocks(block.blocks, ctx)}</div></details>`;
    }
    case "embed": {
      const ref = ctx.bundle.pageRefs.get(block.pageId.toLowerCase());
      if (ref && ref.kind !== "database") return `<p>${pageRefHtml(block.pageId, null, ctx)}</p>`;
      const table = ctx.bundle.tables.get(tableKey(block.pageId, block.viewId));
      return databaseTable(table ?? null, block.pageId, ctx, false);
    }
  }
}

function alignAttr(align: "left" | "center" | "right" | null | undefined): string {
  return align === "center" || align === "right" ? ` style="text-align: ${align}"` : "";
}

const ORDERED_STYLES = ["decimal", "lower-alpha", "lower-roman"] as const;
const BULLET_STYLES = ["disc", "circle", "square"] as const;

function listHtml(groups: ListGroup[], ctx: Ctx): string {
  return groups
    .map((group) => {
      const level = Math.min(group.level, 2);
      const items = group.entries.map((entry) => `<li>${inline(entry.item.tokens, ctx)}${entry.children.length > 0 ? listHtml(entry.children, ctx) : ""}</li>`).join("");
      return group.ordered
        ? `<ol class="md-ol" start="${Math.max(0, Math.floor(group.start))}" style="list-style-type: ${ORDERED_STYLES[level]}">${items}</ol>`
        : `<ul class="md-ul" data-marker="${BULLET_STYLES[level]}">${items}</ul>`;
    })
    .join("");
}

/** M156: a picture at its width and alignment with its caption; one left out is a card with its name and size. */
function imageHtml(attachmentId: string, alt: string, width: number | null, align: "left" | "center" | "right" | null, ctx: Ctx): string {
  const file = ctx.bundle.files.get(attachmentId.toLowerCase());
  if (!file || file.state === "unavailable") return `<div class="placeholder">${esc(t("canvasImage.unavailable"))}${alt ? `: ${esc(alt)}` : ""}</div>`;
  if (file.state === "card") return fileCard(file, alt || file.filename, ctx, attachmentId);
  const frameStyle = width !== null && width >= 10 && width <= 100 ? ` style="width: ${Math.round(width)}%"` : "";
  const caption = alt ? `<span class="caption">${esc(alt)}</span>` : "";
  return `<figure class="image"${align ? ` data-align="${align}"` : ""}><div class="frame"${frameStyle}><img src="${esc(file.src)}" alt="${esc(alt || file.filename)}">${caption}</div></figure>`;
}

/** M223: a file block: a picture drawn like an image, any other file a card (its name, type and size). */
function fileHtml(attachmentId: string, name: string, ctx: Ctx): string {
  const file = ctx.bundle.files.get(attachmentId.toLowerCase());
  if (!file || file.state === "unavailable") return `<div class="placeholder">${esc(t("docs.fileBlock.unavailable"))}${name ? `: ${esc(name)}` : ""}</div>`;
  if (file.state === "inline") return `<figure class="image"><div class="frame"><img src="${esc(file.src)}" alt="${esc(name || file.filename)}"></div></figure>`;
  return fileCard(file, name || file.filename, ctx, attachmentId);
}

function fileGlyph(contentType: string): string {
  const type = contentType.toLowerCase();
  if (type.startsWith("image/")) return "🖼";
  if (type.startsWith("video/")) return "🎞";
  if (type.startsWith("audio/")) return "🔊";
  if (type === "application/pdf") return "📕";
  return "📄";
}

function fileCard(file: Extract<ExportFile, { state: "card" }>, label: string, ctx: Ctx, attachmentId: string): string {
  const parts = [file.filename !== label ? file.filename : null, formatSize(file.size)].filter(Boolean) as string[];
  let sub = esc(parts.join(" · "));
  if (file.reason === "too_large") sub += `<br>${esc(t("docs.export.imageTooLarge"))}`;
  else if (file.reason === "failed") sub += `<br>${esc(t("docs.export.imageFailed"))}`;
  if (ctx.bundle.fileHref) {
    // M236: the public link's page downloads the file itself (its signed address).
    const download = hookHref(ctx.bundle.fileHref(attachmentId.toLowerCase()));
    if (download) sub += `<br><a href="${esc(download)}" download rel="noreferrer">${esc(t("share.download"))}</a>`;
    return `<div class="card" data-file=""><span class="glyph" aria-hidden="true">${fileGlyph(file.contentType)}</span><span class="lines"><span class="name">${esc(label)}</span><span class="sub">${sub}</span></span></div>`;
  }
  // The bytes stay on the server: the page there has it (whoever may read the page).
  const href = safeHref(pageLink(ctx.bundle.baseUrl, ctx.page.id));
  if (href) sub += `<br><a href="${esc(href)}">${esc(t("docs.export.openOnServer"))}</a>`;
  return `<div class="card" data-file=""><span class="glyph" aria-hidden="true">${fileGlyph(file.contentType)}</span><span class="lines"><span class="name">${esc(label)}</span><span class="sub">${sub}</span></span></div>`;
}

/** M156 / M223: a lone URL: a page of this server as its link, an allowed provider's embed as its name, else a card. */
function bookmarkHtml(url: string, ctx: Ctx): string {
  const base = ctx.bundle.baseUrl;
  const pageId = base ? parsePageLink(base, url) : null;
  if (pageId) return `<p>${pageRefHtml(pageId, null, ctx)}</p>`;
  const href = safeHref(url);
  const title = ctx.bundle.linkTitles.get(url)?.trim() || null;
  const embed = embedFor(url);
  const message = base ? parsePermalink(base, url) : null;
  const name = embed ? providerName(embed.provider) : message ? t("files.showMessage") : title ?? hostOf(url);
  const lines: string[] = [];
  if (embed && title) lines.push(esc(title));
  lines.push(href ? `<a href="${esc(href)}">${esc(url)}</a>` : esc(url));
  const sub = lines.join("<br>");
  return `<div class="card" data-bookmark=""><span class="glyph" aria-hidden="true">${embed ? "▶" : "🔗"}</span><span class="lines"><span class="name">${esc(name)}</span><span class="sub">${sub}</span></span></div>`;
}

/** M149: an embedded database (or a database page's rows): its title, view and rows; never its name when unreadable. */
function databaseTable(table: ExportTable | null, databaseId: string, ctx: Ctx, own: boolean): string {
  if (!table) return `<div class="placeholder">${esc(t("docs.unreadablePage"))}</div>`;
  const ref = ctx.bundle.pageRefs.get(databaseId.toLowerCase());
  const title = own ? "" : `${ref?.icon ? `${textHtml(ref.icon, ctx)} ` : ""}${pageRefHtml(databaseId, null, ctx, false)}`;
  const view = table.viewName ? `<span class="view">${title ? " · " : ""}${esc(table.viewName)}</span>` : "";
  const caption = title || view ? `<figcaption>${title}${view}</figcaption>` : "";
  const head = `<thead><tr>${table.columns.map((name) => `<th>${esc(name)}</th>`).join("")}</tr></thead>`;
  const body = `<tbody>${table.rows.map((row) => `<tr>${row.map((cell) => `<td>${esc(cell)}</td>`).join("")}</tr>`).join("")}</tbody>`;
  const more = table.total > table.rows.length ? `<p class="more">${esc(t("docs.export.moreRows", { count: table.total - table.rows.length }))}</p>` : "";
  const empty = table.rows.length === 0 ? `<p class="more">${esc(t("docs.export.noRows"))}</p>` : "";
  return `<figure class="db">${caption}<div class="table-wrap"><table>${head}${body}</table></div>${empty}${more}</figure>`;
}

/**
 * A `page:` link (or `<server>/p/<id>`): a page in this export is an anchor to it; any other its current title as text
 * (the file has no way to open it); one I cannot read is 「アクセスできないページ」, never its title.
 */
function pageRefHtml(pageId: string, label: string | null, ctx: Ctx, withIcon = true): string {
  const id = pageId.toLowerCase();
  const inBundle = ctx.bundle.pages.find((page) => page.id.toLowerCase() === id);
  const ref = inBundle ? { title: inBundle.title, icon: inBundle.icon, kind: inBundle.kind } : ctx.bundle.pageRefs.get(id);
  if (!ref) return `<span class="page-ref unavailable">${esc(t("docs.unreadablePage"))}</span>`;
  const icon = withIcon && ref.icon ? `${textHtml(ref.icon, ctx)} ` : "";
  const text = `${icon}${esc(label || ref.title || t("docs.untitled"))}`;
  if (ctx.included.has(id)) return `<a class="page-ref" href="#${pageAnchor(id)}">${text}</a>`;
  const href = hookHref(ctx.bundle.pageHref?.(id));
  return href ? `<a class="page-ref" href="${esc(href)}">${text}</a>` : `<span class="page-ref">${text}</span>`;
}

// --- inline ----------------------------------------------------------------------------------------------------------

function inline(tokens: readonly Token[], ctx: Ctx): string {
  return tokens.map((token) => inlineToken(token, ctx)).join("");
}

function inlineToken(token: Token, ctx: Ctx): string {
  switch (token.kind) {
    case "text":
      return textHtml(token.text, ctx);
    case "bold":
      return `<strong>${emphasisHtml(token.text, ctx)}</strong>`;
    case "italic":
      return `<em>${emphasisHtml(token.text, ctx)}</em>`;
    case "strike":
      return `<del>${emphasisHtml(token.text, ctx)}</del>`;
    case "highlight":
      return `<mark class="hl"${token.color ? ` data-color="${token.color}"` : ""}>${emphasisHtml(token.text, ctx)}</mark>`;
    case "color":
      // M230: a text colour over what it holds.
      return `<span class="tc" data-color="${token.color}">${inline(token.tokens, ctx)}</span>`;
    case "code":
      return `<code>${esc(token.text)}</code>`;
    case "codeblock":
      return `<pre><code>${esc(token.text)}</code></pre>`;
    case "link":
      return linkHtml(token.url, token.label, ctx);
    case "mention":
    case "mention_group":
    case "mention_all":
      return mentionHtml(token, ctx);
    case "math":
      return mathHtml(token.text, token.display, ctx) ?? `<code class="math-source">${esc(token.display ? `$$${token.text}$$` : `$${token.text}$`)}</code>`;
    case "date":
      // M233: a date chip as the whole date (an export is read later: no 明日), in the exporter's zone and language.
      return `<span class="mention date-mention">${esc(dateTitle(token.value, localZone(), getLocale()))}</span>`;
    case "newline":
      return "<br>";
  }
}

function linkHtml(url: string, label: string | undefined, ctx: Ctx): string {
  const base = ctx.bundle.baseUrl;
  const pageId = pageRefId(url) ?? (base ? parsePageLink(base, url) : null);
  if (pageId) return pageRefHtml(pageId, label && label !== url ? label : null, ctx);
  const fileId = attachmentRefId(url);
  if (fileId) {
    const file = ctx.bundle.files.get(fileId);
    const name = label || (file && file.state !== "unavailable" ? file.filename : "") || t("docs.fileBlock.unavailable");
    const download = file && file.state !== "unavailable" ? hookHref(ctx.bundle.fileHref?.(fileId)) : null;
    if (download) return `<a class="file-ref" href="${esc(download)}" download rel="noreferrer">📎 ${esc(name)}</a>`;
    return `<span class="file-ref">📎 ${esc(name)}</span>`;
  }
  const href = safeHref(url);
  const text = esc(label ?? url);
  return href ? `<a href="${esc(href)}">${text}</a>` : text;
}

function mentionHtml(token: Exclude<EmphasisPiece, { kind: "text" }>, ctx: Ctx): string {
  switch (token.kind) {
    case "mention":
      return `<span class="mention">@${esc(ctx.bundle.users.get(token.userId) ?? "unknown")}</span>`;
    case "mention_group":
      return `<span class="mention">@${esc(ctx.bundle.groups.get(token.groupId) ?? t("composer.group"))}</span>`;
    case "mention_all":
      return `<span class="mention">@${esc(token.target)}</span>`;
  }
}

/** M188: emphasis with the mentions in it drawn as mentions. */
function emphasisHtml(text: string, ctx: Ctx): string {
  return emphasisPieces(text).map((piece) => (piece.kind === "text" ? textHtml(piece.text, ctx) : mentionHtml(piece, ctx))).join("");
}

/** Shortcodes as their glyphs; a known custom emoji as its picture (a text emoji as its pill), else `:name:`. */
function textHtml(text: string, ctx: Ctx): string {
  const replaced = replaceShortcodes(text);
  const custom = ctx.bundle.customEmoji;
  if (custom.size === 0) return esc(replaced);
  return splitCustomEmoji(replaced, custom)
    .map((piece) => {
      if (typeof piece === "string") return esc(piece);
      const found = custom.get(piece.name);
      if (!found) return esc(`:${piece.name}:`);
      if (found.emoji.kind === "text") {
        // The pill's light colours (textEmoji.ts: a fixed table, never the server's string in the style).
        const { bg, fg } = textEmojiColors(found.emoji.color).light;
        return `<span class="emoji-pill" style="background: ${bg}; color: ${fg}">${esc(found.emoji.label || piece.name)}</span>`;
      }
      return found.src ? `<img class="emoji" src="${esc(found.src)}" alt="${esc(`:${piece.name}:`)}">` : esc(`:${piece.name}:`);
    })
    .join("");
}

/** A formula as MathML (no CSS or fonts needed); null when KaTeX is not loaded or cannot draw it. */
function mathHtml(tex: string, display: boolean, ctx: Ctx): string | null {
  const katex = ctx.bundle.katex;
  if (!katex) return null;
  const options = { displayMode: display, throwOnError: false, errorColor: MUTED, trust: false, strict: "ignore" as const, maxSize: 20, maxExpand: 300 };
  try {
    // The app's height check (MathView.mathFits) reads the HTML output's struts.
    const html = katex.renderToString(tex, { ...options, output: "html" });
    for (const match of html.matchAll(/class="katex-strut" style="height:(-?[\d.]+)em/g)) if (Math.abs(Number(match[1])) > 60) return null;
    return katex.renderToString(tex, { ...options, output: "mathml" });
  } catch {
    return null;
  }
}
