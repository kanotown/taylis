// @vitest-environment jsdom
/**
 * M236 (docs/WIKI.md §34.25): Docs pages' public links on screen — the public page `/s/p.<token>` (its token, the password,
 * the page drawn by M234's markup with its signed pictures and file downloads, links to the pages the link shows as
 * `#p=<id>`, subpages and the path, embeds as links without frames, a stopped link, a page the link does not show), the
 * dialog 「リンクで公開」 (30 days by default, 「子ページも含める」, the address shown once, the list and revoking, the
 * switches' messages) and 管理 → 「ドキュメント」's part.
 */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { PageOut, SharedPageOut, SharedWikiInfoOut, WikiLinkPolicyOut, WikiPageLinksOut, WikiShareLinkOut } from "../src/api/types";
import { isPageToken, ShareApi, tokenFromPath } from "../src/share/api";
import { bundleOf, pageFromHash, SharedDocPage } from "../src/share/SharedDocPage";
import type { AppController } from "../src/state/app";
import { Store } from "../src/sync/store";
import { WikiHub } from "../src/sync/wiki";
import { COMPACT_QUERY } from "../src/ui/compact";
import { DOC_CSS, DOC_THEMED_CSS, renderExportDocument, renderPageArticle } from "../src/ui/docExportHtml";
import { DocPage } from "../src/ui/DocPage";
import { AdminDocLinks, DocPublishDialog, publishBlocked } from "../src/ui/DocPublish";
import { FakeWiki, item } from "./wikiFixtures";

const TOKEN = "p.AbCdEfGhIjKlMnOpQrStUvWxYz0123456789_-abcde";
const ROOT = "0190a2b4-0000-7000-8000-00000000a001";
const CHILD = "0190a2b4-0000-7000-8000-00000000a002";
const IMG = "0190a2b4-0000-7000-8000-00000000f001";
const PDF = "0190a2b4-0000-7000-8000-00000000f002";
const BOB = "0190a2b4-0000-7000-8000-0000000000b0";
const POLICY: WikiLinkPolicyOut = { enabled: true, can_share: true, max_days: 90, default_days: 30, password_required: false };

function respond(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function info(patch: Partial<SharedWikiInfoOut> = {}): SharedWikiInfoOut {
  return { password_required: false, unlocked: true, expires_at: "2027-01-03T00:00:00Z", workspace_name: "加納研", root_id: ROOT, subtree: true, ...patch };
}

function sharedPage(patch: Partial<SharedPageOut> = {}): SharedPageOut {
  return {
    id: ROOT,
    parent_id: null,
    title: "新入生の案内",
    icon: "📘",
    body: "",
    updated_at: "2026-12-04T03:00:00Z",
    cover_attachment_id: null,
    cover_offset: 50,
    full_width: false,
    small_text: false,
    font: "default",
    breadcrumbs: [],
    children: [],
    pages: [],
    files: [],
    users: {},
    groups: {},
    expires_at: "2027-01-03T00:00:00Z",
    ...patch,
  };
}

const FILE_URL = (id: string, dl = false) => `/api/v1/shares/${TOKEN}/wiki/files/${id}?page=${ROOT}&exp=1999999999&sig=${"a".repeat(64)}${dl ? "&dl=1" : ""}`;

beforeEach(() => {
  vi.stubGlobal("scrollTo", () => {});
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.location.hash = "";
});

describe("the public page's token and drawing", () => {
  it("tells a page link's token from a drive link's", () => {
    expect(tokenFromPath(`/s/${TOKEN}`)).toBe(TOKEN);
    expect(tokenFromPath(`/s/${TOKEN}/`)).toBe(TOKEN);
    expect(tokenFromPath("/s/p.short")).toBeNull();
    expect(tokenFromPath("/s/q.AbCdEfGhIjKlMnOpQrStUvWxYz0123456789")).toBeNull();
    expect(isPageToken(TOKEN)).toBe(true);
    expect(isPageToken("AbCdEfGhIjKlMnOpQrStUvWxYz0123456789_-abcde")).toBe(false);
    expect(pageFromHash(`#p=${CHILD.toUpperCase()}`)).toBe(CHILD);
    expect(pageFromHash(`#page-${ROOT}-h3`)).toBeNull();
  });

  it("draws the page with its signed pictures, file downloads and links to the pages the link shows", () => {
    const body = [
      "[[toc]]",
      "## 最初に",
      `<@${BOB}> さんに聞いてください。[子のページ](page:${CHILD}) と 外部の [論文](https://example.org/p)`,
      `![図](attachment:${IMG}#w=50)`,
      `[手順書.pdf](attachment:${PDF})`,
      "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
      "$$x^2$$",
    ].join("\n");
    const page = sharedPage({
      body,
      cover_attachment_id: IMG,
      children: [{ id: CHILD, title: "子のページ", icon: null }],
      pages: [{ id: CHILD, title: "子のページ", icon: null }],
      files: [
        { id: IMG, filename: "fig.png", content_type: "image/png", size_bytes: 10, width: 40, height: 30, url: FILE_URL(IMG), download_url: FILE_URL(IMG, true) },
        { id: PDF, filename: "手順書.pdf", content_type: "application/pdf", size_bytes: 2048, width: null, height: null, url: FILE_URL(PDF), download_url: FILE_URL(PDF, true) },
      ],
      users: { [BOB]: "ボブ" },
    });
    const box = document.createElement("div");
    box.innerHTML = renderPageArticle(bundleOf(page, "https://chat.example.ac.jp", null));
    expect(box.querySelector("h1.title")!.textContent).toBe("新入生の案内");
    // The cover and the picture by their signed addresses.
    const pictures = [...box.querySelectorAll("img")].map((img) => img.getAttribute("src"));
    expect(pictures).toEqual([FILE_URL(IMG), FILE_URL(IMG)]);
    // A page the link shows is an anchor to it on this page; the PDF is a card with its download.
    expect(box.querySelector("a.page-ref")!.getAttribute("href")).toBe(`#p=${CHILD}`);
    const card = box.querySelector("[data-file]")!;
    expect(card.textContent).toContain("手順書.pdf");
    expect(card.querySelector("a")!.getAttribute("href")).toBe(FILE_URL(PDF, true));
    expect(card.textContent).not.toContain("Taylis で開く");
    expect(box.querySelector(".mention")!.textContent).toBe("@ボブ");
    expect(box.querySelector("nav.toc a")!.getAttribute("href")).toMatch(/^#page-/);
    // An outside embed is its link: no frame, no script.
    expect(box.querySelector("iframe")).toBeNull();
    expect(box.querySelector("script")).toBeNull();
    expect(box.querySelector("[data-bookmark] a")!.getAttribute("href")).toBe("https://www.youtube.com/watch?v=dQw4w9WgXcQ");
    // A page the link does not show stays text (the server already made it its label), never a link.
    const unknown = document.createElement("div");
    unknown.innerHTML = renderPageArticle(bundleOf(sharedPage({ body: `[秘密](page:0190a2b4-0000-7000-8000-00000000dead)` }), "https://chat.example.ac.jp", null));
    expect(unknown.querySelector("a")).toBeNull();
  });

  it("keeps the export light and lets the public page follow the theme", () => {
    expect(DOC_CSS).toContain("--d-bg: #fff");
    expect(DOC_CSS).not.toMatch(/color: #1c1b22/);
    expect(DOC_THEMED_CSS).toContain(".taylis-doc.themed");
    expect(DOC_THEMED_CSS).toContain("--d-bg: var(--canvas)");
    expect(DOC_THEMED_CSS).toContain("@media (max-width: 640px)");
    // The exported file is unchanged in what it loads (nothing) and its colours (light).
    const html = renderExportDocument(bundleOf(sharedPage({ body: "本文" }), "https://x", null));
    expect(html).toContain("default-src 'none'");
    expect(html).not.toContain("themed");
  });
});

describe("the public page /s/p.<token>", () => {
  function api(routes: (url: string, init?: RequestInit) => Response | undefined) {
    const fetchImpl = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => routes(String(input), init) ?? respond(404, { error: { code: "page_not_found", message: "" } }));
    return { fetchImpl, api: new ShareApi(TOKEN, fetchImpl as unknown as typeof fetch) };
  }

  it("asks for the password before anything of the page, then draws it", async () => {
    let unlocked = false;
    const { api: share, fetchImpl } = api((url, init) => {
      if (url === `/api/v1/shares/${TOKEN}/wiki/unlock`) {
        const sent = JSON.parse(String(init?.body)) as { password: string };
        if (sent.password !== "right pass") return respond(401, { error: { code: "share_password_invalid", message: "Wrong password" } });
        unlocked = true;
        return new Response(null, { status: 204 });
      }
      if (url === `/api/v1/shares/${TOKEN}/wiki`) return respond(200, unlocked ? info({ password_required: true }) : info({ password_required: true, unlocked: false, root_id: null, subtree: null }));
      if (url === `/api/v1/shares/${TOKEN}/wiki/pages/${ROOT}`) return respond(200, sharedPage({ body: "ようこそ" }));
      return undefined;
    });
    render(<SharedDocPage api={share} />);
    const field = await screen.findByLabelText("パスワード");
    expect(screen.queryByText("新入生の案内")).toBeNull();
    fireEvent.change(field, { target: { value: "wrong" } });
    fireEvent.click(screen.getByRole("button", { name: /開く/ }));
    expect((await screen.findByRole("alert")).textContent).toBe("パスワードが違います");
    fireEvent.change(screen.getByLabelText("パスワード"), { target: { value: "right pass" } });
    fireEvent.click(screen.getByRole("button", { name: /開く/ }));
    await screen.findByText("ようこそ");
    // The title is set by an effect after the page draws (a slow runner can be a tick behind: v0.1.108's release run).
    await waitFor(() => expect(document.title).toBe("新入生の案内 – 加納研"));
    expect(document.querySelector(".taylis-doc.themed")).not.toBeNull();
    expect(fetchImpl.mock.calls.every(([, init]) => (init as RequestInit | undefined)?.credentials === "same-origin")).toBe(true);
  });

  it("moves between the pages the link shows by #p=<id>, with the path from the shared page", async () => {
    const { api: share } = api((url) => {
      if (url === `/api/v1/shares/${TOKEN}/wiki`) return respond(200, info());
      if (url === `/api/v1/shares/${TOKEN}/wiki/pages/${ROOT}`) return respond(200, sharedPage({ body: "トップ", children: [{ id: CHILD, title: "1. 入室", icon: "🚪" }] }));
      if (url === `/api/v1/shares/${TOKEN}/wiki/pages/${CHILD}`) return respond(200, sharedPage({ id: CHILD, parent_id: ROOT, title: "1. 入室", body: "鍵は事務室", breadcrumbs: [{ id: ROOT, title: "新入生の案内", icon: "📘" }] }));
      return undefined;
    });
    render(<SharedDocPage api={share} />);
    await screen.findByText("トップ");
    const children = document.querySelector("[data-shared-children]")!;
    const link = within(children as HTMLElement).getByRole("link", { name: /1\. 入室/ });
    expect(link.getAttribute("href")).toBe(`#p=${CHILD}`);
    window.location.hash = `#p=${CHILD}`;
    window.dispatchEvent(new HashChangeEvent("hashchange"));
    await screen.findByText("鍵は事務室");
    const crumbs = document.querySelector("[data-shared-crumbs]")!;
    expect(within(crumbs as HTMLElement).getByRole("link", { name: /新入生の案内/ }).getAttribute("href")).toBe(`#p=${ROOT}`);
  });

  it("says a stopped link does not work, and a page the link does not show is not there", async () => {
    const stopped = api(() => respond(410, { error: { code: "share_link_unavailable", message: "gone" } }));
    render(<SharedDocPage api={stopped.api} />);
    expect((await screen.findByRole("alert")).textContent).toContain("このリンクは使えません");
    expect(screen.queryByRole("button", { name: "再試行" })).toBeNull();
    cleanup();
    window.location.hash = `#p=${CHILD}`;
    const missing = api((url) => (url === `/api/v1/shares/${TOKEN}/wiki` ? respond(200, info()) : undefined));
    render(<SharedDocPage api={missing.api} />);
    expect((await screen.findByRole("alert")).textContent).toContain("このページは見られません");
    expect(screen.getByRole("link", { name: "最初のページに戻る" })).toBeTruthy();
  });
});

// --- the dialog and the administrators --------------------------------------------------------------------------

function link(patch: Partial<WikiShareLinkOut> = {}): WikiShareLinkOut {
  return {
    id: "l1",
    page_id: ROOT,
    page_title: "新入生の案内",
    created_by: "me",
    created_by_name: "わたし",
    created_at: "2026-12-04T00:00:00Z",
    expires_at: "2027-01-03T00:00:00Z",
    has_password: false,
    subtree: false,
    note: null,
    last_used_at: null,
    state: "active",
    can_revoke: true,
    ...patch,
  };
}

function controllerWith(apiMethods: Record<string, unknown>): AppController {
  return {
    api: { baseUrl: "https://chat.example.com", ...apiMethods },
    store: { me: { id: "me" }, users: new Map() },
    can: () => false,
    setError: vi.fn(),
    setNotice: vi.fn(),
    copyToClipboard: vi.fn(async () => true),
  } as unknown as AppController;
}

describe("「リンクで公開」 (DocPublish.tsx)", () => {
  it("makes a link for 30 days by default, with the subpages when asked, and shows its address once", async () => {
    let links: WikiShareLinkOut[] = [];
    const created = vi.fn(async (_id: string, body: Record<string, unknown>) => {
      const made = link({ id: "new", subtree: body["subtree"] as boolean });
      links = [made];
      return { link: made, url: `/s/${TOKEN}`, path: `/s/${TOKEN}` };
    });
    const controller = controllerWith({ wikiPageLinks: async (): Promise<WikiPageLinksOut> => ({ links, policy: POLICY }), createWikiPageLink: created });
    const onChanged = vi.fn();
    render(<DocPublishDialog controller={controller} page={{ id: ROOT, title: "新入生の案内" }} onClose={() => {}} onChanged={onChanged} />);
    const expiry = (await screen.findByLabelText("期限")) as HTMLSelectElement;
    expect(expiry.value).toBe("d30");
    fireEvent.click(screen.getByLabelText(/子ページも含める/));
    fireEvent.change(screen.getByLabelText("誰向けか（任意）"), { target: { value: "新入生" } });
    fireEvent.click(screen.getByRole("button", { name: /リンクを作る/ }));
    const url = (await screen.findByLabelText("リンクの URL")) as HTMLInputElement;
    expect(url.value).toBe(`https://chat.example.com/s/${TOKEN}`);
    const [pageId, body] = created.mock.calls[0]!;
    expect(pageId).toBe(ROOT);
    expect(body).toMatchObject({ subtree: true, note: "新入生" });
    expect(new Date(String(body["expires_at"])).getTime() - Date.now()).toBeGreaterThan(29.9 * 86_400_000);
    expect(body).not.toHaveProperty("password");
    expect(onChanged).toHaveBeenCalled();
    await waitFor(() => expect(document.querySelector("[data-publish-subtree-mark]")).not.toBeNull());
  });

  it("lists the page's links with their state and revokes one", async () => {
    let links = [link({ id: "a", state: "paused", note: "〇〇先生", created_by: "bob", created_by_name: "ボブ" }), link({ id: "b", has_password: true })];
    const revoke = vi.fn(async (id: string) => {
      links = links.filter((l) => l.id !== id);
    });
    const controller = controllerWith({ wikiPageLinks: async () => ({ links, policy: POLICY }), revokeWikiLink: revoke });
    render(<DocPublishDialog controller={controller} page={{ id: ROOT, title: "新入生の案内" }} onClose={() => {}} onChanged={() => {}} />);
    const first = await waitFor(() => {
      const row = document.querySelector<HTMLElement>('[data-publish-link="paused"]');
      if (!row) throw new Error("not yet");
      return row;
    });
    expect(first.textContent).toContain("〇〇先生");
    expect(first.textContent).toContain("停止中");
    expect(first.textContent).toContain("作った人：ボブ");
    fireEvent.click(within(first).getByRole("button", { name: "取り消す" }));
    const dialog = await screen.findByRole("dialog", { name: "リンクを取り消す" });
    fireEvent.click(within(dialog).getByRole("button", { name: "取り消す" }));
    await waitFor(() => expect(revoke).toHaveBeenCalledWith("a"));
    await waitFor(() => expect(document.querySelector('[data-publish-link="paused"]')).toBeNull());
  });

  it("says why no link can be made", async () => {
    expect(publishBlocked({ ...POLICY, enabled: false })).toBe("ページの公開リンクは管理者が止めています。");
    expect(publishBlocked({ ...POLICY, can_share: false })).toContain("データベース");
    expect(publishBlocked(POLICY)).toBeNull();
    const controller = controllerWith({ wikiPageLinks: async () => ({ links: [], policy: { ...POLICY, enabled: false } }) });
    render(<DocPublishDialog controller={controller} page={{ id: ROOT, title: "x" }} onClose={() => {}} onChanged={() => {}} />);
    expect((await screen.findByText("ページの公開リンクは管理者が止めています。")).closest("[data-publish-blocked]")).not.toBeNull();
    expect(screen.queryByRole("button", { name: /リンクを作る/ })).toBeNull();
  });

  it("the page bar's 🌐 for a public page; ⋯ 「リンクで公開」 only with full access", async () => {
    class PublicWiki extends FakeWiki {
      publicIds = new Set<string>();
      override async wikiPage(pageId: string, etag: string | null): Promise<PageOut | null> {
        const page = await super.wikiPage(pageId, etag);
        return page ? { ...page, public_link: this.publicIds.has(pageId) } : page;
      }
    }
    const open = async (level: "full" | "edit", isPublic: boolean) => {
      const wiki = new PublicWiki();
      wiki.add(item(ROOT, { title: "新入生の案内", my_level: level }), "本文");
      if (isPublic) wiki.publicIds.add(ROOT);
      const store = new Store();
      const hub = new WikiHub({ api: wiki, store, options: { debounceMs: 10, feedDelayMs: 5, resolveDelayMs: 5 } });
      hub.applyBootstrap({ change_seq: 1 });
      const controller = {
        store,
        api: Object.assign(Object.create(wiki) as object, { baseUrl: "https://chat.example.com", wikiBacklinks: async () => [], lookupWikiPages: async () => [], wikiPageLinks: async () => ({ links: [], policy: POLICY }) }),
        engine: { wiki: hub },
        isGuest: false,
        isAdmin: false,
        accountKey: "test",
        setError: vi.fn(),
        setNotice: vi.fn(),
        copyPageLink: vi.fn(async () => {}),
        attachmentMeta: async () => null,
        linkPreviews: new Map(),
      } as unknown as AppController;
      render(<DocPage controller={controller} pageId={ROOT} onOpenPage={() => {}} onShare={() => {}} onTrash={() => {}} onAddChild={() => {}} />);
      await screen.findByText("本文");
    };
    vi.stubGlobal("matchMedia", (query: string) => ({ matches: query === COMPACT_QUERY ? false : false, addEventListener: () => {}, removeEventListener: () => {} }));
    vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
    await open("full", true);
    const mark = document.querySelector<HTMLElement>("[data-page-public]")!;
    expect(mark.getAttribute("aria-label")).toBe("リンクで公開中（ログインしない人も読めます）");
    fireEvent.keyDown(screen.getByRole("button", { name: "ページの操作" }), { key: "Enter" });
    const menu = await screen.findByRole("menu");
    fireEvent.click(within(menu).getByRole("menuitem", { name: "リンクで公開" }));
    expect(await screen.findByRole("dialog", { name: "「新入生の案内」をリンクで公開" })).toBeTruthy();
    cleanup();
    await open("edit", false);
    expect(document.querySelector("[data-page-public]")).toBeNull();
    fireEvent.keyDown(screen.getByRole("button", { name: "ページの操作" }), { key: "Enter" });
    const editorMenu = await screen.findByRole("menu");
    expect(within(editorMenu).queryByRole("menuitem", { name: "リンクで公開" })).toBeNull();
  });

  it("管理 → ドキュメント: the switches and every link (the page's title, never its body)", async () => {
    const update = vi.fn(async (patch: Record<string, unknown>) => ({ links_enabled: patch["links_enabled"] ?? true, link_max_days: 90, link_password_required: false, default_days: 30 }));
    const controller = controllerWith({
      adminWikiLinkSettings: async () => ({ links_enabled: true, link_max_days: 90, link_password_required: false, default_days: 30 }),
      adminWikiLinks: async () => ({ links: [link({ id: "x", page_title: "研究室マニュアル", created_by: "bob", created_by_name: "ボブ" })], next_cursor: null }),
      updateAdminWikiLinkSettings: update,
      adminRevokeWikiLink: vi.fn(async () => {}),
    });
    render(<AdminDocLinks controller={controller} />);
    const toggle = await screen.findByRole("switch", { name: "ページの公開リンクを使えるようにする" });
    expect(screen.getByText("研究室マニュアル")).toBeTruthy();
    fireEvent.click(toggle);
    await waitFor(() => expect(update).toHaveBeenCalledWith({ links_enabled: false }));
  });
});
