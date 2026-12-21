// @vitest-environment jsdom
/**
 * 2026-12-21 (docs/MOBILE_UI.md §37): a place's link, `<server>/<key>`: 「リンクをコピー」 on a rail icon, a chip in a
 * message that opens the place (never as the item's toggle), the browser opened at it; and the channel list folded to
 * the rail on any screen, not only in Docs.
 */
import { useSyncExternalStore } from "react";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { ApiClient } from "../src/api/client";
import { AppController } from "../src/state/app";
import { SyncEngine } from "../src/sync/engine";
import { Store } from "../src/sync/store";
import { COMPACT_QUERY } from "../src/ui/compact";
import { MainScreen } from "../src/ui/MainScreen";
import { parseEntryPath } from "../src/ui/routes";
import { FakeServer } from "./fakeServer";

const writeText = vi.fn(async (_text: string) => {});

beforeEach(() => {
  localStorage.clear();
  writeText.mockClear();
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: query === COMPACT_QUERY ? false : false, addEventListener: () => {}, removeEventListener: () => {} }));
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText } });
  vi.spyOn(document, "hasFocus").mockReturnValue(true);
  HTMLElement.prototype.scrollIntoView = () => {};
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  localStorage.clear();
});

const settle = (ms = 0) => act(async () => { await new Promise((resolve) => setTimeout(resolve, ms)); });

/** bob in #lab, where alice posted the links. */
async function setup(body = "こんにちは") {
  const server = new FakeServer();
  const alice = server.addUser("alice");
  const bob = server.addUser("bob");
  const lab = server.createChannel("lab", alice.id).id;
  server.join(lab, bob.id);
  server.post(lab, alice.id, body);
  const store = new Store();
  const inner = server.apiFor(bob.id);
  const engine = new SyncEngine(
    { api: inner, connect: server.connectorFor(bob.id), store, getAccessToken: () => "t", sleep: async () => {}, random: () => 0.5, isActive: () => true },
    { reconnectMinMs: 0 },
  );
  const target = {
    ...inner,
    baseUrl: "http://server",
    members: async (id: string) => [...server.channels.get(id)!.members].map((user_id) => ({ user_id, role: "member", joined_at: "2026-01-01T00:00:00Z" })),
  } as unknown as Record<string, unknown>;
  const api = new Proxy(target, { get: (t, key: string) => t[key] ?? (async () => []) }) as unknown as ApiClient;
  await engine.start();
  await engine.idle();
  await settle();
  const controller = new AppController();
  (controller as unknown as { active: unknown }).active = { serverUrl: "http://server", username: "bob", api, store, engine, me: store.me, leaving: false };
  render(<Screen controller={controller} store={store} engine={engine} />);
  await settle();
  return { engine, controller, store, lab };
}

function Screen({ controller, store, engine }: { controller: AppController; store: Store; engine: SyncEngine }) {
  useSyncExternalStore(
    (listener) => {
      const subs = [controller.subscribe(listener), store.subscribe(listener), engine.subscribe(listener)];
      return () => subs.forEach((unsubscribe) => unsubscribe());
    },
    () => `${controller.version}:${store.version}:${engine.status}`,
  );
  return <MainScreen controller={controller} />;
}

const channelList = () => screen.queryByRole("navigation", { name: "チャンネルとDM" });
const column = () => document.querySelector<HTMLElement>("[data-sidebar-column]")!;
const calendarShown = () => !!document.querySelector('[data-nav-item="calendar"][aria-current="page"]');
const openLab = async () => {
  fireEvent.click(within(channelList()!).getByRole("button", { name: /^#?lab$/ }));
  await settle();
};

describe("a place's link", () => {
  it("is `/<key>` in the browser: the place once revealed (`/drive` stays the drive's own address)", async () => {
    expect(parseEntryPath("/related")).toEqual({ kind: "place", key: "related" });
    expect(parseEntryPath("/Reservations/")).toEqual({ kind: "place", key: "reservations" });
    expect(parseEntryPath("/drive")).toEqual({ kind: "driveHome" });
    expect(parseEntryPath("/settings")).toBeNull();
    expect(parseEntryPath("/related/x")).toBeNull();
    history.replaceState(null, "", "/attendance");
    const controller = new AppController();
    const inner = controller as unknown as { takeEntryPath(): void; revealEntry(): Promise<void>; entryPlace: string | null };
    inner.takeEntryPath();
    expect(location.pathname).toBe("/");
    expect(inner.entryPlace).toBe("attendance");
    expect(controller.openedAtLink).toBe(true);
    expect((controller as unknown as { entryToReveal: boolean }).entryToReveal).toBe(true);
    await inner.revealEntry();
    expect(controller.openPlaceRequest).toEqual({ key: "attendance", n: 1 });
    expect(inner.entryPlace).toBeNull();
  });

  it("an equipment label's `/eq/<id>` is revealed once signed in too (it was left waiting)", () => {
    history.replaceState(null, "", "/eq/0190a8c2-7d3e-7b1a-9c4e-1f2a3b4c5d6e");
    const controller = new AppController();
    (controller as unknown as { takeEntryPath(): void }).takeEntryPath();
    expect((controller as unknown as { entryToReveal: boolean }).entryToReveal).toBe(true);
  });

  it("opens its place as the item does, not as its toggle; one not here says so", async () => {
    const { engine, controller } = await setup();
    act(() => controller.requestOpenPlace("calendar"));
    await settle();
    expect(calendarShown()).toBe(true);
    // Asked again while on screen: it stays (the rail's item would go back to the conversation).
    act(() => controller.requestOpenPlace("calendar"));
    await settle();
    expect(calendarShown()).toBe(true);
    // 備品 is off on this server.
    act(() => controller.requestOpenPlace("lending"));
    await settle();
    expect(controller.notice).toBe("備品 はここでは開けません");
    expect(calendarShown()).toBe(true);
    // 「DM」: the sidebar lists the recent DMs.
    act(() => controller.requestOpenPlace("dms"));
    await settle();
    expect(localStorage.getItem("chikuwa.sidebar.mode")).toBe("dms");
    engine.stop();
  });

  it("is a chip in a message: the place's icon and name, pressed it opens the place", async () => {
    const { engine, controller } = await setup("予約はここから http://server/calendar と http://server/related");
    await openLab();
    const chips = [...document.querySelectorAll<HTMLButtonElement>("[data-place-link]")];
    expect(chips.map((chip) => [chip.getAttribute("data-place-link"), chip.textContent?.trim()])).toEqual([["calendar", "カレンダー"], ["related", "関連研究"]]);
    // AI is off here: 関連研究 is not (the conversation stays).
    fireEvent.click(chips[1]!);
    await settle();
    expect(controller.notice).toBe("関連研究 はここでは開けません");
    fireEvent.click(chips[0]!);
    await settle();
    expect(calendarShown()).toBe(true);
    engine.stop();
  });

  it("「リンクをコピー」 on a rail icon copies `<server>/<key>`", async () => {
    const { engine, controller } = await setup();
    fireEvent.contextMenu(column().querySelector<HTMLElement>('[data-nav-item="calendar"]')!);
    await settle();
    fireEvent.click(within(screen.getByRole("menu")).getByRole("menuitem", { name: "リンクをコピー" }));
    await settle();
    expect(writeText).toHaveBeenCalledWith("http://server/calendar");
    expect(controller.notice).toBe("カレンダー のリンクをコピーしました");
    engine.stop();
  });
});

describe("the channel list folds on any screen", () => {
  it("the sidebar's button and ⌘⇧\\ fold it to the rail; the rail's top brings it back; remembered apart from Docs", async () => {
    const { engine } = await setup();
    expect(channelList()).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /チャンネル一覧を隠す/ }));
    await settle();
    expect(channelList()).toBeNull();
    expect(column().hasAttribute("data-rail-only")).toBe(true);
    expect(localStorage.getItem("chikuwa.prefs.appSidebar")).toBe("rail");
    expect(localStorage.getItem("chikuwa.prefs.docsAppSidebar")).toBeNull();
    // No sidebar to drag while folded.
    expect(screen.queryByRole("separator", { name: "サイドバーの幅" })).toBeNull();
    // Another screen: still folded.
    fireEvent.click(column().querySelector<HTMLElement>('[data-nav-item="calendar"]')!);
    await settle();
    expect(channelList()).toBeNull();
    fireEvent.click(within(column()).getByRole("button", { name: /チャンネル一覧を表示/ }));
    await settle();
    expect(channelList()).toBeTruthy();
    expect(localStorage.getItem("chikuwa.prefs.appSidebar")).toBeNull();
    await act(async () => { window.dispatchEvent(new KeyboardEvent("keydown", { key: "|", code: "Backslash", metaKey: true, ctrlKey: true, shiftKey: true, bubbles: true, cancelable: true })); });
    await settle();
    // Either platform's modifier alone is the shortcut; with both held it is neither.
    expect(channelList()).toBeTruthy();
    const mac = /Mac|iPhone|iPad/.test(navigator.platform);
    await act(async () => { window.dispatchEvent(new KeyboardEvent("keydown", { key: "|", code: "Backslash", metaKey: mac, ctrlKey: !mac, shiftKey: true, bubbles: true, cancelable: true })); });
    await settle();
    expect(channelList()).toBeNull();
    engine.stop();
  });

  it("starts folded when I left it folded; a `/dms` link brings the list back with the DMs", async () => {
    localStorage.setItem("chikuwa.prefs.appSidebar", "rail");
    const { engine, controller } = await setup();
    expect(channelList()).toBeNull();
    act(() => controller.requestOpenPlace("dms"));
    await settle();
    expect(column().hasAttribute("data-rail-only")).toBe(false);
    expect(localStorage.getItem("chikuwa.sidebar.mode")).toBe("dms");
    engine.stop();
  });
});
