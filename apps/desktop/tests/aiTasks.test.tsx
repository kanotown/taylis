// @vitest-environment jsdom
/**
 * M196 (docs/AI.md §15): 管理 →「AI」→ a bot's 「定期の仕事」 — the list, the form, 今すぐ試す / 今すぐ投稿, the journal lookup.
 * M241 (§15.14): the channel details' 「AI の定期の仕事」 (members' tasks), the admin's switch and who made each task.
 * M248 (§15.15): the papers also into a database; M250 (§15.16): only into the database.
 */
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { AiAgentOut, AiStatusOut, AiTaskOut, AiTaskRunOut } from "../src/api/ai";
import { ApiError } from "../src/api/errors";
import { setLocale } from "../src/i18n";
import type { AppController } from "../src/state/app";
import { Store } from "../src/sync/store";
import type { ChannelState } from "../src/sync/types";
import type { AdminWorkspaceSettingsOut, ChannelOut, UserMe, UserPublic } from "../src/api/types";
import { canAddChannelTask, databaseChoices, databaseLine, emptyTaskDraft, memberTaskCreateBody, splitList, taskCreateBody, taskDraftProblem, taskMakerLine, taskPatch, taskScheduleLabel, draftFromTask, lastRunLine, runOutcome, sourceCountsLine, suggestedDatabase } from "../src/ui/aiTaskRules";
import { AiTasksDialog, MemberTasksSwitch, taskPolling } from "../src/ui/AiTasks";
import { ChannelAiTasks } from "../src/ui/ChannelAiTasks";

const settle = () => act(async () => { for (let i = 0; i < 5; i++) await new Promise((resolve) => setTimeout(resolve, 0)); });

beforeEach(() => {
  setLocale("ja");
  taskPolling.intervalMs = 0;
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const AGENT: AiAgentOut = {
  id: "agent-1", bot_user_id: "bot-1", username: "ai-claude", name: "Claude, do it.", character: "", model: "claude-opus-5-5",
  effort: "medium", allow_private: false, enabled: true, created_at: "2026-11-01T00:00:00Z", updated_at: "2026-11-01T00:00:00Z",
};

function task(fields: Partial<AiTaskOut> = {}): AiTaskOut {
  return {
    id: "task-1", agent_id: AGENT.id, kind: "paper_digest", name: "論文ピックアップ", channel_id: "ch-papers",
    instructions: "歯科の 3D", keywords: ["intraoral scan"], schedule: { kind: "weekly", weekdays: [0], time: "09:00" }, tz: "Asia/Tokyo",
    max_items: 5, sources: { arxiv: true, openalex: true, crossref: true, pubmed: false, jstage: false, web_search: false },
    arxiv_categories: [], venues: [], feeds: [], language: "ja", post_when_empty: false, enabled: true,
    next_run_at: "2026-11-30T00:00:00Z", last_run_at: null, last_status: null, last_error: null, last_cost_usd: null, open_run_id: null,
    created_by: "admin", created_at: "2026-11-01T00:00:00Z", updated_at: "2026-11-01T00:00:00Z",
    ...fields,
  };
}

function run(fields: Partial<AiTaskRunOut> = {}): AiTaskRunOut {
  return {
    id: "run-1", task_id: "task-1", trigger: "preview", status: "pending", requested_by: "admin", created_at: "2026-11-29T00:00:00Z",
    started_at: null, finished_at: null, since: null, until: null, candidate_count: 0, picked_count: 0, source_counts: {},
    message_id: null, body: null, error: null, cost_usd: null, ...fields,
  };
}

function setup(tasks: AiTaskOut[] | Error = [task()]) {
  const store = new Store();
  store.upsertChannel({ id: "ch-papers", name: "papers", type: "public", archived: false } as unknown as ChannelOut, { isMember: true });
  store.upsertChannel({ id: "ch-general", name: "general", type: "public", archived: false } as unknown as ChannelOut, { isMember: true });
  store.upsertChannel({ id: "ch-secret", name: "secret", type: "private", archived: false } as unknown as ChannelOut, { isMember: true });
  const api = {
    adminAiTasks: vi.fn(async () => { if (tasks instanceof Error) throw tasks; return tasks; }),
    adminCreateAiTask: vi.fn(async (_agent: string, body: unknown) => ({ ...task(), ...(body as object), id: "task-2" })),
    adminUpdateAiTask: vi.fn(async (id: string, patch: unknown) => ({ ...task(), ...(patch as object), id })),
    adminDeleteAiTask: vi.fn(async () => undefined),
    adminStartAiTaskRun: vi.fn(async (_id: string, preview: boolean) => run({ trigger: preview ? "preview" : "manual" })),
    adminAiTaskRun: vi.fn(async () => run({ status: "preview", body: "**今週の論文ピックアップ（1 件）**\n\n**1.** [Teeth in 3D](https://doi.org/10.1/x) — Ito K", candidate_count: 12, picked_count: 1, cost_usd: 0.0812, source_counts: { arxiv: { found: 7, error: null, requests: 1 }, crossref: { found: 0, error: "HTTP 503", requests: 1 } } })),
    adminAiVenues: vi.fn(async () => [{ name: "Journal of Dentistry", issn: "0300-5712", openalex_id: "S123", publisher: "Elsevier BV", type: "journal", works_count: 9000 }]),
  };
  const setError = vi.fn();
  const controller = { store, api, setError, isAdmin: true, can: () => true, subscribe: () => () => {} } as unknown as AppController;
  const onClose = vi.fn();
  render(<AiTasksDialog controller={controller} agent={AGENT} onClose={onClose} />);
  return { api, setError, store };
}

describe("the list", () => {
  it("shows each task with its schedule, channel and last run", async () => {
    setup([
      task(),
      task({ id: "task-2", name: "毎日の論文", schedule: { kind: "daily", time: "08:30" }, enabled: false, last_run_at: "2026-11-28T00:00:00Z", last_status: "failed", last_error: "今月の AI の利用上限に達しました" }),
      task({ id: "task-3", name: "済み", last_run_at: "2026-11-23T00:00:00Z", last_status: "posted", last_cost_usd: 0.0812 }),
    ]);
    await settle();
    const list = screen.getByRole("list", { name: "定期の仕事" });
    const rows = within(list).getAllByTestId("ai-task-row");
    expect(rows).toHaveLength(3);
    expect(within(rows[0]!).getByText("#papers")).toBeTruthy();
    expect(rows[0]!.textContent).toContain("毎週 月 9:00");
    expect(rows[0]!.textContent).toContain("最大 5 件");
    expect(rows[1]!.textContent).toContain("毎日 8:30");
    expect(within(rows[1]!).getByText("停止中")).toBeTruthy();
    expect(within(rows[1]!).getByTestId("ai-task-last").textContent).toContain("失敗：今月の AI の利用上限に達しました");
    expect(within(rows[2]!).getByTestId("ai-task-last").textContent).toContain("投稿しました · $0.08");
    expect(screen.getByText(/研究室のメッセージは送りません/)).toBeTruthy();
    expect(screen.getByText(/今月の予算に数えられます/)).toBeTruthy();
  });

  it("an older server says so", async () => {
    setup(new ApiError(404, "not_found", "Not Found"));
    await settle();
    expect(screen.getByText(/このサーバはまだ定期の仕事に対応していません/)).toBeTruthy();
  });

  it("says who made each task: a member's by name, the admin screen's as 管理者 (M241)", async () => {
    const { store } = setup([task(), task({ id: "task-2", name: "ボブの論文", owner_id: "bob", can_manage: true })]);
    store.upsertUser({ id: "bob", username: "bob", display_name: "ボブ", role: "member" } as UserPublic);
    await settle();
    const rows = screen.getAllByTestId("ai-task-row");
    expect(rows[0]!.textContent).toContain("作った人：管理者");
    expect(rows[1]!.textContent).toContain("作った人：ボブ");
    // Administrators manage members' tasks here too.
    expect(within(rows[1]!).getByRole("button", { name: /編集/ })).toBeTruthy();
  });
});

describe("running", () => {
  it("今すぐ試す shows the would-be post, the sources' counts and the cost", async () => {
    const { api } = setup();
    await settle();
    fireEvent.click(screen.getByRole("button", { name: /今すぐ試す/ }));
    await settle();
    expect(api.adminStartAiTaskRun).toHaveBeenCalledWith("task-1", true);
    expect(api.adminAiTaskRun).toHaveBeenCalledWith("run-1");
    const preview = await screen.findByTestId("ai-task-preview");
    expect(within(preview).getByRole("link", { name: "Teeth in 3D" })).toBeTruthy();
    expect(preview.textContent).toContain("候補 12 件から 1 件");
    expect(preview.textContent).toContain("arXiv 7 · Crossref 失敗（HTTP 503）");
    expect(preview.textContent).toContain("この試しの費用：$0.08（今月の予算に数えます）");
  });

  it("今すぐ投稿 follows the run and says how it went", async () => {
    const { api } = setup();
    api.adminAiTaskRun.mockResolvedValueOnce(run({ trigger: "manual", status: "running" }));
    api.adminAiTaskRun.mockResolvedValueOnce(run({ trigger: "manual", status: "posted", picked_count: 3 }));
    await settle();
    fireEvent.click(screen.getByRole("button", { name: /今すぐ投稿/ }));
    await settle();
    await settle();
    expect(api.adminStartAiTaskRun).toHaveBeenCalledWith("task-1", false);
    expect(screen.getByText("3 件の論文を投稿しました")).toBeTruthy();
    expect(api.adminAiTasks.mock.calls.length).toBeGreaterThanOrEqual(2); // the list was read again
  });

  it("a busy task says so", async () => {
    const { api } = setup();
    api.adminStartAiTaskRun.mockRejectedValueOnce(new ApiError(409, "ai_task_busy", "busy"));
    await settle();
    fireEvent.click(screen.getByRole("button", { name: /今すぐ投稿/ }));
    await settle();
    expect(screen.getByText("この定期の仕事は実行中です。終わってからお試しください")).toBeTruthy();
  });
});

describe("the form", () => {
  it("creates a task with the lab's interests, phrases, sources, a looked-up journal and a feed", async () => {
    const { api } = setup([]);
    await settle();
    fireEvent.click(screen.getByRole("button", { name: /仕事を追加/ }));
    await settle();
    const dialog = screen.getByRole("dialog", { name: "定期の仕事を追加" });
    // Only channels the bot may post to (no private one without allow_private).
    const channel = within(dialog).getByLabelText(/投稿先のチャンネル/) as HTMLSelectElement;
    expect([...channel.options].map((o) => o.textContent)).toEqual(["#general", "#papers"]);
    fireEvent.change(channel, { target: { value: "ch-papers" } });
    fireEvent.change(within(dialog).getByLabelText(/^研究室の関心/), { target: { value: "歯科の 3D モデルと追跡" } });
    fireEvent.change(within(dialog).getByLabelText(/検索の語/), { target: { value: "intraoral scan\ntooth tracking, intraoral scan" } });
    fireEvent.click(within(dialog).getByRole("checkbox", { name: /PubMed/ }));
    fireEvent.click(within(dialog).getByRole("checkbox", { name: /^arXiv/ }));
    fireEvent.change(within(dialog).getByLabelText("雑誌・会議を名前で探す"), { target: { value: "journal of dentistry" } });
    fireEvent.click(within(dialog).getByRole("button", { name: /^探す/ }));
    await settle();
    expect(api.adminAiVenues).toHaveBeenCalledWith("journal of dentistry");
    const found = within(dialog).getByRole("list", { name: "見つかった雑誌・会議" });
    expect(found.textContent).toContain("Elsevier BV · 0300-5712 · journal");
    fireEvent.click(within(found).getByRole("button", { name: /追加/ }));
    fireEvent.click(within(dialog).getByRole("button", { name: /フィードを追加/ }));
    fireEvent.change(within(dialog).getByLabelText("フィードの URL"), { target: { value: "https://rss.example.org/mia" } });
    fireEvent.change(within(dialog).getByLabelText("要約の言葉"), { target: { value: "en" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "作成" }));
    await settle();
    expect(api.adminCreateAiTask).toHaveBeenCalledTimes(1);
    const [agentId, body] = api.adminCreateAiTask.mock.calls[0]!;
    expect(agentId).toBe("agent-1");
    expect(body).toMatchObject({
      kind: "paper_digest",
      name: "論文ピックアップ",
      channel_id: "ch-papers",
      instructions: "歯科の 3D モデルと追跡",
      keywords: ["intraoral scan", "tooth tracking"],
      schedule: { kind: "weekly", weekdays: [0], time: "09:00" },
      max_items: 5,
      sources: { arxiv: false, openalex: true, crossref: true, pubmed: true, jstage: false, web_search: false },
      venues: [{ name: "Journal of Dentistry", issn: "0300-5712", openalex_id: "S123" }],
      feeds: [{ url: "https://rss.example.org/mia", name: null }],
      language: "en",
      post_when_empty: false,
      enabled: true,
    });
  });

  it("cannot be saved without anything to look for", async () => {
    setup([]);
    await settle();
    fireEvent.click(screen.getByRole("button", { name: /仕事を追加/ }));
    await settle();
    const dialog = screen.getByRole("dialog", { name: "定期の仕事を追加" });
    expect(within(dialog).getByRole("alert").textContent).toBe("検索の語・arXiv の分野・注目の雑誌・フィードのどれかを入れてください");
    expect((within(dialog).getByRole("button", { name: "作成" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("an edit sends only what changed; pausing is one click", async () => {
    const { api } = setup();
    await settle();
    fireEvent.click(screen.getByRole("button", { name: /編集/ }));
    await settle();
    const dialog = screen.getByRole("dialog", { name: "「論文ピックアップ」を編集" });
    fireEvent.click(within(dialog).getByRole("radio", { name: "毎日" }));
    fireEvent.change(within(dialog).getByLabelText("1 回に紹介する数"), { target: { value: "3" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "保存" }));
    await settle();
    expect(api.adminUpdateAiTask).toHaveBeenCalledWith("task-1", { schedule: { kind: "daily", time: "09:00" }, max_items: 3 });
    fireEvent.click(screen.getByRole("button", { name: /止める/ }));
    await settle();
    expect(api.adminUpdateAiTask).toHaveBeenLastCalledWith("task-1", { enabled: false });
  });
});

describe("rules", () => {
  it("splits phrases and builds the body", () => {
    expect(splitList(" a  b \n\nA B, c、d ")).toEqual(["a b", "c", "d"]);
    const draft = { ...emptyTaskDraft("Asia/Tokyo", "ch"), keywords: "x", categories: "cs.CV, eess.IV cs.CV" };
    expect(taskCreateBody(draft).arxiv_categories).toEqual(["cs.CV", "eess.IV"]);
    expect(taskDraftProblem(draft)).toBeNull();
    expect(taskDraftProblem({ ...draft, venues: [{ name: "J", issn: "12", openalex_id: "" }] })).toBe("ISSN は 1234-567X の形です");
    expect(taskDraftProblem({ ...draft, sources: { arxiv: false, openalex: false, crossref: false, pubmed: false, jstage: false, web_search: true } })).toBe("探す場所を 1 つ以上選んでください");
    // A feed counts as a place to look.
    expect(taskDraftProblem({ ...draft, sources: { arxiv: false, openalex: false, crossref: false, pubmed: false, jstage: false, web_search: false }, feeds: [{ url: "https://x.example/rss", name: "" }] })).toBeNull();
  });

  it("an unchanged form sends nothing", () => {
    const row = task({ venues: [{ name: "J", issn: "0300-5712", openalex_id: null }], feeds: [{ url: "https://x.example/rss", name: null }] });
    expect(taskPatch(row, draftFromTask(row))).toEqual({});
  });

  it("labels", () => {
    expect(taskScheduleLabel(task({ schedule: { kind: "daily", time: "07:05" } }), "Asia/Tokyo")).toBe("毎日 7:05");
    expect(taskScheduleLabel(task({ tz: "Europe/Berlin" }), "Asia/Tokyo")).toBe("毎週 月 9:00 (Europe/Berlin)");
    expect(lastRunLine(task())).toBeNull();
    expect(sourceCountsLine({ source_counts: { feed: { found: 3, error: "MIA: http_error", requests: 2 }, jstage: { found: 0, error: null, requests: 1 } } })).toBe("フィード 3 · J-STAGE 0");
  });
});

// --- M241 (docs/AI.md §15.14): members' tasks in a channel's details ------------------------------------------------

const ME = "11111111-1111-4111-8111-111111111111";
const BOB = "22222222-2222-4222-8222-222222222222";
const SEARCHER = { id: "agent-1", bot_user_id: "bot-1", name: "Claude, do it.", model: "claude-opus-5-5" as const, web_search: true, allow_private: true };
const QUIET = { id: "agent-2", bot_user_id: "bot-2", name: "Haiku", model: "claude-haiku-4-5" as const, web_search: false, is_default: true };
const STATUS: AiStatusOut = { available: true, summary_available: true, agents: [SEARCHER, QUIET], member_tasks: true };

function memberTask(fields: Partial<AiTaskOut> = {}): AiTaskOut {
  return task({ owner_id: BOB, can_manage: false, ...fields });
}

function channelSetup({ tasks = [memberTask()], status = STATUS, guest = false, admin = false, role = "member", policy = "everyone", archived = false, type = "public", pages = [], seen }: {
  tasks?: AiTaskOut[] | Error;
  /** 2026-12-21 (§15.18): the paper tasks I can see (GET /ai-tasks); left out: the call is not there (an older client's mock). */
  seen?: AiTaskOut[] | Error | Promise<AiTaskOut[]>;
  /** M248: the Docs' tree the form offers databases from. */
  pages?: { id: string; kind: "page" | "database" | "row"; title: string; my_level: "view" | "edit" | "full" }[];
  status?: AiStatusOut | null;
  guest?: boolean;
  admin?: boolean;
  role?: "member" | "owner";
  policy?: "everyone" | "owners";
  archived?: boolean;
  type?: "public" | "private";
} = {}) {
  const store = new Store();
  store.setMe({ id: ME, username: "me", display_name: "わたし", role: guest ? "guest" : admin ? "admin" : "member" } as unknown as UserMe);
  store.upsertUser({ id: ME, username: "me", display_name: "わたし", role: "member" } as UserPublic);
  store.upsertUser({ id: BOB, username: "bob", display_name: "ボブ", role: "member" } as UserPublic);
  store.setAiStatus(status);
  const channel = store.upsertChannel(
    { id: "ch-papers", name: "papers", type, archived, posting_policy: policy } as unknown as ChannelOut,
    { isMember: true, membership: { role } as never },
  );
  let list = tasks;
  const api = {
    channelAiTasks: vi.fn(async () => { if (list instanceof Error) throw list; return list; }),
    createChannelAiTask: vi.fn(async (_channel: string, body: object) => {
      const made = { ...task(), ...body, id: "task-new", owner_id: ME, can_manage: true } as AiTaskOut;
      if (Array.isArray(list)) list = [...list, made];
      return made;
    }),
    updateAiTask: vi.fn(async (id: string, patch: object) => ({ ...task(), ...patch, id })),
    deleteAiTask: vi.fn(async () => undefined),
    startAiTaskRun: vi.fn(async (_id: string, preview: boolean) => run({ trigger: preview ? "preview" : "manual" })),
    aiTaskRun: vi.fn(async () => run({ status: "preview", body: "**今週の論文ピックアップ（1 件）**\n\n**1.** [Teeth in 3D](https://doi.org/10.1/x) — Ito K", candidate_count: 9, picked_count: 1, cost_usd: 0.05 })),
    aiVenues: vi.fn(async () => [{ name: "Journal of Dentistry", issn: "0300-5712", openalex_id: "S123", publisher: "Elsevier BV", type: "journal", works_count: 9000 }]),
    ...(seen === undefined ? {} : { visibleAiTasks: vi.fn(async () => { if (seen instanceof Error) throw seen; return seen; }) }),
  };
  const setError = vi.fn();
  const wiki = { pages: new Map(pages.map((p) => [p.id, p])), hasTree: true, version: 1, subscribe: () => () => {}, loadTree: vi.fn(async () => {}) };
  const controller = {
    store, api, setError, isAdmin: admin, isGuest: guest, can: () => admin, subscribe: () => () => {}, engine: { wiki },
  } as unknown as AppController;
  const view = render(<ChannelAiTasks controller={controller} channel={channel as ChannelState} />);
  return { api, setError, view };
}

const section = () => screen.getByTestId("channel-ai-tasks");

describe("a channel's scheduled tasks (M241)", () => {
  it("lists every task posting here with its bot, schedule, maker and last result; others' have no actions", async () => {
    const { api } = channelSetup({
      tasks: [
        memberTask(),
        task({ id: "task-2", name: "管理者の論文", agent_id: "agent-2", owner_id: null, can_manage: false, enabled: false, last_run_at: "2026-11-28T00:00:00Z", last_status: "failed", last_error: "今月の AI の利用上限に達しました" }),
      ],
    });
    await settle();
    expect(api.channelAiTasks).toHaveBeenCalledWith("ch-papers");
    expect(within(section()).getByRole("heading", { name: "AI の定期の仕事" })).toBeTruthy();
    const rows = within(section()).getAllByTestId("ai-task-row");
    expect(rows).toHaveLength(2);
    expect(rows[0]!.textContent).toContain("Claude, do it.");
    expect(rows[0]!.textContent).toContain("毎週 月 9:00");
    expect(rows[0]!.textContent).toContain("次は");
    expect(rows[0]!.textContent).toContain("作った人：ボブ");
    expect(rows[1]!.textContent).toContain("Haiku");
    expect(rows[1]!.textContent).toContain("作った人：管理者");
    expect(within(rows[1]!).getByText("停止中")).toBeTruthy();
    expect(within(rows[1]!).getByTestId("ai-task-last").textContent).toContain("失敗：今月の AI の利用上限に達しました");
    // Not mine to manage: no buttons on either row (and no cost note).
    expect(within(section()).queryByRole("button", { name: /今すぐ試す|今すぐ投稿|編集|止める|再開|削除/ })).toBeNull();
    expect(screen.queryByText(/今月の予算に数えられます/)).toBeNull();
    // Members may add one here.
    expect(within(section()).getByRole("button", { name: "定期の仕事を追加" })).toBeTruthy();
  });

  it("a task I manage has all the actions", async () => {
    channelSetup({ tasks: [memberTask({ owner_id: ME, can_manage: true })] });
    await settle();
    const row = within(section()).getByTestId("ai-task-row");
    for (const name of [/今すぐ試す/, /今すぐ投稿/, /編集/, /止める/, /削除/]) expect(within(row).getByRole("button", { name })).toBeTruthy();
    expect(screen.getByText(/今月の予算に数えられます/)).toBeTruthy();
  });

  it("nothing at all on an older server, or with no task and nothing I may add", async () => {
    const older = channelSetup({ tasks: new ApiError(404, "not_found", "Not Found") });
    await settle();
    expect(older.view.container.innerHTML).toBe("");
    cleanup();
    const off = channelSetup({ tasks: [], status: { ...STATUS, member_tasks: false } });
    await settle();
    expect(off.view.container.innerHTML).toBe("");
    cleanup();
    // A server whose /ai/status has no member_tasks at all.
    const { member_tasks: _gone, ...before } = STATUS;
    const unknown = channelSetup({ tasks: [], status: before });
    await settle();
    expect(unknown.view.container.innerHTML).toBe("");
  });

  it("no 追加 when the switch is off, for a guest, or in an announcement channel I do not own", async () => {
    channelSetup({ status: { ...STATUS, member_tasks: false } });
    await settle();
    expect(within(section()).getAllByTestId("ai-task-row")).toHaveLength(1);
    expect(within(section()).queryByRole("button", { name: "定期の仕事を追加" })).toBeNull();
    cleanup();
    channelSetup({ guest: true });
    await settle();
    expect(within(section()).queryByRole("button", { name: "定期の仕事を追加" })).toBeNull();
    cleanup();
    channelSetup({ policy: "owners" });
    await settle();
    expect(within(section()).queryByRole("button", { name: "定期の仕事を追加" })).toBeNull();
    cleanup();
    channelSetup({ policy: "owners", role: "owner" });
    await settle();
    expect(within(section()).getByRole("button", { name: "定期の仕事を追加" })).toBeTruthy();
  });

  it("with the administrator's switch off, my task can only be paused or deleted", async () => {
    channelSetup({ tasks: [memberTask({ owner_id: ME, can_manage: true })], status: { ...STATUS, member_tasks: false } });
    await settle();
    const row = within(section()).getByTestId("ai-task-row");
    expect(within(row).getByRole("button", { name: /止める/ })).toBeTruthy();
    expect(within(row).getByRole("button", { name: /削除/ })).toBeTruthy();
    expect(within(row).queryByRole("button", { name: /今すぐ試す|今すぐ投稿|編集/ })).toBeNull();
    expect(screen.getByText("管理者がメンバーの定期の仕事を止めています。止める・削除だけできます")).toBeTruthy();
  });

  it("adds a task on the default bot, no channel picker and no web search for a bot that may not search", async () => {
    const { api } = channelSetup({ tasks: [] });
    await settle();
    expect(within(section()).getByText(/このチャンネルに投稿します/)).toBeTruthy();
    fireEvent.click(within(section()).getByRole("button", { name: "定期の仕事を追加" }));
    const dialog = screen.getByRole("dialog", { name: "定期の仕事を追加" });
    expect(within(dialog).queryByLabelText(/投稿先のチャンネル/)).toBeNull();
    expect(within(dialog).getByText(/研究室のメッセージは送りません/)).toBeTruthy();
    const bot = within(dialog).getByLabelText(/^ボット/) as HTMLSelectElement;
    expect([...bot.options].map((o) => o.textContent)).toEqual(["Claude, do it.", "Haiku（既定）"]);
    expect(bot.value).toBe("agent-2");
    expect(within(dialog).queryByRole("checkbox", { name: /ネット検索/ })).toBeNull();
    fireEvent.change(within(dialog).getByLabelText(/検索の語/), { target: { value: "intraoral scan" } });
    // The journal lookup goes to the members' route.
    fireEvent.change(within(dialog).getByLabelText("雑誌・会議を名前で探す"), { target: { value: "journal of dentistry" } });
    fireEvent.click(within(dialog).getByRole("button", { name: /^探す/ }));
    await settle();
    expect(api.aiVenues).toHaveBeenCalledWith("journal of dentistry");
    fireEvent.click(within(within(dialog).getByRole("list", { name: "見つかった雑誌・会議" })).getByRole("button", { name: /追加/ }));
    fireEvent.click(within(dialog).getByRole("button", { name: "作成" }));
    await settle();
    expect(api.createChannelAiTask).toHaveBeenCalledTimes(1);
    const [channelId, body] = api.createChannelAiTask.mock.calls[0]!;
    expect(channelId).toBe("ch-papers");
    expect(body).toMatchObject({ agent_id: "agent-2" });
    expect(body).not.toHaveProperty("channel_id");
    expect(body).toMatchObject({ kind: "paper_digest", keywords: ["intraoral scan"], venues: [{ name: "Journal of Dentistry", issn: "0300-5712", openalex_id: "S123" }] });
    expect(screen.queryByRole("dialog", { name: "定期の仕事を追加" })).toBeNull();
    expect(within(section()).getByText("保存しました")).toBeTruthy();
    expect(within(section()).getAllByTestId("ai-task-row")).toHaveLength(1);
  });

  it("the web search switch follows the chosen bot", async () => {
    const { api } = channelSetup({ tasks: [] });
    await settle();
    fireEvent.click(within(section()).getByRole("button", { name: "定期の仕事を追加" }));
    const dialog = screen.getByRole("dialog", { name: "定期の仕事を追加" });
    const bot = within(dialog).getByLabelText(/^ボット/);
    fireEvent.change(bot, { target: { value: "agent-2" } });
    expect(within(dialog).queryByRole("checkbox", { name: /ネット検索/ })).toBeNull();
    fireEvent.change(bot, { target: { value: "agent-1" } });
    fireEvent.click(within(dialog).getByRole("checkbox", { name: /ネット検索/ }));
    fireEvent.change(within(dialog).getByLabelText(/検索の語/), { target: { value: "tooth tracking" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "作成" }));
    await settle();
    expect(api.createChannelAiTask.mock.calls[0]![1]).toMatchObject({ agent_id: "agent-1", sources: { web_search: true } });
  });

  it("a private channel offers only the bots allowed there", async () => {
    const { api } = channelSetup({ tasks: [], type: "private" });
    await settle();
    fireEvent.click(within(section()).getByRole("button", { name: "定期の仕事を追加" }));
    const dialog = screen.getByRole("dialog", { name: "定期の仕事を追加" });
    expect(within(dialog).getByTestId("ai-task-bot").textContent).toBe("Claude, do it.");
    fireEvent.change(within(dialog).getByLabelText(/検索の語/), { target: { value: "x" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "作成" }));
    await settle();
    expect(api.createChannelAiTask.mock.calls[0]![1]).toMatchObject({ agent_id: "agent-1" });
  });

  it("with one bot it is named and sent", async () => {
    const { api } = channelSetup({ tasks: [], status: { ...STATUS, agents: [QUIET] } });
    await settle();
    fireEvent.click(within(section()).getByRole("button", { name: "定期の仕事を追加" }));
    const dialog = screen.getByRole("dialog", { name: "定期の仕事を追加" });
    expect(within(dialog).getByTestId("ai-task-bot").textContent).toBe("Haiku");
    expect(within(dialog).queryByRole("checkbox", { name: /ネット検索/ })).toBeNull();
    fireEvent.change(within(dialog).getByLabelText(/検索の語/), { target: { value: "x" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "作成" }));
    await settle();
    expect(api.createChannelAiTask.mock.calls[0]![1]).toMatchObject({ agent_id: "agent-2" });
  });

  it("the server's refusal stays in the form", async () => {
    const { api } = channelSetup({ tasks: [] });
    api.createChannelAiTask.mockRejectedValueOnce(new ApiError(400, "ai_private_not_allowed", "private"));
    await settle();
    fireEvent.click(within(section()).getByRole("button", { name: "定期の仕事を追加" }));
    const dialog = screen.getByRole("dialog", { name: "定期の仕事を追加" });
    fireEvent.change(within(dialog).getByLabelText(/検索の語/), { target: { value: "x" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "作成" }));
    await settle();
    expect(within(dialog).getByTestId("ai-task-save-error").textContent).toContain("公開チャンネルでだけ使えます");
    api.createChannelAiTask.mockRejectedValueOnce(new ApiError(409, "too_many_own_ai_tasks", "3"));
    fireEvent.click(within(dialog).getByRole("button", { name: "作成" }));
    await settle();
    expect(within(dialog).getByTestId("ai-task-save-error").textContent).toBe("自分で作れる定期の仕事は 3 件までです");
  });

  it("edits through the members' route with the bot fixed and only the changes sent", async () => {
    const { api } = channelSetup({ tasks: [memberTask({ owner_id: ME, can_manage: true })] });
    await settle();
    fireEvent.click(within(section()).getByRole("button", { name: /編集/ }));
    const dialog = screen.getByRole("dialog", { name: "「論文ピックアップ」を編集" });
    expect(within(dialog).getByTestId("ai-task-bot").textContent).toBe("Claude, do it.");
    fireEvent.change(within(dialog).getByLabelText("1 回に紹介する数"), { target: { value: "3" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "保存" }));
    await settle();
    expect(api.updateAiTask).toHaveBeenCalledWith("task-1", { max_items: 3 });
  });

  it("pauses, deletes after asking, and shows a refusal", async () => {
    const { api } = channelSetup({ tasks: [memberTask({ owner_id: ME, can_manage: true })] });
    await settle();
    fireEvent.click(within(section()).getByRole("button", { name: /止める/ }));
    await settle();
    expect(api.updateAiTask).toHaveBeenCalledWith("task-1", { enabled: false });
    expect(within(section()).getByText("止めました")).toBeTruthy();
    api.updateAiTask.mockRejectedValueOnce(new ApiError(403, "ai_task_manage_restricted", "no"));
    fireEvent.click(within(section()).getByRole("button", { name: /止める/ }));
    await settle();
    expect(within(section()).getByRole("alert").textContent).toBe("この定期の仕事を変えられるのは、作った人、チャンネルのオーナー、管理者だけです");
    fireEvent.click(within(section()).getByRole("button", { name: /削除/ }));
    const confirm = screen.getByRole("dialog", { name: "「論文ピックアップ」を削除しますか？" });
    expect(api.deleteAiTask).not.toHaveBeenCalled();
    fireEvent.click(within(confirm).getByRole("button", { name: "削除する" }));
    await settle();
    expect(api.deleteAiTask).toHaveBeenCalledWith("task-1");
    expect(within(section()).getByText("削除しました")).toBeTruthy();
  });

  it("今すぐ試す follows the run through the members' route and shows the would-be post", async () => {
    const { api } = channelSetup({ tasks: [memberTask({ owner_id: ME, can_manage: true })] });
    await settle();
    fireEvent.click(within(section()).getByRole("button", { name: /今すぐ試す/ }));
    await settle();
    expect(api.startAiTaskRun).toHaveBeenCalledWith("task-1", true);
    expect(api.aiTaskRun).toHaveBeenCalledWith("run-1");
    const preview = await screen.findByTestId("ai-task-preview");
    expect(within(preview).getByRole("link", { name: "Teeth in 3D" })).toBeTruthy();
    expect(preview.textContent).toContain("候補 9 件から 1 件");
  });

  it("the day's limit on 今すぐ投稿 is said", async () => {
    const { api } = channelSetup({ tasks: [memberTask({ owner_id: ME, can_manage: true })] });
    api.startAiTaskRun.mockRejectedValueOnce(new ApiError(429, "ai_task_run_limit", "limit"));
    await settle();
    fireEvent.click(within(section()).getByRole("button", { name: /今すぐ投稿/ }));
    await settle();
    expect(within(section()).getByRole("alert").textContent).toBe("今すぐ投稿・今すぐ試すは 1 日 10 回までです。しばらくしてからお試しください");
  });

  it("a run under way of a task I cannot manage is not asked for", async () => {
    const { api } = channelSetup({ tasks: [memberTask({ open_run_id: "run-9" })] });
    await settle();
    expect(api.aiTaskRun).not.toHaveBeenCalled();
  });
});

describe("the admin's switch (M241)", () => {
  function switchSetup(settings: Partial<AdminWorkspaceSettingsOut>, { can = true } = {}) {
    const api = {
      adminWorkspaceSettings: vi.fn(async () => settings as AdminWorkspaceSettingsOut),
      adminUpdateWorkspaceSettings: vi.fn(async (patch: object) => ({ ...settings, ...patch }) as AdminWorkspaceSettingsOut),
    };
    const loadStatus = vi.fn(async () => undefined);
    const setError = vi.fn();
    const controller = { store: new Store(), api, setError, can: () => can, engine: { ai: { loadStatus } } } as unknown as AppController;
    const view = render(<MemberTasksSwitch controller={controller} />);
    return { api, loadStatus, setError, view };
  }

  it("turns members' tasks off and reads /ai/status again", async () => {
    const { api, loadStatus } = switchSetup({ ai_member_tasks_enabled: true });
    await settle();
    const toggle = screen.getByRole("switch", { name: "メンバーも定期の仕事を作れる" }) as HTMLInputElement;
    expect(toggle.checked).toBe(true);
    expect(screen.getByText(/チャンネルの設定から作れます/)).toBeTruthy();
    fireEvent.click(toggle);
    await settle();
    expect(api.adminUpdateWorkspaceSettings).toHaveBeenCalledWith({ ai_member_tasks_enabled: false });
    expect(toggle.checked).toBe(false);
    expect(loadStatus).toHaveBeenCalled();
  });

  it("goes back when the server refuses", async () => {
    const { api, setError } = switchSetup({ ai_member_tasks_enabled: false });
    api.adminUpdateWorkspaceSettings.mockRejectedValueOnce(new ApiError(403, "admin_required", "no"));
    await settle();
    const toggle = screen.getByRole("switch", { name: "メンバーも定期の仕事を作れる" }) as HTMLInputElement;
    fireEvent.click(toggle);
    await settle();
    expect(toggle.checked).toBe(false);
    expect(setError).toHaveBeenCalled();
  });

  it("is not there on an older server or for someone who cannot change the settings", async () => {
    const older = switchSetup({ show_membership_messages: true } as Partial<AdminWorkspaceSettingsOut>);
    await settle();
    expect(older.view.container.innerHTML).toBe("");
    cleanup();
    const other = switchSetup({ ai_member_tasks_enabled: true }, { can: false });
    await settle();
    expect(other.api.adminWorkspaceSettings).not.toHaveBeenCalled();
    expect(other.view.container.innerHTML).toBe("");
  });
});

describe("member task rules (M241)", () => {
  const channel = (fields: Partial<ChannelState> = {}) =>
    ({ id: "c", type: "public", isMember: true, archived: false, posting_policy: "everyone", membership: { role: "member" }, ...fields }) as unknown as ChannelState;
  const member = { isGuest: false, isAdmin: false };

  it("who may add", () => {
    expect(canAddChannelTask(channel(), member, STATUS)).toBe(true);
    expect(canAddChannelTask(channel(), member, { member_tasks: false })).toBe(false);
    expect(canAddChannelTask(channel(), member, {})).toBe(false);
    expect(canAddChannelTask(channel(), member, null)).toBe(false);
    expect(canAddChannelTask(channel(), { isGuest: true, isAdmin: false }, STATUS)).toBe(false);
    expect(canAddChannelTask(channel({ isMember: false }), member, STATUS)).toBe(false);
    expect(canAddChannelTask(channel({ archived: true }), member, STATUS)).toBe(false);
    expect(canAddChannelTask(channel({ type: "dm" }), member, STATUS)).toBe(false);
    expect(canAddChannelTask(channel({ posting_policy: "owners" }), member, STATUS)).toBe(false);
    expect(canAddChannelTask(channel({ posting_policy: "owners", membership: { role: "owner" } } as Partial<ChannelState>), member, STATUS)).toBe(true);
    expect(canAddChannelTask(channel({ posting_policy: "owners" }), { isGuest: false, isAdmin: true }, STATUS)).toBe(true);
  });

  it("the body and the maker", () => {
    const draft = { ...emptyTaskDraft("Asia/Tokyo", "ch"), keywords: "x" };
    expect(memberTaskCreateBody(draft, null)).not.toHaveProperty("channel_id");
    expect(memberTaskCreateBody(draft, null)).not.toHaveProperty("agent_id");
    expect(memberTaskCreateBody(draft, "agent-9")).toMatchObject({ agent_id: "agent-9", keywords: ["x"] });
    const users = new Map([[BOB, { display_name: "ボブ" }]]);
    expect(taskMakerLine({ owner_id: BOB }, users)).toBe("作った人：ボブ");
    expect(taskMakerLine({ owner_id: null }, users)).toBe("作った人：管理者");
    expect(taskMakerLine({}, users)).toBe("作った人：管理者");
  });
});

// --- M248 (docs/AI.md §15.15): the posted papers also into a database ----------------------------------------------------

describe("a task's database (M248)", () => {
  const PAGES = [
    { id: "db-papers", kind: "database" as const, title: "関連研究データベース", my_level: "edit" as const },
    { id: "db-view", kind: "database" as const, title: "見るだけの表", my_level: "view" as const },
    { id: "page-1", kind: "page" as const, title: "ふつうのページ", my_level: "full" as const },
    { id: "db-gear", kind: "database" as const, title: "備品台帳", my_level: "full" as const },
  ];

  it("the form offers the databases I can edit and sends the one chosen", async () => {
    const { api } = channelSetup({ tasks: [], pages: PAGES });
    await settle();
    fireEvent.click(within(section()).getByRole("button", { name: "定期の仕事を追加" }));
    const dialog = screen.getByRole("dialog", { name: "定期の仕事を追加" });
    const select = within(dialog).getByTestId("ai-task-database-select") as HTMLSelectElement;
    expect([...select.options].map((o) => o.textContent)).toEqual(["足さない", "備品台帳", "関連研究データベース"]);
    expect(within(dialog).getByText(/J-STAGE の論文は足しません/)).toBeTruthy();
    fireEvent.change(within(dialog).getByLabelText(/検索の語/), { target: { value: "intraoral scan" } });
    fireEvent.change(select, { target: { value: "db-papers" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "作成" }));
    await settle();
    expect(api.createChannelAiTask.mock.calls[0]![1]).toMatchObject({ database_id: "db-papers" });
  });

  it("the row names the database and how the last run went; an edit sends only the change", async () => {
    const mine = memberTask({
      owner_id: ME,
      can_manage: true,
      database_id: "db-papers",
      database_title: "関連研究データベース",
      last_database_state: "done",
      last_database_added: 3,
      last_database_merged: 1,
    });
    const failed = memberTask({ id: "task-2", database_id: "db-secret", database_title: null, last_database_state: "failed", last_database_error: "仕事を作った人がこのデータベースを編集できません" });
    const { api } = channelSetup({ tasks: [mine, failed], pages: PAGES });
    await settle();
    const rows = within(section()).getAllByTestId("ai-task-database");
    expect(rows[0]!.textContent).toBe("データベース：関連研究データベース· 前回 3 件を追加（1 件は既にあり）");
    expect(rows[1]!.textContent).toContain("（読めないデータベース）");
    expect(rows[1]!.textContent).toContain("データベースに足せませんでした：仕事を作った人がこのデータベースを編集できません");

    fireEvent.click(within(within(section()).getAllByTestId("ai-task-row")[0]!).getByRole("button", { name: /編集/ }));
    const dialog = screen.getByRole("dialog");
    const select = within(dialog).getByTestId("ai-task-database-select") as HTMLSelectElement;
    expect(select.value).toBe("db-papers");
    fireEvent.change(select, { target: { value: "" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "保存" }));
    await settle();
    expect(api.updateAiTask).toHaveBeenCalledWith(mine.id, { database_id: null });
  });

  it("rules", () => {
    expect(databaseChoices(PAGES, null).map((d) => d.id)).toEqual(["db-gear", "db-papers"]);
    expect(databaseChoices(PAGES, { id: "db-secret", title: null })[0]).toEqual({ id: "db-secret", title: "（読めないデータベース）" });
    expect(databaseLine({ state: "done", added: 2, merged: 0 })).toBe("前回 2 件を追加");
    expect(databaseLine({ state: "done", added: 1, merged: 0, error: "1 件を足せませんでした（invalid_value）" })).toBe("前回 1 件を追加 · 1 件を足せませんでした（invalid_value）");
    expect(databaseLine({ state: "pending" })).toBe("データベースに追加中");
    expect(databaseLine({ state: null })).toBeNull();
    const row = task({ database_id: "db-papers" });
    expect(taskPatch(row, draftFromTask(row))).toEqual({});
    expect(taskPatch(row, { ...draftFromTask(row), databaseId: "db-gear" })).toEqual({ database_id: "db-gear" });
    expect(taskCreateBody({ ...emptyTaskDraft("Asia/Tokyo", "ch"), keywords: "x" }).database_id).toBeNull();
  });
});

// --- M250 (docs/AI.md §15.16): only into the database ------------------------------------------------------------------

describe("a task that only adds to its database (M250)", () => {
  const PAGES = [{ id: "db-papers", kind: "database" as const, title: "関連研究データベース", my_level: "edit" as const }];

  it("the switch comes with a database, turns J-STAGE and 「新しい論文が無いときも投稿する」 off, and is sent", async () => {
    const { api } = channelSetup({ tasks: [], pages: PAGES });
    await settle();
    fireEvent.click(within(section()).getByRole("button", { name: "定期の仕事を追加" }));
    const dialog = screen.getByRole("dialog", { name: "定期の仕事を追加" });
    expect(within(dialog).queryByTestId("ai-task-database-only")).toBeNull();
    fireEvent.change(within(dialog).getByLabelText(/検索の語/), { target: { value: "intraoral scan" } });
    fireEvent.click(within(dialog).getByRole("checkbox", { name: /^J-STAGE/ }));
    fireEvent.change(within(dialog).getByTestId("ai-task-database-select"), { target: { value: "db-papers" } });
    fireEvent.click(within(dialog).getByTestId("ai-task-database-only"));
    const jstage = within(dialog).getByRole("checkbox", { name: /^J-STAGE/ }) as HTMLInputElement;
    expect(jstage.disabled).toBe(true);
    expect(jstage.checked).toBe(false);
    expect(within(dialog).getByText(/データベースにだけ足す仕事では使えません/)).toBeTruthy();
    expect(within(dialog).queryByText("新しい論文が無いときも投稿する")).toBeNull();
    fireEvent.click(within(dialog).getByRole("button", { name: "作成" }));
    await settle();
    expect(api.createChannelAiTask.mock.calls[0]![1]).toMatchObject({
      database_id: "db-papers",
      post_to_channel: false,
      sources: expect.objectContaining({ jstage: false }),
    });
  });

  it("taking the database away posts again", async () => {
    const mine = memberTask({ owner_id: ME, can_manage: true, database_id: "db-papers", database_title: "関連研究データベース", post_to_channel: false });
    const { api } = channelSetup({ tasks: [mine], pages: PAGES });
    await settle();
    fireEvent.click(within(within(section()).getAllByTestId("ai-task-row")[0]!).getByRole("button", { name: /編集/ }));
    const dialog = screen.getByRole("dialog");
    expect((within(dialog).getByTestId("ai-task-database-only") as HTMLInputElement).checked).toBe(true);
    fireEvent.change(within(dialog).getByTestId("ai-task-database-select"), { target: { value: "" } });
    expect(within(dialog).queryByTestId("ai-task-database-only")).toBeNull();
    fireEvent.click(within(dialog).getByRole("button", { name: "保存" }));
    await settle();
    expect(api.updateAiTask).toHaveBeenCalledWith(mine.id, { database_id: null, post_to_channel: true });
  });

  it("the row says it only adds, with 「今すぐ足す」 and the last run as added", async () => {
    const mine = memberTask({
      owner_id: ME,
      can_manage: true,
      database_id: "db-papers",
      database_title: "関連研究データベース",
      post_to_channel: false,
      last_run_at: "2026-12-18T00:00:00Z",
      last_status: "posted",
      last_database_state: "done",
      last_database_added: 4,
      last_database_merged: 0,
    });
    channelSetup({ tasks: [mine], pages: PAGES });
    await settle();
    const row = within(section()).getAllByTestId("ai-task-row")[0]!;
    expect(within(row).getByTestId("ai-task-database").textContent).toBe("データベースにだけ：関連研究データベース· 前回 4 件を追加");
    expect(within(row).getByTestId("ai-task-last").textContent).toContain("データベースに足しました");
    expect(within(row).getByRole("button", { name: /今すぐ足す/ })).toBeTruthy();
    expect(within(row).queryByRole("button", { name: /今すぐ投稿/ })).toBeNull();
  });

  it("rules", () => {
    const draft = { ...emptyTaskDraft("Asia/Tokyo", "ch"), keywords: "x" };
    expect(taskCreateBody(draft).post_to_channel).toBe(true);
    expect(taskDraftProblem({ ...draft, postToChannel: false })).toBe("データベースにだけ足すときは、足し先のデータベースを選んでください");
    const only = { ...draft, databaseId: "db-papers", postToChannel: false, sources: { ...draft.sources, jstage: true } };
    expect(taskDraftProblem(only)).toBeNull();
    expect(taskCreateBody(only)).toMatchObject({ post_to_channel: false, sources: { jstage: false } });
    const row = task({ database_id: "db-papers", post_to_channel: false });
    expect(draftFromTask(row).postToChannel).toBe(false);
    expect(taskPatch(row, draftFromTask(row))).toEqual({});
    expect(taskPatch(row, { ...draftFromTask(row), postToChannel: true })).toEqual({ post_to_channel: true });
    expect(draftFromTask(task()).postToChannel).toBe(true); // a server before M250: every task posts
    expect(runOutcome(run({ status: "posted", message_id: null, database_state: "done", database_added: 2, database_merged: 1 }))).toBe("3 件の論文をデータベースに足しました");
    expect(runOutcome(run({ status: "posted", message_id: "m-1", picked_count: 2 }))).toBe("2 件の論文を投稿しました");
  });
});

// --- 2026-12-21 (docs/AI.md §15.18): a new task starts on the lab's paper database, adding only there ----------------------

describe("a new paper task's database (§15.18)", () => {
  const PAGES = [
    { id: "db-papers", kind: "database" as const, title: "関連研究データベース", my_level: "edit" as const },
    { id: "db-gear", kind: "database" as const, title: "備品台帳", my_level: "full" as const },
    { id: "db-view", kind: "database" as const, title: "見るだけの表", my_level: "view" as const },
  ];
  const SEEN = [task({ id: "t-1", database_id: "db-papers" }), task({ id: "t-2", database_id: "db-papers" }), task({ id: "t-3", database_id: "db-view" }), task({ id: "t-4", database_id: "db-view" }), task({ id: "t-5", database_id: "db-view" }), task({ id: "t-6", database_id: "db-gear" })];
  const openAdd = () => {
    fireEvent.click(within(section()).getByRole("button", { name: "定期の仕事を追加" }));
    return screen.getByRole("dialog", { name: "定期の仕事を追加" });
  };

  it("starts on the database most paper tasks fill (one I may edit), adding only there, and is sent so", async () => {
    const { api } = channelSetup({ tasks: [], pages: PAGES, seen: SEEN });
    await settle();
    const dialog = openAdd();
    await settle();
    expect((within(dialog).getByTestId("ai-task-database-select") as HTMLSelectElement).value).toBe("db-papers");
    expect((within(dialog).getByTestId("ai-task-database-only") as HTMLInputElement).checked).toBe(true);
    expect((within(dialog).getByRole("checkbox", { name: /^J-STAGE/ }) as HTMLInputElement).disabled).toBe(true);
    // It can still post: the switch turns off as before.
    fireEvent.click(within(dialog).getByTestId("ai-task-database-only"));
    fireEvent.click(within(dialog).getByTestId("ai-task-database-only"));
    fireEvent.change(within(dialog).getByLabelText(/検索の語/), { target: { value: "intraoral scan" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "作成" }));
    await settle();
    expect(api.createChannelAiTask.mock.calls[0]![1]).toMatchObject({ database_id: "db-papers", post_to_channel: false, sources: expect.objectContaining({ jstage: false }) });
  });

  it("no database when the list is not there (an older server) or no task fills one I may edit; an edit keeps its own", async () => {
    channelSetup({ tasks: [], pages: PAGES, seen: new ApiError(404, "not_found", "Not Found") });
    await settle();
    let dialog = openAdd();
    await settle();
    expect((within(dialog).getByTestId("ai-task-database-select") as HTMLSelectElement).value).toBe("");
    cleanup();
    channelSetup({ tasks: [], pages: PAGES, seen: [task({ database_id: "db-view" })] });
    await settle();
    dialog = openAdd();
    await settle();
    expect((within(dialog).getByTestId("ai-task-database-select") as HTMLSelectElement).value).toBe("");
    cleanup();
    const mine = memberTask({ owner_id: ME, can_manage: true });
    channelSetup({ tasks: [mine], pages: PAGES, seen: SEEN });
    await settle();
    fireEvent.click(within(within(section()).getAllByTestId("ai-task-row")[0]!).getByRole("button", { name: /編集/ }));
    await settle();
    expect((within(screen.getByRole("dialog")).getByTestId("ai-task-database-select") as HTMLSelectElement).value).toBe("");
  });

  it("my own choice made before the list comes stays", async () => {
    let answer: (list: AiTaskOut[]) => void = () => {};
    channelSetup({ tasks: [], pages: PAGES, seen: new Promise<AiTaskOut[]>((resolve) => { answer = resolve; }) });
    await settle();
    const dialog = openAdd();
    fireEvent.change(within(dialog).getByTestId("ai-task-database-select"), { target: { value: "db-gear" } });
    answer(SEEN);
    await settle();
    expect((within(dialog).getByTestId("ai-task-database-select") as HTMLSelectElement).value).toBe("db-gear");
    expect((within(dialog).getByTestId("ai-task-database-only") as HTMLInputElement).checked).toBe(false);
  });

  it("rules", () => {
    const choices = databaseChoices(PAGES, null);
    expect(suggestedDatabase(SEEN, choices)).toBe("db-papers"); // 見るだけの表 fills more, but I may not edit it
    expect(suggestedDatabase([task({ database_id: "db-gear" }), task({ database_id: "db-papers" })], choices)).toBe("db-gear"); // a tie: by title
    expect(suggestedDatabase([task()], choices)).toBeNull();
    expect(suggestedDatabase([], choices)).toBeNull();
  });
});
