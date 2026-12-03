/**
 * M121 (WIKI.md §3.1, §9.1): the 「ドキュメント」 tree — 「共有」 (pages others can read too) and 「プライベート」 (only me),
 * branches opened and closed (remembered on this device), ＋ for a new page at the top or below a page, ⋯ for a page's
 * actions, and pages dragged to another place (between two pages, or onto one to go inside it). A drop asks the server
 * first who would gain or lose access (DocsView's move dialog); only pages I have full access to can be dragged.
 * M145 (WIKI.md §22.3): 「テンプレート」 below them (above the trash) lists the page templates I can read, with ＋ for a new one.
 * M157 (WIKI.md §33): 「お気に入り」 at the top (my starred pages in my order, dragged to reorder), a page renamed in place
 * (double-click or F2: Enter keeps it, Esc goes back, IME-safe), and ⋯ 「お気に入りに追加」 / 「移動先…」.
 * M224 (WIKI.md §34.3-6): 「最近」 under 「お気に入り」 — the pages I opened lately (5, 「もっと見る」 up to 20), folded and
 * unfolded with its heading (remembered on this device).
 */
import { ChevronRight, Clock, Copy, FilePlus2, FolderInput, LayoutTemplate, Lock, MoreHorizontal, MoveRight, Pencil, Plus, Star, StarOff, Trash2, Users } from "lucide-react";
import { type DragEvent, type ReactNode, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";

import type { PageItem } from "../api/types";
import type { AppController } from "../state/app";
import type { WikiHub } from "../sync/wiki";
import { ancestorIds, dropTarget, type DropZone, type MoveTarget, readExpanded, rootTarget, writeExpanded } from "../sync/wikiTree";
import { levelRank } from "./docsAccess";
import { SIDEBAR_RECENT } from "./docsInfo";
import { moveFavorite, pageTitle, setFavorite, updatePage } from "./docsActions";
import { clickOrNewTab, middleClickProps, NewTabContextMenu } from "./DesktopTabBar";
import { isPlainEnter } from "./ime";
import { PageIcon } from "./PageIcon";
import { cn, Menu, MenuContent, MenuItem, MenuLabel, MenuSeparator, MenuTrigger } from "./primitives";
import { t } from "../i18n";

const DRAG_TYPE = "application/x-taylis-page";
/** M157: a favorite dragged within 「お気に入り」 (never a move of the page itself). */
const FAVORITE_DRAG = "application/x-taylis-favorite";

type Over = { id: string; zone: DropZone } | { section: "shared" | "private" } | null;

export function useWikiHub(controller: AppController): WikiHub | null {
  const hub = controller.engine?.wiki ?? null;
  useSyncExternalStore((listener) => hub?.subscribe(listener) ?? (() => {}), () => hub?.version ?? 0);
  return hub;
}

export function DocsTree({ controller, selectedId, onOpen, onCreate, onNewTemplate = null, onMove, onMoveTo = null, onTrash, onOpenTrash, onOpenInNewTab, className }: {
  controller: AppController;
  /** MOBILE_UI.md §19: a page in a new tab (its menus, a middle click, ⌘-click; true: in front). */
  onOpenInNewTab?: (pageId: string, foreground: boolean) => void;
  selectedId: string | null;
  onOpen: (pageId: string) => void;
  /** ＋: at the top of a section, or below a page. */
  onCreate: (where: { parentId: string | null; access: "workspace" | "private" }) => void;
  /** M145: 「＋ 新しいテンプレート」 (null: not offered, e.g. a guest). */
  onNewTemplate?: (() => void) | null;
  /** A drop: DocsView asks the server who would gain or lose access, then moves. */
  onMove: (pageId: string, target: MoveTarget) => void;
  /** M157: 「移動先…」 (DocsView's search dialog; null: not offered). */
  onMoveTo?: ((page: PageItem) => void) | null;
  onTrash: (page: PageItem) => void;
  onOpenTrash: () => void;
  className?: string;
}) {
  const hub = useWikiHub(controller);
  const tree = hub?.tree() ?? null;
  const pages = hub?.pages ?? new Map<string, PageItem>();
  const accountKey = controller.accountKey;
  const [expanded, setExpanded] = useState<Set<string>>(() => readExpanded(accountKey));
  const [drag, setDrag] = useState<string | null>(null);
  const [over, setOver] = useState<Over>(null);
  // M157: the page whose title is being edited in place.
  const [renaming, setRenaming] = useState<string | null>(null);
  const guest = controller.isGuest;
  useEffect(() => { void hub?.loadTemplates(); }, [hub]);
  useEffect(() => { void hub?.loadFavorites(); }, [hub]);
  useEffect(() => { void hub?.loadRecent(); }, [hub]);

  // The open page's branches open (a link or a notification may open a page deep inside).
  const path = useMemo(() => (selectedId ? ancestorIds(pages, selectedId) : []), [pages, selectedId]);
  useEffect(() => {
    if (path.length === 0 || path.every((id) => expanded.has(id))) return;
    setExpanded((current) => {
      const next = new Set(current);
      for (const id of path) next.add(id);
      writeExpanded(accountKey, next);
      return next;
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path.join(",")]);

  const toggle = (id: string) =>
    setExpanded((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      writeExpanded(accountKey, next);
      return next;
    });

  if (!tree) return null;

  const endDrag = () => {
    setDrag(null);
    setOver(null);
  };
  const zoneOf = (event: DragEvent<HTMLElement>, page: PageItem): DropZone => {
    const box = event.currentTarget.getBoundingClientRect();
    const y = event.clientY - box.top;
    const inside = levelRank(page.my_level) >= 2;
    if (!inside) return y < box.height / 2 ? "before" : "after";
    return y < box.height * 0.28 ? "before" : y > box.height * 0.72 ? "after" : "inside";
  };
  const dragOverRow = (event: DragEvent<HTMLElement>, page: PageItem) => {
    if (!drag) return;
    const zone = zoneOf(event, page);
    if (!dropTarget(pages, drag, page.id, zone)) {
      if (over) setOver(null);
      return;
    }
    event.preventDefault();
    event.dataTransfer.dropEffect = "move";
    if (!over || !("id" in over) || over.id !== page.id || over.zone !== zone) setOver({ id: page.id, zone });
  };
  const dropOnRow = (event: DragEvent<HTMLElement>, page: PageItem) => {
    const dragged = drag ?? event.dataTransfer.getData(DRAG_TYPE);
    if (!dragged) return;
    event.preventDefault();
    const target = dropTarget(pages, dragged, page.id, zoneOf(event, page));
    endDrag();
    if (!target) return;
    // Dropped inside a page: its branch opens, so the page is seen where it went.
    if (target.parent_id && !expanded.has(target.parent_id)) toggle(target.parent_id);
    onMove(dragged, target);
  };
  const sectionDrop = (section: "shared" | "private") => ({
    onDragOver: (event: DragEvent<HTMLElement>) => {
      if (!drag || guest) return;
      event.preventDefault();
      if (!over || !("section" in over) || over.section !== section) setOver({ section });
    },
    onDragLeave: () => setOver(null),
    onDrop: (event: DragEvent<HTMLElement>) => {
      const dragged = drag ?? event.dataTransfer.getData(DRAG_TYPE);
      event.preventDefault();
      endDrag();
      const target = dragged ? rootTarget(pages, dragged, section) : null;
      if (target && dragged) onMove(dragged, target);
    },
  });

  const row = (page: PageItem, depth: number): ReactNode => {
    const kids = tree.children.get(page.id) ?? [];
    const open = expanded.has(page.id);
    const selected = page.id === selectedId;
    const canDrag = page.my_level === "full" && !page.locked; // M157: a locked page stays where it is
    const hovering = over && "id" in over && over.id === page.id ? over.zone : null;
    const newTab = onOpenInNewTab && ((foreground: boolean) => onOpenInNewTab(page.id, foreground));
    return (
      <li key={page.id} role="treeitem" aria-expanded={kids.length > 0 ? open : undefined} aria-selected={selected} data-page-row={page.id}>
        <div
          className={cn(
            "group/row relative flex h-8 items-center gap-1 rounded-lg pr-1 text-[13.5px] transition-colors",
            selected ? "bg-accent-soft font-medium text-ink" : "hover:bg-panel-2",
            drag === page.id && "opacity-50",
            hovering === "inside" && "bg-accent-soft ring-1 ring-accent",
          )}
          style={{ paddingLeft: 4 + depth * 14 }}
          draggable={canDrag}
          onDragStart={(event) => {
            if (!canDrag) {
              event.preventDefault();
              return;
            }
            event.dataTransfer.setData(DRAG_TYPE, page.id);
            event.dataTransfer.effectAllowed = "move";
            setDrag(page.id);
          }}
          onDragEnd={endDrag}
          onDragOver={(event) => dragOverRow(event, page)}
          onDragLeave={() => { if (hovering) setOver(null); }}
          onDrop={(event) => dropOnRow(event, page)}
        >
          {hovering === "before" && <span aria-hidden className="pointer-events-none absolute inset-x-1 top-0 h-0.5 rounded bg-accent" />}
          {hovering === "after" && <span aria-hidden className="pointer-events-none absolute inset-x-1 bottom-0 h-0.5 rounded bg-accent" />}
          <button
            type="button"
            aria-label={open ? t("docs.collapse") : t("docs.expand")}
            className={cn("flex h-6 w-5 shrink-0 items-center justify-center rounded text-muted hover:bg-ink/8", kids.length === 0 && "invisible")}
            onClick={() => toggle(page.id)}
            tabIndex={kids.length === 0 ? -1 : 0}
          >
            <ChevronRight size={14} className={cn("transition-transform", open && "rotate-90")} />
          </button>
          {renaming === page.id ? (
            <InlineRename controller={controller} page={page} onDone={() => setRenaming(null)} />
          ) : (
            <NewTabContextMenu onOpenInNewTab={newTab && (() => newTab(true))}>
              <button
                type="button"
                className="flex min-w-0 flex-1 items-center gap-1.5 text-left"
                {...middleClickProps(newTab)}
                onClick={(event) => { if (!clickOrNewTab(event, newTab)) onOpen(page.id); }}
                // M157: double-click or F2 renames in place (an editor of an unlocked page).
                onDoubleClick={canRename(page) ? (event) => { event.preventDefault(); setRenaming(page.id); } : undefined}
                onKeyDown={(event) => { if (event.key === "F2" && canRename(page)) { event.preventDefault(); setRenaming(page.id); } }}
                title={canRename(page) ? t("docs.renameHint") : undefined}
                aria-current={selected ? "page" : undefined}
              >
                <PageIcon controller={controller} icon={page.icon} kind={page.kind} size={15} />
                <span className="truncate">{pageTitle(page, t("docs.untitled"))}</span>
              </button>
            </NewTabContextMenu>
          )}
          <span className="flex shrink-0 items-center opacity-0 transition-opacity focus-within:opacity-100 group-hover/row:opacity-100 pointer-coarse:opacity-100">
            {levelRank(page.my_level) >= 2 && (
              <button type="button" aria-label={t("docs.addChild")} title={t("docs.addChild")} className="flex h-6 w-6 items-center justify-center rounded text-muted hover:bg-ink/8 hover:text-ink" onClick={() => onCreate({ parentId: page.id, access: "workspace" })}>
                <Plus size={14} />
              </button>
            )}
            <RowMenu controller={controller} page={page} onOpen={() => onOpen(page.id)} onNewTab={newTab && (() => newTab(true))} onAddChild={() => onCreate({ parentId: page.id, access: "workspace" })} onRename={canRename(page) ? () => setRenaming(page.id) : null} onMoveTo={onMoveTo && !page.locked ? () => onMoveTo(page) : null} onTrash={() => onTrash(page)} onTopLevel={page.parent_id && pages.has(page.parent_id) && !page.locked ? () => { const target = rootTarget(pages, page.id, page.private ? "private" : "shared"); if (target) onMove(page.id, target); } : null} />
          </span>
        </div>
        {kids.length > 0 && open && <ul role="group">{kids.map((kid) => row(kid, depth + 1))}</ul>}
      </li>
    );
  };

  const section = (key: "shared" | "private", label: string, icon: ReactNode, roots: readonly PageItem[], empty: string) => (
    <section aria-label={label} className="mb-3">
      <div
        className={cn("group/section flex h-7 items-center gap-1.5 rounded-md px-2 text-[11px] font-semibold uppercase tracking-wide text-muted", over && "section" in over && over.section === key && "bg-accent-soft text-accent")}
        {...sectionDrop(key)}
      >
        {icon}
        <span className="flex-1">{label}</span>
        {!guest && (
          <button type="button" aria-label={key === "shared" ? t("docs.newShared") : t("docs.newPrivate")} title={key === "shared" ? t("docs.newShared") : t("docs.newPrivate")} className="flex h-6 w-6 items-center justify-center rounded text-muted hover:bg-ink/8 hover:text-ink" onClick={() => onCreate({ parentId: null, access: key === "private" ? "private" : "workspace" })}>
            <Plus size={14} />
          </button>
        )}
      </div>
      {roots.length === 0 ? (
        <p className="px-3 py-1 text-xs text-muted">{empty}</p>
      ) : (
        <ul role="tree" aria-label={label}>{roots.map((page) => row(page, 0))}</ul>
      )}
    </section>
  );

  return (
    <nav aria-label={t("docs.tree")} className={cn("flex min-h-0 flex-col", className)}>
      <div className="min-h-0 flex-1 overflow-y-auto px-2 py-3">
        {hub && <Favorites controller={controller} hub={hub} selectedId={selectedId} onOpen={onOpen} />}
        {hub && <Recent controller={controller} hub={hub} selectedId={selectedId} onOpen={onOpen} onOpenInNewTab={onOpenInNewTab} />}
        {section("shared", t("docs.shared"), <Users size={12} />, tree.shared, guest ? t("docs.sharedEmptyGuest") : t("docs.sharedEmpty"))}
        {section("private", t("docs.private"), <Lock size={12} />, tree.private, t("docs.privateEmpty"))}
        <section aria-label={t("docs.tpl.section")} className="mb-3" data-templates>
          <div className="flex h-7 items-center gap-1.5 rounded-md px-2 text-[11px] font-semibold uppercase tracking-wide text-muted">
            <LayoutTemplate size={12} />
            <span className="flex-1">{t("docs.tpl.section")}</span>
            {onNewTemplate && (
              <button type="button" aria-label={t("docs.tpl.new")} title={t("docs.tpl.new")} className="flex h-6 w-6 items-center justify-center rounded text-muted hover:bg-ink/8 hover:text-ink" onClick={onNewTemplate}>
                <Plus size={14} />
              </button>
            )}
          </div>
          {(hub?.templatePages() ?? []).length === 0 ? (
            <p className="px-3 py-1 text-xs text-muted">{t("docs.tpl.empty")}</p>
          ) : (
            <ul aria-label={t("docs.tpl.section")}>
              {(hub?.templatePages() ?? []).map((page) => (
                <li key={page.id} data-template-row={page.id}>
                  <button type="button" aria-current={page.id === selectedId ? "page" : undefined} onClick={() => onOpen(page.id)}
                    className={cn("flex h-8 w-full min-w-0 items-center gap-1.5 rounded-lg pl-6 pr-1 text-left text-[13.5px]", page.id === selectedId ? "bg-accent-soft font-medium text-ink" : "hover:bg-panel-2")}
                  >
                    <PageIcon controller={controller} icon={page.icon} kind={page.kind} size={15} />
                    <span className="truncate">{pageTitle(page, t("docs.untitled"))}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
      <div className="shrink-0 border-t border-line px-2 py-2">
        <button type="button" className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-sm text-muted hover:bg-panel-2 hover:text-ink" onClick={onOpenTrash}>
          <Trash2 size={15} /> {t("docs.trash")}
        </button>
      </div>
    </nav>
  );
}


/** M157: an editor of an unlocked page renames it (the server says the same: edit, 409 wiki_page_locked). */
const canRename = (page: PageItem) => levelRank(page.my_level) >= 2 && !page.locked;

function RowMenu({ controller, page, onOpen, onNewTab, onAddChild, onRename, onMoveTo, onTrash, onTopLevel }: {
  controller: AppController;
  page: PageItem;
  onOpen: () => void;
  onNewTab?: () => void;
  onAddChild: () => void;
  /** null: not mine to rename (view access, locked). */
  onRename: (() => void) | null;
  /** M157: 「移動先…」 (null: not offered, or the page is locked). */
  onMoveTo: (() => void) | null;
  onTrash: () => void;
  onTopLevel: (() => void) | null;
}) {
  const hub = useWikiHub(controller);
  const edit = levelRank(page.my_level) >= 2;
  const full = page.my_level === "full";
  const starred = hub?.isFavorite(page.id) ?? false;
  // The in-place title box takes the focus: the menu must not hand it back to ⋯ when it closes.
  const keepFocus = useRef(false);
  return (
    <Menu>
      <MenuTrigger asChild>
        <button type="button" aria-label={t("docs.pageActions", { title: pageTitle(page, t("docs.untitled")) })} className="flex h-6 w-6 items-center justify-center rounded text-muted hover:bg-ink/8 hover:text-ink">
          <MoreHorizontal size={15} />
        </button>
      </MenuTrigger>
      <MenuContent align="start" onCloseAutoFocus={(event) => { if (keepFocus.current) { keepFocus.current = false; event.preventDefault(); } }}>
        <MenuLabel>{pageTitle(page, t("docs.untitled"))}</MenuLabel>
        <MenuItem onSelect={onOpen}>{t("docs.open")}</MenuItem>
        {onNewTab && <MenuItem data-open-new-tab="" onSelect={onNewTab}>{t("tabs.openInNewTab")}</MenuItem>}
        <MenuItem onSelect={() => void setFavorite(controller, page.id, !starred)}>
          {starred ? <StarOff size={14} /> : <Star size={14} />} {starred ? t("docs.favorite.remove") : t("docs.favorite.add")}
        </MenuItem>
        {edit && <MenuItem onSelect={onAddChild}><FilePlus2 size={14} /> {t("docs.addChild")}</MenuItem>}
        {onRename && <MenuItem onSelect={() => { keepFocus.current = true; onRename(); }}><Pencil size={14} /> {t("docs.rename")}</MenuItem>}
        <MenuItem onSelect={() => void controller.copyPageLink(page.id)}><Copy size={14} /> {t("canvas.copyLink")}</MenuItem>
        {full && onMoveTo && <MenuItem onSelect={onMoveTo}><MoveRight size={14} /> {t("docs.moveTo.menu")}</MenuItem>}
        {full && onTopLevel && <MenuItem onSelect={onTopLevel}><FolderInput size={14} /> {t("docs.moveToTop")}</MenuItem>}
        {full && !page.locked && (
          <>
            <MenuSeparator />
            <MenuItem className="text-danger" onSelect={onTrash}><Trash2 size={14} /> {t("canvas.moveToTrash")}</MenuItem>
          </>
        )}
      </MenuContent>
    </Menu>
  );
}

/**
 * M157 (WIKI.md §33): the title edited in its row — Enter (not while converting Japanese) or leaving the box keeps it,
 * Esc goes back. An empty or unchanged title changes nothing.
 */
export function InlineRename({ controller, page, onDone }: { controller: AppController; page: Pick<PageItem, "id" | "title" | "icon" | "kind">; onDone: () => void }) {
  const [title, setTitle] = useState(page.title);
  const input = useRef<HTMLInputElement>(null);
  const finished = useRef(false);
  useEffect(() => {
    const el = input.current;
    if (!el) return;
    el.focus();
    el.select();
  }, []);
  const finish = (keep: boolean) => {
    if (finished.current) return;
    finished.current = true;
    const trimmed = title.trim();
    onDone();
    if (keep && trimmed && trimmed !== page.title) void updatePage(controller, page.id, { title: trimmed });
  };
  return (
    <span className="flex min-w-0 flex-1 items-center gap-1.5">
      <PageIcon controller={controller} icon={page.icon} kind={page.kind} size={15} />
      <input
        ref={input}
        aria-label={t("docs.titleLabel")}
        value={title}
        maxLength={200}
        data-inline-rename={page.id}
        className="h-6 min-w-0 flex-1 rounded border border-accent bg-canvas px-1 text-[13.5px] outline-none"
        onChange={(event) => setTitle(event.target.value)}
        onBlur={() => finish(true)}
        onKeyDown={(event) => {
          event.stopPropagation();
          if (isPlainEnter(event)) {
            event.preventDefault();
            finish(true);
          } else if (event.key === "Escape") {
            event.preventDefault();
            finish(false);
          }
        }}
      />
    </span>
  );
}

/**
 * M157 (WIKI.md §33): 「お気に入り」 — my starred pages in my order (the server lists only those I can still read), opened
 * with a click, dragged within the section to reorder, unstarred with ☆. Shown only when there is one.
 */
function Favorites({ controller, hub, selectedId, onOpen }: { controller: AppController; hub: WikiHub; selectedId: string | null; onOpen: (pageId: string) => void }) {
  const pages = hub.favoritePages();
  const [drag, setDrag] = useState<string | null>(null);
  const [over, setOver] = useState<{ id: string; zone: "before" | "after" } | null>(null);
  if (pages.length === 0) return null;
  const zoneOf = (event: DragEvent<HTMLElement>): "before" | "after" => {
    const box = event.currentTarget.getBoundingClientRect();
    return event.clientY - box.top < box.height / 2 ? "before" : "after";
  };
  const end = () => {
    setDrag(null);
    setOver(null);
  };
  return (
    <section aria-label={t("docs.favorite.section")} className="mb-3" data-favorites="">
      <div className="flex h-7 items-center gap-1.5 rounded-md px-2 text-[11px] font-semibold uppercase tracking-wide text-muted">
        <Star size={12} />
        <span className="flex-1">{t("docs.favorite.section")}</span>
      </div>
      <ul aria-label={t("docs.favorite.section")}>
        {pages.map((page) => {
          const zone = over?.id === page.id ? over.zone : null;
          return (
            <li key={page.id} data-favorite-row={page.id}
              className={cn("group/fav relative flex h-8 items-center gap-1 rounded-lg pl-2 pr-1 text-[13.5px]", page.id === selectedId ? "bg-accent-soft font-medium text-ink" : "hover:bg-panel-2", drag === page.id && "opacity-50")}
              draggable
              title={t("docs.favorite.reorderHint")}
              onDragStart={(event) => {
                event.dataTransfer.setData(FAVORITE_DRAG, page.id);
                event.dataTransfer.effectAllowed = "move";
                setDrag(page.id);
              }}
              onDragEnd={end}
              onDragOver={(event) => {
                if (!drag || drag === page.id) return;
                event.preventDefault();
                const next = zoneOf(event);
                if (over?.id !== page.id || over.zone !== next) setOver({ id: page.id, zone: next });
              }}
              onDragLeave={() => { if (zone) setOver(null); }}
              onDrop={(event) => {
                const dragged = drag ?? event.dataTransfer.getData(FAVORITE_DRAG);
                const where = zoneOf(event);
                event.preventDefault();
                end();
                if (!dragged || dragged === page.id) return;
                void moveFavorite(controller, dragged, where === "before" ? { before_id: page.id } : { after_id: page.id });
              }}
            >
              {zone === "before" && <span aria-hidden className="pointer-events-none absolute inset-x-1 top-0 h-0.5 rounded bg-accent" />}
              {zone === "after" && <span aria-hidden className="pointer-events-none absolute inset-x-1 bottom-0 h-0.5 rounded bg-accent" />}
              <button type="button" className="flex min-w-0 flex-1 items-center gap-1.5 text-left" aria-current={page.id === selectedId ? "page" : undefined} onClick={() => onOpen(page.id)}>
                <PageIcon controller={controller} icon={page.icon} kind={page.kind} size={15} />
                <span className="truncate">{pageTitle(page, t("docs.untitled"))}</span>
              </button>
              <button type="button" aria-label={t("docs.favorite.remove")} title={t("docs.favorite.remove")}
                className="flex h-6 w-6 shrink-0 items-center justify-center rounded text-muted opacity-0 transition-opacity hover:bg-ink/8 hover:text-ink focus-visible:opacity-100 group-hover/fav:opacity-100 pointer-coarse:opacity-100"
                onClick={() => void setFavorite(controller, page.id, false)}>
                <StarOff size={13} />
              </button>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

const recentOpenKey = (accountKey: string | null) => `chikuwa.docs.recentOpen:${accountKey ?? ""}`;

function readRecentOpen(accountKey: string | null): boolean {
  try {
    return localStorage.getItem(recentOpenKey(accountKey)) !== "0";
  } catch {
    return true;
  }
}

function writeRecentOpen(accountKey: string | null, open: boolean): void {
  try {
    if (open) localStorage.removeItem(recentOpenKey(accountKey));
    else localStorage.setItem(recentOpenKey(accountKey), "0");
  } catch {
    /* storage refused: it opens again next time */
  }
}

/**
 * M224 (WIKI.md §34.3-6): 「最近」 — the pages I opened lately, the newest first (the server lists only those I can still
 * read; a page opened here goes to the top at once). 5 until 「もっと見る」; the heading folds it. Shown only when there
 * is one.
 */
function Recent({ controller, hub, selectedId, onOpen, onOpenInNewTab }: { controller: AppController; hub: WikiHub; selectedId: string | null; onOpen: (pageId: string) => void; onOpenInNewTab?: (pageId: string, foreground: boolean) => void }) {
  const accountKey = controller.accountKey;
  const [open, setOpen] = useState(() => readRecentOpen(accountKey));
  const [more, setMore] = useState(false);
  const pages = hub.recentPages();
  if (pages.length === 0) return null;
  const shown = more ? pages : pages.slice(0, SIDEBAR_RECENT);
  const toggle = () => {
    setOpen((current) => {
      writeRecentOpen(accountKey, !current);
      return !current;
    });
  };
  return (
    <section aria-label={t("docs.recent.section")} className="mb-3" data-recent="">
      <button type="button" aria-expanded={open} onClick={toggle} title={open ? t("docs.collapse") : t("docs.expand")}
        className="flex h-7 w-full items-center gap-1.5 rounded-md px-2 text-left text-[11px] font-semibold uppercase tracking-wide text-muted hover:bg-panel-2 hover:text-ink">
        <Clock size={12} />
        <span className="flex-1">{t("docs.recent.section")}</span>
        <ChevronRight size={12} className={cn("transition-transform", open && "rotate-90")} />
      </button>
      {open && (
        <ul aria-label={t("docs.recent.section")}>
          {shown.map((page) => {
            const newTab = onOpenInNewTab && ((foreground: boolean) => onOpenInNewTab(page.id, foreground));
            return (
              <li key={page.id} data-recent-row={page.id}>
                <NewTabContextMenu onOpenInNewTab={newTab && (() => newTab(true))}>
                  <button type="button" aria-current={page.id === selectedId ? "page" : undefined}
                    {...middleClickProps(newTab)}
                    onClick={(event) => { if (!clickOrNewTab(event, newTab)) onOpen(page.id); }}
                    className={cn("flex h-8 w-full min-w-0 items-center gap-1.5 rounded-lg pl-2 pr-1 text-left text-[13.5px]", page.id === selectedId ? "bg-accent-soft font-medium text-ink" : "hover:bg-panel-2")}
                  >
                    <PageIcon controller={controller} icon={page.icon} kind={page.kind} size={15} />
                    <span className="truncate">{pageTitle(page, t("docs.untitled"))}</span>
                  </button>
                </NewTabContextMenu>
              </li>
            );
          })}
          {pages.length > SIDEBAR_RECENT && (
            <li>
              <button type="button" className="flex h-7 w-full items-center rounded-lg pl-2 text-left text-xs text-muted hover:bg-panel-2 hover:text-ink" onClick={() => setMore(!more)} data-recent-more="">
                {more ? t("docs.recent.less") : t("docs.recent.more")}
              </button>
            </li>
          )}
        </ul>
      )}
    </section>
  );
}
