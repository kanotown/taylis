// @vitest-environment jsdom
import { useState } from "react";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { MessageOut, SearchOut } from "../src/api/types";
import type { AppController } from "../src/state/app";
import { Store } from "../src/sync/store";
import { LiveMessageRow } from "../src/ui/LiveSearch";
import { JumpView } from "../src/ui/JumpView";
import { popoverNudge, SearchBar } from "../src/ui/SearchBar";
import { SearchView, type SearchSnapshot } from "../src/ui/SearchView";
import { EMPTY_SEARCH, pushRecent, readRecent, type SearchParams } from "../src/ui/search";
import { FakeServer } from "./fakeServer";

afterEach(() => { cleanup(); vi.restoreAllMocks(); });
beforeEach(() => localStorage.clear());

function world() {
  const server = new FakeServer();
  const me = server.addUser("alice");
  const tanaka = server.addUser("tanaka");
  const general = server.createChannel("general", me.id);
  const design = server.createChannel("design", me.id);
  server.join(general.id, tanaka.id);
  const store = new Store();
  for (const user of [me, tanaka]) store.upsertUser(user);
  store.upsertChannel(general, { isMember: true });
  store.upsertChannel(design, { isMember: true });
  const hit = (body: string, extra: Partial<MessageOut> = {}): MessageOut => ({ ...server.post(general.id, tanaka.id, body).message, ...extra });
  const search = vi.fn(async (): Promise<SearchOut> => ({
    hits: [{ message: hit("設計レビューの資料です"), score: 2 }, { message: hit("設計の続き", { parent_id: "p1" }), score: 1 }],
    keywords: ["設計"],
    filters: { text: "設計", has: [], is_thread: false, is_times: false, exclude_archived: false, unresolved: ["from:@nobody"] },
    limit: 30,
    offset: 0,
    has_more: false,
    total: 2,
    total_capped: false,
  }));
  const controller = { store, api: { search, listFiles: vi.fn() }, setError: vi.fn() } as unknown as AppController;
  return { server, me, tanaka, general, design, store, controller, search };
}

describe("search box", () => {
  it("suggests people and conversations while typing and runs the highlighted row", () => {
    const w = world();
    const onSearch = vi.fn();
    render(<SearchBar controller={w.controller} current={null} open onOpenChange={() => {}} onSearch={onSearch} recent={[]} onRecentChange={() => {}} recentKey="k" placeholder="ChikuwaChat を検索" />);
    const box = screen.getByLabelText("検索語");
    fireEvent.change(box, { target: { value: "tana" } });
    expect(screen.getByText("人（この人の投稿）")).toBeTruthy();
    const options = screen.getAllByRole("option").map((o) => o.textContent ?? "");
    expect(options).toHaveLength(2);
    expect(options[0]).toContain("@tanaka");
    expect(options[1]).toBe("「tana」のすべての結果を見る");
    fireEvent.keyDown(box, { key: "ArrowDown" });
    fireEvent.keyDown(box, { key: "Enter" });
    expect(onSearch).toHaveBeenCalledWith({ ...EMPTY_SEARCH, fromUserId: w.tanaka.id, sort: "newest" });

    fireEvent.change(box, { target: { value: "設計" } });
    fireEvent.keyDown(box, { key: "Enter" });
    expect(onSearch).toHaveBeenLastCalledWith({ ...EMPTY_SEARCH, q: "設計" });
  });

  it("shows recent searches and quick filters when empty", () => {
    const w = world();
    const onSearch = vi.fn();
    const recent: SearchParams[] = [{ ...EMPTY_SEARCH, q: "議事録", channelId: w.design.id }];
    render(<SearchBar controller={w.controller} current={null} open onOpenChange={() => {}} onSearch={onSearch} recent={recent} onRecentChange={() => {}} recentKey="k" placeholder="" />);
    expect(screen.getByText("議事録 · #design")).toBeTruthy();
    fireEvent.keyDown(screen.getByLabelText("検索語"), { key: "Enter" });
    expect(onSearch).not.toHaveBeenCalled(); // nothing highlighted in an empty box
    fireEvent.keyDown(screen.getByLabelText("検索語"), { key: "ArrowDown" });
    fireEvent.keyDown(screen.getByLabelText("検索語"), { key: "Enter" });
    expect(onSearch).toHaveBeenCalledWith(recent[0]);
    fireEvent.click(screen.getByText("スレッド内のメッセージ"));
    expect(onSearch).toHaveBeenCalledWith({ ...EMPTY_SEARCH, isThread: true, sort: "newest" });
  });
});

describe("recent searches can be removed", () => {
  function Box({ controller, onSearch }: { controller: AppController; onSearch: (p: SearchParams) => void }) {
    const [recent, setRecent] = useState(() => readRecent("k"));
    return <SearchBar controller={controller} current={null} open onOpenChange={() => {}} onSearch={onSearch} recent={recent} onRecentChange={setRecent} recentKey="k" placeholder="" />;
  }
  const words = () => screen.queryAllByRole("option").map((o) => o.textContent ?? "").filter((t) => ["議事録", "設計", "予算"].includes(t));

  it("one with its ×, one with Delete on the highlighted row, all with 「履歴を消去」", () => {
    const w = world();
    const onSearch = vi.fn();
    for (const q of ["予算", "設計", "議事録"]) pushRecent("k", { ...EMPTY_SEARCH, q });
    render(<Box controller={w.controller} onSearch={onSearch} />);
    const box = screen.getByLabelText("検索語");
    expect(words()).toEqual(["議事録", "設計", "予算"]);

    fireEvent.click(screen.getAllByRole("button", { name: "履歴から消す" })[1]!);
    expect(words()).toEqual(["議事録", "予算"]);
    expect(readRecent("k").map((p) => p.q)).toEqual(["議事録", "予算"]);
    expect(onSearch).not.toHaveBeenCalled();

    fireEvent.keyDown(box, { key: "Backspace" }); // nothing highlighted: nothing goes
    expect(words()).toHaveLength(2);
    fireEvent.keyDown(box, { key: "ArrowDown" });
    fireEvent.keyDown(box, { key: "Delete" });
    expect(readRecent("k").map((p) => p.q)).toEqual(["予算"]);
    // The highlight moves to the next recent search: Enter runs it.
    fireEvent.keyDown(box, { key: "Enter" });
    expect(onSearch).toHaveBeenCalledWith({ ...EMPTY_SEARCH, q: "予算" });

    pushRecent("k", { ...EMPTY_SEARCH, q: "設計" });
    cleanup();
    render(<Box controller={w.controller} onSearch={onSearch} />);
    fireEvent.change(screen.getByLabelText("検索語"), { target: { value: "設" } });
    expect(screen.queryByRole("button", { name: "履歴を消去" })).toBeNull(); // only on the empty box
    fireEvent.change(screen.getByLabelText("検索語"), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "履歴を消去" }));
    expect(words()).toEqual([]);
    expect(readRecent("k")).toEqual([]);
    expect(screen.queryByText("最近の検索")).toBeNull();
  });

  it("on the phone's 「移動・検索」 too", () => {
    const w = world();
    const recent: SearchParams[] = [{ ...EMPTY_SEARCH, q: "議事録" }, { ...EMPTY_SEARCH, q: "設計" }];
    const onRemove = vi.fn();
    const onClear = vi.fn();
    const onSearch = vi.fn();
    render(<JumpView controller={w.controller} recentIds={[]} recentSearches={recent} onOpen={() => {}} onOpenPerson={() => {}} onSearch={onSearch} onRemoveRecentSearch={onRemove} onClearRecentSearches={onClear} onClose={() => {}} />);
    const box = screen.getByRole("textbox", { name: "移動・検索" });
    fireEvent.keyDown(box, { key: "Backspace" }); // the first row is Enter's, not picked by ↑ / ↓: kept
    expect(onRemove).not.toHaveBeenCalled();
    fireEvent.keyDown(box, { key: "ArrowDown" });
    fireEvent.keyDown(box, { key: "Delete" });
    expect(onRemove).toHaveBeenCalledWith(recent[1]);
    fireEvent.click(screen.getAllByRole("button", { name: "履歴から消す" })[0]!);
    expect(onRemove).toHaveBeenLastCalledWith(recent[0]);
    fireEvent.click(screen.getByRole("button", { name: "履歴を消去" }));
    expect(onClear).toHaveBeenCalledTimes(1);
    expect(onSearch).not.toHaveBeenCalled();
  });
});

describe("search results", () => {
  it("shows the count, highlights the words, warns about unknown modifiers and edits the filters", async () => {
    const w = world();
    const onChange = vi.fn();
    const onOpen = vi.fn();
    const params = { ...EMPTY_SEARCH, q: "設計" };
    render(<SearchView controller={w.controller} params={params} tab="messages" onTabChange={() => {}} onChange={onChange} onOpen={onOpen} onClose={() => {}} snapshot={{ current: null as SearchSnapshot | null }} />);
    await waitFor(() => expect(screen.getByText("2 件")).toBeTruthy());
    expect(w.search).toHaveBeenCalledWith(expect.objectContaining({ q: "設計", sort: "relevance", limit: 30, offset: 0 }));
    expect(screen.getAllByText("設計", { selector: "mark" })).toHaveLength(2);
    expect(screen.getByText("スレッドの返信")).toBeTruthy();
    expect(screen.getByText(/見つからない条件があります.*from:@nobody/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /スレッド内/ }));
    expect(onChange).toHaveBeenCalledWith({ ...params, isThread: true });
    fireEvent.click(screen.getAllByRole("button").find((b) => b.textContent?.includes("設計レビューの資料です"))!);
    expect(onOpen).toHaveBeenCalledWith(expect.objectContaining({ body: "設計レビューの資料です" }));
  });

  it("tags hits in public channels I have not joined and in archived ones, opens them as previews, and leaves archives out with the chip", async () => {
    const w = world();
    // A Slack-imported archive: public, archived, nobody a member, so not in my store.
    const imported = { ...w.server.createChannel("old-project", w.tanaka.id), archived: true };
    const lounge = w.server.createChannel("lounge", w.tanaka.id);
    w.store.upsertChannel({ ...w.design, archived: true }, { isMember: true });
    const inArchive = w.server.post(imported.id, w.tanaka.id, "設計の議事録 old").message;
    const inLounge = w.server.post(lounge.id, w.tanaka.id, "設計の議事録 lounge").message;
    const inDesign = w.server.post(w.design.id, w.me.id, "設計の議事録 design").message;
    w.search.mockResolvedValue({
      hits: [inArchive, inLounge, inDesign].map((message) => ({ message, score: 1 })),
      keywords: ["設計"],
      filters: { text: "設計", has: [], is_thread: false, is_times: false, exclude_archived: false, unresolved: [] },
      limit: 30,
      offset: 0,
      has_more: false,
      total: 3,
      total_capped: false,
      channels: [{ ...imported, membership: null }, { ...lounge, membership: null }],
    });
    const onChange = vi.fn();
    const onOpen = vi.fn();
    const params = { ...EMPTY_SEARCH, q: "設計" };
    render(<SearchView controller={w.controller} params={params} tab="messages" onTabChange={() => {}} onChange={onChange} onOpen={onOpen} onClose={() => {}} snapshot={{ current: null as SearchSnapshot | null }} />);
    await waitFor(() => expect(screen.getByText("3 件")).toBeTruthy());
    expect(w.search).toHaveBeenCalledWith(expect.objectContaining({ exclude_archived: false }));
    const row = (text: string) => screen.getAllByRole("button").find((b) => b.textContent?.includes(text))!;
    expect(row("議事録 old").textContent).toContain("old-project");
    expect(row("議事録 old").textContent).toContain("未参加・アーカイブ済み");
    expect(row("議事録 lounge").textContent).toContain("未参加");
    expect(row("議事録 lounge").textContent).not.toContain("アーカイブ済み");
    expect(row("議事録 design").textContent).toContain("アーカイブ済み");
    expect(row("議事録 design").textContent).not.toContain("未参加");
    // Opening the archive's hit: the store learns of it as a channel I am not in, so it opens as its preview.
    fireEvent.click(row("議事録 old"));
    expect(onOpen).toHaveBeenCalledWith(expect.objectContaining({ id: inArchive.id }));
    expect(w.store.getChannel(imported.id)).toMatchObject({ isMember: false, archived: true });
    // The chip leaves archived channels out.
    const chip = screen.getByRole("button", { name: /アーカイブを除く/ });
    expect(chip.getAttribute("aria-pressed")).toBe("false");
    fireEvent.click(chip);
    expect(onChange).toHaveBeenCalledWith({ ...params, excludeArchived: true });
    cleanup();
    render(<SearchView controller={w.controller} params={{ ...params, excludeArchived: true }} tab="messages" onTabChange={() => {}} onChange={onChange} onOpen={onOpen} onClose={() => {}} snapshot={{ current: null as SearchSnapshot | null }} />);
    await waitFor(() => expect(w.search).toHaveBeenLastCalledWith(expect.objectContaining({ exclude_archived: true })));
    expect(screen.getByRole("button", { name: /アーカイブを除く/ }).getAttribute("aria-pressed")).toBe("true");
    cleanup();
    // The search box's live rows carry the same tags.
    const live = render(<LiveMessageRow controller={w.controller} message={inLounge} keywords={["設計"]} other={{ ...lounge, membership: null }} />);
    expect(live.container.textContent).toContain("未参加");
  });

  it("offers to drop the filters when nothing matches, and reuses kept results", async () => {
    const w = world();
    w.search.mockResolvedValueOnce({ hits: [], keywords: [], filters: { text: "", has: ["poll"], is_thread: false, is_times: false, exclude_archived: false, unresolved: [] }, limit: 30, offset: 0, has_more: false, total: 0, total_capped: false });
    const onChange = vi.fn();
    const params: SearchParams = { ...EMPTY_SEARCH, q: "予算", has: ["poll"] };
    const snapshot = { current: null as SearchSnapshot | null };
    const view = render(<SearchView controller={w.controller} params={params} tab="messages" onTabChange={() => {}} onChange={onChange} onOpen={() => {}} onClose={() => {}} snapshot={snapshot} />);
    await waitFor(() => expect(screen.getByText("見つかりませんでした")).toBeTruthy());
    fireEvent.click(screen.getByText("条件をクリアして検索"));
    expect(onChange).toHaveBeenCalledWith({ ...EMPTY_SEARCH, q: "予算" });
    view.unmount();
    await act(async () => {
      render(<SearchView controller={w.controller} params={params} tab="messages" onTabChange={() => {}} onChange={onChange} onOpen={() => {}} onClose={() => {}} snapshot={snapshot} />);
    });
    expect(w.search).toHaveBeenCalledTimes(1); // 「検索結果に戻る」 shows the kept page
  });
});

describe("the open search box in a narrow window (popoverNudge)", () => {
  it("stays centred on the bar when it fits", () => {
    expect(popoverNudge({ left: 400, width: 640 }, 1440)).toBe(0);
  });

  it("moves left so its right edge keeps 8 px from the window's edge", () => {
    // 900 px window, the bar right of a 312 px sidebar: centred, the 680 px box would end at 913 px.
    const bar = { left: 324, width: 498 };
    const nudge = popoverNudge(bar, 900);
    const left = bar.left + bar.width / 2 - 680 / 2 + nudge;
    expect(left + 680).toBe(892);
    expect(nudge).toBeLessThan(0);
  });

  it("never starts left of the window's 8 px margin", () => {
    const nudge = popoverNudge({ left: 0, width: 200 }, 1000);
    expect(0 + 100 - 680 / 2 + nudge).toBe(8);
  });

  it("does nothing at phone width, where the box takes the whole screen", () => {
    expect(popoverNudge({ left: 300, width: 400 }, 700)).toBe(0);
    expect(popoverNudge(null, 1200)).toBe(0);
  });
});
