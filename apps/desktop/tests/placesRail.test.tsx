// @vitest-environment jsdom
/**
 * The places rail (2026-10-12, docs/MOBILE_UI.md §18): the sidebar's menu items as icons left of the conversation list.
 * What fits the rail's height, what goes under 「その他」, badges, the highlight, the one tab stop and the arrow keys; where
 * each place stands (UserMe.desktop_places: rail / sidebar rows / hidden, and hiding the rail), saved apart from the
 * phones' nav_items; 下書き and リマインダー where I put them even while empty; and that every page the sidebar used to list
 * is still one click or two away.
 */
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { Bell, Files } from "lucide-react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { UserMe } from "../src/api/types";
import type { AppController } from "../src/state/app";
import { Store } from "../src/sync/store";
import { chosenSpot, defaultSpot, type DesktopPlaces, navItemsAfterPlaceDrop, placeMovable, type PlaceSpot, railShown, shownSpot, withRail, withSpot } from "../src/ui/desktopPlaces";
import { DESKTOP_NAV_KEYS, fullNavItems, type NavItem, NAV_ORDER } from "../src/ui/navItems";
import { type Place, PLACES_RAIL_WIDTH, PlacesRail, RAIL_CUSTOMIZE_PITCH, railFit, railLabel, railLayout, railPitch, railReserved, strongestBadge } from "../src/ui/PlacesRail";
import { Sidebar } from "../src/ui/Sidebar";
import { FakeServer } from "./fakeServer";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  localStorage.removeItem("chikuwa.sidebar.mode");
});

const place = (key: string, over: Partial<Place> = {}): Place => ({ key, label: key, icon: <Files size={20} />, onSelect: vi.fn(), active: false, ...over });
const spots = (map: Record<string, PlaceSpot>, fallback: PlaceSpot = "rail") => (key: string) => map[key] ?? fallback;

describe("the rules", () => {
  it("railFit: all while not laid out; else as many as fit above 「その他」 and the customise button", () => {
    const one = railPitch(1);
    const two = railPitch(2);
    // 2026-12-20: a place is as tall as its name, the name and the next icon 8 px apart: 50 px with a one-line name, 62 with
    // two (never more: railPitch(3) is two's). 「その他」 50 px, the customise button 42 px, 16 px of padding.
    expect([one, two, railPitch(3)]).toEqual([50, 62, 62]);
    expect(railFit(Array(12).fill(one), 0)).toBe(12);
    expect(railReserved()).toBe(one + RAIL_CUSTOMIZE_PITCH);
    // 600 px: (600 - 16 - 50 - 42) = 492 px hold 9 one-line places, 7 two-line ones.
    expect(railFit(Array(12).fill(one), 600)).toBe(9);
    expect(railFit(Array(12).fill(two), 600)).toBe(7);
    expect(railFit(Array(5).fill(one), 600)).toBe(5);
    // In order: a two-line name that does not fit stops the rail there, a shorter one after it is not pulled up.
    expect(railFit([one, two, one], 16 + railReserved() + one + two)).toBe(2);
    expect(railFit([one, two, one], 16 + railReserved() + one + two - 1)).toBe(1);
    expect(railFit(Array(12).fill(one), 50)).toBe(0);
    // Without the customise button (a server without the setting) its room goes to the places.
    expect(railFit(Array(12).fill(one), 16 + one + 3 * one, railReserved({ customize: false }))).toBe(3);
    // 「ホーム」 (with 「DM」 in the rail) and Docs' 「チャンネル一覧を表示」 with its line take room at the top.
    expect(railReserved({ home: true, showChannels: true })).toBe(3 * one + RAIL_CUSTOMIZE_PITCH + 3);
  });

  it("railLabel (2026-12-20): a long katakana name breaks at its set point (ドキュ／メント), the rail 64 px", () => {
    expect(PLACES_RAIL_WIDTH).toBe(64);
    const drawn = (label: string) => {
      const { container, unmount } = render(<span>{railLabel(label)}</span>);
      const html = container.innerHTML;
      unmount();
      return html;
    };
    expect(drawn("ドキュメント")).toBe("<span>ドキュ<wbr>メント</span>");
    expect(drawn("リマインダー")).toBe("<span>リマイン<wbr>ダー</span>");
    // A word inside a longer name too; names without such a word, and other languages, as they are.
    expect(drawn("チャンネル一覧")).toBe("<span>チャン<wbr>ネル一覧</span>");
    expect(drawn("Times フィード")).toBe("<span>Times フィード</span>");
    expect(drawn("通知")).toBe("<span>通知</span>");
    expect(drawn("Activity")).toBe("<span>Activity</span>");
    // The pattern is global: a second call still finds the word.
    expect(drawn("ドキュメント")).toBe("<span>ドキュ<wbr>メント</span>");
  });

  it("railLayout: the rail's places in my order, the first `fit`; the hidden and the overflow under 「その他」; sidebar rows in neither", () => {
    const places = ["a", "b", "c", "d", "e"].map((key) => place(key));
    const { rail, more } = railLayout(places, spots({ b: "hidden", c: "sidebar" }), 2);
    expect(rail.map((p) => p.key)).toEqual(["a", "d"]);
    expect(more.map((p) => p.key)).toEqual(["b", "e"]);
  });

  it("strongestBadge: red beats neutral, none without badges", () => {
    expect(strongestBadge([place("a")])).toBeNull();
    expect(strongestBadge([place("a", { badge: { text: "2", tone: "neutral" } })])).toBe("neutral");
    expect(strongestBadge([place("a", { badge: { text: "2", tone: "neutral" } }), place("b", { badge: { text: "1", tone: "danger" } })])).toBe("danger");
  });

  it("desktopPlaces: スレッド and 下書き default to the sidebar; a choice wins; the rail hidden turns its places into sidebar rows", () => {
    expect(defaultSpot("threads")).toBe("sidebar");
    expect(defaultSpot("drafts")).toBe("sidebar");
    // 2026-12-19 (MOBILE_UI.md §35.3): fewer in the rail; the others only under 「その他」 until placed (a new key too).
    // 2026-12-21 (§35.9): 保存済み in the rail, right under 通知.
    for (const key of ["dms", "activity", "saved", "times-feed", "calendar", "docs", "drive", "attendance"]) expect(defaultSpot(key), key).toBe("rail");
    for (const key of ["files", "my-times", "canvases", "reminders", "tasks", "deadlines", "reservations", "lending", "actions", "future"]) expect(defaultSpot(key), key).toBe("hidden");
    // 「DM」 keeps its place before the items, as Times after them.
    expect(placeMovable("dms")).toBe(false);
    expect(placeMovable("times-feed")).toBe(false);
    expect(placeMovable("files")).toBe(true);
    const stored: DesktopPlaces = { rail: true, items: [{ key: "files", place: "hidden" }, { key: "threads", place: "rail" }, { key: "future", place: "rail" }] };
    expect(chosenSpot(stored, "files")).toBe("hidden");
    expect(chosenSpot(stored, "threads")).toBe("rail");
    expect(chosenSpot(null, "threads")).toBe("sidebar");
    expect(railShown(null)).toBe(true);
    expect(railShown(undefined)).toBe(true);
    const off = withRail(stored, false);
    expect(off).toEqual({ rail: false, items: stored.items });
    expect(shownSpot(off, "threads")).toBe("sidebar");
    expect(shownSpot(off, "files")).toBe("hidden");
    expect(shownSpot(off, "calendar")).toBe("sidebar");
    // A change keeps the other items (unknown keys too) in their place, and adds a new one at the end.
    expect(withSpot(stored, "threads", "hidden").items).toEqual([{ key: "files", place: "hidden" }, { key: "threads", place: "hidden" }, { key: "future", place: "rail" }]);
    expect(withSpot(null, "saved", "sidebar")).toEqual({ rail: true, items: [{ key: "saved", place: "sidebar" }] });
  });

  it("dragging a place (2026-10-13): it moves next to the target in nav_items' one order, the other slots kept; Times stays put", () => {
    const keys = (list: NavItem[] | null) => list?.map((item) => item.key);
    // Before 「通知」: the phones' times-feed and the items this client does not draw keep their slots.
    const moved = navItemsAfterPlaceDrop(null, DESKTOP_NAV_KEYS, "reservations", "activity", false);
    expect(keys(moved)).toEqual(["threads", "reservations", "activity", "saved", "drafts", "reminders", "files", "drive", "canvases", "docs", "calendar", "tasks", "deadlines", "lending", "times-feed", "attendance", "actions"]); // M170: 「備品」 (not drawn here) keeps its slot
    expect(moved!.every((item) => item.visible)).toBe(true);
    // After a target; the phones' visibility and an unknown key are kept.
    const stored: NavItem[] = [{ key: "future", visible: true }, ...fullNavItems(null).map((item) => (item.key === "files" ? { ...item, visible: false } : item))];
    const after = navItemsAfterPlaceDrop(stored, DESKTOP_NAV_KEYS, "threads", "docs", true)!;
    expect(keys(after)!.slice(0, 11)).toEqual(["future", "activity", "saved", "drafts", "reminders", "files", "drive", "canvases", "docs", "threads", "calendar"]);
    expect(after.find((item) => item.key === "files")!.visible).toBe(false);
    // Nothing moves: onto itself, onto its own spot, an unknown or undrawn key.
    expect(navItemsAfterPlaceDrop(null, DESKTOP_NAV_KEYS, "files", "files", false)).toBeNull();
    expect(navItemsAfterPlaceDrop(null, DESKTOP_NAV_KEYS, "files", "drive", false)).toBeNull();
    expect(navItemsAfterPlaceDrop(null, DESKTOP_NAV_KEYS, "files", "reminders", true)).toBeNull();
    expect(navItemsAfterPlaceDrop(null, DESKTOP_NAV_KEYS, "attendance", "files", false)).toBeNull();
    expect(navItemsAfterPlaceDrop(null, DESKTOP_NAV_KEYS, "times-feed", "files", false)).toBeNull();
    expect(NAV_ORDER.desktop[0]).toBe("threads");
    expect(placeMovable("files")).toBe(true);
    expect(placeMovable("times-feed")).toBe(false);
    expect(placeMovable("my-times")).toBe(false);
  });
});

describe("the rail", () => {
  const rail = () => screen.getByRole("navigation", { name: "場所" });
  const railKeys = () => [...rail().querySelectorAll<HTMLElement>("button[data-nav-item]")].map((b) => b.dataset.navItem);
  const openMore = async () => {
    fireEvent.keyDown(within(rail()).getByRole("button", { name: "その他" }), { key: "Enter" });
    return screen.findByRole("menu");
  };

  it("the rail's icons with their names, badges and the open one highlighted; the hidden ones under 「その他」", async () => {
    const files = place("files", { label: "ファイル" });
    const places = [
      place("threads", { label: "スレッド", badge: { text: "3", tone: "neutral" }, active: true }),
      place("activity", { label: "通知", icon: <Bell size={20} />, ariaLabel: "通知（未読 2）", badge: { text: "2", tone: "danger" } }),
      files,
      place("saved", { label: "保存済み", count: 4 }),
      place("drafts", { label: "下書き" }),
    ];
    render(<PlacesRail places={places} spotOf={spots({ files: "hidden", drafts: "sidebar" })} onPlace={vi.fn()} />);
    expect(railKeys()).toEqual(["threads", "activity", "saved"]);
    const threads = within(rail()).getByRole("button", { name: "スレッド" });
    expect(threads.getAttribute("aria-current")).toBe("page");
    expect(threads.querySelector("[data-rail-box]")!.className).toContain("bg-sidebar-active");
    // 2026-12-19: each icon carries its name under it, two lines at most.
    expect([...rail().querySelectorAll("button[data-nav-item] [data-rail-label]")].map((label) => label.textContent)).toEqual(["スレッド", "通知", "保存済み"]);
    expect(threads.querySelector("[data-rail-label]")!.className).toContain("line-clamp-2");
    expect(within(rail()).getByRole("button", { name: "その他" }).textContent).toBe("その他");
    expect(within(rail()).getByRole("button", { name: "項目の配置" }).textContent).toBe("項目の配置");
    expect(threads.querySelector("[data-badge]")!.textContent).toBe("3");
    expect(threads.querySelector("[data-badge]")!.getAttribute("data-badge")).toBe("neutral");
    const activity = within(rail()).getByRole("button", { name: "通知（未読 2）" });
    expect(activity.getAttribute("aria-current")).toBeNull();
    expect(activity.querySelector('[data-badge="danger"]')!.textContent).toBe("2");
    // 「その他」 holds the hidden one (not the sidebar row) and opens it.
    const menu = await openMore();
    const items = within(menu).getAllByRole("menuitem").filter((item) => item.hasAttribute("data-nav-item"));
    expect(items.map((item) => item.dataset.navItem)).toEqual(["files"]);
    fireEvent.click(items[0]!);
    expect(files.onSelect).toHaveBeenCalledTimes(1);
  });

  it("an icon names itself in a tooltip on keyboard focus, also with 「新しいタブで開く」 around it (2026-10-12: the tabs' menu ate the tooltip)", async () => {
    vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} }); // the tooltip's placement
    const places = [place("threads", { label: "スレッド", hint: "フォロー中のスレッド" }), place("saved", { label: "保存済み" })];
    render(<PlacesRail places={places} spotOf={spots({})} onPlace={vi.fn()} onNewTab={vi.fn()} />);
    const threads = within(rail()).getByRole("button", { name: "スレッド" });
    act(() => threads.focus());
    const tip = await screen.findByRole("tooltip");
    expect(tip.textContent).toContain("スレッド");
    vi.unstubAllGlobals();
  });

  it("dragging an icon onto another (2026-10-13): a line before it while over, onMove on the drop; a click still opens", () => {
    const places = [place("a"), place("b"), place("c"), place("times-feed"), place("d")];
    const onMove = vi.fn();
    render(<PlacesRail places={places} spotOf={spots({ d: "sidebar" })} onPlace={vi.fn()} onMove={onMove} movable={placeMovable} />);
    const icon = (key: string) => rail().querySelector<HTMLElement>(`[data-nav-item="${key}"]`)!;
    expect(icon("a").getAttribute("draggable")).toBe("true");
    // Times is not dragged (its order is after the items).
    expect(icon("times-feed").hasAttribute("draggable")).toBe(false);
    fireEvent.click(icon("b"));
    expect(places[1]!.onSelect).toHaveBeenCalledTimes(1);
    expect(onMove).not.toHaveBeenCalled();
    fireEvent.dragStart(icon("c"));
    // jsdom's drag events carry no pointer position: over the upper half, the drop lands before the target.
    fireEvent.dragOver(icon("a"));
    expect(icon("a").dataset.dropEdge).toBe("before");
    expect(icon("a").querySelector("span.bg-accent-solid")).toBeTruthy();
    // Over itself or Times: no line, no drop.
    fireEvent.dragOver(icon("times-feed"));
    expect(icon("times-feed").dataset.dropEdge).toBeUndefined();
    fireEvent.drop(icon("a"));
    fireEvent.dragEnd(icon("c"));
    expect(onMove).toHaveBeenCalledWith("c", "a", false);
    expect(icon("a").dataset.dropEdge).toBeUndefined();
    expect(places[0]!.onSelect).not.toHaveBeenCalled();
    expect(places[2]!.onSelect).not.toHaveBeenCalled();
  });

  it("without onMove the icons do not drag", () => {
    render(<PlacesRail places={[place("a"), place("b")]} spotOf={spots({})} onPlace={vi.fn()} />);
    expect(rail().querySelector("[draggable]")).toBeNull();
  });

  it("2026-12-20: a place is as tall as its name; what fits follows the names measured off screen (two lines take 12 px more)", () => {
    vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(16 + railReserved() + 3 * railPitch(1));
    const places = [place("a"), place("b", { label: "Related research" }), place("c")];
    const view = render(<PlacesRail places={places} spotOf={spots({})} onPlace={vi.fn()} />);
    expect(railKeys()).toEqual(["a", "b", "c"]); // jsdom lays nothing out: every name measures one line
    // The measuring copies are out of the accessibility tree and out of the rail's buttons.
    const copies = rail().querySelector<HTMLElement>("[data-rail-measure]")!.parentElement!;
    expect(copies.getAttribute("aria-hidden")).toBe("true");
    expect(copies.className).toContain("invisible");
    view.unmount();
    vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockImplementation(function (this: HTMLElement) {
      return this.dataset.railMeasure === "b" ? 24 : 12;
    });
    render(<PlacesRail places={places} spotOf={spots({})} onPlace={vi.fn()} />);
    expect(railKeys()).toEqual(["a", "b"]);
  });

  it("a short window: the icons that do not fit go under 「その他」, which then carries their badge and highlight", async () => {
    vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(16 + railReserved() + 2 * railPitch(1));
    const places = [place("a"), place("b"), place("c", { badge: { text: "1", tone: "danger" } }), place("d", { active: true })];
    render(<PlacesRail places={places} spotOf={spots({})} onPlace={vi.fn()} />);
    expect(railKeys()).toEqual(["a", "b"]);
    const more = within(rail()).getByRole("button", { name: "その他" });
    expect(more.querySelector('[data-more-badge="danger"]')).toBeTruthy();
    expect(more.querySelector("[data-rail-box]")!.className).toContain("bg-sidebar-active");
    const menu = await openMore();
    expect(within(menu).getAllByRole("menuitem").filter((i) => i.dataset.navItem).map((i) => i.dataset.navItem)).toEqual(["c", "d"]);
  });

  it("one tab stop (the open place, else the first); ↑ ↓ Home End move through the icons, 「その他」 and the customise button", () => {
    vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
    const places = [place("a"), place("b", { active: true }), place("c")];
    render(<PlacesRail places={places} spotOf={spots({})} onPlace={vi.fn()} />);
    const items = [...rail().querySelectorAll<HTMLElement>("[data-rail-item]")];
    expect(items).toHaveLength(5);
    expect(items.filter((item) => item.tabIndex === 0).map((item) => item.dataset.navItem)).toEqual(["b"]);
    items[1]!.focus();
    fireEvent.keyDown(items[1]!, { key: "ArrowDown" });
    expect(document.activeElement).toBe(items[2]);
    fireEvent.keyDown(items[2]!, { key: "ArrowDown" });
    expect(document.activeElement?.hasAttribute("data-rail-more")).toBe(true);
    fireEvent.keyDown(document.activeElement!, { key: "End" });
    expect(document.activeElement?.hasAttribute("data-rail-customize")).toBe(true);
    fireEvent.keyDown(document.activeElement!, { key: "ArrowDown" });
    expect(document.activeElement).toBe(items[0]);
    fireEvent.keyDown(items[0]!, { key: "ArrowUp" });
    expect(document.activeElement?.hasAttribute("data-rail-customize")).toBe(true);
    fireEvent.keyDown(document.activeElement!, { key: "Home" });
    expect(document.activeElement).toBe(items[0]);
    // Enter / Space are the button's own.
    fireEvent.click(document.activeElement!);
    expect(places[0]!.onSelect).toHaveBeenCalledTimes(1);
  });

  it("「項目の配置」: each place's submenu アイコン列 / サイドバー / 表示しない, hiding the rail, 並べ替え…; none without the setting", async () => {
    const onPlace = vi.fn();
    const onHideRail = vi.fn();
    const onArrange = vi.fn();
    const view = render(<PlacesRail places={[place("a", { label: "エー" }), place("b", { label: "ビー" })]} spotOf={spots({ b: "sidebar" })} onPlace={onPlace} onHideRail={onHideRail} onArrange={onArrange} />);
    fireEvent.keyDown(within(rail()).getByRole("button", { name: "項目の配置" }), { key: "Enter" });
    const menu = await screen.findByRole("menu");
    const rows = [...menu.querySelectorAll<HTMLElement>("[data-place-item]")];
    expect(rows.map((row) => [row.dataset.placeItem, row.dataset.spot, row.textContent])).toEqual([["a", "rail", "エーアイコン列›"], ["b", "sidebar", "ビーサイドバー›"]]);
    fireEvent.click(rows[1]!);
    const sub = await screen.findAllByRole("menu").then((menus) => menus.at(-1)!);
    const radios = within(sub).getAllByRole("menuitemradio");
    expect(radios.map((radio) => [radio.textContent!.replace("✓", ""), radio.getAttribute("aria-checked")])).toEqual([["アイコン列", "false"], ["サイドバー", "true"], ["表示しない", "false"]]);
    fireEvent.click(radios[2]!);
    expect(onPlace).toHaveBeenLastCalledWith("b", "hidden");
    view.unmount();
    render(<PlacesRail places={[place("a", { label: "エー" })]} spotOf={spots({})} onPlace={onPlace} onHideRail={onHideRail} onArrange={onArrange} />);
    fireEvent.keyDown(within(rail()).getByRole("button", { name: "項目の配置" }), { key: "Enter" });
    fireEvent.click(within(await screen.findByRole("menu")).getByRole("menuitem", { name: "アイコン列を隠す" }));
    expect(onHideRail).toHaveBeenCalledTimes(1);
    fireEvent.keyDown(within(rail()).getByRole("button", { name: "項目の配置" }), { key: "Enter" });
    fireEvent.click(within(await screen.findByRole("menu")).getByRole("menuitem", { name: "並べ替え…" }));
    expect(onArrange).toHaveBeenCalledTimes(1);
    cleanup();
    render(<PlacesRail places={[place("a")]} spotOf={spots({})} />);
    expect(within(rail()).queryByRole("button", { name: "項目の配置" })).toBeNull();
  });
});

function controllerWith(navItems: NavItem[] | null | undefined, places: DesktopPlaces | null | "absent" = null) {
  const server = new FakeServer();
  const me = server.addUser("alice");
  const store = new Store();
  store.setMe({ ...me, nav_items: navItems, desktop_places: places === "absent" ? undefined : places } as unknown as UserMe);
  const setNavItems = vi.fn(async (list: NavItem[] | null) => {
    store.setMe({ ...store.me!, nav_items: list });
    return true;
  });
  const setDesktopPlaces = vi.fn(async (value: DesktopPlaces | null) => {
    store.setMe({ ...store.me!, desktop_places: value });
    return true;
  });
  const setNotice = vi.fn();
  const controller = { store, engine: null, me, isGuest: false, isAdmin: false, version: 0, subscribe: () => () => {}, setNavItems, setDesktopPlaces, setNotice } as unknown as AppController;
  return { store, controller, setNavItems, setDesktopPlaces, setNotice };
}

describe("the sidebar with the rail", () => {
  const noop = () => {};
  const handlers = () => ({
    onThreads: vi.fn(), onActivity: vi.fn(), onDrafts: vi.fn(), onReminders: vi.fn(), onFiles: vi.fn(), onDrive: vi.fn(), onCanvases: vi.fn(), onDocs: vi.fn(),
    onCalendar: vi.fn(), onTasks: vi.fn(), onDeadlines: vi.fn(), onReservations: vi.fn(), onSaved: vi.fn(),
  });
  const handlerOf: Record<string, keyof ReturnType<typeof handlers>> = {
    threads: "onThreads", activity: "onActivity", drafts: "onDrafts", reminders: "onReminders", files: "onFiles", drive: "onDrive", canvases: "onCanvases", docs: "onDocs",
    calendar: "onCalendar", tasks: "onTasks", deadlines: "onDeadlines", reservations: "onReservations", saved: "onSaved",
  };
  const draw = (controller: AppController, h: Record<string, unknown>, extra: Record<string, unknown> = {}) =>
    render(<Sidebar controller={controller} channels={[]} currentId={null} unreadOnly={false} onToggleUnreadOnly={noop} onOpen={noop} onNewDm={noop} onNewChannel={noop} {...h} {...extra} />);
  const railOf = () => screen.getByRole("navigation", { name: "場所" });
  const railKeys = () => [...railOf().querySelectorAll<HTMLElement>("button[data-nav-item]")].map((b) => b.dataset.navItem!);
  const rowKeys = () => [...document.querySelectorAll<HTMLElement>("[data-sidebar-places] button[data-nav-item]")].map((b) => b.dataset.navItem!);

  it("every page the sidebar listed is in the rail, a sidebar row or under 「その他」, and opens from there", async () => {
    const { controller } = controllerWith(null, { rail: true, items: [{ key: "files", place: "hidden" }, { key: "docs", place: "hidden" }, { key: "saved", place: "sidebar" }] });
    const h = handlers();
    draw(controller, h);
    // 「DM」 first (it switches the sidebar to the DMs: left out of the clicks below, see its own tests).
    expect(railKeys()[0]).toBe("dms");
    const inRail = [...railOf().querySelectorAll<HTMLElement>("button[data-nav-item]")].filter((b) => b.dataset.navItem !== "dms");
    // 2026-12-19 (§35.3): the rail's defaults are fewer; スレッド and 下書き are rows by default.
    expect(inRail.map((b) => b.dataset.navItem)).toEqual(["activity", "drive", "calendar"]);
    expect(rowKeys()).toEqual(["threads", "saved", "drafts"]);
    for (const button of inRail) fireEvent.click(button);
    const rows = [...document.querySelectorAll<HTMLElement>("[data-sidebar-places] button[data-nav-item]")];
    for (const button of rows) fireEvent.click(button);
    fireEvent.keyDown(within(railOf()).getByRole("button", { name: "その他" }), { key: "Enter" });
    const menu = await screen.findByRole("menu");
    const more = within(menu).getAllByRole("menuitem").filter((item) => item.dataset.navItem);
    expect(more.map((item) => item.dataset.navItem)).toEqual(["reminders", "files", "canvases", "docs", "tasks", "deadlines", "reservations"]);
    expect(new Set([...inRail, ...rows, ...more].map((el) => el.dataset.navItem))).toEqual(new Set(DESKTOP_NAV_KEYS));
    fireEvent.click(more[0]!);
    for (const key of [...inRail.map((b) => b.dataset.navItem!), ...rowKeys(), "reminders"]) expect(h[handlerOf[key]!], key).toHaveBeenCalledTimes(1);
    // The rows sit under ⌘K / 未読, before the sections.
    const list = screen.getByRole("navigation", { name: "チャンネルとDM" });
    const places = list.querySelector("[data-sidebar-places]")!;
    expect(places.previousElementSibling!.textContent).toContain("未読");
    expect(within(list).getByRole("button", { name: "スレッド" })).toBeTruthy();
  });

  it("M258: the workspace's 「アイコン列の既定」 places what I never placed; my own choice still wins", () => {
    const { controller, store } = controllerWith(null, { rail: true, items: [{ key: "drive", place: "rail" }] });
    store.workspaceSettings = {
      ...store.workspaceSettings,
      default_desktop_places: { items: [{ key: "drive", place: "hidden" }, { key: "calendar", place: "sidebar" }, { key: "tasks", place: "rail" }] },
    };
    draw(controller, handlers());
    expect(railKeys()).toEqual(["dms", "activity", "saved", "drive", "docs", "tasks"]);
    expect(rowKeys()).toEqual(["threads", "drafts", "calendar"]);
  });

  it("M252: 「AI の仕事」 is under 「その他」 until placed, opens from there, and can stand in the rail", async () => {
    const { controller } = controllerWith(null);
    const onAiJobs = vi.fn();
    draw(controller, handlers(), { onAiJobs });
    expect(railKeys()).not.toContain("ai-jobs");
    fireEvent.keyDown(within(railOf()).getByRole("button", { name: "その他" }), { key: "Enter" });
    const menu = await screen.findByRole("menu");
    const item = within(menu).getAllByRole("menuitem").find((entry) => entry.dataset.navItem === "ai-jobs")!;
    expect(item.textContent).toContain("AI の仕事");
    fireEvent.click(item);
    expect(onAiJobs).toHaveBeenCalledTimes(1);
    cleanup();
    const placed = controllerWith(null, { rail: true, items: [{ key: "ai-jobs", place: "rail" }] });
    draw(placed.controller, handlers(), { onAiJobs, aiJobsActive: true });
    expect(railKeys().at(-1)).toBe("ai-jobs");
    cleanup();
    // Without AI here (no handler): nowhere.
    draw(placed.controller, handlers());
    expect(railKeys()).not.toContain("ai-jobs");
  });

  it("M253: 「関連研究」 stands in the rail by default while AI is on, after the Times places and before 「AI の仕事」", () => {
    const { controller } = controllerWith(null, { rail: true, items: [{ key: "ai-jobs", place: "rail" }] });
    const onRelated = vi.fn();
    draw(controller, handlers(), { onRelated, onAiJobs: vi.fn() });
    expect(railKeys().slice(-2)).toEqual(["related", "ai-jobs"]);
    const button = within(railOf()).getByRole("button", { name: "関連研究" });
    fireEvent.click(button);
    expect(onRelated).toHaveBeenCalledTimes(1);
    cleanup();
    // Put under 「その他」 in the settings: not in the rail.
    const hidden = controllerWith(null, { rail: true, items: [{ key: "related", place: "hidden" }] });
    draw(hidden.controller, handlers(), { onRelated });
    expect(railKeys()).not.toContain("related");
    cleanup();
    // Without AI here (no handler): nowhere.
    draw(controller, handlers());
    expect(railKeys()).not.toContain("related");
  });

  it("pinned 下書き / リマインダー stay in the rail while empty, with a badge once they hold something (red for a fired reminder)", () => {
    const { store, controller } = controllerWith(null, { rail: true, items: [{ key: "drafts", place: "rail" }, { key: "reminders", place: "rail" }] });
    draw(controller, handlers());
    expect(railKeys()).toContain("drafts");
    expect(railKeys()).toContain("reminders");
    expect(within(railOf()).getByRole("button", { name: "下書き" }).querySelector("[data-badge]")).toBeNull();
    expect(within(railOf()).getByRole("button", { name: "リマインダー" }).querySelector("[data-badge]")).toBeNull();
    cleanup();
    store.setDraft("c1", null, { text: "書きかけ", attachments: [] });
    store.applyReminder({ id: "r1", status: "pending" } as never);
    draw(controller, handlers());
    expect(within(railOf()).getByRole("button", { name: "下書き" }).querySelector('[data-badge="neutral"]')!.textContent).toBe("1");
    expect(within(railOf()).getByRole("button", { name: "リマインダー" }).querySelector('[data-badge="neutral"]')!.textContent).toBe("1");
    cleanup();
    store.applyReminder({ id: "r2", status: "fired" } as never);
    draw(controller, handlers());
    expect(within(railOf()).getByRole("button", { name: "リマインダー" }).querySelector('[data-badge="danger"]')!.textContent).toBe("1");
  });

  it("badges: threads (red with a mention) on its sidebar row; the open place highlighted", () => {
    const { store, controller } = controllerWith(null);
    store.setThreadSummary({ unread_count: 4, mention_count: 1 });
    draw(controller, handlers(), { threadsActive: true });
    const threads = document.querySelector<HTMLElement>("[data-sidebar-places] [data-nav-item=threads]")!;
    expect(threads.textContent).toContain("4");
    expect(threads.getAttribute("aria-current")).toBe("page");
    expect(threads.className).toContain("font-semibold");
  });

  it("placing from the rail saves desktop_places (synced, mine) and leaves the phones' nav_items alone", async () => {
    const { controller, setNavItems, setDesktopPlaces } = controllerWith([{ key: "calendar", visible: false }]);
    draw(controller, handlers());
    // The phones hid カレンダー: the desktop still shows it (2026-10-12: decoupled).
    expect(railKeys()).toContain("calendar");
    fireEvent.keyDown(within(railOf()).getByRole("button", { name: "項目の配置" }), { key: "Enter" });
    const menu = await screen.findByRole("menu");
    fireEvent.click(menu.querySelector<HTMLElement>("[data-place-item=calendar]")!);
    const sub = (await screen.findAllByRole("menu")).at(-1)!;
    fireEvent.click(within(sub).getByRole("menuitemradio", { name: "サイドバー" }));
    expect(setDesktopPlaces).toHaveBeenLastCalledWith({ rail: true, items: [{ key: "calendar", place: "sidebar" }] });
    expect(setNavItems).not.toHaveBeenCalled();
    cleanup();
    draw(controller, handlers());
    expect(railKeys()).not.toContain("calendar");
    expect(rowKeys()).toEqual(["calendar", "threads", "drafts"]); // in my order (nav_items: カレンダー first)
  });

  it("the rail hidden: no rail, its places are sidebar rows, 「その他」 holds the hidden ones and shows the rail again", async () => {
    const { controller, setDesktopPlaces } = controllerWith(null, { rail: false, items: [{ key: "files", place: "hidden" }] });
    const h = handlers();
    draw(controller, h, { onArrangePlaces: vi.fn() });
    expect(screen.queryByRole("navigation", { name: "場所" })).toBeNull();
    // The rail's places (「DM」 first) become rows; the ones that default to 「その他」 stay there.
    expect(rowKeys()).toEqual(["dms", ...NAV_ORDER.desktop.filter((key) => DESKTOP_NAV_KEYS.includes(key) && defaultSpot(key) !== "hidden")]);
    fireEvent.keyDown(document.querySelector<HTMLElement>("[data-sidebar-more]")!, { key: "Enter" });
    const menu = await screen.findByRole("menu");
    const hidden = within(menu).getAllByRole("menuitem").filter((item) => item.dataset.navItem);
    expect(hidden.map((item) => item.dataset.navItem)).toEqual(NAV_ORDER.desktop.filter((key) => DESKTOP_NAV_KEYS.includes(key) && defaultSpot(key) === "hidden"));
    expect(hidden.map((item) => item.dataset.navItem)).toContain("files");
    fireEvent.click(within(menu).getByRole("menuitem", { name: "アイコン列を表示" }));
    expect(setDesktopPlaces).toHaveBeenLastCalledWith({ rail: true, items: [{ key: "files", place: "hidden" }] });
  });

  it("hiding the rail from its menu saves rail: false", async () => {
    const { controller, setDesktopPlaces } = controllerWith(null);
    draw(controller, handlers());
    fireEvent.keyDown(within(railOf()).getByRole("button", { name: "項目の配置" }), { key: "Enter" });
    fireEvent.click(within(await screen.findByRole("menu")).getByRole("menuitem", { name: "アイコン列を隠す" }));
    expect(setDesktopPlaces).toHaveBeenLastCalledWith({ rail: false, items: [] });
  });

  it("dragging a rail icon onto another saves nav_items' order (shared with the phones), not desktop_places", () => {
    const { controller, setNavItems, setDesktopPlaces } = controllerWith(null);
    draw(controller, handlers());
    expect(railKeys()).toEqual(["dms", "activity", "saved", "drive", "docs", "calendar"]);
    const icon = (key: string) => railOf().querySelector<HTMLElement>(`[data-nav-item="${key}"]`)!;
    // 「DM」 stays first: it does not drag.
    expect(icon("dms").hasAttribute("draggable")).toBe(false);
    fireEvent.dragStart(icon("calendar"));
    fireEvent.dragOver(icon("activity"));
    fireEvent.drop(icon("activity"));
    fireEvent.dragEnd(icon("calendar"));
    expect(setNavItems).toHaveBeenCalledTimes(1);
    expect(setNavItems.mock.calls[0]![0]!.map((item) => item.key).slice(0, 4)).toEqual(["threads", "calendar", "activity", "saved"]);
    expect(setDesktopPlaces).not.toHaveBeenCalled();
    cleanup();
    draw(controller, handlers());
    expect(railKeys()).toEqual(["dms", "calendar", "activity", "saved", "drive", "docs"]);
  });

  it("dragging a sidebar row onto another reorders the rows; a rail icon dropped on a row does nothing", () => {
    const { controller, setNavItems } = controllerWith(null, { rail: true, items: [{ key: "files", place: "sidebar" }] });
    draw(controller, handlers());
    expect(rowKeys()).toEqual(["threads", "drafts", "files"]);
    const row = (key: string) => document.querySelector<HTMLElement>(`[data-sidebar-places] [data-nav-item="${key}"]`)!;
    // From the rail onto a row: not this list's drag.
    fireEvent.dragStart(railOf().querySelector<HTMLElement>('[data-nav-item="docs"]')!);
    fireEvent.dragOver(row("threads"));
    expect(row("threads").dataset.dropEdge).toBeUndefined();
    fireEvent.drop(row("threads"));
    fireEvent.dragEnd(railOf().querySelector<HTMLElement>('[data-nav-item="docs"]')!);
    expect(setNavItems).not.toHaveBeenCalled();
    fireEvent.dragStart(row("files"));
    fireEvent.dragOver(row("threads"));
    expect(row("threads").dataset.dropEdge).toBe("before");
    fireEvent.drop(row("threads"));
    fireEvent.dragEnd(row("files"));
    expect(setNavItems).toHaveBeenCalledTimes(1);
    cleanup();
    draw(controller, handlers());
    expect(rowKeys()).toEqual(["files", "threads", "drafts"]);
  });

  it("a server without nav_items: nothing drags", () => {
    const { controller } = controllerWith(undefined);
    draw(controller, handlers());
    expect(document.querySelector("[draggable][data-nav-item]")).toBeNull();
  });

  it("a server without desktop_places: the defaults, no customise menu", () => {
    const { controller } = controllerWith(null, "absent");
    draw(controller, handlers());
    expect(rowKeys()).toEqual(["threads", "drafts"]);
    expect(within(railOf()).queryByRole("button", { name: "項目の配置" })).toBeNull();
    act(() => {});
  });

  // 2026-10-24 (MOBILE_UI.md §18.10): the right-click menus of the rail's icons and the sidebar's place rows.
  const menuItems = (menu: HTMLElement) => within(menu).getAllByRole("menuitem").map((item) => item.textContent);
  const openMenuOn = async (element: HTMLElement) => {
    fireEvent.contextMenu(element);
    await act(async () => {});
    return screen.getByRole("menu");
  };
  const row = (key: string) => document.querySelector<HTMLElement>(`[data-sidebar-places] [data-nav-item="${key}"]`)!;

  it("a rail icon's menu: 「サイドバーに移動」 saves desktop_places at once, with 「元に戻す」 in the toast", async () => {
    const { controller, store, setDesktopPlaces, setNotice, setNavItems } = controllerWith(null);
    const h = handlers();
    draw(controller, h, { onArrangePlaces: vi.fn(), onPlaceInNewTab: vi.fn() });
    const menu = await openMenuOn(railOf().querySelector<HTMLElement>('[data-nav-item="calendar"]')!);
    expect(menu.getAttribute("aria-label")).toBe("カレンダー のメニュー");
    expect(menuItems(menu)).toEqual(["新しいタブで開く", "リンクをコピー", "サイドバーに移動", "表示しない", "上へ", "下へ", "並べ替え…"]);
    fireEvent.click(within(menu).getByRole("menuitem", { name: "サイドバーに移動" }));
    await act(async () => {});
    expect(setDesktopPlaces).toHaveBeenLastCalledWith({ rail: true, items: [{ key: "calendar", place: "sidebar" }] });
    expect(setNavItems).not.toHaveBeenCalled();
    expect(h.onCalendar).not.toHaveBeenCalled();
    expect(setNotice).toHaveBeenCalledTimes(1);
    const [text, action] = setNotice.mock.calls[0]!;
    expect(text).toBe("カレンダー をサイドバーに移動しました");
    expect(action.label).toBe("元に戻す");
    expect(store.me!.desktop_places).toEqual({ rail: true, items: [{ key: "calendar", place: "sidebar" }] });
    // 元に戻す puts the whole setting back as it was (null: the defaults).
    action.run();
    expect(setDesktopPlaces).toHaveBeenLastCalledWith(null);
  });

  it("a rail icon's 「表示しない」 leaves it under 「その他」", async () => {
    const { controller, setDesktopPlaces, setNotice } = controllerWith(null);
    draw(controller, handlers());
    const menu = await openMenuOn(railOf().querySelector<HTMLElement>('[data-nav-item="drive"]')!);
    fireEvent.click(within(menu).getByRole("menuitem", { name: "表示しない" }));
    await act(async () => {});
    expect(setDesktopPlaces).toHaveBeenLastCalledWith({ rail: true, items: [{ key: "drive", place: "hidden" }] });
    expect(setNotice.mock.calls[0]![0]).toBe("ドライブ を表示しないようにしました（「その他」から開けます）");
    cleanup();
    draw(controller, handlers());
    expect(railKeys()).not.toContain("drive");
    fireEvent.keyDown(within(railOf()).getByRole("button", { name: "その他" }), { key: "Enter" });
    const more = await screen.findByRole("menu");
    expect(within(more).getAllByRole("menuitem").map((item) => item.dataset.navItem).filter(Boolean)).toContain("drive");
  });

  it("上へ / 下へ move an icon among the rail's (nav_items' order), disabled at the ends; Times has none", async () => {
    const { controller, setNavItems } = controllerWith(null);
    draw(controller, handlers());
    const first = await openMenuOn(railOf().querySelector<HTMLElement>('[data-nav-item="activity"]')!);
    expect(within(first).getByRole("menuitem", { name: "上へ" }).hasAttribute("data-disabled")).toBe(true);
    fireEvent.click(within(first).getByRole("menuitem", { name: "下へ" }));
    await act(async () => {});
    expect(setNavItems).toHaveBeenCalledTimes(1);
    cleanup();
    draw(controller, handlers());
    // 「DM」 keeps the top: 「通知」 is the first that moves.
    expect(railKeys().slice(0, 3)).toEqual(["dms", "saved", "activity"]);
    const last = await openMenuOn(railOf().querySelector<HTMLElement>('[data-nav-item="calendar"]')!);
    expect(within(last).getByRole("menuitem", { name: "下へ" }).hasAttribute("data-disabled")).toBe(true);
    fireEvent.click(within(last).getByRole("menuitem", { name: "上へ" }));
    await act(async () => {});
    cleanup();
    draw(controller, handlers());
    expect(railKeys().slice(-2)).toEqual(["calendar", "docs"]);
  });

  it("a sidebar place row's menu: 「アイコン列に移動」 and 「表示しない」, 上へ / 下へ among the rows", async () => {
    const { controller, setDesktopPlaces, setNotice, setNavItems } = controllerWith(null);
    draw(controller, handlers(), { onArrangePlaces: vi.fn() });
    const menu = await openMenuOn(row("threads"));
    expect(menu.getAttribute("aria-label")).toBe("スレッド のメニュー");
    expect(menuItems(menu)).toEqual(["リンクをコピー", "アイコン列に移動", "表示しない", "上へ", "下へ", "並べ替え…"]);
    fireEvent.click(within(menu).getByRole("menuitem", { name: "下へ" }));
    await act(async () => {});
    expect(setNavItems).toHaveBeenCalledTimes(1);
    cleanup();
    draw(controller, handlers());
    expect(rowKeys()).toEqual(["drafts", "threads"]);
    const again = await openMenuOn(row("threads"));
    fireEvent.click(within(again).getByRole("menuitem", { name: "アイコン列に移動" }));
    await act(async () => {});
    expect(setDesktopPlaces).toHaveBeenLastCalledWith({ rail: true, items: [{ key: "threads", place: "rail" }] });
    expect(setNotice.mock.calls[0]![0]).toBe("スレッド をアイコン列に移動しました");
    cleanup();
    draw(controller, handlers());
    expect(railKeys()).toContain("threads");
    expect(rowKeys()).toEqual(["drafts"]);
  });

  it("with the rail hidden, a row's 「アイコン列に移動」 shows the rail again", async () => {
    const { controller, setDesktopPlaces } = controllerWith(null, { rail: false, items: [] });
    draw(controller, handlers());
    const menu = await openMenuOn(row("drafts"));
    fireEvent.click(within(menu).getByRole("menuitem", { name: "アイコン列に移動" }));
    await act(async () => {});
    expect(setDesktopPlaces).toHaveBeenLastCalledWith({ rail: true, items: [{ key: "drafts", place: "rail" }] });
  });

  it("Shift+F10 and the context-menu key open an icon's and a row's menu from the keyboard", async () => {
    const { controller } = controllerWith(null);
    draw(controller, handlers());
    const icon = railOf().querySelector<HTMLElement>('[data-nav-item="docs"]')!;
    fireEvent.keyDown(icon, { key: "F10", shiftKey: true });
    await act(async () => {});
    expect(screen.getByRole("menu", { name: "ドキュメント のメニュー" })).toBeTruthy();
    fireEvent.keyDown(screen.getByRole("menu"), { key: "Escape" });
    await act(async () => {});
    expect(screen.queryByRole("menu")).toBeNull();
    fireEvent.keyDown(row("drafts"), { key: "ContextMenu" });
    await act(async () => {});
    expect(screen.getByRole("menu", { name: "下書き のメニュー" })).toBeTruthy();
  });

  it("a server without desktop_places or nav_items: an icon's menu offers only what it can do", async () => {
    const { controller } = controllerWith(undefined, "absent");
    draw(controller, handlers(), { onPlaceInNewTab: vi.fn() });
    const menu = await openMenuOn(railOf().querySelector<HTMLElement>('[data-nav-item="drive"]')!);
    expect(menuItems(menu)).toEqual(["新しいタブで開く", "リンクをコピー"]);
  });
});

describe("the place menu on its own", () => {
  const rail = () => screen.getByRole("navigation", { name: "場所" });

  it("without onPlaceFromMenu the icons' moves use onPlace; Times icons have no 上へ / 下へ", async () => {
    const onPlace = vi.fn();
    const onMove = vi.fn();
    const places = [place("a", { label: "エー" }), place("b"), place("times-feed")];
    render(<PlacesRail places={places} spotOf={spots({})} onPlace={onPlace} onMove={onMove} movable={placeMovable} />);
    fireEvent.contextMenu(rail().querySelector<HTMLElement>('[data-nav-item="b"]')!);
    await act(async () => {});
    fireEvent.click(within(screen.getByRole("menu")).getByRole("menuitem", { name: "上へ" }));
    expect(onMove).toHaveBeenLastCalledWith("b", "a", false);
    fireEvent.contextMenu(rail().querySelector<HTMLElement>('[data-nav-item="a"]')!);
    await act(async () => {});
    fireEvent.click(within(screen.getByRole("menu")).getByRole("menuitem", { name: "下へ" }));
    expect(onMove).toHaveBeenLastCalledWith("a", "b", true);
    fireEvent.contextMenu(rail().querySelector<HTMLElement>('[data-nav-item="a"]')!);
    await act(async () => {});
    fireEvent.click(within(screen.getByRole("menu")).getByRole("menuitem", { name: "サイドバーに移動" }));
    expect(onPlace).toHaveBeenLastCalledWith("a", "sidebar");
    fireEvent.contextMenu(rail().querySelector<HTMLElement>('[data-nav-item="times-feed"]')!);
    await act(async () => {});
    expect(within(screen.getByRole("menu")).getAllByRole("menuitem").map((item) => item.textContent)).toEqual(["サイドバーに移動", "表示しない"]);
  });

  it("nothing to offer: no menu (a right-click does nothing)", async () => {
    render(<PlacesRail places={[place("a")]} spotOf={spots({})} />);
    fireEvent.contextMenu(rail().querySelector<HTMLElement>('[data-nav-item="a"]')!);
    await act(async () => {});
    expect(screen.queryByRole("menu")).toBeNull();
  });
});
