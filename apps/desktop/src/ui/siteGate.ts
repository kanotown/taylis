/**
 * M255 (docs/SITE_GATE.md §5.2): the browser's side of 外部サイトの門番. The gate on the lab's web host sends a browser that
 * has not signed in to `<Taylis>/site-gate?return=<the page>&nonce=<its cookie>`; once signed in (perhaps through Google,
 * which leaves the tab and comes back to `/`), the page asks the server for a ticket and goes back to the gate. The request
 * is kept in sessionStorage (this tab only; not a secret: a ticket needs my session) until it is used, set aside, or old.
 */

import { t } from "../i18n";

export interface SiteGateRequest {
  returnUrl: string;
  nonce: string;
}

const KEY = "chikuwa.siteGate";
/** A sign-in on the way back should not take longer; the gate's own nonce cookie lasts 10 minutes. */
const KEEP_MS = 15 * 60_000;
const NONCE = /^[A-Za-z0-9_-]{16,128}$/;

/** `/site-gate?return=…&nonce=…` (the browser build's address), or null. The server checks the address itself. */
export function parseSiteGate(pathname: string, search: string): SiteGateRequest | null {
  if (pathname.replace(/\/+$/, "") !== "/site-gate") return null;
  const params = new URLSearchParams(search);
  const returnUrl = params.get("return") ?? "";
  const nonce = params.get("nonce") ?? "";
  if (!/^https?:\/\//i.test(returnUrl) || returnUrl.length > 2000 || !NONCE.test(nonce)) return null;
  return { returnUrl, nonce };
}

export function rememberSiteGate(request: SiteGateRequest, now = Date.now()): void {
  try {
    sessionStorage.setItem(KEY, JSON.stringify({ ...request, at: now }));
  } catch {
    // no storage: still works when signed in already
  }
}

/** The way back this tab was asked to take, if recent. */
export function recalledSiteGate(now = Date.now()): SiteGateRequest | null {
  try {
    const raw = sessionStorage.getItem(KEY);
    const value: unknown = raw ? JSON.parse(raw) : null;
    if (value && typeof value === "object") {
      const { returnUrl, nonce, at } = value as { returnUrl?: unknown; nonce?: unknown; at?: unknown };
      if (typeof returnUrl === "string" && typeof nonce === "string" && typeof at === "number" && now - at < KEEP_MS) {
        return { returnUrl, nonce };
      }
    }
    sessionStorage.removeItem(KEY);
  } catch {
    // unreadable storage: nothing pending
  }
  return null;
}

export function forgetSiteGate(): void {
  try {
    sessionStorage.removeItem(KEY);
  } catch {
    // nothing kept
  }
}

/** The host a sign-in goes back to, for the screen's wording ("" when the address does not parse). */
export function siteGateHost(request: SiteGateRequest): string {
  try {
    return new URL(request.returnUrl).host;
  } catch {
    return "";
  }
}

/** The gate's config.php for this server (docs/SITE_GATE.md §8): what an administrator pastes on the web host. */
export function gateConfigSnippet(taylisUrl: string, baseUrl: string, key: string): string {
  const quote = (value: string) => `'${value.replace(/\\/g, "\\\\").replace(/'/g, "\\'")}'`;
  return [
    "<?php",
    "return [",
    `    'taylis_url' => ${quote(taylisUrl.replace(/\/+$/, ""))},`,
    `    'base_url' => ${quote(baseUrl)},`,
    `    'key' => ${quote(key)},`,
    "    'root_public' => false,",
    "];",
    "",
  ].join("\n");
}

/** A sign-in's length as the admin tab lists it: 「24 時間」, whole days from two up as days (「3 日」「14 日」). */
export function sessionLabel(hours: number): string {
  return hours >= 48 && hours % 24 === 0 ? t("duration.days", { days: hours / 24 }) : t("duration.hours", { hours });
}
