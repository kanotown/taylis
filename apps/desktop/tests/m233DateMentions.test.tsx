// @vitest-environment jsdom
/**
 * M233 (WIKI.md §34.24): date mentions as a page draws them (ui/CanvasBody.tsx through MessageBody's inline tokens: the
 * chip's words, its panel, my reminders on it) and as the 見たまま editor edits them (the `@` menu's dates, a typed
 * `@2026-12-04`, the chip's panel changing its date, opening and leaving a page saves nothing), the reminders list's
 * page rows and wiki.reminder.updated. The parsing and the words are the shared fixture's (tests/dateMentions.test.ts).
 */
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import type { Editor } from "@tiptap/core";
import { TextSelection } from "@tiptap/pm/state";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { ReminderOut, UserMe } from "../src/api/types";
import type { AppController } from "../src/state/app";
import { Store } from "../src/sync/store";
import { WikiHub } from "../src/sync/wiki";
import { CanvasBody } from "../src/ui/CanvasBody";
import { COMPACT_QUERY } from "../src/ui/compact";
import type { DateReminders } from "../src/ui/DateChip";
import { localValue } from "../src/ui/dateMentions";
import { DocPage } from "../src/ui/DocPage";
import { MessageBody } from "../src/ui/MessageBody";
import { docsEditorModeOf } from "../src/ui/prefs";
import { RemindersView } from "../src/ui/RemindersView";
import { FakeWiki, item, uid } from "./wikiFixtures";

vi.setConfig({ testTimeout: 20_000 });

const ME = "0190a2b4-0000-7000-8000-0000000000e1";

beforeEach(() => {
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: query === COMPACT_QUERY ? false : false, addEventListener: () => {}, removeEventListener: () => {} }));
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  const range = Range.prototype as unknown as { getClientRects?: unknown; getBoundingClientRect?: unknown };
  range.getClientRects ??= () => [];
  range.getBoundingClientRect ??= () => new DOMRect();
  (Element.prototype as unknown as { scrollIntoView?: unknown }).scrollIntoView ??= () => {};
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
});

const settle = (ms = 30) => act(async () => { await new Promise((resolve) => setTimeout(resolve, ms)); });

const inDays = (days: number) => {
  const now = new Date();
  return localValue(new Date(now.getFullYear(), now.getMonth(), now.getDate() + days), false);
};

function reminder(over: Partial<ReminderOut>): ReminderOut {
  return { id: "r1", message_id: null, channel_id: null, note: null, preview: "", remind_at: new Date(Date.now() + 86_400_000).toISOString(), status: "pending", fired_at: null, created_at: new Date().toISOString(), kind: "personal", page_id: null, page_title: null, mention: null, mention_state: null, ...over };
}

function fakeController(extra: Record<string, unknown> = {}) {
  const store = new Store();
  const me = { id: ME, username: "me", display_name: "わたし", role: "member", created_at: "", updated_at: "", deactivated_at: null };
  store.upsertUser(me);
  store.setMe({ ...me, docs_editor_mode: null } as unknown as UserMe);
  const set = vi.fn(async (pageId: string, value: string, at: Date) => {
    store.applyReminder(reminder({ id: `r-${value}`, page_id: pageId, mention: value, mention_state: "ok", remind_at: at.toISOString() }));
    return true;
  });
  const controller = {
    store,
    api: { baseUrl: "https://chat.example.ac.jp", wikiBacklinks: async () => [], lookupWikiPages: async () => [] },
    engine: null,
    isGuest: false,
    isAdmin: false,
    accountKey: "test",
    setError: () => {},
    setNotice: () => {},
    openPermalink: () => {},
    requestOpenPage: vi.fn(),
    attachmentMeta: async () => null,
    copyMessageText: async () => {},
    linkPreviews: new Map(),
    subscribeLinkPreviews: () => () => {},
    linkPreview: () => undefined,
    get docsEditorMode() {
      return docsEditorModeOf(store.me);
    },
    setPageReminder: set,
    pageReminders: (pageId: string, value: string) => store.listReminders().filter((row) => row.page_id === pageId && row.mention === value),
    closeReminder: vi.fn(async (row: ReminderOut) => store.applyReminder({ ...row, status: "cancelled" })),
    ...extra,
  } as unknown as AppController;
  return { controller, store, set };
}

function fakeReminders(rows: Array<{ id: string; remind_at: string; status: string; value: string }> = []): DateReminders & { set: ReturnType<typeof vi.fn> } {
  const set = vi.fn(async () => true);
  return { subscribe: () => () => {}, version: () => 0, mine: (value) => rows.filter((r) => r.value === value), set, remove: vi.fn(async () => {}) };
}

describe("the reader", () => {
  it("a chip says the date in the reader's words; a message keeps the token as text", () => {
    const { controller, store } = fakeController();
    const { container } = render(<CanvasBody body={`締切 <@date:${inDays(1)}> と <@date:2026-02-30>`} controller={controller} onToggleTask={null} />);
    const chip = container.querySelector("[data-date-mention]") as HTMLElement;
    expect(chip.textContent).toBe("明日");
    expect(chip.getAttribute("title")).toMatch(/^\d{4}年\d{1,2}月\d{1,2}日（.）$/);
    expect(container.textContent).toContain("<@date:2026-02-30>");
    cleanup();
    const message = render(<MessageBody body={`締切 <@date:${inDays(1)}>`} users={store.users} />);
    expect(message.container.querySelector("[data-date-mention]")).toBeNull();
    expect(message.container.textContent).toBe(`締切 <@date:${inDays(1)}>`);
  });

  it("a click opens its panel: the whole date and the times to be reminded at; a bell once I have one", async () => {
    const { controller } = fakeController();
    const value = inDays(20);
    const reminders = fakeReminders();
    const { container, rerender } = render(<CanvasBody body={`提出 <@date:${value}>`} controller={controller} onToggleTask={null} dateReminders={reminders} />);
    fireEvent.click(container.querySelector("[data-date-mention]") as HTMLElement);
    const panel = document.querySelector("[data-date-panel]") as HTMLElement;
    expect(within(panel).getByText("リマインダー")).toBeTruthy();
    fireEvent.click(within(panel).getByRole("button", { name: "当日 9:00" }));
    await settle();
    expect(reminders.set).toHaveBeenCalledTimes(1);
    const [setValue, at] = reminders.set.mock.calls[0] as unknown as [string, Date];
    expect(setValue).toBe(value);
    expect([at.getHours(), at.getMinutes(), localValue(at, false)]).toEqual([9, 0, value]);
    // Without reminders (a canvas): no section; with one of mine: the bell.
    const ringing = fakeReminders([{ id: "x", remind_at: new Date().toISOString(), status: "pending", value }]);
    rerender(<CanvasBody body={`提出 <@date:${value}>`} controller={controller} onToggleTask={null} dateReminders={ringing} />);
    expect(container.querySelector("[data-date-mention] svg")).not.toBeNull();
  });
});

// --- the 見たまま editor --------------------------------------------------------------------------------------------------

async function openPage(body: string) {
  const api = new FakeWiki();
  const pageId = uid(733);
  api.add(item(pageId, { title: "予定", my_level: "edit" }), body);
  const hub = new WikiHub({ api, store: new Store(), options: { debounceMs: 10, feedDelayMs: 5, resolveDelayMs: 5 } });
  hub.applyBootstrap({ change_seq: 1 });
  const fake = fakeController({ engine: { wiki: hub } });
  (fake.controller as unknown as { api: Record<string, unknown> }).api = { ...api, wikiBacklinks: async () => [], lookupWikiPages: async () => [], baseUrl: "https://chat.example.ac.jp" };
  render(<DocPage controller={fake.controller} pageId={pageId} onOpenPage={() => {}} onShare={() => {}} onTrash={() => {}} onAddChild={() => {}} />);
  await settle(60);
  fireEvent.click(screen.getByRole("tab", { name: "編集" }));
  const dom = await screen.findByRole("textbox", { name: "ページの本文" }, { timeout: 4000 });
  await settle();
  const editor = (dom as unknown as { editor: Editor }).editor;
  let last = body;
  const saved = async () => {
    for (let k = 0; k < 80 && api.bodies.get(pageId) === last; k++) await settle(50);
    await settle(80);
    last = api.bodies.get(pageId) ?? last;
    return last;
  };
  return { api, pageId, editor, saved, ...fake };
}

function type(editor: Editor, text: string) {
  act(() => {
    for (const ch of text) {
      const { from, to } = editor.state.selection;
      const handled = editor.view.someProp("handleTextInput", (f) => f(editor.view, from, to, ch, () => editor.state.tr.insertText(ch, from, to)));
      if (!handled) editor.view.dispatch(editor.state.tr.insertText(ch, from, to));
    }
  });
}

function caretAtEnd(editor: Editor) {
  act(() => editor.view.dispatch(editor.state.tr.setSelection(TextSelection.near(editor.state.doc.resolve(editor.state.doc.content.size - 1)))));
}

describe("the 見たまま editor", () => {
  it("opening and leaving a page of chips saves nothing", async () => {
    const body = "# 予定\n\n- [ ] 提出 <@date:2026-12-04>\n面談 <@date:2026-12-10T15:00+09:00> と `<@date:2026-12-05>` **<@date:2026-12-06>** <@date:2026-02-30>\n";
    const { api, editor } = await openPage(body);
    const values: string[] = [];
    editor.state.doc.descendants((node) => {
      if (node.type.name === "dateMention") values.push(String(node.attrs.value));
    });
    expect(values).toEqual(["2026-12-04", "2026-12-10T15:00+09:00"]);
    fireEvent.click(screen.getByRole("tab", { name: "閲覧" }));
    await settle(500);
    expect(api.calls.filter((call) => call.startsWith("save"))).toEqual([]);
  });

  it("`@` offers the dates first: 「明日」 puts tomorrow's chip", async () => {
    const { editor, saved } = await openPage("締切 ");
    caretAtEnd(editor);
    type(editor, "@");
    await settle();
    const list = screen.getByRole("listbox");
    expect(within(list).getAllByRole("option").slice(0, 4).map((row) => row.textContent?.replace(/\d.*$/, ""))).toEqual(["今日", "明日", "来週の月曜", "日付を選ぶ…"]);
    type(editor, "あし");
    await settle();
    fireEvent.keyDown(editor.view.dom, { key: "Enter" });
    expect(await saved()).toBe(`締切 <@date:${inDays(1)}> `);
  });

  it("a typed `@2026-12-25` is that date; the chip's panel changes its date and time", async () => {
    const { editor, saved } = await openPage("");
    type(editor, "@2026-12-25");
    await settle();
    fireEvent.keyDown(editor.view.dom, { key: "Enter" });
    expect(await saved()).toBe("<@date:2026-12-25> ");
    fireEvent.click(document.querySelector(".pe-date") as HTMLElement);
    await settle();
    const panel = document.querySelector("[data-date-value]") as HTMLElement;
    fireEvent.change(within(panel).getByLabelText("日付"), { target: { value: "2026-12-26" } });
    expect(await saved()).toBe("<@date:2026-12-26> ");
    fireEvent.change(within(panel).getByLabelText("時刻"), { target: { value: "15:30" } });
    expect(await saved()).toBe(`${`<@date:${localValue(new Date(2026, 11, 26, 15, 30), true)}>`} `);
  });

  it("「リマインダー」 in the chip's panel saves the page first, then sets mine on that date", async () => {
    const value = inDays(30);
    const { editor, set, pageId, api } = await openPage(`提出 <@date:${value}>`);
    caretAtEnd(editor);
    type(editor, " 必着");
    fireEvent.click(document.querySelector(".pe-date") as HTMLElement);
    await settle();
    const panel = document.querySelector("[data-date-value]") as HTMLElement;
    fireEvent.click(within(panel).getByRole("button", { name: "前日" }));
    await settle(200);
    expect(api.bodies.get(pageId)).toBe(`提出 <@date:${value}> 必着`);
    expect(set).toHaveBeenCalledWith(pageId, value, expect.any(Date));
    expect(document.querySelector(".pe-date svg")).not.toBeNull(); // the bell
  });
});

describe("the reminders list and the event", () => {
  it("a page's reminder names the page, says when its date went and opens the page", () => {
    const { controller, store } = fakeController();
    store.replaceReminders([reminder({ id: "p1", page_id: "page-1", page_title: "学会", mention: "2026-12-04", mention_state: "orphaned" }), reminder({ id: "p2", page_id: "page-2", page_title: "締切", preview: "申請 2026-12-05", mention: "2026-12-05", mention_state: "ok" })]);
    const onOpen = vi.fn();
    render(<RemindersView controller={controller} onOpen={onOpen} />);
    expect(screen.getByText("学会")).toBeTruthy();
    expect(screen.getAllByText("本文から日付が消えました")).toHaveLength(1);
    expect(screen.getByText("申請 2026-12-05")).toBeTruthy();
    fireEvent.click(screen.getByText("締切"));
    expect(onOpen.mock.calls[0]![0].page_id).toBe("page-2");
  });
});
