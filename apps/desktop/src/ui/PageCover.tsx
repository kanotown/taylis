/**
 * M157 (WIKI.md §33): a Docs page's cover, like Notion's — the picture across the top of the page (cut at its saved
 * vertical position), and for an editor of an unlocked page 「カバーを変更」 (upload an image, choose one of the page's
 * images, remove it) and 「位置を変更」 (drag the picture up or down, then 「位置を保存」). The cover is an image attached
 * to the page, so whoever reads the page sees it (the server checks; the client only fetches it).
 */
import { ImageOff, ImagePlus, Loader2, Move, Trash2, Upload } from "lucide-react";
import { type ComponentProps, type PointerEvent as ReactPointerEvent, type ReactNode, useEffect, useMemo, useRef, useState } from "react";

import type { AppController } from "../state/app";
import { updatePage } from "./docsActions";
import { Button, cn, PopoverContent, PopoverRoot, PopoverTrigger } from "./primitives";
import { t } from "../i18n";

/** The images a cover can be (the server's IMAGE_TYPES). */
export const COVER_TYPES = ["image/png", "image/jpeg", "image/gif", "image/webp"];

const IMAGE_REF = /!\[[^\]\n]*\]\(attachment:([0-9a-fA-F-]{36})\)/g;

/** The ids of the images the body shows, in order and once each (the page's own images: 「このページの画像」). */
export function bodyImageIds(body: string): string[] {
  const out: string[] = [];
  for (const match of body.matchAll(IMAGE_REF)) {
    const id = match[1]!.toLowerCase();
    if (!out.includes(id)) out.push(id);
  }
  return out;
}

/** The offset (0 … 100, CSS object-position's y) after dragging the picture by `dy` pixels: down shows more of its top. */
export function dragOffset(start: number, dy: number, hidden: number): number {
  if (hidden <= 0) return start;
  return Math.round(Math.min(100, Math.max(0, start - (dy / hidden) * 100)));
}

/** An attachment's picture as an object URL (fetched with the session; revoked when it changes or goes away). */
export function useAttachmentBlob(controller: AppController, attachmentId: string | null, kind: "content" | "thumbnail" = "content"): { url: string | null; failed: boolean } {
  const [state, setState] = useState<{ id: string | null; url: string | null; failed: boolean }>({ id: null, url: null, failed: false });
  useEffect(() => {
    const api = controller.api;
    if (!attachmentId || !api) return;
    let live = true;
    let objectUrl: string | null = null;
    setState({ id: attachmentId, url: null, failed: false });
    api.fetchBlob(`/api/v1/attachments/${attachmentId}/${kind}`).then(
      (blob) => {
        if (!live) return;
        objectUrl = URL.createObjectURL(blob);
        setState({ id: attachmentId, url: objectUrl, failed: false });
      },
      () => { if (live) setState({ id: attachmentId, url: null, failed: true }); },
    );
    return () => {
      live = false;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [controller, attachmentId, kind]);
  return state.id === attachmentId ? { url: state.url, failed: state.failed } : { url: null, failed: false };
}

export function PageCover({ controller, pageId, coverId, offset, body, canEdit, compact }: {
  controller: AppController;
  pageId: string;
  coverId: string;
  offset: number;
  /** The page's body as shown (its images are the choices). */
  body: string;
  /** An editor of an unlocked page. */
  canEdit: boolean;
  compact: boolean;
}) {
  const { url, failed } = useAttachmentBlob(controller, coverId);
  const [moving, setMoving] = useState<number | null>(null);
  const [saving, setSaving] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const image = useRef<HTMLImageElement>(null);
  const shown = moving ?? offset;
  useEffect(() => { if (!canEdit) setMoving(null); }, [canEdit]);

  const grab = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (moving === null || !box.current || !image.current) return;
    event.preventDefault();
    const frame = box.current.getBoundingClientRect();
    const { naturalWidth, naturalHeight } = image.current;
    const drawn = naturalWidth > 0 ? Math.max(frame.height, (frame.width * naturalHeight) / naturalWidth) : frame.height;
    const hidden = drawn - frame.height;
    const startY = event.clientY;
    const start = moving;
    const move = (e: PointerEvent) => setMoving(dragOffset(start, e.clientY - startY, hidden));
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };
  const savePosition = async () => {
    if (moving === null) return;
    setSaving(true);
    const page = moving === offset ? true : await updatePage(controller, pageId, { cover_offset: moving });
    setSaving(false);
    if (page) setMoving(null);
  };

  return (
    <div
      ref={box}
      className={cn("group/cover relative w-full shrink-0 overflow-hidden bg-panel", compact ? "h-[22vh] max-h-44" : "h-[30vh] max-h-72 min-h-36", moving !== null && "cursor-grab active:cursor-grabbing")}
      data-page-cover={coverId}
      onPointerDown={grab}
      aria-label={t("docs.cover.label")}
      role="img"
    >
      {url ? (
        <img ref={image} src={url} alt="" draggable={false} className="h-full w-full select-none object-cover" style={{ objectPosition: `50% ${shown}%` }} />
      ) : failed ? (
        <div className="flex h-full items-center justify-center text-muted/60"><ImageOff size={22} /></div>
      ) : null}
      {moving !== null && (
        <div className="pointer-events-none absolute inset-x-0 top-1/2 -translate-y-1/2 text-center">
          <span className="rounded-md bg-black/55 px-2.5 py-1 text-xs font-medium text-white">{t("docs.cover.dragHint")}</span>
        </div>
      )}
      {canEdit && (
        <div className={cn("absolute bottom-2 right-3 flex gap-1 transition-opacity", moving !== null ? "opacity-100" : "opacity-0 focus-within:opacity-100 group-hover/cover:opacity-100 pointer-coarse:opacity-100")}>
          {moving !== null ? (
            <>
              <CoverButton onClick={() => void savePosition()} disabled={saving}>{saving ? <Loader2 size={13} className="animate-spin" /> : null}{t("docs.cover.savePosition")}</CoverButton>
              <CoverButton onClick={() => setMoving(null)}>{t("common.cancel")}</CoverButton>
            </>
          ) : (
            <>
              <CoverPicker controller={controller} pageId={pageId} body={body} current={coverId} trigger={<CoverButton><ImagePlus size={13} /> {t("docs.cover.change")}</CoverButton>} />
              <CoverButton onClick={() => setMoving(offset)} disabled={!url}><Move size={13} /> {t("docs.cover.reposition")}</CoverButton>
            </>
          )}
        </div>
      )}
    </div>
  );
}

/** A button on the picture (also a popover's trigger: the props and ref Radix gives it go to the button). */
function CoverButton({ children, ...rest }: ComponentProps<"button">) {
  return (
    <button type="button" {...rest} onPointerDown={(event) => event.stopPropagation()}
      className="inline-flex h-7 items-center gap-1 rounded-md border border-black/10 bg-canvas/90 px-2 text-xs font-medium text-ink shadow-sm backdrop-blur hover:bg-canvas disabled:opacity-50">
      {children}
    </button>
  );
}

/** 「カバーを変更」 / 「カバーを追加」: upload an image, pick one of the page's images, or remove the cover. */
export function CoverPicker({ controller, pageId, body, current, trigger }: { controller: AppController; pageId: string; body: string; current: string | null; trigger: ReactNode }) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const images = useMemo(() => (open ? bodyImageIds(body) : []), [open, body]);
  const choose = async (attachmentId: string | null) => {
    setBusy(true);
    const page = await updatePage(controller, pageId, attachmentId ? { cover_attachment_id: attachmentId, cover_offset: 50 } : { cover_attachment_id: null });
    setBusy(false);
    if (page) setOpen(false);
  };
  const upload = async (file: File | undefined) => {
    if (!file) return;
    if (!COVER_TYPES.includes(file.type)) {
      controller.setNotice(t("docs.cover.onlyImages"));
      return;
    }
    setBusy(true);
    const uploaded = await controller.uploadCanvasImage(file);
    setBusy(false);
    if (uploaded) await choose(uploaded.id);
  };
  return (
    <PopoverRoot open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>{trigger}</PopoverTrigger>
      <PopoverContent align="end" className="w-[340px] p-3" data-cover-picker="">
        <div className="flex items-center gap-2">
          <Button size="sm" onClick={() => input.current?.click()} disabled={busy}>
            {busy ? <Loader2 size={14} className="animate-spin" /> : <Upload size={14} />} {t("docs.cover.upload")}
          </Button>
          {current && (
            <Button size="sm" variant="secondary" className="ml-auto" onClick={() => void choose(null)} disabled={busy}>
              <Trash2 size={14} /> {t("docs.cover.remove")}
            </Button>
          )}
          <input ref={input} type="file" accept={COVER_TYPES.join(",")} hidden onChange={(event) => { void upload(event.target.files?.[0]); event.target.value = ""; }} />
        </div>
        <div className="mt-3 text-[11px] font-semibold uppercase tracking-wide text-muted">{t("docs.cover.fromPage")}</div>
        {images.length === 0 ? (
          <p className="mt-1 text-xs text-muted">{t("docs.cover.noImages")}</p>
        ) : (
          <ul className="mt-1.5 grid max-h-56 grid-cols-3 gap-1.5 overflow-y-auto">
            {images.map((id) => (
              <li key={id}>
                <CoverChoice controller={controller} attachmentId={id} chosen={id === current} disabled={busy} onPick={() => void choose(id)} />
              </li>
            ))}
          </ul>
        )}
      </PopoverContent>
    </PopoverRoot>
  );
}

function CoverChoice({ controller, attachmentId, chosen, disabled, onPick }: { controller: AppController; attachmentId: string; chosen: boolean; disabled: boolean; onPick: () => void }) {
  // A small image has no thumbnail: then the picture itself.
  const thumb = useAttachmentBlob(controller, attachmentId, "thumbnail");
  const full = useAttachmentBlob(controller, thumb.failed ? attachmentId : null, "content");
  const url = thumb.url ?? full.url;
  const failed = thumb.failed && full.failed;
  return (
    <button type="button" disabled={disabled || failed} onClick={onPick} aria-pressed={chosen} data-cover-choice={attachmentId}
      className={cn("flex aspect-[4/3] w-full items-center justify-center overflow-hidden rounded-md bg-panel ring-1 ring-line hover:ring-accent disabled:opacity-50", chosen && "ring-2 ring-accent")}>
      {url ? <img src={url} alt="" className="h-full w-full object-cover" draggable={false} /> : failed ? <ImageOff size={16} className="text-muted/60" /> : null}
    </button>
  );
}
