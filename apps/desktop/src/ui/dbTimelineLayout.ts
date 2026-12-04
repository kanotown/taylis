/**
 * M231 (WIKI.md §34.3-12, §34.22): the timeline's arithmetic, without React — the window the view asks the server for
 * (`range` with `end_prop_id` and `undated`), where a day sits across, each row's bar (a date with its end, or a start
 * and another date's end, as the server's `row_span`), what a drag writes (move, either end, a new row), the arrows
 * between rows (a relation of the database to itself) and the agenda a narrow screen shows instead.
 */
import type { DbDateValue, DbProperty, DbRow } from "../api/types";
import { addDays, asDate, cellValue, daysBetween, dayOfValue, isoOf, withOffset } from "./wikiDb";

export type Zoom = "day" | "week" | "month" | "quarter";
export const ZOOMS: readonly Zoom[] = ["day", "week", "month", "quarter"];
export const DEFAULT_ZOOM: Zoom = "month";

/** Pixels per day at each scale. */
export const DAY_PX: Record<Zoom, number> = { day: 36, week: 14, month: 4, quarter: 1.6 };
/** Days the view asks for at once (about 4,000-5,000 px across); scrolling near an edge asks for another window. */
export const WINDOW_DAYS: Record<Zoom, number> = { day: 126, week: 364, month: 1092, quarter: 2548 };

export interface TimelineWindow {
  /** First and last day shown (inclusive). */
  start: string;
  end: string;
  days: number;
}

const parse = (day: string) => {
  const [y, m, d] = day.slice(0, 10).split("-").map(Number);
  return new Date(y!, m! - 1, d!);
};

/** The Monday on or before a day (weeks start on Monday, as the calendar). */
export function mondayOf(day: string): string {
  const date = parse(day);
  return addDays(day, -((date.getDay() + 6) % 7));
}

/** The window around `anchor` (a third before it, the rest after), its start on a Monday (day, week) or on the first of a
 * month (month) or of a quarter (quarter). */
export function timelineWindow(anchor: string, zoom: Zoom): TimelineWindow {
  const days = WINDOW_DAYS[zoom];
  const raw = parse(addDays(anchor, -Math.floor(days / 3)));
  let start: string;
  if (zoom === "day" || zoom === "week") start = mondayOf(isoOf(raw));
  else if (zoom === "month") start = isoOf(new Date(raw.getFullYear(), raw.getMonth(), 1));
  else start = isoOf(new Date(raw.getFullYear(), raw.getMonth() - (raw.getMonth() % 3), 1));
  return { start, end: addDays(start, days - 1), days };
}

/** The x of a day's left edge. */
export const dayX = (win: Pick<TimelineWindow, "start">, zoom: Zoom, day: string) => daysBetween(win.start, day) * DAY_PX[zoom];

/** The day under an x. */
export const dayAt = (win: Pick<TimelineWindow, "start">, zoom: Zoom, x: number) => addDays(win.start, Math.floor(x / DAY_PX[zoom]));

export interface Tick {
  day: string;
  x: number;
  width: number;
}

/**
 * The header's two tiers: `top` (months at day / week scale, years at month / quarter scale) and `bottom` (days,
 * Mondays, months or quarters), each from its first day in the window to the next.
 */
export function ticks(win: TimelineWindow, zoom: Zoom): { top: Tick[]; bottom: Tick[] } {
  const px = DAY_PX[zoom];
  const step = (kind: "day" | "week" | "month" | "quarter" | "year", day: string): string => {
    const date = parse(day);
    if (kind === "day") return addDays(day, 1);
    if (kind === "week") return addDays(day, 7);
    if (kind === "month") return isoOf(new Date(date.getFullYear(), date.getMonth() + 1, 1));
    if (kind === "quarter") return isoOf(new Date(date.getFullYear(), date.getMonth() + 3, 1));
    return isoOf(new Date(date.getFullYear() + 1, 0, 1));
  };
  const first = (kind: "day" | "week" | "month" | "quarter" | "year"): string => {
    const date = parse(win.start);
    if (kind === "day") return win.start;
    if (kind === "week") return mondayOf(win.start);
    if (kind === "month") return isoOf(new Date(date.getFullYear(), date.getMonth(), 1));
    if (kind === "quarter") return isoOf(new Date(date.getFullYear(), date.getMonth() - (date.getMonth() % 3), 1));
    return isoOf(new Date(date.getFullYear(), 0, 1));
  };
  const tier = (kind: "day" | "week" | "month" | "quarter" | "year"): Tick[] => {
    const out: Tick[] = [];
    for (let day = first(kind); day <= win.end; day = step(kind, day)) {
      const from = day < win.start ? win.start : day;
      const next = step(kind, day);
      const to = next > addDays(win.end, 1) ? addDays(win.end, 1) : next;
      out.push({ day, x: daysBetween(win.start, from) * px, width: daysBetween(from, to) * px });
    }
    return out;
  };
  const kinds = { day: ["month", "day"], week: ["month", "week"], month: ["year", "month"], quarter: ["year", "quarter"] } as const;
  return { top: tier(kinds[zoom][0]), bottom: tier(kinds[zoom][1]) };
}

// --- bars --------------------------------------------------------------------------------------------------------

/** [first day, last day] of a row's bar: the start property's date (and its end), or with `endProp` up to that date's end
 * (its start when it has none). An end that is empty or before the start leaves the start's own span (the server's
 * `row_span`, so the bars are the rows the window holds). */
export function barSpan(startProp: DbProperty, endProp: DbProperty | null, row: DbRow): [string, string] | null {
  const own = spanOfValue(asDate(cellValue(startProp, row)));
  if (!own || !endProp) return own;
  const other = spanOfValue(asDate(cellValue(endProp, row)));
  if (!other || other[1] < own[0]) return own;
  return [own[0], other[1]];
}

function spanOfValue(value: DbDateValue | null): [string, string] | null {
  if (!value) return null;
  const first = dayOfValue(value.start);
  const last = value.end ? dayOfValue(value.end) : first;
  return last < first ? [first, first] : [first, last];
}

/** Whether bars move and stretch: both properties are dates people write (not created / changed times). */
export const canDrag = (startProp: DbProperty, endProp: DbProperty | null) => startProp.type === "date" && (!endProp || endProp.type === "date");

/** A stored date or time moved by `days` (a time keeps its hour, on this device's clock). */
export function shiftText(text: string, days: number): string {
  if (text.length <= 10) return addDays(text, days);
  const date = new Date(text);
  date.setDate(date.getDate() + days);
  return withOffset(date);
}

export type DragKind = "move" | "start" | "end";

/**
 * What a drag writes (`PATCH …/props`'s `set`, one write) — `move`: the whole bar by `days`; `start` / `end`: one end,
 * never past the other (a bar is at least one day). null: nothing changes. Times keep their hour; a date's end that
 * lands on its start goes (a one-day date).
 */
export function dragWrite(startProp: DbProperty, endProp: DbProperty | null, row: DbRow, kind: DragKind, days: number): Record<string, DbDateValue> | null {
  const span = barSpan(startProp, endProp, row);
  const start = asDate(cellValue(startProp, row));
  if (!span || !start || days === 0) return null;
  const [first, last] = span;
  const end = endProp ? asDate(cellValue(endProp, row)) : null;
  const tidy = (value: DbDateValue): DbDateValue => (value.end && !value.time && dayOfValue(value.end) <= dayOfValue(value.start) ? { ...value, end: null } : value);
  if (kind === "move") {
    const out: Record<string, DbDateValue> = { [startProp.id]: moveValue(start, days) };
    if (endProp && end) out[endProp.id] = moveValue(end, days);
    return out;
  }
  if (kind === "start") {
    const newFirst = addDays(first, days) > last ? last : addDays(first, days);
    const delta = daysBetween(first, newFirst);
    if (delta === 0) return null;
    const moved = shiftText(start.start, delta);
    // One date: the bar's end is the date's own end (the old start when it had none).
    if (!endProp) return { [startProp.id]: tidy({ ...start, start: moved, end: start.end ?? (delta < 0 ? start.start : null) }) };
    const ownEnd = start.end && dayOfValue(start.end) < newFirst ? null : start.end ?? null;
    return { [startProp.id]: tidy({ ...start, start: moved, end: ownEnd }) };
  }
  const newLast = addDays(last, days) < first ? first : addDays(last, days);
  const delta = daysBetween(last, newLast);
  if (delta === 0) return null;
  if (!endProp) {
    const value = start.end ? { ...start, end: shiftText(start.end, delta) } : { ...start, end: shiftText(start.start, delta) };
    return { [startProp.id]: tidy(value) };
  }
  // Two dates: the end date takes the new last day (a range's end moves; one that would end before it starts becomes
  // a single day). The bar ended on the start's own end when the end date was empty or before it.
  if (end && dayOfValue(end.end ?? end.start) === last) {
    if (end.end) {
      const moved = shiftText(end.end, delta);
      return { [endProp.id]: dayOfValue(moved) < dayOfValue(end.start) ? { start: moved, end: null, time: end.time } : tidy({ ...end, end: moved }) };
    }
    return { [endProp.id]: { ...end, start: shiftText(end.start, delta) } };
  }
  return { [endProp.id]: { start: newLast, end: null, time: false } };
}

function moveValue(value: DbDateValue, days: number): DbDateValue {
  return { start: shiftText(value.start, days), end: value.end ? shiftText(value.end, days) : null, time: value.time };
}

/** A new row's dates from a drag across empty space ([first, last], either order). */
export function newRowDates(startProp: DbProperty, endProp: DbProperty | null, a: string, b: string): Record<string, DbDateValue> {
  const [first, last] = a <= b ? [a, b] : [b, a];
  if (!endProp) return { [startProp.id]: { start: first, end: last === first ? null : last, time: false } };
  return { [startProp.id]: { start: first, end: null, time: false }, ...(last !== first ? { [endProp.id]: { start: last, end: null, time: false } } : {}) };
}

/** The values a row had before a write (null for an empty cell): undo writes them back. */
export function before(row: DbRow, set: Record<string, unknown>): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const id of Object.keys(set)) out[id] = (row.props as Record<string, unknown>)[id] ?? null;
  return out;
}

// --- arrows ------------------------------------------------------------------------------------------------------

/** The relations a timeline may draw its arrows by: those of the database to itself (the server's rule). */
export function arrowProps(database: { page_id: string; properties: readonly DbProperty[] }): DbProperty[] {
  return database.properties.filter((p) => p.type === "relation" && p.relation?.database_id === database.page_id);
}

export interface BarBox {
  x1: number;
  x2: number;
  y: number;
}

export interface Arrow {
  from: string;
  to: string;
  path: string;
  /** The row starts before the row it follows ends (Notion draws these red). */
  late: boolean;
}

/** An arrow from the end of one bar to the start of another: right, down / up, right; around when the second starts
 * before the first ends. */
export function arrowPath(from: BarBox, to: BarBox, gap = 8, laneHalf = 14): string {
  const sx = from.x2;
  const ex = to.x1;
  if (ex - sx >= gap * 2) {
    const mid = sx + gap;
    return `M${sx},${from.y} H${mid} V${to.y} H${ex}`;
  }
  const turnY = to.y > from.y ? to.y - laneHalf : to.y + laneHalf;
  return `M${sx},${from.y} H${sx + gap} V${turnY} H${ex - gap} V${to.y} H${ex}`;
}

/** Each row's arrows from the rows its relation names (only both bars drawn; a row never follows itself). */
export function arrowsOf(rows: readonly DbRow[], relationId: string | null, boxes: ReadonlyMap<string, BarBox>): Arrow[] {
  if (!relationId) return [];
  const out: Arrow[] = [];
  const seen = new Set<string>();
  for (const row of rows) {
    const to = boxes.get(row.id);
    if (!to) continue;
    for (const fromId of row.relations?.[relationId] ?? []) {
      const from = boxes.get(fromId);
      const key = `${fromId}>${row.id}`;
      if (!from || fromId === row.id || seen.has(key)) continue;
      seen.add(key);
      out.push({ from: fromId, to: row.id, path: arrowPath(from, to), late: to.x1 < from.x2 });
    }
  }
  return out;
}

// --- the agenda (a narrow screen; the phones show the same) -------------------------------------------------------

export interface AgendaPart {
  /** The week's Monday or the month's first day. */
  key: string;
  items: Array<{ rowId: string; first: string; last: string }>;
}

/** 「12/1 → 12/5」 (「12/1」 for one day) beside a row of the agenda, with the year when it is not today's (as the phones). */
export function shortRange(first: string, last: string, today: string): string {
  const one = (day: string) => {
    const [y, m, d] = day.split("-").map(Number);
    return day.slice(0, 4) === today.slice(0, 4) ? `${m}/${d}` : `${y}/${m}/${d}`;
  };
  return first === last ? one(first) : `${one(first)} → ${one(last)}`;
}

/** The rows by their first day, in weeks (day / week scale) or months (month / quarter scale); a row once, where it
 * starts; within a part by start, then the server's order. */
export function timelineAgenda(rows: readonly DbRow[], startProp: DbProperty, endProp: DbProperty | null, zoom: Zoom): AgendaPart[] {
  const items = rows
    .map((row, order) => {
      const span = barSpan(startProp, endProp, row);
      return span ? { rowId: row.id, first: span[0], last: span[1], order } : null;
    })
    .filter((x): x is { rowId: string; first: string; last: string; order: number } => x !== null)
    .sort((a, b) => (a.first < b.first ? -1 : a.first > b.first ? 1 : a.order - b.order));
  const parts: AgendaPart[] = [];
  for (const { rowId, first, last } of items) {
    const key = zoom === "day" || zoom === "week" ? mondayOf(first) : `${first.slice(0, 7)}-01`;
    const part = parts[parts.length - 1];
    if (part && part.key === key) part.items.push({ rowId, first, last });
    else parts.push({ key, items: [{ rowId, first, last }] });
  }
  return parts;
}
