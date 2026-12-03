import { Command } from "cmdk";
import { AtSign, FileText, Hash, Lock, Search } from "lucide-react";
import { Dialog } from "radix-ui";
import { useEffect, useState } from "react";

import type { CanvasMeta, PageItem } from "../api/types";
import type { AppController } from "../state/app";
import type { ChannelState } from "../sync/types";
import { Avatar } from "./Avatar";
import { badgeCount, hasUnread, isDmChannel } from "./channels";
import { jumpConversations } from "./home";
import { isImeKeyEvent } from "./ime";
import { channelTitle } from "./MainScreen";
import { pageTitle } from "./docsActions";
import { useWikiHub } from "./DocsTree";
import { jumpPages, pagePath, SWITCHER_RECENT } from "./docsInfo";
import { PageIcon } from "./PageIcon";
import { Badge, Kbd } from "./primitives";
import { t } from "../i18n";

/**
 * Cmd/Ctrl+K: jump to a channel or DM by typing part of its name. M37: filtered and ordered by the shared jump-match rule
 * (apps/shared/jump-match.json, as the phones' 「移動・検索」), not cmdk's fuzzy matching; empty, unread first, then by name.
 * M224 (WIKI.md §34.3-6): Docs pages too — typed, the pages of the tree here whose title matches (the same rule, at most
 * 8, after the conversations, with where they are); empty, my 5 recent pages (first in 「ドキュメント」, else after the
 * conversations).
 */
export function QuickSwitcher({ controller, onOpen, onOpenCanvas, onOpenPage, docsFirst = false, onClose, placeholder }: {
  controller: AppController;
  onOpen: (id: string) => void;
  /** M44: canvases of my conversations whose title matches follow the conversations. */
  onOpenCanvas?: (canvas: CanvasMeta) => void;
  /** M224: a Docs page (absent: a server without Docs, or not offered here). */
  onOpenPage?: (pageId: string) => void;
  /** M224: 「ドキュメント」 is on screen: with nothing typed, the recent pages come first. */
  docsFirst?: boolean;
  onClose: () => void;
  /** The input's hint in place of the usual one (⌘T: the pick opens in a new tab, MOBILE_UI.md §19). */
  placeholder?: string;
}) {
  const store = controller.store;
  const me = store.me?.id;
  const [query, setQuery] = useState("");
  const [canvases, setCanvases] = useState<CanvasMeta[]>([]);
  useEffect(() => {
    if (!onOpenCanvas) return;
    let live = true;
    void controller.myCanvases(null, 200).then((page) => {
      if (live && page) setCanvases(page.items);
    });
    return () => {
      live = false;
    };
  }, [controller, !!onOpenCanvas]); // eslint-disable-line react-hooks/exhaustive-deps
  const needle = query.trim().normalize("NFKC").toLowerCase();
  const canvasHits = needle && onOpenCanvas ? canvases.filter((c) => c.title.normalize("NFKC").toLowerCase().includes(needle)).slice(0, 6) : [];
  // M224: the Docs pages (the tree here; my recent ones read when the switcher opens).
  const hub = useWikiHub(controller);
  const docs = !!onOpenPage && !!hub?.available;
  useEffect(() => {
    if (docs) void hub?.loadRecent();
  }, [docs, hub]);
  const untitled = t("docs.untitled");
  const pageHits = docs && hub ? (query.trim() ? jumpPages(query, hub.pages, untitled) : hub.recentPages(SWITCHER_RECENT).map((page) => ({ page, path: pagePath(hub.pages, page.id, untitled) }))) : [];
  const all = [...store.channels.values()];
  const channels: ChannelState[] = query.trim()
    ? jumpConversations(query, all, { users: store.users, meId: me ?? null, me: store.me ?? controller.me, title: (c) => channelTitle(c, controller).replace(/^#/, "") }, Number.POSITIVE_INFINITY)
    : all
        .filter((c) => c.isMember && !c.archived)
        .sort((a, b) => Number(hasUnread(b, me ?? null)) - Number(hasUnread(a, me ?? null)) || channelTitle(a, controller).localeCompare(channelTitle(b, controller), "ja"));

  const pageGroup = pageHits.length > 0 && onOpenPage ? (
    <Command.Group heading={query.trim() ? t("nav.docs") : t("switcher.recentPages")} className={GROUP}>
      {pageHits.map(({ page, path }) => <PageOption key={page.id} controller={controller} page={page} path={path} onSelect={() => onOpenPage(page.id)} />)}
    </Command.Group>
  ) : null;

  return (
    <Dialog.Root open onOpenChange={(open) => { if (!open) onClose(); }}>
      <Dialog.Portal>
        <Dialog.Overlay className="rx-overlay fixed inset-0 z-40 bg-black/40 backdrop-blur-[2px]" />
        <Dialog.Content className="rx-drop fixed left-1/2 top-[14vh] z-50 w-[540px] max-w-[92vw] -translate-x-1/2 overflow-hidden rounded-2xl border border-line bg-canvas text-ink shadow-2xl focus:outline-none">
          <Dialog.Title className="sr-only">{t("switcher.title")}</Dialog.Title>
          <Dialog.Description className="sr-only">{t("switcher.description")}</Dialog.Description>
          {/* cmdk skips keys with isComposing / 229 itself; the WebKit Enter that comes right after compositionend has
              neither, so it is marked handled here (cmdk ignores a prevented key). */}
          <Command label={t("switcher.title")} loop shouldFilter={false} onKeyDown={(e) => { if (e.key === "Enter" && !e.nativeEvent.isComposing && e.keyCode !== 229 && isImeKeyEvent(e)) e.preventDefault(); }}>
            <div className="flex items-center gap-2.5 border-b border-line px-4">
              <Search size={16} className="shrink-0 text-muted" />
              <Command.Input autoFocus value={query} onValueChange={setQuery} placeholder={placeholder ?? (docs ? t("switcher.placeholderDocs") : onOpenCanvas ? t("switcher.placeholderCanvas") : t("switcher.placeholder"))} className="h-12 flex-1 bg-transparent text-sm text-ink outline-none placeholder:text-muted" />
              <Kbd>Esc</Kbd>
            </div>
            <Command.List className="max-h-[52vh] overflow-y-auto p-1.5">
              <Command.Empty className="px-3 py-8 text-center text-sm text-muted">{t("switcher.empty")}</Command.Empty>
              {docsFirst && !query.trim() && pageGroup}
              {channels.map((channel) => {
                const title = channelTitle(channel, controller);
                const other = isDmChannel(channel) ? (channel.dm_user_ids ?? []).find((id) => id !== me) : undefined;
                const badge = badgeCount(channel);
                return (
                  <Command.Item
                    key={channel.id}
                    value={channel.id}
                    onSelect={() => onOpen(channel.id)}
                    className="flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-sm"
                  >
                    {isDmChannel(channel) ? (
                      other ? <Avatar id={other} name={store.users.get(other)?.display_name ?? "?"} size={22} className="rounded-md text-[10px]" /> : <AtSign size={16} className="text-muted" />
                    ) : channel.type === "private" ? (
                      <Lock size={16} className="text-muted" />
                    ) : (
                      <Hash size={16} className="text-muted" />
                    )}
                    <span className="flex-1 truncate">{title.replace(/^#/, "")}</span>
                    {channel.topic && !isDmChannel(channel) && <span className="max-w-[40%] truncate text-xs text-muted">{channel.topic}</span>}
                    {hasUnread(channel, me ?? null) && (badge > 0 ? <Badge tone="danger">{badge}</Badge> : <span className="h-2 w-2 rounded-full bg-accent" />)}
                  </Command.Item>
                );
              })}
              {!(docsFirst && !query.trim()) && pageGroup}
              {canvasHits.length > 0 && (
                <Command.Group heading={t("nav.canvases")} className={GROUP}>
                  {canvasHits.map((canvas) => {
                    const channel = store.getChannel(canvas.channel_id);
                    return (
                      <Command.Item key={canvas.id} value={`canvas:${canvas.id}`} onSelect={() => onOpenCanvas?.(canvas)} className="flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-sm">
                        <FileText size={16} className="text-accent" />
                        <span className="flex-1 truncate">{canvas.title}</span>
                        <span className="max-w-[40%] truncate text-xs text-muted">{channel ? channelTitle(channel, controller) : ""}</span>
                      </Command.Item>
                    );
                  })}
                </Command.Group>
              )}
            </Command.List>
            <div className="flex items-center gap-3 border-t border-line px-4 py-2 text-[11px] text-muted">
              <span className="flex items-center gap-1"><Kbd>↑↓</Kbd> {t("searchBar.select")}</span>
              <span className="flex items-center gap-1"><Kbd>Enter</Kbd> {t("dialogs.open")}</span>
            </div>
          </Command>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

const GROUP = "[&_[cmdk-group-heading]]:px-2.5 [&_[cmdk-group-heading]]:pb-1 [&_[cmdk-group-heading]]:pt-2 [&_[cmdk-group-heading]]:text-[11px] [&_[cmdk-group-heading]]:font-semibold [&_[cmdk-group-heading]]:text-muted";

/** M224: a Docs page in the switcher — its icon, title and where it is. */
function PageOption({ controller, page, path, onSelect }: { controller: AppController; page: PageItem; path: string; onSelect: () => void }) {
  return (
    <Command.Item value={`page:${page.id}`} onSelect={onSelect} className="flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-sm" data-switcher-page={page.id}>
      <PageIcon controller={controller} icon={page.icon} kind={page.kind} size={16} />
      <span className="flex-1 truncate">{pageTitle(page, t("docs.untitled"))}</span>
      {path && <span className="max-w-[45%] truncate text-xs text-muted">{path}</span>}
    </Command.Item>
  );
}
