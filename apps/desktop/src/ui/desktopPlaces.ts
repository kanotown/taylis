/**
 * 2026-10-12 (docs/MOBILE_UI.md §18.2): where Desktop / Web puts each place — an icon in the places rail, a row near the
 * sidebar's top, or only under 「その他」 — and whether the rail shows at all. Mine on every device (UserMe.desktop_places),
 * apart from UserMe.nav_items: the phones' tiles no longer follow the desktop's placement (nav_items keeps the shared
 * order and the phones' visibility).
 */
import type { UserMe, WorkspaceSettingsOut } from "../api/types";
import { fullNavItems, type NavItem, reorderNavItems, shownNavItems } from "./navItems";

export type PlaceSpot = "rail" | "sidebar" | "hidden";
export type DesktopPlaces = NonNullable<UserMe["desktop_places"]>;
/**
 * M258 (docs/MOBILE_UI.md §35.6): the workspace's own default spots, set by an administrator (WorkspaceSettingsOut,
 * bootstrap and workspace.settings_updated). A place I put somewhere stays mine; the others follow this, then the app's.
 */
export type WorkspacePlaces = NonNullable<WorkspaceSettingsOut["default_desktop_places"]>;

/** The desktop's own places after the nav items: the Times feed and my own Times (MOBILE_UI.md §18.5). */
export const TIMES_PLACE_KEYS: readonly string[] = ["times-feed", "my-times"];

/**
 * 2026-12-19 (MOBILE_UI.md §35): 「DM」, the desktop's own place before the nav items. It switches the sidebar to the
 * recent DMs (search, last line, unread) and back; it has a spot like the others but keeps its place at the top.
 */
export const DM_PLACE_KEY = "dms";

/**
 * M252 (docs/AI.md §18.5): 「AI の仕事」, the desktop's own place after the Times places (the phones only receive the
 * answers for now). Not chosen: only under 「その他」; not dragged (it is not one of the shared nav items).
 */
export const AI_JOBS_PLACE_KEY = "ai-jobs";

/**
 * M253 (docs/AI.md §15.17): 「関連研究」, the databases the AI's paper tasks fill, the desktop's own place between the Times
 * places and 「AI の仕事」. Not chosen: in the rail (asked for there, 2026-12-19); not dragged.
 */
export const RELATED_PLACE_KEY = "related";

/**
 * Not chosen (§35.3, 2026-12-19, fewer than before): DM, 通知, 保存済み (§35.9, 2026-12-21: right under 通知), Times
 * フィード, カレンダー, ドキュメント, ドライブ, 在室状況 and (M253, while AI is on) 関連研究 stand in the rail; スレッド and 下書き
 * are sidebar rows (under ⌘K / 未読); everything else is only under 「その他」 until placed.
 */
const DEFAULT_SPOTS: Readonly<Record<string, PlaceSpot>> = {
  [DM_PLACE_KEY]: "rail",
  activity: "rail",
  saved: "rail",
  "times-feed": "rail",
  calendar: "rail",
  docs: "rail",
  drive: "rail",
  attendance: "rail",
  [RELATED_PLACE_KEY]: "rail",
  threads: "sidebar",
  drafts: "sidebar",
};

/** The app's own default spot (what the administrator's 「アイコン列の既定」 starts from). */
export function appDefaultSpot(key: string): PlaceSpot {
  return DEFAULT_SPOTS[key] ?? "hidden";
}

/** The default spot here: the workspace's (M258) when it names `key`, else the app's. */
export function defaultSpot(key: string, workspace?: WorkspacePlaces | null): PlaceSpot {
  return workspace?.items?.find((entry) => entry.key === key)?.place ?? appDefaultSpot(key);
}

/** Whether the rail shows (null / a server without the setting: yes). */
export function railShown(stored: DesktopPlaces | null | undefined): boolean {
  return stored?.rail ?? true;
}

/** Where I put `key` (else the workspace's default, else the app's). */
export function chosenSpot(stored: DesktopPlaces | null | undefined, key: string, workspace?: WorkspacePlaces | null): PlaceSpot {
  const item = stored?.items?.find((entry) => entry.key === key);
  return item ? item.place : defaultSpot(key, workspace);
}

/** Where `key` is drawn now: with the rail hidden, its places are sidebar rows. */
export function shownSpot(stored: DesktopPlaces | null | undefined, key: string, workspace?: WorkspacePlaces | null): PlaceSpot {
  const spot = chosenSpot(stored, key, workspace);
  return spot === "rail" && !railShown(stored) ? "sidebar" : spot;
}

/** `stored` with `key` put at `spot` (the other items, unknown keys too, kept in their order). */
export function withSpot(stored: DesktopPlaces | null | undefined, key: string, spot: PlaceSpot): DesktopPlaces {
  const items = [...(stored?.items ?? [])];
  const at = items.findIndex((entry) => entry.key === key);
  if (at >= 0) items[at] = { key, place: spot };
  else items.push({ key, place: spot });
  return { ...stored, rail: railShown(stored), items };
}

/** `stored` with the rail shown or hidden. */
export function withRail(stored: DesktopPlaces | null | undefined, rail: boolean): DesktopPlaces {
  return { ...stored, rail, items: [...(stored?.items ?? [])] };
}

/**
 * 設定の「元に戻す」 for the places: the rail and every place back to their defaults (null), the Times section's position
 * kept (it is the sidebar's order, not a place's spot).
 */
export function withDefaultPlaces(stored: DesktopPlaces | null | undefined): DesktopPlaces | null {
  return stored?.times_before ? { rail: true, items: [], times_before: stored.times_before } : null;
}

/** Whether any place or the rail differs from the defaults (the Times section's position aside). */
export function placesChosen(stored: DesktopPlaces | null | undefined): boolean {
  return !!stored && (!railShown(stored) || (stored.items ?? []).length > 0);
}

// --- the places' order (2026-10-13, MOBILE_UI.md §18.2) ----------------------------------------------------------

/**
 * Whether a place reorders by dragging its rail icon or sidebar row: the nav items, whose order is nav_items' (shared
 * with the phones, the settings' list); DM stays before them (§35), the Times feed and my own Times after them (§18.5),
 * then 「関連研究」 (M253) and 「AI の仕事」 (M252).
 */
export function placeMovable(key: string): boolean {
  return key !== DM_PLACE_KEY && key !== RELATED_PLACE_KEY && key !== AI_JOBS_PLACE_KEY && !TIMES_PLACE_KEYS.includes(key);
}

/**
 * nav_items after dropping the place `dragged` before (`after` false) or after `target` (both shown nav items, in the
 * rail or among the sidebar rows): `dragged` moves next to `target` in the one order, the other items (places elsewhere,
 * the phones' items, unknown keys) keep their slots. null when nothing moves (the same key, an unknown one, its own spot).
 */
export function navItemsAfterPlaceDrop(stored: readonly NavItem[] | null | undefined, implemented: readonly string[], dragged: string, target: string, after: boolean): NavItem[] | null {
  const full = fullNavItems(stored);
  const keys = shownNavItems(full, "desktop", implemented).map((item) => item.key);
  if (dragged === target || !keys.includes(dragged) || !keys.includes(target)) return null;
  const order = keys.filter((key) => key !== dragged);
  order.splice(order.indexOf(target) + (after ? 1 : 0), 0, dragged);
  if (order.every((key, index) => key === keys[index])) return null;
  return reorderNavItems(full, order, "desktop", implemented);
}

// --- where the Times section stands (2026-10-12, TIMES_FEED.md §7) -------------------------------------------------

/** The Times section's key among the sidebar's sections ("favorites", my own sections' ids, "channels", "dms"). */
export const TIMES_SECTION = "times";
/** After every section. */
export const SECTIONS_END = "end";
/** Not chosen (or its section is gone): right above 「チャンネル」. */
export const DEFAULT_TIMES_BEFORE = "channels";

/** The section the Times section stands before (`SECTIONS_END`: after them all); a gone section's id reads as the default. */
export function timesAnchor(stored: DesktopPlaces | null | undefined, keys: readonly string[]): string {
  const chosen = stored?.times_before;
  return chosen && (chosen === SECTIONS_END || keys.includes(chosen)) ? chosen : DEFAULT_TIMES_BEFORE;
}

/**
 * `keys` (the sidebar's sections in order, without Times) with Times put in its place. Pass every section that could
 * show (お気に入り too while empty), so an anchor on one that is not drawn now still lands where it would be.
 */
export function withTimesPlaced(keys: readonly string[], anchor: string): string[] {
  const rest = keys.filter((key) => key !== TIMES_SECTION);
  const at = anchor === SECTIONS_END ? rest.length : rest.indexOf(anchor);
  rest.splice(at < 0 ? rest.length : at, 0, TIMES_SECTION);
  return rest;
}

/** The anchor that puts Times before (`after` false) or after `target` among the `shown` sections. */
export function timesAnchorAt(shown: readonly string[], target: string, after: boolean): string {
  const rest = shown.filter((key) => key !== TIMES_SECTION);
  if (!after) return target;
  return rest[rest.indexOf(target) + 1] ?? SECTIONS_END;
}

/** The anchor after 上へ (-1) / 下へ (+1) on the Times section among the `shown` sections; null at that end. */
export function timesAnchorMoved(shown: readonly string[], step: -1 | 1): string | null {
  const at = shown.indexOf(TIMES_SECTION);
  if (at < 0) return null;
  const neighbour = shown[at + step];
  if (neighbour === undefined) return null;
  return timesAnchorAt(shown, neighbour, step > 0);
}

/** `stored` with the Times section before `anchor` (the default anchor is stored as null). */
export function withTimesBefore(stored: DesktopPlaces | null | undefined, anchor: string): DesktopPlaces {
  return { ...stored, rail: railShown(stored), items: [...(stored?.items ?? [])], times_before: anchor === DEFAULT_TIMES_BEFORE ? null : anchor };
}
