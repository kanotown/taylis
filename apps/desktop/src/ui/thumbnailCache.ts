/**
 * M193 (2026-11-28, 「画像の読み込みが重くなる。大きなチャンネルでも快適に使える仕組みは？」): the conversations' small
 * pictures — attachment thumbnails and video posters (`/attachments/{id}/thumbnail`), documents' first pages
 * (`/attachments/{id}/preview/thumbnail`) — as object URLs, by path (the attachment's id and the kind).
 *
 * - At most THUMBNAIL_FETCHES downloads at once; a tile that goes away before its turn leaves the line.
 * - Each download fails when no byte has come for IMAGE_STALL_MS (fetchBlob's stall timer) and gives its turn back.
 * - Fetched once however many tiles show it, and kept: while a tile shows it (a hold), then in a small LRU
 *   (THUMBNAIL_CACHE_MAX_ENTRIES pictures, THUMBNAIL_CACHE_MAX_BYTES), so scrolling back, a row drawn again or a
 *   conversation opened again draws it at once without downloading it again. An evicted URL is revoked; one a tile
 *   holds never is.
 * - Kept for one API client (one sign-in to one workspace): another one starts empty, and so do signing out and
 *   another workspace coming on screen (clearThumbnails).
 *
 * The bytes under one URL can change (a thumbnail made again on the server, docs/PREVIEWS.md §17): the server's ETag
 * lets the HTTP cache confirm a copy cheaply; this memory keeps a picture only for the session.
 */
import { type BlobFetchOptions, SMALL_IMAGE_FETCH } from "../api/blobLimits";
import { FetchLimiter } from "./fetchLimiter";

export const THUMBNAIL_FETCHES = 6;
export const THUMBNAIL_CACHE_MAX_ENTRIES = 300;
export const THUMBNAIL_CACHE_MAX_BYTES = 48 * 1024 * 1024;

export interface ThumbnailApi {
  fetchBlob(path: string, onProgress?: undefined, maxBytes?: number, options?: BlobFetchOptions): Promise<Blob>;
}

interface Entry {
  url: string;
  size: number;
  /** Tiles showing it now: never evicted while > 0. */
  holds: number;
}

interface Holder {
  entry: Entry | null;
}

interface Pending {
  holders: Set<Holder>;
  abort: AbortController;
  done: Promise<Entry>;
}

let scope: ThumbnailApi | null = null;
/** Least recently used first. */
const entries = new Map<string, Entry>();
const loading = new Map<string, Pending>();
let limiter = new FetchLimiter(THUMBNAIL_FETCHES);
/** Bumped when emptied: a download started before lands nowhere. */
let generation = 0;
let maxEntries = THUMBNAIL_CACHE_MAX_ENTRIES;
let maxBytes = THUMBNAIL_CACHE_MAX_BYTES;

/** Sign-out, another workspace, a new sign-in: every kept picture goes (its URL revoked). */
export function clearThumbnails(): void {
  for (const entry of entries.values()) URL.revokeObjectURL(entry.url);
  entries.clear();
  for (const pending of loading.values()) pending.abort.abort();
  loading.clear();
  generation++;
  scope = null;
  // The new session does not wait behind the old one's downloads (those still running land nowhere).
  limiter = new FetchLimiter(THUMBNAIL_FETCHES);
}

/** Tests: the caps (and an empty cache). */
export function configureThumbnails(limits: { entries?: number; bytes?: number } = {}): void {
  clearThumbnails();
  maxEntries = limits.entries ?? THUMBNAIL_CACHE_MAX_ENTRIES;
  maxBytes = limits.bytes ?? THUMBNAIL_CACHE_MAX_BYTES;
}

/** Pictures kept, and downloads running or waiting (tests). */
export function thumbnailStats(): { kept: number; bytes: number; running: number; queued: number } {
  let bytes = 0;
  for (const entry of entries.values()) bytes += entry.size;
  return { kept: entries.size, bytes, running: limiter.running, queued: limiter.queued };
}

function rescope(api: ThumbnailApi): void {
  if (scope === api) return;
  clearThumbnails();
  scope = api;
}

/** The kept URL for `path` (a tile drawn again shows it at once, with no spinner first), or null. */
export function cachedThumbnail(api: ThumbnailApi, path: string): string | null {
  return scope === api ? (entries.get(path)?.url ?? null) : null;
}

export interface ThumbnailHold {
  /** Kept already: draw it now. */
  url: string | null;
  /** The URL once fetched (rejects when the download fails, or with AbortError once released before its turn). */
  ready: Promise<string>;
  /** The tile no longer shows it: it may leave memory (LRU), or leave the line if it was still waiting. */
  release(): void;
}

/** A tile shows `path`: its URL now when kept, else fetched (one download however many tiles ask). */
export function holdThumbnail(api: ThumbnailApi, path: string): ThumbnailHold {
  rescope(api);
  const holder: Holder = { entry: null };
  let released = false;
  const kept = entries.get(path);
  if (kept) {
    kept.holds++;
    holder.entry = kept;
    touch(path, kept);
    return { url: kept.url, ready: Promise.resolve(kept.url), release: () => { if (!released) { released = true; letGo(holder); } } };
  }
  const pending = load(api, path);
  pending.holders.add(holder);
  return {
    url: null,
    ready: pending.done.then((entry) => entry.url),
    release: () => {
      if (released) return;
      released = true;
      if (holder.entry) {
        letGo(holder);
        return;
      }
      pending.holders.delete(holder);
      if (pending.holders.size === 0) pending.abort.abort(); // still waiting its turn: leaves the line
    },
  };
}

/** The <img> could not draw it (a bad copy): forgotten, so the next attempt downloads it again. */
export function dropThumbnail(api: ThumbnailApi, path: string): void {
  if (scope !== api) return;
  const entry = entries.get(path);
  if (!entry) return;
  entries.delete(path);
  URL.revokeObjectURL(entry.url);
}

function load(api: ThumbnailApi, path: string): Pending {
  const running = loading.get(path);
  if (running) return running;
  const started = generation;
  const abort = new AbortController();
  const holders = new Set<Holder>();
  const done = limiter
    .run(() => api.fetchBlob(path, undefined, undefined, SMALL_IMAGE_FETCH), abort.signal)
    .then((blob) => {
      if (started !== generation) throw new Error("dropped"); // emptied meanwhile (sign-out, another workspace)
      // The tiles still waiting hold it from now: it cannot be evicted before they draw it.
      const entry: Entry = { url: URL.createObjectURL(blob), size: blob.size, holds: holders.size };
      for (const holder of holders) holder.entry = entry;
      entries.set(path, entry);
      trim();
      return entry;
    })
    .finally(() => {
      if (loading.get(path) === pending) loading.delete(path);
    });
  const pending: Pending = { holders, abort, done };
  loading.set(path, pending);
  // A failure is the tiles' to show; with none waiting any more nobody reads it.
  done.catch(() => undefined);
  return pending;
}

function letGo(holder: Holder): void {
  const entry = holder.entry;
  if (!entry) return;
  entry.holds = Math.max(0, entry.holds - 1);
  trim();
}

function touch(path: string, entry: Entry): void {
  entries.delete(path); // most recently used: to the end
  entries.set(path, entry);
}

/** Over the caps, the least recently used pictures no tile shows go (their URLs revoked). */
function trim(): void {
  let bytes = 0;
  for (const entry of entries.values()) bytes += entry.size;
  if (entries.size <= maxEntries && bytes <= maxBytes) return;
  for (const [path, entry] of entries) {
    if (entries.size <= maxEntries && bytes <= maxBytes) return;
    if (entry.holds > 0) continue;
    entries.delete(path);
    bytes -= entry.size;
    URL.revokeObjectURL(entry.url);
  }
}
