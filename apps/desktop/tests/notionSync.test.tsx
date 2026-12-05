// @vitest-environment jsdom
/** M213 (docs/NOTION_SYNC.md N13, N14): 管理 → ドキュメント → 「Notion から同期」 — its states and actions. */
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import type { ProviderKeyOut } from "../src/api/ai";
import { ApiError } from "../src/api/errors";
import type { NotionSyncDroppedOut, NotionSyncItemOut, NotionSyncOut, NotionSyncRunOut, PageItem } from "../src/api/types";
import type { AppController } from "../src/state/app";
import { Store } from "../src/sync/store";
import { AdminDocsTab } from "../src/ui/AdminDocsTab";
import { droppedLabel, NotionSyncSection, placeChoices, reasonText } from "../src/ui/NotionSync";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const settle = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
const TOKEN = "ntn_" + "FakeNotionToken0".repeat(3) + "a1b2";

function token(fields: Partial<ProviderKeyOut> = {}): ProviderKeyOut {
  return { provider: "notion", source: "none", hint: null, stored: false, set_at: null, set_by: null, last_checked_at: null, last_check_ok: null, last_check_error: null, ...fields };
}

function item(fields: Partial<NotionSyncItemOut>): NotionSyncItemOut {
  return { kind: "page", title: "Page", notion_id: "a".repeat(32), page_id: "p-1", result: "added", reason: null, ...fields };
}

function run(fields: Partial<NotionSyncRunOut> = {}): NotionSyncRunOut {
  return {
    id: "run-1", trigger: "schedule", status: "done", started_at: "2026-12-03T19:00:00Z", finished_at: "2026-12-03T19:02:00Z",
    added: 0, updated: 0, skipped_edited: 0, deleted_in_notion: 0, failed: 0, incomplete: false, items: [], error: null, ...fields,
  };
}

function status(fields: Partial<NotionSyncOut> = {}): NotionSyncOut {
  return {
    configured: true, can_store: true,
    token: token({ source: "admin", hint: "a1b2", stored: true, set_at: "2026-12-03T00:00:00Z", last_checked_at: "2026-12-03T00:01:00Z", last_check_ok: true }),
    workspace_name: "Kano Lab", shared_count: 37, shared_more: false, checked_at: "2026-12-03T00:01:00Z",
    parent_page_id: null, parent_title: null, root_access: "workspace-edit", schedule: { kind: "daily", time: "04:00" },
    next_run_at: "2026-12-03T19:00:00Z", running: false, failures: 0, last_run: null, ...fields,
  };
}

function page(id: string, title: string, fields: Partial<PageItem> = {}): PageItem {
  return {
    id, title, kind: "page", parent_id: null, position: "a", my_level: "edit", deleted_at: null, is_template: false, private: false,
    created_at: "", created_by: "", head_rev_id: "", icon: null, inherit_access: true, meta_seq: 0, task_done: 0, task_total: 0, updated_at: "", updated_by: "", version: 1,
    ...fields,
  } as PageItem;
}

function setup(initial: NotionSyncOut | Error, runs: NotionSyncRunOut[] = [], pages: PageItem[] = []) {
  let state = initial;
  const api = {
    adminNotionSync: vi.fn(async () => { if (state instanceof Error) throw state; return structuredClone(state); }),
    adminNotionSyncRuns: vi.fn(async () => structuredClone(runs)),
    adminUpdateNotionSync: vi.fn(async (body: Record<string, unknown>) => {
      const current = state as NotionSyncOut;
      state = { ...current, parent_page_id: (body.parent_page_id as string | null) ?? null, root_access: body.root_access as NotionSyncOut["root_access"], schedule: body.schedule as NotionSyncOut["schedule"] };
      return structuredClone(state);
    }),
    adminRunNotionSync: vi.fn(async () => {
      state = { ...(state as NotionSyncOut), running: true, last_run: run({ id: "run-new", status: "running", trigger: "manual" }) };
      return run({ id: "run-new", status: "running", trigger: "manual" });
    }),
    adminOverwriteFromNotion: vi.fn(async (pageId: string) => item({ page_id: pageId, title: "Guide", result: "updated", reason: "overwritten" })),
    adminSetAiKey: vi.fn(async (_provider: string, key: string) => token({ source: "admin", hint: key.slice(-4), stored: true })),
    adminCheckAiKey: vi.fn(async () => token({ source: "admin", hint: "a1b2", stored: true, last_checked_at: "2026-12-03T00:05:00Z", last_check_ok: true })),
    adminDeleteAiKey: vi.fn(async () => token()),
    adminWikiPages: vi.fn(async () => []),
  };
  const store = new Store();
  const setError = vi.fn();
  const setNotice = vi.fn();
  const controller = {
    store, api, setError, setNotice, can: () => true, isAdmin: true, version: 0, subscribe: () => () => {},
    engine: { wiki: { available: true, pages: new Map(pages.map((p) => [p.id, p])) } },
  } as unknown as AppController;
  return { api, controller, setError, setNotice };
}

async function mount(initial: NotionSyncOut | Error, runs: NotionSyncRunOut[] = [], pages: PageItem[] = []) {
  const ctx = setup(initial, runs, pages);
  const view = render(<NotionSyncSection controller={ctx.controller} />);
  await settle();
  return { ...ctx, view };
}

const section = () => screen.getByTestId("notion-sync");
const runButton = () => within(section()).getByRole("button", { name: /今すぐ同期|同期しています/ }) as HTMLButtonElement;

it("not configured: the token row, a note, and nothing to run", async () => {
  await mount(status({ configured: false, token: token(), workspace_name: null, shared_count: null, next_run_at: "2026-12-03T19:00:00Z" }));
  expect(within(section()).getByText("未設定")).toBeTruthy();
  expect(screen.getByTestId("notion-not-configured").textContent).toContain("トークンを入れて");
  expect(runButton().disabled).toBe(true);
  expect(screen.queryByTestId("notion-next")).toBeNull();
  expect(screen.queryByTestId("notion-workspace")).toBeNull();
  expect(within(section()).getByText("まだ同期していません")).toBeTruthy();
});

it("configured: the workspace's name, the shared pages, the next time", async () => {
  await mount(status());
  expect(screen.getByTestId("notion-workspace").textContent).toBe("ワークスペース：Kano Lab・読めるページとデータベース：37");
  expect(within(section()).getByText("設定済み …a1b2")).toBeTruthy();
  expect(runButton().disabled).toBe(false);
  expect(screen.getByTestId("notion-next").textContent).toMatch(/^次の同期：/);
  cleanup();
  await mount(status({ shared_count: 100, shared_more: true }));
  expect(screen.getByTestId("notion-workspace").textContent).toContain("100 以上");
  cleanup();
  await mount(status({ shared_count: 0 }));
  expect(within(section()).getByText(/まだ何も共有されていません/)).toBeTruthy();
});

it("a server that cannot store keys says so and locks the field", async () => {
  await mount(status({ can_store: false, configured: false, token: token() }));
  expect(within(section()).getByText(/SECRET_KEY/).getAttribute("role")).toBe("note");
  expect((within(section()).getByLabelText("Notion のトークン") as HTMLInputElement).disabled).toBe(true);
});

it("an older server (no route): the section is not shown", async () => {
  const { setError } = await mount(new ApiError(404, "not_found", "Not Found"));
  expect(screen.queryByTestId("notion-sync")).toBeNull();
  expect(setError).not.toHaveBeenCalled();
});

it("the token is entered through the provider-key route and the state is read again", async () => {
  const { api, setNotice } = await mount(status({ configured: false, token: token(), workspace_name: null }));
  const field = within(section()).getByLabelText("Notion のトークン") as HTMLInputElement;
  fireEvent.change(field, { target: { value: `  ${TOKEN}\n` } });
  fireEvent.click(within(section()).getByRole("button", { name: "保存" }));
  await settle();
  expect(api.adminSetAiKey).toHaveBeenCalledWith("notion", TOKEN);
  expect(setNotice).toHaveBeenCalledWith("Notion のトークンを保存しました");
  expect(api.adminNotionSync).toHaveBeenCalledTimes(2);
  expect(field.value).toBe("");
});

it("saves the place, the sharing and the schedule", async () => {
  const pages = [page("p-top", "研究室"), page("p-child", "Notion", { parent_id: "p-top" }), page("p-db", "DB", { kind: "database" }), page("p-ro", "読むだけ", { my_level: "view" })];
  const { api, setNotice } = await mount(status(), [], pages);
  const place = within(section()).getByLabelText("置き場所") as HTMLSelectElement;
  expect([...place.options].map((o) => o.textContent)).toEqual(["最上位", "研究室", "　Notion"]);
  const save = within(section()).getByRole("button", { name: "設定を保存" }) as HTMLButtonElement;
  expect(save.disabled).toBe(true);
  fireEvent.change(place, { target: { value: "p-child" } });
  expect(within(section()).getByText(/そのページの共有を受け継ぎます/)).toBeTruthy();
  fireEvent.change(within(section()).getByLabelText("最初に作るページの共有"), { target: { value: "private" } });
  fireEvent.change(within(section()).getByLabelText("時刻"), { target: { value: "hourly" } });
  expect(within(section()).queryByLabelText("時刻（HH:MM）")).toBeNull();
  expect(save.disabled).toBe(false);
  fireEvent.click(save);
  await settle();
  expect(api.adminUpdateNotionSync).toHaveBeenCalledWith({ parent_page_id: "p-child", root_access: "private", schedule: { kind: "hourly", time: null } });
  expect(setNotice).toHaveBeenCalledWith("Notion からの同期の設定を保存しました");
  // daily needs its time
  fireEvent.change(within(section()).getByLabelText("時刻"), { target: { value: "daily" } });
  fireEvent.change(within(section()).getByLabelText("時刻（HH:MM）"), { target: { value: "05:30" } });
  fireEvent.click(save);
  await settle();
  expect(api.adminUpdateNotionSync).toHaveBeenLastCalledWith({ parent_page_id: "p-child", root_access: "private", schedule: { kind: "daily", time: "05:30" } });
});

it("「今すぐ同期」 starts a run and shows it running", async () => {
  const { api, setNotice } = await mount(status());
  fireEvent.click(runButton());
  await settle();
  expect(api.adminRunNotionSync).toHaveBeenCalledTimes(1);
  expect(setNotice).toHaveBeenCalledWith("Notion からの同期を始めました");
  expect(runButton().textContent).toContain("同期しています…");
  expect(runButton().disabled).toBe(true);
  expect(within(screen.getByTestId("notion-run")).getByText("同期中")).toBeTruthy();
});

it("a run already under way: the server's refusal is shown", async () => {
  const { api, setError } = await mount(status());
  api.adminRunNotionSync.mockRejectedValueOnce(new ApiError(409, "notion_sync_running", "running"));
  fireEvent.click(runButton());
  await settle();
  expect(setError).toHaveBeenCalledWith(expect.objectContaining({ code: "notion_sync_running" }));
});

it("the last run's report: counts, items with reasons, a failure, the cap", async () => {
  const last = run({
    added: 2, updated: 1, skipped_edited: 1, deleted_in_notion: 1, failed: 1, incomplete: true,
    items: [
      item({ title: "Home", result: "added" }),
      item({ title: "Guide", result: "skipped_edited", reason: "edited_in_taylis", page_id: "p-guide" }),
      item({ title: "Old", result: "deleted_in_notion", reason: "in_notion_trash" }),
      item({ kind: "file", title: "huge.bin", result: "failed", reason: "too_large", notion_id: null }),
      item({ kind: "file", title: "gone.pdf", result: "failed", reason: "fetch_failed:http_403", notion_id: null }),
    ],
  });
  await mount(status({ last_run: last, failures: 0 }), [last]);
  const report = screen.getByTestId("notion-run");
  expect(report.textContent).toContain("追加 2、上書き 1、編集済みで触らず 1、Notion で消えた 1、取れなかった 1");
  expect(report.textContent).toContain("30 分で打ち切りました");
  const rows = within(report).getAllByRole("listitem");
  expect(rows.map((r) => r.getAttribute("data-result"))).toEqual(["added", "skipped_edited", "deleted_in_notion", "failed", "failed"]);
  expect(rows[2]!.textContent).toContain("Notion のゴミ箱にある");
  expect(rows[3]!.textContent).toContain("添付の上限を超える");
  expect(rows[4]!.textContent).toContain("Notion から取れなかった");
  expect(within(rows[1]!).getByRole("button", { name: "Notion の内容で上書き" })).toBeTruthy();
  expect(within(rows[0]!).queryByRole("button")).toBeNull();
  cleanup();

  const failed = run({ status: "failed", error: "notion_unauthorized" });
  await mount(status({ last_run: failed, failures: 3 }), [failed]);
  expect(within(screen.getByTestId("notion-run")).getByRole("alert").textContent).toContain("Notion がトークンを受け付けませんでした");
  expect(within(section()).getByText("3 回続けて失敗しています")).toBeTruthy();
});

it("「Notion の内容で上書き」 asks first, then shows the new result", async () => {
  const last = run({ skipped_edited: 1, items: [item({ title: "Guide", result: "skipped_edited", reason: "edited_in_taylis", page_id: "p-guide" })] });
  const { api, setNotice } = await mount(status({ last_run: last }), [last]);
  fireEvent.click(within(screen.getByTestId("notion-run")).getByRole("button", { name: "Notion の内容で上書き" }));
  const dialog = screen.getByRole("dialog");
  expect(dialog.textContent).toContain("このページを Notion の内容で上書きしますか？Taylis での編集はページの履歴に残ります。");
  expect(api.adminOverwriteFromNotion).not.toHaveBeenCalled();
  fireEvent.click(within(dialog).getByRole("button", { name: "Notion の内容で上書き" }));
  await settle();
  expect(api.adminOverwriteFromNotion).toHaveBeenCalledWith("p-guide");
  expect(setNotice).toHaveBeenCalledWith("「Guide」を Notion の内容で上書きしました");
  const row = within(screen.getByTestId("notion-run")).getByRole("listitem");
  expect(row.getAttribute("data-result")).toBe("updated");
  expect(row.textContent).toContain("Notion の内容で上書きした");
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("a refused overwrite (gone from Notion) is shown and the row stays", async () => {
  const last = run({ skipped_edited: 1, items: [item({ title: "Guide", result: "skipped_edited", page_id: "p-guide" })] });
  const { api, setError } = await mount(status({ last_run: last }), [last]);
  api.adminOverwriteFromNotion.mockRejectedValueOnce(new ApiError(409, "notion_page_gone", "gone", { reason: "in_notion_trash" }));
  fireEvent.click(within(screen.getByTestId("notion-run")).getByRole("button", { name: "Notion の内容で上書き" }));
  fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Notion の内容で上書き" }));
  await settle();
  expect(setError).toHaveBeenCalledWith(expect.objectContaining({ code: "notion_page_gone" }));
  expect(within(screen.getByTestId("notion-run")).getByRole("listitem").getAttribute("data-result")).toBe("skipped_edited");
});

it("earlier runs can be opened", async () => {
  const last = run({ id: "run-2", added: 1, items: [item({ title: "New" })] });
  const older = run({ id: "run-1", trigger: "manual", status: "failed", error: "notion_unavailable" });
  await mount(status({ last_run: last }), [last, older]);
  const list = within(section()).getByRole("list", { name: "前の同期" });
  fireEvent.click(within(list).getByRole("button", { name: "この回を見る" }));
  expect(within(section()).getByText("前の同期の報告")).toBeTruthy();
  expect(within(screen.getByTestId("notion-run")).getByRole("alert").textContent).toContain("Notion に接続できませんでした");
});

it("is at the top of 管理 → ドキュメント", async () => {
  const { controller } = setup(status());
  render(<AdminDocsTab controller={controller} />);
  await settle();
  expect(screen.getByTestId("notion-sync")).toBeTruthy();
});

it("reasons and places in words", () => {
  expect(reasonText("more_data_sources:2")).toBe("2 つ目以降のデータソース（2 個）は同期しない");
  expect(reasonText("something_new")).toBe("something_new");
  expect(reasonText(null)).toBeNull();
  expect(placeChoices([page("b", "B", { position: "b" }), page("a", "A", { position: "a" }), page("t", "T", { is_template: true })]).map((c) => c.label)).toEqual(["A", "B"]);
});

// --- M220: 「取り込めなかったもの」 ------------------------------------------------------------------

function dropped(kind: string, count: number, pages: number, titles: string[] = []): NotionSyncDroppedOut {
  return {
    kind, count, pages,
    examples: titles.map((title, n) => ({ title, notion_id: n === 2 ? null : `${n}`.repeat(32), page_id: `p-${n}` })),
  };
}

it("the report's 「取り込めなかったもの」: kinds in words, counts, the pages with the most", async () => {
  const last = run({
    added: 3,
    dropped: [
      dropped("text_color:red", 1234, 12, ["Home", "Guide", ""]),
      dropped("columns", 5, 3, ["Guide"]),
      dropped("property:formula:number", 2, 1, ["Papers"]),
      dropped("comments_unreadable", 0, 0),
    ],
  });
  await mount(status({ last_run: last }), [last]);
  const table = screen.getByTestId("notion-dropped");
  expect(within(table).getByText("取り込めなかったもの")).toBeTruthy();
  const rows = within(table).getAllByRole("row").slice(1);
  expect(rows.map((r) => r.getAttribute("data-kind"))).toEqual(["text_color:red", "columns", "property:formula:number", "comments_unreadable"]);
  const cells = (n: number) => within(rows[n]!).getAllByRole("cell").map((c) => c.textContent);
  expect(cells(0)).toEqual(["文字の色（赤）", (1234).toLocaleString("ja"), "12", "Home、Guide、無題"]);
  expect(cells(1)).toEqual(["列（縦に並べた）", "5", "3", "Guide"]);
  expect(cells(2)[0]).toBe("プロパティ：数式 → 数の値");
  expect(cells(3)).toEqual(["コメント（インテグレーションに「コメントを読む」が無いので数えていない）", "—", "—", ""]);
  const links = within(rows[0]!).getAllByRole("link");
  expect(links.map((a) => a.getAttribute("href"))).toEqual([`https://www.notion.so/${"0".repeat(32)}`, `https://www.notion.so/${"1".repeat(32)}`]);
  // the items above stay a list of their own
  expect(within(screen.getByTestId("notion-run")).queryAllByRole("listitem")).toEqual([]);
  cleanup();

  const many = run({ dropped: Array.from({ length: 15 }, (_, n) => dropped(`formula_fn:f${n}`, 20 - n, 1)) });
  await mount(status({ last_run: many }), [many]);
  const folded = screen.getByTestId("notion-dropped");
  expect(within(folded).getAllByRole("row")).toHaveLength(13);
  fireEvent.click(within(folded).getByRole("button", { name: "さらに 3 種類" }));
  expect(within(folded).getAllByRole("row")).toHaveLength(16);
  cleanup();

  // a run before M220 (or one that read nothing new) has no table
  await mount(status({ last_run: run({ added: 1 }) }), []);
  expect(screen.queryByTestId("notion-dropped")).toBeNull();
});

it("dropped kinds in words, unknown ones as they are", () => {
  expect(droppedLabel("background:blue")).toBe("背景の色（青。太字やリンクと重なってハイライトにできなかった）");
  expect(droppedLabel("block_background:purple")).toBe("ブロックの背景の色（紫）");
  expect(droppedLabel("embed:youtube.com")).toBe("埋め込み（youtube.com。URL のカードにした）");
  expect(droppedLabel("external_file:pdf")).toBe("外部に置いたファイル（PDF。リンクにした）");
  expect(droppedLabel("block:button")).toBe("取り込まないブロック（ボタン）");
  expect(droppedLabel("block:some_new")).toBe("取り込まないブロック（some_new）");
  expect(droppedLabel("icon:image")).toBe("画像のアイコン");
  expect(droppedLabel("icon:icon")).toBe("アイコン（icon）");
  expect(droppedLabel("cover:external")).toBe("外部のリンクのカバー");
  // M231: a timeline is made as one; what it could not keep has its own words (others as before).
  expect(droppedLabel("view:timeline_without_date")).toBe("日付のプロパティの無いタイムライン（表にした）");
  expect(droppedLabel("view:form")).toBe("ビュー（form。Taylis に無い種類なので作らない）");
  expect(droppedLabel("view_option:arrows")).toBe("タイムラインの依存関係の矢印（このデータベース自身への関係でないので外した）");
  expect(droppedLabel("view_option:zoom_year")).toBe("ビューの設定を外した（zoom_year）");
  expect(droppedLabel("property:files:body")).toBe("プロパティ：ファイル → 行の本文の末尾のリンク");
  expect(droppedLabel("property:place:none")).toBe("プロパティ：場所 → 取り込まない");
  expect(droppedLabel("formula_fn:dateBetween")).toBe("数式の関数 dateBetween");
  expect(droppedLabel("rollup_fn:sum")).toBe("ロールアップの関数 sum");
  // M222 / M227 kinds
  expect(droppedLabel("view:chart")).toBe("ビュー（chart。Taylis に無い種類なので作らない）");
  expect(droppedLabel("view_filter:ends_with")).toBe("ビューの絞り込みを外した（ends_with）");
  expect(droppedLabel("views:too_many")).toBe("データベースのビュー（上限の 20 を超えたので移せなかった）");
  expect(droppedLabel("comment_unplaced")).toBe("ブロックへのコメント（場所を移せず、ページ全体のコメントにした）");
  expect(droppedLabel("comment_skipped:edited_in_taylis")).toBe("コメント（Taylis で直したので上書きしない）");
  expect(droppedLabel("file:too_large")).toBe("ファイル（添付の上限を超える）");
  expect(droppedLabel("views")).toBe("データベースのビュー（上限の 20 を超えたので移せなかった）");
  expect(droppedLabel("something_newer:x")).toBe("something_newer:x");
});
