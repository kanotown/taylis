// @vitest-environment jsdom
/**
 * M222 (WIKI.md §34.3-3): page-only views in an embedded database (Notion's linked views). The embed asks for its view by
 * name (`?view=`); on a page being edited, ⋯ 「このページだけのビューを作る」 saves what the embed shows as a view of this page
 * and points the embed at it; this page's own view shows 「このページだけ」, is saved, renamed and deleted by the page's
 * editor (not only the database's); a read-only page and another page's view (a duplicated page) offer no more than a
 * copy. The editor writes the embed's new `#view=`.
 */
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { Editor, type JSONContent } from "@tiptap/core";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { DatabaseOut, DbProperty, DbRowQuery, DbRowQueryOut, DbView, DbViewIn } from "../src/api/types";
import type { AppController } from "../src/state/app";
import { Store } from "../src/sync/store";
import { DatabaseEmbed } from "../src/ui/CanvasBody";
import { COMPACT_QUERY } from "../src/ui/compact";
import { createPageDocument } from "../src/ui/pageEditorDoc";
import { editorMarkdown, type PageEditorHost, pageExtensions, PortalRegistry, SourceMap } from "../src/ui/pageEditorSchema";
import { viewBody } from "../src/ui/wikiDb";

beforeEach(() => {
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: query === COMPACT_QUERY ? false : false, addEventListener: () => {}, removeEventListener: () => {} }));
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
});

const settle = (ms = 40) => act(async () => { await new Promise((resolve) => setTimeout(resolve, ms)); });

const DB = "0199a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b";
const HOST = "0199a1b2-0000-7000-8000-0000000000a1";
const OTHER = "0199a1b2-0000-7000-8000-0000000000a2";
const PROPS: DbProperty[] = [{ id: "title", name: "", type: "title", options: [], number_format: null, relation: null, status: false }];
const view = (id: string, name: string, host: string | null = null): DbView => ({
  id, name, type: "table", columns: [], sort: [], filter: null, date_prop_id: null, group_by: null, cover: "body", card_size: "medium", calcs: {},
  host_page_id: host,
});

function setup(stored: DbView[], viewId: string, onView?: (viewId: string | null) => void) {
  let views = [...stored];
  const database = (asked: string | null | undefined): DatabaseOut => ({
    page_id: DB, schema_version: 1, properties: PROPS, my_level: "view", row_count: 1, locked: false,
    // The server's answer: the database's own views, and the page-only view asked for.
    views: views.filter((v) => !v.host_page_id || v.id === asked),
    limits: { rows: 5000, properties: 50, options: 200, views: 20, page_views: 100 },
  });
  const api = {
    wikiDatabase: vi.fn(async (_id: string, asked?: string | null) => database(asked)),
    queryWikiRows: vi.fn(async (_id: string, _q: DbRowQuery): Promise<DbRowQueryOut> => ({ rows: [], refs: [], total: 0, next_cursor: null, schema_version: 1 })),
    putWikiView: vi.fn(async (_id: string, id: string, body: DbViewIn) => {
      const saved = { ...view(id, body.name ?? ""), ...body, id } as DbView;
      views = [...views.filter((v) => v.id !== id), saved];
      return database(body.host_page_id ? id : null);
    }),
    deleteWikiView: vi.fn(async (_id: string, id: string) => {
      views = views.filter((v) => v.id !== id);
      return database(null);
    }),
  };
  const controller = { store: new Store(), api, engine: null, isGuest: false, setError: vi.fn(), setNotice: () => {}, requestOpenPage: () => {} } as unknown as AppController;
  render(<DatabaseEmbed controller={controller} pageId={DB} viewId={viewId} hostPageId={HOST} onView={onView} />);
  return { api, controller };
}

async function openMore() {
  fireEvent.keyDown(screen.getByRole("button", { name: "その他" }), { key: "Enter" });
  await settle();
}

describe("a page-only view in an embed", () => {
  it("an editable page makes one from what its embed shows and points the embed at it", async () => {
    const onView = vi.fn();
    const { api } = setup([view("v1", "すべて")], "v1", onView);
    await settle();
    expect(api.wikiDatabase).toHaveBeenCalledWith(DB, "v1");
    expect(document.querySelector("[data-page-view]")).toBeNull();
    await openMore();
    expect(screen.queryByRole("menuitem", { name: "このページだけのビューを削除" })).toBeNull();
    fireEvent.click(screen.getByRole("menuitem", { name: "このページだけのビューを作る" }));
    await settle();
    expect(api.putWikiView).toHaveBeenCalledTimes(1);
    const [database, id, body] = api.putWikiView.mock.calls[0]!;
    expect(database).toBe(DB);
    expect(body).toMatchObject({ name: "すべて", type: "table", host_page_id: HOST });
    expect(onView).toHaveBeenCalledWith(id);
    // The database's own tabs never remember a page's view as the one to open with.
    expect(Object.keys(localStorage).filter((k) => k.startsWith("wikidb:view:"))).toEqual([]);
  });

  it("this page's view: 「このページだけ」, renamed and deleted by the page's editor", async () => {
    const onView = vi.fn();
    const { api } = setup([view("v1", "すべて"), view("pv1", "下書き", HOST)], "pv1", onView);
    await settle();
    expect(api.wikiDatabase).toHaveBeenCalledWith(DB, "pv1");
    const badge = document.querySelector("[data-page-view]") as HTMLElement;
    expect(badge.textContent).toBe("このページだけ");
    expect(badge.getAttribute("title")).toContain("データベースのタブには出ません");
    expect(document.querySelector("[data-embed-view]")?.textContent).toContain("下書き");
    await openMore();
    expect(screen.queryByRole("menuitem", { name: "このページだけのビューを作る" })).toBeNull();
    fireEvent.click(screen.getByRole("menuitem", { name: "ビューの名前を変更" }));
    await settle();
    fireEvent.change(screen.getByLabelText("ビューの名前"), { target: { value: "下書きだけ" } });
    fireEvent.click(screen.getByRole("button", { name: "保存" }));
    await settle();
    // Saved by someone who reads the database only: the page's view stays the page's.
    expect(api.putWikiView).toHaveBeenCalledWith(DB, "pv1", expect.objectContaining({ name: "下書きだけ", host_page_id: HOST }));
    await openMore();
    fireEvent.click(screen.getByRole("menuitem", { name: "このページだけのビューを削除" }));
    await settle();
    expect(api.deleteWikiView).toHaveBeenCalledWith(DB, "pv1");
    expect(onView).toHaveBeenCalledWith(null);
  });

  it("a page read only, and another page's view, offer no more than a copy", async () => {
    setup([view("v1", "すべて"), view("pv1", "下書き", HOST)], "pv1");
    await settle();
    expect(document.querySelector("[data-page-view]")).toBeTruthy();
    await openMore();
    expect(screen.queryByRole("menuitem", { name: "このページだけのビューを作る" })).toBeNull();
    expect(screen.queryByRole("menuitem", { name: "このページだけのビューを削除" })).toBeNull();
    cleanup();

    const onView = vi.fn();
    const { api } = setup([view("v1", "すべて"), view("pv9", "よそ", OTHER)], "pv9", onView);
    await settle();
    expect(document.querySelector("[data-page-view]")).toBeTruthy();
    await openMore();
    expect(screen.queryByRole("menuitem", { name: "このページだけのビューを削除" })).toBeNull();
    fireEvent.click(screen.getByRole("menuitem", { name: "このページだけのビューを作る" }));
    await settle();
    const [, id, body] = api.putWikiView.mock.calls[0]!;
    expect(id).not.toBe("pv9");
    expect(body).toMatchObject({ name: "よそ", host_page_id: HOST });
    expect(onView).toHaveBeenCalledWith(id);
  });

  it("a view's body keeps its page only when it has one (a server before M222 is never sent the key)", () => {
    expect(viewBody(view("pv1", "x", HOST)).host_page_id).toBe(HOST);
    expect("host_page_id" in viewBody(view("v1", "x"))).toBe(false);
  });
});

function fakeHost(): PageEditorHost {
  return {
    portals: new PortalRegistry(),
    sources: new SourceMap(),
    render: { pageLink: () => null, emoji: () => null, image: () => null, file: () => null, embed: () => null, bookmark: () => null, math: () => null, inlineMath: () => null, date: () => null, calloutIcon: () => null },
    imageBlock: () => null,
    toc: () => null,
    setEmbedView: () => {},
    copyText: () => {},
    mentionLabel: (md) => md,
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

describe("the editor's embed", () => {
  it("points at another view: only its line changes, the label and the other lines stay", () => {
    const host = fakeHost();
    let setView: ((viewId: string | null) => void) | undefined;
    host.render.embed = (_pageId, _viewId, set) => { setView = set; return null; };
    const moves: Array<[number | undefined, string | null]> = [];
    let editor: Editor | null = null;
    host.setEmbedView = (getPos, viewId) => {
      const pos = getPos();
      moves.push([pos, viewId]);
      const node = pos === undefined ? null : editor!.state.doc.nodeAt(pos);
      if (pos !== undefined && node) editor!.view.dispatch(editor!.state.tr.setNodeMarkup(pos, undefined, { ...node.attrs, viewId }));
    };
    const body = `前の行\r\n\r\n![表の名前](page:${DB.toUpperCase()}#view=v1)\r\n\r\n後の行\r\n`;
    editor = new Editor({ element: document.createElement("div"), extensions: pageExtensions(host), content: createPageDocument(body, host.isEmoji) as JSONContent });
    host.sources.add(editor.state.doc);
    expect(editorMarkdown(editor.state.doc, host.sources).text).toBe(body);
    expect(setView).toBeTypeOf("function");
    setView!("n0123456789abcdef0123");
    expect(moves[0]![0]).toBeTypeOf("number");
    const written = editorMarkdown(editor.state.doc, host.sources).text;
    expect(written).toContain("![表の名前](page:");
    expect(written).toContain("#view=n0123456789abcdef0123)");
    expect(written.startsWith("前の行\r\n\r\n") && written.endsWith("\r\n\r\n後の行\r\n")).toBe(true);
    setView!(null);
    expect(editorMarkdown(editor.state.doc, host.sources).text).not.toContain("#view=");
    editor.destroy();
  });
});
