// @vitest-environment jsdom
/**
 * M229 (WIKI.md §34.3-10): rollups (the server's values, shown as they read), unique IDs (「EQ-12」), files cells (chips,
 * upload, remove) and statuses (a select whose options are in 未着手・進行中・完了: group filters, boards by group), and the
 * property dialog that makes them.
 */
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { DatabaseOut, DbProperty, DbRow, DbView } from "../src/api/types";
import type { AppController } from "../src/state/app";
import { Store } from "../src/sync/store";
import { CellDisplay, type DbCtx, FilesEditor, PropertyDialog } from "../src/ui/DbCells";
import { GroupLabel, groupName } from "../src/ui/DbViews";
import {
  boardValue,
  calcsOf,
  cellText,
  familyOf,
  groupValue,
  newCondition,
  opsOf,
  rollupFnsFor,
  rollupText,
  sortable,
  takesCalcOf,
  uniqueIdText,
  viewBody,
  viewDiffers,
} from "../src/ui/wikiDb";

beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const settle = (ms = 40) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });

const p = (id: string, name: string, type: DbProperty["type"], extra: Partial<DbProperty> = {}): DbProperty => ({ id, name, type, options: [], number_format: null, relation: null, status: false, ...extra });
const rollup = (fn: NonNullable<DbProperty["rollup"]>["fn"], result: NonNullable<DbProperty["rollup"]>["result"], extra: Partial<NonNullable<DbProperty["rollup"]>> = {}) =>
  p("r", "集計", "rollup", { rollup: { relation_prop_id: "tasks", target_prop_id: "hours", fn, result, target_type: "number", number_format: null, ...extra } });

const STATUS = p("state", "状態", "select", {
  status: true,
  options: [
    { id: "o1", name: "未着手", color: "gray", group: "todo" },
    { id: "o2", name: "実験中", color: "blue", group: "doing" },
    { id: "o3", name: "執筆中", color: "purple", group: "doing" },
    { id: "o4", name: "完了", color: "green", group: "done" },
  ],
});
const ID = p("key", "ID", "unique_id", { unique_id: { prefix: "EQ", next: 13 } });
const FILES = p("files", "資料", "files");

const row = (props: Record<string, unknown>, computed: DbRow["computed"] = {}): DbRow => ({
  id: "r1", database_id: "db", title: "BERT", icon: null, position: "a", version: 1, head_rev_id: "h", props: props as DbRow["props"], relations: {}, hidden_relations: [],
  created_at: "2026-10-01T00:00:00Z", created_by: "u1", updated_at: "2026-10-01T00:00:00Z", updated_by: "u1", computed,
});

function controller(api: Record<string, unknown> = {}) {
  const store = new Store();
  store.upsertUser({ id: "u1", username: "kano", display_name: "加納", role: "member", created_at: "", updated_at: "", deactivated_at: null });
  return { store, api, engine: null, isGuest: false, setError: vi.fn(), setNotice: () => {}, downloadAttachment: vi.fn(async () => {}) } as unknown as AppController & { downloadAttachment: ReturnType<typeof vi.fn> };
}

function database(properties: DbProperty[]): DatabaseOut {
  return { page_id: "db", schema_version: 3, properties, views: [], my_level: "full", row_count: 1, locked: false, limits: { rows: 5000, properties: 50, options: 200, views: 20, page_views: 100 } };
}

function ctxOf(properties: DbProperty[], extra: Partial<DbCtx> = {}): DbCtx {
  return { controller: controller(), database: database(properties), refs: new Map(), canEdit: true, canShape: true, canDestroy: true, setCell: vi.fn(async () => {}), changeSchema: vi.fn(async () => null), openRow: () => {}, ...extra };
}

describe("the rules (the server's, for the screen)", () => {
  it("filters, sorts and calculations follow what a property reads as", () => {
    expect(opsOf(STATUS)).toEqual(["equals", "not_equals", "is_empty", "is_not_empty", "group_is", "group_is_not"]);
    expect(opsOf(ID)).toContain("gte");
    expect(opsOf(FILES)).toEqual(["is_empty", "is_not_empty"]);
    expect(familyOf(rollup("sum", "number"))).toBe("number");
    expect(familyOf(rollup("latest", "date"))).toBe("date");
    expect(familyOf(rollup("show_original", "list"))).toBe("text");
    expect(opsOf(rollup("show_unique", "list"))).toContain("contains");
    expect(newCondition(rollup("latest", "date")).value).toEqual({ relative: "today" });
    expect(newCondition(FILES).op).toBe("is_empty");
    expect(calcsOf(rollup("sum", "number")).more).toEqual(["sum", "average", "median", "min", "max", "range"]);
    expect(calcsOf(ID).more).toEqual([]);
    expect(takesCalcOf(FILES, "count_values")).toBe(true);
    expect(takesCalcOf(FILES, "sum")).toBe(false);
    expect(sortable("files")).toBe(false);
    expect(sortable("unique_id")).toBe(true);
    expect(rollupFnsFor("checkbox")).toEqual(["count_all", "checked", "unchecked", "percent_checked", "show_original", "show_unique"]);
    expect(rollupFnsFor("relation")).toEqual([]);
  });

  it("a unique ID, a rollup and files as text", () => {
    expect(uniqueIdText(ID, 12)).toBe("EQ-12");
    expect(uniqueIdText({ unique_id: { prefix: "", next: 1 } }, 7)).toBe("7");
    const days = (n: number) => `${n} 日`;
    expect(rollupText(rollup("sum", "number", { number_format: "yen" }), { value: 1200, partial: false }, "ja", days)).toBe("￥1,200");
    expect(rollupText(rollup("percent_checked", "percent"), { value: 0.5, partial: false }, "en", days)).toBe("50%");
    expect(rollupText(rollup("date_range", "days"), { value: 3, partial: false }, "ja", days)).toBe("3 日");
    expect(rollupText(rollup("show_original", "list"), { value: ["a", "b"], partial: false }, "ja", days)).toBe("a, b");
    expect(rollupText(rollup("sum", "number"), { value: null, partial: true }, "ja", days)).toBe("");
    const ctx = { locale: "ja", names: () => "", refs: new Map(), hidden: "", untitled: "" };
    expect(cellText(ID, row({ key: 12 }), ctx)).toBe("EQ-12");
    expect(cellText(FILES, row({ files: ["f1"] }, { files: [{ id: "f1", filename: "data.csv", content_type: "text/csv", size_bytes: 10, has_thumbnail: false }] }), ctx)).toBe("data.csv");
    expect(cellText(rollup("count_all", "number"), row({}, { r: { value: 2, partial: false } }), ctx)).toBe("2");
  });

  it("a board by a status's groups: a card keeps its option in its group, else takes the group's first", () => {
    expect(boardValue(STATUS, row({ state: "o1" }), "todo", "doing")).toBe("o2");
    expect(boardValue(STATUS, row({ state: "o3" }), "doing", "doing")).toBe("o3");
    expect(boardValue(STATUS, row({ state: "o3" }), "doing", "done")).toBe("o4");
    expect(boardValue(STATUS, row({ state: "o3" }), "doing", "")).toBeNull();
    expect(boardValue(STATUS, row({ state: "o1" }), "o1", "o3")).toBe("o3"); // by option, as before
    expect(groupValue(STATUS, "done", null)).toBe("o4");
    const c = { controller: controller() };
    expect(groupName(c, STATUS, "doing", null)).toBe("進行中");
    expect(groupName(c, STATUS, "o2", null)).toBe("実験中");
  });

  it("「ビューを保存」 sees the status grouping and a files cover", () => {
    const saved: DbView = { id: "v", name: "", type: "gallery", columns: [], sort: [], filter: null, date_prop_id: null, group_by: { prop_id: "state", date_unit: null, hidden: [], hide_empty: false, status_group: false }, cover: "body", card_size: "medium", calcs: {}, cover_prop_id: null };
    const draft = viewBody(saved);
    expect(viewDiffers(saved, draft)).toBe(false);
    expect(viewDiffers(saved, { ...draft, group_by: { ...draft.group_by!, status_group: true } })).toBe(true);
    expect(viewDiffers(saved, { ...draft, cover: "files", cover_prop_id: "files" })).toBe(true);
  });
});

describe("cells", () => {
  it("show a unique ID, a status's group mark, files and a rollup (with 「読めないページ」 when partial)", () => {
    const ctx = ctxOf([ID, STATUS, FILES]);
    const r = row({ key: 12, state: "o3", files: ["f1", "gone"] }, {
      files: [{ id: "f1", filename: "data.csv", content_type: "text/csv", size_bytes: 10, has_thumbnail: false }],
      r: { value: ["T1", "T2"], partial: true },
    });
    const { container } = render(
      <div>
        <CellDisplay ctx={ctx} prop={ID} row={r} />
        <CellDisplay ctx={ctx} prop={STATUS} row={r} />
        <CellDisplay ctx={ctx} prop={FILES} row={r} />
        <CellDisplay ctx={ctx} prop={rollup("show_original", "list")} row={r} />
      </div>,
    );
    expect(container.querySelector("[data-unique-id]")?.textContent).toBe("EQ-12");
    expect(container.querySelector("[data-status-group]")?.getAttribute("data-status-group")).toBe("doing");
    expect(screen.getByText("執筆中")).toBeTruthy();
    expect(container.querySelectorAll("[data-file-chip]")).toHaveLength(1); // the gone one is not shown
    fireEvent.click(screen.getByTitle("data.csv をダウンロード"));
    expect((ctx.controller as unknown as { downloadAttachment: ReturnType<typeof vi.fn> }).downloadAttachment).toHaveBeenCalledWith(expect.objectContaining({ id: "f1", filename: "data.csv" }));
    expect(screen.getByText("T1")).toBeTruthy();
    expect(container.querySelector("[data-rollup-partial]")).toBeTruthy();
  });

  it("a rollup over a database I cannot read is empty; a group's label is its chip", () => {
    const ctx = ctxOf([]);
    const { container } = render(
      <div>
        <CellDisplay ctx={ctx} prop={rollup("sum", "number")} row={row({})} />
        <GroupLabel ctx={ctx} prop={STATUS} groupKey="done" unit={null} />
      </div>,
    );
    expect(container.querySelector("[data-rollup]")).toBeNull();
    expect(screen.getByText("完了")).toBeTruthy();
  });

  it("files: upload adds to the cell, × removes", async () => {
    const setCell = vi.fn(async () => {});
    const upload = vi.fn(async (_file: Blob, name: string) => ({ id: `new-${name}` }));
    const ctx = ctxOf([FILES], { setCell, controller: controller({ uploadAttachment: upload }) });
    const r = row({ files: ["f1"] }, { files: [{ id: "f1", filename: "data.csv", content_type: "text/csv", size_bytes: 10, has_thumbnail: false }] });
    const { container } = render(<FilesEditor ctx={ctx} prop={FILES} row={r} />);
    const input = container.querySelector("[data-files-input]") as HTMLInputElement;
    const file = new File(["x"], "fig.png", { type: "image/png" });
    fireEvent.change(input, { target: { files: [file] } });
    await settle();
    expect(upload).toHaveBeenCalledWith(file, "fig.png");
    expect(setCell).toHaveBeenCalledWith(r, "files", ["f1", "new-fig.png"]);
    fireEvent.click(screen.getByRole("button", { name: "data.csv を外す" }));
    expect(setCell).toHaveBeenLastCalledWith(r, "files", null);
  });
});

describe("the property dialog", () => {
  it("a status: one option in each group, more in a group; sent as a select with status", async () => {
    const changeSchema = vi.fn(async () => null);
    render(<PropertyDialog ctx={ctxOf([p("title", "", "title")], { changeSchema })} prop={null} databases={[]} onClose={() => {}} />);
    fireEvent.change(screen.getByLabelText("種類"), { target: { value: "status" } });
    expect(document.querySelectorAll("[data-status-group-editor]")).toHaveLength(3);
    fireEvent.click(screen.getByRole("button", { name: "進行中に追加" }));
    const names = screen.getAllByLabelText("選択肢の名前") as HTMLInputElement[];
    fireEvent.change(names.find((n) => n.value === "")!, { target: { value: "レビュー" } }); // under 進行中
    fireEvent.change(screen.getByPlaceholderText("ステータス"), { target: { value: "段階" } });
    fireEvent.click(screen.getByRole("button", { name: "追加" }));
    await settle();
    expect(changeSchema).toHaveBeenCalledWith([expect.objectContaining({
      op: "add", name: "段階", type: "select", status: true,
      options: [
        { name: "未着手", color: "gray", group: "todo" },
        { name: "進行中", color: "blue", group: "doing" },
        { name: "完了", color: "green", group: "done" },
        { name: "レビュー", color: "blue", group: "doing" },
      ],
    })]);
  });

  it("a rollup: a relation, a property of the related database, a calculation", async () => {
    const changeSchema = vi.fn(async () => null);
    const tasks = database([p("title", "", "title"), p("hours", "時間", "number"), p("link", "先", "relation")]);
    const relation = p("tasks", "タスク", "relation", { relation: { database_id: "tasks", database_title: "タスク", pair_id: null, primary: true } });
    const ctx = ctxOf([p("title", "", "title"), relation], { changeSchema, controller: controller({ wikiDatabase: vi.fn(async () => ({ ...tasks, page_id: "tasks" })) }) });
    render(<PropertyDialog ctx={ctx} prop={null} databases={[]} onClose={() => {}} />);
    fireEvent.change(screen.getByLabelText("種類"), { target: { value: "rollup" } });
    await settle();
    const targets = screen.getByLabelText("プロパティ") as HTMLSelectElement;
    expect([...targets.options].map((o) => o.textContent)).toEqual(["—", "名前", "時間"]); // not a relation
    expect((screen.getByRole("button", { name: "追加" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(targets, { target: { value: "hours" } });
    fireEvent.change(screen.getByLabelText("計算"), { target: { value: "sum" } });
    fireEvent.click(screen.getByRole("button", { name: "追加" }));
    await settle();
    expect(changeSchema).toHaveBeenCalledWith([expect.objectContaining({ op: "add", type: "rollup", rollup: { relation_prop_id: "tasks", target_prop_id: "hours", fn: "sum" } })]);
  });

  it("a unique ID's prefix; a select made a status is an update, not a type change", async () => {
    const changeSchema = vi.fn(async () => null);
    render(<PropertyDialog ctx={ctxOf([p("title", "", "title")], { changeSchema })} prop={null} databases={[]} onClose={() => {}} />);
    fireEvent.change(screen.getByLabelText("種類"), { target: { value: "unique_id" } });
    fireEvent.change(screen.getByLabelText("接頭辞"), { target: { value: "E Q" } });
    fireEvent.click(screen.getByRole("button", { name: "追加" }));
    await settle();
    expect(changeSchema).toHaveBeenCalledWith([expect.objectContaining({ op: "add", type: "unique_id", unique_id: { prefix: "EQ" } })]);
    cleanup();
    const select = p("stage", "段階", "select", { options: [{ id: "o1", name: "読む", color: "blue" }] });
    const update = vi.fn(async () => null);
    render(<PropertyDialog ctx={ctxOf([select], { changeSchema: update })} prop={select} databases={[]} onClose={() => {}} />);
    fireEvent.change(screen.getByLabelText("種類"), { target: { value: "status" } });
    fireEvent.click(screen.getByRole("button", { name: "保存" }));
    await settle();
    expect(update).toHaveBeenCalledWith([{ op: "update", id: "stage", status: true, options: [{ id: "o1", name: "読む", color: "blue", group: "todo" }] }]);
  });
});
