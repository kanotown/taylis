// @vitest-environment jsdom
/**
 * 2026-12-09: on the wide layout 「チャンネル情報」 / 「会話の情報」 (the sidebar row menu's dialog) also opens from the
 * header — the conversation's name and the first item of its ⋯ — for channels and DMs alike; and 「ログイン中の端末」
 * shows the version each device reported.
 */
import { useSyncExternalStore } from "react";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import type { ApiClient } from "../src/api/client";
import type { SessionOut } from "../src/api/types";
import { AppController } from "../src/state/app";
import { SyncEngine } from "../src/sync/engine";
import { Store } from "../src/sync/store";
import { COMPACT_QUERY } from "../src/ui/compact";
import { MainScreen } from "../src/ui/MainScreen";
import { versionLine } from "../src/ui/Settings";
import { FakeServer } from "./fakeServer";

beforeEach(() => {
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: query === COMPACT_QUERY ? false : false, addEventListener: () => {}, removeEventListener: () => {} }));
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  vi.spyOn(document, "hasFocus").mockReturnValue(true);
  HTMLElement.prototype.scrollIntoView = () => {};
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const settle = (ms = 0) => act(async () => { await new Promise((resolve) => setTimeout(resolve, ms)); });

/** bob in #lab (with alice) and in a DM with alice. */
async function setup() {
  const server = new FakeServer();
  const alice = server.addUser("alice");
  const bob = server.addUser("bob");
  const lab = server.createChannel("lab", alice.id).id;
  server.join(lab, bob.id);
  server.post(lab, alice.id, "こんにちは");
  const dm = server.createChannel("", bob.id, "dm").id;
  server.join(dm, alice.id);
  server.post(dm, alice.id, "DM です");
  const store = new Store();
  const inner = server.apiFor(bob.id);
  const engine = new SyncEngine(
    { api: inner, connect: server.connectorFor(bob.id), store, getAccessToken: () => "t", sleep: async () => {}, random: () => 0.5, isActive: () => true },
    { reconnectMinMs: 0 },
  );
  const target = {
    ...inner,
    baseUrl: "http://server",
    members: async (id: string) => [...server.channels.get(id)!.members].map((user_id) => ({ user_id, role: "member", joined_at: "2026-01-01T00:00:00Z" })),
  } as unknown as Record<string, unknown>;
  const api = new Proxy(target, { get: (t, key: string) => t[key] ?? (async () => []) }) as unknown as ApiClient;
  await engine.start();
  await engine.idle();
  await settle();
  const controller = new AppController();
  (controller as unknown as { active: unknown }).active = { serverUrl: "http://server", username: "bob", api, store, engine, me: store.me, leaving: false };
  render(<Screen controller={controller} store={store} engine={engine} />);
  await settle();
  return { lab, dm, engine };
}

function Screen({ controller, store, engine }: { controller: AppController; store: Store; engine: SyncEngine }) {
  useSyncExternalStore(
    (listener) => {
      const subs = [controller.subscribe(listener), store.subscribe(listener), engine.subscribe(listener)];
      return () => subs.forEach((unsubscribe) => unsubscribe());
    },
    () => `${controller.version}:${store.version}:${engine.status}`,
  );
  return <MainScreen controller={controller} />;
}

const header = () => within(document.querySelector("main header") as HTMLElement);
const sidebar = () => within(screen.getByRole("navigation", { name: "チャンネルとDM" }));
const details = (name: string) => within(screen.getByRole("dialog")).getByRole("region", { name });

async function openRow(name: RegExp) {
  fireEvent.click(sidebar().getByRole("button", { name }));
  await settle();
}

async function closeDialog() {
  fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "戻る" }));
  await settle();
  expect(screen.queryByRole("dialog")).toBeNull();
}

it("a channel: its name in the header and 「チャンネル情報」 at the top of ⋯ open the details", async () => {
  const { engine } = await setup();
  await openRow(/^#?lab$/);
  const name = header().getByRole("button", { name: "lab" });
  expect(name.getAttribute("title")).toBe("チャンネル情報");
  fireEvent.click(name);
  await settle();
  expect(details("チャンネル情報")).toBeTruthy();
  await closeDialog();

  fireEvent.keyDown(header().getByRole("button", { name: "チャンネルの操作" }), { key: "Enter" });
  await settle();
  const first = screen.getAllByRole("menuitem")[0]!;
  expect(first.textContent).toBe("チャンネル情報");
  fireEvent.click(first);
  await settle();
  expect(details("チャンネル情報")).toBeTruthy();
  engine.stop();
});

it("a DM: ⋯ is there with 「会話の情報」, and the name opens it too", async () => {
  const { engine } = await setup();
  // The fake server's DM has no dm_user_ids: its row is named after me.
  fireEvent.click(sidebar().getAllByRole("button").find((button) => button.getAttribute("title") === "Bob")!);
  await settle();
  fireEvent.keyDown(header().getByRole("button", { name: "会話の操作" }), { key: "Enter" });
  await settle();
  const first = screen.getAllByRole("menuitem")[0]!;
  expect(first.textContent).toBe("会話の情報");
  fireEvent.click(first);
  await settle();
  expect(details("会話の情報")).toBeTruthy();
  await closeDialog();

  const name = header().getAllByRole("button").find((button) => button.getAttribute("title") === "会話の情報");
  expect(name).toBeTruthy();
  fireEvent.click(name!);
  await settle();
  expect(details("会話の情報")).toBeTruthy();
  engine.stop();
});

it("「ログイン中の端末」: the version each device reported, none from a browser", () => {
  const session = (app_version: string | null) => ({ device: { app_version } }) as unknown as SessionOut;
  expect(versionLine(session("1.1.1 (159)"))).toBe(" · v1.1.1 (159)");
  expect(versionLine(session("0.1.112"))).toBe(" · v0.1.112");
  expect(versionLine(session("v0.1.112"))).toBe(" · v0.1.112");
  expect(versionLine(session(null))).toBe("");
  expect(versionLine(session("  "))).toBe("");
});
