/**
 * M195-2 (docs/MCP.md §11.5): the consent page. An AI app (claude.ai's custom connector, Claude Code) asked to connect
 * to Taylis as me; the server's /oauth/authorize sent the browser here (`/connect/<id>`), after the usual sign-in.
 *
 * The page names the app (its own claim), who vouches for that name (the host of its metadata document, or nobody), where
 * the browser goes back to (a warning when that is a program on this computer), who I am here, what it asks for, and that
 * what the AI reads goes to its provider. I allow it (read and write, or read only) or say no; either way the browser
 * goes back to the app. When it cannot be allowed (expired, MCP off, a guest) the page says why and still lets me go back.
 */
import { Plug, ShieldAlert, TriangleAlert } from "lucide-react";
import { type ReactNode, useEffect, useState } from "react";

import type { McpOAuthRequestOut, McpScope } from "../api/types";
import type { AppController } from "../state/app";
import { t } from "../i18n";
import { AuthShell } from "./LoginScreen";
import { clientSource } from "./mcpConsent";
import { Button } from "./primitives";

/** The browser leaves for the app (tests pass their own). */
function leave(url: string): void {
  window.location.assign(url);
}

export function McpConsentScreen({ controller, requestId, navigate = leave }: { controller: AppController; requestId: string; navigate?: (url: string) => void }) {
  const api = controller.api;
  const [request, setRequest] = useState<McpOAuthRequestOut | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [leaving, setLeaving] = useState(false);

  useEffect(() => {
    if (!api) return;
    let live = true;
    api.mcpOAuthRequest(requestId).then(
      (row) => live && setRequest(row),
      (err: unknown) => live && setFailure(controller.describe(err)),
    );
    return () => {
      live = false;
    };
  }, [api, requestId]);

  const answer = async (choice: McpScope | "deny") => {
    if (!api || busy) return;
    setBusy(true);
    setError(null);
    try {
      const { redirect_to } = choice === "deny" ? await api.denyMcpOAuth(requestId) : await api.approveMcpOAuth(requestId, choice);
      setLeaving(true);
      controller.finishConsent();
      navigate(redirect_to);
    } catch (err) {
      setError(controller.describe(err));
      setBusy(false);
    }
  };

  const openTaylis = (
    <Button variant="ghost" className="w-full" disabled={busy} onClick={() => controller.finishConsent()}>
      {t("consent.openTaylis")}
    </Button>
  );

  let body: ReactNode;
  if (leaving) {
    body = <p role="status" className="text-sm text-muted">{t("consent.leaving")}</p>;
  } else if (failure !== null) {
    body = (
      <div className="space-y-4">
        <p role="alert" className="text-sm text-danger">{failure}</p>
        {openTaylis}
      </div>
    );
  } else if (!request) {
    body = <p role="status" className="text-sm text-muted">{t("common.loading")}</p>;
  } else {
    const { client } = request;
    const me = controller.store.me;
    const blocked = request.state === "ready" ? null : request.state === "expired" ? t("consent.expired") : request.state === "mcp_disabled" ? t("mcp.off") : t("mcp.guest");
    body = (
      <div className="space-y-4 text-sm" data-consent-state={request.state}>
        <dl className="space-y-2 rounded-xl border border-line p-3">
          <div>
            <dt className="text-xs text-muted">{t("consent.app")}</dt>
            <dd className="font-medium">{client.name}</dd>
            <dd className="text-xs text-muted">{clientSource(client)}</dd>
          </div>
          <div>
            <dt className="text-xs text-muted">{t("consent.returnsTo")}</dt>
            <dd className="font-medium">{client.redirect_host}</dd>
          </div>
          {me && (
            <div>
              <dt className="text-xs text-muted">{t("consent.as")}</dt>
              <dd className="font-medium">
                {me.display_name} <span className="font-normal text-muted">@{me.username}</span>
              </dd>
            </div>
          )}
        </dl>
        {client.loopback && (
          <p className="flex gap-2 rounded-lg bg-warning/10 px-3 py-2 text-xs" data-consent-loopback="">
            <TriangleAlert size={16} className="mt-px shrink-0" />
            <span>{t("consent.loopback")}</span>
          </p>
        )}
        <div className="space-y-1">
          <div className="text-xs font-semibold text-muted">{t("consent.asks")}</div>
          <ul className="list-disc space-y-0.5 pl-5">
            <li>{t("consent.read")}</li>
            {request.scope === "read_write" && <li>{t("consent.write")}</li>}
          </ul>
        </div>
        <p className="flex gap-2 rounded-lg bg-panel-2 px-3 py-2 text-xs">
          <ShieldAlert size={16} className="mt-px shrink-0" />
          <span>
            {t("consent.data")} {request.allow_private ? t("mcp.privateOn") : t("mcp.privateOff")} {t("consent.later")}
          </span>
        </p>
        {blocked !== null ? (
          <div className="space-y-2">
            <p role="alert" className="text-danger">{blocked}</p>
            <Button variant="secondary" className="w-full" disabled={busy} onClick={() => void answer("deny")}>
              {t("consent.back")}
            </Button>
            {openTaylis}
          </div>
        ) : (
          <div className="space-y-2">
            {request.scope === "read_write" ? (
              <>
                <Button className="w-full" disabled={busy} onClick={() => void answer("read_write")}>
                  {t("consent.allow")}
                </Button>
                <Button variant="secondary" className="w-full" disabled={busy} onClick={() => void answer("read")}>
                  {t("consent.allowRead")}
                </Button>
              </>
            ) : (
              <Button className="w-full" disabled={busy} onClick={() => void answer("read")}>
                {t("consent.allowReadOnly")}
              </Button>
            )}
            <Button variant="ghost" className="w-full text-danger" disabled={busy} onClick={() => void answer("deny")}>
              {t("consent.deny")}
            </Button>
          </div>
        )}
        {error && <p role="alert" className="text-danger">{error}</p>}
      </div>
    );
  }

  return (
    <AuthShell>
      <div className="space-y-4" data-mcp-consent="">
        <div className="flex items-start gap-3">
          <Plug size={20} className="mt-1 shrink-0 text-muted" />
          <div>
            <h1 className="text-lg font-bold tracking-tight">{request ? t("consent.title", { name: request.client.name }) : t("consent.titlePlain")}</h1>
            <p className="mt-1 text-xs text-muted">{t("consent.subtitle")}</p>
          </div>
        </div>
        {body}
      </div>
    </AuthShell>
  );
}
