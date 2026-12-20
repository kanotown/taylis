// @vitest-environment jsdom
/**
 * 2026-12-20 (the user: 「メッセージをコピーしようとしたとき、メッセージ右上に出る絵文字とかも選択・コピーされてしまう」): a copy
 * across message rows leaves out the rows' controls (the hover bar's quick reactions, the reaction chips), as text and HTML.
 */
import { useSyncExternalStore } from "react";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import type { UserMe } from "../src/api/types";
import type { AppController } from "../src/state/app";
import { Store } from "../src/sync/store";
import { installCleanCopy, selectionWithoutControls } from "../src/ui/copyClean";
import { Timeline } from "../src/ui/Timeline";
import { FakeServer } from "./fakeServer";

/**
 * jsdom's Selection.toString is the range's text whatever is shown; the browsers' leaves out what is not laid out
 * (display: none). This stands in for theirs.
 */
function shownText(this: Selection): string {
  let text = "";
  for (let i = 0; i < this.rangeCount; i++) {
    const range = this.getRangeAt(i);
    const walker = document.createTreeWalker(range.commonAncestorContainer, NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      if (!range.intersectsNode(node)) continue;
      let hidden = false;
      for (let el = node.parentElement; el; el = el.parentElement) if (el.style.display === "none") hidden = true;
      if (hidden) continue;
      const data = node.textContent ?? "";
      const from = node === range.startContainer ? range.startOffset : 0;
      const to = node === range.endContainer ? range.endOffset : data.length;
      text += data.slice(from, to);
    }
  }
  return text;
}

let uninstall: (() => void) | null = null;
beforeEach(() => {
  vi.spyOn(Selection.prototype, "toString").mockImplementation(shownText);
});
afterEach(() => {
  vi.restoreAllMocks();
  uninstall?.();
  uninstall = null;
  window.getSelection()?.removeAllRanges();
  cleanup();
  document.body.innerHTML = "";
});

/** Selects from the start of one element's text to the end of another's. */
function select(from: Node, to: Node) {
  const range = document.createRange();
  range.setStart(from.firstChild ?? from, 0);
  const last = to.firstChild ?? to;
  range.setEnd(last, last.textContent?.length ?? 0);
  const selection = window.getSelection()!;
  selection.removeAllRanges();
  selection.addRange(range);
}

/** A copy event as the browser sends it, with a clipboard that records what is put on it. */
function copy(target: EventTarget = document): { event: Event; data: Map<string, string> } {
  const data = new Map<string, string>();
  const event = new Event("copy", { bubbles: true, cancelable: true });
  Object.defineProperty(event, "clipboardData", { value: { setData: (type: string, value: string) => data.set(type, value) } });
  target.dispatchEvent(event);
  return { event, data };
}

function rows() {
  document.body.innerHTML = `
    <div id="list">
      <div class="message"><p id="a">first message</p><div data-no-copy class="row-actions"><button>👍</button><button>❤️</button></div></div>
      <div class="message"><p id="b">second message</p><div data-no-copy><span>🎉</span> 2</div><div data-no-copy class="row-actions"><button>😂</button></div></div>
    </div>`;
  return { a: document.getElementById("a")!, b: document.getElementById("b")! };
}

it("a selection across rows comes without the controls, as text and HTML", () => {
  const { a, b } = rows();
  select(a, b);
  const clean = selectionWithoutControls(window.getSelection())!;
  expect(clean.text).toContain("first message");
  expect(clean.text).toContain("second message");
  for (const emoji of ["👍", "❤️", "😂", "🎉"]) {
    expect(clean.text).not.toContain(emoji);
    expect(clean.html).not.toContain(emoji);
  }
  expect(clean.html).toContain("<p id=\"a\">first message</p>");
  // The controls are back as they were (hidden only while the text was read).
  for (const control of document.querySelectorAll<HTMLElement>("[data-no-copy]")) expect(control.style.display).toBe("");
});

it("the copy puts the clean selection on the clipboard; a selection inside one message's text is the browser's own", () => {
  const { a, b } = rows();
  uninstall = installCleanCopy();
  select(a, b);
  const across = copy(a);
  expect(across.event.defaultPrevented).toBe(true);
  expect(across.data.get("text/plain")).toContain("second message");
  expect(across.data.get("text/plain")).not.toContain("👍");
  expect(across.data.get("text/html")).not.toContain("😂");

  select(a, a);
  const inside = copy(a);
  expect(inside.event.defaultPrevented).toBe(false);
  expect(inside.data.size).toBe(0);
});

it("a copy an editor already handled is left alone, and nothing happens once uninstalled", () => {
  const { a, b } = rows();
  uninstall = installCleanCopy();
  select(a, b);
  a.addEventListener("copy", (event) => event.preventDefault(), { once: true });
  const editor = copy(a);
  expect(editor.event.defaultPrevented).toBe(true);
  expect(editor.data.size).toBe(0);

  uninstall();
  uninstall = null;
  expect(copy(a).data.size).toBe(0);
});

it("Timeline: the hover bar and the reaction chips are such controls; a copy across two messages has their text only", () => {
  const server = new FakeServer();
  const me = server.addUser("alice");
  const bob = server.addUser("bob");
  const channel = server.createChannel("general", me.id);
  server.join(channel.id, bob.id);
  const store = new Store();
  store.setMe(me as unknown as UserMe);
  store.upsertUser(me);
  store.upsertUser(bob);
  const first = server.post(channel.id, bob.id, "first words").message;
  store.upsertMessage({ ...first, reactions: [{ emoji: "🎉", count: 1, user_ids: [me.id] }] });
  store.upsertMessage(server.post(channel.id, bob.id, "second words").message);
  store.upsertChannel(server.channels.get(channel.id)!.channel, { isMember: true, syncedSeq: 2, oldestLoadedSeq: 0, lastReadSeq: 2 });
  const controller = {
    store, engine: null, api: null, version: 0, setError: vi.fn(), messageFocus: null, editing: null, isAdmin: false, sendKey: "shift-enter",
    linkPreviews: new Map(), linkPreview: vi.fn(), subscribeLinkPreviews: () => () => {}, subscribe: () => () => {}, toggleReaction: vi.fn(async () => {}),
  } as unknown as AppController;
  function View() {
    useSyncExternalStore((l) => store.subscribe(l), () => store.version);
    return <Timeline controller={controller} channel={store.getChannel(channel.id)!} />;
  }
  render(<View />);
  const bars = [...document.querySelectorAll<HTMLElement>(".row-actions")];
  expect(bars).toHaveLength(2);
  for (const bar of bars) {
    expect(bar.hasAttribute("data-no-copy")).toBe(true);
    expect(bar.className).toContain("select-none");
  }
  const chip = document.querySelector("[data-reaction-emoji]")!.closest<HTMLElement>("[data-no-copy]");
  expect(chip?.className).toContain("select-none");

  uninstall = installCleanCopy();
  select(screen.getByText("first words"), screen.getByText("second words"));
  const { data } = copy(screen.getByText("first words"));
  const text = data.get("text/plain")!;
  expect(text).toContain("first words");
  expect(text).toContain("second words");
  for (const emoji of ["👍", "❤️", "😂", "🎉"]) expect(text).not.toContain(emoji);
});
