/**
 * M213 (docs/NOTION_SYNC.md N13): 管理 → ドキュメント → 「Notion から同期」. The token of the Notion integration (entered,
 * checked and deleted like the API keys of 管理 → AI, through /admin/ai/keys/notion; the screen only ever sees its last
 * 4 characters), where the synced pages go and their first sharing, the schedule, 「今すぐ同期」, and the reports of the
 * runs (counts and what was added, overwritten, left because it was edited in Taylis, gone from Notion or not read).
 * N14: a page left because it was edited in Taylis can be overwritten with Notion's content (the edit stays in its
 * history). iOS / Android have no admin screens (as for the rest of 管理).
 * M220 (NOTION_SYNC.md §4.9): under a run's report, 「取り込めなかったもの」 — what the Docs could not hold, by kind, with
 * counts and the pages that have the most (each opens in Notion).
 */
import { AlertTriangle, CheckCircle2, CloudDownload, RefreshCw } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";

import { errorMessageFor, isMissingRoute } from "../api/errors";
import type { NotionSyncDroppedOut, NotionSyncIn, NotionSyncItemOut, NotionSyncOut, NotionSyncRunOut, PageItem } from "../api/types";
import type { ProviderKeyOut } from "../api/ai";
import { intlLocale, type MessageKey, t } from "../i18n";
import { openExternalLink } from "../platform/external";
import type { AppController } from "../state/app";
import { KeyRow, type KeyService } from "./AiKeys";
import { Badge, Button, cn, Field, Input, Modal } from "./primitives";

const SELECT = "h-9 w-full rounded-lg border border-line bg-canvas px-3 text-sm";
/** While a run is under way the screen reads the state again this often. */
export const POLL_MS = 3000;
/** Items of a report shown before 「さらに n 件」. */
const ITEMS_SHOWN = 100;
/** M220: kinds of 「取り込めなかったもの」 shown before 「さらに n 種類」, and example pages per kind. */
const DROPPED_SHOWN = 12;
const EXAMPLES_SHOWN = 3;

export const NOTION_TOKEN: KeyService = {
  value: "notion",
  label: "notionSync.token",
  use: "notionSync.tokenUse",
  url: "https://www.notion.so/profile/integrations",
  placeholder: "ntn_…",
  texts: {
    input: "notionSync.tokenInput",
    saved: "notionSync.tokenSaved",
    deleteTitle: "notionSync.tokenDeleteTitle",
    deleteNote: "notionSync.tokenDeleteNote",
    getKey: "notionSync.getToken",
  },
};

type ScheduleKind = "daily" | "hourly" | "off";
type RootAccess = "workspace-edit" | "workspace-view" | "private";
interface Draft {
  parent: string; // "" = the top level
  access: RootAccess;
  kind: ScheduleKind;
  time: string;
}

function draftOf(state: NotionSyncOut): Draft {
  return {
    parent: state.parent_page_id ?? "",
    access: state.root_access,
    kind: state.schedule.kind,
    time: state.schedule.time ?? "04:00",
  };
}

function when(iso: string): string {
  return new Date(iso).toLocaleString(intlLocale(), { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

/** A reason code (`fetch_failed:http_403` keeps its detail after the colon) in words; unknown codes as they are. */
export function reasonText(reason: string | null | undefined): string | null {
  if (!reason) return null;
  const [code, detail] = reason.split(":", 2) as [string, string | undefined];
  const key = `notionSync.reason.${code}` as MessageKey;
  const text = t(key, { count: detail ?? "" });
  return text === key ? reason : text;
}

/** `prefix.value` in words, else the value as it is (a colour, a block type, a host …). */
function word(prefix: string, value: string): string {
  const key = `${prefix}.${value}` as MessageKey;
  const text = t(key);
  return text === key ? value : text;
}

const COLOURED = new Set(["text_color", "background", "block_color", "block_background"]);

/**
 * M220: a `dropped` kind (`<what>[:<detail>]`, NOTION_SYNC.md §4.9) in words: `text_color:red` → 「文字の色（赤）」,
 * `property:formula:number` → 「プロパティ：数式 → 数の値」. An unknown kind (a newer server) shows as it is.
 */
export function droppedLabel(kind: string): string {
  const [what = "", ...rest] = kind.split(":");
  const detail = rest.join(":");
  if (what === "property") {
    const [type = "", stored = ""] = detail.split(":");
    return t("notionSync.dropped.property", { type: word("notionSync.propType", type), stored: word("notionSync.stored", stored) });
  }
  if (what === "file") return t("notionSync.dropped.file", { detail: reasonText(detail) ?? detail });
  // M231: a calendar / timeline made a table, and a timeline's settings, have their own words.
  if ((what === "icon" || what === "cover" || what === "comment_skipped" || what === "view" || what === "view_option") && detail) {
    const own = `notionSync.dropped.${what}.${detail}` as MessageKey;
    if (t(own) !== own) return t(own);
  }
  const shown = COLOURED.has(what) ? word("notionSync.color", detail) : what === "block" || what === "external_file" ? word("notionSync.blockType", detail) : detail;
  const key = `notionSync.dropped.${what}` as MessageKey;
  const text = t(key, { detail: shown });
  return text === key ? kind : text;
}

/** A run's error code in words (the shared error table, else the code). */
export function runErrorText(code: string | null | undefined): string {
  if (!code) return t("aiKeys.reason.unknown");
  return errorMessageFor(code) ?? code;
}

/** The pages new top pages may go under: pages I can edit (not databases, rows or templates), in the tree's order. */
export function placeChoices(pages: Iterable<PageItem>): { id: string; label: string }[] {
  const all = [...pages].filter((p) => p.kind === "page" && !p.deleted_at && !p.is_template);
  const ids = new Set(all.map((p) => p.id));
  const children = new Map<string | null, PageItem[]>();
  for (const page of all) {
    const parent = page.parent_id && ids.has(page.parent_id) ? page.parent_id : null;
    const list = children.get(parent) ?? [];
    list.push(page);
    children.set(parent, list);
  }
  const out: { id: string; label: string }[] = [];
  const visit = (parent: string | null, depth: number) => {
    const list = (children.get(parent) ?? []).slice().sort((a, b) => (a.position < b.position ? -1 : a.position > b.position ? 1 : 0));
    for (const page of list) {
      if (page.my_level === "edit" || page.my_level === "full") out.push({ id: page.id, label: `${"　".repeat(depth)}${page.title || t("notionSync.untitled")}` });
      if (depth < 20) visit(page.id, depth + 1);
    }
  };
  visit(null, 0);
  return out;
}

export function NotionSyncSection({ controller }: { controller: AppController }) {
  // null: loading; "missing": a server before M212 (the section is not shown).
  const [state, setState] = useState<NotionSyncOut | null | "missing">(null);
  const [runs, setRuns] = useState<NotionSyncRunOut[]>([]);
  const [shownRun, setShownRun] = useState<string | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [busy, setBusy] = useState<"save" | "run" | "overwrite" | null>(null);
  const [overwriting, setOverwriting] = useState<NotionSyncItemOut | null>(null);
  const api = controller.api;

  const load = useCallback(async () => {
    if (!api) return;
    try {
      const [status, list] = await Promise.all([api.adminNotionSync(), api.adminNotionSyncRuns()]);
      setState(status);
      setRuns(list);
      setDraft((current) => current ?? draftOf(status));
    } catch (error) {
      if (isMissingRoute(error)) setState("missing");
      else controller.setError(error);
    }
  }, [api, controller]);

  useEffect(() => { void load(); }, [load]);

  const running = state !== null && state !== "missing" && state.running;
  useEffect(() => {
    if (!running) return;
    const timer = setTimeout(() => void load(), POLL_MS);
    return () => clearTimeout(timer);
  }, [running, load, state]);

  const pages = controller.engine?.wiki?.pages;
  const choices = useMemo(() => placeChoices(pages?.values() ?? []), [pages]);

  if (state === null || state === "missing" || !api) return null;
  const changed = draft !== null && JSON.stringify(draft) !== JSON.stringify(draftOf(state));
  const shown = runs.find((r) => r.id === shownRun) ?? state.last_run ?? null;
  const earlier = runs.filter((r) => r.id !== shown?.id);

  const save = async () => {
    if (!draft) return;
    const body: NotionSyncIn = {
      parent_page_id: draft.parent || null,
      root_access: draft.access,
      schedule: draft.kind === "daily" ? { kind: "daily", time: draft.time } : { kind: draft.kind, time: null },
    };
    setBusy("save");
    try {
      const out = await api.adminUpdateNotionSync(body);
      setState(out);
      setDraft(draftOf(out));
      controller.setNotice(t("notionSync.saved"));
    } catch (error) {
      controller.setError(error);
    } finally {
      setBusy(null);
    }
  };

  const runNow = async () => {
    setBusy("run");
    try {
      const run = await api.adminRunNotionSync();
      setState((current) => (current && current !== "missing" ? { ...current, running: true, last_run: run } : current));
      setShownRun(null);
      controller.setNotice(t("notionSync.started"));
      void load();
    } catch (error) {
      controller.setError(error);
      void load();
    } finally {
      setBusy(null);
    }
  };

  const overwrite = async (item: NotionSyncItemOut) => {
    if (!item.page_id) return;
    setBusy("overwrite");
    try {
      const result = await api.adminOverwriteFromNotion(item.page_id);
      const swap = (run: NotionSyncRunOut): NotionSyncRunOut => ({
        ...run,
        items: run.items.map((i) => (i.page_id === item.page_id && i.result === "skipped_edited" ? { ...i, result: result.result, reason: result.reason ?? null } : i)),
      });
      setRuns((list) => list.map(swap));
      setState((current) => (current && current !== "missing" && current.last_run ? { ...current, last_run: swap(current.last_run) } : current));
      controller.setNotice(t("notionSync.overwritten", { title: item.title || t("notionSync.untitled") }));
    } catch (error) {
      controller.setError(error);
    } finally {
      setBusy(null);
      setOverwriting(null);
    }
  };

  const tokenSaved = (row: ProviderKeyOut) => {
    setState((current) => (current && current !== "missing" ? { ...current, token: row, configured: row.source === "admin" || row.source === "file" } : current));
    void load();
  };

  return (
    <section aria-label={t("notionSync.title")} data-testid="notion-sync" className="space-y-3 rounded-xl border border-line p-3">
      <div className="space-y-1">
        <h3 className="flex items-center gap-1.5 text-sm font-semibold"><CloudDownload size={14} /> {t("notionSync.title")}</h3>
        <p className="text-xs text-muted">{t("notionSync.note")}</p>
        {!state.can_store && state.token.source !== "file" && <p className="text-xs text-danger" role="note">{t("aiKeys.cannotStore")}</p>}
      </div>

      <ul>
        <KeyRow controller={controller} service={NOTION_TOKEN} row={state.token} canStore={state.can_store} onSaved={tokenSaved} />
      </ul>
      {state.configured && state.workspace_name && (
        <p className="flex items-center gap-1.5 text-xs" data-testid="notion-workspace">
          <CheckCircle2 size={13} className="text-accent" />
          {t("notionSync.workspace", {
            name: state.workspace_name,
            count: state.shared_more ? t("notionSync.sharedMore", { count: state.shared_count ?? 100 }) : String(state.shared_count ?? 0),
          })}
        </p>
      )}
      {state.configured && state.shared_count === 0 && <p className="text-xs text-warning" role="note">{t("notionSync.nothingShared")}</p>}
      {!state.configured && <p className="text-xs text-muted" role="note" data-testid="notion-not-configured">{t("notionSync.notConfigured")}</p>}

      {draft && (
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label={t("notionSync.place")} hint={t("notionSync.placeNote")}>
            <select className={SELECT} aria-label={t("notionSync.place")} value={draft.parent} onChange={(e) => setDraft({ ...draft, parent: e.target.value })}>
              <option value="">{t("notionSync.placeTop")}</option>
              {draft.parent && !choices.some((c) => c.id === draft.parent) && <option value={draft.parent}>{state.parent_title || t("notionSync.untitled")}</option>}
              {choices.map((c) => <option key={c.id} value={c.id}>{c.label}</option>)}
            </select>
          </Field>
          <Field label={t("notionSync.access")} hint={draft.parent ? t("notionSync.accessUnderPage") : undefined}>
            <select className={SELECT} aria-label={t("notionSync.access")} value={draft.access} onChange={(e) => setDraft({ ...draft, access: e.target.value as RootAccess })}>
              {(["workspace-edit", "workspace-view", "private"] as const).map((a) => <option key={a} value={a}>{t(`notionSync.access.${a}`)}</option>)}
            </select>
          </Field>
          <Field label={t("notionSync.schedule")}>
            <div className="flex gap-2">
              <select className={SELECT} aria-label={t("notionSync.schedule")} value={draft.kind} onChange={(e) => setDraft({ ...draft, kind: e.target.value as ScheduleKind })}>
                {(["daily", "hourly", "off"] as const).map((k) => <option key={k} value={k}>{t(`notionSync.schedule.${k}`)}</option>)}
              </select>
              {draft.kind === "daily" && <Input type="time" aria-label={t("notionSync.time")} className="w-32" value={draft.time} onChange={(e) => setDraft({ ...draft, time: e.target.value })} />}
            </div>
          </Field>
          <div className="flex items-end justify-end gap-2">
            <Button size="sm" variant="secondary" disabled={!changed || busy !== null || (draft.kind === "daily" && !/^\d{2}:\d{2}$/.test(draft.time))} onClick={() => void save()}>
              {t("notionSync.save")}
            </Button>
          </div>
        </div>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" disabled={!state.configured || state.running || busy !== null} onClick={() => void runNow()}>
          <RefreshCw size={14} className={cn(state.running && "animate-spin")} /> {state.running ? t("notionSync.running") : t("notionSync.runNow")}
        </Button>
        {state.next_run_at && state.configured && <span className="text-xs text-muted" data-testid="notion-next">{t("notionSync.next", { when: when(state.next_run_at) })}</span>}
        {state.failures > 0 && <span className="text-xs text-danger">{t("notionSync.failures", { count: state.failures })}</span>}
      </div>

      <div className="space-y-2">
        <h4 className="text-xs font-semibold text-muted">{shown && shown.id !== state.last_run?.id ? t("notionSync.earlierRun") : t("notionSync.lastRun")}</h4>
        {shown ? <RunReport run={shown} busy={busy !== null} onOverwrite={setOverwriting} /> : <p className="text-xs text-muted">{t("notionSync.noRuns")}</p>}
      </div>

      {earlier.length > 0 && (
        <details className="text-xs">
          <summary className="cursor-pointer text-muted">{t("notionSync.earlierRuns")}</summary>
          <ul className="mt-1 divide-y divide-line" aria-label={t("notionSync.earlierRuns")}>
            {earlier.map((run) => (
              <li key={run.id} className="flex flex-wrap items-center gap-2 py-1.5">
                <span className="tabular-nums">{when(run.started_at ?? run.finished_at ?? new Date().toISOString())}</span>
                <span className="text-muted">{t(`notionSync.trigger.${run.trigger}`)}</span>
                <StatusBadge run={run} />
                <span className="text-muted">{countsText(run)}</span>
                <Button size="sm" variant="ghost" className="ml-auto" onClick={() => setShownRun(run.id)}>{t("notionSync.showRun")}</Button>
              </li>
            ))}
          </ul>
        </details>
      )}

      {overwriting && (
        <Modal title={t("notionSync.overwriteTitle")} description={t("notionSync.overwriteNote")} onClose={() => setOverwriting(null)} className="w-[440px]">
          <p className="mt-3 truncate text-sm font-medium">{overwriting.title || t("notionSync.untitled")}</p>
          <div className="mt-4 flex justify-end gap-2">
            <Button variant="secondary" onClick={() => setOverwriting(null)}>{t("common.cancel")}</Button>
            <Button disabled={busy !== null} onClick={() => void overwrite(overwriting)}>{t("notionSync.overwrite")}</Button>
          </div>
        </Modal>
      )}
    </section>
  );
}

function countsText(run: NotionSyncRunOut): string {
  const parts = (["added", "updated", "skipped_edited", "deleted_in_notion", "failed"] as const)
    .filter((key) => run[key] > 0)
    .map((key) => t(`notionSync.count.${key}`, { count: run[key] }));
  return parts.length ? parts.join(t("common.listSeparator")) : t("notionSync.nothingChanged");
}

function StatusBadge({ run }: { run: NotionSyncRunOut }) {
  return <Badge tone={run.status === "failed" ? "danger" : run.status === "done" ? "accent" : "neutral"}>{t(`notionSync.status.${run.status}`)}</Badge>;
}

export function RunReport({ run, busy, onOverwrite }: { run: NotionSyncRunOut; busy: boolean; onOverwrite: (item: NotionSyncItemOut) => void }) {
  const [all, setAll] = useState(false);
  const items = all ? run.items : run.items.slice(0, ITEMS_SHOWN);
  return (
    <div className="space-y-2 rounded-lg border border-line p-2" data-testid="notion-run">
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <StatusBadge run={run} />
        {run.started_at && <span className="tabular-nums">{when(run.started_at)}</span>}
        <span className="text-muted">{t(`notionSync.trigger.${run.trigger}`)}</span>
        {run.status !== "running" && <span>{countsText(run)}</span>}
      </div>
      {run.status === "failed" && (
        <p className="flex items-start gap-1.5 text-xs text-danger" role="alert">
          <AlertTriangle size={13} className="mt-0.5 shrink-0" /> {t("notionSync.failed", { reason: runErrorText(run.error) })}
        </p>
      )}
      {run.incomplete && <p className="text-xs text-warning">{t("notionSync.incomplete")}</p>}
      {items.length > 0 && (
        <ul className="divide-y divide-line text-xs" aria-label={t("notionSync.items")}>
          {items.map((item, n) => (
            <li key={`${item.notion_id ?? ""}-${n}`} className="flex flex-wrap items-center gap-2 py-1.5" data-result={item.result}>
              <span className="text-muted">{t(`notionSync.kind.${item.kind}`)}</span>
              <span className="min-w-0 max-w-[45%] truncate font-medium">{item.title || t("notionSync.untitled")}</span>
              <span className={cn(item.result === "failed" && "text-danger", item.result === "skipped_edited" && "text-warning")}>{t(`notionSync.result.${item.result}`)}</span>
              {reasonText(item.reason) && item.result !== "skipped_edited" && <span className="text-muted">（{reasonText(item.reason)}）</span>}
              {item.result === "skipped_edited" && item.page_id && (
                <Button size="sm" variant="secondary" className="ml-auto" disabled={busy} onClick={() => onOverwrite(item)}>{t("notionSync.overwrite")}</Button>
              )}
            </li>
          ))}
        </ul>
      )}
      {!all && run.items.length > ITEMS_SHOWN && (
        <Button size="sm" variant="ghost" onClick={() => setAll(true)}>{t("notionSync.more", { count: run.items.length - ITEMS_SHOWN })}</Button>
      )}
      {run.comments && (
        <p className="text-xs text-muted" data-testid="notion-comments">
          {t("notionSync.comments.summary", { threads: run.comments.threads, comments: run.comments.comments, updated: run.comments.updated, resolved: run.comments.resolved, reopened: run.comments.reopened, skipped: run.comments.skipped })}
        </p>
      )}
      {run.dropped && run.dropped.length > 0 && <DroppedTable dropped={run.dropped} />}
    </div>
  );
}

/** M220: 「取り込めなかったもの」 of a run — kind, count, pages, and the pages with the most (opened in Notion). */
export function DroppedTable({ dropped }: { dropped: NotionSyncDroppedOut[] }) {
  const [all, setAll] = useState(false);
  const shown = all ? dropped : dropped.slice(0, DROPPED_SHOWN);
  const number = (n: number) => (n > 0 ? n.toLocaleString(intlLocale()) : "—");
  return (
    <section className="space-y-1 border-t border-line pt-2 text-xs" aria-label={t("notionSync.dropped.title")} data-testid="notion-dropped">
      <h5 className="font-semibold">{t("notionSync.dropped.title")}</h5>
      <p className="text-muted">{t("notionSync.dropped.note")}</p>
      <div className="overflow-x-auto">
        <table className="w-full border-collapse">
          <thead>
            <tr className="text-left text-muted">
              <th className="py-1 pr-2 font-normal">{t("notionSync.dropped.what")}</th>
              <th className="py-1 pr-2 text-right font-normal">{t("notionSync.dropped.count")}</th>
              <th className="py-1 pr-2 text-right font-normal">{t("notionSync.dropped.pages")}</th>
              <th className="py-1 font-normal">{t("notionSync.dropped.examples")}</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {shown.map((row) => (
              <tr key={row.kind} data-kind={row.kind} className="align-top">
                <td className="py-1 pr-2">{droppedLabel(row.kind)}</td>
                <td className="py-1 pr-2 text-right tabular-nums">{number(row.count)}</td>
                <td className="py-1 pr-2 text-right tabular-nums">{number(row.pages)}</td>
                <td className="max-w-[16rem] py-1">
                  {row.examples.slice(0, EXAMPLES_SHOWN).map((example, n) => {
                    const title = example.title || t("notionSync.untitled");
                    const url = example.notion_id ? `https://www.notion.so/${example.notion_id}` : null;
                    return (
                      <span key={`${example.notion_id ?? ""}-${n}`}>
                        {n > 0 && t("common.listSeparator")}
                        {url ? (
                          <a href={url} target="_blank" rel="noreferrer noopener" className="text-accent hover:underline" onClick={(event) => openExternalLink(event, url)}>{title}</a>
                        ) : title}
                      </span>
                    );
                  })}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {!all && dropped.length > DROPPED_SHOWN && (
        <Button size="sm" variant="ghost" onClick={() => setAll(true)}>{t("notionSync.dropped.more", { count: dropped.length - DROPPED_SHOWN })}</Button>
      )}
    </section>
  );
}
