// @vitest-environment jsdom
/**
 * M230 (WIKI.md §34.26): text colours `{red}…{/}` and background colours `=={red}…==` as a page draws them (CanvasBody,
 * the exported HTML), as the 見たまま editor reads and writes them (pageMarkdown / richMarkdown: untouched lines keep
 * their bytes, edited ones are written in the canonical form), the colour menu (「A ▾」, 「最近使った色」), ⌘⇧H that
 * stays the yellow marker, HTML pasted from Notion and from other apps, and the palette (app.css and textColors.ts
 * against apps/shared/inline-format.json). The tokens are the shared cases' (tests/inlineFormat.test.ts).
 */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import type { Editor } from "@tiptap/core";
import { TextSelection } from "@tiptap/pm/state";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { UserMe } from "../src/api/types";
import type { AppController } from "../src/state/app";
import { Store } from "../src/sync/store";
import { WikiHub } from "../src/sync/wiki";
import { CanvasBody } from "../src/ui/CanvasBody";
import { outline } from "../src/ui/canvasText";
import { COMPACT_QUERY } from "../src/ui/compact";
import { DocPage } from "../src/ui/DocPage";
import { DOC_CSS, DOC_THEMED_CSS } from "../src/ui/docExportHtml";
import { canonicalPage, docToPage, pageToDoc, type RichNode, shapeOf } from "../src/ui/pageMarkdown";
import { cssColorName, pageHtmlFromPaste, pasteColor } from "../src/ui/pagePaste";
import { docsEditorModeOf } from "../src/ui/prefs";
import { serializeLine } from "../src/ui/richMarkdown";
import { recentColor, recentWrap, rememberColor, TEXT_PALETTE } from "../src/ui/textColors";
import { FakeWiki, item, uid } from "./wikiFixtures";

vi.setConfig({ testTimeout: 20_000 });

const ME = "0190a2b4-0000-7000-8000-0000000000e1";
const PERSON = "0190a2b4-0000-7000-8000-0000000000dd";
const shared = JSON.parse(readFileSync(resolve(__dirname, "../../shared/inline-format.json"), "utf8")) as {
  color: { names: string[]; palette: Record<string, { text: { light: string; dark: string }; background: { light: string; dark: string } }> };
};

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
  store.upsertUser({ ...me, id: PERSON, username: "hanako", display_name: "花子" });
  store.setMe({ ...me, docs_editor_mode: null } as unknown as UserMe);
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
    copyToClipboard: async () => true,
    linkPreviews: new Map(),
    subscribeLinkPreviews: () => () => {},
    linkPreview: () => undefined,
    get docsEditorMode() {
      return docsEditorModeOf(store.me);
    },
    ...extra,
  } as unknown as AppController;
  return { controller };
}

// --- the palette ------------------------------------------------------------------------------------------------------

describe("the palette (apps/shared/inline-format.json color.palette)", () => {
  it("textColors.ts has the shared values", () => {
    expect(Object.keys(TEXT_PALETTE)).toEqual(shared.color.names);
    expect(TEXT_PALETTE).toEqual(shared.color.palette);
  });

  it("app.css declares them for the light theme and both dark blocks", () => {
    const css = readFileSync(resolve(__dirname, "../src/app.css"), "utf8").toLowerCase();
    for (const [name, colors] of Object.entries(shared.color.palette)) {
      expect(css, name).toContain(`--tc-${name}: ${colors.text.light.toLowerCase()};`);
      expect(css, name).toContain(`--tb-${name}: ${colors.background.light.toLowerCase()};`);
      expect(css.split(`--tc-${name}: ${colors.text.dark.toLowerCase()};`).length - 1, name).toBe(2);
      expect(css.split(`--tb-${name}: ${colors.background.dark.toLowerCase()};`).length - 1, name).toBe(2);
      expect(css).toContain(`.tc[data-color="${name}"] { color: var(--tc-${name}); }`);
      expect(css).toContain(`mark.hl[data-color="${name}"] { background: var(--tb-${name}); }`);
    }
  });

  it("the exported HTML draws them in light colours; the public page's themed sheet follows the app's tokens", () => {
    expect(DOC_CSS).toContain("--tc-red: #C23E39;");
    expect(DOC_CSS).toContain('.taylis-doc .tc[data-color="red"] { color: var(--tc-red); }');
    expect(DOC_CSS).toContain('.taylis-doc mark.hl[data-color="blue"] { background: var(--tb-blue); }');
    expect(DOC_THEMED_CSS).toContain("--tc-red: inherit;");
    expect(DOC_THEMED_CSS).toContain("--tb-gray: inherit;");
  });
});

// --- the reader -------------------------------------------------------------------------------------------------------

describe("the reader (CanvasBody)", () => {
  it("a text colour over what it holds (bold, a link, a mention), a background colour, the marker unchanged", () => {
    const { controller } = fakeController();
    render(<CanvasBody body={`これは{red}**重要** と [リンク](https://example.com) と <@${PERSON}>{/}です\n=={blue}背景== と ==印==`} controller={controller} onToggleTask={null} />);
    const span = document.querySelector('.tc[data-color="red"]') as HTMLElement;
    expect(span.textContent).toBe("重要 と リンク と @花子");
    expect(span.querySelector("strong")?.textContent).toBe("重要");
    expect(span.querySelector("a")?.getAttribute("href")).toBe("https://example.com");
    const marks = [...document.querySelectorAll("mark.hl")].map((el) => [el.textContent, el.getAttribute("data-color")]);
    expect(marks).toEqual([["背景", "blue"], ["印", null]]);
  });

  it("a heading's colour reads as its text in the outline; braces that are not a colour stay text", () => {
    expect(outline("# {brown}見出し{/} と {teal}x{/}").map((entry) => entry.text)).toEqual(["見出し と {teal}x{/}"]);
    const { controller } = fakeController();
    render(<CanvasBody body={"{teal}x{/} \\{red}y{/}"} controller={controller} onToggleTask={null} />);
    expect(document.querySelector(".tc")).toBeNull();
    expect(document.body.textContent).toContain("{teal}x{/} {red}y{/}");
  });
});

// --- reading and writing ----------------------------------------------------------------------------------------------

const textNode = (text: string, ...marks: Array<{ type: string; attrs?: Record<string, unknown> }>): RichNode => (marks.length ? { type: "text", text, marks } : { type: "text", text });
const color = (name: string) => ({ type: "textColor", attrs: { color: name } });

describe("the 見たまま editor's Markdown (pageMarkdown, richMarkdown)", () => {
  const LINES = [
    "これは{red}重要{/}です",
    `{blue}**太字** と [リンク](https://example.com) と <@${PERSON}>{/}`,
    "=={red}背景== と ==x==",
    "{green} 緑 {/}{red}`x`{/}{purple}$x${/}",
    "- {orange}_斜体_{/} と {pink}[https://example.com/a](https://example.com/a){/}",
    "# {brown}見出し{/}",
    "| {red}a{/} | =={blue}b== |\n| --- | --- |",
    "{gray}<@date:2026-12-04>{/} と {yellow}[ページ](page:0190a2b4-0000-7000-8000-0000000000cc){/}",
  ];

  it("reads colours as marks (no line falls back to raw Markdown) and writes them back byte for byte", () => {
    for (const body of LINES) {
      const doc = pageToDoc(body);
      const types = JSON.stringify(doc);
      expect(types, body).not.toContain("rawMarkdown");
      expect(docToPage(doc), body).toBe(body);
      // The canonical form is the same text (these lines are canonical already).
      expect(canonicalPage(doc), body).toBe(body);
    }
  });

  it("the marks the editor holds: textColor over other marks and atoms, the highlight's colour", () => {
    const shapes = (body: string) => (pageToDoc(body).content ?? []).map(shapeOf)[0]!.content;
    expect(shapes("{red}**a**b{/}")).toEqual([textNode("a", { type: "bold" }, color("red")), textNode("b", color("red"))]);
    expect(shapes("=={red}x== ==y==")).toEqual([textNode("x", { type: "highlight", attrs: { color: "red" } }), textNode(" "), textNode("y", { type: "highlight" })]);
    const mention = shapes(`{blue}<@${PERSON}>{/}`)![0]!;
    expect(mention.type).toBe("mention");
    expect(mention.marks).toEqual([color("blue")]);
    // A highlight inside a text colour keeps only its own colour (one colour to a run).
    expect(shapes("{red}a==x=={/}")).toEqual([textNode("a", color("red")), textNode("x", { type: "highlight" })]);
  });

  it("writes edited runs: one span over a run, colours side by side, spaces inside, a link never bare inside a span", () => {
    expect(serializeLine([textNode("赤", color("red")), textNode("太", { type: "bold" }, color("red")), textNode("と"), textNode("青", color("blue"))], true)).toBe("{red}赤**太**{/}と{blue}青{/}");
    expect(serializeLine([textNode(" a ", color("green"))], true)).toBe("{green} a {/}");
    expect(serializeLine([textNode("https://example.com/a", { type: "link", attrs: { href: "https://example.com/a" } }, color("pink"))], true)).toBe("{pink}[https://example.com/a](https://example.com/a){/}");
    expect(serializeLine([textNode("x", { type: "highlight", attrs: { color: "purple" } })], true)).toBe("=={purple}x==");
    // Messages have no colours: the text alone.
    expect(serializeLine([textNode("赤", color("red"))], false)).toBe("赤");
  });

  it("escapes what would read as a colour: typed braces, a closer in a span, a marker that starts with a name", () => {
    const typed = serializeLine([textNode("{red}x{/} と {/}")], true);
    expect(typed).toBe("\\{red}x{/} と {/}");
    expect(pageToDoc(typed).content![0]!.content).toEqual([textNode("{red}x{/} と {/}")]);
    expect(serializeLine([textNode("a{/}b", color("red"))], true)).toBe("{red}a\\{/}b{/}");
    expect(serializeLine([textNode("a{/}b", { type: "bold" }, color("red"))], true)).toBe("{red}**a\\{/}b**{/}");
    expect(serializeLine([textNode("{red}x", { type: "highlight" })], true)).toBe("==\\{red}x==");
  });

  it("2,000 random runs of coloured text read back with every character and, where written, their colours", () => {
    let seed = 230;
    const next = () => ((seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648);
    const pick = <T,>(list: readonly T[]) => list[Math.floor(next() * list.length)]!;
    // (No URL and no backslash here: a URL runs on into the punctuation typed after it, and a backslash before a mark's sign
    // inside emphasis loses itself, whatever the colours — limits older than M230; a backslash before a colour's sign is
    // the case below.)
    const bits = ["a", "字", " ", "{", "}", "/", "{red}", "{/}", "{teal}", "*", "_", "=", "==", "`", "$", "x_y", "@", "<", "[", "]"];
    const plainOf = (nodes: readonly RichNode[]) => nodes.map((node) => node.text ?? "").join("");
    for (let k = 0; k < 2000; k++) {
      const nodes: RichNode[] = [];
      for (let n = 1 + Math.floor(next() * 4); n > 0; n--) {
        let text = "";
        for (let c = 1 + Math.floor(next() * 4); c > 0; c--) text += pick(bits);
        const marks: Array<{ type: string; attrs?: Record<string, unknown> }> = [];
        const format = pick(["", "", "bold", "italic", "strike", "code", "highlight"]);
        if (format === "highlight") marks.push({ type: "highlight", attrs: { color: pick([null, "red", "blue"]) } });
        else if (format) marks.push({ type: format });
        if (format !== "highlight" && next() < 0.6) marks.push(color(pick(["red", "blue", "green"])));
        nodes.push(marks.length ? { type: "text", text, marks } : { type: "text", text });
      }
      const line = serializeLine(nodes, true);
      expect(line.includes("\n"), line).toBe(false);
      const read = pageToDoc(line).content ?? [];
      const back = read.length === 1 && read[0]!.type === "paragraph" ? (read[0]!.content ?? []) : null;
      if (!back) continue; // a line that reads as a block (a list, a heading) is the writer's job a level up
      // No character is lost or gained (zero-width spaces aside), and the line is written the same again.
      expect(plainOf(back).replace(/​/g, ""), JSON.stringify(nodes)).toBe(plainOf(nodes).replace(/​/g, ""));
      expect(serializeLine(back, true), JSON.stringify(nodes)).toBe(line);
    }
  });

  it("what a span cannot hold is written without its colour (a closer in code, a backslash before an opener)", () => {
    expect(serializeLine([textNode("a{/}b", { type: "code" }, color("red"))], true)).toBe("`a{/}b`");
    const written = serializeLine([textNode("a\\"), textNode("b", color("red"))], true);
    expect(pageToDoc(written).content![0]!.content!.map((node) => node.text).join("")).toBe("a\\b");
  });
});

// --- pasted HTML --------------------------------------------------------------------------------------------------------

describe("HTML pasted (pagePaste)", () => {
  const el = (html: string) => {
    const doc = new DOMParser().parseFromString(html, "text/html");
    return doc.body.firstElementChild!;
  };

  it("Notion's classes, its palette's CSS values (both palettes, light and dark), and the editor's own", () => {
    expect(pasteColor(el('<mark class="highlight-red">x</mark>'), "text")).toBe("red");
    expect(pasteColor(el('<mark class="highlight-red">x</mark>'), "background")).toBeNull();
    expect(pasteColor(el('<mark class="highlight-blue_background">x</mark>'), "background")).toBe("blue");
    expect(pasteColor(el('<span class="highlight-default">x</span>'), "text")).toBeNull();
    expect(pasteColor(el('<span style="color:rgba(120, 119, 116, 1)">x</span>'), "text")).toBe("gray");
    expect(pasteColor(el('<span style="color:#9B9A97">x</span>'), "text")).toBe("gray");
    expect(pasteColor(el('<span style="background-color:rgb(251, 243, 219)">x</span>'), "background")).toBe("yellow");
    expect(pasteColor(el('<span class="tc" data-color="pink">x</span>'), "text")).toBe("pink");
    expect(pasteColor(el('<mark class="pe-highlight hl" data-color="pink">x</mark>'), "background")).toBe("pink");
  });

  it("other apps' colours by their hue; black, white, grays and transparent are none", () => {
    expect(cssColorName("#ff0000", "text")).toBe("red");
    expect(cssColorName("rgb(17, 85, 204)", "text")).toBe("blue");
    expect(cssColorName("#38761d", "text")).toBe("green");
    expect(cssColorName("#ff9900", "text")).toBe("orange");
    expect(cssColorName("#783f04", "text")).toBe("brown");
    expect(cssColorName("#7f6000", "text")).toBe("brown");
    expect(cssColorName("#9900ff", "text")).toBe("purple");
    expect(cssColorName("yellow", "background")).toBe("yellow");
    for (const none of ["#000000", "#434343", "#ffffff", "transparent", "rgba(255, 0, 0, 0.1)", "inherit"]) expect(cssColorName(none, "text"), none).toBeNull();
    expect(cssColorName("#fefefe", "background")).toBeNull();
    expect(pasteColor(el('<span style="font-weight:700;color:#000000;background-color:transparent">x</span>'), "text")).toBeNull();
    expect(pasteColor(el('<span style="font-weight:700;color:#000000;background-color:transparent">x</span>'), "background")).toBeNull();
  });

  it("a Notion block's colour goes over its line's text (a callout's stays its tone)", () => {
    const html = pageHtmlFromPaste('<p class="block-color-red">赤い<strong>段落</strong></p><h2 class="block-color-blue_background">見出し</h2><figure class="block-color-gray_background callout"><div class="icon">💡</div><div><p>注意</p></div></figure>');
    expect(html).toContain('<p class="block-color-red"><span class="tc" data-color="red">赤い<strong>段落</strong></span></p>');
    expect(html).toContain('<mark data-color="blue">見出し</mark>');
    expect(html).not.toContain('class="tc" data-color="gray"');
  });
});

// --- the 見たまま editor ------------------------------------------------------------------------------------------------

async function openPage(body: string) {
  const api = new FakeWiki();
  const pageId = uid(631);
  api.add(item(pageId, { title: "ページ", my_level: "edit" }), body);
  const hub = new WikiHub({ api, store: new Store(), options: { debounceMs: 10, feedDelayMs: 5, resolveDelayMs: 5 } });
  hub.applyBootstrap({ change_seq: 1 });
  const { controller } = fakeController({ engine: { wiki: hub } });
  (controller as unknown as { api: Record<string, unknown> }).api = { ...api, wikiBacklinks: async () => [], lookupWikiPages: async () => [], baseUrl: "https://chat.example.ac.jp" };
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
  return { api, pageId, editor, saved };
}

const select = (editor: Editor, from: number, to: number) => act(() => editor.view.dispatch(editor.state.tr.setSelection(TextSelection.create(editor.state.doc, from, to))));

describe("the 見たまま editor", () => {
  it("opening and leaving a page of colours saves nothing", async () => {
    const body = `これは{red}**重要**{/}です\n=={blue}背景== と ==印==\n- {green}[リンク](https://example.com) <@${PERSON}>{/}\n\\{red}文字のまま{/}`;
    const { api, editor } = await openPage(body);
    expect(editor.getHTML()).toContain('class="tc"');
    fireEvent.click(screen.getByRole("tab", { name: "閲覧" }));
    await settle(500);
    expect(api.calls.filter((call) => call.startsWith("save"))).toEqual([]);
  });

  it("「A ▾」 on the selection: a text colour, then a background replaces it; 「最近使った色」 remembers the last", async () => {
    const { editor, saved } = await openPage("大事な点です");
    select(editor, 1, 3);
    await settle();
    const button = within(screen.getByRole("toolbar", { name: "選択範囲の書式" })).getByRole("button", { name: "文字の色と背景の色" });
    fireEvent.click(button);
    let menu = await screen.findByRole("menu", { name: "文字の色と背景の色" });
    fireEvent.click(within(menu).getByRole("menuitemradio", { name: "文字の色：赤" }));
    expect(await saved()).toBe("{red}大事{/}な点です");
    expect(recentColor()).toEqual({ kind: "text", color: "red" });
    select(editor, 1, 3);
    await settle();
    fireEvent.click(within(screen.getByRole("toolbar", { name: "選択範囲の書式" })).getByRole("button", { name: "文字の色と背景の色" }));
    menu = await screen.findByRole("menu", { name: "文字の色と背景の色" });
    expect(within(within(menu).getByRole("group", { name: "文字の色" })).getByRole("menuitemradio", { name: "文字の色：赤" }).getAttribute("aria-checked")).toBe("true");
    expect(within(menu).getByRole("group", { name: "最近使った色" })).toBeTruthy();
    fireEvent.click(within(menu).getByRole("menuitemradio", { name: "背景の色：青" }));
    expect(await saved()).toBe("=={blue}大事==な点です");
    expect(recentColor()).toEqual({ kind: "background", color: "blue" });
    select(editor, 1, 3);
    await settle();
    fireEvent.click(within(screen.getByRole("toolbar", { name: "選択範囲の書式" })).getByRole("button", { name: "文字の色と背景の色" }));
    menu = await screen.findByRole("menu", { name: "文字の色と背景の色" });
    fireEvent.click(within(menu).getByRole("menuitemradio", { name: "背景の色：既定" }));
    expect(await saved()).toBe("大事な点です");
  });

  it("a text colour stays over bold; ⌘⇧H is still the yellow marker", async () => {
    const { editor, saved } = await openPage("**太字**と文");
    select(editor, 1, 4);
    act(() => {
      editor.chain().setMark("textColor", { color: "purple" }).run();
    });
    expect(await saved()).toBe("{purple}**太字**と{/}文");
    select(editor, 4, 5);
    fireEvent.keyDown(editor.view.dom, { key: "h", ctrlKey: true, shiftKey: true });
    expect(await saved()).toBe("{purple}**太字**と{/}==文==");
  });
});

describe("the Markdown editor's colour (recentWrap)", () => {
  it("wraps in red text before any colour was picked, then in the last one", () => {
    expect(recentWrap()).toEqual({ name: "red", kind: "text", open: "{red}", close: "{/}" });
    rememberColor({ kind: "background", color: "green" });
    expect(recentWrap()).toEqual({ name: "green", kind: "background", open: "=={green}", close: "==" });
  });
});
