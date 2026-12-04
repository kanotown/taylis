// @vitest-environment jsdom
/**
 * M157 「ページの体裁と気配」 (WIKI.md §33): who is on a page (the frames this device sends and the people it shows), the
 * 「移動先」 choices, 「お気に入り」 in the hub (read, kept current, dropped with the feed), a locked page (no editor, the
 * banner, 「ロックを解除」 only with full access), the tree's in-place rename (Enter / Esc / IME) and the favorites
 * section, the cover's helpers.
 */
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { PageItem, PageOut, UserMe, WikiFavoritesOut } from "../src/api/types";
import type { AppController } from "../src/state/app";
import { Store } from "../src/sync/store";
import { WikiHub } from "../src/sync/wiki";
import { PagePeople, WIKI_PRESENCE_REFRESH_MS, WIKI_PRESENCE_TTL_MS, WikiPresenceSender } from "../src/sync/wikiPresence";
import { endOf, moveTargets } from "../src/sync/wikiTree";
import { COMPACT_QUERY } from "../src/ui/compact";
import { DocPage } from "../src/ui/DocPage";
import { MoveToDialog } from "../src/ui/DocsDialogs";
import { DocsTree } from "../src/ui/DocsTree";
import { bodyImageIds, dragOffset } from "../src/ui/PageCover";
import { FakeWiki, item, uid } from "./wikiFixtures";

beforeEach(() => {
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: query === COMPACT_QUERY ? false : false, addEventListener: () => {}, removeEventListener: () => {} }));
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
  localStorage.clear();
});

const settle = (ms = 30) => act(async () => { await new Promise((resolve) => setTimeout(resolve, ms)); });
const map = (...pages: PageItem[]) => new Map(pages.map((p) => [p.id, p]));

class FavoriteWiki extends FakeWiki {
  favoriteIds: string[] = [];
  async wikiFavorites(): Promise<WikiFavoritesOut> {
    this.calls.push("favorites");
    return { pages: this.favoriteIds.map((id) => this.pages.get(id)!).filter(Boolean) };
  }
}

function fakeController(options: { api?: Record<string, unknown>; hub?: WikiHub | null; isGuest?: boolean; engine?: Record<string, unknown> } = {}) {
  const store = new Store();
  store.upsertUser({ id: "u-me", username: "me", display_name: "わたし", role: "member", created_at: "", updated_at: "", deactivated_at: null });
  store.upsertUser({ id: "u-2", username: "hanako", display_name: "花子", role: "member", created_at: "", updated_at: "", deactivated_at: null });
  store.setMe({ ...store.users.get("u-me")!, docs_editor_mode: "markdown" } as unknown as UserMe);
  const notices: string[] = [];
  const controller = {
    store,
    api: options.api ?? null,
    engine: options.hub ? { wiki: options.hub, ...options.engine } : null,
    isGuest: options.isGuest ?? false,
    isAdmin: false,
    accountKey: "test",
    setError: vi.fn(),
    setNotice: (text: string) => notices.push(text),
    copyPageLink: vi.fn(async () => {}),
    requestOpenPage: vi.fn(),
    attachmentMeta: async () => null,
    copyMessageText: async () => {},
  } as unknown as AppController;
  return { controller, store, notices };
}

describe("who is on a page (wikiPresence.ts)", () => {
  it("sends a page's strongest state at once, again only every 20 s, and `left` when the last screen lets go", () => {
    const sender = new WikiPresenceSender();
    expect(sender.hold("p", "a", "viewing", 0)).toEqual({ type: "wiki_presence", page_id: "p", state: "viewing" });
    // A second screen viewing the same page: nothing new.
    expect(sender.hold("p", "b", "viewing", 10)).toBeNull();
    // One edits: editing at once; the other stopping editing goes back to viewing at once.
    expect(sender.hold("p", "b", "editing", 20)?.state).toBe("editing");
    expect(sender.due(1000)).toEqual([]);
    // M228: an editing frame says where my caret is (null: not said yet).
    expect(sender.due(20 + WIKI_PRESENCE_REFRESH_MS)).toEqual([{ type: "wiki_presence", page_id: "p", state: "editing", caret: null }]);
    expect(sender.hold("p", "b", null, 30_000)?.state).toBe("viewing");
    expect(sender.hold("p", "a", null, 30_001)).toEqual({ type: "wiki_presence", page_id: "p", state: "left" });
    expect(sender.holding).toBe(false);
    // Nothing went out: no leave either.
    const quiet = new WikiPresenceSender();
    quiet.hold("q", "a", "viewing", 0);
    quiet.reset();
    expect(quiet.due(1)).toEqual([{ type: "wiki_presence", page_id: "q", state: "viewing" }]); // a new connection: again
  });

  it("shows each person until 45 s pass without a refresh or they leave; editors first", () => {
    const people = new PagePeople();
    expect(people.note("p", "u1", "viewing", 0)).toBe(true);
    expect(people.note("p", "u2", "editing", 10)).toBe(true);
    expect(people.note("p", "u1", "viewing", 20)).toBe(false); // a refresh changes nothing shown
    expect(people.of("p", 30).map((p) => [p.userId, p.state])).toEqual([["u2", "editing"], ["u1", "viewing"]]);
    expect(people.of("p", 10 + WIKI_PRESENCE_TTL_MS).map((p) => p.userId)).toEqual(["u1"]);
    expect(people.note("p", "u1", "left", 40)).toBe(true);
    expect(people.of("p", 41).map((p) => p.userId)).toEqual(["u2"]);
    expect(people.nextExpiry("p", 41)).toBe(10 + WIKI_PRESENCE_TTL_MS);
  });
});

describe("「移動先」 (wikiTree.ts)", () => {
  const [root, page, child, other, viewOnly, db] = [uid(701), uid(702), uid(703), uid(704), uid(705), uid(706)];
  const pages = map(
    item(root, { title: "研究室" }),
    item(page, { parent_id: root, title: "議事録" }),
    item(child, { parent_id: page, title: "第1回" }),
    item(other, { title: "研究室の備品" }),
    item(viewOnly, { title: "閲覧だけ", my_level: "view" }),
    item(db, { title: "研究室の本", kind: "database" }),
  );

  it("offers pages I can edit, never the page itself, below it, where it is now, a database or a read-only page", () => {
    expect(moveTargets(pages, page, "").map((c) => c.page.id)).toEqual([other]);
    // The words match the title or the titles above; the title's own first.
    expect(moveTargets(pages, child, "研究室").map((c) => c.page.id)).toEqual([root, other]);
    expect(moveTargets(pages, child, "研究室 議事").map((c) => c.page.id)).toEqual([]);
    const deep = moveTargets(pages, other, "第1");
    expect(deep.map((c) => [c.page.id, c.path])).toEqual([[child, ["研究室", "議事録"]]]);
  });

  it("puts it at the end of the new parent's pages", () => {
    expect(endOf(pages, other, root)).toEqual({ parent_id: root, after_id: page });
    expect(endOf(pages, other, child)).toEqual({ parent_id: child });
  });
});

describe("the cover's helpers (PageCover.tsx)", () => {
  it("the body's images once each, and a drag turned into the picture's position", () => {
    const a = "0192f3a4-0000-7000-8000-000000000001";
    const b = "0192f3a4-0000-7000-8000-000000000002";
    expect(bodyImageIds(`![x](attachment:${a})\n[file](attachment:${b})\n![y](attachment:${a.toUpperCase()})\n![z](attachment:${b})`)).toEqual([a, b]);
    expect(dragOffset(50, 0, 200)).toBe(50);
    expect(dragOffset(50, 100, 200)).toBe(0); // dragged down: the top shows
    expect(dragOffset(50, -400, 200)).toBe(100);
    expect(dragOffset(30, 50, 0)).toBe(30); // nothing hidden: nothing moves
  });
});

describe("「お気に入り」 in the hub", () => {
  it("read on demand, read again after wiki.favorites.updated, dropped at once when the feed removes the page", async () => {
    const api = new FavoriteWiki();
    const [a, b] = [uid(801), uid(802)];
    api.add(item(a, { title: "A" }));
    api.add(item(b, { title: "B" }));
    api.favoriteIds = [b, a];
    const hub = new WikiHub({ api, store: new Store(), options: { feedDelayMs: 5 } });
    hub.applyBootstrap({ change_seq: 1 });
    await hub.loadFavorites();
    expect(hub.favoritePages().map((p) => p.title)).toEqual(["B", "A"]);
    expect(hub.isFavorite(a)).toBe(true);
    api.favoriteIds = [a];
    hub.applyEvent("wiki.favorites.updated", { page_id: b, favorite: false });
    await settle(20);
    expect(hub.favoritePages().map((p) => p.title)).toEqual(["A"]);
    hub.applyFeed({ pages: [], removed: [a], cursor: 2 });
    expect(hub.favoritePages()).toEqual([]);
  });

  it("wiki.page.updated brings the lock and the look to the tree's page (a newer version never keeps an old lock)", async () => {
    const api = new FakeWiki();
    const a = uid(811);
    api.add(item(a, { title: "A" }));
    const hub = new WikiHub({ api, store: new Store(), options: {} });
    hub.applyBootstrap({ change_seq: 1 });
    await settle();
    const { my_level: _l, private: _p, ...meta } = item(a, { version: 2, locked: true, locked_by: "u-me", font: "serif", full_width: true });
    hub.applyEvent("wiki.page.updated", { page: meta, change: "meta" });
    expect(hub.page(a)).toMatchObject({ version: 2, locked: true, font: "serif", full_width: true });
  });
});

describe("a locked page", () => {
  async function openLocked(level: "edit" | "full") {
    const api = new FakeWiki();
    const pageId = uid(901);
    api.add(item(pageId, { title: "マニュアル", my_level: level, locked: true, locked_by: "u-2", locked_at: "2026-12-01T00:00:00Z" }), "本文");
    const hub = new WikiHub({ api, store: new Store(), options: { debounceMs: 10, feedDelayMs: 5, resolveDelayMs: 5 } });
    hub.applyBootstrap({ change_seq: 1 });
    const updateWikiPage = vi.fn(async (_id: string, patch: Record<string, unknown>): Promise<PageOut> => ({ ...api.pages.get(pageId)!, ...patch, version: 9, body: "本文", breadcrumbs: [], children: [] }) as PageOut);
    const setPagePresence = vi.fn();
    const { controller } = fakeController({ hub, api: { wikiBacklinks: async () => [], updateWikiPage }, engine: { setPagePresence } });
    render(<DocPage controller={controller} pageId={pageId} onOpenPage={() => {}} onShare={() => {}} onTrash={() => {}} onAddChild={() => {}} />);
    await settle(60);
    return { pageId, updateWikiPage, setPagePresence };
  }

  it("never opens its editor, says who locked it, and offers 「ロックを解除」 to full access", async () => {
    const { pageId, updateWikiPage, setPagePresence } = await openLocked("full");
    expect(screen.queryByRole("tab", { name: "編集" })).toBeNull();
    expect(screen.queryByRole("textbox", { name: "ページの題名" })).toBeNull();
    const banner = document.querySelector("[data-lock-banner]") as HTMLElement;
    expect(banner.textContent).toContain("花子");
    expect(document.querySelector("[data-page-locked]")).toBeTruthy();
    // This device says it is viewing the page (the server relays it to those who can read it).
    expect(setPagePresence).toHaveBeenCalledWith(pageId, expect.any(String), "viewing");
    fireEvent.click(within(banner).getByRole("button", { name: /ロックを解除/ }));
    await settle();
    expect(updateWikiPage).toHaveBeenCalledWith(pageId, { locked: false });
  });

  it("an editor without full access sees the lock but cannot unlock it", async () => {
    await openLocked("edit");
    const banner = document.querySelector("[data-lock-banner]") as HTMLElement;
    expect(within(banner).queryByRole("button")).toBeNull();
    expect(banner.textContent).toContain("フルアクセス");
    expect(screen.queryByRole("tab", { name: "編集" })).toBeNull();
  });
});

describe("the tree", () => {
  async function tree(extra: Partial<PageItem> = {}, favorites: string[] = []) {
    const api = new FavoriteWiki();
    const [a, b] = [uid(951), uid(952)];
    api.add(item(a, { title: "マニュアル", ...extra }));
    api.add(item(b, { title: "備品" }));
    api.favoriteIds = favorites.length ? favorites : [];
    const hub = new WikiHub({ api, store: new Store(), options: {} });
    hub.applyBootstrap({ change_seq: 1 });
    await settle();
    const updateWikiPage = vi.fn(async (id: string, patch: Record<string, unknown>): Promise<PageOut> => ({ ...api.pages.get(id)!, ...patch, version: 5, body: "", breadcrumbs: [], children: [] }) as PageOut);
    const favoriteWikiPage = vi.fn(async (): Promise<WikiFavoritesOut> => ({ pages: [] }));
    const { controller } = fakeController({ hub, api: { updateWikiPage, favoriteWikiPage } });
    const onOpen = vi.fn();
    render(<DocsTree controller={controller} selectedId={null} onOpen={onOpen} onCreate={() => {}} onMove={() => {}} onTrash={() => {}} onOpenTrash={() => {}} />);
    await settle();
    return { a, b, updateWikiPage, favoriteWikiPage, onOpen };
  }

  it("renames in place: double-click, Enter keeps it (not while converting), Esc goes back", async () => {
    const { a, updateWikiPage } = await tree();
    const row = () => document.querySelector(`[data-page-row="${a}"]`) as HTMLElement;
    fireEvent.doubleClick(within(row()).getByText("マニュアル"));
    let input = row().querySelector("[data-inline-rename]") as HTMLInputElement;
    expect(document.activeElement).toBe(input);
    fireEvent.change(input, { target: { value: "研究室マニュアル" } });
    fireEvent.keyDown(input, { key: "Enter", isComposing: true }); // the IME's own Enter
    expect(updateWikiPage).not.toHaveBeenCalled();
    fireEvent.keyDown(input, { key: "Enter" });
    await settle();
    expect(updateWikiPage).toHaveBeenCalledWith(a, { title: "研究室マニュアル" });
    // F2 on the row; Esc leaves the title as it was.
    fireEvent.keyDown(within(row()).getAllByRole("button")[1]!, { key: "F2" });
    input = row().querySelector("[data-inline-rename]") as HTMLInputElement;
    fireEvent.change(input, { target: { value: "消える" } });
    fireEvent.keyDown(input, { key: "Escape" });
    await settle();
    expect(updateWikiPage).toHaveBeenCalledTimes(1);
    expect(row().querySelector("[data-inline-rename]")).toBeNull();
  });

  it("a locked page or a read-only one is not renamed in place", async () => {
    const { a } = await tree({ locked: true });
    const row = document.querySelector(`[data-page-row="${a}"]`) as HTMLElement;
    fireEvent.doubleClick(within(row).getByText("マニュアル"));
    expect(row.querySelector("[data-inline-rename]")).toBeNull();
    expect((row.firstElementChild as HTMLElement).draggable).toBe(false);
  });

  it("「お気に入り」 sits above 共有 with my starred pages in my order; a click opens one", async () => {
    const api = await tree({}, []);
    expect(document.querySelector("[data-favorites]")).toBeNull();
    cleanup();
    const { a, b, onOpen } = await tree({}, [uid(952), uid(951)]);
    const section = screen.getByRole("region", { name: "お気に入り" });
    expect([...section.querySelectorAll("[data-favorite-row]")].map((li) => li.getAttribute("data-favorite-row"))).toEqual([b, a]);
    fireEvent.click(within(section).getByText("マニュアル"));
    expect(onOpen).toHaveBeenCalledWith(a);
    expect(api.favoriteWikiPage).not.toHaveBeenCalled();
  });
});

describe("the 「移動先」 dialog", () => {
  it("lists where it can go (with the titles above), 最上位 for a page below another, and hands the place over", async () => {
    const api = new FakeWiki();
    const [root, page, other, viewOnly] = [uid(981), uid(982), uid(983), uid(984)];
    api.add(item(root, { title: "研究室" }));
    api.add(item(page, { parent_id: root, title: "議事録" }));
    api.add(item(other, { parent_id: root, title: "備品" }));
    api.add(item(viewOnly, { title: "閲覧だけ", my_level: "view" }));
    const hub = new WikiHub({ api, store: new Store(), options: {} });
    hub.applyBootstrap({ change_seq: 1 });
    await settle();
    const { controller } = fakeController({ hub });
    const onPick = vi.fn();
    render(<MoveToDialog controller={controller} page={{ id: page, title: "議事録", icon: null }} onPick={onPick} onClose={() => {}} />);
    const options = () => [...document.querySelectorAll("[data-move-to]")].map((el) => el.getAttribute("data-move-to"));
    expect(options()).toEqual(["top", other]);
    const search = screen.getByRole("textbox", { name: "移動先のページを検索" });
    fireEvent.change(search, { target: { value: "備" } });
    expect(options()).toEqual([other]);
    expect(screen.getByText("研究室")).toBeTruthy(); // the path under the title
    fireEvent.keyDown(search, { key: "Enter" });
    expect(onPick).toHaveBeenCalledWith({ parent_id: other });
  });
});
