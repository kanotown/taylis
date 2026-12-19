/**
 * M255 (docs/SITE_GATE.md §6.2): settings → プロフィール → 「自分のサイト」. The sites an administrator registered as mine behind
 * 外部サイトの門番 (each person's site in a folder on the lab's web host): open to everyone, or only to people with a Taylis
 * account. Nothing shows when I have none (or the server is older).
 */
import { ExternalLink, Globe } from "lucide-react";
import { useEffect, useState } from "react";

import type { MySitesOut, SiteOut } from "../api/types";
import type { AppController } from "../state/app";
import { cn } from "./primitives";
import { t } from "../i18n";

export function MySitesSection({ controller, headingClass, cardClass }: { controller: AppController; headingClass: string; cardClass: string }) {
  const [mine, setMine] = useState<MySitesOut | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  useEffect(() => {
    const api = controller.api;
    if (!api) return;
    let live = true;
    Promise.resolve()
      .then(() => api.mySites())
      .then(
      (out) => live && setMine(out && Array.isArray(out.sites) ? out : null),
      () => live && setMine(null), // an older server: no section
    );
    return () => {
      live = false;
    };
  }, [controller.api]);

  if (!mine || mine.sites.length === 0) return null;
  const toggle = async (site: SiteOut, open: boolean) => {
    if (!controller.api) return;
    setBusy(site.id);
    try {
      const saved = await controller.api.updateSite(site.id, { public: open });
      setMine((current) => current && { ...current, sites: current.sites.map((s) => (s.id === saved.id ? saved : s)) });
    } catch (error) {
      controller.setError(error);
    } finally {
      setBusy(null);
    }
  };

  return (
    <section className="space-y-2" data-my-sites="">
      <h3 className={headingClass}>{t("sites.mine")}</h3>
      <p className="text-xs text-muted">{t("sites.mineIntro")}</p>
      {mine.sites.map((site) => (
        <label key={site.id} className={cn(cardClass, "cursor-pointer")} data-my-site={site.folder}>
          <Globe size={18} className="text-muted" />
          <span className="min-w-0 flex-1 text-sm">
            <span className="block truncate font-medium">{site.url ?? `${site.folder}/`}</span>
            <span className="block text-xs text-muted">{site.public ? t("sites.publicNote") : t("sites.membersOnlyNote")}</span>
          </span>
          {site.url && (
            <a href={site.url} target="_blank" rel="noreferrer" className="text-muted hover:text-ink" aria-label={site.url} onClick={(e) => e.stopPropagation()}>
              <ExternalLink size={14} />
            </a>
          )}
          <span className="text-xs">{t("sites.openToEveryone")}</span>
          <input
            type="checkbox"
            role="switch"
            className="h-4 w-4 accent-[var(--accent)]"
            checked={site.public}
            disabled={busy === site.id}
            onChange={(e) => void toggle(site, e.target.checked)}
          />
        </label>
      ))}
      {!mine.enabled && <p className="text-xs text-muted">{t("sites.gateOff")}</p>}
    </section>
  );
}
