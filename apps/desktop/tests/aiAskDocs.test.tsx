// @vitest-environment jsdom
/**
 * M202 (docs/AI.md §17.3): 「AI に聞く」 answers that cite wiki pages and drive files too — the sources mixed with the
 * messages in number order (icon, title, place, date, excerpt), a page opening in ドキュメント and a file in the drive's
 * viewer (at the cited PDF page) or its folder, the answer's [n] for them as links that do the same, the new line
 * before asking and the private note.
 */
import { useSyncExternalStore } from "react";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { type AiDocSourceOut, type AiSourceOut, askSources, docSourceLink, docSourcePath, linkCitations } from "../src/api/ai";
import type { ApiClient } from "../src/api/client";
import type { DriveItemOut, MessageOut, SearchOut } from "../src/api/types";
import { AppController, type DriveLinkState } from "../src/state/app";
import { SyncEngine } from "../src/sync/engine";
import { Store } from "../src/sync/store";
import { SearchView, type SearchSnapshot } from "../src/ui/SearchView";
import { EMPTY_SEARCH, type SearchParams } from "../src/ui/search";
import { FakeServer } from "./fakeServer";

// The real viewer draws a PDF with pdf.js; here it only says what it was opened with.
vi.mock("../src/ui/DriveViewer", () => ({
  DriveViewer: ({ item, page, onClose }: { item: DriveItemOut; page?: number | null; onClose: () => void }) => (
    <div data-testid="drive-viewer" data-item={item.id} data-page={String(page ?? "")}>
      <button type="button" onClick={onClose}>close viewer</button>
    </div>
  ),
}));

beforeEach(() => {
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  HTMLElement.prototype.scrollIntoView = () => {};
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const settle = (ms = 0) => act(async () => { await new Promise((resolve) => setTimeout(resolve, ms)); });

const PAGE_ID = "0193a000-0000-7000-8000-00000000aaaa";
const FILE_ID = "0193a000-0000-7000-8000-00000000bbbb";
const ZIP_ID = "0193a000-0000-7000-8000-00000000cccc";
const LOCATION_ID = "0193a000-0000-7000-8000-00000000dddd";

const page = (n: number, extra: Partial<AiDocSourceOut> = {}): AiDocSourceOut => ({
  n,
  kind: "page",
  title: "GPU サーバの使い方",
  path: "ドキュメント / 研究室の手引き",
  page_id: PAGE_ID,
  file_id: null,
  location_id: null,
  page_number: null,
  updated_at: "2026-11-02T03:00:00Z",
  excerpt: "GPU サーバは予約制です",
  ...extra,
});

const file = (n: number, extra: Partial<AiDocSourceOut> = {}): AiDocSourceOut => ({
  n,
  kind: "file",
  title: "運用メモ.pdf",
  path: "ドライブ / 研究室ドライブ / 2025 年度",
  page_id: null,
  file_id: FILE_ID,
  location_id: LOCATION_ID,
  page_number: 2,
  updated_at: "2025-12-01T03:00:00Z",
  excerpt: "電源は月曜に落とします",
  ...extra,
});

const message = (n: number, messageId: string): AiSourceOut => ({
  n,
  message_id: messageId,
  channel_id: "c1",
  parent_id: null,
  sender_id: "u1",
  created_at: "2026-10-01T03:00:00Z",
  excerpt: `抜粋 ${n}`,
});

describe("pure parts", () => {
  it("askSources: messages, pages and files in number order", () => {
    const rows = askSources({ sources: [message(1, "m-1"), message(4, "m-4")], doc_sources: [file(3), page(2)] });
    expect(rows.map((row) => [row.n, row.kind])).toEqual([[1, "message"], [2, "page"], [3, "file"], [4, "message"]]);
    // An older server: no doc_sources at all.
    expect(askSources({ sources: [message(1, "m-1")] }).map((row) => row.kind)).toEqual(["message"]);
  });

  it("linkCitations: a page's [n] links to /p/, a file's to /d/, numbered together with the messages", () => {
    const out = linkCitations("A [1]、B [2][3]、C [2, 3]、D [4] [1, 4]", [message(1, "m-1")], "http://s/", [page(2), file(3)]);
    expect(out).toBe(
      `A [1](http://s/m/m-1)、B [2](http://s/p/${PAGE_ID})[3](http://s/d/${FILE_ID})、C [2](http://s/p/${PAGE_ID}) [3](http://s/d/${FILE_ID})、D [4] [1, 4]`,
    );
    expect(docSourceLink("http://s", file(3, { file_id: null }))).toBeNull();
  });

  it("docSourcePath: the first parts in the UI's language", () => {
    expect(docSourcePath(page(1))).toBe("ドキュメント / 研究室の手引き");
    expect(docSourcePath(file(1))).toBe("ドライブ / 研究室ドライブ / 2025 年度");
    expect(docSourcePath(file(1, { path: "ドライブ / #lab" }))).toBe("ドライブ / #lab");
  });
});

/** #lab of bob with the AI bot, a real engine against the fake server, and the search screen. */
async function setup() {
  const server = new FakeServer();
  server.aiAskRoute = true;
  const alice = server.addUser("alice");
  const bob = server.addUser("bob");
  const channelId = server.createChannel("lab", alice.id).id;
  server.join(channelId, bob.id);
  server.createAiAgent({ username: "ai-chikuwa", name: "ちくわ", character: "", model: "claude-opus-5-5" });
  const posted = server.post(channelId, alice.id, "GPU サーバの予約は田中さんに").message;
  const store = new Store();
  const inner = server.apiFor(bob.id);
  const engine = new SyncEngine(
    { api: inner, connect: server.connectorFor(bob.id), store, getAccessToken: () => "t", sleep: async () => {}, random: () => 0.5, isActive: () => true },
    { reconnectMinMs: 0 },
  );
  const empty: SearchOut = { hits: [], keywords: [], filters: { text: "", has: [], is_thread: false, is_times: false, exclude_archived: false, unresolved: [] }, limit: 30, offset: 0, has_more: false, total: 0, total_capped: false };
  const target = { ...inner, baseUrl: "http://server", search: async () => empty } as unknown as Record<string, unknown>;
  const api = new Proxy(target, { get: (t, key: string) => t[key] ?? (async () => []) }) as unknown as ApiClient;
  await engine.start();
  await engine.idle();
  await settle();
  const controller = new AppController();
  (controller as unknown as { active: unknown }).active = { serverUrl: "http://server", username: "bob", api, store, engine, me: store.me, leaving: false };
  const onOpen = vi.fn();
  const params: SearchParams = { ...EMPTY_SEARCH, q: "GPU サーバの予約" };
  render(<Screen controller={controller} store={store} engine={engine} params={params} onOpen={onOpen} />);
  await settle();
  return { server, alice, posted, controller, onOpen };
}

function Screen({ controller, store, engine, params, onOpen }: { controller: AppController; store: Store; engine: SyncEngine; params: SearchParams; onOpen: (m: MessageOut) => void }) {
  useSyncExternalStore(
    (listener) => {
      const subs = [controller.subscribe(listener), store.subscribe(listener), engine.subscribe(listener)];
      return () => subs.forEach((unsubscribe) => unsubscribe());
    },
    () => `${controller.version}:${store.version}:${engine.status}`,
  );
  return <SearchView controller={controller} params={params} tab="messages" onTabChange={() => {}} onChange={() => {}} onOpen={onOpen} onClose={() => {}} snapshot={{ current: null as SearchSnapshot | null }} />;
}

const panel = () => screen.getByTestId("ai-ask");

function driveItem(id: string, name: string, contentType: string): DriveItemOut {
  return {
    id,
    location_id: LOCATION_ID,
    parent_id: "0193a000-0000-7000-8000-00000000eeee",
    kind: "file",
    name,
    content_type: contentType,
    size_bytes: 1000,
    trashed_at: null,
    file: { preview: null, has_thumbnail: false },
  } as unknown as DriveItemOut;
}

it("the answer's pages and files: mixed with the messages, and they open in place", async () => {
  const { server, alice, posted, controller, onOpen } = await setup();
  expect(within(panel()).getByTestId("ai-ask-target").textContent).toBe("質問と見つかったメッセージ・ドキュメント・ファイルは ちくわ (Anthropic) に送られます");
  fireEvent.click(within(panel()).getByRole("button", { name: "AI に聞く" }));
  await settle();
  const run = server.lastAiRun()!;
  server.updateAiRun(run.id, {
    status: "done",
    output: "予約は田中さんへ [1]。手順は [2]、電源は [3]。古い資料は [4]。",
    omitted_count: 3,
    finished_at: new Date().toISOString(),
    sources: [{ n: 1, message_id: posted.id, channel_id: posted.channel_id, parent_id: null, sender_id: alice.id, created_at: posted.created_at, excerpt: "GPU サーバの予約は田中さんに" }],
    doc_sources: [file(3), page(2), file(4, { title: "古い資料.zip", file_id: ZIP_ID, page_number: null, path: "ドライブ / #lab" })],
  });
  await settle();
  expect(within(panel()).getByText("非公開の 3 件は、このボットに送れないため除きました")).toBeTruthy();

  // The sources in number order: the message, the page, the files (each with its icon and place).
  const list = within(panel()).getByRole("list", { name: "出典" });
  const rows = within(list).getAllByRole("button");
  expect(rows.map((row) => row.getAttribute("data-source-kind"))).toEqual(["message", "page", "file", "file"]);
  expect(rows[1]!.textContent).toContain("[2]");
  expect(rows[1]!.textContent).toContain("GPU サーバの使い方");
  expect(rows[1]!.textContent).toContain("ドキュメント / 研究室の手引き");
  expect(rows[1]!.textContent).toContain("更新");
  expect(rows[1]!.textContent).toContain("GPU サーバは予約制です");
  expect(rows[2]!.textContent).toContain("運用メモ.pdf");
  expect(rows[2]!.textContent).toContain("ドライブ / 研究室ドライブ / 2025 年度");
  expect(rows[2]!.querySelector("[data-drive-icon]")).not.toBeNull();
  expect(rows[3]!.textContent).toContain("ドライブ / #lab");

  // A page opens in ドキュメント.
  const openPage = vi.spyOn(controller, "requestOpenPage");
  fireEvent.click(rows[1]!);
  await settle();
  expect(openPage).toHaveBeenLastCalledWith(PAGE_ID);

  // A PDF opens in the drive's viewer, at the cited page.
  const pdf = driveItem(FILE_ID, "運用メモ.pdf", "application/pdf");
  const zip = driveItem(ZIP_ID, "古い資料.zip", "application/zip");
  const links: Record<string, DriveLinkState> = {
    [FILE_ID]: { state: "ok", detail: { item: pdf, path: [], location_kind: "workspace" } } as unknown as DriveLinkState,
    [ZIP_ID]: { state: "ok", detail: { item: zip, path: [], location_kind: "channel" } } as unknown as DriveLinkState,
  };
  vi.spyOn(controller, "driveLink").mockImplementation(async (id: string) => links[id] ?? { state: "unreadable" });
  const shown = vi.spyOn(controller, "openDriveLink").mockImplementation(async () => true);
  fireEvent.click(rows[2]!);
  await settle();
  const viewer = within(panel()).getByTestId("drive-viewer");
  expect(viewer.getAttribute("data-item")).toBe(FILE_ID);
  expect(viewer.getAttribute("data-page")).toBe("2");
  fireEvent.click(within(viewer).getByRole("button", { name: "close viewer" }));
  await settle();
  expect(within(panel()).queryByTestId("drive-viewer")).toBeNull();
  // A file no viewer shows: in its folder in 「ドライブ」 (the app's own way, which also says when it cannot be read).
  fireEvent.click(rows[3]!);
  await settle();
  expect(shown).toHaveBeenLastCalledWith(ZIP_ID);
  expect(within(panel()).queryByTestId("drive-viewer")).toBeNull();

  // The answer's [n]: the message's opens the message, a page's the page, a file's the viewer.
  fireEvent.click(within(panel()).getByRole("button", { name: "1" }));
  await settle();
  expect(onOpen).toHaveBeenLastCalledWith(expect.objectContaining({ id: posted.id }));
  const pageCitation = within(panel()).getByRole("button", { name: "2" });
  expect(pageCitation.getAttribute("data-citation")).toBe("page");
  fireEvent.click(pageCitation);
  await settle();
  expect(openPage).toHaveBeenCalledTimes(2);
  const fileCitation = within(panel()).getByRole("button", { name: "3" });
  expect(fileCitation.getAttribute("data-citation")).toBe("file");
  fireEvent.click(fileCitation);
  await settle();
  expect(within(panel()).getByTestId("drive-viewer").getAttribute("data-page")).toBe("2");
  // A cited file is a chip in the sentence, not the drive's card.
  expect(panel().querySelector("[data-drive-card]")).toBeNull();
});

it("an older server's run (no doc_sources): the messages as before, a page's [n] stays text", async () => {
  const { server, alice, posted } = await setup();
  fireEvent.click(within(panel()).getByRole("button", { name: "AI に聞く" }));
  await settle();
  const run = server.lastAiRun()!;
  expect("doc_sources" in run).toBe(false); // the fake server answers as an older one would
  server.updateAiRun(run.id, {
    status: "done",
    output: "予約は [1]、手順は [2]。",
    finished_at: new Date().toISOString(),
    sources: [{ n: 1, message_id: posted.id, channel_id: posted.channel_id, parent_id: null, sender_id: alice.id, created_at: posted.created_at, excerpt: "GPU サーバの予約は田中さんに" }],
  });
  await settle();
  const rows = within(within(panel()).getByRole("list", { name: "出典" })).getAllByRole("button");
  expect(rows.map((row) => row.getAttribute("data-source-kind"))).toEqual(["message"]);
  expect(within(panel()).queryByRole("button", { name: "2" })).toBeNull();
  expect(within(panel()).getByText(/手順は \[2\]/)).toBeTruthy();
});
