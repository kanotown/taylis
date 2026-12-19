/**
 * M65 (docs/AI.md): the AI bots and private summaries.
 *
 * These types mirror docs/AI.md §5 by hand: the server's routes were written in parallel and were not yet in
 * openapi/openapi.json. Switch them to `components["schemas"][…]` (src/api/schema.d.ts, `npm run gen:api`) once the
 * server lands, and keep the names.
 */
import { errorMessageFor } from "./errors";
import { ApiError, describeError } from "./errors";
import type { components } from "./schema";
import { t } from "../i18n";

/** M196 (docs/AI.md §15): the AI bots' scheduled tasks (定期のしごと), for now the paper digest. From the OpenAPI. */
/** M241 (docs/AI.md §15.14): `owner_id` / `can_manage` are missing from a server before it (every task was an administrator's);
 *  M250 (§15.16): `post_to_channel` too (every task posted). */
export type AiTaskOut = Omit<components["schemas"]["AiTaskOut"], "owner_id" | "can_manage" | "post_to_channel"> &
  Partial<Pick<components["schemas"]["AiTaskOut"], "owner_id" | "can_manage" | "post_to_channel">>;
export type AiTaskCreate = components["schemas"]["AiTaskCreate"];
/** M241: a member's task, made from the channel (the channel is the path's; `agent_id` picks the bot, else the default one). */
export type AiMemberTaskCreate = components["schemas"]["AiMemberTaskCreate"];
export type AiTaskUpdate = components["schemas"]["AiTaskUpdate"];
export type AiTaskRunOut = components["schemas"]["AiTaskRunOut"];
export type AiTaskSources = components["schemas"]["AiTaskSources"];
export type AiTaskVenue = components["schemas"]["AiTaskVenue"];
export type AiTaskFeed = components["schemas"]["AiTaskFeed"];
export type AiVenueOut = components["schemas"]["AiVenueOut"];

/** M252 (docs/AI.md §18): AI のしごと, anyone's request in their own words, for themselves or a channel. From the OpenAPI. */
export type AiJobOut = components["schemas"]["AiJobOut"];
export type AiJobCreate = components["schemas"]["AiJobCreate"];
export type AiJobUpdate = components["schemas"]["AiJobUpdate"];
export type AiJobRunOut = components["schemas"]["AiJobRunOut"];
export type AiJobAction = components["schemas"]["AiJobAction"];

/** docs/AI.md §14 (2026-10-10): claude-fable-5-1 and gpt-6-astra added. */
export type AiModel = "claude-fable-5-1" | "claude-opus-5-5" | "claude-sonnet-5-5" | "claude-haiku-4-5" | "gpt-6-astra" | "gpt-6.1-sol" | "gpt-6-luna";
/** docs/AI.md §12: the model decides the provider. */
export type AiProviderName = "anthropic" | "openai";
export type AiEffort = "low" | "medium" | "high";
/** M70 (docs/AI.md §13): "ask" = 「AI に聞く」. */
export type AiRunKind = "mention" | "summary" | "ask";
export type AiRunStatus = "pending" | "running" | "done" | "failed";
export type AiSummaryScope = "unread" | "thread" | "recent";

export interface AiAgentOut {
  id: string;
  bot_user_id: string;
  username: string;
  name: string;
  character: string;
  model: AiModel;
  effort: AiEffort;
  allow_private: boolean;
  enabled: boolean;
  created_at: string;
  updated_at: string;
  /** docs/AI.md §14: mention replies may search the web. Absent on an older server. */
  web_search?: boolean;
  /** docs/AI.md §14: the bot summaries and questions use when the conversation has none. Absent on an older server. */
  is_default?: boolean;
  /** docs/AI.md §14: the bot user's picture version (null: none). Absent on an older server. */
  avatar_updated_at?: string | null;
}

export interface AiAgentPublic {
  id: string;
  bot_user_id: string;
  name: string;
  model: AiModel;
  /** docs/AI.md §14: for the notice (§4). Absent on an older server. */
  web_search?: boolean;
  /** M241 (§15.14): the default bot, and whether it may post in private channels (for a member's task). Absent before M241. */
  is_default?: boolean;
  allow_private?: boolean;
}

export interface AiStatusOut {
  available: boolean;
  summary_available: boolean;
  agents: AiAgentPublic[];
  /** M241 (docs/AI.md §15.14): members may make scheduled tasks here (the switch is on and AI works). Absent on an older server. */
  member_tasks?: boolean;
}

export interface AiRunOut {
  id: string;
  kind: AiRunKind;
  status: AiRunStatus;
  /** null only for a question (ask) not narrowed to one conversation. */
  channel_id: string | null;
  thread_id: string | null;
  scope: AiSummaryScope | null;
  days: number | null;
  /** Markdown. */
  output: string | null;
  error: string | null;
  omitted_count: number;
  created_at: string;
  finished_at: string | null;
  /** Review v0.1.18 #2: where the run is sent (fixed when it was asked for). Absent on an older server. */
  provider?: AiProviderName | null;
  model?: string | null;
  /** M70: the question of an ask run (null for the other kinds). Absent on an older server. */
  question?: string | null;
  /** M70: the messages a done ask run's answer cites as [n] (empty otherwise). Absent on an older server. */
  sources?: AiSourceOut[];
  /** M202 (docs/AI.md §17.2): the pages and drive files it cites, numbered together with `sources`. Absent on an older server. */
  doc_sources?: AiDocSourceOut[];
}

/** M70 (docs/AI.md §13.3): a message an answer cites as [n]. */
export interface AiSourceOut {
  n: number;
  message_id: string;
  channel_id: string;
  parent_id: string | null;
  sender_id: string;
  created_at: string;
  /** Plain text around the first matching word. */
  excerpt: string;
}

/** M202 (docs/AI.md §17.2): a wiki page or a drive file an answer cites as [n]. From the OpenAPI. */
export type AiDocSourceOut = components["schemas"]["AiDocSourceOut"];

/** One row of an answer's sources: a message, a page or a file, in number order (§17.3). */
export type AskSource = { kind: "message"; n: number; message: AiSourceOut } | { kind: "page" | "file"; n: number; doc: AiDocSourceOut };

/** M202: the messages, pages and files a run cites, mixed in number order. */
export function askSources(run: Pick<AiRunOut, "sources" | "doc_sources">): AskSource[] {
  const rows: AskSource[] = [
    ...(run.sources ?? []).map((message): AskSource => ({ kind: "message", n: message.n, message })),
    ...(run.doc_sources ?? []).map((doc): AskSource => ({ kind: doc.kind, n: doc.n, doc })),
  ];
  return rows.sort((a, b) => a.n - b.n);
}

/**
 * M202 (docs/AI.md §17.3): where a cited page or file opens, as the app's own links: a page `<base>/p/<id>`, a file
 * `<base>/d/<id>` (null without its id).
 */
export function docSourceLink(baseUrl: string, doc: Pick<AiDocSourceOut, "kind" | "page_id" | "file_id">): string | null {
  const base = baseUrl.replace(/\/+$/, "");
  if (doc.kind === "page") return doc.page_id ? `${base}/p/${doc.page_id}` : null;
  return doc.file_id ? `${base}/d/${doc.file_id}` : null;
}

/**
 * M202 (docs/AI.md §17.3): the place of a cited page or file in the UI's language: the server writes it in Japanese
 * (「ドキュメント / 手引き」, 「ドライブ / 研究室ドライブ / 2025 年度」); its first parts are named here, the rest are titles.
 */
export function docSourcePath(doc: Pick<AiDocSourceOut, "kind" | "path">): string {
  const parts = doc.path.split(" / ");
  if (doc.kind === "page" && parts[0] === "ドキュメント") parts[0] = t("nav.docs");
  if (doc.kind === "file" && parts[0] === "ドライブ") {
    parts[0] = t("search.tab.drive");
    if (parts[1] === "研究室ドライブ") parts[1] = t("drive.location.workspace");
    else if (parts[1] === "マイドライブ") parts[1] = t("drive.location.mine");
  }
  return parts.join(" / ");
}

/** POST /ai/ask (docs/AI.md §13.5): the question with its modifiers (in:# from:@ before: after: …). */
export interface AiAskCreate {
  q: string;
  tz_offset_minutes?: number;
  channel_id?: string | null;
}

/**
 * GET /ai/summaries/target?channel_id= (review v0.1.18 #2, docs/AI.md §5): where a summary of this conversation would
 * go, shown before asking. `reason` (ai_unavailable / ai_private_not_allowed / ai_budget_exceeded) when it cannot be
 * asked now; provider / model / agent_name are given whenever a bot was chosen.
 */
export interface AiSummaryTargetOut {
  available: boolean;
  provider: AiProviderName | null;
  model: string | null;
  agent_name: string | null;
  reason: string | null;
}

/** GET /ai/ask/target?q=&channel_id= (M70): the same shape and reasons as the summary's target. */
export type AiAskTargetOut = AiSummaryTargetOut;

export interface AiUsageByAgent {
  agent_id: string;
  name: string;
  runs: number;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number;
  /** docs/AI.md §14: web searches (in cost_usd at $0.01 each). Absent on an older server. */
  web_search_requests?: number;
}

export interface AiUsageByUser {
  user_id: string;
  runs: number;
  cost_usd: number;
}

export interface AiUsageOut {
  /** "YYYY-MM" */
  month: string;
  budget_usd: number;
  total_cost_usd: number;
  total_runs: number;
  by_agent: AiUsageByAgent[];
  by_user: AiUsageByUser[];
}

/** GET /admin/ai/providers (docs/AI.md §12): whether the server has each provider's API key. */
export interface AiProviderOut {
  name: AiProviderName;
  configured: boolean;
  models: AiModel[];
}

/**
 * M197 (docs/AI.md §16): the outside services' API keys an administrator enters in 管理 → AI → API キー. From the OpenAPI.
 * The answers never carry a key: `hint` is its last 4 characters.
 */
export type ProviderKeysOut = components["schemas"]["ProviderKeysOut"];
export type ProviderKeyOut = components["schemas"]["ProviderKeyOut"];
export type KeyProvider = ProviderKeyOut["provider"];
export type KeySource = ProviderKeyOut["source"];

export interface AiAgentCreate {
  username: string;
  name: string;
  character: string;
  model: AiModel;
  effort?: AiEffort;
  allow_private?: boolean;
  enabled?: boolean;
  /** docs/AI.md §14. */
  web_search?: boolean;
  is_default?: boolean;
}

/** PATCH: only the fields sent change; the username never does. */
export type AiAgentUpdate = Partial<Omit<AiAgentCreate, "username">>;

export interface AiSummaryCreate {
  channel_id: string;
  scope: AiSummaryScope;
  thread_id?: string | null;
  days?: number | null;
  tz_offset_minutes?: number;
}

/** The event `ai.run_updated` (to the one who asked, every device of theirs). */
export interface AiRunUpdated {
  run: AiRunOut;
}

/** The choices of the admin form, grouped by provider (§1: Opus 5.5; §12: OpenAI; §14: Fable 5.1 and GPT-6 Astra). */
export const AI_MODELS: ReadonlyArray<{ value: AiModel; label: string; provider: AiProviderName }> = [
  { value: "claude-fable-5-1", label: "Claude Fable 5.1", provider: "anthropic" },
  { value: "claude-opus-5-5", label: "Claude Opus 5.5", provider: "anthropic" },
  { value: "claude-sonnet-5-5", label: "Claude Sonnet 5.5", provider: "anthropic" },
  { value: "claude-haiku-4-5", label: "Claude Haiku 4.5", provider: "anthropic" },
  { value: "gpt-6-astra", label: "GPT-6 Astra", provider: "openai" },
  { value: "gpt-6.1-sol", label: "GPT-6.1 Sol", provider: "openai" },
  { value: "gpt-6-luna", label: "GPT-6 Luna", provider: "openai" },
];
export const AI_PROVIDERS: ReadonlyArray<{ value: AiProviderName; label: string }> = [
  { value: "anthropic", label: "Anthropic" },
  { value: "openai", label: "OpenAI" },
];

/** The provider of a model id (an unknown id counts as Anthropic's, as on the server). */
export function aiProviderOf(model: string): AiProviderName {
  return AI_MODELS.find((m) => m.value === model)?.provider ?? "anthropic";
}

export function aiProviderLabel(name: AiProviderName): string {
  return AI_PROVIDERS.find((p) => p.value === name)?.label ?? name;
}
export const DEFAULT_AI_MODEL: AiModel = "claude-opus-5-5";
export const DEFAULT_OPENAI_MODEL: AiModel = "gpt-6.1-sol";

/**
 * docs/AI.md §14: the model a new bot's form starts with: GPT-6.1 Sol when the server has the OpenAI key (only it, or both),
 * Claude Opus 5.5 otherwise (and when the server does not say). The administrator picks any other in the list.
 */
export function defaultModelFor(providers: ReadonlyArray<{ name: AiProviderName; configured: boolean }> | null): AiModel {
  return providers?.some((p) => p.name === "openai" && p.configured) ? DEFAULT_OPENAI_MODEL : DEFAULT_AI_MODEL;
}

export const AI_EFFORTS: ReadonlyArray<{ value: AiEffort; label: string }> = [
  { value: "low", get label() { return t("ai.effort.low"); } },
  { value: "medium", get label() { return t("ai.effort.medium"); } },
  { value: "high", get label() { return t("ai.effort.high"); } },
];

export const AI_CHARACTER_MAX = 4000;

export function aiModelLabel(model: string): string {
  return AI_MODELS.find((m) => m.value === model)?.label ?? model;
}

/**
 * The AI codes' own texts, for a server older than their entries in apps/shared/errors.json (M65/M66); a code that
 * is there wins.
 */
export const AI_ERROR_MESSAGES: Readonly<Record<string, string>> = {
  get ai_unavailable() { return t("ai.error.unavailable"); },
  get ai_budget_exceeded() { return t("ai.error.budgetExceeded"); },
  get ai_daily_limit() { return t("ai.error.dailyLimit"); },
  get ai_private_not_allowed() { return t("ai.error.privateNotAllowed"); },
  get ai_run_not_found() { return t("ai.error.runNotFound"); },
};

/** The line under the 「要約」 choices: where the summary goes, or why it cannot be asked for (null: nothing to say). */
export function summaryTargetLine(target: AiSummaryTargetOut): string | null {
  if (!target.available) {
    const reason = target.reason ?? "";
    return errorMessageFor(reason) ?? AI_ERROR_MESSAGES[reason] ?? t("ai.summary.unavailable");
  }
  if (!target.provider) return null;
  const provider = aiProviderLabel(target.provider);
  return target.agent_name ? t("ai.summary.sentToAgent", { agent: target.agent_name, provider }) : t("ai.summary.sentTo", { provider });
}

/** The caption of a run's result: the provider and model it actually used, e.g. 「OpenAI · gpt-6.1-sol」 (null: unknown). */
export function aiRunCaption(run: Pick<AiRunOut, "provider" | "model">): string | null {
  const provider = run.provider ?? (run.model ? aiProviderOf(run.model) : null);
  if (!provider) return null;
  return run.model ? `${aiProviderLabel(provider)} · ${run.model}` : aiProviderLabel(provider);
}

/** M70: the line before asking: where the question goes, or why it cannot be asked (null: nothing to say). */
export function askTargetLine(target: AiAskTargetOut): string | null {
  if (!target.available) {
    const reason = target.reason ?? "";
    if (reason === "ai_private_not_allowed") return t("ai.ask.privateNotAllowed");
    if (reason === "ai_budget_exceeded") return t("ai.ask.budgetExceeded");
    return errorMessageFor(reason) ?? AI_ERROR_MESSAGES[reason] ?? t("ai.ask.unavailable");
  }
  if (!target.provider) return null;
  const provider = aiProviderLabel(target.provider);
  const where = target.agent_name ? `${target.agent_name} (${provider})` : provider;
  return t("ai.ask.sentTo", { where });
}

/** An answer's citations: [3], [1][4], [1, 4], [1、4]. */
const CITATION = /\[(\d+(?:\s*[,、]\s*\d+)*)\]/g;

/**
 * M70 (docs/AI.md §13.3): the answer's citations as message links on this server (`<base>/m/<id>`, which MessageBody
 * opens in place), one link per number. M202 (§17.3): a cited page or file links to it (docSourceLink; AskPanel opens
 * those in place too). A group with a number that is not among the sources stays as it was.
 */
export function linkCitations(output: string, sources: readonly AiSourceOut[], baseUrl: string, docSources: readonly AiDocSourceOut[] = []): string {
  const base = baseUrl.replace(/\/+$/, "");
  const links = new Map<number, string>(sources.map((s) => [s.n, `${base}/m/${s.message_id}`]));
  for (const doc of docSources) {
    const link = docSourceLink(base, doc);
    if (link) links.set(doc.n, link);
  }
  return output.replace(CITATION, (whole, group: string) => {
    const numbers = group.split(/\s*[,、]\s*/).map(Number);
    if (!numbers.every((n) => links.has(n))) return whole;
    return numbers.map((n) => `[${n}](${links.get(n)!})`).join(" ");
  });
}

/** What the reader sees for an error of the AI routes: the AI texts above, else the usual ones (describeError). */
export function describeAiError(err: unknown): string {
  if (err instanceof ApiError && !errorMessageFor(err.code) && AI_ERROR_MESSAGES[err.code]) return AI_ERROR_MESSAGES[err.code]!;
  return describeError(err);
}
