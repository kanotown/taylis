// @vitest-environment jsdom
/**
 * 2026-12-10 (docs/DRIVE.md §13.4): a browser opened at `<server>/drive` shows 「ドライブ」 itself, as the rail opens it.
 */
import { useSyncExternalStore } from "react";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import type { ApiClient } from "../src/api/client";
import { AppController } from "../src/state/app";
import { SyncEngine } from "../src/sync/engine";
import { Store } from "../src/sync/store";
import { COMPACT_QUERY } from "../src/ui/compact";
import { MainScreen } from "../src/ui/MainScreen";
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
  return { engine, controller };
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


it("`<server>/drive`: 「ドライブ」 opens once the first sync is in", async () => {
  const { engine, controller } = await setup();
  expect(screen.queryByRole("complementary", { name: "場所" })).toBeNull();
  act(() => controller.requestOpenDriveHome());
  await settle();
  expect(screen.getByRole("complementary", { name: "場所" })).toBeTruthy();
  engine.stop();
});

it("the browser's `/drive` is taken at start (the address goes back to /) and asks for 「ドライブ」 once revealed", async () => {
  history.replaceState(null, "", "/drive");
  const controller = new AppController();
  const inner = controller as unknown as { takeEntryPath(): void; revealEntry(): Promise<void>; entryDriveHome: boolean };
  inner.takeEntryPath();
  expect(location.pathname).toBe("/");
  expect(inner.entryDriveHome).toBe(true);
  expect(controller.openedAtLink).toBe(true);
  await inner.revealEntry();
  expect(controller.openDriveHomeRequest).toBe(1);
  expect(inner.entryDriveHome).toBe(false);
});
