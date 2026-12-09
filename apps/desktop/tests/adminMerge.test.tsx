// @vitest-environment jsdom
/**
 * M242 (docs/SIGN_IN.md §16.7) on Desktop / Web, for administrators: ⋯ →「昔のアカウントにまとめる…」 only on an active
 * person who joined with an invite link (not for a manager's list, where `joined_by_invite` is null); the old accounts
 * offered (no bots, administrators, the source, people created after it or used within 30 days; deactivated people stay;
 * 「ログインできない」 first, close names first, the search box); the preview (methods, role, channels joined and left,
 * DMs, counts, the warning); 「まとめる」 then the list read again and 「@B にまとめました」; a 409 shown in the dialog.
 */
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "../src/api/errors";
import type { AccountMergePreviewOut, AdminUserOut } from "../src/api/types";
import type { AppController } from "../src/state/app";
import { Store } from "../src/sync/store";
import { UsersTab } from "../src/ui/AdminUsersTab";
import { canMergeFrom, lastUsedAt, lastUsedText, matchesCandidateSearch, mergeCandidates, nameCloseness, usedRecently } from "../src/ui/mergeCandidates";

const settle = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });

beforeEach(() => localStorage.clear());
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function user(id: string, username: string, display_name: string, extra: Partial<AdminUserOut> = {}): AdminUserOut {
  return {
    id, username, display_name, email: null, role: "member", must_change_password: false, totp_enabled: false,
    deactivated_at: null, created_at: "2026-04-01T00:00:00Z", updated_at: "2026-04-01T00:00:00Z", ...extra,
  };
}

const NOW = Date.parse("2026-12-09T00:00:00Z");
const daysAgo = (days: number, now = NOW) => new Date(now - days * 86_400_000).toISOString();
const OLD = "2026-09-29T00:00:00Z"; // the Mattermost import
const JOINED = "2026-12-05T00:00:00Z"; // the invite link

/** The new invited account (A) and a lab with old accounts around it. */
function people(now = NOW): AdminUserOut[] {
  return [
    user("u-admin", "admin", "管理 太郎", { role: "admin", created_at: "2026-01-01T00:00:00Z", last_login_at: daysAgo(1, now), can_sign_in: true, joined_by_invite: false }),
    user("u-new", "taro.yamada", "Yamada Taro", { role: "guest", created_at: JOINED, last_login_at: daysAgo(1, now), can_sign_in: true, joined_by_invite: true, sign_in_methods: ["google_personal"] }),
    user("u-yamada", "yamada", "山田 太郎", { created_at: OLD, last_active_at: "2025-03-15T03:00:00Z", can_sign_in: false, joined_by_invite: false }),
    user("u-suzuki", "suzuki", "鈴木 花子", { created_at: OLD, can_sign_in: false, joined_by_invite: false, last_login_at: null, last_active_at: null }),
    user("u-yamada2", "h.yamada", "山田 花子", { created_at: OLD, deactivated_at: "2026-10-01T00:00:00Z", can_sign_in: false, joined_by_invite: false }),
    user("u-taro", "taro", "Taro Sato", { created_at: OLD, last_login_at: "2024-01-10T00:00:00Z", can_sign_in: true, joined_by_invite: false }),
    user("u-busy", "busy", "Busy Bee", { created_at: OLD, last_active_at: daysAgo(3, now), can_sign_in: true, joined_by_invite: false }),
    user("u-later", "later", "Later Comer", { created_at: "2026-12-07T00:00:00Z", can_sign_in: false, joined_by_invite: true }),
    user("u-boss", "boss", "Old Admin", { role: "admin", created_at: OLD, can_sign_in: false, joined_by_invite: false }),
    user("u-bot", "ci-bot", "CI", { role: "bot", created_at: OLD, can_sign_in: false, joined_by_invite: false }),
    user("u-gone", "deleted-1a2b3c", "退会したユーザー", { created_at: OLD, deactivated_at: "2026-10-02T00:00:00Z", can_sign_in: false, joined_by_invite: false }),
    user("u-off-new", "off.new", "Off New", { created_at: JOINED, deactivated_at: "2026-12-06T00:00:00Z", can_sign_in: true, joined_by_invite: true }),
  ];
}
const find = (list: AdminUserOut[], id: string) => list.find((u) => u.id === id)!;

describe("the rules", () => {
  it("offers the item only to administrators, on an active person who joined with an invite link (not me)", () => {
    const list = people();
    const source = find(list, "u-new");
    expect(canMergeFrom(source, { manage: true, self: false })).toBe(true);
    expect(canMergeFrom(source, { manage: false, self: false })).toBe(false);
    expect(canMergeFrom(source, { manage: true, self: true })).toBe(false);
    expect(canMergeFrom(find(list, "u-off-new"), { manage: true, self: false })).toBe(false); // deactivated
    expect(canMergeFrom(find(list, "u-yamada"), { manage: true, self: false })).toBe(false); // not invited
    expect(canMergeFrom({ ...source, joined_by_invite: null }, { manage: true, self: false })).toBe(false); // a manager's list
    expect(canMergeFrom({ ...source, joined_by_invite: undefined }, { manage: true, self: false })).toBe(false); // a server before M242
    expect(canMergeFrom({ ...source, role: "bot" }, { manage: true, self: false })).toBe(false);
  });

  it("leaves out bots, administrators, the source, anonymized people, later people and those used within 30 days", () => {
    const list = people();
    const shown = mergeCandidates(list, find(list, "u-new"), "", NOW).map((u) => u.username);
    expect(shown.sort()).toEqual(["h.yamada", "suzuki", "taro", "yamada"]);
    // Used 29 days ago: out; 31 days ago: in (by the sign-in or the activity, whichever is later).
    expect(usedRecently({ last_login_at: daysAgo(29), last_active_at: null }, NOW)).toBe(true);
    expect(usedRecently({ last_login_at: daysAgo(40), last_active_at: daysAgo(10) }, NOW)).toBe(true);
    expect(usedRecently({ last_login_at: daysAgo(31), last_active_at: undefined }, NOW)).toBe(false);
    expect(usedRecently({ last_login_at: null, last_active_at: null }, NOW)).toBe(false);
    // Created at the same moment as the source: not before it.
    expect(mergeCandidates([...list, user("u-same", "same", "Same", { created_at: JOINED })], find(list, "u-new"), "", NOW).map((u) => u.username)).not.toContain("same");
  });

  it("orders 「ログインできない」 first, then names close to the source's, then by name", () => {
    const list = people();
    const order = mergeCandidates(list, find(list, "u-new"), "", NOW).map((u) => u.username);
    // yamada (username in taro.yamada) and h.yamada (shares `yamada`) can't sign in; suzuki neither but shares nothing;
    // taro can sign in, so last although its username is in the source's.
    expect(order).toEqual(["yamada", "h.yamada", "suzuki", "taro"]);
  });

  it("the search box filters by display name and username and puts the best match first", () => {
    const list = [...people(), user("u-hanako", "hanako", "Hanako", { created_at: OLD, can_sign_in: false, email: "yamada@example.jp" })];
    const source = find(list, "u-new");
    expect(mergeCandidates(list, source, "花子", NOW).map((u) => u.username)).toEqual(["h.yamada", "suzuki"]);
    expect(mergeCandidates(list, source, "@yamada", NOW).map((u) => u.username)).toEqual(["yamada", "h.yamada"]);
    expect(mergeCandidates(list, source, "hanako", NOW).map((u) => u.username)).toEqual(["hanako"]); // not by email
    expect(mergeCandidates(list, source, "yamada@example", NOW)).toEqual([]);
    expect(matchesCandidateSearch({ display_name: "山田 太郎", username: "yamada" }, "ＹＡＭＡＤＡ")).toBe(true);
  });

  it("measures how close two names are", () => {
    expect(nameCloseness({ display_name: "山田太郎", username: "x" }, { display_name: "山田 太郎", username: "yamada" })).toBe(3);
    expect(nameCloseness({ display_name: "Yamada Taro", username: "taro.yamada" }, { display_name: "山田 太郎", username: "yamada" })).toBe(2);
    expect(nameCloseness({ display_name: "Yamada Taro", username: "t-yamada" }, { display_name: "山田 花子", username: "h.yamada" })).toBe(1);
    expect(nameCloseness({ display_name: "Yamada Taro", username: "taro.yamada" }, { display_name: "鈴木 花子", username: "suzuki" })).toBe(0);
  });

  it("the last used date, or 「使ったことなし」", () => {
    expect(lastUsedAt({ last_login_at: "2025-01-01T00:00:00Z", last_active_at: "2025-03-15T03:00:00Z" })).toBe("2025-03-15T03:00:00Z");
    expect(lastUsedText({ last_login_at: "2025-03-15T03:00:00Z", last_active_at: null })).toBe("最後に使った日 2025年3月15日");
    expect(lastUsedText({ last_login_at: null, last_active_at: null })).toBe("使ったことなし");
  });
});

const PREVIEW = (source: AdminUserOut, target: AdminUserOut): AccountMergePreviewOut => ({
  source,
  target,
  role_after: "guest",
  sign_in_methods: ["google_personal"],
  password_moves: false,
  channels_joined: [{ id: "c-ob", name: "ob-og" }],
  channels_left: [{ id: "c-lab", name: "lab-general" }, { id: "c-paper", name: "papers" }],
  dms_moved: 2,
  dms_kept: 1,
  messages: 1234,
  reactions: 56,
});

describe("管理 →「ユーザー」→ ⋯ →「昔のアカウントにまとめる…」", () => {
  async function setup(options: { manage?: boolean; previewError?: ApiError; mergeError?: ApiError } = {}) {
    const manage = options.manage ?? true;
    let list = people(Date.now()).map((u) => (manage ? u : { ...u, joined_by_invite: null, sign_in_methods: null, can_sign_in: null }));
    const calls: Array<[string, ...unknown[]]> = [];
    const api = {
      baseUrl: "https://chat.example.com",
      adminListUsers: async () => { calls.push(["adminListUsers"]); return list.map((u) => ({ ...u })); },
      adminMergePreview: async (sourceId: string, targetId: string) => {
        calls.push(["adminMergePreview", sourceId, targetId]);
        if (options.previewError) throw options.previewError;
        return PREVIEW(find(list, sourceId), find(list, targetId));
      },
      adminMergeUser: async (sourceId: string, targetId: string) => {
        calls.push(["adminMergeUser", sourceId, targetId]);
        if (options.mergeError) throw options.mergeError;
        const merged = { ...find(list, targetId), role: "guest", can_sign_in: true, sign_in_methods: ["google_personal" as const] };
        list = list.filter((u) => u.id !== sourceId).map((u) => (u.id === targetId ? merged : u));
        return merged;
      },
    };
    const store = new Store();
    store.setMe({ ...list[0], has_password: true } as never);
    const proxy = new Proxy(api as Record<string, unknown>, { get: (target, key: string) => target[key] ?? (async () => []) });
    const setNotice = vi.fn();
    const setError = vi.fn();
    const controller = { store, api: proxy, isAdmin: manage, can: (c: string) => manage || c !== "users.manage", version: 0, subscribe: () => () => {}, setError, setNotice, copyToClipboard: vi.fn() } as unknown as AppController;
    render(<UsersTab controller={controller} />);
    await settle();
    return { calls, setNotice, setError };
  }

  const list = () => screen.getByRole("list", { name: "ユーザー" });
  const rowOf = (username: string) => list().querySelector<HTMLElement>(`li[data-user="${username}"]`)!;
  const openMenu = (username: string) => {
    fireEvent.keyDown(within(rowOf(username)).getByRole("button", { name: /の操作$/ }), { key: "Enter" });
    return screen.getByRole("menu");
  };
  const closeMenu = () => fireEvent.keyDown(screen.getByRole("menu"), { key: "Escape" });
  const mergeItem = (menu: HTMLElement) => within(menu).queryByRole("menuitem", { name: "昔のアカウントにまとめる…" });

  async function openDialog() {
    fireEvent.click(mergeItem(openMenu("taro.yamada"))!);
    await settle();
    return screen.getByRole("dialog", { name: "Yamada Taro を昔のアカウントにまとめる" });
  }

  it("shows the item only on active people who joined with an invite link", async () => {
    await setup();
    expect(mergeItem(openMenu("taro.yamada"))).toBeTruthy();
    closeMenu();
    expect(mergeItem(openMenu("yamada"))).toBeNull(); // an old account
    closeMenu();
    expect(mergeItem(openMenu("off.new"))).toBeNull(); // invited but deactivated
    closeMenu();
    expect(mergeItem(openMenu("ci-bot"))).toBeNull();
  });

  it("not for a manager (no users.manage; the server sends joined_by_invite null)", async () => {
    await setup({ manage: false });
    expect(screen.queryByText("昔のアカウントにまとめる…")).toBeNull();
    const trigger = within(rowOf("taro.yamada")).queryByRole("button", { name: /の操作$/ });
    if (trigger) {
      fireEvent.keyDown(trigger, { key: "Enter" });
      expect(mergeItem(screen.getByRole("menu"))).toBeNull();
    }
  });

  it("lists the old accounts with their badges and last use, and the search narrows them", async () => {
    await setup();
    const dialog = await openDialog();
    const candidates = within(dialog).getByRole("list", { name: "昔のアカウントの候補" });
    const rows = [...candidates.querySelectorAll<HTMLElement>("li[data-candidate]")];
    expect(rows.map((row) => row.dataset.candidate)).toEqual(["yamada", "h.yamada", "suzuki", "taro"]);
    expect(within(rows[0]!).getByText("ログインできない")).toBeTruthy();
    expect(rows[0]!.querySelector('[data-part="last-used"]')?.textContent).toBe("最後に使った日 2025年3月15日");
    expect(within(rows[1]!).getByText("無効")).toBeTruthy();
    expect(within(rows[1]!).getByText("ログインできない")).toBeTruthy();
    expect(rows[2]!.querySelector('[data-part="last-used"]')?.textContent).toBe("使ったことなし");
    expect(within(rows[3]!).queryByText("ログインできない")).toBeNull();

    fireEvent.change(within(dialog).getByRole("searchbox", { name: "昔のアカウントを検索" }), { target: { value: "花子" } });
    expect([...candidates.querySelectorAll<HTMLElement>("li[data-candidate]")].map((row) => row.dataset.candidate)).toEqual(["h.yamada", "suzuki"]);
    fireEvent.change(within(dialog).getByRole("searchbox", { name: "昔のアカウントを検索" }), { target: { value: "nobody" } });
    expect(within(candidates).getByText("該当するアカウントはありません")).toBeTruthy();
  });

  it("previews the merge (channels a guest leaves, the warning), merges, reloads the list and says so", async () => {
    const { calls, setNotice } = await setup();
    const dialog = await openDialog();
    fireEvent.click(within(dialog).getByRole("button", { name: /^山田 太郎/ }));
    await settle();
    expect(calls).toContainEqual(["adminMergePreview", "u-new", "u-yamada"]);
    const part = (name: string) => dialog.querySelector<HTMLElement>(`[data-merge="${name}"]`)!;
    expect(part("direction").textContent).toBe("@taro.yamada（新しい）→ @yamada（昔）");
    expect(part("methods").textContent).toContain("Google（個人）");
    expect(part("methods").textContent).toContain("@yamada のパスワードと 2 要素認証はそのままです");
    expect(part("role").textContent).toContain("ゲスト（今は メンバー）");
    expect(part("joined").textContent).toContain("#ob-og");
    expect(part("left").textContent).toContain("#lab-general");
    expect(part("left").textContent).toContain("#papers");
    expect(part("left").textContent).toContain("ゲストになるため、@taro.yamada が入っていないチャンネルから @yamada を外します");
    expect(part("dms").textContent).toContain("2 件が移ります");
    expect(part("dms").textContent).toContain("1 件は移せません");
    expect(part("counts").textContent).toContain("投稿 1234 件・リアクション 56 件が @yamada のものになります");
    expect(part("warning").textContent).toBe("新しいアカウント @taro.yamada は削除（匿名化）されます。本人はもう一度ログインしてください（次から @yamada として入ります）。下書き・タスク・ページ・ファイルなどは移りません。");

    const loadsBefore = calls.filter(([name]) => name === "adminListUsers").length;
    fireEvent.click(within(dialog).getByRole("button", { name: "まとめる" }));
    await settle();
    expect(calls).toContainEqual(["adminMergeUser", "u-new", "u-yamada"]);
    expect(calls.filter(([name]) => name === "adminListUsers").length).toBe(loadsBefore + 1);
    expect(setNotice).toHaveBeenCalledWith("@yamada にまとめました");
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(rowOf("taro.yamada")).toBeNull();
    expect(within(rowOf("yamada")).queryByText("ログインできない")).toBeNull();
  });

  it("no 「外れるチャンネル」 when nothing is left; back to the list to choose another", async () => {
    await setup();
    const dialog = await openDialog();
    fireEvent.click(within(dialog).getByRole("button", { name: /^Taro Sato/ }));
    await settle();
    expect(dialog.querySelector('[data-merge="direction"]')?.textContent).toBe("@taro.yamada（新しい）→ @taro（昔）");
    fireEvent.click(within(dialog).getByRole("button", { name: "別のアカウントを選ぶ" }));
    expect(within(dialog).getByRole("list", { name: "昔のアカウントの候補" })).toBeTruthy();
  });

  it("shows a 409 from the preview in the dialog, and 「まとめる」 stays off", async () => {
    const { calls } = await setup({ previewError: new ApiError(409, "merge_target_in_use", "in use") });
    const dialog = await openDialog();
    fireEvent.click(within(dialog).getByRole("button", { name: /^山田 太郎/ }));
    await settle();
    expect(within(dialog).getByRole("alert").textContent).toBe("このアカウントは最近（30 日以内）使われています。まとめられるのは、使われていない昔のアカウントだけです");
    expect((within(dialog).getByRole("button", { name: "まとめる" }) as HTMLButtonElement).disabled).toBe(true);
    expect(calls.some(([name]) => name === "adminMergeUser")).toBe(false);
  });

  it("shows a 409 from the merge in the dialog and keeps it open", async () => {
    const { setNotice } = await setup({ mergeError: new ApiError(409, "merge_source_not_invited", "not invited") });
    const dialog = await openDialog();
    fireEvent.click(within(dialog).getByRole("button", { name: /^山田 太郎/ }));
    await settle();
    fireEvent.click(within(dialog).getByRole("button", { name: "まとめる" }));
    await settle();
    expect(within(dialog).getByRole("alert").textContent).toBe("まとめられるのは、招待リンクで入ってきたアカウントだけです");
    expect(screen.getByRole("dialog", { name: "Yamada Taro を昔のアカウントにまとめる" })).toBeTruthy();
    expect(setNotice).not.toHaveBeenCalled();
  });
});
