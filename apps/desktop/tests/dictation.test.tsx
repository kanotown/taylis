// @vitest-environment jsdom
/**
 * M194 (docs/MOBILE_UI.md §31): the composer's microphone starts the OS's own dictation. Only in the desktop app on
 * macOS and Windows; it focuses the input (keeping its selection, else the caret at the end) and asks the Rust side
 * (`dictation_start`) to start dictation, in both composer modes and in a thread.
 */
import { useSyncExternalStore } from "react";
import type { Editor } from "@tiptap/core";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { AppController } from "../src/state/app";
import { Store } from "../src/sync/store";
import { Composer } from "../src/ui/Composer";
import { dictationOs } from "../src/platform/dictation";
import { FakeServer } from "./fakeServer";

const invoke = vi.fn(async (_command: string, _args?: unknown): Promise<unknown> => null);
vi.mock("@tauri-apps/api/core", () => ({ invoke: (command: string, args?: unknown) => invoke(command, args) }));

const MAC_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko)";
const WINDOWS_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36 Edg/130.0.0.0";
const LINUX_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/605.1.15 (KHTML, like Gecko)";
const MAC_LABEL = "音声入力：話した内容を文字にします（🎤 キー、または fn キーを 2 回でも）";
const WINDOWS_LABEL = "音声入力：話した内容を文字にします（Win＋H でも）";

beforeEach(() => {
  localStorage.clear();
  invoke.mockClear();
  invoke.mockImplementation(async () => null);
  // jsdom lays nothing out; ProseMirror measures ranges when it scrolls the caret into view.
  const range = Range.prototype as unknown as { getClientRects?: unknown; getBoundingClientRect?: unknown };
  range.getClientRects ??= () => [];
  range.getBoundingClientRect ??= () => new DOMRect();
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  delete (window as unknown as Record<string, unknown>).__TAURI_INTERNALS__;
});

type Os = "mac" | "windows" | "linux";

function platform(os: Os, tauri: boolean) {
  const [userAgent, navPlatform] = os === "mac" ? [MAC_UA, "MacIntel"] : os === "windows" ? [WINDOWS_UA, "Win32"] : [LINUX_UA, "Linux x86_64"];
  vi.stubGlobal("navigator", { ...navigator, userAgent, platform: navPlatform, languages: ["ja"] });
  if (tauri) (window as unknown as Record<string, unknown>).__TAURI_INTERNALS__ = {};
}

function world(options: { mode?: "rich" | "markdown"; draft?: string; thread?: boolean } = {}) {
  const server = new FakeServer();
  const me = server.addUser("alice");
  const channel = server.createChannel("general", me.id);
  const store = new Store();
  store.upsertUser(me);
  store.upsertChannel(channel, { isMember: true, syncedSeq: 0, oldestLoadedSeq: 0 });
  const parentId = options.thread ? "parent-1" : null;
  if (options.draft) store.setDraft(channel.id, parentId, { text: options.draft });
  const setError = vi.fn();
  const controller = {
    store,
    engine: { send: vi.fn(), sendTyping: vi.fn(), status: "online" },
    api: { uploadAttachment: vi.fn() },
    setError,
    sendKey: "mod-enter",
    isAdmin: false,
    composerMode: options.mode ?? "markdown",
    setComposerMode: vi.fn(async () => true),
  } as unknown as AppController;
  function View() {
    useSyncExternalStore(store.subscribe.bind(store), () => store.version);
    return <Composer controller={controller} channel={store.getChannel(channel.id)!} parentId={parentId} />;
  }
  render(<View />);
  const mic = () => screen.queryByRole("button", { name: /^音声入力：/ });
  /** A click as the mouse makes it: the press keeps the focus where it is (the button takes none), then the click. */
  const press = (button: HTMLElement) => {
    const kept = fireEvent.mouseDown(button);
    if (kept) button.focus();
    fireEvent.click(button);
  };
  return { store, channel, parentId, setError, mic, press, draft: () => store.draft(channel.id, parentId).text };
}

describe("where the microphone shows", () => {
  it("only in the desktop app on macOS and Windows", () => {
    platform("mac", true);
    expect(dictationOs()).toBe("mac");
    vi.unstubAllGlobals();
    platform("windows", true);
    expect(dictationOs()).toBe("windows");
    vi.unstubAllGlobals();
    platform("linux", true);
    expect(dictationOs()).toBeNull();
    delete (window as unknown as Record<string, unknown>).__TAURI_INTERNALS__;
    for (const os of ["mac", "windows", "linux"] as const) {
      vi.unstubAllGlobals();
      platform(os, false); // a browser: the web build
      expect(dictationOs(), os).toBeNull();
    }
  });

  it("the composer has it in the macOS and Windows app, with that OS's shortcut, and not in a browser or on Linux", () => {
    platform("mac", true);
    let w = world();
    expect(w.mic()?.getAttribute("aria-label")).toBe(MAC_LABEL);
    cleanup();
    vi.unstubAllGlobals();
    platform("windows", true);
    w = world();
    expect(w.mic()?.getAttribute("aria-label")).toBe(WINDOWS_LABEL);
    cleanup();
    vi.unstubAllGlobals();
    platform("linux", true);
    w = world();
    expect(w.mic()).toBeNull();
    cleanup();
    vi.unstubAllGlobals();
    delete (window as unknown as Record<string, unknown>).__TAURI_INTERNALS__;
    platform("mac", false);
    w = world();
    expect(w.mic()).toBeNull();
    expect(screen.getByRole("button", { name: "メンションを追加" })).toBeTruthy(); // the row itself is there
  });

  it("with it, the row folds into 「…」 at a wider width (measured: no button under 「送信」)", () => {
    const folds = () => ["絵文字", "メンションを追加", "その他の操作"].map((name) => screen.getByRole("button", { name }).className.match(/@\[[\d.]+rem\]/)?.[0]);
    platform("mac", false);
    world();
    expect(folds()).toEqual(["@[16rem]", "@[16rem]", "@[16rem]"]);
    cleanup();
    vi.unstubAllGlobals();
    platform("mac", true);
    const w = world({ thread: true });
    expect(folds()).toEqual(["@[17.5rem]", "@[17.5rem]", "@[17.5rem]"]);
    expect(w.mic()!.className).toContain("@[17.5rem]:inline-flex");
    cleanup();
    world();
    expect(folds()).toEqual(["@[19.375rem]", "@[19.375rem]", "@[19.375rem]"]);
    expect(screen.getByRole("button", { name: "重要度" }).className).toContain("@[19.375rem]:inline-flex");
  });
});

describe("a click starts the OS's dictation in the input", () => {
  it("Markdown: focuses the text area with the caret at the end, then asks for dictation", async () => {
    platform("mac", true);
    const w = world({ draft: "こんにちは" });
    const box = screen.getByRole("textbox", { name: "メッセージ" }) as HTMLTextAreaElement;
    box.setSelectionRange(0, 0);
    expect(document.activeElement).not.toBe(box);
    w.press(w.mic()!);
    expect(document.activeElement).toBe(box);
    expect([box.selectionStart, box.selectionEnd]).toEqual([5, 5]);
    await waitFor(() => expect(invoke).toHaveBeenCalledExactlyOnceWith("dictation_start", undefined));
    expect(w.draft()).toBe("こんにちは"); // nothing typed by us: the OS types
  });

  it("Markdown: a selection in the focused text area stays (what is said replaces it)", async () => {
    platform("windows", true);
    const w = world({ draft: "abcdef" });
    const box = screen.getByRole("textbox", { name: "メッセージ" }) as HTMLTextAreaElement;
    box.focus();
    box.setSelectionRange(1, 3);
    w.press(w.mic()!);
    expect(document.activeElement).toBe(box);
    expect([box.selectionStart, box.selectionEnd]).toEqual([1, 3]);
    await waitFor(() => expect(invoke).toHaveBeenCalledWith("dictation_start", undefined));
  });

  it("a thread reply's composer has it too", async () => {
    platform("mac", true);
    const w = world({ thread: true, draft: "返信" });
    const box = screen.getByRole("textbox", { name: "スレッドの返信" }) as HTMLTextAreaElement;
    w.press(w.mic()!);
    expect(document.activeElement).toBe(box);
    expect(box.selectionStart).toBe(2);
    await waitFor(() => expect(invoke).toHaveBeenCalledWith("dictation_start", undefined));
  });

  it("rich: focuses the editor with the caret at the end, then asks for dictation", async () => {
    platform("mac", true);
    const w = world({ mode: "rich", draft: "見出し" });
    const dom = await waitFor(() => {
      const el = document.querySelector<HTMLElement>(".rich-editor");
      expect(el).not.toBeNull();
      return el!;
    });
    const editor = (dom as unknown as { editor: Editor }).editor;
    expect(editor.isFocused).toBe(false);
    // Dictation is asked for only once the keyboard is in the editor: TipTap focuses at the next frame, held here.
    const frames: FrameRequestCallback[] = [];
    vi.stubGlobal("requestAnimationFrame", (callback: FrameRequestCallback) => frames.push(callback));
    let focusedWhenAsked: boolean | null = null;
    invoke.mockImplementation(async () => {
      focusedWhenAsked = editor.isFocused;
      return null;
    });
    await act(async () => w.press(w.mic()!));
    await act(() => new Promise((resolve) => setTimeout(resolve, 50)));
    expect(invoke).not.toHaveBeenCalled();
    await act(async () => frames.splice(0).forEach((callback) => callback(performance.now())));
    await waitFor(() => expect(invoke).toHaveBeenCalledWith("dictation_start", undefined));
    expect(focusedWhenAsked).toBe(true);
    expect(editor.isFocused).toBe(true);
    expect(editor.state.selection.from).toBe(editor.state.doc.content.size - 1); // the end of the last paragraph
  });

  it("rich: the selection in the focused editor stays", async () => {
    platform("windows", true);
    const w = world({ mode: "rich", draft: "abcdef" });
    const dom = await waitFor(() => {
      const el = document.querySelector<HTMLElement>(".rich-editor");
      expect(el).not.toBeNull();
      return el!;
    });
    const editor = (dom as unknown as { editor: Editor }).editor;
    act(() => void editor.commands.setTextSelection({ from: 2, to: 4 }));
    act(() => void editor.commands.focus());
    await waitFor(() => expect(editor.isFocused).toBe(true)); // TipTap focuses at the next frame
    await act(async () => w.press(w.mic()!));
    expect([editor.state.selection.from, editor.state.selection.to]).toEqual([2, 4]);
    await waitFor(() => expect(invoke).toHaveBeenCalledWith("dictation_start", undefined));
  });

  it("a failure is said in the error notice", async () => {
    platform("mac", true);
    invoke.mockImplementation(async () => {
      throw "the window is not in front";
    });
    const w = world();
    w.press(w.mic()!);
    await waitFor(() => expect(w.setError).toHaveBeenCalledExactlyOnceWith("音声入力を始められませんでした（the window is not in front）"));
  });

  it("is off while the Markdown preview is shown", () => {
    platform("mac", true);
    const w = world({ draft: "x" });
    fireEvent.click(screen.getByRole("button", { name: "プレビュー" }));
    expect((w.mic() as HTMLButtonElement).disabled).toBe(true);
  });

  it("on a narrow composer it is in 「…」 and starts dictation once the menu has closed", async () => {
    platform("windows", true);
    const w = world({ draft: "abc" });
    const box = screen.getByRole("textbox", { name: "メッセージ" }) as HTMLTextAreaElement;
    fireEvent.pointerDown(screen.getByRole("button", { name: "その他の操作" }), { button: 0, pointerType: "mouse" });
    const entry = await screen.findByRole("menuitem", { name: "音声入力" });
    await act(async () => {
      fireEvent.click(entry);
    });
    await waitFor(() => expect(invoke).toHaveBeenCalledWith("dictation_start", undefined));
    expect(document.activeElement).toBe(box);
    expect(box.selectionStart).toBe(3);
    expect(w.draft()).toBe("abc");
  });
});
