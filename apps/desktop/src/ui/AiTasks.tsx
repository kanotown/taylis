/**
 * M196 (docs/AI.md §15): 管理 →「AI」→ a bot's 「定期のしごと」 (scheduled tasks; for now the paper digest): the list
 * (schedule, channel, next and last run with its cost or error), the create / edit form (channel, schedule, the lab's
 * interests, search phrases, sources, watched journals with an OpenAlex lookup, journal feeds, count, language,
 * posting when nothing is new), 止める・再開, 削除, 「今すぐ試す」 (the would-be post, nothing posted; the call counts
 * against the budget) and 「今すぐ投稿」. A run the server carries out is followed by asking for it every few seconds.
 */
import { CalendarClock, FlaskConical, Loader2, Pause, Pencil, Play, Plus, Search, Send, Trash2, X } from "lucide-react";
import { type FormEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";

import type { AiAgentOut, AiTaskOut, AiTaskRunOut, AiVenueOut } from "../api/ai";
import { describeAiError } from "../api/ai";
import { ApiError } from "../api/errors";
import type { AppController } from "../state/app";
import { formatUsd } from "./aiFormat";
import {
  draftFromTask,
  emptyTaskDraft,
  type FeedDraft,
  lastRunLine,
  runFinished,
  runOutcome,
  SOURCE_KEYS,
  type SourceKey,
  sourceCountsLine,
  TASK_FEEDS_MAX,
  TASK_INSTRUCTIONS_MAX,
  TASK_VENUES_MAX,
  taskCreateBody,
  type TaskDraft,
  taskDraftProblem,
  type TaskLanguage,
  taskPatch,
  taskScheduleLabel,
  type VenueDraft,
} from "./aiTaskRules";
import { localZone } from "./calendarDates";
import { MessageBody } from "./MessageBody";
import { Badge, Button, cn, Field, Input, Modal, Textarea } from "./primitives";
import { shortDateTime } from "./recurring";
import { t, weekdayName } from "../i18n";

const SELECT = "h-9 w-full rounded-lg border border-line bg-canvas px-3 text-sm";

/** How often a run under way is asked for (tests set it to 0). */
export const taskPolling = { intervalMs: 2000 };

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

/** Asks for a run until it has ended (or `alive()` turns false); returns the last state seen. */
async function follow(controller: AppController, run: AiTaskRunOut, alive: () => boolean): Promise<AiTaskRunOut> {
  let current = run;
  while (!runFinished(current) && alive()) {
    await sleep(taskPolling.intervalMs);
    if (!alive()) break;
    try {
      current = await controller.api!.adminAiTaskRun(current.id);
    } catch {
      // A failed read (network): try again on the next turn.
    }
  }
  return current;
}

export function AiTasksDialog({ controller, agent, onClose }: { controller: AppController; agent: AiAgentOut; onClose: () => void }) {
  const [rows, setRows] = useState<AiTaskOut[] | "old" | null>(null);
  const [editing, setEditing] = useState<AiTaskOut | "new" | null>(null);
  const [deleting, setDeleting] = useState<AiTaskOut | null>(null);
  const [busy, setBusy] = useState(false);
  // The runs this screen follows (by task) and the preview to show.
  const [following, setFollowing] = useState<Record<string, AiTaskRunOut>>({});
  const [preview, setPreview] = useState<AiTaskRunOut | null>(null);
  const [result, setResult] = useState<{ ok: boolean; text: string } | null>(null);
  // Following stops when the dialog closes.
  const mounted = useRef(true);
  const localTz = useMemo(() => localZone(), []);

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
    mounted.current = true;
    void load();
    return () => { mounted.current = false; };
  }, [load]);

  const watch = useCallback(
    async (run: AiTaskRunOut, isPreview: boolean) => {
      setFollowing((all) => ({ ...all, [run.task_id]: run }));
      const done = await follow(controller, run, () => mounted.current);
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
    [controller, load],
  );

  // A run under way when the list arrives (started elsewhere, or before the dialog was reopened) is followed too.
  useEffect(() => {
    if (!Array.isArray(rows)) return;
    for (const row of rows) {
      if (row.open_run_id && !following[row.id]) {
        void controller.api!.adminAiTaskRun(row.open_run_id).then((run) => {
          if (!runFinished(run)) void watch(run, run.trigger === "preview");
        }, () => {});
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rows]);

  const start = async (task: AiTaskOut, isPreview: boolean) => {
    setResult(null);
    try {
      const run = await controller.api!.adminStartAiTaskRun(task.id, isPreview);
      void watch(run, isPreview);
    } catch (error) {
      setResult({ ok: false, text: describeAiError(error) });
    }
  };

  const change = async (work: () => Promise<unknown>, done?: string): Promise<boolean> => {
    setBusy(true);
    setResult(null);
    try {
      await work();
      await load();
      if (done) setResult({ ok: true, text: done });
      return true;
    } catch (error) {
      controller.setError(describeAiError(error));
      return false;
    } finally {
      setBusy(false);
    }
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
              {rows.map((row) => {
                const run = following[row.id];
                const last = lastRunLine(row);
                return (
                  <li key={row.id} className={cn("space-y-1.5 px-3 py-2.5 text-sm", !row.enabled && "opacity-70")} data-testid="ai-task-row">
                    <div className="flex flex-wrap items-center gap-2">
                      <CalendarClock size={14} className="shrink-0 text-muted" />
                      <span className="min-w-0 truncate font-medium">{row.name}</span>
                      <span className="text-xs text-muted">#{channelName(row.channel_id)}</span>
                      {!row.enabled && <Badge>{t("workflow.paused")}</Badge>}
                    </div>
                    <div className="text-xs text-muted">
                      {taskScheduleLabel(row, localTz)}
                      {row.enabled && ` · ${t("aiTasks.next", { when: shortDateTime(row.next_run_at) })}`}
                      {` · ${t("aiTasks.upTo", { count: row.max_items })}`}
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
                    <div className="flex flex-wrap gap-1">
                      <Button size="sm" variant="secondary" disabled={busy || !!run} onClick={() => void start(row, true)}>
                        <FlaskConical size={14} /> {t("aiTasks.preview")}
                      </Button>
                      <Button size="sm" variant="secondary" disabled={busy || !!run} onClick={() => void start(row, false)}>
                        <Send size={14} /> {t("aiTasks.runNow")}
                      </Button>
                      <Button size="sm" variant="ghost" disabled={busy} onClick={() => setEditing(row)}>
                        <Pencil size={14} /> {t("canvas.edit")}
                      </Button>
                      <Button size="sm" variant="ghost" disabled={busy} onClick={() => void change(() => controller.api!.adminUpdateAiTask(row.id, { enabled: !row.enabled }))}>
                        {row.enabled ? <><Pause size={14} /> {t("aiTasks.pause")}</> : <><Play size={14} /> {t("aiTasks.resume")}</>}
                      </Button>
                      <Button size="sm" variant="ghost" className="text-danger" disabled={busy || !!run} onClick={() => setDeleting(row)}>
                        <Trash2 size={14} /> {t("common.delete")}
                      </Button>
                    </div>
                  </li>
                );
              })}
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
          agent={agent}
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
                if (Object.keys(patch).length > 0) await controller.api!.adminUpdateAiTask(task.id, patch);
              }
            }, t("aiTasks.saved")).then((ok) => { if (ok) setEditing(null); });
          }}
        />
      )}
      {deleting && (
        <Modal onClose={() => setDeleting(null)} title={t("aiTasks.deleteTitle", { name: deleting.name })} className="w-[420px]">
          <p className="mt-3 text-sm text-muted">{t("aiTasks.deleteNote")}</p>
          <div className="mt-4 flex justify-end gap-2">
            <Button variant="secondary" onClick={() => setDeleting(null)}>{t("common.cancel")}</Button>
            <Button variant="danger" disabled={busy} onClick={() => { const target = deleting; void change(() => controller.api!.adminDeleteAiTask(target.id)).then(() => setDeleting(null)); }}>
              {t("common.deleteConfirm")}
            </Button>
          </div>
        </Modal>
      )}
      {preview && <PreviewDialog controller={controller} run={preview} onClose={() => setPreview(null)} />}
    </Modal>
  );
}

function PreviewDialog({ controller, run, onClose }: { controller: AppController; run: AiTaskRunOut; onClose: () => void }) {
  const store = controller.store;
  const counts = sourceCountsLine(run);
  return (
    <Modal onClose={onClose} title={t("aiTasks.previewTitle")} className="w-[640px]">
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

const LANGUAGES: ReadonlyArray<{ value: TaskLanguage; key: "aiTasks.lang.ja" | "aiTasks.lang.en" | "aiTasks.lang.zh" }> = [
  { value: "ja", key: "aiTasks.lang.ja" },
  { value: "en", key: "aiTasks.lang.en" },
  { value: "zh-Hans", key: "aiTasks.lang.zh" },
];

function TaskEditor({ controller, agent, task, busy, localTz, onClose, onSave }: {
  controller: AppController;
  agent: AiAgentOut;
  task: AiTaskOut | null;
  busy: boolean;
  localTz: string;
  onClose: () => void;
  onSave: (draft: TaskDraft) => void;
}) {
  const channels = useMemo(
    () =>
      [...controller.store.channels.values()]
        .filter((c) => (c.type === "public" || (c.type === "private" && agent.allow_private)) && !c.archived)
        .sort((a, b) => (a.name ?? "").localeCompare(b.name ?? "")),
    [controller.store.channels, agent.allow_private],
  );
  const [draft, setDraft] = useState<TaskDraft>(() => (task ? draftFromTask(task) : emptyTaskDraft(localTz, channels[0]?.id ?? "")));
  const set = (patch: Partial<TaskDraft>) => setDraft((d) => ({ ...d, ...patch }));
  const problem = taskDraftProblem(draft);
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!problem) onSave(draft);
  };
  const setSource = (key: SourceKey, on: boolean) => set({ sources: { ...draft.sources, [key]: on } });
  const setVenue = (index: number, patch: Partial<VenueDraft>) => set({ venues: draft.venues.map((v, i) => (i === index ? { ...v, ...patch } : v)) });
  const setFeed = (index: number, patch: Partial<FeedDraft>) => set({ feeds: draft.feeds.map((f, i) => (i === index ? { ...f, ...patch } : f)) });
  const known = channels.some((c) => c.id === draft.channelId);

  return (
    <Modal onClose={onClose} title={task ? t("aiTasks.editTitle", { name: task.name }) : t("aiTasks.createTitle")} className="w-[640px]" growsDown>
      <form className="mt-4 space-y-4" onSubmit={submit}>
        <p className="text-xs text-muted">{t("aiTasks.kindNote")}</p>
        <div className="grid grid-cols-2 gap-3 max-md:grid-cols-1">
          <Field label={t("aiTasks.name")}>
            <Input value={draft.name} maxLength={80} required onChange={(e) => set({ name: e.target.value })} />
          </Field>
          <Field label={t("aiTasks.channel")} hint={t("aiTasks.channelNote")}>
            <select className={SELECT} value={draft.channelId} onChange={(e) => set({ channelId: e.target.value })}>
              {!draft.channelId && <option value="">{t("aiTasks.pickChannel")}</option>}
              {!known && draft.channelId && <option value={draft.channelId}>{t("aiTasks.unknownChannel")}</option>}
              {channels.map((c) => <option key={c.id} value={c.id}>#{c.name}</option>)}
            </select>
          </Field>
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
          {SOURCE_KEYS.map((key) => (
            <label key={key} className="flex items-start gap-2 text-sm">
              <input type="checkbox" className="mt-0.5 h-4 w-4 accent-[var(--accent)]" checked={draft.sources[key]} onChange={(e) => setSource(key, e.target.checked)} />
              <span>
                {t(`aiTasks.source.${key}`)}
                <span className="block text-xs text-muted">{t(`aiTasks.source.${key}Note`)}</span>
              </span>
            </label>
          ))}
          {draft.sources.arxiv && (
            <Field label={t("aiTasks.categories")} hint={t("aiTasks.categoriesNote")}>
              <Input value={draft.categories} placeholder="cs.CV eess.IV" onChange={(e) => set({ categories: e.target.value })} />
            </Field>
          )}
        </fieldset>

        <VenueList controller={controller} venues={draft.venues} onChange={(venues) => set({ venues })} setVenue={setVenue} />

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
        <label className="flex items-start gap-2 text-sm">
          <input type="checkbox" className="mt-0.5 h-4 w-4 accent-[var(--accent)]" checked={draft.postWhenEmpty} onChange={(e) => set({ postWhenEmpty: e.target.checked })} />
          <span>
            {t("aiTasks.postWhenEmpty")}
            <span className="block text-xs text-muted">{t("aiTasks.postWhenEmptyNote")}</span>
          </span>
        </label>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" className="h-4 w-4 accent-[var(--accent)]" checked={draft.enabled} onChange={(e) => set({ enabled: e.target.checked })} />
          {t("admin.users.filter.active")}
        </label>
        {problem && <p className="text-xs text-danger" role="alert">{problem}</p>}
        <div className="flex justify-end gap-2">
          <Button type="button" variant="secondary" size="sm" onClick={onClose}>{t("common.cancel")}</Button>
          <Button type="submit" size="sm" disabled={busy || !!problem}>{task ? t("common.save") : t("common.create")}</Button>
        </div>
      </form>
    </Modal>
  );
}

/** Watched journals / conferences: typed in, or found by name (OpenAlex) with their ISSN filled in. */
function VenueList({ controller, venues, onChange, setVenue }: {
  controller: AppController;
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
      setFound(await controller.api!.adminAiVenues(q));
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
