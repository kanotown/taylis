/**
 * M226 (WIKI.md §34.11): comments on a Docs page, Desktop / Web. Anyone who can read the page comments on a range of its
 * text (a selection → 「コメント」 / ⌘⇧M, in the reading view and the 見たまま editor) or on the whole page (「コメントを追加」
 * under the title, the box at the bottom of the panel). The panel on the right lists the open threads (by where they
 * are in the page, then the whole page's) and the resolved ones; each has its quote (「元の文は変わりました」 once the
 * words are gone), its comments (edited / deleted), a reply box, 「解決」 / 「再開」 (editors and whoever started it), and
 * the author's 編集 / 削除 (削除 for full access too). Clicking a thread shows its words in the page; clicking marked words
 * opens their thread. Where a thread points is the server's (the anchors live outside the body; ui/commentAnchors.ts).
 *
 * Read again on wiki.comments.changed (and after a reconnect). The unread dot: comments by others after my read
 * position (GET …/comments `read_at`, the same on every device); opening the panel moves it to the newest comment.
 */
import { Check, CornerDownRight, MessageSquare, MessageSquarePlus, MoreHorizontal, RotateCcw, X } from "lucide-react";
import { type MutableRefObject, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";

import { ApiError } from "../api/errors";
import type { WikiComment, WikiCommentsOut, WikiCommentThread } from "../api/types";
import type { AppController } from "../state/app";
import { t } from "../i18n";
import { Avatar } from "./Avatar";
import { CompletionList, type CompletionPicks, type Completions } from "./CompletionList";
import { DocsSidePane } from "./DocsPanes";
import { COMPLETION_LIMIT, completeAt, completionKey, completionQueries, emojiCompletions, emojiInsert, mentionInsert, moveActive } from "./completion";
import type { CommentMark, NewAnchor } from "./commentAnchors";
import { clearMarks, type DrawnMark, drawMarks, selectionAnchor, threadAt } from "./commentMarks";
import { sinceLabel } from "./format";
import { isImeKeyEvent } from "./ime";
import { MessageBody } from "./MessageBody";
import { aiBotIds, decodeMentions, documentContext, encodeMentions, mentionCandidates } from "./mentions";
import { parseBlocksWithLines } from "./markdown";
import { isSendKey } from "./prefs";
import { Button, cn, Menu, MenuContent, MenuItem, MenuTrigger, modKey } from "./primitives";

/** A new thread being written: on words of the page (with the version they were read on), or on the whole page. */
export type CommentDraft = { kind: "range"; anchor: NewAnchor; revId: string | null } | { kind: "page" };

export interface PageComments {
  /** null: not read yet (or this server has no comments: `supported` false). */
  data: WikiCommentsOut | null;
  supported: boolean;
  failed: boolean;
  reload(): void;
}

/** The page's threads, read when shown and again on wiki.comments.changed / a reconnect (150 ms collapsing a burst). */
export function usePageComments(controller: AppController, pageId: string, enabled: boolean): PageComments {
  const [data, setData] = useState<WikiCommentsOut | null>(null);
  const [supported, setSupported] = useState(true);
  const [failed, setFailed] = useState(false);
  const [tick, setTick] = useState(0);
  const hub = controller.engine?.wiki ?? null;
  useEffect(() => {
    if (!enabled || !hub || typeof hub.onComments !== "function") return;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const off = hub.onComments(pageId, () => {
      if (timer) clearTimeout(timer);
      timer = setTimeout(() => setTick((n) => n + 1), 150);
    });
    return () => {
      off();
      if (timer) clearTimeout(timer);
    };
  }, [hub, pageId, enabled]);
  useEffect(() => {
    const api = controller.api;
    if (!enabled || !api || !supported || typeof api.wikiComments !== "function") return;
    let live = true;
    api.wikiComments(pageId).then(
      (out) => {
        if (!live) return;
        setData(out);
        setFailed(false);
      },
      (error: unknown) => {
        if (!live) return;
        // A server before M226 has no such path (its 404 is not page_not_found).
        if (error instanceof ApiError && error.status === 404 && error.code !== "page_not_found") setSupported(false);
        else setFailed(true);
      },
    );
    return () => {
      live = false;
    };
  }, [controller, pageId, enabled, tick, supported]);
  return { data, supported, failed, reload: () => setTick((n) => n + 1) };
}

/** 💬 in the page's bar: the open threads' number, a dot while some comment is unread. */
export function CommentsButton({ count, unread, open, onClick }: { count: number; unread: boolean; open: boolean; onClick: () => void }) {
  const label = t("docs.comments.buttonLabel", { count });
  return (
    <button type="button" aria-pressed={open} aria-label={unread ? `${label} · ${t("docs.comments.unread")}` : label} title={label} onClick={onClick}
      className={cn("relative inline-flex h-8 shrink-0 items-center gap-1 rounded-lg px-2 text-xs font-medium text-ink transition-colors hover:bg-ink/6", open && "bg-ink/6")} data-comments-button="">
      <MessageSquare size={15} />
      {count > 0 && <span className="tabular-nums">{count}</span>}
      {unread && <span className="absolute right-1 top-1 h-2 w-2 rounded-full bg-accent" data-comments-unread="" aria-hidden="true" />}
    </button>
  );
}

/** 「コメントを追加」 under the title: a comment on the whole page. */
export function AddPageComment({ onClick }: { onClick: () => void }) {
  return (
    <button type="button" onClick={onClick} className="mt-1 inline-flex h-7 items-center gap-1 rounded-md px-1.5 text-xs text-muted hover:bg-ink/6 hover:text-ink" data-add-page-comment="">
      <MessageSquarePlus size={14} /> {t("docs.comments.addPage")}
    </button>
  );
}

/** 「コメント」 floating over a selection in the reading view (fixed to the window, above the selection). */
export function SelectionCommentButton({ rect, onClick }: { rect: DOMRect; onClick: () => void }) {
  const top = Math.max(8, rect.top - 38);
  const left = Math.max(8, Math.min(rect.left + rect.width / 2 - 48, window.innerWidth - 120));
  return (
    <button type="button" style={{ top, left }} onMouseDown={(event) => event.preventDefault()} onClick={onClick}
      title={t("docs.comments.addKey", { key: `${modKey()}+Shift+M` })}
      className="fixed z-40 inline-flex h-8 items-center gap-1 rounded-lg border border-line bg-canvas px-2.5 text-sm text-ink shadow-md hover:bg-panel" data-reading-comment-button="">
      <MessageSquarePlus size={15} className="text-muted" /> {t("docs.comments.add")}
    </button>
  );
}

/** One person's view of what they may do with the threads (the server decides; this only hides buttons). */
export interface CommentRights {
  me: string | null;
  /** Edit access to the page: resolves any thread. */
  edit: boolean;
  /** Full access: deletes anyone's comment. */
  manage: boolean;
}

export function CommentsPanel({ controller, pageId, comments, rights, draft, active, compact, area = 0, markdownMode, onDraftDone, onActive, onJump, onClose, beforeSend }: {
  controller: AppController;
  pageId: string;
  comments: PageComments;
  rights: CommentRights;
  draft: CommentDraft | null;
  active: string | null;
  /** A narrow screen: the panel covers the page. */
  compact: boolean;
  /** M239: the page's width (wide screens): beside the page, or over it when the page would be cramped (DocsSidePane). */
  area?: number;
  /** The Markdown editor is open: no marks in the text. */
  markdownMode: boolean;
  onDraftDone: () => void;
  onActive: (threadId: string | null) => void;
  /** Show a thread's words in the page. */
  onJump: (threadId: string) => void;
  onClose: () => void;
  /** Before a new range thread is sent: the editor's typing saved (its lines are of the version it then holds). */
  beforeSend?: () => Promise<string | null>;
}) {
  const store = controller.store;
  const data = comments.data;
  const [tab, setTab] = useState<"open" | "resolved">("open");
  const threads = data?.threads ?? [];
  const open = threads.filter((thread) => !thread.resolved_at);
  const resolved = threads.filter((thread) => !!thread.resolved_at);
  const shown = tab === "open" ? open : resolved;
  // What was unread when the panel opened stays marked while it is open (the position moves at once).
  const [seenFrom, setSeenFrom] = useState<{ at: string | null } | null>(null);
  useEffect(() => {
    if (data && seenFrom === null) setSeenFrom({ at: data.read_at ?? null });
  }, [data, seenFrom]);
  // Opening the panel (and every new comment while it is open) reads the page's comments up to the newest.
  const newest = useMemo(() => newestComment(threads), [threads]);
  useEffect(() => {
    const api = controller.api;
    if (!api || !data || !newest || data.unread_count === 0) return;
    if (data.read_at && data.read_at >= newest) return;
    // Read again after: the bar's dot goes (the cards keep theirs until the panel closes: `seenFrom`).
    api.readWikiComments(pageId, newest).then(() => comments.reload(), () => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [controller, pageId, data, newest]);
  // A thread asked for (a mark clicked, a notification) is on its tab and in view.
  useEffect(() => {
    if (!active) return;
    const thread = threads.find((item) => item.id === active);
    if (thread) setTab(thread.resolved_at ? "resolved" : "open");
    requestAnimationFrame(() => document.querySelector(`[data-comment-thread-card="${active}"]`)?.scrollIntoView?.({ block: "nearest", behavior: "smooth" }));
  }, [active, threads]);
  useEffect(() => {
    if (draft) setTab("open");
  }, [draft]);

  const call = async <T,>(run: () => Promise<T>): Promise<T | null> => {
    try {
      const out = await run();
      comments.reload();
      return out;
    } catch (error) {
      controller.setError(error);
      return null;
    }
  };
  const api = controller.api;
  const send = async (text: string, thread: string | null, onPage: CommentDraft | null): Promise<boolean> => {
    if (!api) return false;
    const body = encodeMentions(text.trim(), store.users.values(), store.groups.values());
    let anchor = null;
    if (onPage?.kind === "range") {
      const revId = beforeSend ? await beforeSend() : onPage.revId;
      anchor = { ...onPage.anchor, rev_id: revId ?? onPage.revId };
    }
    const out = await call(() => api.createWikiComment(pageId, { body, client_id: crypto.randomUUID(), thread_id: thread, anchor }));
    if (out && !thread) onActive(out.id);
    return !!out;
  };

  const nameOf = (id: string | null | undefined) => (id ? store.users.get(id)?.display_name ?? t("common.member") : t("common.member"));
  const body = (
    <>
      <div className="flex h-11 shrink-0 items-center gap-1 border-b border-line px-3">
        <MessageSquare size={15} className="text-muted" />
        <h2 className="mr-1 text-sm font-semibold">{t("docs.comments.title")}</h2>
        <div role="tablist" aria-label={t("docs.comments.title")} className="flex rounded-lg bg-panel-2 p-0.5 text-xs font-medium">
          {(["open", "resolved"] as const).map((value) => (
            <button key={value} type="button" role="tab" aria-selected={tab === value} onClick={() => setTab(value)} data-comments-tab={value}
              className={cn("rounded-md px-2 py-0.5 transition-colors", tab === value ? "bg-canvas text-ink shadow-sm" : "text-muted hover:text-ink")}>
              {t(value === "open" ? "docs.comments.open" : "docs.comments.resolved")} {value === "open" ? (data?.open_count ?? open.length) : (data?.resolved_count ?? resolved.length)}
            </button>
          ))}
        </div>
        <div className="flex-1" />
        <button type="button" aria-label={t("docs.comments.close")} title={t("docs.comments.close")} onClick={onClose} className="inline-flex h-7 w-7 items-center justify-center rounded-md text-muted hover:bg-ink/6 hover:text-ink">
          <X size={15} />
        </button>
      </div>
      {markdownMode && <div className="shrink-0 border-b border-line px-3 py-1.5 text-[11px] text-muted">{t("docs.comments.markdownNote")}</div>}
      <div className="min-h-0 flex-1 overflow-y-auto px-3 py-3" data-comments-list="">
        {draft && (
          <NewThread controller={controller} draft={draft} onCancel={onDraftDone} onSend={async (text) => {
            const ok = await send(text, null, draft);
            if (ok) onDraftDone();
            return ok;
          }} />
        )}
        {comments.failed && !data && (
          <div className="flex items-center gap-2 py-6 text-sm text-muted">
            {t("docs.comments.failed")}
            <Button size="sm" variant="secondary" onClick={comments.reload}>{t("common.retry")}</Button>
          </div>
        )}
        {data && shown.length === 0 && !draft && (
          <div className="py-8 text-center text-sm text-muted" data-comments-empty="">
            <p>{t(tab === "open" ? "docs.comments.empty" : "docs.comments.emptyResolved")}</p>
            {tab === "open" && <p className="mt-1 text-xs">{t("docs.comments.emptyHint", { key: `${modKey()}+Shift+M` })}</p>}
          </div>
        )}
        <ul className="flex flex-col gap-3">
          {shown.map((thread) => (
            <li key={thread.id}>
              <ThreadCard
                controller={controller}
                thread={thread}
                rights={rights}
                active={active === thread.id}
                seenFrom={seenFrom?.at ?? null}
                nameOf={nameOf}
                onSelect={() => {
                  onActive(thread.id);
                  if (thread.anchor && thread.anchor.state === "ok" && !thread.resolved_at) onJump(thread.id);
                }}
                onReply={(text) => send(text, thread.id, null)}
                onResolve={(on) => void call(() => api!.resolveWikiThread(thread.id, on))}
                onEdit={(comment, text) => call(() => api!.editWikiComment(comment.id, encodeMentions(text.trim(), store.users.values(), store.groups.values()))).then((out) => !!out)}
                onDelete={(comment) => {
                  if (window.confirm(t("docs.comments.deleteConfirm"))) void call(() => api!.deleteWikiComment(comment.id));
                }}
              />
            </li>
          ))}
        </ul>
      </div>
      {tab === "open" && !draft && data && (
        <div className="shrink-0 border-t border-line p-3">
          <CommentBox controller={controller} placeholder={t("docs.comments.pagePlaceholder")} onSend={(text) => send(text, null, { kind: "page" })} />
        </div>
      )}
    </>
  );
  if (!compact) {
    return <DocsSidePane kind="comments" area={area} label={t("docs.comments.title")} data-comments-panel="">{body}</DocsSidePane>;
  }
  return (
    <aside aria-label={t("docs.comments.title")} data-comments-panel=""
      className="absolute inset-y-0 right-0 z-30 flex min-h-0 w-full max-w-sm flex-col border-l border-line bg-canvas shadow-xl">
      {body}
    </aside>
  );
}

/** The quote a thread is about (a tint, not a bar), or 「ページ全体」. */
function Quote({ thread }: { thread: WikiCommentThread }) {
  const anchor = thread.anchor;
  if (!anchor) return <div className="mb-1.5 text-[11px] font-medium text-muted">{t("docs.comments.whole")}</div>;
  const orphaned = anchor.state === "orphaned";
  return (
    <div className="mb-1.5" data-comment-quote={anchor.state}>
      {orphaned && <div className="mb-0.5 text-[11px] text-muted">{t("docs.comments.orphaned")}</div>}
      <p className={cn("line-clamp-3 rounded-md px-2 py-1 text-xs leading-5", orphaned ? "bg-panel text-muted line-through decoration-muted/60" : "bg-amber-400/15 text-ink")}>{anchor.quote}</p>
    </div>
  );
}

function ThreadCard({ controller, thread, rights, active, seenFrom, nameOf, onSelect, onReply, onResolve, onEdit, onDelete }: {
  controller: AppController;
  thread: WikiCommentThread;
  rights: CommentRights;
  active: boolean;
  seenFrom: string | null;
  nameOf: (id: string | null | undefined) => string;
  onSelect: () => void;
  onReply: (text: string) => Promise<boolean>;
  onResolve: (resolved: boolean) => void;
  onEdit: (comment: WikiComment, text: string) => Promise<boolean>;
  onDelete: (comment: WikiComment) => void;
}) {
  const starter = thread.comments.find((comment) => comment.id === thread.id)?.author_id ?? null;
  const canResolve = rights.edit || (!!rights.me && starter === rights.me);
  const unread = thread.comments.some((c) => !c.deleted && c.author_id !== rights.me && (seenFrom === null || c.created_at > seenFrom));
  const [replying, setReplying] = useState(false);
  return (
    <article data-comment-thread-card={thread.id} data-resolved={thread.resolved_at ? "" : undefined}
      onClick={(event) => {
        if (!(event.target instanceof Element) || !event.target.closest("button, textarea, a, input, [role='menu']")) onSelect();
      }}
      className={cn("rounded-xl border bg-canvas p-2.5 transition-colors", active ? "border-accent/60 ring-1 ring-accent/30" : "border-line hover:border-ink/20")}>
      <div className="flex items-start gap-1">
        <div className="min-w-0 flex-1"><Quote thread={thread} /></div>
        {unread && <span className="mt-1.5 h-2 w-2 shrink-0 rounded-full bg-accent" title={t("docs.comments.unreadThread")} data-comment-unread="" />}
        {canResolve && (
          <button type="button" onClick={() => onResolve(!thread.resolved_at)} title={t(thread.resolved_at ? "docs.comments.reopen" : "docs.comments.resolve")} aria-label={t(thread.resolved_at ? "docs.comments.reopen" : "docs.comments.resolve")}
            className="inline-flex h-6 shrink-0 items-center gap-0.5 rounded-md px-1 text-xs text-muted hover:bg-ink/6 hover:text-ink" data-comment-resolve={thread.resolved_at ? "reopen" : "resolve"}>
            {thread.resolved_at ? <RotateCcw size={13} /> : <Check size={14} />}
          </button>
        )}
      </div>
      <ul className="flex flex-col gap-2">
        {thread.comments.map((comment) => (
          <li key={comment.id}><CommentRow controller={controller} comment={comment} rights={rights} nameOf={nameOf} onEdit={(text) => onEdit(comment, text)} onDelete={() => onDelete(comment)} /></li>
        ))}
      </ul>
      {thread.resolved_at ? (
        <div className="mt-2 text-[11px] text-muted">{t("docs.comments.resolvedBy", { who: nameOf(thread.resolved_by), when: sinceLabel(thread.resolved_at) })}</div>
      ) : replying || active ? (
        <div className="mt-2"><CommentBox controller={controller} placeholder={t("docs.comments.replyPlaceholder")} compact autoFocus={replying} onSend={onReply} onCancel={replying ? () => setReplying(false) : undefined} /></div>
      ) : (
        <button type="button" onClick={() => setReplying(true)} className="mt-1.5 inline-flex items-center gap-1 rounded-md px-1 py-0.5 text-xs text-muted hover:bg-ink/6 hover:text-ink" data-comment-reply="">
          <CornerDownRight size={12} /> {t("docs.comments.replyPlaceholder")}
        </button>
      )}
    </article>
  );
}

function CommentRow({ controller, comment, rights, nameOf, onEdit, onDelete }: {
  controller: AppController;
  comment: WikiComment;
  rights: CommentRights;
  nameOf: (id: string) => string;
  onEdit: (text: string) => Promise<boolean>;
  onDelete: () => void;
}) {
  const store = controller.store;
  const [editing, setEditing] = useState(false);
  const own = !!rights.me && comment.author_id === rights.me;
  const canDelete = !comment.deleted && (own || rights.manage);
  const name = nameOf(comment.author_id);
  if (comment.deleted) return <p className="text-xs italic text-muted" data-comment-deleted="">{t("docs.comments.deleted")}</p>;
  return (
    <div className="group/comment flex gap-2" data-comment={comment.id}>
      <Avatar id={comment.author_id} name={name} size={22} className="mt-0.5 shrink-0 rounded-full" />
      <div className="min-w-0 flex-1">
        <div className="flex items-baseline gap-1.5 text-xs">
          <span className="truncate font-semibold text-ink">{name}</span>
          <span className="shrink-0 text-muted" title={comment.created_at}>{sinceLabel(comment.created_at)}</span>
          {comment.edited_at && <span className="shrink-0 text-muted">{t("docs.comments.edited")}</span>}
          <div className="flex-1" />
          {(own || canDelete) && !editing && (
            <Menu>
              <MenuTrigger asChild>
                <button type="button" aria-label={t("docs.comments.actions")} className="inline-flex h-5 w-5 items-center justify-center rounded text-muted opacity-0 hover:bg-ink/6 hover:text-ink focus-visible:opacity-100 group-hover/comment:opacity-100 data-[state=open]:opacity-100 pointer-coarse:opacity-100">
                  <MoreHorizontal size={14} />
                </button>
              </MenuTrigger>
              <MenuContent align="end">
                {own && <MenuItem onSelect={() => setEditing(true)}>{t("docs.comments.edit")}</MenuItem>}
                {canDelete && <MenuItem className="text-danger" onSelect={onDelete}>{t("common.delete")}</MenuItem>}
              </MenuContent>
            </Menu>
          )}
        </div>
        {editing ? (
          <div className="mt-1">
            <CommentBox controller={controller} initial={decodeMentions(comment.body, store.users, store.groups)} autoFocus compact submitLabel={t("common.save")}
              onCancel={() => setEditing(false)}
              onSend={async (text) => {
                const ok = await onEdit(text);
                if (ok) setEditing(false);
                return ok;
              }} />
          </div>
        ) : (
          <MessageBody body={comment.body} users={store.users} groups={store.groups} customEmoji={store.customEmoji} controller={controller} internalBase={controller.api?.baseUrl} className="text-[13.5px] leading-5" />
        )}
      </div>
    </div>
  );
}

/** A new thread: its quote (or 「ページ全体」) and the box. */
function NewThread({ controller, draft, onSend, onCancel }: { controller: AppController; draft: CommentDraft; onSend: (text: string) => Promise<boolean>; onCancel: () => void }) {
  return (
    <div className="mb-3 rounded-xl border border-accent/50 p-2.5" data-comment-draft={draft.kind}>
      {draft.kind === "range" ? (
        <p className="mb-1.5 line-clamp-3 rounded-md bg-amber-400/15 px-2 py-1 text-xs leading-5">{draft.anchor.quote}</p>
      ) : (
        <div className="mb-1.5 text-[11px] font-medium text-muted">{t("docs.comments.whole")}</div>
      )}
      <CommentBox controller={controller} placeholder={t("docs.comments.placeholder")} autoFocus onSend={onSend} onCancel={onCancel} />
    </div>
  );
}

/**
 * The box a comment is written in: `@` offers people and groups and `:` emoji (the composer's lists, without a
 * conversation), the send key as the composer's (⌘Enter by default), Esc cancels. Sent as a message is written
 * (mentions as `<@id>`).
 */
export function CommentBox({ controller, placeholder, initial = "", autoFocus = false, compact = false, submitLabel, onSend, onCancel }: {
  controller: AppController;
  placeholder?: string;
  initial?: string;
  autoFocus?: boolean;
  compact?: boolean;
  submitLabel?: string;
  onSend: (text: string) => Promise<boolean>;
  onCancel?: () => void;
}) {
  const [text, setText] = useState(initial);
  const [caret, setCaret] = useState(initial.length);
  const [sending, setSending] = useState(false);
  const area = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    if (!autoFocus) return;
    const el = area.current;
    if (!el) return;
    el.focus();
    el.setSelectionRange(el.value.length, el.value.length);
  }, [autoFocus]);
  // Grow with the text (to 8 lines).
  useEffect(() => {
    const el = area.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 8 * 20 + 12)}px`;
  }, [text]);
  const completion = useCommentCompletions(controller, { text, caret, after: text.slice(caret) });
  const complete = (start: number, insert: string) => {
    const next = completeAt(text, start, caret, insert, true);
    completion.select(0);
    setText(next.text);
    setCaret(next.caret);
    requestAnimationFrame(() => area.current?.setSelectionRange(next.caret, next.caret));
  };
  const picks: CompletionPicks<never> = {
    mention: (candidate) => {
      if (completion.mention) complete(completion.mention.start, mentionInsert(candidate.username));
    },
    emoji: (entry) => {
      if (completion.emoji) complete(completion.emoji.start, emojiInsert(entry.glyph));
    },
  };
  const ready = text.trim().length > 0 && text.length <= 4000 && !sending;
  const submit = async () => {
    if (!ready) return;
    setSending(true);
    const ok = await onSend(text);
    setSending(false);
    if (ok) {
      setText("");
      setCaret(0);
    }
  };
  const sendKey = controller.sendKey ?? "mod-enter";
  return (
    <div className="relative">
      <textarea
        ref={area}
        value={text}
        rows={compact ? 1 : 2}
        maxLength={4000}
        placeholder={placeholder}
        aria-label={placeholder ?? t("docs.comments.placeholder")}
        onChange={(event) => {
          setText(event.target.value);
          setCaret(event.target.selectionStart);
        }}
        onSelect={(event) => setCaret(event.currentTarget.selectionStart)}
        onKeyDown={(event) => {
          if (isImeKeyEvent(event)) return;
          if (completion.navigate(event.key, picks)) {
            event.preventDefault();
            if (event.key === "Escape") event.stopPropagation();
            return;
          }
          if (event.key === "Escape" && onCancel) {
            event.preventDefault();
            event.stopPropagation();
            onCancel();
          } else if (isSendKey(event, sendKey)) {
            event.preventDefault();
            void submit();
          }
        }}
        className="block w-full resize-none rounded-lg border border-line bg-canvas px-2.5 py-1.5 text-[13.5px] leading-5 text-ink outline-none placeholder:text-muted/70 focus:border-accent focus:ring-2 focus:ring-accent/25"
        data-comment-box=""
      />
      {completion.length > 0 && <CompletionList controller={controller} completion={completion} pick={picks} className="absolute bottom-full left-0 z-40 mb-1" />}
      {(text.length > 0 || onCancel || !compact) && (
        <div className="mt-1.5 flex items-center justify-end gap-1.5">
          {onCancel && <Button size="sm" variant="ghost" onClick={onCancel}>{t("common.cancel")}</Button>}
          <Button size="sm" disabled={!ready} onClick={() => void submit()} title={t("docs.comments.sendKey", { key: sendKey === "enter" ? "Enter" : `${modKey()}+Enter` })} data-comment-send="">
            {submitLabel ?? t("docs.comments.send")}
          </Button>
        </div>
      )}
    </div>
  );
}

/** The composer's `@` and `:` lists for a comment box (no conversation: everyone, then groups; the workspace's emoji first). */
function useCommentCompletions(controller: AppController, typed: { text: string; caret: number; after: string }): Completions<never> {
  const store = controller.store;
  const queries = completionQueries(typed);
  const key = completionKey(queries);
  const [dismissed, setDismissed] = useState<string | null>(null);
  const [selected, setSelected] = useState(0);
  const shown = dismissed !== key;
  const mentions = queries.mention && shown ? mentionCandidates(queries.mention.query, [...store.users.values()], [...store.groups.values()], COMPLETION_LIMIT, aiBotIds(store), documentContext(store, null)) : [];
  const emojiHits = queries.emoji && shown ? emojiCompletions(queries.emoji.query, store.customEmoji) : [];
  const length = mentions.length > 0 ? mentions.length : emojiHits.length;
  const active = Math.min(selected, Math.max(length - 1, 0));
  return {
    mention: queries.mention,
    emoji: queries.emoji,
    mentions,
    emojiHits,
    others: [],
    length,
    active,
    select: setSelected,
    navigate: (pressed, pick) => {
      if (length === 0) return false;
      const moved = moveActive(pressed, active, length);
      if (pressed === "Escape") setDismissed(key);
      else if (moved !== null) setSelected(moved);
      else if (pressed === "Enter" || pressed === "Tab") {
        const candidate = mentions[active];
        if (candidate) pick.mention(candidate);
        else if (emojiHits[active]) pick.emoji(emojiHits[active]!);
      } else return false;
      return true;
    },
  };
}

/** The threads' newest comment time (what opening the panel reads up to). */
export function newestComment(threads: readonly WikiCommentThread[]): string | null {
  return threads.reduce<string | null>((max, thread) => (max === null || thread.last_at > max ? thread.last_at : max), null);
}

// --- the reading view ------------------------------------------------------------------------------------------------

/** The CanvasBody root inside the reading view's box. */
const bodyRoot = (box: HTMLElement | null): Element | null => box?.querySelector(".canvas-body") ?? null;

/**
 * The reading view's marks for `text` as drawn in `box` (ui/commentMarks.ts: CSS highlights, nothing written into the
 * page), drawn again when the threads, the text or what is drawn change (a page link's title arriving). The marks drawn
 * last are in the ref (jumping to one, a click on one).
 */
export function useReadingMarks(box: HTMLElement | null, text: string, marks: readonly CommentMark[], active: string | null, enabled: boolean): MutableRefObject<DrawnMark[]> {
  const owner = useRef({}).current;
  const drawn = useRef<DrawnMark[]>([]);
  const lines = useMemo(() => parseBlocksWithLines(text, { canvas: true }).lines, [text]);
  useLayoutEffect(() => {
    const root = bodyRoot(box);
    if (!enabled || !root || marks.length === 0) {
      clearMarks(owner, root);
      drawn.current = [];
      return;
    }
    const draw = () => {
      drawn.current = drawMarks(owner, root, lines, marks, active);
    };
    draw();
    let timer: ReturnType<typeof setTimeout> | null = null;
    const observer = typeof MutationObserver === "function" ? new MutationObserver(() => {
      if (timer) clearTimeout(timer);
      timer = setTimeout(draw, 200);
    }) : null;
    observer?.observe(root, { childList: true, subtree: true, characterData: true });
    return () => {
      observer?.disconnect();
      if (timer) clearTimeout(timer);
    };
  }, [box, lines, marks, active, enabled, owner]);
  useEffect(() => () => clearMarks(owner), [owner]);
  return drawn;
}

/** What is selected in the reading view's body now, as a new thread's anchor and where to float 「コメント」. */
export function useReadingSelection(box: HTMLElement | null, text: string, enabled: boolean): { anchor: NewAnchor | null; rect: DOMRect | null; clear: () => void } {
  const [found, setFound] = useState<{ anchor: NewAnchor; rect: DOMRect } | null>(null);
  const lines = useMemo(() => parseBlocksWithLines(text, { canvas: true }).lines, [text]);
  useEffect(() => {
    if (!enabled || !box) {
      setFound(null);
      return;
    }
    let pointer = false;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const read = () => {
      const root = bodyRoot(box);
      const selection = document.getSelection();
      const anchor = root && !pointer ? selectionAnchor(root, lines, selection) : null;
      const rect = anchor && selection && selection.rangeCount > 0 ? selection.getRangeAt(0).getBoundingClientRect() : null;
      setFound(anchor && rect ? { anchor, rect } : null);
    };
    const later = () => {
      if (timer) clearTimeout(timer);
      timer = setTimeout(read, 120);
    };
    const down = (event: MouseEvent) => {
      if (event.target instanceof Element && event.target.closest("[data-reading-comment-button]")) return;
      pointer = true;
      setFound(null);
    };
    const up = () => {
      if (!pointer) return;
      pointer = false;
      later();
    };
    const scrolled = () => setFound(null);
    document.addEventListener("selectionchange", later);
    box.addEventListener("mousedown", down);
    document.addEventListener("mouseup", up);
    box.addEventListener("scroll", scrolled, true);
    return () => {
      if (timer) clearTimeout(timer);
      document.removeEventListener("selectionchange", later);
      box.removeEventListener("mousedown", down);
      document.removeEventListener("mouseup", up);
      box.removeEventListener("scroll", scrolled, true);
    };
  }, [box, lines, enabled]);
  return { anchor: found?.anchor ?? null, rect: found?.rect ?? null, clear: () => setFound(null) };
}

/** The thread whose marked words a click in the reading view landed on (none while text is being selected). */
export function clickedThread(drawn: readonly DrawnMark[], event: { clientX: number; clientY: number; target: EventTarget | null }): string | null {
  const selection = document.getSelection();
  if (selection && !selection.isCollapsed) return null;
  return threadAt(drawn, event.clientX, event.clientY, event.target);
}
