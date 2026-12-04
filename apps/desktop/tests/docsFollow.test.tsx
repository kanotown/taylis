// @vitest-environment jsdom
/**
 * M228 「フォローと「更新」・相手のカーソル」 (WIKI.md §34.19), Desktop / Web: following a page (its reads, ⋯ 「フォロー」, the
 * event, the ETag's `-f`), the activity's page_update rows (who, lines, 「変更を見る」 → the history on the item's range),
 * wiki.edited refreshing the badge without a notice, my caret going out with `wiki_presence` (throttled) and the others'
 * kept with their state, the faster autosave while someone else edits, and the carets drawn in the 見たまま editor
 * (decorations: the body never changes).
 */
import { Editor, type JSONContent } from "@tiptap/core";
import { TextSelection } from "@tiptap/pm/state";
import type { DecorationSet } from "@tiptap/pm/view";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { ActivityItem, UserMe, WikiFollowOut } from "../src/api/types";
import type { AppController } from "../src/state/app";
import { CanvasSaver } from "../src/sync/canvasSave";
import { SyncEngine } from "../src/sync/engine";
import { Store } from "../src/sync/store";
import { WikiHub } from "../src/sync/wiki";
import { CO_EDITING_SAVE_MS, PagePeople, WIKI_PRESENCE_REFRESH_MS, WikiPresenceSender } from "../src/sync/wikiPresence";
import { activityHeadline, isShownActivity, pageUpdateLines } from "../src/ui/activity";
import { DocHistoryDialog, type HistorySource } from "../src/ui/CanvasHistory";
import { COMPACT_QUERY } from "../src/ui/compact";
import { DocPage } from "../src/ui/DocPage";
import { setFollowing } from "../src/ui/docsActions";
import { caretDecorations, caretPosition, caretsKey, caretsPlugin, leadingMarks, setRemoteCarets, storedCaretAt } from "../src/ui/pageEditorCarets";
import { createPageDocument } from "../src/ui/pageEditorDoc";
import { editorMarkdown, pageExtensions, type PageEditorHost, PortalRegistry, SourceMap } from "../src/ui/pageEditorSchema";
import { FakeServer } from "./fakeServer";
import { FakeWiki, item, uid } from "./wikiFixtures";

beforeEach(() => {
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: query === COMPACT_QUERY ? false : false, addEventListener: () => {}, removeEventListener: () => {} }));
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const settle = (ms = 30) => act(async () => { await new Promise((resolve) => setTimeout(resolve, ms)); });

function updateItem(patch: Partial<ActivityItem> = {}, page: Partial<NonNullable<ActivityItem["page"]>> = {}): ActivityItem {
  return {
    id: "i-1",
    kind: "page_update",
    at: "2026-12-04T03:00:00Z",
    actor_ids: ["u-2"],
    read: false,
    page: { item_id: "i-1", page_id: "p", title: "議事録", icon: null, excerpt: "", rev_id: "r-9", level: null, thread_id: null, comment_id: null, from_rev_id: "r-4", lines_added: 12, lines_removed: 3, ...page },
    ...patch,
  } as ActivityItem;
}

describe("the activity's page updates", () => {
  it("say who saved which page (the newest first, then 「ほか N 人」) and the lines, shown only with their page", () => {
    const names: Record<string, string> = { "u-2": "花子", "u-3": "太郎", "u-4": "次郎" };
    const nameOf = (id: string) => names[id] ?? "?";
    expect(activityHeadline(updateItem(), nameOf)).toEqual({ who: "花子", what: " が「議事録」を編集しました" });
    expect(activityHeadline(updateItem({ actor_ids: ["u-3", "u-2", "u-4"] }), nameOf)).toEqual({ who: "太郎 ほか 2 人", what: " が「議事録」を編集しました" });
    expect(activityHeadline(updateItem({}, { title: "" }), nameOf).what).toBe(" が「無題」を編集しました");
    expect(pageUpdateLines(updateItem().page)).toBe("+12 −3 行");
    expect(pageUpdateLines(updateItem({}, { lines_added: 0, lines_removed: 0 }).page)).toBe("");
    expect(pageUpdateLines(updateItem({}, { lines_added: null, lines_removed: 2 }).page)).toBe("+0 −2 行");
    expect(isShownActivity(updateItem())).toBe(true);
    expect(isShownActivity(updateItem({ page: null }))).toBe(false);
  });

  it("wiki.edited asks for the badge again and shows no notice; wiki.follow.updated reaches the hub", async () => {
    const server = new FakeServer();
    server.activityEnabled = true;
    const bob = server.addUser("bob");
    const calls = { summary: 0 };
    const inner = server.apiFor(bob.id);
    const api = { ...inner, activitySummary: inner.activitySummary && (async () => { calls.summary += 1; return inner.activitySummary!(); }) };
    const onWikiNotice = vi.fn();
    const engine = new SyncEngine({ api, connect: server.connectorFor(bob.id), store: new Store(), getAccessToken: () => "t", sleep: async () => {}, random: () => 0.5, isActive: () => true, onWikiNotice }, { reconnectMinMs: 0 });
    await engine.start();
    await engine.idle();
    await engine.flushActivity();
    const before = calls.summary;
    server.emitUserEvent(bob.id, "wiki.edited", { page_id: "p", item_id: "i", title: "議事録", by_user_id: "u-2" });
    await engine.idle();
    await engine.flushActivity();
    expect(calls.summary).toBe(before + 1);
    expect(onWikiNotice).not.toHaveBeenCalled();
    const noted = vi.spyOn(engine.wiki, "applyEvent");
    server.emitUserEvent(bob.id, "wiki.follow.updated", { page_id: "p", following: true });
    await engine.idle();
    expect(noted).toHaveBeenCalledWith("wiki.follow.updated", { page_id: "p", following: true });
    engine.stop();
  });
});

describe("following a page", () => {
  it("its reads, my toggle and wiki.follow.updated say it; the page's If-None-Match carries -f while I follow", async () => {
    const wiki = new FakeWiki();
    const id = uid(970);
    wiki.add(item(id), "本文");
    wiki.following.add(id);
    const store = new Store();
    const hub = new WikiHub({ api: wiki, store, options: { debounceMs: 10, feedDelayMs: 5, resolveDelayMs: 5 } });
    hub.applyBootstrap({ change_seq: 1 });
    const saver = hub.saver(id)!;
    await saver.settled();
    expect(hub.isFollowing(id)).toBe(true);
    // Read again (a reconnect): the ETag says I follow, so nothing changed answers 304.
    saver.online();
    await new Promise((resolve) => setTimeout(resolve, 20));
    await saver.settled();
    expect(wiki.calls.filter((c) => c.startsWith("get"))).toEqual(["get 970 -", `get 970 "v1-full-f"`]);
    // Another device unfollowed (the event): the next read asks without -f, and the server's answer agrees.
    wiki.following.delete(id);
    hub.applyEvent("wiki.follow.updated", { page_id: id, following: false });
    expect(hub.isFollowing(id)).toBe(false);
    expect(store.cachedPage(id)?.following).toBe(false);
    saver.online();
    await new Promise((resolve) => setTimeout(resolve, 20));
    await saver.settled();
    expect(wiki.calls.filter((c) => c.startsWith("get")).at(-1)).toBe(`get 970 "v1-full"`);
    // A missed change comes back with the next 200 (the ETag no longer matches).
    wiki.following.add(id);
    saver.online();
    await new Promise((resolve) => setTimeout(resolve, 20));
    await saver.settled();
    expect(hub.isFollowing(id)).toBe(true);
    saver.dispose();
  });

  it("「フォロー」 / 「フォローをやめる」 call the API, keep the answer and say so", async () => {
    const hub = new WikiHub({ api: new FakeWiki(), store: new Store() });
    const followWikiPage = vi.fn(async (pageId: string, follow: boolean): Promise<WikiFollowOut> => ({ page_id: pageId, following: follow, reason: follow ? "manual" : null }));
    const controller = { api: { followWikiPage }, engine: { wiki: hub }, setError: vi.fn(), setNotice: vi.fn() } as unknown as AppController;
    expect(await setFollowing(controller, "p", true)).toBe(true);
    expect(followWikiPage).toHaveBeenCalledWith("p", true);
    expect(hub.isFollowing("p")).toBe(true);
    expect(controller.setNotice).toHaveBeenLastCalledWith("このページをフォローしました");
    await setFollowing(controller, "p", false);
    expect(hub.isFollowing("p")).toBe(false);
    expect(controller.setNotice).toHaveBeenLastCalledWith("フォローをやめました");
    followWikiPage.mockRejectedValueOnce(new Error("offline"));
    expect(await setFollowing(controller, "p", true)).toBe(false);
    expect(hub.isFollowing("p")).toBe(false);
    expect(controller.setError).toHaveBeenCalled();
  });

  it("the page's ⋯ follows and unfollows; an activity item's 「変更を見る」 opens the history on its range", async () => {
    const wiki = new FakeWiki();
    const pageId = uid(971);
    wiki.add(item(pageId, { title: "計画", my_level: "edit" }), "# 計画\n\n本文");
    const hub = new WikiHub({ api: wiki, store: new Store(), options: { debounceMs: 10, feedDelayMs: 5, resolveDelayMs: 5 } });
    hub.applyBootstrap({ change_seq: 1 });
    const store = new Store();
    store.upsertUser({ id: "u-me", username: "me", display_name: "わたし", role: "member", created_at: "", updated_at: "", deactivated_at: null });
    store.setMe({ ...store.users.get("u-me")!, docs_editor_mode: "markdown" } as unknown as UserMe);
    const followWikiPage = vi.fn(async (id: string, follow: boolean): Promise<WikiFollowOut> => ({ page_id: id, following: follow, reason: follow ? "manual" : null }));
    const revisions = { items: [
      { id: "r-9", kind: "save", version: 9, author_id: "u-me", created_at: "2026-12-04T03:00:00Z", label: null, parent_rev_id: "r-8", lines_added: 1, lines_removed: 0, title: "計画" },
      { id: "r-8", kind: "save", version: 8, author_id: "u-me", created_at: "2026-12-04T02:00:00Z", label: null, parent_rev_id: "r-4", lines_added: 1, lines_removed: 0, title: "計画" },
    ], next_cursor: null };
    const bodies: Record<string, string> = { "r-9": "a\nb\nc", "r-8": "a\nb", "r-4": "a" };
    const api = { followWikiPage, wikiBacklinks: async () => [], wikiRevisions: vi.fn(async () => revisions), wikiRevision: vi.fn(async (_p: string, r: string) => ({ id: r, body: bodies[r] ?? "" })) };
    const controller = { store, api, engine: { wiki: hub, setPagePresence: vi.fn() }, isGuest: false, isAdmin: false, accountKey: "t", setError: vi.fn(), setNotice: vi.fn(), copyPageLink: vi.fn(async () => {}), requestOpenPage: vi.fn(), attachmentMeta: async () => null, openCommentRequest: null, openHistoryRequest: null } as unknown as AppController;
    render(<DocPage controller={controller} pageId={pageId} onOpenPage={() => {}} onShare={() => {}} onTrash={() => {}} onAddChild={() => {}} />);
    await settle(80);
    fireEvent.keyDown(screen.getByRole("button", { name: "ページの操作" }), { key: "Enter" });
    fireEvent.click(await screen.findByRole("menuitem", { name: "フォロー" }));
    await settle();
    expect(followWikiPage).toHaveBeenCalledWith(pageId, true);
    expect(hub.isFollowing(pageId)).toBe(true);
    fireEvent.keyDown(screen.getByRole("button", { name: "ページの操作" }), { key: "Enter" });
    expect(await screen.findByRole("menuitem", { name: "フォローをやめる" })).toBeTruthy();
    fireEvent.keyDown(screen.getByRole("menu"), { key: "Escape" });
    cleanup();
    // 「変更を見る」: the history opens on the item's newest version against where its changes started.
    const source: HistorySource = { id: pageId, title: "計画", headRevId: "r-9", list: async () => revisions as never, get: async (r) => ({ body: bodies[r] ?? "" }), restore: async () => null, label: async () => null, erase: async () => null };
    render(<DocHistoryDialog controller={controller} source={source} rights={{ edit: true, erase: false }} focus={{ revId: "r-9", sinceRevId: "r-4" }} onClose={() => {}} />);
    await settle();
    const tab = screen.getByRole("tab", { name: "この更新の差分" });
    expect(tab.getAttribute("aria-selected")).toBe("true");
    const diff = screen.getByLabelText("差分").textContent ?? "";
    expect(diff).toContain("b");
    expect(diff).toContain("c");
  });
});

describe("carets over wiki_presence (wikiPresence.ts)", () => {
  it("my caret goes with editing frames: a move at most every 250 ms (the held one when the time is up), null on blur", () => {
    const sender = new WikiPresenceSender();
    expect(sender.hold("p", "a", "editing", 0)).toEqual({ type: "wiki_presence", page_id: "p", state: "editing", caret: null });
    sender.setCaret("p", { line: 2, column: 4 });
    expect(sender.next("p", 100)).toBeNull(); // too soon after the last frame
    expect(sender.caretWait("p", 100)).toBe(150);
    expect(sender.next("p", 260)).toEqual({ type: "wiki_presence", page_id: "p", state: "editing", caret: { line: 2, column: 4 } });
    expect(sender.caretWait("p", 260)).toBeNull();
    expect(sender.next("p", 600)).toBeNull(); // nothing moved
    sender.setCaret("p", null);
    expect(sender.next("p", 600)?.caret).toBeNull();
    // Viewing says no caret; a refresh while editing repeats the caret.
    sender.setCaret("p", { line: 1, column: 0 });
    expect(sender.next("p", 900)?.caret).toEqual({ line: 1, column: 0 });
    expect(sender.due(900 + WIKI_PRESENCE_REFRESH_MS)[0]?.caret).toEqual({ line: 1, column: 0 });
    expect(sender.hold("p", "a", "viewing", 30_000)).toEqual({ type: "wiki_presence", page_id: "p", state: "viewing" });
  });

  it("the others' carets are kept with their state (a moved caret is a change; viewing has none)", () => {
    const people = new PagePeople();
    expect(people.note("p", "u1", "editing", 0, { line: 1, column: 2 })).toBe(true);
    expect(people.note("p", "u1", "editing", 10, { line: 1, column: 2 })).toBe(false);
    expect(people.note("p", "u1", "editing", 20, { line: 1, column: 3 })).toBe(true);
    expect(people.of("p", 30)).toEqual([{ userId: "u1", state: "editing", caret: { line: 1, column: 3 } }]);
    expect(people.note("p", "u1", "viewing", 40, { line: 9, column: 9 })).toBe(true);
    expect(people.of("p", 50)[0]?.caret).toBeNull();
  });

  it("while someone else edits the page, my edits are saved after 0.8 s instead of 2 s", async () => {
    vi.useFakeTimers();
    const saves: string[] = [];
    const saver = new CanvasSaver("p", "", {
      getCanvas: async () => ({ id: "p", version: 1, head_rev_id: "r1", body: "a" }) as never,
      saveCanvas: async (_id, body) => {
        saves.push(body.body);
        return { canvas: { id: "p", version: 2, head_rev_id: "r2", body: body.body } as never, submitted_rev_id: "r2" };
      },
    });
    await saver.load();
    saver.edit("ab");
    await vi.advanceTimersByTimeAsync(CO_EDITING_SAVE_MS + 50);
    expect(saves).toEqual([]);
    await vi.advanceTimersByTimeAsync(2_000);
    expect(saves).toEqual(["ab"]);
    saver.setDebounce(CO_EDITING_SAVE_MS);
    saver.edit("abc");
    await vi.advanceTimersByTimeAsync(CO_EDITING_SAVE_MS + 50);
    expect(saves).toEqual(["ab", "abc"]);
    saver.setDebounce(null);
    saver.edit("abcd");
    await vi.advanceTimersByTimeAsync(CO_EDITING_SAVE_MS + 50);
    expect(saves).toEqual(["ab", "abc"]);
    saver.dispose();
  });
});

function host(): PageEditorHost {
  return {
    portals: new PortalRegistry(),
    sources: new SourceMap(),
    render: { pageLink: () => null, emoji: () => null, image: () => null, embed: () => null, bookmark: () => null, file: () => null, math: () => null, inlineMath: () => null, date: () => null, calloutIcon: () => null },
    imageBlock: () => null,
    toc: () => null,
    copyText: () => {},
    mentionLabel: () => "@Alice",
    isEmoji: () => false,
    pickIcon: () => {},
    editMath: () => {},
    editDate: () => {},
    save: () => {},
    link: () => {},
    focusTitle: () => {},
    turnMenu: () => {},
    text: { placeholder: "", editTable: "", raw: "Markdown", toggleOpen: "open", toggleClose: "close", checkbox: "done", changeIcon: "icon", untitledToggle: "", codeLanguage: "Language", plainText: "Plain text", copyCode: "Copy", copied: "Copied", wrapCode: "Wrap" },
    editable: () => true,
  };
}

function open(body: string) {
  const element = document.createElement("div");
  document.body.append(element);
  const h = host();
  const editor = new Editor({ element, extensions: pageExtensions(h), content: createPageDocument(body, h.isEmoji) as JSONContent });
  h.sources.add(editor.state.doc);
  editor.registerPlugin(caretsPlugin());
  return { editor, sources: h.sources, markdown: () => editorMarkdown(editor.state.doc, h.sources).text };
}

const BODY = ["# 研究計画", "", "We will submit the report.", "", "- 実験 A を終える", "- [ ] 実験 B", "", "```", "x = 1", "y = 2", "```", "", "> 引用の行"].join("\n");

describe("the others' carets in the 見たまま editor (pageEditorCarets.ts)", () => {
  it("a caret goes out in the stored body's lines and columns and comes back to the same place", () => {
    const { editor, sources } = open(BODY);
    const { doc } = editor.state;
    const lines = BODY.split("\n");
    // Each stored line with words: a caret after its 3rd shown character is at its marks + 3, and maps back there.
    for (const [line, marks] of [[0, 2], [2, 0], [4, 2], [5, 6], [8, 0], [9, 0], [12, 2]] as const) {
      expect(leadingMarks(lines[line]!)).toBe(marks);
      const pos = caretPosition(doc, sources, { line, column: marks + 3 });
      expect(pos).not.toBeNull();
      expect(storedCaretAt(doc, sources, pos!)).toEqual({ line, column: marks + 3 });
      const before = doc.textBetween(Math.max(0, pos! - 3), pos!, "\n");
      expect(lines[line]!.slice(marks, marks + 3)).toBe(before);
    }
    // A column past the line's end stays at its end; a line not here (yet) draws nothing.
    const end = caretPosition(doc, sources, { line: 2, column: 500 })!;
    expect(storedCaretAt(doc, sources, end)).toEqual({ line: 2, column: lines[2]!.length });
    expect(caretPosition(doc, sources, { line: 99, column: 0 })).toBeNull();
    editor.destroy();
  });

  it("the carets are decorations with names: the body stays the same bytes, and they follow typing", () => {
    const { editor, sources, markdown } = open(BODY);
    setRemoteCarets(editor.view, sources, [
      { userId: "u-2", name: "花子", color: "#e5484d", caret: { line: 2, column: 7 } },
      { userId: "u-3", name: "太郎", color: "#0090ff", caret: { line: 99, column: 0 } },
    ]);
    expect(markdown()).toBe(BODY);
    const set = caretsKey.getState(editor.state) as DecorationSet;
    expect(set.find()).toHaveLength(1);
    const dom = editor.view.dom.querySelector('[data-remote-caret="u-2"]') as HTMLElement;
    expect(dom.textContent).toBe("花子");
    expect(dom.getAttribute("contenteditable")).toBe("false");
    const at = set.find()[0]!.from;
    expect(editor.state.doc.textBetween(at - 4, at)).toBe("will");
    // Typing before it moves it along.
    editor.view.dispatch(editor.state.tr.setSelection(TextSelection.create(editor.state.doc, at - 4)).insertText("X"));
    const moved = (caretsKey.getState(editor.state) as DecorationSet).find()[0]!.from;
    expect(moved).toBe(at + 1);
    expect(caretDecorations(editor.state.doc, sources, []).find()).toHaveLength(0);
    editor.destroy();
  });
});
