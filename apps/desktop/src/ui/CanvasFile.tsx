/**
 * M223 (WIKI.md §34.3-4, §34.13, apps/shared/canvas_markdown.json `m223`): a file block — a line that is only
 * `[name](attachment:<id>)` in a Docs page or canvas — drawn by the file's type, with the machinery of a message's
 * attachments: a photo its thumbnail (the viewer on a click), a video a poster that plays in the body (the bytes fetched
 * with the token when pressed, useMediaSource), a sound the message's player row, a PDF or Office file with a preview
 * its first page (DocumentCard: the PDF viewer on a click; docs/PREVIEWS.md), any other file a card with its type's
 * icon, name and size that saves it. The label is the body's (what the writer typed); the file's own name shows beside
 * it when the two differ. A file that cannot be read is 「このファイルは表示できません」 with the label, never more.
 * A page's files get no events: a preview still being made is asked for again, a few times, while the block is shown.
 */
import { Download, FileX2, Loader2, Maximize2, Play } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import type { AttachmentOut } from "../api/types";
import type { AppController } from "../state/app";
import { t } from "../i18n";
import { AudioPlayer } from "./AudioPlayer";
import { Lightbox, useAttachmentImage, useNearScreen, VideoViewer } from "./Attachments";
import { documentPreviewState, fitBox, formatDuration, formatSize, hasPoster, mediaKind } from "./attachmentLayout";
import { DocumentCard } from "./DocumentPreview";
import { DriveIcon } from "./DriveBrowser";
import { FileName } from "./FileName";
import { claimPlayback } from "./playbackFocus";
import { useMediaSource } from "./useMediaSource";

/** The largest a video plays at in the body (its own shape inside it). */
const VIDEO_MAX = { width: 576, height: 360 };
/** How long to wait before asking again for a preview being made (doubling, at most PREVIEW_POLL_MAX tries). */
export const PREVIEW_POLL_FIRST_MS = 5_000;
export const PREVIEW_POLL_LAST_MS = 60_000;
export const PREVIEW_POLL_MAX = 20;

/** The file's metadata: undefined while asked, null when it cannot be read; asked again while a preview is pending. */
function useFileMeta(controller: AppController, attachmentId: string): { meta: AttachmentOut | null | undefined; retry: () => void } {
  const [state, setState] = useState<{ id: string; meta: AttachmentOut | null | undefined }>({ id: attachmentId, meta: undefined });
  const [attempt, setAttempt] = useState(0);
  const polls = useRef(0);
  useEffect(() => {
    let live = true;
    const ask = attempt === 0 ? controller.attachmentMeta(attachmentId) : controller.refreshAttachmentMeta(attachmentId);
    void ask.then((row) => {
      if (live) setState({ id: attachmentId, meta: row });
    });
    return () => {
      live = false;
    };
  }, [controller, attachmentId, attempt]);
  const meta = state.id === attachmentId ? state.meta : undefined;
  const pending = meta?.preview?.status === "pending";
  useEffect(() => {
    if (!pending || polls.current >= PREVIEW_POLL_MAX) return;
    const wait = Math.min(PREVIEW_POLL_FIRST_MS * 2 ** polls.current, PREVIEW_POLL_LAST_MS);
    const timer = setTimeout(() => {
      polls.current += 1;
      setAttempt((value) => value + 1);
    }, wait);
    return () => clearTimeout(timer);
  }, [pending, attempt]);
  return { meta, retry: () => setAttempt((value) => value + 1) };
}

export function CanvasFile({ controller, attachmentId, name }: { controller: AppController; attachmentId: string; name: string }) {
  const { meta, retry } = useFileMeta(controller, attachmentId);
  if (meta === undefined) {
    return (
      <div role="status" data-file-block={attachmentId} data-file-kind="" className="my-1.5 flex max-w-md items-center gap-3 rounded-lg border border-line bg-panel px-3 py-2.5 text-sm text-muted">
        <Loader2 size={16} className="animate-spin" aria-hidden="true" />
        <span className="min-w-0 truncate">{name}</span>
      </div>
    );
  }
  if (meta === null) {
    return (
      <button
        type="button"
        data-file-block={attachmentId}
        data-file-kind="unavailable"
        title={t("docs.fileBlock.retry")}
        className="my-1.5 flex max-w-md items-center gap-3 rounded-lg border border-dashed border-line px-3 py-2.5 text-left text-sm text-muted hover:bg-panel"
        onClick={retry}
      >
        <FileX2 size={18} className="shrink-0" aria-hidden="true" />
        <span className="min-w-0">
          <span className="block">{t("docs.fileBlock.unavailable")}</span>
          <span className="block truncate text-xs">{name}</span>
        </span>
      </button>
    );
  }
  const relabelled = name.trim() !== "" && name.trim() !== meta.filename;
  const label = relabelled ? <span data-file-label="" className="mt-0.5 block max-w-md truncate text-xs text-muted">{name}</span> : null;
  const kind = mediaKind(meta);
  if (kind === "photo") {
    return (
      <div data-file-block={attachmentId} data-file-kind="photo" className="my-1.5">
        <FilePhoto controller={controller} attachment={meta} />
        {label}
      </div>
    );
  }
  if (kind === "video") {
    return (
      <div data-file-block={attachmentId} data-file-kind="video" className="my-1.5">
        <InlineVideo controller={controller} attachment={meta} />
        {label}
      </div>
    );
  }
  if (kind === "audio") {
    return (
      <div data-file-block={attachmentId} data-file-kind="audio" className="my-1.5">
        <AudioPlayer attachment={meta} controller={controller} />
        {label}
      </div>
    );
  }
  if (documentPreviewState(meta)) {
    return (
      <div data-file-block={attachmentId} data-file-kind="document" className="my-1.5">
        <DocumentCard attachment={meta} controller={controller} />
        {label}
      </div>
    );
  }
  return <FileCard controller={controller} attachment={meta} name={relabelled ? name : meta.filename} />;
}

/** Any other file: its type's icon (the drive's), the name, the type and size; a click saves it. */
function FileCard({ controller, attachment, name }: { controller: AppController; attachment: AttachmentOut; name: string }) {
  const ext = /\.([A-Za-z0-9]{1,8})$/.exec(attachment.filename)?.[1]?.toUpperCase() ?? "";
  const relabelled = name !== attachment.filename;
  return (
    <button
      type="button"
      data-file-block={attachment.id}
      data-file-kind="file"
      className="group my-1.5 flex w-full max-w-md items-center gap-3 rounded-lg border border-line bg-panel px-3 py-2.5 text-left text-sm text-ink transition-colors hover:bg-accent-soft/40"
      title={t("docs.downloadFile")}
      aria-label={t("attach.downloadName", { name: attachment.filename })}
      onClick={(event) => {
        event.stopPropagation();
        void controller.downloadAttachment(attachment);
      }}
    >
      <span className="grid h-9 w-9 shrink-0 place-items-center rounded-md border border-line bg-canvas">
        <DriveIcon item={{ kind: "file", name: attachment.filename, content_type: attachment.content_type }} size={20} />
      </span>
      <span className="min-w-0 flex-1">
        {relabelled ? <span className="block truncate font-medium">{name}</span> : <FileName name={name} className="font-medium" />}
        <span className="block truncate text-xs text-muted">{[relabelled ? attachment.filename : null, ext || null, formatSize(attachment.size_bytes)].filter(Boolean).join(" · ")}</span>
      </span>
      <Download size={16} className="shrink-0 text-muted opacity-60 transition-opacity group-hover:opacity-100" aria-hidden="true" />
    </button>
  );
}

/** A photo given as a file: its thumbnail at a photo's size; a click opens the viewer. */
function FilePhoto({ controller, attachment }: { controller: AppController; attachment: AttachmentOut }) {
  const tile = useRef<HTMLButtonElement>(null);
  const near = useNearScreen(tile);
  const { url, onError } = useAttachmentImage(controller, attachment, "thumbnail", near);
  const [open, setOpen] = useState(false);
  const box = fitBox(attachment.width, attachment.height, { width: 288, height: 240 });
  return (
    <>
      <button
        ref={tile}
        type="button"
        className="block max-w-full overflow-hidden rounded-lg border border-line bg-panel transition-shadow hover:shadow-md"
        style={box ? { width: box.width, aspectRatio: `${box.width} / ${box.height}` } : undefined}
        title={`${attachment.filename} — ${t("attach.clickToZoom")}`}
        onClick={() => setOpen(true)}
      >
        {url ? (
          <img src={url} alt={attachment.filename} onError={onError} className="block h-full w-full object-cover" />
        ) : (
          <span role="status" aria-label={t("attach.loadingImage")} className="flex h-24 w-40 items-center justify-center text-muted">
            <Loader2 size={18} className="animate-spin" />
          </span>
        )}
      </button>
      {open && <Lightbox attachment={attachment} controller={controller} onClose={() => setOpen(false)} />}
    </>
  );
}

/**
 * A video that plays where it is: the server's poster (or a dark box) with ▶ until pressed, then the clip with the
 * browser's controls (its bytes fetched with the token as a message's are). The full viewer is a click away.
 */
function InlineVideo({ controller, attachment }: { controller: AppController; attachment: AttachmentOut }) {
  const frame = useRef<HTMLDivElement>(null);
  const near = useNearScreen(frame);
  const poster = useAttachmentImage(controller, attachment, "thumbnail", hasPoster(attachment) && near);
  const [playing, setPlaying] = useState(false);
  const [viewer, setViewer] = useState(false);
  const { url, failed, retry } = useMediaSource(controller, attachment, playing);
  const box = fitBox(attachment.width, attachment.height, VIDEO_MAX);
  const meta = [formatDuration(attachment.duration_ms), formatSize(attachment.size_bytes)].filter(Boolean).join(" · ");
  return (
    <div className="max-w-full" style={{ width: box?.width ?? VIDEO_MAX.width }}>
      <div ref={frame} data-inline-video={playing ? "playing" : "poster"} className="relative w-full overflow-hidden rounded-lg border border-line bg-neutral-900" style={{ aspectRatio: box ? `${box.width} / ${box.height}` : "16 / 9" }}>
        {playing && url ? (
          <video
            src={url}
            controls
            autoPlay
            playsInline
            onPlay={(event) => claimPlayback(event.currentTarget)}
            className="absolute inset-0 h-full w-full bg-black object-contain"
          />
        ) : (
          <button
            type="button"
            data-pe-own=""
            className="group absolute inset-0 flex h-full w-full items-center justify-center"
            aria-label={t("attach.play", { name: attachment.filename })}
            disabled={playing && !failed}
            onClick={(event) => {
              event.stopPropagation();
              if (failed) retry();
              setPlaying(true);
            }}
          >
            {poster.url && <img src={poster.url} alt="" onError={poster.onError} className="absolute inset-0 h-full w-full object-cover" />}
            <span className="relative flex h-12 w-12 items-center justify-center rounded-full bg-black/60 text-white transition-transform group-hover:scale-110">
              {playing && !failed ? <Loader2 size={20} className="animate-spin" aria-label={t("attach.loadingVideo")} /> : <Play size={22} fill="currentColor" className="translate-x-px" aria-hidden="true" />}
            </span>
            {failed && <span role="alert" className="absolute bottom-2 left-2 right-2 rounded bg-black/60 px-2 py-1 text-xs text-white">{t("docs.fileBlock.videoFailed")}</span>}
          </button>
        )}
      </div>
      <div className="mt-1 flex items-center gap-2 text-xs text-muted">
        <FileName name={attachment.filename} className="min-w-0" />
        {meta && <span className="shrink-0">{meta}</span>}
        <span className="ml-auto flex shrink-0 items-center gap-1">
          <button type="button" data-pe-own="" className="rounded p-1 hover:bg-ink/6 hover:text-ink" title={t("docs.fileBlock.fullView")} aria-label={t("docs.fileBlock.fullView")} onClick={(event) => { event.stopPropagation(); setViewer(true); }}>
            <Maximize2 size={13} aria-hidden="true" />
          </button>
          <button type="button" data-pe-own="" className="rounded p-1 hover:bg-ink/6 hover:text-ink" title={t("attach.download")} aria-label={t("attach.downloadName", { name: attachment.filename })} onClick={(event) => { event.stopPropagation(); void controller.downloadAttachment(attachment); }}>
            <Download size={13} aria-hidden="true" />
          </button>
        </span>
      </div>
      {viewer && <VideoViewer attachment={attachment} controller={controller} onClose={() => setViewer(false)} />}
    </div>
  );
}
