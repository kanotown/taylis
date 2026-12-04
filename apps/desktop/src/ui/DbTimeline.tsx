/**
 * M231 (WIKI.md §34.3-12, §34.22): a database's timeline — a bar per row across days, weeks, months or quarters, drawn by
 * hand in SVG (no chart library). The server sends the rows that touch the window around the shown days (`range` with the
 * end date and the rows without a date); scrolling near an edge asks for the next window.
 *
 * - a bar runs from the start date to its end (or another date's end); its title and the view's shown properties ride
 *   on it. Dragging it moves both dates, dragging an edge changes one end, a click opens the row (one write each,
 *   `PATCH …/props`; 「元に戻す」 in the notice writes the old values back). The keyboard does the same on a focused bar:
 *   Enter opens, ← → move a day, Shift+← → the end, Alt+← → the start.
 * - lanes by the view's groups (a header each, collapsible here); 「＋」 lanes take a drag across days as a new row with
 *   those dates (and the lane's group), a click as a one-day row.
 * - arrows from each row its relation (`arrows_by`, the database to itself) names to the row; red when a row starts
 *   before one it follows ends. Today is a line.
 * - rows without a start date are listed under 「日付なし」 (open them, or put them on today).
 * - a narrow screen shows the agenda instead (the rows by week or month with their dates), as the phones do.
 *
 * Bars do not move for readers, for created / changed times, or when the server refuses (a locked row: the error shows
 * and the rows are read again).
 */
import { CalendarClock, ChevronDown, ChevronLeft, ChevronRight, Plus } from "lucide-react";
import { type KeyboardEvent as ReactKeyboardEvent, type PointerEvent as ReactPointerEvent, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";

import type { DbProperty, DbRow } from "../api/types";
import { getLocale, intlLocale, t } from "../i18n";
import { type DbCtx, propName } from "./DbCells";
import { GroupLabel, groupName, type Grouping } from "./DbViews";
import {
  type Arrow,
  arrowsOf,
  barSpan,
  type BarBox,
  canDrag,
  dayAt,
  dayX,
  DAY_PX,
  type DragKind,
  dragWrite,
  newRowDates,
  ticks,
  shortRange,
  timelineAgenda,
  timelineWindow,
  type TimelineWindow,
  type Zoom,
  ZOOMS,
} from "./dbTimelineLayout";
import { PageIcon } from "./PageIcon";
import { Button, cn, PopoverContent, PopoverRoot, PopoverTrigger } from "./primitives";
import { addDays, cellText, type Column, daysBetween, formatDate, todayIso } from "./wikiDb";

const HEADER = 44;
const LANE = 34;
const GROUP = 30;
const NEW_LANE = 30;
const LABELS = 208;
/** Moves under this many pixels are a click. */
const SLOP = 4;
/** Keyboard steps write after this long without another. */
const KEY_SETTLE = 600;

type Lane =
  | { kind: "group"; key: string; y: number; h: number; count: number; collapsed: boolean }
  | { kind: "row"; row: DbRow; span: [string, string]; group: string | null; y: number; h: number }
  | { kind: "new"; group: string | null; y: number; h: number };

interface Preview {
  rowId: string;
  kind: DragKind;
  days: number;
}

export interface TimelineProps {
  ctx: DbCtx;
  rows: DbRow[];
  /** The view's shown properties (the title's place among them is ignored: the title leads). */
  columns: readonly Column[];
  startProp: DbProperty;
  endProp: DbProperty | null;
  arrowsBy: string | null;
  zoom: Zoom;
  win: TimelineWindow;
  /** The day the window was asked around (scrolled to a third of the way in when the window changes). */
  anchor: string;
  grouping: Grouping | null;
  onWindow: (anchor: string) => void;
  onZoom: (zoom: Zoom, anchor: string) => void;
  /** One write of a row's dates (shown at once; undo in the notice). */
  onWrite: (row: DbRow, set: Record<string, unknown>) => void;
  /** A new row with these dates in the lane's group (null: no group). */
  onCreate: (set: Record<string, unknown>, group: string | null) => void;
}

/** Where a bar shows during a drag (or a keyboard step not written yet). */
function previewed(span: [string, string], preview: Preview | null, rowId: string): [string, string] {
  if (!preview || preview.rowId !== rowId || preview.days === 0) return span;
  const [first, last] = span;
  if (preview.kind === "move") return [addDays(first, preview.days), addDays(last, preview.days)];
  if (preview.kind === "start") {
    const next = addDays(first, preview.days);
    return [next > last ? last : next, last];
  }
  const next = addDays(last, preview.days);
  return [first, next < first ? first : next];
}

export function TimelineView({ ctx, rows, columns, startProp, endProp, arrowsBy, zoom, win, anchor, grouping, onWindow, onZoom, onWrite, onCreate }: TimelineProps) {
  const locale = intlLocale(getLocale());
  const px = DAY_PX[zoom];
  const width = win.days * px;
  const draggable = ctx.canEdit && canDrag(startProp, endProp);
  const scroller = useRef<HTMLDivElement>(null);
  const svg = useRef<SVGSVGElement>(null);
  // The day to bring to a third of the way across once the window (or the scale) changed.
  const focusDay = useRef<string>(anchor);
  // The window a scroll near its edge already asked to leave.
  const asked = useRef<string | null>(null);
  const [shownDay, setShownDay] = useState(anchor);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [creating, setCreating] = useState<{ group: string | null; a: string; b: string } | null>(null);
  const [focused, setFocused] = useState<string | null>(null);
  const gesture = useRef<{ kind: "bar"; row: DbRow; edge: DragKind; x0: number; moved: boolean } | { kind: "new"; group: string | null } | null>(null);
  const keyStep = useRef<{ row: DbRow; kind: DragKind; days: number; timer: ReturnType<typeof setTimeout> } | null>(null);

  // --- lanes -------------------------------------------------------------------------------------------------------
  const { lanes, height, undated } = useMemo(() => {
    const out: Lane[] = [];
    const missing = new Map<string, DbRow>();
    let y = HEADER;
    const rowLanes = (list: readonly DbRow[], group: string | null) => {
      for (const row of list) {
        const span = barSpan(startProp, endProp, row);
        if (!span) {
          missing.set(row.id, row);
          continue;
        }
        out.push({ kind: "row", row, span, group, y, h: LANE });
        y += LANE;
      }
      if (draggable) {
        out.push({ kind: "new", group, y, h: NEW_LANE });
        y += NEW_LANE;
      }
    };
    if (!grouping) rowLanes(rows, null);
    else {
      for (const section of grouping.sections.filter((s) => !s.hidden)) {
        const collapsed = grouping.collapsed.has(section.key);
        const dated = section.rows.filter((r) => barSpan(startProp, endProp, r) !== null);
        for (const row of section.rows) if (!dated.includes(row)) missing.set(row.id, row);
        out.push({ kind: "group", key: section.key, y, h: GROUP, count: dated.length, collapsed });
        y += GROUP;
        if (!collapsed) rowLanes(dated, section.key);
      }
    }
    return { lanes: out, height: Math.max(y, HEADER + LANE), undated: [...missing.values()] };
  }, [rows, grouping, startProp, endProp, draggable]);

  // The first place of each row (a row in several groups draws its arrows from there).
  const boxes = useMemo(() => {
    const map = new Map<string, BarBox>();
    for (const lane of lanes) {
      if (lane.kind !== "row" || map.has(lane.row.id)) continue;
      const [first, last] = previewed(lane.span, preview, lane.row.id);
      if (last < win.start || first > win.end) continue;
      map.set(lane.row.id, { x1: dayX(win, zoom, first), x2: dayX(win, zoom, last) + px, y: lane.y + lane.h / 2 });
    }
    return map;
  }, [lanes, preview, win, zoom, px]);
  const arrows: Arrow[] = useMemo(() => arrowsOf(rows, arrowsBy, boxes), [rows, arrowsBy, boxes]);

  // --- scrolling ---------------------------------------------------------------------------------------------------
  useLayoutEffect(() => {
    const box = scroller.current;
    if (!box) return;
    box.scrollLeft = Math.max(0, dayX(win, zoom, focusDay.current) - box.clientWidth / 3);
    setShownDay(focusDay.current);
  }, [win.start, zoom]); // eslint-disable-line react-hooks/exhaustive-deps

  const dayInView = () => {
    const box = scroller.current;
    return box ? dayAt(win, zoom, box.scrollLeft + box.clientWidth / 3) : anchor;
  };
  const onScroll = () => {
    const box = scroller.current;
    if (!box) return;
    const day = dayInView();
    setShownDay(day);
    const nearStart = box.scrollLeft < box.clientWidth / 2;
    const nearEnd = box.scrollLeft + box.clientWidth * 1.5 > width;
    // Another window only when it is one (a window around the day shown is this one once it has moved there) and only
    // once per window (scroll events go on while the rows are read).
    if ((nearStart || nearEnd) && box.clientWidth > 0 && asked.current !== win.start && timelineWindow(day, zoom).start !== win.start) {
      asked.current = win.start;
      focusDay.current = day;
      onWindow(day);
    }
  };
  const goTo = (day: string) => {
    const box = scroller.current;
    if (box && day >= win.start && day <= win.end) {
      box.scrollLeft = Math.max(0, dayX(win, zoom, day) - box.clientWidth / 3);
      setShownDay(day);
      return;
    }
    focusDay.current = day;
    onWindow(day);
  };
  const page = (sign: 1 | -1) => {
    const box = scroller.current;
    if (!box) return;
    const days = Math.max(1, Math.round((box.clientWidth * 0.8) / px));
    goTo(addDays(dayInView(), sign * days));
  };
  const setZoom = (next: Zoom) => {
    if (next === zoom) return;
    focusDay.current = dayInView();
    onZoom(next, focusDay.current);
  };

  // --- drags ---------------------------------------------------------------------------------------------------------
  const pointX = (event: { clientX: number }) => event.clientX - (svg.current?.getBoundingClientRect().left ?? 0);
  const commit = (row: DbRow, kind: DragKind, days: number) => {
    const set = dragWrite(startProp, endProp, row, kind, days);
    if (set) onWrite(row, set);
  };
  const startBar = (event: ReactPointerEvent, row: DbRow) => {
    if (event.button !== 0) return;
    const edge = (event.target as Element).getAttribute?.("data-edge") as DragKind | null;
    gesture.current = { kind: "bar", row, edge: draggable ? edge ?? "move" : "move", x0: event.clientX, moved: false };
    svg.current?.setPointerCapture?.(event.pointerId);
    event.preventDefault();
  };
  const startNew = (event: ReactPointerEvent, group: string | null) => {
    if (event.button !== 0 || !draggable) return;
    const day = dayAt(win, zoom, pointX(event));
    gesture.current = { kind: "new", group };
    setCreating({ group, a: day, b: day });
    svg.current?.setPointerCapture?.(event.pointerId);
    event.preventDefault();
  };
  const onMove = (event: ReactPointerEvent) => {
    const g = gesture.current;
    if (!g) return;
    if (g.kind === "new") {
      const day = dayAt(win, zoom, pointX(event));
      setCreating((c) => (c ? { ...c, b: day } : c));
      return;
    }
    const dx = event.clientX - g.x0;
    if (Math.abs(dx) >= SLOP) g.moved = true;
    if (g.moved && draggable) setPreview({ rowId: g.row.id, kind: g.edge, days: Math.round(dx / px) });
  };
  const onUp = (event: ReactPointerEvent) => {
    const g = gesture.current;
    gesture.current = null;
    svg.current?.releasePointerCapture?.(event.pointerId);
    if (!g) return;
    if (g.kind === "new") {
      const c = creating;
      setCreating(null);
      if (c) onCreate(newRowDates(startProp, endProp, c.a, dayAt(win, zoom, pointX(event))), c.group);
      return;
    }
    setPreview(null);
    if (!g.moved) ctx.openRow(g.row.id);
    else if (draggable) commit(g.row, g.edge, Math.round((event.clientX - g.x0) / px));
  };
  const onCancel = () => {
    gesture.current = null;
    setPreview(null);
    setCreating(null);
  };

  // --- the keyboard ----------------------------------------------------------------------------------------------------
  const flushKeys = () => {
    const step = keyStep.current;
    if (!step) return;
    clearTimeout(step.timer);
    keyStep.current = null;
    setPreview(null);
    commit(step.row, step.kind, step.days);
  };
  useEffect(() => () => { if (keyStep.current) clearTimeout(keyStep.current.timer); }, []);
  const onBarKey = (event: ReactKeyboardEvent, row: DbRow) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      flushKeys();
      ctx.openRow(row.id);
      return;
    }
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    if (!draggable) return;
    event.preventDefault();
    const kind: DragKind = event.shiftKey ? "end" : event.altKey ? "start" : "move";
    const sign = event.key === "ArrowLeft" ? -1 : 1;
    const step = keyStep.current;
    if (step && (step.row.id !== row.id || step.kind !== kind)) flushKeys();
    const current = keyStep.current;
    const days = (current?.days ?? 0) + sign;
    if (current) clearTimeout(current.timer);
    keyStep.current = { row, kind, days, timer: setTimeout(flushKeys, KEY_SETTLE) };
    setPreview({ rowId: row.id, kind, days });
  };

  // --- drawing -------------------------------------------------------------------------------------------------------
  const today = todayIso();
  const { top, bottom } = useMemo(() => ticks(win, zoom), [win, zoom]);
  const names = (id: string) => ctx.controller.store.users.get(id)?.display_name ?? t("common.member");
  // The bar is its dates and the arrows are their relation: neither is written on it again.
  const shown = columns.filter((c) => !c.hidden && c.prop.type !== "title" && c.prop.id !== startProp.id && c.prop.id !== endProp?.id && c.prop.id !== arrowsBy).map((c) => c.prop);
  const labelOf = (row: DbRow) => {
    const textCtx = { locale, names, refs: ctx.refs, hidden: t("docs.db.hiddenRows"), untitled: t("docs.untitled") };
    const parts = [row.title || t("docs.untitled"), ...shown.map((p) => cellText(p, row, textCtx)).filter(Boolean)];
    return parts.join(" · ");
  };
  const rangeText = (span: [string, string]) => formatDate({ start: span[0], end: span[1] === span[0] ? null : span[1], time: false }, locale);
  const tickLabel = (tier: "top" | "bottom", day: string): string => {
    const date = new Date(Number(day.slice(0, 4)), Number(day.slice(5, 7)) - 1, Number(day.slice(8, 10)));
    const kind = tier === "top" ? (zoom === "day" || zoom === "week" ? "month" : "year") : zoom;
    if (kind === "year") return new Intl.DateTimeFormat(locale, { year: "numeric" }).format(date);
    if (kind === "month") return new Intl.DateTimeFormat(locale, tier === "top" ? { year: "numeric", month: "long" } : { month: "short" }).format(date);
    if (kind === "quarter") return t("docs.timeline.quarterLabel", { n: Math.floor(date.getMonth() / 3) + 1 });
    if (kind === "week") return new Intl.DateTimeFormat(locale, { month: "numeric", day: "numeric" }).format(date);
    return String(date.getDate());
  };
  const period = new Intl.DateTimeFormat(locale, zoom === "day" || zoom === "week" ? { year: "numeric", month: "long" } : { year: "numeric" }).format(
    new Date(Number(shownDay.slice(0, 4)), Number(shownDay.slice(5, 7)) - 1, 1),
  );
  const helpId = `timeline-help-${startProp.id}`;

  return (
    <div className="mt-1" data-db-timeline data-zoom={zoom}>
      <div className="flex flex-wrap items-center gap-2 py-2">
        <strong className="min-w-[7em] text-base" aria-live="polite" data-timeline-period>{period}</strong>
        <button type="button" aria-label={t("docs.timeline.prev")} title={t("docs.timeline.prev")} className="inline-flex h-7 w-7 items-center justify-center rounded-md hover:bg-ink/6" onClick={() => page(-1)}><ChevronLeft size={16} /></button>
        <Button size="sm" variant="secondary" onClick={() => goTo(today)} data-timeline-today>{t("docs.db.today")}</Button>
        <button type="button" aria-label={t("docs.timeline.next")} title={t("docs.timeline.next")} className="inline-flex h-7 w-7 items-center justify-center rounded-md hover:bg-ink/6" onClick={() => page(1)}><ChevronRight size={16} /></button>
        <div role="group" aria-label={t("docs.timeline.zoom")} className="ml-1 inline-flex overflow-hidden rounded-md border border-line">
          {ZOOMS.map((z) => (
            <button key={z} type="button" aria-pressed={z === zoom} data-zoom-button={z}
              className={cn("h-7 px-2 text-xs", z === zoom ? "bg-accent-soft font-semibold text-ink" : "text-muted hover:bg-ink/6 hover:text-ink")}
              onClick={() => setZoom(z)}
            >
              {t(`docs.timeline.zoom.${z}`)}
            </button>
          ))}
        </div>
        <span className="ml-auto" />
        {undated.length > 0 && <UndatedButton ctx={ctx} rows={undated} canPlace={draggable} onPlace={(row) => onWrite(row, newRowDates(startProp, endProp, today, today))} />}
      </div>
      <p id={helpId} className="sr-only">{draggable ? t("docs.timeline.keys") : t("docs.timeline.keysRead")}</p>
      <div className="flex overflow-hidden rounded-lg border border-line">
        <ol className="relative shrink-0 border-r border-line bg-canvas" style={{ width: LABELS, height }} aria-label={t("docs.timeline.rows")}>
          {lanes.map((lane) => {
            if (lane.kind === "group" && grouping) {
              const name = groupName(ctx, grouping.prop, lane.key, grouping.unit);
              return (
                <li key={`g:${lane.key}`} className="absolute inset-x-0 border-b border-line bg-panel/60" style={{ top: lane.y, height: lane.h }}>
                  <button type="button" aria-expanded={!lane.collapsed} aria-label={lane.collapsed ? t("docs.db.expandGroup", { name }) : t("docs.db.collapseGroup", { name })}
                    className="flex h-full w-full items-center gap-1.5 px-1.5 text-left hover:bg-panel" onClick={() => grouping.onToggle(lane.key)} data-group-header={lane.key}
                  >
                    {lane.collapsed ? <ChevronRight size={14} className="shrink-0 text-muted" /> : <ChevronDown size={14} className="shrink-0 text-muted" />}
                    <GroupLabel ctx={ctx} prop={grouping.prop} groupKey={lane.key} unit={grouping.unit} />
                    <span className="text-xs tabular-nums text-muted">{lane.count}</span>
                  </button>
                </li>
              );
            }
            if (lane.kind === "row") {
              return (
                <li key={`r:${lane.group ?? ""}:${lane.row.id}`} className="absolute inset-x-0 border-b border-line/50" style={{ top: lane.y, height: lane.h }} data-lane={lane.row.id}>
                  <button type="button" tabIndex={-1} className="flex h-full w-full min-w-0 items-center gap-1.5 px-2 text-left text-sm hover:bg-panel/60" onClick={() => ctx.openRow(lane.row.id)}>
                    {lane.row.icon && <PageIcon controller={ctx.controller} icon={lane.row.icon} size={14} />}
                    <span className={cn("truncate", !lane.row.title && "text-muted")}>{lane.row.title || t("docs.untitled")}</span>
                  </button>
                </li>
              );
            }
            if (lane.kind === "new") {
              return (
                <li key={`n:${lane.group ?? ""}`} className="absolute inset-x-0" style={{ top: lane.y, height: lane.h }}>
                  <button type="button" data-timeline-new={lane.group ?? ""} className="flex h-full w-full items-center gap-1.5 px-2 text-left text-xs text-muted hover:bg-panel/60 hover:text-ink"
                    onClick={() => onCreate(newRowDates(startProp, endProp, today, today), lane.group)}
                  >
                    <Plus size={13} /> {t("docs.db.newRow")}
                  </button>
                </li>
              );
            }
            return null;
          })}
          <li className="absolute inset-x-0 top-0 flex items-end border-b border-line px-2 pb-1 text-xs text-muted" style={{ height: HEADER }} aria-hidden="true">
            {propName(startProp)}{endProp ? ` → ${propName(endProp)}` : ""}
          </li>
        </ol>
        <div ref={scroller} className="min-w-0 flex-1 overflow-x-auto" onScroll={onScroll} data-timeline-scroller>
          <svg ref={svg} width={width} height={height} className="block select-none" role="group" aria-label={t("docs.db.timeline")}
            onPointerMove={onMove} onPointerUp={onUp} onPointerCancel={onCancel} data-timeline-svg
          >
            <defs>
              <marker id="tl-arrow" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L8,4 L0,8 z" className="fill-muted" /></marker>
              <marker id="tl-arrow-late" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L8,4 L0,8 z" className="fill-danger" /></marker>
            </defs>
            {/* the header: two tiers, then a line under it */}
            <g aria-hidden="true">
              {top.map((tick) => (
                <g key={`t:${tick.day}`}>
                  <line x1={tick.x} x2={tick.x} y1={0} y2={20} className="stroke-line" />
                  <text x={tick.x + 6} y={14} className="fill-muted text-[11px] font-semibold">{tickLabel("top", tick.day)}</text>
                </g>
              ))}
              {bottom.map((tick) => {
                const weekend = zoom === "day" && [0, 6].includes(new Date(Number(tick.day.slice(0, 4)), Number(tick.day.slice(5, 7)) - 1, Number(tick.day.slice(8, 10))).getDay());
                return (
                  <g key={`b:${tick.day}`}>
                    {weekend && <rect x={tick.x} y={20} width={tick.width} height={height - 20} className="fill-panel/70" />}
                    <line x1={tick.x} x2={tick.x} y1={20} y2={height} className="stroke-line/50" />
                    {tick.width >= 18 && <text x={tick.x + (zoom === "day" ? tick.width / 2 : 5)} y={36} textAnchor={zoom === "day" ? "middle" : "start"} className="fill-muted text-[11px] tabular-nums">{tickLabel("bottom", tick.day)}</text>}
                  </g>
                );
              })}
              <line x1={0} x2={width} y1={HEADER - 0.5} y2={HEADER - 0.5} className="stroke-line" />
            </g>
            {/* lanes: group headers, the new rows' lanes */}
            {lanes.map((lane) => {
              if (lane.kind === "group") return <rect key={`gb:${lane.key}`} x={0} y={lane.y} width={width} height={lane.h} className="fill-panel/60" aria-hidden="true" />;
              if (lane.kind === "new" && draggable) {
                return (
                  <rect key={`nb:${lane.group ?? ""}`} x={0} y={lane.y} width={width} height={lane.h} className="cursor-crosshair fill-transparent hover:fill-accent-soft/30"
                    onPointerDown={(event) => startNew(event, lane.group)} data-new-lane={lane.group ?? ""}
                  >
                    <title>{t("docs.timeline.newLane")}</title>
                  </rect>
                );
              }
              return null;
            })}
            {creating && (() => {
              const lane = lanes.find((l) => l.kind === "new" && l.group === creating.group);
              if (!lane) return null;
              const [a, b] = creating.a <= creating.b ? [creating.a, creating.b] : [creating.b, creating.a];
              return <rect x={dayX(win, zoom, a)} y={lane.y + 5} width={(daysBetween(a, b) + 1) * px} height={lane.h - 10} rx={5} className="fill-accent-soft/60 stroke-accent" strokeDasharray="4 3" data-creating />;
            })()}
            {/* today */}
            {today >= win.start && today <= win.end && (
              <g aria-hidden="true" data-today>
                <line x1={dayX(win, zoom, today) + px / 2} x2={dayX(win, zoom, today) + px / 2} y1={20} y2={height} className="stroke-danger" strokeWidth={1.5} />
                <circle cx={dayX(win, zoom, today) + px / 2} cy={22} r={3} className="fill-danger" />
              </g>
            )}
            {/* arrows under the bars */}
            <g aria-hidden="true">
              {arrows.map((arrow) => (
                <path key={`${arrow.from}>${arrow.to}`} d={arrow.path} fill="none" strokeWidth={1.25} className={arrow.late ? "stroke-danger" : "stroke-muted"}
                  markerEnd={`url(#${arrow.late ? "tl-arrow-late" : "tl-arrow"})`} data-arrow={`${arrow.from}>${arrow.to}`} data-late={arrow.late || undefined}
                >
                  {arrow.late && <title>{t("docs.timeline.late")}</title>}
                </path>
              ))}
            </g>
            {/* the bars */}
            {lanes.map((lane) => {
              if (lane.kind !== "row") return null;
              const [first, last] = previewed(lane.span, preview, lane.row.id);
              if (last < win.start || first > win.end) return null;
              const x = dayX(win, zoom, first);
              const w = Math.max((daysBetween(first, last) + 1) * px, 6);
              const y = lane.y + 6;
              const h = lane.h - 12;
              const label = labelOf(lane.row);
              const inside = w >= 56;
              const isFocused = focused === lane.row.id;
              const moving = preview?.rowId === lane.row.id;
              return (
                <g key={`bar:${lane.group ?? ""}:${lane.row.id}`} role="button" tabIndex={0} data-bar={lane.row.id} data-start={first} data-end={last}
                  aria-label={t("docs.timeline.barLabel", { title: lane.row.title || t("docs.untitled"), range: rangeText([first, last]) })} aria-describedby={helpId}
                  className={cn("outline-none", draggable ? "cursor-grab" : "cursor-pointer")}
                  onPointerDown={(event) => startBar(event, lane.row)}
                  onKeyDown={(event) => onBarKey(event, lane.row)}
                  onFocus={() => setFocused(lane.row.id)}
                  onBlur={() => { setFocused((f) => (f === lane.row.id ? null : f)); flushKeys(); }}
                >
                  <rect x={x} y={y} width={w} height={h} rx={5} className={cn("fill-accent-soft", isFocused || moving ? "stroke-accent-solid" : "stroke-accent/40")} strokeWidth={isFocused ? 2 : 1} />
                  {inside ? (
                    <svg x={x} y={y} width={w} height={h} overflow="hidden">
                      <text x={8} y={h / 2 + 4} className="fill-ink text-xs">{label}</text>
                    </svg>
                  ) : (
                    <text x={x + w + 6} y={y + h / 2 + 4} className="fill-muted text-xs">{label}</text>
                  )}
                  {draggable && (
                    <>
                      <rect data-edge="start" x={x - 2} y={y} width={Math.min(8, w / 2)} height={h} className="cursor-ew-resize fill-transparent" />
                      <rect data-edge="end" x={x + w - Math.min(8, w / 2) + 2} y={y} width={Math.min(8, w / 2)} height={h} className="cursor-ew-resize fill-transparent" />
                    </>
                  )}
                  <title>{`${label}\n${rangeText([first, last])}`}</title>
                </g>
              );
            })}
          </svg>
        </div>
      </div>
    </div>
  );
}

/** 「日付なし（n）」: the rows with no start date — open one, or put it on today. */
function UndatedButton({ ctx, rows, canPlace, onPlace }: { ctx: DbCtx; rows: DbRow[]; canPlace: boolean; onPlace: (row: DbRow) => void }) {
  return (
    <PopoverRoot>
      <PopoverTrigger asChild>
        <button type="button" className="inline-flex h-7 items-center gap-1 rounded-md px-2 text-xs font-medium text-ink hover:bg-ink/6" data-undated-button>
          <CalendarClock size={13} /> {t("docs.timeline.undated", { count: rows.length })}
        </button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-72 p-1.5" data-undated-list>
        <div className="px-2 pb-1 pt-0.5 text-xs font-semibold text-muted">{t("docs.timeline.undatedTitle")}</div>
        <ul className="max-h-72 overflow-y-auto">
          {rows.map((row) => (
            <li key={row.id} className="flex items-center gap-1" data-undated={row.id}>
              <button type="button" className="flex min-w-0 flex-1 items-center gap-1.5 rounded-md px-2 py-1.5 text-left text-sm hover:bg-panel" onClick={() => ctx.openRow(row.id)}>
                {row.icon && <PageIcon controller={ctx.controller} icon={row.icon} size={14} />}
                <span className={cn("truncate", !row.title && "text-muted")}>{row.title || t("docs.untitled")}</span>
              </button>
              {canPlace && (
                <button type="button" className="shrink-0 rounded-md px-2 py-1 text-xs text-accent hover:bg-accent-soft/40" onClick={() => onPlace(row)} data-place={row.id}>
                  {t("docs.timeline.place")}
                </button>
              )}
            </li>
          ))}
        </ul>
      </PopoverContent>
    </PopoverRoot>
  );
}

/** A narrow screen's timeline: the rows by week or month (by the view's scale) with their dates, as the phones show it. */
export function TimelineAgenda({ ctx, rows, startProp, endProp, zoom }: { ctx: DbCtx; rows: DbRow[]; startProp: DbProperty; endProp: DbProperty | null; zoom: Zoom }) {
  const locale = intlLocale(getLocale());
  const parts = timelineAgenda(rows, startProp, endProp, zoom);
  const byId = new Map(rows.map((r) => [r.id, r]));
  const today = todayIso();
  const heading = (key: string) => {
    const date = new Date(Number(key.slice(0, 4)), Number(key.slice(5, 7)) - 1, Number(key.slice(8, 10)));
    if (zoom === "day" || zoom === "week") return t("docs.db.weekOf", { day: new Intl.DateTimeFormat(locale, { month: "short", day: "numeric" }).format(date) });
    return new Intl.DateTimeFormat(locale, { year: "numeric", month: "long" }).format(date);
  };
  if (parts.length === 0) return <p className="py-6 text-sm text-muted" data-timeline-agenda>{t("docs.timeline.agendaEmpty")}</p>;
  return (
    <ol className="divide-y divide-line" data-timeline-agenda>
      {parts.map((part) => (
        <li key={part.key} className="py-2" data-agenda-part={part.key}>
          <div className="mb-1 text-xs font-semibold text-muted">{heading(part.key)}</div>
          <ul>
            {part.items.map((item) => {
              const row = byId.get(item.rowId);
              return (
                <li key={item.rowId}>
                  <button type="button" className="flex w-full min-w-0 items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm hover:bg-panel" onClick={() => ctx.openRow(item.rowId)}>
                    <span className="h-2 w-2 shrink-0 rounded-full bg-accent-solid" />
                    <span className={cn("min-w-0 flex-1 truncate", !row?.title && "text-muted")}>{row?.title || t("docs.untitled")}</span>
                    <span className="shrink-0 text-xs tabular-nums text-muted">{shortRange(item.first, item.last, today)}</span>
                  </button>
                </li>
              );
            })}
          </ul>
        </li>
      ))}
    </ol>
  );
}
