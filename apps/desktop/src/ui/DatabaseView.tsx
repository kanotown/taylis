/**
 * M123 (WIKI.md §5, §9.1): a database page's table and calendar. The saved views are tabs; sorting, filtering and the
 * columns (order, width, hidden) change on this screen at once and are saved to the view by someone with full access
 * (「ビューを保存」). The server sorts and filters (`POST …/query`); a change of a row anywhere comes as
 * wiki.rows.changed and the rows are read again.
 *
 * - table: cells edited in place (a popover per type, a checkbox toggles), 「＋ 新規」 adds a row, the title's ↗ opens the
 *   row beside the table (its properties above its body); scrolls sideways on a narrow screen. M145 (WIKI.md §22.3):
 *   「新規」 starts from the database's default template (the server's choice), its ▾ lists the row templates (a row
 *   from one, ✎ to edit it, ☆ to make it the default), a blank row and a new template.
 * - calendar: a month by a date property; a row with a range spans its days, a click on a day adds a row on that day,
 *   a row dragged to another day moves its date (and its end with it). On a narrow screen, the month as an agenda.
 * - timeline (M231, WIKI.md §34.3-12, DbTimeline.tsx): bars across days to quarters, the window around the shown days
 *   asked for with `range`; a drag writes both dates in one write, with 「元に戻す」. On a narrow screen, an agenda.
 */
import { ArrowDown, ArrowUp, ArrowUpDown, CalendarDays, ChevronDown, ChevronLeft, ChevronRight, Columns3, Download, Eye, EyeOff, FileText, Filter, LayoutTemplate, Loader2, Maximize2, MoreHorizontal, Pencil, Plus, Save, Star, Trash2, X } from "lucide-react";
import { memo, type ReactNode, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";

import { ApiError } from "../api/errors";
import type { DatabaseOut, DbAggregate, DbCalcFn, DbGroupOut, DbProperty, DbRow, DbRowRef, DbSchemaOp, DbTemplateRef, DbView, DbViewIn, DbViewType } from "../api/types";
import type { AppController } from "../state/app";
import { getLocale, intlLocale, t, weekdayName, type MessageKey } from "../i18n";
import { CellDisplay, CellEditor, type DbCtx, PropertyDialog, PropIcon, propName } from "./DbCells";
import { CalcCell, FilterButton, SearchBox, selectClass, ToolButton } from "./DbQuery";
import { type CellKey, cellDomKey, cellFromDomKey, cellSelector, sameCell, stepCell, typedSeed } from "./dbTableNav";
import { BoardEmpty, BoardView, coverFromProp, GalleryView, type Grouping, LayoutButton, ListView, SectionHeader, ViewFooter, viewIcon } from "./DbViews";
import { before as valuesBefore, DEFAULT_ZOOM, timelineWindow, type Zoom } from "./dbTimelineLayout";
import { TimelineAgenda, TimelineView } from "./DbTimeline";
import { localZone, pageTitle } from "./docsActions";
import { DocsPaneContext, DocsSidePane } from "./DocsPanes";
import { useWikiHub } from "./DocsTree";
import { isImeKeyEvent, isPlainEnter } from "./ime";
import { Button, cn, Input, Menu, MenuContent, MenuItem, MenuSeparator, MenuTrigger, Modal, PopoverAnchor, PopoverContent, PopoverRoot, PopoverTrigger, useScrollRow } from "./primitives";
import {
  agenda,
  clampWidth,
  type Column,
  columnsOf,
  csvExportOf,
  databaseRights,
  daysBetween,
  firstDateProp,
  isDateish,
  layoutWeek,
  monthBounds,
  monthGrid,
  moveColumn,
  newViewId,
  readyFilter,
  shiftDate,
  sortable,
  spanOf,
  takesCalcOf,
  READ_ONLY_TYPES,
  todayIso,
  toViewColumns,
  viewBody,
  viewDiffers,
  asDate,
  boardValue,
  firstBoardProp,
  flattenSections,
  groupableProps,
  groupValue,
  moveInSections,
  placeIn,
  type Section,
  sectionsOf,
} from "./wikiDb";

const PAGE = 200;

/**
 * The view last shown of a database, on this device, by server and database (2026-11-16: by the database's id alone,
 * a server could name another workspace's database and read or set which view it opens with). The key before that
 * is still read, never written.
 */
function viewKey(server: string, databaseId: string): string {
  return `wikidb:view:${server}|${databaseId}`;
}

export function readRemembered(server: string, databaseId: string): string | null {
  try {
    return localStorage.getItem(viewKey(server, databaseId)) ?? localStorage.getItem(`wikidb:view:${databaseId}`);
  } catch {
    return null;
  }
}

export function remember(server: string, databaseId: string, viewId: string): void {
  try {
    localStorage.setItem(viewKey(server, databaseId), viewId);
  } catch {
    // private mode: the first view next time
  }
}

const VIEW_WORDS: Record<DbViewType, MessageKey> = {
  table: "docs.db.table",
  calendar: "docs.db.calendar",
  board: "docs.db.board",
  list: "docs.db.list",
  gallery: "docs.db.gallery",
  timeline: "docs.db.timeline",
};

export function viewName(view: Pick<DbView, "name" | "type">): string {
  return view.name || t(VIEW_WORDS[view.type] ?? "docs.db.table");
}

/** A new view of a type (M147): a board's columns by the first select / person / checkbox; a board, list or gallery
 * shows the first three properties (not the board's own) on its cards. */
export function newView(database: DatabaseOut, type: DbViewType): DbViewIn {
  const base: DbViewIn = { name: "", type, columns: [], sort: [], filter: null, date_prop_id: null, group_by: null, cover: "body", card_size: "medium" };
  if (type === "calendar") return { ...base, date_prop_id: firstDateProp(database)?.id ?? null };
  if (type === "table") return base;
  // M231: a timeline by the first date, a month across; its bars show the title only until properties are shown.
  if (type === "timeline") {
    return { ...base, date_prop_id: firstDateProp(database)?.id ?? null, end_prop_id: null, zoom: DEFAULT_ZOOM, arrows_by: null, columns: database.properties.map((p) => ({ prop_id: p.id, hidden: p.type !== "title" })) };
  }
  const board = type === "board" ? firstBoardProp(database) : null;
  let shown = 0;
  const columns = database.properties.map((p) => {
    const show = p.type === "title" || (p.id !== board?.id && shown < 3);
    if (p.type !== "title" && show) shown += 1;
    return { prop_id: p.id, hidden: !show };
  });
  return { ...base, columns, group_by: board ? { prop_id: board.id, date_unit: null, hidden: [], hide_empty: false, status_group: false } : null };
}

/**
 * M149 (WIKI.md §22.5): the database embedded in a page's body (`![…](page:<id>#view=<view>)`): that view only, its
 * first EMBED_ROWS rows and 「すべて表示」, rows open as their pages. Cells and rows edit as on the database's own page
 * (the same rights).
 */
export interface DbEmbed {
  viewId: string | null;
  /** M222 (WIKI.md §34.3-3): the page holding the embed (its page-only views belong to it). */
  hostPageId?: string | null;
  /** M222: points the embed at a view (`#view=<id>`; null: the database's first) — only while the page is edited. */
  onView?: (viewId: string | null) => void;
  /** The title row (the database's current name and icon, which opens it). */
  header: ReactNode;
  onOpenAll: () => void;
  /** Shown instead when the database cannot be read (gone, no access, not a database): never its name. */
  unavailable: ReactNode;
}

export const EMBED_ROWS = 10;

export function DatabaseView({ controller, databaseId, compact, renderPeek, onOpenRowPage, embed = null }: {
  controller: AppController;
  databaseId: string;
  compact: boolean;
  /** The row beside the table (a wide screen); a narrow one opens the row as its page. */
  renderPeek: (rowId: string, close: () => void, actions: ReactNode | null) => ReactNode;
  onOpenRowPage: (rowId: string) => void;
  embed?: DbEmbed | null;
}) {
  const hub = useWikiHub(controller);
  const server = controller.api?.baseUrl ?? "";
  const [database, setDatabase] = useState<DatabaseOut | null>(null);
  const [failed, setFailed] = useState(false);
  const [viewId, setViewId] = useState<string | null>(() => (embed ? embed.viewId : readRemembered(server, databaseId)));
  const [draft, setDraft] = useState<DbViewIn | null>(null);
  const [rows, setRows] = useState<DbRow[]>([]);
  // M147: a grouped answer's groups and the group of each row (null: not grouped).
  const [groups, setGroups] = useState<DbGroupOut[] | null>(null);
  const [rowGroups, setRowGroups] = useState<string[]>([]);
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const [refs, setRefs] = useState<Map<string, DbRowRef>>(new Map());
  const [total, setTotal] = useState(0);
  const [cursor, setCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [peek, setPeek] = useState<string | null>(null);
  const [month, setMonth] = useState(() => { const now = new Date(); return { year: now.getFullYear(), month: now.getMonth() }; });
  // M231: the day the timeline's window is around (today at first; scrolling near an edge moves it).
  const [timelineAnchor, setTimelineAnchor] = useState(() => todayIso());
  const [propDialog, setPropDialog] = useState<{ prop: DbProperty | null } | null>(null);
  const [renaming, setRenaming] = useState<DbView | null>(null);
  // M221 (WIKI.md §34.3-2): the search in the view (not saved) and the answer's calculations over every row.
  const [search, setSearch] = useState("");
  const [aggregates, setAggregates] = useState<Record<string, DbAggregate> | null>(null);
  const loadSeq = useRef(0);

  const view = database ? database.views.find((v) => v.id === viewId) ?? database.views[0]! : null;
  // M144 (WIKI.md §22.2): editors shape the database (properties, options, views); deleting and retyping is full.
  // M157 (WIKI.md §33): a locked database keeps its properties and views (its rows stay editable, as in Notion). The
  // tree's newer word wins (wiki.page.updated arrives before the database is read again).
  const listedLock = hub?.page(databaseId)?.locked;
  const locked = listedLock ?? !!database?.locked;
  const rights = databaseRights(database?.my_level, controller.isGuest);
  const { canEdit } = rights;
  const canShape = rights.canShape && !locked;
  const canDestroy = rights.canDestroy && !locked;

  const embedded = embed !== null;
  // M239: the page's right-hand pane for the row's peek (none: the box beside the view, as before).
  const paneHost = useContext(DocsPaneContext);
  const tabRow = useScrollRow<HTMLDivElement>();
  // M222: an embed of a page-only view asks for it by name (the database's own views never list it).
  const embedViewId = embed?.viewId ?? null;
  const loadDatabase = useCallback(async () => {
    const api = controller.api;
    if (!api) return;
    try {
      const next = await api.wikiDatabase(databaseId, embedViewId);
      setDatabase((current) => (current && current.schema_version === next.schema_version && current.row_count === next.row_count && sameTemplates(current, next) ? current : next));
      setFailed(false);
    } catch (error) {
      setFailed(true);
      if (!(error instanceof ApiError && (error.status === 404 || (embedded && error.status === 403)))) controller.setError(error);
    }
  }, [controller, databaseId, embedded, embedViewId]);
  useEffect(() => { void loadDatabase(); }, [loadDatabase]);

  // The screen's sort / filter / columns start as the view's, and follow it while unchanged here.
  const savedBody = view ? JSON.stringify(viewBody(view)) : "";
  const lastSaved = useRef<string>("");
  useEffect(() => {
    if (!view) return;
    setDraft((current) => (current === null || JSON.stringify(current) === lastSaved.current || current.type !== view.type ? viewBody(view) : current));
    lastSaved.current = savedBody;
  }, [view?.id, savedBody]); // eslint-disable-line react-hooks/exhaustive-deps

  const datePropId = draft?.type === "calendar" ? draft.date_prop_id ?? (database ? firstDateProp(database)?.id ?? null : null) : null;
  const grid = useMemo(() => monthGrid(month.year, month.month, 1), [month]);
  // M231 (WIKI.md §34.3-12): a timeline asks for the rows that touch its window (up to the end date, if any) and those
  // with no date (「日付なし」).
  const timelineStart = draft?.type === "timeline" ? database?.properties.find((p) => p.id === draft.date_prop_id && isDateish(p.type)) ?? null : null;
  const timelineEnd = timelineStart && draft?.end_prop_id ? database?.properties.find((p) => p.id === draft.end_prop_id && isDateish(p.type) && p.id !== timelineStart.id) ?? null : null;
  const zoom: Zoom = (draft?.zoom as Zoom | null | undefined) ?? DEFAULT_ZOOM;
  const timelineWin = useMemo(() => timelineWindow(timelineAnchor, zoom), [timelineAnchor, zoom]);
  const range = draft?.type === "calendar" && datePropId
    ? { prop_id: datePropId, start: grid[0]![0]!, end: grid[5]![6]! }
    : timelineStart
      ? { prop_id: timelineStart.id, start: timelineWin.start, end: timelineWin.end, end_prop_id: timelineEnd?.id ?? null, undated: true }
      : null;
  // M147: every view but the calendar may be grouped (a board always is, once it has its property).
  const grouped = !!draft && draft.type !== "calendar" && !!draft.group_by?.prop_id;
  // M157 (WIKI.md §33): a gallery's pictures are the first image of each row's body or its page cover.
  const coverSource = draft?.type === "gallery" ? draft.cover ?? "body" : "none";
  const covers = coverSource !== "none";
  // M221: only the calculations the properties still take (a type changed since they were saved).
  const calcs = useMemo(() => {
    const out: Record<string, DbCalcFn> = {};
    for (const [propId, fn] of Object.entries(draft?.calcs ?? {})) {
      const prop = database?.properties.find((p) => p.id === propId);
      if (prop && takesCalcOf(prop, fn)) out[propId] = fn;
    }
    return out;
  }, [draft?.calcs, database?.properties]);
  const queryKey = draft ? JSON.stringify({ s: draft.sort, f: readyFilter(draft.filter), r: range, type: draft.type, g: grouped ? draft.group_by : null, cv: coverSource, cp: draft.cover_prop_id ?? null, k: draft.type === "table" ? calcs : {}, q: search }) : "";

  const loadRows = useCallback(async (more = false) => {
    const api = controller.api;
    if (!api || !draft || !view) return;
    if ((draft.type === "calendar" || draft.type === "timeline") && !range) {
      setRows([]);
      setTotal(0);
      return;
    }
    const seq = ++loadSeq.current;
    setLoading(true);
    try {
      const out = await api.queryWikiRows(databaseId, {
        view_id: view.id,
        sort: draft.sort ?? [],
        filter: readyFilter(draft.filter),
        // M221: the draft's calculations (only a table shows them) and the search in the view.
        calcs: draft.type === "table" ? calcs : {},
        ...(search ? { q: search } : {}),
        range,
        cursor: more ? cursor : null,
        limit: embedded && !range ? EMBED_ROWS : range || grouped ? 1000 : PAGE,
        grouped,
        group_by: grouped ? draft.group_by : null,
        covers,
        ...(covers ? { cover: coverSource, ...(coverFromProp(coverSource) ? { cover_prop_id: draft.cover_prop_id ?? null } : {}) } : {}),
        tz: localZone(),
      });
      if (seq !== loadSeq.current) return;
      setRows((current) => (more ? [...current, ...out.rows] : out.rows));
      setGroups(out.groups ?? null);
      setRowGroups((current) => (more ? [...current, ...(out.row_groups ?? [])] : out.row_groups ?? []));
      setRefs((current) => {
        const next = new Map(more ? current : []);
        for (const ref of out.refs) next.set(ref.id, ref);
        return next;
      });
      setTotal(out.total);
      setAggregates(out.aggregates ?? null);
      setCursor(out.next_cursor ?? null);
      if (database && out.schema_version !== database.schema_version) void loadDatabase();
    } catch (error) {
      if (seq === loadSeq.current) controller.setError(error);
    } finally {
      if (seq === loadSeq.current) setLoading(false);
    }
  }, [controller, databaseId, queryKey, view?.id, cursor, database?.schema_version]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { void loadRows(false); }, [queryKey, view?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  // wiki.rows.changed (and a reconnect): read again, collapsing a burst.
  const reload = useRef<() => void>(() => {});
  reload.current = () => { void loadDatabase(); void loadRows(false); };
  useEffect(() => {
    if (!hub) return;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const off = hub.onRows(databaseId, () => {
      if (timer) clearTimeout(timer);
      timer = setTimeout(() => reload.current(), 300);
    });
    return () => { off(); if (timer) clearTimeout(timer); };
  }, [hub, databaseId]);

  const setCell = useCallback(async (row: DbRow, propId: string, value: unknown) => {
    const api = controller.api;
    if (!api) return;
    const patch = (r: DbRow): DbRow => {
      if (r.id !== row.id) return r;
      if (propId === "title") return { ...r, title: String(value ?? "") };
      const prop = database?.properties.find((p) => p.id === propId);
      if (prop?.type === "relation") return { ...r, relations: { ...r.relations, [propId]: (value as string[]) ?? [] } };
      const props = { ...r.props } as Record<string, unknown>;
      if (value === null || value === false) delete props[propId];
      else props[propId] = value;
      return { ...r, props: props as DbRow["props"] };
    };
    setRows((current) => current.map(patch));
    try {
      const out = await api.setWikiCells(row.id, { [propId]: value }, crypto.randomUUID());
      setRows((current) => current.map((r) => (r.id === out.row.id ? out.row : r)));
      // A value may move the row to another group: read the groups again.
      if (grouped) void loadRows(false);
      setRefs((current) => {
        const next = new Map(current);
        for (const ref of out.refs) next.set(ref.id, ref);
        return next;
      });
    } catch (error) {
      controller.setError(error);
      void loadRows(false);
    }
  }, [controller, database, loadRows, grouped]);

  /** M231: a timeline's drag — a row's dates in one write (`PATCH …/props`), shown at once; the notice's 「元に戻す」 writes
   * the values before back (not undone again). A refusal (a locked row, no access) shows its error and reads the rows. */
  const writeDates = useCallback(async (row: DbRow, set: Record<string, unknown>, undoable = true) => {
    const api = controller.api;
    if (!api) return;
    const prior = valuesBefore(row, set);
    setRows((current) => current.map((r) => {
      if (r.id !== row.id) return r;
      const props = { ...r.props } as Record<string, unknown>;
      for (const [id, value] of Object.entries(set)) {
        if (value === null) delete props[id];
        else props[id] = value;
      }
      return { ...r, props: props as DbRow["props"] };
    }));
    try {
      const out = await api.setWikiCells(row.id, set, crypto.randomUUID());
      setRows((current) => current.map((r) => (r.id === out.row.id ? out.row : r)));
      // A date may be the lanes' groups: read them again.
      if (grouped && draft?.group_by && draft.group_by.prop_id in set) void loadRows(false);
      if (undoable) {
        controller.setNotice(t("docs.timeline.moved", { title: out.row.title || t("docs.untitled") }), {
          label: t("docs.timeline.undo"),
          run: () => void writeDatesRef.current(out.row, prior, false),
        });
      }
    } catch (error) {
      controller.setError(error);
      void loadRows(false);
    }
  }, [controller, grouped, draft?.group_by, loadRows]);
  const writeDatesRef = useRef(writeDates);
  writeDatesRef.current = writeDates;

  const changeSchema = useCallback(async (ops: DbSchemaOp[]) => {
    const api = controller.api;
    if (!api || !database) return null;
    try {
      const next = await api.changeWikiSchema(databaseId, { base_schema_version: database.schema_version, ops });
      setDatabase(next);
      void loadRows(false);
      return next;
    } catch (error) {
      controller.setError(error);
      if (error instanceof ApiError && error.status === 409) void loadDatabase();
      return null;
    }
  }, [controller, database, databaseId, loadDatabase, loadRows]);

  const openRow = useCallback((rowId: string) => {
    if (compact || embedded) onOpenRowPage(rowId);
    else setPeek(rowId);
  }, [compact, embedded, onOpenRowPage]);

  /** A new row: from the default template (the server's choice) unless `from` says a template, a blank row or a new
   * row template (M145). A template is not a row of the table: it opens beside it to be written. */
  const addRow = async (props: Record<string, unknown> = {}, from: { templateId?: string | null; blank?: boolean; isTemplate?: boolean } = {}): Promise<DbRow | null> => {
    const api = controller.api;
    if (!api) return null;
    try {
      const out = await api.createWikiRow(databaseId, {
        title: "",
        props,
        template_id: from.templateId ?? null,
        blank: from.blank ?? false,
        is_template: from.isTemplate ?? false,
        tz: localZone(),
        client_save_id: crypto.randomUUID(),
      });
      if (from.isTemplate) {
        void loadDatabase();
        return out.row;
      }
      if (grouped) {
        void loadRows(false);
      } else {
        setRows((current) => [...current, out.row]);
        setTotal((n) => n + 1);
      }
      return out.row;
    } catch (error) {
      controller.setError(error);
      return null;
    }
  };
  const setDefaultTemplate = async (templateId: string | null) => {
    const api = controller.api;
    if (!api) return;
    try {
      setDatabase(await api.setWikiDefaultTemplate(databaseId, templateId));
    } catch (error) {
      controller.setError(error);
    }
  };

  /** M147: a board's card to another column (its value) and / or another place (the rows' order), in one write; shown at
   * once, then the server's groups. */
  const moveCard = async (row: DbRow, from: string, to: string, index: number) => {
    const api = controller.api;
    const prop = draft?.group_by ? database?.properties.find((p) => p.id === draft.group_by!.prop_id) : null;
    if (!api || !prop || !groups) return;
    const manual = (draft?.sort ?? []).length === 0;
    const sections = sectionsOf(groups, rows, rowGroups);
    const set: Record<string, unknown> = from === to ? {} : { [prop.id]: boardValue(prop, row, from, to) };
    const place = manual ? placeIn(sections.find((s) => s.key === to)?.rows ?? [], row.id, index) : {};
    if (Object.keys(set).length === 0 && !place.before_id && !place.after_id) return;
    const props = { ...row.props } as Record<string, unknown>;
    if (prop.id in set) {
      if (set[prop.id] === null || set[prop.id] === false) delete props[prop.id];
      else props[prop.id] = set[prop.id];
    }
    const moved: DbRow = { ...row, props: props as DbRow["props"] };
    const next = flattenSections(moveInSections(sections, moved, from, to, manual ? index : Number.MAX_SAFE_INTEGER));
    setRows(next.rows);
    setRowGroups(next.rowGroups);
    setGroups(groups.map((g) => ({ ...g, count: g.count + (from === to ? 0 : g.key === to ? 1 : g.key === from ? -1 : 0) })));
    try {
      await api.moveWikiRow(row.id, { set, ...place, client_op_id: crypto.randomUUID() });
    } catch (error) {
      controller.setError(error);
    }
    void loadRows(false);
  };

  const saveView = async (body: DbViewIn, id = view?.id) => {
    const api = controller.api;
    if (!api || !id) return;
    try {
      const next = await api.putWikiView(databaseId, id, body);
      setDatabase(next);
      lastSaved.current = JSON.stringify(body);
      setViewId(id);
      if (!body.host_page_id) remember(server, databaseId, id);
      return true;
    } catch (error) {
      controller.setError(error);
      return false;
    }
  };
  /** M222 (WIKI.md §34.3-3): what the embed shows now, as a view of this page only (then edited here), and back. */
  const makePageView = async () => {
    if (!draft || !embed?.hostPageId || !embed.onView) return;
    const id = newViewId();
    if (await saveView({ ...draft, host_page_id: embed.hostPageId }, id)) embed.onView(id);
  };
  const deletePageView = async (id: string) => {
    if (await deleteView(id)) embed?.onView?.(null);
  };
  const deleteView = async (id: string) => {
    const api = controller.api;
    if (!api) return;
    try {
      const next = await api.deleteWikiView(databaseId, id);
      setDatabase(next);
      if (id === view?.id) setViewId(next.views[0]?.id ?? null);
      return true;
    } catch (error) {
      controller.setError(error);
      return false;
    }
  };
  const exportCsv = async () => {
    const api = controller.api;
    if (!api) return;
    try {
      // Functional review v0.1.84 #2: exactly what the view shows — its draft's sort, filter, groups (the hidden ones
      // left out) and columns, as loadRows asks for the rows.
      const blob = await api.exportWikiDatabaseCsv(databaseId, csvExportOf(view?.id ?? null, draft, grouped, localZone(), search));
      const title = hub?.page(databaseId)?.title?.replace(/[\\/:*?"<>|]+/g, "_") || "database";
      await controller.saveFile(`${title}.csv`, blob);
    } catch (error) {
      controller.setError(error);
    }
  };

  // One identity while nothing in it changes: the table's cells (React.memo) are not redrawn by the loading mark or a pane.
  const ctx = useMemo<DbCtx | null>(
    () => (database ? { controller, database, refs, canEdit, canShape, canDestroy, setCell, changeSchema, openRow } : null),
    [controller, database, refs, canEdit, canShape, canDestroy, setCell, changeSchema, openRow],
  );

  if (!database || !draft || !view || !ctx) {
    if (embed && failed) return <>{embed.unavailable}</>;
    return failed ? <p className="py-6 text-sm text-muted">{t("docs.db.loadFailed")}</p> : <div className="flex justify-center py-8"><Loader2 size={20} className="animate-spin text-muted" /></div>;
  }

  // M222: a page-only view is this page's (saved, renamed, deleted by whoever edits the page) or another page's (a
  // duplicated page's embed: copied into this page's own before it is changed).
  const canEditPage = embedded && !!embed?.onView && !!embed?.hostPageId;
  const pageView = view.host_page_id ? (view.host_page_id === embed?.hostPageId ? "mine" : "other") : null;
  const canSave = pageView ? pageView === "mine" && canEditPage : canShape;
  const columns = columnsOf(database.properties, draft.columns ?? []);
  const setColumns = (next: Column[]) => setDraft({ ...draft, columns: toViewColumns(next) });
  const differs = viewDiffers(view, draft);
  // M149: an embed shows its first rows; the rest are on the database's page.
  const more = !embedded && !!cursor;
  const newMenu = (
    <NewRowMenu templates={database.templates ?? []} defaultId={database.default_template_id ?? null}
      onFrom={async (templateId) => { const row = await addRow({}, templateId ? { templateId } : { blank: true }); if (row) openRow(row.id); }}
      onNewTemplate={async () => { const row = await addRow({}, { isTemplate: true }); if (row) openRow(row.id); }}
      onEdit={openRow}
      onDefault={(id) => void setDefaultTemplate(id)}
    />
  );
  // M147: the groups of the answer (the board's columns, the table's / list's / gallery's sections).
  const groupProp = draft.type !== "calendar" && draft.group_by ? database.properties.find((p) => p.id === draft.group_by!.prop_id) ?? null : null;
  const sections: Section[] | null = groupProp && groups ? sectionsOf(groups, rows, rowGroups) : null;
  const grouping = groupProp && sections && draft.type !== "board" ? {
    prop: groupProp,
    unit: draft.group_by?.date_unit ?? null,
    sections,
    collapsed,
    onToggle: (key: string) => setCollapsed((current) => { const next = new Set(current); if (next.has(key)) next.delete(key); else next.add(key); return next; }),
  } : null;
  const databases = [...(hub?.pages.values() ?? [])].filter((p) => p.kind === "database").map((p) => ({ id: p.id, title: p.title }));
  if (!databases.some((d) => d.id === databaseId)) databases.unshift({ id: databaseId, title: hub?.page(databaseId)?.title ?? "" });
  // M239: in the page's pane the row's own bar carries ⤢ and × (`actions`, one bar as Notion's side peek); the box
  // beside the view (no pane host: a test's harness) keeps its row of them above.
  const peekActions = (rowId: string) => (
    <span className="flex shrink-0 items-center gap-0.5 border-l border-line pl-1" data-peek-actions="">
      <button type="button" aria-label={t("docs.db.openFull")} title={t("docs.db.openFull")} className="inline-flex h-8 w-8 items-center justify-center rounded-lg hover:bg-ink/6" onClick={() => onOpenRowPage(rowId)}><Maximize2 size={14} /></button>
      <button type="button" aria-label={t("common.close")} title={t("common.close")} className="inline-flex h-8 w-8 items-center justify-center rounded-lg hover:bg-ink/6" onClick={() => setPeek(null)}><X size={15} /></button>
    </span>
  );
  const peekBody = (rowId: string, inPane: boolean) => (
    <>
      {!inPane && (
        <div className="flex h-9 shrink-0 items-center justify-end gap-1 border-b border-line px-1.5">
          <button type="button" aria-label={t("docs.db.openFull")} title={t("docs.db.openFull")} className="inline-flex h-7 w-7 items-center justify-center rounded-md hover:bg-ink/6" onClick={() => onOpenRowPage(rowId)}><Maximize2 size={14} /></button>
          <button type="button" aria-label={t("common.close")} title={t("common.close")} className="inline-flex h-7 w-7 items-center justify-center rounded-md hover:bg-ink/6" onClick={() => setPeek(null)}><X size={15} /></button>
        </div>
      )}
      <div className="flex min-h-0 flex-1 flex-col">{renderPeek(rowId, () => setPeek(null), inPane ? peekActions(rowId) : null)}</div>
    </>
  );

  return (
    <div className={cn("@container/db min-w-0", embed ? "my-3 rounded-xl border border-line px-3 pb-1 pt-2" : "mt-6")} data-database={databaseId} data-embed={embed ? view.id : undefined}>
      <div className="flex flex-wrap items-center gap-1 border-b border-line pb-1.5">
        {embed ? (
          <div className="flex min-w-0 flex-1 flex-wrap items-center gap-1.5 text-sm">
            {embed.header}
            <span className="inline-flex items-center gap-1 text-muted" data-embed-view>
              <ViewTypeIcon type={view.type} />
              {viewName(view)}
            </span>
            {pageView && (
              <span data-page-view className="rounded-full border border-line px-1.5 text-xs text-muted" title={t("docs.embed.pageOnlyHint")}>
                {t("docs.embed.pageOnly")}
              </span>
            )}
          </div>
        ) : (
        // M239: the views stay on one line and scroll sideways (faded edges) instead of wrapping into rows.
        <div ref={tabRow} role="tablist" aria-label={t("docs.db.views")} className="scroll-row flex min-w-32 flex-1 basis-0 items-center gap-0.5 overflow-x-auto" data-view-tabs="">
          {database.views.map((v) => (
            <ViewTab key={v.id} view={v} active={v.id === view.id} canShape={canShape} last={database.views.length === 1}
              onPick={() => { setViewId(v.id); remember(server, databaseId, v.id); setDraft(viewBody(v)); lastSaved.current = JSON.stringify(viewBody(v)); setSearch(""); }}
              onRename={() => setRenaming(v)}
              onDelete={() => void deleteView(v.id)}
            />
          ))}
          {canShape && database.views.length < database.limits.views && (
            <Menu>
              <MenuTrigger asChild>
                <button type="button" aria-label={t("docs.db.addView")} title={t("docs.db.addView")} className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-muted hover:bg-ink/6 hover:text-ink"><Plus size={15} /></button>
              </MenuTrigger>
              <MenuContent align="start">
                {(["table", "board", "list", "gallery", "calendar", "timeline"] as const).map((type) => {
                  const Icon = viewIcon(type);
                  const disabled = ((type === "calendar" || type === "timeline") && !firstDateProp(database)) || (type === "board" && !firstBoardProp(database));
                  return (
                    <MenuItem key={type} disabled={disabled} title={type === "board" && disabled ? t("docs.db.needBoardProp") : undefined} onSelect={() => void saveView(newView(database, type), newViewId())}>
                      <Icon size={14} /> {t(VIEW_WORDS[type])}
                    </MenuItem>
                  );
                })}
              </MenuContent>
            </Menu>
          )}
        </div>
        )}
        <div className="ml-auto flex flex-wrap items-center justify-end gap-0.5" data-view-tools="">
          {loading &&<Loader2 size={14} className="mr-1 animate-spin text-muted" />}
          <SearchBox key={view.id} value={search} onSearch={setSearch} />
          <SortButton database={database} draft={draft} onChange={(sort) => setDraft({ ...draft, sort })} />
          <FilterButton ctx={ctx} draft={draft} onChange={(filter) => setDraft({ ...draft, filter })} />
          {draft.type !== "calendar" && <ColumnsButton columns={columns} canShape={canShape} onChange={setColumns} onAdd={() => setPropDialog({ prop: null })} onEdit={(prop) => setPropDialog({ prop })} />}
          {draft.type !== "calendar" && <LayoutButton ctx={ctx} draft={draft} groups={groups} onChange={setDraft} />}
          {differs && (
            <>
              <Button size="sm" variant="ghost" onClick={() => setDraft(viewBody(view))}>{t("docs.db.reset")}</Button>
              {canSave && <Button size="sm" onClick={() => void saveView(draft)}><Save size={13} /> {t("docs.db.saveView")}</Button>}
            </>
          )}
          <Menu>
            <MenuTrigger asChild>
              <button type="button" aria-label={t("docs.db.more")} title={t("docs.db.more")} className="inline-flex h-7 w-7 items-center justify-center rounded-md text-ink hover:bg-ink/6"><MoreHorizontal size={16} /></button>
            </MenuTrigger>
            <MenuContent align="end">
              <MenuItem onSelect={() => void exportCsv()}><Download size={14} /> {t("docs.db.exportCsv")}</MenuItem>
              {canShape && <MenuItem onSelect={() => setPropDialog({ prop: null })}><Plus size={14} /> {t("docs.db.addProperty")}</MenuItem>}
              {canEditPage && pageView !== "mine" && (
                <MenuItem data-make-page-view onSelect={() => void makePageView()}><Filter size={14} /> {t("docs.embed.makePageView")}</MenuItem>
              )}
              {canEditPage && pageView === "mine" && (
                <>
                  <MenuSeparator />
                  <MenuItem onSelect={() => setRenaming(view)}><Pencil size={14} /> {t("docs.db.renameView")}</MenuItem>
                  <MenuItem data-delete-page-view onSelect={() => void deletePageView(view.id)}><Trash2 size={14} /> {t("docs.embed.deletePageView")}</MenuItem>
                </>
              )}
            </MenuContent>
          </Menu>
        </div>
      </div>
      {draft.type === "calendar" && (
        <CalendarBar database={database} propId={datePropId} month={month} onMonth={setMonth} onProp={(id) => setDraft({ ...draft, date_prop_id: id })} />
      )}
      <div className="flex min-w-0 gap-3">
        <div className="min-w-0 flex-1">
          {draft.type === "board" ? (
            groupProp && groups ? (
              <>
                <BoardView ctx={ctx} columns={columns} prop={groupProp} unit={draft.group_by?.date_unit ?? null} sections={sections ?? []}
                  manual={(draft.sort ?? []).length === 0}
                  onMove={(row, from, to, index) => void moveCard(row, from, to, index)}
                  onAddIn={async (key) => {
                    const value = groupValue(groupProp, key, draft.group_by?.date_unit ?? null);
                    const row = await addRow(value === undefined ? {} : { [groupProp.id]: value });
                    if (row) openRow(row.id);
                  }}
                  onHidden={(key, hide) => setDraft({ ...draft, group_by: { ...draft.group_by!, hidden: hide ? [...(draft.group_by!.hidden ?? []), key] : (draft.group_by!.hidden ?? []).filter((k) => k !== key) } })}
                />
                <ViewFooter ctx={ctx} total={total} hasMore={more} onMore={() => void loadRows(true)} onAddRow={() => void addRow()} newMenu={newMenu} />
              </>
            ) : groupProp ? null : (
              <BoardEmpty hasProps={groupableProps(database.properties, "board").length > 0} />
            )
          ) : draft.type === "list" || draft.type === "gallery" ? (
            <>
              {draft.type === "list" ? (
                <ListView ctx={ctx} columns={columns} rows={rows} grouping={grouping} />
              ) : (
                <GalleryView ctx={ctx} columns={columns} rows={rows} grouping={grouping} cover={draft.cover ?? "body"} size={draft.card_size ?? "medium"} />
              )}
              <ViewFooter ctx={ctx} total={total} hasMore={more} onMore={() => void loadRows(true)} onAddRow={() => void addRow()} newMenu={newMenu} />
            </>
          ) : draft.type === "table" ? (
            <TableView ctx={ctx} columns={columns} rows={rows} total={total} hasMore={more} onMore={() => void loadRows(true)} grouping={grouping}
              onColumns={setColumns} onAddRow={() => void addRow()} onEditProp={canShape ? (prop) => setPropDialog({ prop }) : null}
              newMenu={newMenu}
              onAddProp={canShape ? () => setPropDialog({ prop: null }) : null}
              onSort={(propId, direction) => setDraft({ ...draft, sort: [{ prop_id: propId, direction }] })}
              calc={{
                calcs,
                aggregates,
                onChange: (propId, fn) => {
                  const next = { ...(draft.calcs ?? {}) };
                  if (fn) next[propId] = fn;
                  else delete next[propId];
                  setDraft({ ...draft, calcs: next });
                },
              }}
            />
          ) : draft.type === "timeline" ? (
            timelineStart ? (
              compact ? (
                <TimelineAgenda ctx={ctx} rows={rows} startProp={timelineStart} endProp={timelineEnd} zoom={zoom} />
              ) : (
                <TimelineView ctx={ctx} rows={rows} columns={columns} startProp={timelineStart} endProp={timelineEnd}
                  arrowsBy={draft.arrows_by ?? null} zoom={zoom} win={timelineWin} anchor={timelineAnchor} grouping={grouping}
                  onWindow={setTimelineAnchor}
                  onZoom={(next, around) => { setTimelineAnchor(around); setDraft({ ...draft, zoom: next }); }}
                  onWrite={(row, set) => void writeDates(row, set)}
                  onCreate={async (set, group) => {
                    const value = group !== null && groupProp ? groupValue(groupProp, group, draft.group_by?.date_unit ?? null) : undefined;
                    const row = await addRow({ ...(value === undefined || !groupProp ? {} : { [groupProp.id]: value }), ...set });
                    if (row) openRow(row.id);
                  }}
                />
              )
            ) : (
              <p className="py-6 text-sm text-muted">{t("docs.timeline.needDateProp")}</p>
            )
          ) : datePropId ? (
            compact ? (
              <AgendaView ctx={ctx} rows={rows} propId={datePropId} month={month} />
            ) : (
              <CalendarView ctx={ctx} rows={rows} propId={datePropId} grid={grid} month={month}
                onAddOn={async (day) => {
                  const prop = database.properties.find((p) => p.id === datePropId);
                  if (prop?.type !== "date") return;
                  const row = await addRow({ [datePropId]: { start: day, end: null, time: false } });
                  if (row) openRow(row.id);
                }}
              />
            )
          ) : (
            <p className="py-6 text-sm text-muted">{t("docs.db.needDateProp")}</p>
          )}
        </div>
        {peek && !compact && !paneHost?.host && (
          <aside aria-label={t("docs.db.rowPane")} className="flex max-h-[80vh] w-[440px] shrink-0 flex-col overflow-hidden rounded-xl border border-line bg-canvas shadow-sm" data-row-peek={peek}>
            {peekBody(peek, false)}
          </aside>
        )}
        {/* M239 (MOBILE_UI.md §34.4): on a page, the row opens in the page's right-hand pane (full height, resizable,
            over the page when it would be cramped) instead of a box squeezed in beside the view. */}
        {peek && !compact && paneHost?.host && createPortal(
          <DocsSidePane kind="peek" area={paneHost.area} reserved={paneHost.reserved} label={t("docs.db.rowPane")} data-row-peek={peek}>
            {peekBody(peek, true)}
          </DocsSidePane>,
          paneHost.host,
        )}
      </div>
      {embed && (
        <div className="flex justify-end border-t border-line pt-1">
          <button type="button" data-embed-all className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-sm text-accent hover:bg-accent-soft/40" onClick={embed.onOpenAll}>
            <Maximize2 size={13} aria-hidden="true" /> {t("docs.embed.showAll")}
          </button>
        </div>
      )}
      {propDialog && <PropertyDialog ctx={ctx} prop={propDialog.prop} databases={databases} onClose={() => setPropDialog(null)} />}
      {renaming && <RenameView view={renaming} onClose={() => setRenaming(null)} onSave={(name) => { setRenaming(null); void saveView({ ...viewBody(renaming), name }, renaming.id); }} />}
    </div>
  );
}

function ViewTypeIcon({ type }: { type: DbViewType }) {
  const Icon = viewIcon(type);
  return <Icon size={13} aria-hidden="true" />;
}

/** Whether two answers list the same row templates and default (M145): a change re-renders the ▾. */
function sameTemplates(a: DatabaseOut, b: DatabaseOut): boolean {
  return a.default_template_id === b.default_template_id && JSON.stringify(a.templates ?? []) === JSON.stringify(b.templates ?? []);
}

/** M145 (WIKI.md §22.3): 「新規 ▾」 — a row from a template (or blank), ✎ a template, ☆ the default, a new template. */
export function NewRowMenu({ templates, defaultId, onFrom, onNewTemplate, onEdit, onDefault }: {
  templates: readonly DbTemplateRef[];
  defaultId: string | null;
  onFrom: (templateId: string | null) => void;
  onNewTemplate: () => void;
  onEdit: (templateId: string) => void;
  onDefault: (templateId: string | null) => void;
}) {
  const [open, setOpen] = useState(false);
  const run = (action: () => void) => {
    setOpen(false);
    action();
  };
  const untitled = t("docs.untitled");
  return (
    <PopoverRoot open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <button type="button" aria-label={t("docs.tpl.newRowMenu")} title={t("docs.tpl.newRowMenu")} className="flex h-7 w-6 items-center justify-center rounded-md hover:bg-panel hover:text-ink">
          <ChevronDown size={14} />
        </button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-72 p-1.5" data-new-row-menu>
        <div className="px-2 pb-1 pt-0.5 text-[11px] font-semibold uppercase tracking-wide text-muted">{t("docs.tpl.section")}</div>
        {templates.length === 0 && <p className="px-2 py-1 text-xs text-muted">{t("docs.tpl.noRowTemplates")}</p>}
        <ul>
          {templates.map((tpl) => {
            const name = pageTitle(tpl, untitled);
            const isDefault = tpl.id === defaultId;
            return (
              <li key={tpl.id} className="group flex items-center gap-0.5 rounded-md hover:bg-panel" data-row-template={tpl.id}>
                <button type="button" className="flex min-w-0 flex-1 items-center gap-2 px-2 py-1.5 text-left text-sm" onClick={() => run(() => onFrom(tpl.id))}>
                  <LayoutTemplate size={14} className="shrink-0 text-muted" />
                  <span className="truncate">{name}</span>
                  {isDefault && <span className="shrink-0 rounded bg-accent-soft px-1 text-[10px] text-accent">{t("docs.tpl.default")}</span>}
                </button>
                <button type="button" aria-label={t("docs.tpl.editTemplate", { title: name })} title={t("docs.tpl.editTemplate", { title: name })} className="flex h-7 w-7 shrink-0 items-center justify-center rounded text-muted hover:bg-ink/8 hover:text-ink" onClick={() => run(() => onEdit(tpl.id))}>
                  <Pencil size={13} />
                </button>
                <button type="button" aria-pressed={isDefault} aria-label={isDefault ? t("docs.tpl.unsetDefault") : t("docs.tpl.defaultOf", { title: name })} title={isDefault ? t("docs.tpl.unsetDefault") : t("docs.tpl.defaultOf", { title: name })}
                  className={cn("flex h-7 w-7 shrink-0 items-center justify-center rounded hover:bg-ink/8", isDefault ? "text-accent" : "text-muted hover:text-ink")}
                  onClick={() => run(() => onDefault(isDefault ? null : tpl.id))}
                >
                  <Star size={13} fill={isDefault ? "currentColor" : "none"} />
                </button>
              </li>
            );
          })}
        </ul>
        <div className="my-1 h-px bg-line" />
        <button type="button" className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm hover:bg-panel" onClick={() => run(() => onFrom(null))}>
          <FileText size={14} className="text-muted" /> {t("docs.tpl.blankRow")}
        </button>
        <button type="button" className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm hover:bg-panel" onClick={() => run(onNewTemplate)}>
          <Plus size={14} className="text-muted" /> {t("docs.tpl.new")}
        </button>
      </PopoverContent>
    </PopoverRoot>
  );
}

function ViewTab({ view, active, canShape, last, onPick, onRename, onDelete }: { view: DbView; active: boolean; canShape: boolean; last: boolean; onPick: () => void; onRename: () => void; onDelete: () => void }) {
  const Icon = viewIcon(view.type);
  return (
    <span className={cn("group inline-flex shrink-0 items-center whitespace-nowrap rounded-md", active ? "bg-panel-2 text-ink" : "text-muted hover:bg-ink/6 hover:text-ink")}>
      <button type="button" role="tab" aria-selected={active} className="inline-flex h-7 items-center gap-1.5 px-2 text-sm font-medium" onClick={onPick}>
        <Icon size={14} /> {viewName(view)}
      </button>
      {canShape && active && (
        <Menu>
          <MenuTrigger asChild>
            <button type="button" aria-label={t("docs.db.viewMenu")} className="mr-0.5 inline-flex h-6 w-5 items-center justify-center rounded text-muted hover:text-ink"><MoreHorizontal size={13} /></button>
          </MenuTrigger>
          <MenuContent align="start">
            <MenuItem onSelect={onRename}><Pencil size={14} /> {t("docs.db.renameView")}</MenuItem>
            {!last && <MenuItem className="text-danger" onSelect={onDelete}><Trash2 size={14} /> {t("docs.db.deleteView")}</MenuItem>}
          </MenuContent>
        </Menu>
      )}
    </span>
  );
}

function RenameView({ view, onClose, onSave }: { view: DbView; onClose: () => void; onSave: (name: string) => void }) {
  const [name, setName] = useState(view.name);
  return (
    <Modal title={t("docs.db.renameView")} onClose={onClose}>
      <form className="mt-3" onSubmit={(event) => { event.preventDefault(); onSave(name.trim()); }}>
        <Input autoFocus aria-label={t("docs.db.viewName")} value={name} maxLength={60} placeholder={viewName({ ...view, name: "" })} onChange={(event) => setName(event.target.value)} />
        <div className="mt-4 flex justify-end gap-2">
          <Button variant="secondary" onClick={onClose}>{t("common.cancel")}</Button>
          <Button type="submit">{t("common.save")}</Button>
        </div>
      </form>
    </Modal>
  );
}

// --- toolbar -------------------------------------------------------------------------------------------------------

function SortButton({ database, draft, onChange }: { database: DatabaseOut; draft: DbViewIn; onChange: (sort: NonNullable<DbViewIn["sort"]>) => void }) {
  const sort = draft.sort ?? [];
  const props = database.properties.filter((p) => sortable(p.type));
  return (
    <PopoverRoot>
      <ToolButton icon={<ArrowUpDown size={13} />} label={t("docs.db.sort")} count={sort.length} />
      <PopoverContent align="end" className="w-80 p-2">
        {sort.length === 0 && <p className="px-1 py-1 text-xs text-muted">{t("docs.db.noSort")}</p>}
        <ul className="space-y-1">
          {sort.map((key, index) => (
            <li key={index} className="flex items-center gap-1">
              <select aria-label={t("docs.db.sortBy")} className={cn(selectClass, "min-w-0 flex-1")} value={key.prop_id} onChange={(event) => onChange(sort.map((k, i) => (i === index ? { ...k, prop_id: event.target.value } : k)))}>
                {props.map((p) => <option key={p.id} value={p.id}>{propName(p)}</option>)}
              </select>
              <select aria-label={t("docs.db.direction")} className={selectClass} value={key.direction ?? "asc"} onChange={(event) => onChange(sort.map((k, i) => (i === index ? { ...k, direction: event.target.value as "asc" | "desc" } : k)))}>
                <option value="asc">{t("docs.db.asc")}</option>
                <option value="desc">{t("docs.db.desc")}</option>
              </select>
              <button type="button" aria-label={t("docs.db.remove")} className="text-muted hover:text-ink" onClick={() => onChange(sort.filter((_, i) => i !== index))}><X size={14} /></button>
            </li>
          ))}
        </ul>
        {sort.length < 5 && (
          <Button size="sm" variant="ghost" className="mt-1" onClick={() => onChange([...sort, { prop_id: props.find((p) => !sort.some((k) => k.prop_id === p.id))?.id ?? "title", direction: "asc" }])}><Plus size={13} /> {t("docs.db.addSort")}</Button>
        )}
      </PopoverContent>
    </PopoverRoot>
  );
}

function ColumnsButton({ columns, canShape, onChange, onAdd, onEdit }: { columns: Column[]; canShape: boolean; onChange: (columns: Column[]) => void; onAdd: () => void; onEdit: (prop: DbProperty) => void }) {
  const hidden = columns.filter((c) => c.hidden).length;
  return (
    <PopoverRoot>
      <ToolButton icon={<Columns3 size={13} />} label={t("docs.db.properties")} count={hidden} />
      <PopoverContent align="end" className="w-72 p-2">
        <ul className="max-h-80 overflow-y-auto">
          {columns.map((column, index) => (
            <li key={column.prop.id} className="flex items-center gap-1 rounded px-1 py-0.5 hover:bg-panel">
              <PropIcon type={column.prop.type} status={column.prop.status} />
              <span className="min-w-0 flex-1 truncate text-sm">{propName(column.prop)}</span>
              <button type="button" aria-label={t("docs.db.moveUp")} disabled={index === 0} className="text-muted hover:text-ink disabled:opacity-30" onClick={() => onChange(moveColumn(columns, column.prop.id, index - 1))}><ArrowUp size={13} /></button>
              <button type="button" aria-label={t("docs.db.moveDown")} disabled={index === columns.length - 1} className="text-muted hover:text-ink disabled:opacity-30" onClick={() => onChange(moveColumn(columns, column.prop.id, index + 1))}><ArrowDown size={13} /></button>
              {column.prop.type !== "title" && (
                <button type="button" aria-label={column.hidden ? t("docs.db.show") : t("docs.db.hide")} className="text-muted hover:text-ink" onClick={() => onChange(columns.map((c) => (c.prop.id === column.prop.id ? { ...c, hidden: !c.hidden } : c)))}>
                  {column.hidden ? <EyeOff size={13} /> : <Eye size={13} />}
                </button>
              )}
              {canShape && <button type="button" aria-label={t("docs.db.editProperty")} className="text-muted hover:text-ink" onClick={() => onEdit(column.prop)}><Pencil size={13} /></button>}
            </li>
          ))}
        </ul>
        {canShape && <Button size="sm" variant="ghost" className="mt-1" onClick={onAdd}><Plus size={13} /> {t("docs.db.addProperty")}</Button>}
      </PopoverContent>
    </PopoverRoot>
  );
}

// --- the table -----------------------------------------------------------------------------------------------------

const ADD_COLUMN_WIDTH = 36;

/** M221 (WIKI.md §34.3-2): the columns' calculations under the table (the view's draft, the server's answer). */
interface TableCalc {
  calcs: Readonly<Record<string, DbCalcFn>>;
  /** Over every row that matches (null while unknown or without calculations). */
  aggregates: Readonly<Record<string, DbAggregate>> | null;
  onChange: (propId: string, fn: DbCalcFn | null) => void;
}

function TableView({ ctx, columns, rows, grouping, total, hasMore, onMore, onColumns, onAddRow, newMenu, onEditProp, onAddProp, onSort, calc }: {
  ctx: DbCtx;
  columns: Column[];
  rows: DbRow[];
  /** M147: the groups (a header row each, closed here). */
  grouping: Grouping | null;
  total: number;
  hasMore: boolean;
  onMore: () => void;
  onColumns: (columns: Column[]) => void;
  onAddRow: () => void;
  /** M145: the ▾ beside 「新規」 (the row templates). */
  newMenu?: ReactNode;
  onEditProp: ((prop: DbProperty) => void) | null;
  /** M144: 「＋」 at the end of the header row (editors too). */
  onAddProp: (() => void) | null;
  onSort: (propId: string, direction: "asc" | "desc") => void;
  calc?: TableCalc;
}) {
  const shown = useMemo(() => columns.filter((c) => !c.hidden), [columns]);
  const shownIds = useMemo(() => shown.map((c) => c.prop.id), [shown]);
  // WIKI.md §29: a selected cell (highlighted) and at most one cell being edited, as in a spreadsheet. A click on a cell
  // edits it, except the click that ends another cell's edit: that one commits the edit and only selects. A second
  // click, Enter or typing then edits; the arrows move the selection; Esc cancels an edit, then clears the selection.
  // A row in several groups (a multi-select, people) is a line in each: the cell is the one of its group.
  const [selected, setSelected] = useState<CellKey | null>(null);
  const [editing, setEditing] = useState<(CellKey & { seed: string }) | null>(null);
  const editingRef = useRef(editing);
  editingRef.current = editing;
  /** Set by a cell's primary-button pointerdown while an edit is open (that click ends the edit and only selects);
   * cleared by that click, or after the press when no click follows it (another button, a drag away, a cancelled touch). */
  const endedEdit = useRef(false);
  const tableRef = useRef<HTMLTableElement>(null);
  // The lines on screen (each row of each open group, top to bottom): the arrows' path, and whether a cell is still shown.
  // Kept while the rows and groups are the same, so that a selection's own render does not walk them again.
  const lines = useMemo(
    () => grouping
      ? grouping.sections.filter((s) => !s.hidden && !grouping.collapsed.has(s.key)).flatMap((s) => s.rows.map((row) => ({ rowId: row.id, group: s.key })))
      : rows.map((row) => ({ rowId: row.id, group: "" })),
    [rows, grouping],
  );
  const onScreen = useCallback(
    (cell: CellKey) => shownIds.includes(cell.propId) && lines.some((l) => l.rowId === cell.rowId && l.group === cell.group),
    [lines, shownIds],
  );
  // A cell whose line left the screen (its row in another group after an edit, its group closed, the rows read again or
  // its column hidden) is gone with its editor, which never says it closed: end the edit and the selection here, or
  // every later click would only select and every key be ignored.
  useEffect(() => {
    if (editing && !onScreen(editing)) setEditing(null);
    if (selected && !onScreen(selected)) setSelected(null);
  }, [editing, selected, onScreen]);
  const rowOf = (id: string) => rows.find((r) => r.id === id) ?? grouping?.sections.flatMap((s) => s.rows).find((r) => r.id === id);
  const propOf = (id: string) => shown.find((c) => c.prop.id === id)?.prop;
  const focusCell = (cell: CellKey) => tableRef.current?.querySelector<HTMLElement>(cellSelector(cell))?.focus({ preventScroll: false });
  const editable = (prop: DbProperty) => ctx.canEdit && !READ_ONLY_TYPES.has(prop.type);
  const select = (cell: CellKey) => setSelected((current) => (sameCell(current, cell) ? current : cell));
  /** Enter, a second click or typing on a cell: a checkbox flips, another editable cell opens its editor. */
  const activate = (cell: CellKey, seed = "") => {
    const prop = propOf(cell.propId);
    const row = rowOf(cell.rowId);
    if (!prop || !row || !editable(prop)) return;
    if (prop.type === "checkbox") {
      if (!seed) void ctx.setCell(row, prop.id, !row.props[prop.id]);
      return;
    }
    setEditing({ ...cell, seed });
  };
  const clickCell = (cell: CellKey) => {
    const ended = endedEdit.current;
    endedEdit.current = false;
    select(cell);
    if (!ended) activate(cell);
  };
  const pressCell = (event: React.PointerEvent) => {
    if (event.button !== 0) return; // a right or middle button brings no click: it must not make the next one select only
    endedEdit.current = editingRef.current !== null;
    if (!endedEdit.current) return;
    // Once the press is over, after the click it may bring (which reads the mark first): a press without a click
    // (released elsewhere, a touch turned into a scroll) leaves nothing behind.
    const release = () => {
      document.removeEventListener("pointerup", release, true);
      document.removeEventListener("pointercancel", release, true);
      setTimeout(() => { endedEdit.current = false; }, 0);
    };
    document.addEventListener("pointerup", release, true);
    document.addEventListener("pointercancel", release, true);
  };
  const endEdit = (cell: CellKey) => setEditing((current) => (sameCell(current, cell) ? null : current));
  const editCell = (cell: CellKey, on: boolean) => (on ? setEditing({ ...cell, seed: "" }) : endEdit(cell));
  // The cells' callbacks keep one identity (Cell is memoised): an arrow key or a click redraws the cells whose
  // selection or edit changed, not every cell of the page.
  const latest = useRef({ pressCell, clickCell, select, editCell });
  latest.current = { pressCell, clickCell, select, editCell };
  const cellHandlers = useMemo<CellHandlers>(() => ({
    onPress: (event) => latest.current.pressCell(event),
    onClick: (cell) => latest.current.clickCell(cell),
    onFocus: (cell) => latest.current.select(cell),
    onEdit: (cell, on) => latest.current.editCell(cell, on),
  }), []);
  // A press outside the table (empty space, the toolbar) clears the selection; an edit commits by its own outside click.
  useEffect(() => {
    if (!selected) return;
    const onDown = (event: PointerEvent) => {
      const target = event.target as Node | null;
      if (target && tableRef.current?.contains(target)) return;
      if (target instanceof Element && target.closest("[data-radix-popper-content-wrapper]")) return;
      setSelected(null);
    };
    document.addEventListener("pointerdown", onDown, true);
    return () => document.removeEventListener("pointerdown", onDown, true);
  }, [selected]);
  const onTableKey = (event: React.KeyboardEvent<HTMLTableElement>) => {
    // Only keys in a cell's own box: an editor (a popover, portalled elsewhere in the DOM) keeps its keys.
    const box = (event.target as Element).closest?.("[data-cell-focus]") as HTMLElement | null;
    if (!box || !tableRef.current?.contains(box) || editingRef.current) return;
    // The cell is the focused box's, not `selected`: a Tab reaches a cell without a click, and the selection may lag.
    const cell = cellFromDomKey(box.dataset.cellFocus ?? "");
    if (!cell) return;
    // A button or link inside the box (the title's 「開く」, a URL, a linked row) keeps Enter, Space and typing for itself.
    const onBox = event.target === box;
    if (event.key.startsWith("Arrow")) {
      const next = stepCell(cell, event.key, lines, shownIds);
      event.preventDefault();
      select(next ?? cell);
      if (next) focusCell(next);
    } else if (onBox && (isPlainEnter(event) || (event.key === " " && propOf(cell.propId)?.type === "checkbox"))) {
      event.preventDefault();
      select(cell);
      activate(cell);
    } else if (event.key === "Escape" && !isImeKeyEvent(event)) {
      // Handled here: the screen's Esc (back to messages, mark read) waits for the next one.
      event.preventDefault();
      setSelected(null);
      (event.target as HTMLElement).blur();
    } else if (onBox) {
      const seed = isImeKeyEvent(event) ? null : typedSeed(event);
      if (seed === null) return;
      event.preventDefault();
      select(cell);
      activate(cell, seed);
    }
  };
  const renderRow = (row: DbRow, group: string) => (
    <tr key={`${group}:${row.id}`} className="group border-b border-line/70 hover:bg-panel/50" data-row={row.id} data-group={group || undefined}>
      {shown.map((column) => {
        const cell = { rowId: row.id, propId: column.prop.id, group };
        const isEditing = sameCell(editing, cell);
        return (
          <Cell key={column.prop.id} ctx={ctx} prop={column.prop} row={row} group={group}
            selected={sameCell(selected, cell)}
            editing={isEditing}
            seed={isEditing ? editing!.seed : ""}
            {...cellHandlers}
          />
        );
      })}
      {onAddProp && <td />}
    </tr>
  );
  /** M221: a row of calculations (the table's under it, a group's under its rows). */
  const calcRow = (key: string, values: Readonly<Record<string, DbAggregate>> | null | undefined, group: string | null) => (
    <tr key={key} className={cn("group/calc", group === null ? "border-t border-line" : "border-b border-line/70")} data-calc-row={group ?? ""}>
      {shown.map((column) => (
        <td key={column.prop.id} className="border-r border-line/40 p-0 last:border-r-0">
          <CalcCell prop={column.prop} fn={calc?.calcs[column.prop.id] ?? null} aggregate={values?.[column.prop.id]} onChange={(fn) => calc?.onChange(column.prop.id, fn)} />
        </td>
      ))}
      {onAddProp && <td />}
    </tr>
  );
  const startResize = (event: React.PointerEvent, column: Column) => {
    event.preventDefault();
    event.stopPropagation();
    const startX = event.clientX;
    const startWidth = column.width;
    let width = startWidth;
    const move = (e: PointerEvent) => {
      width = clampWidth(startWidth + e.clientX - startX);
      onColumns(columns.map((c) => (c.prop.id === column.prop.id ? { ...c, width } : c)));
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };
  const width = shown.reduce((sum, c) => sum + c.width, 0) + (onAddProp ? ADD_COLUMN_WIDTH : 0);
  return (
    <div className="mt-1">
      <div className="overflow-x-auto overscroll-x-contain" data-db-table>
        <table ref={tableRef} className="table-fixed border-collapse text-sm" style={{ width }} onKeyDown={onTableKey}>
          <colgroup>{shown.map((c) => <col key={c.prop.id} style={{ width: c.width }} />)}{onAddProp && <col style={{ width: ADD_COLUMN_WIDTH }} />}</colgroup>
          <thead>
            <tr className="border-b border-line text-left">
              {shown.map((column, index) => (
                <th key={column.prop.id} scope="col" className="relative h-8 border-r border-line/60 px-0 font-normal text-muted last:border-r-0">
                  <Menu>
                    <MenuTrigger asChild>
                      <button type="button" className="flex h-8 w-full items-center gap-1.5 px-2 text-left hover:bg-ink/4" data-column={column.prop.id}>
                        <PropIcon type={column.prop.type} status={column.prop.status} />
                        <span className="truncate">{propName(column.prop)}</span>
                      </button>
                    </MenuTrigger>
                    <MenuContent align="start">
                      {sortable(column.prop.type) && (
                        <>
                          <MenuItem onSelect={() => onSort(column.prop.id, "asc")}><ArrowUp size={14} /> {t("docs.db.sortAsc")}</MenuItem>
                          <MenuItem onSelect={() => onSort(column.prop.id, "desc")}><ArrowDown size={14} /> {t("docs.db.sortDesc")}</MenuItem>
                        </>
                      )}
                      {index > 0 && <MenuItem onSelect={() => onColumns(moveColumn(columns, column.prop.id, columns.indexOf(shown[index - 1]!)))}><ChevronLeft size={14} /> {t("docs.db.moveLeft")}</MenuItem>}
                      {index < shown.length - 1 && <MenuItem onSelect={() => onColumns(moveColumn(columns, column.prop.id, columns.indexOf(shown[index + 1]!)))}><ChevronRight size={14} /> {t("docs.db.moveRight")}</MenuItem>}
                      {column.prop.type !== "title" && <MenuItem onSelect={() => onColumns(columns.map((c) => (c.prop.id === column.prop.id ? { ...c, hidden: true } : c)))}><EyeOff size={14} /> {t("docs.db.hide")}</MenuItem>}
                      {onEditProp && (
                        <>
                          <MenuSeparator />
                          <MenuItem onSelect={() => onEditProp(column.prop)}><Pencil size={14} /> {t("docs.db.editProperty")}</MenuItem>
                        </>
                      )}
                    </MenuContent>
                  </Menu>
                  <div role="separator" aria-orientation="vertical" aria-label={t("docs.db.columnWidth")} className="absolute -right-1 top-0 z-10 h-full w-2 cursor-col-resize hover:bg-accent/40" onPointerDown={(event) => startResize(event, column)} />
                </th>
              ))}
              {onAddProp && (
                <th scope="col" className="h-8 px-0 font-normal">
                  <button type="button" aria-label={t("docs.db.addProperty")} title={t("docs.db.addProperty")} className="flex h-8 w-full items-center justify-center text-muted hover:bg-ink/4 hover:text-ink" onClick={onAddProp}><Plus size={14} /></button>
                </th>
              )}
            </tr>
          </thead>
          <tbody>
            {grouping
              ? grouping.sections.filter((s) => !s.hidden).flatMap((section) => {
                const closed = grouping.collapsed.has(section.key);
                return [
                  <tr key={`group:${section.key}`} className="border-b border-line/70 bg-panel/30" data-group-row={section.key}>
                    <td colSpan={shown.length + (onAddProp ? 1 : 0)} className="px-1">
                      <SectionHeader ctx={ctx} prop={grouping.prop} unit={grouping.unit} section={section} collapsed={closed} onToggle={() => grouping.onToggle(section.key)} />
                    </td>
                  </tr>,
                  ...(closed ? [] : section.rows.map((row) => renderRow(row, section.key))),
                  // M221: the group's calculations under its rows (once the view has any).
                  ...(closed || !calc || Object.keys(calc.calcs).length === 0 ? [] : [calcRow(`calc:${section.key}`, section.aggregates, section.key)]),
                ];
              })
              : rows.map((row) => renderRow(row, ""))}
          </tbody>
          {calc && <tfoot>{calcRow("calc", calc.aggregates, null)}</tfoot>}
        </table>
      </div>
      <div className="flex items-center gap-3 py-1.5 text-sm text-muted">
        {ctx.canEdit && rows.length < ctx.database.limits.rows && (
          <span className="flex items-center">
            <button type="button" className="flex items-center gap-1.5 rounded-md px-2 py-1 hover:bg-panel hover:text-ink" onClick={onAddRow}><Plus size={14} /> {t("docs.db.newRow")}</button>
            {newMenu}
          </span>
        )}
        <span className="ml-auto text-xs tabular-nums">{t("docs.db.count", { count: total })}</span>
      </div>
      {hasMore && <div className="text-center"><Button size="sm" variant="secondary" onClick={onMore}>{t("docs.db.loadMore")}</Button></div>}
    </div>
  );
}

/** Properties the server computes (never edited in a cell). */

/** What a cell tells the table (one identity for the table's life: the cells are memoised on their props). */
interface CellHandlers {
  /** Pointerdown on the cell (before Radix closes another cell's editor on the same press). */
  onPress: (event: React.PointerEvent) => void;
  onClick: (cell: CellKey) => void;
  /** The focus reaching the cell (a click, the arrows, a Tab): the selection follows it. */
  onFocus: (cell: CellKey) => void;
  /** The editor closing (false) or asking to open (true). */
  onEdit: (cell: CellKey, on: boolean) => void;
}

const Cell = memo(function Cell({ ctx, prop, row, group, selected, editing, seed, onPress, onClick, onFocus, onEdit }: CellHandlers & {
  ctx: DbCtx;
  prop: DbProperty;
  row: DbRow;
  /** The group whose line this cell is in ("" without grouping). */
  group: string;
  selected: boolean;
  editing: boolean;
  /** What was typed to start this edit (TableView). */
  seed: string;
}) {
  const cellKey: CellKey = { rowId: row.id, propId: prop.id, group };
  const editable = ctx.canEdit && !READ_ONLY_TYPES.has(prop.type);
  const commitRef = useRef<(() => void) | null>(null);
  const boxRef = useRef<HTMLDivElement>(null);
  const tdClass = cn("border-r border-line/60 p-0 last:border-r-0", selected && !editing && "outline outline-2 -outline-offset-2 outline-accent/70");
  /** The cell's focusable box: selected by a click or a Tab, moved with the arrows (TableView's key handler). */
  const box = (children: ReactNode, extra: Record<string, unknown> = {}) => (
    <div
      ref={boxRef}
      tabIndex={0}
      data-cell-focus={cellDomKey(cellKey)}
      className="cursor-default outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-accent/50"
      onPointerDown={onPress}
      onClick={() => onClick(cellKey)}
      onFocus={() => onFocus(cellKey)}
      {...extra}
    >
      {children}
    </div>
  );
  const body = (
    <div className="flex h-9 min-w-0 items-center gap-1 px-2">
      <CellDisplay ctx={ctx} prop={prop} row={row} />
      {prop.type === "title" && (
        <button type="button" aria-label={t("docs.db.openRow")} title={t("docs.db.openRow")} className="ml-auto hidden shrink-0 items-center gap-0.5 rounded border border-line bg-canvas px-1.5 py-0.5 text-[11px] text-muted hover:text-ink group-hover:inline-flex focus:inline-flex" onClick={(event) => { event.stopPropagation(); ctx.openRow(row.id); }}>
          <Maximize2 size={11} /> {t("docs.db.open")}
        </button>
      )}
    </div>
  );
  if (!editable) return <td className={tdClass} data-cell={prop.id} aria-selected={selected}>{box(body)}</td>;
  if (prop.type === "checkbox") {
    // A checkbox flips in place (a click, Enter or Space on the selected cell; TableView), with no editor.
    return (
      <td className={tdClass} data-cell={prop.id} aria-selected={selected}>
        {box(<div className="flex h-9 w-full items-center px-2"><CellDisplay ctx={ctx} prop={prop} row={row} /></div>, { role: "checkbox", "aria-checked": !!row.props[prop.id], "aria-label": propName(prop) })}
      </td>
    );
  }
  return (
    <td className={tdClass} data-cell={prop.id} aria-selected={selected}>
      <PopoverRoot open={editing} onOpenChange={(on) => onEdit(cellKey, on)}>
        <PopoverAnchor asChild>
          {box(body, { role: "button", "aria-label": t("docs.db.editCellOf", { name: propName(prop) }) })}
        </PopoverAnchor>
        <PopoverContent
          align="start"
          sideOffset={-36}
          className="p-0"
          // A press or focus outside ends a text edit with a save now (not only by the input's blur, which a removed
          // input may never send); the editor's guard keeps it to one save.
          onInteractOutside={() => commitRef.current?.()}
          // Back to the cell (still selected) after Enter or Esc, so the arrows go on from there. Radix calls this a tick
          // after the editor is gone: a click that ended the edit has focused and selected the clicked cell by then, and
          // a press outside the table has cleared the selection; neither gets this cell back (its focus would select it).
          onCloseAutoFocus={(event) => {
            event.preventDefault();
            const active = document.activeElement;
            if (selected && (!active || active === document.body)) boxRef.current?.focus({ preventScroll: true });
          }}
        >
          {editing && <CellEditor ctx={ctx} prop={prop} row={row} seed={seed} commitRef={commitRef} onDone={() => onEdit(cellKey, false)} />}
        </PopoverContent>
      </PopoverRoot>
    </td>
  );
});

// --- the calendar --------------------------------------------------------------------------------------------------

function CalendarBar({ database, propId, month, onMonth, onProp }: { database: DatabaseOut; propId: string | null; month: { year: number; month: number }; onMonth: (m: { year: number; month: number }) => void; onProp: (id: string) => void }) {
  const label = new Intl.DateTimeFormat(intlLocale(getLocale()), { year: "numeric", month: "long" }).format(new Date(month.year, month.month, 1));
  const step = (n: number) => { const d = new Date(month.year, month.month + n, 1); onMonth({ year: d.getFullYear(), month: d.getMonth() }); };
  const dateProps = database.properties.filter((p) => isDateish(p.type));
  return (
    <div className="flex flex-wrap items-center gap-2 py-2">
      <strong className="min-w-[8em] text-base" aria-live="polite">{label}</strong>
      <button type="button" aria-label={t("docs.db.prevMonth")} className="inline-flex h-7 w-7 items-center justify-center rounded-md hover:bg-ink/6" onClick={() => step(-1)}><ChevronLeft size={16} /></button>
      <Button size="sm" variant="secondary" onClick={() => { const now = new Date(); onMonth({ year: now.getFullYear(), month: now.getMonth() }); }}>{t("docs.db.today")}</Button>
      <button type="button" aria-label={t("docs.db.nextMonth")} className="inline-flex h-7 w-7 items-center justify-center rounded-md hover:bg-ink/6" onClick={() => step(1)}><ChevronRight size={16} /></button>
      {/* M239: the choice only when there is one (two date properties or more), as the property's own name beside a
          calendar icon — 「日付 [日付 ▾]」 said the same thing twice. */}
      {dateProps.length > 1 && (
        <label className="ml-auto flex min-w-0 items-center gap-1 text-xs text-muted" title={t("docs.db.calendarBy")}>
          <CalendarDays size={14} className="shrink-0" aria-hidden="true" />
          <select aria-label={t("docs.db.calendarBy")} className={cn(selectClass, "min-w-0 max-w-40 truncate")} value={propId ?? ""} onChange={(event) => onProp(event.target.value)}>
            {dateProps.map((p) => <option key={p.id} value={p.id}>{propName(p)}</option>)}
          </select>
        </label>
      )}
    </div>
  );
}

const LANE = 22;
const VISIBLE_LANES = 3;

function CalendarView({ ctx, rows, propId, grid, month, onAddOn }: { ctx: DbCtx; rows: DbRow[]; propId: string; grid: string[][]; month: { year: number; month: number }; onAddOn: (day: string) => void }) {
  const prop = ctx.database.properties.find((p) => p.id === propId)!;
  const byId = useMemo(() => new Map(rows.map((r) => [r.id, r])), [rows]);
  const spans = useMemo(() => rows.flatMap((row) => { const s = spanOf(prop, row); return s ? [{ rowId: row.id, first: s[0], last: s[1] }] : []; }), [rows, prop]);
  const today = todayIso();
  const canMove = ctx.canEdit && prop.type === "date";
  const [dragging, setDragging] = useState<{ rowId: string; grabDay: string } | null>(null);
  const drop = (day: string) => {
    if (!dragging) return;
    const row = byId.get(dragging.rowId);
    const value = row ? asDate(row.props[prop.id]) : null;
    const delta = daysBetween(dragging.grabDay, day);
    setDragging(null);
    if (row && value && delta !== 0) void ctx.setCell(row, prop.id, shiftDate(value, delta));
  };
  return (
    // M239: below 600 px the month keeps its days readable and scrolls sideways inside its block.
    <div className="overflow-x-auto overscroll-x-contain" data-db-calendar-scroll="">
    <div className="min-w-[600px] overflow-hidden rounded-lg border border-line" data-db-calendar>
      <div className="grid grid-cols-7 border-b border-line bg-panel/60 text-center text-[11px] font-semibold text-muted">
        {[0, 1, 2, 3, 4, 5, 6].map((d) => <div key={d} className="py-1">{weekdayName(d) /* Monday first, as the calendar screen */}</div>)}
      </div>
      {grid.map((week) => {
        const bars = layoutWeek(week, spans);
        const lanes = Math.max(0, ...bars.map((b) => b.lane + 1));
        const hiddenByDay = week.map((_, col) => bars.filter((b) => b.lane >= VISIBLE_LANES && b.startCol <= col && b.endCol >= col).length);
        return (
          <div key={week[0]} className="relative grid grid-cols-7 border-b border-line last:border-b-0" style={{ minHeight: 28 + Math.min(lanes, VISIBLE_LANES) * LANE + 22 }} data-week={week[0]}>
            {week.map((day, col) => {
              const inMonth = Number(day.slice(5, 7)) - 1 === month.month;
              return (
                <div key={day} data-day={day}
                  className={cn("group/day relative border-r border-line/70 last:border-r-0", !inMonth && "bg-panel/40")}
                  onDragOver={(event) => { if (dragging) event.preventDefault(); }}
                  onDrop={(event) => { event.preventDefault(); drop(day); }}
                >
                  {/* M239: the row is as tall as the ＋ (20 px) with or without it, and the ＋ only turns visible on hover
                      (it used to be display:none, so hovering a day grew the row and its number dropped 2 px). */}
                  <div className="flex h-6 items-center justify-between px-1.5 pt-1" data-day-head="">
                    <span className={cn("text-xs tabular-nums", day === today ? "flex h-5 w-5 items-center justify-center rounded-full bg-accent-solid font-semibold text-white" : inMonth ? "text-ink" : "text-muted")}>{Number(day.slice(8, 10))}</span>
                    {ctx.canEdit && prop.type === "date" && (
                      <button type="button" aria-label={t("docs.db.addOnDay", { day })} className="invisible inline-flex h-5 w-5 items-center justify-center rounded text-muted hover:bg-ink/6 hover:text-ink group-hover/day:visible" onClick={() => onAddOn(day)}><Plus size={13} /></button>
                    )}
                  </div>
                  {hiddenByDay[col]! > 0 && <div className="absolute bottom-0.5 left-1.5 text-[11px] text-muted">{t("docs.db.moreRows", { count: hiddenByDay[col]! })}</div>}
                </div>
              );
            })}
            {bars.filter((b) => b.lane < VISIBLE_LANES).map((bar) => {
              const row = byId.get(bar.rowId)!;
              return (
                <button key={bar.rowId} type="button" draggable={canMove}
                  onDragStart={(event) => {
                    const box = (event.currentTarget as HTMLElement).getBoundingClientRect();
                    const col = Math.min(bar.endCol, bar.startCol + Math.floor(((event.clientX - box.left) / box.width) * (bar.endCol - bar.startCol + 1)));
                    setDragging({ rowId: bar.rowId, grabDay: week[col]! });
                    event.dataTransfer.effectAllowed = "move";
                    event.dataTransfer.setData("text/plain", bar.rowId);
                  }}
                  onDragEnd={() => setDragging(null)}
                  onClick={() => ctx.openRow(bar.rowId)}
                  title={row.title || t("docs.untitled")}
                  data-bar={bar.rowId}
                  className={cn("absolute z-[1] truncate border border-accent/30 bg-accent-soft px-1.5 text-left text-xs text-ink hover:bg-accent/25", bar.fromBefore ? "rounded-l-none" : "rounded-l-md", bar.goesOn ? "rounded-r-none" : "rounded-r-md")}
                  style={{ top: 26 + bar.lane * LANE, height: LANE - 3, left: `calc(${(bar.startCol / 7) * 100}% + 3px)`, width: `calc(${((bar.endCol - bar.startCol + 1) / 7) * 100}% - 6px)` }}
                >
                  {row.title || t("docs.untitled")}
                </button>
              );
            })}
          </div>
        );
      })}
    </div>
    </div>
  );
}

/** A narrow screen's calendar: the month's days that have rows, each row under every day it covers. */
function AgendaView({ ctx, rows, propId, month }: { ctx: DbCtx; rows: DbRow[]; propId: string; month: { year: number; month: number } }) {
  const prop = ctx.database.properties.find((p) => p.id === propId)!;
  const [first, last] = monthBounds(month.year, month.month);
  const byId = new Map(rows.map((r) => [r.id, r]));
  const days = agenda(rows.flatMap((row) => { const s = spanOf(prop, row); return s ? [{ rowId: row.id, first: s[0], last: s[1] }] : []; }), first, last);
  const locale = intlLocale(getLocale());
  if (days.length === 0) return <p className="py-6 text-sm text-muted" data-db-agenda>{t("docs.db.agendaEmpty")}</p>;
  return (
    <ol className="divide-y divide-line" data-db-agenda>
      {days.map(({ day, rowIds }) => (
        <li key={day} className="py-2">
          <div className="mb-1 text-xs font-semibold text-muted">{new Intl.DateTimeFormat(locale, { month: "short", day: "numeric", weekday: "short" }).format(new Date(Number(day.slice(0, 4)), Number(day.slice(5, 7)) - 1, Number(day.slice(8, 10))))}</div>
          <ul>
            {rowIds.map((id) => (
              <li key={id}>
                <button type="button" className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm hover:bg-panel" onClick={() => ctx.openRow(id)}>
                  <span className="h-2 w-2 shrink-0 rounded-full bg-accent-solid" />
                  <span className="truncate">{byId.get(id)?.title || t("docs.untitled")}</span>
                </button>
              </li>
            ))}
          </ul>
        </li>
      ))}
    </ol>
  );
}
