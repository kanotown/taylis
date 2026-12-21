/**
 * M239 (MOBILE_UI.md §34): the Docs area's layout on a wide screen. The rules are pure (tested in docsLayout.test.ts);
 * what is remembered lives in this device's browser storage only (like the sidebar's width, prefs.ts):
 *
 * - the Docs tree's width (dragged by its right edge, double-click resets) and whether it is folded away (⌘\, Notion);
 * - the app's own sidebar while Docs is open: folded to the places rail by default, so the page gets the room
 *   (「チャンネル一覧を表示」 / ⌘⇧\ brings it back, and that choice is remembered);
 * - the right-hand panes (comments, a database row's peek): their widths, and when they float over the page instead of
 *   squeezing it;
 * - the outline (目次) beside the reading view, only where the page keeps its reading width beside it.
 */
import { isMacPlatform } from "./historyShortcuts";
import { readPref, writePref } from "./prefs";

// --- the tree --------------------------------------------------------------------------------------------------------

export const DOCS_TREE_MIN = 200;
export const DOCS_TREE_MAX = 480;
export const DOCS_TREE_DEFAULT = 264;
/** The page keeps at least this much beside the tree: dragging stops there, and a narrow window narrows the tree. */
export const DOCS_PAGE_MIN = 420;

const TREE_KEY = "chikuwa.prefs.docsTree";

/** The tree's width within its bounds and the room the Docs area has (`room` 0 or less: not laid out yet, no limit). */
export function clampTreeWidth(width: number, room = 0): number {
  const max = room > 0 ? Math.min(DOCS_TREE_MAX, room - DOCS_PAGE_MIN) : DOCS_TREE_MAX;
  const value = Number.isFinite(width) ? width : DOCS_TREE_DEFAULT;
  return Math.round(Math.max(DOCS_TREE_MIN, Math.min(max, value)));
}

export interface DocsTreePrefs {
  width: number;
  collapsed: boolean;
}

/** What a stored value says (anything unreadable: the defaults). */
export function parseDocsTree(raw: string | null): DocsTreePrefs {
  const fallback = { width: DOCS_TREE_DEFAULT, collapsed: false };
  if (!raw) return fallback;
  try {
    const value = JSON.parse(raw) as Partial<DocsTreePrefs> | null;
    if (!value || typeof value !== "object") return fallback;
    const width = typeof value.width === "number" && value.width >= DOCS_TREE_MIN && value.width <= DOCS_TREE_MAX ? Math.round(value.width) : DOCS_TREE_DEFAULT;
    return { width, collapsed: value.collapsed === true };
  } catch {
    return fallback;
  }
}

export function readDocsTree(): DocsTreePrefs {
  return parseDocsTree(readPref(TREE_KEY));
}

export function writeDocsTree(prefs: DocsTreePrefs): void {
  const plain = prefs.width === DOCS_TREE_DEFAULT && !prefs.collapsed;
  writePref(TREE_KEY, plain ? null : JSON.stringify({ width: Math.round(prefs.width), collapsed: prefs.collapsed }));
}

// --- the app's own sidebar while Docs is open --------------------------------------------------------------------------

/** "rail": only the places rail (the default); "full": the channels and DMs as everywhere else. */
export type DocsAppSidebar = "rail" | "full";

const APP_SIDEBAR_KEY = "chikuwa.prefs.docsAppSidebar";

export function parseDocsAppSidebar(raw: string | null): DocsAppSidebar {
  return raw === "full" ? "full" : "rail";
}

export function readDocsAppSidebar(): DocsAppSidebar {
  return parseDocsAppSidebar(readPref(APP_SIDEBAR_KEY));
}

export function writeDocsAppSidebar(value: DocsAppSidebar): void {
  writePref(APP_SIDEBAR_KEY, value === "rail" ? null : value);
}

// --- the app's own sidebar on every other screen (2026-12-21, MOBILE_UI.md §37) --------------------------------------

/**
 * Outside Docs the channel list folds to the rail too, by my choice (the sidebar's own button, ⌘⇧\): shown by default,
 * one choice for every screen but Docs, which keeps its own (above, folded by default). Remembered on this device.
 */
const OTHER_SIDEBAR_KEY = "chikuwa.prefs.appSidebar";

export function parseAppSidebar(raw: string | null): DocsAppSidebar {
  return raw === "rail" ? "rail" : "full";
}

export function readAppSidebar(): DocsAppSidebar {
  return parseAppSidebar(readPref(OTHER_SIDEBAR_KEY));
}

export function writeAppSidebar(value: DocsAppSidebar): void {
  writePref(OTHER_SIDEBAR_KEY, value === "full" ? null : value);
}

// --- the right-hand panes ----------------------------------------------------------------------------------------------

export type DocsPaneKind = "comments" | "peek";

export const DOCS_PANE_MIN = 280;
export const DOCS_PANE_MAX = 760;
export const DOCS_PANE_DEFAULT: Readonly<Record<DocsPaneKind, number>> = { comments: 340, peek: 480 };
/** A pane beside the page leaves it at least this much; with less the pane floats over the page instead. */
export const DOCS_PANE_PAGE_MIN = 560;
/** A floating pane leaves this much of the page uncovered on its left (to see where one is, and to click back). */
export const DOCS_OVERLAY_GAP = 48;

const PANE_KEYS: Readonly<Record<DocsPaneKind, string>> = { comments: "chikuwa.prefs.docsCommentsWidth", peek: "chikuwa.prefs.docsPeekWidth" };

export function clampPaneWidth(width: number, kind: DocsPaneKind = "comments"): number {
  const value = Number.isFinite(width) ? width : DOCS_PANE_DEFAULT[kind];
  return Math.round(Math.max(DOCS_PANE_MIN, Math.min(DOCS_PANE_MAX, value)));
}

/** The width I dragged a pane to (null: never, or reset: its default, below). */
export function storedDocsPaneWidth(kind: DocsPaneKind): number | null {
  const raw = readPref(PANE_KEYS[kind]);
  if (raw === null) return null;
  const value = Number(raw);
  return Number.isFinite(value) && value >= DOCS_PANE_MIN && value <= DOCS_PANE_MAX ? Math.round(value) : null;
}

/**
 * A pane's width until I drag it: the comments 340 px; a row's peek 40 % of the page, 400–560 px (480 before the page
 * is measured), as Notion's side peek grows with the window.
 */
export function defaultDocsPaneWidth(kind: DocsPaneKind, area = 0): number {
  if (kind === "comments" || !(area > 0)) return DOCS_PANE_DEFAULT[kind];
  return Math.round(Math.max(PEEK_DEFAULT_MIN, Math.min(PEEK_DEFAULT_MAX, area * PEEK_DEFAULT_SHARE)));
}

const PEEK_DEFAULT_SHARE = 0.4;
const PEEK_DEFAULT_MIN = 400;
const PEEK_DEFAULT_MAX = 560;

export function readDocsPaneWidth(kind: DocsPaneKind, area = 0): number {
  return storedDocsPaneWidth(kind) ?? defaultDocsPaneWidth(kind, area);
}

/** Keeps a dragged width (null: back to the default, which then follows the page again). */
export function writeDocsPaneWidth(kind: DocsPaneKind, width: number | null): void {
  writePref(PANE_KEYS[kind], width === null ? null : String(clampPaneWidth(width, kind)));
}

export type DocsPaneMode = "side" | "overlay";

/**
 * Beside the page ("side") while the page keeps DOCS_PANE_PAGE_MIN next to it (and next to `reserved`: another pane
 * beside it already), else over the page ("overlay"). `area` 0 (not laid out yet, a test's DOM) counts as wide.
 */
export function docsPaneMode(area: number, pane: number, reserved = 0): DocsPaneMode {
  if (!(area > 0)) return "side";
  return area - reserved - pane >= DOCS_PANE_PAGE_MIN ? "side" : "overlay";
}

/** A floating pane's width: its own, but never past DOCS_OVERLAY_GAP from the area's left edge. */
export function docsOverlayWidth(area: number, pane: number): number {
  if (!(area > 0)) return pane;
  return Math.max(Math.min(DOCS_PANE_MIN, area), Math.min(pane, area - DOCS_OVERLAY_GAP));
}

// --- the outline -----------------------------------------------------------------------------------------------------

export const OUTLINE_WIDTH = 208;
/** The reading column (768 px and its padding) and the outline beside it, with a little air. */
export const OUTLINE_MIN_COLUMN = 1040;

/** Whether the outline stands beside a page whose column is `column` px wide (0: not laid out yet, shown). */
export function showsOutline(column: number): boolean {
  return !(column > 0) || column >= OUTLINE_MIN_COLUMN;
}

// --- keys ------------------------------------------------------------------------------------------------------------

type Keys = Pick<KeyboardEvent, "key" | "code" | "metaKey" | "ctrlKey" | "altKey" | "shiftKey" | "isComposing">;

/** The backslash key: by its place (US \, JIS ¥) or by what it types (\, ¥, and | with Shift). */
function isBackslash(event: Keys): boolean {
  return event.code === "Backslash" || event.code === "IntlYen" || event.key === "\\" || event.key === "¥" || event.key === "|";
}

/** ⌘\ (Ctrl+\ off a Mac) folds the Docs tree away or brings it back, as Notion's sidebar; ⌘⇧\ the app's sidebar. */
export function docsLayoutKey(event: Keys, mac = isMacPlatform()): "tree" | "appSidebar" | null {
  if (event.isComposing || event.altKey || !isBackslash(event)) return null;
  const mod = mac ? event.metaKey && !event.ctrlKey : event.ctrlKey && !event.metaKey;
  if (!mod) return null;
  return event.shiftKey ? "appSidebar" : "tree";
}
