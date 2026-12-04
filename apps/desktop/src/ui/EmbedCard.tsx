/**
 * M223 (WIKI.md §34.3-5, §34.13; owner's decision U6): a bookmark of an allow-listed provider (ui/embeds.ts,
 * apps/shared/embed-providers.json) — YouTube, Vimeo, Google Maps, Google Docs / Slides / Sheets, Figma — drawn as a
 * click-to-load embed. Until 「▶ 読み込む」 is pressed nothing of the provider loads: the box shows the provider's name and
 * an icon drawn here, and the title the server's link preview fetched (GET /link-previews: the server's request; the
 * preview's picture is the provider's and is never drawn here). Pressed, the box holds the provider's frame
 * (`sandbox`, `allow`, `referrerpolicy` from the table; the CSP's frame-src lets only the table's origins in). Where the
 * page cannot frame the provider (YouTube without a Referer: the macOS app) the button opens the URL in the browser.
 * The frame goes when the block leaves the screen's tree (a reload, another page): it never loads by itself again.
 */
import { ExternalLink, Play } from "lucide-react";
import { type HTMLAttributeReferrerPolicy, useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";

import { openExternalLink, openOutside } from "../platform/external";
import type { AppController } from "../state/app";
import { t } from "../i18n";
import { useNearScreen } from "./Attachments";
import { type EmbedMatch, framesHere, providerName } from "./embeds";
import { embedIcon } from "./embedIcon";
import { EMBED_ALLOW, EMBED_REFERRER_POLICY, EMBED_SANDBOX } from "./embedProvidersData";
import { hostOf } from "./LinkPreviewCard";

export function EmbedCard({ controller, url, match }: { controller: AppController; url: string; match: EmbedMatch }) {
  const { provider, src } = match;
  const name = providerName(provider);
  const [loaded, setLoaded] = useState(false);
  // The title only: the link preview the bookmark card asks for once near the screen (the server fetches it).
  const subscribe = useCallback((listener: () => void) => controller.subscribeLinkPreviews(listener), [controller]);
  const preview = useSyncExternalStore(subscribe, () => controller.linkPreviews.get(url));
  const box = useRef<HTMLDivElement>(null);
  const near = useNearScreen(box, preview === undefined);
  useEffect(() => {
    if (near && preview === undefined) controller.linkPreview(url);
  }, [near, preview, controller, url]);
  const title = preview?.title?.trim() || url;
  const frames = framesHere(provider);
  const [w, h] = provider.aspect;
  return (
    <div data-bookmark={url} data-embed={provider.id} data-embed-loaded={loaded ? "true" : "false"} className="my-2 w-full max-w-xl">
      <div ref={box} className="relative w-full overflow-hidden rounded-lg border border-line bg-panel" style={{ aspectRatio: `${w} / ${h}` }}>
        {loaded ? (
          <iframe
            src={src}
            title={t("docs.embed.frameTitle", { provider: name, title })}
            sandbox={EMBED_SANDBOX}
            allow={EMBED_ALLOW}
            referrerPolicy={EMBED_REFERRER_POLICY as HTMLAttributeReferrerPolicy}
            allowFullScreen
            className="absolute inset-0 h-full w-full border-0 bg-black"
          />
        ) : (
          <div className="absolute inset-0 flex flex-col items-center justify-center gap-2 px-6 text-center">
            {embedIcon(provider.icon, 28, "text-muted")}
            <div className="line-clamp-2 max-w-full break-all text-sm font-medium text-ink [word-break:break-word]">{title}</div>
            <div className="text-xs text-muted">{name} · {hostOf(url)}</div>
            <button
              type="button"
              data-pe-own=""
              data-embed-load=""
              className="mt-1 inline-flex items-center gap-1.5 rounded-full border border-line bg-canvas px-4 py-1.5 text-sm font-medium text-ink shadow-sm transition-colors hover:bg-accent-soft/60"
              onClick={(event) => {
                event.stopPropagation();
                if (frames) setLoaded(true);
                else openOutside(url);
              }}
            >
              <Play size={14} fill="currentColor" aria-hidden="true" />
              {frames ? t("docs.embed.load") : t("docs.embed.openOutside")}
            </button>
            <div className="text-[11px] text-muted">{frames ? t("docs.embed.notice", { provider: name }) : t("docs.embed.noticeOutside", { provider: name })}</div>
          </div>
        )}
      </div>
      <div className="mt-1 flex items-center gap-1.5 text-xs text-muted">
        {embedIcon(provider.icon, 12)}
        <span>{name}</span>
        <span aria-hidden="true">·</span>
        <a
          href={url}
          target="_blank"
          rel="noreferrer noopener"
          data-pe-own=""
          onClick={(event) => openExternalLink(event, url)}
          className="inline-flex items-center gap-1 text-muted underline decoration-line underline-offset-4 hover:text-ink"
        >
          <ExternalLink size={11} aria-hidden="true" />
          {t("docs.embed.openInBrowser")}
        </a>
      </div>
    </div>
  );
}
