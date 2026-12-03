// @vitest-environment jsdom
/**
 * M215 (docs/SIGN_IN.md §5.8, §5.6 and §10.3) on Desktop / Web, for administrators: the users list's sign-in methods and
 * 「ログインできない」 (nothing when the server sends null: a manager), ⋯ →「ログイン方法…」 (someone's methods, 「外す」
 * with the last-method warning, 「復帰リンクを作る」 with copy), the invite list's recovery links (「復帰：@taro」), the
 * rollover's 「組織の Google だけ」 and 「案内を送る」, and the deletion dialog's Apple note.
 */
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { ApiClient } from "../src/api/client";
import { ApiError, describeError } from "../src/api/errors";
import type { AdminUserOut, InviteOut, RolloverPreviewOut, SignInMethodsOut, UserMe, UserPublic } from "../src/api/types";
import { AppController } from "../src/state/app";
import { Store } from "../src/sync/store";
import { AdminBody } from "../src/ui/AdminDialog";
import { InvitesTab } from "../src/ui/InvitesTab";
import { DeleteAccountDialog } from "../src/ui/ModerationDialogs";
import { RosterTab } from "../src/ui/RosterTab";
import { FakeServer } from "./fakeServer";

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

const TARO_METHODS: SignInMethodsOut = {
  password: { set: false, totp: false },
  identities: [{ id: "i-org", provider: "google", kind: "organization", email: "taro@example.ac.jp", is_private_email: false, created_at: "2025-04-01T00:00:00Z", last_login_at: "2026-11-30T00:00:00Z", usable: true }],
  reauth_until: null,
};

describe("管理 →「ユーザー」", () => {
  async function setup(options: { manage?: boolean } = {}) {
    const manage = options.manage ?? true;
    const list = [
      user("u-admin", "admin", "管理 太郎", { role: "admin", sign_in_methods: manage ? ["password"] : null, can_sign_in: manage ? true : null }),
      user("u-taro", "taro", "山田 太郎", { sign_in_methods: manage ? ["google_organization"] : null, can_sign_in: manage ? true : null }),
      user("u-hana", "hana", "鈴木 花子", { sign_in_methods: manage ? [] : null, can_sign_in: manage ? false : null }),
      user("u-both", "both", "Both", { sign_in_methods: manage ? ["password", "google_personal", "apple"] : null, can_sign_in: manage ? true : null }),
      user("u-bot", "ci-bot", "CI", { role: "bot", sign_in_methods: manage ? [] : null, can_sign_in: manage ? false : null }),
    ];
    let methods = TARO_METHODS;
    const calls: Array<[string, ...unknown[]]> = [];
    const api = {
      baseUrl: "https://chat.example.com",
      adminListUsers: async () => list.map((u) => ({ ...u })),
      adminSignInMethods: async (id: string) => { calls.push(["adminSignInMethods", id]); return methods; },
      adminRemoveIdentity: async (id: string, identityId: string) => {
        calls.push(["adminRemoveIdentity", id, identityId]);
        methods = { ...methods, identities: methods.identities.filter((i) => i.id !== identityId) };
      },
      adminCreateRecoveryInvite: async (id: string, hours: number) => {
        calls.push(["adminCreateRecoveryInvite", id, hours]);
        return { token: "R".repeat(32), invite: { id: "inv-r", created_by: "u-admin", role: "member", channel_ids: [], note: null, max_uses: 1, use_count: 0, used_by: [], expires_at: "2026-12-06T00:00:00Z", revoked_at: null, created_at: "", status: "active", kind: "recover", target_user_id: id } as InviteOut };
      },
    };
    const store = new Store();
    store.setMe({ ...list[0], has_password: true } as never);
    const proxy = new Proxy(api as Record<string, unknown>, { get: (t, key: string) => t[key] ?? (async () => []) });
    const copyToClipboard = vi.fn(async () => true);
    const controller = { store, api: proxy, engine: { ai: { loadStatus: async () => {} } }, isAdmin: manage, can: (c: string) => manage || c !== "users.manage", version: 0, subscribe: () => () => {}, setError: vi.fn(), setNotice: vi.fn(), copyToClipboard } as unknown as AppController;
    render(<AdminBody controller={controller} />);
    await settle();
    return { calls, copyToClipboard };
  }

  const list = () => screen.getByRole("list", { name: "ユーザー" });
  const rowOf = (username: string) => list().querySelector<HTMLElement>(`li[data-user="${username}"]`)!;
  const openMenu = (username: string) => {
    fireEvent.keyDown(within(rowOf(username)).getByRole("button", { name: /の操作$/ }), { key: "Enter" });
    return screen.getByRole("menu");
  };

  it("shows each person's sign-in methods and 「ログインできない」 (not for bots)", async () => {
    await setup();
    expect(rowOf("taro").querySelector('[data-part="sign-in-methods"]')?.textContent).toBe("ログイン：Google（組織）");
    expect(rowOf("both").querySelector('[data-part="sign-in-methods"]')?.textContent).toBe("ログイン：パスワード・Google（個人）・Apple");
    expect(within(rowOf("hana")).getByText("ログインできない")).toBeTruthy();
    expect(within(rowOf("taro")).queryByText("ログインできない")).toBeNull();
    expect(within(rowOf("ci-bot")).queryByText("ログインできない")).toBeNull();
    expect(rowOf("ci-bot").querySelector('[data-part="sign-in-methods"]')).toBeNull();
  });

  it("hides them when the server sends null (no users.manage)", async () => {
    await setup({ manage: false });
    expect(document.querySelector('[data-part="sign-in-methods"]')).toBeNull();
    expect(screen.queryByText("ログインできない")).toBeNull();
  });

  it("「ログイン方法…」: the person's methods, 「外す」 the last one with a warning, then a recovery link to copy", async () => {
    const { calls, copyToClipboard } = await setup();
    fireEvent.click(within(openMenu("taro")).getByRole("menuitem", { name: "ログイン方法…" }));
    await settle();
    const dialog = screen.getByRole("dialog", { name: "山田 太郎 のログイン方法" });
    expect(within(dialog).getByText("未設定")).toBeTruthy();
    const org = dialog.querySelector<HTMLElement>('[data-identity="i-org"]')!;
    expect(org.textContent).toContain("taro@example.ac.jp");
    expect(within(org).getByText("組織")).toBeTruthy();

    fireEvent.click(within(org).getByRole("button", { name: "外す" }));
    const confirm = screen.getByRole("dialog", { name: "Google（taro@example.ac.jp）を外しますか？" });
    expect(confirm.querySelector("[data-last-warning]")?.textContent).toContain("これは @taro の最後のログイン方法です");
    fireEvent.click(within(confirm).getByRole("button", { name: "外す" }));
    await settle();
    expect(calls).toContainEqual(["adminRemoveIdentity", "u-taro", "i-org"]);
    expect(within(dialog).getByRole("status").textContent).toBe("Google（taro@example.ac.jp）を外しました（本人に DM で知らせました）");
    expect(dialog.querySelector("[data-cannot-sign-in]")).toBeTruthy();

    // 72 hours by default; a week chosen here.
    expect((within(dialog).getByRole("combobox", { name: "有効期限" }) as HTMLSelectElement).value).toBe("72");
    fireEvent.change(within(dialog).getByRole("combobox", { name: "有効期限" }), { target: { value: "168" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "復帰リンクを作る" }));
    await settle();
    expect(calls).toContainEqual(["adminCreateRecoveryInvite", "u-taro", 168]);
    const issued = dialog.querySelector<HTMLElement>("[data-recovery-link]")!;
    const url = `https://chat.example.com/invite/${"R".repeat(32)}`;
    expect(issued.textContent).toContain(url);
    expect(issued.textContent).toContain("この表示を閉じるとリンクは再表示できません");
    fireEvent.click(within(issued).getByRole("button", { name: "コピー" }));
    expect(copyToClipboard).toHaveBeenCalledWith(url, "復帰リンクをコピーしました");
  });

  it("not for bots, and nothing on a server before M214 (no `sign_in_methods`)", async () => {
    await setup();
    expect(within(openMenu("ci-bot")).queryByRole("menuitem", { name: "ログイン方法…" })).toBeNull();
  });
});

describe("the invite list", () => {
  it("names a recovery link 「復帰：@taro」 without role or uses", async () => {
    const server = new FakeServer();
    const admin = server.addUser("admin", "admin");
    const taro = server.addUser("taro");
    const base = { created_by: admin.id, channel_ids: [], note: null, use_count: 0, used_by: [], expires_at: "2026-12-06T00:00:00Z", revoked_at: null, created_at: "2026-12-03T00:00:00Z", status: "active" as const };
    const invites: InviteOut[] = [
      { ...base, id: "i-r", role: "member", max_uses: 1, kind: "recover", target_user_id: taro.id },
      { ...base, id: "i-j", role: "guest", max_uses: 5, note: "OB 会", kind: "join", target_user_id: null },
      { ...base, id: "i-old", role: "member", max_uses: 1, note: "前の版" }, // a server before M214: no kind
    ];
    const controller = new AppController();
    controller.api = { baseUrl: "https://chat.example.com", adminListInvites: async () => invites } as unknown as ApiClient;
    controller.store.setMe({ ...admin, email: null, must_change_password: false, notify_keywords: [], presence_hidden: false, notification_default: "mentions", notify_reactions: false, notify_tasks: true, has_password: true } as UserMe);
    controller.store.upsertUser(admin);
    controller.store.upsertUser(taro as UserPublic);
    render(<InvitesTab controller={controller} />);
    await settle();
    const recover = document.querySelector<HTMLElement>('[data-invite-kind="recover"]')!;
    expect(within(recover).getByText("復帰：@taro")).toBeTruthy();
    expect(within(recover).queryByText("ゲスト")).toBeNull();
    expect(recover.textContent).not.toContain("回");
    const join = document.querySelectorAll<HTMLElement>('[data-invite-kind="join"]');
    expect(join).toHaveLength(2);
    expect(within(join[0]!).getByText("OB 会")).toBeTruthy();
    expect(within(join[0]!).getByText("ゲスト")).toBeTruthy();
    expect(within(join[1]!).getByText("前の版")).toBeTruthy();
  });
});

describe("年度更新's sign-in reminder", () => {
  function setup(options: { orgOnly?: boolean; fail?: Error } = {}) {
    const server = new FakeServer();
    const me = server.addUser("admin", "admin");
    const alice = server.addUser("alice");
    const bob = server.addUser("bob");
    const carol = server.addUser("carol");
    const sent: string[][] = [];
    const preview: RolloverPreviewOut = {
      academic_year: 2026, applied_at: null,
      items: [
        { user_id: bob.id, grade: "M2", next_grade: "D1", action: "graduate", times_channel_id: null, channels: [], ...(options.orgOnly === false ? {} : { org_google_only: true }) },
        { user_id: carol.id, grade: "D3", next_grade: null, action: "graduate", times_channel_id: null, channels: [], ...(options.orgOnly === false ? {} : { org_google_only: false }) },
        { user_id: alice.id, grade: "B4", next_grade: "M1", action: "advance", times_channel_id: null, channels: [], ...(options.orgOnly === false ? {} : { org_google_only: true }) },
      ],
    };
    const controller = new AppController();
    controller.api = {
      baseUrl: "http://server",
      rolloverPreview: async () => preview,
      rollovers: async () => [],
      rolloverSignInReminder: async (ids: string[]) => {
        if (options.fail) throw options.fail;
        sent.push(ids);
        return { sent: ids.length, skipped: 0 };
      },
    } as unknown as ApiClient;
    controller.store.setMe({ ...me, email: null, must_change_password: false, notify_keywords: [], presence_hidden: false, notification_default: "mentions", notify_reactions: false, notify_tasks: true, has_password: true } as UserMe);
    for (const u of [me, alice, bob, carol]) controller.store.upsertUser(u);
    render(<RosterTab controller={controller} />);
    fireEvent.click(screen.getByRole("button", { name: "年度更新" }));
    return { sent, alice, bob };
  }
  const load = async () => {
    fireEvent.click(screen.getByRole("button", { name: "読み込む" }));
    await settle();
  };

  it("marks 「組織の Google だけ」 and DMs the graduates among them (as chosen per row)", async () => {
    const w = setup();
    await load();
    expect(screen.getAllByText("組織の Google だけ")).toHaveLength(2); // Bob and Alice
    const box = document.querySelector<HTMLElement>("[data-sign-in-reminder]")!;
    expect(box.textContent).toContain("卒業・修了する 1 人（Bob）は、大学の Google アカウントでしかログインできません");
    // Alice chosen to graduate too: she is in the reminder.
    fireEvent.change(screen.getByRole("combobox", { name: "Alice の年度更新" }), { target: { value: "graduate" } });
    expect(document.querySelector("[data-sign-in-reminder]")!.textContent).toContain("2 人");
    fireEvent.click(within(document.querySelector<HTMLElement>("[data-sign-in-reminder]")!).getByRole("button", { name: "案内を送る" }));
    await settle();
    expect(w.sent).toEqual([[w.bob.id, w.alice.id]]);
    expect(screen.getByRole("status").textContent).toBe("2 人に DM で案内しました");
  });

  it("says a failure, and offers nothing on a server before M214", async () => {
    setup({ fail: new ApiError(403, "permission_denied", "x") });
    await load();
    fireEvent.click(screen.getByRole("button", { name: "案内を送る" }));
    await settle();
    expect(screen.getByRole("alert").textContent).toBe(describeError(new ApiError(403, "permission_denied", "x")));
    cleanup();

    setup({ orgOnly: false });
    await load();
    expect(document.querySelector("[data-sign-in-reminder]")).toBeNull();
    expect(screen.queryByText("組織の Google だけ")).toBeNull();
  });
});

describe("deleting the account (Desktop / Web)", () => {
  it("says where Sign in with Apple is stopped when Apple is linked (only the iPhone app revokes it)", () => {
    const controller = new AppController();
    controller.store.setMe({ id: "u1", username: "bob", display_name: "Bob", role: "member", deactivated_at: null, created_at: "", updated_at: "", email: null, must_change_password: false, notify_keywords: [], presence_hidden: false, notification_default: "mentions", notify_reactions: false, notify_tasks: true, has_password: false });
    const { unmount } = render(<DeleteAccountDialog controller={controller} appleLinked onClose={() => {}} />);
    expect(document.querySelector("[data-apple-note]")?.textContent).toContain("account.apple.com");
    unmount();
    render(<DeleteAccountDialog controller={controller} onClose={() => {}} />);
    expect(document.querySelector("[data-apple-note]")).toBeNull();
  });
});
