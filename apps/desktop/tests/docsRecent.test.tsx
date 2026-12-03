// @vitest-environment jsdom
/**
 * M224 「⌘K・最近・ページの情報と記録」 (WIKI.md §34.3-6): the pages ⌘K finds (the jump-match rule over the tree here, the
 * path), the counts of the text as it shows, 「最近」 in the hub (read, a page opened here first at once, dropped with
 * the feed and a 404), the sidebar's 「最近」 (5, 「もっと見る」, folded), ⌘K's 「ドキュメント」 / 「最近のページ」 and
 * ⋯ 「ページの情報」 (counts, authors, the record and its next page).
 */
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "../src/api/errors";
import type { PageActivityItem, PageActivityPage, PageInfoOut, PageItem, RecentPage, UserMe, WikiRecentOut } from "../src/api/types";
import type { AppController } from "../src/state/app";
import { Store } from "../src/sync/store";
import { WikiHub } from "../src/sync/wiki";
import { COMPACT_QUERY } from "../src/ui/compact";
import { jumpPages, pagePath, readingText, textCounts } from "../src/ui/docsInfo";
import { activityText, PageInfoDialog } from "../src/ui/DocsPageInfo";
import { DocsTree } from "../src/ui/DocsTree";
import { QuickSwitcher } from "../src/ui/QuickSwitcher";
import { FakeWiki, item, uid } from "./wikiFixtures";

beforeEach(() => {
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: query === COMPACT_QUERY ? false : false, addEventListener: () => {}, removeEventListener: () => {} }));
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  Element.prototype.scrollIntoView ??= () => {};
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
});

const HANAKO = "00000000-0000-7000-8000-0000000000aa";
const settle = (ms = 30) => act(async () => { await new Promise((resolve) => setTimeout(resolve, ms)); });
const map = (...pages: PageItem[]) => new Map(pages.map((p) => [p.id, p]));

class RecentWiki extends FakeWiki {
  /** What GET /wiki/recent answers: ids and when (the newest first). */
  visits: Array<[string, string]> = [];
  async wikiRecent(limit: number): Promise<WikiRecentOut> {
    this.calls.push(`recent ${limit}`);
    return { pages: this.visits.filter(([id]) => this.pages.has(id)).map(([id, at]) => ({ ...this.pages.get(id)!, visited_at: at })) };
  }
}

function fakeController(hub: WikiHub | null, api: Record<string, unknown> = {}) {
  const store = new Store();
  store.upsertUser({ id: "u-me", username: "me", display_name: "わたし", role: "member", created_at: "", updated_at: "", deactivated_at: null });
  store.upsertUser({ id: "u-2", username: "hanako", display_name: "花子", role: "member", created_at: "", updated_at: "", deactivated_at: null });
  store.setMe({ ...store.users.get("u-me")!, docs_editor_mode: "markdown" } as unknown as UserMe);
  return {
    store,
    me: store.me,
    api,
    engine: hub ? { wiki: hub } : null,
    isGuest: false,
    isAdmin: false,
    accountKey: "test",
    setError: vi.fn(),
    setNotice: vi.fn(),
    copyPageLink: vi.fn(async () => {}),
    attachmentMeta: async () => null,
  } as unknown as AppController;
}

describe("⌘K's pages and the counts (docsInfo.ts)", () => {
  const lab = item(uid(101), { title: "研究室" });
  const howto = item(uid(102), { title: "手順", parent_id: lab.id });
  const deep = item(uid(103), { title: "実験の手順", parent_id: howto.id });
  const english = item(uid(104), { title: "Setup guide" });
  const untitled = item(uid(105), { title: "" });
  const row = item(uid(106), { title: "手順の行", kind: "row" });
  const template = item(uid(107), { title: "手順テンプレート", is_template: true });
  const pages = map(lab, howto, deep, english, untitled, row, template);

  it("finds pages by the jump-match rule (starts, a word, contains), never a row or a template, with the path", () => {
    expect(jumpPages("手順", pages, "無題").map((hit) => [hit.page.title, hit.path])).toEqual([
      ["手順", "研究室"],
      ["実験の手順", "研究室 / 手順"],
    ]);
    expect(jumpPages("guide", pages, "無題").map((hit) => hit.page.title)).toEqual(["Setup guide"]);
    expect(jumpPages("ＳＥＴ", pages, "無題").map((hit) => hit.page.title)).toEqual(["Setup guide"]);
    // An untitled page goes by 「無題」, as it shows.
    expect(jumpPages("無題", pages, "無題").map((hit) => hit.page.id)).toEqual([untitled.id]);
    expect(jumpPages("  ", pages, "無題")).toEqual([]);
    expect(pagePath(pages, lab.id, "無題")).toBe("");
  });

  it("offers at most 8", () => {
    const many = map(...Array.from({ length: 12 }, (_, n) => item(uid(200 + n), { title: `議事録 ${n}` })));
    expect(jumpPages("議事録", many, "無題")).toHaveLength(8);
  });

  it("counts the text as it shows: no task markers, container lines, colour words, highlight signs or Markdown", () => {
    const body = [
      "# 見出し",
      "- [ ] やること",
      "::: callout 💡 tone=blue",
      "==大事== な **点**",
      ":::",
      "::: toggle ## 詳細",
      "[[toc]]",
      `<@${HANAKO}> さん、[リンク](https://example.com)`,
      ":::",
    ].join("\n");
    const text = readingText(body, (id) => (id === HANAKO ? "花子" : null));
    expect(text).not.toMatch(/:::|tone=|==|\*\*|\[\[toc\]\]|\[ \]|#/);
    expect(text).toContain("💡");
    expect(text).toContain("詳細");
    expect(text).toContain("@花子");
    expect(text).toContain("リンク");
    expect(text).not.toContain("example.com");
    expect(textCounts("ab c\n日本語")).toEqual({ chars: 6, words: expect.any(Number) });
    expect(textCounts("hello world").words).toBe(2);
    expect(textCounts("").chars).toBe(0);
  });
});

describe("「最近」 in the hub", () => {
  async function hubWith() {
    const api = new RecentWiki();
    const [a, b, c] = [uid(301), uid(302), uid(303)];
    api.add(item(a, { title: "A" }), "a");
    api.add(item(b, { title: "B" }), "b");
    api.add(item(c, { title: "C" }), "c");
    api.visits = [[b, "2026-01-04T10:00:00.000000Z"], [a, "2026-01-04T09:00:00Z"]];
    const hub = new WikiHub({ api, store: new Store(), options: { feedDelayMs: 5, debounceMs: 10 } });
    hub.applyBootstrap({ change_seq: 1 });
    await settle();
    return { api, hub, a, b, c };
  }

  it("read on demand, the newest first; a page opened here goes first at once", async () => {
    const { api, hub, a, b, c } = await hubWith();
    expect(hub.recentPages()).toEqual([]);
    await hub.loadRecent();
    expect(api.calls).toContain("recent 20");
    expect(hub.recentPages().map((p) => p.id)).toEqual([b, a]);
    // Opening A (a screen holds it): first now, before the server says so.
    const held = hub.hold(a);
    expect(hub.recentPages().map((p) => p.id)).toEqual([a, b]);
    // A page the server has not listed yet joins too.
    const other = hub.hold(c);
    await settle();
    expect(hub.recentPages().map((p) => p.id)).toEqual([c, a, b]);
    expect(hub.recentPages(2)).toHaveLength(2);
    held.release();
    other.release();
  });

  it("leaves with the feed's removal, a 404 when read, and takes a rename; wiki.changed reads it again", async () => {
    const { api, hub, a, b } = await hubWith();
    await hub.loadRecent();
    hub.applyFeed({ pages: [], removed: [b], cursor: 2 });
    expect(hub.recentPages().map((p) => p.id)).toEqual([a]);
    // A row (not in the tree) renamed: the event brings its title.
    const { my_level: _l, private: _p, ...meta } = item(a, { title: "A2", version: 3 });
    hub.applyEvent("wiki.page.updated", { page: meta, change: "meta" });
    expect(hub.recentPages()[0]!.title).toBe("A2");
    // Unshared: reading it answers 404 and it leaves.
    api.pages.delete(a);
    api.wikiPage = async () => { throw new ApiError(404, "page_not_found", "Page not found"); };
    const held = hub.hold(a);
    await settle();
    expect(hub.recentPages().map((p) => p.id)).toEqual([]);
    held.release();
    const before = api.calls.filter((call) => call.startsWith("recent")).length;
    hub.applyEvent("wiki.changed", { seq: 5 });
    await settle(40);
    expect(api.calls.filter((call) => call.startsWith("recent")).length).toBe(before + 1);
  });
});

describe("the sidebar's 「最近」", () => {
  it("5 of them until 「もっと見る」, a click opens one, the heading folds it (remembered)", async () => {
    const api = new RecentWiki();
    const ids = Array.from({ length: 7 }, (_, n) => uid(401 + n));
    ids.forEach((id, n) => api.add(item(id, { title: `P${n}` })));
    api.visits = ids.map((id, n) => [id, `2026-12-04T10:0${9 - n}:00Z`]);
    const hub = new WikiHub({ api, store: new Store(), options: {} });
    hub.applyBootstrap({ change_seq: 1 });
    await settle();
    const onOpen = vi.fn();
    render(<DocsTree controller={fakeController(hub)} selectedId={null} onOpen={onOpen} onCreate={() => {}} onMove={() => {}} onTrash={() => {}} onOpenTrash={() => {}} />);
    await settle();
    const section = document.querySelector("[data-recent]") as HTMLElement;
    const rows = () => [...section.querySelectorAll("[data-recent-row]")].map((li) => li.getAttribute("data-recent-row"));
    expect(rows()).toEqual(ids.slice(0, 5));
    fireEvent.click(within(section).getByRole("button", { name: "もっと見る" }));
    expect(rows()).toEqual(ids);
    fireEvent.click(within(section).getByRole("button", { name: "P2" }));
    expect(onOpen).toHaveBeenCalledWith(ids[2]);
    const heading = within(section).getByRole("button", { name: /最近/, expanded: true });
    fireEvent.click(heading);
    expect(rows()).toEqual([]);
    expect(localStorage.getItem("chikuwa.docs.recentOpen:test")).toBe("0");
  });
});

describe("⌘K's 「ドキュメント」", () => {
  async function switcher(docsFirst = false) {
    const api = new RecentWiki();
    const lab = api.add(item(uid(501), { title: "研究室" }));
    const howto = api.add(item(uid(502), { title: "実験の手順", parent_id: lab.id, icon: "🧪" }));
    api.visits = [[howto.id, "2026-12-04T10:00:00Z"]];
    const hub = new WikiHub({ api, store: new Store(), options: {} });
    hub.applyBootstrap({ change_seq: 1 });
    await settle();
    const onOpenPage = vi.fn();
    render(<QuickSwitcher controller={fakeController(hub)} onOpen={() => {}} onOpenPage={onOpenPage} docsFirst={docsFirst} onClose={() => {}} />);
    await settle();
    return { lab, howto, onOpenPage };
  }

  it("typed: the pages of the tree that match, with where they are; a pick opens it", async () => {
    const { howto, onOpenPage } = await switcher();
    expect(screen.getByRole("combobox").getAttribute("placeholder")).toContain("ページ");
    fireEvent.change(screen.getByRole("combobox"), { target: { value: "手順" } });
    const option = document.querySelector(`[data-switcher-page="${howto.id}"]`) as HTMLElement;
    expect(option.textContent).toContain("実験の手順");
    expect(option.textContent).toContain("研究室");
    expect(screen.getByText("ドキュメント")).toBeTruthy();
    fireEvent.click(option);
    expect(onOpenPage).toHaveBeenCalledWith(howto.id);
  });

  it("empty: my recent pages (in 「ドキュメント」 first)", async () => {
    const { howto } = await switcher(true);
    expect(screen.getByText("最近のページ")).toBeTruthy();
    expect(document.querySelector(`[data-switcher-page="${howto.id}"]`)).toBeTruthy();
  });
});

describe("⋯ 「ページの情報」", () => {
  const info: PageInfoOut = {
    page_id: "p1",
    created_at: "2026-12-01T09:00:00Z",
    created_by: "u-2",
    updated_at: "2026-12-03T09:00:00Z",
    updated_by: "u-me",
    versions: 12,
    backlinks: 3,
    children: 2,
    editors: [{ user_id: "u-me", versions: 9, last_edited_at: "2026-12-03T09:00:00Z" }, { user_id: "u-2", versions: 3, last_edited_at: "2026-12-01T09:00:00Z" }],
    views: { days: 30, viewers: 4, views: 17 },
  };
  const entry = (patch: Partial<PageActivityItem>): PageActivityItem => ({
    kind: "edited", at: "2026-12-03T09:00:00Z", actor_id: "u-me", count: 1, since: null,
    title_before: null, title_after: null, icon_before: null, icon_after: null, from_parent: null, to_parent: null, ...patch,
  });

  it("says each entry: runs of edits, renames, moves out of a page I cannot read", () => {
    const nameOf = (id: string | null | undefined) => (id === "u-2" ? "花子" : "わたし");
    expect(activityText(entry({ kind: "edited", count: 3 }), nameOf)).toBe("わたし が編集（3 版）");
    expect(activityText(entry({ kind: "renamed", actor_id: "u-2", title_before: "案", title_after: "計画" }), nameOf)).toBe("花子 が題名を「案」から「計画」に変更");
    expect(activityText(entry({ kind: "moved", from_parent: { id: null, title: null, icon: null, readable: false }, to_parent: null }), nameOf)).toBe("わたし が「…」から「最上位」へ移動");
    expect(activityText(entry({ kind: "trashed", count: 4 }), nameOf)).toContain("4 ページ");
    expect(activityText(entry({ kind: "access_changed" }), nameOf)).toBe("わたし が共有の設定を変更");
  });

  it("shows the counts, never who read it, the authors and the record, and reads the next page of it", async () => {
    const first: PageActivityPage = { items: [entry({ kind: "edited", count: 2 }), entry({ kind: "renamed", title_before: "A", title_after: "B" })], next_cursor: "c1" };
    const second: PageActivityPage = { items: [entry({ kind: "created", actor_id: "u-2", at: "2026-12-01T09:00:00Z" })], next_cursor: null };
    const wikiPageInfo = vi.fn(async () => info);
    const wikiPageActivity = vi.fn(async (_id: string, cursor: string | null = null) => (cursor ? second : first));
    const controller = fakeController(null, { wikiPageInfo, wikiPageActivity });
    render(<PageInfoDialog controller={controller} pageId="p1" title="計画" body={"# 計画\n- [x] 準備 <@u-2>"} onClose={() => {}} />);
    await settle();
    const stat = (name: string) => (document.querySelector(`[data-info-stat="${name}"]`) as HTMLElement).textContent;
    expect(stat("versions")).toContain("12");
    expect(stat("backlinks")).toContain("3");
    expect(stat("children")).toContain("2");
    expect(stat("views")).toContain("4 人・17 回");
    expect(Number(stat("chars")!.replace(/\D/g, ""))).toBeGreaterThan(0);
    expect(document.body.textContent).toContain("誰が読んだかは表示しません");
    const editors = document.querySelector("[data-page-editors]") as HTMLElement;
    expect(editors.textContent).toContain("わたし");
    expect(editors.textContent).toContain("9 版");
    const kinds = () => [...document.querySelectorAll("[data-activity-kind]")].map((li) => li.getAttribute("data-activity-kind"));
    expect(kinds()).toEqual(["edited", "renamed"]);
    fireEvent.click(screen.getByRole("button", { name: "さらに表示" }));
    await settle();
    expect(wikiPageActivity).toHaveBeenLastCalledWith("p1", "c1");
    expect(kinds()).toEqual(["edited", "renamed", "created"]);
    expect(screen.queryByRole("button", { name: "さらに表示" })).toBeNull();
  });
});

// RecentPage is the tree's PageItem with when I opened it.
const _shape: RecentPage = { ...item("x"), visited_at: "" };
void _shape;
