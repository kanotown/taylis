/**
 * M70 (docs/AI.md §13.6): 「AI に聞く」 on the search screen. The words in the search box (and the filters picked from the
 * menus, as modifiers) are the question; the server searches as the asker and answers from what it found, citing [n].
 * The bar says where the question goes before asking; the panel follows the run (progress, the Markdown answer with its
 * [n] as links into the conversation, the cited messages, the provider and model) and lists past questions. Only the
 * asker sees it (nothing is posted). M202 (§17.3): the answer may cite wiki pages and drive files too — mixed with the
 * messages in number order; a page opens in ドキュメント, a file in the drive's viewer (at the cited PDF page).
 */
import { FileText, History, Loader2, RotateCw, Sparkles, X } from "lucide-react";
import { useEffect, useState } from "react";

import { type AiDocSourceOut, aiRunCaption, askSources, askTargetLine, type AiAskTargetOut, type AiRunOut, type AskSource, describeAiError, docSourceLink, docSourcePath, linkCitations } from "../api/ai";
import type { DriveItemOut } from "../api/types";
import { viewerKind } from "../drive/listing";
import type { AppController } from "../state/app";
import { isFinished } from "../sync/ai";
import { summaryAvailable, useAiHub } from "./ai";
import { DriveIcon } from "./DriveBrowser";
import { DriveViewer } from "./DriveViewer";
import { dateLabel, fullTimestamp } from "./format";
import { channelTitle } from "./MainScreen";
import { type Citation, MessageBody } from "./MessageBody";
import { Button, cn, IconButton } from "./primitives";
import { askQuery, type SearchParams } from "./search";
import { t } from "../i18n";

export function AskPanel({ controller, params, onOpenMessage }: {
  controller: AppController;
  params: SearchParams;
  /** A cited message: shown in its conversation (its thread for a reply). */
  onOpenMessage: (messageId: string) => void;
}) {
  const hub = useAiHub(controller);
  const store = controller.store;
  const question = askQuery(params, (id) => store.users.get(id)?.username);
  const channelId = params.channelId;
  const usable = !!hub && hub.canAsk && summaryAvailable(controller);
  const [read, setRead] = useState<{ key: string; target: AiAskTargetOut | null } | null>(null);
  const key = JSON.stringify([question, channelId]);
  useEffect(() => {
    if (!usable || !hub || !question) return;
    let live = true;
    void hub.askTarget(question, channelId).then((target) => {
      if (live) setRead({ key, target });
    });
    return () => {
      live = false;
    };
  }, [hub, usable, key]); // eslint-disable-line react-hooks/exhaustive-deps
  const [history, setHistory] = useState<AiRunOut[] | null>(null);
  const [historyOpen, setHistoryOpen] = useState(false);

  const session = hub?.ask ?? null;
  const target = read?.key === key ? read.target : undefined;
  // A server without 「AI に聞く」 (404 on the target): nothing, unless a question is already on screen.
  if (!hub || ((!usable || target === null || !question) && !session)) return null;
  const line = target ? askTargetLine(target) : null;
  // A question on its way or being answered: the button waits with it (2026-10-06: it looked idle, and a second press
  // asked again).
  const thinking = !!session && (session.error === null || session.error === undefined) && (session.sending || !session.run || !isFinished(session.run));
  const canAsk = usable && !!question && !!target?.available && !thinking;

  const toggleHistory = () => {
    const next = !historyOpen;
    setHistoryOpen(next);
    if (next) void hub.askHistory().then(setHistory);
  };

  return (
    <section aria-label={t("ask.title")} data-testid="ai-ask" className="mb-3 max-w-3xl rounded-xl border border-accent/30 bg-accent-soft/30 px-3 py-2.5">
      <div className="flex flex-wrap items-center gap-2">
        <Sparkles size={16} className="shrink-0 text-accent" />
        <Button size="sm" disabled={!canAsk} aria-busy={thinking || undefined} onClick={() => { setHistoryOpen(false); void hub.startAsk(question, channelId); }}>
          {thinking ? <><Loader2 size={14} className="animate-spin" /> {t("ai.thinking")}</> : t("ask.title")}
        </Button>
        {line && (
          <span data-testid="ai-ask-target" className={cn("min-w-0 flex-1 text-xs", target?.available ? "text-muted" : "text-danger")}>
            {line}
          </span>
        )}
        <div className="ml-auto flex items-center gap-1">
          <Button size="sm" variant="ghost" aria-pressed={historyOpen} onClick={toggleHistory}>
            <History size={14} /> {t("canvas.history")}
          </Button>
          {session && (
            <IconButton label={t("ask.close")} onClick={() => hub.closeAsk()}>
              <X size={16} />
            </IconButton>
          )}
        </div>
      </div>
      {historyOpen && (
        <AskHistory
          runs={history}
          onPick={(run) => {
            setHistoryOpen(false);
            hub.showAskRun(run);
          }}
        />
      )}
      {session && (
        <div className="mt-3 border-t border-accent/20 pt-3" aria-live="polite">
          <p className="mb-2 text-sm font-semibold text-ink">{t("common.quoted", { text: session.question })}</p>
          {session.error !== null && session.error !== undefined ? (
            <div className="space-y-2">
              <p role="alert" className="rounded-lg bg-rose-500/10 px-3 py-2 text-sm text-danger">{describeAiError(session.error)}</p>
              <Button size="sm" variant="secondary" onClick={() => void hub.retryAsk()}>
                <RotateCw size={14} /> {t("ai.again")}
              </Button>
            </div>
          ) : !session.run || !isFinished(session.run) ? (
            <div className="flex items-center gap-2 py-3 text-sm text-ink" role="status">
              <Loader2 size={16} className="animate-spin text-accent" />
              {!session.run || session.run.status === "pending" ? t("ask.searching") : t("ask.writing")}
            </div>
          ) : (
            <AskAnswer controller={controller} run={session.run} onOpenMessage={onOpenMessage} />
          )}
        </div>
      )}
    </section>
  );
}

/**
 * M202: how a cited page or file opens here — a page in ドキュメント, a file in the drive's viewer (at the cited page of a
 * PDF), or in its folder when no viewer shows it; one that cannot be read any more says so as a drive card would.
 */
function useDocOpener(controller: AppController) {
  const [viewing, setViewing] = useState<{ item: DriveItemOut; page: number | null } | null>(null);
  const open = async (doc: AiDocSourceOut) => {
    if (doc.kind === "page") {
      if (doc.page_id) controller.requestOpenPage(doc.page_id);
      return;
    }
    if (!doc.file_id) return;
    const link = await controller.driveLink(doc.file_id, true);
    if (link.state === "ok" && viewerKind(link.detail.item)) {
      setViewing({ item: link.detail.item, page: doc.page_number ?? null });
      return;
    }
    await controller.openDriveLink(doc.file_id);
  };
  const viewer = viewing ? (
    <DriveViewer controller={controller} item={viewing.item} siblings={[viewing.item]} onStep={() => undefined} onClose={() => setViewing(null)} page={viewing.page} />
  ) : null;
  return { open, viewer };
}

function AskAnswer({ controller, run, onOpenMessage }: { controller: AppController; run: AiRunOut; onOpenMessage: (messageId: string) => void }) {
  const store = controller.store;
  const sources = run.sources ?? [];
  const docSources = run.doc_sources ?? [];
  const rows = askSources(run);
  const base = controller.api?.baseUrl ?? null;
  const caption = aiRunCaption(run);
  const docs = useDocOpener(controller);
  const openDoc = docs.open;
  // The answer's [n] for a page or a file: their links open them here, like the rows below.
  const citations = new Map<string, Citation>();
  for (const doc of docSources) {
    const link = base ? docSourceLink(base, doc) : null;
    if (link) citations.set(link, { kind: doc.kind, open: () => void openDoc(doc) });
  }
  return (
    <div className="space-y-2">
      {run.status === "failed" ? (
        <p role="alert" className="rounded-lg bg-rose-500/10 px-3 py-2 text-sm text-danger">
          {t("ask.failed")}{run.error ? `: ${run.error}` : ""}
        </p>
      ) : (
        <MessageBody
          body={base ? linkCitations(run.output ?? "", sources, base, docSources) : (run.output ?? "")}
          users={store.users}
          groups={store.groups}
          customEmoji={store.customEmoji}
          controller={controller}
          internalBase={base}
          onOpenMessage={onOpenMessage}
          citations={citations}
          className="text-sm"
        />
      )}
      {run.omitted_count > 0 && (
        <p className="text-xs text-muted">{t("ask.omitted", { count: run.omitted_count })}</p>
      )}
      {rows.length > 0 && <AskSources controller={controller} rows={rows} onOpenMessage={onOpenMessage} onOpenDoc={(doc) => void openDoc(doc)} />}
      <p className="text-[11px] text-muted">
        {t("ask.disclaimer")}
        {caption && <span data-testid="ai-run-caption" className="ml-1">({caption})</span>}
      </p>
      {docs.viewer}
    </div>
  );
}

const SOURCE_ROW = "flex w-full gap-2 rounded-lg px-2 py-1.5 text-left text-xs hover:bg-panel focus-visible:bg-panel focus-visible:outline-none";

function AskSources({ controller, rows, onOpenMessage, onOpenDoc }: {
  controller: AppController;
  rows: AskSource[];
  onOpenMessage: (messageId: string) => void;
  onOpenDoc: (doc: AiDocSourceOut) => void;
}) {
  const store = controller.store;
  return (
    <div>
      <div className="mb-1 text-xs font-semibold text-muted">{t("ask.sources")}</div>
      <ol className="space-y-1" aria-label={t("ask.sources")}>
        {rows.map((row) => {
          if (row.kind !== "message") {
            const doc = row.doc;
            return (
              <li key={row.n}>
                <button type="button" data-source-kind={doc.kind} className={SOURCE_ROW} onClick={() => onOpenDoc(doc)}>
                  <span className="shrink-0 font-semibold text-accent">[{row.n}]</span>
                  <span className="mt-px shrink-0">
                    {doc.kind === "page" ? (
                      <FileText size={14} className="text-muted" aria-hidden="true" />
                    ) : (
                      <DriveIcon item={{ kind: "file", name: doc.title, content_type: null }} size={14} />
                    )}
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="text-muted">
                      <span className="font-medium text-ink">{doc.title || t("docs.untitled")}</span>
                      {" · "}
                      {docSourcePath(doc)}
                      {" · "}
                      {t("ask.updated", { date: dateLabel(doc.updated_at) })}
                    </span>
                    {doc.excerpt && <span className="mt-0.5 block line-clamp-2 break-words text-ink">{doc.excerpt}</span>}
                  </span>
                </button>
              </li>
            );
          }
          const source = row.message;
          const channel = store.getChannel(source.channel_id);
          const sender = store.users.get(source.sender_id)?.display_name ?? "?";
          return (
            <li key={row.n}>
              <button type="button" data-source-kind="message" className={SOURCE_ROW} onClick={() => onOpenMessage(source.message_id)}>
                <span className="shrink-0 font-semibold text-accent">[{source.n}]</span>
                <span className="min-w-0 flex-1">
                  <span className="text-muted">
                    <span className="font-medium text-ink">{sender}</span>
                    {" · "}
                    {channel ? channelTitle(channel, controller) : t("ask.conversation")}
                    {source.parent_id ? ` · ${t("nav.threads")}` : ""}
                    {" · "}
                    {fullTimestamp(source.created_at)}
                  </span>
                  <span className="mt-0.5 block line-clamp-2 break-words text-ink">{source.excerpt}</span>
                </span>
              </button>
            </li>
          );
        })}
      </ol>
    </div>
  );
}

function AskHistory({ runs, onPick }: { runs: AiRunOut[] | null; onPick: (run: AiRunOut) => void }) {
  return (
    <div className="mt-2 rounded-lg border border-line bg-canvas p-1.5" data-testid="ai-ask-history">
      {runs === null ? (
        <p className="px-2 py-1.5 text-xs text-muted">{t("common.loading")}</p>
      ) : runs.length === 0 ? (
        <p className="px-2 py-1.5 text-xs text-muted">{t("ask.noHistory")}</p>
      ) : (
        <ul aria-label={t("ask.history")}>
          {runs.map((run) => (
            <li key={run.id}>
              <button type="button" className="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-sm hover:bg-accent-soft" onClick={() => onPick(run)}>
                <span className="min-w-0 flex-1 truncate">{run.question ?? t("ask.questionPlaceholder")}</span>
                <time className="shrink-0 text-xs text-muted">{fullTimestamp(run.created_at)}</time>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
