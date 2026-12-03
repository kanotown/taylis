import { Copy, KeyRound, LifeBuoy, ShieldCheck } from "lucide-react";
import { useEffect, useState } from "react";

import { describeError } from "../api/errors";
import type { AdminUserOut, IdentityOut, SignInMethodsOut } from "../api/types";
import type { AppController } from "../state/app";
import { fullTimestamp } from "./format";
import { inviteLink } from "./invite";
import { Badge, Button, cn, Modal } from "./primitives";
import { identityLabel, isSignInMethods, usableCount } from "./signIn";
import { IdentityIcon, IdentitySummary } from "./SignInMethods";
import { t, labelled } from "../i18n";

const SELECT = "h-9 rounded-lg border border-line bg-canvas px-3 text-sm";

/** How long a recovery link lives (1-168 hours on the server; 72 by default). */
const RECOVERY_EXPIRY = [
  labelled("24", "admin.signIn.expiry.day"),
  labelled("72", "admin.signIn.expiry.threeDays"),
  labelled("168", "admin.signIn.expiry.week"),
] as const;

type Note = { tone: "ok" | "error"; text: string };

/**
 * 管理 →「ユーザー」→ ⋯ →「ログイン方法」 (M215, docs/SIGN_IN.md §5.8 and §10.3; users.manage): someone's password and
 * linked accounts, 「外す」 for an external account (even the last one: the dialog warns and points at the recovery link),
 * and 「復帰リンクを作る」 — a one-use `<server>/invite/<token>` with which the person sets a password or links Google
 * (Apple on the iPhone) themselves. The link is shown once; making another revokes the older unused one.
 */
export function AdminSignInMethodsDialog({ controller, user, onClose, onChanged }: {
  controller: AppController;
  user: AdminUserOut;
  onClose: () => void;
  /** The list's summary changed (an account removed). */
  onChanged: () => void;
}) {
  const [methods, setMethods] = useState<SignInMethodsOut | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [removing, setRemoving] = useState<IdentityOut | null>(null);
  const [expiry, setExpiry] = useState<(typeof RECOVERY_EXPIRY)[number][0]>("72");
  const [issued, setIssued] = useState<{ url: string; expiresAt: string } | null>(null);
  const [note, setNote] = useState<Note | null>(null);
  const [busy, setBusy] = useState(false);

  const load = async () => {
    try {
      const out: unknown = await controller.api!.adminSignInMethods(user.id);
      if (!isSignInMethods(out)) throw new Error("unexpected answer");
      setMethods(out);
      setLoadError(null);
    } catch (error) {
      setLoadError(describeError(error));
    }
  };
  useEffect(() => {
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user.id]);

  const remove = async (identity: IdentityOut) => {
    setBusy(true);
    setNote(null);
    try {
      await controller.api!.adminRemoveIdentity(user.id, identity.id);
      setRemoving(null);
      setNote({ tone: "ok", text: t("admin.signIn.removed", { identity: identityLabel(identity) }) });
      await load();
      onChanged();
    } catch (error) {
      setRemoving(null);
      setNote({ tone: "error", text: describeError(error) });
    } finally {
      setBusy(false);
    }
  };

  const createRecovery = async () => {
    const api = controller.api!;
    setBusy(true);
    setNote(null);
    try {
      const created = await api.adminCreateRecoveryInvite(user.id, Number(expiry));
      setIssued({ url: inviteLink(api.baseUrl, created.token), expiresAt: created.invite.expires_at });
    } catch (error) {
      setNote({ tone: "error", text: describeError(error) });
    } finally {
      setBusy(false);
    }
  };

  const lastOne = (identity: IdentityOut) => methods !== null && identity.usable && usableCount(methods) <= 1;

  return (
    <Modal onClose={onClose} title={t("admin.signIn.title", { name: user.display_name })} description={`@${user.username}`} className="w-[520px]" growsDown>
      <div className="mt-3 space-y-4 text-sm">
        {note && (
          <p role={note.tone === "error" ? "alert" : "status"} className={cn("rounded-lg px-3 py-2", note.tone === "error" ? "bg-danger/10 text-danger" : "bg-accent-soft/60 text-ink")}>
            {note.text}
          </p>
        )}
        {loadError ? (
          <div className="space-y-2">
            <p role="alert" className="text-danger">{loadError}</p>
            <Button size="sm" variant="secondary" onClick={() => void load()}>{t("common.retry")}</Button>
          </div>
        ) : methods === null ? (
          <p role="status" className="text-muted">{t("common.loading")}</p>
        ) : (
          <>
            <ul aria-label={t("signIn.title")} className="divide-y divide-line rounded-xl border border-line">
              <li data-method="password" className="flex items-center gap-3 px-3 py-2.5">
                <KeyRound size={18} className="shrink-0 text-muted" />
                <div className="min-w-0 flex-1">
                  <div className="font-medium">{t("login.password")}</div>
                  <div className="text-xs text-muted">{methods.password.set ? t("signIn.passwordSet") : t("signIn.passwordNotSet")}</div>
                </div>
                {methods.password.totp && (
                  <Badge tone="accent"><ShieldCheck size={12} className="mr-0.5 inline" />2FA</Badge>
                )}
              </li>
              {methods.identities.map((identity) => (
                <li key={identity.id} data-identity={identity.id} className="flex items-center gap-3 px-3 py-2.5">
                  <IdentityIcon identity={identity} />
                  <IdentitySummary identity={identity} />
                  <Button size="sm" variant="secondary" className="shrink-0 text-danger" disabled={busy} onClick={() => setRemoving(identity)}>
                    {t("admin.signIn.remove")}
                  </Button>
                </li>
              ))}
            </ul>
            {usableCount(methods) === 0 && <p className="text-xs text-danger" data-cannot-sign-in>{t("admin.signIn.noneUsable")}</p>}
          </>
        )}

        <section className="space-y-2 rounded-xl border border-line p-3" aria-label={t("admin.signIn.recoveryTitle")}>
          <h3 className="flex items-center gap-1.5 font-semibold"><LifeBuoy size={15} className="text-muted" /> {t("admin.signIn.recoveryTitle")}</h3>
          <p className="text-xs text-muted">{t("admin.signIn.recoveryNote")}</p>
          {issued ? (
            <div className="space-y-1 rounded-lg border border-accent/40 bg-accent-soft/50 p-2" data-recovery-link>
              <div className="flex items-center gap-2">
                <code className="min-w-0 flex-1 truncate rounded bg-canvas px-2 py-1 font-mono text-xs" title={issued.url}>{issued.url}</code>
                <Button size="sm" variant="secondary" onClick={() => void controller.copyToClipboard(issued.url, t("admin.signIn.copied"))}>
                  <Copy size={14} /> {t("common.copy")}
                </Button>
              </div>
              <div className="text-xs text-muted">{t("admin.signIn.recoveryIssued", { at: fullTimestamp(issued.expiresAt) })}</div>
            </div>
          ) : (
            <div className="flex flex-wrap items-center gap-2">
              <select aria-label={t("invites.expiryLabel")} value={expiry} onChange={(e) => setExpiry(e.target.value as (typeof RECOVERY_EXPIRY)[number][0])} className={SELECT}>
                {RECOVERY_EXPIRY.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select>
              <Button size="sm" disabled={busy} onClick={() => void createRecovery()}>{t("admin.signIn.createRecovery")}</Button>
            </div>
          )}
        </section>

        <div className="flex justify-end">
          <Button variant="secondary" size="sm" onClick={onClose}>{t("common.close")}</Button>
        </div>
      </div>
      {removing && (
        <Modal onClose={() => setRemoving(null)} title={t("admin.signIn.removeTitle", { identity: identityLabel(removing) })} className="w-[440px]">
          <p className="mt-3 text-sm text-muted">{t("admin.signIn.removeBody", { username: user.username })}</p>
          {lastOne(removing) && <p className="mt-2 rounded-lg bg-danger/10 px-3 py-2 text-sm text-danger" data-last-warning>{t("admin.signIn.removeLast", { username: user.username })}</p>}
          <div className="mt-4 flex justify-end gap-2">
            <Button variant="secondary" onClick={() => setRemoving(null)}>{t("common.cancel")}</Button>
            <Button variant="danger" disabled={busy} onClick={() => void remove(removing)}>{t("admin.signIn.remove")}</Button>
          </div>
        </Modal>
      )}
    </Modal>
  );
}
