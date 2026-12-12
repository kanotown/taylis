// @vitest-environment jsdom
/**
 * M245 (docs/MEMBERSHIP.md §7): merging channels — the lines, 「ほかのチャンネルを統合…」 (a dry run first) and an archived
 * channel's 「#A に統合されました」 with the way there.
 */
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import type { ChannelMergeOut, ChannelOut } from "../src/api/types";
import { COMPACT_QUERY } from "../src/ui/compact";
import type { AppController } from "../src/state/app";
import { MergedNotice } from "../src/ui/MainScreen";
import { canMergeInto, MergeChannelsDialog, mergeCandidates } from "../src/ui/MergeChannelsDialog";
import { systemMessageText } from "../src/ui/systemMessage";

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

it("the merge lines read with today's names, the server's text when a channel is not known", () => {
  const names: Record<string, string> = { a: "Alice", b: "Bob", c: "Carol" };
  const channels: Record<string, string> = { x: "seminar", y: "reading" };
  const line = (kind: "channels_merged" | "channel_merged_into", user_ids: string[], channel_ids: string[]) => ({ body: "server text", system_event: { kind, actor_id: "a", user_ids, channel_ids } });
  const text = (message: ReturnType<typeof line>) => systemMessageText(message, (id) => names[id], (id) => channels[id]);
  expect(text(line("channels_merged", ["b", "c"], ["x", "y"]))).toBe("Alice が #seminar、#reading を統合しました（Bob、Carol が加わりました）");
  expect(text(line("channels_merged", [], ["x"]))).toBe("Alice が #seminar を統合しました");
  expect(text(line("channel_merged_into", [], ["y"]))).toBe("Alice がこのチャンネルを #reading に統合しました");
  expect(text(line("channels_merged", ["b"], ["gone"]))).toBe("server text");
});

const channelState = (id: string, name: string, patch: Partial<ChannelOut> & { isMember?: boolean } = {}) => ({
  id, type: "public", name, archived: false, times_owner_id: null, isMember: true, ...patch,
}) as unknown as Parameters<typeof mergeCandidates>[1] & { name: string };

it("who sees 「ほかのチャンネルを統合…」 and which channels it offers", () => {
  const target = channelState("t", "target");
  const all = [target, channelState("a", "alpha"), channelState("p", "mine", { type: "private" }), channelState("q", "theirs", { type: "private", isMember: false }), channelState("z", "old", { archived: true }), channelState("m", "times-x", { times_owner_id: "u" }), channelState("d", "", { type: "dm" })];
  expect(mergeCandidates(all as never, target).map((c) => c.name)).toEqual(["alpha", "mine"]);
  expect(canMergeInto(target as never, () => true)).toBe(true);
  expect(canMergeInto(target as never, () => false)).toBe(false);
  expect(canMergeInto(channelState("z", "old", { archived: true }) as never, () => true)).toBe(false);
});

it("the dialog: pick, see who joins (guests counted) and what happens, then merge", async () => {
  const target = channelState("t", "seminar");
  const store = { channels: new Map([["t", target], ["b", channelState("b", "seminar-2025", { type: "private" })], ["c", channelState("c", "reading")]]) };
  const answer = (dry: boolean): ChannelMergeOut => ({ channel: { id: "t" } as ChannelOut, sources: [], added_count: 3, guest_count: 1, dry_run: dry });
  const mergeChannels = vi.fn(async (_id: string, _sources: string[], dry: boolean) => answer(dry));
  const setNotice = vi.fn();
  const onClose = vi.fn();
  const controller = { store, mergeChannels, setNotice } as unknown as AppController;
  render(<MergeChannelsDialog controller={controller} channel={target as never} onClose={onClose} />);
  const dialog = within(screen.getByRole("dialog"));
  expect((dialog.getByRole("button", { name: "次へ" }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.click(dialog.getByLabelText("seminar-2025"));
  fireEvent.click(dialog.getByLabelText("reading"));
  fireEvent.click(dialog.getByRole("button", { name: "次へ" }));
  await settle();
  expect(mergeChannels).toHaveBeenLastCalledWith("t", ["b", "c"], true);
  expect(dialog.getByText("3 人が #seminar に加わります（うちゲスト 1 人）")).toBeTruthy();
  expect(dialog.getByText(/#reading、#seminar-2025 はアーカイブされます/)).toBeTruthy(); // in the list's order
  expect(dialog.getByText(/ゲストも #seminar の過去のメッセージ/)).toBeTruthy();
  fireEvent.click(dialog.getByRole("button", { name: "統合する" }));
  await settle();
  expect(mergeChannels).toHaveBeenLastCalledWith("t", ["b", "c"], false);
  expect(setNotice).toHaveBeenCalledWith("#seminar に統合しました");
  expect(onClose).toHaveBeenCalled();
});

it("an archived channel merged into another says where it went and opens it (when I may)", () => {
  const lab = channelState("lab", "lab");
  const onOpen = vi.fn();
  const controller = { store: { getChannel: (id: string) => (id === "lab" ? lab : undefined) }, isGuest: false } as unknown as AppController;
  const { unmount } = render(<MergedNotice controller={controller} targetId="lab" onOpen={onOpen} />);
  const notice = document.querySelector("[data-merged-notice]") as HTMLElement;
  expect(notice.textContent).toContain("このチャンネルは #lab に統合されました");
  fireEvent.click(within(notice).getByRole("button", { name: "#lab を開く" }));
  expect(onOpen).toHaveBeenCalledWith("lab");
  unmount();
  // Not one I know (a private channel I am not in): the words alone.
  render(<MergedNotice controller={controller} targetId="elsewhere" onOpen={onOpen} />);
  expect(document.querySelector("[data-merged-notice]")?.textContent).toContain("別のチャンネルに統合されました");
  expect(screen.queryByRole("button")).toBeNull();
});
