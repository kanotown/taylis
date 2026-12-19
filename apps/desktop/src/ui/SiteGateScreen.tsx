/**
 * M255 (docs/SITE_GATE.md §5.2): the way back to a site behind 外部サイトの門番. The gate sent the browser here
 * (`/site-gate?return=…&nonce=…`) and the usual sign-in came first; the page asks the server for a ticket and the browser
 * goes straight back to the page it was opening. When it cannot (the gate is off, guests may not read, an address that is
 * not on the site), the page says why and opens Taylis instead.
 */
import { Globe } from "lucide-react";
import { useEffect, useState } from "react";

import type { AppController } from "../state/app";
import { t } from "../i18n";
import { AuthShell } from "./LoginScreen";
import { Button } from "./primitives";
import { type SiteGateRequest, siteGateHost } from "./siteGate";

/** The browser leaves for the site (tests pass their own). */
function leave(url: string): void {
  window.location.replace(url);
}

export function SiteGateScreen({ controller, request, navigate = leave }: { controller: AppController; request: SiteGateRequest; navigate?: (url: string) => void }) {
  const api = controller.api;
  const [failure, setFailure] = useState<string | null>(null);

  useEffect(() => {
    if (!api) return;
    let live = true;
    api.siteGateTicket(request.returnUrl, request.nonce).then(
      ({ redirect_url }) => {
        if (!live) return;
        controller.finishSiteGate();
        navigate(redirect_url);
      },
      (error: unknown) => live && setFailure(controller.describe(error)),
    );
    return () => {
      live = false;
    };
  }, [api, request.returnUrl, request.nonce]);

  const host = siteGateHost(request);
  return (
    <AuthShell>
      <div className="space-y-4" data-site-gate="">
        <div className="flex items-start gap-3">
          <Globe size={20} className="mt-1 shrink-0 text-muted" />
          <div>
            <h1 className="text-lg font-bold tracking-tight">{t("siteGate.title")}</h1>
            {host && <p className="mt-1 text-xs text-muted">{t("siteGate.subtitle", { host })}</p>}
          </div>
        </div>
        {failure === null ? (
          <p role="status" className="text-sm text-muted">{t("siteGate.leaving")}</p>
        ) : (
          <div className="space-y-4">
            <p role="alert" className="text-sm text-danger">{failure}</p>
            <Button variant="ghost" className="w-full" onClick={() => controller.finishSiteGate()}>
              {t("consent.openTaylis")}
            </Button>
          </div>
        )}
      </div>
    </AuthShell>
  );
}
