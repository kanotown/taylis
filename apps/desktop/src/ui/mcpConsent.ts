/**
 * M195-2 (docs/MCP.md §11.5): the consent page's memory. The server's /oauth/authorize sends the browser to
 * `/connect/<id>`; the page may first have to sign in, and Google sign-in leaves the tab (docs/SSO.md §6) and comes back
 * to `/`. The request is kept in sessionStorage (this tab only, not a secret: the answer needs my session) until it is
 * answered, set aside, or older than the server would still take.
 */
import type { McpOAuthClientOut } from "../api/types";
import { t } from "../i18n";

const KEY = "chikuwa.mcpConsent";
/** The server keeps a request 10 minutes; a little more here, so the page can still say it expired. */
const KEEP_MS = 15 * 60_000;

export function rememberConsent(requestId: string, now = Date.now()): void {
  try {
    sessionStorage.setItem(KEY, JSON.stringify({ id: requestId, at: now }));
  } catch {
    // no storage: the page still works when signed in already
  }
}

/** The request this tab was asked to answer, if recent. */
export function recalledConsent(now = Date.now()): string | null {
  try {
    const raw = sessionStorage.getItem(KEY);
    const value: unknown = raw ? JSON.parse(raw) : null;
    if (value && typeof value === "object") {
      const { id, at } = value as { id?: unknown; at?: unknown };
      if (typeof id === "string" && typeof at === "number" && now - at < KEEP_MS) return id;
    }
    sessionStorage.removeItem(KEY);
  } catch {
    // unreadable storage: no pending request
  }
  return null;
}

export function forgetConsent(): void {
  try {
    sessionStorage.removeItem(KEY);
  } catch {
    // nothing kept
  }
}

/** Who the app says it is, and who vouches for that: a document at an https address (its host), or nobody (it registered
 *  itself here). The page names the hosts because the name is the app's own claim. */
export function clientSource(client: McpOAuthClientOut): string {
  return client.kind === "cimd" && client.metadata_host
    ? t("consent.source.published", { host: client.metadata_host })
    : t("consent.source.registered");
}
