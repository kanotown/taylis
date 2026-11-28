/**
 * M193 (2026-11-28, 「画像の読み込みが重くなる。大きなチャンネルでも快適に使える仕組みは？」): the conversations'
 * thumbnails are downloaded once, at most six at once, kept while shown and in a small LRU after, and let go on
 * sign-out or another workspace.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { SMALL_IMAGE_FETCH } from "../src/api/blobLimits";
import { cachedThumbnail, clearThumbnails, configureThumbnails, dropThumbnail, holdThumbnail, THUMBNAIL_FETCHES, thumbnailStats, type ThumbnailApi } from "../src/ui/thumbnailCache";

let next = 0;
const revoked: string[] = [];

beforeEach(() => {
  configureThumbnails();
  next = 0;
  revoked.length = 0;
  URL.createObjectURL = vi.fn(() => `blob:t${++next}`);
  URL.revokeObjectURL = vi.fn((url: string) => { revoked.push(url); });
});
afterEach(() => { configureThumbnails(); vi.restoreAllMocks(); });

const path = (id: string) => `/api/v1/attachments/${id}/thumbnail`;

function apiWith(fetchBlob: ThumbnailApi["fetchBlob"]): ThumbnailApi & { fetchBlob: ReturnType<typeof vi.fn> } {
  return { fetchBlob: vi.fn(fetchBlob) };
}

describe("thumbnail cache", () => {
  it("one download however many tiles show it, with the stall timer; kept after the tiles go", async () => {
    const api = apiWith(async () => new Blob(["12345"]));
    const a = holdThumbnail(api, path("p1"));
    const b = holdThumbnail(api, path("p1"));
    expect(a.url).toBeNull();
    expect(await a.ready).toBe("blob:t1");
    expect(await b.ready).toBe("blob:t1");
    expect(api.fetchBlob).toHaveBeenCalledTimes(1);
    expect(api.fetchBlob).toHaveBeenCalledWith(path("p1"), undefined, undefined, SMALL_IMAGE_FETCH);
    a.release();
    b.release();
    // Scrolled back / the conversation opened again: drawn at once, no second download.
    expect(cachedThumbnail(api, path("p1"))).toBe("blob:t1");
    const again = holdThumbnail(api, path("p1"));
    expect(again.url).toBe("blob:t1");
    expect(api.fetchBlob).toHaveBeenCalledTimes(1);
    expect(revoked).toEqual([]);
  });

  it("at most THUMBNAIL_FETCHES at once; a tile gone before its turn never downloads", async () => {
    const releases: Array<() => void> = [];
    const api = apiWith(() => new Promise<Blob>((resolve) => releases.push(() => resolve(new Blob(["x"])))));
    const holds = Array.from({ length: THUMBNAIL_FETCHES + 2 }, (_, i) => holdThumbnail(api, path(`q${i}`)));
    expect(api.fetchBlob).toHaveBeenCalledTimes(THUMBNAIL_FETCHES);
    expect(thumbnailStats()).toMatchObject({ running: THUMBNAIL_FETCHES, queued: 2 });
    holds[THUMBNAIL_FETCHES]!.release(); // scrolled past before its turn
    await expect(holds[THUMBNAIL_FETCHES]!.ready).rejects.toMatchObject({ name: "AbortError" });
    releases.shift()!();
    await holds[0]!.ready;
    await Promise.resolve();
    expect(api.fetchBlob).toHaveBeenCalledTimes(THUMBNAIL_FETCHES + 1);
    expect(api.fetchBlob).toHaveBeenLastCalledWith(path(`q${THUMBNAIL_FETCHES + 1}`), undefined, undefined, SMALL_IMAGE_FETCH);
  });

  it("an LRU bounded by count and bytes: the oldest unshown go (revoked), a shown one never", async () => {
    configureThumbnails({ entries: 2, bytes: 1000 });
    const api = apiWith(async () => new Blob(["x".repeat(400)]));
    const shown = holdThumbnail(api, path("a"));
    await shown.ready; // t1, still on screen
    for (const id of ["b", "c"]) {
      const hold = holdThumbnail(api, path(id));
      await hold.ready;
      hold.release();
    }
    // Three kept is over both caps: b (the oldest not on screen) went; a stays while shown.
    expect(cachedThumbnail(api, path("a"))).toBe("blob:t1");
    expect(cachedThumbnail(api, path("b"))).toBeNull();
    expect(cachedThumbnail(api, path("c"))).toBe("blob:t3");
    expect(revoked).toEqual(["blob:t2"]);
    expect(thumbnailStats()).toMatchObject({ kept: 2, bytes: 800 });
    // Bytes alone: a large one pushes the oldest unshown out.
    configureThumbnails({ entries: 10, bytes: 1000 });
    const big = apiWith(async () => new Blob(["x".repeat(600)]));
    for (const id of ["d", "e"]) {
      const hold = holdThumbnail(big, path(id));
      await hold.ready;
      hold.release();
    }
    expect(cachedThumbnail(big, path("d"))).toBeNull();
    expect(thumbnailStats()).toMatchObject({ kept: 1, bytes: 600 });
  });

  it("another sign-in or workspace starts empty; clearThumbnails revokes what was kept", async () => {
    const first = apiWith(async () => new Blob(["x"]));
    const hold = holdThumbnail(first, path("p"));
    await hold.ready;
    hold.release();
    const second = apiWith(async () => new Blob(["y"]));
    expect(cachedThumbnail(second, path("p"))).toBeNull(); // never another session's picture
    await holdThumbnail(second, path("p")).ready;
    expect(second.fetchBlob).toHaveBeenCalledTimes(1);
    expect(revoked).toEqual(["blob:t1"]);
    clearThumbnails();
    expect(revoked).toEqual(["blob:t1", "blob:t2"]);
    expect(cachedThumbnail(second, path("p"))).toBeNull();
  });

  it("a download finishing after a sign-out lands nowhere; a failure is not kept, so asking again downloads", async () => {
    let finish!: (blob: Blob) => void;
    const api = apiWith(() => new Promise<Blob>((resolve) => { finish = resolve; }));
    const late = holdThumbnail(api, path("p"));
    clearThumbnails();
    finish(new Blob(["x"]));
    await expect(late.ready).rejects.toThrow("dropped");
    expect(thumbnailStats().kept).toBe(0);

    const flaky = apiWith(vi.fn<ThumbnailApi["fetchBlob"]>().mockRejectedValueOnce(new Error("offline")).mockResolvedValue(new Blob(["x"])));
    await expect(holdThumbnail(flaky, path("f")).ready).rejects.toThrow("offline");
    expect(await holdThumbnail(flaky, path("f")).ready).toMatch(/^blob:/);
    expect(flaky.fetchBlob).toHaveBeenCalledTimes(2);
  });

  it("a copy the <img> cannot draw is dropped: the next attempt downloads it again", async () => {
    const api = apiWith(async () => new Blob(["x"]));
    await holdThumbnail(api, path("p")).ready;
    dropThumbnail(api, path("p"));
    expect(revoked).toEqual(["blob:t1"]);
    expect(cachedThumbnail(api, path("p"))).toBeNull();
    await holdThumbnail(api, path("p")).ready;
    expect(api.fetchBlob).toHaveBeenCalledTimes(2);
  });
});
