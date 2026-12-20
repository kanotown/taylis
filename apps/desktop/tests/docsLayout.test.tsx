// @vitest-environment jsdom
/**
 * M239 (docs/MOBILE_UI.md §34): the Docs area's layout on a wide screen — the pure rules of docsLayout.ts (the tree's
 * width and fold, the app's sidebar in Docs, the right-hand panes' widths and when they float, the outline, the keys),
 * the panes themselves (DocsSidePane), and on the real MainScreen: the channel list folded to the rail in Docs (and
 * brought back, remembered), the title row keeping its width, the tree's fold (« / ⌘\ / », the reveal on hover) and its
 * drag / keyboard / double-click widths, all kept on this device.
 */
import { useSyncExternalStore } from "react";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { ApiClient } from "../src/api/client";
import { AppController } from "../src/state/app";
import { WikiHub } from "../src/sync/wiki";
import { COMPACT_QUERY } from "../src/ui/compact";
import {
  clampPaneWidth,
  clampTreeWidth,
  defaultDocsPaneWidth,
  DOCS_PANE_DEFAULT,
  DOCS_TREE_DEFAULT,
  DOCS_TREE_MAX,
  DOCS_TREE_MIN,
  docsLayoutKey,
  docsOverlayWidth,
  docsPaneMode,
  parseDocsAppSidebar,
  parseDocsTree,
  readDocsAppSidebar,
  readDocsPaneWidth,
  readDocsTree,
  showsOutline,
  storedDocsPaneWidth,
  writeDocsAppSidebar,
  writeDocsPaneWidth,
  writeDocsTree,
} from "../src/ui/docsLayout";
import { DocsSidePane, separatorStep } from "../src/ui/DocsPanes";
import { MainScreen } from "../src/ui/MainScreen";
import { PLACES_RAIL_WIDTH } from "../src/ui/PlacesRail";
import { paneLayout } from "../src/ui/paneLayout";
import { clearScrollMemories } from "../src/ui/scrollMemory";
import { world, type World } from "./unreadWorld";
import { FakeWiki, item, uid } from "./wikiFixtures";

const env = vi.hoisted(() => ({ web: true }));
vi.mock("../src/platform/env", async (original) => ({ ...(await original<typeof import("../src/platform/env")>()), isWeb: () => env.web }));
vi.setConfig({ testTimeout: 20_000 });

const started: World[] = [];

beforeEach(() => {
  clearScrollMemories();
  localStorage.clear();
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: query === COMPACT_QUERY ? false : false, addEventListener: () => {}, removeEventListener: () => {} }));
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  vi.spyOn(navigator, "platform", "get").mockImplementation(() => "MacIntel");
  vi.spyOn(document, "hasFocus").mockReturnValue(true);
  HTMLElement.prototype.scrollIntoView = () => {};
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue({ x: 0, y: 0, top: 0, left: 0, right: 1400, bottom: 900, width: 1400, height: 900, toJSON: () => ({}) });
});

afterEach(() => {
  for (const w of started.splice(0)) w.engine.stop();
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("the rules (docsLayout.ts)", () => {
  it("the tree's width stays within 200–480 px and leaves the page 420 px of the room", () => {
    expect(clampTreeWidth(100)).toBe(DOCS_TREE_MIN);
    expect(clampTreeWidth(999)).toBe(DOCS_TREE_MAX);
    expect(clampTreeWidth(300.4)).toBe(300);
    expect(clampTreeWidth(Number.NaN)).toBe(DOCS_TREE_DEFAULT);
    // A window with 800 px for Docs: the tree gives way to the page (at most 380), never under its minimum.
    expect(clampTreeWidth(470, 800)).toBe(380);
    expect(clampTreeWidth(470, 500)).toBe(DOCS_TREE_MIN);
    // Not measured yet (0): only the bounds.
    expect(clampTreeWidth(470, 0)).toBe(470);
  });

  it("the tree's prefs: anything unreadable is the default; the default itself is not stored", () => {
    expect(parseDocsTree(null)).toEqual({ width: DOCS_TREE_DEFAULT, collapsed: false });
    expect(parseDocsTree("{nope")).toEqual({ width: DOCS_TREE_DEFAULT, collapsed: false });
    expect(parseDocsTree('{"width": 9000, "collapsed": "yes"}')).toEqual({ width: DOCS_TREE_DEFAULT, collapsed: false });
    expect(parseDocsTree('{"width": 320, "collapsed": true}')).toEqual({ width: 320, collapsed: true });
    writeDocsTree({ width: 320, collapsed: true });
    expect(readDocsTree()).toEqual({ width: 320, collapsed: true });
    writeDocsTree({ width: DOCS_TREE_DEFAULT, collapsed: false });
    expect(localStorage.getItem("chikuwa.prefs.docsTree")).toBeNull();
  });

  it("the channel list in Docs: folded to the rail unless I chose it shown", () => {
    expect(parseDocsAppSidebar(null)).toBe("rail");
    expect(parseDocsAppSidebar("full")).toBe("full");
    expect(parseDocsAppSidebar("other")).toBe("rail");
    writeDocsAppSidebar("full");
    expect(readDocsAppSidebar()).toBe("full");
    writeDocsAppSidebar("rail");
    expect(localStorage.getItem("chikuwa.prefs.docsAppSidebar")).toBeNull();
  });

  it("works without storage (a private window): defaults, nothing thrown", () => {
    const storage = vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("denied"); });
    const set = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("denied"); });
    expect(readDocsTree()).toEqual({ width: DOCS_TREE_DEFAULT, collapsed: false });
    expect(readDocsAppSidebar()).toBe("rail");
    expect(readDocsPaneWidth("peek")).toBe(DOCS_PANE_DEFAULT.peek);
    expect(() => writeDocsTree({ width: 300, collapsed: true })).not.toThrow();
    expect(() => writeDocsPaneWidth("comments", 400)).not.toThrow();
    storage.mockRestore();
    set.mockRestore();
  });

  it("the panes' widths: 280–760 px, each its own default, kept per kind", () => {
    expect(clampPaneWidth(10)).toBe(280);
    expect(clampPaneWidth(2000)).toBe(760);
    expect(clampPaneWidth(Number.NaN, "peek")).toBe(DOCS_PANE_DEFAULT.peek);
    expect(readDocsPaneWidth("comments")).toBe(340);
    expect(readDocsPaneWidth("peek")).toBe(480);
    writeDocsPaneWidth("peek", 520);
    expect(readDocsPaneWidth("peek")).toBe(520);
    expect(readDocsPaneWidth("comments")).toBe(340);
    localStorage.setItem("chikuwa.prefs.docsCommentsWidth", "5");
    expect(readDocsPaneWidth("comments")).toBe(340);
  });

  it("until dragged, a row's peek takes 40 % of the page (400–560 px), the comments 340 px; a reset forgets the drag", () => {
    expect(defaultDocsPaneWidth("peek", 0)).toBe(480);
    expect(defaultDocsPaneWidth("peek", 700)).toBe(400);
    expect(defaultDocsPaneWidth("peek", 1200)).toBe(480);
    expect(defaultDocsPaneWidth("peek", 2000)).toBe(560);
    expect(defaultDocsPaneWidth("comments", 2000)).toBe(340);
    expect(storedDocsPaneWidth("peek")).toBeNull();
    expect(readDocsPaneWidth("peek", 2000)).toBe(560);
    writeDocsPaneWidth("peek", 430);
    expect(storedDocsPaneWidth("peek")).toBe(430);
    expect(readDocsPaneWidth("peek", 2000)).toBe(430);
    writeDocsPaneWidth("peek", null);
    expect(storedDocsPaneWidth("peek")).toBeNull();
  });

  it("a pane stands beside the page while the page keeps 560 px, else floats over it (leaving 48 px of the page)", () => {
    expect(docsPaneMode(1100, 480)).toBe("side"); // 620 left
    expect(docsPaneMode(1000, 480)).toBe("overlay"); // 520 left
    expect(docsPaneMode(1300, 480, 340)).toBe("overlay"); // the comments beside it already: 480 left
    expect(docsPaneMode(0, 480)).toBe("side"); // not measured
    expect(docsOverlayWidth(700, 480)).toBe(480);
    expect(docsOverlayWidth(500, 480)).toBe(452);
    expect(docsOverlayWidth(250, 480)).toBe(250);
  });

  it("the outline stands beside the reading view only from a 1040 px column", () => {
    expect(showsOutline(1100)).toBe(true);
    expect(showsOutline(1039)).toBe(false);
    expect(showsOutline(0)).toBe(true);
  });

  it("⌘\\ folds the tree, ⌘⇧\\ the channel list (Ctrl off a Mac; the JIS ¥ key too; never while composing)", () => {
    const key = (init: Partial<KeyboardEvent>) => ({ key: "\\", code: "Backslash", metaKey: false, ctrlKey: false, altKey: false, shiftKey: false, isComposing: false, ...init });
    expect(docsLayoutKey(key({ metaKey: true }), true)).toBe("tree");
    expect(docsLayoutKey(key({ metaKey: true, shiftKey: true, key: "|" }), true)).toBe("appSidebar");
    expect(docsLayoutKey(key({ metaKey: true, key: "¥", code: "IntlYen" }), true)).toBe("tree");
    expect(docsLayoutKey(key({ ctrlKey: true }), true)).toBeNull();
    expect(docsLayoutKey(key({ ctrlKey: true }), false)).toBe("tree");
    expect(docsLayoutKey(key({ metaKey: true }), false)).toBeNull();
    expect(docsLayoutKey(key({ metaKey: true, isComposing: true }), true)).toBeNull();
    expect(docsLayoutKey(key({ metaKey: true, altKey: true }), true)).toBeNull();
    expect(docsLayoutKey(key({ metaKey: true, key: "]", code: "BracketRight" }), true)).toBeNull();
  });

  it("paneLayout: with the channel list folded to the rail the sidebar takes 0 px and the pane gets the room", () => {
    const full = paneLayout(1000, 260, 400, true);
    const rail = paneLayout(1000, 260, 400, true, true);
    expect(full.sidebarWidth).toBe(260);
    expect(rail.sidebarWidth).toBe(0);
    expect(full.replaceCentre).toBe(false);
    expect(rail.paneWidth).toBe(400);
  });

  it("a separator's keys: 16 px a press, 64 with Shift, Home / End to the bounds (a right-hand pane grows to the left)", () => {
    expect(separatorStep({ key: "ArrowRight", shiftKey: false }, 300, 200, 480, 1)).toBe(316);
    expect(separatorStep({ key: "ArrowLeft", shiftKey: true }, 300, 200, 480, 1)).toBe(236);
    expect(separatorStep({ key: "ArrowLeft", shiftKey: false }, 300, 280, 760, -1)).toBe(316);
    expect(separatorStep({ key: "Home", shiftKey: false }, 300, 200, 480, 1)).toBe(200);
    expect(separatorStep({ key: "End", shiftKey: false }, 300, 280, 760, -1)).toBe(280);
    expect(separatorStep({ key: "a", shiftKey: false }, 300, 200, 480, 1)).toBeNull();
  });
});

describe("a right-hand pane (DocsSidePane)", () => {
  const pane = (area: number, reserved = 0) => render(<DocsSidePane kind="comments" area={area} reserved={reserved} label="コメント" data-comments-panel=""><p>中身</p></DocsSidePane>);

  it("beside a roomy page at its own width; over a cramped one, never wider than the page less 48 px", () => {
    pane(1200);
    const aside = screen.getByRole("complementary", { name: "コメント" });
    expect(aside.getAttribute("data-pane-mode")).toBe("side");
    expect(aside.style.width).toBe("340px");
    expect(aside.className).not.toContain("absolute");
    cleanup();
    pane(600);
    const floating = screen.getByRole("complementary", { name: "コメント" });
    expect(floating.getAttribute("data-pane-mode")).toBe("overlay");
    expect(floating.className).toContain("absolute");
    expect(floating.style.width).toBe("340px");
    cleanup();
    pane(330);
    expect(screen.getByRole("complementary", { name: "コメント" }).style.width).toBe("282px");
  });

  it("is resized by its left edge (keys, a drag), reset by a double-click, and keeps its width on this device", () => {
    pane(1400);
    const aside = screen.getByRole("complementary", { name: "コメント" });
    const edge = within(aside).getByRole("separator", { name: "パネルの幅" });
    fireEvent.keyDown(edge, { key: "ArrowLeft" });
    expect(aside.style.width).toBe("356px");
    expect(localStorage.getItem("chikuwa.prefs.docsCommentsWidth")).toBe("356");
    // Dragged 100 px to the left: wider by 100.
    fireEvent.pointerDown(edge, { button: 0, clientX: 900 });
    fireEvent.pointerMove(window, { clientX: 800 });
    fireEvent.pointerUp(window, { clientX: 800 });
    expect(aside.style.width).toBe("456px");
    expect(localStorage.getItem("chikuwa.prefs.docsCommentsWidth")).toBe("456");
    fireEvent.doubleClick(edge);
    expect(aside.style.width).toBe("340px");
    expect(localStorage.getItem("chikuwa.prefs.docsCommentsWidth")).toBeNull();
    cleanup();
    localStorage.setItem("chikuwa.prefs.docsCommentsWidth", "500");
    pane(1400);
    expect(screen.getByRole("complementary", { name: "コメント" }).style.width).toBe("500px");
  });
});

// --- the real MainScreen ---------------------------------------------------------------------------------------------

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

async function setup() {
  const w = world({ posts: 1, lastRead: 1 });
  started.push(w);
  const wiki = new FakeWiki();
  const page = wiki.add(item(uid(), { title: "研究室マニュアル", position: "a" }), "本文");
  const inner = w.api as unknown as Record<string, unknown>;
  const api = new Proxy<Record<string, unknown>>({ ...inner }, { get: (target, key: string) => target[key] ?? (async () => []) }) as unknown as ApiClient;
  (w.engine as unknown as { wiki: WikiHub }).wiki = new WikiHub({ api: wiki, store: w.store, options: { feedDelayMs: 5, debounceMs: 10 } });
  await w.engine.start();
  await w.engine.idle();
  await w.engine.wiki.loadTree();
  const controller = new AppController();
  (controller as unknown as { active: unknown }).active = { serverUrl: "http://server", username: "bob", api, store: w.store, engine: w.engine, me: w.store.me, leaving: false };
  render(<Screen w={w} controller={controller} />);
  await settle(w);
  return { w, controller, page };
}

const channelList = () => screen.queryByRole("navigation", { name: "チャンネルとDM" });
const column = () => document.querySelector<HTMLElement>("[data-sidebar-column]")!;
const root = () => document.querySelector<HTMLElement>(".desk-root")!;
const titleLeft = () => document.querySelector<HTMLElement>("[data-desk-title] > div")!;
const press = async (w: World, init: KeyboardEventInit) => {
  await act(async () => { window.dispatchEvent(new KeyboardEvent("keydown", { bubbles: true, cancelable: true, ...init })); });
  await settle(w);
};
const openDocs = async (w: World, controller: AppController, pageId: string) => {
  act(() => controller.requestOpenPage(pageId));
  await settle(w);
  expect(document.querySelector("[data-doc-page]")?.getAttribute("data-doc-page")).toBe(pageId);
};

describe("the channel list in Docs (MainScreen)", () => {
  it("folds to the rail in Docs: the page gets the room, the title row keeps its width, 「チャンネル一覧を表示」 brings it back", async () => {
    const { w, controller, page } = await setup();
    expect(channelList()).toBeTruthy();
    expect(root().style.getPropertyValue("--sidebar-w")).toBe(`${260 + PLACES_RAIL_WIDTH}px`);
    expect(titleLeft().style.width).toBe(`${260 + PLACES_RAIL_WIDTH}px`);
    await openDocs(w, controller, page.id);
    expect(channelList()).toBeNull();
    expect(column().hasAttribute("data-rail-only")).toBe(true);
    expect(root().style.getPropertyValue("--sidebar-w")).toBe(`${PLACES_RAIL_WIDTH}px`);
    expect(titleLeft().style.width).toBe(`${260 + PLACES_RAIL_WIDTH}px`);
    // No sidebar to drag in Docs.
    expect(screen.queryByRole("separator", { name: "サイドバーの幅" })).toBeNull();
    // Places kept as sidebar rows (スレッド, 下書き) stand in the rail meanwhile.
    expect(column().querySelector('[data-nav-item="threads"]')).toBeTruthy();
    // One click on the rail's top brings the list back, and Docs remembers it.
    fireEvent.click(within(column()).getByRole("button", { name: /チャンネル一覧を表示/ }));
    await settle(w);
    expect(channelList()).toBeTruthy();
    expect(root().style.getPropertyValue("--sidebar-w")).toBe(`${260 + PLACES_RAIL_WIDTH}px`);
    expect(localStorage.getItem("chikuwa.prefs.docsAppSidebar")).toBe("full");
    // The tree's header has the switch too, now 「隠す」; ⌘⇧\ folds it again.
    const tree = screen.getByRole("complementary", { name: "ドキュメント" });
    expect(within(tree).getByRole("button", { name: /チャンネル一覧を隠す/ }).getAttribute("aria-pressed")).toBe("true");
    await press(w, { key: "|", code: "Backslash", metaKey: true, shiftKey: true });
    expect(channelList()).toBeNull();
    expect(localStorage.getItem("chikuwa.prefs.docsAppSidebar")).toBeNull();
    // Leaving Docs: the list as everywhere else.
    fireEvent.click(within(column()).getByRole("button", { name: /チャンネル一覧を表示/ }));
    await settle(w);
    await press(w, { key: "Escape", code: "Escape" });
    expect(document.querySelector("[data-doc-page]")).toBeNull();
    expect(channelList()).toBeTruthy();
    w.engine.stop();
  });

  it("starts shown in Docs when I left it shown there", async () => {
    localStorage.setItem("chikuwa.prefs.docsAppSidebar", "full");
    const { w, controller, page } = await setup();
    await openDocs(w, controller, page.id);
    expect(channelList()).toBeTruthy();
    expect(column().hasAttribute("data-rail-only")).toBe(false);
    w.engine.stop();
  });
});

describe("the Docs tree (DocsView, wide)", () => {
  const tree = () => screen.queryByRole("complementary", { name: "ドキュメント" });

  it("folds with « and ⌘\\, comes back with » or ⌘\\, remembered on this device", async () => {
    const { w, controller, page } = await setup();
    await openDocs(w, controller, page.id);
    expect(tree()).toBeTruthy();
    expect(document.querySelector("[data-docs-view]")?.getAttribute("data-docs-tree")).toBe("open");
    fireEvent.click(within(tree()!).getByRole("button", { name: /サイドバーを閉じる/ }));
    await settle(w);
    expect(tree()).toBeNull();
    expect(JSON.parse(localStorage.getItem("chikuwa.prefs.docsTree")!)).toEqual({ width: DOCS_TREE_DEFAULT, collapsed: true });
    // 「サイドバーを開く」 first in the page's bar.
    const bar = document.querySelector<HTMLElement>("[data-page-bar]")!;
    const opener = within(bar).getByRole("button", { name: /サイドバーを開く/ });
    expect(bar.firstElementChild).toBe(opener);
    fireEvent.click(opener);
    await settle(w);
    expect(tree()).toBeTruthy();
    expect(localStorage.getItem("chikuwa.prefs.docsTree")).toBeNull();
    await press(w, { key: "\\", code: "Backslash", metaKey: true });
    expect(tree()).toBeNull();
    await press(w, { key: "\\", code: "Backslash", metaKey: true });
    expect(tree()).toBeTruthy();
    w.engine.stop();
  });

  it("folded, pointing at » shows the tree over the page until the pointer leaves it", async () => {
    localStorage.setItem("chikuwa.prefs.docsTree", JSON.stringify({ width: 300, collapsed: true }));
    const { w, controller, page } = await setup();
    await openDocs(w, controller, page.id);
    expect(tree()).toBeNull();
    const opener = within(document.querySelector<HTMLElement>("[data-page-bar]")!).getByRole("button", { name: /サイドバーを開く/ });
    fireEvent.pointerEnter(opener);
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 150)); });
    const peek = document.querySelector<HTMLElement>("[data-docs-tree-peek]")!;
    expect(peek).toBeTruthy();
    expect(peek.style.width).toBe("300px");
    expect(within(peek).getAllByText("研究室マニュアル").length).toBeGreaterThan(0);
    // Over the reveal it stays; off it, it goes.
    fireEvent.pointerLeave(opener);
    fireEvent.pointerEnter(peek);
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 350)); });
    expect(document.querySelector("[data-docs-tree-peek]")).toBeTruthy();
    fireEvent.pointerLeave(peek);
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 350)); });
    expect(document.querySelector("[data-docs-tree-peek]")).toBeNull();
    // The reveal's » keeps the tree open.
    fireEvent.pointerEnter(opener);
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 150)); });
    fireEvent.click(within(document.querySelector<HTMLElement>("[data-docs-tree-peek]")!).getByRole("button", { name: /サイドバーを開く/ }));
    await settle(w);
    expect(tree()).toBeTruthy();
    expect(document.querySelector("[data-docs-tree-peek]")).toBeNull();
    w.engine.stop();
  });

  it("is resized by its right edge (a drag, the keys), reset by a double-click, the width kept", async () => {
    const { w, controller, page } = await setup();
    await openDocs(w, controller, page.id);
    const panel = () => tree()!;
    const edge = within(panel()).getByRole("separator", { name: "ドキュメントのサイドバーの幅" });
    expect(panel().style.width).toBe(`${DOCS_TREE_DEFAULT}px`);
    fireEvent.pointerDown(edge, { button: 0, clientX: 300 });
    fireEvent.pointerMove(window, { clientX: 360 });
    fireEvent.pointerUp(window, { clientX: 360 });
    await settle(w);
    expect(panel().style.width).toBe("324px");
    expect(JSON.parse(localStorage.getItem("chikuwa.prefs.docsTree")!)).toEqual({ width: 324, collapsed: false });
    fireEvent.keyDown(edge, { key: "ArrowRight", shiftKey: true });
    await settle(w);
    expect(panel().style.width).toBe("388px");
    // Dragged far: stops at the maximum.
    fireEvent.pointerDown(edge, { button: 0, clientX: 400 });
    fireEvent.pointerMove(window, { clientX: 900 });
    fireEvent.pointerUp(window, { clientX: 900 });
    await settle(w);
    expect(panel().style.width).toBe(`${DOCS_TREE_MAX}px`);
    fireEvent.doubleClick(edge);
    await settle(w);
    expect(panel().style.width).toBe(`${DOCS_TREE_DEFAULT}px`);
    expect(localStorage.getItem("chikuwa.prefs.docsTree")).toBeNull();
    w.engine.stop();
  });
});
