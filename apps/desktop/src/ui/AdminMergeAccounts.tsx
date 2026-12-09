import { AlertTriangle, ArrowLeft, Search } from "lucide-react";
import { type ReactNode, useMemo, useRef, useState } from "react";

import { describeError } from "../api/errors";
import type { AccountMergePreviewOut, AdminUserOut, MergeChannelRef, SignInMethodKind } from "../api/types";
import type { AppController } from "../state/app";
import { Avatar } from "./Avatar";
import { lastUsedText, mergeCandidates } from "./mergeCandidates";
import { Badge, Button, cn, Input, Modal } from "./primitives";
import { roleLabelKey } from "./roles";
import { methodsSummary } from "./signIn";
import { t } from "../i18n";

const roleLabel = (role: string) => t(roleLabelKey(role) ?? "admin.users.role.member");

/**
 * 管理 →「ユーザー」→ ⋯ →「昔のアカウントにまとめる…」 (M242, docs/SIGN_IN.md §16.7; users.manage): someone who joined with
 * an invite link (the new account, A) is merged into the old account (B) they had before — typically an alumnus whose
 * imported account has no way to sign in. Step 1 picks B from the people the server would accept (`mergeCandidates`);
 * step 2 shows the server's preview (what moves, the role after, channels joined and left, DMs, counts) and 「まとめる」.
 */
export function AdminMergeAccountsDialog({ controller, source, users, onClose, onMerged }: {
  controller: AppController;
  /** The new account (A): it is anonymized by the merge. */
  source: AdminUserOut;
  /** The users list as loaded (the candidates come from it). */
  users: readonly AdminUserOut[];
  onClose: () => void;
  /** Done: the old account as the server returns it after the merge. */
  onMerged: (merged: AdminUserOut) => void;
}) {
  const [query, setQuery] = useState("");
  const [target, setTarget] = useState<AdminUserOut | null>(null);
  const [preview, setPreview] = useState<AccountMergePreviewOut | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // A later choice wins over an earlier preview still on its way.
  const asked = useRef(0);
  const candidates = useMemo(() => mergeCandidates(users, source, query), [users, source, query]);

  const choose = async (user: AdminUserOut) => {
    const ticket = ++asked.current;
    setTarget(user);
    setPreview(null);
    setError(null);
    try {
      const out = await controller.api!.adminMergePreview(source.id, user.id);
      if (ticket === asked.current) setPreview(out);
    } catch (failure) {
      if (ticket === asked.current) setError(describeError(failure));
    }
  };

  const back = () => {
    asked.current += 1;
    setTarget(null);
    setPreview(null);
    setError(null);
  };

  const merge = async () => {
    if (!target) return;
    setBusy(true);
    setError(null);
    try {
      const merged = await controller.api!.adminMergeUser(source.id, target.id);
      onMerged(merged);
    } catch (failure) {
      setError(describeError(failure));
      setBusy(false);
    }
  };

  return (
    <Modal onClose={onClose} title={t("admin.merge.title", { name: source.display_name })} description={`@${source.username}`} className="w-[560px]" growsDown>
      {target === null ? (
        <div className="mt-3 space-y-3 text-sm">
          <p className="text-xs text-muted">{t("admin.merge.pickNote", { username: source.username })}</p>
          <label className="relative block">
            <Search size={14} className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-muted" aria-hidden />
            <Input type="search" value={query} autoFocus aria-label={t("admin.merge.search")} placeholder={t("admin.merge.searchPlaceholder")} className="h-9 pl-8" onChange={(e) => setQuery(e.target.value)} />
          </label>
          <ul aria-label={t("admin.merge.candidates")} className="max-h-[50dvh] divide-y divide-line overflow-y-auto rounded-xl border border-line">
            {candidates.map((user) => (
              <li key={user.id} data-candidate={user.username}>
                <button type="button" onClick={() => void choose(user)} className="flex w-full items-start gap-3 px-3 py-2 text-left transition-colors hover:bg-ink/5 focus-visible:bg-ink/5 focus-visible:outline-none">
                  <Avatar id={user.id} name={user.display_name} size={28} className="mt-0.5 shrink-0" />
                  <span className="min-w-0 flex-1">
                    <span className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
                      <span className="min-w-0 font-medium [overflow-wrap:anywhere]">{user.display_name}</span>
                      {user.deactivated_at && <Badge>{t("admin.users.filter.deactivated")}</Badge>}
                      {user.can_sign_in === false && <Badge tone="danger">{t("admin.users.cannotSignIn")}</Badge>}
                    </span>
                    <span className="block truncate text-xs text-muted">
                      @{user.username} · <span data-part="last-used">{lastUsedText(user)}</span>
                    </span>
                  </span>
                </button>
              </li>
            ))}
            {candidates.length === 0 && <li className="px-3 py-6 text-center text-sm text-muted">{t("admin.merge.noCandidates")}</li>}
          </ul>
          <div className="flex justify-end">
            <Button variant="secondary" size="sm" onClick={onClose}>{t("common.cancel")}</Button>
          </div>
        </div>
      ) : (
        <div className="mt-3 space-y-3 text-sm">
          <p className="font-medium [overflow-wrap:anywhere]" data-merge="direction">{t("admin.merge.direction", { source: source.username, target: target.username })}</p>
          {preview && <MergePreview preview={preview} source={source} target={target} />}
          {!preview && !error && <p role="status" className="text-muted">{t("common.loading")}</p>}
          {error && <p role="alert" className="rounded-lg bg-danger/10 px-3 py-2 text-danger">{error}</p>}
          <div className="flex flex-wrap items-center justify-between gap-2">
            <Button variant="ghost" size="sm" disabled={busy} onClick={back}>
              <ArrowLeft size={14} /> {t("admin.merge.back")}
            </Button>
            <div className="flex gap-2">
              <Button variant="secondary" onClick={onClose}>{t("common.cancel")}</Button>
              <Button variant="danger" disabled={busy || !preview} onClick={() => void merge()}>{t("admin.merge.confirm")}</Button>
            </div>
          </div>
        </div>
      )}
    </Modal>
  );
}

/** What the merge would do, as the server counted it (§16.5). */
function MergePreview({ preview, source, target }: { preview: AccountMergePreviewOut; source: AdminUserOut; target: AdminUserOut }) {
  const names = { source: source.username, target: target.username };
  const kinds = [...new Set<SignInMethodKind>([...(preview.password_moves ? (["password"] as const) : []), ...preview.sign_in_methods])];
  const roleBefore = preview.target.role;
  return (
    <>
      <dl className="divide-y divide-line rounded-xl border border-line">
        <Row label={t("admin.merge.methods")} part="methods">
          <div>{kinds.length > 0 ? methodsSummary(kinds) : t("admin.merge.none")}</div>
          <div className="text-xs text-muted">{preview.password_moves ? t("admin.merge.passwordMoves", names) : t("admin.merge.passwordStays", names)}</div>
        </Row>
        <Row label={t("admin.merge.role")} part="role">
          <div>
            {roleLabel(preview.role_after)}
            {roleBefore !== preview.role_after && <span className="text-muted">{t("admin.merge.roleNow", { role: roleLabel(roleBefore) })}</span>}
          </div>
          {preview.target.deactivated_at && <div className="text-xs text-muted">{t("admin.merge.reactivates", names)}</div>}
        </Row>
        <Row label={t("admin.merge.channelsJoined")} part="joined">
          <Channels channels={preview.channels_joined} />
        </Row>
        {preview.channels_left.length > 0 && (
          <Row label={t("admin.merge.channelsLeft")} part="left">
            <Channels channels={preview.channels_left} danger />
            <div className="mt-1 text-xs text-danger">{t("admin.merge.channelsLeftNote", names)}</div>
          </Row>
        )}
        <Row label={t("admin.merge.dms")} part="dms">
          <div>{t("admin.merge.dmsMoved", { count: preview.dms_moved })}</div>
          {preview.dms_kept > 0 && <div className="text-xs text-muted">{t("admin.merge.dmsKept", { count: preview.dms_kept, target: target.username })}</div>}
        </Row>
        <Row label={t("admin.merge.posts")} part="counts">
          {t("admin.merge.postsCounts", { messages: preview.messages, reactions: preview.reactions, target: target.username })}
        </Row>
      </dl>
      <p data-merge="warning" className="flex gap-2 rounded-lg bg-danger/10 px-3 py-2 text-danger">
        <AlertTriangle size={16} className="mt-0.5 shrink-0" aria-hidden />
        <span>{t("admin.merge.warning", names)}</span>
      </p>
    </>
  );
}

function Row({ label, part, children }: { label: string; part: string; children: ReactNode }) {
  return (
    <div data-merge={part} className="grid grid-cols-[9rem_1fr] gap-3 px-3 py-2 max-sm:grid-cols-1 max-sm:gap-0.5">
      <dt className="text-xs text-muted sm:pt-0.5">{label}</dt>
      <dd className="min-w-0">{children}</dd>
    </div>
  );
}

function Channels({ channels, danger = false }: { channels: readonly MergeChannelRef[]; danger?: boolean }) {
  if (channels.length === 0) return <div>{t("admin.merge.none")}</div>;
  return (
    <ul className="flex flex-wrap gap-1">
      {channels.map((channel) => (
        <li key={channel.id} className={cn("rounded-md border px-1.5 py-0.5 text-xs [overflow-wrap:anywhere]", danger ? "border-danger/40 text-danger" : "border-line")}>
          #{channel.name}
        </li>
      ))}
    </ul>
  );
}
