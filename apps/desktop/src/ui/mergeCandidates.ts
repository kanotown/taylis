/**
 * M242 (docs/SIGN_IN.md §16.7): 「昔のアカウントにまとめる」 — who may be merged from, and the old accounts offered to
 * merge into, pure so the tests can check them. The server checks every condition again (§16.4); this list only leaves
 * out the people it would refuse, so the administrator is not shown choices that end in an error.
 */
import type { AdminUserOut } from "../api/types";
import { intlLocale, t } from "../i18n";

/** An old account counts as in use when it signed in or was used within this many days (§16.4). */
export const MERGE_UNUSED_DAYS = 30;
const DAY_MS = 86_400_000;

/** The ⋯ item: administrators only, for an active person (not me, not a bot) who joined with an invite link. */
export function canMergeFrom(user: AdminUserOut, options: { manage: boolean; self: boolean }): boolean {
  if (!options.manage || options.self) return false;
  if (user.role === "bot" || user.deactivated_at || isAnonymized(user)) return false;
  return user.joined_by_invite === true;
}

/** An account deleted by 「削除（匿名化）」 (its username is `deleted-…`). */
export function isAnonymized(user: Pick<AdminUserOut, "username">): boolean {
  return user.username.startsWith("deleted-");
}

/** When the account was last used: the later of its last sign-in and its last activity (null: never). */
export function lastUsedAt(user: Pick<AdminUserOut, "last_login_at" | "last_active_at">): string | null {
  const times = [user.last_login_at, user.last_active_at].filter((at): at is string => !!at && Number.isFinite(Date.parse(at)));
  if (times.length === 0) return null;
  return times.reduce((a, b) => (Date.parse(a) >= Date.parse(b) ? a : b));
}

/** 「最後に使った日 2025年3月15日」, or 「使ったことなし」. */
export function lastUsedText(user: Pick<AdminUserOut, "last_login_at" | "last_active_at">): string {
  const at = lastUsedAt(user);
  if (!at) return t("admin.merge.neverUsed");
  const date = new Date(at).toLocaleDateString(intlLocale(), { year: "numeric", month: "short", day: "numeric" });
  return t("admin.merge.lastUsed", { at: date });
}

function fold(text: string): string {
  return text.normalize("NFKC").toLowerCase().trim();
}

/** The name without spaces and the usual separators: 「山田 太郎」 and 「山田太郎」, `taro.yamada` and `taroyamada` meet. */
function squash(text: string): string {
  return fold(text).replace(/[\s._\-・･]+/g, "");
}

/** The parts of a name or a username (two characters or more): 「山田」「太郎」, `taro` `yamada`. */
function words(text: string): string[] {
  return fold(text).split(/[\s._\-・･@]+/).filter((word) => word.length >= 2);
}

/**
 * How close two people's names are (0-3): 3 the same display name or username, 2 one contains the other, 1 they share a
 * part (a family name, `yamada` in `t-yamada`), 0 nothing in common.
 */
export function nameCloseness(a: Pick<AdminUserOut, "display_name" | "username">, b: Pick<AdminUserOut, "display_name" | "username">): number {
  const namesA = [squash(a.display_name), squash(a.username)].filter(Boolean);
  const namesB = [squash(b.display_name), squash(b.username)].filter(Boolean);
  if (namesA.some((x) => namesB.includes(x))) return 3;
  const contains = (x: string, y: string) => x.length >= 2 && y.length >= 2 && (x.includes(y) || y.includes(x));
  if (namesA.some((x) => namesB.some((y) => contains(x, y)))) return 2;
  const partsB = new Set([...words(b.display_name), ...words(b.username)]);
  if ([...words(a.display_name), ...words(a.username)].some((word) => partsB.has(word))) return 1;
  return 0;
}

/** The search box: the display name or the username contains every word (a leading @ ignored). */
export function matchesCandidateSearch(user: Pick<AdminUserOut, "display_name" | "username">, query: string): boolean {
  const needles = fold(query).split(/\s+/).map((word) => word.replace(/^@/, "")).filter(Boolean);
  if (needles.length === 0) return true;
  const haystack = [fold(user.display_name), fold(user.username)];
  return needles.every((needle) => haystack.some((text) => text.includes(needle)));
}

/** How well a row answers the search (0-3): the same name, a name that starts with it, one that contains it. */
function searchCloseness(user: Pick<AdminUserOut, "display_name" | "username">, query: string): number {
  const needle = squash(query.replace(/^\s*@/, ""));
  if (!needle) return 0;
  const names = [squash(user.display_name), squash(user.username)];
  if (names.includes(needle)) return 3;
  if (names.some((name) => name.startsWith(needle))) return 2;
  return names.some((name) => name.includes(needle)) ? 1 : 0;
}

/** Whether the account was signed in to or used within the last 30 days (the server refuses it: merge_target_in_use). */
export function usedRecently(user: Pick<AdminUserOut, "last_login_at" | "last_active_at">, now: number = Date.now()): boolean {
  const at = lastUsedAt(user);
  return at !== null && Date.parse(at) > now - MERGE_UNUSED_DAYS * DAY_MS;
}

/**
 * The old accounts `source` may be merged into: everyone but bots, administrators, the source itself, anonymized
 * accounts, people created after it and people used within 30 days (deactivated people stay). 「ログインできない」 first;
 * within each part, the rows closest to the search text, then to the source's names, then by name.
 */
export function mergeCandidates(users: readonly AdminUserOut[], source: AdminUserOut, query = "", now: number = Date.now()): AdminUserOut[] {
  const createdSource = Date.parse(source.created_at);
  const eligible = users.filter((user) => {
    if (user.id === source.id || user.role === "bot" || user.role === "admin" || isAnonymized(user)) return false;
    const created = Date.parse(user.created_at);
    if (!(Number.isFinite(created) && Number.isFinite(createdSource) && created < createdSource)) return false;
    return !usedRecently(user, now) && matchesCandidateSearch(user, query);
  });
  const keyed = eligible.map((user) => ({
    user,
    stuck: user.can_sign_in === false ? 0 : 1,
    search: searchCloseness(user, query),
    close: nameCloseness(user, source),
  }));
  keyed.sort((a, b) =>
    a.stuck - b.stuck ||
    b.search - a.search ||
    b.close - a.close ||
    a.user.display_name.localeCompare(b.user.display_name, "ja") ||
    a.user.username.localeCompare(b.user.username),
  );
  return keyed.map((entry) => entry.user);
}
