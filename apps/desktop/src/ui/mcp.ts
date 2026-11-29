/**
 * M195-1 (docs/MCP.md): 「Claude などの AI とつなぐ（MCP）」 — the plain parts of the settings section and the admin switches.
 */
import type { McpScope, McpTokenOut, WorkspaceSettingsOut } from "../api/types";
import { t } from "../i18n";

/** The expiries a token may have, in days (the server takes exactly these); 90 unless chosen otherwise. */
export const MCP_EXPIRIES = [30, 90, 365] as const;
export type McpExpiry = (typeof MCP_EXPIRIES)[number];
export const DEFAULT_EXPIRY: McpExpiry = 90;

/** Whether the server has MCP on (a server before M195-1 sends nothing: off). The settings list shows the section then. */
export function mcpOn(settings: WorkspaceSettingsOut | null | undefined): boolean {
  return settings?.mcp_enabled === true;
}

export function scopeLabel(scope: McpScope): string {
  return scope === "read_write" ? t("mcp.scopeShort.readWrite") : t("mcp.scopeShort.read");
}

/** The MCP URL: the server's own answer (PUBLIC_BASE_URL), else this app's server address + /mcp. */
export function mcpEndpoint(statusUrl: string | null | undefined, serverUrl: string): string {
  if (statusUrl) return statusUrl;
  return `${serverUrl.replace(/\/+$/, "")}/mcp`;
}

/** The newest first, as the server lists them; a token made just now goes on top. */
export function withNewToken(list: McpTokenOut[] | null, made: McpTokenOut): McpTokenOut[] {
  return [made, ...(list ?? []).filter((token) => token.id !== made.id)];
}

/** 2026/11/29 (the device's day), as the calendar feeds list says it. */
export function shortDate(iso: string): string {
  const date = new Date(iso);
  return `${date.getFullYear()}/${date.getMonth() + 1}/${date.getDate()}`;
}

/** What claude.ai's 「Request headers」 value is (Claude sends it exactly as typed). */
export function headerValue(token: string): string {
  return `Bearer ${token}`;
}

/** M195-2: an AI app's OAuth connection (not a token made here); a server before M195-2 sends no kind. */
export function isConnection(token: McpTokenOut): boolean {
  return token.kind === "oauth";
}

/**
 * Claude Code's command to add the server: without a token it signs in (OAuth, `/mcp` in Claude Code); with one it sends
 * the header. The name `taylis` is what Claude Code calls the server.
 */
export function claudeCodeCommand(endpoint: string, token?: string): string {
  const base = `claude mcp add --transport http taylis ${endpoint}`;
  return token ? `${base} --header "Authorization: Bearer ${token}"` : base;
}
