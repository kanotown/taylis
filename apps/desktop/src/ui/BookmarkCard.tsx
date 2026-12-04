/**
 * M156 (WIKI.md §32, apps/shared/canvas_markdown.json `m156`): a bookmark — a URL alone in its paragraph of a canvas or
 * Docs page — drawn as a card. A link to another site gets its Open Graph card (the message cards' machinery: GET
 * /link-previews, asked for once it comes near the screen, LinkPreviewCard); the URL itself shows while there is no card
 * (loading, a page without a preview, a refusal). A link to this server's message is its message card; one to a canvas,
 * a page, a file of the drive and the like is drawn as the body draws that link (their own cards and chips).
 * M223 (WIKI.md §34.3-5): another site's URL of an allow-listed provider (ui/embeds.ts) is its click-to-load embed
 * (EmbedCard.tsx) instead of the card.
 */
import { ExternalLink } from "lucide-react";
import { useCallback, useSyncExternalStore } from "react";

import { openExternalLink } from "../platform/external";
import type { AppController } from "../state/app";
import { hostOf, LinkPreviewCard } from "./LinkPreviewCard";
import { inline } from "./MessageBody";
import { MessageLinkCard } from "./MessageLinkCard";
import { EmbedCard } from "./EmbedCard";
import { embedFor } from "./embeds";
import { parsePermalink } from "./permalink";

export function BookmarkCard({ controller, url }: { controller: AppController; url: string }) {
  const base = controller.api?.baseUrl ?? null;
  const store = controller.store;
  const messageId = base ? parsePermalink(base, url) : null;
  if (messageId) {
    return (
      <div data-bookmark={url} className="my-1.5">
        <MessageLinkCard controller={controller} messageId={messageId} url={url} />
      </div>
    );
  }
  if (base && url.toLowerCase().startsWith(base.toLowerCase().replace(/\/+$/, "") + "/")) {
    // This server's canvas, page, file or event: the card or chip the body draws for that link.
    return (
      <div data-bookmark={url} className="my-1.5">
        {inline([{ kind: "link", url }], store.users, { internalBase: base, controller, customEmoji: store.customEmoji, groups: store.groups, onOpenMessage: (id) => void controller.openPermalink(id) })}
      </div>
    );
  }
  const embed = embedFor(url);
  if (embed) return <EmbedCard controller={controller} url={url} match={embed} />;
  return <ExternalBookmark controller={controller} url={url} />;
}

function ExternalBookmark({ controller, url }: { controller: AppController; url: string }) {
  const subscribe = useCallback((listener: () => void) => controller.subscribeLinkPreviews(listener), [controller]);
  const preview = useSyncExternalStore(subscribe, () => controller.linkPreviews.get(url));
  return (
    <div data-bookmark={url} className="my-1.5">
      {!preview && (
        <a
          href={url}
          target="_blank"
          rel="noreferrer noopener"
          onClick={(event) => openExternalLink(event, url)}
          className="flex max-w-xl items-center gap-2 rounded-lg border border-line px-3 py-2 text-sm no-underline transition-colors hover:bg-panel"
        >
          <ExternalLink size={14} className="shrink-0 text-muted" aria-hidden="true" />
          <span className="min-w-0 truncate">
            <span className="text-muted">{hostOf(url)}</span>
            <span className="ml-2 text-accent">{url}</span>
          </span>
        </a>
      )}
      {/* Asks for the card once near the screen (nothing while unknown), then draws it in place of the link. */}
      <LinkPreviewCard controller={controller} url={url} />
    </div>
  );
}
