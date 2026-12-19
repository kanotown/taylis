// @vitest-environment jsdom
/**
 * M252 (docs/AI.md §18.5): 「AI のしごと」 — the place (my jobs, the form, 今すぐ試す / 今すぐ実行, 止める・再開, 履歴, 削除),
 * a channel's details (the jobs posting there) and the rules behind them.
 */
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { AiJobOut, AiJobRunOut, AiStatusOut } from "../src/api/ai";
import { ApiError } from "../src/api/errors";
import type { ChannelOut, UserMe, UserPublic } from "../src/api/types";
import { setLocale } from "../src/i18n";
import type { AppController } from "../src/state/app";
import { Store } from "../src/sync/store";
import type { ChannelState } from "../src/sync/types";
import { AiJobsView, ChannelAiJobs, jobPolling } from "../src/ui/AiJobs";
import { canMakeJobs, draftFromJob, emptyJobDraft, jobActionLine, jobCreateBody, jobDraftProblem, jobNextLine, jobPatch, jobScheduleLabel } from "../src/ui/aiJobRules";
import { localZone } from "../src/ui/calendarDates";

const settle = () => act(async () => { for (let i = 0; i < 6; i++) await new Promise((resolve) => setTimeout(resolve, 0)); });

beforeEach(() => {
  setLocale("ja");
  jobPolling.intervalMs = 0;
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const ME = "11111111-1111-4111-8111-111111111111";
const BOB = "22222222-2222-4222-8222-222222222222";
const CLAUDE = { id: "agent-1", bot_user_id: "bot-1", name: "Claude", model: "claude-opus-5-5" as const, web_search: true, allow_private: true, is_default: true };
const HAIKU = { id: "agent-2", bot_user_id: "bot-2", name: "Haiku", model: "claude-haiku-4-5" as const, web_search: false, allow_private: false };
const STATUS: AiStatusOut = { available: true, summary_available: true, agents: [CLAUDE, HAIKU], member_tasks: true };
const TZ = localZone();

function job(fields: Partial<AiJobOut> = {}): AiJobOut {
  return {
    id: "job-1", agent_id: CLAUDE.id, name: "朝のまとめ", prompt: "今日の予定と締切をまとめて", schedule: { kind: "daily", time: "08:00" }, tz: TZ,
    destination: "me", channel_id: "dm-bot", web_search: false, can_write: false, enabled: true, done: false,
    next_run_at: "2026-12-20T23:00:00Z", last_run_at: null, last_status: null, last_error: null, last_cost_usd: null, open_run_id: null,
    owner_id: ME, can_manage: true, created_at: "2026-12-19T00:00:00Z", updated_at: "2026-12-19T00:00:00Z",
    ...fields,
  };
}

function run(fields: Partial<AiJobRunOut> = {}): AiJobRunOut {
  return {
    id: "run-1", job_id: "job-1", trigger: "preview", status: "pending", requested_by: ME, created_at: "2026-12-19T00:00:00Z",
    started_at: null, finished_at: null, message_id: null, body: null, actions: [], tool_calls: 0, error: null, cost_usd: null,
    ...fields,
  };
}

function setup({ jobs = [job()], status = STATUS, guest = false, admin = false, channelJobs }: {
  jobs?: AiJobOut[] | Error;
  status?: AiStatusOut | null;
  guest?: boolean;
  admin?: boolean;
  channelJobs?: AiJobOut[] | Error;
} = {}) {
  const store = new Store();
  store.setMe({ id: ME, username: "me", display_name: "わたし", role: guest ? "guest" : admin ? "admin" : "member" } as unknown as UserMe);
  store.upsertUser({ id: ME, username: "me", display_name: "わたし", role: "member" } as UserPublic);
  store.upsertUser({ id: BOB, username: "bob", display_name: "ボブ", role: "member" } as UserPublic);
  store.setAiStatus(status);
  const papers = store.upsertChannel({ id: "ch-papers", name: "papers", type: "public", archived: false, posting_policy: "everyone" } as unknown as ChannelOut, { isMember: true, membership: { role: "member" } as never });
  store.upsertChannel({ id: "ch-secret", name: "secret", type: "private", archived: false, posting_policy: "everyone" } as unknown as ChannelOut, { isMember: true, membership: { role: "member" } as never });
  let list = jobs;
  const api = {
    myAiJobs: vi.fn(async () => { if (list instanceof Error) throw list; return list; }),
    channelAiJobs: vi.fn(async () => { if (channelJobs instanceof Error) throw channelJobs; return channelJobs ?? []; }),
    createAiJob: vi.fn(async (body: object) => {
      const made = { ...job(), ...body, id: "job-new" } as AiJobOut;
      if (Array.isArray(list)) list = [made, ...list];
      return made;
    }),
    updateAiJob: vi.fn(async (id: string, patch: object) => ({ ...job(), ...patch, id })),
    deleteAiJob: vi.fn(async () => undefined),
    startAiJobRun: vi.fn(async (_id: string, preview: boolean) => run({ trigger: preview ? "preview" : "manual" })),
    aiJobRun: vi.fn(async () => run({
      status: "preview", body: "**朝のまとめ**\n\n今日は 10:00 からゼミです。", tool_calls: 3, cost_usd: 0.04,
      actions: [{ tool: "create_task", kind: "task", title: "スライドを直す", when: "2026-12-21", dry_run: true }],
    })),
    aiJobRuns: vi.fn(async () => [run({ trigger: "schedule", status: "posted" }), run({ id: "run-0", trigger: "manual", status: "failed", error: "API の利用が混み合っています" })]),
  };
  const controller = {
    store, api, isAdmin: admin, isGuest: guest, can: (what: string) => admin && what === "ai.manage", subscribe: () => () => {}, setError: vi.fn(),
  } as unknown as AppController;
  return { api, store, controller, papers: papers as ChannelState };
}

const rows = () => screen.getAllByTestId("ai-job-row");

describe("the place", () => {
  it("lists my jobs with where they go, the schedule, the next run and the last result", async () => {
    const { controller } = setup({
      jobs: [
        job({ last_run_at: "2026-12-19T23:00:00Z", last_status: "posted", last_cost_usd: 0.03 }),
        job({ id: "job-2", name: "論文の話題", destination: "channel", channel_id: "ch-papers", schedule: { kind: "weekly", weekdays: [0, 2], time: "09:00" }, web_search: true, can_write: true }),
        job({ id: "job-3", name: "一度だけ", schedule: { kind: "once", at: "2026-12-18T10:00" }, enabled: false, done: true, next_run_at: null }),
      ],
    });
    render(<AiJobsView controller={controller} />);
    await settle();
    const [first, second, third] = rows();
    expect(first!.textContent).toContain("自分あて（Claude との DM）");
    expect(first!.textContent).toContain("毎日 8:00");
    expect(within(first!).getByTestId("ai-job-last").textContent).toContain("届けました");
    expect(second!.textContent).toContain("#papers");
    expect(second!.textContent).toContain("毎週 月・水 9:00");
    expect(second!.textContent).toContain("ネット");
    expect(second!.textContent).toContain("作成あり");
    // A once job that has run: 済み, and no 止める / 再開 (its time is gone: edit it to run again).
    expect(third!.textContent).toContain("済み");
    expect(third!.textContent).toContain("1 回だけ 12/18 (金) 10:00");
    expect(within(third!).queryByRole("button", { name: /再開/ })).toBeNull();
    expect(within(third!).getByRole("button", { name: /編集/ })).toBeTruthy();
  });

  it("an older server says so; a failed read says so", async () => {
    const { controller } = setup({ jobs: new ApiError(404, "not_found", "Not Found") });
    render(<AiJobsView controller={controller} />);
    await settle();
    expect(screen.getByText(/このサーバはまだAI のしごとに対応していません/)).toBeTruthy();
    cleanup();
    const failed = setup({ jobs: new Error("offline") });
    render(<AiJobsView controller={failed.controller} />);
    await settle();
    expect(screen.getByRole("alert").textContent).toBe("AI のしごとを読み込めませんでした");
  });

  it("creates a job for a channel that may make things", async () => {
    const { controller, api } = setup({ jobs: [] });
    render(<AiJobsView controller={controller} />);
    await settle();
    expect(screen.getByText(/まだ AI のしごとはありません/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "AI のしごとを追加" }));
    const form = screen.getByTestId("ai-job-form");
    fireEvent.change(within(form).getByRole("textbox", { name: "名前" }), { target: { value: "週のまとめ" } });
    fireEvent.change(within(form).getByRole("textbox", { name: "頼むこと" }), { target: { value: "今週の話題をまとめて、締切をタスクにして" } });
    fireEvent.click(within(form).getByRole("radio", { name: "毎週" }));
    fireEvent.click(within(form).getByRole("button", { name: "金曜日" }));
    fireEvent.change(within(form).getByRole("combobox", { name: "届け先" }), { target: { value: "ch-papers" } });
    expect(within(form).getByText(/そのチャンネルの会話・タスク・予定だけを読みます/)).toBeTruthy();
    fireEvent.click(within(form).getByTestId("ai-job-can-write"));
    fireEvent.click(within(form).getByRole("button", { name: "作成" }));
    await settle();
    // Mon-Fri by default, 金 pressed: off.
    expect(api.createAiJob).toHaveBeenCalledWith({
      name: "週のまとめ", prompt: "今週の話題をまとめて、締切をタスクにして", schedule: { kind: "weekly", weekdays: [0, 1, 2, 3], time: "09:00" }, tz: TZ,
      destination: "channel", channel_id: "ch-papers", agent_id: CLAUDE.id, web_search: false, can_write: true, enabled: true,
    });
    expect(screen.queryByTestId("ai-job-form")).toBeNull();
    expect(screen.getByTestId("ai-job-result").textContent).toBe("AI のしごとを追加しました");
  });

  it("the server's refusal stays in the form; a private channel offers only the bots allowed there", async () => {
    const { controller, api } = setup({ jobs: [] });
    api.createAiJob.mockRejectedValueOnce(new ApiError(409, "too_many_ai_jobs", "too many"));
    render(<AiJobsView controller={controller} />);
    await settle();
    fireEvent.click(screen.getByRole("button", { name: "AI のしごとを追加" }));
    const form = screen.getByTestId("ai-job-form");
    expect(within(within(form).getByRole("combobox", { name: "ボット" })).getAllByRole("option")).toHaveLength(2);
    fireEvent.change(within(form).getByRole("combobox", { name: "届け先" }), { target: { value: "ch-secret" } });
    expect(within(form).queryByRole("combobox", { name: "ボット" })).toBeNull(); // only Claude may post there
    fireEvent.change(within(form).getByRole("textbox", { name: "名前" }), { target: { value: "x" } });
    fireEvent.change(within(form).getByRole("textbox", { name: "頼むこと" }), { target: { value: "y" } });
    fireEvent.click(within(form).getByRole("button", { name: "作成" }));
    await settle();
    expect(screen.getByTestId("ai-job-save-error").textContent).toContain("1 人 10 件まで");
  });

  it("web search is offered only with a bot that may search", async () => {
    const { controller } = setup({ jobs: [] });
    render(<AiJobsView controller={controller} />);
    await settle();
    fireEvent.click(screen.getByRole("button", { name: "AI のしごとを追加" }));
    const form = screen.getByTestId("ai-job-form");
    expect(within(form).getByRole("checkbox", { name: /ネットで調べてよい/ })).toBeTruthy();
    fireEvent.change(within(form).getByRole("combobox", { name: "ボット" }), { target: { value: HAIKU.id } });
    expect(within(form).queryByRole("checkbox", { name: /ネットで調べてよい/ })).toBeNull();
  });

  it("今すぐ試す shows the would-be answer, the tool calls and the cost", async () => {
    const { controller, api } = setup();
    render(<AiJobsView controller={controller} />);
    await settle();
    fireEvent.click(within(rows()[0]!).getByRole("button", { name: /今すぐ試す/ }));
    await settle();
    expect(api.startAiJobRun).toHaveBeenCalledWith("job-1", true);
    const preview = screen.getByTestId("ai-job-preview");
    expect(preview.textContent).toContain("今日は 10:00 からゼミです。");
    expect(preview.textContent).toContain("道具を 3 回使用");
    expect(preview.textContent).toContain("$0.04");
    expect(preview.textContent).toContain("投稿もタスク・予定・リマインダーの作成もしていません");
  });

  it("今すぐ実行 follows the run and says how it went; the day's limit is said", async () => {
    const { controller, api } = setup();
    api.aiJobRun.mockResolvedValueOnce(run({ trigger: "manual", status: "posted" }));
    render(<AiJobsView controller={controller} />);
    await settle();
    fireEvent.click(within(rows()[0]!).getByRole("button", { name: /今すぐ実行/ }));
    await settle();
    expect(screen.getByTestId("ai-job-result").textContent).toBe("答えを届けました");
    api.startAiJobRun.mockRejectedValueOnce(new ApiError(429, "ai_job_run_limit", "limit"));
    fireEvent.click(within(rows()[0]!).getByRole("button", { name: /今すぐ実行/ }));
    await settle();
    expect(screen.getByTestId("ai-job-result").textContent).toContain("1 日 10 回まで");
  });

  it("pauses in one click, shows the history, deletes after asking", async () => {
    const { controller, api } = setup();
    render(<AiJobsView controller={controller} />);
    await settle();
    fireEvent.click(within(rows()[0]!).getByRole("button", { name: /止める/ }));
    await settle();
    expect(api.updateAiJob).toHaveBeenCalledWith("job-1", { enabled: false });
    fireEvent.click(within(rows()[0]!).getByRole("button", { name: /履歴/ }));
    await settle();
    const history = screen.getByTestId("ai-job-history");
    expect(history.textContent).toContain("予定どおり");
    expect(history.textContent).toContain("答えを届けました");
    expect(history.textContent).toContain("失敗しました：API の利用が混み合っています");
    fireEvent.keyDown(document, { key: "Escape" });
    await settle();
    fireEvent.click(within(rows()[0]!).getByRole("button", { name: /削除/ }));
    fireEvent.click(screen.getByRole("button", { name: "削除する" }));
    await settle();
    expect(api.deleteAiJob).toHaveBeenCalledWith("job-1");
  });

  it("an edit sends only what changed", async () => {
    const { controller, api } = setup();
    render(<AiJobsView controller={controller} />);
    await settle();
    fireEvent.click(within(rows()[0]!).getByRole("button", { name: /編集/ }));
    const form = screen.getByTestId("ai-job-form");
    // The destination and the bot are fixed once made.
    expect(within(form).getByTestId("ai-job-destination").textContent).toBe("自分あて（Claude との DM）");
    expect(within(form).getByTestId("ai-job-bot").textContent).toBe("Claude");
    fireEvent.change(within(form).getByRole("textbox", { name: "頼むこと" }), { target: { value: "今日の予定だけ" } });
    fireEvent.click(within(form).getByRole("button", { name: "保存" }));
    await settle();
    expect(api.updateAiJob).toHaveBeenCalledWith("job-1", { prompt: "今日の予定だけ" });
  });

  it("no 追加 for a guest, without AI, or with the switch off (then my jobs can only be paused or deleted)", async () => {
    const guest = setup({ guest: true });
    render(<AiJobsView controller={guest.controller} />);
    await settle();
    expect(screen.queryByRole("button", { name: "AI のしごとを追加" })).toBeNull();
    cleanup();
    const off = setup({ status: { ...STATUS, member_tasks: false } });
    render(<AiJobsView controller={off.controller} />);
    await settle();
    expect(screen.queryByRole("button", { name: "AI のしごとを追加" })).toBeNull();
    expect(screen.getByTestId("ai-jobs-unavailable").textContent).toContain("管理者がメンバーの AI のしごとを止めています");
    const row = rows()[0]!;
    expect(within(row).queryByRole("button", { name: /今すぐ試す/ })).toBeNull();
    expect(within(row).getByRole("button", { name: /止める/ })).toBeTruthy();
    expect(within(row).getByRole("button", { name: /削除/ })).toBeTruthy();
    cleanup();
    const admin = setup({ admin: true, status: { ...STATUS, member_tasks: false } });
    render(<AiJobsView controller={admin.controller} />);
    await settle();
    expect(screen.getByRole("button", { name: "AI のしごとを追加" })).toBeTruthy();
  });
});

describe("a channel's details", () => {
  it("lists the jobs posting here with their maker; others' have no actions", async () => {
    const { controller, papers } = setup({ channelJobs: [job({ destination: "channel", channel_id: "ch-papers", owner_id: BOB, can_manage: false })] });
    render(<ChannelAiJobs controller={controller} channel={papers} />);
    await settle();
    const row = within(screen.getByTestId("channel-ai-jobs")).getByTestId("ai-job-row");
    expect(row.textContent).toContain("作った人：ボブ");
    expect(within(row).queryAllByRole("button")).toHaveLength(0);
  });

  it("adds a job here with the channel fixed", async () => {
    const { controller, papers, api } = setup({ channelJobs: [] });
    render(<ChannelAiJobs controller={controller} channel={papers} />);
    await settle();
    fireEvent.click(screen.getByRole("button", { name: "AI のしごとを追加" }));
    const form = screen.getByTestId("ai-job-form");
    expect(within(form).getByTestId("ai-job-destination").textContent).toBe("#papers");
    fireEvent.change(within(form).getByRole("textbox", { name: "名前" }), { target: { value: "話題" } });
    fireEvent.change(within(form).getByRole("textbox", { name: "頼むこと" }), { target: { value: "今週の話題を" } });
    fireEvent.click(within(form).getByRole("radio", { name: "毎日" }));
    fireEvent.click(within(form).getByRole("button", { name: "作成" }));
    await settle();
    expect(api.createAiJob).toHaveBeenCalledWith(expect.objectContaining({ destination: "channel", channel_id: "ch-papers", schedule: { kind: "daily", time: "09:00" } }));
  });

  it("nothing on an older server, or with no job and nothing I may add", async () => {
    const old = setup({ channelJobs: new ApiError(404, "not_found", "Not Found") });
    render(<ChannelAiJobs controller={old.controller} channel={old.papers} />);
    await settle();
    expect(screen.queryByTestId("channel-ai-jobs")).toBeNull();
    cleanup();
    const guest = setup({ guest: true, channelJobs: [] });
    render(<ChannelAiJobs controller={guest.controller} channel={guest.papers} />);
    await settle();
    expect(screen.queryByTestId("channel-ai-jobs")).toBeNull();
  });
});

describe("rules", () => {
  const now = new Date(2026, 11, 19, 12, 0);

  it("a new draft is once, tomorrow at 9:00, for me", () => {
    const draft = emptyJobDraft(TZ, now);
    expect(draft).toMatchObject({ when: "once", date: "2026-12-20", time: "09:00", destination: "me", canWrite: false });
    expect(jobCreateBody({ ...draft, name: " 朝 ", prompt: " まとめて " })).toEqual({
      name: "朝", prompt: "まとめて", schedule: { kind: "once", at: "2026-12-20T09:00" }, tz: TZ, destination: "me", channel_id: null,
      agent_id: null, web_search: false, can_write: false, enabled: true,
    });
  });

  it("problems: name, prompt, weekdays, channel, a time already past", () => {
    const draft = { ...emptyJobDraft(TZ, now), name: "a", prompt: "b" };
    expect(jobDraftProblem(draft, TZ, now)).toBeNull();
    expect(jobDraftProblem({ ...draft, name: " " }, TZ, now)).toBe("名前を入れてください");
    expect(jobDraftProblem({ ...draft, prompt: "" }, TZ, now)).toBe("頼むことを書いてください");
    expect(jobDraftProblem({ ...draft, when: "weekly", weekdays: [] }, TZ, now)).toBe("曜日を 1 つ以上選んでください");
    expect(jobDraftProblem({ ...draft, destination: "channel", channelId: "" }, TZ, now)).toBe("届け先のチャンネルを選んでください");
    expect(jobDraftProblem({ ...draft, date: "2026-12-19", time: "11:59" }, TZ, now)).toBe("その日時はもう過ぎています");
    // Another zone's time is the server's to check.
    expect(jobDraftProblem({ ...draft, tz: "Pacific/Kiritimati", date: "2026-12-19", time: "11:59" }, TZ, now)).toBeNull();
  });

  it("an unchanged form sends nothing; the schedule and the channel when changed", () => {
    const row = job({ destination: "channel", channel_id: "ch-papers" });
    expect(jobPatch(row, draftFromJob(row))).toEqual({});
    expect(jobPatch(row, { ...draftFromJob(row), when: "monthly", day: 31, channelId: "ch-secret" })).toEqual({
      schedule: { kind: "monthly", day: 31, time: "08:00" }, channel_id: "ch-secret",
    });
    // A job for me never sends a channel.
    expect(jobPatch(job(), { ...draftFromJob(job()), channelId: "ch-papers" })).toEqual({});
  });

  it("labels", () => {
    expect(jobScheduleLabel({ schedule: { kind: "monthly", day: 31, time: "09:00" }, tz: TZ }, TZ)).toBe("毎月 末日 9:00");
    expect(jobScheduleLabel({ schedule: { kind: "once", at: "2026-12-25T18:30" }, tz: "UTC" }, "Asia/Tokyo")).toBe("1 回だけ 12/25 (金) 18:30 (UTC)");
    expect(jobNextLine({ done: false, enabled: false, next_run_at: null })).toBe("止めています");
    expect(jobActionLine({ tool: "create_event", kind: "event", title: "ゼミ", when: "2026-12-21T10:00", dry_run: false })).toBe("予定：ゼミ（2026-12-21T10:00）");
    expect(jobActionLine({ tool: "create_task", kind: "task", title: "読む", dry_run: false, error: "権限がありません" })).toBe("タスク：読む（失敗：権限がありません）");
  });

  it("who may make jobs", () => {
    expect(canMakeJobs(STATUS, { isGuest: false, aiAdmin: false })).toBe(true);
    expect(canMakeJobs(STATUS, { isGuest: true, aiAdmin: false })).toBe(false);
    expect(canMakeJobs({ ...STATUS, member_tasks: false }, { isGuest: false, aiAdmin: false })).toBe(false);
    expect(canMakeJobs({ ...STATUS, member_tasks: false }, { isGuest: false, aiAdmin: true })).toBe(true);
    expect(canMakeJobs({ ...STATUS, available: false }, { isGuest: false, aiAdmin: true })).toBe(false);
    expect(canMakeJobs(null, { isGuest: false, aiAdmin: true })).toBe(false);
  });
});
