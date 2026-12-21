/**
 * M196 (docs/AI.md §15): 管理 →「AI」→ a bot's 「定期の仕事」 (scheduled tasks; for now the paper digest): the list
 * (schedule, channel, next and last run with its cost or error), the create / edit form (channel, schedule, the lab's
 * interests, search phrases, sources, watched journals with an OpenAlex lookup, journal feeds, count, language,
 * posting when nothing is new), 止める・再開, 削除, 「今すぐ試す」 (the would-be post, nothing posted; the call counts
 * against the budget) and 「今すぐ投稿」. A run the server carries out is followed by asking for it every few seconds.
 *
 * M241 (§15.14): members make tasks from a channel's details too (ChannelAiTasks.tsx). The row, the form, the run
 * following and the preview here serve both lists; each list brings its routes (the admin API or the channels').
 */
import { Bot, CalendarClock, Database, FlaskConical, Loader2, Pause, Pencil, Play, Plus, Search, Send, Trash2, X } from "lucide-react";
import { type FormEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";

import type { AiAgentOut, AiAgentPublic, AiTaskOut, AiTaskRunOut, AiTaskUpdate, AiVenueOut } from "../api/ai";
import { describeAiError } from "../api/ai";
import { ApiError } from "../api/errors";
import type { AppController } from "../state/app";
import { formatUsd } from "./aiFormat";
import {
  databaseChoices,
  databaseLine,
  draftFromTask,
  emptyTaskDraft,
  type FeedDraft,
  lastRunLine,
  relatedTaskStart,
  runFinished,
  runOutcome,
  SOURCE_KEYS,
  type SourceKey,
  sourceCountsLine,
  suggestedDatabase,
  TASK_FEEDS_MAX,
  TASK_INSTRUCTIONS_MAX,
  TASK_VENUES_MAX,
  taskCreateBody,
  type TaskDraft,
  taskDraftProblem,
  type TaskLanguage,
  taskMakerLine,
  taskPatch,
  taskScheduleLabel,
  type VenueDraft,
} from "./aiTaskRules";
import { localZone } from "./calendarDates";
import { useWikiHub } from "./DocsTree";
import { MessageBody } from "./MessageBody";
import { Badge, Button, cn, Field, Input, Modal, Textarea } from "./primitives";
import { shortDateTime } from "./recurring";
import { t, weekdayName } from "../i18n";

const SELECT = "h-9 w-full rounded-lg border border-line bg-canvas px-3 text-sm";

/** How often a run under way is asked for (tests set it to 0). */
export const taskPolling = { intervalMs: 2000 };

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

/** The calls a list of tasks makes: the administrators' (管理 → AI, §15.9) or the channels' (M241, §15.14). */
export interface TaskRoutes {
  update: (taskId: string, patch: AiTaskUpdate) => Promise<AiTaskOut>;
  remove: (taskId: string) => Promise<void>;
  start: (taskId: string, preview: boolean) => Promise<AiTaskRunOut>;
  run: (runId: string) => Promise<AiTaskRunOut>;
  venues: (q: string) => Promise<AiVenueOut[]>;
}

export function adminTaskRoutes(controller: AppController): TaskRoutes {
  return {
    update: (id, patch) => controller.api!.adminUpdateAiTask(id, patch),
    remove: (id) => controller.api!.adminDeleteAiTask(id),
    start: (id, preview) => controller.api!.adminStartAiTaskRun(id, preview),
    run: (id) => controller.api!.adminAiTaskRun(id),
    venues: (q) => controller.api!.adminAiVenues(q),
  };
}

export function channelTaskRoutes(controller: AppController): TaskRoutes {
  return {
    update: (id, patch) => controller.api!.updateAiTask(id, patch),
    remove: (id) => controller.api!.deleteAiTask(id),
    start: (id, preview) => controller.api!.startAiTaskRun(id, preview),
    run: (id) => controller.api!.aiTaskRun(id),
    venues: (q) => controller.api!.aiVenues(q),
  };
}

/** Asks for a run until it has ended (or `alive()` turns false); returns the last state seen. */
async function follow(routes: TaskRoutes, run: AiTaskRunOut, alive: () => boolean): Promise<AiTaskRunOut> {
  let current = run;
  while (!runFinished(current) && alive()) {
    await sleep(taskPolling.intervalMs);
    if (!alive()) break;
    try {
      current = await routes.run(current.id);
    } catch {
      // A failed read (network): try again on the next turn.
    }
  }
  return current;
}

export type TaskResult = { ok: boolean; text: string };

/**
 * What both lists do with their rows: follow the runs under way (also one started elsewhere, seen as `open_run_id`),
 * start 今すぐ試す / 今すぐ投稿, and make a change that reads the list again. `change` gives the error's text (null when
 * it went through); the list decides where to show it. Following stops when the list goes away.
 */
export function useTaskActions(routes: TaskRoutes, rows: AiTaskOut[] | null, load: () => Promise<void>) {
  const [following, setFollowing] = useState<Record<string, AiTaskRunOut>>({});
  const [preview, setPreview] = useState<AiTaskRunOut | null>(null);
  const [result, setResult] = useState<TaskResult | null>(null);
  const [busy, setBusy] = useState(false);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  const watch = useCallback(
    async (run: AiTaskRunOut, isPreview: boolean) => {
      setFollowing((all) => ({ ...all, [run.task_id]: run }));
      const done = await follow(routes, run, () => mounted.current);
      if (!mounted.current) return;
      setFollowing((all) => {
        const next = { ...all };
        delete next[run.task_id];
        return next;
      });
      if (!runFinished(done)) return;
      if (isPreview || done.status === "preview") setPreview(done);
      else setResult({ ok: done.status !== "failed", text: runOutcome(done) });
      await load();
    },
    [routes, load],
  );

  // A run under way when the list arrives (started elsewhere, or before the list was opened again) is followed too.
  useEffect(() => {
    if (!rows) return;
    for (const row of rows) {
      if (row.open_run_id && !following[row.id] && row.can_manage !== false) {
        void routes.run(row.open_run_id).then((run) => {
          if (!runFinished(run)) void watch(run, run.trigger === "preview");
        }, () => {});
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rows]);

  const start = async (task: AiTaskOut, isPreview: boolean) => {
    setResult(null);
    try {
      const run = await routes.start(task.id, isPreview);
      void watch(run, isPreview);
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

export function AiTasksDialog({ controller, agent, onClose }: { controller: AppController; agent: AiAgentOut; onClose: () => void }) {
  const [rows, setRows] = useState<AiTaskOut[] | "old" | null>(null);
  const [editing, setEditing] = useState<AiTaskOut | "new" | null>(null);
  const [deleting, setDeleting] = useState<AiTaskOut | null>(null);
  const localTz = useMemo(() => localZone(), []);
  const routes = useMemo(() => adminTaskRoutes(controller), [controller]);

  const load = useCallback(async () => {
    const api = controller.api;
    if (!api) return;
    try {
      setRows(await api.adminAiTasks(agent.id));
    } catch (error) {
      if (error instanceof ApiError && error.status === 404 && error.code !== "ai_agent_not_found") setRows("old");
      else controller.setError(describeAiError(error));
    }
  }, [controller, agent.id]);

  useEffect(() => {
    void load();
  }, [load]);

  const { following, preview, setPreview, result, busy, start, change } = useTaskActions(routes, Array.isArray(rows) ? rows : null, load);
  // The admin screen's errors go to the app's error line (as the other admin tabs').
  const report = (error: string | null) => {
    if (error) controller.setError(error);
    return !error;
  };

  const channelName = (id: string) => controller.store.channels.get(id)?.name ?? t("aiTasks.unknownChannel");

  return (
    <Modal onClose={onClose} title={t("aiTasks.title", { name: agent.name })} className="w-[680px]" growsDown>
      <p className="mt-2 text-sm text-muted">{t("aiTasks.intro")}</p>
      <p className="mt-1 text-xs text-muted">{t("aiTasks.privacy")}</p>
      {rows === "old" ? (
        <p className="mt-4 text-sm text-muted">{t("errors.serverTooOld", { feature: t("aiTasks.feature") })}</p>
      ) : (
        <>
          <div className="mt-3 flex justify-end">
            <Button size="sm" onClick={() => setEditing("new")} disabled={busy}>
              <Plus size={14} /> {t("aiTasks.add")}
            </Button>
          </div>
          {Array.isArray(rows) && (
            <ul aria-label={t("aiTasks.list")} className="mt-3 divide-y divide-line rounded-xl border border-line">
              {rows.map((row) => (
                <TaskRow
                  key={row.id}
                  row={row}
                  run={following[row.id]}
                  busy={busy}
                  localTz={localTz}
                  place={`#${channelName(row.channel_id)}`}
                  maker={taskMakerLine(row, controller.store.users)}
                  actions="all"
                  onStart={(isPreview) => void start(row, isPreview)}
                  onEdit={() => setEditing(row)}
                  onToggle={() => void change(() => routes.update(row.id, { enabled: !row.enabled })).then(report)}
                  onDelete={() => setDeleting(row)}
                />
              ))}
              {rows.length === 0 && <li className="px-3 py-6 text-center text-sm text-muted">{t("aiTasks.none")}</li>}
            </ul>
          )}
          <p className="mt-2 text-xs text-muted">{t("aiTasks.costNote")}</p>
          {result && (
            <p role="status" className={cn("mt-2 text-sm", result.ok ? "text-accent" : "text-danger")}>{result.text}</p>
          )}
        </>
      )}
      {editing && (
        <TaskEditor
          controller={controller}
          routes={routes}
          target={{ kind: "admin", agent }}
          task={editing === "new" ? null : editing}
          busy={busy}
          localTz={localTz}
          onClose={() => setEditing(null)}
          onSave={(draft) => {
            const task = editing;
            void change(async () => {
              if (task === "new") await controller.api!.adminCreateAiTask(agent.id, taskCreateBody(draft));
              else if (task) {
                const patch = taskPatch(task, draft);
                if (Object.keys(patch).length > 0) await routes.update(task.id, patch);
              }
            }, t("aiTasks.saved")).then((error) => { if (report(error)) setEditing(null); });
          }}
        />
      )}
      {deleting && (
        <DeleteTaskDialog
          task={deleting}
          busy={busy}
          onClose={() => setDeleting(null)}
          onDelete={() => { const target = deleting; void change(() => routes.remove(target.id)).then((error) => { report(error); setDeleting(null); }); }}
        />
      )}
      {preview && (
        <PreviewDialog
          controller={controller}
          run={preview}
          databaseOnly={Array.isArray(rows) && rows.find((r) => r.id === preview.task_id)?.post_to_channel === false}
          onClose={() => setPreview(null)}
        />
      )}
    </Modal>
  );
}

/**
 * One task in a list: its name, where it posts or which bot (`place`), the schedule, the next run, who made it, the run
 * under way or the last result. `actions`: all of them; "limited" (止める and 削除 only: an administrator has turned
 * members' tasks off, §15.14); "none" (not the reader's to manage).
 */
export function TaskRow({ row, run, busy, localTz, place, maker, actions, onStart, onEdit, onToggle, onDelete }: {
  row: AiTaskOut;
  run: AiTaskRunOut | undefined;
  busy: boolean;
  localTz: string;
  place: string | null;
  maker: string;
  actions: "all" | "limited" | "none";
  onStart: (preview: boolean) => void;
  onEdit: () => void;
  onToggle: () => void;
  onDelete: () => void;
}) {
  const last = lastRunLine(row);
  const all = actions === "all";
  const database = row.database_id
    ? databaseLine({ state: row.last_database_state, added: row.last_database_added, merged: row.last_database_merged, error: row.last_database_error })
    : null;
  return (
    <li className={cn("space-y-1.5 px-3 py-2.5 text-sm", !row.enabled && "opacity-70")} data-testid="ai-task-row">
      <div className="flex flex-wrap items-center gap-2">
        <CalendarClock size={14} className="shrink-0 text-muted" />
        <span className="min-w-0 truncate font-medium">{row.name}</span>
        {place && <span className="text-xs text-muted">{place}</span>}
        {!row.enabled && <Badge>{t("workflow.paused")}</Badge>}
      </div>
      <div className="text-xs text-muted">
        {taskScheduleLabel(row, localTz)}
        {row.enabled && ` · ${t("aiTasks.next", { when: shortDateTime(row.next_run_at) })}`}
        {` · ${t("aiTasks.upTo", { count: row.max_items })}`}
        {` · ${maker}`}
      </div>
      {run ? (
        <div className="flex items-center gap-1.5 text-xs text-accent" role="status">
          <Loader2 size={12} className="animate-spin" />
          {run.trigger === "preview" ? t("aiTasks.previewing") : t("aiTasks.running")}
        </div>
      ) : last ? (
        <div className={cn("text-xs", row.last_status === "failed" ? "text-danger" : "text-muted")} data-testid="ai-task-last">
          {row.last_status === "failed" && row.last_error ? t("aiTasks.lastFailed", { line: last, error: row.last_error }) : t("aiTasks.last", { line: last })}
        </div>
      ) : null}
      {row.database_id && (
        <div className="flex flex-wrap items-center gap-1 text-xs text-muted" data-testid="ai-task-database">
          <Database size={12} className="shrink-0" />
          <span>{t(row.post_to_channel === false ? "aiTasks.database.only" : "aiTasks.database.to", { title: row.database_title ?? t("aiTasks.database.unreadable") })}</span>
          {database && <span className={cn(row.last_database_state === "failed" && "text-danger")}>{`· ${database}`}</span>}
        </div>
      )}
      {actions !== "none" && (
        <div className="flex flex-wrap gap-1">
          {all && (
            <>
              <Button size="sm" variant="secondary" disabled={busy || !!run} onClick={() => onStart(true)}>
                <FlaskConical size={14} /> {t("aiTasks.preview")}
              </Button>
              <Button size="sm" variant="secondary" disabled={busy || !!run} onClick={() => onStart(false)}>
                {row.post_to_channel === false ? <><Database size={14} /> {t("aiTasks.runNowAdd")}</> : <><Send size={14} /> {t("aiTasks.runNow")}</>}
              </Button>
              <Button size="sm" variant="ghost" disabled={busy} onClick={onEdit}>
                <Pencil size={14} /> {t("canvas.edit")}
              </Button>
            </>
          )}
          {(all || row.enabled) && (
            <Button size="sm" variant="ghost" disabled={busy} onClick={onToggle}>
              {row.enabled ? <><Pause size={14} /> {t("aiTasks.pause")}</> : <><Play size={14} /> {t("aiTasks.resume")}</>}
            </Button>
          )}
          <Button size="sm" variant="ghost" className="text-danger" disabled={busy || !!run} onClick={onDelete}>
            <Trash2 size={14} /> {t("common.delete")}
          </Button>
        </div>
      )}
    </li>
  );
}

export function DeleteTaskDialog({ task, busy, onClose, onDelete }: { task: AiTaskOut; busy: boolean; onClose: () => void; onDelete: () => void }) {
  return (
    <Modal onClose={onClose} title={t("aiTasks.deleteTitle", { name: task.name })} className="w-[420px]">
      <p className="mt-3 text-sm text-muted">{t("aiTasks.deleteNote")}</p>
      <div className="mt-4 flex justify-end gap-2">
        <Button variant="secondary" onClick={onClose}>{t("common.cancel")}</Button>
        <Button variant="danger" disabled={busy} onClick={onDelete}>
          {t("common.deleteConfirm")}
        </Button>
      </div>
    </Modal>
  );
}

export function PreviewDialog({ controller, run, databaseOnly = false, onClose }: {
  controller: AppController;
  run: AiTaskRunOut;
  /** M250: the task only adds to its database (the papers are shown as what would be added). */
  databaseOnly?: boolean;
  onClose: () => void;
}) {
  const store = controller.store;
  const counts = sourceCountsLine(run);
  return (
    <Modal onClose={onClose} title={t(databaseOnly ? "aiTasks.previewTitleDatabase" : "aiTasks.previewTitle")} className="w-[640px]">
      <div className="mt-3 space-y-3" data-testid="ai-task-preview">
        {run.status === "failed" ? (
          <p role="alert" className="rounded-lg bg-rose-500/10 px-3 py-2 text-sm text-danger">{runOutcome(run)}</p>
        ) : run.body ? (
          <div className="rounded-lg border border-line p-3">
            <MessageBody body={run.body} users={store.users} groups={store.groups} customEmoji={store.customEmoji} controller={controller} className="text-sm" />
          </div>
        ) : (
          <p className="text-sm text-muted">{t("aiTasks.outcome.previewEmpty")}</p>
        )}
        <p className="text-xs text-muted">
          {t("aiTasks.previewStats", { candidates: run.candidate_count, picked: run.picked_count })}
          {counts && ` · ${counts}`}
        </p>
        <p className="text-xs text-muted">
          {run.cost_usd != null ? t("aiTasks.previewCost", { cost: formatUsd(run.cost_usd) }) : t("aiTasks.previewNoCost")}
        </p>
      </div>
    </Modal>
  );
}

/**
 * 管理 → AI (M241, §15.14): 「メンバーも定期の仕事を作れる」 (PATCH /admin/workspace-settings). /ai/status's
 * `member_tasks` follows on this device at once (the server tells the others). Nothing on a server before M241 (the
 * field is missing) or for someone who cannot change the workspace's settings.
 */
export function MemberTasksSwitch({ controller }: { controller: AppController }) {
  const [on, setOn] = useState<boolean | null>(null);
  const [busy, setBusy] = useState(false);
  const allowed = controller.can("workspace.settings");

  useEffect(() => {
    const api = controller.api;
    if (!api || !allowed) return;
    let live = true;
    Promise.resolve().then(() => api.adminWorkspaceSettings()).then(
      (row) => { if (live) setOn(typeof row.ai_member_tasks_enabled === "boolean" ? row.ai_member_tasks_enabled : null); },
      () => { if (live) setOn(null); },
    );
    return () => { live = false; };
  }, [controller, allowed]);

  if (on === null) return null;

  const save = async (next: boolean) => {
    const api = controller.api;
    if (!api || busy) return;
    setOn(next);
    setBusy(true);
    try {
      const row = await api.adminUpdateWorkspaceSettings({ ai_member_tasks_enabled: next });
      setOn(row.ai_member_tasks_enabled ?? next);
      void controller.engine?.ai.loadStatus();
    } catch (error) {
      setOn(!next);
      controller.setError(describeAiError(error));
    } finally {
      setBusy(false);
    }
  };

  return (
    <label className="flex cursor-pointer items-center gap-3 rounded-xl border border-line px-3 py-2" data-testid="ai-member-tasks">
      <span className="min-w-0 flex-1 text-sm">
        {t("aiTasks.memberSwitch")}
        <span className="block text-xs text-muted">{t("aiTasks.memberSwitchNote")}</span>
      </span>
      <input type="checkbox" role="switch" aria-label={t("aiTasks.memberSwitch")} className="h-4 w-4 accent-[var(--accent)]" disabled={busy} checked={on} onChange={(e) => void save(e.target.checked)} />
    </label>
  );
}

const LANGUAGES: ReadonlyArray<{ value: TaskLanguage; key: "aiTasks.lang.ja" | "aiTasks.lang.en" | "aiTasks.lang.zh" }> = [
  { value: "ja", key: "aiTasks.lang.ja" },
  { value: "en", key: "aiTasks.lang.en" },
  { value: "zh-Hans", key: "aiTasks.lang.zh" },
];

/**
 * Where the form's task posts. 管理 → AI: one bot, the channel picked among those it may post to. A channel's details
 * (M241): the channel is fixed and the bot picked among the enabled ones (`agents`, /ai/status), or fixed when editing
 * (a task keeps its bot). `searchAnyBot`: the reader may turn web search on whatever the bot (an administrator).
 */
export type TaskTarget =
  | { kind: "admin"; agent: AiAgentOut }
  | { kind: "channel"; channelId: string; privateChannel: boolean; agents: readonly AiAgentPublic[]; searchAnyBot: boolean };

/** The bot choice that leaves it to the server (its default bot). */
const DEFAULT_BOT = "";

export function TaskEditor({ controller, routes, target, task, initial = null, busy, localTz, error, onClose, onSave }: {
  controller: AppController;
  routes: TaskRoutes;
  target: TaskTarget;
  task: AiTaskOut | null;
  /** M253 (docs/AI.md §15.17): a new task's first values (「関連研究」: adding only to the database on screen). */
  initial?: Partial<TaskDraft> | null;
  busy: boolean;
  localTz: string;
  /** Why the last save failed, shown in the form (the channel's list; the admin screen uses the app's error line). */
  error?: string | null;
  onClose: () => void;
  /** `agentId`: the bot picked for a new task in a channel (null: the server's default bot; always null for the admin's). */
  onSave: (draft: TaskDraft, agentId: string | null) => void;
}) {
  const adminAgent = target.kind === "admin" ? target.agent : null;
  const channels = useMemo(
    () =>
      adminAgent
        ? [...controller.store.channels.values()]
            .filter((c) => (c.type === "public" || (c.type === "private" && adminAgent.allow_private)) && !c.archived)
            .sort((a, b) => (a.name ?? "").localeCompare(b.name ?? ""))
        : [],
    [controller.store.channels, adminAgent],
  );
  // §15.14: a private channel offers only the bots allowed there; a new task starts on the default bot.
  const agents = target.kind === "channel" ? target.agents.filter((a) => !target.privateChannel || a.allow_private === true) : [];
  const [agentId, setAgentId] = useState<string>(
    () => (agents.find((a) => a.is_default === true) ?? (agents.length === 1 ? agents[0] : undefined))?.id ?? DEFAULT_BOT,
  );
  const [draft, setDraft] = useState<TaskDraft>(() => {
    if (task) return draftFromTask(task);
    return { ...emptyTaskDraft(localTz, target.kind === "channel" ? target.channelId : (channels[0]?.id ?? "")), ...initial };
  });
  const set = (patch: Partial<TaskDraft>) => setDraft((d) => ({ ...d, ...patch }));
  const problem = taskDraftProblem(draft);
  // M248: the databases I can edit (the tree), and the one set now.
  const hub = useWikiHub(controller);
  useEffect(() => {
    if (hub && !hub.hasTree) void hub.loadTree();
  }, [hub]);
  const databases = databaseChoices(hub?.pages.values() ?? [], task?.database_id ? { id: task.database_id, title: task.database_title ?? null } : null);
  // 2026-12-21 (docs/AI.md §15.18): a new task starts on the database the paper tasks I see fill (if I may edit it), adding
  // only there, as from 「関連研究」. Not when the form came with a database, nor once I have chosen myself. The list is a
  // hint: unread (an older server's 404, a network error) means no database chosen, as before.
  const databaseTouched = useRef(task !== null || initial?.databaseId !== undefined);
  const [seenTasks, setSeenTasks] = useState<AiTaskOut[] | null>(null);
  useEffect(() => {
    if (databaseTouched.current) return;
    let live = true;
    void Promise.resolve()
      .then(() => controller.api?.visibleAiTasks() ?? null)
      .then((list) => { if (live) setSeenTasks(list); }, () => {});
    return () => { live = false; };
  }, [controller]);
  const choiceIds = databases.map((d) => d.id).join(" ");
  useEffect(() => {
    if (databaseTouched.current || !seenTasks) return;
    const suggested = suggestedDatabase(seenTasks, databases);
    if (!suggested) return;
    databaseTouched.current = true;
    setDraft((d) => ({ ...d, ...relatedTaskStart(suggested, true), sources: { ...d.sources, jstage: false } }));
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `databases` is new each render; `choiceIds` is its content
  }, [seenTasks, choiceIds]);
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!problem) onSave(draft, target.kind === "channel" && !task && agentId !== DEFAULT_BOT ? agentId : null);
  };
  const setSource = (key: SourceKey, on: boolean) => set({ sources: { ...draft.sources, [key]: on } });
  const setVenue = (index: number, patch: Partial<VenueDraft>) => set({ venues: draft.venues.map((v, i) => (i === index ? { ...v, ...patch } : v)) });
  const setFeed = (index: number, patch: Partial<FeedDraft>) => set({ feeds: draft.feeds.map((f, i) => (i === index ? { ...f, ...patch } : f)) });
  const known = channels.some((c) => c.id === draft.channelId);

  // §15.14: in a channel, web search only with a bot an administrator let search (the default bot: when every bot may).
  const searches = (id: string): boolean => {
    if (target.kind !== "channel" || target.searchAnyBot) return true;
    if (id === DEFAULT_BOT) return agents.length > 0 && agents.every((a) => a.web_search === true);
    return agents.find((a) => a.id === id)?.web_search === true;
  };
  const botId = task ? task.agent_id : agentId;
  // Shown while it is on too (a task made before the bot lost it), so that it can be turned off.
  const offersWebSearch = searches(botId) || draft.sources.web_search;
  const pickBot = (id: string) => {
    setAgentId(id);
    if (!searches(id)) setSource("web_search", false);
  };
  const botName = (id: string) => agents.find((a) => a.id === id)?.name ?? t("aiTasks.botOff");

  return (
    <Modal onClose={onClose} title={task ? t("aiTasks.editTitle", { name: task.name }) : t("aiTasks.createTitle")} className="w-[640px]" growsDown>
      <form className="mt-4 space-y-4" onSubmit={submit}>
        <p className="text-xs text-muted">{t("aiTasks.kindNote")}</p>
        {target.kind === "channel" && <p className="text-xs text-muted">{t("aiTasks.privacy")}</p>}
        <div className="grid grid-cols-2 gap-3 max-md:grid-cols-1">
          <Field label={t("aiTasks.name")}>
            <Input value={draft.name} maxLength={80} required onChange={(e) => set({ name: e.target.value })} />
          </Field>
          {target.kind === "admin" ? (
            <Field label={t("aiTasks.channel")} hint={t("aiTasks.channelNote")}>
              <select className={SELECT} value={draft.channelId} onChange={(e) => set({ channelId: e.target.value })}>
                {!draft.channelId && <option value="">{t("aiTasks.pickChannel")}</option>}
                {!known && draft.channelId && <option value={draft.channelId}>{t("aiTasks.unknownChannel")}</option>}
                {channels.map((c) => <option key={c.id} value={c.id}>#{c.name}</option>)}
              </select>
            </Field>
          ) : task || agents.length <= 1 ? (
            <div className="space-y-1">
              <span className="text-xs font-medium text-muted">{t("aiTasks.bot")}</span>
              <p className="flex h-9 items-center gap-1.5 text-sm" data-testid="ai-task-bot">
                <Bot size={14} className="shrink-0 text-muted" />
                {task ? botName(task.agent_id) : agents[0] ? agents[0].name : t("aiTasks.defaultBot")}
              </p>
            </div>
          ) : (
            <Field label={t("aiTasks.bot")} hint={t("aiTasks.channelNote")}>
              <select className={SELECT} value={agentId} onChange={(e) => pickBot(e.target.value)}>
                {agentId === DEFAULT_BOT && <option value={DEFAULT_BOT}>{t("aiTasks.defaultBot")}</option>}
                {agents.map((a) => <option key={a.id} value={a.id}>{a.is_default ? t("aiTasks.defaultMark", { name: a.name }) : a.name}</option>)}
              </select>
            </Field>
          )}
        </div>

        <div className="space-y-1.5">
          <span className="text-xs font-medium text-muted">{t("aiTasks.schedule")}</span>
          <div role="radiogroup" aria-label={t("aiTasks.schedule")} className="flex w-full rounded-lg bg-panel-2 p-0.5 text-sm font-medium">
            {(["weekly", "daily"] as const).map((kind) => (
              <button
                key={kind}
                type="button"
                role="radio"
                aria-checked={draft.kind === kind}
                onClick={() => set({ kind })}
                className={cn("flex-1 rounded-md px-2.5 py-1.5 transition-colors", draft.kind === kind ? "bg-canvas text-ink shadow-sm" : "text-muted hover:text-ink")}
              >
                {kind === "weekly" ? t("recurring.everyWeek") : t("aiTasks.everyDay")}
              </button>
            ))}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {draft.kind === "weekly" && (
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
            <Input type="time" aria-label={t("recurring.time")} className="w-32" value={draft.time} onChange={(e) => set({ time: e.target.value })} />
          </div>
          {draft.tz !== localTz && <p className="text-xs text-muted">{t("recurring.zoneNote", { zone: draft.tz })}</p>}
        </div>

        <Field label={t("aiTasks.instructions")} hint={t("aiTasks.instructionsCount", { count: draft.instructions.length, max: TASK_INSTRUCTIONS_MAX })}>
          <Textarea rows={5} value={draft.instructions} className={cn(draft.instructions.length > TASK_INSTRUCTIONS_MAX && "border-danger")} placeholder={t("aiTasks.instructionsPlaceholder")} onChange={(e) => set({ instructions: e.target.value })} />
        </Field>
        <Field label={t("aiTasks.keywords")} hint={t("aiTasks.keywordsNote")}>
          <Textarea rows={3} value={draft.keywords} placeholder={t("aiTasks.keywordsPlaceholder")} onChange={(e) => set({ keywords: e.target.value })} />
        </Field>

        <fieldset className="space-y-2 rounded-lg border border-line p-3">
          <legend className="px-1 text-xs font-medium text-muted">{t("aiTasks.sources")}</legend>
          {SOURCE_KEYS.filter((key) => key !== "web_search" || offersWebSearch).map((key) => {
            // M250: J-STAGE's papers are never kept in a database: none for a task that only adds to one.
            const blocked = key === "jstage" && !draft.postToChannel;
            return (
              <label key={key} className={cn("flex items-start gap-2 text-sm", blocked && "opacity-60")}>
                <input type="checkbox" className="mt-0.5 h-4 w-4 accent-[var(--accent)]" disabled={blocked} checked={draft.sources[key] && !blocked} onChange={(e) => setSource(key, e.target.checked)} />
                <span>
                  {t(`aiTasks.source.${key}`)}
                  <span className="block text-xs text-muted">{blocked ? t("aiTasks.source.jstageDatabaseOnly") : t(`aiTasks.source.${key}Note`)}</span>
                </span>
              </label>
            );
          })}
          {draft.sources.arxiv && (
            <Field label={t("aiTasks.categories")} hint={t("aiTasks.categoriesNote")}>
              <Input value={draft.categories} placeholder="cs.CV eess.IV" onChange={(e) => set({ categories: e.target.value })} />
            </Field>
          )}
        </fieldset>

        <VenueList routes={routes} venues={draft.venues} onChange={(venues) => set({ venues })} setVenue={setVenue} />

        <fieldset className="space-y-2 rounded-lg border border-line p-3">
          <legend className="px-1 text-xs font-medium text-muted">{t("aiTasks.feeds")}</legend>
          <p className="text-xs text-muted">{t("aiTasks.feedsNote")}</p>
          {draft.feeds.map((feed, index) => (
            <div key={index} className="flex gap-2">
              <Input aria-label={t("aiTasks.feedUrl")} className="flex-[2]" value={feed.url} placeholder="https://" onChange={(e) => setFeed(index, { url: e.target.value })} />
              <Input aria-label={t("aiTasks.feedName")} className="flex-1" value={feed.name} placeholder={t("aiTasks.feedNamePlaceholder")} onChange={(e) => setFeed(index, { name: e.target.value })} />
              <Button type="button" size="sm" variant="ghost" aria-label={t("aiTasks.remove")} onClick={() => set({ feeds: draft.feeds.filter((_, i) => i !== index) })}><X size={14} /></Button>
            </div>
          ))}
          {draft.feeds.length < TASK_FEEDS_MAX && (
            <Button type="button" size="sm" variant="secondary" onClick={() => set({ feeds: [...draft.feeds, { url: "", name: "" }] })}><Plus size={14} /> {t("aiTasks.addFeed")}</Button>
          )}
        </fieldset>

        <div className="grid grid-cols-2 gap-3 max-md:grid-cols-1">
          <Field label={t("aiTasks.maxItems")}>
            <select className={SELECT} value={draft.maxItems} onChange={(e) => set({ maxItems: Number(e.target.value) })}>
              {Array.from({ length: 10 }, (_, i) => i + 1).map((n) => <option key={n} value={n}>{t("aiTasks.upTo", { count: n })}</option>)}
            </select>
          </Field>
          <Field label={t("aiTasks.language")}>
            <select className={SELECT} value={draft.language} onChange={(e) => set({ language: e.target.value as TaskLanguage })}>
              {LANGUAGES.map((l) => <option key={l.value} value={l.value}>{t(l.key)}</option>)}
            </select>
          </Field>
        </div>
        <Field label={t("aiTasks.database.label")}>
          <select className={SELECT} value={draft.databaseId} onChange={(e) => { databaseTouched.current = true; set(e.target.value ? { databaseId: e.target.value } : { databaseId: "", postToChannel: true }); }} data-testid="ai-task-database-select">
            <option value="">{t("aiTasks.database.none")}</option>
            {databases.map((d) => <option key={d.id} value={d.id}>{d.title}</option>)}
          </select>
          <span className="mt-1 block text-xs text-muted">{t("aiTasks.database.note")}</span>
        </Field>
        {draft.databaseId && (
          <label className="flex items-start gap-2 text-sm">
            <input
              type="checkbox"
              className="mt-0.5 h-4 w-4 accent-[var(--accent)]"
              checked={!draft.postToChannel}
              onChange={(e) => { databaseTouched.current = true; set(e.target.checked ? { postToChannel: false, sources: { ...draft.sources, jstage: false } } : { postToChannel: true }); }}
              data-testid="ai-task-database-only"
            />
            <span>
              {t("aiTasks.databaseOnly")}
              <span className="block text-xs text-muted">{t("aiTasks.databaseOnlyNote")}</span>
            </span>
          </label>
        )}
        {draft.postToChannel && (
          <label className="flex items-start gap-2 text-sm">
            <input type="checkbox" className="mt-0.5 h-4 w-4 accent-[var(--accent)]" checked={draft.postWhenEmpty} onChange={(e) => set({ postWhenEmpty: e.target.checked })} />
            <span>
              {t("aiTasks.postWhenEmpty")}
              <span className="block text-xs text-muted">{t("aiTasks.postWhenEmptyNote")}</span>
            </span>
          </label>
        )}
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" className="h-4 w-4 accent-[var(--accent)]" checked={draft.enabled} onChange={(e) => set({ enabled: e.target.checked })} />
          {t("admin.users.filter.active")}
        </label>
        {problem ? (
          <p className="text-xs text-danger" role="alert">{problem}</p>
        ) : error ? (
          <p className="text-xs text-danger" role="alert" data-testid="ai-task-save-error">{error}</p>
        ) : null}
        <div className="flex justify-end gap-2">
          <Button type="button" variant="secondary" size="sm" onClick={onClose}>{t("common.cancel")}</Button>
          <Button type="submit" size="sm" disabled={busy || !!problem}>{task ? t("common.save") : t("common.create")}</Button>
        </div>
      </form>
    </Modal>
  );
}

/** Watched journals / conferences: typed in, or found by name (OpenAlex) with their ISSN filled in. */
function VenueList({ routes, venues, onChange, setVenue }: {
  routes: TaskRoutes;
  venues: VenueDraft[];
  onChange: (venues: VenueDraft[]) => void;
  setVenue: (index: number, patch: Partial<VenueDraft>) => void;
}) {
  const [query, setQuery] = useState("");
  const [found, setFound] = useState<AiVenueOut[] | null>(null);
  const [searching, setSearching] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const lookup = async () => {
    const q = query.trim();
    if (q.length < 2) return;
    setSearching(true);
    setError(null);
    try {
      setFound(await routes.venues(q));
    } catch (err) {
      setFound(null);
      setError(describeAiError(err));
    } finally {
      setSearching(false);
    }
  };
  const add = (venue: VenueDraft) => {
    if (venues.length >= TASK_VENUES_MAX) return;
    onChange([...venues, venue]);
  };
  return (
    <fieldset className="space-y-2 rounded-lg border border-line p-3">
      <legend className="px-1 text-xs font-medium text-muted">{t("aiTasks.venues")}</legend>
      <p className="text-xs text-muted">{t("aiTasks.venuesNote")}</p>
      {venues.map((venue, index) => (
        <div key={index} className="flex gap-2">
          <Input aria-label={t("aiTasks.venueName")} className="flex-[2]" value={venue.name} onChange={(e) => setVenue(index, { name: e.target.value })} />
          <Input aria-label="ISSN" className="w-28" value={venue.issn} placeholder="1234-567X" onChange={(e) => setVenue(index, { issn: e.target.value })} />
          <Input aria-label={t("aiTasks.openalexId")} className="w-28" value={venue.openalex_id} placeholder="S123…" onChange={(e) => setVenue(index, { openalex_id: e.target.value })} />
          <Button type="button" size="sm" variant="ghost" aria-label={t("aiTasks.remove")} onClick={() => onChange(venues.filter((_, i) => i !== index))}><X size={14} /></Button>
        </div>
      ))}
      <div className="flex gap-2">
        <Input
          aria-label={t("aiTasks.venueSearch")}
          value={query}
          placeholder={t("aiTasks.venueSearchPlaceholder")}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); void lookup(); } }}
        />
        <Button type="button" size="sm" variant="secondary" disabled={searching || query.trim().length < 2} onClick={() => void lookup()}>
          {searching ? <Loader2 size={14} className="animate-spin" /> : <Search size={14} />} {t("aiTasks.venueLookup")}
        </Button>
        {venues.length < TASK_VENUES_MAX && (
          <Button type="button" size="sm" variant="ghost" onClick={() => add({ name: query.trim(), issn: "", openalex_id: "" })} disabled={!query.trim()}>
            <Plus size={14} /> {t("aiTasks.venueAddTyped")}
          </Button>
        )}
      </div>
      {error && <p className="text-xs text-danger">{error}</p>}
      {found && (
        <ul aria-label={t("aiTasks.venueResults")} className="divide-y divide-line rounded-lg border border-line text-sm">
          {found.map((v) => (
            <li key={v.openalex_id ?? v.name} className="flex items-center gap-2 px-2 py-1.5">
              <span className="min-w-0 flex-1">
                <span className="block truncate">{v.name}</span>
                <span className="block truncate text-xs text-muted">{[v.publisher, v.issn, v.type].filter(Boolean).join(" · ")}</span>
              </span>
              <Button type="button" size="sm" variant="secondary" onClick={() => { add({ name: v.name, issn: v.issn ?? "", openalex_id: v.openalex_id ?? "" }); setFound(null); setQuery(""); }}>
                <Plus size={14} /> {t("aiTasks.venueAdd")}
              </Button>
            </li>
          ))}
          {found.length === 0 && <li className="px-2 py-2 text-xs text-muted">{t("aiTasks.venueNone")}</li>}
        </ul>
      )}
    </fieldset>
  );
}
