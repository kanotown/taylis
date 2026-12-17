// @vitest-environment jsdom
/**
 * M244 (docs/SECURITY.md §3.1): channels open to guests. A guest browses them (no 「チャンネルを作成」, no preview: a row
 * they are not in opens nothing, 「参加」 joins); everyone else sees which channels are open; administrators and managers
 * switch it in the channel's details.
 */
import { useSyncExternalStore } from "react";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import type { ApiClient } from "../src/api/client";
import type { ChannelOut } from "../src/api/types";
import { AppController } from "../src/state/app";
import { SyncEngine } from "../src/sync/engine";
import { Store } from "../src/sync/store";
import { COMPACT_QUERY } from "../src/ui/compact";
import { ChannelBrowserDialog } from "../src/ui/ChannelBrowserDialog";
import { AdminBody } from "../src/ui/AdminDialog";
import { MainScreen } from "../src/ui/MainScreen";
import { canSetGuestJoinable } from "../src/ui/roles";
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

function channelOut(id: string, name: string, patch: Partial<ChannelOut> = {}): ChannelOut {
  return {
    id, type: "public", name, topic: null, purpose: null, archived: false, created_by: null, last_seq: 0, last_message_at: null,
    created_at: "2026-12-01T00:00:00Z", updated_at: "2026-12-01T00:00:00Z", membership: null, dm_user_ids: null, member_count: 3,
    posting_policy: "everyone", guest_joinable: false, ...patch,
  };
}

/** The browser with a stub controller: `role` decides what it offers. */
function browser(role: "guest" | "member", listed: ChannelOut[]) {
  const store = new Store();
  const joinChannel = vi.fn(async (id: string) => ({ ...listed.find((c) => c.id === id)!, membership: { role: "member", joined_at: "2026-12-10T00:00:00Z" } }));
  const controller = {
    store,
    isGuest: role === "guest",
    api: { channels: async () => listed, joinChannel },
    setError: vi.fn(),
    leaveChannel: vi.fn(async () => true),
  } as unknown as AppController;
  const onOpen = vi.fn();
  const onClose = vi.fn();
  render(<ChannelBrowserDialog controller={controller} onClose={onClose} onOpen={onOpen} onCreate={() => {}} />);
  return { joinChannel, onOpen, onClose };
}

const dialog = () => within(screen.getByRole("dialog"));

it("a guest: the channels open to guests, joined with 「参加」 (a row opens nothing), no 「チャンネルを作成」", async () => {
  const mine = channelOut("c1", "project", { membership: { role: "member", joined_at: "2026-12-01T00:00:00Z" } });
  const lobby = channelOut("c2", "lobby", { guest_joinable: true, topic: "ゲストも歓迎" });
  const { joinChannel, onOpen } = browser("guest", [mine, lobby]);
  await settle();
  expect(dialog().queryByRole("button", { name: "チャンネルを作成" })).toBeNull();
  expect(dialog().getByText(/参加すると、メッセージとメンバーが見えるようになります/)).toBeTruthy();
  // No 「ゲストも参加可」 badge for a guest: everything they can join is.
  expect(dialog().queryByText("ゲストも参加可")).toBeNull();
  fireEvent.click(dialog().getByText("lobby"));
  expect(onOpen).not.toHaveBeenCalled();
  fireEvent.click(dialog().getByRole("button", { name: "参加" }));
  await settle();
  expect(joinChannel).toHaveBeenCalledWith("c2");
  expect(onOpen).toHaveBeenCalledWith("c2");
});

it("a guest with nothing to join is told where the channels come from", async () => {
  const mine = channelOut("c1", "project", { membership: { role: "member", joined_at: "2026-12-01T00:00:00Z" } });
  browser("guest", [mine]);
  await settle();
  expect(dialog().getByText(/管理者がゲストにも開いたチャンネルがここに出ます/)).toBeTruthy();
});

it("a member sees which channels are open to guests, and opens one to read before joining", async () => {
  const lobby = channelOut("c2", "lobby", { guest_joinable: true });
  const closed = channelOut("c3", "closed");
  const { onOpen } = browser("member", [lobby, closed]);
  await settle();
  expect(dialog().getByRole("button", { name: "チャンネルを作成" })).toBeTruthy();
  expect(dialog().getAllByText("ゲストも参加可")).toHaveLength(1);
  fireEvent.click(dialog().getByText("lobby"));
  expect(onOpen).toHaveBeenCalledWith("c2");
});

it("who may switch it: administrators and managers, a public channel that is not a times or archived", () => {
  const manage = () => true;
  const none = () => false;
  expect(canSetGuestJoinable({ type: "public" }, manage)).toBe(true);
  expect(canSetGuestJoinable({ type: "public" }, none)).toBe(false);
  expect(canSetGuestJoinable({ type: "private" }, manage)).toBe(false);
  expect(canSetGuestJoinable({ type: "public", times_owner_id: "u" }, manage)).toBe(true); // M249
  expect(canSetGuestJoinable({ type: "public", archived: true }, manage)).toBe(false);
  expect(canSetGuestJoinable({ type: "dm" }, manage)).toBe(false);
});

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

/** bob (admin or member) in #lab. */
async function details(role: "admin" | "member") {
  const server = new FakeServer();
  const alice = server.addUser("alice");
  const bob = server.addUser("bob", role);
  const lab = server.createChannel("lab", alice.id).id;
  server.join(lab, bob.id);
  const store = new Store();
  const inner = server.apiFor(bob.id);
  const engine = new SyncEngine(
    { api: inner, connect: server.connectorFor(bob.id), store, getAccessToken: () => "t", sleep: async () => {}, random: () => 0.5, isActive: () => true },
    { reconnectMinMs: 0 },
  );
  const updateChannel = vi.fn(async (id: string, patch: { guest_joinable?: boolean }) => ({ ...store.getChannel(id)!, ...patch }) as ChannelOut);
  const target = {
    ...inner,
    baseUrl: "http://server",
    updateChannel,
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
  const nav = within(screen.getByRole("navigation", { name: "チャンネルとDM" }));
  fireEvent.click(nav.getByRole("button", { name: /^#?lab$/ }));
  await settle();
  fireEvent.click(within(document.querySelector("main header") as HTMLElement).getByRole("button", { name: "lab" }));
  await settle();
  return { engine, updateChannel, store, lab };
}

it("an administrator switches 「ゲストも参加できる」 in the channel's details; a member only reads it", async () => {
  const { engine, updateChannel, store, lab } = await details("admin");
  const region = within(within(screen.getByRole("dialog")).getByRole("region", { name: "チャンネル情報" }));
  const toggle = region.getByRole("switch", { name: "ゲストも参加できる" }) as HTMLInputElement;
  expect(toggle.checked).toBe(false);
  fireEvent.click(toggle);
  await settle();
  expect(updateChannel).toHaveBeenCalledWith(lab, { guest_joinable: true });
  expect(store.getChannel(lab)?.guest_joinable).toBe(true);
  expect(toggle.checked).toBe(true);
  engine.stop();
  cleanup();

  const member = await details("member");
  const plain = within(within(screen.getByRole("dialog")).getByRole("region", { name: "チャンネル情報" }));
  expect(plain.queryByRole("switch", { name: "ゲストも参加できる" })).toBeNull();
  expect(plain.queryByText("ゲストも参加できるチャンネルです")).toBeNull();
  act(() => { member.store.upsertChannel({ ...member.store.getChannel(member.lab)!, guest_joinable: true }); });
  await settle();
  expect(plain.getByText("ゲストも参加できるチャンネルです")).toBeTruthy();
  member.engine.stop();
});

it("管理 →「チャンネル」: a public channel (a times too) opens to guests from the list, without joining it", async () => {
  const store = new Store();
  store.upsertChannel(channelOut("c1", "lobby"), { isMember: false });
  store.upsertChannel(channelOut("c2", "secret", { type: "private", membership: { role: "owner", joined_at: "2026-12-01T00:00:00Z" } }), { isMember: true });
  store.upsertChannel(channelOut("c3", "times-bob", { times_owner_id: "u-bob" }), { isMember: false });
  const setGuestJoinable = vi.fn(async (id: string, on: boolean) => {
    store.upsertChannel({ ...channelOut(id, "lobby"), guest_joinable: on });
    return true;
  });
  const api = new Proxy({}, { get: () => async () => [] });
  const controller = { store, api, engine: null, isAdmin: true, can: () => true, version: 0, subscribe: () => () => {}, setError: vi.fn(), setNotice: vi.fn(), setGuestJoinable } as unknown as AppController;
  render(<AdminBody controller={controller} />);
  await settle();
  fireEvent.click(screen.getByRole("tab", { name: "チャンネル" }));
  await settle();
  const rowOf = (name: string) => screen.getByText(name).closest("li") as HTMLElement;
  expect(within(rowOf("secret")).queryByRole("switch")).toBeNull();
  // M249: a times too.
  expect(within(rowOf("times-bob")).getByRole("switch", { name: "ゲストも参加可" })).toBeTruthy();
  const toggle = within(rowOf("lobby")).getByRole("switch", { name: "ゲストも参加可" }) as HTMLInputElement;
  expect(toggle.checked).toBe(false);
  fireEvent.click(toggle);
  await settle();
  expect(setGuestJoinable).toHaveBeenCalledWith("c1", true);
});

it("a guest's store holds no channel they are not in: only 「チャンネルを探す」 lists the open ones (not ✏️ / ⌘K)", async () => {
  const server = new FakeServer();
  const alice = server.addUser("alice");
  const guest = server.addUser("guest");
  (server.users.get(guest.id) as { role: string }).role = "guest";
  const lab = server.createChannel("lab", alice.id).id;
  server.join(lab, guest.id);
  const lobby = server.createChannel("lobby", alice.id).id;
  const store = new Store();
  const engine = new SyncEngine(
    { api: server.apiFor(guest.id), connect: server.connectorFor(guest.id), store, getAccessToken: () => "t", sleep: async () => {}, random: () => 0.5, isActive: () => true },
    { reconnectMinMs: 0 },
  );
  await engine.start();
  await engine.idle();
  await settle();
  expect(store.me?.role).toBe("guest");
  expect(store.getChannel(lab)?.isMember).toBe(true);
  expect(store.getChannel(lobby)).toBeUndefined();
  engine.stop();
});
