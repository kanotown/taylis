// @vitest-environment jsdom
/**
 * M193 (2026-11-28): a link preview that failed on the network or was rate limited is no longer missing until the app
 * restarts (docs/ROADMAP.md §1, W3): its card asks again when the connection comes back or a minute later. The server's
 * own answer (no preview for that page, a refusal) is kept for the session as before.
 */
import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError, NetworkError } from "../src/api/errors";
import { onBackOnline } from "../src/platform/backOnline";
import { AppController, LINK_PREVIEW_RETRY_MS } from "../src/state/app";
import type { SyncEngine } from "../src/sync/engine";
import { Store } from "../src/sync/store";
import { FakeServer } from "./fakeServer";

afterEach(() => vi.useRealTimers());

const URL_A = "https://example.com/a";

function controllerWith(linkPreview: (url: string) => Promise<unknown>) {
  const controller = new AppController();
  const sessions = (controller as unknown as { sessions: Map<string, unknown> }).sessions;
  const api = { baseUrl: "https://lab.example", serverInfo: async () => { throw new Error("offline"); }, fetchBlob: async () => new Blob(), linkPreview: vi.fn(linkPreview) };
  const session = { serverUrl: "https://lab.example", username: "bob", api, store: new Store(), engine: {} as unknown, me: null, leaving: false };
  sessions.set(session.serverUrl, session);
  (controller as unknown as { activate: (s: unknown) => void }).activate(session);
  const heard = vi.fn();
  controller.subscribeLinkPreviews(heard);
  return { controller, api, heard };
}

const ok = (url: string) => ({ status: "ok", url, title: "Example", site_name: null, description: null, image_url: null });

describe("link previews on a poor connection", () => {
  it("a network failure shows no card for now and is asked again when the connection comes back", async () => {
    const { controller, api, heard } = controllerWith(vi.fn<(url: string) => Promise<unknown>>().mockRejectedValueOnce(new NetworkError(new Error("offline"))).mockImplementation(async (url) => ok(url)));
    controller.linkPreview(URL_A);
    await vi.waitFor(() => expect(controller.linkPreviews.get(URL_A)).toBeNull());
    expect(controller.linkPreview(URL_A)).toBeNull(); // no card, and no new request at every render
    expect(api.linkPreview).toHaveBeenCalledTimes(1);
    heard.mockClear();
    controller.networkBack();
    expect(controller.linkPreviews.has(URL_A)).toBe(false); // unknown again: the card asks once near the screen
    expect(heard).toHaveBeenCalled();
    controller.linkPreview(URL_A);
    await vi.waitFor(() => expect(controller.linkPreviews.get(URL_A)?.title).toBe("Example"));
    expect(api.linkPreview).toHaveBeenCalledTimes(2);
  });

  it("rate limited (429): asked again LINK_PREVIEW_RETRY_MS later, without a reconnect", async () => {
    vi.useFakeTimers();
    const { controller } = controllerWith(async () => { throw new ApiError(429, "rate_limited", ""); });
    controller.linkPreview(URL_A);
    await vi.advanceTimersByTimeAsync(0);
    expect(controller.linkPreviews.get(URL_A)).toBeNull();
    await vi.advanceTimersByTimeAsync(LINK_PREVIEW_RETRY_MS - 1);
    expect(controller.linkPreviews.has(URL_A)).toBe(true);
    await vi.advanceTimersByTimeAsync(1);
    expect(controller.linkPreviews.has(URL_A)).toBe(false);
  });

  it("the open workspace's connection coming (back) up asks again; staying online does not", () => {
    const server = new FakeServer();
    const bob = server.addUser("bob");
    const controller = new AppController();
    const session = { serverUrl: "http://server", username: "bob", api: server.apiFor(bob.id), store: new Store(), engine: null, me: null, leaving: false };
    (controller as unknown as { active: unknown }).active = session;
    const engine = (controller as unknown as { makeEngine(s: unknown): SyncEngine }).makeEngine(session);
    const back = vi.spyOn(controller, "networkBack");
    const heard = vi.fn();
    const stop = onBackOnline(heard);
    const setStatus = (status: string) => (engine as unknown as { setStatus(s: string): void }).setStatus(status);
    setStatus("connecting");
    setStatus("online");
    setStatus("online"); // a re-render while online: nothing new
    expect(back).toHaveBeenCalledTimes(1);
    expect(heard).toHaveBeenCalledTimes(1); // the pictures' caches hear it (backOnline.ts)
    setStatus("offline");
    setStatus("online");
    expect(back).toHaveBeenCalledTimes(2);
    stop();
  });

  it("the window's online event is heard too", () => {
    const heard = vi.fn();
    const stop = onBackOnline(heard);
    window.dispatchEvent(new Event("online"));
    expect(heard).toHaveBeenCalledTimes(1);
    stop();
  });

  it("the server's answer is kept: a page without a preview and a refusal are not asked again", async () => {
    const { controller, api } = controllerWith(async (url) => (url === URL_A ? { status: "error", url } : Promise.reject(new ApiError(422, "invalid_url", ""))));
    controller.linkPreview(URL_A);
    controller.linkPreview("bad://url");
    await vi.waitFor(() => expect(controller.linkPreviews.size).toBe(2));
    controller.networkBack();
    expect(controller.linkPreviews.get(URL_A)).toBeNull();
    expect(controller.linkPreviews.get("bad://url")).toBeNull();
    controller.linkPreview(URL_A);
    controller.linkPreview("bad://url");
    expect(api.linkPreview).toHaveBeenCalledTimes(2);
  });
});
