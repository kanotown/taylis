/**
 * M259 (docs/TIMES_FEED.md §13): 「times にまとめて参加」 above the Times feed. The server's list of public channels I am not in
 * (`GET /channels?include=public`, a guest's already only the ones open to guests) gives the times I could follow; one
 * press (after a confirmation with the count) joins them one by one through the same `POST /channels/{id}/join` as the
 * preview's button. 「×」 hides the bar on this device until a times I have not seen here appears. Joining is following
 * (§1): there is no other way to follow, and leaving one again is the channel's own 「退出」.
 */
import { UserPlus, X } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import type { ChannelOut } from "../api/types";
import type { AppController } from "../state/app";
import { Button, IconButton } from "./primitives";
import { t } from "../i18n";

const DISMISSED_KEY = "chikuwa.timesFeed.joinAllDismissed";

function readDismissed(): string[] {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(DISMISSED_KEY) ?? "[]");
    return Array.isArray(value) ? value.filter((id): id is string => typeof id === "string") : [];
  } catch {
    return [];
  }
}

/** The times in `list` I could join: someone else's, not archived, and not one I am in (here or on the server). */
export function joinableTimes(list: readonly ChannelOut[], meId: string | null, isMember: (channelId: string) => boolean): ChannelOut[] {
  return list.filter((c) => c.times_owner_id && c.times_owner_id !== meId && !c.archived && c.membership == null && !isMember(c.id));
}

export function TimesJoinAll({ controller, onJoined }: { controller: AppController; onJoined: () => void }) {
  const store = controller.store;
  const meId = (store.me ?? controller.me)?.id ?? null;
  const api = controller.api;
  const online = controller.engine?.status === "online";
  const [list, setList] = useState<ChannelOut[]>([]);
  const [dismissed, setDismissed] = useState<string[]>(readDismissed);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    if (!api) return;
    try {
      setList(await api.channels(true));
    } catch {
      // Only a hint: without the list there is no bar (the feed itself shows a failed connection).
      setList([]);
    }
  }, [api]);
  useEffect(() => {
    if (online) void load();
  }, [online, load]);

  const joinable = joinableTimes(list, meId, (id) => !!store.getChannel(id)?.isMember);
  const shown = joinable.filter((c) => !dismissed.includes(c.id));
  if (!api || shown.length === 0) return null;

  const joinAll = async () => {
    if (!window.confirm(t("timesFeed.joinAllConfirm", { count: joinable.length }))) return;
    setBusy(true);
    let joined = 0;
    let failure: unknown = null;
    for (const channel of joinable) {
      try {
        store.upsertChannel(await api.joinChannel(channel.id), { isMember: true });
        joined += 1;
      } catch (error) {
        failure ??= error; // one message for the lot; the others are left to the next try
      }
    }
    setBusy(false);
    if (failure) controller.setError(failure);
    if (joined > 0) {
      controller.setNotice(t("timesFeed.joinAllDone", { count: joined }));
      onJoined();
    }
    void load();
  };
  const dismiss = () => {
    const next = [...new Set([...dismissed, ...joinable.map((c) => c.id)])];
    localStorage.setItem(DISMISSED_KEY, JSON.stringify(next));
    setDismissed(next);
  };

  return (
    <div data-times-join-all="" className="flex shrink-0 items-center gap-2 border-b border-line px-4 py-1.5 text-sm max-md:pr-2">
      <UserPlus size={16} className="shrink-0 text-muted" />
      <span className="min-w-0 flex-1 truncate">{t("timesFeed.joinAllText", { count: joinable.length })}</span>
      <Button variant="secondary" size="sm" className="shrink-0" disabled={busy || !online} onClick={() => void joinAll()}>
        {busy ? t("timesFeed.joinAllBusy") : t("timesFeed.joinAll")}
      </Button>
      <IconButton label={t("timesFeed.joinAllDismiss")} className="shrink-0 text-muted" disabled={busy} onClick={dismiss}>
        <X size={14} />
      </IconButton>
    </div>
  );
}
