/**
 * M121 (WIKI.md §3, §7, §9.1): one Docs page — breadcrumbs (an ancestor I cannot read is 「…」 and leads nowhere), the
 * icon and title, 「閲覧 | 編集」, the body drawn as a canvas is (`page:` links with their current titles, files, images,
 * tables, math), the outline on the right, then its child pages and 「このページへのリンク」. Editing is the canvas
 * editor (Markdown, the toolbar, the preview beside it scrolling with it) plus `[[` and the `/` menu; it saves itself
 * like a canvas (merge, conflict choices, retries) on the wiki endpoints. A page someone else edits comes in while
 * nothing is typed here. Offline, the page as last read shows read only.
 * M150 (WIKI.md §22.6, §27): 「編集」 is the 見たまま editor (PageEditor.tsx, loaded lazily) unless I chose Markdown
 * (users.docs_editor_mode); the page's 「見たまま / Markdown」 switch changes the setting, the caret kept on its line.
 * M154 (WIKI.md §30.1): Enter in the title puts the caret at the start of the body (from the reading view it opens
 * the editor there); ↑ on the body's first line (← at its very start) goes back to the end of the title.
 * M157 (WIKI.md §33): the cover (PageCover.tsx) and 「アイコンを追加 / カバーを追加」 over the title, the page's look for
 * everyone (⋯ → フォント・小さな文字・全幅), the lock (🔒 in the bar, a banner with 「ロックを解除」 for full access; a
 * locked page never opens its editor), ☆ 「お気に入り」, 「移動先…」, who else is on the page (PagePresence.tsx) and
 * 「最終更新」 in the bar while editing.
 * M226 (WIKI.md §34.11): comments (ui/PageComments.tsx): 💬 in the bar (the open threads, a dot while one is unread)
 * opens the panel on the right; a selection's 「コメント」 (floating over it in the reading view, on the editor's toolbar;
 * ⌘⇧M) starts a thread on those words, 「コメントを追加」 over the title one on the whole page. The open threads' words are
 * marked (CSS highlights in the reading view, decorations in the 見たまま editor; never in the body; none in Markdown).
 * M234 (WIKI.md §34.23): ⋯ 「書き出し」 — PDF（印刷）, HTML (ui/DocExportMenu.tsx; 「子ページも含める」) and Markdown.
 */
import { Bell, BellOff, ChevronRight, CloudOff, Copy, CopyPlus, FilePlus2, Globe, History, ImagePlus, Info, LayoutTemplate, Link2, ListTree, Loader2, Lock, LockOpen, MoreHorizontal, MoveRight, Share2, SmilePlus, Star, Table2, Trash2 } from "lucide-react";
import { lazy, type MutableRefObject, type ReactNode, Suspense, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";

import { describeError } from "../api/errors";
import type { PageContent, PageFont, PageItem, PageOut } from "../api/types";
import type { AppController } from "../state/app";
import type { PageSaver } from "../sync/wiki";
import { isPlainEnter } from "./ime";
import { CanvasBody, jumpToHeading } from "./CanvasBody";
import { CanvasEditor } from "./CanvasEditor";
import { DocHistoryDialog, type HistoryFocus, type HistorySource } from "./CanvasHistory";
import { ConflictDialog, ExpiredDialog, SaveState } from "./CanvasPane";
import { stripTaskMarkers } from "./canvasMarkers";
import { outline, toggleTaskLine } from "./canvasText";
import { useCompact } from "./compact";
import { pageRights } from "./docsAccess";
import { DatabaseView } from "./DatabaseView";
import { DocExportMenu, useDocExport } from "./DocExportMenu";
import { docsPaneMode, readDocsPaneWidth, showsOutline } from "./docsLayout";
import { DocsPaneContext, type DocsPaneHost, useWidth } from "./DocsPanes";
import type { ExportRoot } from "./docExportCollect";
import { applyTemplate, createChildRef, createPage, firstViewId, lookupDatabases, lookupPages, pageTitle, setFavorite, setFollowing, trashPage, updatePage, wikiCall } from "./docsActions";
import { DuplicateDialog, type DuplicateMode, TemplateBanner, TemplateGallery } from "./DocsTemplates";
import { PageInfoDialog } from "./DocsPageInfo";
import { DocPublishDialog, PublicMark } from "./DocPublish";
import { RowProperties } from "./RowProperties";
import { PageRow } from "./DocsDialogs";
import { useWikiHub } from "./DocsTree";
import { EmojiPicker } from "./EmojiPicker";
import { sinceLabel } from "./format";
import { PageIcon } from "./PageIcon";
import { CoverPicker, PageCover } from "./PageCover";
import type { PageEditorHandle } from "./PageEditor";
import { PagePeople, usePageEditors, usePagePresence } from "./PagePresence";
import { caretColor } from "./remoteCarets";
import { CO_EDITING_SAVE_MS } from "../sync/wikiPresence";
import type { CanvasCaret } from "../sync/types";
import { AddPageComment, clickedThread, type CommentDraft, CommentsButton, CommentsPanel, SelectionCommentButton, usePageComments, useReadingMarks, useReadingSelection } from "./PageComments";
import { commentMarks, type NewAnchor } from "./commentAnchors";
import { desktopPageEditorEnv, pageDateReminders } from "./pageEditorDesktopEnv";
import { PageFindBar, type PageFindHandle, usePageFindKeys } from "./PageFind";
import { CANVAS_SPLIT_DEFAULT, CANVAS_SPLIT_MAX, CANVAS_SPLIT_MIN, clampCanvasSplit, type DocsEditorMode, docsEditorModeOf, readCanvasSplit, writeCanvasSplit } from "./prefs";
import { Button, cn, Menu, MenuCheckboxItem, MenuContent, MenuItem, MenuLabel, MenuSeparator, MenuTrigger, PopoverContent, PopoverRoot, PopoverTrigger } from "./primitives";
import { useCanvasScrollSync } from "./useCanvasScrollSync";
import { t } from "../i18n";

type Mode = "view" | "edit";

/** M239: a page bar narrower than this folds the breadcrumbs' ancestors into one 「…」 menu. */
const CRUMBS_FOLD_BELOW = 640;

/** M150: the 見たまま editor, its own chunk (TipTap with it): loaded the first time a page is edited that way. */
const LazyPageEditor = lazy(() => import("./PageEditor"));

export function DocPage({ controller, pageId, onOpenPage, onBack, startEditing = false, onShare, onMoveTo, onTrash, onAddChild, embedded = false, onClosed, onUseTemplate, leading = null, trailing = null }: {
  controller: AppController;
  pageId: string;
  onOpenPage: (pageId: string) => void;
  /** A phone's ← (the tree). */
  onBack?: (() => void) | null;
  /** A page just made here opens in the editor. */
  startEditing?: boolean;
  onShare: (page: Pick<PageItem, "id" | "title" | "icon">) => void;
  /** M157: 「移動先…」 (DocsView's search dialog; absent: not offered here). */
  onMoveTo?: (page: Pick<PageItem, "id" | "title" | "icon">) => void;
  onTrash: (page: PageItem) => void;
  onAddChild: (parentId: string) => void;
  /** M123: a database row beside its table (narrower, no outline). */
  embedded?: boolean;
  /** M123: the row went to the trash from here. */
  onClosed?: () => void;
  /** M145: 「このテンプレートでページを作成」 on a page template (DocsView opens its gallery's choice). */
  onUseTemplate?: (templateId: string) => void;
  /** M239: first in the page's bar (DocsView's 「サイドバーを開く」 while the tree is folded away). */
  leading?: ReactNode;
  /** M239: last in the page's bar (a database row's peek: ⤢ and ×, so the pane has one bar). */
  trailing?: ReactNode;
}) {
  const hub = useWikiHub(controller);
  const [saver, setSaver] = useState<PageSaver | null>(null);
  useEffect(() => {
    if (!hub) return;
    const held = hub.hold(pageId);
    setSaver(held.saver);
    return held.release;
  }, [hub, pageId]);
  if (!hub || !saver) return <Centre><Loader2 size={22} className="animate-spin text-muted" /></Centre>;
  return <PageView key={pageId} controller={controller} saver={saver} pageId={pageId} onOpenPage={onOpenPage} onBack={onBack ?? null} startEditing={startEditing} onShare={onShare} onMoveTo={onMoveTo} onTrash={onTrash} onAddChild={onAddChild} embedded={embedded} onClosed={onClosed} onUseTemplate={onUseTemplate} leading={leading} trailing={trailing} />;
}

function Centre({ children }: { children: ReactNode }) {
  return <div className="flex flex-1 flex-col items-center justify-center gap-2 px-6 py-10 text-center text-sm text-muted">{children}</div>;
}

function PageView({ controller, saver, pageId, onOpenPage, onBack, startEditing, onShare, onMoveTo, onTrash, onAddChild, embedded, onClosed, onUseTemplate, leading, trailing }: {
  controller: AppController;
  saver: PageSaver;
  pageId: string;
  onOpenPage: (pageId: string) => void;
  onBack: (() => void) | null;
  startEditing: boolean;
  onShare: (page: Pick<PageItem, "id" | "title" | "icon">) => void;
  onMoveTo?: (page: Pick<PageItem, "id" | "title" | "icon">) => void;
  onTrash: (page: PageItem) => void;
  onAddChild: (parentId: string) => void;
  embedded: boolean;
  onClosed?: () => void;
  onUseTemplate?: (templateId: string) => void;
  leading: ReactNode;
  trailing: ReactNode;
}) {
  const hub = useWikiHub(controller)!;
  const compact = useCompact() || embedded;
  // M239 (MOBILE_UI.md §34): the page's width (its right-hand panes stand beside it or float over it), the content
  // column's (the outline only where the reading width stays), and where a database row's peek goes.
  const [areaRef, area] = useWidth<HTMLDivElement>();
  const [columnRef, column] = useWidth<HTMLDivElement>();
  const [barRef, barWidth] = useWidth<HTMLDivElement>();
  const [paneHost, setPaneHost] = useState<HTMLElement | null>(null);
  useSyncExternalStore((listener) => saver.subscribe(listener), () => saver.revision);
  useEffect(() => {
    const onHide = () => {
      if (document.visibilityState === "hidden") void saver.flush();
    };
    document.addEventListener("visibilitychange", onHide);
    return () => document.removeEventListener("visibilitychange", onHide);
  }, [saver]);
  // WIKI.md §29.3: ⌘F / Ctrl+F finds in this page (the app has no other find for it).
  const sectionRef = useRef<HTMLElement>(null);
  const [finding, setFinding] = useState(false);
  const find = useRef<PageFindHandle | null>(null);
  usePageFindKeys(sectionRef, embedded, finding, () => {
    if (finding) find.current?.focus();
    else setFinding(true);
  }, (step) => find.current?.step(step));

  const cached: PageOut | null = hub.cachedPage(pageId);
  const listed = hub.page(pageId);
  const loaded = saver.canvas;
  // The newest of the tree's metadata, the loop's answer and the page as last read.
  const meta: PageItem | PageContent | PageOut | null = [listed, loaded, cached].filter((p): p is PageItem => !!p).sort((a, b) => b.version - a.version)[0] ?? null;
  const rights = pageRights(meta, controller.isGuest);
  // M157 (WIKI.md §33): a locked page changes nothing of itself until someone with full access unlocks it (the server
  // refuses with 409 wiki_page_locked); it never opens its editor here.
  const locked = !!meta?.locked;
  const canWrite = rights.edit && !locked;
  const offlineCopy = !loaded && cached && (saver.status === "offline" || saver.status === "loading");
  const text = loaded ? saver.text : offlineCopy ? cached!.body : "";
  const [mode, setMode] = useState<Mode>(startEditing ? "edit" : "view");
  const editing = canWrite && mode === "edit" && !!loaded && saver.status !== "gone";
  useEffect(() => {
    if (locked) setMode("view");
  }, [locked]);
  // M157: who else is on the page sees me here (editing while the editor is open).
  usePagePresence(controller, pageId, loaded && saver.status !== "gone" ? (editing ? "editing" : "viewing") : null);
  const starred = hub.isFavorite(pageId);
  useEffect(() => {
    if (hub.favorites === null) void hub.loadFavorites();
  }, [hub]);
  // M228 (WIKI.md §34.19): whether I follow the page (⋯ 「フォロー」 / 「フォローをやめる」).
  const following = hub.isFollowing(pageId);
  // M228: the other editors here — their carets in the 見たまま editor, mine to them; while one of them edits, my edits
  // are saved after 0.8 s instead of 2 s (their words reach me sooner too).
  const otherEditors = usePageEditors(controller, pageId);
  const coEditing = editing && otherEditors.length > 0;
  useEffect(() => {
    if (!coEditing) return;
    saver.setDebounce(CO_EDITING_SAVE_MS);
    return () => saver.setDebounce(null);
  }, [coEditing, saver]);
  const editorCarets = useMemo(() => {
    const engine = controller.engine;
    return {
      marks: otherEditors.filter((p) => p.caret).map((p) => ({ userId: p.userId, name: controller.store.users.get(p.userId)?.display_name ?? t("common.member"), color: caretColor(p.userId), caret: p.caret! })),
      onCaret: (caret: CanvasCaret | null) => {
        if (engine && typeof engine.setPageCaret === "function") engine.setPageCaret(pageId, caret);
      },
    };
  }, [otherEditors, controller, pageId]);
  const [historyOpen, setHistoryOpen] = useState(false);
  // M228: an activity item's 「変更を見る」 opens the history on its newest version against where its changes started.
  const [historyFocus, setHistoryFocus] = useState<HistoryFocus | null>(null);
  const historyRequest = controller.openHistoryRequest;
  useEffect(() => {
    if (!historyRequest || historyRequest.pageId !== pageId.toLowerCase()) return;
    controller.openHistoryRequest = null;
    setHistoryFocus({ revId: historyRequest.revId, sinceRevId: historyRequest.sinceRevId });
    setHistoryOpen(true);
  }, [historyRequest, controller, pageId]);
  // M224 (WIKI.md §34.3-6): ⋯ 「ページの情報」.
  const [infoOpen, setInfoOpen] = useState(false);
  // M236 (WIKI.md §34.25): ⋯ 「リンクで公開」 and the bar's 🌐 (the page as last read; after a change here, read again).
  const [publishOpen, setPublishOpen] = useState(false);
  const [publicNow, setPublicNow] = useState<boolean | null>(null);
  const isPublic = publicNow ?? !!cached?.public_link;
  const recheckPublic = () => {
    void controller.api?.wikiPage(pageId).then((page) => {
      if (page) setPublicNow(!!page.public_link);
    }).catch(() => undefined);
  };
  const [conflictOpen, setConflictOpen] = useState(true);
  // M226 (WIKI.md §34.11): the page's comments, their panel, the thread shown and a new thread being written.
  const comments = usePageComments(controller, pageId, !!loaded);
  const commentsOn = comments.supported && !!loaded && !!controller.api;
  const [commentsOpen, setCommentsOpen] = useState(false);
  const [activeThread, setActiveThread] = useState<string | null>(null);
  const [commentDraft, setCommentDraft] = useState<CommentDraft | null>(null);
  const marks = useMemo(() => commentMarks(comments.data?.threads ?? []), [comments.data]);
  const openRequest = controller.openCommentRequest;
  const [jumpPending, setJumpPending] = useState<string | null>(null);
  useEffect(() => {
    if (!openRequest || openRequest.pageId !== pageId.toLowerCase()) return;
    controller.openCommentRequest = null;
    setCommentsOpen(true);
    setActiveThread(openRequest.threadId);
    setJumpPending(openRequest.threadId);
  }, [openRequest, controller, pageId]);
  // M150: 見たまま or Markdown (mine, users.docs_editor_mode); switching keeps the caret's line.
  const me = useSyncExternalStore((listener) => controller.store.subscribe(listener), () => controller.store.me);
  const editorMode = docsEditorModeOf(me);
  const pageEditor = useRef<PageEditorHandle | null>(null);
  const markdownCaret = useRef<(() => number) | null>(null);
  const [caretLine, setCaretLine] = useState<number | null>(null);
  const switchEditor = (next: DocsEditorMode) => {
    if (next === editorMode) return;
    if (editorMode === "wysiwyg") {
      pageEditor.current?.commit();
      setCaretLine(pageEditor.current?.caretLine() ?? null);
    } else setCaretLine(markdownCaret.current?.() ?? null);
    void controller.setDocsEditorMode(next);
  };
  // M154: Enter in the title → the start of the body (the editor opened there from the reading view); ↑ at the body's
  // first line → the end of the title.
  const titleRow = useRef<TitleHandle | null>(null);
  const focusTitle = () => titleRow.current?.focus();
  const enterBody = () => {
    if (editing) {
      if (editorMode === "wysiwyg") pageEditor.current?.focusStart();
      else if (editorArea) {
        editorArea.focus();
        editorArea.setSelectionRange(0, 0);
      }
      return;
    }
    if (!canWrite || !loaded || saver.status === "gone") return;
    setCaretLine(0);
    setMode("edit");
  };
  // M145 (WIKI.md §22.3): 「複製」 / 「テンプレートとして保存」 and an empty page's 「テンプレートから始める」.
  const [duplicating, setDuplicating] = useState<DuplicateMode | null>(null);
  const [applying, setApplying] = useState(false);
  useEffect(() => {
    if (saver.status === "conflict" || saver.status === "expired") setConflictOpen(true);
  }, [saver.status]);

  const onToggleTask = canWrite && loaded && saver.status !== "gone"
    ? (line: number, done: boolean) => {
        const next = toggleTaskLine(saver.text, line, done);
        if (next === null) return;
        saver.edit(next, true);
        void saver.flush();
      }
    : null;

  const headings = useMemo(() => outline(text), [text]);
  const [editorArea, setEditorArea] = useState<HTMLTextAreaElement | null>(null);
  const [previewBox, setPreviewBox] = useState<HTMLDivElement | null>(null);
  const markdownEditing = editing && editorMode === "markdown";
  const wysiwygEditing = editing && editorMode === "wysiwyg";
  // M226: the reading view's marks and selection; the editor gets its marks through `comments` below.
  const [readingBox, setReadingBox] = useState<HTMLDivElement | null>(null);
  const drawnMarks = useReadingMarks(readingBox, text, marks, activeThread, commentsOn && !editing);
  const readingSelection = useReadingSelection(readingBox, text, commentsOn && !editing);
  const startRangeComment = (anchor: NewAnchor) => {
    setCommentDraft({ kind: "range", anchor, revId: saver.canvas?.head_rev_id ?? meta?.head_rev_id ?? null });
    setActiveThread(null);
    setCommentsOpen(true);
    readingSelection.clear();
  };
  const openThread = (threadId: string) => {
    setCommentsOpen(true);
    setActiveThread(threadId);
  };
  const jumpToThread = (threadId: string) => {
    if (wysiwygEditing) {
      sectionRef.current?.querySelector(`[data-wysiwyg-page] [data-comment-thread="${threadId}"]`)?.scrollIntoView?.({ block: "center", behavior: "smooth" });
      return;
    }
    const mark = drawnMarks.current.find((drawn) => drawn.threadId === threadId);
    const at = mark?.range.startContainer;
    (at instanceof Element ? at : at?.parentElement)?.scrollIntoView?.({ block: "center", behavior: "smooth" });
  };
  useEffect(() => {
    if (!jumpPending || !comments.data) return;
    setJumpPending(null);
    requestAnimationFrame(() => jumpToThread(jumpPending));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [jumpPending, comments.data]);
  // ⌘⇧M in the reading view: a thread on the selection (the editor takes it itself).
  useEffect(() => {
    const section = sectionRef.current;
    if (!section || !commentsOn || editing) return;
    const onKey = (event: KeyboardEvent) => {
      if (!(event.metaKey || event.ctrlKey) || !event.shiftKey || event.altKey || event.key.toLowerCase() !== "m" || event.isComposing) return;
      if (!readingSelection.anchor) return;
      event.preventDefault();
      startRangeComment(readingSelection.anchor);
    };
    section.addEventListener("keydown", onKey);
    document.addEventListener("keydown", onKey);
    return () => {
      section.removeEventListener("keydown", onKey);
      document.removeEventListener("keydown", onKey);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [commentsOn, editing, readingSelection.anchor]);
  const editorComments = useMemo(() => (commentsOn ? { marks, active: activeThread, onComment: (anchor: NewAnchor) => startRangeComment(anchor), onOpen: openThread } : undefined),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [commentsOn, marks, activeThread]);
  const commentRights = { me: controller.store.me?.id ?? null, edit: rights.edit, manage: rights.manage };
  useCanvasScrollSync(markdownEditing && !compact ? editorArea : null, markdownEditing && !compact ? previewBox : null, saver.text);
  const showOutline = !compact && !editing && headings.length >= 3 && meta?.kind !== "database" && !(commentsOpen && commentsOn) && showsOutline(column);
  // M239: a row's peek decides beside / over the page knowing the comments beside it already.
  const commentsBeside = commentsOn && commentsOpen && !compact && docsPaneMode(area, readDocsPaneWidth("comments")) === "side" ? readDocsPaneWidth("comments") : 0;
  const paneContext = useMemo<DocsPaneHost | null>(() => (embedded ? null : { host: paneHost, area, reserved: commentsBeside }), [embedded, paneHost, area, commentsBeside]);

  const children = hub.tree().children.get(pageId) ?? (hub.hasTree ? [] : cached?.children ?? []);
  const crumbs = cached?.breadcrumbs ?? [];
  const title = pageTitle(meta, t("docs.untitled"));

  // M153a: the editor sees the app through PageEditorEnv (the same editor is bundled for the phones).
  const editorEnv = useMemo(() => desktopPageEditorEnv(controller, pageId), [controller, pageId]);
  // M233: my reminders on the date chips of the reading view and the Markdown mode's preview (edits saved first).
  const dateReminders = useMemo(() => pageDateReminders(controller, pageId, () => saver.flush()), [controller, pageId, saver]);
  const docLinks = useMemo(() => ({
    lookup: (q: string) => lookupPages(controller, q),
    createChild: () => createChildRef(controller, pageId),
    createDatabase: () => createChildRef(controller, pageId, "database"),
    lookupDatabases: (q: string) => lookupDatabases(controller, q),
    embedView: (databaseId: string) => firstViewId(controller, databaseId),
  }), [controller, pageId]);
  const kind = meta?.kind ?? "page";
  const isTemplate = !!meta?.is_template;
  // M157: the page's look (everyone sees the same) and its cover.
  const font: PageFont = meta?.font ?? "default";
  const fullWidth = !!meta?.full_width && !embedded;
  const coverId = meta?.cover_attachment_id ?? null;
  const setLook = (patch: { font?: PageFont; small_text?: boolean; full_width?: boolean }) => void updatePage(controller, pageId, patch);
  const setLocked = async (on: boolean) => {
    const page = await updatePage(controller, pageId, { locked: on });
    if (page) controller.setNotice(on ? t("docs.lock.badge") : t("docs.lock.unlock"));
  };
  const coverPicker = canWrite && loaded && !coverId ? (
    <CoverPicker controller={controller} pageId={pageId} body={text} current={null} trigger={(
      <button type="button" className="inline-flex h-7 items-center gap-1 rounded-md px-1.5 text-xs text-muted hover:bg-ink/6 hover:text-ink" data-add-cover="">
        <ImagePlus size={14} /> {t("docs.cover.add")}
      </button>
    )} />
  ) : null;
  // M226: 「コメントを追加」 over the title (a comment on the whole page).
  const addComment = commentsOn && saver.status !== "gone" ? <AddPageComment onClick={() => {
    setCommentDraft({ kind: "page" });
    setActiveThread(null);
    setCommentsOpen(true);
  }} /> : null;
  const cover = coverId ? <PageCover controller={controller} pageId={pageId} coverId={coverId} offset={meta?.cover_offset ?? 50} body={text} canEdit={canWrite && !!loaded} compact={compact} /> : null;
  // A template is not in the tree: the page as read is what the trash and the dialogs take.
  const item: PageItem | null = listed ?? (meta && "my_level" in meta ? meta : null);
  const setTemplate = async (on: boolean) => {
    const page = await updatePage(controller, pageId, { is_template: on });
    if (page) controller.setNotice(on ? t("docs.tpl.madeRow", { title: pageTitle(page, t("docs.untitled")) }) : t("docs.tpl.unsetDone", { title: pageTitle(page, t("docs.untitled")) }));
  };
  const useTemplate = async () => {
    if (onUseTemplate) {
      onUseTemplate(pageId);
      return;
    }
    const page = await createPage(controller, { parentId: null, access: "workspace", template: { kind: "page", id: pageId } });
    if (page) onOpenPage(page.id);
  };
  const databaseId = kind === "row" ? [...crumbs].reverse().find((c) => c.readable)?.id ?? null : null;
  const trashRow = async () => {
    if (!(await trashPage(controller, pageId))) return;
    controller.setNotice(t("docs.db.rowTrashed"));
    if (onClosed) onClosed();
    else if (databaseId) onOpenPage(databaseId);
  };
  const addDatabase = async () => {
    const siblings = hub.tree().children.get(pageId) ?? [];
    const page = await createPage(controller, { parentId: pageId, kind: "database", afterId: siblings[siblings.length - 1]?.id ?? null });
    if (page) onOpenPage(page.id);
  };

  const history: HistorySource | null = meta ? {
    id: pageId,
    title,
    headRevId: meta.head_rev_id,
    list: (cursor) => wikiCall(controller, (api) => api.wikiRevisions(pageId, cursor)),
    get: (revisionId) => wikiCall(controller, (api) => api.wikiRevision(pageId, revisionId)),
    restore: async (revisionId) => {
      const page = await wikiCall(controller, (api) => api.restoreWikiRevision(pageId, revisionId, crypto.randomUUID()));
      if (!page) return null;
      hub.upsert(page);
      saver.remoteVersion(page.version);
      return page.head_rev_id;
    },
    label: (revisionId, label) => wikiCall(controller, (api) => api.labelWikiRevision(pageId, revisionId, label)),
    erase: (revisionId) => wikiCall(controller, (api) => api.eraseWikiRevision(pageId, revisionId)),
  } : null;

  const exportMarkdown = async () => {
    const markdown = await wikiCall(controller, (api) => api.exportWikiPage(pageId));
    if (markdown === null) return;
    await controller.saveFile(`${title.replace(/[\\/:*?"<>|]+/g, "_") || "page"}.md`, new Blob([markdown], { type: "text/markdown" }));
  };
  // M234: the page as this screen has it (its body with edits not saved yet).
  const exporter = useDocExport(controller);
  const exportRoot = (): ExportRoot => ({
    id: pageId,
    parentId: meta?.parent_id ?? null,
    kind,
    title,
    icon: meta?.icon ?? null,
    body: text,
    coverId,
    coverOffset: meta?.cover_offset ?? 50,
    font,
    smallText: !!meta?.small_text,
    updatedBy: meta?.updated_by ?? null,
    updatedAt: meta?.updated_at ?? null,
  });

  const notice = saver.status === "gone"
    ? { text: t("docs.goneNote"), tone: "warn" as const }
    : saver.status === "blocked"
      ? { text: t("canvas.blockedNote", { error: describeError(saver.error) }), tone: "warn" as const }
      : offlineCopy
        ? { text: t("docs.offlineCopy"), tone: "info" as const }
        : loaded && !rights.edit
          ? { text: t("docs.readOnlyNote"), tone: "info" as const }
          : null;
  const lockedBy = meta?.locked_by ? controller.store.users.get(meta.locked_by)?.display_name ?? t("common.member") : t("common.member");
  const lockText = locked && meta ? t(kind === "database" ? "docs.lock.bannerDatabase" : "docs.lock.banner", { who: lockedBy, when: sinceLabel(meta.locked_at ?? meta.updated_at) }) : null;

  if (!loaded && !offlineCopy) {
    if (saver.status === "gone" || saver.status === "blocked") {
      return (
        <section className="flex min-h-0 flex-1 flex-col" aria-label={t("docs.page")}>
          {onBack && <div className="flex h-11 items-center border-b border-line px-2"><Button variant="ghost" size="sm" onClick={onBack}>{t("common.back")}</Button></div>}
          <Centre>
            <strong className="text-base text-ink">{t("docs.notFound")}</strong>
            <span>{t("docs.notFoundText")}</span>
          </Centre>
        </section>
      );
    }
    return <Centre>{saver.status === "offline" ? <><CloudOff size={22} /> {t("docs.offlineNoCopy")}</> : <Loader2 size={22} className="animate-spin" />}</Centre>;
  }

  return (
    <section ref={sectionRef} aria-label={t("docs.pageWithTitle", { title })} className="relative flex min-h-0 flex-1 flex-col" data-doc-page={pageId}>
      {finding && <PageFindBar section={sectionRef} handle={find} onClose={() => setFinding(false)} className="absolute right-3 top-12 z-20" />}
      <div ref={barRef} className="@container/bar flex h-11 shrink-0 items-center gap-1.5 border-b border-line px-2" data-page-bar="">
        {leading}
        {onBack && (
          <button type="button" aria-label={t("common.back")} className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg hover:bg-ink/6" onClick={onBack}>
            <ChevronRight size={18} className="rotate-180" />
          </button>
        )}
        <Breadcrumbs controller={controller} crumbs={crumbs} title={title} icon={meta?.icon ?? null} onOpenPage={onOpenPage} collapse={barWidth > 0 && barWidth < CRUMBS_FOLD_BELOW} />
        {locked && (
          <span className="inline-flex shrink-0 items-center text-muted" title={lockText ?? undefined} aria-label={t("docs.lock.badge")} data-page-locked="">
            <Lock size={14} />
          </span>
        )}
        {isPublic && saver.status !== "gone" && <PublicMark onOpen={rights.manage && !controller.isGuest ? () => setPublishOpen(true) : null} />}
        <div className="min-w-0 flex-1" />
        {editing && !compact && meta && <LastEdited controller={controller} page={meta} />}
        <PagePeople controller={controller} pageId={pageId} />
        {loaded && <SaveState saver={saver} onOpenConflict={() => setConflictOpen(true)} />}
        {commentsOn && meta && saver.status !== "gone" && (
          <CommentsButton count={comments.data?.open_count ?? 0} unread={(comments.data?.unread_count ?? 0) > 0} open={commentsOpen} onClick={() => setCommentsOpen((open) => !open)} />
        )}
        {meta && (
          <button type="button" title={t("canvas.history")} aria-label={t("canvas.history")} onClick={() => setHistoryOpen(true)} className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-ink transition-colors hover:bg-ink/6 max-md:hidden @max-[560px]/bar:hidden">
            <History size={16} />
          </button>
        )}
        {canWrite && loaded && saver.status !== "gone" && (
          <div role="tablist" aria-label={t("canvas.mode")} className="flex shrink-0 rounded-lg bg-panel-2 p-0.5 text-xs font-medium">
            {(["view", "edit"] as const).map((value) => (
              <button key={value} type="button" role="tab" aria-selected={mode === value} onClick={() => { setCaretLine(null); setMode(value); }} className={cn("rounded-md px-2.5 py-1 transition-colors", mode === value ? "bg-canvas text-ink shadow-sm" : "text-muted hover:text-ink")}>
                {value === "edit" ? t("canvas.edit") : t("canvas.view")}
              </button>
            ))}
          </div>
        )}
        {editing && (
          <div role="group" aria-label={t("docs.editorMode.label")} className="flex shrink-0 rounded-lg border border-line p-0.5 text-xs font-medium" data-editor-mode={editorMode}>
            {(["wysiwyg", "markdown"] as const).map((value) => (
              <button key={value} type="button" aria-pressed={editorMode === value} title={value === "wysiwyg" ? t("docs.editorMode.wysiwygTitle") : t("docs.editorMode.markdownTitle")} onClick={() => switchEditor(value)} className={cn("rounded-md px-2 py-0.5 transition-colors", editorMode === value ? "bg-accent-soft text-ink" : "text-muted hover:text-ink")}>
                {value === "wysiwyg" ? t("docs.editorMode.wysiwyg") : t("docs.editorMode.markdown")}
              </button>
            ))}
          </div>
        )}
        {meta && saver.status !== "gone" && kind !== "row" && (
          <button type="button" onClick={() => onShare({ id: pageId, title, icon: meta.icon })} className="inline-flex h-8 shrink-0 items-center gap-1 rounded-lg px-2 text-xs font-medium text-ink transition-colors hover:bg-ink/6" title={rights.share ? t("docs.share.button") : t("docs.share.see")}>
            <Share2 size={15} />
            <span className="max-md:sr-only @max-[720px]/bar:sr-only">{t("docs.share.button")}</span>
          </button>
        )}
        {meta && saver.status !== "gone" && (
          <button type="button" aria-pressed={starred} onClick={() => void setFavorite(controller, pageId, !starred)} title={starred ? t("docs.favorite.remove") : t("docs.favorite.add")} aria-label={starred ? t("docs.favorite.remove") : t("docs.favorite.add")}
            className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-ink transition-colors hover:bg-ink/6 max-md:hidden @max-[560px]/bar:hidden" data-favorite-toggle="">
            <Star size={16} className={cn(starred && "fill-amber-400 text-amber-500")} />
          </button>
        )}
        {meta && (
          <Menu>
            <MenuTrigger asChild>
              <button type="button" aria-label={t("docs.actions")} title={t("docs.actions")} className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-ink transition-colors hover:bg-ink/6">
                <MoreHorizontal size={18} />
              </button>
            </MenuTrigger>
            <MenuContent align="end">
              {canWrite && loaded && kind !== "database" && (
                <>
                  <MenuLabel>{t("docs.style.title")}</MenuLabel>
                  <div role="group" aria-label={t("docs.style.title")} className="grid grid-cols-3 gap-1 px-1.5 pb-1">
                    {(["default", "serif", "mono"] as const).map((value) => (
                      <button key={value} type="button" aria-pressed={font === value} onClick={() => setLook({ font: value })} data-font-choice={value}
                        className={cn("flex flex-col items-center rounded-lg border px-2 py-1 text-[11px] text-muted hover:bg-panel", font === value ? "border-accent text-accent" : "border-transparent")}>
                        <span className={cn("text-lg leading-6 text-ink", value === "serif" && "font-serif", value === "mono" && "font-mono")}>Ag</span>
                        {t(`docs.style.font.${value}`)}
                      </button>
                    ))}
                  </div>
                  <MenuCheckboxItem checked={!!meta.small_text} onCheckedChange={(on) => setLook({ small_text: on })} onSelect={(event) => event.preventDefault()}>{t("docs.style.smallText")}</MenuCheckboxItem>
                  {!embedded && <MenuCheckboxItem checked={!!meta.full_width} onCheckedChange={(on) => setLook({ full_width: on })} onSelect={(event) => event.preventDefault()}>{t("docs.style.fullWidth")}</MenuCheckboxItem>}
                  <MenuSeparator />
                </>
              )}
              <MenuItem onSelect={() => void controller.copyPageLink(pageId)}><Link2 size={14} /> {t("canvas.copyLink")}</MenuItem>
              {saver.status !== "gone" && (
                <MenuItem onSelect={() => void setFavorite(controller, pageId, !starred)}><Star size={14} /> {starred ? t("docs.favorite.remove") : t("docs.favorite.add")}</MenuItem>
              )}
              {loaded && saver.status !== "gone" && (
                <MenuItem onSelect={() => void setFollowing(controller, pageId, !following)} title={following ? undefined : t("docs.follow.hint")} data-follow-toggle={following ? "on" : "off"}>
                  {following ? <BellOff size={14} /> : <Bell size={14} />} {following ? t("docs.follow.unfollow") : t("docs.follow.follow")}
                </MenuItem>
              )}
              <MenuItem onSelect={() => setHistoryOpen(true)}><History size={14} /> {t("canvas.historyMenu")}</MenuItem>
              {loaded && saver.status !== "gone" && <MenuItem onSelect={() => setInfoOpen(true)} data-page-info-open=""><Info size={14} /> {t("docs.info.menu")}</MenuItem>}
              <DocExportMenu exporter={exporter} root={exportRoot} hasChildren={kind === "page" && children.length > 0} onMarkdown={() => void exportMarkdown()} />
              {rights.manage && kind === "page" && !isTemplate && !controller.isGuest && saver.status !== "gone" && (
                <MenuItem onSelect={() => setPublishOpen(true)} data-publish-open=""><Globe size={14} /> {t("docs.publish.menu")}</MenuItem>
              )}
              {rights.edit && kind === "page" && !isTemplate && <MenuItem onSelect={() => onAddChild(pageId)}><FilePlus2 size={14} /> {t("docs.addChild")}</MenuItem>}
              {rights.edit && kind === "page" && !isTemplate && <MenuItem onSelect={() => void addDatabase()}><Table2 size={14} /> {t("docs.db.addDatabase")}</MenuItem>}
              {item && kind !== "database" && saver.status !== "gone" && <MenuItem onSelect={() => setDuplicating("copy")}><CopyPlus size={14} /> {t("docs.tpl.duplicate")}</MenuItem>}
              {item && kind === "page" && !isTemplate && !controller.isGuest && saver.status !== "gone" && <MenuItem onSelect={() => setDuplicating("template")}><LayoutTemplate size={14} /> {t("docs.tpl.saveAs")}</MenuItem>}
              {isTemplate && kind === "page" && <MenuItem onSelect={() => void useTemplate()}><FilePlus2 size={14} /> {t("docs.tpl.use")}</MenuItem>}
              {canWrite && kind === "row" && !isTemplate && <MenuItem onSelect={() => void setTemplate(true)}><LayoutTemplate size={14} /> {t("docs.tpl.makeRow")}</MenuItem>}
              {canWrite && isTemplate && <MenuItem onSelect={() => void setTemplate(false)}><LayoutTemplate size={14} /> {t("docs.tpl.unset")}</MenuItem>}
              {rights.manage && onMoveTo && !locked && kind !== "row" && !isTemplate && <MenuItem onSelect={() => onMoveTo({ id: pageId, title, icon: meta.icon })}><MoveRight size={14} /> {t("docs.moveTo.menu")}</MenuItem>}
              {rights.manage && saver.status !== "gone" && (
                <MenuItem onSelect={() => void setLocked(!locked)} data-lock-toggle="">
                  {locked ? <LockOpen size={14} /> : <Lock size={14} />} {locked ? t("docs.lock.unlock") : kind === "database" ? t("docs.lock.lockDatabase") : t("docs.lock.lock")}
                </MenuItem>
              )}
              {canWrite && kind === "row" && (
                <>
                  <MenuSeparator />
                  <MenuItem className="text-danger" onSelect={() => void trashRow()}><Trash2 size={14} /> {t("docs.db.trashRow")}</MenuItem>
                </>
              )}
              {rights.manage && item && kind !== "row" && !locked && (
                <>
                  <MenuSeparator />
                  <MenuItem className="text-danger" onSelect={() => onTrash(item)}><Trash2 size={14} /> {t("canvas.moveToTrash")}</MenuItem>
                </>
              )}
            </MenuContent>
          </Menu>
        )}
        {trailing}
      </div>
      {notice && (
        <div className={cn("flex shrink-0 items-center gap-2 border-b border-line px-4 py-1.5 text-xs", notice.tone === "warn" ? "bg-warning/10 text-ink" : "bg-panel text-muted")}>
          {notice.text}
          {(saver.status === "gone" || saver.status === "blocked") && (
            <button type="button" className="ml-auto inline-flex shrink-0 items-center gap-1 text-accent hover:underline" onClick={() => void controller.copyMessageText(stripTaskMarkers(saver.text))}>
              <Copy size={12} /> {t("canvas.copyBody")}
            </button>
          )}
        </div>
      )}
      {lockText && (
        <div className="flex shrink-0 items-center gap-2 border-b border-line bg-panel px-4 py-1.5 text-xs text-muted" role="status" data-lock-banner="">
          <Lock size={13} className="shrink-0" />
          <span className="min-w-0 flex-1">{lockText}</span>
          {rights.manage ? (
            <button type="button" className="inline-flex shrink-0 items-center gap-1 font-medium text-accent hover:underline" onClick={() => void setLocked(false)}>
              <LockOpen size={12} /> {t("docs.lock.unlock")}
            </button>
          ) : (
            <span className="shrink-0 max-md:hidden">{t("docs.lock.askFull")}</span>
          )}
        </div>
      )}
      {isTemplate && kind === "page" && (
        <TemplateBanner kind="page" canEdit={rights.edit} isDefault={null} onUse={() => void useTemplate()} onUnset={() => void setTemplate(false)} onDefault={null} />
      )}
      <DocsPaneContext.Provider value={paneContext}>
      <div ref={areaRef} className="relative flex min-h-0 flex-1" data-page-area="">
      <div ref={columnRef} className="flex min-h-0 min-w-0 flex-1 flex-col">
      {editing && editorMode === "wysiwyg" ? (
        <div className="min-h-0 flex-1 overflow-y-auto" aria-label={t("docs.content")} data-wysiwyg-page="" data-find-root="" data-scroll-memory={embedded ? undefined : ""} {...lookAttrs(font, !!meta?.small_text)}>
          {cover}
          <article className={cn("mx-auto px-6 pb-16 pt-6 max-md:px-4 max-md:pt-4", fullWidth ? "max-w-none px-12" : "max-w-3xl", embedded && "px-4 pt-4")}>
            <TitleRow controller={controller} pageId={pageId} title={meta?.title ?? ""} icon={meta?.icon ?? null} editable onEnter={enterBody} handle={titleRow} addCover={coverPicker} addComment={addComment} />
            {kind === "row" && <RowProperties controller={controller} rowId={pageId} version={meta?.version ?? 0} onOpenPage={onOpenPage} template={isTemplate} />}
            <Suspense fallback={(
              <div className="mt-4" role="status" aria-label={t("docs.wysiwyg.loading")}>
                <CanvasBody body={saver.text} controller={controller} onToggleTask={null} />
              </div>
            )}>
              {/* M155: the formatting row takes the byline's place, so the body starts where the reading view's does. */}
              <LazyPageEditor key={pageId} env={editorEnv} saver={saver} links={docLinks} initialLine={caretLine} handle={pageEditor} onTitle={focusTitle} comments={editorComments} carets={editorCarets} className="mt-[3px]" />
            </Suspense>
          </article>
        </div>
      ) : editing ? (
        <>
          <TitleRow controller={controller} pageId={pageId} title={meta?.title ?? ""} icon={meta?.icon ?? null} editable compact onEnter={enterBody} handle={titleRow} />
          <EditorSplit compact={compact} editor={<CanvasEditor controller={controller} saver={saver} onTextArea={setEditorArea} doc={docLinks} initialCaretLine={caretLine} caretLineRef={markdownCaret} className="h-full min-w-0" />} preview={(
            <div ref={setPreviewBox} className="min-h-0 min-w-0 flex-1 overflow-y-auto" aria-label={t("canvas.previewLabel")} data-find-root="">
              <div className="mx-auto max-w-3xl px-6 py-4">
                <div className="mb-3 text-[11px] font-semibold uppercase tracking-wide text-muted">{t("composer.preview")}</div>
                <CanvasBody body={saver.text} controller={controller} onToggleTask={onToggleTask} dateReminders={dateReminders} />
              </div>
            </div>
          )} />
        </>
      ) : (
        <div className="flex min-h-0 flex-1">
          {/* M238: back / forward to this page returns to where it was read (useViewScrollMemory); not a database row's peek. */}
          <div className="min-h-0 flex-1 overflow-y-auto" aria-label={t("docs.content")} data-find-root="" data-scroll-memory={embedded ? undefined : ""} {...lookAttrs(font, !!meta?.small_text)}>
            {cover}
            <article className={cn("mx-auto px-6 py-6 max-md:px-4 max-md:py-4", kind === "database" || fullWidth ? "max-w-none" : "max-w-3xl", fullWidth && kind !== "database" && "px-12", embedded && "px-4 py-4")}>
              <TitleRow controller={controller} pageId={pageId} title={meta?.title ?? ""} icon={meta?.icon ?? null} editable={canWrite && !!loaded} onEnter={enterBody} handle={titleRow} addCover={coverPicker} addComment={addComment} />
              {meta && <Byline controller={controller} page={meta} />}
              {kind === "row" && <RowProperties controller={controller} rowId={pageId} version={meta?.version ?? 0} onOpenPage={onOpenPage} template={isTemplate} />}
              {text.trim() === "" ? (kind === "database" ? null : (
                <div className="mt-6 text-sm text-muted">
                  <p>{t("canvas.emptyBody")}{canWrite && loaded && <button type="button" className="text-accent hover:underline" onClick={() => setMode("edit")}>{t("canvas.startWriting")}</button>}</p>
                  {canWrite && loaded && kind === "page" && (
                    <Button size="sm" variant="secondary" className="mt-3" onClick={() => setApplying(true)}><LayoutTemplate size={14} /> {t("docs.tpl.applyTitle")}</Button>
                  )}
                </div>
              )) : (
                <div ref={setReadingBox} onClick={(event) => {
                  const threadId = commentsOn ? clickedThread(drawnMarks.current, event) : null;
                  if (threadId) openThread(threadId);
                }}>
                  <CanvasBody body={text} controller={controller} onToggleTask={offlineCopy ? null : onToggleTask} className="mt-5" dateReminders={offlineCopy ? null : dateReminders} />
                </div>
              )}
              {kind === "database" && (
                <DatabaseView controller={controller} databaseId={pageId} compact={compact} onOpenRowPage={onOpenPage}
                  renderPeek={(rowId, close, actions) => (
                    <DocPage key={rowId} controller={controller} pageId={rowId} onOpenPage={onOpenPage} onShare={onShare} onTrash={onTrash} onAddChild={onAddChild} embedded onClosed={close} trailing={actions} />
                  )}
                />
              )}
              {kind === "page" && !isTemplate && <ChildList controller={controller} pages={children} canAdd={rights.edit && !!loaded} onOpen={onOpenPage} onAdd={() => onAddChild(pageId)} />}
              <Backlinks controller={controller} pageId={pageId} version={meta?.version ?? 0} onOpen={onOpenPage} />
            </article>
          </div>
          {showOutline && (
            <nav aria-label={t("canvas.toc")} className="w-52 shrink-0 overflow-y-auto border-l border-line px-3 py-5 text-sm">
              <div className="mb-2 flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wide text-muted"><ListTree size={13} /> {t("canvas.toc")}</div>
              {headings.map((entry) => (
                <button
                  key={entry.line}
                  type="button"
                  className={cn("block w-full truncate rounded px-2 py-1 text-left text-muted hover:bg-panel hover:text-ink", entry.level === 2 && "pl-4", entry.level === 3 && "pl-6", entry.level === 4 && "pl-8")}
                  onClick={() => jumpToHeading(entry.line)}
                >
                  {entry.text}
                </button>
              ))}
            </nav>
          )}
        </div>
      )}
      </div>
      {commentsOn && commentsOpen && (
        <CommentsPanel
          controller={controller}
          pageId={pageId}
          comments={comments}
          rights={commentRights}
          draft={commentDraft}
          active={activeThread}
          compact={compact}
          area={area}
          markdownMode={markdownEditing}
          onDraftDone={() => setCommentDraft(null)}
          onActive={setActiveThread}
          onJump={jumpToThread}
          onClose={() => {
            setCommentsOpen(false);
            setCommentDraft(null);
            setActiveThread(null);
          }}
          beforeSend={wysiwygEditing ? async () => {
            pageEditor.current?.commit();
            await saver.flush();
            return saver.canvas?.head_rev_id ?? null;
          } : undefined}
        />
      )}
      {!embedded && <div ref={setPaneHost} className="contents" data-docs-pane-host="" />}
      </div>
      </DocsPaneContext.Provider>
      {readingSelection.rect && readingSelection.anchor && !editing && (
        <SelectionCommentButton rect={readingSelection.rect} onClick={() => startRangeComment(readingSelection.anchor!)} />
      )}
      {duplicating && item && (
        <DuplicateDialog controller={controller} page={item} mode={duplicating} onClose={() => setDuplicating(null)} onDone={(copy) => onOpenPage(copy.id)} />
      )}
      {applying && (
        <TemplateGallery controller={controller} title={t("docs.tpl.applyTitle")} description={t("docs.tpl.applyDescription")} blank={false} onClose={() => setApplying(false)}
          onPick={(choice) => { if (choice.kind !== "blank") void applyTemplate(controller, pageId, choice); }}
        />
      )}
      {exporter.portal}
      {infoOpen && <PageInfoDialog controller={controller} pageId={pageId} title={title} body={text} onClose={() => setInfoOpen(false)} />}
      {publishOpen && <DocPublishDialog controller={controller} page={{ id: pageId, title }} onClose={() => setPublishOpen(false)} onChanged={recheckPublic} />}
      {historyOpen && history && <DocHistoryDialog controller={controller} source={history} rights={{ edit: rights.edit, erase: rights.manage }} focus={historyFocus} onClose={() => (setHistoryOpen(false), setHistoryFocus(null))} />}
      {conflictOpen && saver.status === "conflict" && saver.conflict && (
        <ConflictDialog controller={controller} saver={saver} tickOnly={!rights.edit} conflicts={saver.conflict.details.conflicts ?? []} timedOut={saver.conflict.details.timed_out ?? false} onClose={() => setConflictOpen(false)} />
      )}
      {conflictOpen && saver.status === "expired" && saver.expired && (
        <ExpiredDialog controller={controller} saver={saver} head={saver.expired} canOverwrite={rights.edit} onClose={() => setConflictOpen(false)} />
      )}
    </section>
  );
}

/** Root first; an ancestor I cannot read is 「…」 (no title, no link: WIKI.md §4.6). */
function Breadcrumbs({ controller, crumbs, title, icon, onOpenPage, collapse = false }: { controller: AppController; crumbs: PageOut["breadcrumbs"]; title: string; icon: string | null; onOpenPage: (id: string) => void; collapse?: boolean }) {
  // M239: the whole path in the tooltip (an ancestor I cannot read stays 「…」, never its name).
  const path = [...crumbs.map((crumb) => (crumb.readable ? crumb.title || t("docs.untitled") : "…")), title].join(" / ");
  const current = (
    <span className="flex min-w-0 items-center gap-1 px-1 font-semibold" title={path} data-crumb-current="">
      <PageIcon controller={controller} icon={icon} size={14} />
      <span className="truncate">{title}</span>
    </span>
  );
  // M239: a narrow bar (a row's peek, a cramped page) folds the ancestors into one 「…」 menu, so the page's own name
  // keeps the room instead of every crumb shrinking to its icon.
  if (collapse && crumbs.length > 0) {
    return (
      <nav aria-label={t("docs.breadcrumbs")} className="flex min-w-0 items-center gap-0.5 overflow-hidden text-sm" data-crumbs-collapsed="">
        <Menu>
          <MenuTrigger asChild>
            <button type="button" aria-label={t("docs.crumbsMore")} title={path} className="inline-flex h-7 shrink-0 items-center rounded px-1.5 text-muted hover:bg-ink/6 hover:text-ink" data-crumb-menu="">…</button>
          </MenuTrigger>
          <MenuContent align="start" className="max-w-80">
            {crumbs.map((crumb, index) => (crumb.readable && crumb.id ? (
              <MenuItem key={crumb.id} onSelect={() => onOpenPage(crumb.id!)} data-crumb={crumb.id}>
                <PageIcon controller={controller} icon={crumb.icon} size={14} />
                <span className="truncate">{crumb.title || t("docs.untitled")}</span>
              </MenuItem>
            ) : (
              <MenuItem key={"hidden-" + index} disabled data-crumb="hidden">{t("docs.hiddenAncestor")}</MenuItem>
            )))}
          </MenuContent>
        </Menu>
        <ChevronRight size={13} className="shrink-0 text-muted/70" />
        {current}
      </nav>
    );
  }
  return (
    <nav aria-label={t("docs.breadcrumbs")} className="flex min-w-0 items-center gap-0.5 overflow-hidden text-sm">
      {crumbs.map((crumb, index) => (
        // M239: an ancestor takes at most 10rem (its full name in the tooltip), so the open page's own title keeps the room.
        <span key={crumb.id ?? "hidden-" + index} className="flex min-w-[2.75rem] max-w-40 shrink-[4] items-center gap-0.5">
          {crumb.readable && crumb.id ? (
            <button type="button" title={crumb.title || t("docs.untitled")} className="flex min-w-0 items-center gap-1 truncate rounded px-1.5 py-0.5 text-muted hover:bg-ink/6 hover:text-ink" onClick={() => onOpenPage(crumb.id!)} data-crumb={crumb.id}>
              <PageIcon controller={controller} icon={crumb.icon} size={13} />
              <span className="truncate">{crumb.title || t("docs.untitled")}</span>
            </button>
          ) : (
            <span className="px-1.5 text-muted" data-crumb="hidden" title={t("docs.hiddenAncestor")}>…</span>
          )}
          <ChevronRight size={13} className="shrink-0 text-muted/70" />
        </span>
      ))}
      {current}
    </nav>
  );
}

/** M154: what the body asks of the title row (↑ on the body's first line). */
interface TitleHandle {
  /** The caret at the end of the title's field. */
  focus(): void;
}

/** M157: the page's font and small text as attributes of its scroll box (app.css draws them; the title too). */
function lookAttrs(font: PageFont, small: boolean): Record<string, string> {
  const out: Record<string, string> = {};
  if (font !== "default") out["data-page-font"] = font;
  if (small) out["data-page-small"] = "";
  return out;
}

/**
 * The icon (a picker for an editor) and the title (edited in place: saved on Enter or when leaving it; M154: Enter then
 * goes to the body). M157: above the title, on hover, 「アイコンを追加」 (when it has none) and 「カバーを追加」 (`addCover`).
 */
function TitleRow({ controller, pageId, title, icon, editable, compact = false, onEnter, handle, addCover = null, addComment = null }: { controller: AppController; pageId: string; title: string; icon: string | null; editable: boolean; compact?: boolean; onEnter?: () => void; handle?: MutableRefObject<TitleHandle | null>; addCover?: ReactNode; addComment?: ReactNode }) {
  const [value, setValue] = useState(title);
  const focused = useRef(false);
  const input = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    if (!focused.current) setValue(title);
  }, [title]);
  // M239: a long title wraps onto more lines (as Notion's) instead of running off the page: the field is a one-line
  // textarea as tall as its text, measured again when the page narrows or widens.
  useLayoutEffect(() => {
    const el = input.current;
    if (!el) return;
    const fit = () => {
      el.style.height = "auto";
      el.style.height = `${el.scrollHeight}px`;
    };
    fit();
    const box = el.parentElement;
    if (!box || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(fit);
    observer.observe(box);
    return () => observer.disconnect();
  }, [value, editable]);
  useEffect(() => {
    if (!handle) return;
    handle.current = {
      focus: () => {
        const el = input.current;
        if (!el) return;
        el.focus();
        el.setSelectionRange(el.value.length, el.value.length);
      },
    };
    return () => {
      handle.current = null;
    };
  }, [handle]);
  const [pickerOpen, setPickerOpen] = useState(false);
  const save = async () => {
    const trimmed = value.trim();
    if (!trimmed || trimmed === title) {
      setValue(title);
      return;
    }
    const page = await updatePage(controller, pageId, { title: trimmed });
    if (!page) setValue(title);
  };
  const setIcon = async (next: string) => {
    setPickerOpen(false);
    await updatePage(controller, pageId, { icon: next });
  };
  const size = compact ? 20 : 30;
  // M157: without an icon the wide title row offers 「アイコンを追加」 on hover (Notion), not a placeholder glyph.
  const hoverIcon = editable && !compact && !icon;
  const iconPicker = (trigger: ReactNode) => (
    <PopoverRoot open={pickerOpen} onOpenChange={setPickerOpen}>
      <PopoverTrigger asChild>{trigger}</PopoverTrigger>
      <PopoverContent align="start" className="w-[340px] p-2">
        <EmojiPicker controller={controller} custom={[...controller.store.customEmoji.values()]} onPick={(entry) => void setIcon(entry.category === "custom" || !entry.glyph ? `:${entry.shortcode}:` : entry.glyph)} />
        {icon && (
          <div className="mt-2 border-t border-line pt-2 text-right">
            <Button size="sm" variant="secondary" onClick={() => void setIcon("")}>{t("docs.removeIcon")}</Button>
          </div>
        )}
      </PopoverContent>
    </PopoverRoot>
  );
  // M226: 「コメントを追加」 there too, for anyone who reads the page (not only editors).
  const hoverRow = !compact && ((editable && (hoverIcon || addCover)) || addComment) ? (
    <div className="flex h-7 items-center gap-1 opacity-0 transition-opacity focus-within:opacity-100 group-hover/title:opacity-100 pointer-coarse:opacity-100" data-title-hover="">
      {editable && hoverIcon && iconPicker(
        <button type="button" className="inline-flex h-7 items-center gap-1 rounded-md px-1.5 text-xs text-muted hover:bg-ink/6 hover:text-ink" data-add-icon="">
          <SmilePlus size={14} /> {t("docs.addIcon")}
        </button>,
      )}
      {editable && addCover}
      {addComment}
    </div>
  ) : null;
  const row = (
    <div className={cn("flex gap-2", compact ? "shrink-0 items-center border-b border-line px-4 py-1.5" : "mb-1 items-start")}>
      {editable && !hoverIcon ? (
        <PopoverRoot open={pickerOpen} onOpenChange={setPickerOpen}>
          <PopoverTrigger asChild>
            <button type="button" aria-label={icon ? t("docs.changeIcon") : t("docs.addIcon")} title={icon ? t("docs.changeIcon") : t("docs.addIcon")} className="flex shrink-0 items-center justify-center rounded-lg p-1 hover:bg-ink/6">
              {icon ? <PageIcon controller={controller} icon={icon} size={size} /> : <SmilePlus size={compact ? 18 : 22} className="text-muted" />}
            </button>
          </PopoverTrigger>
          <PopoverContent align="start" className="w-[340px] p-2">
            <EmojiPicker controller={controller} custom={[...controller.store.customEmoji.values()]} onPick={(entry) => void setIcon(entry.category === "custom" || !entry.glyph ? `:${entry.shortcode}:` : entry.glyph)} />
            {icon && (
              <div className="mt-2 border-t border-line pt-2 text-right">
                <Button size="sm" variant="secondary" onClick={() => void setIcon("")}>{t("docs.removeIcon")}</Button>
              </div>
            )}
          </PopoverContent>
        </PopoverRoot>
      ) : (
        icon && <PageIcon controller={controller} icon={icon} size={size} />
      )}
      {editable ? (
        <textarea
          ref={input}
          rows={1}
          aria-label={t("docs.titleLabel")}
          value={value}
          maxLength={200}
          placeholder={t("docs.untitled")}
          onFocus={() => { focused.current = true; }}
          onBlur={() => { focused.current = false; void save(); }}
          // One line of text: a pasted line break is a space.
          onChange={(event) => setValue(event.target.value.replace(/[\r\n]+/g, " "))}
          onKeyDown={(event) => {
            if (isPlainEnter(event)) {
              // Saved by the blur; M154: then the body.
              event.preventDefault();
              (event.target as HTMLTextAreaElement).blur();
              onEnter?.();
            } else if (event.key === "Enter" && !event.nativeEvent.isComposing) {
              // Shift+Enter and the like: no second line in a title.
              event.preventDefault();
            } else if (event.key === "Escape") {
              setValue(title);
              event.stopPropagation();
            }
          }}
          className={cn("block min-w-0 flex-1 resize-none overflow-hidden rounded-md bg-transparent font-bold leading-tight outline-none placeholder:text-muted/60 focus:bg-panel/60", compact ? "py-1 text-lg" : "py-0.5 text-[26px] max-md:text-[22px]")}
          data-page-title=""
        />
      ) : (
        <h1 className={cn("min-w-0 flex-1 font-bold leading-tight", compact ? "text-lg" : "text-[26px] max-md:text-[22px]")} data-page-title="">{title || t("docs.untitled")}</h1>
      )}
    </div>
  );
  if (compact) return row;
  return (
    <div className="group/title" data-page-title-area="">
      {hoverRow}
      {row}
    </div>
  );
}

/** M157 (audit row D): 「最終更新」 in the bar while the editor hides the byline. */
function LastEdited({ controller, page }: { controller: AppController; page: PageItem | PageContent }) {
  const who = controller.store.users.get(page.updated_by)?.display_name ?? t("common.member");
  return <span className="shrink truncate px-1 text-xs text-muted @max-[900px]/bar:hidden" data-last-edited="">{t("canvas.lastUpdated", { who, when: sinceLabel(page.updated_at) })}</span>;
}

function Byline({ controller, page }: { controller: AppController; page: PageItem | PageContent }) {
  const who = controller.store.users.get(page.updated_by)?.display_name ?? t("common.member");
  return <div className="text-xs text-muted">{t("canvas.lastUpdated", { who, when: sinceLabel(page.updated_at) })}</div>;
}

function ChildList({ controller, pages, canAdd, onOpen, onAdd }: { controller: AppController; pages: readonly PageItem[]; canAdd: boolean; onOpen: (id: string) => void; onAdd: () => void }) {
  if (pages.length === 0 && !canAdd) return null;
  return (
    <section aria-label={t("docs.children")} className="mt-10 border-t border-line pt-4">
      <h2 className="mb-1 text-xs font-semibold uppercase tracking-wide text-muted">{t("docs.children")}</h2>
      <ul>
        {pages.map((page) => <li key={page.id}><PageRow controller={controller} page={page} onOpen={onOpen} /></li>)}
      </ul>
      {canAdd && (
        <button type="button" className="mt-1 flex items-center gap-2 rounded-lg px-2 py-1.5 text-sm text-muted hover:bg-panel hover:text-ink" onClick={onAdd}>
          <FilePlus2 size={15} /> {t("docs.addChild")}
        </button>
      )}
    </section>
  );
}

/** 「このページへのリンク」: pages I can read that link here (§3.3). Read again when the page changes. */
function Backlinks({ controller, pageId, version, onOpen }: { controller: AppController; pageId: string; version: number; onOpen: (id: string) => void }) {
  const [pages, setPages] = useState<PageItem[] | null>(null);
  useEffect(() => {
    let live = true;
    const api = controller.api;
    if (!api) return;
    api.wikiBacklinks(pageId).then((found) => { if (live) setPages(found); }, () => { if (live) setPages((current) => current ?? []); });
    return () => { live = false; };
  }, [controller, pageId, version]);
  if (!pages || pages.length === 0) return null;
  return (
    <section aria-label={t("docs.backlinks")} className="mt-6 border-t border-line pt-4">
      <h2 className="mb-1 text-xs font-semibold uppercase tracking-wide text-muted">{t("docs.backlinks")}</h2>
      <ul>{pages.map((page) => <li key={page.id}><PageRow controller={controller} page={page} onOpen={onOpen} /></li>)}</ul>
    </section>
  );
}

/** The editor and the preview side by side (a phone: the editor alone), the line between them dragged to resize. */
function EditorSplit({ compact, editor, preview }: { compact: boolean; editor: ReactNode; preview: ReactNode }) {
  const [split, setSplit] = useState(readCanvasSplit);
  const splitBox = useRef<HTMLDivElement>(null);
  const change = (value: number) => {
    setSplit(value);
    writeCanvasSplit(value);
  };
  const startResize = (event: React.PointerEvent<HTMLDivElement>) => {
    const box = splitBox.current?.getBoundingClientRect();
    if (!box || box.width <= 0) return;
    event.preventDefault();
    let value = split;
    const move = (e: PointerEvent) => {
      value = clampCanvasSplit((e.clientX - box.left) / box.width);
      setSplit(value);
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      document.body.style.cursor = "";
      document.body.style.userSelect = "";
      writeCanvasSplit(value);
    };
    document.body.style.cursor = "col-resize";
    document.body.style.userSelect = "none";
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };
  if (compact) return <div className="flex min-h-0 flex-1 flex-col">{editor}</div>;
  return (
    <div ref={splitBox} className="flex min-h-0 flex-1 flex-row">
      <div className="min-w-0 shrink-0" style={{ width: `${split * 100}%` }}>{editor}</div>
      <div
        role="separator"
        aria-orientation="vertical"
        aria-label={t("canvas.splitWidth")}
        aria-valuemin={CANVAS_SPLIT_MIN * 100}
        aria-valuemax={CANVAS_SPLIT_MAX * 100}
        aria-valuenow={Math.round(split * 100)}
        tabIndex={0}
        title={t("main.resizeHint")}
        onPointerDown={startResize}
        onDoubleClick={() => change(CANVAS_SPLIT_DEFAULT)}
        onKeyDown={(event) => {
          if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
            event.preventDefault();
            change(clampCanvasSplit(split + (event.key === "ArrowLeft" ? -0.05 : 0.05)));
          }
        }}
        className="relative w-px shrink-0 cursor-col-resize bg-line outline-none before:absolute before:inset-y-0 before:-left-1 before:w-2 before:content-[''] hover:bg-accent/60 focus-visible:bg-accent"
      />
      {preview}
    </div>
  );
}
