/**
 * M195-1 (docs/MCP.md §7): 「Claude などの AI とつなぐ（MCP）」.
 *
 * McpSection (the settings): the MCP URL, what leaves the server, how to connect claude.ai by signing in (M195-2, OAuth:
 * no token), making a token for Claude Code and other clients (name, what it may do, how long; shown this once with a
 * copy button and the commands), my AI apps' connections (「接続を解除」) and my tokens (made, last used, expiry) with
 * revoking. McpAdminSection (管理 → AI): the administrator's two switches, MCP on and private conversations too.
 */
import { Copy, Plug, ShieldAlert, Trash2, Unplug } from "lucide-react";
import { useEffect, useState } from "react";

import type { AdminWorkspaceSettingsOut, McpScope, McpStatusOut, McpTokenCreated, McpTokenOut, WorkspaceSettingsUpdate } from "../api/types";
import type { AppController } from "../state/app";
import { t } from "../i18n";
import { sinceLabel } from "./format";
import { claudeCodeCommand, DEFAULT_EXPIRY, headerValue, isConnection, MCP_EXPIRIES, type McpExpiry, mcpEndpoint, scopeLabel, shortDate, withNewToken } from "./mcp";
import { Button, cn, Field, Input, Modal } from "./primitives";

const CARD = "flex items-center gap-3 rounded-xl border border-line px-3 py-2";
const HEADING = "text-xs font-semibold text-muted";

function CopyRow({ controller, value, label, mono = true }: { controller: AppController; value: string; label: string; mono?: boolean }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="flex items-center gap-2">
      <Input readOnly value={value} aria-label={label} onFocus={(e) => e.currentTarget.select()} className={cn(mono && "font-mono text-xs")} />
      <Button size="sm" variant="secondary" className="shrink-0" onClick={() => void controller.copyToClipboard(value).then(setCopied)}>
        <Copy size={14} /> {copied ? t("mcp.copied") : t("common.copy")}
      </Button>
    </div>
  );
}

/** One row of the lists: a token (「取り消す」) or an AI app's connection (「接続を解除」). */
function TokenRow({ token, busy, onRevoke }: { token: McpTokenOut; busy: boolean; onRevoke: (token: McpTokenOut) => void }) {
  const connection = isConnection(token);
  return (
    <li data-mcp-token={token.id} className={cn("flex items-center gap-3 px-3 py-2", token.expired && "opacity-60")}>
      <span className="min-w-0 flex-1">
        <span className="block truncate font-medium">
          {token.name}
          {connection && token.client_host ? <span className="font-normal text-muted"> · {token.client_host}</span> : null}
          <span className="font-normal text-muted"> · {scopeLabel(token.scope)}</span>
        </span>
        <span className="block text-xs text-muted">
          {t(connection ? "mcp.connectedAt" : "mcp.createdAt", { at: shortDate(token.created_at) })} ·{" "}
          {token.last_used_at ? t("mcp.lastUsed", { at: sinceLabel(token.last_used_at) }) : t("mcp.notUsed")} ·{" "}
          {token.expired ? t("mcp.expired") : t("mcp.expires", { at: shortDate(token.expires_at) })}
        </span>
      </span>
      <Button
        size="sm"
        variant="ghost"
        className="shrink-0 text-danger"
        disabled={busy}
        aria-label={t(connection ? "mcp.disconnectLabel" : "mcp.revokeLabel", { name: token.name })}
        onClick={() => onRevoke(token)}
      >
        {connection ? <Unplug size={14} /> : <Trash2 size={14} />} {connection ? t("mcp.disconnect") : t("mcp.revoke")}
      </Button>
    </li>
  );
}

/** The settings section. Shown in the list while the server has MCP on (mcp.ts mcpOn). */
export function McpSection({ controller }: { controller: AppController }) {
  const api = controller.api;
  const [status, setStatus] = useState<McpStatusOut | null>(null);
  const [unsupported, setUnsupported] = useState(false);
  const [tokens, setTokens] = useState<McpTokenOut[] | null>(null);
  const [name, setName] = useState("Claude Code");
  const [scope, setScope] = useState<McpScope>("read");
  const [expiry, setExpiry] = useState<McpExpiry>(DEFAULT_EXPIRY);
  const [made, setMade] = useState<McpTokenCreated | null>(null);
  const [revoking, setRevoking] = useState<McpTokenOut | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!api) return;
    let live = true;
    api.mcpStatus().then(
      (row) => {
        if (!live) return;
        setStatus(row);
        if (!row.oauth) setName("Claude"); // a server before M195-2: the token is for claude.ai too
      },
      (err: unknown) => {
        if (!live) return;
        if ((err as { status?: number }).status === 404) setUnsupported(true);
        else setError(controller.describe(err));
      },
    );
    api.mcpTokens().then(
      (list) => live && setTokens(list),
      (err: unknown) => live && (err as { status?: number }).status !== 404 && setError(controller.describe(err)),
    );
    return () => {
      live = false;
    };
  }, [api]);

  const create = async () => {
    if (!api || busy || !name.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const created = await api.createMcpToken({ name: name.trim(), scope, expires_in_days: expiry });
      setMade(created);
      setTokens((list) => withNewToken(list, created));
    } catch (err) {
      setError(controller.describe(err));
    } finally {
      setBusy(false);
    }
  };

  const revoke = async (token: McpTokenOut) => {
    setRevoking(null);
    if (!api) return;
    setBusy(true);
    setError(null);
    try {
      await api.revokeMcpToken(token.id);
      setTokens((list) => (list ?? []).filter((row) => row.id !== token.id));
      if (made?.id === token.id) setMade(null);
    } catch (err) {
      setError(controller.describe(err));
    } finally {
      setBusy(false);
    }
  };

  if (unsupported) return <p className="text-sm text-muted">{t("mcp.unsupported")}</p>;
  if (!status) {
    return error ? <p role="alert" className="text-sm text-danger">{error}</p> : <p role="status" className="text-sm text-muted">{t("common.loading")}</p>;
  }
  const endpoint = mcpEndpoint(status.endpoint_url, controller.serverUrl);
  const oauth = status.oauth === true;
  const connections = (tokens ?? []).filter(isConnection);
  const personal = (tokens ?? []).filter((token) => !isConnection(token));
  const list = (rows: McpTokenOut[], empty: string) =>
    tokens === null ? (
      <p className="text-xs text-muted">{t("common.loading")}</p>
    ) : rows.length === 0 ? (
      <p className="text-xs text-muted">{empty}</p>
    ) : (
      <ul className="divide-y divide-line rounded-xl border border-line">
        {rows.map((token) => <TokenRow key={token.id} token={token} busy={busy} onRevoke={setRevoking} />)}
      </ul>
    );
  return (
    <div className="space-y-6 text-sm" data-mcp-settings="">
      <section className="space-y-2">
        <p>{t("mcp.intro")}</p>
        <p className="flex gap-2 rounded-lg bg-warning/10 px-3 py-2 text-xs">
          <ShieldAlert size={16} className="mt-px shrink-0" />
          <span>
            {t("mcp.dataWarning")} {status.allow_private ? t("mcp.privateOn") : t("mcp.privateOff")}
          </span>
        </p>
      </section>
      {!status.enabled ? (
        <p className="text-muted">{t("mcp.off")}</p>
      ) : !status.can_create ? (
        <p className="text-muted">{t("mcp.guest")}</p>
      ) : (
        <>
          <section className="space-y-2">
            <h3 className={HEADING}>{t("mcp.url")}</h3>
            <CopyRow controller={controller} value={endpoint} label={t("mcp.url")} />
          </section>
          {oauth && (
            <section className="space-y-2" aria-label={t("mcp.oauth.title")} data-mcp-oauth-steps="">
              <h3 className={HEADING}>{t("mcp.oauth.title")}</h3>
              <ol className="list-decimal space-y-1 pl-5 text-xs">
                <li>{t("mcp.oauth.step1")}</li>
                <li>{t("mcp.oauth.step2", { url: endpoint })}</li>
                <li>{t("mcp.oauth.step3")}</li>
                <li>{t("mcp.oauth.step4")}</li>
                <li>{t("mcp.oauth.step5")}</li>
              </ol>
              <p className="text-xs text-muted">{t("mcp.oauth.claudeCode")}</p>
              <CopyRow controller={controller} value={claudeCodeCommand(endpoint)} label={t("mcp.oauth.claudeCodeCommand")} />
            </section>
          )}
          <section className="space-y-3" aria-label={t("mcp.create")}>
            <h3 className={HEADING}>{oauth ? t("mcp.createForClients") : t("mcp.create")}</h3>
            {oauth && <p className="text-xs text-muted">{t("mcp.tokenWhy")}</p>}
            <Field label={t("mcp.name")}>
              <Input value={name} maxLength={80} onChange={(e) => setName(e.target.value)} />
            </Field>
            <fieldset className="space-y-1">
              <legend className="text-xs font-medium text-muted">{t("mcp.scope")}</legend>
              {(["read", "read_write"] as const).map((value) => (
                <label key={value} className="flex items-center gap-2">
                  <input type="radio" name="mcp-scope" value={value} checked={scope === value} onChange={() => setScope(value)} />
                  {value === "read" ? t("mcp.scope.read") : t("mcp.scope.readWrite")}
                </label>
              ))}
            </fieldset>
            <Field label={t("mcp.expiry")}>
              <select value={expiry} onChange={(e) => setExpiry(Number(e.target.value) as McpExpiry)} className="h-9 w-full rounded-lg border border-line bg-canvas px-3 text-sm">
                {MCP_EXPIRIES.map((days) => <option key={days} value={days}>{t("mcp.expiryDays", { days })}</option>)}
              </select>
            </Field>
            <Button size="sm" disabled={busy || !name.trim()} onClick={() => void create()}>
              <Plug size={14} /> {t("mcp.create")}
            </Button>
          </section>
        </>
      )}
      {made && (
        <section className="space-y-2 rounded-xl border border-accent/40 bg-accent-soft/50 p-3" aria-label={t("mcp.token")} data-mcp-made="">
          <div className="font-medium">{t("mcp.madeTitle", { name: made.name, scope: scopeLabel(made.scope) })}</div>
          <CopyRow controller={controller} value={made.token} label={t("mcp.token")} />
          <p className="text-xs text-muted">{t("mcp.onlyNow")}</p>
          {oauth ? (
            <div className="space-y-1 pt-1 text-xs">
              <div className="font-medium text-ink">{t("mcp.useToken")}</div>
              <p className="text-muted">{t("mcp.useToken.claudeCode")}</p>
              <CopyRow controller={controller} value={claudeCodeCommand(endpoint, made.token)} label={t("mcp.oauth.claudeCodeCommand")} />
              <p className="text-muted">{t("mcp.useToken.header")}</p>
              <CopyRow controller={controller} value={headerValue(made.token)} label={t("mcp.headerValue")} />
              <p className="text-muted">{t("mcp.useToken.note")}</p>
            </div>
          ) : (
            <div className="space-y-1 pt-1 text-xs">
              <div className="font-medium text-ink">{t("mcp.howTo")}</div>
              <ol className="list-decimal space-y-1 pl-5">
                <li>{t("mcp.step1")}</li>
                <li>{t("mcp.step2", { url: endpoint })}</li>
                <li>{t("mcp.step3")}</li>
                <li>{t("mcp.step4")}</li>
              </ol>
              <CopyRow controller={controller} value={headerValue(made.token)} label={t("mcp.headerValue")} />
              <p className="text-muted">{t("mcp.headersNote")}</p>
            </div>
          )}
        </section>
      )}
      {oauth && (
        <section className="space-y-2" aria-label={t("mcp.connections")} data-mcp-connections="">
          <h3 className={HEADING}>{t("mcp.connections")}</h3>
          {list(connections, t("mcp.connectionsNone"))}
        </section>
      )}
      <section className="space-y-2" aria-label={t("mcp.made")}>
        <h3 className={HEADING}>{t("mcp.made")}</h3>
        {list(oauth ? personal : (tokens ?? []), t("mcp.none"))}
      </section>
      {error && <p role="alert" className="text-sm text-danger">{error}</p>}
      {revoking && (
        <Modal title={t(isConnection(revoking) ? "mcp.disconnectLabel" : "mcp.revokeLabel", { name: revoking.name })} onClose={() => setRevoking(null)}>
          <p className="mt-3 text-sm text-muted">{isConnection(revoking) ? t("mcp.disconnectBody") : t("mcp.revokeBody")}</p>
          <div className="mt-4 flex justify-end gap-2">
            <Button variant="secondary" onClick={() => setRevoking(null)}>{t("common.cancel")}</Button>
            <Button variant="danger" onClick={() => void revoke(revoking)}>{isConnection(revoking) ? t("mcp.disconnect") : t("mcp.revoke")}</Button>
          </div>
        </Modal>
      )}
    </div>
  );
}

/**
 * 管理 → AI: the two switches (PATCH /admin/workspace-settings, audited and announced). This device's settings list
 * follows at once (the others through workspace.settings_updated). A server before M195-1 sends neither field: nothing
 * is shown.
 */
export function McpAdminSection({ controller }: { controller: AppController }) {
  const [settings, setSettings] = useState<AdminWorkspaceSettingsOut | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const api = controller.api;
    if (!api) return;
    let live = true;
    api.adminWorkspaceSettings().then(
      (row) => live && setSettings(row),
      () => live && setSettings(null),
    );
    return () => {
      live = false;
    };
  }, [controller.api]);

  if (!settings || typeof settings.mcp_enabled !== "boolean") return null;

  const save = async (patch: WorkspaceSettingsUpdate) => {
    const api = controller.api;
    if (!api || busy) return;
    const before = settings;
    setSettings({ ...settings, ...patch } as AdminWorkspaceSettingsOut);
    setBusy(true);
    try {
      const row = await api.adminUpdateWorkspaceSettings(patch);
      setSettings(row);
      controller.store.setWorkspaceSettings({ ...controller.store.workspaceSettings, mcp_enabled: row.mcp_enabled, mcp_allow_private: row.mcp_allow_private });
    } catch (error) {
      setSettings(before);
      controller.setError(error);
    } finally {
      setBusy(false);
    }
  };

  const switchRow = (label: string, note: string, checked: boolean, patch: (on: boolean) => WorkspaceSettingsUpdate, disabled = false) => (
    <label className={cn(CARD, "cursor-pointer", disabled && "opacity-60")}>
      <span className="min-w-0 flex-1 text-sm">
        {label}
        <span className="block text-xs text-muted">{note}</span>
      </span>
      <input type="checkbox" role="switch" aria-label={label} className="h-4 w-4 accent-[var(--accent)]" disabled={busy || disabled} checked={checked} onChange={(e) => void save(patch(e.target.checked))} />
    </label>
  );

  const endpoint = mcpEndpoint(null, controller.serverUrl);
  return (
    <section className="space-y-2" aria-label={t("mcp.admin.title")} data-mcp-admin="">
      <h3 className="flex items-center gap-2 text-sm font-semibold">
        <Plug size={16} className="text-muted" /> {t("mcp.admin.title")}
      </h3>
      <p className="text-xs text-muted">{t("mcp.admin.intro")}</p>
      {switchRow(t("mcp.admin.enable"), t("mcp.admin.enableNote"), settings.mcp_enabled, (on) => ({ mcp_enabled: on }))}
      {switchRow(t("mcp.admin.private"), t("mcp.admin.privateNote"), settings.mcp_allow_private === true, (on) => ({ mcp_allow_private: on }), !settings.mcp_enabled)}
      {settings.mcp_enabled && <p className="text-xs text-muted">{t("mcp.admin.endpoint", { url: endpoint })}</p>}
    </section>
  );
}
