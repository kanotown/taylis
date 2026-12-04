/**
 * M233 (WIKI.md §34.24): a date mention's chip and its panel.
 *
 * The chip says the date as the reader sees it (dateMentions.dateLabel: 明日, 12月4日（金）, with a time 15:00 in the
 * reader's zone) and shows the whole date on hover. A click opens the panel: the whole date, and — where the page editor
 * is open — the date and time to change it with; and 「リマインダー」 (on a Docs page, with an API): mine on this date, the
 * times to be reminded at (dateMentions.reminderPresets) or any date and time. A reminder is mine only and kept outside
 * the body (the server moves it with the date, reminders/page_anchors.py).
 *
 * No imports of the app's state: the phones' bundled editor draws the chip and the panel too (without reminders).
 */
import { AlarmClock, CalendarDays, X } from "lucide-react";
import { type ReactNode, useEffect, useRef, useState, useSyncExternalStore } from "react";

import { getLocale, subscribeLocale, t } from "../i18n";
import { dateLabel, dateTitle, localDate, localValue, localZone, parseDateValue, reminderPresets } from "./dateMentions";

/** A reminder on a chip as the panel lists it (ReminderOut's part). */
export interface ChipReminder {
  id: string;
  remind_at: string;
  status: string;
}

/** Mine on a page's dates, setting and removing them (Desktop / Web: the controller; absent: none offered). */
export interface DateReminders {
  /** Re-renders the chips when my reminders change. */
  subscribe(listener: () => void): () => void;
  version(): number;
  mine(value: string): ChipReminder[];
  /** Saves the page first when it has edits (the server needs the date in the head), then sets it. */
  set(value: string, at: Date): Promise<boolean>;
  remove(id: string): Promise<void>;
}

const noSubscribe = () => () => {};
const zero = () => 0;

/** The chip's words now (re-rendered when the language changes; the day is the reader's at render time). */
export function useDateLabel(value: string): { label: string; title: string } {
  const locale = useSyncExternalStore(subscribeLocale, getLocale);
  const zone = localZone();
  return { label: dateLabel(value, new Date(), zone, locale), title: dateTitle(value, zone, locale) };
}

/** A reminder's time in the panel (the reader's clock). */
function reminderTime(iso: string): string {
  const at = new Date(iso);
  return Number.isNaN(at.getTime()) ? iso : dateTitle(localValue(at, true), localZone(), getLocale());
}

/** The page editor's chip (its node view handles the click): the words and the bell. */
export function DateChipLabel({ value, reminders }: { value: string; reminders: DateReminders | null }) {
  const { label, title } = useDateLabel(value);
  useSyncExternalStore(reminders?.subscribe ?? noSubscribe, reminders?.version ?? zero);
  const ringing = (reminders?.mine(value).length ?? 0) > 0;
  return (
    <span className="mention date-chip inline-flex cursor-pointer items-baseline gap-0.5" title={title} aria-label={title}>
      {label}
      {ringing && <AlarmClock size={12} className="self-center" aria-label={t("dateMention.hasReminder")} />}
    </span>
  );
}

/** The reader's chip (CanvasBody, MessageBody's inline tokens in the canvas dialect). */
export function DateChip({ value, reminders }: { value: string; reminders?: DateReminders | null }) {
  const { label, title } = useDateLabel(value);
  useSyncExternalStore(reminders?.subscribe ?? noSubscribe, reminders?.version ?? zero);
  const [rect, setRect] = useState<DOMRect | null>(null);
  const ringing = (reminders?.mine(value).length ?? 0) > 0;
  return (
    <>
      <button
        type="button"
        data-date-mention={value}
        className="mention date-chip inline-flex items-baseline gap-0.5"
        title={title}
        aria-label={title}
        onClick={(event) => {
          event.stopPropagation();
          setRect((event.currentTarget as HTMLElement).getBoundingClientRect());
        }}
      >
        {label}
        {ringing && <AlarmClock size={12} className="self-center" aria-label={t("dateMention.hasReminder")} />}
      </button>
      {rect && (
        <FloatingPanel rect={rect} onClose={() => setRect(null)} width={300}>
          <DateChipPanel value={value} reminders={reminders ?? null} />
        </FloatingPanel>
      )}
    </>
  );
}

/** A box under `rect` that closes on Esc or a click outside it. */
export function FloatingPanel({ rect, onClose, width, children }: { rect: DOMRect; onClose: () => void; width: number; children: ReactNode }) {
  const box = useRef<HTMLDivElement>(null);
  const close = useRef(onClose);
  close.current = onClose;
  useEffect(() => {
    const down = (event: MouseEvent) => {
      if (box.current && !box.current.contains(event.target as Node)) close.current();
    };
    const key = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.stopPropagation();
        close.current();
      }
    };
    document.addEventListener("mousedown", down);
    document.addEventListener("keydown", key, true);
    return () => {
      document.removeEventListener("mousedown", down);
      document.removeEventListener("keydown", key, true);
    };
  }, []);
  const height = window.visualViewport?.height ?? window.innerHeight;
  const left = Math.max(8, Math.min(rect.left, window.innerWidth - width - 8));
  const top = Math.max(8, Math.min(rect.bottom + 6, height - 260));
  return (
    <div ref={box} data-pe-popover="" data-date-panel="" className="fixed z-50 rounded-xl border border-line bg-canvas p-2 text-sm shadow-xl" style={{ left, top, width }} onMouseDown={(event) => event.stopPropagation()}>
      {children}
    </div>
  );
}

/**
 * The panel: the whole date; `onChange` (the page editor): the date and the time to change it with; `reminders`: mine on
 * this date and the times to set one at.
 */
export function DateChipPanel({ value, onChange, reminders }: { value: string; onChange?: (value: string) => void; reminders: DateReminders | null }) {
  const { title } = useDateLabel(value);
  useSyncExternalStore(reminders?.subscribe ?? noSubscribe, reminders?.version ?? zero);
  const parsed = parseDateValue(value);
  const [custom, setCustom] = useState(false);
  const [busy, setBusy] = useState(false);
  const local = parsed ? localDate(parsed) : new Date();
  const dayInput = localValue(local, false);
  const timeInput = parsed?.time ? localValue(local, true).slice(11, 16) : "";
  const change = (day: string, time: string) => {
    if (!onChange || !/^\d{4}-\d{2}-\d{2}$/.test(day)) return;
    if (!time) {
      onChange(day);
      return;
    }
    const [y, m, d] = day.split("-").map(Number) as [number, number, number];
    const [hh, mm] = time.split(":").map(Number) as [number, number];
    onChange(localValue(new Date(y, m - 1, d, hh, mm), true));
  };
  const presets = reminders ? reminderPresets(value, new Date()) : [];
  const mine = reminders?.mine(value) ?? [];
  const run = async (task: () => Promise<unknown>) => {
    setBusy(true);
    try {
      await task();
    } finally {
      setBusy(false);
    }
  };
  const field = "min-w-0 rounded-md border border-line bg-canvas px-2 py-1 text-sm outline-none focus:border-accent";
  const chipButton = "rounded-md border border-line px-2 py-0.5 text-xs hover:bg-panel disabled:opacity-50";
  return (
    <div className="flex flex-col gap-2 p-1" data-date-value={value}>
      <div className="flex items-center gap-1.5 font-medium text-ink">
        <CalendarDays size={14} className="text-muted" /> {title}
      </div>
      {onChange && (
        <div className="flex flex-wrap items-center gap-1.5">
          <input type="date" aria-label={t("dateMention.date")} className={field} value={dayInput} onChange={(event) => change(event.target.value, timeInput)} />
          <input type="time" aria-label={t("dateMention.time")} className={field} value={timeInput} onChange={(event) => change(dayInput, event.target.value)} />
          {timeInput && (
            <button type="button" className={chipButton} onClick={() => change(dayInput, "")}>
              {t("dateMention.noTime")}
            </button>
          )}
        </div>
      )}
      {reminders && (
        <div className="flex flex-col gap-1.5 border-t border-line pt-2">
          <div className="flex items-center gap-1 text-[11px] font-semibold text-muted">
            <AlarmClock size={12} /> {t("dateMention.reminder")}
          </div>
          {mine.map((row) => (
            <div key={row.id} className="flex items-center gap-1.5 text-xs" data-chip-reminder={row.id}>
              <span className="min-w-0 flex-1 truncate">{row.status === "fired" ? t("reminders.fired", { when: reminderTime(row.remind_at) }) : reminderTime(row.remind_at)}</span>
              <button type="button" className="rounded p-0.5 text-muted hover:bg-panel hover:text-ink" aria-label={t("dateMention.removeReminder")} title={t("dateMention.removeReminder")} disabled={busy} onClick={() => void run(() => reminders.remove(row.id))}>
                <X size={13} />
              </button>
            </div>
          ))}
          <div className="flex flex-wrap gap-1">
            {presets.map((preset) => (
              <button key={preset.key} type="button" className={chipButton} disabled={busy} title={reminderTime(preset.at.toISOString())} onClick={() => void run(() => reminders.set(value, preset.at))}>
                {presetLabel(preset.key)}
              </button>
            ))}
            <button type="button" className={chipButton} disabled={busy} aria-expanded={custom} onClick={() => setCustom((on) => !on)}>
              {t("dateMention.remindCustom")}
            </button>
          </div>
          {custom && <CustomReminder disabled={busy} initial={presets[0]?.at ?? new Date(Date.now() + 3_600_000)} onSet={(at) => void run(async () => (await reminders.set(value, at)) && setCustom(false))} />}
        </div>
      )}
    </div>
  );
}

function presetLabel(key: ReturnType<typeof reminderPresets>[number]["key"]): string {
  switch (key) {
    case "day":
      return t("dateMention.remindDay");
    case "dayBefore":
      return t("dateMention.remindDayBefore");
    case "weekBefore":
      return t("dateMention.remindWeekBefore");
    case "atTime":
      return t("dateMention.remindAtTime");
    case "min15":
      return t("dateMention.remindMin15");
    case "hour1":
      return t("dateMention.remindHour1");
  }
}

function CustomReminder({ initial, disabled, onSet }: { initial: Date; disabled: boolean; onSet: (at: Date) => void }) {
  const [text, setText] = useState(() => localValue(initial, true).slice(0, 16));
  const at = new Date(text);
  return (
    <form
      className="flex items-center gap-1.5"
      onSubmit={(event) => {
        event.preventDefault();
        if (!Number.isNaN(at.getTime())) onSet(at);
      }}
    >
      <input type="datetime-local" aria-label={t("dateMention.remindCustom")} className="min-w-0 flex-1 rounded-md border border-line bg-canvas px-2 py-1 text-xs outline-none focus:border-accent" value={text} onChange={(event) => setText(event.target.value)} />
      <button type="submit" className="rounded-md bg-accent px-2 py-1 text-xs font-medium text-white disabled:opacity-50" disabled={disabled || Number.isNaN(at.getTime())}>
        {t("dateMention.set")}
      </button>
    </form>
  );
}
