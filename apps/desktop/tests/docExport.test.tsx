// @vitest-environment jsdom
/**
 * M234 (WIKI.md §34.3-15, §34.23): a Docs page as PDF (the print view) and as one HTML file — the drawing without app
 * chrome for every block of the canvas dialect, escaping, pictures inlined up to a cap (a larger one a card), links to
 * the pages in the export as anchors (others their title as text, an unreadable one unnamed), embedded databases as
 * their rows, the print stylesheet, what the export reads from the server, and the ⋯ 「書き出し」 menu.
 */
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import katex from "katex";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { AttachmentOut, DatabaseOut, DbRowQueryOut, PageItem, PageOut, UserMe } from "../src/api/types";
import type { AppController } from "../src/state/app";
import { Store } from "../src/sync/store";
import { WikiHub } from "../src/sync/wiki";
import { COMPACT_QUERY } from "../src/ui/compact";
import { blobToDataUri, collectExport, EXPORT_LIMITS, type ExportRoot } from "../src/ui/docExportCollect";
import { DOC_PRINT_CSS, type ExportBundle, type ExportPage, exportFileName, PRINT_ROOT_CSS, PRINT_ROOT_ID, renderExportDocument, renderExportMarkup, safeHref, tableKey } from "../src/ui/docExportHtml";
import { DocPage } from "../src/ui/DocPage";
import { FakeWiki, item, uid } from "./wikiFixtures";

vi.setConfig({ testTimeout: 20_000 });

const BASE = "https://chat.example.ac.jp";
const ROOT = "0190a2b4-0000-7000-8000-00000000a001";
const CHILD = "0190a2b4-0000-7000-8000-00000000a002";
const OTHER = "0190a2b4-0000-7000-8000-00000000a003";
const HIDDEN = "0190a2b4-0000-7000-8000-00000000a004";
const DB = "0190a2b4-0000-7000-8000-00000000a005";
const IMG = "0190a2b4-0000-7000-8000-00000000f001";
const BIG = "0190a2b4-0000-7000-8000-00000000f002";
const PDF = "0190a2b4-0000-7000-8000-00000000f003";
const GONE = "0190a2b4-0000-7000-8000-00000000f004";
const ME = "0190a2b4-0000-7000-8000-0000000000e1";

beforeEach(() => {
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: query === COMPACT_QUERY ? false : false, addEventListener: () => {}, removeEventListener: () => {} }));
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  (Element.prototype as unknown as { scrollIntoView?: unknown }).scrollIntoView ??= () => {};
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
  localStorage.clear();
});

const settle = (ms = 30) => act(async () => { await new Promise((resolve) => setTimeout(resolve, ms)); });

function page(id: string, patch: Partial<ExportPage> = {}): ExportPage {
  return { id, parentId: null, kind: "page", title: "研究ノート", icon: null, body: "", coverId: null, coverOffset: 50, font: "default", smallText: false, updatedBy: "花子", updatedAt: "2026-12-04T03:00:00Z", depth: 0, ...patch };
}

function bundle(pages: ExportPage[], patch: Partial<ExportBundle> = {}): ExportBundle {
  return { baseUrl: BASE, pages, skippedPages: 0, files: new Map(), tables: new Map(), pageRefs: new Map(), users: new Map([[ME, "わたし"]]), groups: new Map(), customEmoji: new Map(), linkTitles: new Map(), katex: null, ...patch };
}

/** The markup parsed, for queries (the exported file is a string). */
function dom(html: string): HTMLElement {
  const box = document.createElement("div");
  box.innerHTML = html;
  return box;
}

const EVERY_BLOCK = [
  "# 見出し 1",
  "## 見出し 2",
  "### 見出し 3",
  "#### 見出し 4",
  "[[toc]]",
  "段落の **太字** と _斜体_ と ~~消し~~ と ==印== と `code` と <@" + ME + "> と $x^2$。",
  "次の行",
  "",
  "- 箇条 1",
  "  - 入れ子",
  "1. 番号",
  "> 引用の行",
  "- [ ] まだ",
  "- [x] 済み",
  "```python",
  "print('<hi>')",
  "```",
  "$$",
  "\\int_0^1 x\\,dx",
  "$$",
  "| 名前 | 数 |",
  "| --- | --: |",
  "| a | 1 |",
  "",
  "---",
  "",
  `![図の説明](attachment:${IMG}#w=60&align=center)`,
  `[報告書.pdf](attachment:${PDF})`,
  "",
  "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
  "",
  "https://example.org/paper",
  "",
  "::: callout 💡 tone=blue",
  "メモ",
  ":::",
  "::: toggle ## 開くと",
  "中身",
  ":::",
  "::: toggle 普通のトグル",
  "隠れた行",
  ":::",
  `![本](page:${DB}#view=v1)`,
].join("\n");

describe("the HTML (docExportHtml.ts)", () => {
  it("draws every block of the dialect without the app's chrome: toggles open, embeds as links, a database as its rows", () => {
    const html = renderExportMarkup(bundle([page(ROOT, { body: EVERY_BLOCK, icon: "📘" })], {
      files: new Map([
        [IMG, { state: "inline", filename: "fig.png", contentType: "image/png", size: 10, src: "data:image/png;base64,AAAA" }],
        [PDF, { state: "card", filename: "report.pdf", contentType: "application/pdf", size: 2_097_152, reason: "file" }],
      ]),
      tables: new Map([[tableKey(DB, "v1"), { databaseId: DB, viewName: "すべて", columns: ["名前", "状態"], rows: [["本 A", "貸出中"]], total: 3 }]]),
      pageRefs: new Map([[DB, { title: "研究室の本", icon: "📚", kind: "database" }]]),
      linkTitles: new Map([["https://example.org/paper", "An example paper"]]),
      katex,
    }));
    const box = dom(html);
    const article = box.querySelector("article.page")!;
    expect(article.id).toBe(`page-${ROOT}`);
    expect(article.querySelector("h1.title")!.textContent).toBe("研究ノート");
    expect(article.querySelector(".title-row .icon")!.textContent).toBe("📘");
    expect(article.querySelector(".meta")!.textContent).toContain("花子");
    // Headings one level under the title, with anchors the table of contents links to.
    expect([...article.querySelectorAll(".doc-body :is(h2, h3, h4, h5)")].map((h) => [h.tagName, h.textContent])).toEqual([["H2", "見出し 1"], ["H3", "見出し 2"], ["H4", "見出し 3"], ["H5", "見出し 4"], ["H3", "開くと"]]);
    const toc = [...article.querySelectorAll("nav.toc a")];
    expect(toc.map((a) => a.textContent)).toEqual(["見出し 1", "見出し 2", "見出し 3", "見出し 4", "開くと"]);
    for (const a of toc) expect(article.querySelector(a.getAttribute("href")!)).not.toBeNull();
    // Inline marks.
    const p = article.querySelector(".doc-body p")!;
    expect(p.querySelector("strong")!.textContent).toBe("太字");
    expect(p.querySelector("em")!.textContent).toBe("斜体");
    expect(p.querySelector("del")!.textContent).toBe("消し");
    expect(p.querySelector("mark.hl")!.textContent).toBe("印");
    expect(p.querySelector("code")!.textContent).toBe("code");
    expect(p.querySelector(".mention")!.textContent).toBe("@わたし");
    expect(p.querySelector("math")).not.toBeNull();
    expect(p.innerHTML).toContain("<br>次の行");
    // Lists, quote, tasks, code, display math, table, rule.
    expect(article.querySelector("ul.md-ul[data-marker=disc] > li ul.md-ul[data-marker=circle]")!.textContent).toBe("入れ子");
    expect(article.querySelector("ol.md-ol")!.getAttribute("start")).toBe("1");
    expect(article.querySelector("blockquote")!.textContent).toBe("引用の行");
    expect([...article.querySelectorAll("li.task")].map((li) => [li.classList.contains("done"), li.textContent])).toEqual([[false, "まだ"], [true, "✓済み"]]);
    expect(article.querySelector(".code .lang")!.textContent).toBe("Python");
    expect(article.querySelector(".code pre code")!.textContent).toBe("print('<hi>')");
    expect(article.querySelector(".math-display math")!.getAttribute("display")).toBe("block");
    expect(article.querySelector(".doc-body > .table-wrap td[style]")!.getAttribute("style")).toBe("text-align: right");
    expect(article.querySelector("hr")).not.toBeNull();
    // The picture at its width and alignment, its caption; the PDF a card; the provider's embed and a bookmark as links.
    const figure = article.querySelector("figure.image")!;
    expect(figure.getAttribute("data-align")).toBe("center");
    expect(figure.querySelector(".frame")!.getAttribute("style")).toBe("width: 60%");
    expect(figure.querySelector("img")!.getAttribute("src")).toBe("data:image/png;base64,AAAA");
    expect(figure.querySelector(".caption")!.textContent).toBe("図の説明");
    const cards = [...article.querySelectorAll(".card")];
    expect(cards[0]!.textContent).toContain("報告書.pdf");
    expect(cards[0]!.textContent).toContain("report.pdf · 2.0 MB");
    expect(cards[0]!.querySelector("a")!.getAttribute("href")).toBe(`${BASE}/p/${ROOT}`);
    expect(cards[1]!.textContent).toContain("YouTube");
    expect(cards[1]!.querySelector("a")!.getAttribute("href")).toBe("https://www.youtube.com/watch?v=dQw4w9WgXcQ");
    expect(cards[2]!.querySelector(".name")!.textContent).toBe("An example paper");
    // Callout and toggles (open, a toggle heading as its heading).
    expect(article.querySelector(".callout")!.getAttribute("data-tone")).toBe("blue");
    expect(article.querySelector(".callout .icon")!.textContent).toBe("💡");
    const toggles = [...article.querySelectorAll("details.toggle")];
    expect(toggles.map((d) => [d.hasAttribute("open"), d.getAttribute("data-heading"), d.querySelector(".inner")!.textContent])).toEqual([[true, "2", "中身"], [true, null, "隠れた行"]]);
    // The embedded database: its title, view, columns, rows and how many more.
    const db = article.querySelector("figure.db")!;
    expect(db.querySelector("figcaption")!.textContent).toBe("📚 研究室の本 · すべて");
    expect([...db.querySelectorAll("th")].map((th) => th.textContent)).toEqual(["名前", "状態"]);
    expect([...db.querySelectorAll("td")].map((td) => td.textContent)).toEqual(["本 A", "貸出中"]);
    expect(db.querySelector(".more")!.textContent).toBe("ほか 2 行（Taylis で表示）");
    // No chrome: no buttons, inputs, editors, scroll-sync wrappers, comment marks or presence.
    expect(box.querySelectorAll("button, input, textarea, iframe, video, audio, [data-line], [data-comment-block], .contents, svg")).toHaveLength(0);
    expect(html).not.toMatch(/<script|onerror=|onclick=/i);
  });

  it("escapes what pages say and links only http(s) and mailto", () => {
    const evil = page(ROOT, {
      title: `<script>alert(1)</script>"&'`,
      body: [
        "<img src=x onerror=alert(1)>",
        "[押す](javascript:alert(1)) [メール](mailto:a@example.org) [普通](https://example.org/?a=1&b=\"2\")",
        "```",
        "</code></pre><script>x</script>",
        "```",
        "![\"><script>](attachment:" + IMG + ")",
      ].join("\n"),
    });
    const html = renderExportDocument(bundle([evil], { files: new Map([[IMG, { state: "inline", filename: "a\"b.png", contentType: "image/png", size: 1, src: "data:image/png;base64,AA" }]]) }));
    expect(html).not.toMatch(/<script>/);
    expect(html).toContain("&lt;script&gt;alert(1)&lt;/script&gt;&quot;&amp;&#39;");
    expect(html).toContain("&lt;img src=x onerror=alert(1)&gt;");
    const box = dom(html.slice(html.indexOf("<main"), html.indexOf("</main>") + 7));
    const links = [...box.querySelectorAll("a")].map((a) => [a.textContent, a.getAttribute("href")]);
    expect(links).toEqual([["普通", 'https://example.org/?a=1&b="2"']]);
    expect(box.textContent).toContain("押す");
    expect(box.innerHTML).not.toContain('href="javascript');
    expect(box.querySelector("img")!.getAttribute("alt")).toBe('"><script>');
    expect(box.querySelector("pre code")!.textContent).toBe("</code></pre><script>x</script>");
    // The title of the document and the file name.
    expect(html).toContain("<title>&lt;script&gt;alert(1)&lt;/script&gt;&quot;&amp;&#39;</title>");
    expect(exportFileName('a/b:c*?"<>|', "html")).toBe("a_b_c_.html");
    expect(exportFileName("", "html")).toBe("page.html");
    expect(safeHref(" https://x.org ")).toBe("https://x.org");
    expect(safeHref("data:text/html,hi")).toBeNull();
    expect(safeHref("page:" + CHILD)).toBeNull();
  });

  it("is one file that loads nothing: a CSP, no script, the stylesheet inline, print rules for A4", () => {
    const html = renderExportDocument(bundle([page(ROOT, { body: "本文" })]));
    expect(html.startsWith("<!doctype html>")).toBe(true);
    expect(html).toContain(`<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'">`);
    expect(html).toContain('<html lang="ja">');
    expect(html).not.toMatch(/<script|<link|src="http|url\(/i);
    expect(html).toContain(".taylis-doc .callout");
    expect(html).toContain("@page { size: A4;");
    expect(html).toContain("counter(page)");
    // The print view inside the app: hidden on screen; while printing the app hidden and it shown.
    expect(PRINT_ROOT_CSS).toContain(`@media screen { #${PRINT_ROOT_ID} { display: none !important; } }`);
    expect(PRINT_ROOT_CSS).toContain(`body > *:not(#${PRINT_ROOT_ID}) { display: none !important; }`);
    expect(PRINT_ROOT_CSS).toContain(DOC_PRINT_CSS);
    // Blocks kept whole, code wrapped, toggles drawn open, a page per section.
    expect(DOC_PRINT_CSS).toMatch(/:is\(\.callout, \.image, \.card, \.placeholder, \.code, blockquote, li, tr[^)]*\) \{ break-inside: avoid; \}/);
    expect(DOC_PRINT_CSS).toContain("pre { white-space: pre-wrap;");
    expect(DOC_PRINT_CSS).toContain(".page + .page { border-top: 0; break-before: page; }");
  });

  it("keeps the page's font, small text and cover; a picture left out is a card with its name and size", () => {
    const html = renderExportMarkup(bundle([page(ROOT, { font: "serif", smallText: true, coverId: IMG, coverOffset: 30, body: `![大きい図](attachment:${BIG})\n\n![](attachment:${GONE})\n\n[消えた](attachment:${GONE})` })], {
      files: new Map([
        [IMG, { state: "inline", filename: "cover.jpg", contentType: "image/jpeg", size: 5, src: "data:image/jpeg;base64,AA" }],
        [BIG, { state: "card", filename: "huge.png", contentType: "image/png", size: 31_457_280, reason: "too_large" }],
        [GONE, { state: "unavailable" }],
      ]),
    }));
    const article = dom(html).querySelector("article")!;
    expect(article.getAttribute("data-font")).toBe("serif");
    expect(article.hasAttribute("data-small")).toBe(true);
    expect(article.querySelector(".cover img")!.getAttribute("style")).toBe("object-position: 50% 30%");
    const card = article.querySelector(".card")!;
    expect(card.textContent).toContain("大きい図");
    expect(card.textContent).toContain("huge.png · 30.0 MB");
    expect(card.textContent).toContain("大きいため、この書き出しには含めていません");
    expect([...article.querySelectorAll(".placeholder")].map((p) => p.textContent)).toEqual(["表示できない画像", "このファイルは表示できません: 消えた"]);
  });

  it("with subpages: each page a section, links between them anchors, others the title as text, an unreadable one unnamed", () => {
    const html = renderExportMarkup(bundle([
      page(ROOT, { body: `[子](page:${CHILD})\n[外](page:${OTHER}) と [見えない](page:${HIDDEN}) と ${BASE}/p/${CHILD} だけ` }),
      page(CHILD, { parentId: ROOT, depth: 1, title: "子のページ", icon: "🧪", body: `戻る：[上](page:${ROOT})` }),
    ], { pageRefs: new Map([[OTHER, { title: "外のページ", icon: null, kind: "page" }], [HIDDEN, null]]) }));
    const box = dom(html);
    const [root, child] = [...box.querySelectorAll("article.page")];
    expect(child!.id).toBe(`page-${CHILD}`);
    expect(child!.querySelector(".crumbs")!.textContent).toBe("研究ノート");
    const refs = [...root!.querySelectorAll(".doc-body .page-ref")].map((el) => [el.tagName, el.getAttribute("href"), el.textContent]);
    expect(refs).toEqual([
      ["A", `#page-${CHILD}`, "🧪 子"],
      ["SPAN", null, "外"],
      ["SPAN", null, "アクセスできないページ"],
      ["A", `#page-${CHILD}`, "🧪 子のページ"],
    ]);
    expect(child!.querySelector(".page-ref")!.getAttribute("href")).toBe(`#page-${ROOT}`);
    // The reader's 「サブページ」 list under the page, as anchors.
    expect([...root!.querySelectorAll("nav.subpages a")].map((a) => [a.getAttribute("href"), a.textContent])).toEqual([[`#page-${CHILD}`, "🧪 子のページ"]]);
    expect(child!.querySelector("nav.subpages")).toBeNull();
    // Without the subpage the same link is its title as text.
    const alone = dom(renderExportMarkup(bundle([page(ROOT, { body: `[子](page:${CHILD})` })], { pageRefs: new Map([[CHILD, { title: "子のページ", icon: null, kind: "page" }]]) })));
    expect(alone.querySelector("a")).toBeNull();
    expect(alone.querySelector(".page-ref")!.textContent).toBe("子");
    const skipped = renderExportMarkup(bundle([page(ROOT)], { skippedPages: 3 }));
    expect(dom(skipped).querySelector(".skipped")!.textContent).toBe("ページが多いため、ほか 3 ページ（とその下）は含めていません");
  });

  it("draws custom emoji (a picture, a text emoji's pill), a database page's own rows, a row's properties", () => {
    const html = renderExportMarkup(bundle([
      page(DB, { kind: "database", icon: ":kani:", body: "説明 :kani: と :moji: と :none:", table: { databaseId: DB, viewName: null, columns: ["名前"], rows: [], total: 0 } }),
    ], {
      customEmoji: new Map([
        ["kani", { emoji: { name: "kani", label: "カニ", kind: "image", color: null }, src: "data:image/png;base64,AA" }],
        ["moji", { emoji: { name: "moji", label: "了解", kind: "text", color: "red" }, src: null }],
      ]),
    }));
    const box = dom(html);
    expect(box.querySelector(".title-row .icon img.emoji")!.getAttribute("alt")).toBe(":kani:");
    expect(box.querySelector(".doc-body img.emoji")!.getAttribute("src")).toBe("data:image/png;base64,AA");
    expect(box.querySelector(".emoji-pill")!.textContent).toBe("了解");
    expect(box.querySelector(".emoji-pill")!.getAttribute("style")).toBe("background: #FDE2E1; color: #B3261E");
    expect(box.querySelector(".doc-body")!.textContent).toContain(":none:");
    expect(box.querySelector("figure.db figcaption")).toBeNull();
    expect(box.querySelector("figure.db .more")!.textContent).toBe("行はありません");
    const row = dom(renderExportMarkup(bundle([page(ROOT, { kind: "row", properties: [["状態", "進行中"], ["担当", "花子"]] })])));
    expect([...row.querySelectorAll("table.props tr")].map((tr) => tr.textContent)).toEqual(["状態進行中", "担当花子"]);
  });
});

// --- what the export reads ---------------------------------------------------------------------------------------------

function attachment(id: string, filename: string, contentType: string, size: number, extra: Partial<AttachmentOut> = {}): AttachmentOut {
  return { id, filename, content_type: contentType, size_bytes: size, width: null, height: null, has_thumbnail: true, has_poster: false, duration_ms: null, status: "ready", created_at: "", preview: null, ...extra } as AttachmentOut;
}

function root(patch: Partial<ExportRoot> = {}): ExportRoot {
  return { id: ROOT, parentId: null, kind: "page", title: "研究ノート", icon: null, body: "", coverId: null, coverOffset: 50, font: "default", smallText: false, updatedBy: ME, updatedAt: "2026-12-04T03:00:00Z", ...patch };
}

function exportController(api: Record<string, unknown>, metas: AttachmentOut[] = []) {
  const store = new Store();
  store.upsertUser({ id: ME, username: "me", display_name: "わたし", role: "member", created_at: "", updated_at: "", deactivated_at: null });
  const byId = new Map(metas.map((m) => [m.id, m]));
  return {
    store,
    api: { baseUrl: BASE, ...api },
    engine: null,
    attachmentMeta: async (id: string) => byId.get(id) ?? null,
    linkPreviews: new Map(),
  } as unknown as AppController;
}

describe("collecting an export (docExportCollect.ts)", () => {
  it("inlines pictures up to the cap (the display size first), a larger one a card; the total is capped too", async () => {
    const asked: string[] = [];
    const sizes: Record<string, number> = {
      [`/api/v1/attachments/${IMG}/display`]: 1000,
      [`/api/v1/attachments/${BIG}/content`]: EXPORT_LIMITS.html.perImage + 1,
    };
    const api = {
      fetchBlob: async (path: string, _progress: unknown, max: number) => {
        asked.push(`${path} ${max}`);
        const size = sizes[path];
        if (size === undefined) throw new Error("404");
        return new Blob([new Uint8Array(size)], { type: path.endsWith("display") ? "image/webp" : "image/png" });
      },
    };
    const controller = exportController(api, [
      attachment(IMG, "photo.jpg", "image/jpeg", 8_000_000, { has_display: true }),
      attachment(BIG, "huge.png", "image/png", EXPORT_LIMITS.html.perImage + 1),
      attachment(PDF, "report.pdf", "application/pdf", 100),
    ]);
    const body = `![](attachment:${IMG})\n![](attachment:${BIG})\n[r](attachment:${PDF})\n![](attachment:${GONE})`;
    const { bundle: got } = await collectExport(controller, root({ body }), { mode: "html", subpages: false });
    const photo = got.files.get(IMG)!;
    expect(photo.state).toBe("inline");
    expect(photo.state === "inline" && photo.src.startsWith("data:image/webp;base64,")).toBe(true);
    // The original larger than the cap is never asked for.
    expect(asked.some((line) => line.startsWith(`/api/v1/attachments/${BIG}/content`))).toBe(false);
    expect(got.files.get(BIG)).toMatchObject({ state: "card", reason: "too_large", filename: "huge.png" });
    expect(got.files.get(PDF)).toMatchObject({ state: "card", reason: "file" });
    expect(got.files.get(GONE)).toEqual({ state: "unavailable" });
    expect(got.users.get(ME)).toBe("わたし");
    expect(got.pages[0]!.updatedBy).toBe("わたし");

    // The whole export's cap: the second picture no longer fits.
    const many = exportController({
      fetchBlob: async () => new Blob([new Uint8Array(EXPORT_LIMITS.html.perImage - 10)], { type: "image/png" }),
    }, [0, 1, 2, 3, 4].map((n) => attachment(`0190a2b4-0000-7000-8000-00000000c00${n}`, `p${n}.png`, "image/png", EXPORT_LIMITS.html.perImage - 10)));
    const five = [0, 1, 2, 3, 4].map((n) => `![](attachment:0190a2b4-0000-7000-8000-00000000c00${n})`).join("\n");
    const capped = (await collectExport(many, root({ body: five }), { mode: "html", subpages: false })).bundle;
    const states = [...capped.files.values()].map((file) => (file.state === "card" ? file.reason : file.state));
    expect(states.filter((s) => s === "inline")).toHaveLength(Math.floor(EXPORT_LIMITS.html.total / (EXPORT_LIMITS.html.perImage - 10)));
    expect(states.filter((s) => s === "too_large").length).toBeGreaterThan(0);
  });

  it("prints with object URLs (freed afterwards) instead of data URIs", async () => {
    const created: string[] = [];
    const revoked: string[] = [];
    vi.stubGlobal("URL", Object.assign(Object.create(URL), { createObjectURL: () => { created.push(`blob:${created.length}`); return created.at(-1)!; }, revokeObjectURL: (url: string) => revoked.push(url) }));
    const controller = exportController({ fetchBlob: async () => new Blob([new Uint8Array(4)], { type: "image/png" }) }, [attachment(IMG, "a.png", "image/png", 4)]);
    const { bundle: got, release } = await collectExport(controller, root({ body: `![](attachment:${IMG})` }), { mode: "print", subpages: false });
    expect(got.files.get(IMG)).toMatchObject({ state: "inline", src: "blob:0" });
    release();
    expect(revoked).toEqual(["blob:0"]);
  });

  it("reads the pages below depth first (no rows, no templates), at most EXPORT_LIMITS.maxPages", async () => {
    const tree = new Map<string, PageItem[]>();
    const make = (id: string, parent: string | null, kind: PageItem["kind"] = "page", extra: Partial<PageItem> = {}) => {
      const it = item(id, { parent_id: parent, kind, title: `t${id.slice(-3)}`, ...extra });
      if (parent) tree.set(parent, [...(tree.get(parent) ?? []), it]);
      return it;
    };
    const [a, b, c, d] = [uid(901), uid(902), uid(903), uid(904)];
    make(a, ROOT);
    make(c, a);
    make(b, ROOT, "database");
    make(uid(905), ROOT, "row");
    make(d, ROOT, "page", { is_template: true });
    const read: string[] = [];
    const api = {
      wikiPage: async (id: string) => {
        read.push(id);
        return { ...item(id, { title: `t${id.slice(-3)}`, kind: id === b ? "database" : "page" }), body: `本文 ${id.slice(-3)}`, breadcrumbs: [], children: tree.get(id) ?? [] } as PageOut;
      },
      wikiDatabase: async () => ({ page_id: b, schema_version: 1, properties: [{ id: "title", name: "", type: "title", options: [] }], views: [{ id: "v1", name: "表", type: "table", columns: [] }], my_level: "full", row_count: 0, limits: {} }) as unknown as DatabaseOut,
      queryWikiRows: async () => ({ rows: [], refs: [], total: 0, next_cursor: null, schema_version: 1 }) as unknown as DbRowQueryOut,
    };
    const controller = exportController(api);
    const got = (await collectExport(controller, root(), { mode: "html", subpages: true })).bundle;
    expect(got.pages.map((p) => [p.id, p.parentId, p.depth, p.kind])).toEqual([[ROOT, null, 0, "page"], [a, ROOT, 1, "page"], [c, a, 2, "page"], [b, ROOT, 1, "database"]]);
    expect(got.pages[3]!.table).toEqual({ databaseId: b, viewName: "表", columns: ["名前"], rows: [], total: 0 });
    expect(read).not.toContain(d);

    // Without 「子ページも含める」 nothing below is read.
    read.length = 0;
    const alone = (await collectExport(controller, root(), { mode: "html", subpages: false })).bundle;
    expect(alone.pages).toHaveLength(1);
    expect(read).toEqual([]);

    // The cap: a wide tree stops at maxPages, the rest counted.
    tree.set(ROOT, Array.from({ length: EXPORT_LIMITS.maxPages + 5 }, (_, n) => item(uid(1000 + n), { parent_id: ROOT })));
    const wide = (await collectExport(controller, root(), { mode: "html", subpages: true })).bundle;
    expect(wide.pages).toHaveLength(EXPORT_LIMITS.maxPages);
    expect(wide.skippedPages).toBe(6);
  });

  it("reads an embed's view (its first 50 rows, visible columns, cells as text) and the titles of the pages linked to", async () => {
    const queries: unknown[] = [];
    const api = {
      wikiDatabase: async (id: string, view: string | null) => {
        expect([id, view]).toEqual([DB, "v2"]);
        return {
          page_id: DB, schema_version: 1, my_level: "view", row_count: 2, limits: {},
          properties: [
            { id: "title", name: "", type: "title", options: [] },
            { id: "st", name: "状態", type: "select", options: [{ id: "o1", name: "貸出中", color: "red" }] },
            { id: "secret", name: "メモ", type: "text", options: [] },
            { id: "n", name: "冊数", type: "number", options: [], number_format: "number" },
          ],
          views: [{ id: "v1", name: "既定", type: "table", columns: [] }, { id: "v2", name: "貸出", type: "board", columns: [{ prop_id: "title" }, { prop_id: "st" }, { prop_id: "secret", hidden: true }, { prop_id: "n" }] }],
        } as unknown as DatabaseOut;
      },
      queryWikiRows: async (_id: string, body: unknown) => {
        queries.push(body);
        return {
          rows: [{ id: "r1", title: "本 A", props: { st: "o1", n: 3, secret: "x" }, relations: {}, hidden_relations: [], created_at: "", updated_at: "", created_by: ME, updated_by: ME }],
          refs: [], total: 120, next_cursor: "c", schema_version: 1,
        } as unknown as DbRowQueryOut;
      },
      resolveWikiPages: async (ids: string[]) => ids.filter((id) => id === OTHER).map((id) => ({ id, title: "外のページ", icon: "📄", kind: "page" })),
    };
    const controller = exportController(api);
    const body = `![本](page:${DB}#view=v2)\n[外](page:${OTHER}) [隠](page:${HIDDEN})`;
    const got = (await collectExport(controller, root({ body }), { mode: "html", subpages: false })).bundle;
    expect(queries).toEqual([{ view_id: "v2", limit: EXPORT_LIMITS.embedRows, grouped: false, covers: false, tz: expect.any(String) }]);
    expect(got.tables.get(tableKey(DB, "v2"))).toEqual({ databaseId: DB, viewName: "貸出", columns: ["名前", "状態", "冊数"], rows: [["本 A", "貸出中", "3"]], total: 120 });
    expect(got.pageRefs.get(OTHER)).toEqual({ title: "外のページ", icon: "📄", kind: "page" });
    expect(got.pageRefs.get(HIDDEN)).toBeNull();
    // Unreadable now: the embed's placeholder.
    const denied = exportController({ wikiDatabase: async () => { throw new Error("403"); }, resolveWikiPages: async () => [] });
    expect((await collectExport(denied, root({ body }), { mode: "html", subpages: false })).bundle.tables.get(tableKey(DB, "v2"))).toBeNull();
  });

  it("turns bytes into a data URI in chunks (a large picture) and never claims a non-image type", async () => {
    const bytes = new Uint8Array(200_000).map((_, i) => i % 256);
    const uri = await blobToDataUri(new Blob([bytes]), "image/png");
    expect(uri.startsWith("data:image/png;base64,")).toBe(true);
    expect(atob(uri.slice(uri.indexOf(",") + 1)).length).toBe(200_000);
    expect((await blobToDataUri(new Blob(["<b>"]), "text/html")).startsWith("data:application/octet-stream;base64,")).toBe(true);
  });
});

// --- the menu ----------------------------------------------------------------------------------------------------------

async function openPage(options: { children?: boolean } = {}) {
  const api = new FakeWiki();
  api.add(item(ROOT, { title: "研究ノート", my_level: "edit" }), "# はじめに\n\n本文の行");
  if (options.children) api.add(item(CHILD, { parent_id: ROOT, title: "子のページ" }), "子の本文");
  const hub = new WikiHub({ api, store: new Store(), options: { debounceMs: 10, feedDelayMs: 5, resolveDelayMs: 5 } });
  hub.applyBootstrap({ change_seq: 1 });
  const store = new Store();
  store.upsertUser({ id: ME, username: "me", display_name: "わたし", role: "member", created_at: "", updated_at: "", deactivated_at: null });
  store.setMe({ ...store.users.get(ME)!, docs_editor_mode: "markdown" } as unknown as UserMe);
  const saveFile = vi.fn(async (_name: string, _blob: Blob) => {});
  const controller = {
    store,
    api: Object.assign(Object.create(api) as object, {
      baseUrl: BASE,
      wikiBacklinks: async () => [],
      lookupWikiPages: async () => [],
      wikiPage: async (id: string) => {
        const out = await api.wikiPage(id, null);
        return out ? { ...out, children: id === ROOT && options.children ? [api.pages.get(CHILD)!] : [] } : out;
      },
      exportWikiPage: vi.fn(async () => "# 研究ノート\n"),
    }),
    engine: { wiki: hub },
    isGuest: false,
    isAdmin: false,
    accountKey: "test",
    notice: null,
    setError: vi.fn(),
    setNotice: vi.fn(),
    saveFile,
    copyPageLink: vi.fn(async () => {}),
    requestOpenPage: vi.fn(),
    attachmentMeta: async () => null,
    copyMessageText: async () => {},
    linkPreviews: new Map(),
  } as unknown as AppController;
  render(<DocPage controller={controller} pageId={ROOT} onOpenPage={() => {}} onShare={() => {}} onTrash={() => {}} onAddChild={() => {}} />);
  await settle(80);
  return { controller, saveFile };
}

async function openExportMenu(): Promise<HTMLElement> {
  fireEvent.keyDown(screen.getByRole("button", { name: "ページの操作" }), { key: "Enter" });
  const menu = await screen.findByRole("menu");
  fireEvent.click(menu.querySelector<HTMLElement>("[data-export-menu]")!);
  return (await screen.findAllByRole("menu")).at(-1)!;
}

describe("⋯ 「書き出し」 (DocExportMenu.tsx)", () => {
  it("offers PDF, HTML and Markdown under one menu; 「子ページも含める」 only with subpages", async () => {
    await openPage();
    const sub = await openExportMenu();
    expect(within(sub).getAllByRole("menuitem").map((el) => el.textContent!.trim())).toEqual(["PDF（印刷）", "HTML", "Markdown"]);
    expect(within(sub).queryByRole("menuitemcheckbox")).toBeNull();
    expect(screen.queryByRole("menuitem", { name: "Markdown で書き出す" })).toBeNull();
    cleanup();
    await openPage({ children: true });
    const withChildren = await openExportMenu();
    const box = within(withChildren).getByRole("menuitemcheckbox", { name: "子ページも含める" });
    expect(box.getAttribute("aria-checked")).toBe("false");
    fireEvent.click(box);
    expect(within(withChildren).getByRole("menuitemcheckbox", { name: "子ページも含める" }).getAttribute("aria-checked")).toBe("true");
  });

  it("HTML saves one file of the page (and its subpages when asked); Markdown stays the server's", async () => {
    const { saveFile, controller } = await openPage({ children: true });
    let sub = await openExportMenu();
    fireEvent.click(within(sub).getByRole("menuitemcheckbox", { name: "子ページも含める" }));
    fireEvent.click(within(sub).getByRole("menuitem", { name: "HTML" }));
    for (let k = 0; k < 40 && saveFile.mock.calls.length === 0; k++) await settle(30);
    expect(saveFile).toHaveBeenCalledTimes(1);
    const [name, blob] = saveFile.mock.calls[0]!;
    expect(name).toBe("研究ノート.html");
    expect(blob.type).toBe("text/html");
    const html = await blob.text();
    expect(html).toContain("<title>研究ノート</title>");
    expect(html).toContain(`id="page-${ROOT}"`);
    expect(html).toContain(`id="page-${CHILD}"`);
    expect(html).toContain("子の本文");
    expect(html).not.toContain("<script");
    sub = await openExportMenu();
    fireEvent.click(within(sub).getByRole("menuitem", { name: "Markdown" }));
    for (let k = 0; k < 20 && saveFile.mock.calls.length === 1; k++) await settle(20);
    expect((controller.api as unknown as { exportWikiPage: ReturnType<typeof vi.fn> }).exportWikiPage).toHaveBeenCalledWith(ROOT);
    expect(saveFile.mock.calls[1]![0]).toBe("研究ノート.md");
  });

  it("PDF draws the print view at the end of <body>, hidden on screen, and opens the print dialog", async () => {
    const print = vi.fn();
    vi.stubGlobal("print", print);
    await openPage();
    const sub = await openExportMenu();
    fireEvent.click(within(sub).getByRole("menuitem", { name: "PDF（印刷）" }));
    for (let k = 0; k < 40 && print.mock.calls.length === 0; k++) await settle(30);
    expect(print).toHaveBeenCalledTimes(1);
    const view = document.getElementById(PRINT_ROOT_ID)!;
    expect(view.parentElement).toBe(document.body);
    expect(view.querySelector("style")!.textContent).toContain("@media print");
    expect(view.querySelector("article h1.title")!.textContent).toBe("研究ノート");
    expect(view.querySelector("article .doc-body h2")!.textContent).toBe("はじめに");
    expect(view.querySelectorAll("button, input")).toHaveLength(0);
    expect(document.title).toBe("研究ノート");
    // The print is over: the view goes, the title comes back.
    act(() => { window.dispatchEvent(new Event("afterprint")); });
    await settle();
    expect(document.getElementById(PRINT_ROOT_ID)).toBeNull();
    expect(document.title).not.toBe("研究ノート");
  });
});
