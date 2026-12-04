import { expect, it } from "vitest";

import { canGo, centreKey, dismiss, emptyHistory, go, HISTORY_CAP, type Place, type PlaceHistory, placeKey, placeThread, restore, visit } from "../src/ui/placeHistory";
import { EMPTY_SEARCH } from "../src/ui/search";

const ch = (id: string, focus: string | null = null): Place<string> => ({ kind: "channel", channelId: id, focus });
const view = (name: "threads" | "saved" | "activity" | "times"): Place<string> => ({ kind: "view", view: name, search: null, filesChannelId: null });
const all = () => true;
const keys = (history: PlaceHistory<string>) => history.entries.map(placeKey);
const build = (...places: Place<string>[]) => places.reduce((h, p) => visit(h, p), emptyHistory<string>());

it("visit pushes places; back and forward move between them", () => {
  let h = build(ch("a"), view("threads"), ch("b"));
  expect(keys(h)).toEqual(["channel:a", "view:threads", "channel:b"]);
  expect(h.index).toBe(2);
  expect(canGo(h, 1, all)).toBe(false);
  expect(canGo(h, -1, all)).toBe(true);
  let moved = go(h, -1, all)!;
  expect(moved.place).toEqual(view("threads"));
  h = moved.history;
  moved = go(h, -1, all)!;
  expect(moved.place).toEqual(ch("a"));
  h = moved.history;
  expect(canGo(h, -1, all)).toBe(false);
  expect(go(h, -1, all)).toBeNull();
  moved = go(h, 1, all)!;
  expect(moved.place).toEqual(view("threads"));
  expect(moved.history.index).toBe(1);
  expect(keys(moved.history)).toEqual(["channel:a", "view:threads", "channel:b"]);
});

it("navigating elsewhere after going back drops the forward entries", () => {
  const h = build(ch("a"), ch("b"), ch("c"));
  const back = go(go(h, -1, all)!.history, -1, all)!.history; // at a
  const next = visit(back, view("saved"));
  expect(keys(next)).toEqual(["channel:a", "view:saved"]);
  expect(canGo(next, 1, all)).toBe(false);
});

it("the place being shown again (a restored entry, a reveal in the same conversation) replaces it instead of adding one", () => {
  let h = build(ch("a"), ch("b"));
  h = visit(h, ch("b", "m1"));
  expect(keys(h)).toEqual(["channel:a", "channel:b"]);
  expect(h.entries[1]).toEqual(ch("b", "m1"));
  // Restoring an entry visits it again: nothing is added and the forward entries stay.
  const back = go(h, -1, all)!;
  const shown = visit(back.history, back.place);
  expect(keys(shown)).toEqual(["channel:a", "channel:b"]);
  expect(canGo(shown, 1, all)).toBe(true);
});

it("search entries are told apart by their query; files by their channel", () => {
  const search = (q: string): Place<string> => ({ kind: "view", view: "search", search: { ...EMPTY_SEARCH, q }, filesChannelId: null });
  const files = (id: string | null): Place<string> => ({ kind: "view", view: "files", search: null, filesChannelId: id });
  const h = build(search("実験"), search("実験"), search("論文"), files(null), files("a"));
  expect(h.entries).toHaveLength(4);
});

it("keeps at most HISTORY_CAP entries, dropping the oldest", () => {
  let h = emptyHistory<string>();
  for (let i = 0; i < HISTORY_CAP + 7; i++) h = visit(h, ch(`c${i}`));
  expect(h.entries).toHaveLength(HISTORY_CAP);
  expect(h.index).toBe(HISTORY_CAP - 1);
  expect(placeKey(h.entries[0]!)).toBe("channel:c7");
  expect(placeKey(h.entries.at(-1)!)).toBe(`channel:c${HISTORY_CAP + 6}`);
  expect(visit(h, ch("x"), 3).entries.map(placeKey)).toEqual([`channel:c${HISTORY_CAP + 5}`, `channel:c${HISTORY_CAP + 6}`, "channel:x"]);
});

it("skips (and drops) entries whose conversation can no longer be shown, both ways", () => {
  const h = build(ch("a"), ch("gone"), view("activity"), ch("left"), ch("b"));
  const available = (place: Place<string>) => place.kind !== "channel" || !["gone", "left"].includes(place.channelId);
  const back = go(h, -1, available)!;
  expect(back.place).toEqual(view("activity"));
  expect(keys(back.history)).toEqual(["channel:a", "channel:gone", "view:activity", "channel:b"]);
  const back2 = go(back.history, -1, available)!;
  expect(back2.place).toEqual(ch("a"));
  expect(keys(back2.history)).toEqual(["channel:a", "view:activity", "channel:b"]);
  const forward = go(back2.history, 1, available)!;
  expect(forward.place).toEqual(view("activity"));

  // Forward over a gone entry.
  const f = go(go(h, -1, all)!.history, -1, all)!.history; // at activity, with left and b ahead
  const ahead = go(f, 1, available)!;
  expect(ahead.place).toEqual(ch("b"));
  expect(keys(ahead.history)).toEqual(["channel:a", "channel:gone", "view:activity", "channel:b"]);

  // Nothing showable behind: the button is off.
  const only = build(ch("gone"), ch("b"));
  expect(canGo(only, -1, available)).toBe(false);
  expect(go(only, -1, available)).toBeNull();
});

it("an entry equal to the current one (left behind by a skipped entry) is not a move", () => {
  const h = build(ch("a"), ch("gone"), ch("a"));
  const available = (place: Place<string>) => place.kind !== "channel" || place.channelId !== "gone";
  expect(canGo(h, -1, available)).toBe(false);
});

it("restore (the web's own Back / Forward) moves to the nearest entry of the place, keeping the rest", () => {
  let h = build(ch("c"), ch("d"), ch("e"));
  h = restore(h, ch("d"));
  expect([keys(h), h.index]).toEqual([["channel:c", "channel:d", "channel:e"], 1]);
  h = restore(h, ch("e", "m1")); // forward; the entry takes the reveal it came back with
  expect([keys(h), h.index, h.entries[2]]).toEqual([["channel:c", "channel:d", "channel:e"], 2, ch("e", "m1")]);
  h = restore(h, ch("c")); // two back at once: the nearest one of that place
  expect(h.index).toBe(0);
  // The nearest of two entries of the same place, the one behind first at equal distance.
  const twice = restore({ entries: [ch("a"), ch("b"), ch("x"), ch("b")], index: 2 }, ch("b"));
  expect(twice.index).toBe(1);
  // A place in no entry is a visit (drops what is ahead).
  h = restore(h, ch("z"));
  expect([keys(h), h.index]).toEqual([["channel:c", "channel:z"], 1]);
});

// docs/DRIVE.md §27: each folder of 「ドライブ」 is a place; its first folder completes the entry it opened as.
it("drive folders and locations are places; the first folder 「ドライブ」 lands on replaces its blank entry", () => {
  const drive = (locationId: string | null, folderId = "root", trash = false): Place<string> => ({ kind: "view", view: "drive", search: null, filesChannelId: null, drive: locationId ? { locationId, folderId, trash } : null });
  let h = build(ch("a"), drive(null), drive("lab"), drive("lab", "seminar"), drive("mine"), drive("mine", "root", true));
  expect(keys(h)).toEqual(["channel:a", "drive:lab:root", "drive:lab:seminar", "drive:mine:root", "drive:mine:root:trash"]);
  // The same folder again (a reload of it) adds nothing.
  h = visit(h, drive("mine", "root", true));
  expect(h.entries).toHaveLength(5);
  let moved = go(h, -1, all)!;
  expect(moved.place).toEqual(drive("mine"));
  moved = go(moved.history, -1, all)!;
  expect(moved.place).toEqual(drive("lab", "seminar"));
  moved = go(moved.history, -1, all)!;
  moved = go(moved.history, -1, all)!;
  expect(moved.place).toEqual(ch("a"));
  moved = go(moved.history, 1, all)!;
  expect(moved.place).toEqual(drive("lab"));
  // A folder opened after going back drops the forward entries.
  expect(keys(visit(moved.history, drive("lab", "thesis")))).toEqual(["channel:a", "drive:lab:root", "drive:lab:thesis"]);
});

// M238 (docs/MOBILE_UI.md §33): the thread beside a place, a conversation's tab and canvas, a Docs page.
const thread = (id: string, parent: string, focus: string | null = null): Place<string> => ({ kind: "channel", channelId: id, focus, thread: parent });
const tabbed = (id: string, tab: "canvas" | "tasks" | "drive", canvasId: string | null = null, parent: string | null = null): Place<string> => ({ kind: "channel", channelId: id, focus: null, tab, canvasId, thread: parent });
const docs = (pageId: string | null): Place<string> => ({ kind: "view", view: "docs", search: null, filesChannelId: null, docsPageId: pageId });
const threadsView = (parent: string | null): Place<string> => ({ kind: "view", view: "threads", search: null, filesChannelId: null, thread: parent ? { channelId: "c", parentId: parent } : null });

it("M238: opening a thread and switching to another are steps; back goes to the thread before, then without one", () => {
  const h = build(ch("a"), ch("c"), thread("c", "t1"), thread("c", "t2"));
  expect(keys(h)).toEqual(["channel:a", "channel:c", "channel:c|thread:t1", "channel:c|thread:t2"]);
  let moved = go(h, -1, all)!;
  expect(moved.place).toEqual(thread("c", "t1"));
  moved = go(moved.history, -1, all)!;
  expect(moved.place).toEqual(ch("c"));
  moved = go(moved.history, -1, all)!;
  expect(moved.place).toEqual(ch("a"));
  moved = go(moved.history, 1, all)!;
  moved = go(moved.history, 1, all)!;
  expect(moved.place).toEqual(thread("c", "t1"));
  // The same thread with another reveal in it replaces the entry, as a conversation's reveal does.
  expect(keys(visit(h, thread("c", "t2", "r9")))).toEqual(keys(h));
});

it("M238: closing a thread (dismiss) goes back to where it was opened from, keeping it ahead; opened from elsewhere, the entry becomes the conversation", () => {
  // Opened from the conversation: closing is Back (Forward opens it again).
  let h = dismiss(build(ch("a"), ch("c"), thread("c", "t1")), ch("c"));
  expect([keys(h), h.index]).toEqual([["channel:a", "channel:c", "channel:c|thread:t1"], 1]);
  expect(go(h, 1, all)!.place).toEqual(thread("c", "t1"));
  expect(go(h, -1, all)!.place).toEqual(ch("a"));
  // Opened straight (a notification from a): the entry turns into the conversation; nothing is added.
  h = dismiss(build(ch("a"), thread("c", "t1", "r1")), ch("c", "r1"));
  expect([keys(h), h.index, h.entries[1]]).toEqual([["channel:a", "channel:c"], 1, ch("c", "r1")]);
  // Switched from t1 to t2 and closed: t1 stays behind (it was a step), the forward entries stay.
  h = build(ch("c"), thread("c", "t1"), thread("c", "t2"), ch("d"));
  h = go(h, -1, all)!.history; // at t2, d ahead
  h = dismiss(h, ch("c"));
  expect([keys(h), h.index]).toEqual([["channel:c", "channel:c|thread:t1", "channel:c", "channel:d"], 2]);
  expect(go(h, -1, all)!.place).toEqual(thread("c", "t1"));
  expect(go(h, 1, all)!.place).toEqual(ch("d"));
  // Already the entry on screen (Back closed it first): nothing moves.
  const back = go(build(ch("c"), thread("c", "t1")), -1, all)!.history;
  expect(dismiss(back, ch("c"))).toEqual(back);
  // A view's thread works the same way.
  h = dismiss(build(ch("a"), threadsView(null), threadsView("t1")), threadsView(null));
  expect([keys(h), h.index]).toEqual([["channel:a", "view:threads", "view:threads|thread:t1"], 1]);
});

it("M238: a conversation's tabs and canvases are places; the canvas the tab lands on completes its entry", () => {
  let h = build(ch("c"), tabbed("c", "canvas"), tabbed("c", "canvas", "k1"), tabbed("c", "canvas", "k2"), tabbed("c", "tasks"), tabbed("c", "drive"));
  expect(keys(h)).toEqual(["channel:c", "channel:c:canvas:k1", "channel:c:canvas:k2", "channel:c:tasks", "channel:c:drive"]);
  // A canvas's comments (its thread) are a step over the canvas; centreKey leaves the thread out.
  h = visit(h, tabbed("c", "canvas", "k2", "m1"));
  expect(placeKey(h.entries.at(-1)!)).toBe("channel:c:canvas:k2|thread:m1");
  expect(centreKey(h.entries.at(-1)!)).toBe("channel:c:canvas:k2");
  expect(placeThread(h.entries.at(-1)!)).toBe("m1");
  expect(go(h, -1, all)!.place).toEqual(tabbed("c", "drive"));
});

it("M238: each Docs page is a place; the Docs view without a page is one too", () => {
  const h = build(ch("a"), docs("p1"), docs("p2"), docs(null), docs("p1"));
  expect(keys(h)).toEqual(["channel:a", "docs:p1", "docs:p2", "view:docs", "docs:p1"]);
  expect(go(go(h, -1, all)!.history, -1, all)!.place).toEqual(docs("p2"));
});
