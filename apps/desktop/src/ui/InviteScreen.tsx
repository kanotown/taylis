import { ArrowLeft, KeyRound, Loader2, Ticket } from "lucide-react";
import { type FormEvent, type ReactNode, useEffect, useRef, useState } from "react";

import type { InvitePreviewOut, SsoClaim, TicketInfoOut } from "../api/types";
import { isWeb } from "../platform/env";
import type { AppController, ClaimOutcome } from "../state/app";
import { fullTimestamp } from "./format";
import { ClaimWaiting, GoogleButton, GoogleMark } from "./GoogleButton";
import { useInsecureServerCheck } from "./InsecureServerDialog";
import { inviteErrorText, parseInviteLink } from "./invite";
import { AuthShell } from "./LoginScreen";
import { Button, Field, Input } from "./primitives";
import { inviteLabLine } from "./roster";
import { identityLabel } from "./signIn";
import { type GoogleButtonText, googleContinueText } from "./sso";
import { t } from "../i18n";
import { tRich } from "../i18n/rich";

/** How the person joins (or, with a recovery link, signs in from now on): not chosen yet, a password, or Google. */
type Method = { kind: "choose" } | { kind: "password" } | { kind: "google"; claim: SsoClaim; info: TicketInfoOut };

/**
 * Joining with an invite link (M12h): paste the link, see who invites, choose a name and a password. M215 (docs/SIGN_IN.md
 * §9.2): 「参加のしかた」 — 「Google で続ける」 (a claim: Google only proves who signed in; `ticket-info` says which account,
 * and the account is made with it) or 「パスワードを決めて参加」. A recovery link (`kind = recover`) sets a sign-in method
 * of an existing account instead: no name fields, 「新しいパスワードを決める」 or Google. A server without Google (or
 * before M214) goes straight to the password form.
 */
export function InviteScreen({ controller, onBack, onDone, initialLink }: { controller: AppController; onBack: () => void; onDone: () => void; initialLink?: string }) {
  const [link, setLink] = useState(initialLink ?? "");
  const [target, setTarget] = useState<{ server: string; token: string } | null>(null);
  const [preview, setPreview] = useState<InvitePreviewOut | null>(null);
  // Set when the link may be used with Google: how its button reads on this server.
  const [google, setGoogle] = useState<GoogleButtonText | null>(null);
  const [method, setMethod] = useState<Method>({ kind: "choose" });
  const [username, setUsername] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("");
  const [repeat, setRepeat] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // The browser build while the tab leaves for Google.
  const [leaving, setLeaving] = useState(false);
  const minLength = preview?.password_min_length ?? 8;
  const mismatch = repeat !== "" && password !== repeat;
  const recover = preview?.kind === "recover";
  const waiting = controller.claimState === "waiting";

  const check = (event: FormEvent) => {
    event.preventDefault();
    runCheck();
  };
  useEffect(() => {
    if (initialLink) runCheck();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // M190: a link to a server on the internet over plain HTTP is confirmed before the server is first asked.
  const insecure = useInsecureServerCheck();
  const runCheck = () => {
    const parsed = parseInviteLink(link);
    if (!parsed) {
      setError(t("inviteScreen.badLink"));
      return;
    }
    setError(null);
    insecure.check(parsed.server, (server) => {
      // 「https で接続」: the link in the field says https too.
      if (server !== parsed.server) setLink((text) => text.trim().replace(/^http:/i, "https:"));
      void lookUp({ server, token: parsed.token });
    });
  };
  // Only the latest look-up shows its answer (a link checked twice; React's development double mount).
  const lookUps = useRef(0);
  const lookUp = async (found: { server: string; token: string }) => {
    const seq = ++lookUps.current;
    const latest = () => seq === lookUps.current;
    setBusy(true);
    setError(null);
    try {
      const shown = await controller.previewInvite(found.server, found.token);
      let button: GoogleButtonText | null = null;
      if (shown.methods?.google === true) {
        // The wording: 「Google で続ける」, or the organisation's name on a server that takes only its accounts.
        const methods = await controller.authMethods(found.server);
        button = googleContinueText(methods?.google ?? null);
      }
      // The browser build came back from Google for this link: the ticket (or why not) is used here. Read, not
      // taken: `ticket-info` leaves the ticket usable, and it is dropped once used or set aside.
      const returned = controller.peekClaimReturn((use) => use.kind === "invite" && use.token === found.token);
      const claimed = returned ? await readClaim(found.server, returned) : null;
      if (!latest()) return;
      setPreview(shown);
      setTarget(found);
      setGoogle(button);
      if (claimed && "info" in claimed) {
        setMethod({ kind: "google", claim: claimed.claim, info: claimed.info });
        if (claimed.info.name) setDisplayName((current) => current || claimed.info.name!.slice(0, 80));
      } else {
        setMethod({ kind: button ? "choose" : "password" });
        if (claimed) {
          controller.dropClaimReturn();
          setError(claimed.error);
        }
      }
    } catch (err) {
      if (latest()) setError(inviteErrorText(err));
    } finally {
      if (latest()) setBusy(false);
    }
  };

  /** A claim's answer: which Google account it proves (the ticket stays usable), or why there is none. */
  const readClaim = async (server: string, outcome: ClaimOutcome): Promise<{ claim: SsoClaim; info: TicketInfoOut } | { error: string }> => {
    if (outcome.kind === "error") return { error: outcome.message };
    try {
      return { claim: outcome.claim, info: await controller.ticketInfo(server, outcome.claim) };
    } catch (err) {
      return { error: inviteErrorText(err) };
    }
  };

  /** The claim chosen here (the Tauri app): its account and name as the display name's first value. */
  const applyClaim = async (server: string, outcome: ClaimOutcome) => {
    const claimed = await readClaim(server, outcome);
    if ("error" in claimed) {
      setError(claimed.error);
      return;
    }
    setMethod({ kind: "google", claim: claimed.claim, info: claimed.info });
    if (claimed.info.name) setDisplayName((current) => current || claimed.info.name!.slice(0, 80));
  };

  /** Another way chosen, another link, or the claim used: the browser build's returned ticket is done with. */
  const choose = (next: Method) => {
    controller.dropClaimReturn();
    setMethod(next);
    setError(null);
  };

  const continueWithGoogle = async () => {
    if (!target) return;
    controller.dropClaimReturn();
    setError(null);
    setLeaving(true);
    const outcome = await controller.startGoogleClaim(target.server, { kind: "invite", token: target.token });
    // The browser build is leaving for Google (null): the spinner stays until the page goes.
    if (!outcome) {
      if (!isWeb()) setLeaving(false);
      return;
    }
    setLeaving(false);
    setBusy(true);
    await applyClaim(target.server, outcome);
    setBusy(false);
  };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!target || method.kind === "choose") return;
    if (method.kind === "password" && mismatch) return;
    setBusy(true);
    setError(null);
    const name = { username: username.trim(), display_name: displayName.trim() };
    const how = method.kind === "google" ? { sso: method.claim } : { password };
    if (method.kind === "google") controller.dropClaimReturn(); // spent by this use, whatever the answer
    const failure = recover
      ? await controller.recoverWithInvite(target.server, target.token, how)
      : await controller.acceptInvite(target.server, target.token, { ...name, ...how });
    setBusy(false);
    if (failure) {
      setError(failure);
      // A claim is spent by its first use, failed or not: Google again (the names typed stay).
      if (method.kind === "google") setMethod({ kind: "choose" });
      return;
    }
    onDone();
  };

  const startOver = () => {
    lookUps.current += 1;
    setTarget(null);
    setPreview(null);
    setGoogle(null);
    setBusy(false);
    choose({ kind: "choose" });
  };

  const backToChoice = google && method.kind !== "choose" ? () => choose({ kind: "choose" }) : null;

  let body: ReactNode = null;
  if (target && preview) {
    if (method.kind === "choose") {
      body = (
        <section className="space-y-2" aria-label={recover ? t("inviteScreen.howToSignIn") : t("inviteScreen.howToJoin")}>
          <h2 className="text-sm font-semibold">{recover ? t("inviteScreen.howToSignIn") : t("inviteScreen.howToJoin")}</h2>
          {waiting ? (
            <ClaimWaiting onCancel={() => controller.cancelGoogleClaim()} />
          ) : (
            <>
              {google && <GoogleButton text={google} busy={leaving} disabled={busy} onClick={() => void continueWithGoogle()} />}
              <Button type="button" variant="secondary" className="w-full" disabled={busy || leaving} onClick={() => choose({ kind: "password" })}>
                <KeyRound size={16} className="shrink-0 text-muted" />
                {recover ? t("inviteScreen.choosePasswordRecover") : t("inviteScreen.choosePassword")}
              </Button>
            </>
          )}
        </section>
      );
    } else {
      body = (
        <>
          {!recover && (
            <>
              <Field label={t("admin.users.usernameLabel")}>
                <Input value={username} pattern="[a-z0-9._-]{3,32}" required autoFocus autoCapitalize="off" autoComplete="username" onChange={(e) => setUsername(e.target.value.toLowerCase())} />
              </Field>
              <Field label={t("settings.profile.displayName")}>
                <Input value={displayName} maxLength={80} required onChange={(e) => setDisplayName(e.target.value)} />
              </Field>
            </>
          )}
          {method.kind === "google" ? (
            <div className="flex items-start gap-2 rounded-lg border border-line px-3 py-2 text-sm" data-claim>
              <span className="mt-0.5"><GoogleMark /></span>
              <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">
                {recover && preview.account
                  ? t("inviteScreen.recoverWith", { identity: identityLabel(method.info), username: preview.account.username })
                  : t("inviteScreen.joinWith", { identity: identityLabel(method.info) })}
              </span>
              {backToChoice && (
                <button type="button" className="shrink-0 text-xs text-accent hover:underline" onClick={backToChoice}>{t("inviteScreen.change")}</button>
              )}
            </div>
          ) : (
            <>
              <Field label={recover ? t("inviteScreen.newPassword", { min: minLength }) : t("inviteScreen.password", { min: minLength })}>
                <Input type="password" value={password} minLength={minLength} autoComplete="new-password" required autoFocus={recover} onChange={(e) => setPassword(e.target.value)} />
              </Field>
              <Field label={t("inviteScreen.passwordRepeat")}>
                <Input type="password" value={repeat} autoComplete="new-password" required onChange={(e) => setRepeat(e.target.value)} />
              </Field>
              {mismatch && <p className="text-sm text-danger">{t("inviteScreen.mismatch")}</p>}
              {backToChoice && (
                <button type="button" className="text-xs text-accent hover:underline" onClick={backToChoice}>{t("inviteScreen.otherMethod")}</button>
              )}
            </>
          )}
        </>
      );
    }
  }

  const submitLabel = !target
    ? busy ? t("common.checking") : t("inviteScreen.check")
    : recover
      ? busy ? t("inviteScreen.recovering") : t("inviteScreen.recover")
      : busy ? t("preview.joining") : t("inviteScreen.join");

  return (
    <AuthShell>
      <form className="space-y-4" onSubmit={target ? (e) => void submit(e) : check}>
        <div className="flex items-center gap-3">
          <span className="flex h-11 w-11 items-center justify-center rounded-2xl bg-accent-solid text-white shadow-md">
            <Ticket size={24} />
          </span>
          <div>
            <h1 className="text-xl font-bold tracking-tight">{recover ? t("inviteScreen.recoverTitle") : t("inviteScreen.title")}</h1>
            <p className="text-xs text-muted">{recover ? t("inviteScreen.recoverSubtitle") : t("inviteScreen.subtitle")}</p>
          </div>
        </div>
        {!target ? (
          <Field label={t("invites.link")}>
            <Input value={link} onChange={(e) => setLink(e.target.value)} placeholder="https://chat.example.com/invite/…" required autoFocus autoCapitalize="off" spellCheck={false} />
          </Field>
        ) : (
          <>
            <div className="rounded-xl border border-accent/40 bg-accent-soft/50 px-3 py-2 text-sm">
              {recover ? (
                <div className="[overflow-wrap:anywhere]">
                  {preview?.account
                    ? tRich("inviteScreen.recoverFor", { b: (s) => <span className="font-medium">{s}</span> }, { username: preview.account.username, name: preview.account.display_name })
                    : t("inviteScreen.recoverTitle")}
                </div>
              ) : (
                <>
                  <div>
                    {tRich("inviteScreen.invitedBy", { b: (s) => <span className="font-medium">{s}</span> }, { name: preview?.invited_by ?? "" })}{preview?.role === "admin" && t("inviteScreen.asAdmin")}{preview?.role === "manager" && t("inviteScreen.asManager")}
                  </div>
                  {preview?.lab && <div className="mt-0.5 text-xs">{inviteLabLine(preview.lab)}</div>}
                  {preview && preview.channels.length > 0 && <div className="mt-0.5 text-xs text-muted">{t("inviteScreen.channels", { channels: preview.channels.map((name) => `#${name}`).join(" ") })}</div>}
                </>
              )}
              {preview && <div className="text-xs text-muted">{t("inviteScreen.expires", { at: fullTimestamp(preview.expires_at), server: target.server })}</div>}
            </div>
            {body}
          </>
        )}
        {error && <p role="alert" className="rounded-lg bg-danger/10 px-3 py-2 text-sm text-danger">{error}</p>}
        {(!target || method.kind !== "choose") && (
          <Button type="submit" disabled={busy || (!!target && method.kind === "password" && mismatch)} className="w-full">
            {busy && <Loader2 size={16} className="animate-spin" />}
            {submitLabel}
          </Button>
        )}
        <button type="button" onClick={target ? startOver : onBack} className="flex w-full items-center justify-center gap-1 text-xs text-muted hover:text-ink hover:underline">
          <ArrowLeft size={12} /> {target ? t("inviteScreen.otherLink") : t("inviteScreen.backToLogin")}
        </button>
      </form>
      {insecure.dialog}
    </AuthShell>
  );
}
