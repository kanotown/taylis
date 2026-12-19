/**
 * M255 (docs/SITE_GATE.md §6.2): settings → プロフィール → 「自分のサイト」. The sites an administrator registered as mine behind
 * 外部サイトの門番 (each person's site in a folder on the lab's web host): open to everyone, or only to people with a Taylis
 * account. Nothing shows when I have none (or the server is older).
 *
 * M256 (§11): under each site, its share links: one per person it is sent to, who then reads that site without an account
 * until the link expires or I stop it. A new link is copied at once; an older server (no links) shows an empty list.
 * M257: administration → 「外部サイト」 shows the same panel under every site (an administrator may make and stop any site's links).
 */
import { ChevronDown, ChevronRight, Copy, ExternalLink, Globe, Link2 } from "lucide-react";
import { type FormEvent, useEffect, useState } from "react";

import type { MySitesOut, SiteLinkOut, SiteOut } from "../api/types";
import type { AppController } from "../state/app";
import { dateLabel } from "./format";
import { Button, Input, cn } from "./primitives";
import { t } from "../i18n";

const SELECT = "h-8 rounded-lg border border-line bg-canvas px-2 text-xs";
/** How long a new link lasts, in days (0: until stopped). */
const LINK_DAYS = [7, 30, 90, 365, 0] as const;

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
        <div key={site.id} className="space-y-1" data-my-site={site.folder}>
          <label className={cn(cardClass, "cursor-pointer")}>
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
          <SiteLinks controller={controller} site={site} />
        </div>
      ))}
      {!mine.enabled && <p className="text-xs text-muted">{t("sites.gateOff")}</p>}
    </section>
  );
}

/** 「12月19日(土) まで」, 「期限なし」 or 「期限切れ」. */
function linkExpiry(link: SiteLinkOut, now: number): { text: string; expired: boolean } {
  if (!link.expires_at) return { text: t("sites.linkNoExpiry"), expired: false };
  if (Date.parse(link.expires_at) <= now) return { text: t("sites.linkExpired"), expired: true };
  return { text: t("sites.linkUntil", { date: dateLabel(link.expires_at) }), expired: false };
}

export function SiteLinks({ controller, site, className = "pl-8" }: { controller: AppController; site: SiteOut; className?: string }) {
  const api = controller.api;
  const [open, setOpen] = useState(false);
  const [links, setLinks] = useState<SiteLinkOut[] | null>(null);
  const [label, setLabel] = useState("");
  const [days, setDays] = useState<number>(90);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!open || links !== null || !api) return;
    let live = true;
    Promise.resolve()
      .then(() => api.siteLinks(site.id))
      .then(
        (rows) => live && setLinks(Array.isArray(rows) ? rows : []),
        (error) => {
          if (!live) return;
          setLinks([]);
          controller.setError(error);
        },
      );
    return () => {
      live = false;
    };
  }, [open, links, api, site.id, controller]);

  const create = async (event: FormEvent) => {
    event.preventDefault();
    const text = label.trim();
    if (!api || !text) return;
    setBusy(true);
    try {
      const made = await api.createSiteLink(site.id, { label: text, expires_in_days: days || null });
      setLinks((current) => [made, ...(current ?? [])]);
      setLabel("");
      if (made.url) void controller.copyToClipboard(made.url, t("sites.linkMadeCopied"));
    } catch (error) {
      controller.setError(error);
    } finally {
      setBusy(false);
    }
  };

  const stop = async (link: SiteLinkOut) => {
    if (!api || !window.confirm(t("sites.linkStopConfirm", { label: link.label }))) return;
    try {
      await api.deleteSiteLink(site.id, link.id);
      setLinks((current) => current && current.filter((row) => row.id !== link.id));
    } catch (error) {
      controller.setError(error);
    }
  };

  const now = Date.now();
  return (
    <div className={className} data-site-links={site.folder}>
      <button
        type="button"
        className="inline-flex items-center gap-1 text-xs text-muted hover:text-ink"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
      >
        {open ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
        <Link2 size={12} />
        {t("sites.links")}
      </button>
      {open && (
        <div className="mt-2 space-y-3 rounded-lg border border-line p-3">
          <p className="text-xs text-muted">{t("sites.linksIntro")}</p>
          {site.public && <p className="text-xs text-muted">{t("sites.linksPublic")}</p>}
          {links === null ? null : links.length === 0 ? (
            <p className="text-xs text-muted">{t("sites.linksEmpty")}</p>
          ) : (
            <ul className="space-y-2">
              {links.map((link) => {
                const { text, expired } = linkExpiry(link, now);
                return (
                  <li key={link.id} className="flex items-center gap-2" data-site-link={link.label}>
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-sm">{link.label}</span>
                      <span className={cn("block text-xs", expired ? "text-danger" : "text-muted")}>
                        {link.url ? text : t("sites.linkNoUrl")}
                      </span>
                    </span>
                    {link.url && !expired && (
                      <Button size="sm" variant="secondary" onClick={() => void controller.copyToClipboard(link.url!, t("app.linkCopied"))}>
                        <Copy size={12} />
                        {t("sites.linkCopy")}
                      </Button>
                    )}
                    <Button size="sm" variant="ghost" onClick={() => void stop(link)}>
                      {t("sites.linkStop")}
                    </Button>
                  </li>
                );
              })}
            </ul>
          )}
          <form className="flex flex-wrap items-center gap-2" onSubmit={(event) => void create(event)}>
            <Input
              value={label}
              onChange={(event) => setLabel(event.target.value)}
              placeholder={t("sites.linkLabelPlaceholder")}
              aria-label={t("sites.linkLabel")}
              maxLength={60}
              className="h-8 min-w-0 flex-1 text-xs"
            />
            <select className={SELECT} value={days} aria-label={t("sites.linkExpiry")} onChange={(event) => setDays(Number(event.target.value))}>
              {LINK_DAYS.map((value) => (
                <option key={value} value={value}>
                  {t(`sites.linkDays.${value}`)}
                </option>
              ))}
            </select>
            <Button type="submit" size="sm" disabled={busy || !label.trim()}>
              {t("sites.linkCreate")}
            </Button>
          </form>
        </div>
      )}
    </div>
  );
}
