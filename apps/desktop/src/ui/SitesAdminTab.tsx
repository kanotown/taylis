/**
 * M255 (docs/SITE_GATE.md §6.1, §8): administration → 「外部サイト」. 外部サイトの門番 guards a website on another host (the
 * lab's own pages, each person's site in a folder): only people with a Taylis account may read it, unless the owner of a
 * site opens it to everyone. Here: the gate's address, its key (made here, shown once, pasted into the gate's config.php
 * with this server's address), whether guests may read, how long a sign-in lasts, the switch, and the sites (folder,
 * owner, open or not), each with its share links (M257, the panel of 「自分のサイト」). Administrators only (integrations.manage).
 */
import { Copy, ExternalLink, Globe, KeyRound, Plus, Trash2 } from "lucide-react";
import { type FormEvent, useEffect, useState } from "react";

import type { SiteGateKeyOut, SiteGateSettingsOut, SiteOut } from "../api/types";
import type { AppController } from "../state/app";
import { fullTimestamp } from "./format";
import { Badge, Button, Field, Input } from "./primitives";
import { SiteLinks } from "./MySites";
import { gateConfigSnippet, sessionLabel } from "./siteGate";
import { t } from "../i18n";

const SELECT = "h-9 rounded-lg border border-line bg-canvas px-3 text-sm";
const SESSION_HOURS = [1, 8, 24, 72, 168, 336] as const;
const FOLDER = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/;

export function SitesAdminTab({ controller }: { controller: AppController }) {
  const [settings, setSettings] = useState<SiteGateSettingsOut | null>(null);
  const [sites, setSites] = useState<SiteOut[] | null>(null);
  const [baseUrl, setBaseUrl] = useState("");
  const [key, setKey] = useState<SiteGateKeyOut | null>(null);
  const [folder, setFolder] = useState("");
  const [ownerId, setOwnerId] = useState("");
  const [busy, setBusy] = useState(false);

  const load = async () => {
    if (!controller.api) return;
    try {
      const [s, list] = await Promise.all([controller.api.adminSiteGate(), controller.api.adminSites()]);
      setSettings(s);
      setSites(list);
      setBaseUrl(s.base_url ?? "");
    } catch (error) {
      controller.setError(error);
    }
  };
  useEffect(() => {
    void load();
  }, [controller.api]);

  const run = async (work: () => Promise<unknown>): Promise<boolean> => {
    setBusy(true);
    try {
      await work();
      await load();
      return true;
    } catch (error) {
      controller.setError(error);
      return false;
    } finally {
      setBusy(false);
    }
  };

  if (!settings || !sites) return <p className="mt-4 text-sm text-muted">{t("common.loading")}</p>;
  const api = controller.api!;
  const people = [...controller.store.users.values()]
    .filter((u) => !u.deactivated_at && u.role !== "bot")
    .sort((a, b) => a.display_name.localeCompare(b.display_name));
  const ownerName = (id: string) => {
    const user = controller.store.users.get(id);
    return user ? `${user.display_name} (@${user.username})` : "?";
  };
  const saveBaseUrl = (e: FormEvent) => {
    e.preventDefault();
    void run(() => api.adminUpdateSiteGate({ base_url: baseUrl.trim() }));
  };
  const makeKey = async () => {
    if (settings.has_key && !window.confirm(t("sitesAdmin.rotateConfirm"))) return;
    await run(async () => setKey(await api.adminMakeSiteGateKey()));
  };
  const addSite = (e: FormEvent) => {
    e.preventDefault();
    const name = folder.trim();
    if (!FOLDER.test(name) || !ownerId) return;
    void run(async () => {
      await api.adminCreateSite({ folder: name, owner_id: ownerId, public: false });
      setFolder("");
      setOwnerId("");
    });
  };
  const ready = settings.base_url !== null && settings.has_key;

  return (
    <div className="mt-4 space-y-6" data-sites-admin="">
      <section className="space-y-3">
        <p className="text-xs text-muted">{t("sitesAdmin.intro")}</p>
        <form className="flex items-end gap-2" onSubmit={saveBaseUrl}>
          <div className="min-w-0 flex-1">
            <Field label={t("sitesAdmin.baseUrl")} hint={t("sitesAdmin.baseUrlHint")}>
              <Input value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} placeholder="https://sites.example.org" autoCapitalize="off" data-site-gate-base-url="" />
            </Field>
          </div>
          <Button type="submit" size="sm" variant="secondary" disabled={busy || baseUrl.trim() === (settings.base_url ?? "")}>
            {t("common.save")}
          </Button>
        </form>

        <div className="flex flex-wrap items-center gap-2 text-sm">
          <KeyRound size={14} className="text-muted" />
          <span>{settings.has_key && settings.key_created_at ? t("sitesAdmin.keyMade", { when: fullTimestamp(settings.key_created_at) }) : t("sitesAdmin.noKey")}</span>
          <Button size="sm" variant="secondary" className="ml-auto" disabled={busy} onClick={() => void makeKey()} data-site-gate-make-key="">
            {settings.has_key ? t("sitesAdmin.rotateKey") : t("sitesAdmin.makeKey")}
          </Button>
        </div>
        {key && (
          <div className="space-y-2 rounded-xl border border-line bg-panel-2 p-3 text-sm" data-site-gate-key="">
            <div className="font-medium">{t("sitesAdmin.keyOnce")}</div>
            <pre className="overflow-x-auto rounded bg-canvas px-2 py-1.5 font-mono text-xs">{gateConfigSnippet(controller.serverUrl, settings.base_url ?? "https://sites.example.org", key.secret)}</pre>
            <div className="flex gap-2">
              <Button size="sm" variant="secondary" onClick={() => void controller.copyToClipboard(gateConfigSnippet(controller.serverUrl, settings.base_url ?? "", key.secret))}>
                <Copy size={14} /> {t("sitesAdmin.copyConfig")}
              </Button>
              <Button size="sm" variant="ghost" onClick={() => setKey(null)}>{t("common.close")}</Button>
            </div>
            <p className="text-xs text-muted">{t("sitesAdmin.keyNote")}</p>
          </div>
        )}

        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            className="h-4 w-4 accent-[var(--accent)]"
            checked={settings.allow_guests}
            disabled={busy}
            data-site-gate-guests=""
            onChange={(e) => void run(() => api.adminUpdateSiteGate({ allow_guests: e.target.checked }))}
          />
          {t("sitesAdmin.allowGuests")}
        </label>
        <label className="flex items-center gap-2 text-sm">
          <span>{t("sitesAdmin.sessionHours")}</span>
          <select
            className={SELECT}
            value={settings.session_hours}
            disabled={busy}
            onChange={(e) => void run(() => api.adminUpdateSiteGate({ session_hours: Number(e.target.value) }))}
          >
            {[...new Set([...SESSION_HOURS, settings.session_hours])].sort((a, b) => a - b).map((hours) => (
              <option key={hours} value={hours}>{sessionLabel(hours)}</option>
            ))}
          </select>
        </label>
        <label className="flex items-center gap-2 text-sm font-medium">
          <input
            type="checkbox"
            role="switch"
            className="h-4 w-4 accent-[var(--accent)]"
            checked={settings.enabled}
            disabled={busy || (!settings.enabled && !ready)}
            data-site-gate-enabled=""
            onChange={(e) => void run(() => api.adminUpdateSiteGate({ enabled: e.target.checked }))}
          />
          {t("sitesAdmin.enabled")}
        </label>
        {!ready && <p className="text-xs text-muted">{t("sitesAdmin.notReady")}</p>}
      </section>

      <section className="space-y-2" aria-label={t("sitesAdmin.sites")}>
        <h3 className="text-sm font-semibold">{t("sitesAdmin.sites")}</h3>
        <p className="text-xs text-muted">{t("sitesAdmin.sitesIntro")}</p>
        {sites.length === 0 ? (
          <p className="text-xs text-muted">{t("sitesAdmin.none")}</p>
        ) : (
          <ul className="divide-y divide-line rounded-xl border border-line">
            {sites.map((site) => (
              <li key={site.id} data-admin-site={site.folder} className="space-y-1 px-3 py-2 text-sm">
                <div className="flex flex-wrap items-center gap-2">
                  <Globe size={14} className="shrink-0 text-muted" />
                  <span className="font-mono">{site.folder}/</span>
                  <span className="min-w-0 flex-1 truncate text-muted">{ownerName(site.owner_id)}</span>
                  {site.public ? <Badge tone="accent">{t("sites.public")}</Badge> : <Badge>{t("sites.membersOnly")}</Badge>}
                  <label className="flex items-center gap-1 text-xs">
                    <input
                      type="checkbox"
                      className="h-4 w-4 accent-[var(--accent)]"
                      checked={site.public}
                      disabled={busy}
                      onChange={(e) => void run(() => api.updateSite(site.id, { public: e.target.checked }))}
                    />
                    {t("sites.openToEveryone")}
                  </label>
                  {site.url && (
                    <a href={site.url} target="_blank" rel="noreferrer" className="text-muted hover:text-ink" title={site.url} aria-label={site.url}>
                      <ExternalLink size={14} />
                    </a>
                  )}
                  <Button
                    size="sm"
                    variant="ghost"
                    aria-label={t("common.delete")}
                    disabled={busy}
                    onClick={() => {
                      if (window.confirm(t("sitesAdmin.deleteConfirm", { folder: site.folder }))) void run(() => api.adminDeleteSite(site.id));
                    }}
                  >
                    <Trash2 size={14} />
                  </Button>
                </div>
                <SiteLinks controller={controller} site={site} className="pl-6" />
              </li>
            ))}
          </ul>
        )}
        <form className="flex flex-wrap items-end gap-2" onSubmit={addSite} data-site-add="">
          <Field label={t("sitesAdmin.folder")}>
            <Input value={folder} onChange={(e) => setFolder(e.target.value)} placeholder="tanaka" autoCapitalize="off" className="w-40" />
          </Field>
          <Field label={t("sitesAdmin.owner")}>
            <select className={SELECT} value={ownerId} onChange={(e) => setOwnerId(e.target.value)}>
              <option value="">{t("sitesAdmin.pickOwner")}</option>
              {people.map((user) => (
                <option key={user.id} value={user.id}>{user.display_name} (@{user.username})</option>
              ))}
            </select>
          </Field>
          <Button type="submit" size="sm" disabled={busy || !FOLDER.test(folder.trim()) || !ownerId}>
            <Plus size={14} /> {t("sitesAdmin.add")}
          </Button>
        </form>
      </section>
    </div>
  );
}
