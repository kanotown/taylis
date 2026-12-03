// @vitest-environment jsdom
/**
 * M156 (WIKI.md §32): the dialect's small extensions as a page draws them (ui/CanvasBody.tsx: a callout's colour, toggle
 * headings, images at their width and alignment, bookmarks, `[[toc]]`, code with 「折り返す」 and 「コピー」, highlights)
 * and as the 見たまま editor edits them (the `/` items, a callout's colour, an image's caption and alignment, a URL pasted
 * as a bookmark or a link, the highlight, a code block's language), each written as the dialect and the rest of the page
 * left as it was. The parsing is the shared fixture's (tests/canvasMarkdown.test.ts, `m156`).
 */
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import type { Editor } from "@tiptap/core";
import { Slice } from "@tiptap/pm/model";
import { TextSelection } from "@tiptap/pm/state";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { UserMe } from "../src/api/types";
import type { AppController } from "../src/state/app";
import { Store } from "../src/sync/store";
import { WikiHub } from "../src/sync/wiki";
import { CanvasBody } from "../src/ui/CanvasBody";
import { COMPACT_QUERY } from "../src/ui/compact";
import { applySlash } from "../src/ui/docEditor";
import { DocPage } from "../src/ui/DocPage";
import { pageHtmlFromPaste } from "../src/ui/pagePaste";
import { docsEditorModeOf } from "../src/ui/prefs";
import { FakeWiki, item, uid } from "./wikiFixtures";

// The editor's chunk loads per test: a busy machine needs more than vitest's 5 s.
vi.setConfig({ testTimeout: 20_000 });

const ME = "0190a2b4-0000-7000-8000-0000000000e1";
const IMG = "0190a2b4-0000-7000-8000-0000000000aa";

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

function fakeController(extra: Record<string, unknown> = {}) {
  const store = new Store();
  const me = { id: ME, username: "me", display_name: "わたし", role: "member", created_at: "", updated_at: "", deactivated_at: null };
  store.upsertUser(me);
  store.setMe({ ...me, docs_editor_mode: null } as unknown as UserMe);
  const copied: string[] = [];
  const previews = new Map<string, unknown>();
  const listeners = new Set<() => void>();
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
    copyMessageText: async (text: string) => {
      copied.push(text);
    },
    copyToClipboard: async (text: string) => {
      copied.push(text);
      return true;
    },
    linkPreviews: previews,
    subscribeLinkPreviews: (listener: () => void) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    linkPreview: (url: string) => previews.get(url),
    get docsEditorMode() {
      return docsEditorModeOf(store.me);
    },
    ...extra,
  } as unknown as AppController;
  const preview = (url: string, value: unknown) => {
    previews.set(url, value);
    act(() => listeners.forEach((listener) => listener()));
  };
  return { controller, copied, preview };
}

describe("the reader (CanvasBody)", () => {
  it("a callout's own colour wins over its icon's; the new colours of the palette", () => {
    const { controller } = fakeController();
    render(<CanvasBody body={"::: callout 💡 tone=purple\na\n:::\n::: callout tone=brown\nb\n:::\n::: callout 💡 tone=teal\nc\n:::"} controller={controller} onToggleTask={null} />);
    expect([...document.querySelectorAll("[data-callout]")].map((el) => el.getAttribute("data-tone"))).toEqual(["purple", "brown", "yellow"]);
  });

  it("a toggle heading is a heading in a closed toggle; the outline and [[toc]] jump to it, opening it", () => {
    const { controller } = fakeController();
    render(<CanvasBody body={"[[toc]]\n# 一\n::: toggle ## 開く見出し\n### 中の見出し\n:::"} controller={controller} onToggleTask={null} />);
    const toggle = document.querySelector("[data-toggle='2']") as HTMLDetailsElement;
    expect(toggle.getAttribute("data-heading")).toBe("2");
    expect(within(toggle.querySelector("summary")!).getByRole("heading", { level: 2 }).textContent).toBe("開く見出し");
    expect(toggle.open).toBe(false);
    const toc = screen.getByRole("navigation", { name: "目次" });
    expect(within(toc).getAllByRole("button").map((b) => b.textContent)).toEqual(["一", "開く見出し", "中の見出し"]);
    fireEvent.click(within(toc).getByRole("button", { name: "中の見出し" }));
    expect(toggle.open).toBe(true);
  });

  it("a page without headings: [[toc]] says how to make one", () => {
    const { controller } = fakeController();
    render(<CanvasBody body={"[[toc]]\n本文"} controller={controller} onToggleTask={null} />);
    expect(document.querySelector("[data-toc]")?.textContent).toBe("見出しを足すと、ここに目次が出ます");
  });

  it("a bookmark shows its link until its card comes; another line keeps it a link", () => {
    const { controller, preview } = fakeController();
    render(<CanvasBody body={"前\n\nhttps://example.com/paper\n\n参考\nhttps://example.com/b"} controller={controller} onToggleTask={null} />);
    const bookmark = document.querySelector("[data-bookmark='https://example.com/paper']") as HTMLElement;
    expect(bookmark.querySelector("a")?.getAttribute("href")).toBe("https://example.com/paper");
    preview("https://example.com/paper", { status: "ok", url: "https://example.com/paper", title: "論文の題", description: "要旨", site_name: "Example", image_url: null });
    expect(bookmark.textContent).toContain("論文の題");
    expect(document.querySelectorAll("[data-bookmark]")).toHaveLength(1);
  });

  it("an image at its width and alignment, its caption under it", async () => {
    const meta = { id: IMG, filename: "図.png", content_type: "image/png", size_bytes: 10, width: 400, height: 200, has_thumbnail: false };
    const { controller } = fakeController({ attachmentMeta: async () => meta });
    (controller as unknown as { api: Record<string, unknown> }).api = { baseUrl: "https://chat.example.ac.jp", fetchBlob: async () => new Blob(["x"]) };
    (URL as unknown as { createObjectURL?: unknown }).createObjectURL ??= () => "blob:x";
    (URL as unknown as { revokeObjectURL?: unknown }).revokeObjectURL ??= () => {};
    render(<CanvasBody body={`![図 1](attachment:${IMG}#w=60&align=center)`} controller={controller} onToggleTask={null} />);
    await settle();
    const frame = document.querySelector("[data-image-align='center']") as HTMLElement;
    expect(frame).toBeTruthy();
    expect((frame.firstElementChild as HTMLElement).style.width).toBe("60%");
    expect(frame.textContent).toContain("図 1");
  });

  it("code: its language, 「折り返す」 (this screen only) and 「コピー」", () => {
    const { controller, copied } = fakeController();
    render(<CanvasBody body={"```python\nprint('a')\n```"} controller={controller} onToggleTask={null} />);
    const block = document.querySelector("[data-code-block='python']") as HTMLElement;
    expect(block.textContent).toContain("Python");
    fireEvent.click(within(block).getByRole("button", { name: "折り返す" }));
    expect(block.querySelector("pre")?.className).toContain("whitespace-pre-wrap");
    fireEvent.click(within(block).getByRole("button", { name: "コピー" }));
    expect(copied).toEqual(["print('a')"]);
  });

  it("a highlight is a mark; a message keeps it as text", () => {
    const { controller } = fakeController();
    render(<CanvasBody body={"大事なのは==締め切り==です"} controller={controller} onToggleTask={null} />);
    expect(document.querySelector("mark[data-highlight]")?.textContent).toBe("締め切り");
  });
});

describe("the Markdown editor's `/` (docEditor.applySlash)", () => {
  it("toggle headings and the table of contents", () => {
    expect(applySlash({ text: "/", start: 1, end: 1 }, 0, "toggleH2").state).toEqual({ text: "::: toggle ## \n\n:::", start: 14, end: 14 });
    expect(applySlash({ text: "/\n後", start: 1, end: 1 }, 0, "toc").state).toEqual({ text: "[[toc]]\n後", start: 8, end: 8 });
    expect(applySlash({ text: "/", start: 1, end: 1 }, 0, "toc").state).toEqual({ text: "[[toc]]\n", start: 8, end: 8 });
  });
});

describe("HTML pasted from Notion (pagePaste)", () => {
  it("a callout's colour and a toggle heading", () => {
    const html = pageHtmlFromPaste('<figure class="block-color-blue_background callout"><div class="icon">💡</div><div><p>注意</p></div></figure><details><summary><h2>詳細</h2></summary><p>中身</p></details><p><mark class="highlight-yellow_background">印</mark></p>');
    expect(html).toContain('data-color="blue"');
    expect(html).toContain('data-heading="2"');
    expect(html).toContain("<mark");
  });
});

// --- the 見たまま editor --------------------------------------------------------------------------------------------------

async function openPage(body: string) {
  const api = new FakeWiki();
  const pageId = uid(601);
  api.add(item(pageId, { title: "ページ", my_level: "edit" }), body);
  const hub = new WikiHub({ api, store: new Store(), options: { debounceMs: 10, feedDelayMs: 5, resolveDelayMs: 5 } });
  hub.applyBootstrap({ change_seq: 1 });
  const { controller, copied } = fakeController({ engine: { wiki: hub } });
  (controller as unknown as { api: Record<string, unknown> }).api = { ...api, wikiBacklinks: async () => [], lookupWikiPages: async () => [], baseUrl: "https://chat.example.ac.jp" };
  render(<DocPage controller={controller} pageId={pageId} onOpenPage={() => {}} onShare={() => {}} onTrash={() => {}} onAddChild={() => {}} />);
  await settle(60);
  fireEvent.click(screen.getByRole("tab", { name: "編集" }));
  const dom = await screen.findByRole("textbox", { name: "ページの本文" }, { timeout: 4000 });
  await settle();
  const editor = (dom as unknown as { editor: Editor }).editor;
  // The next body the page saves (the editor writes after 300 ms, the loop saves after its own pause; a busy machine
  // takes longer, so this waits for the change rather than a fixed time).
  let last = body;
  const saved = async () => {
    for (let k = 0; k < 80 && api.bodies.get(pageId) === last; k++) await settle(50);
    await settle(80);
    last = api.bodies.get(pageId) ?? last;
    return last;
  };
  return { api, pageId, editor, saved, copied };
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

function caretAt(editor: Editor, pos: number) {
  act(() => editor.view.dispatch(editor.state.tr.setSelection(TextSelection.near(editor.state.doc.resolve(pos)))));
}

function paste(editor: Editor, text: string) {
  const event = new Event("paste") as ClipboardEvent;
  Object.defineProperty(event, "clipboardData", { value: { files: [], getData: (type: string) => (type === "text/plain" ? text : "") } });
  act(() => {
    editor.view.someProp("handlePaste", (f) => f(editor.view, event, Slice.empty));
  });
}

const PAGE = `# 題\n\n::: callout ⚠️ tone=blue\n注意\n:::\n::: toggle ## 開く\n中\n:::\n![図](attachment:${IMG}#w=50&x=1)\n\nhttps://example.com/p\n\n[[toc]]\n==印== と a\\=b\n\`\`\`ts\nconst a = 1;\n\`\`\``;

describe("the 見たまま editor", () => {
  it("opening and leaving a page of every new block saves nothing", async () => {
    const { api, editor } = await openPage(PAGE);
    const types: string[] = [];
    editor.state.doc.forEach((node) => types.push(node.type.name));
    expect(types).toEqual(["heading", "paragraph", "callout", "toggle", "image", "paragraph", "bookmark", "paragraph", "toc", "paragraph", "codeBlock"]);
    fireEvent.click(screen.getByRole("tab", { name: "閲覧" }));
    await settle(500);
    expect(api.calls.filter((call) => call.startsWith("save"))).toEqual([]);
  });

  it("「トグル見出し 2」 from `/`: a toggle heading, written `::: toggle ## …`", async () => {
    const { editor, saved } = await openPage("");
    type(editor, "/トグル見出し");
    await settle();
    expect(within(screen.getByRole("listbox", { name: "ブロックを追加" })).getAllByRole("option").map((row) => row.textContent?.slice(0, 8))).toEqual(["トグル見出し 1", "トグル見出し 2", "トグル見出し 3"]);
    fireEvent.keyDown(editor.view.dom, { key: "ArrowDown" });
    fireEvent.keyDown(editor.view.dom, { key: "Enter" });
    type(editor, "題");
    expect(await saved()).toBe("::: toggle ## 題\n:::");
  });

  it("「目次」 from `/` lists the headings as they are typed", async () => {
    const { editor, saved } = await openPage("# 一");
    caretAt(editor, editor.state.doc.content.size);
    act(() => editor.commands.splitBlock());
    type(editor, "/目次");
    await settle();
    fireEvent.keyDown(editor.view.dom, { key: "Enter" });
    await settle(40);
    expect(within(document.querySelector(".pe-toc") as HTMLElement).getAllByRole("button").map((b) => b.textContent)).toEqual(["一"]);
    expect(await saved()).toBe("# 一\n[[toc]]\n");
  });

  it("a callout's colour from its icon's box: only its opener is written", async () => {
    const { editor, saved } = await openPage("::: callout ⚠️\n注意\n:::\n後");
    fireEvent.click(document.querySelector(".pe-callout-icon") as HTMLElement);
    fireEvent.click(screen.getByRole("menuitemradio", { name: "緑" }));
    expect(editor.state.doc.firstChild?.attrs.color).toBe("green");
    expect(await saved()).toBe("::: callout ⚠️ tone=green\n注意\n:::\n後");
  });

  it("an image's caption and alignment from its block; the pieces of the fragment it does not know stay", async () => {
    const { saved } = await openPage(`前\n![](attachment:${IMG}#x=1)\n後`);
    const caption = screen.getByRole("textbox", { name: "キャプション" }) as HTMLInputElement;
    fireEvent.focus(caption);
    fireEvent.change(caption, { target: { value: "図 2 の説明" } });
    fireEvent.blur(caption);
    fireEvent.click(screen.getByRole("button", { name: "中央に置く" }));
    expect(await saved()).toBe(`前\n![図 2 の説明](attachment:${IMG}#align=center&x=1)\n後`);
  });

  it("a URL pasted alone on an empty line is a bookmark; 「リンク」 makes it a link that stays one", async () => {
    const { editor, saved } = await openPage("参考\n");
    caretAt(editor, editor.state.doc.content.size - 1);
    paste(editor, "https://example.com/paper");
    expect(editor.state.doc.child(1).type.name).toBe("bookmark");
    const menu = screen.getByRole("menu", { name: "貼り付け方" });
    expect(await saved()).toBe("参考\n\nhttps://example.com/paper\n");
    fireEvent.click(within(menu).getByRole("menuitemradio", { name: "リンク" }));
    expect(editor.state.doc.child(1).type.name).toBe("paragraph");
    // Beside the line above it, a URL line is a link already: written as it is.
    expect(await saved()).toBe("参考\nhttps://example.com/paper\n");
  });

  it("⌘⇧H (Ctrl+Shift+H here) highlights the selection: `==…==`", async () => {
    const { editor, saved } = await openPage("大事な点");
    act(() => editor.view.dispatch(editor.state.tr.setSelection(TextSelection.create(editor.state.doc, 1, 3))));
    fireEvent.keyDown(editor.view.dom, { key: "h", ctrlKey: true, shiftKey: true });
    expect(await saved()).toBe("==大事==な点");
  });

  it("a code block's language from its bar; 「コピー」 copies its text", async () => {
    const { editor, saved, copied } = await openPage("```\nx = 1\n```");
    const bar = document.querySelector(".pe-code-bar") as HTMLElement;
    fireEvent.change(within(bar).getByRole("combobox", { name: "言語" }), { target: { value: "python" } });
    expect(editor.state.doc.firstChild?.attrs.language).toBe("python");
    fireEvent.click(within(bar).getByRole("button", { name: "コピー" }));
    expect(copied).toEqual(["x = 1"]);
    expect(await saved()).toBe("```python\nx = 1\n```");
  });
});
