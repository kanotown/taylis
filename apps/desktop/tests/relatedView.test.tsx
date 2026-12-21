// @vitest-environment jsdom
/**
 * M253 (docs/AI.md §15.17): 「関連研究」 — the databases the paper tasks I can see fill (a tab each), the tasks beside the one
 * on screen, my tasks filling none, and 「論文の仕事を追加」 (the channel first, then the form adding only to it).
 */
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { AiStatusOut, AiTaskOut } from "../src/api/ai";
import { ApiError } from "../src/api/errors";
import type { ChannelOut, UserMe, UserPublic } from "../src/api/types";
import { setLocale } from "../src/i18n";
import type { AppController } from "../src/state/app";
import { Store } from "../src/sync/store";
import { relatedDatabases, relatedTaskStart } from "../src/ui/aiTaskRules";
import { taskPolling } from "../src/ui/AiTasks";
import { RelatedView } from "../src/ui/RelatedView";

// The database itself is the Docs' view (its own tests): here only which one is on screen, and where its row pane goes
// (like the real one: into the pane host the page offers, DatabaseView.tsx).
vi.mock("../src/ui/DatabaseView", async () => {
  const { useContext, useState } = await import("react");
  const { createPortal } = await import("react-dom");
  const { DocsPaneContext } = await vi.importActual<typeof import("../src/ui/DocsPanes")>("../src/ui/DocsPanes");
  return {
    DatabaseView: ({ databaseId, onOpenRowPage }: { databaseId: string; onOpenRowPage: (id: string) => void }) => {
      const pane = useContext(DocsPaneContext);
      const [peek, setPeek] = useState(false);
      return (
        <div data-testid="database-view" data-database={databaseId}>
          <button type="button" onClick={() => onOpenRowPage("row-1")}>行を開く</button>
          <button type="button" onClick={() => setPeek(true)}>横に開く</button>
          {peek && (pane?.host ? createPortal(<aside data-testid="row-peek" />, pane.host) : <aside data-testid="row-peek" />)}
        </div>
      );
    },
  };
});
vi.mock("../src/ui/DocPage", () => ({ DocPage: () => null }));

const settle = () => act(async () => { for (let i = 0; i < 6; i++) await new Promise((resolve) => setTimeout(resolve, 0)); });

beforeEach(() => {
  setLocale("ja");
  taskPolling.intervalMs = 0;
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const ME = "11111111-1111-4111-8111-111111111111";
const BOB = "22222222-2222-4222-8222-222222222222";
const CLAUDE = { id: "agent-1", bot_user_id: "bot-1", name: "Claude", model: "claude-opus-5-5" as const, web_search: false, allow_private: true, is_default: true };
const STATUS: AiStatusOut = { available: true, summary_available: true, agents: [CLAUDE], member_tasks: true };

function task(fields: Partial<AiTaskOut> = {}): AiTaskOut {
  return {
    id: "task-1", agent_id: CLAUDE.id, kind: "paper_digest", name: "論文ピックアップ", channel_id: "ch-times-me",
    instructions: "", keywords: ["intraoral scan"], schedule: { kind: "weekly", weekdays: [0], time: "09:00" }, tz: "Asia/Tokyo",
    max_items: 5, sources: { arxiv: true, openalex: true, crossref: true, pubmed: false, jstage: false, web_search: false },
    arxiv_categories: [], venues: [], feeds: [], language: "ja", post_when_empty: false, enabled: true,
    next_run_at: "2026-12-21T00:00:00Z", last_run_at: null, last_status: null, last_error: null, last_cost_usd: null, open_run_id: null,
    created_by: ME, owner_id: ME, can_manage: true, database_id: "db-papers", database_title: "関連研究データベース", post_to_channel: false,
    created_at: "2026-12-01T00:00:00Z", updated_at: "2026-12-01T00:00:00Z",
    ...fields,
  };
}

function setup({ tasks, status = STATUS, pages = [] }: {
  tasks: AiTaskOut[] | Error;
  status?: AiStatusOut | null;
  pages?: { id: string; kind: "page" | "database"; title: string; my_level: "view" | "edit" | "full" }[];
}) {
  const store = new Store();
  store.setMe({ id: ME, username: "me", display_name: "わたし", role: "member" } as unknown as UserMe);
  store.upsertUser({ id: ME, username: "me", display_name: "わたし", role: "member" } as UserPublic);
  store.upsertUser({ id: BOB, username: "bob", display_name: "ボブ", role: "member" } as UserPublic);
  store.setAiStatus(status);
  store.upsertChannel({ id: "ch-times-me", name: "times-me", type: "public", archived: false, posting_policy: "everyone" } as unknown as ChannelOut, { isMember: true, membership: { role: "owner" } as never });
  store.upsertChannel({ id: "ch-times-bob", name: "times-bob", type: "public", archived: false, posting_policy: "everyone" } as unknown as ChannelOut, { isMember: false, membership: null as never });
  store.upsertChannel({ id: "ch-lab", name: "lab", type: "public", archived: false, posting_policy: "everyone" } as unknown as ChannelOut, { isMember: true, membership: { role: "member" } as never });
  const list = tasks;
  const api = {
    visibleAiTasks: vi.fn(async () => { if (list instanceof Error) throw list; return list; }),
    createChannelAiTask: vi.fn(async (_channel: string, body: object) => ({ ...task(), ...body, id: "task-new" }) as AiTaskOut),
    updateAiTask: vi.fn(async (id: string, patch: object) => ({ ...task(), ...patch, id })),
    deleteAiTask: vi.fn(async () => undefined),
    startAiTaskRun: vi.fn(),
    aiTaskRun: vi.fn(),
    aiVenues: vi.fn(async () => []),
  };
  const wiki = { pages: new Map(pages.map((p) => [p.id, p])), hasTree: true, version: 1, subscribe: () => () => {}, loadTree: vi.fn(async () => {}) };
  const requestOpenPage = vi.fn();
  const controller = {
    store, api, isAdmin: false, isGuest: false, can: () => false, subscribe: () => () => {}, setError: vi.fn(), setNotice: vi.fn(), requestOpenPage, engine: { wiki },
  } as unknown as AppController;
  render(<RelatedView controller={controller} compact={false} />);
  return { api, requestOpenPage };
}

describe("the databases 「関連研究」 shows (M253)", () => {
  it("each database once, readable ones only; mine first, then the most tasks, then by title", () => {
    const list = relatedDatabases([
      { database_id: "db-b", database_title: "B", owner_id: BOB },
      { database_id: "db-a", database_title: "A", owner_id: BOB },
      { database_id: "db-c", database_title: "C", owner_id: BOB },
      { database_id: "db-c", database_title: "C", owner_id: BOB },
      { database_id: "db-mine", database_title: "Z", owner_id: ME },
      { database_id: "db-hidden", database_title: null, owner_id: ME },
      { database_id: null, database_title: null, owner_id: ME },
    ], ME);
    expect(list.map((d) => [d.id, d.tasks, d.mine])).toEqual([["db-mine", 1, true], ["db-c", 2, false], ["db-a", 1, false], ["db-b", 1, false]]);
  });

  it("a new task starts adding only to the database on screen when I may edit it", () => {
    expect(relatedTaskStart("db-papers", true)).toEqual({ databaseId: "db-papers", postToChannel: false });
    expect(relatedTaskStart("db-papers", false)).toBeNull();
  });
});

describe("the place 「関連研究」 (M253)", () => {
  it("shows a tab per database, the one on screen and the tasks filling it; a row opens in Docs", async () => {
    const { api, requestOpenPage } = setup({
      tasks: [
        task(),
        task({ id: "task-2", name: "ボブの論文", channel_id: "ch-times-bob", owner_id: BOB, can_manage: false }),
        task({ id: "task-3", name: "別の表", database_id: "db-other", database_title: "読書会", owner_id: BOB, can_manage: false }),
        task({ id: "task-4", name: "表の無い仕事", database_id: null, database_title: null, post_to_channel: true }),
      ],
    });
    await settle();
    expect(api.visibleAiTasks).toHaveBeenCalledTimes(1);
    const tabs = within(screen.getByRole("tablist", { name: "データベース" })).getAllByRole("tab");
    expect(tabs.map((tab) => [tab.textContent, tab.getAttribute("aria-selected")])).toEqual([["関連研究データベース", "true"], ["読書会", "false"]]);
    expect(screen.getByTestId("database-view").dataset.database).toBe("db-papers");
    const list = screen.getByRole("list", { name: "このデータベースに足す論文の仕事" });
    const rows = within(list).getAllByTestId("ai-task-row");
    expect(rows.map((row) => row.textContent)).toEqual([expect.stringContaining("論文ピックアップ"), expect.stringContaining("ボブの論文")]);
    expect(rows[0]!.textContent).toContain("#times-me");
    expect(rows[1]!.textContent).toContain("作った人：ボブ");
    expect(within(rows[0]!).getByRole("button", { name: /今すぐ足す/ })).toBeTruthy();
    expect(within(rows[1]!).queryByRole("button")).toBeNull();
    // My task that fills no database comes last, to be given one.
    const others = screen.getByRole("list", { name: "データベースに足していない自分の仕事" });
    expect(within(others).getByTestId("ai-task-row").textContent).toContain("表の無い仕事");

    fireEvent.click(screen.getByRole("button", { name: "行を開く" }));
    expect(requestOpenPage).toHaveBeenCalledWith("row-1");
    fireEvent.click(screen.getByRole("button", { name: /ドキュメントで開く/ }));
    expect(requestOpenPage).toHaveBeenLastCalledWith("db-papers");

    // A row beside the list stands outside the scrolling area, so scrolling the list keeps it in view.
    fireEvent.click(screen.getByRole("button", { name: "横に開く" }));
    const peek = screen.getByTestId("row-peek");
    expect(document.querySelector("[data-related-page] [data-scroll-memory]")!.contains(peek)).toBe(false);
    expect(peek.parentElement!.hasAttribute("data-docs-pane-host")).toBe(true);
    expect(peek.closest("[data-page-area]")).toBeTruthy();

    fireEvent.click(tabs[1]!);
    expect(screen.getByTestId("database-view").dataset.database).toBe("db-other");
    const otherList = screen.getByRole("list", { name: "このデータベースに足す論文の仕事" });
    expect(within(otherList).getAllByTestId("ai-task-row").map((row) => row.textContent)).toEqual([expect.stringContaining("別の表")]);
  });

  it("with no database yet it says how to start one, and an old server says it is too old", async () => {
    setup({ tasks: [] });
    await settle();
    expect(screen.getByTestId("related-empty").textContent).toContain("論文の仕事で「データベース」を選ぶと");
    expect(screen.queryByTestId("database-view")).toBeNull();
    cleanup();
    setup({ tasks: new ApiError(404, "not_found", "Not Found") });
    await settle();
    expect(screen.getByText(/このサーバはまだ関連研究に対応していません/)).toBeTruthy();
  });

  it("「論文の仕事を追加」 asks for the channel, then starts the form adding only to the database on screen", async () => {
    const { api } = setup({
      tasks: [task()],
      pages: [{ id: "db-papers", kind: "database", title: "関連研究データベース", my_level: "edit" }],
    });
    await settle();
    fireEvent.click(screen.getByRole("button", { name: /論文の仕事を追加/ }));
    const picker = screen.getByRole("dialog", { name: "どのチャンネルの仕事にしますか" });
    const select = within(picker).getByRole("combobox", { name: "チャンネル" }) as HTMLSelectElement;
    // Only channels I may post in (not times-bob, which I am not in); my last task's channel first.
    expect([...select.options].map((option) => option.textContent)).toEqual(["#lab", "#times-me"]);
    expect(select.value).toBe("ch-times-me");
    fireEvent.change(select, { target: { value: "ch-lab" } });
    fireEvent.click(within(picker).getByRole("button", { name: "次へ" }));
    const dialog = screen.getByRole("dialog", { name: "定期の仕事を追加" });
    expect((within(dialog).getByTestId("ai-task-database-select") as HTMLSelectElement).value).toBe("db-papers");
    expect((within(dialog).getByTestId("ai-task-database-only") as HTMLInputElement).checked).toBe(true);
    fireEvent.change(within(dialog).getByLabelText(/検索の語/), { target: { value: "dental 3D" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "作成" }));
    await settle();
    expect(api.createChannelAiTask).toHaveBeenCalledWith("ch-lab", expect.objectContaining({ database_id: "db-papers", post_to_channel: false }));
    expect(api.visibleAiTasks).toHaveBeenCalledTimes(2);
  });
});
