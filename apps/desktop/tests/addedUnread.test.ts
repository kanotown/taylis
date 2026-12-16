/**
 * M246 (SYNC_PROTOCOL.md §10.1 12.): a line that added me counts as one unread row, like a message without a mention
 * (apps/shared/unread-count-rules.json, shared with the server's rule, iOS and Android).
 */
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

import type { MessageOut } from "../src/api/types";
import { SyncEngine } from "../src/sync/engine";
import { countsAsUnread } from "../src/sync/readGate";
import { Store } from "../src/sync/store";
import { FakeServer } from "./fakeServer";

interface Case {
  name: string;
  message: {
    sender_id: string;
    type: string;
    parent_id: string | null;
    also_in_channel: boolean;
    deleted: boolean;
    system_event: { kind: string; actor_id: string; user_ids: string[]; channel_ids: string[] | null } | null;
  };
  expect: boolean;
}
const rules = JSON.parse(readFileSync(join(dirname(fileURLToPath(import.meta.url)), "../../shared/unread-count-rules.json"), "utf8")) as { me: string; cases: Case[] };

describe("countsAsUnread (apps/shared/unread-count-rules.json)", () => {
  it.each(rules.cases.map((c) => [c.name, c] as const))("%s", (_name, c) => {
    expect(countsAsUnread(c.message, rules.me)).toBe(c.expect);
  });
});

describe("a line that added me (M246)", () => {
  it("makes the conversation unread without a mention, and only for the people it names", async () => {
    const server = new FakeServer();
    const alice = server.addUser("alice");
    const bob = server.addUser("bob");
    const carol = server.addUser("carol");
    const channel = server.createChannel("general", alice.id);
    server.join(channel.id, bob.id);
    server.join(channel.id, carol.id);
    const engines = [bob, carol].map((person) => {
      const store = new Store();
      const engine = new SyncEngine(
        { api: server.apiFor(person.id), connect: server.connectorFor(person.id), store, getAccessToken: () => "token", sleep: async () => {}, random: () => 0.5, isActive: () => false },
        { pageSize: 3, gapLimit: 5, reconnectMinMs: 0 },
      );
      return { store, engine };
    });
    for (const { engine } of engines) await engine.start();
    for (const { engine } of engines) await engine.idle();

    const event: MessageOut["system_event"] = { kind: "members_added", actor_id: alice.id, user_ids: [bob.id], channel_ids: null };
    server.post(channel.id, alice.id, "Alice が Bob を追加しました", undefined, null, [], { type: "system", systemEvent: event });
    for (const { engine } of engines) await engine.idle();

    const [bobs, carols] = engines.map(({ store }) => store.getChannel(channel.id));
    expect([bobs?.unreadCount, bobs?.mentionCount]).toEqual([1, 0]);
    expect(bobs?.firstUnreadAt).not.toBeNull();
    expect([carols?.unreadCount, carols?.mentionCount]).toEqual([0, 0]);
  });
});
