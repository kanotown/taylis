// @vitest-environment jsdom
/**
 * M226 「コメント」 (WIKI.md §34.11) on a Docs page, Desktop / Web: 💬 in the bar (the open threads, the unread dot) and
 * the panel (open / resolved, quotes, 「元の文は変わりました」, replies, 解決 / 再開 for editors and starters, 編集 / 削除 for
 * the author), 「コメントを追加」 over the title (the whole page), a selection's floating 「コメント」 in the reading view
 * (the lines it sends), the threads read again on wiki.comments.changed, a notification's thread opened, the read
 * position moved when the panel opens, a server without comments, and the activity's page_comment.
 */
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { UserMe, WikiCommentCreate, WikiCommentsOut, WikiCommentThread } from "../src/api/types";
import { ApiError } from "../src/api/errors";
import type { AppController } from "../src/state/app";
import { Store } from "../src/sync/store";
import { WikiHub } from "../src/sync/wiki";
import { activityHeadline } from "../src/ui/activity";
import { COMPACT_QUERY } from "../src/ui/compact";
import { DocPage } from "../src/ui/DocPage";
import { FakeWiki, item, uid } from "./wikiFixtures";

beforeEach(() => {
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: query === COMPACT_QUERY ? false : false, addEventListener: () => {}, removeEventListener: () => {} }));
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  // jsdom lays nothing out: a selection's box is empty but present.
  Range.prototype.getBoundingClientRect = () => ({ top: 100, left: 100, width: 50, height: 16, bottom: 116, right: 150, x: 100, y: 100, toJSON: () => ({}) }) as DOMRect;
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const settle = (ms = 30) => act(async () => { await new Promise((resolve) => setTimeout(resolve, ms)); });

const BODY = "# 計画\n\nWe will submit the report by Friday.\n\n最後の段落。";

function thread(id: string, patch: Partial<WikiCommentThread> = {}, comments: Partial<WikiCommentThread["comments"][number]>[] = [{}]): WikiCommentThread {
  return {
    id,
    page_id: "p",
    anchor: null,
    resolved_at: null,
    resolved_by: null,
    created_at: "2026-12-01T00:00:00Z",
    last_at: "2026-12-01T00:00:00Z",
    unread_count: 0,
    comments: comments.map((c, n) => ({ id: n === 0 ? id : `${id}-${n}`, thread_id: id, author_id: "u-2", body: "質問です", created_at: "2026-12-01T00:00:00Z", edited_at: null, deleted: false, ...c })),
    ...patch,
  };
}

class CommentsApi {
  out: WikiCommentsOut;
  created: WikiCommentCreate[] = [];
  reads: string[] = [];
  resolved: [string, boolean][] = [];
  deleted: string[] = [];
  gets = 0;
  constructor(pageId: string, threads: WikiCommentThread[], extra: Partial<WikiCommentsOut> = {}) {
    this.out = { page_id: pageId, head_rev_id: `rev-${pageId}-1`, threads, open_count: threads.filter((t) => !t.resolved_at).length, resolved_count: threads.filter((t) => !!t.resolved_at).length, read_at: null, unread_count: 0, ...extra };
  }
  wikiBacklinks = async () => [];
  wikiComments = async () => {
    this.gets += 1;
    return this.out;
  };
  createWikiComment = async (_pageId: string, body: WikiCommentCreate) => {
    this.created.push(body);
    return thread("new");
  };
  readWikiComments = async (_pageId: string, readAt: string) => {
    this.reads.push(readAt);
    return { read_at: readAt };
  };
  resolveWikiThread = async (id: string, on: boolean) => {
    this.resolved.push([id, on]);
    return thread(id);
  };
  deleteWikiComment = async (id: string) => {
    this.deleted.push(id);
  };
  editWikiComment = async (id: string) => thread(id);
}

async function openPage(api: CommentsApi | Record<string, unknown>, options: { level?: "view" | "edit" | "full"; request?: { pageId: string; threadId: string } } = {}) {
  const wiki = new FakeWiki();
  const pageId = (api as CommentsApi).out?.page_id ?? uid(950);
  wiki.add(item(pageId, { title: "計画", my_level: options.level ?? "full" }), BODY);
  const hub = new WikiHub({ api: wiki, store: new Store(), options: { debounceMs: 10, feedDelayMs: 5, resolveDelayMs: 5 } });
  hub.applyBootstrap({ change_seq: 1 });
  const store = new Store();
  store.upsertUser({ id: "u-me", username: "me", display_name: "わたし", role: "member", created_at: "", updated_at: "", deactivated_at: null });
  store.upsertUser({ id: "u-2", username: "hanako", display_name: "花子", role: "member", created_at: "", updated_at: "", deactivated_at: null });
  store.setMe({ ...store.users.get("u-me")!, docs_editor_mode: "markdown" } as unknown as UserMe);
  const controller = {
    store,
    api,
    engine: { wiki: hub, setPagePresence: vi.fn() },
    isGuest: false,
    isAdmin: false,
    accountKey: "test",
    setError: vi.fn(),
    setNotice: vi.fn(),
    copyPageLink: vi.fn(async () => {}),
    requestOpenPage: vi.fn(),
    attachmentMeta: async () => null,
    copyMessageText: async () => {},
    openCommentRequest: options.request ?? null,
  } as unknown as AppController;
  render(<DocPage controller={controller} pageId={pageId} onOpenPage={() => {}} onShare={() => {}} onTrash={() => {}} onAddChild={() => {}} />);
  await settle(80);
  return { pageId, hub, controller };
}

const panel = () => document.querySelector("[data-comments-panel]") as HTMLElement | null;

describe("the comments of a page", () => {
  it("💬 counts the open threads with a dot while one is unread; the panel lists them and reads them", async () => {
    const pageId = uid(951);
    const api = new CommentsApi(pageId, [
      thread("t-range", { anchor: { line_start: 2, line_end: 2, quote: "submit the report", prefix: "", suffix: "", state: "ok", rev_id: "r" }, last_at: "2026-12-02T00:00:00Z" }, [{ created_at: "2026-12-02T00:00:00Z" }]),
      thread("t-gone", { anchor: { line_start: 4, line_end: 4, quote: "消えた文", prefix: "", suffix: "", state: "orphaned", rev_id: "r" } }),
      thread("t-page"),
      thread("t-done", { resolved_at: "2026-12-03T00:00:00Z", resolved_by: "u-me" }),
    ], { unread_count: 1 });
    await openPage(api);
    const button = document.querySelector("[data-comments-button]") as HTMLElement;
    expect(button.textContent).toBe("3");
    expect(button.querySelector("[data-comments-unread]")).toBeTruthy();
    fireEvent.click(button);
    await settle();
    const list = panel()!;
    const cards = [...list.querySelectorAll("[data-comment-thread-card]")].map((el) => el.getAttribute("data-comment-thread-card"));
    expect(cards).toEqual(["t-range", "t-gone", "t-page"]);
    expect(list.querySelector('[data-comment-quote="orphaned"]')?.textContent).toContain("元の文は変わりました");
    expect(within(list.querySelector('[data-comment-thread-card="t-page"]') as HTMLElement).getByText("ページ全体")).toBeTruthy();
    // Opening it reads up to the newest comment (the dot goes on every device).
    expect(api.reads).toEqual(["2026-12-02T00:00:00Z"]);
    fireEvent.click(within(list).getByRole("tab", { name: /解決済み/ }));
    expect([...list.querySelectorAll("[data-comment-thread-card]")].map((el) => el.getAttribute("data-comment-thread-card"))).toEqual(["t-done"]);
    expect(list.textContent).toContain("わたし が解決");
  });

  it("「コメントを追加」 starts a thread on the whole page", async () => {
    const api = new CommentsApi(uid(952), []);
    await openPage(api, { level: "view" });
    fireEvent.click(document.querySelector("[data-add-page-comment]") as HTMLElement);
    await settle();
    expect(document.querySelector('[data-comment-draft="page"]')).toBeTruthy();
    const box = panel()!.querySelector('[data-comment-draft] [data-comment-box]') as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: "全体に一言 @hanako" } });
    fireEvent.click(panel()!.querySelector("[data-comment-draft] [data-comment-send]") as HTMLElement);
    await settle();
    expect(api.created).toHaveLength(1);
    expect(api.created[0]).toMatchObject({ body: "全体に一言 <@u-2>", thread_id: null, anchor: null });
    expect(document.querySelector("[data-comment-draft]")).toBeNull();
  });

  it("a selection in the reading view floats 「コメント」, and its thread is sent with the lines shown", async () => {
    const pageId = uid(953);
    const api = new CommentsApi(pageId, []);
    await openPage(api, { level: "view" });
    const walker = document.createTreeWalker(document.querySelector(".canvas-body")!, NodeFilter.SHOW_TEXT);
    let text: Text | null = null;
    for (let node = walker.nextNode(); node && !text; node = walker.nextNode()) if ((node as Text).data.includes("submit the report")) text = node as Text;
    const at = text!.data.indexOf("submit the report");
    const range = document.createRange();
    range.setStart(text!, at);
    range.setEnd(text!, at + "submit the report".length);
    const selection = document.getSelection()!;
    selection.removeAllRanges();
    selection.addRange(range);
    document.dispatchEvent(new Event("selectionchange"));
    await settle(200);
    fireEvent.click(document.querySelector("[data-reading-comment-button]") as HTMLElement);
    await settle();
    expect(document.querySelector('[data-comment-draft="range"]')?.textContent).toContain("submit the report");
    const box = panel()!.querySelector("[data-comment-draft] [data-comment-box]") as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: "金曜で確定ですか" } });
    fireEvent.keyDown(box, { key: "Enter", metaKey: true });
    await settle();
    expect(api.created).toHaveLength(1);
    const anchor = api.created[0]!.anchor!;
    expect(anchor.quote).toBe("submit the report");
    expect(anchor.prefix).toBe("We will");
    expect(anchor.suffix).toMatch(/^by Friday\./);
    expect(anchor.line_start).toBeLessThanOrEqual(2);
    expect(anchor.line_end).toBeGreaterThanOrEqual(2);
    expect(anchor.rev_id).toBe(`rev-${pageId}-1`);
  });

  it("解決 for editors and the thread's starter; 削除 for the author or full access, after asking", async () => {
    const api = new CommentsApi(uid(954), [thread("t-mine", {}, [{ author_id: "u-me", body: "私の質問" }]), thread("t-theirs")]);
    await openPage(api, { level: "view" });
    fireEvent.click(document.querySelector("[data-comments-button]") as HTMLElement);
    await settle();
    const mine = panel()!.querySelector('[data-comment-thread-card="t-mine"]') as HTMLElement;
    const theirs = panel()!.querySelector('[data-comment-thread-card="t-theirs"]') as HTMLElement;
    expect(theirs.querySelector("[data-comment-resolve]")).toBeNull();
    expect(theirs.querySelector('button[aria-label="コメントの操作"]')).toBeNull();
    fireEvent.click(mine.querySelector("[data-comment-resolve]") as HTMLElement);
    await settle();
    expect(api.resolved).toEqual([["t-mine", true]]);
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const menu = mine.querySelector('button[aria-label="コメントの操作"]') as HTMLElement;
    fireEvent.pointerDown(menu, { button: 0, pointerType: "mouse" });
    await settle();
    fireEvent.click(await screen.findByRole("menuitem", { name: "削除" }));
    await settle();
    expect(api.deleted).toEqual(["t-mine"]);
  });

  it("reads them again on wiki.comments.changed and opens a notification's thread", async () => {
    const pageId = uid(955);
    const api = new CommentsApi(pageId, [thread("t-1"), thread("t-2")]);
    const { hub } = await openPage(api, { request: { pageId, threadId: "t-2" } });
    await settle();
    expect(panel()).toBeTruthy();
    expect(panel()!.querySelector('[data-comment-thread-card="t-2"]')?.className).toContain("ring-1");
    const before = api.gets;
    act(() => hub.applyEvent("wiki.comments.changed", { page_id: pageId, thread_id: null, open_count: 2 }));
    await settle(250);
    expect(api.gets).toBe(before + 1);
    // Another page's event reads nothing.
    act(() => hub.applyEvent("wiki.comments.changed", { page_id: uid(999), thread_id: null, open_count: 0 }));
    await settle(250);
    expect(api.gets).toBe(before + 1);
  });

  it("a server without comments shows none of it", async () => {
    const api = { wikiBacklinks: async () => [], wikiComments: async () => { throw new ApiError(404, "not_found", "Not Found"); } };
    await openPage(api);
    await settle();
    expect(document.querySelector("[data-comments-button]")).toBeNull();
    expect(document.querySelector("[data-add-page-comment]")).toBeNull();
  });

  it("the activity says who commented on which page", () => {
    const headline = activityHeadline({ kind: "page_comment", actor_ids: ["u-2"], page: { item_id: "i", page_id: "p", title: "計画", icon: null, excerpt: "x", rev_id: null, level: null, thread_id: "t", comment_id: "c" } }, () => "花子");
    expect(headline).toEqual({ who: "花子", what: " が「計画」にコメントしました" });
  });
});
