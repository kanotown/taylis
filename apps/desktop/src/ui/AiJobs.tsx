/**
 * M252 (docs/AI.md §18.5): 「AI のしごと」 — anyone's request to a bot in their own words, once or on a schedule, its answer
 * in their DM with the bot (自分あて) or in a channel. The place (AiJobsView): my jobs, the form, 今すぐ試す (the would-be
 * answer and what it would make, nothing made or posted), 今すぐ実行, 止める・再開, 履歴, 削除. A channel's details
 * (ChannelAiJobs): every job posting there, its maker, the channel's owners and administrators pause or delete it, and
 * members who may post there add one. A run under way is asked for every few seconds until it ends.
 */
import { Bot, CalendarClock, FlaskConical, Globe, History, Loader2, Pause, Pencil, Play, Plus, Send, Sparkles, Trash2, Wrench } from "lucide-react";
import { type FormEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";

import type { AiAgentPublic, AiJobOut, AiJobRunOut, AiJobUpdate } from "../api/ai";
import { describeAiError } from "../api/ai";
import { ApiError } from "../api/errors";
import type { AppController } from "../state/app";
import type { ChannelState } from "../sync/types";
import { formatUsd } from "./aiFormat";
import {
  canMakeJobs,
  draftFromJob,
  emptyJobDraft,
  JOB_NAME_MAX,
  JOB_PROMPT_MAX,
  JOB_WHENS,
  jobActionLine,
  jobCreateBody,
  type JobDraft,
  jobDraftProblem,
  jobLastRunLine,
  jobNextLine,
  jobPatch,
  jobRunOutcome,
  jobScheduleLabel,
} from "./aiJobRules";
import { localZone } from "./calendarDates";
import { canPostTopLevel } from "./channels";
import { BackButton } from "./compact";
import { useStoreUpdates } from "./hooks";
import { MessageBody } from "./MessageBody";
import { Badge, Button, cn, Field, Input, Modal, Textarea } from "./primitives";
import { monthDayLabel, shortDateTime } from "./recurring";
import { t, weekdayName } from "../i18n";

const SELECT = "h-9 w-full rounded-lg border border-line bg-canvas px-3 text-sm";

/** How often a run under way is asked for (tests set it to 0). */
export const jobPolling = { intervalMs: 2000 };

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

function finished(run: Pick<AiJobRunOut, "status">): boolean {
  return run.status !== "pending" && run.status !== "running";
}

export type JobResult = { ok: boolean; text: string };

/**
 * What both lists do with their rows: follow the runs under way (one started elsewhere too, seen as `open_run_id`),
 * start 今すぐ試す / 今すぐ実行, and make a change that reads the list again (`change` gives the error's text, null when it
 * went through). Following stops when the list goes away.
 */
function useJobActions(controller: AppController, rows: AiJobOut[] | null, load: () => Promise<void>) {
  const [following, setFollowing] = useState<Record<string, AiJobRunOut>>({});
  const [preview, setPreview] = useState<AiJobRunOut | null>(null);
  const [result, setResult] = useState<JobResult | null>(null);
  const [busy, setBusy] = useState(false);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  const watch = useCallback(async (run: AiJobRunOut) => {
    const api = controller.api;
    if (!api) return;
    setFollowing((all) => ({ ...all, [run.job_id]: run }));
    let current = run;
    while (!finished(current) && mounted.current) {
      await sleep(jobPolling.intervalMs);
      if (!mounted.current) break;
      try {
        current = await api.aiJobRun(current.id);
      } catch {
        // A failed read (network): try again on the next turn.
      }
    }
    if (!mounted.current) return;
    setFollowing((all) => {
      const next = { ...all };
      delete next[run.job_id];
      return next;
    });
    if (!finished(current)) return;
    if (current.status === "preview") setPreview(current);
    else setResult({ ok: current.status !== "failed", text: jobRunOutcome(current) });
    await load();
  }, [controller, load]);

  useEffect(() => {
    const api = controller.api;
    if (!rows || !api) return;
    for (const row of rows) {
      if (row.open_run_id && !following[row.id] && row.can_manage) {
        void api.aiJobRun(row.open_run_id).then((run) => { if (!finished(run)) void watch(run); }, () => {});
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rows]);

  const start = async (job: AiJobOut, isPreview: boolean) => {
    const api = controller.api;
    if (!api) return;
    setResult(null);
    try {
      void watch(await api.startAiJobRun(job.id, isPreview));
    } catch (error) {
      setResult({ ok: false, text: describeAiError(error) });
    }
  };

  const change = async (work: () => Promise<unknown>, done?: string): Promise<string | null> => {
    setBusy(true);
    setResult(null);
    try {
      await work();
      await load();
      if (done && mounted.current) setResult({ ok: true, text: done });
      return null;
    } catch (error) {
      return describeAiError(error);
    } finally {
      if (mounted.current) setBusy(false);
    }
  };

  return { following, preview, setPreview, result, setResult, busy, start, change };
}

/** Where a job's answer goes, as a short line: 「自分あて（Claude との DM）」 / 「#papers」. */
function destinationLine(controller: AppController, job: Pick<AiJobOut, "destination" | "channel_id" | "agent_id">): string {
  if (job.destination === "me") {
    const bot = controller.store.aiStatus?.agents.find((a) => a.id === job.agent_id)?.name;
    return bot ? t("aiJobs.toMeWith", { bot }) : t("aiJobs.toMe");
  }
  const channel = controller.store.getChannel(job.channel_id);
  return channel?.name ? `#${channel.name}` : t("aiJobs.unknownChannel");
}

/**
 * One job in a list: its name, where it goes, the schedule, the next run (済み / 止めています), who made it, the run under
 * way or the last result. `actions`: "all"; "limited" (止める and 削除: an administrator has turned members' AI work off);
 * "none" (not the reader's).
 */
function JobRow({ row, run, busy, localTz, place, maker, actions, onStart, onEdit, onToggle, onHistory, onDelete }: {
  row: AiJobOut;
  run: AiJobRunOut | undefined;
  busy: boolean;
  localTz: string;
  place: string;
  maker: string | null;
  actions: "all" | "limited" | "none";
  onStart: (preview: boolean) => void;
  onEdit: () => void;
  onToggle: () => void;
  onHistory: () => void;
  onDelete: () => void;
}) {
  const last = jobLastRunLine(row);
  const all = actions === "all";
  return (
    <li className={cn("space-y-1.5 px-3 py-2.5 text-sm", (!row.enabled || row.done) && "opacity-70")} data-testid="ai-job-row">
      <div className="flex flex-wrap items-center gap-2">
        <CalendarClock size={14} className="shrink-0 text-muted" />
        <span className="min-w-0 truncate font-medium">{row.name}</span>
        <span className="text-xs text-muted">{place}</span>
        {row.done ? <Badge>{t("aiJobs.done")}</Badge> : !row.enabled && <Badge>{t("workflow.paused")}</Badge>}
        {row.web_search && <span className="inline-flex items-center gap-0.5 text-xs text-muted" title={t("aiJobs.webSearch")}><Globe size={12} /> {t("aiJobs.webShort")}</span>}
        {row.can_write && <span className="inline-flex items-center gap-0.5 text-xs text-muted" title={t("aiJobs.canWrite")}><Wrench size={12} /> {t("aiJobs.writeShort")}</span>}
      </div>
      <p className="line-clamp-2 whitespace-pre-wrap text-xs text-ink/80">{row.prompt}</p>
      <div className="text-xs text-muted">
        {jobScheduleLabel(row, localTz)}
        {` · ${jobNextLine(row)}`}
        {maker && ` · ${maker}`}
      </div>
      {run ? (
        <div className="flex items-center gap-1.5 text-xs text-accent" role="status">
          <Loader2 size={12} className="animate-spin" />
          {run.trigger === "preview" ? t("aiJobs.previewing") : t("aiJobs.running")}
        </div>
      ) : last ? (
        <div className={cn("text-xs", row.last_status === "failed" ? "text-danger" : "text-muted")} data-testid="ai-job-last">
          {row.last_status === "failed" && row.last_error ? t("aiTasks.lastFailed", { line: last, error: row.last_error }) : t("aiTasks.last", { line: last })}
        </div>
      ) : null}
      {actions !== "none" && (
        <div className="flex flex-wrap gap-1">
          {all && (
            <>
              <Button size="sm" variant="secondary" disabled={busy || !!run} onClick={() => onStart(true)}>
                <FlaskConical size={14} /> {t("aiJobs.preview")}
              </Button>
              <Button size="sm" variant="secondary" disabled={busy || !!run} onClick={() => onStart(false)}>
                <Send size={14} /> {t("aiJobs.runNow")}
              </Button>
              <Button size="sm" variant="ghost" disabled={busy} onClick={onEdit}>
                <Pencil size={14} /> {t("canvas.edit")}
              </Button>
            </>
          )}
          {!row.done && (all || row.enabled) && (
            <Button size="sm" variant="ghost" disabled={busy} onClick={onToggle}>
              {row.enabled ? <><Pause size={14} /> {t("aiTasks.pause")}</> : <><Play size={14} /> {t("aiTasks.resume")}</>}
            </Button>
          )}
          <Button size="sm" variant="ghost" disabled={busy} onClick={onHistory}>
            <History size={14} /> {t("aiJobs.history")}
          </Button>
          <Button size="sm" variant="ghost" className="text-danger" disabled={busy || !!run} onClick={onDelete}>
            <Trash2 size={14} /> {t("common.delete")}
          </Button>
        </div>
      )}
    </li>
  );
}

/** What a run made (a try: would have made), one line each. */
function ActionList({ run }: { run: Pick<AiJobRunOut, "actions" | "status"> }) {
  const actions = run.actions ?? [];
  if (!actions.length) return null;
  return (
    <div className="space-y-1" data-testid="ai-job-actions">
      <p className="text-xs font-medium text-muted">{run.status === "preview" ? t("aiJobs.wouldMake") : t("aiJobs.made")}</p>
      <ul className="space-y-0.5 text-sm">
        {actions.map((action, index) => (
          <li key={index} className={cn(action.error && "text-danger")}>
            {action.link && !action.dry_run ? <a className="text-accent hover:underline" href={action.link} target="_blank" rel="noreferrer">{jobActionLine(action)}</a> : jobActionLine(action)}
          </li>
        ))}
      </ul>
    </div>
  );
}

function JobPreviewDialog({ controller, run, onClose }: { controller: AppController; run: AiJobRunOut; onClose: () => void }) {
  const store = controller.store;
  return (
    <Modal onClose={onClose} title={t("aiJobs.previewTitle")} className="w-[640px]">
      <div className="mt-3 space-y-3" data-testid="ai-job-preview">
        <p className="text-xs text-muted">{t("aiJobs.previewNote")}</p>
        {run.status === "failed" ? (
          <p role="alert" className="rounded-lg bg-rose-500/10 px-3 py-2 text-sm text-danger">{jobRunOutcome(run)}</p>
        ) : run.body ? (
          <div className="rounded-lg border border-line p-3">
            <MessageBody body={run.body} users={store.users} groups={store.groups} customEmoji={store.customEmoji} controller={controller} className="text-sm" />
          </div>
        ) : (
          <p className="text-sm text-muted">{t("aiJobs.outcome.previewEmpty")}</p>
        )}
        {!run.body && <ActionList run={run} />}
        <p className="text-xs text-muted">
          {t("aiJobs.toolCalls", { count: run.tool_calls })}
          {` · ${run.cost_usd != null ? t("aiTasks.previewCost", { cost: formatUsd(run.cost_usd) }) : t("aiTasks.previewNoCost")}`}
        </p>
      </div>
    </Modal>
  );
}

const TRIGGER_KEYS = { schedule: "aiJobs.trigger.schedule", manual: "aiJobs.trigger.manual", preview: "aiJobs.trigger.preview" } as const;

/** The job's recent runs: when, how it started, how it went, what it made, the cost. */
function JobHistoryDialog({ controller, job, onClose }: { controller: AppController; job: AiJobOut; onClose: () => void }) {
  const [runs, setRuns] = useState<AiJobRunOut[] | "failed" | null>(null);
  useEffect(() => {
    let live = true;
    const api = controller.api;
    if (!api) return;
    api.aiJobRuns(job.id).then((list) => { if (live) setRuns(list); }, () => { if (live) setRuns("failed"); });
    return () => { live = false; };
  }, [controller, job.id]);
  return (
    <Modal onClose={onClose} title={t("aiJobs.historyTitle", { name: job.name })} className="w-[560px]" growsDown>
      <div className="mt-3" data-testid="ai-job-history">
        {runs === null ? (
          <p className="text-sm text-muted">{t("common.loading")}</p>
        ) : runs === "failed" ? (
          <p role="alert" className="text-sm text-danger">{t("aiJobs.historyFailed")}</p>
        ) : runs.length === 0 ? (
          <p className="text-sm text-muted">{t("aiJobs.historyEmpty")}</p>
        ) : (
          <ul className="divide-y divide-line">
            {runs.map((run) => (
              <li key={run.id} className="space-y-1 py-2 text-sm">
                <div className="flex flex-wrap items-center gap-x-2 text-xs text-muted">
                  <span>{shortDateTime(run.created_at)}</span>
                  <span>{t(TRIGGER_KEYS[run.trigger])}</span>
                  {run.cost_usd != null && <span>{formatUsd(run.cost_usd)}</span>}
                </div>
                <p className={cn(run.status === "failed" && "text-danger")}>{jobRunOutcome(run)}</p>
                <ActionList run={run} />
              </li>
            ))}
          </ul>
        )}
        <p className="mt-2 text-xs text-muted">{t("aiJobs.historyNote")}</p>
      </div>
    </Modal>
  );
}

function DeleteJobDialog({ job, busy, onClose, onDelete }: { job: AiJobOut; busy: boolean; onClose: () => void; onDelete: () => void }) {
  return (
    <Modal onClose={onClose} title={t("aiJobs.deleteTitle", { name: job.name })} className="w-[420px]">
      <p className="mt-3 text-sm text-muted">{t("aiJobs.deleteNote")}</p>
      <div className="mt-4 flex justify-end gap-2">
        <Button variant="secondary" onClick={onClose}>{t("common.cancel")}</Button>
        <Button variant="danger" disabled={busy} onClick={onDelete}>{t("common.deleteConfirm")}</Button>
      </div>
    </Modal>
  );
}

/** The channels a job may post to: public or private ones I belong to and may post in (not archived). */
function postableChannels(controller: AppController): ChannelState[] {
  return [...controller.store.channels.values()]
    .filter((c) => (c.type === "public" || c.type === "private") && c.isMember && !c.archived && canPostTopLevel(c, controller.isAdmin))
    .sort((a, b) => (a.name ?? "").localeCompare(b.name ?? ""));
}

/**
 * The form. A new job picks its bot (the default one first) and where it goes (自分あて or a channel; `fixedChannelId`
 * from a channel's details); an existing one keeps both kinds (a channel job may move to another channel).
 */
function JobEditor({ controller, job, fixedChannelId, busy, error, onClose, onSave }: {
  controller: AppController;
  job: AiJobOut | null;
  fixedChannelId?: string;
  busy: boolean;
  error: string | null;
  onClose: () => void;
  onSave: (draft: JobDraft) => void;
}) {
  const localTz = useMemo(() => localZone(), []);
  const status = controller.store.aiStatus;
  const aiAdmin = controller.can("ai.manage");
  const allAgents: readonly AiAgentPublic[] = status?.agents ?? [];
  const channels = useMemo(() => postableChannels(controller), [controller]);
  const [draft, setDraft] = useState<JobDraft>(() => {
    if (job) return draftFromJob(job);
    const fresh = emptyJobDraft(localTz);
    const first = allAgents.find((a) => a.is_default === true) ?? (allAgents.length === 1 ? allAgents[0] : undefined);
    return { ...fresh, agentId: first?.id ?? "", ...(fixedChannelId ? { destination: "channel" as const, channelId: fixedChannelId } : {}) };
  });
  const set = (patch: Partial<JobDraft>) => setDraft((d) => ({ ...d, ...patch }));
  const problem = jobDraftProblem(draft, localTz);
  const channel = draft.channelId ? controller.store.getChannel(draft.channelId) : undefined;
  // A private channel offers only the bots allowed there (§15.14, the same as the scheduled tasks).
  const agents = draft.destination === "channel" && channel?.type === "private" ? allAgents.filter((a) => a.allow_private === true) : allAgents;
  const bot = allAgents.find((a) => a.id === draft.agentId);
  const searches = aiAdmin || bot?.web_search === true;
  const offersWebSearch = searches || draft.webSearch;
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!problem) onSave(draft);
  };
  const pickBot = (id: string) => {
    const next = allAgents.find((a) => a.id === id);
    set({ agentId: id, ...(!aiAdmin && next?.web_search !== true ? { webSearch: false } : {}) });
  };
  const known = channels.some((c) => c.id === draft.channelId);

  return (
    <Modal onClose={onClose} title={job ? t("aiJobs.editTitle", { name: job.name }) : t("aiJobs.createTitle")} className="w-[640px]" growsDown>
      <form className="mt-4 space-y-4" onSubmit={submit} data-testid="ai-job-form">
        <p className="text-xs text-muted">{t("aiJobs.formNote")}</p>
        <Field label={t("aiJobs.name")}>
          <Input aria-label={t("aiJobs.name")} value={draft.name} maxLength={JOB_NAME_MAX} required placeholder={t("aiJobs.namePlaceholder")} onChange={(e) => set({ name: e.target.value })} />
        </Field>
        <Field label={t("aiJobs.prompt")} hint={t("aiJobs.promptCount", { count: draft.prompt.length, max: JOB_PROMPT_MAX })}>
          <Textarea rows={6} aria-label={t("aiJobs.prompt")} value={draft.prompt} className={cn(draft.prompt.length > JOB_PROMPT_MAX && "border-danger")} placeholder={t("aiJobs.promptPlaceholder")} onChange={(e) => set({ prompt: e.target.value })} />
        </Field>

        <div className="space-y-1.5">
          <span className="text-xs font-medium text-muted">{t("aiJobs.when")}</span>
          <div role="radiogroup" aria-label={t("aiJobs.when")} className="flex w-full rounded-lg bg-panel-2 p-0.5 text-sm font-medium">
            {JOB_WHENS.map((when) => (
              <button
                key={when}
                type="button"
                role="radio"
                aria-checked={draft.when === when}
                onClick={() => set({ when })}
                className={cn("flex-1 rounded-md px-2.5 py-1.5 transition-colors", draft.when === when ? "bg-canvas text-ink shadow-sm" : "text-muted hover:text-ink")}
              >
                {t(`aiJobs.when.${when}`)}
              </button>
            ))}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {draft.when === "once" && <Input type="date" aria-label={t("aiJobs.date")} className="w-40" value={draft.date} onChange={(e) => set({ date: e.target.value })} />}
            {draft.when === "weekly" && (
              <div role="group" aria-label={t("settings.quiet.weekdays")} className="flex gap-1">
                {[0, 1, 2, 3, 4, 5, 6].map((day) => {
                  const on = draft.weekdays.includes(day);
                  return (
                    <button
                      key={day}
                      type="button"
                      aria-pressed={on}
                      aria-label={weekdayName(day, "long")}
                      onClick={() => set({ weekdays: on ? draft.weekdays.filter((d) => d !== day) : [...draft.weekdays, day].sort((a, b) => a - b) })}
                      className={cn("h-8 w-8 rounded-full border text-sm font-medium transition-colors", on ? "border-accent bg-accent-solid text-white" : "border-line text-ink hover:bg-panel")}
                    >
                      {weekdayName(day)}
                    </button>
                  );
                })}
              </div>
            )}
            {draft.when === "monthly" && (
              <select aria-label={t("aiJobs.day")} className={cn(SELECT, "w-48")} value={draft.day} onChange={(e) => set({ day: Number(e.target.value) })}>
                {Array.from({ length: 31 }, (_, i) => i + 1).map((day) => <option key={day} value={day}>{monthDayLabel(day)}</option>)}
              </select>
            )}
            <Input type="time" aria-label={t("recurring.time")} className="w-32" value={draft.time} onChange={(e) => set({ time: e.target.value })} />
          </div>
          {draft.tz !== localTz && <p className="text-xs text-muted">{t("recurring.zoneNote", { zone: draft.tz })}</p>}
        </div>

        <div className="grid grid-cols-2 gap-3 max-md:grid-cols-1">
          {job || fixedChannelId ? (
            <div className="space-y-1">
              <span className="text-xs font-medium text-muted">{t("aiJobs.destination")}</span>
              {job?.destination === "channel" && !fixedChannelId ? (
                <select aria-label={t("aiJobs.destination")} className={SELECT} value={draft.channelId} onChange={(e) => set({ channelId: e.target.value })}>
                  {!known && <option value={draft.channelId}>{destinationLine(controller, { destination: "channel", channel_id: draft.channelId, agent_id: draft.agentId })}</option>}
                  {channels.map((c) => <option key={c.id} value={c.id}>#{c.name}</option>)}
                </select>
              ) : (
                <p className="flex h-9 items-center text-sm" data-testid="ai-job-destination">
                  {destinationLine(controller, { destination: draft.destination, channel_id: draft.channelId, agent_id: draft.agentId })}
                </p>
              )}
            </div>
          ) : (
            <Field label={t("aiJobs.destination")}>
              <select
                aria-label={t("aiJobs.destination")}
                className={SELECT}
                value={draft.destination === "me" ? "" : draft.channelId}
                onChange={(e) => set(e.target.value ? { destination: "channel", channelId: e.target.value } : { destination: "me", channelId: "" })}
              >
                <option value="">{t("aiJobs.toMe")}</option>
                {channels.map((c) => <option key={c.id} value={c.id}>#{c.name}</option>)}
              </select>
            </Field>
          )}
          {job || agents.length <= 1 ? (
            <div className="space-y-1">
              <span className="text-xs font-medium text-muted">{t("aiTasks.bot")}</span>
              <p className="flex h-9 items-center gap-1.5 text-sm" data-testid="ai-job-bot">
                <Bot size={14} className="shrink-0 text-muted" />
                {bot?.name ?? agents[0]?.name ?? t("aiTasks.defaultBot")}
              </p>
            </div>
          ) : (
            <Field label={t("aiTasks.bot")}>
              <select aria-label={t("aiTasks.bot")} className={SELECT} value={draft.agentId} onChange={(e) => pickBot(e.target.value)}>
                {!agents.some((a) => a.id === draft.agentId) && <option value={draft.agentId}>{t("aiTasks.defaultBot")}</option>}
                {agents.map((a) => <option key={a.id} value={a.id}>{a.is_default ? t("aiTasks.defaultMark", { name: a.name }) : a.name}</option>)}
              </select>
            </Field>
          )}
        </div>
        <p className="text-xs text-muted">{draft.destination === "me" ? t("aiJobs.readsMe") : t("aiJobs.readsChannel")}</p>

        {offersWebSearch && (
          <label className="flex items-start gap-2 text-sm">
            <input type="checkbox" className="mt-0.5 h-4 w-4 accent-[var(--accent)]" checked={draft.webSearch} onChange={(e) => set({ webSearch: e.target.checked })} />
            <span>
              {t("aiJobs.webSearch")}
              <span className="block text-xs text-muted">{t("aiJobs.webSearchNote")}</span>
            </span>
          </label>
        )}
        <label className="flex items-start gap-2 text-sm">
          <input type="checkbox" className="mt-0.5 h-4 w-4 accent-[var(--accent)]" checked={draft.canWrite} onChange={(e) => set({ canWrite: e.target.checked })} data-testid="ai-job-can-write" />
          <span>
            {t("aiJobs.canWrite")}
            <span className="block text-xs text-muted">{draft.destination === "me" ? t("aiJobs.canWriteMe") : t("aiJobs.canWriteChannel")}</span>
          </span>
        </label>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" className="h-4 w-4 accent-[var(--accent)]" checked={draft.enabled} onChange={(e) => set({ enabled: e.target.checked })} />
          {t("admin.users.filter.active")}
        </label>
        {problem ? (
          <p className="text-xs text-danger" role="alert">{problem}</p>
        ) : error ? (
          <p className="text-xs text-danger" role="alert" data-testid="ai-job-save-error">{error}</p>
        ) : null}
        <div className="flex justify-end gap-2">
          <Button type="button" variant="secondary" size="sm" onClick={onClose}>{t("common.cancel")}</Button>
          <Button type="submit" size="sm" disabled={busy || !!problem}>{job ? t("common.save") : t("common.create")}</Button>
        </div>
      </form>
    </Modal>
  );
}

/** The list, its dialogs and its actions, shared by the place and a channel's details. */
function JobList({ controller, rows, load, maker, fixedChannelId, canAdd, emptyText }: {
  controller: AppController;
  rows: AiJobOut[];
  load: () => Promise<void>;
  /** Whether each row says who made it (a channel's list). */
  maker: boolean;
  fixedChannelId?: string;
  canAdd: boolean;
  emptyText: string | null;
}) {
  const status = controller.store.aiStatus;
  const aiAdmin = controller.can("ai.manage");
  const switchedOff = !aiAdmin && status?.available === true && status.member_tasks === false;
  const localTz = useMemo(() => localZone(), []);
  const [editing, setEditing] = useState<AiJobOut | "new" | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<AiJobOut | null>(null);
  const [history, setHistory] = useState<AiJobOut | null>(null);
  const { following, preview, setPreview, result, setResult, busy, start, change } = useJobActions(controller, rows, load);
  const api = controller.api;

  const save = async (draft: JobDraft) => {
    if (!api) return;
    const target = editing;
    const error = await change(async () => {
      if (target === "new") await api.createAiJob(jobCreateBody(draft));
      else if (target) {
        const patch: AiJobUpdate = jobPatch(target, draft);
        if (Object.keys(patch).length) await api.updateAiJob(target.id, patch);
      }
    }, target === "new" ? t("aiJobs.created") : t("aiJobs.saved"));
    if (error) setSaveError(error);
    else setEditing(null);
  };
  const toggle = async (row: AiJobOut) => {
    if (!api) return;
    const error = await change(() => api.updateAiJob(row.id, { enabled: !row.enabled }));
    if (error) setResult({ ok: false, text: error });
  };
  const remove = async (row: AiJobOut) => {
    if (!api) return;
    const error = await change(() => api.deleteAiJob(row.id), t("aiJobs.deleted"));
    setDeleting(null);
    if (error) setResult({ ok: false, text: error });
  };

  return (
    <>
      {canAdd && (
        <div className="flex justify-end">
          <Button size="sm" variant="secondary" aria-label={t("aiJobs.createTitle")} disabled={busy} onClick={() => { setSaveError(null); setEditing("new"); }}>
            <Plus size={14} /> {t("common.add")}
          </Button>
        </div>
      )}
      {result && (
        <p role={result.ok ? "status" : "alert"} className={cn("text-xs", result.ok ? "text-muted" : "text-danger")} data-testid="ai-job-result">{result.text}</p>
      )}
      {rows.length ? (
        <ul className="divide-y divide-line rounded-xl border border-line">
          {rows.map((row) => (
            <JobRow
              key={row.id}
              row={row}
              run={following[row.id]}
              busy={busy}
              localTz={localTz}
              place={destinationLine(controller, row)}
              maker={maker ? t("aiTasks.madeBy", { name: controller.store.users.get(row.owner_id)?.display_name ?? "?" }) : null}
              actions={!row.can_manage ? "none" : switchedOff ? "limited" : "all"}
              onStart={(isPreview) => void start(row, isPreview)}
              onEdit={() => { setSaveError(null); setEditing(row); }}
              onToggle={() => void toggle(row)}
              onHistory={() => setHistory(row)}
              onDelete={() => setDeleting(row)}
            />
          ))}
        </ul>
      ) : emptyText ? (
        <p className="text-sm text-muted">{emptyText}</p>
      ) : null}
      {editing && (
        <JobEditor controller={controller} job={editing === "new" ? null : editing} fixedChannelId={fixedChannelId} busy={busy} error={saveError} onClose={() => setEditing(null)} onSave={(draft) => void save(draft)} />
      )}
      {preview && <JobPreviewDialog controller={controller} run={preview} onClose={() => setPreview(null)} />}
      {history && <JobHistoryDialog controller={controller} job={history} onClose={() => setHistory(null)} />}
      {deleting && <DeleteJobDialog job={deleting} busy={busy} onClose={() => setDeleting(null)} onDelete={() => void remove(deleting)} />}
    </>
  );
}

/** The place 「AI のしごと」: my jobs. */
export function AiJobsView({ controller }: { controller: AppController }) {
  useStoreUpdates(controller);
  const [rows, setRows] = useState<AiJobOut[] | "old" | "failed" | null>(null);
  const live = useRef(true);
  useEffect(() => {
    live.current = true;
    return () => { live.current = false; };
  }, []);
  const load = useCallback(async () => {
    const api = controller.api;
    if (!api) return;
    try {
      const list = await api.myAiJobs();
      if (live.current) setRows(list);
    } catch (error) {
      if (!live.current) return;
      setRows(error instanceof ApiError && error.status === 404 ? "old" : "failed");
    }
  }, [controller]);
  useEffect(() => {
    void load();
  }, [load]);
  const status = controller.store.aiStatus;
  const canAdd = canMakeJobs(status, { isGuest: controller.isGuest, aiAdmin: controller.can("ai.manage") });
  const list = Array.isArray(rows) ? rows : null;

  return (
    <div className="flex min-h-0 flex-1 flex-col" data-ai-jobs-page>
      <header className="flex h-[52px] shrink-0 items-center gap-2 border-b border-line px-4 max-md:px-2">
        <BackButton />
        <span className="text-muted max-md:hidden"><Sparkles size={18} /></span>
        <strong className="text-[15px]">{t("nav.aiJobs")}</strong>
      </header>
      <div data-scroll-memory className="min-h-0 flex-1 overflow-y-auto px-4 py-4 max-md:px-3">
        <div className="mx-auto max-w-3xl space-y-3">
          <p className="text-sm text-muted">{t("aiJobs.intro")}</p>
          {rows === null ? (
            <p className="text-sm text-muted">{t("common.loading")}</p>
          ) : rows === "old" ? (
            <p className="text-sm text-muted">{t("errors.serverTooOld", { feature: t("nav.aiJobs") })}</p>
          ) : rows === "failed" ? (
            <p role="alert" className="text-sm text-danger">{t("aiJobs.loadFailed")}</p>
          ) : (
            <>
              {!canAdd && <p className="text-xs text-muted" data-testid="ai-jobs-unavailable">{status?.available && !controller.isGuest ? t("aiJobs.switchedOff") : t("aiJobs.unavailable")}</p>}
              <JobList controller={controller} rows={list ?? []} load={load} maker={false} canAdd={canAdd} emptyText={t("aiJobs.empty")} />
            </>
          )}
        </div>
      </div>
    </div>
  );
}

/**
 * A channel's details: the AI jobs posting here (anyone's). Nothing on a server before M252, or with no job and nothing
 * I may add.
 */
export function ChannelAiJobs({ controller, channel }: { controller: AppController; channel: ChannelState }) {
  const [rows, setRows] = useState<AiJobOut[] | "hidden" | "failed" | null>(null);
  const live = useRef(true);
  useEffect(() => {
    live.current = true;
    return () => { live.current = false; };
  }, []);
  const load = useCallback(async () => {
    const api = controller.api;
    if (!api) return;
    try {
      const list = await api.channelAiJobs(channel.id);
      if (live.current) setRows(list);
    } catch (error) {
      if (!live.current) return;
      setRows(error instanceof ApiError && error.status === 404 ? "hidden" : "failed");
    }
  }, [controller, channel.id]);
  useEffect(() => {
    void load();
  }, [load]);
  const status = controller.store.aiStatus;
  const canAdd = canMakeJobs(status, { isGuest: controller.isGuest, aiAdmin: controller.can("ai.manage") })
    && (channel.type === "public" || channel.type === "private") && channel.isMember && !channel.archived && canPostTopLevel(channel, controller.isAdmin);
  if (rows === null || rows === "hidden") return null;
  const list = Array.isArray(rows) ? rows : [];
  if (rows !== "failed" && list.length === 0 && !canAdd) return null;
  return (
    <section aria-label={t("aiJobs.channelTitle")} data-testid="channel-ai-jobs" className="space-y-2">
      <h3 className="text-xs font-semibold text-muted">{t("aiJobs.channelTitle")}</h3>
      {rows === "failed" ? (
        <p role="alert" className="text-xs text-danger">{t("aiJobs.loadFailed")}</p>
      ) : (
        <JobList controller={controller} rows={list} load={load} maker fixedChannelId={channel.id} canAdd={canAdd} emptyText={null} />
      )}
    </section>
  );
}
