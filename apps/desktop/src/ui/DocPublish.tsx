/**
 * M236 (docs/WIKI.md §34.3-17, §34.25): 「リンクで公開」 — a Docs page for anyone holding its link, read only, without
 * signing in (U5: the drive's external links' model). The page's ⋯ opens the dialog for those with full access: a new
 * link (expiry 1 / 7 / 30 / 90 days, a date, or none when the workspace allows it; 30 days by default; an optional
 * password, required when the workspace says so; 「子ページも含める」; who it is for), its address shown once to copy
 * (only its hash is kept), and the page's links that are not revoked — their state, expiry, last use, the events and
 * 「取り消す」. Everyone with full access manages all of the page's links. The page bar's 🌐 (PublicMark) tells every
 * reader the page is public.
 *
 * AdminDocLinks is 「管理 → ドキュメント」's part: the workspace's switch, the longest expiry, whether a password is
 * required and every link (titles only, never the pages' bodies).
 */
import { Check, Copy, Globe, History, KeyRound, Link2, Loader2, ShieldOff } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { describeError } from "../api/errors";
import type { WikiLinkPolicyOut, WikiPageLinksOut, WikiShareEventOut, WikiShareLinkCreatedOut, WikiShareLinkOut, WikiShareSettingsOut, WikiShareSettingsPatch } from "../api/types";
import { choiceKey, choiceLabel, defaultChoice, type ExpiryChoice, expiresAt, expiryChoices, formProblem, localDay, maxDate, shareUrl, stateLabel } from "../drive/shares";
import type { AppController } from "../state/app";
import { sinceLabel } from "./format";
import { Badge, Button, cn, Field, Input, Modal } from "./primitives";
import { t } from "../i18n";

const SELECT = "h-9 w-full rounded-lg border border-line bg-canvas px-2 text-sm text-ink";

/** The page bar's 🌐: a public link shows this page (a button for those who manage the links). */
export function PublicMark({ onOpen }: { onOpen: (() => void) | null }) {
  const label = t("docs.publish.badge");
  if (!onOpen) {
    return (
      <span className="inline-flex shrink-0 items-center text-accent" title={label} aria-label={label} data-page-public="">
        <Globe size={14} />
      </span>
    );
  }
  return (
    <button type="button" onClick={onOpen} title={label} aria-label={label} data-page-public="" className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-accent hover:bg-ink/6">
      <Globe size={14} />
    </button>
  );
}

/** The dialog's message when no link can be made here, or null. */
export function publishBlocked(policy: WikiLinkPolicyOut): string | null {
  if (!policy.enabled) return t("docs.publish.disabled");
  if (!policy.can_share) return t("docs.publish.cannot");
  return null;
}

export function DocPublishDialog({ controller, page, onClose, onChanged }: {
  controller: AppController;
  page: { id: string; title: string };
  onClose: () => void;
  /** A link was made or revoked (the page bar's 🌐 reads the page again). */
  onChanged: () => void;
}) {
  const [data, setData] = useState<WikiPageLinksOut | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [created, setCreated] = useState<WikiShareLinkCreatedOut | null>(null);
  const load = useCallback(async () => {
    const api = controller.api;
    if (!api) return;
    try {
      setData(await api.wikiPageLinks(page.id));
      setError(null);
    } catch (failure) {
      setError(describeError(failure));
    }
  }, [controller.api, page.id]);
  useEffect(() => {
    void load();
  }, [load]);
  const blocked = data ? publishBlocked(data.policy) : null;
  return (
    <Modal onClose={onClose} title={t("docs.publish.title", { title: page.title || t("docs.untitled") })} description={t("docs.publish.description")} growsDown className="w-[600px]">
      {error && <p role="alert" className="mt-3 text-sm text-danger">{error}</p>}
      {data === null && !error ? (
        <div className="flex justify-center py-8 text-muted"><Loader2 size={18} className="animate-spin" /></div>
      ) : data ? (
        <>
          {created ? (
            <CreatedLink controller={controller} created={created} onAnother={() => setCreated(null)} />
          ) : blocked ? (
            <p data-publish-blocked="" className="mt-4 flex items-start gap-2 rounded-xl border border-line px-3 py-2.5 text-sm text-muted">
              <ShieldOff size={16} className="mt-0.5 shrink-0" /> {blocked}
            </p>
          ) : (
            <NewLinkForm
              controller={controller}
              pageId={page.id}
              policy={data.policy}
              onCreated={(made) => {
                setCreated(made);
                onChanged();
                void load();
              }}
            />
          )}
          <PublicLinkList
            controller={controller}
            links={data.links}
            title={t("docs.publish.existing", { count: data.links.length })}
            onRevoked={() => {
              onChanged();
              void load();
            }}
          />
        </>
      ) : null}
      <div className="mt-4 flex justify-end">
        <Button variant="secondary" onClick={onClose}>{t("common.close")}</Button>
      </div>
    </Modal>
  );
}

function NewLinkForm({ controller, pageId, policy, onCreated }: {
  controller: AppController;
  pageId: string;
  policy: WikiLinkPolicyOut;
  onCreated: (created: WikiShareLinkCreatedOut) => void;
}) {
  const choices = expiryChoices(policy);
  const [choice, setChoice] = useState<ExpiryChoice>(() => defaultChoice(policy));
  const [date, setDate] = useState(() => localDay(new Date(Date.now() + policy.default_days * 86_400_000)));
  const [usePassword, setUsePassword] = useState(policy.password_required);
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [subtree, setSubtree] = useState(false);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const needsPassword = usePassword || policy.password_required;

  const submit = async () => {
    const api = controller.api;
    if (!api) return;
    const expiry = expiresAt(choice, date, policy);
    const wrong = formProblem({ usePassword, password, limit: "", note }, policy, expiry);
    if (wrong) {
      setProblem(wrong);
      return;
    }
    setBusy(true);
    setProblem(null);
    try {
      onCreated(await api.createWikiPageLink(pageId, {
        expires_at: expiry ?? null,
        subtree,
        ...(needsPassword ? { password } : {}),
        ...(note.trim() ? { note: note.trim() } : {}),
      }));
    } catch (failure) {
      setProblem(describeError(failure));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form data-publish-form="" className="mt-4 space-y-3 rounded-xl border border-line p-3" onSubmit={(event) => { event.preventDefault(); void submit(); }}>
      <strong className="block text-sm">{t("drive.share.newLink")}</strong>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label={t("drive.share.expiry")}>
          <select aria-label={t("drive.share.expiry")} className={SELECT} value={choiceKey(choice)} onChange={(event) => setChoice(choices.find((c) => choiceKey(c) === event.target.value) ?? choice)}>
            {choices.map((c) => <option key={choiceKey(c)} value={choiceKey(c)}>{choiceLabel(c)}</option>)}
          </select>
        </Field>
        {choice.kind === "date" && (
          <Field label={t("drive.share.expiryDate")}>
            <Input type="date" aria-label={t("drive.share.expiryDate")} value={date} min={localDay(new Date(Date.now() + 86_400_000))} max={maxDate(policy) || undefined} onChange={(event) => setDate(event.target.value)} />
          </Field>
        )}
      </div>
      <label className="flex items-start gap-2 text-sm">
        <input type="checkbox" data-publish-subtree="" className="mt-0.5 h-4 w-4 accent-[var(--accent)]" checked={subtree} onChange={(event) => setSubtree(event.target.checked)} />
        <span>
          {t("docs.publish.subtree")}
          <span className="block text-xs text-muted">{subtree ? t("docs.publish.subtreeHint") : t("docs.publish.pageHint")}</span>
        </span>
      </label>
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" className="h-4 w-4 accent-[var(--accent)]" checked={needsPassword} disabled={policy.password_required} onChange={(event) => setUsePassword(event.target.checked)} />
        {t("drive.share.usePassword")}
        {policy.password_required && <span className="text-xs text-muted">{t("drive.share.passwordRequired")}</span>}
      </label>
      {needsPassword && (
        <div className="flex items-center gap-2">
          <Input type={showPassword ? "text" : "password"} autoComplete="new-password" aria-label={t("drive.share.password")} placeholder={t("drive.share.passwordPlaceholder")} value={password} onChange={(event) => setPassword(event.target.value)} className="flex-1" />
          <Button type="button" size="sm" variant="ghost" aria-pressed={showPassword} onClick={() => setShowPassword((value) => !value)}>{showPassword ? t("drive.share.hidePassword") : t("drive.share.showPassword")}</Button>
        </div>
      )}
      <Field label={t("drive.share.note")}>
        <Input maxLength={80} aria-label={t("drive.share.note")} placeholder={t("drive.share.notePlaceholder")} value={note} onChange={(event) => setNote(event.target.value)} />
      </Field>
      {problem && <p role="alert" className="text-sm text-danger">{problem}</p>}
      <div className="flex items-center justify-between gap-3">
        <p className="text-xs text-muted">{t("docs.publish.hidden")}</p>
        <Button type="submit" disabled={busy}>{busy ? <Loader2 size={14} className="animate-spin" /> : <Globe size={14} />} {t("drive.share.create")}</Button>
      </div>
    </form>
  );
}

function CreatedLink({ controller, created, onAnother }: { controller: AppController; created: WikiShareLinkCreatedOut; onAnother: () => void }) {
  const url = shareUrl(controller.api?.baseUrl ?? "", created.url);
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    if (await controller.copyToClipboard(url, t("drive.share.copied"))) setCopied(true);
  };
  return (
    <section data-publish-created="" aria-label={t("drive.share.createdTitle")} className="mt-4 space-y-2 rounded-xl border border-line p-3">
      <strong className="block text-sm">{t("drive.share.createdTitle")}</strong>
      <div className="flex items-center gap-2">
        <Input readOnly value={url} aria-label={t("drive.share.url")} onFocus={(event) => event.currentTarget.select()} className="flex-1 font-mono text-[12.5px]" />
        <Button onClick={() => void copy()}>{copied ? <Check size={14} /> : <Copy size={14} />} {copied ? t("drive.share.copiedShort") : t("drive.share.copy")}</Button>
      </div>
      <p className="text-xs text-muted">{t("drive.share.onlyNow")}</p>
      {created.link.has_password && <p className="text-xs text-muted">{t("drive.share.sendPasswordApart")}</p>}
      <Button size="sm" variant="ghost" onClick={onAnother}>{t("drive.share.another")}</Button>
    </section>
  );
}

export function PublicLinkList({ controller, links, title, showPage = false, revoke, onRevoked }: {
  controller: AppController;
  links: WikiShareLinkOut[];
  title: string;
  /** The page's title on each row (the administrators' list of every page). */
  showPage?: boolean;
  /** How to revoke (the administrators' route); the page's by default. */
  revoke?: (link: WikiShareLinkOut) => Promise<void>;
  onRevoked: (link: WikiShareLinkOut) => void;
}) {
  const [confirm, setConfirm] = useState<WikiShareLinkOut | null>(null);
  const [events, setEvents] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const me = controller.store.me?.id;
  const doRevoke = async (link: WikiShareLinkOut) => {
    const api = controller.api;
    if (!api) return;
    setBusy(true);
    try {
      if (revoke) await revoke(link);
      else await api.revokeWikiLink(link.id);
      controller.setNotice(t("drive.share.revoked"));
      setConfirm(null);
      onRevoked(link);
    } catch (failure) {
      controller.setError(failure);
    } finally {
      setBusy(false);
    }
  };
  return (
    <section aria-label={title} className="mt-4">
      <h3 className="mb-2 text-sm font-semibold">{title}</h3>
      {links.length === 0 ? (
        <p className="text-sm text-muted">{t("drive.share.none")}</p>
      ) : (
        <ul className="divide-y divide-line rounded-xl border border-line">
          {links.map((link) => (
            <li key={link.id} data-publish-link={link.state} className="px-3 py-2 text-[13px]">
              <div className="flex items-start gap-2">
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <strong className="truncate font-semibold">{showPage ? link.page_title || t("docs.untitled") : link.note || t("drive.share.untitled")}</strong>
                    {link.state !== "active" && <Badge tone={link.state === "paused" ? "neutral" : "danger"}>{stateLabel(link.state)}</Badge>}
                    {link.has_password && <KeyRound size={12} className="text-muted" aria-label={t("drive.share.hasPassword")} />}
                    {link.subtree && <span data-publish-subtree-mark="" className="rounded-full bg-panel-2 px-1.5 text-[11px] text-muted">{t("docs.publish.withSubtree")}</span>}
                  </div>
                  <div className="mt-0.5 text-[11.5px] text-muted">
                    {[
                      showPage && link.note ? link.note : null,
                      link.expires_at ? t("drive.share.until", { at: sinceLabel(link.expires_at) }) : t("drive.share.noExpiry"),
                      link.last_used_at ? t("drive.share.lastUsed", { at: sinceLabel(link.last_used_at) }) : t("drive.share.neverUsed"),
                      link.created_by !== me ? t("drive.share.by", { name: link.created_by_name }) : null,
                    ].filter(Boolean).join(" · ")}
                  </div>
                  {link.state === "paused" && <p className="mt-0.5 text-[11.5px] text-muted">{t("docs.publish.pausedHint")}</p>}
                </div>
                {link.can_revoke && (
                  <Button size="sm" variant="ghost" aria-expanded={events === link.id} onClick={() => setEvents((open) => (open === link.id ? null : link.id))}><History size={13} /> {t("drive.share.events")}</Button>
                )}
                {link.can_revoke && <Button size="sm" variant="ghost" className="text-danger" onClick={() => setConfirm(link)}>{t("drive.share.revoke")}</Button>}
              </div>
              {events === link.id && <EventList controller={controller} linkId={link.id} />}
            </li>
          ))}
        </ul>
      )}
      {confirm && (
        <Modal onClose={() => setConfirm(null)} title={t("drive.share.revokeTitle")} description={t("docs.publish.revokeText", { title: confirm.page_title || t("docs.untitled") })}>
          <div className="mt-5 flex justify-end gap-2">
            <Button variant="secondary" onClick={() => setConfirm(null)}>{t("common.cancel")}</Button>
            <Button variant="danger" disabled={busy} onClick={() => void doRevoke(confirm)}>{t("drive.share.revoke")}</Button>
          </div>
        </Modal>
      )}
    </section>
  );
}

function EventList({ controller, linkId }: { controller: AppController; linkId: string }) {
  const [rows, setRows] = useState<WikiShareEventOut[] | null>(null);
  const [cursor, setCursor] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(async (after: string | null) => {
    const api = controller.api;
    if (!api) return;
    try {
      const page = await api.wikiLinkEvents(linkId, after);
      setRows((held) => [...(after ? held ?? [] : []), ...page.events]);
      setCursor(page.next_cursor ?? null);
    } catch (failure) {
      setError(describeError(failure));
    }
  }, [controller.api, linkId]);
  useEffect(() => {
    void load(null);
  }, [load]);
  if (error) return <p role="alert" className="mt-2 text-xs text-danger">{error}</p>;
  if (rows === null) return <div className="mt-2 text-muted"><Loader2 size={14} className="animate-spin" /></div>;
  if (rows.length === 0) return <p className="mt-2 text-xs text-muted">{t("drive.share.noEvents")}</p>;
  return (
    <div className="mt-2">
      <ul data-publish-events="" className="space-y-0.5 text-[11.5px] text-muted">
        {rows.map((row) => (
          <li key={row.id} className="flex gap-2">
            <span className="w-28 shrink-0 tabular-nums">{sinceLabel(row.created_at)}</span>
            <span className={cn("w-28 shrink-0", row.kind === "open" ? "text-ink" : "text-danger")}>{t(`drive.share.event.${row.kind}` as const)}</span>
            <span className="min-w-0 flex-1 truncate" title={row.user_agent ?? undefined}>{[row.page_title, row.ip, row.user_agent].filter(Boolean).join(" · ")}</span>
          </li>
        ))}
      </ul>
      {cursor && <Button size="sm" variant="ghost" onClick={() => void load(cursor)}>{t("drive.share.moreEvents")}</Button>}
      <p className="mt-1 text-[11px] text-muted">{t("drive.share.eventsHint")}</p>
    </div>
  );
}

const CARD = "flex items-center gap-3 rounded-xl border border-line px-3 py-2";
const MAX_DAYS = [7, 30, 90, 180, 365];

/** 「管理 → ドキュメント」: the public links' switches and every link (docs.admin). */
export function AdminDocLinks({ controller }: { controller: AppController }) {
  const [settings, setSettings] = useState<WikiShareSettingsOut | null>(null);
  const [links, setLinks] = useState<WikiShareLinkOut[] | null>(null);
  const [cursor, setCursor] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const load = useCallback(async (after: string | null) => {
    const api = controller.api;
    if (!api) return;
    try {
      const [found, page] = await Promise.all([after ? Promise.resolve(null) : api.adminWikiLinkSettings(), api.adminWikiLinks(after)]);
      if (found) setSettings(found);
      setLinks((held) => [...(after ? held ?? [] : []), ...page.links]);
      setCursor(page.next_cursor ?? null);
      setError(null);
    } catch (failure) {
      setError(describeError(failure));
    }
  }, [controller.api]);
  useEffect(() => {
    void load(null);
  }, [load]);
  const save = async (patch: WikiShareSettingsPatch) => {
    const api = controller.api;
    if (!api) return;
    setBusy(true);
    try {
      setSettings(await api.updateAdminWikiLinkSettings(patch));
      controller.setNotice(t("admin.docLinks.saved"));
      void load(null);
    } catch (failure) {
      controller.setError(failure);
    } finally {
      setBusy(false);
    }
  };
  if (error) return <p role="alert" className="py-3 text-sm text-danger">{error}</p>;
  if (!settings || !links) return <div className="flex justify-center py-6 text-muted"><Loader2 size={18} className="animate-spin" /></div>;
  const days = settings.link_max_days;
  const choices = days !== null && days !== undefined && !MAX_DAYS.includes(days) ? [...MAX_DAYS, days].sort((a, b) => a - b) : MAX_DAYS;
  return (
    <section aria-label={t("admin.docLinks.title")} data-admin-doc-links="" className="space-y-3">
      <h3 className="flex items-center gap-2 text-sm font-semibold"><Link2 size={15} className="text-muted" /> {t("admin.docLinks.title")}</h3>
      <p className="text-xs text-muted">{t("admin.docLinks.description")}</p>
      <label className={cn(CARD, "cursor-pointer")}>
        <span className="min-w-0 flex-1 text-sm">
          {t("admin.docLinks.enabled")}
          <span className="block text-xs text-muted">{t("admin.driveLinks.enabledNote")}</span>
        </span>
        <input type="checkbox" role="switch" aria-label={t("admin.docLinks.enabled")} className="h-4 w-4 accent-[var(--accent)]" disabled={busy} checked={settings.links_enabled} onChange={(event) => void save({ links_enabled: event.target.checked })} />
      </label>
      <label className={CARD}>
        <span className="min-w-0 flex-1 text-sm">
          {t("admin.driveLinks.maxDays")}
          <span className="block text-xs text-muted">{t("admin.driveLinks.maxDaysNote", { days: settings.default_days })}</span>
        </span>
        <select aria-label={t("admin.driveLinks.maxDays")} className="h-8 rounded-lg border border-line bg-canvas px-2 text-sm" disabled={busy} value={days === null || days === undefined ? "none" : String(days)} onChange={(event) => void save({ link_max_days: event.target.value === "none" ? null : Number(event.target.value) })}>
          {choices.map((n) => <option key={n} value={String(n)}>{t("drive.share.expiryDays", { count: n })}</option>)}
          <option value="none">{t("admin.driveLinks.noMax")}</option>
        </select>
      </label>
      <label className={cn(CARD, "cursor-pointer")}>
        <span className="min-w-0 flex-1 text-sm">
          {t("admin.driveLinks.password")}
          <span className="block text-xs text-muted">{t("admin.driveLinks.passwordNote")}</span>
        </span>
        <input type="checkbox" role="switch" aria-label={t("admin.driveLinks.password")} className="h-4 w-4 accent-[var(--accent)]" disabled={busy} checked={settings.link_password_required} onChange={(event) => void save({ link_password_required: event.target.checked })} />
      </label>
      <PublicLinkList
        controller={controller}
        links={links}
        showPage
        title={t("admin.docLinks.all", { count: links.length })}
        revoke={async (link) => { await controller.api?.adminRevokeWikiLink(link.id); }}
        onRevoked={(gone) => setLinks((held) => (held ?? []).filter((link) => link.id !== gone.id))}
      />
      {cursor && <Button size="sm" variant="ghost" onClick={() => void load(cursor)}>{t("drive.share.moreLinks")}</Button>}
    </section>
  );
}
