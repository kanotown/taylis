/**
 * Google sign-in (M48, docs/SSO.md §6) in the browser build: the page makes a secret `verifier`, keeps it in
 * sessionStorage while the tab visits Google, and sends the server only its SHA-256 (`challenge`). The server returns
 * to `/#sso_ticket=…` (or `#sso_error=…`); the ticket is worth nothing without the verifier.
 * The Tauri app opens the start page in the system browser and gets `chikuwachat://sso?ticket=…` back through a deep
 * link; it keeps its pending sign-in in memory (AppController).
 */
import { errorMessageFor } from "../api/errors";
import { t } from "../i18n";

const PENDING_KEY = "chikuwa.sso";
const CODE = /^[a-z_]{1,40}$/;
const INVITE_TOKEN = /^[A-Za-z0-9_-]{20,128}$/;
const IDENTITY_ID = /^[A-Za-z0-9-]{1,64}$/;

/**
 * M215 (docs/SIGN_IN.md §5.5): what a session does once a re-authentication succeeds — link (another trip to Google),
 * unlink the account chosen before, or open the 「パスワードを設定」 form. Nothing secret: never the new password.
 */
export type ReauthNext = { action: "link" } | { action: "unlink"; identityId: string } | { action: "set_password" } | { action: "none" };

/**
 * What a claim (a Google sign-in that only proves who signed in; no session) is for: an invite link (join or recover;
 * the token says which link), linking it in 「ログイン方法」, or proving who I am again.
 */
export type ClaimUse = { kind: "invite"; token: string } | { kind: "link" } | { kind: "reauth"; then: ReauthNext };

export interface SsoPending {
  serverUrl: string;
  verifier: string;
  /** M215: a claim and what it is for; absent = a sign-in (the ticket is exchanged for a session). */
  claim?: ClaimUse;
}

export type SsoPurpose = "login" | "claim";

function isReauthNext(value: unknown): value is ReauthNext {
  if (!value || typeof value !== "object") return false;
  const next = value as { action?: unknown; identityId?: unknown };
  if (next.action === "unlink") return typeof next.identityId === "string" && IDENTITY_ID.test(next.identityId);
  return next.action === "link" || next.action === "set_password" || next.action === "none";
}

/** A stored claim's purpose, checked field by field (sessionStorage is the page's, but its contents are never trusted). */
export function isClaimUse(value: unknown): value is ClaimUse {
  if (!value || typeof value !== "object") return false;
  const use = value as { kind?: unknown; token?: unknown; then?: unknown };
  if (use.kind === "invite") return typeof use.token === "string" && INVITE_TOKEN.test(use.token);
  if (use.kind === "reauth") return isReauthNext(use.then);
  return use.kind === "link";
}

export type SsoReturn = { kind: "ticket"; ticket: string } | { kind: "error"; code: string };

/** The Tauri app's deep link also names the server that answered (`iss`, docs/SSO.md §3 step 6); null when it has none. */
export type SsoDeepLink = SsoReturn & { issuer: string | null };

export function base64url(bytes: Uint8Array): string {
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

/** 32 random bytes: 43 base64url characters (RFC 7636's minimum). */
export function newVerifier(): string {
  return base64url(crypto.getRandomValues(new Uint8Array(32)));
}

/** base64url(SHA-256(verifier)), what the start URL carries. */
export async function challengeFor(verifier: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier));
  return base64url(new Uint8Array(digest));
}

/** M214: `purpose=claim` only proves who signed in to Google (an invite, 「ログイン方法」, a re-authentication). */
export function ssoStartUrl(serverUrl: string, platform: string, challenge: string, purpose: SsoPurpose = "login"): string {
  const params = new URLSearchParams({ platform, challenge, ...(purpose === "claim" ? { purpose } : {}) });
  return `${serverUrl.replace(/\/+$/, "")}/api/v1/auth/sso/google/start?${params}`;
}

/** Kept for the tab's trip to Google; false when the browser refuses storage (the sign-in cannot finish then). */
export function saveSsoPending(pending: SsoPending): boolean {
  try {
    sessionStorage.setItem(PENDING_KEY, JSON.stringify(pending));
    return true;
  } catch {
    return false;
  }
}

/** The pending sign-in, removed as it is read: a verifier serves one exchange. */
export function takeSsoPending(): SsoPending | null {
  try {
    const raw = sessionStorage.getItem(PENDING_KEY);
    sessionStorage.removeItem(PENDING_KEY);
    const value: unknown = raw ? JSON.parse(raw) : null;
    if (value && typeof value === "object" && typeof (value as SsoPending).serverUrl === "string" && typeof (value as SsoPending).verifier === "string") {
      const { serverUrl, verifier, claim } = value as SsoPending;
      if (claim === undefined) return { serverUrl, verifier };
      // An unreadable purpose is no pending sign-in at all: a claim's ticket must never be taken for a login's.
      return isClaimUse(claim) ? { serverUrl, verifier, claim } : null;
    }
  } catch {
    // unreadable storage: treated as no pending sign-in
  }
  return null;
}

/** What the server's redirect left in the fragment (`#sso_ticket=` / `#sso_error=`), if anything. */
export function parseSsoReturn(hash: string): SsoReturn | null {
  const params = new URLSearchParams(hash.replace(/^#/, ""));
  const ticket = params.get("sso_ticket");
  if (ticket) return { kind: "ticket", ticket };
  const code = params.get("sso_error");
  if (code !== null) return { kind: "error", code: CODE.test(code) ? code : "provider_error" };
  return null;
}

/**
 * The Tauri app's return: `chikuwachat://sso?ticket=…` (or `?sso_error=`), opened by the browser. null for any other
 * link (the scheme is anyone's to open). Read by hand: older WebView2 (Chromium) builds give a custom scheme's URL no
 * host.
 */
export function parseSsoDeepLink(link: string): SsoDeepLink | null {
  const match = /^chikuwachat:\/\/sso\/?\?([^#]*)/i.exec(link.trim());
  if (!match) return null;
  const params = new URLSearchParams(match[1]);
  const issuer = params.get("iss");
  const ticket = params.get("ticket");
  if (ticket) return { kind: "ticket", ticket, issuer };
  const code = params.get("sso_error");
  if (code !== null) return { kind: "error", code: CODE.test(code) ? code : "provider_error", issuer };
  return null;
}

/**
 * docs/SSO.md §3 step 6 (2026-11-16, RFC 9207's idea): whether the answer's `iss` is the server the sign-in started
 * with. A hostile server could send its start on to another server's; that server's ticket would then come back here
 * and be exchanged with the hostile one (PKCE protects the verifier, not which server started). Both sides compared
 * as URLs: scheme and host in lower case, no default port, no trailing slash; a missing or unreadable `iss` never
 * matches.
 */
export function issuerMatches(issuer: string | null, serverUrl: string): boolean {
  if (!issuer) return false;
  const answered = issuerKey(issuer);
  return answered !== null && answered === issuerKey(serverUrl);
}

function issuerKey(value: string): string | null {
  let url: URL;
  try {
    url = new URL(value.trim());
  } catch {
    return null;
  }
  if ((url.protocol !== "http:" && url.protocol !== "https:") || !url.hostname || url.username || url.password || url.search || url.hash) return null;
  return `${url.protocol}//${url.host}${url.pathname.replace(/\/+$/, "")}`;
}

/** Reads the return and removes the fragment from the address bar and history at once (the ticket must not linger). */
export function takeSsoReturn(): SsoReturn | null {
  const found = parseSsoReturn(location.hash);
  if (found) history.replaceState(history.state, "", location.pathname + location.search);
  return found;
}

/** The Japanese text for a returned `sso_error` code (apps/shared/errors.json). */
export function ssoErrorText(code: string): string {
  return errorMessageFor(code) ?? t("sso.failed");
}

/** What the Google button says (App Store guideline 4.8, docs/SSO.md §6; M215 docs/SIGN_IN.md §9). */
export interface GoogleButtonText {
  title: string;
  /** A second, smaller line: the organisation's accounts, or (personal accounts too) which accounts are meant. */
  subtitle: string | null;
  /** Google's "G" goes with 「Google で…」 only (Google's branding rules); an organisation's login gets a neutral mark. */
  mark: "google" | "organization";
}

type GoogleMethod = { domains?: string[]; label?: string | null; personal?: "off" | "invite" } | null | undefined;

function organisation(method: GoogleMethod): string | null {
  const domains = (method?.domains ?? []).filter((domain) => domain.trim());
  if (domains.length === 0) return null;
  const label = method?.label?.trim();
  return label || (domains.length > 1 ? t("sso.andOthers", { domain: domains[0] }) : domains[0]!);
}

/**
 * The login button. A server restricted to Workspace domains names the organisation (its label, else the first domain,
 * 「など」 for several): 「example.ac.jp のアカウントでログイン」 over 「組織の Google Workspace アカウント」. A server that
 * also takes linked personal accounts (M214 `personal: "invite"`) says 「Google でログイン」 with the "G" (SIGN_IN.md
 * §9.1), with 「組織のアカウント、または連携した Google アカウント」 under it when it has domains. An unrestricted answer,
 * or an older server without `domains`, keeps 「Google でログイン」.
 */
export function googleButtonText(method: GoogleMethod): GoogleButtonText {
  const org = organisation(method);
  if (method?.personal === "invite") return { title: t("sso.google"), subtitle: org ? t("sso.personalSubtitle") : null, mark: "google" };
  if (org === null) return { title: t("sso.google"), subtitle: null, mark: "google" };
  return { title: t("sso.orgTitle", { org }), subtitle: t("sso.orgSubtitle"), mark: "organization" };
}

/**
 * The invite's button (SIGN_IN.md §9.2): 「Google で続ける」 (Google's own wording: sign in / sign up / continue), or
 * 「<組織> のアカウントで参加」 with the neutral mark on a server that takes only its organisation's accounts. Without the
 * server's answer (an older server, offline): 「Google で続ける」.
 */
export function googleContinueText(method: GoogleMethod): GoogleButtonText {
  const org = method?.personal === "invite" ? null : organisation(method);
  if (org === null) return { title: t("sso.continue"), subtitle: null, mark: "google" };
  return { title: t("sso.orgJoin", { org }), subtitle: t("sso.orgSubtitle"), mark: "organization" };
}

/**
 * 「ログイン方法」's 「Google アカウントを連携」 (SIGN_IN.md §9.3); on a server that takes only its organisation's accounts,
 * a second line says so.
 */
export function googleLinkText(method: GoogleMethod): GoogleButtonText {
  const org = method?.personal === "invite" ? null : organisation(method);
  return { title: t("signIn.linkGoogle"), subtitle: org ? t("signIn.linkOrgOnly", { org }) : null, mark: "google" };
}
