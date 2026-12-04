/**
 * M39, the activity (MOBILE_UI.md §6.4 stage B, §7.2): pure rules of its rows — what a row says, when its dot shows,
 * and pages put together. Since 2026-10-07 nothing is read by being on screen: an item is read when opened, read in its
 * conversation (a mention, a reply), behind the read position (「すべて既読にする」), or done (a reservation to-do).
 */
import type { ActivityFilter, ActivityItem } from "../api/types";
import { t } from "../i18n";

export const ACTIVITY_FILTERS: readonly ActivityFilter[] = ["all", "mentions", "threads", "reactions"];

export const ACTIVITY_FILTER_LABELS: Record<ActivityFilter, string> = { get all() { return t("admin.users.filter.all"); }, get mentions() { return t("nav.mentions"); }, get threads() { return t("nav.threads"); }, get reactions() { return t("activity.reactions"); } };

/**
 * One row per kind and message (a reaction item is one message's reactions); a canvas mention (M76) by its own id (one
 * per canvas while unread).
 */
export function activityKey(item: Pick<ActivityItem, "kind" | "message" | "canvas" | "reservation" | "page" | "lending">): string {
  return `${item.kind}:${item.message?.id ?? item.canvas?.item_id ?? item.reservation?.item_id ?? item.page?.item_id ?? item.lending?.item_id ?? ""}`;
}

/** M76: an item this client can show: a message's, or a canvas mention with its canvas (anything else is skipped). */
export function isShownActivity(item: ActivityItem): boolean {
  if (item.kind === "canvas_mention") return !!item.canvas;
  if (item.kind === "reservation") return !!item.reservation; // M112
  if (item.kind === "lending") return !!item.lending; // M170
  if (item.kind === "page_mention" || item.kind === "page_shared" || item.kind === "page_comment" || item.kind === "page_update") return !!item.page; // M121, M226, M228: only while I can read it
  return !!item.message;
}

const time = (iso: string | null | undefined): number => {
  const ms = iso ? Date.parse(iso) : NaN;
  return Number.isNaN(ms) ? 0 : ms;
};

/** My read positions as this device knows them: a conversation's (`last_read_seq`) and a thread's. */
export interface ReadPositions {
  channel(channelId: string): number | undefined;
  thread(parentId: string): number | undefined;
}

/**
 * MOBILE_UI.md §6.4 rule 2 (2026-10-06): a mention or a thread reply I have read where it was posted — a timeline row
 * (top level, or a reply also sent to the channel) up to the conversation's read position, a reply up to its thread's.
 * Other kinds are never read this way.
 */
export function isReadInConversation(item: Pick<ActivityItem, "kind" | "message">, positions: ReadPositions): boolean {
  const message = item.message;
  if (!message || (item.kind !== "mention" && item.kind !== "thread_reply")) return false;
  const seq = message.seq;
  if ((!message.parent_id || message.also_in_channel) && (positions.channel(message.channel_id) ?? 0) >= seq) return true;
  return !!message.parent_id && (positions.thread(message.parent_id) ?? 0) >= seq;
}

/**
 * The row's dot (MOBILE_UI.md §6.4): it happened after the read position `readAt` (the one held now: 「すべて既読にする」
 * here or on another device moves it; items at the position itself are read), and I have not opened it since
 * (`opened`: this device's clicks and activity.items_read, by item id: when — a reaction item with a newer reaction is
 * unread again). With a server of 2026-10-06 or later (`read` not null), an item the server says is read has none (read
 * in its conversation, or opened, after the list's `read_at`), nor a mention or reply this device has read in its
 * conversation since (`positions`). `read` null (an older server): the time alone, as before.
 */
export function isActivityUnread(
  item: Pick<ActivityItem, "at"> & Partial<Pick<ActivityItem, "id" | "kind" | "message" | "read">>,
  readAt: string | null | undefined,
  options: { listReadAt?: string | null; positions?: ReadPositions; opened?: ReadonlyMap<string, string> } = {},
): boolean {
  if (!readAt || time(item.at) <= time(readAt)) return false;
  const opened = item.id ? options.opened?.get(item.id) : undefined;
  if (opened && time(item.at) <= time(opened)) return false;
  if (item.read === null || item.read === undefined) return true;
  if (item.read && time(item.at) > time(options.listReadAt ?? readAt)) return false;
  return !(options.positions && item.kind && isReadInConversation({ kind: item.kind, message: item.message }, options.positions));
}

/** The newest `at` of the rows (what 「すべて既読にする」 reads at least, should the device's clock be behind); null without rows. */
export function newestActivityAt(items: readonly Pick<ActivityItem, "at">[]): string | null {
  let newest: string | null = null;
  for (const item of items) if (newest === null || time(item.at) > time(newest)) newest = item.at;
  return newest;
}

/**
 * The next page after the rows held: a row already held (a tie at the page boundary, or a reaction item that moved) is
 * not listed twice; the held one stays where it is.
 */
export function appendActivityPage(held: readonly ActivityItem[], page: readonly ActivityItem[]): ActivityItem[] {
  const keys = new Set(held.map(activityKey));
  return [...held, ...page.filter((item) => !keys.has(activityKey(item)))];
}

/**
 * Who did it, as the row's first line says it: 「〇〇 がメンション」, 「〇〇 がスレッドに返信」, 「〇〇 が「題名」であなたを
 * メンションしました」 (a canvas, M76), and for reactions 「〇〇 が」 / 「〇〇 ほか N 人が」 followed by the emoji (drawn by
 * the caller, custom emoji as pictures).
 */
export function activityHeadline(item: Pick<ActivityItem, "kind" | "actor_ids" | "canvas" | "reservation" | "page" | "lending">, nameOf: (userId: string) => string): { who: string; what: string } {
  // M112: a reservation notice — the pool, and whether it is a to-do (an operator's) or news of my own reservation.
  if (item.kind === "reservation") return { who: item.reservation?.pool_name ?? t("nav.reservations"), what: item.reservation?.operator ? ` · ${t("reservations.todos")}` : ` · ${t("reservations.booking")}` };
  // M170: an equipment notice — the item (「備品」 for the keepers' summary), and for whom: my loan, a teacher's check …
  if (item.kind === "lending") return { who: item.lending?.item_name ?? t("nav.lending"), what: ` · ${lendingRoleLabel(item.lending?.role)}` };
  const first = item.actor_ids[0];
  const name = first ? nameOf(first) : t("activity.someone");
  if (item.kind === "mention") return { who: name, what: t("activity.mentioned") };
  if (item.kind === "canvas_mention") return { who: name, what: t("activity.canvasMentioned", { title: item.canvas?.title ?? t("main.tab.canvas") }) };
  // M121 (WIKI.md §9.3): a Docs page mentions me / was shared with me by name.
  if (item.kind === "page_mention") return { who: name, what: t("activity.pageMentioned", { title: item.page?.title || t("docs.untitled") }) };
  if (item.kind === "page_shared") return { who: name, what: t("activity.pageShared", { title: item.page?.title || t("docs.untitled") }) };
  // M226 (WIKI.md §34.11): a comment on a page mentions me or answers a thread I wrote in.
  if (item.kind === "page_comment") return { who: name, what: t("activity.pageCommented", { title: item.page?.title || t("docs.untitled") }) };
  // M228 (WIKI.md §34.19): a page I follow saved by others (who saved, the newest first), one item per page and day.
  if (item.kind === "page_update") {
    const editors = Math.max(0, item.actor_ids.length - 1);
    return { who: editors > 0 ? t("activity.andOthers", { name, count: editors }) : name, what: t("activity.pageUpdated", { title: item.page?.title || t("docs.untitled") }) };
  }
  if (item.kind === "thread_reply") return { who: name, what: t("activity.repliedInThread") };
  const others = Math.max(0, item.actor_ids.length - 1);
  return others > 0 ? { who: t("activity.andOthers", { name, count: others }), what: t("activity.reactedMany") } : { who: name, what: t("activity.reacted") };
}

/** The same headline as plain text (the row's accessible name), the emoji written out. */
export function activityHeadlineText(item: Pick<ActivityItem, "kind" | "actor_ids" | "emojis" | "canvas" | "reservation" | "page" | "lending">, nameOf: (userId: string) => string): string {
  const { who, what } = activityHeadline(item, nameOf);
  return item.kind === "reaction" ? `${who}${what} ${(item.emojis ?? []).join("")}` : `${who}${what}`;
}

function lendingRoleLabel(role: string | undefined): string {
  switch (role) {
    case "approver":
      return t("lending.role.approver");
    case "keeper":
      return t("lending.role.keeper");
    case "watcher":
      return t("lending.role.watcher");
    default:
      return t("lending.role.borrower");
  }
}

/** M228: a page_update item's lines (「+12 −3 行」), or "" when it says none. */
export function pageUpdateLines(page: Pick<NonNullable<ActivityItem["page"]>, "lines_added" | "lines_removed"> | null | undefined): string {
  const added = page?.lines_added ?? 0;
  const removed = page?.lines_removed ?? 0;
  return added || removed ? t("activity.pageUpdatedLines", { added, removed }) : "";
}

/** M112 / M170: an activity item that is a to-do and is done (a reservation operator's, a teacher's permission check). */
export function isDoneActivity(item: Pick<ActivityItem, "reservation" | "lending">, done: ReadonlySet<string>): boolean {
  if (item.reservation) return item.reservation.done || done.has(item.reservation.item_id);
  if (item.lending) return item.lending.done || done.has(item.lending.item_id);
  return false;
}

/** An empty list says what would be listed there. */
export function activityEmptyText(filter: ActivityFilter): string {
  switch (filter) {
    case "mentions":
      return t("activity.empty.mentions");
    case "threads":
      return t("activity.empty.threads");
    case "reactions":
      return t("activity.empty.reactions");
    default:
      return t("activity.empty.all");
  }
}
