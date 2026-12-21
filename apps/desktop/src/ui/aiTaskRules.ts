/**
 * M196 (docs/AI.md §15): the pure parts of the AI bots' 「定期の仕事」 (scheduled tasks; for now the paper digest):
 * the form's draft and what it sends, and the lines the list shows. M241 (§15.14): members' tasks from a channel. M250
 * (§15.16): a task that only adds its papers to its database.
 */
import type { AiMemberTaskCreate, AiStatusOut, AiTaskCreate, AiTaskOut, AiTaskRunOut, AiTaskSources, AiTaskUpdate } from "../api/ai";
import type { PageItem } from "../api/types";
import type { ChannelState } from "../sync/types";
import { t } from "../i18n";
import { formatUsd } from "./aiFormat";
import { canPostTopLevel } from "./channels";
import { scheduleSummary, shortDateTime } from "./recurring";

export const TASK_INSTRUCTIONS_MAX = 4000;
export const TASK_KEYWORDS_MAX = 10;
export const TASK_VENUES_MAX = 20;
export const TASK_FEEDS_MAX = 10;
export type TaskLanguage = "ja" | "en" | "zh-Hans";
export type SourceKey = keyof AiTaskSources;
/** The order of the switches in the form (the journal feeds are read whenever some are listed). */
export const SOURCE_KEYS: readonly SourceKey[] = ["arxiv", "openalex", "crossref", "pubmed", "jstage", "web_search"];
export const DEFAULT_SOURCES: Required<AiTaskSources> = { arxiv: true, openalex: true, crossref: true, pubmed: false, jstage: false, web_search: false };

export interface VenueDraft {
  name: string;
  issn: string;
  openalex_id: string;
}

export interface FeedDraft {
  url: string;
  name: string;
}

export interface TaskDraft {
  name: string;
  channelId: string;
  instructions: string;
  /** One search phrase per line (commas also separate). */
  keywords: string;
  kind: "daily" | "weekly";
  weekdays: number[];
  time: string;
  tz: string;
  maxItems: number;
  sources: Required<AiTaskSources>;
  /** arXiv categories, separated by spaces or commas (cs.CV eess.IV). */
  categories: string;
  venues: VenueDraft[];
  feeds: FeedDraft[];
  language: TaskLanguage;
  postWhenEmpty: boolean;
  enabled: boolean;
  /** M248 (docs/AI.md §15.15): the database the posted papers also go to ("" = none). */
  databaseId: string;
  /** M250 (§15.16): false: the papers only go to the database (needs one; J-STAGE off). */
  postToChannel: boolean;
}

export function emptyTaskDraft(tz: string, channelId = ""): TaskDraft {
  return {
    name: t("aiTasks.defaultName"),
    channelId,
    instructions: "",
    keywords: "",
    kind: "weekly",
    weekdays: [0],
    time: "09:00",
    tz,
    maxItems: 5,
    sources: { ...DEFAULT_SOURCES },
    categories: "",
    venues: [],
    feeds: [],
    language: "ja",
    postWhenEmpty: false,
    enabled: true,
    databaseId: "",
    postToChannel: true,
  };
}

export function draftFromTask(task: AiTaskOut): TaskDraft {
  const schedule = task.schedule;
  return {
    name: task.name,
    channelId: task.channel_id,
    instructions: task.instructions,
    keywords: task.keywords.join("\n"),
    kind: schedule.kind === "daily" ? "daily" : "weekly",
    weekdays: schedule.kind === "weekly" ? [...schedule.weekdays] : [0],
    time: schedule.time,
    tz: task.tz,
    maxItems: task.max_items,
    sources: { ...DEFAULT_SOURCES, ...task.sources },
    categories: task.arxiv_categories.join(" "),
    venues: task.venues.map((v) => ({ name: v.name, issn: v.issn ?? "", openalex_id: v.openalex_id ?? "" })),
    feeds: task.feeds.map((f) => ({ url: f.url, name: f.name ?? "" })),
    language: task.language,
    postWhenEmpty: task.post_when_empty,
    enabled: task.enabled,
    databaseId: task.database_id ?? "",
    postToChannel: task.post_to_channel !== false,
  };
}

/** Lines (or commas) to a list: trimmed, blanks and repeats left out. */
export function splitList(text: string, separators: RegExp = /[\n,、]+/): string[] {
  const out: string[] = [];
  for (const raw of text.split(separators)) {
    const item = raw.trim().replace(/\s+/g, " ");
    if (item && !out.some((o) => o.toLowerCase() === item.toLowerCase())) out.push(item);
  }
  return out;
}

function schedule(draft: TaskDraft): AiTaskCreate["schedule"] {
  return draft.kind === "daily" ? { kind: "daily", time: draft.time } : { kind: "weekly", weekdays: [...draft.weekdays].sort((a, b) => a - b), time: draft.time };
}

function venues(draft: TaskDraft): NonNullable<AiTaskCreate["venues"]> {
  return draft.venues
    .filter((v) => v.name.trim())
    .map((v) => ({ name: v.name.trim(), issn: v.issn.trim() || null, openalex_id: v.openalex_id.trim() || null }));
}

function feeds(draft: TaskDraft): NonNullable<AiTaskCreate["feeds"]> {
  return draft.feeds.filter((f) => f.url.trim()).map((f) => ({ url: f.url.trim(), name: f.name.trim() || null }));
}

export function taskCreateBody(draft: TaskDraft): AiTaskCreate {
  // M250: a task that only adds to its database has J-STAGE off (its papers are never kept there).
  const databaseOnly = !draft.postToChannel;
  return {
    kind: "paper_digest",
    name: draft.name.trim(),
    channel_id: draft.channelId,
    instructions: draft.instructions.trim(),
    keywords: splitList(draft.keywords),
    schedule: schedule(draft),
    tz: draft.tz,
    max_items: draft.maxItems,
    sources: databaseOnly ? { ...draft.sources, jstage: false } : { ...draft.sources },
    arxiv_categories: splitList(draft.categories, /[\s,、]+/),
    venues: venues(draft),
    feeds: feeds(draft),
    language: draft.language,
    post_when_empty: draft.postWhenEmpty,
    enabled: draft.enabled,
    database_id: draft.databaseId || null,
    post_to_channel: !databaseOnly,
  };
}

/**
 * M241: a task made in a channel's details. The channel is the path's (left out of the body); `agentId` null leaves the
 * bot to the server (its default bot).
 */
export function memberTaskCreateBody(draft: TaskDraft, agentId: string | null): AiMemberTaskCreate {
  const { channel_id: _channel, ...body } = taskCreateBody(draft);
  return agentId ? { ...body, agent_id: agentId } : body;
}

const same = (a: unknown, b: unknown): boolean => JSON.stringify(a) === JSON.stringify(b);

/** PATCH sends only what changed. */
export function taskPatch(task: AiTaskOut, draft: TaskDraft): AiTaskUpdate {
  const body = taskCreateBody(draft);
  const patch: AiTaskUpdate = {};
  if (body.name !== task.name) patch.name = body.name;
  if (body.channel_id !== task.channel_id) patch.channel_id = body.channel_id;
  if (body.instructions !== task.instructions) patch.instructions = body.instructions;
  if (!same(body.keywords, task.keywords)) patch.keywords = body.keywords;
  if (!same(body.schedule, task.schedule)) patch.schedule = body.schedule;
  if (body.tz !== task.tz) patch.tz = body.tz;
  if (body.max_items !== task.max_items) patch.max_items = body.max_items;
  if (!same(body.sources, { ...DEFAULT_SOURCES, ...task.sources })) patch.sources = body.sources;
  if (!same(body.arxiv_categories, task.arxiv_categories)) patch.arxiv_categories = body.arxiv_categories;
  if (!same(body.venues, task.venues.map((v) => ({ name: v.name, issn: v.issn ?? null, openalex_id: v.openalex_id ?? null })))) patch.venues = body.venues;
  if (!same(body.feeds, task.feeds.map((f) => ({ url: f.url, name: f.name ?? null })))) patch.feeds = body.feeds;
  if (body.language !== task.language) patch.language = body.language;
  if (body.post_when_empty !== task.post_when_empty) patch.post_when_empty = body.post_when_empty;
  if (body.enabled !== task.enabled) patch.enabled = body.enabled;
  if ((body.database_id ?? null) !== (task.database_id ?? null)) patch.database_id = body.database_id ?? null;
  if (draft.postToChannel !== (task.post_to_channel !== false)) patch.post_to_channel = draft.postToChannel;
  return patch;
}

const ISSN = /^\d{4}-?\d{3}[\dXx]$/;

/** Why the form cannot be saved yet (null: it can). The server checks the same and more. */
export function taskDraftProblem(draft: TaskDraft): string | null {
  if (!draft.name.trim()) return t("aiTasks.problem.name");
  if (!draft.channelId) return t("aiTasks.problem.channel");
  if (!draft.postToChannel && !draft.databaseId) return t("aiTasks.problem.databaseRequired");
  if (draft.instructions.length > TASK_INSTRUCTIONS_MAX) return t("aiTasks.problem.instructions", { max: TASK_INSTRUCTIONS_MAX });
  if (draft.kind === "weekly" && draft.weekdays.length === 0) return t("aiTasks.problem.weekdays");
  if (!/^([01]\d|2[0-3]):[0-5]\d$/.test(draft.time)) return t("aiTasks.problem.time");
  const body = taskCreateBody(draft);
  if ((body.keywords?.length ?? 0) > TASK_KEYWORDS_MAX) return t("aiTasks.problem.keywords", { max: TASK_KEYWORDS_MAX });
  if (draft.venues.some((v) => v.issn.trim() && !ISSN.test(v.issn.trim()))) return t("aiTasks.problem.issn");
  if (draft.feeds.some((f) => f.url.trim() && !/^https?:\/\/\S+$/i.test(f.url.trim()))) return t("aiTasks.problem.feedUrl");
  if (!body.keywords?.length && !body.arxiv_categories?.length && !body.venues?.length && !body.feeds?.length) return t("aiTasks.problem.nothing");
  const anySource = SOURCE_KEYS.some((key) => key !== "web_search" && draft.sources[key]) || (body.feeds?.length ?? 0) > 0;
  if (!anySource) return t("aiTasks.problem.noSource");
  return null;
}

/** 「毎週 月 9:00」 / 「毎日 8:30」 (with the zone when it is not this device's). */
export function taskScheduleLabel(task: Pick<AiTaskOut, "schedule" | "tz">, localTz?: string): string {
  const s = task.schedule;
  const weekly = s.kind === "daily" ? { kind: "weekly" as const, weekdays: [0, 1, 2, 3, 4, 5, 6], time: s.time } : s;
  return scheduleSummary(weekly, task.tz, localTz);
}

/** The last run as one line: 「11/30 (月) 9:00 · 投稿しました · $0.08」, or the error. Null before any run. */
export function lastRunLine(task: AiTaskOut): string | null {
  if (!task.last_run_at || !task.last_status) return null;
  // M250: a task that only adds to its database ends its runs posted, without a post.
  const status = task.last_status === "posted" && task.post_to_channel === false ? t("aiTasks.status.added") : t(`aiTasks.status.${task.last_status}`);
  const parts = [shortDateTime(task.last_run_at), status];
  if (task.last_cost_usd != null) parts.push(formatUsd(task.last_cost_usd));
  return parts.join(" · ");
}

export function runFinished(run: Pick<AiTaskRunOut, "status">): boolean {
  return run.status !== "pending" && run.status !== "running";
}

/** What one run found per source: 「arXiv 12 · OpenAlex 20 · Crossref 失敗（HTTP 503）」. */
export function sourceCountsLine(run: Pick<AiTaskRunOut, "source_counts">): string {
  const labels: Record<string, string> = { arxiv: "arXiv", openalex: "OpenAlex", crossref: "Crossref", pubmed: "PubMed", jstage: "J-STAGE", feed: t("aiTasks.source.feedShort") };
  return Object.entries(run.source_counts ?? {})
    .map(([name, count]) => {
      const label = labels[name] ?? name;
      if (count.error && !count.found) return t("aiTasks.sourceFailed", { source: label, error: count.error });
      return `${label} ${count.found}`;
    })
    .join(" · ");
}

/**
 * M248: how the last posted run's papers went into the database: 「データベースに 2 件（1 件は既にあり）」, the reason it
 * failed, or null (no database, or nothing written yet).
 */
export function databaseLine(
  result: { state?: string | null; added?: number | null; merged?: number | null; error?: string | null },
): string | null {
  if (result.state === "failed") return t("aiTasks.database.failed", { error: result.error ?? "" });
  if (result.state === "pending") return t("aiTasks.database.pending");
  if (result.state !== "done") return null;
  const added = result.added ?? 0;
  const merged = result.merged ?? 0;
  const line = merged ? t("aiTasks.database.doneMerged", { added, merged }) : t("aiTasks.database.done", { added });
  return result.error ? `${line} · ${result.error}` : line;
}

/**
 * M248: the databases a task may send its papers to: those I can edit, by title, and the one set now even when I cannot
 * read it (so that saving keeps it). The server checks the task's maker, who makes the rows.
 */
export function databaseChoices(
  pages: Iterable<Pick<PageItem, "id" | "kind" | "title" | "my_level">>,
  current: { id: string; title: string | null } | null,
): { id: string; title: string }[] {
  const out = [...pages]
    .filter((p) => p.kind === "database" && (p.my_level === "edit" || p.my_level === "full"))
    .map((p) => ({ id: p.id, title: p.title || t("docs.untitled") }))
    .sort((a, b) => a.title.localeCompare(b.title));
  if (current && !out.some((d) => d.id === current.id)) out.unshift({ id: current.id, title: current.title ?? t("aiTasks.database.unreadable") });
  return out;
}

/** M253 (docs/AI.md §15.17): a database 「関連研究」 shows: filled by `tasks` of the paper tasks I see, `mine` when one is mine. */
export interface RelatedDatabase {
  id: string;
  title: string;
  tasks: number;
  mine: boolean;
}

/**
 * M253: the databases the paper tasks I can see fill and I can read (`database_title` set), each once: those my own tasks
 * fill first, then the most tasks, then by title.
 */
export function relatedDatabases(tasks: readonly Pick<AiTaskOut, "database_id" | "database_title" | "owner_id">[], meId: string | null): RelatedDatabase[] {
  const byId = new Map<string, RelatedDatabase>();
  for (const task of tasks) {
    if (!task.database_id || task.database_title == null) continue;
    const entry = byId.get(task.database_id) ?? { id: task.database_id, title: task.database_title, tasks: 0, mine: false };
    entry.tasks += 1;
    if (meId !== null && task.owner_id === meId) entry.mine = true;
    byId.set(task.database_id, entry);
  }
  return [...byId.values()].sort((a, b) => Number(b.mine) - Number(a.mine) || b.tasks - a.tasks || a.title.localeCompare(b.title));
}

/**
 * 2026-12-21 (docs/AI.md §15.18): the database a new paper task starts with: the one most of the paper tasks I can see
 * fill, among those I may edit (`choices`, by title: the first wins a tie). null when none of them fills one.
 */
export function suggestedDatabase(tasks: readonly Pick<AiTaskOut, "database_id">[], choices: readonly { id: string }[]): string | null {
  const counts = new Map<string, number>();
  for (const task of tasks) if (task.database_id) counts.set(task.database_id, (counts.get(task.database_id) ?? 0) + 1);
  let best: { id: string; count: number } | null = null;
  for (const choice of choices) {
    const count = counts.get(choice.id) ?? 0;
    if (count > 0 && (!best || count > best.count)) best = { id: choice.id, count };
  }
  return best?.id ?? null;
}

/**
 * M253: a task 「関連研究」 starts for the database on screen: adding only to it (§15.16; J-STAGE is off by default) when I
 * may edit it (it is among the form's choices), else as any new task. 2026-12-21 (§15.18): the start of any new paper task
 * on its suggested database too.
 */
export function relatedTaskStart(databaseId: string, editable: boolean): Partial<TaskDraft> | null {
  return editable ? { databaseId, postToChannel: false } : null;
}

/** The result of a finished run in a sentence (posted / nothing new / failed with why). */
export function runOutcome(run: AiTaskRunOut): string {
  if (run.status === "failed") return t("aiTasks.outcome.failed", { error: run.error ?? "" });
  if (run.status === "empty") return t("aiTasks.outcome.empty");
  // M250: posted without a message: the papers went only to the database.
  if (run.status === "posted" && !run.message_id && run.database_state === "done") {
    return t("aiTasks.outcome.added", { count: (run.database_added ?? 0) + (run.database_merged ?? 0) });
  }
  if (run.status === "posted") return t("aiTasks.outcome.posted", { count: run.picked_count });
  if (run.status === "preview") return run.body ? t("aiTasks.outcome.preview", { count: run.picked_count }) : t("aiTasks.outcome.previewEmpty");
  return t("aiTasks.running");
}

/** M241: 「作った人：…」; a task without an owner was made in 管理 → AI (an administrator's). */
export function taskMakerLine(task: Pick<AiTaskOut, "owner_id">, users: ReadonlyMap<string, { display_name: string }>): string {
  if (!task.owner_id) return t("aiTasks.madeByAdmin");
  return t("aiTasks.madeBy", { name: users.get(task.owner_id)?.display_name ?? "?" });
}

/**
 * M241 (docs/AI.md §15.14): whether 「追加」 shows in a channel's details: the server lets members make tasks
 * (`member_tasks`), and I may post at the top level there as a non-guest member (an announcement channel only its
 * owners and administrators: the bot must not post where I could not).
 */
export function canAddChannelTask(
  channel: ChannelState,
  me: { isGuest: boolean; isAdmin: boolean },
  status: Pick<AiStatusOut, "member_tasks"> | null,
): boolean {
  if (status?.member_tasks !== true || me.isGuest) return false;
  if (channel.type !== "public" && channel.type !== "private") return false;
  return channel.isMember && !channel.archived && canPostTopLevel(channel, me.isAdmin);
}
