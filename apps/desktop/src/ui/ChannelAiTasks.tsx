/**
 * M241 (docs/AI.md §15.14): a channel's 「AI の定期のしごと」 in its details. Everyone who reads the channel sees the tasks
 * posting to it (the administrators' too): name, bot, schedule, next run, who made it, the last result. Its maker, the
 * channel's owners and administrators (`can_manage`) try it, post now, edit, pause / resume and delete it; members who
 * may post here add one with the admin screen's form, the bot picked instead of the channel. Nothing at all on a server
 * before M241, or when there is no task and the reader cannot add one.
 */
import { Plus } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import type { AiTaskOut } from "../api/ai";
import { ApiError } from "../api/errors";
import type { AppController } from "../state/app";
import type { ChannelState } from "../sync/types";
import { canAddChannelTask, memberTaskCreateBody, taskMakerLine, taskPatch } from "./aiTaskRules";
import { channelTaskRoutes, DeleteTaskDialog, PreviewDialog, TaskEditor, TaskRow, useTaskActions } from "./AiTasks";
import { localZone } from "./calendarDates";
import { Button, cn } from "./primitives";
import { t } from "../i18n";

export function ChannelAiTasks({ controller, channel }: { controller: AppController; channel: ChannelState }) {
  const status = controller.store.aiStatus;
  const [rows, setRows] = useState<AiTaskOut[] | "hidden" | "failed" | null>(null);
  const [editing, setEditing] = useState<AiTaskOut | "new" | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<AiTaskOut | null>(null);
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
      const list = await api.channelAiTasks(channel.id);
      if (live.current) setRows(list);
    } catch (error) {
      if (!live.current) return;
      // A server before M241 has no such route (and a channel I cannot read answers 404 too): no section at all.
      if (error instanceof ApiError && error.status === 404) setRows("hidden");
      else setRows("failed");
    }
  }, [controller, channel.id]);

  useEffect(() => {
    void load();
  }, [load]);

  const list = Array.isArray(rows) ? rows : null;
  const { following, preview, setPreview, result, setResult, busy, start, change } = useTaskActions(routes, list, load);

  const canAdd = canAddChannelTask(channel, { isGuest: controller.isGuest, isAdmin: controller.isAdmin }, status);
  const aiAdmin = controller.can("ai.manage");
  // The administrator's switch is off (AI itself works): members may only pause and delete theirs (§15.14).
  const switchedOff = !aiAdmin && status?.available === true && status.member_tasks === false;
  const manages = list?.some((row) => row.can_manage === true) ?? false;

  if (rows === null || rows === "hidden") return null;
  if (list && list.length === 0 && !canAdd) return null;

  const agents = status?.agents ?? [];
  const botName = (id: string): string | null => (status ? (agents.find((a) => a.id === id)?.name ?? t("aiTasks.botOff")) : null);
  const show = (error: string | null) => {
    if (error) setResult({ ok: false, text: error });
  };

  return (
    <section aria-label={t("aiTasks.channelTitle")} data-testid="channel-ai-tasks">
      <div className="mb-2 flex items-center justify-between gap-2">
        <h3 className="text-xs font-semibold text-muted">{t("aiTasks.channelTitle")}</h3>
        {canAdd && (
          <Button size="sm" variant="secondary" aria-label={t("aiTasks.createTitle")} disabled={busy} onClick={() => { setSaveError(null); setEditing("new"); }}>
            <Plus size={14} /> {t("common.add")}
          </Button>
        )}
      </div>
      {rows === "failed" ? (
        <p className="py-1 text-sm text-danger">{t("common.loadFailed")}</p>
      ) : list && list.length === 0 ? (
        <p className="py-1 text-sm text-muted">{t("aiTasks.channelIntro")}</p>
      ) : (
        <ul aria-label={t("aiTasks.list")} className="divide-y divide-line rounded-lg border border-line">
          {list?.map((row) => (
            <TaskRow
              key={row.id}
              row={row}
              run={following[row.id]}
              busy={busy}
              localTz={localTz}
              place={botName(row.agent_id)}
              maker={taskMakerLine(row, controller.store.users)}
              actions={row.can_manage !== true ? "none" : switchedOff ? "limited" : "all"}
              onStart={(isPreview) => void start(row, isPreview)}
              onEdit={() => { setSaveError(null); setEditing(row); }}
              onToggle={() => void change(() => routes.update(row.id, { enabled: !row.enabled }), row.enabled ? t("workflow.pausedNotice") : t("workflow.resumedNotice")).then(show)}
              onDelete={() => setDeleting(row)}
            />
          ))}
        </ul>
      )}
      {manages && <p className="mt-2 text-xs text-muted">{switchedOff ? t("aiTasks.membersOff") : t("aiTasks.costNote")}</p>}
      {result && (
        <p role={result.ok ? "status" : "alert"} className={cn("mt-2 text-xs", result.ok ? "text-muted" : "text-danger")}>{result.text}</p>
      )}
      {editing && (
        <TaskEditor
          controller={controller}
          routes={routes}
          target={{ kind: "channel", channelId: channel.id, privateChannel: channel.type === "private", agents, searchAnyBot: aiAdmin }}
          task={editing === "new" ? null : editing}
          busy={busy}
          localTz={localTz}
          error={saveError}
          onClose={() => setEditing(null)}
          onSave={(draft, agentId) => {
            const task = editing;
            setSaveError(null);
            void change(async () => {
              if (task === "new") await controller.api!.createChannelAiTask(channel.id, memberTaskCreateBody(draft, agentId));
              else if (task) {
                const patch = taskPatch(task, draft);
                if (Object.keys(patch).length > 0) await routes.update(task.id, patch);
              }
            }, t("aiTasks.saved")).then((error) => {
              // The form stays open with the server's reason (the private channel's bot, the 3 each, …).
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
          databaseOnly={list?.find((r) => r.id === preview.task_id)?.post_to_channel === false}
          onClose={() => setPreview(null)}
        />
      )}
    </section>
  );
}
