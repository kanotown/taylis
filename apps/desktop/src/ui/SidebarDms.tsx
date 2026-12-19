/**
 * 2026-12-19 (docs/MOBILE_UI.md §35): the desktop sidebar's DM list, Slack's 「DM」. The place 「DM」 (in the rail or as
 * a sidebar row) switches the sidebar to it; 「ホーム」 in the rail, or 「←」 here when the rail has no 「ホーム」, switches
 * back to the channels. My DMs and group DMs, pinned first, then my own DM, then the newest (the phone's DM tab, dmList);
 * a search over their names; each row the picture, the name and the time, then the last message, unread in bold with
 * its count. The list stays while a conversation is open, the open one highlighted.
 */
import { ArrowLeft, BellOff, Search, SquarePen, Users, X } from "lucide-react";
import { useState } from "react";

import type { AppController } from "../state/app";
import type { ChannelState } from "../sync/types";
import { Avatar, presenceDotOf } from "./Avatar";
import { hasUnread, showsSelfNotesPlaceholder } from "./channels";
import { dmRowFacts, useOpenSelfNotes } from "./DmListView";
import { clickOrNewTab, middleClickProps } from "./DesktopTabBar";
import { fullTimestamp } from "./format";
import { channelTitle, myDisplayName } from "./MainScreen";
import { dmList } from "./mobileTabs";
import { Badge, cn, IconButton, modKey } from "./primitives";
import { ChannelContextMenu, type ChannelRowAction, PinMark } from "./SidebarMenus";
import { EmojiText } from "./UserPopover";
import { t } from "../i18n";

export function SidebarDms({ controller, channels, currentId, pageOpen, unreadOnly, onToggleUnreadOnly, onOpen, onNewDm, onBack, onChannelAction, onOpenInNewTab }: {
  controller: AppController;
  channels: readonly ChannelState[];
  currentId: string | null;
  /** A place's page covers the conversation: no row is highlighted. */
  pageOpen: boolean;
  /** The sidebar's 「未読」: only the unread DMs (and the open one). */
  unreadOnly: boolean;
  onToggleUnreadOnly: () => void;
  onOpen: (id: string) => void;
  onNewDm: () => void;
  /** 「←」 back to the channels (only when the rail has no 「ホーム」). */
  onBack?: () => void;
  onChannelAction?: (channelId: string, action: ChannelRowAction) => void;
  onOpenInNewTab?: (channelId: string, foreground: boolean) => void;
}) {
  const store = controller.store;
  const meId = store.me?.id ?? controller.me?.id ?? null;
  const [query, setQuery] = useState("");
  const now = new Date();
  const all = dmList(channels, (c) => channelTitle(c, controller), meId, query, store.dmPins, store.closedDms);
  const rows = unreadOnly ? all.filter((c) => c.id === currentId || hasUnread(c, meId)) : all;
  const pinnedRows = rows.filter((c) => store.isDmPinned(c.id)).length;
  const myName = myDisplayName(controller);
  const placeholder = !unreadOnly && showsSelfNotesPlaceholder(channels, meId, myName, query);
  const { creating, open: openSelfNotes } = useOpenSelfNotes(controller, meId, onOpen);
  const row = (channel: ChannelState) => (
    <SidebarDmRow
      key={channel.id}
      controller={controller}
      channel={channel}
      meId={meId}
      now={now}
      active={channel.id === currentId && !pageOpen}
      onOpen={() => onOpen(channel.id)}
      onAction={onChannelAction}
      onNewTab={onOpenInNewTab && ((foreground: boolean) => onOpenInNewTab(channel.id, foreground))}
    />
  );
  return (
    <section data-sidebar-dms="" aria-label={t("sidebar.dms")} className="flex min-h-0 flex-col">
      <div className="flex items-center gap-1 px-1 pb-1 pt-2.5">
        {onBack && (
          <IconButton tone="sidebar" label={t("places.backToHome")} className="h-7 w-7" data-dms-back="" onClick={onBack}>
            <ArrowLeft size={16} />
          </IconButton>
        )}
        <h2 className={cn("min-w-0 flex-1 truncate text-[15px] font-bold text-sidebar-strong", !onBack && "pl-1.5")}>{t("sidebar.dms")}</h2>
        <IconButton tone="sidebar" label={t("sidebar.newDmKey", { key: `${modKey()}+Shift+K` })} className="h-7 w-7" onClick={onNewDm}>
          <SquarePen size={15} />
        </IconButton>
      </div>
      <div className="flex gap-1.5 px-1 pb-2 pt-1">
        <label className="flex h-8 min-w-0 flex-1 items-center gap-2 rounded-lg bg-sidebar-strong/8 px-2.5 focus-within:ring-2 focus-within:ring-accent/60">
          <Search size={14} className="shrink-0 opacity-70" />
          <input
            type="text"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            onKeyDown={(event) => { if (event.key === "Escape" && query) { event.preventDefault(); event.stopPropagation(); setQuery(""); } }}
            placeholder={t("dmList.search")}
            aria-label={t("dmList.filter")}
            className="min-w-0 flex-1 bg-transparent text-[13px] text-sidebar-strong outline-none placeholder:text-sidebar-fg/70"
          />
          {query && (
            <button type="button" aria-label={t("dmList.clear")} className="shrink-0 rounded opacity-70 hover:opacity-100" onClick={() => setQuery("")}>
              <X size={13} />
            </button>
          )}
        </label>
        <button
          type="button"
          aria-pressed={unreadOnly}
          title={unreadOnly ? t("sidebar.showAll") : t("sidebar.showUnreadOnly")}
          onClick={onToggleUnreadOnly}
          className={cn("h-8 rounded-lg px-2.5 text-xs font-medium transition-colors", unreadOnly ? "bg-accent-solid text-white" : "bg-sidebar-strong/8 hover:bg-sidebar-strong/14 hover:text-sidebar-strong")}
        >
          {t("sidebar.unread")}
        </button>
      </div>
      {rows.length === 0 && !placeholder ? (
        <p className="px-3 py-8 text-center text-[13px] opacity-75">{query.trim() ? t("dmList.noMatch") : unreadOnly ? t("sidebar.noUnreadDms") : t("dmList.none")}</p>
      ) : (
        <ul className="space-y-px">
          {rows.slice(0, pinnedRows).map(row)}
          {placeholder && meId && (
            <li>
              <button
                type="button"
                onClick={openSelfNotes}
                disabled={creating}
                aria-busy={creating}
                data-self-notes-placeholder=""
                className="flex w-full items-center gap-2.5 rounded-lg px-2 py-1.5 text-left transition-colors hover:bg-sidebar-hover hover:text-sidebar-strong disabled:opacity-60"
              >
                <Avatar id={meId} name={myName} size={32} className="rounded-lg" />
                <span className="min-w-0 flex-1 truncate text-[13.5px] font-medium">{myName}</span>
              </button>
            </li>
          )}
          {rows.slice(pinnedRows).map(row)}
        </ul>
      )}
    </section>
  );
}

/** One DM: the picture (with presence), the name and the time, the last message; its menu and 「新しいタブで開く」 as on the home list. */
function SidebarDmRow({ controller, channel, meId, now, active, onOpen, onAction, onNewTab }: {
  controller: AppController;
  channel: ChannelState;
  meId: string | null;
  now: Date;
  active: boolean;
  onOpen: () => void;
  onAction?: (channelId: string, action: ChannelRowAction) => void;
  onNewTab?: (foreground: boolean) => void;
}) {
  const store = controller.store;
  const { others, other, single, unread: unreadNow, badge, muted, title, time, preview, second } = dmRowFacts(controller, channel, meId, now);
  // The open conversation is not drawn unread (the home list's rule): it is being read.
  const unread = unreadNow && !active;
  return (
    <li>
      <ChannelContextMenu controller={controller} channel={channel} onAction={onAction} onOpenInNewTab={onNewTab && (() => onNewTab(true))}>
        <button
          type="button"
          data-dm-row={channel.id}
          aria-current={active ? "page" : undefined}
          {...middleClickProps(onNewTab)}
          onClick={(event) => { if (!clickOrNewTab(event, onNewTab)) onOpen(); }}
          title={title}
          className={cn(
            "flex w-full items-center gap-2.5 rounded-lg px-2 py-1.5 text-left transition-colors",
            active ? "bg-sidebar-active text-sidebar-active-fg" : "hover:bg-sidebar-hover hover:text-sidebar-strong",
            muted && !unread && !active && "opacity-60",
          )}
        >
          {others.length > 1 ? (
            <span className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-sidebar-strong/10" aria-hidden="true">
              <Users size={15} />
            </span>
          ) : other ? (
            <Avatar id={other} name={store.users.get(other)?.display_name ?? "?"} size={32} className="rounded-lg" presence={single ? presenceDotOf(store, single) : undefined} presenceClassName="border-sidebar" />
          ) : null}
          <span className="min-w-0 flex-1">
            <span className="flex items-baseline gap-2">
              <span data-dm-title="" className={cn("min-w-0 flex-1 truncate text-[13.5px] leading-5", unread ? "font-bold text-sidebar-strong" : "font-medium", active && "text-inherit")}>{title}</span>
              {time && (
                <span className={cn("shrink-0 text-[11px]", unread ? "font-semibold text-sidebar-strong" : "opacity-70", active && "text-inherit")} title={channel.last_message_at ? fullTimestamp(channel.last_message_at) : undefined}>
                  {time}
                </span>
              )}
            </span>
            <span className="flex items-center gap-1.5">
              <span data-dm-preview={preview ? "" : undefined} className={cn("min-w-0 flex-1 truncate text-[12px] leading-4", preview && unread ? "font-semibold text-sidebar-strong" : "opacity-75", active && "text-inherit")}>
                <EmojiText controller={controller} text={second} />
              </span>
              {store.isDmPinned(channel.id) && <PinMark size={12} className="opacity-70" />}
              {muted && <BellOff size={12} className="shrink-0 opacity-70" aria-label={t("home.muted")} />}
              {unread && badge > 0 && <Badge tone="danger">{badge}</Badge>}
              {unread && badge === 0 && <span className="h-2 w-2 shrink-0 rounded-full bg-sidebar-strong" aria-label={t("sidebar.unread")} />}
            </span>
          </span>
        </button>
      </ChannelContextMenu>
    </li>
  );
}
