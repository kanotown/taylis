/**
 * Custom emoji images and pack tab icons (docs/EMOJI.md §2.1, 2026-10-15 「毎回読み込みに時間がかかる」): kept as object URLs
 * for the session and, when the server names the image's version (`image_version`, `tab_version`), as Blobs in IndexedDB
 * across launches, keyed by (server, kind, id, version): a new version is a new key, so a replaced image is fetched
 * again and never mixed with the old one. Signing out of a workspace erases that server's images.
 *
 * Network fetches: at most MAX_FETCHES at once, the same image never twice at the same time; `?v=<version>` so the
 * response may be kept for good by the HTTP cache too. Without IndexedDB (a private window, the tests) only the memory
 * cache works, as before. A server without versions (older than 2026-10-15): memory only (its image may change).
 *
 * M193 (2026-11-28, 「回線が悪いとカスタム絵文字が読めず、再起動まで戻らない」): a fetch that hangs fails after the
 * fetcher's stall timer (fetchBlob's `stallMs`) and gives its turn back. A failure that may pass (the network, a
 * timeout, 429 / 5xx) is asked again when the connection comes back (backOnline.ts) and RETRY_AFTER_MS later; the
 * images on screen load again by themselves (onImageRetry). A refusal (404 …) stays for that version. An image the
 * <img> cannot draw (imageBroken) is forgotten here and on the device and fetched once more past the HTTP cache.
 */
import { onBackOnline } from "../platform/backOnline";
import { failureMayPass, FetchLimiter } from "./fetchLimiter";

export type EmojiImageKind = "emoji" | "tab";

/** The persistent layer (IndexedDB in the app; a fake in the tests). Every method may fail: the caller falls back. */
export interface EmojiImageStore {
  getMany(keys: string[]): Promise<Map<string, Blob>>;
  put(key: string, server: string, blob: Blob): Promise<void>;
  remove(key: string): Promise<void>;
  clearServer(server: string): Promise<void>;
}

/** `reload`: past the HTTP cache (the copy it holds would not draw). */
export type Fetcher = (path: string, options?: { reload?: boolean }) => Promise<Blob>;

export const MAX_FETCHES = 6;
/** A failure that may pass is asked again after this long (also as soon as the connection comes back). */
export const RETRY_AFTER_MS = 60_000;
/** The device's store not answering by then counts as a miss (the image is fetched). */
export const STORE_READ_TIMEOUT_MS = 5_000;
export const STORE_MAX_ENTRIES = 3000;
export const STORE_MAX_BYTES = 64 * 1024 * 1024;
/** A stored image read again is marked used at most this often (a write per read would be wasted). */
const TOUCH_AFTER_MS = 24 * 60 * 60 * 1000;

const urls = new Map<string, string>();
const loading = new Map<string, Promise<string | null>>();
/** key → whether the failure may pass (asked again by retryFailedImages) or is that version's answer. */
const failed = new Map<string, boolean>();
/** Images the <img> could not draw once: fetched again past the HTTP cache (`reload`); a second time is a failure. */
const redrawn = new Set<string>();
const reloadNext = new Set<string>();
/** key → the hooks showing that image, told when it is to be loaded again. */
const retryListeners = new Map<string, Set<() => void>>();
let retryTimer: ReturnType<typeof setTimeout> | null = null;
/** server|kind:id → the key of the version in `urls` (an older version's URL is revoked when a newer one loads). */
const current = new Map<string, string>();
/** Bumped per server when it is cleared: a fetch started before lands nowhere. */
const generations = new Map<string, number>();
let limiter = new FetchLimiter(MAX_FETCHES);

let store: EmojiImageStore | null | undefined; // undefined: not opened yet

function persistent(): EmojiImageStore | null {
  if (store === undefined) store = typeof indexedDB === "undefined" ? null : new IdbEmojiImageStore();
  return store;
}

/** Tests: a fake persistent layer (null: memory only); also empties the memory cache. */
export function setEmojiImageStore(next: EmojiImageStore | null): void {
  store = next;
  for (const url of urls.values()) URL.revokeObjectURL(url);
  urls.clear();
  loading.clear();
  failed.clear();
  redrawn.clear();
  reloadNext.clear();
  current.clear();
  generations.clear();
  if (retryTimer) clearTimeout(retryTimer);
  retryTimer = null;
  limiter = new FetchLimiter(MAX_FETCHES);
}

export function serverKey(baseUrl: string | undefined): string {
  return (baseUrl || (typeof location === "undefined" ? "" : location.origin)).replace(/\/+$/, "");
}

export function imageKey(server: string, kind: EmojiImageKind, id: string, version: string | null | undefined): string {
  return `${server}|${kind}:${id}:${version ?? ""}`;
}

export function imagePath(kind: EmojiImageKind, id: string, version: string | null | undefined): string {
  const path = kind === "emoji" ? `/api/v1/emoji/${id}/image` : `/api/v1/emoji/packs/${id}/tab`;
  return version ? `${path}?v=${encodeURIComponent(version)}` : path;
}

export interface ImageRef {
  server: string;
  kind: EmojiImageKind;
  id: string;
  version: string | null | undefined;
}

export function cachedImageUrl(ref: ImageRef): string | null {
  return urls.get(imageKey(ref.server, ref.kind, ref.id, ref.version)) ?? null;
}

export function imageFailed(ref: ImageRef): boolean {
  return failed.has(imageKey(ref.server, ref.kind, ref.id, ref.version));
}

/**
 * The image's object URL: from memory, IndexedDB, or the network (once, however many ask); null if it failed. An image
 * the server refused (failureMayPass false) is not asked again for that version.
 */
export function loadImageUrl(fetcher: Fetcher, ref: ImageRef): Promise<string | null> {
  const key = imageKey(ref.server, ref.kind, ref.id, ref.version);
  const hit = urls.get(key);
  if (hit) return Promise.resolve(hit);
  if (failed.get(key) === false) return Promise.resolve(null);
  let pending = loading.get(key);
  if (pending) return pending;
  const generation = generations.get(ref.server) ?? 0;
  const reload = reloadNext.delete(key);
  pending = (async () => {
    try {
      const stored = ref.version && !reload ? await readStored(key) : null;
      const path = imagePath(ref.kind, ref.id, ref.version);
      const blob = stored ?? (await limiter.run(() => (reload ? fetcher(path, { reload: true }) : fetcher(path))));
      if ((generations.get(ref.server) ?? 0) !== generation) return null; // signed out meanwhile
      if (!stored && ref.version) void persistent()?.put(key, ref.server, blob).catch(() => {});
      return remember(ref, key, blob);
    } catch (err) {
      if ((generations.get(ref.server) ?? 0) !== generation) return null;
      const mayPass = failureMayPass(err);
      failed.set(key, mayPass);
      if (mayPass) retrySoon();
      return null;
    } finally {
      if (loading.get(key) === pending) loading.delete(key);
    }
  })();
  loading.set(key, pending);
  return pending;
}

/** The hooks showing `key` hear when it is to be loaded again (a retry, or a broken copy dropped). */
export function onImageRetry(key: string, listener: () => void): () => void {
  let set = retryListeners.get(key);
  if (!set) retryListeners.set(key, (set = new Set()));
  set.add(listener);
  return () => {
    set.delete(listener);
    if (set.size === 0 && retryListeners.get(key) === set) retryListeners.delete(key);
  };
}

function announce(key: string): void {
  for (const listener of [...(retryListeners.get(key) ?? [])]) listener();
}

/**
 * The connection came back (or RETRY_AFTER_MS passed): the images whose failure may pass are no longer failed, and the
 * ones on screen load again. A refused one stays as it is.
 */
export function retryFailedImages(): void {
  if (retryTimer) clearTimeout(retryTimer);
  retryTimer = null;
  const again = [...failed].filter(([, mayPass]) => mayPass).map(([key]) => key);
  for (const key of again) failed.delete(key);
  for (const key of again) announce(key);
}

function retrySoon(): void {
  retryTimer ??= setTimeout(() => {
    retryTimer = null;
    // Offline for sure: the window's `online` event asks again (backOnline.ts) instead.
    if (typeof navigator !== "undefined" && navigator.onLine === false) return;
    retryFailedImages();
  }, RETRY_AFTER_MS);
}

onBackOnline(retryFailedImages);

/**
 * The <img> could not draw `ref` (its URL revoked, a bad copy kept): forgotten in memory and on the device and fetched
 * once more past the HTTP cache. A second time it is that version's failure (drawn as `:name:`), never a loop.
 */
export function imageBroken(ref: ImageRef): void {
  const key = imageKey(ref.server, ref.kind, ref.id, ref.version);
  const url = urls.get(key);
  if (url) URL.revokeObjectURL(url);
  urls.delete(key);
  const slot = `${ref.server}|${ref.kind}:${ref.id}`;
  if (current.get(slot) === key) current.delete(slot);
  void persistent()?.remove(key).catch(() => {});
  if (redrawn.has(key)) {
    failed.set(key, false);
  } else {
    redrawn.add(key);
    reloadNext.add(key);
  }
  announce(key);
}

function remember(ref: ImageRef, key: string, blob: Blob): string {
  const url = URL.createObjectURL(blob);
  urls.set(key, url);
  failed.delete(key);
  const slot = `${ref.server}|${ref.kind}:${ref.id}`;
  const previous = current.get(slot);
  if (previous && previous !== key) {
    const old = urls.get(previous);
    if (old) URL.revokeObjectURL(old);
    urls.delete(previous);
  }
  current.set(slot, key);
  return url;
}

/** Signing out of `server` (docs/EMOJI.md §2.1): its images leave memory and the device. */
export async function clearEmojiImages(server: string): Promise<void> {
  const prefix = `${server}|`;
  generations.set(server, (generations.get(server) ?? 0) + 1);
  for (const [key, url] of urls) {
    if (!key.startsWith(prefix)) continue;
    URL.revokeObjectURL(url);
    urls.delete(key);
  }
  for (const key of [...failed.keys()]) if (key.startsWith(prefix)) failed.delete(key);
  for (const set of [redrawn, reloadNext]) for (const key of [...set]) if (key.startsWith(prefix)) set.delete(key);
  for (const key of [...loading.keys()]) if (key.startsWith(prefix)) loading.delete(key);
  for (const slot of [...current.keys()]) if (slot.startsWith(prefix)) current.delete(slot);
  try {
    await persistent()?.clearServer(server);
  } catch (err) {
    console.error("could not erase the stored emoji images", err);
  }
}

// ---- reads from the store, batched: the images a screen asks for in one go are one transaction ----

let batch: Map<string, Array<(blob: Blob | null) => void>> | null = null;

function readStored(key: string): Promise<Blob | null> {
  const target = persistent();
  if (!target) return Promise.resolve(null);
  return new Promise((resolve) => {
    if (!batch) {
      const mine = new Map<string, Array<(blob: Blob | null) => void>>();
      batch = mine;
      queueMicrotask(() => {
        batch = null;
        const answer = (found: Map<string, Blob> | null) => { for (const [k, waiters] of mine) for (const w of waiters) w(found?.get(k) ?? null); };
        // M193: a store that does not answer (an IndexedDB blocked by another tab, or stuck) is a miss after a while:
        // the network instead, never an emoji waiting for ever. A late answer changes nothing.
        const timer = setTimeout(() => answer(null), STORE_READ_TIMEOUT_MS);
        target.getMany([...mine.keys()]).then(
          (found) => { clearTimeout(timer); answer(found); },
          () => { clearTimeout(timer); answer(null); },
        );
      });
    }
    const waiters = batch.get(key) ?? [];
    waiters.push(resolve);
    batch.set(key, waiters);
  });
}

/** `rows` least recently used first: the keys to delete so that at most `maxEntries` and `maxBytes` stay. */
export function toEvict<K>(rows: ReadonlyArray<{ key: K; size: number }>, maxEntries: number, maxBytes: number): K[] {
  let count = rows.length;
  let bytes = rows.reduce((sum, r) => sum + r.size, 0);
  const out: K[] = [];
  for (const row of rows) {
    if (count <= maxEntries && bytes <= maxBytes) break;
    out.push(row.key);
    count--;
    bytes -= row.size;
  }
  return out;
}

// ---- IndexedDB ----

const DB_NAME = "chikuwa-emoji-images";
const STORE = "images";

interface Row {
  key: string;
  server: string;
  blob: Blob;
  size: number;
  used: number;
}

function done(request: IDBRequest | IDBTransaction): Promise<void> {
  return new Promise((resolve, reject) => {
    if (request instanceof IDBTransaction) {
      request.oncomplete = () => resolve();
      request.onerror = () => reject(request.error);
      request.onabort = () => reject(request.error);
    } else {
      request.onsuccess = () => resolve();
      request.onerror = () => reject(request.error);
    }
  });
}

class IdbEmojiImageStore implements EmojiImageStore {
  private db: Promise<IDBDatabase> | null = null;
  private trimTimer: ReturnType<typeof setTimeout> | null = null;

  private open(): Promise<IDBDatabase> {
    this.db ??= new Promise<IDBDatabase>((resolve, reject) => {
      const request = indexedDB.open(DB_NAME, 1);
      request.onupgradeneeded = () => {
        const objects = request.result.createObjectStore(STORE, { keyPath: "key" });
        objects.createIndex("server", "server");
        objects.createIndex("used", "used");
      };
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
      request.onblocked = () => reject(new Error("emoji image store blocked"));
    }).catch((err) => {
      this.db = null;
      throw err;
    });
    return this.db;
  }

  async getMany(keys: string[]): Promise<Map<string, Blob>> {
    const db = await this.open();
    const tx = db.transaction(STORE, "readonly");
    const objects = tx.objectStore(STORE);
    const found = new Map<string, Blob>();
    const stale: Row[] = [];
    const now = Date.now();
    for (const key of keys) {
      const request = objects.get(key);
      request.onsuccess = () => {
        const row = request.result as Row | undefined;
        if (!row) return;
        found.set(key, row.blob);
        if (now - row.used > TOUCH_AFTER_MS) stale.push(row);
      };
    }
    await done(tx);
    if (stale.length) {
      const touch = db.transaction(STORE, "readwrite");
      for (const row of stale) touch.objectStore(STORE).put({ ...row, used: now });
      void done(touch).catch(() => {});
    }
    return found;
  }

  async put(key: string, server: string, blob: Blob): Promise<void> {
    const db = await this.open();
    const tx = db.transaction(STORE, "readwrite");
    const row: Row = { key, server, blob, size: blob.size, used: Date.now() };
    tx.objectStore(STORE).put(row);
    await done(tx);
    this.trimSoon();
  }

  async remove(key: string): Promise<void> {
    const db = await this.open();
    const tx = db.transaction(STORE, "readwrite");
    tx.objectStore(STORE).delete(key);
    await done(tx);
  }

  async clearServer(server: string): Promise<void> {
    const db = await this.open();
    const tx = db.transaction(STORE, "readwrite");
    const request = tx.objectStore(STORE).index("server").openKeyCursor(IDBKeyRange.only(server));
    request.onsuccess = () => {
      const cursor = request.result;
      if (!cursor) return;
      tx.objectStore(STORE).delete(cursor.primaryKey);
      cursor.continue();
    };
    await done(tx);
  }

  /** After a burst of writes: over the caps, the least recently used images go. */
  private trimSoon(): void {
    if (this.trimTimer) return;
    this.trimTimer = setTimeout(() => {
      this.trimTimer = null;
      void this.trim().catch(() => {});
    }, 5000);
  }

  private async trim(): Promise<void> {
    const db = await this.open();
    const tx = db.transaction(STORE, "readwrite");
    const objects = tx.objectStore(STORE);
    const rows: Array<{ key: IDBValidKey; size: number }> = [];
    const request = objects.index("used").openCursor(); // least recently used first
    request.onsuccess = () => {
      const cursor = request.result;
      if (cursor) {
        rows.push({ key: cursor.primaryKey, size: (cursor.value as Row).size });
        cursor.continue();
        return;
      }
      // Still inside the transaction (a request's callback).
      for (const key of toEvict(rows, STORE_MAX_ENTRIES, STORE_MAX_BYTES)) objects.delete(key);
    };
    await done(tx);
  }
}
