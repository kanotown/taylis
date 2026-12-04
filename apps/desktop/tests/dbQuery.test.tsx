// @vitest-environment jsdom
/**
 * M221 (WIKI.md §34.3-2): a view's filter with groups and relative dates, the search in the view and the columns'
 * calculations — the rules (what a query sends, when the view differs, how a value reads) and the screen (the filter
 * builder, 🔍, the row of calculations under the table and its groups, saving them into the view).
 */
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { DatabaseOut, DbAggregate, DbProperty, DbRow, DbRowQuery, DbRowQueryOut, DbView } from "../src/api/types";
import type { AppController } from "../src/state/app";
import { Store } from "../src/sync/store";
import { COMPACT_QUERY } from "../src/ui/compact";
import { DatabaseView } from "../src/ui/DatabaseView";
import { SEARCH_DELAY_MS } from "../src/ui/DbQuery";
import {
  aggregateText,
  calcsFor,
  csvExportOf,
  filterSize,
  isRelativeDate,
  newCondition,
  readyConditions,
  readyFilter,
  takesCalc,
  viewBody,
  viewDiffers,
} from "../src/ui/wikiDb";

const p = (id: string, name: string, type: DbProperty["type"], extra: Partial<DbProperty> = {}): DbProperty => ({ id, name, type, options: [], number_format: null, relation: null, status: false, ...extra });

describe("the rules", () => {
  it("a new date condition is 「今日」; a relative date is sent once it is filled in", () => {
    expect(newCondition(p("d", "d", "date")).value).toEqual({ relative: "today" });
    expect(isRelativeDate({ relative: "this_week" })).toBe(true);
    expect(isRelativeDate("2026-12-04")).toBe(false);
    const conditions = [
      { op: "equals" as const, value: { relative: "past_days" } },
      { op: "equals" as const, value: { relative: "past_days", n: 7 } },
      { op: "equals" as const, value: { relative: "next_days", n: 0 } },
      { op: "between" as const, value: { start: { relative: "today" }, end: "" } },
      { op: "between" as const, value: { start: { relative: "today" }, end: "2026-12-31" } },
    ];
    expect(readyConditions(conditions)).toEqual([conditions[1], conditions[4]]);
  });

  it("the filter as sent: conditions filled in, groups that still have one", () => {
    const filter = {
      combinator: "or" as const,
      conditions: [{ prop_id: "a", op: "contains" as const, value: "x" }],
      groups: [
        { combinator: "and" as const, conditions: [{ prop_id: "a", op: "contains" as const, value: "" }] },
        { combinator: "or" as const, conditions: [{ prop_id: "b", op: "is_empty" as const }, { prop_id: "a", op: "equals" as const, value: "y" }] },
      ],
    };
    expect(filterSize(filter)).toBe(4);
    expect(readyFilter(filter)).toEqual({ combinator: "or", conditions: filter.conditions, groups: [filter.groups[1]] });
    expect(readyFilter(null)).toEqual({ combinator: "and", conditions: [], groups: [] });
  });

  it("a view differs with its groups and calculations, not with keys a side leaves out", () => {
    const saved: DbView = {
      id: "v", name: "", type: "table", columns: [], sort: [], date_prop_id: null, cover: "body", card_size: "medium",
      filter: { combinator: "and", conditions: [{ prop_id: "a", op: "is_empty" }], groups: [] },
      calcs: { b: "sum", a: "count_all" },
    };
    expect(viewBody(saved).calcs).toEqual({ b: "sum", a: "count_all" });
    expect(viewDiffers(saved, viewBody(saved))).toBe(false);
    // The same filter without `groups`, the calculations in another order.
    expect(viewDiffers(saved, { ...viewBody(saved), filter: { combinator: "and", conditions: [{ prop_id: "a", op: "is_empty" }] }, calcs: { a: "count_all", b: "sum" } })).toBe(false);
    expect(viewDiffers(saved, { ...viewBody(saved), calcs: { a: "count_all" } })).toBe(true);
    expect(viewDiffers(saved, { ...viewBody(saved), filter: { ...saved.filter!, groups: [{ combinator: "or", conditions: [{ prop_id: "a", op: "is_empty" }] }] } })).toBe(true);
  });

  it("the CSV gets the groups and the search", () => {
    const draft = { name: "", type: "table" as const, cover: "body" as const, card_size: "medium" as const, filter: { combinator: "and" as const, conditions: [], groups: [{ combinator: "or" as const, conditions: [{ prop_id: "a", op: "is_empty" as const }] }] } };
    expect(csvExportOf("v", draft, false, "UTC", " bert ")).toMatchObject({ filter: { groups: draft.filter.groups }, q: "bert" });
    expect(csvExportOf("v", draft, false, "UTC")).not.toHaveProperty("q");
    expect(csvExportOf("v", null, false, "UTC", "x")).toEqual({ view_id: "v", q: "x" });
  });

  it("the calculations of each type (the server's)", () => {
    expect(calcsFor("checkbox")).toEqual({ count: ["count_all", "checked", "unchecked"], percent: ["percent_checked"], more: [] });
    expect(calcsFor("number").more).toEqual(["sum", "average", "median", "min", "max", "range"]);
    expect(calcsFor("created_time").more).toEqual(["earliest", "latest", "date_range"]);
    expect(calcsFor("relation").more).toEqual([]);
    expect(takesCalc("text", "sum")).toBe(false);
    expect(takesCalc("checkbox", "count_empty")).toBe(false);
    expect(takesCalc("date", "latest")).toBe(true);
  });

  it("a calculation's value as text", () => {
    const agg = (fn: DbAggregate["fn"], value: DbAggregate["value"]): DbAggregate => ({ fn, value });
    const days = (n: number) => `${n} d`;
    const num = p("n", "n", "number");
    expect(aggregateText(num, agg("sum", 15.5), "en", days)).toBe("15.5");
    expect(aggregateText(num, agg("average", 31 / 6), "en", days)).toBe("5.1667");
    expect(aggregateText({ ...num, number_format: "yen" }, agg("sum", 12000), "ja", days)).toBe("￥12,000");
    expect(aggregateText({ ...num, number_format: "integer" }, agg("average", 2.5), "en", days)).toBe("2.5");
    expect(aggregateText({ ...num, number_format: "percent" }, agg("max", 0.25), "en", days)).toBe("25%");
    expect(aggregateText(num, agg("percent_empty", 0.25), "en", days)).toBe("25%");
    expect(aggregateText(num, agg("count_all", 1234), "en", days)).toBe("1,234");
    expect(aggregateText(num, agg("sum", null), "en", days)).toBe("—");
    const due = p("d", "d", "date");
    expect(aggregateText(due, agg("earliest", "2026-11-30"), "en", days)).toBe("11/30/2026");
    expect(aggregateText(due, agg("date_range", 20), "en", days)).toBe("20 d");
  });
});

// --- the screen ----------------------------------------------------------------------------------------------------

beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: query === COMPACT_QUERY ? false : false, addEventListener: () => {}, removeEventListener: () => {} }));
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  localStorage.clear();
});

const settle = (ms = 40) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });

const PROPS: DbProperty[] = [
  p("title", "", "title"),
  p("stage", "段階", "select", { options: [{ id: "o1", name: "読む", color: "blue" }, { id: "o2", name: "読んだ", color: "green" }] }),
  p("score", "点", "number"),
  p("due", "締め切り", "date"),
];

const row = (id: string, title: string, props: Record<string, unknown>): DbRow => ({
  id, database_id: "db", title, icon: null, position: id, version: 1, head_rev_id: "r", props: props as DbRow["props"], relations: {}, hidden_relations: [],
  created_at: "2026-10-01T00:00:00Z", created_by: "u1", updated_at: "2026-10-01T00:00:00Z", updated_by: "u1",
});
const ROWS = [row("r1", "Attention", { stage: "o2", score: 3 }), row("r2", "BERT", { stage: "o1", score: 4.5 })];

function setup(views: DbView[], answer: (q: DbRowQuery) => Partial<DbRowQueryOut> = () => ({})) {
  const queries: DbRowQuery[] = [];
  const database: DatabaseOut = { page_id: "db", schema_version: 3, properties: PROPS, views, my_level: "full", row_count: 2, locked: false, limits: { rows: 5000, properties: 50, options: 200, views: 20, page_views: 100 } };
  const putWikiView = vi.fn(async () => database);
  const exportWikiDatabaseCsv = vi.fn(async () => new Blob([""]));
  const api = {
    wikiDatabase: vi.fn(async () => database),
    queryWikiRows: vi.fn(async (_id: string, q: DbRowQuery): Promise<DbRowQueryOut> => {
      queries.push(q);
      return { rows: ROWS, refs: [], total: 2, next_cursor: null, schema_version: 3, ...answer(q) };
    }),
    putWikiView,
    exportWikiDatabaseCsv,
  };
  const store = new Store();
  const controller = { store, api, engine: null, isGuest: false, setError: () => {}, setNotice: () => {}, saveFile: vi.fn(async () => {}) } as unknown as AppController;
  render(<DatabaseView controller={controller} databaseId="db" compact={false} renderPeek={() => null} onOpenRowPage={() => {}} />);
  return { queries, putWikiView, exportWikiDatabaseCsv };
}

const TABLE: DbView = { id: "v1", name: "", type: "table", columns: [], sort: [], filter: null, date_prop_id: null, cover: "body", card_size: "medium" };

describe("the filter with groups and relative dates", () => {
  it("adds a group (「どれか」) and a relative date; the query has them", async () => {
    const { queries } = setup([TABLE]);
    await settle();
    fireEvent.click(screen.getByRole("button", { name: /絞り込み/ }));
    const panel = document.querySelector("[data-filter-panel]") as HTMLElement;
    fireEvent.click(within(panel).getByText("グループを追加"));
    await settle(400);
    // Its first condition (the title 「含む」) is empty: the group is not sent yet.
    expect(queries.at(-1)?.filter).toEqual({ combinator: "and", conditions: [], groups: [] });
    const group = panel.querySelector("[data-filter-group='0']") as HTMLElement;
    // The group's condition: 「締め切り」 is 「今週」.
    fireEvent.change(within(group).getByLabelText("絞り込むプロパティ"), { target: { value: "due" } });
    await settle(400);
    expect(queries.at(-1)?.filter?.groups).toEqual([{ combinator: "or", conditions: [{ prop_id: "due", op: "equals", value: { relative: "today" } }] }]);
    fireEvent.change(within(group).getByLabelText("値の指定"), { target: { value: "this_week" } });
    await settle(400);
    expect(queries.at(-1)?.filter?.groups?.[0]?.conditions?.[0]?.value).toEqual({ relative: "this_week" });
    // A second condition in the group: past days take a number (7 at first).
    fireEvent.click(within(group).getByText("絞り込みを追加"));
    const second = group.querySelectorAll("[data-filter-condition]")[1] as HTMLElement;
    fireEvent.change(within(second).getByLabelText("絞り込むプロパティ"), { target: { value: "due" } });
    fireEvent.change(within(second).getByLabelText("値の指定"), { target: { value: "past_days" } });
    fireEvent.change(within(second).getByLabelText("日数"), { target: { value: "30" } });
    await settle(400);
    expect(queries.at(-1)?.filter?.groups?.[0]?.conditions?.[1]?.value).toEqual({ relative: "past_days", n: 30 });
    // An exact date again.
    fireEvent.change(within(second).getByLabelText("値の指定"), { target: { value: "exact" } });
    fireEvent.change(within(second).getByLabelText("値"), { target: { value: "2026-12-01" } });
    await settle(400);
    expect(queries.at(-1)?.filter?.groups?.[0]?.conditions?.[1]?.value).toBe("2026-12-01");
    // The toolbar counts every condition; removing the group removes its conditions.
    expect(screen.getAllByRole("button", { name: /絞り込み/ })[0]!.textContent).toBe("絞り込み2");
    fireEvent.click(within(group).getByRole("button", { name: "グループを削除" }));
    await settle(400);
    expect(queries.at(-1)?.filter).toEqual({ combinator: "and", conditions: [], groups: [] });
  });

  it("a saved view's groups show and are kept when the view is saved again", async () => {
    const saved: DbView = {
      ...TABLE,
      filter: { combinator: "and", conditions: [{ prop_id: "score", op: "gt", value: 1 }], groups: [{ combinator: "or", conditions: [{ prop_id: "stage", op: "equals", value: "o1" }, { prop_id: "due", op: "on_or_after", value: { relative: "next_days", n: 3 } }] }] },
    };
    const { queries, putWikiView } = setup([saved]);
    await settle();
    expect(queries[0]?.filter).toEqual(saved.filter);
    fireEvent.click(screen.getByRole("button", { name: /絞り込み/ }));
    const group = document.querySelector("[data-filter-group='0']") as HTMLElement;
    expect((within(group).getAllByLabelText("値の指定")[0] as HTMLSelectElement).value).toBe("next_days");
    expect((within(group).getByLabelText("日数") as HTMLInputElement).value).toBe("3");
    // The group's 「すべて / どれか」.
    fireEvent.change(within(group).getByLabelText("条件"), { target: { value: "and" } });
    await settle(400);
    fireEvent.click(screen.getByRole("button", { name: /ビューを保存/ }));
    await settle();
    expect(putWikiView).toHaveBeenCalledWith("db", "v1", expect.objectContaining({ filter: { ...saved.filter, groups: [{ ...saved.filter!.groups![0], combinator: "and" }] } }));
  });
});

describe("the search in the view", () => {
  it("🔍 sends the words once typing pauses; Esc clears it; the CSV has it", async () => {
    const { queries, exportWikiDatabaseCsv } = setup([TABLE]);
    await settle();
    fireEvent.click(screen.getByRole("button", { name: "このビューを検索" }));
    await settle(10);
    const input = screen.getByRole("searchbox", { name: "このビューを検索" });
    fireEvent.change(input, { target: { value: "be" } });
    await settle(100);
    fireEvent.change(input, { target: { value: "bert " } });
    await settle(SEARCH_DELAY_MS + 50);
    const searched = queries.filter((q) => q.q);
    expect(searched.map((q) => q.q)).toEqual(["bert"]);
    expect(screen.queryByRole("button", { name: /ビューを保存/ })).toBeNull(); // not part of the view
    fireEvent.keyDown(screen.getByRole("button", { name: "その他" }), { key: "Enter" });
    await settle();
    fireEvent.click(screen.getByRole("menuitem", { name: "CSV で書き出し" }));
    await settle();
    expect(exportWikiDatabaseCsv).toHaveBeenCalledWith("db", expect.objectContaining({ q: "bert" }));
    fireEvent.keyDown(screen.getByRole("searchbox", { name: "このビューを検索" }), { key: "Escape" });
    await settle(50);
    expect(queries.at(-1)?.q).toBeUndefined();
    expect(screen.queryByRole("searchbox")).toBeNull();
  });
});

describe("the calculations", () => {
  const values = (q: DbRowQuery): Partial<DbRowQueryOut> => ({
    aggregates: Object.fromEntries(Object.entries(q.calcs ?? {}).map(([prop, fn]) => [prop, { fn, value: fn === "sum" ? 7.5 : fn === "count_all" ? 2 : 0.5 }])),
  });

  it("a column's 「計算」 picks one; the value shows under the table and the view can save it", async () => {
    const { queries, putWikiView } = setup([TABLE], (q) => (Object.keys(q.calcs ?? {}).length ? values(q) : { aggregates: null }));
    await settle();
    expect(queries[0]?.calcs).toEqual({});
    const cell = document.querySelector("tfoot [data-calc='score']") as HTMLElement;
    expect(cell.textContent).toContain("計算");
    fireEvent.keyDown(cell, { key: "Enter" });
    await settle();
    fireEvent.click(screen.getByRole("menuitemradio", { name: "合計" }));
    await settle(400);
    expect(queries.at(-1)?.calcs).toEqual({ score: "sum" });
    const shown = document.querySelector("tfoot [data-calc='score']") as HTMLElement;
    expect(shown.textContent).toContain("合計");
    expect(shown.querySelector("[data-calc-value]")?.textContent).toBe("7.5");
    // A select has no sum; it counts.
    fireEvent.keyDown(document.querySelector("tfoot [data-calc='stage']") as HTMLElement, { key: "Enter" });
    await settle();
    expect(screen.queryByRole("menuitemradio", { name: "合計" })).toBeNull();
    fireEvent.click(screen.getByRole("menuitemradio", { name: "空の割合" }));
    await settle(400);
    expect(document.querySelector("tfoot [data-calc='stage'] [data-calc-value]")?.textContent).toBe("50%");
    fireEvent.click(screen.getByRole("button", { name: /ビューを保存/ }));
    await settle();
    expect(putWikiView).toHaveBeenCalledWith("db", "v1", expect.objectContaining({ calcs: { score: "sum", stage: "percent_empty" } }));
    // 「なし」 takes it away.
    fireEvent.keyDown(document.querySelector("tfoot [data-calc='score']") as HTMLElement, { key: "Enter" });
    await settle();
    fireEvent.click(screen.getByRole("menuitemradio", { name: "なし" }));
    await settle(400);
    expect(queries.at(-1)?.calcs).toEqual({ stage: "percent_empty" });
  });

  it("a grouped table has a row of calculations under each open group", async () => {
    const grouped: DbView = { ...TABLE, group_by: { prop_id: "stage", date_unit: null, hidden: [], hide_empty: false, status_group: false }, calcs: { score: "sum" } };
    setup([grouped], (q) => ({
      groups: [
        { key: "o1", count: 1, hidden: false, aggregates: { score: { fn: "sum", value: 4.5 } } },
        { key: "o2", count: 1, hidden: false, aggregates: { score: { fn: "sum", value: 3 } } },
        { key: "", count: 0, hidden: false, aggregates: { score: { fn: "sum", value: null } } },
      ],
      row_groups: ["o2", "o1"],
      aggregates: q.calcs?.score ? { score: { fn: "sum", value: 7.5 } } : null,
    }));
    await settle();
    const rowsOf = (group: string) => document.querySelector(`[data-calc-row='${group}'] [data-calc='score'] [data-calc-value]`)?.textContent;
    expect(rowsOf("o1")).toBe("4.5");
    expect(rowsOf("o2")).toBe("3");
    expect(rowsOf("")).toBeTruthy(); // the empty group: "—"
    expect(document.querySelector("tfoot [data-calc='score'] [data-calc-value]")?.textContent).toBe("7.5");
    // A closed group shows no row of calculations.
    fireEvent.click(screen.getByRole("button", { name: "「読む」を閉じる" }));
    await settle();
    expect(document.querySelector("[data-calc-row='o1']")).toBeNull();
  });
});
