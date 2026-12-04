/**
 * M233 (WIKI.md §34.24, CANVAS.md §4.2): date mentions of the canvas dialect — `<@date:2026-12-04>`, or with a time
 * `<@date:2026-12-04T15:00+09:00>` (hours, minutes and the offset it was written in). The syntax, the chip's words and
 * the readings are apps/shared/inline-format.json `date_mention` (the same cases on the three clients and the server's
 * doctext/dates.py). Pure functions: the tokenizer (markdown.ts) reads the token, this module checks and words it.
 *
 * - A date alone is a calendar day for everyone (never moved between zones); a time is an instant, shown in the reader's
 *   zone (its day too).
 * - The chip says 昨日 / 今日 / 明日 by the reader's own day, else the month, day and weekday (the year when it is not the
 *   reader's current one), and `H:mm` after it for a time.
 * - What plain text has of one (search snippets, the AI's readings, copied text): `2026-12-04` / `2026-12-04 15:00`.
 */

/** The token (groups: the whole, the value); markdown.ts INLINE_CANVAS takes it as its last alternative. */
export const DATE_MENTION_PATTERN = String.raw`(<@date:([0-9]{4}-[0-9]{2}-[0-9]{2}(?:T[0-9]{2}:[0-9]{2}[+-][0-9]{2}:[0-9]{2})?)>)`;
const VALUE = /^([0-9]{4})-([0-9]{2})-([0-9]{2})(?:T([0-9]{2}):([0-9]{2})([+-])([0-9]{2}):([0-9]{2}))?$/;

export interface DateValue {
  year: number;
  month: number;
  day: number;
  /** null: a date alone. */
  time: { hour: number; minute: number; /** minutes east of UTC */ offset: number } | null;
}

const leap = (year: number) => (year % 4 === 0 && year % 100 !== 0) || year % 400 === 0;
const DAYS = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];

/** The value of `<@date:value>` when it is a real date (and time and offset), else null. */
export function parseDateValue(value: string): DateValue | null {
  const m = VALUE.exec(value);
  if (!m) return null;
  const year = Number(m[1]);
  const month = Number(m[2]);
  const day = Number(m[3]);
  if (year < 1 || month < 1 || month > 12 || day < 1 || day > (month === 2 && leap(year) ? 29 : DAYS[month - 1]!)) return null;
  if (m[4] === undefined) return { year, month, day, time: null };
  const hour = Number(m[4]);
  const minute = Number(m[5]);
  const offH = Number(m[7]);
  const offM = Number(m[8]);
  if (hour > 23 || minute > 59 || offH > 14 || offM > 59) return null;
  return { year, month, day, time: { hour, minute, offset: (m[6] === "-" ? -1 : 1) * (offH * 60 + offM) } };
}

const pad = (n: number, width = 2) => String(n).padStart(width, "0");

/** `2026-12-04` / `2026-12-04 15:00` (the written clock); null when it is not a date. */
export function dateReading(value: string): string | null {
  const parsed = parseDateValue(value);
  if (!parsed) return null;
  const day = `${pad(parsed.year, 4)}-${pad(parsed.month)}-${pad(parsed.day)}`;
  return parsed.time ? `${day} ${pad(parsed.time.hour)}:${pad(parsed.time.minute)}` : day;
}

/** The instant of a value with a time; a date alone: its midnight in UTC (only its day counts). */
export function dateInstant(parsed: DateValue): Date {
  const at = new Date(0);
  at.setUTCFullYear(parsed.year, parsed.month - 1, parsed.day);
  at.setUTCHours(parsed.time?.hour ?? 0, parsed.time?.minute ?? 0, 0, 0);
  return parsed.time ? new Date(at.getTime() - parsed.time.offset * 60_000) : at;
}

interface ZoneParts {
  year: number;
  month: number;
  day: number;
  hour: number;
  minute: number;
}

const formatters = new Map<string, Intl.DateTimeFormat>();

/** The calendar day and the clock of an instant in a time zone (IANA name). */
export function partsIn(instant: Date, timeZone: string): ZoneParts {
  let format = formatters.get(timeZone);
  if (!format) {
    format = new Intl.DateTimeFormat("en-US", { timeZone, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
    formatters.set(timeZone, format);
  }
  const parts: Record<string, number> = {};
  for (const part of format.formatToParts(instant)) if (part.type !== "literal") parts[part.type] = Number(part.value);
  return { year: parts.year!, month: parts.month!, day: parts.day!, hour: parts.hour! % 24, minute: parts.minute! };
}

/** The days from one calendar day to another. */
function daysBetween(a: { year: number; month: number; day: number }, b: { year: number; month: number; day: number }): number {
  const at = (d: { year: number; month: number; day: number }) => {
    const x = new Date(0);
    x.setUTCFullYear(d.year, d.month - 1, d.day);
    return x.getTime();
  };
  return Math.round((at(b) - at(a)) / 86_400_000);
}

function weekday(d: { year: number; month: number; day: number }): number {
  const x = new Date(0);
  x.setUTCFullYear(d.year, d.month - 1, d.day);
  return x.getUTCDay();
}

type Lang = "ja" | "en" | "zh-Hans";
const langOf = (locale: string): Lang => (locale.startsWith("en") ? "en" : locale.startsWith("zh") ? "zh-Hans" : "ja");
const WEEKDAYS: Record<Lang, readonly string[]> = {
  ja: ["日", "月", "火", "水", "木", "金", "土"],
  en: ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"],
  "zh-Hans": ["周日", "周一", "周二", "周三", "周四", "周五", "周六"],
};
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const RELATIVE: Record<Lang, readonly [string, string, string]> = {
  ja: ["昨日", "今日", "明日"],
  en: ["Yesterday", "Today", "Tomorrow"],
  "zh-Hans": ["昨天", "今天", "明天"],
};

/** The day and the clock a reader in `timeZone` sees of a value. */
function shown(parsed: DateValue, timeZone: string): { day: { year: number; month: number; day: number }; clock: string | null } {
  if (!parsed.time) return { day: parsed, clock: null };
  const local = partsIn(dateInstant(parsed), timeZone);
  return { day: local, clock: `${local.hour}:${pad(local.minute)}` };
}

function dayText(day: { year: number; month: number; day: number }, lang: Lang, withYear: boolean): string {
  const w = WEEKDAYS[lang][weekday(day)]!;
  if (lang === "en") return `${w}, ${MONTHS[day.month - 1]} ${day.day}${withYear ? `, ${day.year}` : ""}`;
  return `${withYear ? `${day.year}年` : ""}${day.month}月${day.day}日（${w}）`;
}

/**
 * What the chip says to a reader at `now` in `timeZone` with UI language `locale` (inline-format.json
 * `date_mention.labels`); the value as written when it is not a date.
 */
export function dateLabel(value: string, now: Date, timeZone: string, locale: string): string {
  const parsed = parseDateValue(value);
  if (!parsed) return value;
  const lang = langOf(locale);
  const { day, clock } = shown(parsed, timeZone);
  const today = partsIn(now, timeZone);
  const diff = daysBetween(today, day);
  const relative = diff >= -1 && diff <= 1;
  const text = relative ? RELATIVE[lang][diff + 1]! : dayText(day, lang, day.year !== today.year);
  if (clock === null) return text;
  return text + (relative || lang === "en" ? " " : "") + clock;
}

/** The chip's tooltip and its accessible name: the whole date (with the year) and the time in the reader's zone. */
export function dateTitle(value: string, timeZone: string, locale: string): string {
  const parsed = parseDateValue(value);
  if (!parsed) return value;
  const lang = langOf(locale);
  const { day, clock } = shown(parsed, timeZone);
  const text = dayText(day, lang, true);
  return clock === null ? text : text + (lang === "en" ? " " : "") + clock;
}

/** The reader's time zone (the device's). */
export function localZone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
}

/** The value of a calendar day (`2026-12-04`). */
export function dayValue(year: number, month: number, day: number): string {
  return `${pad(year, 4)}-${pad(month)}-${pad(day)}`;
}

/** The value of a local date and time on this device, with this device's offset at that moment. */
export function localValue(at: Date, withTime: boolean): string {
  const day = dayValue(at.getFullYear(), at.getMonth() + 1, at.getDate());
  if (!withTime) return day;
  const offset = -at.getTimezoneOffset();
  const sign = offset < 0 ? "-" : "+";
  const abs = Math.abs(offset);
  return `${day}T${pad(at.getHours())}:${pad(at.getMinutes())}${sign}${pad(Math.floor(abs / 60))}:${pad(abs % 60)}`;
}

/** A local Date at this device's midnight of the day (`<input type=date>`'s value too) and the time of a value. */
export function localDate(parsed: DateValue): Date {
  if (parsed.time) return dateInstant(parsed);
  return new Date(parsed.year, parsed.month - 1, parsed.day);
}

/** The `@` menu's 「来週の月曜」: the Monday after this week's (on a Monday, the next one). */
export function nextMonday(now: Date): Date {
  const day = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const ahead = ((8 - day.getDay()) % 7) || 7;
  day.setDate(day.getDate() + ahead);
  return day;
}

/** A typed `@2026-12-04` (or `@2026-12-04 15:00`) in the `@` menu: the value it names, else null. */
export function typedDate(query: string): string | null {
  const m = /^(\d{4})-(\d{1,2})-(\d{1,2})(?:[ T](\d{1,2}):(\d{2}))?$/.exec(query.trim());
  if (!m) return null;
  const day = dayValue(Number(m[1]), Number(m[2]), Number(m[3]));
  if (!parseDateValue(day)) return null;
  if (m[4] === undefined) return day;
  const at = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]), Number(m[4]), Number(m[5]));
  if (Number(m[4]) > 23 || at.getDate() !== Number(m[3])) return null;
  return localValue(at, true);
}

/**
 * The reminder times a chip offers (M233): a date alone at 9:00 on the day, the day before and a week before; a time at
 * its time, 15 minutes and an hour before, and the day before. Past ones (and those within a minute, the server's
 * least lead) are left out.
 */
export function reminderPresets(value: string, now: Date): Array<{ key: "day" | "dayBefore" | "weekBefore" | "atTime" | "min15" | "hour1"; at: Date }> {
  const parsed = parseDateValue(value);
  if (!parsed) return [];
  const out: Array<{ key: "day" | "dayBefore" | "weekBefore" | "atTime" | "min15" | "hour1"; at: Date }> = [];
  if (parsed.time) {
    const at = dateInstant(parsed);
    out.push({ key: "atTime", at }, { key: "min15", at: new Date(at.getTime() - 15 * 60_000) }, { key: "hour1", at: new Date(at.getTime() - 3_600_000) }, { key: "dayBefore", at: new Date(at.getTime() - 86_400_000) });
  } else {
    const nine = (days: number) => new Date(parsed.year, parsed.month - 1, parsed.day - days, 9, 0);
    out.push({ key: "day", at: nine(0) }, { key: "dayBefore", at: nine(1) }, { key: "weekBefore", at: nine(7) });
  }
  return out.filter((preset) => preset.at.getTime() > now.getTime() + 60_000);
}
