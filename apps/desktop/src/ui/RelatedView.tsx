/**
 * M253 (docs/AI.md §15.17): 「関連研究」, the desktop's place for the papers the AI's paper tasks keep (§15.15, §15.16): the
 * databases those tasks fill that I can read (a tab each when there are several), shown as on their Docs page (views,
 * search, a row beside the table), and below it the tasks filling the one on screen with their channel's actions (try,
 * post or add now, edit, pause, delete). 「論文の仕事を追加」 asks for the channel first (a task's home: who sees and
 * manages it, its 見つけた times) and starts the form adding only to this database. My own tasks that fill no database I
 * can read come last, so that one can be given a database.
 */
import { ExternalLink, GraduationCap, Plus } from "lucide-react";
import { type FormEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";

import type { AiTaskOut } from "../api/ai";
import { ApiError } from "../api/errors";
import type { PageItem } from "../api/types";
import type { AppController } from "../state/app";
import { canAddChannelTask, databaseChoices, memberTaskCreateBody, relatedDatabases, relatedTaskStart, taskMakerLine, taskPatch } from "./aiTaskRules";
import { channelTaskRoutes, DeleteTaskDialog, PreviewDialog, TaskEditor, TaskRow, useTaskActions } from "./AiTasks";
import { localZone } from "./calendarDates";
import { BackButton } from "./compact";
import { DatabaseView } from "./DatabaseView";
import { DocPage } from "./DocPage";
import { DocsPaneContext, type DocsPaneHost, useWidth } from "./DocsPanes";
import { createPage, pageTitle, trashPage } from "./docsActions";
import { ShareDialog } from "./DocsDialogs";
import { useWikiHub } from "./DocsTree";
import { useStoreUpdates } from "./hooks";
import { Button, cn, Field, Modal } from "./primitives";
import { t } from "../i18n";

const SELECT = "h-9 w-full rounded-lg border border-line bg-canvas px-3 text-sm";

type Editing = { kind: "task"; task: AiTaskOut } | { kind: "new"; channelId: string };

export function RelatedView({ controller, compact }: { controller: AppController; compact: boolean }) {
  useStoreUpdates(controller);
  const hub = useWikiHub(controller);
  useEffect(() => {
    if (hub && !hub.hasTree) void hub.loadTree();
  }, [hub]);
  const [rows, setRows] = useState<AiTaskOut[] | "old" | "failed" | null>(null);
  const [chosen, setChosen] = useState<string | null>(null);
  const [areaRef, area] = useWidth<HTMLDivElement>();
  const [paneHost, setPaneHost] = useState<HTMLElement | null>(null);
  const paneContext = useMemo<DocsPaneHost>(() => ({ host: paneHost, area, reserved: 0 }), [paneHost, area]);
  const [picking, setPicking] = useState(false);
  const [editing, setEditing] = useState<Editing | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<AiTaskOut | null>(null);
  const [sharing, setSharing] = useState<Pick<PageItem, "id" | "title" | "icon"> | null>(null);
  const [trashing, setTrashing] = useState<PageItem | null>(null);
  const localTz = useMemo(() => localZone(), []);
  const routes = useMemo(() => channelTaskRoutes(controller), [controller]);
  const live = useRef(true);
  useEffect(() => {
    live.current = true;
    return () => { live.current = false; };
  }, []);

  const load = useCallback(async () => {
    const api = controller.api;
    if (!api) return;
    try {
      const list = await api.visibleAiTasks();
      if (live.current) setRows(list);
    } catch (error) {
      if (!live.current) return;
      setRows(error instanceof ApiError && error.status === 404 ? "old" : "failed");
    }
  }, [controller]);
  useEffect(() => {
    void load();
  }, [load]);

  const list = Array.isArray(rows) ? rows : null;
  const { following, preview, setPreview, result, setResult, busy, start, change } = useTaskActions(routes, list, load);
  const meId = controller.store.me?.id ?? controller.me?.id ?? null;
  const databases = useMemo(() => relatedDatabases(list ?? [], meId), [list, meId]);
  const current = databases.find((d) => d.id === chosen) ?? databases[0] ?? null;
  const tasks = current ? (list ?? []).filter((row) => row.database_id === current.id) : [];
  const others = (list ?? []).filter((row) => row.owner_id === meId && row.database_title == null);

  const status = controller.store.aiStatus;
  const agents = status?.agents ?? [];
  const aiAdmin = controller.can("ai.manage");
  // The administrator's switch is off (AI itself works): members may only pause and delete theirs (§15.14).
  const switchedOff = !aiAdmin && status?.available === true && status.member_tasks === false;
  const homes = [...controller.store.channels.values()]
    .filter((channel) => canAddChannelTask(channel, { isGuest: controller.isGuest, isAdmin: controller.isAdmin }, status))
    .sort((a, b) => (a.name ?? "").localeCompare(b.name ?? ""));
  const editable = !!current && databaseChoices(hub?.pages.values() ?? [], null).some((d) => d.id === current.id);
  const channelName = (id: string): string | null => {
    const channel = controller.store.channels.get(id);
    return channel?.name ? `#${channel.name}` : null;
  };
  const show = (error: string | null) => {
    if (error) setResult({ ok: false, text: error });
  };
  const confirmTrash = async (page: PageItem) => {
    setTrashing(null);
    if (await trashPage(controller, page.id)) controller.setNotice(t("docs.trashed", { title: pageTitle(page, t("docs.untitled")) }));
  };
  // A row's page with 「子ページを追加」: the new page opens in Docs to be written.
  const addChild = async (parentId: string) => {
    const page = await createPage(controller, { parentId, access: "workspace" });
    if (page) controller.requestOpenPage(page.id);
  };

  const taskRows = (shown: AiTaskOut[], label: string) => (
    <ul aria-label={label} className="divide-y divide-line rounded-lg border border-line">
      {shown.map((row) => (
        <TaskRow
          key={row.id}
          row={row}
          run={following[row.id]}
          busy={busy}
          localTz={localTz}
          place={channelName(row.channel_id)}
          maker={taskMakerLine(row, controller.store.users)}
          actions={row.can_manage !== true ? "none" : switchedOff ? "limited" : "all"}
          onStart={(isPreview) => void start(row, isPreview)}
          onEdit={() => { setSaveError(null); setEditing({ kind: "task", task: row }); }}
          onToggle={() => void change(() => routes.update(row.id, { enabled: !row.enabled }), row.enabled ? t("workflow.pausedNotice") : t("workflow.resumedNotice")).then(show)}
          onDelete={() => setDeleting(row)}
        />
      ))}
    </ul>
  );

  const editingChannel = editing ? controller.store.channels.get(editing.kind === "task" ? editing.task.channel_id : editing.channelId) : undefined;

  return (
    <div className="flex min-h-0 flex-1 flex-col" data-related-page>
      <header className="flex h-[52px] shrink-0 items-center gap-2 border-b border-line px-4 max-md:px-2">
        <BackButton />
        <span className="text-muted max-md:hidden"><GraduationCap size={18} /></span>
        <strong className="text-[15px]">{t("nav.related")}</strong>
        {current && (
          <Button size="sm" variant="ghost" className="ml-auto" onClick={() => controller.requestOpenPage(current.id)}>
            <ExternalLink size={14} /> {t("related.openInDocs")}
          </Button>
        )}
      </header>
      {/* A row opens in a pane beside the scrolling list (full height, resizable, over the list when it would be cramped),
          as on the database's Docs page (MOBILE_UI.md §34.4): inside the scroll it scrolled away with the list. */}
      <DocsPaneContext.Provider value={paneContext}>
      <div ref={areaRef} className="relative flex min-h-0 flex-1" data-page-area="">
      <div data-scroll-memory className="min-h-0 min-w-0 flex-1 overflow-y-auto px-4 py-4 max-md:px-3">
        <div className="mx-auto max-w-6xl space-y-4">
          {rows === null ? (
            <p className="text-sm text-muted">{t("common.loading")}</p>
          ) : rows === "old" ? (
            <p className="text-sm text-muted">{t("errors.serverTooOld", { feature: t("nav.related") })}</p>
          ) : rows === "failed" ? (
            <p role="alert" className="text-sm text-danger">{t("related.loadFailed")}</p>
          ) : (
            <>
              {current ? (
                <section aria-label={current.title} className="space-y-3">
                  {databases.length > 1 ? (
                    <div role="tablist" aria-label={t("related.databases")} className="flex flex-wrap gap-1 border-b border-line">
                      {databases.map((entry) => (
                        <button
                          key={entry.id}
                          type="button"
                          role="tab"
                          aria-selected={entry.id === current.id}
                          className={cn(
                            "-mb-px border-b-2 px-3 py-1.5 text-sm",
                            entry.id === current.id ? "border-accent font-medium text-ink" : "border-transparent text-muted hover:text-ink",
                          )}
                          onClick={() => setChosen(entry.id)}
                        >
                          {entry.title}
                        </button>
                      ))}
                    </div>
                  ) : (
                    <h2 className="text-base font-semibold">{current.title}</h2>
                  )}
                  <DatabaseView
                    key={current.id}
                    controller={controller}
                    databaseId={current.id}
                    compact={compact}
                    onOpenRowPage={(rowId) => controller.requestOpenPage(rowId)}
                    renderPeek={(rowId, close, actions) => (
                      <DocPage
                        key={rowId}
                        controller={controller}
                        pageId={rowId}
                        onOpenPage={(id) => controller.requestOpenPage(id)}
                        onShare={setSharing}
                        onTrash={setTrashing}
                        onAddChild={(parentId) => void addChild(parentId)}
                        embedded
                        onClosed={close}
                        trailing={actions}
                      />
                    )}
                  />
                </section>
              ) : (
                <p className="text-sm text-muted" data-testid="related-empty">{t("related.empty")}</p>
              )}
              <section aria-label={t("related.tasksTitle")} className="space-y-2" data-testid="related-tasks">
                <div className="flex items-center justify-between gap-2">
                  <h3 className="text-xs font-semibold text-muted">{current ? t("related.tasksTitle") : t("aiTasks.channelTitle")}</h3>
                  {homes.length > 0 && (
                    <Button size="sm" variant="secondary" disabled={busy} onClick={() => { setSaveError(null); setPicking(true); }}>
                      <Plus size={14} /> {t("related.add")}
                    </Button>
                  )}
                </div>
                {tasks.length > 0 ? taskRows(tasks, t("related.tasksTitle")) : current && <p className="text-sm text-muted">{t("related.noTasks")}</p>}
                {others.length > 0 && (
                  <div className="space-y-2 pt-2">
                    <h3 className="text-xs font-semibold text-muted">{t("related.otherTasks")}</h3>
                    {taskRows(others, t("related.otherTasks"))}
                  </div>
                )}
                {result && (
                  <p role={result.ok ? "status" : "alert"} className={cn("text-xs", result.ok ? "text-muted" : "text-danger")}>{result.text}</p>
                )}
              </section>
            </>
          )}
        </div>
      </div>
      <div ref={setPaneHost} className="contents" data-docs-pane-host="" />
      </div>
      </DocsPaneContext.Provider>
      {picking && (
        <PickChannelDialog
          channels={homes.map((channel) => ({ id: channel.id, name: channel.name ?? "" }))}
          first={(list ?? []).filter((row) => row.owner_id === meId).map((row) => row.channel_id).find((id) => homes.some((c) => c.id === id)) ?? null}
          onClose={() => setPicking(false)}
          onPick={(channelId) => { setPicking(false); setEditing({ kind: "new", channelId }); }}
        />
      )}
      {editing && (
        <TaskEditor
          controller={controller}
          routes={routes}
          target={{ kind: "channel", channelId: editing.kind === "task" ? editing.task.channel_id : editing.channelId, privateChannel: editingChannel?.type === "private", agents, searchAnyBot: aiAdmin }}
          task={editing.kind === "task" ? editing.task : null}
          initial={editing.kind === "new" && current ? relatedTaskStart(current.id, editable) : null}
          busy={busy}
          localTz={localTz}
          error={saveError}
          onClose={() => setEditing(null)}
          onSave={(draft, agentId) => {
            const target = editing;
            setSaveError(null);
            void change(async () => {
              if (target.kind === "new") await controller.api!.createChannelAiTask(target.channelId, memberTaskCreateBody(draft, agentId));
              else {
                const patch = taskPatch(target.task, draft);
                if (Object.keys(patch).length > 0) await routes.update(target.task.id, patch);
              }
            }, t("aiTasks.saved")).then((error) => {
              if (error) setSaveError(error);
              else setEditing(null);
            });
          }}
        />
      )}
      {deleting && (
        <DeleteTaskDialog
          task={deleting}
          busy={busy}
          onClose={() => setDeleting(null)}
          onDelete={() => { const target = deleting; void change(() => routes.remove(target.id), t("common.deleted")).then((error) => { show(error); setDeleting(null); }); }}
        />
      )}
      {preview && (
        <PreviewDialog
          controller={controller}
          run={preview}
          databaseOnly={list?.find((row) => row.id === preview.task_id)?.post_to_channel === false}
          onClose={() => setPreview(null)}
        />
      )}
      {sharing && <ShareDialog controller={controller} page={sharing} onClose={() => setSharing(null)} />}
      {trashing && (
        <Modal title={t("docs.trashConfirm.title")} description={t("docs.trashConfirm.text", { title: pageTitle(trashing, t("docs.untitled")) })} onClose={() => setTrashing(null)}>
          <div className="mt-4 flex justify-end gap-2">
            <Button variant="secondary" onClick={() => setTrashing(null)}>{t("common.cancel")}</Button>
            <Button variant="danger" onClick={() => void confirmTrash(trashing)}>{t("canvas.moveToTrash")}</Button>
          </div>
        </Modal>
      )}
    </div>
  );
}

/** 「論文の仕事を追加」's first step: the channel the task lives in (my last task's, else the first by name). */
function PickChannelDialog({ channels, first, onClose, onPick }: {
  channels: { id: string; name: string }[];
  first: string | null;
  onClose: () => void;
  onPick: (channelId: string) => void;
}) {
  const [channelId, setChannelId] = useState(first ?? channels[0]?.id ?? "");
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (channelId) onPick(channelId);
  };
  return (
    <Modal title={t("related.pickTitle")} description={t("related.pickText")} onClose={onClose}>
      <form className="mt-4 space-y-4" onSubmit={submit}>
        <Field label={t("related.pickChannel")}>
          <select className={SELECT} value={channelId} onChange={(e) => setChannelId(e.target.value)} aria-label={t("related.pickChannel")}>
            {channels.map((channel) => <option key={channel.id} value={channel.id}>{`#${channel.name}`}</option>)}
          </select>
        </Field>
        <div className="flex justify-end gap-2">
          <Button type="button" variant="secondary" onClick={onClose}>{t("common.cancel")}</Button>
          <Button type="submit" disabled={!channelId}>{t("related.next")}</Button>
        </div>
      </form>
    </Modal>
  );
}
