import type { SearchParams } from "./search";

/**
 * M67: the wide layout's back / forward (Slack's ← →, ⌘[ / ⌘], Alt+← / →). A history of *places*: a conversation
 * (optionally the message it was revealed at) or a top-level view of the centre column. The pins pane and dialogs are not
 * places. Kept in memory for one workspace's screen; never in browser storage.
 *
 * M238 (docs/MOBILE_UI.md §33): the thread open beside a conversation (or beside 「スレッド」 / the Times feed) is part of
 * the place, so opening a thread or switching to another one is a step (Slack); closing it is no step of its own
 * (`dismiss`: the entry before, when that is the same screen without the thread, else the entry is replaced). A
 * conversation's tab (「キャンバス」 with its canvas, 「タスク」, 「ドライブ」) and each Docs page are places too.
 *
 * Pure: MainScreen records the place on screen with `visit` (or `dismiss`) and moves with `go`.
 */

export type PlaceView = "threads" | "saved" | "activity" | "drafts" | "files" | "reminders" | "search" | "canvases" | "calendar" | "tasks" | "deadlines" | "times" | "reservations" | "lending" | "docs" | "attendance" | "actions" | "drive" | "ai-jobs" | "related";

/** docs/DRIVE.md §27: where 「ドライブ」 is — a location's folder, or its trash. */
export interface DrivePlace {
  locationId: string;
  folderId: string;
  trash: boolean;
  /** AL2 (docs/ALBUMS.md §10.1): the list of every album (「アルバム」 at the top of the locations column). */
  albums?: boolean;
}

/** M238: a conversation's tab other than 「メッセージ」 (the wide layout's header tabs). */
export type PlaceTab = "canvas" | "tasks" | "drive";

/** M238: the thread open in the pane beside a view's list. */
export interface PlaceThread {
  channelId: string;
  parentId: string;
}

export type Place<F = unknown> =
  | {
      kind: "channel";
      channelId: string;
      /** The reveal it was left at (the controller's message focus), or none. */
      focus: F | null;
      /** M238: the thread open beside it (its parent id), or none. */
      thread?: string | null;
      /** M238: the tab it shows (absent or null: 「メッセージ」). */
      tab?: PlaceTab | null;
      /** M238: 「キャンバス」's canvas (null: the tab's own choice, the conversation's canvas or the newest). */
      canvasId?: string | null;
    }
  | {
      kind: "view";
      view: PlaceView;
      /** "search": its query. */
      search: SearchParams | null;
      /** "files": the channel it is scoped to. */
      filesChannelId: string | null;
      /** "drive" (§27): the folder (each folder is a place of its own); null until 「ドライブ」 has chosen one. */
      drive?: DrivePlace | null;
      /** M238, "docs": the page on screen (each page is a place of its own); null: none chosen. */
      docsPageId?: string | null;
      /** M238, "threads" / "times": the thread open beside the list. */
      thread?: PlaceThread | null;
    };

export interface PlaceHistory<F = unknown> {
  entries: Place<F>[];
  /** The entry on screen; -1 while empty. */
  index: number;
}

export const HISTORY_CAP = 50;

export const emptyHistory = <F>(): PlaceHistory<F> => ({ entries: [], index: -1 });

/**
 * What the centre column shows, without the thread beside it: a conversation (on its tab; 「キャンバス」 with its canvas)
 * or a view (a search by its query, 「ファイル」 by its channel, a folder of 「ドライブ」, a Docs page). M75's view lists,
 * a canvas and a Docs page keep their scroll position under this key.
 */
export function centreKey(place: Place<unknown>): string {
  if (place.kind === "channel") {
    const tab = place.tab ?? null;
    if (!tab) return `channel:${place.channelId}`;
    return `channel:${place.channelId}:${tab}${tab === "canvas" && place.canvasId ? `:${place.canvasId}` : ""}`;
  }
  if (place.view === "search") return `search:${JSON.stringify(place.search)}`;
  if (place.view === "files") return `files:${place.filesChannelId ?? ""}`;
  if (place.view === "drive" && place.drive) return place.drive.albums ? "drive:albums" : `drive:${place.drive.locationId}:${place.drive.folderId}${place.drive.trash ? ":trash" : ""}`;
  if (place.view === "docs" && place.docsPageId) return `docs:${place.docsPageId}`;
  return `view:${place.view}`;
}

/** M238: the thread beside the place (its parent id), or null. */
export function placeThread(place: Place<unknown>): string | null {
  if (place.kind === "channel") return place.thread ?? null;
  return place.thread?.parentId ?? null;
}

/**
 * Which place it is: the centre (`centreKey`) and the thread beside it. A conversation is one place whatever message it
 * was revealed at (that is replaced, not added).
 */
export function placeKey(place: Place<unknown>): string {
  const thread = placeThread(place);
  return thread ? `${centreKey(place)}|thread:${thread}` : centreKey(place);
}

/**
 * The same place as the entry on screen (replaced, not added): the same key, or 「ドライブ」 opened before it chose its
 * folder taking that folder (the first folder it lands on is where it opened, not a step to go back from).
 */
function samePlace(current: Place<unknown>, place: Place<unknown>): boolean {
  if (placeKey(current) === placeKey(place)) return true;
  // M238: likewise 「キャンバス」 opened without a canvas named takes the canvas it shows.
  if (current.kind === "channel" && place.kind === "channel") {
    return current.channelId === place.channelId && current.tab === "canvas" && place.tab === "canvas" && !current.canvasId && (current.thread ?? null) === (place.thread ?? null);
  }
  return current.kind === "view" && current.view === "drive" && !current.drive && place.kind === "view" && place.view === "drive";
}

/**
 * The place now on screen. The same place as the current entry replaces it (consecutive duplicates are not stored, and
 * a conversation keeps its latest reveal); another drops the forward entries, goes on top, and the oldest go past the cap.
 */
export function visit<F>(history: PlaceHistory<F>, place: Place<F>, cap = HISTORY_CAP): PlaceHistory<F> {
  const current = history.entries[history.index];
  if (current && samePlace(current, place)) {
    const entries = history.entries.slice();
    entries[history.index] = place;
    return { entries, index: history.index };
  }
  const entries = [...history.entries.slice(0, history.index + 1), place];
  const drop = Math.max(0, entries.length - cap);
  return { entries: entries.slice(drop), index: entries.length - 1 - drop };
}

/**
 * M238: the thread beside the place on screen was closed (✕, Esc, its ← button, its root deleted): no step of its own.
 * When the entry before is that same place without the thread (the thread was opened from it), the history goes back
 * to it and the thread stays ahead for Forward (closing is Back then); otherwise the current entry becomes the place
 * without the thread (a thread opened straight from elsewhere: a notification, a permalink, an activity row).
 */
export function dismiss<F>(history: PlaceHistory<F>, place: Place<F>, cap = HISTORY_CAP): PlaceHistory<F> {
  const current = history.entries[history.index];
  const key = placeKey(place);
  if (!current || placeKey(current) === key) return visit(history, place, cap);
  const entries = history.entries.slice();
  const before = history.entries[history.index - 1];
  if (before && placeKey(before) === key) {
    entries[history.index - 1] = place;
    return { entries, index: history.index - 1 };
  }
  entries[history.index] = place;
  return { entries, index: history.index };
}

/** The nearest entry in that direction that can be shown and is not where we are (-1 when none). */
function target<F>(history: PlaceHistory<F>, step: -1 | 1, available: (place: Place<F>) => boolean): number {
  const current = history.entries[history.index];
  const here = current ? placeKey(current) : null;
  for (let i = history.index + step; i >= 0 && i < history.entries.length; i += step) {
    const place = history.entries[i]!;
    if (available(place) && placeKey(place) !== here) return i;
  }
  return -1;
}

export function canGo<F>(history: PlaceHistory<F>, step: -1 | 1, available: (place: Place<F>) => boolean): boolean {
  return target(history, step, available) >= 0;
}

/**
 * Back (-1) or forward (+1): the nearest place that can be shown (a conversation left, deleted or no longer readable is
 * skipped). The entries passed over are dropped, so they are not offered again. Null when there is nowhere to go.
 */
export function go<F>(history: PlaceHistory<F>, step: -1 | 1, available: (place: Place<F>) => boolean): { history: PlaceHistory<F>; place: Place<F> } | null {
  const to = target(history, step, available);
  if (to < 0) return null;
  const lo = Math.min(to, history.index);
  const hi = Math.max(to, history.index);
  // Keep the two ends, drop what lies strictly between them.
  const entries = [...history.entries.slice(0, lo + 1), ...history.entries.slice(hi)];
  const index = step < 0 ? lo : lo + 1;
  return { history: { entries, index }, place: entries[index]! };
}

/**
 * The web's own Back / Forward (popstate) put `place` back on screen: the entry it came from, not a new visit. The
 * nearest entry of that place (the one just behind or ahead first) becomes the current one, taking its latest reveal,
 * and nothing is dropped, so the in-app arrows go on from there. Only a place found nowhere is recorded as a visit.
 */
export function restore<F>(history: PlaceHistory<F>, place: Place<F>, cap = HISTORY_CAP): PlaceHistory<F> {
  const key = placeKey(place);
  const { entries, index } = history;
  for (let distance = 0; distance < entries.length; distance++) {
    for (const i of distance === 0 ? [index] : [index - distance, index + distance]) {
      const entry = entries[i];
      if (!entry || placeKey(entry) !== key) continue;
      const next = entries.slice();
      next[i] = place;
      return { entries: next, index: i };
    }
  }
  return visit(history, place, cap);
}
