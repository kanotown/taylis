/**
 * M123 (WIKI.md §5): wiki databases without React — how a cell reads, which filters a property takes, the table's
 * columns from a view, and the calendar's month grid with multi-day rows laid out in lanes (and the agenda list a
 * narrow screen shows instead). The server sorts and filters; nothing here reorders rows.
 */
import type { DatabaseOut, DbAggregate, DbCalcFn, DbCsvExport, DbDateValue, DbFileRef, DbFilterGroup, DbFilterOp, DbGroupBy, DbGroupOut, DbOption, DbProperty, DbPropType, DbRelativeDate, DbRollupFn, DbRollupValue, DbRow, DbRowRef, DbStatusGroup, DbView, DbViewColumn, DbViewIn, DbViewType } from "../api/types";

export const TITLE_ID = "title";

/** The option colours (the server's names) as chip classes. */
export const OPTION_COLORS: Record<string, string> = {
  gray: "bg-zinc-500/15 text-ink",
  brown: "bg-amber-900/15 text-ink",
  orange: "bg-orange-500/20 text-ink",
  yellow: "bg-yellow-400/25 text-ink",
  green: "bg-emerald-500/20 text-ink",
  blue: "bg-sky-500/20 text-ink",
  purple: "bg-violet-500/20 text-ink",
  pink: "bg-pink-500/20 text-ink",
  red: "bg-rose-500/20 text-ink",
};
export const COLOR_NAMES = Object.keys(OPTION_COLORS);

/** Types a person sets (the others are computed by the server). M229: files too. */
export const EDITABLE_TYPES: readonly DbPropType[] = ["title", "text", "number", "select", "multi_select", "date", "person", "checkbox", "url", "relation", "files"];
export const COMPUTED_TYPES: readonly DbPropType[] = ["created_time", "updated_time", "created_by", "updated_by"];
/** M229: what nobody edits in a cell: the computed ones, a rollup (worked out at every read) and a unique ID (numbered by the
 * server). */
export const READ_ONLY_TYPES: ReadonlySet<DbPropType> = new Set<DbPropType>([...COMPUTED_TYPES, "rollup", "unique_id"]);
/** What「プロパティを追加」 offers, in order. M229: 「ステータス」 is a select with `status` (its options in three groups). */
export const NEW_TYPES = ["text", "number", "select", "status", "multi_select", "date", "person", "checkbox", "url", "files", "relation", "rollup", "unique_id", "created_time", "updated_time", "created_by", "updated_by"] as const;
export type NewType = Exclude<(typeof NEW_TYPES)[number], "status">;
/** A property's kind as the type menu shows it (a status is a select with `status`). */
export type PropKind = (typeof NEW_TYPES)[number] | "title";
export const kindOf = (prop: Pick<DbProperty, "type" | "status">): PropKind => (prop.type === "select" && prop.status ? "status" : (prop.type as PropKind));

export const isEditable = (type: DbPropType) => EDITABLE_TYPES.includes(type);
export const isDateish = (type: DbPropType) => type === "date" || type === "created_time" || type === "updated_time";

// --- who may do what (M144, WIKI.md §22.2) -------------------------------------------------------------------------

export interface DatabaseRights {
  /** Add rows and change their values (edit). */
  canEdit: boolean;
  /** Add, rename and reorder properties, add options and change their names and colours, a number's format, and
   * create, change and delete views (edit since M144). */
  canShape: boolean;
  /** Delete a property or an option, change a type, make a two-way relation (full). */
  canDestroy: boolean;
}

/** The server decides (403 page_manage_restricted); this only shows what it would allow. Guests keep the controls
 * hidden as before (they reshape nothing of the lab's even where a page gives them more). */
export function databaseRights(level: DatabaseOut["my_level"] | null | undefined, isGuest: boolean): DatabaseRights {
  const canEdit = level === "edit" || level === "full";
  return { canEdit, canShape: canEdit && !isGuest, canDestroy: level === "full" && !isGuest };
}

// --- reading a cell ------------------------------------------------------------------------------------------------

/** A cell's value as the server has it (computed ones from the row). Relations: the readable row ids. */
export function cellValue(prop: DbProperty, row: DbRow): unknown {
  switch (prop.type) {
    case "title":
      return row.title || null;
    case "created_time":
      return { start: row.created_at, end: null, time: true } satisfies DbDateValue;
    case "updated_time":
      return { start: row.updated_at, end: null, time: true } satisfies DbDateValue;
    case "created_by":
      return [row.created_by];
    case "updated_by":
      return [row.updated_by];
    case "relation":
      return row.relations[prop.id] ?? [];
    case "rollup": // M229: worked out by the server for me (none: a database I cannot read)
      return rollupOf(prop, row)?.value ?? null;
    default:
      return row.props[prop.id] ?? null;
  }
}

export function asDate(value: unknown): DbDateValue | null {
  if (!value || typeof value !== "object" || typeof (value as DbDateValue).start !== "string") return null;
  return value as DbDateValue;
}

export function formatNumber(value: number, format: DbProperty["number_format"], locale: string): string {
  if (format === "percent") return `${new Intl.NumberFormat(locale, { maximumFractionDigits: 2 }).format(value * 100)}%`;
  if (format === "yen") return new Intl.NumberFormat(locale, { style: "currency", currency: "JPY" }).format(value);
  if (format === "integer") return new Intl.NumberFormat(locale, { maximumFractionDigits: 0, useGrouping: false }).format(value);
  return new Intl.NumberFormat(locale, { maximumFractionDigits: 10, useGrouping: false }).format(value);
}

/** "2026/10/07", "2026/10/07 9:30", a range with " → ". Times show in this device's zone. */
export function formatDate(value: DbDateValue, locale: string): string {
  const one = (text: string) => {
    if (!value.time || text.length <= 10) {
      const [y, m, d] = text.slice(0, 10).split("-").map(Number);
      return new Intl.DateTimeFormat(locale, { year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date(y!, m! - 1, d!));
    }
    return new Intl.DateTimeFormat(locale, { year: "numeric", month: "2-digit", day: "2-digit", hour: "numeric", minute: "2-digit" }).format(new Date(text));
  };
  return value.end ? `${one(value.start)} → ${one(value.end)}` : one(value.start);
}

/** A cell as plain text (the calendar's labels, the agenda, a tooltip). */
export function cellText(prop: DbProperty, row: DbRow, ctx: { locale: string; names: (id: string) => string; refs: ReadonlyMap<string, DbRowRef>; hidden: string; untitled: string }): string {
  const value = cellValue(prop, row);
  if (value === null || value === undefined) return "";
  switch (prop.type) {
    case "title":
    case "text":
    case "url":
      return String(value);
    case "number":
      return formatNumber(Number(value), prop.number_format, ctx.locale);
    case "checkbox":
      return value ? "✓" : "";
    case "select":
      return prop.options.find((o) => o.id === value)?.name ?? "";
    case "multi_select":
      return (value as string[]).map((id) => prop.options.find((o) => o.id === id)?.name).filter(Boolean).join(", ");
    case "date":
    case "created_time":
    case "updated_time":
      return asDate(value) ? formatDate(asDate(value)!, ctx.locale) : "";
    case "person":
    case "created_by":
    case "updated_by":
      return (value as string[]).map(ctx.names).join(", ");
    case "relation": {
      const titles = (value as string[]).map((id) => ctx.refs.get(id)?.title || ctx.untitled);
      if (row.hidden_relations.includes(prop.id)) titles.push(ctx.hidden);
      return titles.join(", ");
    }
    case "unique_id":
      return uniqueIdText(prop, value);
    case "files":
      return filesOf(prop, row).map((f) => f.filename).join(", ");
    case "rollup": {
      const rolled = rollupOf(prop, row);
      return rolled ? rollupText(prop, rolled, ctx.locale, (n) => String(n)) : "";
    }
  }
  return "";
}

// --- filters (the server's rules, WIKI.md §5.4) --------------------------------------------------------------------

const TEXT_OPS: DbFilterOp[] = ["contains", "not_contains", "equals", "not_equals", "starts_with", "is_empty", "is_not_empty"];
const OPS: Record<string, DbFilterOp[]> = {
  text: TEXT_OPS,
  number: ["equals", "not_equals", "gt", "gte", "lt", "lte", "is_empty", "is_not_empty"],
  select: ["equals", "not_equals", "is_empty", "is_not_empty"],
  multi_select: ["contains", "not_contains", "is_empty", "is_not_empty"],
  date: ["equals", "before", "after", "on_or_before", "on_or_after", "between", "is_empty", "is_not_empty"],
  person: ["contains", "not_contains", "is_empty", "is_not_empty"],
  checkbox: ["equals"],
  relation: ["contains", "not_contains", "is_empty", "is_not_empty"],
  files: ["is_empty", "is_not_empty"],
};

function family(type: DbPropType): string {
  if (type === "title" || type === "text" || type === "url") return "text";
  if (isDateish(type)) return "date";
  if (type === "person" || type === "created_by" || type === "updated_by") return "person";
  if (type === "unique_id") return "number";
  return type;
}

/** How a property is filtered, sorted and calculated (the server's rules): its type's family; M229: a unique ID as a number,
 * a rollup as what it reads as (a number, a date, or its texts as one text). */
export function familyOf(prop: Pick<DbProperty, "type" | "rollup">): string {
  if (prop.type === "rollup") {
    const result = prop.rollup?.result ?? "number";
    return result === "date" ? "date" : result === "list" ? "text" : "number";
  }
  return family(prop.type);
}

export function opsFor(type: DbPropType): DbFilterOp[] {
  return OPS[family(type)] ?? [];
}

/** The operators of a property (M229: a rollup's by what it reads as; a status also 「グループが」). */
export function opsOf(prop: Pick<DbProperty, "type" | "rollup" | "status">): DbFilterOp[] {
  const ops = OPS[familyOf(prop)] ?? [];
  return prop.type === "select" && prop.status ? [...ops, "group_is", "group_is_not"] : ops;
}

export function opNeedsValue(op: DbFilterOp): boolean {
  return op !== "is_empty" && op !== "is_not_empty";
}

/** A new condition on a property: its first operator with an empty value of the right kind (M221: a date is 「今日」,
 * counted from today at every query, as Notion's). */
export function newCondition(prop: DbProperty): { prop_id: string; op: DbFilterOp; value: unknown } {
  const op = opsOf(prop)[0]!;
  const fam = familyOf(prop);
  const value = fam === "checkbox" ? true : fam === "number" ? 0 : fam === "date" ? ({ relative: "today" } satisfies DbRelativeDate) : fam === "select" || fam === "multi_select" ? prop.options[0]?.id ?? "" : fam === "person" ? "me" : "";
  return { prop_id: prop.id, op, value };
}

/** A date condition's value filled in: a day, or a relative date (its number of days too). */
function dateReady(value: unknown): boolean {
  if (isRelativeDate(value)) return !relativeTakesDays(value.relative) || (Number.isInteger(value.n) && value.n! >= 1 && value.n! <= 365);
  return typeof value === "string" && value !== "";
}

/** Conditions whose value is not filled in yet are not sent (the server would refuse them). */
export function readyConditions<T extends { op: DbFilterOp; value?: unknown }>(conditions: readonly T[]): T[] {
  return conditions.filter((c) => {
    if (!opNeedsValue(c.op)) return true;
    const value = c.value;
    if (value === "" || value === null || value === undefined) return false;
    if (isRelativeDate(value)) return dateReady(value);
    if (c.op === "between" && typeof value === "object") {
      const range = value as { start?: unknown; end?: unknown };
      return dateReady(range.start) && dateReady(range.end);
    }
    return true;
  });
}

// --- M221 (WIKI.md §34.3-2): groups in a filter, relative dates ----------------------------------------------------

/** At most 20 conditions in a filter, its groups' included; at most 10 groups. */
export const MAX_CONDITIONS = 20;
export const MAX_FILTER_GROUPS = 10;

type FilterLike = { combinator?: "and" | "or"; conditions?: ReadonlyArray<{ op: DbFilterOp; value?: unknown }>; groups?: ReadonlyArray<{ combinator?: "and" | "or"; conditions?: ReadonlyArray<{ op: DbFilterOp; value?: unknown }> }> } | null | undefined;

/** How many conditions a filter has, its groups' included (the toolbar's count). */
export function filterSize(filter: FilterLike): number {
  return (filter?.conditions?.length ?? 0) + (filter?.groups ?? []).reduce((n, g) => n + (g.conditions?.length ?? 0), 0);
}

/** The filter as a query sends it: the conditions filled in, and the groups that still have one. */
export function readyFilter(filter: DbViewIn["filter"] | null | undefined): DbFilterGroup {
  return {
    combinator: filter?.combinator ?? "and",
    conditions: readyConditions(filter?.conditions ?? []),
    groups: (filter?.groups ?? [])
      .map((g) => ({ combinator: g.combinator ?? "and", conditions: readyConditions(g.conditions ?? []) }))
      .filter((g) => g.conditions.length > 0),
  };
}

/** The relative dates a date condition may take (the server's names), in the menu's order. */
export const RELATIVE_DATES: readonly DbRelativeDate["relative"][] = [
  "today", "tomorrow", "yesterday", "this_week", "last_week", "next_week", "this_month", "last_month", "next_month", "this_year", "last_year", "next_year", "past_days", "next_days",
];

export const relativeTakesDays = (kind: DbRelativeDate["relative"]) => kind === "past_days" || kind === "next_days";

export function isRelativeDate(value: unknown): value is DbRelativeDate {
  return !!value && typeof value === "object" && typeof (value as DbRelativeDate).relative === "string";
}

// --- M221: the columns' calculations -------------------------------------------------------------------------------

const COUNT_CALCS: readonly DbCalcFn[] = ["count_all", "count_values", "count_empty", "count_not_empty", "count_unique"];
const PERCENT_CALCS: readonly DbCalcFn[] = ["percent_empty", "percent_not_empty"];

/** The calculations a property takes (the server's rules), as the menu groups them: counts, percentages, the type's own. */
export function calcsFor(type: DbPropType): { count: DbCalcFn[]; percent: DbCalcFn[]; more: DbCalcFn[] } {
  if (type === "checkbox") return { count: ["count_all", "checked", "unchecked"], percent: ["percent_checked"], more: [] };
  const more: DbCalcFn[] = type === "number" ? ["sum", "average", "median", "min", "max", "range"] : isDateish(type) ? ["earliest", "latest", "date_range"] : [];
  return { count: [...COUNT_CALCS], percent: [...PERCENT_CALCS], more };
}

export const takesCalc = (type: DbPropType, fn: DbCalcFn) => Object.values(calcsFor(type)).some((list) => list.includes(fn));

/** M229: a property's calculations (a rollup's by what it reads as; a unique ID and files only count). */
export function calcsOf(prop: Pick<DbProperty, "type" | "rollup">): { count: DbCalcFn[]; percent: DbCalcFn[]; more: DbCalcFn[] } {
  if (prop.type === "rollup") {
    const fam = familyOf(prop);
    return calcsFor(fam === "number" ? "number" : fam === "date" ? "date" : "text");
  }
  return calcsFor(prop.type);
}

export const takesCalcOf = (prop: Pick<DbProperty, "type" | "rollup">, fn: DbCalcFn) => Object.values(calcsOf(prop)).some((list) => list.includes(fn));

function calcNumber(value: number, fn: DbCalcFn, format: DbProperty["number_format"], locale: string): string {
  if (format === "percent") return `${new Intl.NumberFormat(locale, { maximumFractionDigits: 2 }).format(value * 100)}%`;
  if (format === "yen") return new Intl.NumberFormat(locale, { style: "currency", currency: "JPY", maximumFractionDigits: fn === "average" || fn === "median" ? 2 : 0 }).format(value);
  const digits = format === "integer" && fn !== "average" && fn !== "median" ? 0 : format === "integer" ? 2 : 4;
  return new Intl.NumberFormat(locale, { maximumFractionDigits: digits, useGrouping: false }).format(value);
}

/** A calculation's value as text (no label): a count, a percentage, a number in the property's format, a date, or the
 * days of a date range (`days` words them). "—" when there is nothing to compute. */
export function aggregateText(prop: DbProperty, aggregate: DbAggregate, locale: string, days: (n: number) => string): string {
  const value = aggregate.value;
  if (value === null || value === undefined) return "—";
  // M229: a rollup's numbers in its own format (a sum of yen, percentages).
  const format = prop.type === "rollup" ? (prop.rollup?.result === "percent" ? "percent" : prop.rollup?.number_format ?? null) : prop.number_format;
  switch (aggregate.fn) {
    case "percent_empty":
    case "percent_not_empty":
    case "percent_checked":
      return new Intl.NumberFormat(locale, { style: "percent", maximumFractionDigits: 1 }).format(Number(value));
    case "sum":
    case "average":
    case "median":
    case "min":
    case "max":
    case "range":
      return calcNumber(Number(value), aggregate.fn, format, locale);
    case "earliest":
    case "latest":
      return formatDate({ start: String(value), end: null, time: String(value).length > 10 }, locale);
    case "date_range":
      return days(Number(value));
    default:
      return new Intl.NumberFormat(locale).format(Number(value));
  }
}

/** A saved relation condition on a row I cannot read comes as "restricted:<n>" instead of the row id (WIKI.md §5.7).
 * It is shown as an inaccessible row and sent back as it is: the server keeps the hidden row when the view is saved. */
export const isRestrictedValue = (value: unknown): value is string => typeof value === "string" && value.startsWith("restricted:");

export const sortable = (type: DbPropType) => type !== "relation" && type !== "files";

/**
 * What 「CSV で書き出し」 asks for: the rows as the view shows them (Functional review v0.1.84 #2) — the draft's sort,
 * filter (only conditions filled in, as the query), groups (`grouped` as the query: the hidden groups' rows are left
 * out; none for a calendar or a view without groups) and columns, saved or not. Nothing from the draft: the saved view.
 */
export function csvExportOf(viewId: string | null, draft: DbViewIn | null, grouped: boolean, tz: string, q = ""): DbCsvExport {
  // M221: the search in the view too (as the rows on screen).
  const search = q.trim() ? { q: q.trim() } : {};
  if (!draft) return { view_id: viewId, ...search };
  return {
    view_id: viewId,
    sort: draft.sort ?? [],
    filter: readyFilter(draft.filter),
    grouped,
    group_by: grouped ? draft.group_by ?? null : null,
    columns: draft.columns ?? [],
    tz,
    ...search,
  };
}

// --- the table's columns -------------------------------------------------------------------------------------------

export interface Column {
  prop: DbProperty;
  width: number;
  hidden: boolean;
}

export const DEFAULT_WIDTH = 180;
export const TITLE_WIDTH = 260;
export const MIN_WIDTH = 60;
export const MAX_WIDTH = 1000;

/** The view's columns in its order, then the properties it does not list (schema order); the title never hides. */
export function columnsOf(properties: readonly DbProperty[], columns: ReadonlyArray<Pick<DbViewColumn, "prop_id"> & Partial<DbViewColumn>>): Column[] {
  const byId = new Map(properties.map((p) => [p.id, p]));
  const out: Column[] = [];
  const listed = new Set<string>();
  for (const column of columns) {
    const prop = byId.get(column.prop_id);
    if (!prop || listed.has(prop.id)) continue;
    listed.add(prop.id);
    out.push({ prop, width: column.width ?? (prop.type === "title" ? TITLE_WIDTH : DEFAULT_WIDTH), hidden: prop.type !== "title" && !!column.hidden });
  }
  for (const prop of properties) if (!listed.has(prop.id)) out.push({ prop, width: prop.type === "title" ? TITLE_WIDTH : DEFAULT_WIDTH, hidden: false });
  return out;
}

/** The columns back as the view stores them. */
export function toViewColumns(columns: readonly Column[]): DbViewColumn[] {
  return columns.map((c) => ({ prop_id: c.prop.id, width: Math.round(c.width), hidden: c.hidden }));
}

export function moveColumn(columns: readonly Column[], propId: string, toIndex: number): Column[] {
  const from = columns.findIndex((c) => c.prop.id === propId);
  if (from < 0) return [...columns];
  const out = [...columns];
  const [moved] = out.splice(from, 1);
  out.splice(Math.max(0, Math.min(out.length, toIndex)), 0, moved!);
  return out;
}

export function clampWidth(width: number): number {
  return Math.max(MIN_WIDTH, Math.min(MAX_WIDTH, Math.round(width)));
}

/** A view as saved (`PUT …/views/{id}`). */
export function viewBody(view: DbView): DbViewIn {
  return {
    name: view.name, type: view.type, columns: view.columns, sort: view.sort, filter: view.filter ?? null, date_prop_id: view.date_prop_id ?? null,
    group_by: view.group_by ?? null, cover: view.cover ?? "body", card_size: view.card_size ?? "medium", calcs: view.calcs ?? {},
    cover_prop_id: view.cover_prop_id ?? null,
    // M231 (WIKI.md §34.3-12): a timeline's end date, scale and arrows (only a timeline has them).
    ...(view.type === "timeline" ? { end_prop_id: view.end_prop_id ?? null, zoom: view.zoom ?? "month", arrows_by: view.arrows_by ?? null } : {}),
    // M222: a page-only view stays its page's (a server before M222 never sends one, nor is sent the key).
    ...(view.host_page_id ? { host_page_id: view.host_page_id } : {}),
  };
}

/** Whether the screen's sort / filter / columns / groups / cards / calculations differ from the saved view (「ビューを保存」). */
export function viewDiffers(saved: DbView, draft: DbViewIn): boolean {
  const group = (g: DbViewIn["group_by"]) => (g ? { p: g.prop_id, u: g.date_unit ?? null, h: g.hidden ?? [], e: !!g.hide_empty, s: !!g.status_group } : null);
  // M221: the filter with its groups, whatever optional keys a side leaves out; calculations in key order.
  const filter = (f: DbViewIn["filter"]) => (f && filterSize(f) > 0
    ? { c: f.combinator ?? "and", k: f.conditions ?? [], g: (f.groups ?? []).map((sub) => ({ c: sub.combinator ?? "and", k: sub.conditions ?? [] })) }
    : null);
  const calcs = (c: DbViewIn["calcs"]) => Object.entries(c ?? {}).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0));
  const norm = (v: DbViewIn) => JSON.stringify({
    c: v.columns ?? [], s: v.sort ?? [], f: filter(v.filter), d: v.date_prop_id ?? null,
    g: group(v.group_by), cv: v.cover ?? "body", cp: v.cover === "files" || v.cover === "link" ? v.cover_prop_id ?? null : null, cs: v.card_size ?? "medium", k: calcs(v.calcs),
    tl: v.type === "timeline" ? { e: v.end_prop_id ?? null, z: v.zoom ?? "month", a: v.arrows_by ?? null } : null,
  });
  return norm(viewBody(saved)) !== norm(draft);
}

// --- groups, boards, lists and galleries (M147, WIKI.md §22.4) -----------------------------------------------------

/** The group of rows with no value (「なし」). */
export const NONE_GROUP = "";
/** A board's columns: a card moves by setting the value. */
export const BOARD_GROUP_TYPES: readonly DbPropType[] = ["select", "person", "checkbox"];
/** Any other view's groups. */
export const GROUP_TYPES: readonly DbPropType[] = ["select", "multi_select", "person", "checkbox", "date", "created_time", "updated_time", "created_by", "updated_by"];

/** The properties a view of this type may group by (none for a calendar). */
export function groupableProps(properties: readonly DbProperty[], viewType: DbViewType): DbProperty[] {
  if (viewType === "calendar") return [];
  const allowed = viewType === "board" ? BOARD_GROUP_TYPES : GROUP_TYPES;
  return properties.filter((p) => allowed.includes(p.type));
}

/** A new board's columns: the first select, else a person, else a checkbox (null: none to group by). */
export function firstBoardProp(database: Pick<DatabaseOut, "properties">): DbProperty | null {
  for (const type of BOARD_GROUP_TYPES) {
    const found = database.properties.find((p) => p.type === type);
    if (found) return found;
  }
  return null;
}

/** The value a card gets when it moves from the column `from` to `to`: a select takes the option (none: cleared), a
 * checkbox its state, a person value loses `from` and gains `to` (「なし」 clears it). */
export function boardValue(prop: DbProperty, row: DbRow, from: string, to: string): unknown {
  if (prop.type === "checkbox") return to === "true";
  if (to === NONE_GROUP) return null;
  // M229: a status's group: the card keeps its option when it is already in it, else takes the group's first.
  if (isStatus(prop) && isStatusGroupKey(to)) {
    const current = row.props[prop.id] as string | undefined;
    if (current && statusGroupOf(prop, current) === to) return current;
    return groupFirstOption(prop, to) ?? to;
  }
  if (prop.type === "person") {
    const current = ((row.props[prop.id] as string[] | undefined) ?? []).filter((id) => id !== from);
    return current.includes(to) ? current : [...current, to];
  }
  return to;
}

/** The value of a row made in a group (「＋ 新規」 under it); undefined: the group gives none (「なし」, a week, …). */
export function groupValue(prop: DbProperty, key: string, unit: DbGroupBy["date_unit"]): unknown {
  if (prop.type === "checkbox") return key === "true" ? true : undefined;
  if (key === NONE_GROUP) return undefined;
  switch (prop.type) {
    case "select":
      return isStatus(prop) && isStatusGroupKey(key) ? groupFirstOption(prop, key) ?? key : key;
    case "multi_select":
    case "person":
      return [key];
    case "date":
      return (unit ?? "day") === "day" ? { start: key, end: null, time: false } : undefined;
    default:
      return undefined;
  }
}

export interface Section {
  key: string;
  count: number;
  hidden: boolean;
  rows: DbRow[];
  /** M221: the group's calculations (null: hidden, or none asked for). */
  aggregates?: Readonly<Record<string, DbAggregate>> | null;
}

/** The groups of an answer with their rows (`rowGroups[i]` is the group of `rows[i]`; a row may be in several). */
export function sectionsOf(groups: readonly DbGroupOut[], rows: readonly DbRow[], rowGroups: readonly string[]): Section[] {
  const out: Section[] = groups.map((g) => ({ key: g.key, count: g.count, hidden: g.hidden, rows: [] as DbRow[], aggregates: g.aggregates ?? null }));
  const byKey = new Map(out.map((s) => [s.key, s]));
  rows.forEach((row, index) => byKey.get(rowGroups[index] ?? NONE_GROUP)?.rows.push(row));
  return out;
}

/** The neighbour a card dropped at `index` of a column (counted without the card itself) is placed next to. */
export function placeIn(column: readonly DbRow[], movingId: string, index: number): { before_id?: string; after_id?: string } {
  const others = column.filter((r) => r.id !== movingId);
  if (others.length === 0) return {};
  if (index < others.length) return { before_id: others[Math.max(0, index)]!.id };
  return { after_id: others[others.length - 1]!.id };
}

/** The sections after a card moved (shown at once; the server's answer replaces it): out of `from`, into `to` at
 * `index` (counted without it), the row's new value on every copy of it. */
export function moveInSections(sections: readonly Section[], row: DbRow, from: string, to: string, index: number): Section[] {
  return sections.map((section) => {
    let rows = section.rows.map((r) => (r.id === row.id ? row : r));
    let count = section.count;
    if (section.key === from && from !== to) {
      rows = rows.filter((r) => r.id !== row.id);
      count = Math.max(0, count - 1);
    }
    if (section.key === to) {
      const had = rows.some((r) => r.id === row.id);
      rows = rows.filter((r) => r.id !== row.id);
      rows.splice(Math.max(0, Math.min(rows.length, index)), 0, row);
      if (!had) count += 1;
    }
    return { ...section, rows, count };
  });
}

/** Sections back as the answer's parallel lists. */
export function flattenSections(sections: readonly Section[]): { rows: DbRow[]; rowGroups: string[] } {
  const rows: DbRow[] = [];
  const rowGroups: string[] = [];
  for (const section of sections) for (const row of section.rows) { rows.push(row); rowGroups.push(section.key); }
  return { rows, rowGroups };
}

/** The date of a group "YYYY-MM-DD" / "YYYY-MM" as a local Date (labels). */
export function groupDate(key: string): Date {
  const [y, m, d] = key.split("-").map(Number);
  return new Date(y!, (m ?? 1) - 1, d ?? 1);
}

/** The first date property (a new calendar's). */
export function firstDateProp(database: Pick<DatabaseOut, "properties">): DbProperty | null {
  return database.properties.find((p) => p.type === "date") ?? database.properties.find((p) => isDateish(p.type)) ?? null;
}

export function newViewId(): string {
  return `v${Math.random().toString(36).slice(2, 10)}`;
}

// --- dates ---------------------------------------------------------------------------------------------------------

const pad = (n: number) => String(n).padStart(2, "0");

export function isoOf(date: Date): string {
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}

export function todayIso(): string {
  return isoOf(new Date());
}

function parseIso(day: string): Date {
  const [y, m, d] = day.slice(0, 10).split("-").map(Number);
  return new Date(y!, m! - 1, d!);
}

export function addDays(day: string, n: number): string {
  const date = parseIso(day);
  date.setDate(date.getDate() + n);
  return isoOf(date);
}

export function daysBetween(from: string, to: string): number {
  return Math.round((parseIso(to).getTime() - parseIso(from).getTime()) / 86_400_000);
}

/** The calendar day of a stored date or time: a date as written; a time on this device's day. */
export function dayOfValue(text: string): string {
  return text.length <= 10 ? text : isoOf(new Date(text));
}

/** [first day, last day] of a row on a date property (null: no date). */
export function spanOf(prop: DbProperty, row: DbRow): [string, string] | null {
  const value = asDate(cellValue(prop, row));
  if (!value) return null;
  const first = dayOfValue(value.start);
  const last = value.end ? dayOfValue(value.end) : first;
  return last < first ? [first, first] : [first, last];
}

/** The value moved by `days` (a drag on the calendar): start and end together, times kept. */
export function shiftDate(value: DbDateValue, days: number): DbDateValue {
  const move = (text: string) => {
    if (text.length <= 10) return addDays(text, days);
    const date = new Date(text);
    date.setDate(date.getDate() + days);
    return withOffset(date);
  };
  return { start: move(value.start), end: value.end ? move(value.end) : null, time: value.time };
}

/** A local time as ISO 8601 with this device's offset ("2026-10-07T09:30:00+09:00"). */
export function withOffset(date: Date): string {
  const offset = -date.getTimezoneOffset();
  const sign = offset >= 0 ? "+" : "-";
  const abs = Math.abs(offset);
  return `${isoOf(date)}T${pad(date.getHours())}:${pad(date.getMinutes())}:00${sign}${pad(Math.floor(abs / 60))}:${pad(abs % 60)}`;
}

/** The first and last day of a month (`month` 0-11). */
export function monthBounds(year: number, month: number): [string, string] {
  return [isoOf(new Date(year, month, 1)), isoOf(new Date(year, month + 1, 0))];
}

/** Six weeks covering the month (`month` 0-11), weeks starting on `weekStart` (0 Sunday, 1 Monday). */
export function monthGrid(year: number, month: number, weekStart = 0): string[][] {
  const first = new Date(year, month, 1);
  const back = (first.getDay() - weekStart + 7) % 7;
  const start = new Date(year, month, 1 - back);
  const weeks: string[][] = [];
  for (let w = 0; w < 6; w++) {
    const week: string[] = [];
    for (let d = 0; d < 7; d++) {
      const date = new Date(start.getFullYear(), start.getMonth(), start.getDate() + w * 7 + d);
      week.push(isoOf(date));
    }
    weeks.push(week);
  }
  return weeks;
}

export interface WeekBar {
  rowId: string;
  /** Columns 0-6 the bar covers in this week. */
  startCol: number;
  endCol: number;
  /** Which line of the week it is drawn on (0 = top). */
  lane: number;
  /** It began before this week / goes on after it (the bar's ends are drawn open). */
  fromBefore: boolean;
  goesOn: boolean;
}

/**
 * The bars of one week: each row on the days it covers, in lanes so that none overlap. Longer spans first, then by
 * start, then in the order given (the server's sort).
 */
export function layoutWeek(week: readonly string[], spans: ReadonlyArray<{ rowId: string; first: string; last: string }>): WeekBar[] {
  const weekFirst = week[0]!, weekLast = week[week.length - 1]!;
  const inWeek = spans
    .map((span, order) => ({ ...span, order }))
    .filter((s) => s.first <= weekLast && s.last >= weekFirst)
    .map((s) => {
      const startCol = s.first < weekFirst ? 0 : week.indexOf(s.first);
      const endCol = s.last > weekLast ? week.length - 1 : week.indexOf(s.last);
      return { ...s, startCol, endCol };
    })
    .sort((a, b) => (b.endCol - b.startCol) - (a.endCol - a.startCol) || a.startCol - b.startCol || a.order - b.order);
  const lanes: boolean[][] = [];
  const out: WeekBar[] = [];
  for (const s of inWeek) {
    let lane = 0;
    for (; ; lane++) {
      const used = (lanes[lane] ??= Array(week.length).fill(false));
      let free = true;
      for (let c = s.startCol; c <= s.endCol; c++) if (used[c]) free = false;
      if (free) {
        for (let c = s.startCol; c <= s.endCol; c++) used[c] = true;
        break;
      }
    }
    out.push({ rowId: s.rowId, startCol: s.startCol, endCol: s.endCol, lane, fromBefore: s.first < weekFirst, goesOn: s.last > weekLast });
  }
  return out.sort((a, b) => a.lane - b.lane || a.startCol - b.startCol);
}

/** The agenda (a narrow screen's calendar): each day of [from, to] that has rows, a row on every day it covers. */
export function agenda(spans: ReadonlyArray<{ rowId: string; first: string; last: string }>, from: string, to: string): Array<{ day: string; rowIds: string[] }> {
  const days = new Map<string, string[]>();
  for (const span of spans) {
    let day = span.first < from ? from : span.first;
    const last = span.last > to ? to : span.last;
    while (day <= last) {
      const list = days.get(day) ?? [];
      list.push(span.rowId);
      days.set(day, list);
      day = addDays(day, 1);
    }
  }
  return [...days.entries()].sort(([a], [b]) => (a < b ? -1 : 1)).map(([day, rowIds]) => ({ day, rowIds }));
}

// --- M229 (WIKI.md §34.3-10): statuses, unique IDs, rollups, files ------------------------------------------------

/** A status's three groups (未着手・進行中・完了), in order. */
export const STATUS_GROUPS: readonly DbStatusGroup[] = ["todo", "doing", "done"];
/** A group's colour (its chip on a board grouped by the groups). */
export const STATUS_COLORS: Record<DbStatusGroup, DbOption["color"]> = { todo: "gray", doing: "blue", done: "green" };

export const isStatus = (prop: Pick<DbProperty, "type" | "status">) => prop.type === "select" && !!prop.status;
export const isStatusGroupKey = (key: string): key is DbStatusGroup => (STATUS_GROUPS as readonly string[]).includes(key);

/** The group of a status's option (null: not a status's, or gone). */
export function statusGroupOf(prop: Pick<DbProperty, "options">, optionId: string): DbStatusGroup | null {
  return prop.options.find((o) => o.id === optionId)?.group ?? null;
}

/** The first option of a status's group (what a card moved into the group takes). */
export function groupFirstOption(prop: Pick<DbProperty, "options">, group: DbStatusGroup): string | null {
  return prop.options.find((o) => o.group === group)?.id ?? null;
}

/** A unique ID as it reads: 「EQ-12」, 「12」 without a prefix. */
export function uniqueIdText(prop: Pick<DbProperty, "unique_id">, value: unknown): string {
  if (typeof value !== "number") return "";
  const prefix = prop.unique_id?.prefix ?? "";
  return prefix ? `${prefix}-${Math.trunc(value)}` : String(Math.trunc(value));
}

/** A rollup cell as the server worked it out for me (null: none, e.g. a related database I cannot read). */
export function rollupOf(prop: Pick<DbProperty, "id">, row: Pick<DbRow, "computed">): DbRollupValue | null {
  const found = row.computed?.[prop.id];
  return found && !Array.isArray(found) ? found : null;
}

/** A files cell's files that are still there, in its order. */
export function filesOf(prop: Pick<DbProperty, "id">, row: Pick<DbRow, "computed">): DbFileRef[] {
  const found = row.computed?.[prop.id];
  return Array.isArray(found) ? found : [];
}

/** The functions a rollup offers for a property of this type: its calculations, then 「元の値」「一意の値」. */
export function rollupFnsFor(type: DbPropType): DbRollupFn[] {
  if (type === "relation" || type === "rollup" || type === "files") return [];
  const lists = calcsFor(type);
  return [...lists.count, ...lists.percent, ...lists.more, "show_original", "show_unique"] as DbRollupFn[];
}

/** A rollup's value as text: a count or a number in the read property's format, a percentage, a date, days, or the values
 * joined. "" when there is nothing. */
export function rollupText(prop: Pick<DbProperty, "rollup">, rolled: DbRollupValue, locale: string, days: (n: number) => string): string {
  const value = rolled.value;
  if (value === null || value === undefined) return "";
  if (Array.isArray(value)) return value.join(", ");
  switch (prop.rollup?.result) {
    case "percent":
      return new Intl.NumberFormat(locale, { style: "percent", maximumFractionDigits: 1 }).format(Number(value));
    case "date":
      return formatDate({ start: String(value), end: null, time: String(value).length > 10 }, locale);
    case "days":
      return days(Number(value));
    default: {
      const format = prop.rollup?.number_format ?? null;
      return format ? formatNumber(Number(value), format, locale) : new Intl.NumberFormat(locale, { maximumFractionDigits: 4, useGrouping: false }).format(Number(value));
    }
  }
}
