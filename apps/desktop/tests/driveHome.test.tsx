// @vitest-environment jsdom
/**
 * 2026-12-10 (docs/DRIVE.md §13.4): a browser opened at `<server>/drive` shows 「ドライブ」 itself, as the rail opens it.
 */
import { useSyncExternalStore } from "react";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { ApiClient } from "../src/api/client";
import { AppController } from "../src/state/app";
import { SyncEngine } from "../src/sync/engine";
import { Store } from "../src/sync/store";
import { COMPACT_QUERY } from "../src/ui/compact";
import { ApiError } from "../src/api/errors";
import type { DriveLocationOut } from "../src/api/types";
import { addressLocation, driveAddress, parseDriveAddress } from "../src/drive/address";
import { MainScreen } from "../src/ui/MainScreen";
import { parseEntryPath } from "../src/ui/routes";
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
  history.replaceState(null, "", "/");
  act(() => controller.requestOpenDriveHome());
  await settle();
  expect(screen.getByRole("complementary", { name: "場所" })).toBeTruthy();
  // The address follows: 「ドライブ」 (no location listed here, so no folder's names), then `/` back in a conversation.
  expect(location.pathname).toBe("/drive");
  fireEvent.click(within(screen.getByRole("navigation", { name: "チャンネルとDM" })).getByRole("button", { name: /^#?lab$/ }));
  await settle();
  expect(location.pathname).toBe("/");
  engine.stop();
});

it("the browser's `/drive` is taken at start (the address stays) and asks for 「ドライブ」 once revealed", async () => {
  history.replaceState(null, "", "/drive");
  const controller = new AppController();
  const inner = controller as unknown as { takeEntryPath(): void; revealEntry(): Promise<void>; entryDriveHome: boolean };
  inner.takeEntryPath();
  expect(location.pathname).toBe("/drive");
  expect(controller.entryWaiting).toBe(true);
  expect(inner.entryDriveHome).toBe(true);
  expect(controller.openedAtLink).toBe(true);
  await inner.revealEntry();
  expect(controller.openDriveHomeRequest).toBe(1);
  expect(inner.entryDriveHome).toBe(false);
});

describe("an address by names (2026-12-10, docs/DRIVE.md §13.4)", () => {
  const loc = (id: string, kind: "workspace" | "user" | "channel", name: string, channel_id: string | null = null): DriveLocationOut => ({
    id, kind, channel_id, user_id: null, root_id: `${id}-root`, name, can_write: true, can_manage: false, can_share: false, external_links: false, quota_bytes: null, used_bytes: 0, item_count: 0,
  });
  const LAB = loc("lab", "workspace", "研究室ドライブ");
  const SEMINAR = loc("sem", "channel", "Seminar", "c1");

  it("is made from the place and the names, and read back", () => {
    expect(driveAddress(LAB, ["ゼミ資料", "a/b?#%"], "論文.pdf")).toBe(`/drive/lab/${encodeURIComponent("ゼミ資料")}/a%2Fb%3F%23%25/${encodeURIComponent("論文.pdf")}`);
    expect(driveAddress(loc("me", "user", "マイドライブ"), [])).toBe("/drive/my");
    expect(driveAddress(SEMINAR, ["x"])).toBe("/drive/c/Seminar/x");
    expect(parseEntryPath(`/drive/lab/${encodeURIComponent("ゼミ資料")}/x%20y`)).toEqual({ kind: "drivePath", segments: ["lab", "ゼミ資料", "x y"] });
    expect(parseEntryPath("/drive/lab/%E0%A4%A")).toEqual({ kind: "driveHome" }); // a broken escape
    expect(parseDriveAddress(["LAB", "a"])).toEqual({ place: "lab", path: ["a"] });
    expect(parseDriveAddress(["my"])).toEqual({ place: "my", path: [] });
    expect(parseDriveAddress(["c", "seminar", "a", "b"])).toEqual({ place: "channel", name: "seminar", path: ["a", "b"] });
    expect(parseDriveAddress(["c"])).toBeNull();
    expect(parseDriveAddress(["other"])).toBeNull();
    expect(addressLocation({ place: "channel", name: "seminar" }, [LAB, SEMINAR])).toBe(SEMINAR);
    expect(addressLocation({ place: "lab" }, [SEMINAR])).toBeNull();
  });

  function withApi(api: Record<string, unknown>) {
    const controller = new AppController();
    const store = new Store();
    (controller as unknown as { active: unknown }).active = { serverUrl: "http://server", username: "bob", api, store, engine: null, me: null, leaving: false };
    const errors: unknown[] = [];
    controller.setError = (error: unknown) => { errors.push(error); };
    return { controller, errors };
  }

  it("opens the folder, or a file's folder with its viewer; not found: a notice and the location's top", async () => {
    const lookup = vi.fn(async (_location: string, path: string) => {
      if (path === "ゼミ資料/2026") return { item: { id: "f", kind: "folder", parent_id: "p" }, path: [] };
      if (path === "ゼミ資料/論文.pdf") return { item: { id: "d", kind: "file", parent_id: "p" }, path: [] };
      throw new ApiError(404, "drive_item_not_found", "Not found");
    });
    const { controller, errors } = withApi({ driveLocations: async () => ({ locations: [LAB, SEMINAR] }), driveLookup: lookup });
    expect(await controller.openDriveAddress(["lab", "ゼミ資料", "2026"])).toBe(true);
    expect(lookup).toHaveBeenLastCalledWith("lab", "ゼミ資料/2026");
    expect(controller.openDriveRequest).toEqual({ locationId: "lab", folderId: "f" });
    expect(await controller.openDriveAddress(["lab", "ゼミ資料", "論文.pdf"])).toBe(true);
    expect(controller.openDriveRequest).toEqual({ locationId: "lab", folderId: "p", itemId: "d", open: true });
    expect(await controller.openDriveAddress(["c", "SEMINAR"])).toBe(true);
    expect(controller.openDriveRequest).toEqual({ locationId: "sem", folderId: "sem-root" });
    expect(await controller.openDriveAddress(["lab", "消えた"])).toBe(false);
    expect(controller.openDriveRequest).toEqual({ locationId: "lab", folderId: "lab-root" });
    expect(String(errors.at(-1))).toContain("見つかりません");
    const before = controller.openDriveHomeRequest;
    expect(await controller.openDriveAddress(["c", "nowhere"])).toBe(false);
    expect(controller.openDriveHomeRequest).toBe(before + 1);
  });
});
