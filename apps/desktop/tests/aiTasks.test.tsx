// @vitest-environment jsdom
/** M196 (docs/AI.md §15): 管理 →「AI」→ a bot's 「定期のしごと」 — the list, the form, 今すぐ試す / 今すぐ投稿, the journal lookup. */
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { AiAgentOut, AiTaskOut, AiTaskRunOut } from "../src/api/ai";
import { ApiError } from "../src/api/errors";
import { setLocale } from "../src/i18n";
import type { AppController } from "../src/state/app";
import { Store } from "../src/sync/store";
import type { ChannelOut } from "../src/api/types";
import { emptyTaskDraft, splitList, taskCreateBody, taskDraftProblem, taskPatch, taskScheduleLabel, draftFromTask, lastRunLine, sourceCountsLine } from "../src/ui/aiTaskRules";
import { AiTasksDialog, taskPolling } from "../src/ui/AiTasks";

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
    const list = screen.getByRole("list", { name: "定期のしごと" });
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
    expect(screen.getByText(/このサーバはまだ定期のしごとに対応していません/)).toBeTruthy();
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
    expect(screen.getByText("この定期のしごとは実行中です。終わってからお試しください")).toBeTruthy();
  });
});

describe("the form", () => {
  it("creates a task with the lab's interests, phrases, sources, a looked-up journal and a feed", async () => {
    const { api } = setup([]);
    await settle();
    fireEvent.click(screen.getByRole("button", { name: /しごとを追加/ }));
    await settle();
    const dialog = screen.getByRole("dialog", { name: "定期のしごとを追加" });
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
    fireEvent.click(screen.getByRole("button", { name: /しごとを追加/ }));
    await settle();
    const dialog = screen.getByRole("dialog", { name: "定期のしごとを追加" });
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
