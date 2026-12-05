/**
 * M221 (WIKI.md §34.3-2): how a database view asks the server — the filter with its groups and relative dates (Notion's
 * 「フィルターグループ」 and 「今日」「今週」…), the search in the view (🔍, not saved) and the columns' calculations (the
 * row under a table and under each of its groups). The server filters, searches and calculates; this only edits the
 * view's draft and shows the answer.
 */
import { ChevronDown, ListFilter, Plus, Search, X } from "lucide-react";
import { type ReactNode, useEffect, useRef, useState } from "react";

import type { DbAggregate, DbCalcFn, DbFilterCondition, DbFilterOp, DbFilterSubGroup, DbProperty, DbRelativeDate, DbRowRef, DbViewIn } from "../api/types";
import { getLocale, intlLocale, t, type MessageKey } from "../i18n";
import { type DbCtx, propName } from "./DbCells";
import { Button, cn, Menu, MenuContent, MenuLabel, MenuRadioGroup, MenuRadioItem, MenuSeparator, MenuTrigger, PopoverContent, PopoverRoot, PopoverTrigger } from "./primitives";
import {
  aggregateText,
  calcsOf,
  familyOf,
  filterSize,
  isDateish,
  isRelativeDate,
  isRestrictedValue,
  MAX_CONDITIONS,
  MAX_FILTER_GROUPS,
  newCondition,
  opNeedsValue,
  opsOf,
  STATUS_GROUPS,
  RELATIVE_DATES,
  relativeTakesDays,
  todayIso,
} from "./wikiDb";

export const selectClass = "h-8 rounded-md border border-line bg-canvas px-1.5 text-sm";

/** A toolbar button that opens its popover (「並べ替え」「絞り込み」…), highlighted with its count when it does something. */
export function ToolButton({ icon, label, count }: { icon: ReactNode; label: string; count?: number }) {
  return (
    <PopoverTrigger asChild>
      <button type="button" title={label} className={cn("inline-flex h-7 shrink-0 items-center gap-1 whitespace-nowrap rounded-md px-2 text-xs font-medium hover:bg-ink/6", count ? "text-accent" : "text-ink")}>
        {icon}
        <span className="max-md:sr-only @max-[640px]/db:sr-only">{label}</span>
        {count ? <span className="tabular-nums">{count}</span> : null}
      </button>
    </PopoverTrigger>
  );
}

// --- the filter ----------------------------------------------------------------------------------------------------

type Filter = NonNullable<DbViewIn["filter"]>;
type Combinator = "and" | "or";

function CombinatorSelect({ value, onChange }: { value: Combinator; onChange: (next: Combinator) => void }) {
  return (
    <select aria-label={t("docs.db.match")} className={selectClass} value={value} onChange={(event) => onChange(event.target.value as Combinator)}>
      <option value="and">{t("docs.db.matchAll")}</option>
      <option value="or">{t("docs.db.matchAny")}</option>
    </select>
  );
}

/** 「絞り込み」: conditions, and groups of conditions inside (one level, as Notion's), each with 「すべて / どれか」. At most
 * 20 conditions in all. A date takes a day or a day counted from today (「今日」「今週」「過去 7 日」…). */
export function FilterButton({ ctx, draft, onChange }: { ctx: DbCtx; draft: DbViewIn; onChange: (filter: Filter) => void }) {
  const filter: Filter = {
    combinator: draft.filter?.combinator ?? "and",
    conditions: draft.filter?.conditions ?? [],
    groups: draft.filter?.groups ?? [],
  };
  const conditions = filter.conditions as DbFilterCondition[];
  const groups = (filter.groups ?? []) as DbFilterSubGroup[];
  const size = filterSize(filter);
  const full = size >= MAX_CONDITIONS;
  const props = ctx.database.properties;
  const set = (next: Partial<Filter>) => onChange({ ...filter, ...next });
  const setGroup = (index: number, next: DbFilterSubGroup | null) =>
    set({ groups: next ? groups.map((g, i) => (i === index ? next : g)) : groups.filter((_, i) => i !== index) });
  const fresh = () => newCondition(props[0]!) as DbFilterCondition;
  return (
    <PopoverRoot>
      <ToolButton icon={<ListFilter size={13} />} label={t("docs.db.filter")} count={size} />
      <PopoverContent align="end" className="w-[520px] max-w-[94vw] p-2" data-filter-panel>
        {size === 0 && groups.length === 0 && <p className="px-1 py-1 text-xs text-muted">{t("docs.db.noFilter")}</p>}
        {conditions.length + groups.length > 1 && (
          <label className="mb-1 flex items-center gap-2 px-1 text-xs text-muted">
            {t("docs.db.match")}
            <CombinatorSelect value={filter.combinator ?? "and"} onChange={(combinator) => set({ combinator })} />
          </label>
        )}
        <ConditionList ctx={ctx} conditions={conditions} onChange={(next) => set({ conditions: next })} />
        {groups.map((group, index) => {
          const inner = (group.conditions ?? []) as DbFilterCondition[];
          return (
            <div key={index} className="mt-2 rounded-lg border border-line p-2" data-filter-group={index}>
              <div className="mb-1 flex items-center gap-2 text-xs text-muted">
                <span className="font-semibold">{t("docs.db.filterGroup")}</span>
                {inner.length > 1 && <CombinatorSelect value={group.combinator ?? "and"} onChange={(combinator) => setGroup(index, { ...group, combinator })} />}
                <button type="button" aria-label={t("docs.db.removeFilterGroup")} title={t("docs.db.removeFilterGroup")} className="ml-auto text-muted hover:text-ink" onClick={() => setGroup(index, null)}><X size={14} /></button>
              </div>
              <ConditionList ctx={ctx} conditions={inner} onChange={(next) => setGroup(index, { ...group, conditions: next })} />
              <Button size="sm" variant="ghost" className="mt-1" disabled={full} onClick={() => setGroup(index, { ...group, conditions: [...inner, fresh()] })}><Plus size={13} /> {t("docs.db.addFilter")}</Button>
            </div>
          );
        })}
        <div className="mt-1 flex flex-wrap items-center gap-1">
          <Button size="sm" variant="ghost" disabled={full} onClick={() => set({ conditions: [...conditions, fresh()] })}><Plus size={13} /> {t("docs.db.addFilter")}</Button>
          <Button size="sm" variant="ghost" disabled={full || groups.length >= MAX_FILTER_GROUPS} onClick={() => set({ groups: [...groups, { combinator: "or", conditions: [fresh()] }] })}><Plus size={13} /> {t("docs.db.addFilterGroup")}</Button>
          {full && <span className="ml-auto text-xs text-muted">{t("docs.db.filterLimit", { count: MAX_CONDITIONS })}</span>}
        </div>
      </PopoverContent>
    </PopoverRoot>
  );
}

function ConditionList({ ctx, conditions, onChange }: { ctx: DbCtx; conditions: DbFilterCondition[]; onChange: (next: DbFilterCondition[]) => void }) {
  const props = ctx.database.properties;
  return (
    <ul className="space-y-1">
      {conditions.map((condition, index) => {
        const prop = props.find((p) => p.id === condition.prop_id);
        if (!prop) return null;
        const replace = (next: DbFilterCondition) => onChange(conditions.map((c, i) => (i === index ? next : c)));
        return (
          <li key={index} className="flex flex-wrap items-center gap-1" data-filter-condition>
            <select aria-label={t("docs.db.filterProp")} className={cn(selectClass, "w-32")} value={prop.id} onChange={(event) => { const p = props.find((x) => x.id === event.target.value); if (p) replace(newCondition(p) as DbFilterCondition); }}>
              {props.map((p) => <option key={p.id} value={p.id}>{propName(p)}</option>)}
            </select>
            <select aria-label={t("docs.db.filterOp")} className={cn(selectClass, "w-32")} value={condition.op} onChange={(event) => replace(withOp(prop, condition, event.target.value as DbFilterOp))}>
              {opsOf(prop).map((op) => <option key={op} value={op}>{t(`docs.db.op.${op}` as MessageKey)}</option>)}
            </select>
            {opNeedsValue(condition.op) && <FilterValue ctx={ctx} prop={prop} condition={condition} onChange={(value) => replace({ ...condition, value })} />}
            <button type="button" aria-label={t("docs.db.remove")} className="ml-auto text-muted hover:text-ink" onClick={() => onChange(conditions.filter((_, i) => i !== index))}><X size={14} /></button>
          </li>
        );
      })}
    </ul>
  );
}

/** A date condition moving to or from 「期間」 takes a value of its new kind (a range, or 「今日」). */
function withOp(prop: DbProperty, condition: DbFilterCondition, op: DbFilterOp): DbFilterCondition {
  // M229: a status's 「グループが」 takes a group; its other operators an option.
  const groupOp = (o: DbFilterOp) => o === "group_is" || o === "group_is_not";
  if (groupOp(op) !== groupOp(condition.op)) return { ...condition, op, value: groupOp(op) ? "todo" : prop.options[0]?.id ?? "" };
  if (familyOf(prop) !== "date" || (op === "between") === (condition.op === "between")) return { ...condition, op };
  if (op === "between") return { ...condition, op, value: { start: todayIso(), end: todayIso() } };
  return { ...condition, op, value: { relative: "today" } satisfies DbRelativeDate };
}

function FilterValue({ ctx, prop, condition, onChange }: { ctx: DbCtx; prop: DbProperty; condition: DbFilterCondition; onChange: (value: unknown) => void }) {
  const value = condition.value as unknown;
  const cls = cn(selectClass, "min-w-0 flex-1");
  if (condition.op === "group_is" || condition.op === "group_is_not") {
    return (
      <select aria-label={t("docs.db.filterValue")} className={cls} value={String(value ?? "todo")} onChange={(event) => onChange(event.target.value)}>
        {STATUS_GROUPS.map((g) => <option key={g} value={g}>{t(`docs.db.status.${g}` as MessageKey)}</option>)}
      </select>
    );
  }
  // M229: a unique ID as a number, a rollup as what it reads as.
  const fam = familyOf(prop);
  const kind = prop.type === "unique_id" || (prop.type === "rollup" && fam === "number") ? "number" : prop.type === "rollup" ? (fam === "date" ? "date" : "text") : prop.type;
  switch (kind) {
    case "number":
      return <input type="number" aria-label={t("docs.db.filterValue")} className={cls} value={typeof value === "number" ? value : ""} onChange={(event) => onChange(event.target.value === "" ? "" : Number(event.target.value))} />;
    case "checkbox":
      return (
        <select aria-label={t("docs.db.filterValue")} className={cls} value={value ? "1" : "0"} onChange={(event) => onChange(event.target.value === "1")}>
          <option value="1">{t("docs.db.checked")}</option>
          <option value="0">{t("docs.db.unchecked")}</option>
        </select>
      );
    case "select":
    case "multi_select":
      return (
        <select aria-label={t("docs.db.filterValue")} className={cls} value={String(value ?? "")} onChange={(event) => onChange(event.target.value)}>
          {prop.options.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
        </select>
      );
    case "person":
    case "created_by":
    case "updated_by":
      return (
        <select aria-label={t("docs.db.filterValue")} className={cls} value={String(value ?? "me")} onChange={(event) => onChange(event.target.value)}>
          <option value="me">{t("docs.db.me")}</option>
          {[...ctx.controller.store.users.values()].filter((u) => u.role !== "bot").map((u) => <option key={u.id} value={u.id}>{u.display_name}</option>)}
        </select>
      );
    case "relation":
      return <RelationFilterValue ctx={ctx} prop={prop} value={String(value ?? "")} onChange={onChange} />;
    case "date":
    case "created_time":
    case "updated_time":
      if (condition.op === "between") {
        const range = (value && typeof value === "object" && !isRelativeDate(value) ? value : { start: todayIso(), end: todayIso() }) as { start: unknown; end: unknown };
        return (
          <span className="flex min-w-0 flex-1 flex-wrap items-center gap-1">
            <DateFilterValue value={range.start} label={t("docs.db.startDate")} onChange={(start) => onChange({ ...range, start })} />
            <span aria-hidden className="text-muted">→</span>
            <DateFilterValue value={range.end} label={t("docs.db.endDate")} onChange={(end) => onChange({ ...range, end })} />
          </span>
        );
      }
      return <DateFilterValue value={value} label={t("docs.db.filterValue")} onChange={onChange} />;
    default:
      return <input type="text" aria-label={t("docs.db.filterValue")} className={cls} value={typeof value === "string" ? value : ""} onChange={(event) => onChange(event.target.value)} />;
  }
}

const EXACT = "exact";

/** A day, or a day counted from today: 「日付を指定」 shows a date field; 「過去 n 日」「今後 n 日」 a number of days. The server
 * works a relative date out at every query (a saved view keeps it as it is). */
export function DateFilterValue({ value, label, onChange }: { value: unknown; label: string; onChange: (value: unknown) => void }) {
  const relative = isRelativeDate(value) ? value : null;
  const kind = relative?.relative ?? EXACT;
  return (
    <span className="flex min-w-0 flex-1 items-center gap-1" data-date-value>
      <select aria-label={t("docs.db.dateKind", { label })} className={cn(selectClass, "min-w-0 flex-1")} value={kind}
        onChange={(event) => {
          const next = event.target.value;
          if (next === EXACT) onChange(typeof value === "string" && value ? value : todayIso());
          else onChange(relativeTakesDays(next as DbRelativeDate["relative"]) ? { relative: next, n: relative?.n ?? 7 } : { relative: next });
        }}
      >
        <option value={EXACT}>{t("docs.db.rel.exact")}</option>
        {RELATIVE_DATES.map((r) => <option key={r} value={r}>{t(`docs.db.rel.${r}` as MessageKey)}</option>)}
      </select>
      {kind === EXACT && <input type="date" aria-label={label} className={cn(selectClass, "min-w-0 flex-1")} value={typeof value === "string" ? value : ""} onChange={(event) => onChange(event.target.value)} />}
      {relative && relativeTakesDays(relative.relative) && (
        <>
          <input type="number" min={1} max={365} aria-label={t("docs.db.rel.days")} className={cn(selectClass, "w-16")} value={relative.n ?? ""}
            onChange={(event) => onChange({ relative: relative.relative, n: event.target.value === "" ? undefined : Math.round(Number(event.target.value)) })}
          />
          <span className="text-xs text-muted">{t("docs.db.rel.daysUnit")}</span>
        </>
      )}
    </span>
  );
}

function RelationFilterValue({ ctx, prop, value, onChange }: { ctx: DbCtx; prop: DbProperty; value: string; onChange: (value: unknown) => void }) {
  const [options, setOptions] = useState<DbRowRef[]>([]);
  useEffect(() => {
    let live = true;
    ctx.controller.api?.wikiRelationCandidates(ctx.database.page_id, prop.id, "", 50).then((rows) => { if (live) setOptions(rows); }, () => {});
    return () => { live = false; };
  }, [ctx.controller, ctx.database.page_id, prop.id]);
  return (
    <select aria-label={t("docs.db.filterValue")} className={cn(selectClass, "min-w-0 flex-1")} value={value} onChange={(event) => onChange(event.target.value)}>
      <option value="">—</option>
      {isRestrictedValue(value) && <option value={value}>{t("docs.db.hiddenRows")}</option>}
      {options.map((o) => <option key={o.id} value={o.id}>{o.title || t("docs.untitled")}</option>)}
    </select>
  );
}

// --- the search in the view ----------------------------------------------------------------------------------------

export const SEARCH_DELAY_MS = 250;

/** 🔍 in the view's bar: opens a field whose words the server looks for in the rows' titles and text values (all of
 * them, any case or width). Not saved with the view; Esc clears it. `onSearch` is called once typing pauses. */
export function SearchBox({ value, onSearch }: { value: string; onSearch: (q: string) => void }) {
  const [open, setOpen] = useState(value !== "");
  const [text, setText] = useState(value);
  const input = useRef<HTMLInputElement>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => () => { if (timer.current) clearTimeout(timer.current); }, []);
  const change = (next: string) => {
    setText(next);
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => { timer.current = null; onSearch(next.trim()); }, SEARCH_DELAY_MS);
  };
  const clear = () => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
    setText("");
    onSearch("");
    setOpen(false);
  };
  if (!open) {
    return (
      <button type="button" aria-label={t("docs.db.search")} title={t("docs.db.search")} className="inline-flex h-7 w-7 items-center justify-center rounded-md text-ink hover:bg-ink/6"
        onClick={() => { setOpen(true); setTimeout(() => input.current?.focus(), 0); }}
      >
        <Search size={14} />
      </button>
    );
  }
  return (
    <span className="inline-flex h-7 items-center gap-1 rounded-md border border-line bg-canvas px-1.5" data-view-search>
      <Search size={13} className={text ? "text-accent" : "text-muted"} aria-hidden="true" />
      <input ref={input} type="search" aria-label={t("docs.db.search")} placeholder={t("docs.db.searchPlaceholder")} maxLength={200}
        className="w-32 bg-transparent text-sm outline-none placeholder:text-muted [&::-webkit-search-cancel-button]:hidden"
        value={text}
        onChange={(event) => change(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Escape") {
            event.preventDefault();
            event.stopPropagation();
            clear();
          }
        }}
        onBlur={() => { if (!text) setOpen(false); }}
      />
      {text && <button type="button" aria-label={t("docs.db.clearSearch")} title={t("docs.db.clearSearch")} className="text-muted hover:text-ink" onMouseDown={(event) => event.preventDefault()} onClick={clear}><X size={13} /></button>}
    </span>
  );
}

// --- the calculations ----------------------------------------------------------------------------------------------

/** A calculation's words: 「合計」 in a menu, its short label beside the value. */
export const calcName = (fn: DbCalcFn) => t(`docs.db.calc.${fn}` as MessageKey);
const calcShort = (fn: DbCalcFn) => t(`docs.db.calcShort.${fn}` as MessageKey);

/** A column's calculation under the table (or a group): its label and value, or 「計算」 on hover. A click picks one for the
 * view's draft (「ビューを保存」 keeps it); the server computes it over every row that matches (the group's rows). */
export function CalcCell({ prop, fn, aggregate, onChange }: { prop: DbProperty; fn: DbCalcFn | null; aggregate: DbAggregate | null | undefined; onChange: (fn: DbCalcFn | null) => void }) {
  const lists = calcsOf(prop);
  const locale = intlLocale(getLocale());
  const shown = fn && aggregate && aggregate.fn === fn ? aggregate : null;
  const name = propName(prop);
  return (
    <Menu>
      <MenuTrigger asChild>
        <button type="button" aria-label={t("docs.db.calcOf", { name })} data-calc={prop.id}
          className={cn("flex h-8 w-full items-center justify-end gap-1.5 px-2 text-xs hover:bg-ink/4", fn ? "text-ink" : "text-transparent hover:text-muted focus-visible:text-muted group-hover/calc:text-muted")}
        >
          {fn ? (
            <>
              <span className="truncate text-[11px] text-muted">{calcShort(fn)}</span>
              <span className="truncate tabular-nums" data-calc-value>{shown ? aggregateText(prop, shown, locale, (n) => t("docs.db.calcDays", { count: n })) : "…"}</span>
            </>
          ) : (
            <>
              {t("docs.db.calculate")}
              <ChevronDown size={12} aria-hidden="true" />
            </>
          )}
        </button>
      </MenuTrigger>
      <MenuContent align="end" className="max-h-[70vh] overflow-y-auto">
        <MenuRadioGroup value={fn ?? ""} onValueChange={(next) => onChange(next ? (next as DbCalcFn) : null)}>
          <MenuRadioItem value="">{t("docs.db.calc.none")}</MenuRadioItem>
          <MenuSeparator />
          <MenuLabel>{t("docs.db.calcGroup.count")}</MenuLabel>
          {lists.count.map((f) => <MenuRadioItem key={f} value={f}>{calcName(f)}</MenuRadioItem>)}
          <MenuLabel>{t("docs.db.calcGroup.percent")}</MenuLabel>
          {lists.percent.map((f) => <MenuRadioItem key={f} value={f}>{calcName(f)}</MenuRadioItem>)}
          {lists.more.length > 0 && (
            <>
              <MenuLabel>{t(familyOf(prop) === "number" ? "docs.db.calcGroup.number" : "docs.db.calcGroup.date")}</MenuLabel>
              {lists.more.map((f) => <MenuRadioItem key={f} value={f}>{calcName(f)}</MenuRadioItem>)}
            </>
          )}
        </MenuRadioGroup>
      </MenuContent>
    </Menu>
  );
}
