// @vitest-environment jsdom
import { useSyncExternalStore } from "react";
import type { Editor } from "@tiptap/core";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AppController } from "../src/state/app";
import { Store } from "../src/sync/store";
import { Composer } from "../src/ui/Composer";
import { isImeKey } from "../src/ui/richEditorApi";
import { composerModeOf } from "../src/ui/prefs";
import { ComposerModeSettings } from "../src/ui/Settings";
import type { UserMe } from "../src/api/types";
import { FakeServer } from "./fakeServer";

beforeEach(() => {
  localStorage.clear();
  // jsdom lays nothing out; ProseMirror measures ranges when it scrolls the caret into view.
  const range = Range.prototype as unknown as { getClientRects?: unknown; getBoundingClientRect?: unknown };
  range.getClientRects ??= () => [];
  range.getBoundingClientRect ??= () => new DOMRect();
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

async function world(options: { sendKey?: string; draft?: string } = {}) {
  const server = new FakeServer();
  const me = server.addUser("alice");
  const bob = server.addUser("bob");
  const channel = server.createChannel("general", me.id);
  const store = new Store();
  store.upsertUser(me);
  store.upsertUser(bob);
  store.upsertChannel(channel, { isMember: true, syncedSeq: 0, oldestLoadedSeq: 0 });
  if (options.draft) store.setDraft(channel.id, null, { text: options.draft });
  let mode: "rich" | "markdown" = "rich";
  const send = vi.fn();
  const uploadAttachment = vi.fn(async (file: File) => ({ id: `att-${file.name}`, filename: file.name, content_type: file.type, size: file.size }));
  const controller = {
    store,
    engine: { send, sendTyping: vi.fn(), status: "online" },
    api: { uploadAttachment },
    setError: vi.fn(),
    sendKey: options.sendKey ?? "enter",
    isAdmin: false,
    get composerMode() {
      return mode;
    },
    setComposerMode: vi.fn(async (next: "rich" | "markdown") => {
      mode = next;
      store.setDraft(channel.id, null, { text: store.draft(channel.id, null).text + "" }); // a store change redraws
      view.rerender(<View />);
      return true;
    }),
  } as unknown as AppController;
  function View() {
    useSyncExternalStore(store.subscribe.bind(store), () => store.version);
    return <Composer controller={controller} channel={store.getChannel(channel.id)!} />;
  }
  const view = render(<View />);
  const dom = () => document.querySelector<HTMLElement>(".rich-editor");
  await waitFor(() => expect(dom()).not.toBeNull());
  const editor = () => (dom() as unknown as { editor: Editor }).editor;
  /** Types as the keyboard does: each character through the editor's text input (input rules run). */
  const type = (text: string) =>
    act(() => {
      const e = editor();
      e.commands.focus();
      for (const ch of text) {
        const { from, to } = e.state.selection;
        const handled = e.view.someProp("handleTextInput", (f) => f(e.view, from, to, ch, () => e.state.tr.insertText(ch, from, to)));
        if (!handled) e.view.dispatch(e.state.tr.insertText(ch, from, to));
      }
    });
  const key = (init: KeyboardEventInit & { keyCode?: number }) => act(() => void fireEvent.keyDown(dom()!, init));
  return { view, store, channel, bob, controller, send, uploadAttachment, dom, editor, type, key, draft: () => store.draft(channel.id).text };
}

describe("rich composer", () => {
  it("writes Markdown to the draft and sends it with the send key", async () => {
    const w = await world();
    w.type("**太字** と _斜体_ と a_b");
    expect(w.draft()).toBe("**太字** と _斜体_ と a_b");
    expect(w.dom()!.querySelector("strong")?.textContent).toBe("太字");
    w.key({ key: "Enter" });
    expect(w.send).toHaveBeenCalledOnce();
    expect(w.send.mock.calls[0]![1]).toBe("**太字** と _斜体_ と a_b");
    expect(w.draft()).toBe("");
    expect(w.editor().isEmpty).toBe(true);
  });

  it("opens a draft (Markdown) in its formats", async () => {
    const w = await world({ draft: "- a\n  - b\n\n> 引用" });
    expect(w.dom()!.querySelectorAll("ul ul li")).toHaveLength(1);
    expect(w.dom()!.querySelector("blockquote")?.textContent).toBe("引用");
    expect(w.draft()).toBe("- a\n  - b\n\n> 引用"); // opening it changes nothing
  });

  it("Shift+Enter is a newline with Enter sending; ⌘Enter sends when chosen", async () => {
    const w = await world();
    w.type("一行目");
    w.key({ key: "Enter", shiftKey: true });
    w.type("二行目");
    expect(w.draft()).toBe("一行目\n二行目");
    expect(w.send).not.toHaveBeenCalled();
    cleanup();
    const m = await world({ sendKey: "mod-enter" });
    m.type("a");
    m.key({ key: "Enter", metaKey: true });
    expect(m.send).toHaveBeenCalledOnce();
  });

  it("never sends during an IME composition or on the Enter that confirms it", async () => {
    const w = await world();
    w.type("にほんご");
    act(() => void fireEvent.compositionStart(w.dom()!));
    w.key({ key: "Enter", isComposing: true, keyCode: 229 });
    expect(w.send).not.toHaveBeenCalled();
    act(() => void fireEvent.compositionEnd(w.dom()!));
    w.key({ key: "Enter" }); // WebKit's commit Enter right after compositionend
    expect(w.send).not.toHaveBeenCalled();
    const later = Date.now() + 1000;
    vi.spyOn(Date, "now").mockReturnValue(later);
    w.key({ key: "Enter" });
    expect(w.send).toHaveBeenCalledOnce();
  });

  it("completes a mention and an emoji in place", async () => {
    const w = await world();
    w.type("hi @bo");
    expect(screen.getByText("@bob")).toBeTruthy();
    w.key({ key: "Enter" });
    expect(w.draft()).toBe("hi @bob ");
    w.type(":tada");
    w.key({ key: "Tab" });
    expect(w.draft()).toBe("hi @bob 🎉 ");
    w.key({ key: "Enter" });
    expect(w.send.mock.calls[0]![1]).toBe(`hi <@${w.bob.id}> 🎉`);
  });

  it("the format bar formats the selection and shows what is on", async () => {
    const w = await world();
    w.type("word");
    act(() => void w.editor().commands.selectAll());
    act(() => void fireEvent.click(screen.getByRole("button", { name: /太字/ })));
    expect(w.draft()).toBe("**word**");
    expect(screen.getByRole("button", { name: /太字/ }).getAttribute("aria-pressed")).toBe("true");
    act(() => void fireEvent.click(screen.getByRole("button", { name: "箇条書き" })));
    expect(w.draft()).toBe("- **word**");
  });

  it("offers the slash commands and replaces the text with the one picked", async () => {
    const w = await world();
    w.type("/po");
    expect(screen.getByRole("list", { name: "コマンドの候補" })).toBeTruthy();
    w.key({ key: "Tab" });
    expect(w.draft().startsWith("/po")).toBe(true);
    expect(w.draft().endsWith(" ")).toBe(true);
  });

  it("switching to Markdown keeps the text, and back again", async () => {
    const w = await world();
    w.type("**a** b");
    act(() => void fireEvent.click(screen.getByRole("button", { name: "Markdown" })));
    expect(w.controller.setComposerMode).toHaveBeenCalledWith("markdown");
    const area = screen.getByRole("textbox", { name: "メッセージ" }) as HTMLTextAreaElement;
    expect(area.tagName).toBe("TEXTAREA");
    expect(area.value).toBe("**a** b");
    fireEvent.change(area, { target: { value: "**a** b _c_" } });
    act(() => void fireEvent.click(screen.getByRole("button", { name: "リッチテキスト" })));
    await waitFor(() => expect(w.dom()).not.toBeNull());
    expect(w.dom()!.querySelector("em")?.textContent).toBe("c");
    expect(w.draft()).toBe("**a** b _c_");
  });

  it("holds the input's height while the other mode's input takes its place (the list above keeps its bottom)", async () => {
    // jsdom lays nothing out: the boxes' heights are given here (the text area's before it has measured itself).
    const heights = { editor: 136, area: 64 };
    vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockImplementation(function (this: HTMLElement) {
      return this.querySelector(".rich-editor") ? heights.editor : this.querySelector("textarea") ? heights.area : 0;
    });
    const w = await world({ draft: "a" });
    w.type("bc"); // the editor's box is measured once it is in
    const box = w.dom()!.parentElement!.parentElement!;
    const observer = new MutationObserver(() => {});
    observer.observe(box, { attributes: true, attributeFilter: ["style"], attributeOldValue: true });
    // To Markdown: the box stays as tall as the editor was until the text area has its height, never the 64 px that
    // a text area of two rows has at first (the timeline above would grow and lose its bottom).
    act(() => void fireEvent.click(screen.getByRole("button", { name: "Markdown" })));
    const styles = [...observer.takeRecords().map((r) => r.oldValue ?? ""), box.getAttribute("style") ?? ""];
    expect(styles).toContain("min-height: 136px;");
    expect(styles.join()).not.toContain("64px");
    // Let go in the next frame (composerScroll.holdUntilFrame), before it is laid out and painted.
    expect(box.style.minHeight).toBe("136px");
    await act(() => new Promise<void>((done) => requestAnimationFrame(() => done())));
    expect(box.style.minHeight).toBe("");
    observer.disconnect();

    // Back to rich: the editor's box is as tall as the text area was while the editor is built into it.
    heights.area = 112;
    fireEvent.change(screen.getByRole("textbox", { name: "メッセージ" }), { target: { value: "abc\n\nd\n\ne" } });
    const atBuild: string[][] = [];
    const append = Node.prototype.appendChild;
    vi.spyOn(Node.prototype, "appendChild").mockImplementation(function <T extends Node>(this: Node, node: T): T {
      if (this instanceof HTMLElement && this.parentElement === box) atBuild.push([this.style.minHeight, box.style.minHeight]);
      return append.call(this, node) as T;
    });
    act(() => void fireEvent.click(screen.getByRole("button", { name: "リッチテキスト" })));
    await waitFor(() => expect(w.dom()).not.toBeNull());
    expect(atBuild.length).toBeGreaterThan(0);
    for (const [host, outer] of atBuild) expect([host, outer]).toEqual(["112px", "112px"]);
    expect(w.dom()!.parentElement!.style.minHeight).toBe("");
    expect(box.style.minHeight).toBe("");
  });

  it("holds the editor's box through an edit the browser makes itself, until the frame (the list above keeps its bottom)", async () => {
    const w = await world({ draft: "a\n\na\n\na\n\na\n\na" });
    const host = w.dom()!.parentElement!;
    vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockImplementation(function (this: HTMLElement) {
      return this === host ? 136 : 0;
    });
    const frames: FrameRequestCallback[] = [];
    vi.spyOn(window, "requestAnimationFrame").mockImplementation((run) => frames.push(run));
    // A Backspace that empties the last paragraph: the browser deletes the text before ProseMirror draws the line back.
    act(() => void w.dom()!.dispatchEvent(new InputEvent("beforeinput", { inputType: "deleteContentBackward", bubbles: true, cancelable: true })));
    expect(host.style.minHeight).toBe("136px");
    act(() => frames.splice(0).forEach((run) => run(0)));
    expect(host.style.minHeight).toBe("");
  });

  it("holds the editor's box from the end of an IME composition until the frame (WebKit takes the text out and puts it back)", async () => {
    const w = await world({ draft: "a\n\na\n\na" });
    const host = w.dom()!.parentElement!;
    vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockImplementation(function (this: HTMLElement) {
      return this === host ? 88 : 0;
    });
    const frames: FrameRequestCallback[] = [];
    vi.spyOn(window, "requestAnimationFrame").mockImplementation((run) => frames.push(run));
    // WebKit sends compositionend first, then deletes the composed text and inserts it again in the same task.
    act(() => void w.dom()!.dispatchEvent(new CompositionEvent("compositionend", { data: "にほんご", bubbles: true })));
    expect(host.style.minHeight).toBe("88px");
    act(() => frames.splice(0).forEach((run) => run(0)));
    expect(host.style.minHeight).toBe("");
  });

  it("the Markdown box never lays out shorter while WebKit confirms an IME conversion (the list above keeps its bottom)", async () => {
    // User report 2026-10-16: a conversion running from the second line onto the third, confirmed with Return, scrolled
    // the list a line. jsdom lays nothing out: the text area is 24 px a line (40 characters) and 16 px of padding, the
    // box around it as tall as the text area or its min-height. Every read of the box's height is a layout of the page.
    const w = await world();
    act(() => void fireEvent.click(screen.getByRole("button", { name: "Markdown" })));
    const area = screen.getByRole("textbox", { name: "メッセージ" }) as HTMLTextAreaElement;
    const box = area.parentElement!;
    const lines = (value: string) => Math.max(1, Math.ceil(value.length / 40));
    vi.spyOn(HTMLElement.prototype, "scrollHeight", "get").mockImplementation(function (this: HTMLElement) {
      return this instanceof HTMLTextAreaElement ? 16 + 24 * lines(this.value) : 0;
    });
    const laidOut: number[] = [];
    vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockImplementation(function (this: HTMLElement) {
      if (this !== box) return 0;
      const height = Math.max(Number.parseFloat(box.style.minHeight) || 0, Number.parseFloat(area.style.height) || 0);
      laidOut.push(height);
      return height;
    });
    const frames: FrameRequestCallback[] = [];
    vi.spyOn(window, "requestAnimationFrame").mockImplementation((run) => frames.push(run));
    const frame = () => act(() => frames.splice(0).forEach((run) => run(0)));
    const typed = "あ".repeat(50); // a line and a bit
    const composed = "い".repeat(40); // on to the third line
    fireEvent.change(area, { target: { value: typed } });
    frame();
    fireEvent.compositionStart(area);
    fireEvent.change(area, { target: { value: typed + composed } });
    frame();
    expect(box.offsetHeight).toBe(88);
    expect(box.style.minHeight).toBe("");

    // Return: WebKit's compositionend, the composed text out (`deleteCompositionText`) and back in
    // (`insertFromComposition`), each with its input event, all before the next frame.
    laidOut.length = 0;
    fireEvent.compositionEnd(area);
    fireEvent.change(area, { target: { value: typed } });
    fireEvent.change(area, { target: { value: typed + composed } });
    expect(laidOut.length).toBeGreaterThan(0);
    expect(Math.min(...laidOut)).toBe(88);
    frame();
    expect(box.style.minHeight).toBe("");
    expect(box.offsetHeight).toBe(88);

    // A draft that really gets shorter: the box is let go in the frame, before it is painted, and measured then.
    fireEvent.change(area, { target: { value: typed } });
    expect(box.style.minHeight).toBe("88px");
    frame();
    expect(box.style.minHeight).toBe("");
    expect(box.offsetHeight).toBe(64);
    // The next change is held at that height, not the old one.
    fireEvent.change(area, { target: { value: "あ" } });
    expect(box.style.minHeight).toBe("64px");
    frame();
    expect(box.offsetHeight).toBe(40);
  });

  it("drops the Markdown preview when the mode is switched elsewhere (the other composer, settings)", async () => {
    const w = await world({ draft: "a\nb" });
    act(() => void fireEvent.click(screen.getByRole("button", { name: "Markdown" })));
    const area = screen.getByRole("textbox", { name: "メッセージ" });
    // Preview on, off and on again, then the thread pane's composer (or settings) switches every composer to rich: the
    // preview went with the text area, never left above the editor (the box twice as tall, the list above thrown up
    // by as much), with no button to close it there.
    for (let i = 0; i < 3; i++) act(() => void fireEvent.click(screen.getByRole("button", { name: i % 2 ? "編集に戻る" : "プレビュー" })));
    expect(document.querySelector("[aria-label='プレビュー']:not(button)")).not.toBeNull();
    expect(area.classList.contains("hidden")).toBe(true);
    await act(async () => void (await w.controller.setComposerMode("rich")));
    await waitFor(() => expect(w.dom()).not.toBeNull());
    expect(document.querySelector("[aria-label='プレビュー']:not(button)")).toBeNull();
    // Back to Markdown the same way: the text area, not the preview again.
    await act(async () => void (await w.controller.setComposerMode("markdown")));
    expect(document.querySelector("[aria-label='プレビュー']:not(button)")).toBeNull();
    expect(screen.getByRole("textbox", { name: "メッセージ" }).classList.contains("hidden")).toBe(false);
    expect(screen.getByRole("button", { name: "プレビュー" }).getAttribute("aria-pressed")).toBe("false");
  });

  it("previews custom emoji as the timeline draws them (not as :name: text)", async () => {
    const w = await world({ draft: "OK :kakunin:" });
    w.store.customEmoji.set("kakunin", {
      id: "e1", name: "kakunin", kind: "text", label: "確認", color: "green", content_type: "", width: 0, height: 0,
      keywords: [], position: 0, created_by: "u", created_at: "", pack_id: null,
    } as never);
    act(() => void fireEvent.click(screen.getByRole("button", { name: "Markdown" })));
    act(() => void fireEvent.click(screen.getByRole("button", { name: "プレビュー" })));
    const preview = document.querySelector<HTMLElement>("[aria-label='プレビュー']:not(button)")!;
    expect(preview.textContent).toContain("確認");
    expect(preview.textContent).not.toContain(":kakunin:");
  });

  it("pastes HTML as the supported formats, plain text literally, files as attachments", async () => {
    const w = await world();
    act(() => void w.editor().commands.focus());
    const paste = (data: Record<string, string>, files: File[] = []) =>
      act(() => {
        fireEvent.paste(w.dom()!, { clipboardData: { getData: (type: string) => data[type] ?? "", types: Object.keys(data), files, items: [] } });
      });
    paste({
      "text/html": '<meta charset="utf-8"><b style="font-weight:normal;" id="docs-internal-guid-1"><p dir="ltr"><span style="font-weight:700">太字</span><span> と </span><span style="font-style:italic">斜体</span></p><ul><li><p>項目</p></li></ul><p><img src="https://example.com/x.png">画像</p></b>',
      "text/plain": "太字 と 斜体\n項目\n画像",
    });
    expect(w.draft()).toContain("**太字** と _斜体_");
    expect(w.draft()).toContain("- 項目");
    expect(w.draft()).not.toContain("img");
    act(() => void w.editor().commands.setContent(""));
    paste({ "text/plain": "**not bold**\n- not a list" });
    expect(w.dom()!.querySelector("strong")).toBeNull();
    expect(w.dom()!.querySelector("ul")).toBeNull();
    const file = new File(["x"], "photo.png", { type: "image/png" });
    paste({ "text/plain": "" }, [file]);
    await waitFor(() => expect(w.uploadAttachment).toHaveBeenCalledOnce());
  });

  it("a URL pasted over selected text links it", async () => {
    const w = await world();
    w.type("サイト");
    act(() => void w.editor().commands.selectAll());
    act(() => {
      fireEvent.paste(w.dom()!, { clipboardData: { getData: (type: string) => (type === "text/plain" ? "https://example.com/a" : ""), types: ["text/plain"], files: [], items: [] } });
    });
    expect(w.draft()).toBe("[サイト](https://example.com/a)");
  });

  it("the link row links the selection (⌘⇧U) and refuses what is not http(s)", async () => {
    const w = await world();
    w.type("ここ");
    act(() => void w.editor().commands.selectAll());
    w.key({ key: "u", metaKey: true, shiftKey: true });
    const input = screen.getByRole("textbox", { name: "リンク先の URL" });
    fireEvent.change(input, { target: { value: "javascript:alert(1)" } });
    act(() => void fireEvent.submit(input.closest("form")!));
    expect(screen.getAllByText("http:// か https:// で始まる URL を入力してください").length).toBeGreaterThan(0);
    fireEvent.change(input, { target: { value: "https://example.com" } });
    act(() => void fireEvent.submit(input.closest("form")!));
    expect(w.draft()).toBe("[ここ](https://example.com)");
  });
});

describe("Settings → 表示 → 入力欄", () => {
  const withMe = (composer_mode: string | null | undefined) => {
    const server = new FakeServer();
    const me = { ...server.meOf(server.addUser("alice").id), composer_mode } as unknown as UserMe;
    const store = new Store();
    store.setMe(me);
    const setComposerMode = vi.fn(async () => true);
    return { controller: { store, me, setComposerMode } as unknown as AppController, setComposerMode };
  };

  it("shows rich for someone who never chose, and saves a choice", () => {
    const { controller, setComposerMode } = withMe(null);
    render(<ComposerModeSettings controller={controller} />);
    expect(screen.getByRole("button", { name: /リッチテキスト/ }).getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(screen.getByRole("button", { name: /Markdown/ }));
    expect(setComposerMode).toHaveBeenCalledWith("markdown");
  });

  it("is not offered by a server without the setting", () => {
    const { controller } = withMe(undefined);
    const { container } = render(<ComposerModeSettings controller={controller} />);
    expect(container.textContent).toBe("");
    expect(composerModeOf({ composer_mode: "markdown" })).toBe("markdown");
    expect(composerModeOf({ composer_mode: null })).toBe("rich");
    expect(composerModeOf(null)).toBe("rich");
  });
});

describe("AppController.setComposerMode", () => {
  const self = (composer_mode: string | null | undefined) => {
    const server = new FakeServer();
    const store = new Store();
    store.setMe({ ...server.meOf(server.addUser("alice").id), composer_mode } as unknown as UserMe);
    const updateProfile = vi.fn(async () => true);
    return { self: { api: {}, store, updateProfile } as unknown as AppController, store, updateProfile };
  };

  it("saves the choice on a server that has the setting", async () => {
    const { self: controller, store, updateProfile } = self(null);
    expect(await AppController.prototype.setComposerMode.call(controller, "markdown")).toBe(true);
    expect(updateProfile).toHaveBeenCalledWith({ composer_mode: "markdown" });
    expect(store.me?.composer_mode).toBe("markdown");
  });

  it("switches this session only on a server without it (PATCH would refuse the field)", async () => {
    const { self: controller, store, updateProfile } = self(undefined);
    await AppController.prototype.setComposerMode.call(controller, "markdown");
    await AppController.prototype.setComposerMode.call(controller, "rich");
    expect(updateProfile).not.toHaveBeenCalled();
    expect(store.me?.composer_mode).toBe("rich");
  });
});

describe("IME guard", () => {
  it("treats composition, keyCode 229 and the moment after compositionend as composition", () => {
    expect(isImeKey({ isComposing: true }, false, 0, 10_000)).toBe(true);
    expect(isImeKey({ keyCode: 229 }, false, 0, 10_000)).toBe(true);
    expect(isImeKey({}, true, 0, 10_000)).toBe(true);
    expect(isImeKey({}, false, 9_950, 10_000)).toBe(true);
    expect(isImeKey({}, false, 9_000, 10_000)).toBe(false);
  });
});
