// @vitest-environment jsdom
/**
 * M223 (WIKI.md §34.13): file blocks and outside embeds as a page draws them (ui/CanvasBody.tsx → CanvasFile.tsx, the
 * bookmark of an allowed provider → EmbedCard.tsx: nothing of the provider before 「読み込む」, then a sandboxed frame)
 * and as the 見たまま editor writes them (the `/` items 「ファイル」「動画」「PDF」「埋め込み」, a file dropped, the
 * blocks kept byte for byte). The parsing is the shared fixture's (tests/canvasMarkdown.test.ts `m223`), the matcher's
 * tests/embeds.test.ts.
 */
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import type { Editor } from "@tiptap/core";
import { Slice } from "@tiptap/pm/model";
import { TextSelection } from "@tiptap/pm/state";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { AttachmentOut, UserMe } from "../src/api/types";
import type { AppController } from "../src/state/app";
import { Store } from "../src/sync/store";
import { WikiHub } from "../src/sync/wiki";
import { CanvasBody } from "../src/ui/CanvasBody";
import { COMPACT_QUERY } from "../src/ui/compact";
import { DocPage } from "../src/ui/DocPage";
import { docToPage, pageToDoc } from "../src/ui/pageMarkdown";
import { docsEditorModeOf } from "../src/ui/prefs";
import { FakeWiki, item, uid } from "./wikiFixtures";

vi.setConfig({ testTimeout: 20_000 });

const ME = "0190a2b4-0000-7000-8000-0000000000e1";
const FILE = (n: number) => `0190a2b4-0000-7000-8000-00000000f${String(n).padStart(3, "0")}`;
const YOUTUBE = "https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=90";

beforeEach(() => {
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: query === COMPACT_QUERY ? false : false, addEventListener: () => {}, removeEventListener: () => {} }));
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  const range = Range.prototype as unknown as { getClientRects?: unknown; getBoundingClientRect?: unknown };
  range.getClientRects ??= () => [];
  range.getBoundingClientRect ??= () => new DOMRect();
  (Element.prototype as unknown as { scrollIntoView?: unknown }).scrollIntoView ??= () => {};
  (URL as unknown as { createObjectURL?: unknown }).createObjectURL ??= () => "blob:x";
  (URL as unknown as { revokeObjectURL?: unknown }).revokeObjectURL ??= () => {};
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
  localStorage.clear();
});

const settle = (ms = 30) => act(async () => { await new Promise((resolve) => setTimeout(resolve, ms)); });

function meta(id: string, filename: string, content_type: string, extra: Partial<AttachmentOut> = {}): AttachmentOut {
  return { id, filename, content_type, size_bytes: 2_097_152, width: null, height: null, has_thumbnail: false, preview: null, ...extra } as unknown as AttachmentOut;
}

function fakeController(extra: Record<string, unknown> = {}) {
  const store = new Store();
  const me = { id: ME, username: "me", display_name: "わたし", role: "member", created_at: "", updated_at: "", deactivated_at: null };
  store.upsertUser(me);
  store.setMe({ ...me, docs_editor_mode: null } as unknown as UserMe);
  const previews = new Map<string, unknown>();
  const listeners = new Set<() => void>();
  const asked: string[] = [];
  const controller = {
    store,
    api: { baseUrl: "https://chat.example.ac.jp", wikiBacklinks: async () => [], lookupWikiPages: async () => [], fetchBlob: async () => new Blob(["x"]) },
    engine: null,
    isGuest: false,
    isAdmin: false,
    accountKey: "test",
    setError: () => {},
    setNotice: () => {},
    openPermalink: () => {},
    requestOpenPage: vi.fn(),
    attachmentMeta: async () => null,
    refreshAttachmentMeta: async () => null,
    downloadAttachment: vi.fn(async () => {}),
    copyMessageText: async () => {},
    copyToClipboard: async () => true,
    linkPreviews: previews,
    subscribeLinkPreviews: (listener: () => void) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    linkPreview: (url: string) => {
      asked.push(url);
      return previews.get(url);
    },
    get docsEditorMode() {
      return docsEditorModeOf(store.me);
    },
    ...extra,
  } as unknown as AppController;
  const preview = (url: string, value: unknown) => {
    previews.set(url, value);
    act(() => listeners.forEach((listener) => listener()));
  };
  return { controller, preview, asked };
}

describe("an outside embed in the reader", () => {
  it("nothing of the provider loads before 「読み込む」: its name, the server's title, no picture, no frame", () => {
    const { controller, preview, asked } = fakeController();
    render(<CanvasBody body={`前\n\n${YOUTUBE}\n\n後`} controller={controller} onToggleTask={null} />);
    const card = document.querySelector("[data-embed='youtube']") as HTMLElement;
    expect(card.getAttribute("data-embed-loaded")).toBe("false");
    // The title comes from the server's link preview (asked of our server); its picture is the provider's: never drawn.
    expect(asked).toEqual([YOUTUBE]);
    preview(YOUTUBE, { status: "ok", url: YOUTUBE, title: "研究室紹介の動画", description: "", site_name: "YouTube", image_url: "https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg" });
    expect(card.textContent).toContain("研究室紹介の動画");
    expect(card.textContent).toContain("YouTube · youtube.com");
    expect(card.textContent).toContain("押すまで YouTube には接続しません");
    expect(card.querySelector("iframe")).toBeNull();
    expect(card.querySelector("img")).toBeNull();
    expect(document.querySelector("[data-link-card]")).toBeNull();
  });

  it("「読み込む」 puts in the provider's frame: the embed URL, sandboxed, the origin as its referrer, the table's permissions", () => {
    const { controller } = fakeController();
    render(<CanvasBody body={YOUTUBE} controller={controller} onToggleTask={null} />);
    fireEvent.click(screen.getByRole("button", { name: "読み込む" }));
    const frame = document.querySelector("[data-embed='youtube'] iframe") as HTMLIFrameElement;
    expect(frame.getAttribute("src")).toBe("https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ?autoplay=1&start=90");
    expect(frame.getAttribute("sandbox")).toBe("allow-scripts allow-same-origin allow-presentation allow-popups allow-popups-to-escape-sandbox");
    expect(frame.getAttribute("referrerpolicy")).toBe("strict-origin-when-cross-origin");
    expect(frame.getAttribute("allow")).toBe("autoplay; encrypted-media; fullscreen; picture-in-picture");
    expect(document.querySelector("[data-embed='youtube']")?.getAttribute("data-embed-loaded")).toBe("true");
    // The link to the page itself stays under the frame.
    expect(within(document.querySelector("[data-embed='youtube']") as HTMLElement).getByRole("link", { name: "ブラウザで開く" }).getAttribute("href")).toBe(YOUTUBE);
  });

  it("each provider in its own shape; another site, a channel's page and a URL beside text stay what they were", () => {
    const { controller } = fakeController();
    const body = "https://www.google.com/maps/place/Tokyo+Station/@35.68,139.76,17z\n\nhttps://www.figma.com/design/AbCdEfGhIjKlMnOpQrStUv/Lab-UI?node-id=1-2\n\nhttps://example.com/paper\n\nhttps://www.youtube.com/@kanolab\n\n動画\nhttps://youtu.be/dQw4w9WgXcQ";
    render(<CanvasBody body={body} controller={controller} onToggleTask={null} />);
    expect([...document.querySelectorAll("[data-embed]")].map((el) => el.getAttribute("data-embed"))).toEqual(["google_maps", "figma"]);
    const shape = (id: string) => ((document.querySelector(`[data-embed='${id}'] [style]`) as HTMLElement).style.aspectRatio);
    expect([shape("google_maps"), shape("figma")]).toEqual(["4 / 3", "16 / 9"]);
    expect([...document.querySelectorAll("[data-bookmark]")].map((el) => el.getAttribute("data-bookmark"))).toEqual([
      "https://www.google.com/maps/place/Tokyo+Station/@35.68,139.76,17z",
      "https://www.figma.com/design/AbCdEfGhIjKlMnOpQrStUv/Lab-UI?node-id=1-2",
      "https://example.com/paper",
      "https://www.youtube.com/@kanolab",
    ]);
    expect(document.querySelectorAll("iframe")).toHaveLength(0);
  });
});

describe("a file block in the reader", () => {
  it("by its type: a document's first page, a sound's player, a video that plays in the page, any other file a card", async () => {
    const metas = new Map([
      [FILE(1), meta(FILE(1), "論文.pdf", "application/pdf", { preview: { status: "ready", pages: 12, width: 800, height: 1132 } } as Partial<AttachmentOut>)],
      [FILE(2), meta(FILE(2), "録音.m4a", "audio/mp4", { duration_ms: 65_000 } as Partial<AttachmentOut>)],
      [FILE(3), meta(FILE(3), "実験.mp4", "video/mp4", { width: 1920, height: 1080, duration_ms: 12_000 } as Partial<AttachmentOut>)],
      [FILE(4), meta(FILE(4), "data.zip", "application/zip")],
    ]);
    const { controller } = fakeController({ attachmentMeta: async (id: string) => metas.get(id) ?? null });
    render(<CanvasBody body={[1, 2, 3, 4].map((n) => `[${metas.get(FILE(n))!.filename}](attachment:${FILE(n)})`).join("\n")} controller={controller} onToggleTask={null} />);
    await settle();
    expect([...document.querySelectorAll("[data-file-block]")].map((el) => el.getAttribute("data-file-kind"))).toEqual(["document", "audio", "video", "file"]);
    expect(document.querySelector("[data-file-kind='document'] [data-document-card='ready']")).not.toBeNull();
    expect(document.querySelector("[data-file-kind='audio'] [data-audio-player]")).not.toBeNull();
    const card = document.querySelector("[data-file-kind='file']") as HTMLElement;
    expect(card.textContent).toContain("data.zip");
    expect(card.textContent).toContain("ZIP · 2.0 MB");
    fireEvent.click(card);
    expect(controller.downloadAttachment).toHaveBeenCalledWith(metas.get(FILE(4)));
    // The video: its poster with ▶; pressed, it plays in the page with the browser's controls.
    const video = document.querySelector("[data-file-kind='video']") as HTMLElement;
    expect(video.querySelector("video")).toBeNull();
    fireEvent.click(within(video).getByRole("button", { name: "実験.mp4 を再生" }));
    await settle();
    const player = video.querySelector("video") as HTMLVideoElement;
    expect(player.controls).toBe(true);
    expect(video.querySelector("[data-inline-video]")?.getAttribute("data-inline-video")).toBe("playing");
  });

  it("a label other than the file's name shows both; a file that cannot be read shows only the label", async () => {
    const { controller } = fakeController({ attachmentMeta: async (id: string) => (id === FILE(5) ? meta(FILE(5), "report_v3_final.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet") : null) });
    render(<CanvasBody body={`[集計表](attachment:${FILE(5)})\n[秘密.pdf](attachment:${FILE(6)})`} controller={controller} onToggleTask={null} />);
    await settle();
    const card = document.querySelector(`[data-file-block='${FILE(5)}']`) as HTMLElement;
    expect(card.textContent).toContain("集計表");
    expect(card.textContent).toContain("report_v3_final.xlsx · XLSX · 2.0 MB");
    const gone = document.querySelector(`[data-file-block='${FILE(6)}']`) as HTMLElement;
    expect(gone.getAttribute("data-file-kind")).toBe("unavailable");
    expect(gone.textContent).toBe("このファイルは表示できません秘密.pdf");
  });

  it("a document whose preview is being made is asked for again until it is ready (pages get no events)", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const pending = meta(FILE(7), "slides.pptx", "application/vnd.openxmlformats-officedocument.presentationml.presentation", { preview: { status: "pending" } } as Partial<AttachmentOut>);
    const ready = { ...pending, preview: { status: "ready", pages: 3, width: 800, height: 450 } } as unknown as AttachmentOut;
    const refresh = vi.fn(async () => ready);
    const { controller } = fakeController({ attachmentMeta: async () => pending, refreshAttachmentMeta: refresh });
    render(<CanvasBody body={`[slides.pptx](attachment:${FILE(7)})`} controller={controller} onToggleTask={null} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(10); });
    expect(document.querySelector("[data-document-card='pending']")).not.toBeNull();
    await act(async () => { await vi.advanceTimersByTimeAsync(5_100); });
    expect(refresh).toHaveBeenCalledTimes(1);
    expect(document.querySelector("[data-document-card='ready']")).not.toBeNull();
  });

  it("a message keeps the line as text; in a list it stays the chip", async () => {
    const { controller } = fakeController();
    render(<CanvasBody body={`- [a.pdf](attachment:${FILE(8)})`} controller={controller} onToggleTask={null} />);
    await settle();
    expect(document.querySelector("[data-file-block]")).toBeNull();
    expect(document.querySelector(`[data-file-link='${FILE(8)}']`)).not.toBeNull();
  });
});

describe("the editor's Markdown (pageMarkdown)", () => {
  it("file lines and embeds go through untouched; written anew a file is its line; a link alone on a line keeps a zero-width space", () => {
    const body = `前\n[a.pdf](attachment:${FILE(1)})  \n\n${YOUTUBE}\n\n後`;
    const doc = pageToDoc(body);
    expect(doc.content!.map((node) => node.type)).toEqual(["paragraph", "file", "paragraph", "bookmark", "paragraph", "paragraph"]);
    expect(docToPage(doc)).toBe(body);
    // Written anew: the name cleaned of brackets and line breaks (an empty one is 「file」), the trailing spaces gone.
    const edited = { type: "doc", content: [{ type: "file", attrs: { attachmentId: FILE(1), name: "[報告]\n書" } }, { type: "file", attrs: { attachmentId: FILE(2), name: " " } }] };
    expect(docToPage(edited, () => false)).toBe(`[［報告］ 書](attachment:${FILE(1)})\n[file](attachment:${FILE(2)})`);
    // A paragraph whose line is only a link to a file would read as a file block: the writer keeps it a link.
    const linkLine = { type: "doc", content: [{ type: "paragraph", content: [{ type: "text", text: "a.pdf", marks: [{ type: "link", attrs: { href: `attachment:${FILE(3)}` } }] }] }] };
    const written = docToPage(linkLine, () => false);
    expect(written).toBe(`​[a.pdf](attachment:${FILE(3)})`);
    expect(pageToDoc(written).content!.map((node) => node.type)).toEqual(["paragraph"]);
  });
});

// --- the 見たまま editor --------------------------------------------------------------------------------------------------

async function openPage(body: string, extra: Record<string, unknown> = {}) {
  const api = new FakeWiki();
  const pageId = uid(601);
  api.add(item(pageId, { title: "ページ", my_level: "edit" }), body);
  const hub = new WikiHub({ api, store: new Store(), options: { debounceMs: 10, feedDelayMs: 5, resolveDelayMs: 5 } });
  hub.applyBootstrap({ change_seq: 1 });
  const { controller } = fakeController({ engine: { wiki: hub }, ...extra });
  (controller as unknown as { api: Record<string, unknown> }).api = { ...api, wikiBacklinks: async () => [], lookupWikiPages: async () => [], baseUrl: "https://chat.example.ac.jp", fetchBlob: async () => new Blob(["x"]) };
  render(<DocPage controller={controller} pageId={pageId} onOpenPage={() => {}} onShare={() => {}} onTrash={() => {}} onAddChild={() => {}} />);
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
  return { api, editor, saved, controller };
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
  act(() => editor.view.dispatch(editor.state.tr.setSelection(TextSelection.near(editor.state.doc.resolve(editor.state.doc.content.size)))));
}

const uploaded = (id: string, filename: string) => vi.fn(async (file: File) => ({ id, filename: filename || file.name }));

describe("the 見たまま editor", () => {
  it("opening and leaving a page of file blocks and an embed saves nothing; the embed waits for its button there too", async () => {
    const body = `# 資料\n[a.pdf](attachment:${FILE(1)})\n[b.zip](attachment:${FILE(2)})\n\n${YOUTUBE}\n`;
    const { api, editor } = await openPage(body);
    const types: string[] = [];
    editor.state.doc.forEach((node) => types.push(node.type.name));
    expect(types).toEqual(["heading", "file", "file", "paragraph", "bookmark", "paragraph"]);
    const embed = document.querySelector(".pe-bookmark [data-embed='youtube']") as HTMLElement;
    expect(embed.querySelector("iframe")).toBeNull();
    fireEvent.click(within(embed).getByRole("button", { name: "読み込む" }));
    expect(embed.querySelector("iframe")?.getAttribute("src")).toBe("https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ?autoplay=1&start=90");
    fireEvent.click(screen.getByRole("tab", { name: "閲覧" }));
    await settle(500);
    expect(api.calls.filter((call) => call.startsWith("save"))).toEqual([]);
  });

  it("`/` offers 「ファイル」「動画」「PDF」 and 「埋め込み」; 「ファイル」 uploads the file picked as a file block", async () => {
    const upload = uploaded(FILE(9), "report.zip");
    const { editor, saved } = await openPage("", { uploadCanvasImage: upload });
    type(editor, "/");
    await settle();
    const labels = within(screen.getByRole("listbox", { name: "ブロックを追加" })).getAllByRole("option").map((row) => row.textContent ?? "");
    for (const label of ["ファイル", "動画", "PDF", "埋め込み"]) expect(labels.some((text) => text.startsWith(label))).toBe(true);
    type(editor, "ファイル");
    await settle();
    const picker = document.querySelector("[data-file-picker]") as HTMLInputElement;
    const click = vi.spyOn(picker, "click").mockImplementation(() => {});
    fireEvent.keyDown(editor.view.dom, { key: "Enter" });
    expect(click).toHaveBeenCalled();
    expect(picker.accept).toBe("");
    Object.defineProperty(picker, "files", { value: [new File(["zip"], "report.zip", { type: "application/zip" })], configurable: true });
    fireEvent.change(picker);
    await settle(60);
    expect(upload).toHaveBeenCalledTimes(1);
    expect(await saved()).toBe(`[report.zip](attachment:${FILE(9)})\n`);
  });

  it("「動画」 and 「PDF」 pick only their kind", async () => {
    const { editor } = await openPage("");
    const picker = document.querySelector("[data-file-picker]") as HTMLInputElement;
    vi.spyOn(picker, "click").mockImplementation(() => {});
    type(editor, "/動画");
    await settle();
    fireEvent.keyDown(editor.view.dom, { key: "Enter" });
    expect(picker.accept).toBe("video/*");
    type(editor, "/PDF");
    await settle();
    fireEvent.keyDown(editor.view.dom, { key: "Enter" });
    expect(picker.accept).toBe("application/pdf,.pdf");
  });

  it("「埋め込み」: the box says what the URL will be; Enter puts it in as its line", async () => {
    const { editor, saved } = await openPage("前\n");
    caretAtEnd(editor);
    type(editor, "/埋め込み");
    await settle();
    const rows = within(screen.getByRole("listbox", { name: "ブロックを追加" })).getAllByRole("option");
    fireEvent.mouseDown(rows.find((row) => (row.textContent ?? "").startsWith("埋め込みYouTube"))!);
    const box = document.querySelector("[data-embed-box]") as HTMLFormElement;
    const field = within(box).getByRole("textbox", { name: "埋め込む URL" });
    expect(box.textContent).toContain("YouTube・Vimeo・Google マップ");
    fireEvent.change(field, { target: { value: "https://example.com/x" } });
    expect(box.textContent).toContain("この URL は埋め込めません");
    fireEvent.change(field, { target: { value: "https://vimeo.com/76979871" } });
    expect(box.textContent).toContain("Vimeo として埋め込みます");
    fireEvent.submit(box);
    await settle();
    expect(document.querySelector(".pe-bookmark [data-embed='vimeo']")).not.toBeNull();
    expect(await saved()).toBe("前\n\nhttps://vimeo.com/76979871\n");
  });

  it("a file dropped or pasted that is not a picture goes in as a file block", async () => {
    const upload = uploaded(FILE(10), "");
    const { editor, saved } = await openPage("", { uploadCanvasImage: upload });
    const event = new Event("paste") as ClipboardEvent;
    Object.defineProperty(event, "clipboardData", { value: { files: [new File(["%PDF"], "論文.pdf", { type: "application/pdf" })], getData: () => "" } });
    act(() => {
      editor.view.someProp("handlePaste", (f) => f(editor.view, event, Slice.empty));
    });
    await settle(60);
    expect(await saved()).toBe(`[論文.pdf](attachment:${FILE(10)})\n`);
  });
});
