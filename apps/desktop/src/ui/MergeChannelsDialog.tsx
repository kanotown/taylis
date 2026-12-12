/**
 * M245 (docs/MEMBERSHIP.md §7): 「ほかのチャンネルを統合…」 (administrators). Pick the channels to merge into this one, see
 * what happens (POST /channels/{id}/merge with dry_run: how many people join, how many of them guests), then merge: their
 * members join, each picked channel is archived with its history and says where it went.
 */
import { Hash, Lock, Search } from "lucide-react";
import { useMemo, useState } from "react";

import type { ChannelMergeOut } from "../api/types";
import type { AppController } from "../state/app";
import type { ChannelState } from "../sync/types";
import { Button, Input, Modal } from "./primitives";
import { t } from "../i18n";

/** The channels this one may take in: public or private (mine), not archived, not a times, not itself. */
export function mergeCandidates(channels: Iterable<ChannelState>, target: Pick<ChannelState, "id">): ChannelState[] {
  return [...channels]
    .filter((c) => c.id !== target.id && (c.type === "public" || (c.type === "private" && c.isMember)) && !c.archived && !c.times_owner_id)
    .sort((a, b) => (a.name ?? "").localeCompare(b.name ?? "", "ja"));
}

/** Whether 「ほかのチャンネルを統合…」 is offered on this channel (administrators, the same channels the server takes). */
export function canMergeInto(channel: Pick<ChannelState, "type" | "archived" | "times_owner_id" | "isMember">, can: (capability: "channels.manage_any") => boolean): boolean {
  return (channel.type === "public" || (channel.type === "private" && channel.isMember)) && !channel.archived && !channel.times_owner_id && can("channels.manage_any");
}

export function MergeChannelsDialog({ controller, channel, onClose }: { controller: AppController; channel: ChannelState; onClose: () => void }) {
  const [query, setQuery] = useState("");
  const [picked, setPicked] = useState<string[]>([]);
  const [preview, setPreview] = useState<ChannelMergeOut | null>(null);
  const [busy, setBusy] = useState(false);
  const name = channel.name ?? "";
  const candidates = useMemo(() => mergeCandidates(controller.store.channels.values(), channel), [controller.store.channels, channel]);
  const shown = candidates.filter((c) => !query.trim() || (c.name ?? "").toLowerCase().includes(query.trim().toLowerCase()));
  const toggle = (id: string) => setPicked((current) => (current.includes(id) ? current.filter((x) => x !== id) : [...current, id]));
  const pickedList = candidates.filter((c) => picked.includes(c.id)).map((c) => `#${c.name}`).join(t("common.listSeparator"));

  const next = async () => {
    setBusy(true);
    const out = await controller.mergeChannels(channel.id, picked, true);
    setBusy(false);
    if (out) setPreview(out);
  };
  const merge = async () => {
    setBusy(true);
    const out = await controller.mergeChannels(channel.id, picked, false);
    setBusy(false);
    if (!out) return;
    controller.setNotice(t("merge.done", { name }));
    onClose();
  };

  return (
    <Modal onClose={onClose} title={t("merge.title", { name })} className="w-[560px]">
      {!preview ? (
        <>
          <p className="mt-2 text-sm text-muted">{t("merge.pick", { name })}</p>
          <div className="relative mt-3">
            <Search size={15} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-muted" />
            <Input value={query} autoFocus placeholder={t("merge.filter")} className="pl-9" onChange={(e) => setQuery(e.target.value)} />
          </div>
          <ul className="mt-3 max-h-[320px] divide-y divide-line overflow-y-auto rounded-xl border border-line" aria-label={t("merge.title", { name })}>
            {shown.map((c) => (
              <li key={c.id}>
                <label className="flex cursor-pointer items-center gap-3 px-3 py-2 text-sm hover:bg-panel">
                  <input type="checkbox" className="h-4 w-4 accent-[var(--accent)]" checked={picked.includes(c.id)} onChange={() => toggle(c.id)} />
                  <span className="text-muted">{c.type === "private" ? <Lock size={14} /> : <Hash size={14} />}</span>
                  <span className="min-w-0 flex-1 truncate">{c.name}</span>
                </label>
              </li>
            ))}
            {shown.length === 0 && <li className="px-3 py-6 text-center text-sm text-muted">{t("merge.none")}</li>}
          </ul>
          <div className="mt-4 flex justify-end gap-2">
            <Button variant="secondary" onClick={onClose}>{t("common.cancel")}</Button>
            <Button disabled={picked.length === 0 || busy} onClick={() => void next()}>{t("merge.next")}</Button>
          </div>
        </>
      ) : (
        <>
          <p className="mt-3 text-sm font-medium" data-merge-people="">
            {preview.added_count === 0
              ? t("merge.noPeople")
              : preview.guest_count > 0
                ? t("merge.peopleGuests", { count: preview.added_count, name, guests: preview.guest_count })
                : t("merge.people", { count: preview.added_count, name })}
          </p>
          <ul className="mt-3 list-disc space-y-1.5 pl-5 text-sm text-muted">
            <li>{t("merge.noteArchive", { list: pickedList })}</li>
            {preview.added_count > 0 && <li>{t("merge.noteHistory", { name })}</li>}
            {preview.guest_count > 0 && <li className="text-ink">{t("merge.noteGuests", { name })}</li>}
            <li>{t("merge.noteIntegrations", { list: pickedList })}</li>
          </ul>
          <div className="mt-4 flex justify-end gap-2">
            <Button variant="secondary" disabled={busy} onClick={() => setPreview(null)}>{t("merge.back")}</Button>
            <Button variant="danger" disabled={busy} onClick={() => void merge()}>{t("merge.submit")}</Button>
          </div>
        </>
      )}
    </Modal>
  );
}
