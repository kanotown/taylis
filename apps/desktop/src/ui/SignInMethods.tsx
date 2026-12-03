import { Building2, KeyRound, Loader2, ShieldCheck, Smartphone } from "lucide-react";
import { type FormEvent, type ReactNode, useEffect, useState } from "react";

import { ApiError, describeError } from "../api/errors";
import type { AuthMethodsOut, IdentityOut, SignInMethodsOut, TotpStatusOut } from "../api/types";
import { isWeb } from "../platform/env";
import type { AppController, ClaimOutcome } from "../state/app";
import { dateLabel } from "./format";
import { ClaimWaiting, GoogleButton, GoogleMark } from "./GoogleButton";
import { Badge, Button, cn, Field, Input, Modal } from "./primitives";
import { canRemovePassword, canUnlink, identityAddress, identityKindLabel, identityLabel, organisationOnly, providerName, type ReauthMethod, reauthMethods, reauthOpen, reauthRequired } from "./signIn";
import { googleLinkText, type ReauthNext } from "./sso";
import { normalizeTotpInput, totpErrorText } from "./totp";
import { TotpDisableDialog, TotpSetupDialog } from "./TotpDialog";
import { t } from "../i18n";

type Notice = { tone: "ok" | "error"; text: string };

type Dialog =
  | { kind: "reauth"; methods: ReauthMethod[]; then: ReauthNext }
  | { kind: "unlink"; identity: IdentityOut }
  | { kind: "set_password" }
  | { kind: "remove_password" }
  | { kind: "change_password" }
  | { kind: "totp_setup" }
  | { kind: "totp_disable" };

/**
 * Settings →「アカウント」→「ログイン方法」 (M215, docs/SIGN_IN.md §9.3): the password (変更・削除, or 「パスワードを設定」),
 * two-factor authentication (the password's only: decision 3), each linked Google / Apple account (連携を解除; Apple is
 * added on the iPhone / iPad only) and 「Google アカウントを連携」. Linking, unlinking and setting a password need the
 * session to have proved who it is within 10 minutes (`reauth_until`): else the password (and code) or a Google claim
 * first. The last usable method is greyed out. A server before M214 keeps the older blocks (`legacy`).
 */
export function SignInMethodsSection({ controller, legacy, onSessionsChanged, onLegacy, onLoaded }: {
  controller: AppController;
  /** What a server without 「ログイン方法」 shows (the older 「パスワードの変更」 and 「2 要素認証」). */
  legacy: ReactNode;
  /** The password changed: the other devices were signed out. */
  onSessionsChanged: () => void;
  /** The server has no 「ログイン方法」 (before M214): `legacy` is shown. */
  onLegacy?: () => void;
  onLoaded?: (methods: SignInMethodsOut) => void;
}) {
  // undefined: loading; null: an older server.
  const [methods, setMethods] = useState<SignInMethodsOut | null | undefined>(undefined);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [google, setGoogle] = useState<AuthMethodsOut["google"] | null>(null);
  const [appleOn, setAppleOn] = useState(false);
  const [totp, setTotp] = useState<TotpStatusOut | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [dialog, setDialog] = useState<Dialog | null>(null);
  // After a re-authentication with Google, linking needs one more trip: the person starts it.
  const [continueLink, setContinueLink] = useState(false);
  const [leaving, setLeaving] = useState(false);
  const [busy, setBusy] = useState(false);
  const waiting = controller.claimState === "waiting";

  const load = async (): Promise<SignInMethodsOut | null> => {
    try {
      const out = await controller.signInMethods();
      setMethods(out);
      setLoadError(null);
      if (out) onLoaded?.(out);
      else onLegacy?.();
      return out;
    } catch (error) {
      setLoadError(describeError(error));
      return null;
    }
  };

  useEffect(() => {
    let current = true;
    void load().then((out) => {
      if (!current || !out) return;
      void controller.workspaceAuthMethods().then((answer) => {
        if (!current) return;
        setGoogle(answer?.google ?? null);
        setAppleOn(answer?.apple?.enabled === true);
      });
    });
    // The browser build came back from Google for a link or a re-authentication started here.
    const returned = controller.takeClaimReturn((use) => use.kind === "link" || use.kind === "reauth");
    if (returned) void finishClaim(returned);
    return () => {
      current = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [controller]);

  const passwordSet = methods?.password.set === true;
  useEffect(() => {
    if (passwordSet) void controller.totpStatus().then(setTotp);
    else setTotp(null);
  }, [controller, passwordSet]);

  /**
   * An action's failure: `403 reauth_required` asks who I am first (then `then` again); a stale list (the last method,
   * an account unlinked elsewhere) is read again. Returns undefined on failure.
   */
  const attempt = async <T,>(work: () => Promise<T>, then: ReauthNext | null): Promise<T | undefined> => {
    try {
      return await work();
    } catch (error) {
      const needed = reauthRequired(error);
      if (needed && then) {
        setDialog({ kind: "reauth", methods: needed.length > 0 ? needed : methods ? reauthMethods(methods) : [], then });
        return undefined;
      }
      if (error instanceof ApiError && (error.code === "last_sign_in_method" || error.code === "identity_not_found")) void load();
      setNotice({ tone: "error", text: describeError(error) });
      return undefined;
    }
  };

  /** Runs `act` inside the window, else asks who I am first and runs `then` after. */
  const withinWindow = (then: ReauthNext, act: () => void) => {
    setNotice(null);
    if (methods && !reauthOpen(methods)) {
      setDialog({ kind: "reauth", methods: reauthMethods(methods), then });
      return;
    }
    act();
  };

  /** What follows a re-authentication (a Google one cannot go on to Google by itself: the person starts the link). */
  const proceed = (then: ReauthNext, viaGoogle: boolean) => {
    if (then.action === "link") {
      if (viaGoogle) setContinueLink(true);
      else void startLink();
    } else if (then.action === "unlink") void unlink(then.identityId);
    else if (then.action === "set_password") setDialog({ kind: "set_password" });
    else setNotice({ tone: "ok", text: t("signIn.reauthDone") });
  };

  const server = () => controller.activeServerUrl;

  const startLink = async () => {
    const at = server();
    if (!at) return;
    setContinueLink(false);
    setNotice(null);
    setLeaving(true);
    const outcome = await controller.startGoogleClaim(at, { kind: "link" });
    if (!outcome) {
      if (!isWeb()) setLeaving(false); // cancelled; the browser build is leaving for Google
      return;
    }
    setLeaving(false);
    await finishClaim(outcome);
  };

  const startGoogleReauth = async (then: ReauthNext) => {
    const at = server();
    if (!at) return;
    setDialog(null);
    setNotice(null);
    setLeaving(true);
    const outcome = await controller.startGoogleClaim(at, { kind: "reauth", then });
    if (!outcome) {
      if (!isWeb()) setLeaving(false);
      return;
    }
    setLeaving(false);
    await finishClaim(outcome);
  };

  /** A claim's answer, here or (the browser build) after the trip: link it, or prove who I am with it. */
  const finishClaim = async (outcome: ClaimOutcome) => {
    if (outcome.kind === "error") {
      setNotice({ tone: "error", text: outcome.message });
      return;
    }
    setBusy(true);
    if (outcome.use.kind === "link") {
      const out = await attempt(() => controller.linkIdentity(outcome.claim), { action: "link" });
      if (out) {
        setMethods(out);
        onLoaded?.(out);
        const added = [...out.identities].sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at))[0];
        setNotice({ tone: "ok", text: added ? t("signIn.linked", { identity: identityLabel(added) }) : t("signIn.linkedPlain") });
      }
    } else if (outcome.use.kind === "reauth") {
      const then = outcome.use.then;
      const done = await attempt(() => controller.reauthenticate({ sso: outcome.claim }), null);
      if (done) {
        await load();
        proceed(then, true);
      }
    }
    setBusy(false);
  };

  const unlink = async (identityId: string) => {
    const identity = methods?.identities.find((i) => i.id === identityId);
    setBusy(true);
    const done = await attempt(async () => {
      await controller.unlinkIdentity(identityId);
      return true;
    }, { action: "unlink", identityId });
    setBusy(false);
    if (!done) return;
    await load();
    if (!identity) setNotice({ tone: "ok", text: t("signIn.unlinkedPlain") });
    // Apple's own record stays (decision 7): where the person stops it (SIGN_IN.md §6.3, §6.4).
    else if (identity.provider === "apple") setNotice({ tone: "ok", text: `${t("signIn.unlinked", { identity: identityLabel(identity) })} ${t("signIn.appleStopHint")}` });
    else setNotice({ tone: "ok", text: t("signIn.unlinked", { identity: identityLabel(identity) }) });
  };

  const afterReauth = async (then: ReauthNext) => {
    setDialog(null);
    await load();
    proceed(then, false);
  };

  if (methods === null) return <>{legacy}</>;
  if (methods === undefined) {
    return (
      <section className="space-y-2" aria-label={t("signIn.title")}>
        <h3 className="text-sm font-semibold">{t("signIn.title")}</h3>
        {loadError ? (
          <div className="space-y-2 text-sm">
            <p role="alert" className="text-danger">{loadError}</p>
            <Button size="sm" variant="secondary" onClick={() => void load()}>{t("common.retry")}</Button>
          </div>
        ) : (
          <p role="status" className="text-sm text-muted">{t("common.loading")}</p>
        )}
      </section>
    );
  }

  const linkText = google?.enabled && (google.personal === "invite" || (google.domains ?? []).length > 0) ? googleLinkText(google) : null;
  const lastOne = t("signIn.addAnotherFirst");

  return (
    <section className="space-y-2" aria-label={t("signIn.title")}>
      <h3 className="text-sm font-semibold">{t("signIn.title")}</h3>
      {notice && (
        <p role={notice.tone === "error" ? "alert" : "status"} className={cn("rounded-lg px-3 py-2 text-sm", notice.tone === "error" ? "bg-danger/10 text-danger" : "bg-accent-soft/60 text-ink")}>
          {notice.text}
        </p>
      )}
      {waiting && <ClaimWaiting onCancel={() => controller.cancelGoogleClaim()} />}
      {continueLink && !waiting && (
        <div className="space-y-2 rounded-lg border border-accent/40 bg-accent-soft/40 px-3 py-2 text-sm" data-continue-link>
          <p>{t("signIn.continueLink")}</p>
          <GoogleButton text={{ title: t("sso.continue"), subtitle: null, mark: "google" }} busy={leaving} onClick={() => void startLink()} />
        </div>
      )}
      <ul aria-label={t("signIn.title")} className="divide-y divide-line rounded-xl border border-line">
        <li data-method="password" className="flex flex-wrap items-center gap-3 px-3 py-2.5">
          <KeyRound size={18} className="shrink-0 text-muted" />
          <div className="min-w-0 flex-1">
            <div className="text-sm font-medium">{t("login.password")}</div>
            <div className="text-xs text-muted">{methods.password.set ? t("signIn.passwordSet") : t("signIn.passwordNotSet")}</div>
          </div>
          {methods.password.set ? (
            <div className="flex shrink-0 flex-wrap items-center gap-2">
              <Button size="sm" variant="secondary" onClick={() => { setNotice(null); setDialog({ kind: "change_password" }); }}>{t("settings.account.change")}</Button>
              <Button
                size="sm"
                variant="secondary"
                className="text-danger"
                disabled={busy || !canRemovePassword(methods)}
                title={canRemovePassword(methods) ? undefined : lastOne}
                onClick={() => { setNotice(null); setDialog({ kind: "remove_password" }); }}
              >
                {t("common.delete")}
              </Button>
            </div>
          ) : (
            <Button size="sm" variant="secondary" disabled={busy} onClick={() => withinWindow({ action: "set_password" }, () => setDialog({ kind: "set_password" }))}>
              {t("signIn.setPassword")}
            </Button>
          )}
          {methods.password.set && !canRemovePassword(methods) && <p className="w-full pl-[30px] text-[11px] text-muted">{lastOne}</p>}
        </li>
        {methods.password.set && (
          <li data-method="totp" className="flex flex-wrap items-center gap-3 px-3 py-2.5">
            <ShieldCheck size={18} className={cn("shrink-0", totp?.enabled ? "text-success" : "text-muted")} />
            <div className="min-w-0 flex-1">
              <div className="text-sm font-medium">{t("settings.account.totp")}</div>
              <div className="text-xs text-muted">
                {totp === null ? t("common.checking") : totp.enabled ? `${t("settings.account.totpOn")} · ${t("settings.account.totpOnNote", { left: totp.recovery_codes_left })}` : t("settings.account.totpOff")}
              </div>
            </div>
            {totp && (
              <Button size="sm" variant="secondary" onClick={() => setDialog({ kind: totp.enabled ? "totp_disable" : "totp_setup" })}>
                {totp.enabled ? t("settings.account.turnOff") : t("settings.account.turnOn")}
              </Button>
            )}
            <p className="w-full pl-[30px] text-[11px] text-muted">{t("signIn.totpNote")}</p>
          </li>
        )}
        {methods.identities.map((identity) => {
          const removable = canUnlink(methods, identity);
          return (
            <li key={identity.id} data-identity={identity.id} className="flex flex-wrap items-center gap-3 px-3 py-2.5">
              <IdentityIcon identity={identity} />
              <IdentitySummary identity={identity} />
              <Button
                size="sm"
                variant="secondary"
                className="shrink-0 text-danger"
                disabled={busy || !removable}
                title={removable ? undefined : lastOne}
                onClick={() => { setNotice(null); setDialog({ kind: "unlink", identity }); }}
              >
                {t("signIn.unlink")}
              </Button>
              {!removable && <p className="w-full pl-[30px] text-[11px] text-muted">{lastOne}</p>}
            </li>
          );
        })}
      </ul>
      {organisationOnly(methods) && <p className="text-xs text-muted" data-org-only>{t("signIn.orgOnlyNote")}</p>}
      {linkText && !continueLink && (
        <GoogleButton text={linkText} busy={leaving && !waiting} disabled={busy || waiting} onClick={() => withinWindow({ action: "link" }, () => void startLink())} />
      )}
      {appleOn && <p className="text-xs text-muted">{t("signIn.appleOnIos")}</p>}

      {dialog?.kind === "reauth" && (
        <ReauthDialog
          controller={controller}
          methods={dialog.methods}
          totp={methods.password.totp}
          onClose={() => setDialog(null)}
          onDone={() => void afterReauth(dialog.then)}
          onGoogle={() => void startGoogleReauth(dialog.then)}
        />
      )}
      {dialog?.kind === "unlink" && (
        <Modal onClose={() => setDialog(null)} title={t("signIn.unlinkTitle", { identity: identityLabel(dialog.identity) })} className="w-[440px]">
          <p className="mt-3 text-sm text-muted">{dialog.identity.provider === "apple" ? t("signIn.unlinkAppleBody") : t("signIn.unlinkBody", { provider: providerName(dialog.identity.provider) })}</p>
          <div className="mt-4 flex justify-end gap-2">
            <Button variant="secondary" onClick={() => setDialog(null)}>{t("common.cancel")}</Button>
            <Button
              variant="danger"
              disabled={busy}
              onClick={() => {
                const id = dialog.identity.id;
                setDialog(null);
                withinWindow({ action: "unlink", identityId: id }, () => void unlink(id));
              }}
            >
              {t("signIn.unlink")}
            </Button>
          </div>
        </Modal>
      )}
      {dialog?.kind === "set_password" && (
        <SetPasswordDialog
          controller={controller}
          onClose={() => setDialog(null)}
          onReauth={(needed) => setDialog({ kind: "reauth", methods: needed.length > 0 ? needed : reauthMethods(methods), then: { action: "set_password" } })}
          onDone={() => { setDialog(null); void load(); setNotice({ tone: "ok", text: t("signIn.passwordSetDone") }); }}
        />
      )}
      {dialog?.kind === "remove_password" && (
        <RemovePasswordDialog
          controller={controller}
          totp={methods.password.totp}
          onClose={() => setDialog(null)}
          onDone={() => { setDialog(null); void load(); setNotice({ tone: "ok", text: t("signIn.passwordRemoved") }); }}
        />
      )}
      {dialog?.kind === "change_password" && (
        <ChangePasswordDialog
          controller={controller}
          onClose={() => setDialog(null)}
          onDone={() => { setDialog(null); onSessionsChanged(); setNotice({ tone: "ok", text: t("settings.account.passwordChanged") }); }}
        />
      )}
      {dialog?.kind === "totp_setup" && <TotpSetupDialog controller={controller} onClose={() => setDialog(null)} onEnabled={() => { setDialog(null); void controller.totpStatus().then(setTotp); void load(); }} />}
      {dialog?.kind === "totp_disable" && <TotpDisableDialog controller={controller} onClose={() => setDialog(null)} onDisabled={() => { setDialog(null); void controller.totpStatus().then(setTotp); void load(); }} />}
    </section>
  );
}

/** The mark of a linked account: Google's "G" (its own brand), a building for an organisation's, a device for Apple. */
export function IdentityIcon({ identity }: { identity: Pick<IdentityOut, "provider" | "kind"> }) {
  if (identity.provider === "apple") return <Smartphone size={18} className="shrink-0 text-muted" />;
  return identity.kind === "organization" ? <Building2 size={18} className="shrink-0 text-muted" /> : <span className="flex w-[18px] shrink-0 justify-center"><GoogleMark /></span>;
}

/** 「Google · taro@gmail.com [個人]」 over 「最後に使った日 今日」 (and 「このサーバでは使えません」 for an unusable one). */
export function IdentitySummary({ identity }: { identity: IdentityOut }) {
  const kind = identityKindLabel(identity);
  return (
    <div className="min-w-0 flex-1">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-sm">
        <span className="font-medium">{providerName(identity.provider)}</span>
        <span className="min-w-0 text-muted [overflow-wrap:anywhere]">{identityAddress(identity)}</span>
        {kind && <Badge>{kind}</Badge>}
        {!identity.usable && <Badge tone="danger">{t("signIn.unusable")}</Badge>}
      </div>
      <div className="text-xs text-muted">
        {identity.last_login_at ? t("signIn.lastUsed", { at: dateLabel(identity.last_login_at) }) : t("signIn.neverUsed")}
      </div>
    </div>
  );
}

/**
 * 「本人の確認」 (SIGN_IN.md §5.7): the password (and code), or a Google claim of one of my accounts; Apple is the
 * iPhone / iPad's only. Proving it opens 10 minutes in which this session may change its sign-in methods.
 */
function ReauthDialog({ controller, methods, totp, onClose, onDone, onGoogle }: {
  controller: AppController;
  methods: readonly ReauthMethod[];
  totp: boolean;
  onClose: () => void;
  onDone: () => void;
  onGoogle: () => void;
}) {
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [askCode, setAskCode] = useState(totp);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const withPassword = methods.includes("password");
  const withGoogle = methods.includes("google");
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const totpCode = normalizeTotpInput(code);
      await controller.reauthenticate({ password, ...(askCode && totpCode ? { totp_code: totpCode } : {}) });
      onDone();
    } catch (err) {
      if (err instanceof ApiError && (err.code === "totp_required" || err.code === "invalid_totp")) setAskCode(true);
      setError(totpErrorText(err));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal onClose={onClose} title={t("signIn.reauthTitle")} description={t("signIn.reauthBody")} className="w-[440px]">
      <div className="mt-3 space-y-3">
        {withPassword && (
          <form className="space-y-3" onSubmit={(e) => void submit(e)}>
            <Field label={t("login.password")}>
              <Input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" required autoFocus />
            </Field>
            {askCode && (
              <Field label={t("login.code")}>
                <Input value={code} onChange={(e) => setCode(e.target.value)} inputMode="numeric" autoComplete="one-time-code" required autoCapitalize="off" />
              </Field>
            )}
            <Button type="submit" size="sm" disabled={busy || !password}>
              {busy && <Loader2 size={14} className="animate-spin" />}
              {t("signIn.confirm")}
            </Button>
          </form>
        )}
        {withPassword && withGoogle && <div className="text-center text-xs text-muted">{t("login.or")}</div>}
        {withGoogle && <GoogleButton text={{ title: t("signIn.confirmWithGoogle"), subtitle: null, mark: "google" }} disabled={busy} onClick={onGoogle} />}
        {!withPassword && !withGoogle && <p className="text-sm text-muted">{methods.includes("apple") ? t("signIn.reauthAppleOnly") : t("signIn.reauthNone")}</p>}
        {error && <p role="alert" className="rounded-lg bg-danger/10 px-3 py-2 text-sm text-danger">{error}</p>}
        <div className="flex justify-end">
          <Button variant="secondary" size="sm" onClick={onClose}>{t("common.cancel")}</Button>
        </div>
      </div>
    </Modal>
  );
}

/** 「パスワードを設定」 for an account without one (inside the window; `403 reauth_required` asks again). */
function SetPasswordDialog({ controller, onClose, onReauth, onDone }: {
  controller: AppController;
  onClose: () => void;
  onReauth: (methods: ReauthMethod[]) => void;
  onDone: () => void;
}) {
  const [next, setNext] = useState("");
  const [repeat, setRepeat] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const mismatch = repeat !== "" && next !== repeat;
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (next !== repeat) {
      setError(t("settings.account.passwordMismatch"));
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await controller.setFirstPassword(next);
      onDone();
    } catch (err) {
      const needed = reauthRequired(err);
      if (needed) onReauth(needed);
      else setError(describeError(err));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal onClose={onClose} title={t("signIn.setPassword")} description={t("signIn.setPasswordBody")} className="w-[440px]">
      <form className="mt-3 space-y-3" onSubmit={(e) => void submit(e)}>
        <Field label={t("settings.account.newPassword")}>
          <Input type="password" value={next} minLength={8} onChange={(e) => setNext(e.target.value)} autoComplete="new-password" required autoFocus />
        </Field>
        <Field label={t("settings.account.repeatPassword")}>
          <Input type="password" value={repeat} onChange={(e) => setRepeat(e.target.value)} autoComplete="new-password" required />
        </Field>
        {mismatch && <p className="text-sm text-danger">{t("settings.account.passwordMismatch")}</p>}
        {error && <p role="alert" className="rounded-lg bg-danger/10 px-3 py-2 text-sm text-danger">{error}</p>}
        <div className="flex justify-end gap-2">
          <Button type="button" variant="secondary" size="sm" onClick={onClose}>{t("common.cancel")}</Button>
          <Button type="submit" size="sm" disabled={busy || mismatch}>{t("signIn.setPasswordSubmit")}</Button>
        </div>
      </form>
    </Modal>
  );
}

/** 「パスワードを削除」: proved by the password itself (and the code); two-factor authentication goes with it. */
function RemovePasswordDialog({ controller, totp, onClose, onDone }: { controller: AppController; totp: boolean; onClose: () => void; onDone: () => void }) {
  const [current, setCurrent] = useState("");
  const [code, setCode] = useState("");
  const [askCode, setAskCode] = useState(totp);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const totpCode = normalizeTotpInput(code);
      await controller.removePassword(current, askCode && totpCode ? totpCode : undefined);
      onDone();
    } catch (err) {
      if (err instanceof ApiError && (err.code === "totp_required" || err.code === "invalid_totp")) setAskCode(true);
      setError(totpErrorText(err));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal onClose={onClose} title={t("signIn.removePasswordTitle")} description={totp ? t("signIn.removePasswordBodyTotp") : t("signIn.removePasswordBody")} className="w-[440px]">
      <form className="mt-3 space-y-3" onSubmit={(e) => void submit(e)}>
        <Field label={t("settings.account.currentPassword")}>
          <Input type="password" value={current} onChange={(e) => setCurrent(e.target.value)} autoComplete="current-password" required autoFocus />
        </Field>
        {askCode && (
          <Field label={t("login.code")}>
            <Input value={code} onChange={(e) => setCode(e.target.value)} inputMode="numeric" autoComplete="one-time-code" required autoCapitalize="off" />
          </Field>
        )}
        {error && <p role="alert" className="rounded-lg bg-danger/10 px-3 py-2 text-sm text-danger">{error}</p>}
        <div className="flex justify-end gap-2">
          <Button type="button" variant="secondary" size="sm" onClick={onClose}>{t("common.cancel")}</Button>
          <Button type="submit" variant="danger" size="sm" disabled={busy || !current}>{t("signIn.removePassword")}</Button>
        </div>
      </form>
    </Modal>
  );
}

/** 「パスワードの変更」 (the other devices are signed out on the server). */
function ChangePasswordDialog({ controller, onClose, onDone }: { controller: AppController; onClose: () => void; onDone: () => void }) {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [repeat, setRepeat] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (next !== repeat) {
      setError(t("settings.account.passwordMismatch"));
      return;
    }
    setBusy(true);
    const failure = await controller.changePasswordInSession(current, next);
    setBusy(false);
    if (failure) setError(failure);
    else onDone();
  };
  return (
    <Modal onClose={onClose} title={t("settings.account.changePassword")} className="w-[440px]">
      <form className="mt-3 space-y-3" onSubmit={(e) => void submit(e)}>
        <Field label={t("settings.account.currentPassword")}>
          <Input type="password" value={current} onChange={(e) => setCurrent(e.target.value)} autoComplete="current-password" required autoFocus />
        </Field>
        <Field label={t("settings.account.newPassword")}>
          <Input type="password" value={next} minLength={8} onChange={(e) => setNext(e.target.value)} autoComplete="new-password" required />
        </Field>
        <Field label={t("settings.account.repeatPassword")}>
          <Input type="password" value={repeat} onChange={(e) => setRepeat(e.target.value)} autoComplete="new-password" required />
        </Field>
        {error && <p role="alert" className="rounded-lg bg-danger/10 px-3 py-2 text-sm text-danger">{error}</p>}
        <div className="flex justify-end gap-2">
          <Button type="button" variant="secondary" size="sm" onClick={onClose}>{t("common.cancel")}</Button>
          <Button type="submit" size="sm" disabled={busy}>{t("settings.account.change")}</Button>
        </div>
      </form>
    </Modal>
  );
}
