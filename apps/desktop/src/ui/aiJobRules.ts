/**
 * M252 (docs/AI.md §18): the rules behind 「AI のしごと」 — the form's draft and what it sends, what is wrong with it, and
 * the lines the list and the results show. Kept apart from the screen so the tests can read them directly.
 */
import type { AiJobAction, AiJobCreate, AiJobOut, AiJobRunOut, AiJobUpdate, AiStatusOut } from "../api/ai";
import { formatUsd } from "./aiFormat";
import { clockLabel, scheduleSummary, shortDateTime } from "./recurring";
import { t, weekdayName } from "../i18n";

/** The same limit as the scheduled tasks' instructions (the server's MAX_INSTRUCTIONS_LENGTH). */
export const JOB_PROMPT_MAX = 4000;
export const JOB_NAME_MAX = 160;

export type JobWhen = "once" | "daily" | "weekly" | "monthly";
export const JOB_WHENS: readonly JobWhen[] = ["once", "daily", "weekly", "monthly"];

export interface JobDraft {
  name: string;
  prompt: string;
  when: JobWhen;
  /** A once job's day (YYYY-MM-DD) and every schedule's time (HH:MM), in `tz`. */
  date: string;
  time: string;
  weekdays: number[];
  /** The day of the month (31: its last day). */
  day: number;
  tz: string;
  destination: "me" | "channel";
  channelId: string;
  /** "": the server's default bot. */
  agentId: string;
  webSearch: boolean;
  canWrite: boolean;
  enabled: boolean;
}

const pad = (n: number) => String(n).padStart(2, "0");

/** YYYY-MM-DD of `date` on this device's calendar. */
export function localDay(date: Date): string {
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}

/** A new job: once, tomorrow at 9:00, for me, on the default bot. */
export function emptyJobDraft(tz: string, now: Date = new Date()): JobDraft {
  const tomorrow = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1);
  return {
    name: "", prompt: "", when: "once", date: localDay(tomorrow), time: "09:00", weekdays: [0, 1, 2, 3, 4], day: 1, tz,
    destination: "me", channelId: "", agentId: "", webSearch: false, canWrite: false, enabled: true,
  };
}

export function draftFromJob(job: AiJobOut): JobDraft {
  const base = emptyJobDraft(job.tz);
  const s = job.schedule;
  const schedule: Partial<JobDraft> =
    s.kind === "once" ? { when: "once", date: s.at.slice(0, 10), time: s.at.slice(11, 16) }
      : s.kind === "daily" ? { when: "daily", time: s.time }
        : s.kind === "weekly" ? { when: "weekly", weekdays: [...s.weekdays], time: s.time }
          : { when: "monthly", day: s.day, time: s.time };
  return {
    ...base, ...schedule, name: job.name, prompt: job.prompt, tz: job.tz, destination: job.destination,
    channelId: job.destination === "channel" ? job.channel_id : "", agentId: job.agent_id, webSearch: job.web_search,
    canWrite: job.can_write, enabled: job.enabled,
  };
}

export function jobSchedule(draft: JobDraft): AiJobCreate["schedule"] {
  switch (draft.when) {
    case "once": return { kind: "once", at: `${draft.date}T${draft.time}` };
    case "daily": return { kind: "daily", time: draft.time };
    case "weekly": return { kind: "weekly", weekdays: [...draft.weekdays].sort((a, b) => a - b), time: draft.time };
    case "monthly": return { kind: "monthly", day: draft.day, time: draft.time };
  }
}

export function jobCreateBody(draft: JobDraft): AiJobCreate {
  return {
    name: draft.name.trim(),
    prompt: draft.prompt.trim(),
    schedule: jobSchedule(draft),
    tz: draft.tz,
    destination: draft.destination,
    channel_id: draft.destination === "channel" ? draft.channelId : null,
    agent_id: draft.agentId || null,
    web_search: draft.webSearch,
    can_write: draft.canWrite,
    enabled: draft.enabled,
  };
}

const same = (a: unknown, b: unknown): boolean => JSON.stringify(a) === JSON.stringify(b);

/** Only what changed (the bot and the kind of destination stay, §18.2). */
export function jobPatch(job: AiJobOut, draft: JobDraft): AiJobUpdate {
  const body = jobCreateBody(draft);
  const patch: AiJobUpdate = {};
  if (body.name !== job.name) patch.name = body.name;
  if (body.prompt !== job.prompt) patch.prompt = body.prompt;
  if (!same(body.schedule, job.schedule)) patch.schedule = body.schedule;
  if (body.tz !== job.tz) patch.tz = body.tz;
  if (job.destination === "channel" && body.channel_id && body.channel_id !== job.channel_id) patch.channel_id = body.channel_id;
  if (body.web_search !== job.web_search) patch.web_search = body.web_search;
  if (body.can_write !== job.can_write) patch.can_write = body.can_write;
  if (body.enabled !== job.enabled) patch.enabled = body.enabled;
  return patch;
}

/** A once time on this device's clock (only when the job's zone is this device's: the server checks the others). */
function onceInPast(draft: JobDraft, localTz: string, now: Date): boolean {
  if (draft.when !== "once" || draft.tz !== localTz) return false;
  const [y, m, d] = draft.date.split("-").map(Number);
  const [hh, mm] = draft.time.split(":").map(Number);
  if (!y || !m || !d || hh === undefined || mm === undefined || Number.isNaN(hh) || Number.isNaN(mm)) return false;
  return new Date(y, m - 1, d, hh, mm).getTime() <= now.getTime();
}

/** Why the form cannot be saved yet (null: it can). */
export function jobDraftProblem(draft: JobDraft, localTz: string, now: Date = new Date()): string | null {
  if (!draft.name.trim()) return t("aiJobs.problem.name");
  if (!draft.prompt.trim()) return t("aiJobs.problem.prompt");
  if (draft.prompt.trim().length > JOB_PROMPT_MAX) return t("aiJobs.problem.promptLong", { max: JOB_PROMPT_MAX });
  if (!/^\d{2}:\d{2}$/.test(draft.time)) return t("aiJobs.problem.time");
  if (draft.when === "once" && !/^\d{4}-\d{2}-\d{2}$/.test(draft.date)) return t("aiJobs.problem.date");
  if (draft.when === "weekly" && draft.weekdays.length === 0) return t("aiJobs.problem.weekdays");
  if (draft.destination === "channel" && !draft.channelId) return t("aiJobs.problem.channel");
  if (onceInPast(draft, localTz, now)) return t("aiJobs.problem.past");
  return null;
}

/** 「1 回だけ 12/20 (土) 9:00」 / 「毎日 8:00」 / 「毎週 月・水 9:00」 / 「毎月 1 日 9:00」 (with the zone when it is not this device's). */
export function jobScheduleLabel(job: Pick<AiJobOut, "schedule" | "tz">, localTz?: string): string {
  const s = job.schedule;
  if (s.kind === "once") {
    const [y, m, d] = s.at.slice(0, 10).split("-").map(Number);
    const weekday = (new Date(y!, m! - 1, d!).getDay() + 6) % 7;
    const day = t("common.monthDayWeekday", { month: m!, day: d!, weekday: weekdayName(weekday) });
    const text = t("aiJobs.onceAt", { when: `${day} ${clockLabel(s.at.slice(11, 16))}` });
    return localTz && job.tz !== localTz ? `${text} (${job.tz})` : text;
  }
  const weekly = s.kind === "daily" ? { kind: "weekly" as const, weekdays: [0, 1, 2, 3, 4, 5, 6], time: s.time } : s;
  return scheduleSummary(weekly, job.tz, localTz);
}

/** The next run, 「済み」 for a once job that has run, 「止めています」 while paused. */
export function jobNextLine(job: Pick<AiJobOut, "done" | "enabled" | "next_run_at">): string {
  if (job.done) return t("aiJobs.done");
  if (!job.enabled || !job.next_run_at) return t("aiJobs.paused");
  return t("aiTasks.next", { when: shortDateTime(job.next_run_at) });
}

/** The last run as one line: 「12/19 (土) 9:00 · 届けました · $0.04」. Null before any run. */
export function jobLastRunLine(job: AiJobOut): string | null {
  if (!job.last_run_at || !job.last_status) return null;
  const parts = [shortDateTime(job.last_run_at), t(`aiJobs.status.${job.last_status}`)];
  if (job.last_cost_usd != null) parts.push(formatUsd(job.last_cost_usd));
  return parts.join(" · ");
}

/** A finished run in a sentence. */
export function jobRunOutcome(run: Pick<AiJobRunOut, "status" | "error" | "body">): string {
  switch (run.status) {
    case "failed": return t("aiJobs.outcome.failed", { error: run.error ?? "" });
    case "empty": return t("aiJobs.outcome.empty");
    case "posted": return t("aiJobs.outcome.posted");
    case "preview": return run.body ? t("aiJobs.outcome.preview") : t("aiJobs.outcome.previewEmpty");
    default: return t("aiJobs.running");
  }
}

/** One thing a run made (or, tried, would have made): 「タスク：論文を読む（2026-12-25）」, with why it failed. */
export function jobActionLine(action: AiJobAction): string {
  const what = t(`aiJobs.action.${action.kind}`, { title: action.title });
  const line = action.when ? t("aiJobs.action.when", { what, when: action.when }) : what;
  return action.error ? t("aiJobs.action.failed", { line, error: action.error }) : line;
}

/**
 * Whether I may make jobs here: AI works, I am not a guest, and members may make them (the administrator's switch) or I
 * manage AI.
 */
export function canMakeJobs(status: Pick<AiStatusOut, "available" | "member_tasks"> | null, me: { isGuest: boolean; aiAdmin: boolean }): boolean {
  if (!status?.available || me.isGuest) return false;
  return me.aiAdmin || status.member_tasks === true;
}
