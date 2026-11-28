import { Download, ExternalLink, FileText, Film, FolderInput, HardDriveDownload, Image as ImageIcon, Images, Loader2, Music, Play, X } from "lucide-react";
import { type FocusEvent, lazy, type PointerEvent, type ReactNode, type RefObject, Suspense, useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";

import { blobLimitFor } from "../api/blobLimits";
import type { AttachmentOut } from "../api/types";
import type { AppController } from "../state/app";
import { DocumentCard } from "./DocumentPreview";
import { documentPreviewState, fitBox, formatDuration, formatSize, groupAttachments, hasPoster, isHeif, loadsInlineVideo, mediaKind, photoBox, photoLayout, type PictureKind, VIDEO_TILE_MAX, VIDEO_TILE_PLACEHOLDER, viewerPictures } from "./attachmentLayout";
import { scrollParent } from "./LinkPreviewCard";
import { Button, cn } from "./primitives";
import { knownVideoSize, rememberVideoSize, subscribeVideoSizes } from "./videoSource";
import { expectsPicture, PictureCheck, type PlaybackProblem, playbackProblem, showsNoPicture, STREAM_RENEWALS_MAX, STREAM_STALL_MS, STREAM_TICKET_STALE_MS } from "./videoPlayback";
import { useHoverControls } from "./useHoverControls";
import { t } from "../i18n";
import { FileName } from "./FileName";
import { VIEWER_BUTTON, ViewerBody, ViewerCloseButton, ViewerFrame } from "./ViewerHeader";
import { isTauri } from "../platform/env";
import { driveFileOf } from "../drive/listing";
import { AudioPlayer } from "./AudioPlayer";
import { claimPlayback } from "./playbackFocus";
import { useTransparentBackdrop } from "./transparency";
import { useMediaSource } from "./useMediaSource";
import { postedItemId, postedView } from "../drive/channelFiles";
import { onBackOnline } from "../platform/backOnline";
import { cachedThumbnail, dropThumbnail, holdThumbnail } from "./thumbnailCache";
import { MovedPostedFile, PostedFileLine, RemovedPostedFile } from "./ChannelFiles";
// Loaded when asked for: the viewers are in the share page's bundle too (share.html), which has no drive dialogs.
const SaveToDriveDialog = lazy(() => import("./DriveConversation").then((module) => ({ default: module.SaveToDriveDialog })));
const AddToAlbumDialog = lazy(() => import("./AlbumDialogs").then((module) => ({ default: module.AddToAlbumDialog })));

export { formatSize };

/**
 * Images show their thumbnail (fetched with the bearer token), videos a tile in their own shape that plays in the
 * viewer (M38), PDFs and Office files with a preview a card with the first page (M108, DocumentPreview.tsx), other
 * files a download row. One photo keeps its own shape; two or more are equal squares in a row
 * that wraps only when it is full (M38, as Slack; it was a two-column grid, so a third photo always broke the line).
 * The column is `items-start`: a tile is only as wide as its picture, so a click beside it does nothing (a stretched
 * button made the whole message width open the photo).
 */
export function AttachmentList({ attachments, controller, downloadable = true, channelId = null }: {
  attachments: AttachmentOut[];
  controller: AppController;
  /** False while the message is still being sent or failed to send: no download buttons on its files (2026-10-07). */
  downloadable?: boolean;
  /** The message's conversation (CF2: who may put a trashed file back). */
  channelId?: string | null;
}) {
  if (attachments.length === 0) return null;
  // CF2 (docs/CHANNEL_FILES.md §12.1): a posted file in the trash or deleted is 「削除されたファイル」, one moved elsewhere is
  // drawn only for who can read it there; the others as before.
  const shown = attachments.filter((attachment) => postedView(attachment) === "plain" || postedView(attachment) === "available");
  const moved = attachments.filter((attachment) => postedView(attachment) === "moved");
  const gone = attachments.filter((attachment) => postedView(attachment) === "gone");
  if (moved.length === 0 && gone.length === 0) return <AttachmentGroups attachments={attachments} controller={controller} downloadable={downloadable} />;
  const channel = channelId ? controller.store.getChannel(channelId) ?? null : null;
  return (
    <div data-attachments-posted="" className="flex flex-col items-start gap-2">
      {shown.length > 0 && <AttachmentGroups attachments={shown} controller={controller} downloadable={downloadable} />}
      {moved.map((attachment) => (
        <MovedPostedFile key={attachment.id} attachment={attachment} controller={controller}>
          <AttachmentGroups attachments={[attachment]} controller={controller} downloadable={downloadable} />
        </MovedPostedFile>
      ))}
      {gone.length > 0 && (
        <div className="mt-1.5 flex max-w-full flex-wrap gap-2">
          {gone.map((attachment) => <RemovedPostedFile key={attachment.id} attachment={attachment} controller={controller} channel={channel} />)}
        </div>
      )}
    </div>
  );
}

/** The files drawn as they are: photos, videos, sounds, then documents and other files. */
function AttachmentGroups({ attachments, controller, downloadable }: { attachments: AttachmentOut[]; controller: AppController; downloadable: boolean }) {
  const { photos, videos, audios, files } = groupAttachments(attachments);
  return (
    <div data-attachments="" className="mt-1.5 flex flex-col items-start gap-2">
      {photoLayout(photos.length) === "row" ? (
        <div data-photo-grid="" className="flex flex-wrap gap-1.5 self-stretch">
          {photos.map((attachment) => <Thumbnail key={attachment.id} attachment={attachment} controller={controller} downloadable={downloadable} square />)}
        </div>
      ) : (
        photos.map((attachment) => <Thumbnail key={attachment.id} attachment={attachment} controller={controller} downloadable={downloadable} />)
      )}
      {videos.length > 0 && (
        <div data-video-row="" className="flex max-w-full flex-wrap items-start gap-1.5">
          {videos.map((attachment) => <VideoTile key={attachment.id} attachment={attachment} controller={controller} downloadable={downloadable} />)}
        </div>
      )}
      {audios.length > 0 && (
        // 2026-10-28 (docs/PREVIEWS.md §13): a sound plays in its row; it used to download.
        <div data-audio-row="" className="flex max-w-full flex-col items-start gap-1.5">
          {audios.map((attachment) => <AudioPlayer key={attachment.id} attachment={attachment} controller={controller} downloadable={downloadable} />)}
        </div>
      )}
      {files.length > 0 && (
        <div className="flex max-w-full flex-wrap items-start gap-2">
          {files.map((attachment) => documentPreviewState(attachment) ? (
            // M108: a PDF / Office file with a preview (being made, or ready).
            <DocumentCard key={attachment.id} attachment={attachment} controller={controller} />
          ) : (
            <button
              key={attachment.id}
              type="button"
              className="group flex max-w-full items-center gap-2 rounded-xl border border-line bg-panel px-3 py-2 text-left text-sm text-ink hover:border-accent/50 hover:bg-accent-soft/40"
              aria-label={t("attach.downloadName", { name: attachment.filename })}
              onClick={() => void controller.downloadAttachment(attachment)}
            >
              <FileText size={18} className="shrink-0 text-muted" />
              <FileName name={attachment.filename} className="max-w-64" />
              <span className="text-xs text-muted">{formatSize(attachment.size_bytes)}</span>
              {/* The whole row downloads; the icon says so on hover and on keyboard focus (hover only with a mouse). */}
              {downloadable && <Download data-download-hint="" size={14} aria-hidden className="text-muted opacity-0 transition-opacity group-hover:opacity-100 group-focus-visible:opacity-100" />}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

/** Fetches an attachment image with the bearer token and hands back an object URL (revoked on unmount). */
export function useAttachmentUrl(controller: AppController, attachment: AttachmentOut, kind: "thumbnail" | "content", enabled = true): string | null {
  return useAttachmentImage(controller, attachment, kind, enabled).url;
}

/**
 * Keep failures separate from loading, and ignore responses from a previous image or attempt. M193: a thumbnail (or
 * poster) comes from the session's thumbnail cache (thumbnailCache.ts: one download however many tiles show it, at
 * most 6 at once, a download that stalls fails, kept for scrolling back); one already kept is drawn at once even
 * before `enabled` (a tile not yet near the screen). A failed thumbnail is asked again when the connection comes back.
 */
export function useAttachmentImage(controller: AppController, attachment: AttachmentOut, kind: "thumbnail" | "content", enabled = true) {
  const api = controller.api;
  const [attempt, setAttempt] = useState(0);
  const key = `${attachment.id}/${kind}/${attempt}`;
  const thumbnailPath = kind === "thumbnail" ? `/api/v1/attachments/${attachment.id}/thumbnail` : null;
  const kept = thumbnailPath && api ? cachedThumbnail(api, thumbnailPath) : null;
  const active = enabled || kept !== null;
  const [state, setState] = useState({ key, api, url: null as string | null, failed: false });
  useEffect(() => {
    if (!active) return;
    let cancelled = false;
    if (thumbnailPath) {
      if (!api) {
        setState({ key, api, url: null, failed: true });
        return;
      }
      const hold = holdThumbnail(api, thumbnailPath);
      setState({ key, api, url: hold.url, failed: false });
      if (!hold.url) {
        hold.ready.then(
          (url) => { if (!cancelled) setState({ key, api, url, failed: false }); },
          () => { if (!cancelled) setState({ key, api, url: null, failed: true }); },
        );
      }
      return () => {
        cancelled = true;
        hold.release();
      };
    }
    let objectUrl: string | null = null;
    setState({ key, api, url: null, failed: false });
    void (async () => {
      try {
        if (!api) throw new Error("No session");
        // The original is read up to what the file says it is (2026-11-16).
        const blob = await api.fetchBlob(`/api/v1/attachments/${attachment.id}/content`, undefined, blobLimitFor(attachment.size_bytes));
        if (cancelled) return;
        objectUrl = URL.createObjectURL(blob);
        setState({ key, api, url: objectUrl, failed: false });
      } catch {
        if (!cancelled) setState({ key, api, url: null, failed: true });
      }
    })();
    return () => {
      cancelled = true;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [attachment.id, api, kind, active, key]);
  const current = active && state.key === key && state.api === api;
  const failed = current && state.failed;
  // M193: back online, a failed thumbnail tries again by itself (the Retry button stays).
  useEffect(() => (failed && thumbnailPath ? onBackOnline(() => setAttempt((value) => value + 1)) : undefined), [failed, thumbnailPath]);
  return {
    url: current ? (state.url ?? (state.failed ? null : kept)) : kept,
    failed,
    retry: () => setAttempt((value) => value + 1),
    onError: () => {
      if (thumbnailPath && api) dropThumbnail(api, thumbnailPath); // a bad copy: downloaded again on a retry
      setState((value) => value.key === key && value.api === api ? { ...value, url: null, failed: true } : value);
    },
  };
}

/**
 * M193: whether `ref`'s element has come within a screen of its scrolling view (once true it stays): a picture in a
 * conversation starts downloading only then, so a channel of 500 rows no longer asks for every picture at once.
 * True from the start without IntersectionObserver.
 */
export function useNearScreen(ref: RefObject<HTMLElement | null>, wanted = true): boolean {
  const [near, setNear] = useState(() => typeof IntersectionObserver === "undefined");
  useEffect(() => {
    const element = ref.current;
    if (!wanted || near || !element || typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver((entries) => {
      if (!entries.some((entry) => entry.isIntersecting)) return;
      observer.disconnect();
      setNear(true);
    }, { root: scrollParent(element), rootMargin: "100% 0px" });
    observer.observe(element);
    return () => observer.disconnect();
  }, [wanted, near]);
  return near;
}

/**
 * The photo viewer's picture (§23, docs/ALBUMS.md): the first of `pictures` that comes and is drawn — a failed fetch
 * (404 display_not_found, an older server) or an engine that cannot draw it (`onError`: a HEIC original in Chromium /
 * WebView2) moves to the next. `retry` starts again from the first.
 */
export function useViewerPicture(controller: AppController, attachment: AttachmentOut, pictures: readonly PictureKind[]) {
  const api = controller.api;
  const [attempt, setAttempt] = useState(0);
  const [at, setAt] = useState(0);
  const order = pictures.join(",");
  const key = `${attachment.id}/${order}/${attempt}`;
  // A new photo, list or attempt starts at the first picture.
  const [seen, setSeen] = useState(key);
  if (seen !== key) {
    setSeen(key);
    setAt(0);
  }
  const index = seen === key ? at : 0;
  const kind = pictures[index] ?? null;
  const [state, setState] = useState({ key: "", url: null as string | null });
  const stepKey = `${key}/${index}`;
  useEffect(() => {
    if (!kind) return;
    let objectUrl: string | null = null;
    let cancelled = false;
    setState({ key: stepKey, url: null });
    void (async () => {
      try {
        if (!api) throw new Error("No session");
        const blob = await (kind === "content" ? api.fetchBlob(`/api/v1/attachments/${attachment.id}/content`, undefined, blobLimitFor(attachment.size_bytes)) : api.fetchBlob(`/api/v1/attachments/${attachment.id}/${kind}`));
        if (cancelled) return;
        objectUrl = URL.createObjectURL(blob);
        setState({ key: stepKey, url: objectUrl });
      } catch {
        if (!cancelled) setAt((value) => (value === index ? value + 1 : value));
      }
    })();
    return () => {
      cancelled = true;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [api, attachment.id, kind, index, stepKey]);
  return {
    url: state.key === stepKey ? state.url : null,
    kind,
    failed: kind === null,
    retry: () => setAttempt((value) => value + 1),
    onError: () => setAt((value) => (value === index ? value + 1 : value)),
  };
}

/**
 * `square`: a tile of the photo row (`photo-tile`: filled, cropped to a square); otherwise the image's own shape up to
 * a cap, and the button is only as large as the image.
 */
function Thumbnail({ attachment, controller, square = false, downloadable = true }: { attachment: AttachmentOut; controller: AppController; square?: boolean; downloadable?: boolean }) {
  // M193: downloaded once the tile comes within a screen of the view (the list keeps up to 500 rows).
  const tile = useRef<HTMLButtonElement>(null);
  const near = useNearScreen(tile);
  const { url, failed, retry, onError } = useAttachmentImage(controller, attachment, "thumbnail", near);
  const [open, setOpen] = useState(false);
  const reveal = useDownloadReveal();
  // Its final size from the start when the server knows the photo's (attachmentLayout.photoBox).
  const box = square ? null : photoBox(attachment);
  return (
    <>
      {failed ? (
        <div className={cn("flex flex-col gap-2 rounded-xl border border-line bg-panel p-3 text-sm", square ? "photo-tile overflow-hidden" : "w-64 max-w-full")}>
          <FileName name={attachment.filename} />
          <span role="status" className="text-muted">{t("attach.imageFailed")}</span>
          <div className="flex flex-wrap gap-2">
            <Button size="sm" variant="secondary" onClick={retry}>{t("common.retry")}</Button>
            <Button size="sm" variant="ghost" onClick={() => setOpen(true)}>{t("attach.openOriginal")}</Button>
          </div>
        </div>
      ) : <div data-media-tile="" className={cn("relative max-w-full", square && "photo-tile")} {...reveal.handlers}>
      <button
        ref={tile}
        type="button"
        className={cn("block max-w-full overflow-hidden rounded-xl border border-line bg-panel transition-shadow hover:shadow-md", square && "aspect-square w-full")}
        style={box ? { width: box.width, aspectRatio: `${box.width} / ${box.height}` } : undefined}
        data-photo-box={box ? `${box.width}x${box.height}` : undefined}
        title={`${attachment.filename} (${formatSize(attachment.size_bytes)}) — ${t("attach.clickToZoom")}`}
        onClick={() => setOpen(true)}
      >
        {url ? (
          // The picture is rounded too (the frame's inner radius): its right corners showed square on a single photo
          // where the frame's clip did not reach them (2026-10-06); the tiles of a row look the same.
          <img src={url} alt={attachment.filename} onError={onError} className={cn("block rounded-[11px] object-cover", square || box ? "h-full w-full" : "max-h-60 max-w-72")} />
        ) : (
          <span role="status" aria-label={t("attach.loadingImage")} className={cn("flex items-center justify-center text-muted", square || box ? "h-full w-full" : "h-24 w-40")}>
            <Loader2 size={18} className="animate-spin" />
          </span>
        )}
      </button>
      {downloadable && <DownloadOverlay attachment={attachment} controller={controller} shown={reveal.shown} />}
      </div>}
      {open && <Lightbox attachment={attachment} controller={controller} onClose={() => setOpen(false)} />}
    </>
  );
}

/** True when the browser says this focus is from the keyboard (a click or tap on a button focuses it without it). */
function focusVisible(element: EventTarget): boolean {
  try {
    return (element as Element).matches(":focus-visible");
  } catch {
    return true; // an engine without :focus-visible: show it on every focus
  }
}

/**
 * When a photo / video tile shows its download button (2026-10-07): while a mouse or pen is over the tile, or while
 * the keyboard focus is in it (the tile or the button). A touch never reveals it (there is no hover on a phone; the
 * viewer has the download button), and neither does the focus a click or tap leaves on the tile.
 */
export function useDownloadReveal() {
  const [hovered, setHovered] = useState(false);
  const [focused, setFocused] = useState(false);
  return {
    shown: hovered || focused,
    handlers: {
      onPointerEnter: (event: PointerEvent) => { if (event.pointerType !== "touch") setHovered(true); },
      onPointerLeave: () => setHovered(false),
      onFocus: (event: FocusEvent) => { if (focusVisible(event.target)) setFocused(true); },
      onBlur: (event: FocusEvent) => {
        if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setFocused(false);
      },
    },
  };
}

/**
 * The small download button over the top-right corner of a photo or video tile (2026-10-07, as Slack): it downloads
 * the way the viewer's button does (`controller.downloadAttachment`: Downloads (or the save dialog) in Tauri, an
 * <a download> on the Web, the bearer token, the toast) without opening the viewer. Always in the DOM so the keyboard reaches it; hidden and not
 * clickable until `shown`.
 */
function DownloadOverlay({ attachment, controller, shown }: { attachment: AttachmentOut; controller: AppController; shown: boolean }) {
  return (
    <button
      type="button"
      data-download-overlay=""
      data-shown={shown ? "true" : "false"}
      className={cn(
        "absolute right-1.5 top-1.5 z-10 flex h-7 w-7 items-center justify-center rounded-lg border border-white/20 bg-black/60 text-white shadow-md transition-opacity hover:bg-black/80 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent",
        shown ? "opacity-100" : "pointer-events-none opacity-0",
      )}
      title={t("attach.download")}
      aria-label={t("attach.downloadName", { name: attachment.filename })}
      onClick={(event) => {
        event.stopPropagation();
        void controller.downloadAttachment(attachment);
      }}
    >
      <Download size={14} />
    </button>
  );
}

/**
 * The viewer shared by photos and videos (ViewerFrame): name, size and shape in the header with download and close,
 * the photo or clip centred below; a click on the dark space around it closes, Esc too.
 */
function ViewerShell({ attachment, description, shape, controller, onClose, fill = true, actions = null, children }: {
  attachment: AttachmentOut;
  description: string;
  shape?: { width: number; height: number } | null;
  controller: AppController;
  onClose: () => void;
  /** The content shrinks to fit the view (false: the photo at its own size, scrolled). */
  fill?: boolean;
  /** More buttons before download and close (the photo viewer's 「元の画像を開く」). */
  actions?: ReactNode;
  children: ReactNode;
}) {
  return (
    <ViewerFrame
      title={attachment.filename}
      description={description}
      onClose={onClose}
      onPointerDownOutside={keepOpenForToasts}
      header={
        <>
          <div className="min-w-0 flex-1 max-sm:basis-full">
            <FileName name={attachment.filename} className="text-sm font-medium" />
            <div className="text-xs text-white/70">
              {formatSize(attachment.size_bytes)}
              {shape ? ` · ${shape.width}×${shape.height}` : ""}
            </div>
            <PostedFileLine attachment={attachment} controller={controller} onClose={onClose} />
          </div>
          {actions}
          <ViewerFileButtons attachment={attachment} controller={controller} onClose={onClose} />
          <ViewerCloseButton />
        </>
      }
    >
      <ViewerBody onClose={onClose} fill={fill}>{children}</ViewerBody>
    </ViewerFrame>
  );
}

/**
 * The viewers' 「ダウンロード」 and, in the desktop app, 「開く」 (saved into Downloads, then opened in the system's app for
 * it; docs/PREVIEWS.md §9). The browser has no way to hand a file to another app, so there it is download only.
 */
export function ViewerFileButtons({ attachment, controller, onClose }: { attachment: AttachmentOut; controller: AppController; /** The viewer closes when 「ドライブで表示」 opens the drive. */ onClose?: () => void }) {
  // M165 (docs/DRIVE.md §13.2): 「ドライブに保存」 for a conversation's file (not a drive file's own, nor one being sent).
  const [saving, setSaving] = useState(false);
  const savable = attachment.status === "attached" && !driveFileOf(attachment);
  // CF2 (docs/CHANNEL_FILES.md §11.2): a posted file is in its channel's drive already: 「ドライブで表示」, and the copy
  // becomes 「ほかの場所に保存」.
  const postedItem = driveFileOf(attachment) ? null : postedItemId(attachment);
  const saveLabel = postedItem ? t("channelFiles.saveElsewhere") : t("driveSave.title");
  const [album, setAlbum] = useState(false);
  const albumable = savable && /^(image|video)\//i.test(attachment.content_type ?? "");
  return (
    <>
      {postedItem && (
        <button
          type="button"
          data-show-in-drive=""
          className={VIEWER_BUTTON}
          title={t("channelFiles.showInDrive")}
          aria-label={t("channelFiles.showInDrive")}
          onClick={() => {
            onClose?.();
            void controller.openDriveLink(postedItem);
          }}
        >
          <FolderInput size={18} />
        </button>
      )}
      {savable && (
        <button type="button" className={VIEWER_BUTTON} title={saveLabel} aria-label={saveLabel} onClick={() => setSaving(true)}>
          <HardDriveDownload size={18} />
        </button>
      )}
      {saving && (
        <Suspense fallback={null}>
          <SaveToDriveDialog controller={controller} attachments={[attachment]} channel={null} onClose={() => setSaving(false)} />
        </Suspense>
      )}
      {albumable && (
        // AL2 (docs/ALBUMS.md §9): 「アルバムに追加」 from the photo viewer too.
        <button type="button" data-viewer-add-to-album="" className={VIEWER_BUTTON} title={t("albums.add.toAlbum")} aria-label={t("albums.add.toAlbum")} onClick={() => setAlbum(true)}>
          <Images size={18} />
        </button>
      )}
      {album && (
        <Suspense fallback={null}>
          <AddToAlbumDialog controller={controller} attachments={[attachment]} channel={null} postedAt={attachment.created_at} onClose={() => setAlbum(false)} />
        </Suspense>
      )}
      {isTauri() && (
        <button type="button" className={VIEWER_BUTTON} title={t("attach.openInApp")} aria-label={t("attach.openInApp")} onClick={() => void controller.downloadAttachment(attachment, { open: true })}>
          <ExternalLink size={18} />
        </button>
      )}
      <button type="button" className={VIEWER_BUTTON} title={t("attach.download")} aria-label={t("attach.download")} onClick={() => void controller.downloadAttachment(attachment)}>
        <Download size={18} />
      </button>
    </>
  );
}

/** A press on a download's toast (over the viewer, outside the dialog) does not close the viewer. */
export function keepOpenForToasts(event: { target: EventTarget | null; preventDefault: () => void }): void {
  const target = event.target as Element | null;
  if (target?.closest?.("[data-download-toasts]")) event.preventDefault();
}

/** Slack-style photo preview: the full image on a dark backdrop, with download and close. */
export function Lightbox({ attachment, controller, onClose }: { attachment: AttachmentOut; controller: AppController; onClose: () => void }) {
  // §23 (docs/ALBUMS.md): the display size first when there is one (a HEIC original is no picture Chromium draws),
  // then the original, then a HEIC's thumbnail; 「元の画像を開く」 switches to the original.
  const [original, setOriginal] = useState(false);
  const pictures = useMemo(() => {
    const all = viewerPictures(attachment);
    return original ? all.filter((kind) => kind !== "display") : all;
  }, [attachment, original]);
  const { url, kind, failed, retry, onError } = useViewerPicture(controller, attachment, pictures);
  // The display size and a thumbnail are made from the original, so its type says whether there may be alpha (§15).
  const backdrop = useTransparentBackdrop(url, attachment.content_type);
  const [fit, setFit] = useState(true);
  const shape = attachment.width && attachment.height ? { width: attachment.width, height: attachment.height } : null;
  const offersOriginal = !original && kind === "display" && !isHeif(attachment.content_type);
  return (
    <ViewerShell
      attachment={attachment}
      description={t("attach.photoPreview")}
      shape={shape}
      controller={controller}
      onClose={onClose}
      fill={fit}
      actions={offersOriginal ? (
        <button type="button" data-viewer-original="" className={VIEWER_BUTTON} title={t("attach.openOriginal")} aria-label={t("attach.openOriginal")} onClick={() => setOriginal(true)}>
          <ImageIcon size={18} />
        </button>
      ) : null}
    >
      {url ? (
        <img
          src={url}
          alt={attachment.filename}
          onError={onError}
          onLoad={backdrop.onLoad}
          style={backdrop.style}
          data-viewer-transparent={backdrop.transparent ? "" : undefined}
          data-viewer-content=""
          data-viewer-picture={kind ?? undefined}
          onClick={() => setFit((v) => !v)}
          className={cn("m-auto block select-none rounded-md shadow-2xl", fit ? "min-h-0 min-w-0 max-h-full max-w-full cursor-zoom-in object-contain" : "max-w-none cursor-zoom-out")}
        />
      ) : failed ? (
        <div className="m-auto flex flex-col items-center gap-3 text-white">
          <p role="status">{t("attach.imageFailed")}</p>
          <button type="button" className="rounded-lg border border-white/50 px-4 py-2 hover:bg-white/15" onClick={retry}>{t("common.retry")}</button>
        </div>
      ) : (
        <Loader2 size={28} className="m-auto animate-spin text-white/70" />
      )}
    </ViewerShell>
  );
}

/** A video's bytes as an object URL, shared by its tile and the viewer (useMediaSource.ts). */
export const useVideoSource = useMediaSource;

/** The video's shape: what its own file said when it loaded (remembered per attachment), else the server's, if any. */
export function useVideoShape(attachment: AttachmentOut) {
  const subscribe = useCallback((listener: () => void) => subscribeVideoSizes(listener), []);
  const known = useSyncExternalStore(subscribe, () => knownVideoSize(attachment.id));
  if (known) return known;
  return attachment.width && attachment.height ? { width: attachment.width, height: attachment.height } : null;
}

/**
 * A video in a message (M38): a tile in the clip's own shape (a portrait clip stands upright) showing a frame, with a
 * play mark and its length; a click opens the viewer. M79: with the server's size and poster the tile has its final
 * size at once and shows the poster, and the clip is fetched only when opened. Without them, clips up to
 * VIDEO_INLINE_MAX_BYTES are fetched once the row nears the screen (the timeline renders every row it holds) for
 * their first frame; a larger one shows a plain tile until it is opened.
 */
function VideoTile({ attachment, controller, downloadable = true }: { attachment: AttachmentOut; controller: AppController; downloadable?: boolean }) {
  const reveal = useDownloadReveal();
  const probe = useRef<HTMLButtonElement>(null);
  // The poster (M193) and a small clip's first frame both wait until the tile nears the screen.
  const near = useNearScreen(probe);
  const poster = useAttachmentImage(controller, attachment, "thumbnail", hasPoster(attachment) && near);
  const inline = loadsInlineVideo(attachment, poster.failed);
  const [open, setOpen] = useState(false);
  const [broken, setBroken] = useState(false);
  const { url, failed } = useVideoSource(controller, attachment, inline && near);
  const shape = useVideoShape(attachment);
  const box = fitBox(shape?.width, shape?.height, VIDEO_TILE_MAX) ?? VIDEO_TILE_PLACEHOLDER;
  const loading = inline && near && !url && !failed;
  return (
    <div data-media-tile="" className="relative max-w-full" {...reveal.handlers}>
      <button
        ref={probe}
        type="button"
        data-video-tile=""
        data-shape={shape ? (shape.height > shape.width ? "portrait" : "landscape") : "unknown"}
        style={{ width: box.width, aspectRatio: `${box.width} / ${box.height}` }}
        className="group relative block max-w-full overflow-hidden rounded-xl border border-line bg-neutral-900 transition-shadow hover:shadow-md"
        title={`${attachment.filename} (${formatSize(attachment.size_bytes)}) — ${t("attach.clickToPlay")}`}
        aria-label={t("attach.play", { name: attachment.filename })}
        onClick={() => setOpen(true)}
      >
        {url && !broken ? (
          <video
            // #t: WebKit paints no first frame for preload="metadata" without it.
            src={`${url}#t=0.1`}
            preload="metadata"
            muted
            playsInline
            tabIndex={-1}
            aria-hidden
            onLoadedMetadata={(e) => rememberVideoSize(attachment.id, e.currentTarget.videoWidth, e.currentTarget.videoHeight)}
            onLoadedData={(e) => { if (showsNoPicture(e.currentTarget, attachment)) setBroken(true); }}
            onError={() => setBroken(true)}
            className="pointer-events-none block h-full w-full object-cover"
          />
        ) : poster.url ? (
          <img data-video-poster="" src={poster.url} alt="" onError={poster.onError} className="pointer-events-none block h-full w-full object-cover" />
        ) : (
          <span className="flex h-full w-full flex-col items-center justify-center gap-1 px-3 pb-8 text-white/80">
            {loading ? <Loader2 size={18} className="animate-spin" aria-label={t("attach.loadingVideo")} /> : <Film size={22} />}
            <FileName name={attachment.filename} stacked className="w-full text-center text-xs" />
          </span>
        )}
        <span className="pointer-events-none absolute inset-0 flex items-center justify-center">
          <span className="flex h-12 w-12 items-center justify-center rounded-full bg-black/60 text-white transition-transform group-hover:scale-110">
            <Play size={22} fill="currentColor" className="translate-x-px" />
          </span>
        </span>
        <span data-video-badge="" className="pointer-events-none absolute bottom-1.5 left-1.5 rounded bg-black/60 px-1.5 py-0.5 text-[10px] font-medium text-white">
          {[formatDuration(attachment.duration_ms), formatSize(attachment.size_bytes)].filter(Boolean).join(" · ")}
        </span>
      </button>
      {downloadable && <DownloadOverlay attachment={attachment} controller={controller} shown={reveal.shown} />}
      {open && <VideoViewer attachment={attachment} controller={controller} onClose={() => setOpen(false)} />}
    </div>
  );
}

/**
 * The video player (M38): the clip with the platform's controls, in the same viewer as photos, download kept.
 * 2026-10-27 (docs/PREVIEWS.md §12): a clip this engine cannot decode says so with the download instead of a silent
 * black box (an error, or Chromium playing the sound of a video track it dropped), and a streamed drive video whose
 * ticket lapsed (paused, then played or sought minutes later) gets a new ticket and goes on where it was.
 */
export function VideoViewer({ attachment, controller, onClose, stream }: { attachment: AttachmentOut; controller: AppController; onClose: () => void; /** M161: a URL to play from instead of the whole file as a blob. */ stream?: () => Promise<string> }) {
  const { url, failed, retry } = useVideoSource(controller, attachment, true, stream);
  const [problem, setProblem] = useState<PlaybackProblem | null>(null);
  const shape = useVideoShape(attachment);
  // M79: the server's poster while the clip downloads and until it plays.
  const poster = useAttachmentImage(controller, attachment, "thumbnail", hasPoster(attachment)).url;
  const playback = useRef({ played: false, urlAt: 0, renewals: 0, at: 0, playing: true, resume: null as { at: number; playing: boolean } | null });
  const stall = useRef<ReturnType<typeof setTimeout> | null>(null);
  const clearStall = useCallback(() => {
    if (stall.current) clearTimeout(stall.current);
    stall.current = null;
  }, []);
  // §12.1: whether a picture comes, judged only on real playback; a late picture takes the notice away again.
  const pictures = useRef<PictureCheck | null>(null);
  pictures.current ??= new PictureCheck(expectsPicture(attachment));
  const [noPicture, setNoPicture] = useState(false);
  const judge = (video: HTMLVideoElement) => {
    const verdict = pictures.current!.observe(video);
    if (verdict === "picture") setNoPicture(false);
    else if (verdict === "none") {
      clearStall();
      setNoPicture(true);
    }
  };
  const player = useRef<HTMLVideoElement | null>(null);
  const hover = useHoverControls();
  useEffect(() => {
    if (!url) return;
    playback.current.played = false;
    playback.current.urlAt = Date.now();
    pictures.current!.reset();
    setNoPicture(false);
    // One presented frame proves the picture (Chromium's dropped track never calls back).
    const video = player.current;
    if (!video || typeof video.requestVideoFrameCallback !== "function") return;
    let live = true;
    const handle = video.requestVideoFrameCallback(() => {
      if (!live) return;
      pictures.current!.frame();
      setNoPicture(false);
    });
    return () => {
      live = false;
      video.cancelVideoFrameCallback?.(handle);
    };
  }, [url]);
  useEffect(() => clearStall, [clearStall]);
  const again = (automatic: boolean) => {
    clearStall();
    const state = playback.current;
    if (automatic) state.renewals += 1;
    else state.renewals = 0;
    state.resume = { at: state.at, playing: automatic ? state.playing : true };
    setProblem(null);
    retry();
  };
  const onError = (video: HTMLVideoElement) => {
    const state = playback.current;
    const kind = playbackProblem(video.error?.code, state.played);
    if (kind === "network" && stream && state.renewals < STREAM_RENEWALS_MAX) {
      again(true);
      return;
    }
    clearStall();
    setProblem(kind);
  };
  const onWaiting = () => {
    if (!stream || stall.current) return;
    stall.current = setTimeout(() => {
      stall.current = null;
      const state = playback.current;
      if (Date.now() - state.urlAt >= STREAM_TICKET_STALE_MS && state.renewals < STREAM_RENEWALS_MAX) again(true);
    }, STREAM_STALL_MS);
  };
  const shown: PlaybackProblem | null = problem ?? (failed ? "network" : null);
  return (
    <ViewerShell attachment={attachment} description={t("attach.videoPreview")} shape={shape} controller={controller} onClose={onClose}>
      {url && !problem ? (
        <>
        <video
          ref={player}
          data-video-player=""
          src={url}
          poster={poster ?? undefined}
          controls={hover.controls}
          {...hover.props}
          autoPlay
          playsInline
          data-viewer-content=""
          onLoadedMetadata={(e) => {
            const video = e.currentTarget;
            rememberVideoSize(attachment.id, video.videoWidth, video.videoHeight);
            const state = playback.current;
            state.played = true;
            const resume = state.resume;
            state.resume = null;
            if (resume && resume.at > 0) video.currentTime = resume.at;
            if (resume && !resume.playing) video.pause();
            judge(video);
          }}
          onLoadedData={(e) => judge(e.currentTarget)}
          onResize={(e) => judge(e.currentTarget)}
          onTimeUpdate={(e) => {
            playback.current.at = e.currentTarget.currentTime;
            judge(e.currentTarget);
          }}
          onPlay={(e) => {
            claimPlayback(e.currentTarget); // §13: a sound playing in a message stops
            playback.current.playing = true;
          }}
          onPause={() => { playback.current.playing = false; }}
          onPlaying={() => {
            playback.current.renewals = 0;
            clearStall();
          }}
          onWaiting={onWaiting}
          onStalled={onWaiting}
          onProgress={clearStall}
          onCanPlay={clearStall}
          onError={(e) => onError(e.currentTarget)}
          className="m-auto min-h-0 min-w-0 max-h-full max-w-full rounded-md bg-black object-contain shadow-2xl focus:outline-none focus-visible:ring-2 focus-visible:ring-white/60"
        />
        {noPicture && (
          // The sound may go on: the clip stays, with why there is no picture and the download over it.
          <div data-video-no-picture="" className="absolute inset-x-0 bottom-6 mx-auto flex w-fit max-w-[90%] flex-wrap items-center justify-center gap-3 rounded-xl bg-black/80 px-4 py-3 text-center text-sm text-white shadow-lg">
            <p role="status">{t("attach.noPicture")}</p>
            <button type="button" className="rounded-lg border border-white/50 px-3 py-1.5 hover:bg-white/15" onClick={() => void controller.downloadAttachment(attachment)}>{t("attach.download")}</button>
          </div>
        )}
        </>
      ) : shown ? (
        <div data-video-problem={shown} className="m-auto flex max-w-md flex-col items-center gap-3 px-4 text-center text-white">
          <p role="status">{shown === "unsupported" ? t("attach.unplayable") : t("attach.videoFailed")}</p>
          <div className="flex flex-wrap justify-center gap-2">
            {shown === "network" && <button type="button" className="rounded-lg border border-white/50 px-4 py-2 hover:bg-white/15" onClick={() => again(false)}>{t("common.retry")}</button>}
            <button type="button" className="rounded-lg border border-white/50 px-4 py-2 hover:bg-white/15" onClick={() => void controller.downloadAttachment(attachment)}>{t("attach.download")}</button>
          </div>
        </div>
      ) : (
        <div role="status" className="m-auto flex min-h-0 max-h-full flex-col items-center gap-2 text-sm text-white/70">
          {poster && <img data-video-poster="" src={poster} alt="" className="min-h-0 max-w-full flex-1 object-contain opacity-60" />}
          <Loader2 size={28} className="animate-spin" />
          {t("attach.loadingVideoSize", { size: formatSize(attachment.size_bytes) })}
        </div>
      )}
    </ViewerShell>
  );
}

/**
 * A sound in the viewer (2026-10-28, docs/PREVIEWS.md §13): a drive file's preview, or one waiting in the composer. The
 * same player as a message's row, larger, on the dark card; it starts at once (it was opened with a click) and Space
 * plays / pauses wherever the focus is but on a button.
 */
export function AudioViewer({ attachment, controller, onClose, stream }: { attachment: AttachmentOut; controller: AppController; onClose: () => void; stream?: () => Promise<string> }) {
  return (
    <ViewerShell attachment={attachment} description={t("attach.audioPreview")} controller={controller} onClose={onClose}>
      <div data-viewer-content="" className="m-auto max-w-full px-4">
        <AudioPlayer attachment={attachment} controller={controller} tone="dark" autoPlay stream={stream} downloadable={false} spaceAnywhere />
      </div>
    </ViewerShell>
  );
}

/**
 * Uploads waiting in the composer, as Slack and Mattermost show them (testers, 2026-09-29): small square thumbnails
 * with a × to take one out; a click previews a photo or plays a video (the same viewers as in the conversation) or
 * downloads a file. They were chips with the file name, and a click took the file out. `uploading` adds a tile with a
 * spinner for each file still on its way.
 */
export function PendingAttachments({ items, uploading = 0, controller, onRemove }: {
  items: AttachmentOut[];
  uploading?: number;
  controller: AppController;
  onRemove: (item: AttachmentOut) => void;
}) {
  if (items.length === 0 && uploading === 0) return null;
  return (
    <div className="flex flex-wrap gap-2.5 px-1 pb-2 pt-1.5">
      {items.map((item) => <PendingTile key={item.id} item={item} controller={controller} onRemove={() => onRemove(item)} />)}
      {Array.from({ length: uploading }, (_, index) => (
        <span key={`uploading-${index}`} role="status" aria-label={t("attach.uploading")} className="flex h-16 w-16 items-center justify-center rounded-lg border border-line bg-panel text-muted">
          <Loader2 size={18} className="animate-spin" />
        </span>
      ))}
    </div>
  );
}

/**
 * A file waiting to be sent: its thumbnail (or its name), a click opens it, × takes it away. M186: the edit box's files
 * too (× says 「外す」 there).
 */
export function PendingTile({ item, controller, onRemove, removeLabel, removeTitle }: {
  item: AttachmentOut;
  controller: AppController;
  onRemove: () => void;
  /** ×'s name (default 「〈名前〉 を取り消す」) and tooltip (default 「取り消す」). */
  removeLabel?: string;
  removeTitle?: string;
}) {
  const kind = mediaKind(item);
  const image = kind === "photo";
  const video = kind === "video";
  const audio = kind === "audio";
  const { url } = useAttachmentImage(controller, item, "thumbnail", image || (video && hasPoster(item)));
  const [open, setOpen] = useState(false);
  return (
    <div className="relative">
      <button
        type="button"
        title={`${item.filename} (${formatSize(item.size_bytes)})${image ? ` — ${t("attach.clickToZoom")}` : video || audio ? ` — ${t("attach.clickToPlay")}` : ""}`}
        aria-label={image ? t("attach.previewName", { name: item.filename }) : video || audio ? t("attach.play", { name: item.filename }) : t("attach.downloadName", { name: item.filename })}
        className="flex h-16 w-16 flex-col items-center justify-center gap-0.5 overflow-hidden rounded-lg border border-line bg-panel text-muted hover:border-accent/50"
        onClick={() => (image || video || audio ? setOpen(true) : void controller.downloadAttachment(item))}
      >
        {image && url ? (
          <img src={url} alt="" className="h-full w-full object-cover" />
        ) : video && url ? (
          <span className="relative block h-full w-full">
            <img data-video-poster="" src={url} alt="" className="h-full w-full object-cover" />
            <span className="absolute inset-0 flex items-center justify-center text-white"><Play size={16} fill="currentColor" /></span>
          </span>
        ) : image ? (
          <Loader2 size={16} className="animate-spin" />
        ) : (
          <>
            {video ? <Film size={18} /> : audio ? <Music size={18} /> : <FileText size={18} />}
            <FileName name={item.filename} stacked className="w-full px-1 text-center text-[9px] leading-tight" />
          </>
        )}
      </button>
      <button
        type="button"
        aria-label={removeLabel ?? t("attach.removeName", { name: item.filename })}
        title={removeTitle ?? t("attach.remove")}
        className="absolute -right-1.5 -top-1.5 flex h-5 w-5 items-center justify-center rounded-full bg-ink/80 text-canvas shadow hover:bg-danger"
        onClick={onRemove}
      >
        <X size={12} />
      </button>
      {open && (video
        ? <VideoViewer attachment={item} controller={controller} onClose={() => setOpen(false)} />
        : audio ? <AudioViewer attachment={item} controller={controller} onClose={() => setOpen(false)} />
        : <Lightbox attachment={item} controller={controller} onClose={() => setOpen(false)} />)}
    </div>
  );
}
