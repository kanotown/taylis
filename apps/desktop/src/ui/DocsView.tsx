/**
 * M121 「ドキュメント」 (WIKI.md §9.1): the tree on the left, the page on the right. On a narrow screen (a phone's
 * browser) the tree is a list screen and a page covers it, with ← back to the tree. Pages are created, moved, shared and
 * put in the trash from here (moving and sharing work on the narrow screen too, in dialogs).
 * M239 (MOBILE_UI.md §34): on a wide screen the tree is dragged wider or narrower by its right edge (double-click resets),
 * folds away with « or ⌘\ (» first in the page's bar, or hovering it, brings it back), and its header has the switch
 * for the app's channel list beside it (folded to the rail in Docs by default, MainScreen).
 */
import { ChevronsLeft, ChevronsRight, CircleAlert, FileText, Loader2, PanelLeftClose, PanelLeftOpen, Plus } from "lucide-react";
import { type KeyboardEvent as ReactKeyboardEvent, type PointerEvent as ReactPointerEvent, useEffect, useRef, useState } from "react";

import type { PageItem, WikiMoveOut } from "../api/types";
import type { AppController } from "../state/app";
import type { MoveTarget } from "../sync/wikiTree";
import { BackButton } from "./compact";
import { DocPage } from "./DocPage";
import { createPage, moveDryRun, movePage, pageTitle, type TemplateChoice, trashPage } from "./docsActions";
import { DocsTrashDialog, MoveDialog, MoveToDialog, ShareDialog } from "./DocsDialogs";
import { DocsSidebarSearch } from "./DocsSidebarSearch";
import { TemplateGallery } from "./DocsTemplates";
import { DocsTree, useWikiHub } from "./DocsTree";
import { clampTreeWidth, DOCS_TREE_DEFAULT, DOCS_TREE_MAX, DOCS_TREE_MIN, type DocsAppSidebar, docsLayoutKey, type DocsTreePrefs, readDocsTree, writeDocsTree } from "./docsLayout";
import { separatorStep, startWidthDrag, useWidth } from "./DocsPanes";
import { Button, cn, IconButton, Modal, modKey } from "./primitives";
import { t } from "../i18n";

export function DocsView({ controller, pageId, onOpenPage, onOpenInNewTab, compact, onSearchAll, appSidebar = "full", onToggleAppSidebar }: {
  controller: AppController;
  /** MOBILE_UI.md §19: a page of the tree in a new tab (the wide layout's tabs, or a browser tab on a phone's web page). */
  onOpenInNewTab?: (pageId: string, foreground: boolean) => void;
  /** The page on screen (null: the tree alone on a phone, a prompt on a wide screen). */
  pageId: string | null;
  onOpenPage: (pageId: string | null) => void;
  compact: boolean;
  /** WIKI.md §29.2: the sidebar box's 「すべて見る」 (the search's 「ドキュメント」 tab with these words). */
  onSearchAll?: (q: string) => void;
  /** M239: the app's channel list beside Docs (MainScreen keeps it): folded to the rail, or shown. */
  appSidebar?: DocsAppSidebar;
  onToggleAppSidebar?: () => void;
}) {
  const hub = useWikiHub(controller);
  const layout = useDocsTreeLayout(!compact, onToggleAppSidebar);
  const [fresh, setFresh] = useState<string | null>(null);
  const [moving, setMoving] = useState<{ page: PageItem; target: MoveTarget; dry: WikiMoveOut } | null>(null);
  const [sharing, setSharing] = useState<Pick<PageItem, "id" | "title" | "icon"> | null>(null);
  /** M157 (WIKI.md §33): 「移動先…」 for this page. */
  const [movingTo, setMovingTo] = useState<Pick<PageItem, "id" | "title" | "icon"> | null>(null);
  const [trashing, setTrashing] = useState<PageItem | null>(null);
  const [trashOpen, setTrashOpen] = useState(false);
  /** M145 (WIKI.md §22.3): a new page starts in the gallery (白紙, built-in templates, everyone's templates). */
  const [gallery, setGallery] = useState<{ parentId: string | null; access: "workspace" | "private" } | null>(null);
  /** The sidebar's search words (kept here so they stay while a result is open, and on a phone's way back). */
  const [find, setFind] = useState("");

  const open = (id: string | null) => {
    setFresh(null);
    onOpenPage(id);
  };
  const create = (where: { parentId: string | null; access: "workspace" | "private" }) => setGallery(where);
  const createFrom = async (where: { parentId: string | null; access: "workspace" | "private" }, template: TemplateChoice) => {
    const siblings = where.parentId ? hub?.tree().children.get(where.parentId) ?? [] : [];
    const page = await createPage(controller, { parentId: where.parentId, access: where.access, afterId: siblings[siblings.length - 1]?.id ?? null, template });
    if (!page) return;
    if (template.kind === "blank") setFresh(page.id);
    onOpenPage(page.id);
  };
  /** 「＋ 新しいテンプレート」: a page template (shared: everyone can use it), opened to be written. */
  const createTemplate = async () => {
    const page = await createPage(controller, { parentId: null, access: "workspace", isTemplate: true });
    if (!page) return;
    setFresh(page.id);
    onOpenPage(page.id);
  };
  /** A drop (or 「最上位へ移動」): moved at once when nobody's access changes, else the dialog says who. */
  const move = async (dragId: string, target: MoveTarget) => {
    const page = hub?.page(dragId);
    if (!page) return;
    const dry = await moveDryRun(controller, dragId, target);
    if (!dry) return;
    if (dry.changes.length === 0 && !dry.manager_lost) {
      if (await movePage(controller, dragId, target, false)) controller.setNotice(t("docs.moved"));
      return;
    }
    setMoving({ page, target, dry });
  };
  const confirmTrash = async (page: PageItem) => {
    setTrashing(null);
    const done = await trashPage(controller, page.id);
    if (!done) return;
    controller.setNotice(t("docs.trashed", { title: pageTitle(page, t("docs.untitled")) }));
    if (pageId === page.id || (pageId && !hub?.page(pageId))) open(null);
  };

  const dialogs = (
    <>
      {moving && <MoveDialog controller={controller} page={moving.page} target={moving.target} dry={moving.dry} onClose={() => setMoving(null)} onMoved={() => controller.setNotice(t("docs.moved"))} />}
      {sharing && <ShareDialog controller={controller} page={sharing} onClose={() => setSharing(null)} />}
      {movingTo && <MoveToDialog controller={controller} page={movingTo} onClose={() => setMovingTo(null)} onPick={(target) => void move(movingTo.id, target)} />}
      {trashing && (
        <Modal title={t("docs.trashConfirm.title")} description={t("docs.trashConfirm.text", { title: pageTitle(trashing, t("docs.untitled")) })} onClose={() => setTrashing(null)}>
          <div className="mt-4 flex justify-end gap-2">
            <Button variant="secondary" onClick={() => setTrashing(null)}>{t("common.cancel")}</Button>
            <Button variant="danger" onClick={() => void confirmTrash(trashing)}>{t("canvas.moveToTrash")}</Button>
          </div>
        </Modal>
      )}
      {gallery && (
        <TemplateGallery controller={controller} title={t("docs.tpl.galleryTitle")} description={t("docs.tpl.galleryDescription")} onClose={() => setGallery(null)}
          onPick={(choice) => void createFrom(gallery, choice)}
        />
      )}
      {trashOpen && <DocsTrashDialog controller={controller} onClose={() => setTrashOpen(false)} onRestored={(id) => { setTrashOpen(false); open(id); }} />}
    </>
  );

  if (!hub || hub.state === "unsupported") {
    return (
      <Empty icon={<CircleAlert size={22} />} title={t("docs.unsupported")} text={t("docs.unsupportedText")} />
    );
  }
  if (!hub.hasTree) {
    return hub.state === "failed" ? (
      <Empty icon={<CircleAlert size={22} />} title={t("docs.loadFailed")} action={<Button variant="secondary" size="sm" onClick={() => void hub.loadTree()}>{t("common.reload")}</Button>} />
    ) : (
      <Empty icon={<Loader2 size={22} className="animate-spin" />} title={t("common.loading")} />
    );
  }

  const tree = (
    <DocsTree
      controller={controller}
      selectedId={pageId}
      onOpen={open}
      onCreate={(where) => create(where)}
      onNewTemplate={controller.isGuest ? null : () => void createTemplate()}
      onMove={(id, target) => void move(id, target)}
      onMoveTo={(page) => setMovingTo(page)}
      onTrash={(page) => setTrashing(page)}
      onOpenTrash={() => setTrashOpen(true)}
      onOpenInNewTab={onOpenInNewTab}
      className="flex-1"
    />
  );
  const sidebar = (
    <DocsSidebarSearch controller={controller} text={find} onText={setFind} selectedId={pageId} onOpen={open} onSearchAll={onSearchAll}>
      {tree}
    </DocsSidebarSearch>
  );
  const page = pageId ? (
    <DocPage
      key={pageId}
      controller={controller}
      pageId={pageId}
      onOpenPage={open}
      onBack={compact ? () => open(null) : null}
      startEditing={fresh === pageId}
      onShare={setSharing}
      onMoveTo={hub?.page(pageId) ? setMovingTo : undefined}
      onTrash={(item) => setTrashing(item)}
      onAddChild={(parentId) => create({ parentId, access: "workspace" })}
      onUseTemplate={(templateId) => void createFrom({ parentId: null, access: "workspace" }, { kind: "page", id: templateId })}
    />
  ) : null;

  if (compact) {
    return (
      <div className="flex min-h-0 flex-1 flex-col" data-docs-view="compact">
        {page ?? (
          <>
            <header className="flex h-[52px] shrink-0 items-center gap-2 border-b border-line px-3">
              <BackButton />
              <FileText size={18} className="text-muted" />
              <strong className="flex-1 text-[15px]">{t("nav.docs")}</strong>
            </header>
            {sidebar}
          </>
        )}
        {dialogs}
      </div>
    );
  }
  const isEmpty = hub.tree().shared.length === 0 && hub.tree().private.length === 0;
  const treeKey = `${modKey()}+\\`;
  const header = (peek: boolean) => (
    <header className="flex h-11 shrink-0 items-center gap-1 border-b border-line pl-3 pr-1.5">
      <FileText size={16} className="shrink-0 text-muted" />
      <strong className="min-w-0 flex-1 truncate text-sm">{t("nav.docs")}</strong>
      {onToggleAppSidebar && (
        <IconButton
          label={t(appSidebar === "rail" ? "docs.layout.showChannels" : "docs.layout.hideChannels", { key: `${modKey()}+Shift+\\` })}
          aria-pressed={appSidebar === "full"}
          onClick={onToggleAppSidebar}
          className="h-7 w-7 shrink-0 text-muted"
          data-app-sidebar-toggle={appSidebar}
        >
          {appSidebar === "rail" ? <PanelLeftOpen size={16} /> : <PanelLeftClose size={16} />}
        </IconButton>
      )}
      <IconButton
        label={peek ? t("docs.layout.openTree", { key: treeKey }) : t("docs.layout.closeTree", { key: treeKey })}
        onClick={peek ? layout.expand : layout.collapse}
        className="h-7 w-7 shrink-0 text-muted"
        data-docs-tree-toggle={peek ? "pin" : "close"}
      >
        {peek ? <ChevronsRight size={16} /> : <ChevronsLeft size={16} />}
      </IconButton>
    </header>
  );
  // M239: folded away, a » first in the page's bar brings the tree back (a click) or shows it over the page (hover).
  const opener = layout.collapsed ? (
    <IconButton
      label={t("docs.layout.openTree", { key: treeKey })}
      onClick={layout.expand}
      onPointerEnter={layout.peekSoon}
      onPointerLeave={layout.unpeekSoon}
      className="h-8 w-8 shrink-0 text-muted"
      data-docs-tree-open=""
    >
      <ChevronsRight size={17} />
    </IconButton>
  ) : null;
  const shownPage = pageId ? (
    <DocPage
      key={pageId}
      controller={controller}
      pageId={pageId}
      onOpenPage={open}
      onBack={null}
      startEditing={fresh === pageId}
      onShare={setSharing}
      onMoveTo={hub?.page(pageId) ? setMovingTo : undefined}
      onTrash={(item) => setTrashing(item)}
      onAddChild={(parentId) => create({ parentId, access: "workspace" })}
      onUseTemplate={(templateId) => void createFrom({ parentId: null, access: "workspace" }, { kind: "page", id: templateId })}
      leading={opener}
    />
  ) : null;
  return (
    <div ref={layout.rootRef} className="relative flex min-h-0 flex-1" data-docs-view="wide" data-docs-tree={layout.collapsed ? "collapsed" : "open"}>
      {!layout.collapsed && (
        <aside aria-label={t("nav.docs")} className="relative flex shrink-0 flex-col border-r border-line bg-panel/40" style={{ width: layout.width }} data-docs-tree-panel="">
          {header(false)}
          {sidebar}
          <div
            role="separator"
            aria-orientation="vertical"
            aria-label={t("docs.layout.treeWidth")}
            aria-valuemin={DOCS_TREE_MIN}
            aria-valuemax={DOCS_TREE_MAX}
            aria-valuenow={layout.width}
            tabIndex={0}
            title={t("main.resizeHint")}
            onPointerDown={layout.startResize}
            onDoubleClick={layout.resetWidth}
            onKeyDown={layout.resizeKey}
            data-docs-tree-resize=""
            className="absolute -right-1 top-0 z-20 h-full w-2 cursor-col-resize outline-none transition-colors hover:bg-accent/40 focus-visible:bg-accent/40 active:bg-accent/60"
          />
        </aside>
      )}
      {layout.collapsed && layout.peeking && (
        <aside
          aria-label={t("nav.docs")}
          className="absolute inset-y-0 left-0 z-40 flex flex-col border-r border-line bg-canvas shadow-xl"
          style={{ width: layout.width }}
          onPointerEnter={layout.keepPeek}
          onPointerLeave={layout.unpeekSoon}
          data-docs-tree-peek=""
        >
          {header(true)}
          {sidebar}
        </aside>
      )}
      <div className="flex min-h-0 min-w-0 flex-1 flex-col">
        {shownPage ?? (
          <>
          {opener && <div className="flex h-11 shrink-0 items-center border-b border-line px-2">{opener}</div>}
          <Empty
            icon={<FileText size={24} />}
            title={isEmpty ? t("docs.emptyTitle") : t("docs.pickTitle")}
            text={isEmpty ? t("docs.emptyText") : t("docs.pickText")}
            action={!controller.isGuest ? (
              <div className="flex flex-wrap justify-center gap-2">
                <Button onClick={() => create({ parentId: null, access: "workspace" })}><Plus size={16} /> {t("docs.newShared")}</Button>
                <Button variant="secondary" onClick={() => create({ parentId: null, access: "private" })}><Plus size={16} /> {t("docs.newPrivate")}</Button>
              </div>
            ) : undefined}
          />
          </>
        )}
      </div>
      {dialogs}
    </div>
  );
}

/** How long the pointer may be off the folded tree's reveal before it hides, and on » before it shows (ms). */
const PEEK_HIDE_MS = 300;
const PEEK_SHOW_MS = 100;

/**
 * M239: the wide tree's width and fold (remembered on this device, docsLayout.ts), its reveal while folded, and the
 * keys: ⌘\ folds or unfolds it, ⌘⇧\ asks MainScreen for the channel list (only while Docs is on a wide screen).
 */
function useDocsTreeLayout(wide: boolean, onAppSidebarKey?: () => void) {
  const [prefs, setPrefs] = useState<DocsTreePrefs>(readDocsTree);
  const [rootRef, room] = useWidth<HTMLDivElement>();
  const [peeking, setPeeking] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const appKey = useRef(onAppSidebarKey);
  appKey.current = onAppSidebarKey;
  const width = clampTreeWidth(prefs.width, room);
  const clearTimer = () => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
  };
  useEffect(() => clearTimer, []);
  const change = (patch: Partial<DocsTreePrefs>) => setPrefs((current) => {
    const next = { ...current, ...patch };
    writeDocsTree(next);
    return next;
  });
  const setCollapsed = (collapsed: boolean) => {
    clearTimer();
    setPeeking(false);
    change({ collapsed });
  };
  useEffect(() => {
    if (!wide) return;
    const onKey = (event: KeyboardEvent) => {
      const which = docsLayoutKey(event);
      if (!which) return;
      event.preventDefault();
      if (which === "appSidebar") {
        appKey.current?.();
        return;
      }
      clearTimer();
      setPeeking(false);
      setPrefs((current) => {
        const next = { ...current, collapsed: !current.collapsed };
        writeDocsTree(next);
        return next;
      });
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [wide]);
  return {
    rootRef,
    width,
    collapsed: prefs.collapsed,
    peeking,
    expand: () => setCollapsed(false),
    collapse: () => setCollapsed(true),
    peekSoon: () => {
      clearTimer();
      timer.current = setTimeout(() => setPeeking(true), PEEK_SHOW_MS);
    },
    unpeekSoon: () => {
      clearTimer();
      timer.current = setTimeout(() => setPeeking(false), PEEK_HIDE_MS);
    },
    keepPeek: clearTimer,
    startResize: (event: ReactPointerEvent<HTMLElement>) =>
      startWidthDrag(event, width, 1, (value) => clampTreeWidth(value, room), (value) => setPrefs((current) => ({ ...current, width: value })), (value) => change({ width: value })),
    resetWidth: () => change({ width: DOCS_TREE_DEFAULT }),
    resizeKey: (event: ReactKeyboardEvent<HTMLElement>) => {
      const next = separatorStep(event, width, DOCS_TREE_MIN, DOCS_TREE_MAX, 1);
      if (next === null) return;
      event.preventDefault();
      change({ width: clampTreeWidth(next, room) });
    },
  };
}

function Empty({ icon, title, text, action }: { icon: React.ReactNode; title: string; text?: string; action?: React.ReactNode }) {
  return (
    <div className={cn("flex flex-1 flex-col items-center justify-center gap-2 px-6 py-10 text-center")}>
      <span className="flex h-12 w-12 items-center justify-center rounded-2xl bg-accent-soft text-accent">{icon}</span>
      <strong className="text-base">{title}</strong>
      {text && <span className="max-w-sm text-sm text-muted">{text}</span>}
      {action && <div className="mt-2">{action}</div>}
    </div>
  );
}
