// @vitest-environment jsdom
/**
 * M238 (docs/MOBILE_UI.md §33): back / forward and the moves that "jumped", on the real MainScreen (wide layout), a real
 * SyncEngine and the fake server — threads as steps (open, switch, close, Esc, Forward), a conversation's 「キャンバス」
 * tab, Docs pages, and the jumps fixed: a late reveal after moving on, a reveal restored with its thread closed, the
 * web's extra browser entry before a revealed message, 「ドライブ」 opened at a folder, a request toggling its view away.
 */
import { useSyncExternalStore } from "react";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import type { ApiClient } from "../src/api/client";
import type { MessageOut } from "../src/api/types";
import { AppController } from "../src/state/app";
import { WikiHub } from "../src/sync/wiki";
import { COMPACT_QUERY } from "../src/ui/compact";
import { MainScreen } from "../src/ui/MainScreen";
import { clearScrollMemories } from "../src/ui/scrollMemory";
import { world, type World } from "./unreadWorld";
import { FakeWiki, item, uid } from "./wikiFixtures";

const env = vi.hoisted(() => ({ web: true }));
vi.mock("../src/platform/env", async (original) => ({ ...(await original<typeof import("../src/platform/env")>()), isWeb: () => env.web }));
// Which centre views (lists, Docs pages, canvases) were asked to come back where they were scrolled to.
const viewRestores = vi.hoisted(() => [] as Array<{ key: string; restore: boolean }>);
vi.mock("../src/ui/viewScrollMemory", async (original) => {
  const real = await original<typeof import("../src/ui/viewScrollMemory")>();
  const useViewScrollMemory: typeof real.useViewScrollMemory = (root, memory, key, restore) =>
    real.useViewScrollMemory(root, memory, key, () => {
      const asked = restore();
      if (key) viewRestores.push({ key, restore: asked });
      return asked;
    });
  return { ...real, useViewScrollMemory };
});

// The whole MainScreen with a fake server per test: slower than the 5 s default on CI's shared runners (2026-12-05: the
// first test took 5.3 s there, timed out without stopping its engine, and the next ones failed on its leftovers).
vi.setConfig({ testTimeout: 20_000 });

/** Every world a test started: stopped after it even when the test failed or timed out. */
const started: World[] = [];

beforeEach(() => {
  clearScrollMemories();
  viewRestores.length = 0;
  env.web = true;
  localStorage.clear();
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: query === COMPACT_QUERY ? false : false, addEventListener: () => {}, removeEventListener: () => {} }));
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  vi.spyOn(navigator, "platform", "get").mockImplementation(() => "MacIntel");
  vi.spyOn(document, "hasFocus").mockReturnValue(true);
  HTMLElement.prototype.scrollIntoView = () => {};
  // A wide window: the thread pane goes beside the conversation, not over it (paneLayout).
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue({ x: 0, y: 0, top: 0, left: 0, right: 1400, bottom: 900, width: 1400, height: 900, toJSON: () => ({}) });
});

afterEach(() => {
  for (const w of started.splice(0)) w.engine.stop();
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function Screen({ w, controller }: { w: World; controller: AppController }) {
  useSyncExternalStore(
    (listener) => {
      const subs = [controller.subscribe(listener), w.store.subscribe(listener), w.engine.subscribe(listener)];
      return () => subs.forEach((unsubscribe) => unsubscribe());
    },
    () => `${controller.version}:${w.store.version}:${w.engine.status}`,
  );
  return <MainScreen controller={controller} />;
}

const flush = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
const settle = async (w: World) => {
  await act(async () => { await w.engine.idle(); });
  await flush();
  await flush();
};

/**
 * Bob in #c (two posts of alice's, each with a reply: two threads), #d and #e; `wiki`: Docs with these pages; `follow`:
 * bob replied in the first thread too (he follows it: 「スレッド」 lists it).
 */
async function setup(more: Record<string, unknown> = {}, wiki: FakeWiki | null = null, follow = false) {
  const w = world({ posts: 1, lastRead: 1 });
  started.push(w);
  const extra = (name: string) => {
    const channel = w.server.createChannel(name, w.alice.id);
    w.server.join(channel.id, w.bob.id);
    return channel.id;
  };
  const d = extra("d");
  const e = extra("e");
  const first = w.server.channels.get(w.channelId)!.messages[0]!;
  w.server.post(w.channelId, w.alice.id, "返信その1", undefined, first.id);
  const second = w.server.post(w.channelId, w.alice.id, "二つ目の話").message;
  w.server.post(w.channelId, w.alice.id, "返信その2", undefined, second.id);
  if (follow) w.server.post(w.channelId, w.bob.id, "僕も", undefined, first.id);
  w.server.markRead(w.bob.id, w.channelId, follow ? 5 : 4);
  const inner = w.api as unknown as Record<string, unknown>;
  const getMessage = w.api.getMessage as (id: string) => Promise<MessageOut>;
  const messageContext = async (id: string) => [await getMessage(id)];
  const api = new Proxy<Record<string, unknown>>({ ...inner, messageContext, ...more }, { get: (target, key: string) => target[key] ?? (async () => []) }) as unknown as ApiClient;
  if (wiki) (w.engine as unknown as { wiki: WikiHub }).wiki = new WikiHub({ api: wiki, store: w.store, options: { feedDelayMs: 5, debounceMs: 10 } });
  await w.engine.start();
  await w.engine.idle();
  if (wiki) await w.engine.wiki.loadTree();
  const controller = new AppController();
  (controller as unknown as { active: unknown }).active = { serverUrl: "http://server", username: "bob", api, store: w.store, engine: w.engine, me: w.store.me, leaving: false };
  render(<Screen w={w} controller={controller} />);
  await settle(w);
  const messages = w.server.channels.get(w.channelId)!.messages;
  return { w, controller, d, e, first, second, reply1: messages[1]!, reply2: messages[3]! };
}

const sidebar = () => within(screen.getByRole("navigation", { name: "チャンネルとDM" }));
const place = (name: string) => screen.getAllByRole("button", { name }).find((button) => button.hasAttribute("data-nav-item"))!;
const openRow = async (w: World, name: string) => {
  fireEvent.click(sidebar().getByRole("button", { name: new RegExp(`^${name}$`) }));
  await settle(w);
};
const title = () => document.querySelector("main header strong")?.textContent ?? null;
const backButton = () => within(screen.getByRole("navigation", { name: "履歴" })).getAllByRole("button")[0] as HTMLButtonElement;
const forwardButton = () => within(screen.getByRole("navigation", { name: "履歴" })).getAllByRole("button")[1] as HTMLButtonElement;
const click = async (w: World, element: Element) => {
  fireEvent.click(element);
  await settle(w);
};
const back = (w: World) => click(w, backButton());
const forward = (w: World) => click(w, forwardButton());
const press = async (w: World, init: KeyboardEventInit) => {
  await act(async () => { window.dispatchEvent(new KeyboardEvent("keydown", { bubbles: true, cancelable: true, ...init })); });
  await settle(w);
};
/** The reply shown in the thread pane (its body), or null: no thread pane. */
const threadShown = () => {
  const text = document.querySelector("aside[data-drop-zone] [data-replies]")?.textContent;
  if (text === undefined) return null;
  return text.includes("返信その1") ? "1" : text.includes("返信その2") ? "2" : "?";
};
const replyButtons = () => screen.getAllByRole("button", { name: /1 件の返信/ });

it("threads are steps: Back closes the thread, then goes to the thread before; Forward opens them again", async () => {
  const { w } = await setup();
  await openRow(w, "d");
  await openRow(w, "c");
  await click(w, replyButtons()[0]!);
  expect(threadShown()).toBe("1");
  await click(w, replyButtons()[1]!); // another thread of the same conversation
  expect(threadShown()).toBe("2");

  await back(w);
  expect(title()).toBe("c");
  expect(threadShown()).toBe("1");
  await back(w);
  expect(title()).toBe("c");
  expect(threadShown()).toBeNull();
  await back(w);
  expect(title()).toBe("d");
  await forward(w);
  expect(title()).toBe("c");
  expect(threadShown()).toBeNull();
  await forward(w);
  expect(threadShown()).toBe("1");
  await press(w, { key: "]", metaKey: true });
  expect(threadShown()).toBe("2");
  expect(forwardButton().disabled).toBe(true);
  w.engine.stop();
});

it("closing a thread (✕, Esc) goes back to where it was opened from: one Back leaves the conversation, Forward reopens it", async () => {
  const { w } = await setup();
  await openRow(w, "d");
  await openRow(w, "c");
  await click(w, replyButtons()[0]!);
  await press(w, { key: "Escape" });
  expect(threadShown()).toBeNull();
  // Not two presses: closing was no step of its own.
  await back(w);
  expect(title()).toBe("d");
  await forward(w);
  expect(title()).toBe("c");
  expect(threadShown()).toBeNull();
  await forward(w);
  expect(threadShown()).toBe("1");
  await click(w, screen.getByRole("button", { name: "閉じる（Esc）" }));
  expect(threadShown()).toBeNull();
  expect(forwardButton().disabled).toBe(false);
  w.engine.stop();
});

it("a thread of 「スレッド」 is a step over the list; back returns to the list without it", async () => {
  const { w } = await setup({}, null, true);
  await click(w, place("スレッド"));
  const card = () => document.querySelector<HTMLElement>("li[data-row-key]")!;
  expect(card()).not.toBeNull();
  expect(threadShown()).toBeNull();
  await click(w, card().querySelector("button:not([data-thread-channel])")!);
  expect(threadShown()).toBe("1");
  await back(w);
  expect(place("スレッド").getAttribute("aria-current")).toBe("page");
  expect(threadShown()).toBeNull();
  await forward(w);
  expect(threadShown()).toBe("1");
  w.engine.stop();
});

it("a conversation's 「キャンバス」 tab is a step, and back / forward bring the conversation back on the tab it was left on", async () => {
  // The header's tab strip measures its tabs: unmeasured (0), they all show (TabStrip), the rest of the window stays wide.
  const wide = { x: 0, y: 0, top: 0, left: 0, right: 1400, bottom: 900, width: 1400, height: 900, toJSON: () => ({}) } as DOMRect;
  const none = { x: 0, y: 0, top: 0, left: 0, right: 0, bottom: 0, width: 0, height: 0, toJSON: () => ({}) } as DOMRect;
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) { return this.closest("[data-tab-strip]") ? none : wide; });
  const { w } = await setup();
  w.server.createCanvas(w.alice.id, w.channelId, { client_save_id: crypto.randomUUID(), share_to_channel: false, as_tab: true, body: "# 議事録\n本文", title: "議事録" });
  await openRow(w, "d");
  await openRow(w, "c");
  await click(w, screen.getByRole("tab", { name: "キャンバス" }));
  const onCanvas = () => screen.getByRole("tab", { name: "キャンバス" }).getAttribute("aria-selected") === "true";
  expect(onCanvas()).toBe(true);
  await openRow(w, "e");
  await back(w);
  expect(title()).toBe("c");
  expect(onCanvas()).toBe(true); // was 「メッセージ」: the conversation opened afresh
  expect(viewRestores.at(-1)?.key).toMatch(/^channel:.*:canvas:/);
  expect(viewRestores.at(-1)?.restore).toBe(true);
  await back(w);
  expect(title()).toBe("c");
  expect(onCanvas()).toBe(false);
  await back(w);
  expect(title()).toBe("d");
  await forward(w);
  await forward(w);
  expect(onCanvas()).toBe(true);
  w.engine.stop();
});

it("each Docs page is a place: Back returns to the page before (asked back where it was scrolled to), Forward to the next", async () => {
  const wiki = new FakeWiki();
  const p1 = wiki.add(item(uid(), { title: "研究室マニュアル", position: "a" }), "本文1");
  const p2 = wiki.add(item(uid(), { title: "実験ノート", position: "b" }), "本文2");
  const { w, controller } = await setup({}, wiki);
  const shownPage = () => document.querySelector("[data-doc-page]")?.getAttribute("data-doc-page") ?? null;
  act(() => controller.requestOpenPage(p1.id)); // a page: link, a notification
  await settle(w);
  expect(shownPage()).toBe(p1.id);
  await click(w, within(document.querySelector(`[data-page-row="${p2.id}"]`)!).getByText("実験ノート"));
  expect(shownPage()).toBe(p2.id);
  viewRestores.length = 0;
  await back(w);
  expect(shownPage()).toBe(p1.id); // was the conversation: Docs was one place
  expect(viewRestores).toContainEqual({ key: `docs:${p1.id}`, restore: true });
  await back(w);
  expect(title()).toBe("c");
  await forward(w);
  await forward(w);
  expect(shownPage()).toBe(p2.id);
  // Opened from the tree, a page starts at its top (no restore asked for).
  await click(w, within(document.querySelector(`[data-page-row="${p1.id}"]`)!).getByText("研究室マニュアル"));
  expect(viewRestores.at(-1)).toEqual({ key: `docs:${p1.id}`, restore: false });
  w.engine.stop();
});

it("jump: a reveal still loading when the reader moves on no longer throws the screen back to its message", async () => {
  const { w, controller, reply1, second } = await setup();
  const api = controller.api as unknown as Record<string, (id: string) => Promise<unknown>>;
  const slow = (name: "messageContext" | "getMessage") => {
    let release!: () => void;
    const gate = new Promise<void>((resolve) => (release = resolve));
    const real = api[name]!;
    // Only the next call waits.
    api[name] = async (id: string) => {
      api[name] = real;
      await gate;
      return real(id);
    };
    return release;
  };
  for (const [name, id] of [["messageContext", reply1.id], ["getMessage", second.id]] as const) {
    await openRow(w, "d");
    const release = slow(name);
    let revealed!: Promise<boolean>;
    act(() => { revealed = controller.openPermalink(id); }); // a link, a search hit, an activity row: slow network
    await flush();
    await openRow(w, "e"); // the reader goes on meanwhile
    release();
    await act(async () => { expect(await revealed).toBe(false); });
    await settle(w);
    expect(title()).toBe("e"); // was "c" (with the thread open for the reply)
    expect(threadShown()).toBeNull();
  }
  // Two reveals at once: the later one wins even when the earlier answers last.
  const release = slow("messageContext");
  let first!: Promise<boolean>;
  act(() => { first = controller.revealMessage(reply1 as unknown as MessageOut); });
  await flush();
  await act(async () => { await controller.revealMessage(second as unknown as MessageOut); });
  release();
  await act(async () => { expect(await first).toBe(false); });
  await settle(w);
  expect(controller.messageFocus?.messageId).toBe(second.id);
  expect(threadShown()).toBeNull();
  w.engine.stop();
});

it("a reply of a 「スレッド」 card dropped while it loaded leaves no mark: a later link to that reply still opens it", async () => {
  const { w, controller, reply1 } = await setup({}, null, true);
  await click(w, place("スレッド"));
  const api = controller.api as unknown as Record<string, (id: string) => Promise<unknown>>;
  const real = api.messageContext!;
  let release!: () => void;
  const gate = new Promise<void>((resolve) => (release = resolve));
  api.messageContext = async (id: string) => {
    api.messageContext = real;
    await gate;
    return real(id);
  };
  const preview = document.querySelector<HTMLElement>(`[data-thread-reply="${reply1.id}"]`);
  expect(preview).not.toBeNull();
  await click(w, preview!); // its thread opens at once; the reply's reveal loads
  expect(threadShown()).toBe("1");
  await openRow(w, "d"); // the reader goes on meanwhile: the reveal is dropped
  release();
  await settle(w);
  expect(title()).toBe("d");
  await act(async () => { await controller.openPermalink(reply1.id); }); // a link to that reply, later
  await settle(w);
  expect(title()).toBe("c");
  expect(threadShown()).toBe("1");
  w.engine.stop();
});

it("jump: an entry left at a revealed reply with its thread closed comes back without reopening the thread", async () => {
  const { w, controller, reply1 } = await setup();
  await act(async () => { await controller.openPermalink(reply1.id); });
  await settle(w);
  expect(threadShown()).toBe("1");
  await click(w, screen.getByRole("button", { name: "閉じる（Esc）" }));
  expect(threadShown()).toBeNull();
  expect(controller.messageFocus?.messageId).toBe(reply1.id);
  await openRow(w, "d");
  await back(w);
  expect(title()).toBe("c");
  expect(controller.messageFocus?.messageId).toBe(reply1.id);
  expect(threadShown()).toBeNull(); // the reveal's effect reopened it, and Forward was lost
  expect(forwardButton().disabled).toBe(false);
  await forward(w);
  expect(title()).toBe("d");
  w.engine.stop();
});

it("jump (web): a message revealed from a list is one browser entry; Back returns to the list in one press", async () => {
  const { w, controller, second } = await setup();
  await click(w, place("スレッド"));
  const push = vi.spyOn(history, "pushState");
  await act(async () => { await controller.openPermalink(second.id); });
  await settle(w);
  expect(title()).toBe("c");
  expect(push).toHaveBeenCalledTimes(1); // was 2: the list with the reveal, then the conversation
  w.engine.stop();
});

it("jump: 「ドライブ」 asked for at a folder shows it at once — Back leaves the drive, not to the folder left there before", async () => {
  const location = { id: "lab", kind: "workspace", channel_id: null, user_id: null, root_id: "lab-root", name: "研究室ドライブ", can_write: true, can_manage: false, can_share: false, external_links: true, quota_bytes: null, used_bytes: 0, item_count: 0 };
  const folder = (id: string, parent: string, name: string) => ({
    id, location_id: "lab", parent_id: parent, kind: "folder", name, size_bytes: null, content_type: null, content_modified_at: null,
    created_by: null, created_at: "2026-10-01T00:00:00Z", updated_by: null, updated_at: "2026-10-01T00:00:00Z", version_count: 0, file: null, link_count: 0, posted: false,
  });
  const children: Record<string, { items: unknown[]; path: Array<{ id: string; name: string }> }> = {
    "lab-root": { items: [folder("seminar", "lab-root", "ゼミ資料"), folder("thesis", "lab-root", "論文")], path: [{ id: "lab-root", name: "" }] },
    seminar: { items: [], path: [{ id: "lab-root", name: "" }, { id: "seminar", name: "ゼミ資料" }] },
    thesis: { items: [], path: [{ id: "lab-root", name: "" }, { id: "thesis", name: "論文" }] },
  };
  const { w, controller } = await setup({
    driveLocations: async () => ({ locations: [location] }),
    resolveDriveLocation: async () => location,
    driveChildren: async (id: string) => ({ folder: folder(id, "", ""), ...children[id]!, next_cursor: null, shared_above: 0 }),
  });
  const crumbs = () => [...document.querySelectorAll("[data-drive-crumb]")].map((crumb) => crumb.textContent);
  await click(w, place("ドライブ"));
  fireEvent.click(document.querySelector('[data-drive-item="seminar"]')!, { detail: 1 });
  await settle(w);
  expect(crumbs()).toEqual(["研究室ドライブ", "ゼミ資料"]);
  await openRow(w, "d");
  act(() => controller.requestShowInDrive({ locationId: "lab", folderId: "thesis" })); // a /d/ link in d
  await settle(w);
  expect(crumbs()).toEqual(["研究室ドライブ", "論文"]);
  await back(w);
  expect(title()).toBe("d"); // was ゼミ資料, never shown this time
  // Asked for again while 「ドライブ」 is on screen: it stays (the rail's toggle went back to the conversation).
  await forward(w);
  act(() => controller.requestShowInDrive({ locationId: "lab", folderId: "seminar" }));
  await settle(w);
  expect(crumbs()).toEqual(["研究室ドライブ", "ゼミ資料"]);
  w.engine.stop();
});
