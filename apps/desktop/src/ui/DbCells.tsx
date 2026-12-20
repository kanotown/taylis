/**
 * M123 (WIKI.md §5): a database's cells — how each type shows, the editors (text, number, URL, select and multi-select
 * with new options for editors (M144), dates with an end and a time, people, the relation picker that searches only rows I
 * can read), the property icons, and the dialog that adds, renames, retypes or deletes a property.
 *
 * A relation cell shows the linked rows I can read; links to rows I cannot read are one 「アクセスできないページ」
 * (never a title or a count) and stay when I change the cell (the server keeps them).
 */
import { ArrowUpRight, Calendar, CaseSensitive, Check, CircleChevronDown, CircleDashed, Clock, Fingerprint, Hash, Link2, Loader2, Lock, Paperclip, Plus, Sigma, SquareCheck, Tags, Trash2, Type, Upload, User, UserPen, X } from "lucide-react";
import { type ReactNode, useCallback, useEffect, useMemo, useRef, useState } from "react";

import type { AttachmentOut, DatabaseOut, DbDateValue, DbFileRef, DbOption, DbProperty, DbPropType, DbRollupFn, DbRow, DbRowRef, DbSchemaOp, DbStatusGroup } from "../api/types";
import type { AppController } from "../state/app";
import { getLocale, intlLocale, t, type MessageKey } from "../i18n";
import { isImeKeyEvent, isPlainEnter } from "./ime";
import { Avatar } from "./Avatar";
import { PageIcon } from "./PageIcon";
import { openInternalLink } from "./TopicText";
import { openExternalLink } from "../platform/external";
import { Button, cn, Field, Input, Modal } from "./primitives";
import {
  asDate,
  cellValue,
  COLOR_NAMES,
  filesOf,
  formatDate,
  formatNumber,
  isStatus,
  kindOf,
  NEW_TYPES,
  type NewType,
  OPTION_COLORS,
  type PropKind,
  rollupFnsFor,
  rollupOf,
  rollupText,
  STATUS_COLORS,
  STATUS_GROUPS,
  todayIso,
  uniqueIdText,
  withOffset,
} from "./wikiDb";

/** What the cells of one database need. */
export interface DbCtx {
  controller: AppController;
  database: DatabaseOut;
  refs: ReadonlyMap<string, DbRowRef>;
  canEdit: boolean;
  /** M144: add / rename / reorder properties, add options, views (edit). */
  canShape: boolean;
  /** M144: delete a property or an option, change a type, a two-way relation (full). */
  canDestroy: boolean;
  /** Write one cell (the last write wins on the server). */
  setCell(row: DbRow, propId: string, value: unknown): Promise<void>;
  /** A schema change on the database's current version (null: refused, the error shown). */
  changeSchema(ops: DbSchemaOp[]): Promise<DatabaseOut | null>;
  openRow(rowId: string): void;
  /** M145: a row template's cells: a date may be 「今日」 and a person 「自分」 (put in when a row is made from it). */
  template?: boolean;
}

/** M145 (WIKI.md §22.3): a row template's dynamic values. */
export const TODAY = "@today";
export const ME = "@me";
const isToday = (value: unknown) => typeof value === "object" && value !== null && (value as { start?: unknown }).start === TODAY;

const TYPE_ICONS: Record<PropKind, typeof Type> = {
  title: CaseSensitive,
  text: Type,
  number: Hash,
  select: CircleChevronDown,
  multi_select: Tags,
  date: Calendar,
  person: User,
  checkbox: SquareCheck,
  url: Link2,
  relation: ArrowUpRight,
  created_time: Clock,
  updated_time: Clock,
  created_by: UserPen,
  updated_by: UserPen,
  // M229
  status: CircleDashed,
  rollup: Sigma,
  unique_id: Fingerprint,
  files: Paperclip,
};

/** A property's icon by its type (`status`: a select that is a status). */
export function PropIcon({ type, status = false, size = 13, className }: { type: DbPropType; status?: boolean | null; size?: number; className?: string }) {
  const Icon = TYPE_ICONS[type === "select" && status ? "status" : type] ?? Type;
  return <Icon size={size} className={cn("shrink-0 text-muted", className)} aria-hidden="true" />;
}

export function typeLabel(type: PropKind): string {
  return t(`docs.db.type.${type}` as MessageKey);
}

/** A property's name, or the clients' word for an unnamed title (「名前」). */
export function propName(prop: DbProperty): string {
  if (prop.name) return prop.name;
  return prop.type === "title" ? t("docs.db.titleProp") : typeLabel(kindOf(prop));
}

export function OptionChip({ option }: { option: DbOption }) {
  // M229: a status's option shows its group's ring (empty, half, full: 未着手・進行中・完了).
  return (
    <span className={cn("inline-flex max-w-full items-center gap-1 truncate rounded px-1.5 py-px text-xs", OPTION_COLORS[option.color] ?? OPTION_COLORS.gray)} data-status-group={option.group ?? undefined}>
      {option.group && <StatusDot group={option.group} />}
      <span className="truncate">{option.name}</span>
    </span>
  );
}

/** M229: a status group's mark: an empty ring (未着手), a half (進行中), a full one (完了). */
export function StatusDot({ group }: { group: DbStatusGroup }) {
  return (
    <svg width="9" height="9" viewBox="0 0 10 10" aria-hidden="true" className="shrink-0 opacity-70">
      <circle cx="5" cy="5" r="4" fill="none" stroke="currentColor" strokeWidth="1.5" strokeDasharray={group === "todo" ? "2 1.5" : undefined} />
      {group === "doing" && <path d="M5 1.5 A3.5 3.5 0 0 1 5 8.5 Z" fill="currentColor" />}
      {group === "done" && <circle cx="5" cy="5" r="3" fill="currentColor" />}
    </svg>
  );
}

/** M229: a status group as a chip (a board or a table grouped by the groups). */
export function StatusGroupChip({ group }: { group: DbStatusGroup }) {
  return <OptionChip option={{ id: group, name: t(`docs.db.status.${group}` as MessageKey), color: STATUS_COLORS[group], group }} />;
}

/** M229: a file of a files cell as the attachment the downloads take. */
function asAttachment(file: DbFileRef): AttachmentOut {
  return {
    ...file,
    width: file.width ?? null,
    height: file.height ?? null,
    has_thumbnail: !!file.has_thumbnail,
    has_poster: false,
    duration_ms: null,
    status: "attached",
    created_at: "",
  } as AttachmentOut;
}

/** M229: a file's chip: its name; a click downloads it (it is the row page's, read with the row). */
export function FileChip({ controller, file, onRemove }: { controller: AppController; file: DbFileRef; onRemove?: () => void }) {
  return (
    <span className="inline-flex max-w-full items-center gap-1 rounded border border-line bg-panel px-1.5 py-px text-xs" data-file-chip={file.id}>
      <button type="button" title={t("docs.db.downloadFile", { name: file.filename })} className="flex min-w-0 items-center gap-1 hover:underline"
        onClick={(event) => { event.stopPropagation(); void controller.downloadAttachment(asAttachment(file)); }}
      >
        <Paperclip size={11} className="shrink-0 text-muted" aria-hidden="true" />
        <span className="truncate">{file.filename}</span>
      </button>
      {onRemove && (
        <button type="button" aria-label={t("docs.db.removeFile", { name: file.filename })} className="text-muted hover:text-ink" onClick={(event) => { event.stopPropagation(); onRemove(); }}>
          <X size={11} />
        </button>
      )}
    </span>
  );
}

function userName(controller: AppController, id: string): string {
  return controller.store.users.get(id)?.display_name ?? t("common.member");
}

/** The rows I cannot read in a relation cell: one chip, nothing about them. */
export function HiddenRows() {
  return (
    <span className="inline-flex items-center gap-1 rounded bg-panel-2 px-1.5 py-px text-xs text-muted" data-hidden-rows title={t("docs.db.hiddenRowsHint")}>
      <Lock size={11} /> {t("docs.db.hiddenRows")}
    </span>
  );
}

export function RowChip({ ctx, rowId, onRemove }: { ctx: Pick<DbCtx, "controller" | "refs" | "openRow">; rowId: string; onRemove?: () => void }) {
  const ref = ctx.refs.get(rowId);
  return (
    <span className="inline-flex max-w-full items-center gap-1 rounded bg-panel-2 px-1.5 py-px text-xs">
      <button type="button" className="flex min-w-0 items-center gap-1 hover:underline" onClick={(event) => { event.stopPropagation(); ctx.openRow(rowId); }}>
        <PageIcon controller={ctx.controller} icon={ref?.icon ?? null} size={11} />
        <span className="truncate">{ref?.title || t("docs.untitled")}</span>
      </button>
      {onRemove && (
        <button type="button" aria-label={t("docs.db.remove")} className="text-muted hover:text-ink" onClick={(event) => { event.stopPropagation(); onRemove(); }}>
          <X size={11} />
        </button>
      )}
    </span>
  );
}

/** A cell as it reads (the table, the row page, the calendar's details). */
export function CellDisplay({ ctx, prop, row, wrap = false }: { ctx: Pick<DbCtx, "controller" | "refs" | "openRow">; prop: DbProperty; row: DbRow; wrap?: boolean }) {
  const value = cellValue(prop, row);
  const locale = intlLocale(getLocale());
  const empty = <span className="text-muted/50" />;
  switch (prop.type) {
    case "title":
      return <span className={cn("font-medium", !wrap && "truncate")}>{row.title || <span className="text-muted">{t("docs.untitled")}</span>}</span>;
    case "text":
      return value ? <span className={cn(wrap ? "whitespace-pre-wrap break-words" : "truncate")}>{String(value)}</span> : empty;
    case "number":
      return value === null ? empty : <span className={cn("truncate tabular-nums", !wrap && "block w-full text-right")}>{formatNumber(Number(value), prop.number_format, locale)}</span>;
    case "select": {
      const option = prop.options.find((o) => o.id === value);
      return option ? <OptionChip option={option} /> : empty;
    }
    case "multi_select":
      return (
        <span className={cn("flex gap-1", wrap ? "flex-wrap" : "overflow-hidden")}>
          {((value as string[] | null) ?? []).map((id) => prop.options.find((o) => o.id === id)).filter((o): o is DbOption => !!o).map((o) => <OptionChip key={o.id} option={o} />)}
        </span>
      );
    case "date":
    case "created_time":
    case "updated_time": {
      if (isToday(value)) return <span className="truncate rounded bg-accent-soft px-1.5 text-xs text-accent" data-dynamic="today">{t("docs.tpl.today")}</span>;
      const date = asDate(value);
      return date ? <span className="truncate tabular-nums">{formatDate(date, locale)}</span> : empty;
    }
    case "person":
    case "created_by":
    case "updated_by":
      return (
        <span className={cn("flex items-center gap-1.5", wrap ? "flex-wrap" : "overflow-hidden")}>
          {((value as string[] | null) ?? []).map((id) => id === ME ? (
            <span key={id} className="truncate rounded bg-accent-soft px-1.5 text-xs text-accent" data-dynamic="me">{t("docs.tpl.me")}</span>
          ) : (
            <span key={id} className="inline-flex min-w-0 items-center gap-1">
              <Avatar id={id} name={userName(ctx.controller, id)} size={16} />
              <span className="truncate text-sm">{userName(ctx.controller, id)}</span>
            </span>
          ))}
        </span>
      );
    case "checkbox":
      return (
        <span className={cn("inline-flex h-4 w-4 items-center justify-center rounded border", value ? "border-accent bg-accent-solid text-white" : "border-line")} aria-label={value ? t("docs.db.checked") : t("docs.db.unchecked")}>
          {value ? <Check size={12} /> : null}
        </span>
      );
    case "url":
      return value ? (
        // M239: a long address wraps in a row's properties and ellipsises in a cell (an inline <a> ignored `truncate`).
        // 2026-12-20: a link on this server (a message's 「投稿」 that the AI's paper job writes, a page, a canvas…) opens in
        // the app; any other in the browser (the Tauri webview ignored `target="_blank"`, so the click did nothing there).
        <a
          href={String(value)}
          target="_blank"
          rel="noreferrer"
          title={String(value)}
          className={cn("text-accent hover:underline", wrap ? "[overflow-wrap:anywhere]" : "block truncate")}
          onClick={(event) => {
            event.stopPropagation();
            if (openInternalLink(ctx.controller, ctx.controller.api?.baseUrl, String(value))) {
              event.preventDefault();
              return;
            }
            openExternalLink(event, String(value));
          }}
        >
          {String(value)}
        </a>
      ) : empty;
    case "relation": {
      const ids = (value as string[]) ?? [];
      const hidden = row.hidden_relations.includes(prop.id);
      return (
        <span className={cn("flex gap-1", wrap ? "flex-wrap" : "overflow-hidden")}>
          {ids.map((id) => <RowChip key={id} ctx={ctx} rowId={id} />)}
          {hidden && <HiddenRows />}
        </span>
      );
    }
    // M229 (WIKI.md §34.3-10)
    case "unique_id":
      return typeof value === "number" ? <span className="truncate tabular-nums text-muted" data-unique-id>{uniqueIdText(prop, value)}</span> : empty;
    case "files": {
      const files = filesOf(prop, row);
      return files.length ? (
        <span className={cn("flex gap-1", wrap ? "flex-wrap" : "overflow-hidden")}>
          {files.map((file) => <FileChip key={file.id} controller={ctx.controller} file={file} />)}
        </span>
      ) : empty;
    }
    case "rollup": {
      const rolled = rollupOf(prop, row);
      if (!rolled) return empty;
      const partial = rolled.partial ? <span className="text-muted" title={t("docs.db.rollupPartial")} data-rollup-partial><Lock size={11} /></span> : null;
      if (Array.isArray(rolled.value)) {
        return (
          <span className={cn("flex items-center gap-1", wrap ? "flex-wrap" : "overflow-hidden")} data-rollup={prop.id}>
            {rolled.value.map((text, index) => <span key={index} className="max-w-full truncate rounded bg-panel-2 px-1.5 py-px text-xs">{text}</span>)}
            {partial}
          </span>
        );
      }
      const text = rollupText(prop, rolled, locale, (n) => t("docs.db.calcDays", { count: n }));
      const numeric = prop.rollup?.result !== "date";
      return (
        <span className={cn("flex items-center gap-1", numeric && !wrap && "w-full justify-end")} data-rollup={prop.id}>
          {partial}
          <span className={cn("truncate", numeric && "tabular-nums")}>{text}</span>
        </span>
      );
    }
  }
  return empty;
}

// --- editors -------------------------------------------------------------------------------------------------------

/**
 * The editor of one cell (in a popover or the row page). `onDone` closes it. `seed`: what was typed on the table's
 * selected cell to start editing (added after a text's value; the option search's first words). `commitRef`: the table
 * sets it to end a text edit at once (a click outside commits; the blur that may follow saves nothing more).
 */
export function CellEditor({ ctx, prop, row, onDone, seed = "", commitRef }: { ctx: DbCtx; prop: DbProperty; row: DbRow; onDone: () => void; seed?: string; commitRef?: { current: (() => void) | null } }) {
  const value = cellValue(prop, row);
  const set = (next: unknown, close = true) => {
    void ctx.setCell(row, prop.id, next);
    if (close) onDone();
  };
  switch (prop.type) {
    case "title":
    case "text":
    case "url":
      return <TextEditor initial={(value as string | null) ?? ""} seed={seed} kind={prop.type} commitRef={commitRef} onCommit={(text) => set(prop.type === "title" ? text : text.trim() === "" ? null : text)} onCancel={onDone} />;
    case "number":
      return <TextEditor initial={value === null ? "" : String(value)} seed={/^[0-9.-]$/.test(seed) ? seed : ""} kind="number" commitRef={commitRef} onCommit={(text) => set(text.trim() === "" ? null : Number(text))} onCancel={onDone} />;
    case "select":
    case "multi_select":
      return <OptionEditor ctx={ctx} prop={prop} value={value} seed={seed} onSet={(next) => set(next, prop.type === "select")} />;
    case "date":
      return <DateEditor value={isToday(value) ? null : asDate(value)} onSet={(next) => set(next, false)} onDone={onDone} onToday={ctx.template ? () => set({ start: TODAY, end: null, time: false }) : null} />;
    case "person":
      return <PersonEditor ctx={ctx} value={(value as string[] | null) ?? []} onSet={(next) => set(next.length ? next : null, false)} />;
    case "relation":
      return <RelationPicker ctx={ctx} prop={prop} row={row} />;
    case "files": // M229
      return <FilesEditor ctx={ctx} prop={prop} row={row} />;
    case "checkbox":
      return null; // toggled where it shows
    default:
      return <p className="p-2 text-xs text-muted">{t("docs.db.computed")}</p>;
  }
}

function TextEditor({ initial, seed = "", kind, commitRef, onCommit, onCancel }: { initial: string; seed?: string; kind: "title" | "text" | "url" | "number"; commitRef?: { current: (() => void) | null }; onCommit: (text: string) => void; onCancel: () => void }) {
  const [text, setText] = useState(initial + seed);
  // Enter, Esc, a click outside (commitRef) and the blur after it may all arrive: the first one ends the edit.
  const done = useRef(false);
  const commit = () => {
    if (done.current) return;
    done.current = true;
    if (text !== initial) onCommit(text);
    else onCancel();
  };
  if (commitRef) commitRef.current = commit;
  // The caret after the text (typing on a selected cell goes on after its value).
  // (Once, when it appears: a new callback each render would move the caret back to the end on every key.)
  const caretAtEnd = useCallback((node: HTMLInputElement | null) => {
    if (!node || node.type === "number") return;
    try {
      node.setSelectionRange(node.value.length, node.value.length);
    } catch {
      /* not a text field */
    }
  }, []);
  return (
    <div className="p-1.5">
      <Input
        ref={caretAtEnd}
        autoFocus
        aria-label={t("docs.db.editCell")}
        type={kind === "number" ? "number" : kind === "url" ? "url" : "text"}
        inputMode={kind === "number" ? "decimal" : undefined}
        value={text}
        maxLength={kind === "title" ? 200 : 2000}
        onChange={(event) => setText(event.target.value)}
        onBlur={commit}
        onKeyDown={(event) => {
          if (isPlainEnter(event)) {
            event.preventDefault();
            commit();
          } else if (event.key === "Escape" && !isImeKeyEvent(event)) {
            // Cancels this edit only (the screen's own Esc waits for the next one).
            event.preventDefault();
            done.current = true;
            onCancel();
          }
        }}
        placeholder={kind === "url" ? "https://" : undefined}
        className="h-8 w-full text-sm"
      />
    </div>
  );
}

function OptionEditor({ ctx, prop, value, seed = "", onSet }: { ctx: DbCtx; prop: DbProperty; value: unknown; seed?: string; onSet: (next: unknown) => void }) {
  const [q, setQ] = useState(seed);
  const multi = prop.type === "multi_select";
  const chosen = multi ? ((value as string[] | null) ?? []) : value ? [value as string] : [];
  const shown = prop.options.filter((o) => o.name.toLowerCase().includes(q.trim().toLowerCase()));
  const exact = prop.options.some((o) => o.name === q.trim());
  const toggle = (id: string) => {
    if (!multi) return onSet(chosen[0] === id ? null : id);
    const next = chosen.includes(id) ? chosen.filter((c) => c !== id) : [...chosen, id];
    onSet(next.length ? next : null);
  };
  const create = async () => {
    const name = q.trim();
    if (!name) return;
    const color = (COLOR_NAMES[prop.options.length % COLOR_NAMES.length] ?? "gray") as DbOption["color"];
    const updated = await ctx.changeSchema([{ op: "update", id: prop.id, options: [...prop.options.map((o) => ({ id: o.id, name: o.name, color: o.color })), { name, color }] }]);
    const created = updated?.properties.find((p) => p.id === prop.id)?.options.find((o) => o.name === name);
    setQ("");
    if (created) toggle(created.id);
  };
  return (
    <div className="w-64 p-1.5">
      <Input autoFocus aria-label={t("docs.db.findOption")} placeholder={ctx.canShape ? t("docs.db.findOrCreateOption") : t("docs.db.findOption")} value={q} onChange={(event) => setQ(event.target.value)} className="mb-1 h-8 text-sm"
        onKeyDown={(event) => {
          if (isPlainEnter(event)) {
            event.preventDefault();
            if (shown[0] && (exact || !ctx.canShape)) toggle(shown[0].id);
            else if (ctx.canShape) void create();
          }
        }}
      />
      <ul className="max-h-60 overflow-y-auto" role="listbox" aria-multiselectable={multi}>
        {shown.map((option, index) => (
          <li key={option.id}>
            {/* M229: a status's options under their groups' names. */}
            {isStatus(prop) && option.group && option.group !== shown[index - 1]?.group && (
              <div className="px-2 pb-0.5 pt-1.5 text-[11px] font-semibold text-muted" role="presentation" data-status-heading={option.group}>{t(`docs.db.status.${option.group}` as MessageKey)}</div>
            )}
            <button type="button" role="option" aria-selected={chosen.includes(option.id)} className="flex w-full items-center gap-2 rounded px-2 py-1 text-left hover:bg-panel" onClick={() => toggle(option.id)}>
              <span className="flex w-4 justify-center">{chosen.includes(option.id) && <Check size={13} />}</span>
              <OptionChip option={option} />
            </button>
          </li>
        ))}
      </ul>
      {ctx.canShape && q.trim() && !exact && (
        <button type="button" className="mt-1 flex w-full items-center gap-2 rounded px-2 py-1 text-left text-sm hover:bg-panel" onClick={() => void create()}>
          <Plus size={13} /> {t("docs.db.createOption", { name: q.trim() })}
        </button>
      )}
      {!ctx.canShape && prop.options.length === 0 && <p className="px-2 py-1 text-xs text-muted">{t("docs.db.noOptions")}</p>}
    </div>
  );
}

function DateEditor({ value, onSet, onDone, onToday }: { value: DbDateValue | null; onSet: (next: DbDateValue | null) => void; onDone: () => void; onToday: (() => void) | null }) {
  const [start, setStart] = useState(value?.start ?? "");
  const [end, setEnd] = useState(value?.end ?? "");
  const [time, setTime] = useState(value?.time ?? false);
  const [hasEnd, setHasEnd] = useState(!!value?.end);
  const local = (text: string) => (text.length > 10 ? withOffset(new Date(text)).slice(0, 16) : text ? `${text}T09:00` : "");
  const day = (text: string) => (text.length > 10 ? withOffset(new Date(text)).slice(0, 10) : text);
  const toValue = (s: string, e: string, timed: boolean, withEnd: boolean): DbDateValue | null => {
    if (!s) return null;
    const one = (text: string) => (timed ? withOffset(new Date(text.length > 10 ? text : `${text}T09:00`)) : day(text));
    const first = one(s);
    let last = withEnd && e ? one(e) : null;
    if (last && last < first) last = first;
    return { start: first, end: last, time: timed };
  };
  const apply = (s = start, e = end, timed = time, withEnd = hasEnd) => onSet(toValue(s, e, timed, withEnd));
  return (
    <div className="w-72 space-y-2 p-2.5 text-sm">
      {onToday && <Button size="sm" variant="secondary" className="w-full justify-start" onClick={onToday}>{t("docs.tpl.todayNote")}</Button>}
      <Field label={hasEnd ? t("docs.db.startDate") : t("docs.db.date")}>
        <Input type={time ? "datetime-local" : "date"} aria-label={hasEnd ? t("docs.db.startDate") : t("docs.db.date")} value={time ? local(start) : day(start)} onChange={(event) => { setStart(event.target.value); apply(event.target.value); }} className="h-8" />
      </Field>
      {hasEnd && (
        <Field label={t("docs.db.endDate")}>
          <Input type={time ? "datetime-local" : "date"} aria-label={t("docs.db.endDate")} value={time ? local(end) : day(end)} onChange={(event) => { setEnd(event.target.value); apply(start, event.target.value); }} className="h-8" />
        </Field>
      )}
      <label className="flex items-center gap-2"><input type="checkbox" checked={hasEnd} onChange={(event) => { const next = event.target.checked; setHasEnd(next); const e = next ? end || start : ""; setEnd(e); apply(start, e, time, next); }} /> {t("docs.db.endDateToggle")}</label>
      <label className="flex items-center gap-2"><input type="checkbox" checked={time} onChange={(event) => { const next = event.target.checked; setTime(next); apply(start, end, next); }} /> {t("docs.db.includeTime")}</label>
      <div className="flex justify-between pt-1">
        <Button size="sm" variant="ghost" onClick={() => { if (!start) { setStart(todayIso()); apply(todayIso()); } }}>{t("docs.db.today")}</Button>
        <div className="flex gap-1">
          <Button size="sm" variant="secondary" onClick={() => { onSet(null); onDone(); }}>{t("docs.db.clear")}</Button>
          <Button size="sm" onClick={onDone}>{t("docs.db.done")}</Button>
        </div>
      </div>
    </div>
  );
}

function PersonEditor({ ctx, value, onSet }: { ctx: DbCtx; value: string[]; onSet: (next: string[]) => void }) {
  const [q, setQ] = useState("");
  const [chosen, setChosen] = useState(value);
  const people = useMemo(() => [...ctx.controller.store.users.values()].filter((u) => u.role !== "bot" && !u.deactivated_at), [ctx.controller]);
  const needle = q.trim().toLowerCase();
  const shown = people.filter((u) => !needle || u.display_name.toLowerCase().includes(needle) || u.username.toLowerCase().includes(needle)).slice(0, 50);
  const toggle = (id: string) => {
    const next = chosen.includes(id) ? chosen.filter((c) => c !== id) : [...chosen, id];
    setChosen(next);
    onSet(next);
  };
  return (
    <div className="w-64 p-1.5">
      <Input autoFocus aria-label={t("docs.db.findPerson")} placeholder={t("docs.db.findPerson")} value={q} onChange={(event) => setQ(event.target.value)} className="mb-1 h-8 text-sm" />
      <ul className="max-h-60 overflow-y-auto">
        {ctx.template && (
          <li>
            <button type="button" aria-pressed={chosen.includes(ME)} className="flex w-full items-center gap-2 rounded px-2 py-1 text-left text-sm hover:bg-panel" onClick={() => toggle(ME)}>
              <span className="flex w-4 justify-center">{chosen.includes(ME) && <Check size={13} />}</span>
              <span className="truncate">{t("docs.tpl.meNote")}</span>
            </button>
          </li>
        )}
        {shown.map((user) => (
          <li key={user.id}>
            <button type="button" aria-pressed={chosen.includes(user.id)} className="flex w-full items-center gap-2 rounded px-2 py-1 text-left text-sm hover:bg-panel" onClick={() => toggle(user.id)}>
              <span className="flex w-4 justify-center">{chosen.includes(user.id) && <Check size={13} />}</span>
              <Avatar id={user.id} name={user.display_name} size={18} />
              <span className="truncate">{user.display_name}</span>
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

/**
 * The relation cell's picker: the linked rows I can read (removable), then a search of the related database's rows I
 * can read (`…/candidates`). Rows I cannot read stay linked, shown as one 「アクセスできないページ」.
 */
export function RelationPicker({ ctx, prop, row }: { ctx: DbCtx; prop: DbProperty; row: DbRow }) {
  const current = row.relations[prop.id] ?? [];
  const [q, setQ] = useState("");
  const [found, setFound] = useState<DbRowRef[] | null>(null);
  const [extra, setExtra] = useState<Map<string, DbRowRef>>(new Map());
  const target = prop.relation?.database_id ?? null;
  useEffect(() => {
    const api = ctx.controller.api;
    if (!api || !target) {
      setFound([]);
      return;
    }
    let live = true;
    const timer = setTimeout(() => {
      api.wikiRelationCandidates(ctx.database.page_id, prop.id, q).then((rows) => { if (live) setFound(rows); }, () => { if (live) setFound([]); });
    }, 150);
    return () => { live = false; clearTimeout(timer); };
  }, [ctx.controller, ctx.database.page_id, prop.id, q, target]);
  const refs = useMemo(() => new Map([...ctx.refs, ...extra]), [ctx.refs, extra]);
  const chipCtx = { ...ctx, refs };
  const write = (ids: string[]) => void ctx.setCell(row, prop.id, ids);
  return (
    <div className="w-80 p-2" data-relation-picker>
      {!target ? (
        <p className="text-sm text-muted">{t("docs.db.relationUnreadable")}</p>
      ) : (
        <>
          <div className="mb-1 text-[11px] font-semibold uppercase tracking-wide text-muted">{prop.relation?.database_title || t("docs.untitled")}</div>
          <div className="mb-2 flex flex-wrap gap-1">
            {current.map((id) => <RowChip key={id} ctx={chipCtx} rowId={id} onRemove={() => write(current.filter((c) => c !== id))} />)}
            {row.hidden_relations.includes(prop.id) && <HiddenRows />}
          </div>
          <Input autoFocus aria-label={t("docs.db.findRow")} placeholder={t("docs.db.findRow")} value={q} onChange={(event) => setQ(event.target.value)} className="mb-1 h-8 text-sm" />
          {found === null ? (
            <div className="flex justify-center py-2"><Loader2 size={16} className="animate-spin text-muted" /></div>
          ) : found.length === 0 ? (
            <p className="px-2 py-1 text-xs text-muted">{t("docs.db.noRowsFound")}</p>
          ) : (
            <ul className="max-h-56 overflow-y-auto">
              {found.map((ref) => {
                const linked = current.includes(ref.id);
                return (
                  <li key={ref.id}>
                    <button type="button" aria-pressed={linked} className="flex w-full items-center gap-2 rounded px-2 py-1 text-left text-sm hover:bg-panel"
                      onClick={() => {
                        setExtra((map) => new Map(map).set(ref.id, ref));
                        write(linked ? current.filter((c) => c !== ref.id) : [...current, ref.id]);
                      }}
                    >
                      <span className="flex w-4 justify-center">{linked && <Check size={13} />}</span>
                      <PageIcon controller={ctx.controller} icon={ref.icon} size={13} />
                      <span className="truncate">{ref.title || t("docs.untitled")}</span>
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </>
      )}
    </div>
  );
}

/**
 * M229 (WIKI.md §34.3-10): a files cell's editor — its files (download, remove) and 「ファイルを追加」: each file is uploaded
 * and the cell then names it (the server attaches my upload to the row's page; whoever reads the row reads its files).
 */
export function FilesEditor({ ctx, prop, row }: { ctx: DbCtx; prop: DbProperty; row: DbRow }) {
  const files = filesOf(prop, row);
  const ids = ((row.props[prop.id] as string[] | undefined) ?? []).filter((id) => files.some((f) => f.id === id));
  const [busy, setBusy] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const add = async (list: FileList | null) => {
    const api = ctx.controller.api;
    if (!api || !list || list.length === 0) return;
    setBusy(true);
    try {
      const added: string[] = [];
      for (const file of Array.from(list)) added.push((await api.uploadAttachment(file, file.name)).id);
      await ctx.setCell(row, prop.id, [...ids, ...added]);
    } catch (error) {
      ctx.controller.setError(error);
    } finally {
      setBusy(false);
      if (input.current) input.current.value = "";
    }
  };
  return (
    <div className="w-80 p-2" data-files-editor>
      <div className="mb-2 flex flex-wrap gap-1">
        {files.length === 0 && <p className="text-xs text-muted">{t("docs.db.noFiles")}</p>}
        {files.map((file) => (
          <FileChip key={file.id} controller={ctx.controller} file={file} onRemove={() => { const next = ids.filter((id) => id !== file.id); void ctx.setCell(row, prop.id, next.length ? next : null); }} />
        ))}
      </div>
      <input ref={input} type="file" multiple className="hidden" aria-hidden="true" tabIndex={-1} onChange={(event) => void add(event.target.files)} data-files-input />
      <Button size="sm" variant="secondary" disabled={busy} onClick={() => input.current?.click()}>
        {busy ? <Loader2 size={13} className="animate-spin" /> : <Upload size={13} />} {busy ? t("docs.db.uploading") : t("docs.db.addFile")}
      </Button>
    </div>
  );
}

// --- adding and changing properties --------------------------------------------------------------------------------

interface OptionDraft {
  id?: string;
  name: string;
  color: DbOption["color"];
  /** M229: a status's option's group. */
  group?: DbStatusGroup | null;
}

/** M229: the rollup's settings as the dialog edits them. */
interface RollupDraft {
  relation_prop_id: string;
  target_prop_id: string;
  fn: DbRollupFn | "";
}

/**
 * M229: the properties of the database a relation links to (a rollup reads one of them), read when it is chosen; null while
 * read, [] when it cannot be read.
 */
function useRelatedProps(ctx: DbCtx, relationPropId: string): DbProperty[] | null {
  const relation = ctx.database.properties.find((p) => p.id === relationPropId);
  const target = relation?.type === "relation" ? relation.relation?.database_id ?? null : null;
  const [props, setProps] = useState<DbProperty[] | null>(null);
  useEffect(() => {
    const api = ctx.controller.api;
    if (!target) { setProps([]); return; }
    if (target === ctx.database.page_id) { setProps(ctx.database.properties); return; }
    if (!api) return;
    let live = true;
    setProps(null);
    api.wikiDatabase(target).then((db) => { if (live) setProps(db.properties); }, () => { if (live) setProps([]); });
    return () => { live = false; };
  }, [ctx.controller, ctx.database, target]);
  return props;
}

/**
 * Add a property, or change one (name, options, number format, type, delete). A type change converts every row on
 * the server; values it cannot convert are kept 30 days and come back if the type is changed back.
 * M229 (WIKI.md §34.3-10): 「ステータス」 (a select whose options are in 未着手・進行中・完了), 「ロールアップ」 (a relation, a
 * property of the related database and a calculation; the server works it out at every read), 「ID」 (a prefix; rows are
 * numbered by the server) and 「ファイル」.
 */
export function PropertyDialog({ ctx, prop, databases, onClose }: { ctx: DbCtx; prop: DbProperty | null; databases: ReadonlyArray<{ id: string; title: string }>; onClose: () => void }) {
  const [name, setName] = useState(prop?.name ?? "");
  const [kind, setKind] = useState<PropKind>(prop ? kindOf(prop) : "text");
  const [options, setOptions] = useState<OptionDraft[]>(prop?.options.map((o) => ({ ...o })) ?? []);
  const [format, setFormat] = useState(prop?.number_format ?? "number");
  const [target, setTarget] = useState(prop?.relation?.database_id ?? ctx.database.page_id);
  const [twoWay, setTwoWay] = useState(false);
  const [pairName, setPairName] = useState("");
  const relations = ctx.database.properties.filter((p) => p.type === "relation" && p.id !== prop?.id);
  const [rollup, setRollup] = useState<RollupDraft>({
    relation_prop_id: prop?.rollup?.relation_prop_id ?? relations[0]?.id ?? "",
    target_prop_id: prop?.rollup?.target_prop_id ?? "",
    fn: prop?.rollup?.fn ?? "",
  });
  const [prefix, setPrefix] = useState(prop?.unique_id?.prefix ?? "");
  const [busy, setBusy] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const relatedProps = useRelatedProps(ctx, kind === "rollup" ? rollup.relation_prop_id : "");
  const isTitle = prop?.type === "title";
  // M144 (WIKI.md §22.2): editors add and rename; what loses values or reaches another database is full access.
  const destroy = ctx.canDestroy;
  const type: DbPropType = kind === "status" ? "select" : kind;
  const status = kind === "status";
  const retyping = !!prop && prop.type !== type;
  // M229: a select becoming a status (or back) keeps its options and values: an update, not a type change.
  const statusChange = !!prop && !retyping && type === "select" && status !== !!prop.status;
  const hasOptions = type === "select" || type === "multi_select";
  const relation = type === "relation" && (!prop || retyping) ? { database_id: target, two_way: destroy && twoWay, pair_name: pairName } : undefined;
  const readable = (relatedProps ?? []).filter((p) => rollupFnsFor(p.type).length > 0);
  const targetProp = readable.find((p) => p.id === rollup.target_prop_id) ?? null;
  const fns = targetProp ? rollupFnsFor(targetProp.type) : [];
  const rollupReady = !!rollup.relation_prop_id && !!targetProp && !!rollup.fn && fns.includes(rollup.fn as DbRollupFn);
  const rollupIn = rollupReady ? { relation_prop_id: rollup.relation_prop_id, target_prop_id: rollup.target_prop_id, fn: rollup.fn as DbRollupFn } : undefined;
  const rollupChanged = !!prop && prop.type === "rollup" && !retyping && !!rollupIn
    && (rollupIn.relation_prop_id !== prop.rollup?.relation_prop_id || rollupIn.target_prop_id !== prop.rollup?.target_prop_id || rollupIn.fn !== prop.rollup?.fn);
  const save = async () => {
    setBusy(true);
    const opts = options.filter((o) => o.name.trim()).map((o) => ({ ...(o.id ? { id: o.id } : {}), name: o.name.trim(), color: o.color, ...(status ? { group: o.group ?? "todo" } : {}) }));
    const extra = {
      ...(type === "number" ? { number_format: format } : {}),
      ...(relation ? { relation } : {}),
      status,
      ...(type === "rollup" && rollupIn ? { rollup: rollupIn } : {}),
      ...(type === "unique_id" ? { unique_id: { prefix: prefix.trim() } } : {}),
    };
    const ops: DbSchemaOp[] = [];
    if (!prop) {
      ops.push({ op: "add", name: name.trim(), type: type as NewType, ...(hasOptions && (opts.length || !status) ? { options: opts } : {}), ...extra });
    } else {
      if (retyping) ops.push({ op: "retype", id: prop.id, type: type as NewType, ...extra });
      const update: DbSchemaOp = { op: "update", id: prop.id };
      if (name.trim() !== prop.name) update.name = name.trim();
      if (statusChange) update.status = status;
      if (hasOptions && !(retyping && status)) update.options = opts;
      if (type === "number" && !retyping && format !== prop.number_format) update.number_format = format;
      if (rollupChanged) update.rollup = rollupIn;
      if (type === "unique_id" && !retyping && prefix.trim() !== (prop.unique_id?.prefix ?? "")) update.unique_id = { prefix: prefix.trim() };
      if (Object.keys(update).length > 2) ops.push(update);
    }
    const done = ops.length === 0 ? ctx.database : await ctx.changeSchema(ops);
    setBusy(false);
    if (done) onClose();
  };
  const remove = async () => {
    if (!prop) return;
    setBusy(true);
    const done = await ctx.changeSchema([{ op: "delete", id: prop.id }]);
    setBusy(false);
    if (done) onClose();
  };
  const typeChoices: PropKind[] = isTitle ? ["title"] : [...NEW_TYPES];
  const optionRow = (option: OptionDraft, index: number) => (
    <li key={option.id ?? `new-${index}`} className="flex items-center gap-1.5">
      <select aria-label={t("docs.db.optionColor")} value={option.color} onChange={(event) => setOptions((list) => list.map((o, i) => (i === index ? { ...o, color: event.target.value as DbOption["color"] } : o)))} className={cn("h-8 w-24 rounded-md border border-line px-1 text-xs", OPTION_COLORS[option.color])}>
        {COLOR_NAMES.map((c) => <option key={c} value={c}>{t(`docs.db.color.${c}` as MessageKey)}</option>)}
      </select>
      <Input aria-label={t("docs.db.optionName")} value={option.name} maxLength={100} onChange={(event) => setOptions((list) => list.map((o, i) => (i === index ? { ...o, name: event.target.value } : o)))} className="h-8 flex-1 text-sm" />
      {status && (
        <select aria-label={t("docs.db.type.status")} value={option.group ?? "todo"} onChange={(event) => setOptions((list) => list.map((o, i) => (i === index ? { ...o, group: event.target.value as DbStatusGroup } : o)))} className="h-8 w-24 rounded-md border border-line bg-canvas px-1 text-xs">
          {STATUS_GROUPS.map((g) => <option key={g} value={g}>{t(`docs.db.status.${g}` as MessageKey)}</option>)}
        </select>
      )}
      {(destroy || !option.id) && <button type="button" aria-label={t("docs.db.remove")} className="text-muted hover:text-danger" onClick={() => setOptions((list) => list.filter((_, i) => i !== index))}><X size={14} /></button>}
    </li>
  );
  const addOption = (group?: DbStatusGroup) => setOptions((list) => [...list, { name: "", color: group ? STATUS_COLORS[group] : (COLOR_NAMES[list.length % COLOR_NAMES.length] ?? "gray") as DbOption["color"], ...(group ? { group } : {}) }]);
  return (
    <Modal title={prop ? t("docs.db.editProperty") : t("docs.db.addProperty")} onClose={onClose}>
      <div className="mt-3 space-y-3">
        <Field label={t("docs.db.propName")}>
          <Input autoFocus value={name} maxLength={100} placeholder={isTitle ? t("docs.db.titleProp") : typeLabel(kind)} onChange={(event) => setName(event.target.value)} />
        </Field>
        <Field label={t("docs.db.propType")} hint={retyping ? t("docs.db.retypeNote") : undefined}>
          <select aria-label={t("docs.db.propType")} disabled={isTitle || (!!prop && !destroy)} value={kind}
            onChange={(event) => {
              const next = event.target.value as PropKind;
              setKind(next);
              // A status keeps the options it has (each in 未着手 unless given), or starts with one in each group.
              if (next === "status") setOptions((list) => list.length ? list.map((o) => ({ ...o, group: o.group ?? "todo" })) : STATUS_GROUPS.map((g) => ({ name: t(`docs.db.status.${g}` as MessageKey), color: STATUS_COLORS[g], group: g })));
            }}
            className="h-9 w-full rounded-lg border border-line bg-canvas px-2 text-sm"
          >
            {typeChoices.map((choice) => <option key={choice} value={choice}>{typeLabel(choice)}</option>)}
          </select>
        </Field>
        {type === "number" && (
          <Field label={t("docs.db.numberFormat")}>
            <select aria-label={t("docs.db.numberFormat")} value={format ?? "number"} onChange={(event) => setFormat(event.target.value as typeof format)} className="h-9 w-full rounded-lg border border-line bg-canvas px-2 text-sm">
              {(["number", "integer", "percent", "yen"] as const).map((f) => <option key={f} value={f}>{t(`docs.db.format.${f}` as MessageKey)}</option>)}
            </select>
          </Field>
        )}
        {hasOptions && !status && (
          <div>
            <div className="mb-1 text-xs font-medium text-muted">{t("docs.db.options")}</div>
            <ul className="space-y-1">{options.map(optionRow)}</ul>
            <Button size="sm" variant="ghost" className="mt-1" onClick={() => addOption()}><Plus size={13} /> {t("docs.db.addOption")}</Button>
          </div>
        )}
        {status && (
          <div data-status-options>
            {STATUS_GROUPS.map((group) => (
              <div key={group} className="mb-2" data-status-group-editor={group}>
                <div className="mb-1 flex items-center gap-1.5 text-xs font-medium text-muted"><StatusGroupChip group={group} /></div>
                <ul className="space-y-1">{options.map((o, i) => ((o.group ?? "todo") === group ? optionRow(o, i) : null))}</ul>
                <Button size="sm" variant="ghost" className="mt-0.5" onClick={() => addOption(group)}><Plus size={13} /> {t("docs.db.addOptionIn", { group: t(`docs.db.status.${group}` as MessageKey) })}</Button>
              </div>
            ))}
          </div>
        )}
        {type === "rollup" && (
          relations.length === 0 ? <p className="text-xs text-muted" data-rollup-no-relation>{t("docs.db.rollupNoRelation")}</p> : (
            <div className="grid gap-2" data-rollup-settings>
              <Field label={t("docs.db.rollupRelation")}>
                <select aria-label={t("docs.db.rollupRelation")} value={rollup.relation_prop_id} onChange={(event) => setRollup({ relation_prop_id: event.target.value, target_prop_id: "", fn: "" })} className="h-9 w-full rounded-lg border border-line bg-canvas px-2 text-sm">
                  {relations.map((r) => <option key={r.id} value={r.id}>{propName(r)}</option>)}
                </select>
              </Field>
              {relatedProps === null ? <Loader2 size={14} className="animate-spin text-muted" /> : readable.length === 0 ? <p className="text-xs text-muted">{t("docs.db.rollupUnreadable")}</p> : (
                <>
                  <Field label={t("docs.db.rollupTarget")}>
                    <select aria-label={t("docs.db.rollupTarget")} value={rollup.target_prop_id}
                      onChange={(event) => { const next = readable.find((p) => p.id === event.target.value); setRollup({ ...rollup, target_prop_id: event.target.value, fn: next ? (rollupFnsFor(next.type).includes(rollup.fn as DbRollupFn) ? rollup.fn : "show_original") : "" }); }}
                      className="h-9 w-full rounded-lg border border-line bg-canvas px-2 text-sm"
                    >
                      <option value="">—</option>
                      {readable.map((p) => <option key={p.id} value={p.id}>{propName(p)}</option>)}
                    </select>
                  </Field>
                  <Field label={t("docs.db.rollupFn")}>
                    <select aria-label={t("docs.db.rollupFn")} value={rollup.fn} disabled={!targetProp} onChange={(event) => setRollup({ ...rollup, fn: event.target.value as DbRollupFn })} className="h-9 w-full rounded-lg border border-line bg-canvas px-2 text-sm">
                      <option value="">—</option>
                      {fns.map((fn) => <option key={fn} value={fn}>{fn === "show_original" || fn === "show_unique" ? t(`docs.db.rollupFnName.${fn}` as MessageKey) : t(`docs.db.calc.${fn}` as MessageKey)}</option>)}
                    </select>
                  </Field>
                </>
              )}
            </div>
          )
        )}
        {type === "unique_id" && (
          <Field label={t("docs.db.uniquePrefix")} hint={t("docs.db.uniquePrefixHint")}>
            <Input aria-label={t("docs.db.uniquePrefix")} value={prefix} maxLength={10} placeholder="EQ" onChange={(event) => setPrefix(event.target.value.replace(/\s/g, ""))} />
          </Field>
        )}
        {prop?.type === "unique_id" && !retyping && prop.unique_id && <p className="text-xs text-muted" data-unique-next>{t("docs.db.uniqueNext", { n: prop.unique_id.next })}</p>}
        {type === "relation" && (!prop || retyping) && (
          <>
            <Field label={t("docs.db.relationTarget")}>
              <select aria-label={t("docs.db.relationTarget")} value={target} onChange={(event) => setTarget(event.target.value)} className="h-9 w-full rounded-lg border border-line bg-canvas px-2 text-sm">
                {databases.map((d) => <option key={d.id} value={d.id}>{d.id === ctx.database.page_id ? t("docs.db.thisDatabase", { title: d.title || t("docs.untitled") }) : d.title || t("docs.untitled")}</option>)}
              </select>
            </Field>
            {destroy && (
              <label className="flex items-start gap-2 text-sm">
                <input type="checkbox" className="mt-1" checked={twoWay} onChange={(event) => setTwoWay(event.target.checked)} />
                <span>{t("docs.db.twoWay")}<span className="block text-xs text-muted">{t("docs.db.twoWayHint")}</span></span>
              </label>
            )}
            {destroy && twoWay && (
              <Field label={t("docs.db.pairName")}>
                <Input value={pairName} maxLength={100} onChange={(event) => setPairName(event.target.value)} />
              </Field>
            )}
          </>
        )}
        {prop?.type === "relation" && !retyping && (
          <p className="text-xs text-muted">{prop.relation?.database_title ? t("docs.db.relationTo", { title: prop.relation.database_title }) : t("docs.db.relationUnreadable")}{prop.relation?.pair_id ? ` ${t("docs.db.relationTwoWay")}` : ""}</p>
        )}
        {!destroy && !isTitle && <p className="text-xs text-muted" data-full-only-note>{t("docs.db.fullOnlyNote")}</p>}
      </div>
      <div className="mt-5 flex items-center justify-between gap-2">
        {prop && !isTitle && destroy ? (
          confirmDelete ? (
            <Button variant="danger" size="sm" disabled={busy} onClick={() => void remove()}><Trash2 size={13} /> {t("docs.db.deleteConfirm")}</Button>
          ) : (
            <Button variant="ghost" size="sm" className="text-danger" onClick={() => setConfirmDelete(true)}><Trash2 size={13} /> {t("docs.db.deleteProperty")}</Button>
          )
        ) : <span />}
        <div className="flex gap-2">
          <Button variant="secondary" onClick={onClose}>{t("common.cancel")}</Button>
          <Button disabled={busy || (type === "relation" && !target) || (type === "rollup" && (!prop || retyping) && !rollupReady)} onClick={() => void save()}>{busy && <Loader2 size={14} className="animate-spin" />}{prop ? t("common.save") : t("docs.db.add")}</Button>
        </div>
      </div>
    </Modal>
  );
}

export function Labelled({ label, children }: { label: ReactNode; children: ReactNode }) {
  return (
    <div className="flex min-h-[34px] items-start gap-2 py-0.5">
      <div className="flex w-40 shrink-0 items-center gap-1.5 pt-1.5 text-sm text-muted max-md:w-28">{label}</div>
      <div className="min-w-0 flex-1">{children}</div>
    </div>
  );
}
