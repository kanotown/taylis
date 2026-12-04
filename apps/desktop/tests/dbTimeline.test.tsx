// @vitest-environment jsdom
/**
 * M231 (WIKI.md §34.3-12, §34.22): the timeline — its window and the query it sends (`range` with the end date and
 * the rows without a date), the bars (one date with its end, or two dates), dragging a bar (move, either end, a click
 * opens), the keyboard, a new row dragged across empty days, the undo notice, lanes by groups, the arrows of a
 * relation to the database itself, the scales, the layout's settings, readers, a narrow screen's agenda, and the pure
 * rules behind them (window, ticks, spans, writes, arrows, agenda).
 */
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { DatabaseOut, DbGroupOut, DbProperty, DbRow, DbRowQuery, DbRowQueryOut, DbView } from "../src/api/types";
import type { AppController } from "../src/state/app";
import { Store } from "../src/sync/store";
import { COMPACT_QUERY } from "../src/ui/compact";
import { DatabaseView, newView } from "../src/ui/DatabaseView";
import {
  arrowPath,
  arrowProps,
  arrowsOf,
  barSpan,
  before,
  DAY_PX,
  dragWrite,
  mondayOf,
  newRowDates,
  shortRange,
  ticks,
  timelineAgenda,
  timelineWindow,
  WINDOW_DAYS,
} from "../src/ui/dbTimelineLayout";
import { addDays, todayIso, viewBody, viewDiffers } from "../src/ui/wikiDb";

let compactScreen = false;
beforeEach(() => {
  compactScreen = false;
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: query === COMPACT_QUERY ? compactScreen : false, addEventListener: () => {}, removeEventListener: () => {} }));
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
});

const settle = (ms = 40) => act(async () => { await new Promise((resolve) => setTimeout(resolve, ms)); });

const p = (id: string, name: string, type: DbProperty["type"], extra: Partial<DbProperty> = {}): DbProperty => ({ id, name, type, options: [], number_format: null, relation: null, status: false, ...extra });
const PROPS: DbProperty[] = [
  p("title", "", "title"),
  p("when", "期間", "date"),
  p("start", "開始", "date"),
  p("end", "終了", "date"),
  p("stage", "段階", "select", { options: [{ id: "o1", name: "計画", color: "gray" }, { id: "o2", name: "実施", color: "blue" }] }),
  p("note", "メモ", "text"),
  p("after", "先行", "relation", { relation: { database_id: "db", database_title: "計画", pair_id: null, primary: true } }),
  p("other", "論文", "relation", { relation: { database_id: "elsewhere", database_title: "論文", pair_id: null, primary: true } }),
  p("made", "作成日時", "created_time"),
];
const prop = (id: string) => PROPS.find((x) => x.id === id)!;

const T = todayIso();
const day = (n: number) => addDays(T, n);
const range = (a: number, b: number | null = null) => ({ start: day(a), end: b === null ? null : day(b), time: false });

const row = (id: string, title: string, props: Record<string, unknown>, extra: Partial<DbRow> = {}): DbRow => ({
  id, database_id: "db", title, icon: null, position: id, version: 1, head_rev_id: "r", props: props as DbRow["props"], relations: {}, hidden_relations: [],
  created_at: "2026-10-01T00:00:00Z", created_by: "u1", updated_at: "2026-10-01T00:00:00Z", updated_by: "u1", ...extra,
});

const view = (extra: Partial<DbView>): DbView => ({ id: "t", name: "", type: "timeline", columns: [{ prop_id: "title", hidden: false }, { prop_id: "note", hidden: false }], sort: [], filter: null, date_prop_id: "when", group_by: null, cover: "body", card_size: "medium", end_prop_id: null, zoom: "month", arrows_by: null, ...extra });

const R1 = row("r1", "設計", { when: range(1, 3), stage: "o1", note: "下書き" });
const R2 = row("r2", "実験", { when: range(5, 9), stage: "o2" }, { relations: { after: ["r1"] } });
const R3 = row("r3", "雑務", { stage: "o1" });

function database(views: DbView[], level: DatabaseOut["my_level"] = "edit"): DatabaseOut {
  return { page_id: "db", schema_version: 3, properties: PROPS, views, my_level: level, row_count: 3, locked: false, limits: { rows: 5000, properties: 50, options: 200, views: 20, page_views: 100 } };
}

const plain = (): DbRowQueryOut => ({ rows: [R1, R2, R3], refs: [], total: 3, next_cursor: null, schema_version: 3 });

function setup(views: DbView[], answer: (q: DbRowQuery) => DbRowQueryOut = plain, level: DatabaseOut["my_level"] = "edit") {
  const queries: DbRowQuery[] = [];
  const all = [R1, R2, R3];
  const fake = {
    wikiDatabase: vi.fn(async () => database(views, level)),
    queryWikiRows: vi.fn(async (_id: string, q: DbRowQuery) => { queries.push(q); return answer(q); }),
    createWikiRow: vi.fn(async () => ({ row: row("r9", "", {}), refs: [] })),
    setWikiCells: vi.fn(async (rowId: string, values: Record<string, unknown>) => {
      const found = all.find((r) => r.id === rowId)!;
      return { row: { ...found, props: { ...found.props, ...values } as DbRow["props"] }, refs: [] };
    }),
    putWikiView: vi.fn(async () => database(views, level)),
  };
  const store = new Store();
  store.upsertUser({ id: "u1", username: "kano", display_name: "加納", role: "member", created_at: "", updated_at: "", deactivated_at: null });
  const errors: unknown[] = [];
  const notices: Array<{ text: string | null; action: { label: string; run: () => void } | null }> = [];
  const controller = { store, api: fake, engine: null, isGuest: false, setError: (e: unknown) => errors.push(e), setNotice: (text: string | null, action = null) => notices.push({ text, action }) } as unknown as AppController;
  const opened: string[] = [];
  render(<DatabaseView controller={controller} databaseId="db" compact={compactScreen} renderPeek={(id) => <div data-peeked={id} />} onOpenRowPage={(id) => opened.push(id)} />);
  return { fake, queries, errors, notices, opened };
}

const bar = (id: string) => document.querySelector(`[data-bar='${id}']`) as SVGGElement;
const svg = () => document.querySelector("[data-timeline-svg]") as SVGSVGElement;
const px = DAY_PX.month;

describe("the pure rules", () => {
  it("windows start on a Monday, a month's or a quarter's first day, around the anchor", () => {
    const week = timelineWindow("2026-12-04", "week");
    expect(week.start).toBe(mondayOf(addDays("2026-12-04", -Math.floor(WINDOW_DAYS.week / 3))));
    expect(new Date(week.start).getDay()).toBe(1);
    expect(week.days).toBe(364);
    expect(week.end).toBe(addDays(week.start, 363));
    expect(timelineWindow("2026-12-04", "month").start.slice(8)).toBe("01");
    expect(["01", "04", "07", "10"]).toContain(timelineWindow("2026-12-04", "quarter").start.slice(5, 7));
    expect(timelineWindow("2026-12-04", "day").start <= "2026-12-04").toBe(true);
    expect(mondayOf("2026-12-06")).toBe("2026-11-30");
  });

  it("ticks: months over days, years over quarters, from their first day in the window", () => {
    const win = { start: "2026-11-30", end: "2026-12-13", days: 14 };
    const { top, bottom } = ticks(win, "day");
    expect(bottom).toHaveLength(14);
    expect(top.map((t) => t.day)).toEqual(["2026-11-01", "2026-12-01"]);
    expect(top[0]).toMatchObject({ x: 0, width: DAY_PX.day });
    expect(top[1]).toMatchObject({ x: DAY_PX.day, width: 13 * DAY_PX.day });
    const quarters = ticks({ start: "2026-01-01", end: "2027-12-31", days: 730 }, "quarter");
    expect(quarters.bottom).toHaveLength(8);
    expect(quarters.top.map((t) => t.day)).toEqual(["2026-01-01", "2027-01-01"]);
  });

  it("a bar: a date with its end, or a start up to another date's end", () => {
    expect(barSpan(prop("when"), null, R1)).toEqual([day(1), day(3)]);
    expect(barSpan(prop("when"), null, R3)).toBeNull();
    const two = row("x", "", { start: range(1), end: range(4, 6) });
    expect(barSpan(prop("start"), prop("end"), two)).toEqual([day(1), day(6)]);
    // No end, or one before the start: the start's own span. No start: no bar.
    expect(barSpan(prop("start"), prop("end"), row("x", "", { start: range(1, 2) }))).toEqual([day(1), day(2)]);
    expect(barSpan(prop("start"), prop("end"), row("x", "", { start: range(3), end: range(1) }))).toEqual([day(3), day(3)]);
    expect(barSpan(prop("start"), prop("end"), row("x", "", { end: range(3) }))).toBeNull();
  });

  it("what a drag writes: the whole bar, either end (never past the other), times kept", () => {
    const when = prop("when");
    expect(dragWrite(when, null, R1, "move", 2)).toEqual({ when: range(3, 5) });
    expect(dragWrite(when, null, R1, "start", -2)).toEqual({ when: range(-1, 3) });
    expect(dragWrite(when, null, R1, "start", 5)).toEqual({ when: range(3) }); // a one-day date at its end
    expect(dragWrite(when, null, R1, "end", 4)).toEqual({ when: range(1, 7) });
    expect(dragWrite(when, null, R1, "end", -9)).toEqual({ when: range(1) });
    expect(dragWrite(when, null, R1, "move", 0)).toBeNull();
    // One day: dragging its start earlier makes a range; later does nothing.
    const one = row("x", "", { when: range(2) });
    expect(dragWrite(when, null, one, "start", -1)).toEqual({ when: range(1, 2) });
    expect(dragWrite(when, null, one, "start", 1)).toBeNull();
    expect(dragWrite(when, null, one, "end", 2)).toEqual({ when: range(2, 4) });
    // A time keeps its hour.
    const timed = row("x", "", { when: { start: "2026-12-04T09:30:00+09:00", end: null, time: true } });
    const moved = dragWrite(when, null, timed, "move", 1)!.when!;
    expect(moved.time).toBe(true);
    expect(new Date(moved.start).getTime() - new Date("2026-12-04T09:30:00+09:00").getTime()).toBe(86_400_000);
    // Two dates: both move; the end date takes a new last day; an empty end is written.
    const [start, end] = [prop("start"), prop("end")];
    const two = row("x", "", { start: range(1), end: range(4) });
    expect(dragWrite(start, end, two, "move", 3)).toEqual({ start: range(4), end: range(7) });
    expect(dragWrite(start, end, two, "end", -1)).toEqual({ end: range(3) });
    expect(dragWrite(start, end, two, "start", 2)).toEqual({ start: range(3) });
    expect(dragWrite(start, end, row("x", "", { start: range(1) }), "end", 2)).toEqual({ end: range(3) });
    expect(dragWrite(start, end, row("x", "", { start: range(1) }), "move", 1)).toEqual({ start: range(2) });
    const ranged = row("x", "", { start: range(1), end: range(4, 6) });
    expect(dragWrite(start, end, ranged, "end", 1)).toEqual({ end: range(4, 7) });
    expect(dragWrite(start, end, ranged, "end", -4)).toEqual({ end: range(2) });
  });

  it("new rows' dates, undo's values, arrows, the relations they may follow, the agenda", () => {
    expect(newRowDates(prop("when"), null, day(5), day(2))).toEqual({ when: range(2, 5) });
    expect(newRowDates(prop("when"), null, day(2), day(2))).toEqual({ when: range(2) });
    expect(newRowDates(prop("start"), prop("end"), day(1), day(3))).toEqual({ start: range(1), end: range(3) });
    expect(newRowDates(prop("start"), prop("end"), day(1), day(1))).toEqual({ start: range(1) });
    expect(before(R1, { when: 1, end: 2 })).toEqual({ when: range(1, 3), end: null });

    expect(arrowPath({ x1: 0, x2: 40, y: 10 }, { x1: 100, x2: 140, y: 44 })).toBe("M40,10 H48 V44 H100");
    expect(arrowPath({ x1: 0, x2: 40, y: 10 }, { x1: 20, x2: 60, y: 44 })).toBe("M40,10 H48 V30 H12 V44 H20");
    const boxes = new Map([["r1", { x1: 0, x2: 40, y: 10 }], ["r2", { x1: 100, x2: 140, y: 44 }], ["r4", { x1: 10, x2: 30, y: 78 }]]);
    const rows = [R1, R2, row("r4", "", {}, { relations: { after: ["r1", "r4", "gone"] } })];
    expect(arrowsOf(rows, "after", boxes).map((a) => [a.from, a.to, a.late])).toEqual([["r1", "r2", false], ["r1", "r4", true]]);
    expect(arrowsOf(rows, null, boxes)).toEqual([]);
    expect(arrowProps(database([])).map((x) => x.id)).toEqual(["after"]);

    const parts = timelineAgenda([R2, R1, R3], prop("when"), null, "month");
    expect(parts.flatMap((part) => part.items.map((i) => i.rowId))).toEqual(["r1", "r2"]);
    expect(parts[0]!.key.slice(8)).toBe("01");
    const weeks = timelineAgenda([R1, R2], prop("when"), null, "week");
    expect(weeks.every((part) => new Date(part.key).getDay() === 1)).toBe(true);
    expect(shortRange("2026-12-01", "2026-12-05", "2026-12-04")).toBe("12/1 → 12/5");
    expect(shortRange("2026-12-01", "2026-12-01", "2026-12-04")).toBe("12/1");
    expect(shortRange("2027-01-02", "2027-01-09", "2026-12-04")).toBe("2027/1/2 → 2027/1/9");
  });

  it("a timeline view's body and differences; other views keep their shape", () => {
    const saved = view({ end_prop_id: "end", zoom: "week", arrows_by: "after" });
    expect(viewBody(saved)).toMatchObject({ type: "timeline", date_prop_id: "when", end_prop_id: "end", zoom: "week", arrows_by: "after" });
    expect(viewDiffers(saved, viewBody(saved))).toBe(false);
    expect(viewDiffers(saved, { ...viewBody(saved), zoom: "day" })).toBe(true);
    expect(viewDiffers(saved, { ...viewBody(saved), end_prop_id: null })).toBe(true);
    expect(viewDiffers(saved, { ...viewBody(saved), arrows_by: null })).toBe(true);
    const table = viewBody(view({ type: "table", zoom: null, end_prop_id: null, arrows_by: null }));
    expect("zoom" in table || "end_prop_id" in table || "arrows_by" in table).toBe(false);
    const made = newView(database([]), "timeline");
    expect(made).toMatchObject({ type: "timeline", date_prop_id: "when", end_prop_id: null, zoom: "month", arrows_by: null });
    expect(made.columns!.filter((c) => !c.hidden).map((c) => c.prop_id)).toEqual(["title"]);
  });
});

describe("the timeline", () => {
  it("asks for its window with the rows without a date, and draws a bar per dated row", async () => {
    const { queries } = setup([view({})]);
    await settle();
    const win = timelineWindow(T, "month");
    expect(queries[0]).toMatchObject({ view_id: "t", limit: 1000, grouped: false, range: { prop_id: "when", start: win.start, end: win.end, end_prop_id: null, undated: true } });
    expect(bar("r1").getAttribute("data-start")).toBe(day(1));
    expect(bar("r1").getAttribute("data-end")).toBe(day(3));
    // The title and the shown property ride on the bar (not its own dates); the bar says its dates to screen readers.
    expect(bar("r1").textContent).toContain("設計 · 下書き");
    const label = bar("r1").querySelector("text")?.textContent ?? "";
    expect(label.startsWith("設計 · 下書き · 計画")).toBe(true); // properties the view does not list show (as a table's)
    expect(label).not.toContain(day(1).replace(/-/g, "/"));
    expect(bar("r1").getAttribute("aria-label")).toContain("設計");
    expect(bar("r3")).toBeNull();
    // Today's line; the scale; 「日付なし（1）」 lists the row without a date.
    expect(document.querySelector("[data-today]")).not.toBeNull();
    expect(screen.getByRole("button", { name: "月" }).getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(screen.getByRole("button", { name: "日付なし（1）" }));
    await settle();
    expect(document.querySelector("[data-undated='r3']")).not.toBeNull();
    expect(screen.getByRole("tab", { name: /タイムライン/ })).toBeTruthy();
  });

  it("a bar dragged moves both ends in one write; 「元に戻す」 writes the old dates back; an edge changes one end", async () => {
    const { fake, notices } = setup([view({})]);
    await settle();
    const rect = bar("r1").querySelector("rect") as SVGRectElement;
    fireEvent.pointerDown(rect, { pointerId: 1, button: 0, clientX: 100 });
    fireEvent.pointerMove(svg(), { pointerId: 1, clientX: 100 + 3 * px });
    expect(bar("r1").getAttribute("data-start")).toBe(day(4)); // shown while dragging
    fireEvent.pointerUp(svg(), { pointerId: 1, clientX: 100 + 3 * px });
    await settle();
    expect(fake.setWikiCells).toHaveBeenCalledWith("r1", { when: range(4, 6) }, expect.any(String));
    expect(bar("r1").getAttribute("data-start")).toBe(day(4));
    const notice = notices.at(-1)!;
    expect(notice.text).toBe("「設計」の日付を変更しました");
    act(() => notice.action!.run());
    await settle();
    expect(fake.setWikiCells).toHaveBeenLastCalledWith("r1", { when: range(1, 3) }, expect.any(String));
    // The right edge: only the end.
    const edge = bar("r2").querySelector("[data-edge='end']") as SVGRectElement;
    fireEvent.pointerDown(edge, { pointerId: 2, button: 0, clientX: 300 });
    fireEvent.pointerMove(svg(), { pointerId: 2, clientX: 300 + 2 * px });
    fireEvent.pointerUp(svg(), { pointerId: 2, clientX: 300 + 2 * px });
    await settle();
    expect(fake.setWikiCells).toHaveBeenLastCalledWith("r2", { when: range(5, 11) }, expect.any(String));
  });

  it("a click opens the row; the keyboard moves a focused bar and writes once it settles", async () => {
    const { fake } = setup([view({})]);
    await settle();
    const rect = bar("r1").querySelector("rect") as SVGRectElement;
    fireEvent.pointerDown(rect, { pointerId: 1, button: 0, clientX: 50 });
    fireEvent.pointerUp(svg(), { pointerId: 1, clientX: 51 });
    await settle();
    expect(document.querySelector("[data-peeked='r1']")).not.toBeNull();
    expect(fake.setWikiCells).not.toHaveBeenCalled();
    act(() => bar("r2").focus());
    fireEvent.keyDown(bar("r2"), { key: "ArrowRight" });
    fireEvent.keyDown(bar("r2"), { key: "ArrowRight" });
    expect(bar("r2").getAttribute("data-start")).toBe(day(7));
    expect(fake.setWikiCells).not.toHaveBeenCalled();
    await settle(700);
    expect(fake.setWikiCells).toHaveBeenCalledTimes(1);
    expect(fake.setWikiCells).toHaveBeenCalledWith("r2", { when: range(7, 11) }, expect.any(String));
    fireEvent.keyDown(bar("r2"), { key: "ArrowLeft", shiftKey: true });
    fireEvent.keyDown(bar("r2"), { key: "Enter" });
    await settle();
    expect(fake.setWikiCells).toHaveBeenLastCalledWith("r2", { when: range(7, 10) }, expect.any(String));
  });

  it("dragging across empty days makes a row with those dates; 「新規」 a row today", async () => {
    const { fake } = setup([view({})]);
    await settle();
    const lane = document.querySelector("[data-new-lane='']") as SVGRectElement;
    const win = timelineWindow(T, "month");
    const x = (n: number) => (Math.round((new Date(day(n)).getTime() - new Date(win.start).getTime()) / 86_400_000) + 0.5) * px;
    fireEvent.pointerDown(lane, { pointerId: 3, button: 0, clientX: x(10) });
    fireEvent.pointerMove(svg(), { pointerId: 3, clientX: x(14) });
    expect(document.querySelector("[data-creating]")).not.toBeNull();
    fireEvent.pointerUp(svg(), { pointerId: 3, clientX: x(14) });
    await settle();
    expect(fake.createWikiRow).toHaveBeenCalledWith("db", expect.objectContaining({ props: { when: range(10, 14) } }));
    fireEvent.click(document.querySelector("[data-timeline-new='']") as HTMLElement);
    await settle();
    expect(fake.createWikiRow).toHaveBeenLastCalledWith("db", expect.objectContaining({ props: { when: range(0) } }));
    // 「今日に置く」 dates a row without one.
    fireEvent.click(screen.getByRole("button", { name: /日付なし/ }));
    await settle();
    fireEvent.click(document.querySelector("[data-place='r3']") as HTMLElement);
    await settle();
    expect(fake.setWikiCells).toHaveBeenLastCalledWith("r3", { when: range(0) }, expect.any(String));
  });

  it("lanes by groups, arrows from the rows a row follows (red when it starts too early)", async () => {
    const groups: DbGroupOut[] = [{ key: "o1", count: 2, hidden: false }, { key: "o2", count: 1, hidden: false }];
    const early = row("r4", "解析", { when: range(2, 4), stage: "o2" }, { relations: { after: ["r1"] } });
    const answer = (): DbRowQueryOut => ({ rows: [R1, R3, R2, early], row_groups: ["o1", "o1", "o2", "o2"], groups, refs: [], total: 4, next_cursor: null, schema_version: 3 });
    const { queries, fake } = setup([view({ group_by: { prop_id: "stage", date_unit: null, hidden: [], hide_empty: false, status_group: false }, arrows_by: "after" })], answer);
    await settle();
    expect(queries[0]).toMatchObject({ grouped: true, group_by: { prop_id: "stage" } });
    const headers = [...document.querySelectorAll("[data-group-header]")].map((h) => h.getAttribute("data-group-header"));
    expect(headers).toEqual(["o1", "o2"]);
    // A group counts its bars (the row without a date is under 「日付なし」).
    expect(within(document.querySelector("[data-group-header='o1']") as HTMLElement).getByText("1")).toBeTruthy();
    expect(document.querySelector("[data-arrow='r1>r2']")?.getAttribute("data-late")).toBeNull();
    expect(document.querySelector("[data-arrow='r1>r4']")?.getAttribute("data-late")).toBe("true");
    // A collapsed group hides its lanes (and their arrows).
    fireEvent.click(document.querySelector("[data-group-header='o2']") as HTMLElement);
    expect(bar("r2")).toBeNull();
    expect(document.querySelector("[data-arrow='r1>r2']")).toBeNull();
    // A new row in a lane takes its group.
    fireEvent.click(document.querySelector("[data-timeline-new='o1']") as HTMLElement);
    await settle();
    expect(fake.createWikiRow).toHaveBeenCalledWith("db", expect.objectContaining({ props: { stage: "o1", when: range(0) } }));
  });

  it("the scale and the layout's dates change the window and the query; 「ビューを保存」 keeps them", async () => {
    const { queries, fake } = setup([view({})]);
    await settle();
    fireEvent.click(screen.getByRole("button", { name: "週" }));
    await settle();
    const last = queries.at(-1)!;
    expect(last.range!.end).toBe(addDays(last.range!.start, WINDOW_DAYS.week - 1));
    expect(document.querySelector("[data-db-timeline]")?.getAttribute("data-zoom")).toBe("week");
    fireEvent.click(document.querySelector("[data-layout-button]") as HTMLElement);
    await settle();
    const panel = document.querySelector("[data-timeline-settings]") as HTMLElement;
    fireEvent.change(within(panel).getByLabelText("終了日"), { target: { value: "end" } });
    fireEvent.change(within(panel).getByLabelText("依存関係の矢印"), { target: { value: "after" } });
    await settle();
    expect(queries.at(-1)!.range).toMatchObject({ prop_id: "when", end_prop_id: "end", undated: true });
    // Only the database's own relation is offered for arrows.
    expect([...within(panel).getByLabelText("依存関係の矢印").querySelectorAll("option")].map((o) => o.getAttribute("value"))).toEqual(["", "after"]);
    fireEvent.click(screen.getByRole("button", { name: /ビューを保存/ }));
    await settle();
    expect(fake.putWikiView).toHaveBeenCalledWith("db", "t", expect.objectContaining({ type: "timeline", zoom: "week", end_prop_id: "end", arrows_by: "after" }));
  });

  it("readers open bars but neither drag them nor add rows; created times do not move", async () => {
    const { fake } = setup([view({})], plain, "view");
    await settle();
    expect(document.querySelector("[data-new-lane]")).toBeNull();
    expect(bar("r1").querySelector("[data-edge]")).toBeNull();
    const rect = bar("r1").querySelector("rect") as SVGRectElement;
    fireEvent.pointerDown(rect, { pointerId: 1, button: 0, clientX: 100 });
    fireEvent.pointerMove(svg(), { pointerId: 1, clientX: 140 });
    fireEvent.pointerUp(svg(), { pointerId: 1, clientX: 140 });
    fireEvent.keyDown(bar("r1"), { key: "ArrowRight" });
    await settle(700);
    expect(fake.setWikiCells).not.toHaveBeenCalled();
    cleanup();
    const made = setup([view({ date_prop_id: "made" })]);
    await settle();
    expect(document.querySelector("[data-new-lane]")).toBeNull();
    expect(made.queries[0]!.range).toMatchObject({ prop_id: "made" });
  });

  it("two dates: a bar from the start to the end date; a timeline without a date asks for one", async () => {
    const two = row("r5", "期間つき", { start: range(1), end: range(6) });
    const { queries } = setup([view({ date_prop_id: "start", end_prop_id: "end" })], () => ({ rows: [two], refs: [], total: 1, next_cursor: null, schema_version: 3 }));
    await settle();
    expect(queries[0]!.range).toMatchObject({ prop_id: "start", end_prop_id: "end" });
    expect(bar("r5").getAttribute("data-end")).toBe(day(6));
    cleanup();
    setup([view({ date_prop_id: null })]);
    await settle();
    expect(screen.getByText("タイムラインには日付のプロパティが要ります（プロパティを追加してください）")).toBeTruthy();
  });

  it("a narrow screen shows the agenda: the rows by month with their dates", async () => {
    compactScreen = true;
    setup([view({})]);
    await settle();
    const agenda = document.querySelector("[data-timeline-agenda]") as HTMLElement;
    expect(agenda).not.toBeNull();
    expect(document.querySelector("[data-timeline-svg]")).toBeNull();
    expect(within(agenda).getByText("設計")).toBeTruthy();
    expect(within(agenda).queryByText("雑務")).toBeNull();
  });
});
