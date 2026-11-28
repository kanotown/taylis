/**
 * 2026-11-16 (a hostile-server review): a body is read into memory only up to a limit — 2 MB for profile pictures,
 * custom emoji, workspace icons and notification pictures, 50 MB for what a conversation draws by itself, and up to
 * what a file said it is for a download, a video or a viewer's PDF — so a server cannot use up the app's memory with a
 * body that never ends.
 */
import { afterEach, describe, expect, it, vi } from "vitest";

import { blobLimitFor, IMAGE_STALL_MS, INLINE_MEDIA_MAX_BYTES, readBlobLimited, ResponseTooLargeError, SMALL_IMAGE_FETCH, SMALL_IMAGE_MAX_BYTES } from "../src/api/blobLimits";
import { ApiClient } from "../src/api/client";
import { NetworkError } from "../src/api/errors";

const MB = 1024 * 1024;

/** A body of `chunks` × `size` bytes, with `length` as Content-Length (none when null); counts what was pulled. */
function body(chunks: number, size: number, length: number | null) {
  let pulled = 0;
  let cancelled = false;
  const stream = new ReadableStream<Uint8Array>({
    pull(controller) {
      if (pulled >= chunks) return controller.close();
      pulled += 1;
      controller.enqueue(new Uint8Array(size));
    },
    cancel() {
      cancelled = true;
    },
  });
  const headers: Record<string, string> = { "Content-Type": "image/png" };
  if (length !== null) headers["Content-Length"] = String(length);
  return { response: new Response(stream, { headers }), pulled: () => pulled, cancelled: () => cancelled };
}

describe("reading a body with a limit", () => {
  it("refuses a Content-Length over the limit without reading the body", async () => {
    const answer = body(100, MB, 100 * MB);
    await expect(readBlobLimited(answer.response, SMALL_IMAGE_MAX_BYTES)).rejects.toBeInstanceOf(ResponseTooLargeError);
    expect(answer.pulled()).toBeLessThanOrEqual(1);
    expect(answer.cancelled()).toBe(true);
  });

  it("cuts off a body that keeps coming past the limit (no or a false Content-Length)", async () => {
    for (const length of [null, 1000]) {
      const answer = body(1000, MB, length);
      await expect(readBlobLimited(answer.response, 3 * MB)).rejects.toBeInstanceOf(ResponseTooLargeError);
      expect(answer.pulled()).toBeLessThan(10);
      expect(answer.cancelled()).toBe(true);
    }
  });

  it("returns a body within the limit whole, with its type, telling the progress", async () => {
    const answer = body(3, 1000, 3000);
    const seen: Array<[number, number]> = [];
    const blob = await readBlobLimited(answer.response, 3000, (loaded, total) => seen.push([loaded, total]));
    expect(blob.size).toBe(3000);
    expect(blob.type).toBe("image/png");
    expect(seen).toEqual([[0, 3000], [1000, 3000], [2000, 3000], [3000, 3000]]);
  });

  it("the limit for a file of a known size: twice that, at least the inline limit; none when unknown", () => {
    expect(blobLimitFor(200 * MB)).toBe(400 * MB);
    expect(blobLimitFor(1 * MB)).toBe(INLINE_MEDIA_MAX_BYTES);
    expect(blobLimitFor(10 * MB, 4)).toBe(INLINE_MEDIA_MAX_BYTES);
    expect(blobLimitFor(null)).toBe(Number.POSITIVE_INFINITY);
    expect(blobLimitFor(0)).toBe(Number.POSITIVE_INFINITY);
  });
});

describe("fetchBlob", () => {
  const client = (response: () => Response) => {
    const api = new ApiClient("http://server", { fetchImpl: async () => response() });
    api.accessToken = "token";
    return api;
  };

  it("reads 50 MB at most unless told otherwise; a caller can ask for less or for the file's own size", async () => {
    const huge = () => body(1, 1, 60 * MB).response;
    await expect(client(huge).fetchBlob("/api/v1/attachments/a/thumbnail")).rejects.toBeInstanceOf(ResponseTooLargeError);
    const avatar = () => body(3, MB, null).response;
    await expect(client(avatar).fetchBlob("/api/v1/users/u/avatar", undefined, SMALL_IMAGE_MAX_BYTES)).rejects.toBeInstanceOf(ResponseTooLargeError);
    const file = () => body(2, 1000, 2000).response;
    expect((await client(file).fetchBlob("/api/v1/attachments/a/content", undefined, blobLimitFor(2000))).size).toBe(2000);
  });

  describe("M193: a small picture that stalls fails instead of waiting for ever", () => {
    afterEach(() => vi.useRealTimers());

    it("no answer at all: a NetworkError after stallMs, the fetch aborted, even where the abort is ignored", async () => {
      vi.useFakeTimers();
      let signal: AbortSignal | undefined;
      const api = new ApiClient("http://server", { fetchImpl: (_url, init) => { signal = init?.signal ?? undefined; return new Promise<Response>(() => {}); } });
      api.accessToken = "token";
      const read = api.fetchBlob("/api/v1/emoji/e/image?v=1", undefined, SMALL_IMAGE_MAX_BYTES, SMALL_IMAGE_FETCH);
      const outcome = read.then(() => "ok", (err: unknown) => err);
      await vi.advanceTimersByTimeAsync(IMAGE_STALL_MS - 1);
      expect(signal?.aborted).toBe(false);
      await vi.advanceTimersByTimeAsync(1);
      expect(await outcome).toBeInstanceOf(NetworkError);
      expect(signal?.aborted).toBe(true);
    });

    it("a body that stops half-way fails; a slow one that keeps coming is never cut off", async () => {
      vi.useFakeTimers();
      const trickle = (chunks: number, everyMs: number, stopAfter = Infinity) => {
        let sent = 0;
        return () => new Response(new ReadableStream<Uint8Array>({
          async pull(controller) {
            if (sent >= chunks) return controller.close();
            if (sent >= stopAfter) return new Promise<void>(() => {}); // the line goes quiet
            await new Promise((resolve) => setTimeout(resolve, everyMs));
            sent += 1;
            controller.enqueue(new Uint8Array(10));
          },
        }));
      };
      // 10 chunks 20 s apart: 200 s in all, never 30 s without a byte.
      const slow = client(trickle(10, 20_000)).fetchBlob("/t", undefined, undefined, { stallMs: 30_000 });
      await vi.advanceTimersByTimeAsync(10 * 20_000 + 1);
      expect((await slow).size).toBe(100);
      // Two chunks, then nothing: fails 30 s after the last byte.
      const stuck = client(trickle(10, 1_000, 2)).fetchBlob("/t", undefined, undefined, { stallMs: 30_000 }).then(() => "ok", (err: unknown) => err);
      await vi.advanceTimersByTimeAsync(2_000 + 30_000);
      expect(await stuck).toBeInstanceOf(NetworkError);
    });

    it("asks past the HTTP cache when told to; without options nothing changes (no signal, no timer)", async () => {
      const inits: Array<RequestInit | undefined> = [];
      const api = new ApiClient("http://server", { fetchImpl: async (_url, init) => { inits.push(init); return body(1, 10, 10).response; } });
      api.accessToken = "token";
      await api.fetchBlob("/a", undefined, undefined, { stallMs: 1000, reload: true });
      await api.fetchBlob("/b");
      expect(inits[0]?.cache).toBe("reload");
      expect(inits[0]?.signal).toBeDefined();
      expect(inits[1]?.cache).toBeUndefined();
      expect(inits[1]?.signal).toBeUndefined();
    });
  });

  it("the workspace icon (public) is read up to 2 MB", async () => {
    await expect(client(() => body(3, MB, null).response).serverIcon("v1")).rejects.toBeInstanceOf(ResponseTooLargeError);
    expect((await client(() => body(1, 500, 500).response).serverIcon("v1")).size).toBe(500);
  });
});
