// @vitest-environment jsdom
/**
 * 2026-12-19 (docs/MOBILE_UI.md §35): 「DM」 and 「ホーム」. 「DM」 is a place with a spot (アイコン列 / サイドバー / 表示しない)
 * that switches the sidebar to the recent DMs (search, the last message, unread); 「ホーム」 tops the rail while 「DM」 is
 * in it, or 「←」 in the DM list brings the channels back. The mode is remembered on this device; the badge is the
 * unread DMs.
 */
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { UserMe } from "../src/api/types";
import type { AppController } from "../src/state/app";
import { Store } from "../src/sync/store";
import type { ChannelState } from "../src/sync/types";
import type { DesktopPlaces } from "../src/ui/desktopPlaces";
import { Sidebar } from "../src/ui/Sidebar";
import { FakeServer } from "./fakeServer";

const MODE_KEY = "chikuwa.sidebar.mode";

afterEach(() => {
  cleanup();
  localStorage.removeItem(MODE_KEY);
});

function world(places: DesktopPlaces | null = null) {
  const server = new FakeServer();
  const me = server.addUser("alice");
  const bob = server.addUser("bob");
  const carol = server.addUser("carol");
  const dave = server.addUser("dave");
  const store = new Store();
  store.setMe({ ...me, nav_items: null, desktop_places: places } as unknown as UserMe);
  for (const user of [me, bob, carol, dave]) store.upsertUser(user);
  const base = (id: string, patch: Partial<ChannelState>): ChannelState =>
    ({
      id, type: "public", name: id, topic: null, purpose: null, archived: false, created_by: null, last_seq: 0, last_message_at: null, created_at: "", updated_at: "",
      membership: null, dm_user_ids: null, posting_policy: "everyone", isMember: true, syncedSeq: null, lastSeq: 0, lastReadSeq: 0, unreadCount: 0, mentionCount: 0,
      firstUnreadAt: null, pendingReadSeq: null, hasOlder: true, oldestLoadedSeq: null, notificationLevel: null, mutedUntil: null, ...patch,
    }) as ChannelState;
  const general = base("general", {});
  const withBob = base("dm-bob", { type: "dm", name: null, dm_user_ids: [me.id, bob.id], last_message_at: "2026-12-18T09:00:00Z" });
  const withCarol = base("dm-carol", { type: "dm", name: null, dm_user_ids: [me.id, carol.id], last_message_at: "2026-12-19T08:00:00Z", lastSeq: 3, unreadCount: 2, mentionCount: 2 });
  const group = base("dm-group", { type: "group_dm", name: null, dm_user_ids: [me.id, bob.id, dave.id], last_message_at: "2026-12-10T09:00:00Z" });
  const channels = [general, withBob, withCarol, group];
  const setDesktopPlaces = vi.fn(async (value: DesktopPlaces | null) => {
    store.setMe({ ...store.me!, desktop_places: value });
    return true;
  });
  const controller = { store, engine: null, me, isGuest: false, isAdmin: false, version: 0, subscribe: () => () => {}, setNavItems: vi.fn(async () => true), setDesktopPlaces, setNotice: vi.fn() } as unknown as AppController;
  return { store, controller, channels, setDesktopPlaces };
}

type World = ReturnType<typeof world>;
const draw = (w: World, extra: Record<string, unknown> = {}) => {
  const props = { onOpen: vi.fn(), onNewDm: vi.fn(), onThreads: vi.fn(), onCalendar: vi.fn(), onActivity: vi.fn(), ...extra };
  render(<Sidebar controller={w.controller} channels={w.channels} currentId={null} unreadOnly={false} onToggleUnreadOnly={() => {}} onNewChannel={() => {}} {...props} />);
  return props;
};
const rail = () => screen.getByRole("navigation", { name: "場所" });
const home = () => rail().querySelector<HTMLElement>("[data-rail-home]");
const dmIcon = () => rail().querySelector<HTMLElement>('[data-nav-item="dms"]')!;
const dmList = () => document.querySelector<HTMLElement>("[data-sidebar-dms]");
const dmRows = () => [...document.querySelectorAll<HTMLElement>("[data-dm-row]")].map((row) => row.dataset.dmRow);

describe("「DM」 in the rail with 「ホーム」 (the default)", () => {
  it("「ホーム」 tops the rail, then 「DM」 with the unread DMs as a red badge, each with its name under it", () => {
    draw(world());
    expect(home()).toBeTruthy();
    expect(home()!.textContent).toBe("ホーム");
    const icons = [...rail().querySelectorAll<HTMLElement>("[data-rail-item]")];
    expect(icons[0]).toBe(home());
    expect(icons[1]).toBe(dmIcon());
    expect(dmIcon().textContent).toContain("DM");
    expect(dmIcon().getAttribute("aria-label")).toBe("DM（未読 1）");
    const badge = dmIcon().querySelector("[data-badge]")!;
    expect(badge.textContent).toBe("1");
    expect(badge.getAttribute("data-badge")).toBe("danger");
    // The channels are listed: 「ホーム」 is the highlighted one.
    expect(home()!.getAttribute("aria-current")).toBe("page");
    expect(dmIcon().getAttribute("aria-current")).toBeNull();
    expect(dmList()).toBeNull();
  });

  it("「DM」 switches the sidebar to the recent DMs (newest first, unread in bold with its count), 「ホーム」 back; remembered on this device", () => {
    const w = world();
    draw(w);
    fireEvent.click(dmIcon());
    expect(dmList()).toBeTruthy();
    expect(localStorage.getItem(MODE_KEY)).toBe("dms");
    expect(dmIcon().getAttribute("aria-current")).toBe("page");
    expect(home()!.getAttribute("aria-current")).toBeNull();
    // The channels' list (⌘K, the sections) gives way; the header stays.
    expect(screen.queryByText("チャンネル")).toBeNull();
    expect(screen.getByTestId("sidebar-header")).toBeTruthy();
    // Newest first, my own DM's placeholder before them (no DM with only me yet).
    expect(dmRows()).toEqual(["dm-carol", "dm-bob", "dm-group"]);
    expect(document.querySelector("[data-sidebar-dms] [data-self-notes-placeholder]")).toBeTruthy();
    const carol = document.querySelector<HTMLElement>('[data-dm-row="dm-carol"]')!;
    expect(carol.textContent).toContain("Carol");
    expect(carol.querySelector("[data-dm-title]")!.className).toContain("font-bold");
    expect(document.querySelector('[data-dm-row="dm-bob"] [data-dm-title]')!.className).not.toContain("font-bold");
    expect(carol.textContent).toContain("2");
    // No 「←」 while 「ホーム」 is in the rail.
    expect(document.querySelector("[data-dms-back]")).toBeNull();
    cleanup();
    // Drawn again (a restart): still the DMs.
    draw(w);
    expect(dmList()).toBeTruthy();
    fireEvent.click(home()!);
    expect(dmList()).toBeNull();
    expect(localStorage.getItem(MODE_KEY)).toBe("home");
    expect(screen.getByText("チャンネル")).toBeTruthy();
  });

  it("the DM list: a search over the names, a row opens its conversation (the open one highlighted), 「未読」 keeps the unread ones, ✎ starts a DM", () => {
    localStorage.setItem(MODE_KEY, "dms");
    const w = world();
    const props = draw(w);
    const search = screen.getByRole("textbox", { name: "DM を名前で絞り込む" });
    fireEvent.change(search, { target: { value: "bo" } });
    expect(dmRows()).toEqual(["dm-bob", "dm-group"]);
    fireEvent.change(search, { target: { value: "zzz" } });
    expect(dmRows()).toEqual([]);
    expect(screen.getByText("一致する DM はありません")).toBeTruthy();
    fireEvent.keyDown(search, { key: "Escape" });
    expect(dmRows()).toEqual(["dm-carol", "dm-bob", "dm-group"]);
    fireEvent.click(document.querySelector<HTMLElement>('[data-dm-row="dm-bob"]')!);
    expect(props.onOpen).toHaveBeenCalledWith("dm-bob");
    fireEvent.click(screen.getByRole("button", { name: /DM を開始/ }));
    expect(props.onNewDm).toHaveBeenCalledTimes(1);
    cleanup();
    render(<Sidebar controller={w.controller} channels={w.channels} currentId="dm-bob" unreadOnly onToggleUnreadOnly={() => {}} onOpen={() => {}} onNewDm={() => {}} onNewChannel={() => {}} onThreads={() => {}} />);
    // 「未読」: the unread DMs and the open one; the open one is the highlighted row.
    expect(dmRows()).toEqual(["dm-carol", "dm-bob"]);
    expect(document.querySelector<HTMLElement>('[data-dm-row="dm-bob"]')!.getAttribute("aria-current")).toBe("page");
    expect(screen.getByRole("button", { name: "未読" }).getAttribute("aria-pressed")).toBe("true");
  });

  it("a page open (カレンダー): 「DM」 / 「ホーム」 stay quietly marked, the page has the highlight; no row is selected", () => {
    localStorage.setItem(MODE_KEY, "dms");
    const w = world();
    render(<Sidebar controller={w.controller} channels={w.channels} currentId="dm-bob" unreadOnly={false} onToggleUnreadOnly={() => {}} onOpen={() => {}} onNewDm={() => {}} onNewChannel={() => {}} onThreads={() => {}} onCalendar={() => {}} calendarActive />);
    expect(dmIcon().getAttribute("aria-current")).toBe("true");
    expect(rail().querySelector('[data-nav-item="calendar"]')!.getAttribute("aria-current")).toBe("page");
    expect(document.querySelector<HTMLElement>('[data-dm-row="dm-bob"]')!.getAttribute("aria-current")).toBeNull();
  });

  it("「DM」's menu: リンクをコピー, サイドバーに移動 / 表示しない, no new tab, no 上へ / 下へ (it keeps the top); 「ホーム」 has none", async () => {
    draw(world(), { onPlaceInNewTab: vi.fn(), onArrangePlaces: vi.fn() });
    fireEvent.contextMenu(dmIcon());
    await act(async () => {});
    expect(within(screen.getByRole("menu")).getAllByRole("menuitem").map((item) => item.textContent)).toEqual(["リンクをコピー", "サイドバーに移動", "表示しない", "並べ替え…"]);
    fireEvent.keyDown(screen.getByRole("menu"), { key: "Escape" });
    await act(async () => {});
    fireEvent.contextMenu(home()!);
    await act(async () => {});
    expect(screen.queryByRole("menu")).toBeNull();
    expect(dmIcon().hasAttribute("draggable")).toBe(false);
  });
});

describe("「DM」 elsewhere", () => {
  it("as a sidebar row: no 「ホーム」 in the rail; the row switches to the DMs and 「←」 comes back", () => {
    const w = world({ rail: true, items: [{ key: "dms", place: "sidebar" }] });
    draw(w);
    expect(home()).toBeNull();
    expect(rail().querySelector('[data-nav-item="dms"]')).toBeNull();
    const row = document.querySelector<HTMLElement>('[data-sidebar-places] [data-nav-item="dms"]')!;
    expect(row.textContent).toContain("DM");
    fireEvent.click(row);
    expect(dmList()).toBeTruthy();
    // The rows are gone with the channels; 「←」 brings them back.
    expect(document.querySelector("[data-sidebar-places]")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "チャンネルの一覧に戻る" }));
    expect(dmList()).toBeNull();
    expect(document.querySelector('[data-sidebar-places] [data-nav-item="dms"]')).toBeTruthy();
  });

  it("not shown: under 「その他」, which switches too; 「←」 back", async () => {
    const w = world({ rail: true, items: [{ key: "dms", place: "hidden" }] });
    draw(w);
    expect(home()).toBeNull();
    fireEvent.keyDown(within(rail()).getByRole("button", { name: "その他" }), { key: "Enter" });
    const menu = await screen.findByRole("menu");
    fireEvent.click(within(menu).getByRole("menuitem", { name: /DM/ }));
    expect(dmList()).toBeTruthy();
    expect(document.querySelector("[data-dms-back]")).toBeTruthy();
  });

  it("「サイドバーに移動」 from 「DM」's menu saves desktop_places like any place", async () => {
    const w = world();
    draw(w);
    fireEvent.contextMenu(dmIcon());
    await act(async () => {});
    fireEvent.click(within(screen.getByRole("menu")).getByRole("menuitem", { name: "サイドバーに移動" }));
    await act(async () => {});
    expect(w.setDesktopPlaces).toHaveBeenLastCalledWith({ rail: true, items: [{ key: "dms", place: "sidebar" }] });
  });

  it("Docs with the channel list folded (the rail alone): 「ホーム」 and 「DM」 bring the list back as they switch", () => {
    const w = world();
    const onShowChannels = vi.fn();
    draw(w, { railOnly: true, onShowChannels, onDocs: vi.fn(), docsActive: true });
    expect(home()).toBeTruthy();
    fireEvent.click(dmIcon());
    expect(onShowChannels).toHaveBeenCalledTimes(1);
    expect(localStorage.getItem(MODE_KEY)).toBe("dms");
    fireEvent.click(home()!);
    expect(onShowChannels).toHaveBeenCalledTimes(2);
    expect(localStorage.getItem(MODE_KEY)).toBe("home");
  });
});
