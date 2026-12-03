// @vitest-environment jsdom
/**
 * M215 (docs/SIGN_IN.md §9.3 and §5.7): Settings →「アカウント」→「ログイン方法」 on Desktop / Web — the list (password, 2FA
 * with its note, each Google / Apple account, unusable ones), the last usable method greyed out, the re-authentication
 * (the 10-minute window: password and code, or a Google claim; `403 reauth_required` names the ways), linking Google
 * (a claim, POST /users/me/identities), unlinking, setting and removing a password, a server before M214 (the older
 * blocks), and the browser build's return from Google (boot opens 「アカウント」 and the section uses the ticket).
 */
import { useSyncExternalStore } from "react";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { ApiClient } from "../src/api/client";
import { ApiError } from "../src/api/errors";
import { ERROR_MESSAGES } from "../src/api/errorMessages";
import type { AuthMethodsOut, IdentityOut, ReauthRequest, SignInMethodsOut, SsoClaim, UserMe } from "../src/api/types";
import { AppController } from "../src/state/app";
import { saveWorkspaces } from "../src/state/workspaces";
import { canRemovePassword, canUnlink, methodsSummary, organisationOnly, reauthMethods, reauthOpen, reauthRequired, usableCount } from "../src/ui/signIn";
import { SignInMethodsSection } from "../src/ui/SignInMethods";
import { saveSsoPending } from "../src/ui/sso";

const flush = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
const SERVER = "https://chat.example.com";
const LATER = () => new Date(Date.now() + 5 * 60_000).toISOString();

const ME: UserMe = {
  id: "u-bob", username: "bob", display_name: "Bob", role: "member", deactivated_at: null, created_at: "", updated_at: "",
  email: null, must_change_password: false, notify_keywords: [], presence_hidden: false, notification_default: "mentions", notify_reactions: false, notify_tasks: true, has_password: true,
};

function identity(id: string, patch: Partial<IdentityOut> = {}): IdentityOut {
  return { id, provider: "google", kind: "personal", email: `${id}@gmail.com`, is_private_email: false, created_at: "2026-11-01T00:00:00Z", last_login_at: null, usable: true, ...patch };
}
const ORG = identity("org", { kind: "organization", email: "bob@example.ac.jp", last_login_at: "2026-12-01T03:00:00Z" });
const APPLE = identity("apple", { provider: "apple", email: "x7y@privaterelay.appleid.com", is_private_email: true, subject: "001234.ab" });
const PERSONAL: AuthMethodsOut = { password: true, google: { enabled: true, domains: ["example.ac.jp"], label: "例示大学", personal: "invite" }, apple: { enabled: true } };

function methods(patch: Partial<SignInMethodsOut> = {}): SignInMethodsOut {
  return { password: { set: true, totp: false }, identities: [ORG], reauth_until: null, ...patch };
}

/** The signed-in workspace's API as the section uses it; `state.methods` is what the server holds. */
function setup(initial: SignInMethodsOut, options: { auth?: AuthMethodsOut | null; api?: Record<string, unknown> } = {}) {
  const state = { methods: initial };
  const calls = { reauth: [] as ReauthRequest[], link: [] as SsoClaim[], unlink: [] as string[], setPassword: [] as string[], removePassword: [] as Array<[string, string | undefined]> };
  const api = {
    baseUrl: SERVER,
    signInMethods: vi.fn(async () => state.methods),
    authMethods: vi.fn(async () => (options.auth === undefined ? PERSONAL : options.auth)),
    totpStatus: vi.fn(async () => ({ enabled: state.methods.password.totp, recovery_codes_left: 8 })),
    reauth: vi.fn(async (body: ReauthRequest) => {
      calls.reauth.push(body);
      const until = LATER();
      state.methods = { ...state.methods, reauth_until: until };
      return { reauth_until: until };
    }),
    linkIdentity: vi.fn(async (claim: SsoClaim) => {
      calls.link.push(claim);
      state.methods = { ...state.methods, identities: [...state.methods.identities, identity("new", { email: "new@gmail.com", created_at: "2026-12-03T00:00:00Z" })] };
      return state.methods;
    }),
    unlinkIdentity: vi.fn(async (id: string) => {
      calls.unlink.push(id);
      state.methods = { ...state.methods, identities: state.methods.identities.filter((i) => i.id !== id) };
    }),
    setPassword: vi.fn(async (value: string) => {
      calls.setPassword.push(value);
      state.methods = { ...state.methods, password: { set: true, totp: false } };
    }),
    removePassword: vi.fn(async (current: string, code?: string) => {
      calls.removePassword.push([current, code]);
      state.methods = { ...state.methods, password: { set: false, totp: false } };
    }),
    ...options.api,
  };
  const controller = new AppController();
  controller.api = api as unknown as ApiClient;
  controller.store.setMe({ ...ME, has_password: initial.password.set });
  const sessions = vi.fn();
  render(<Section controller={controller} onSessionsChanged={sessions} />);
  return { controller, api, state, calls, sessions };
}

function Section({ controller, onSessionsChanged }: { controller: AppController; onSessionsChanged: () => void }) {
  useSyncExternalStore((listener) => controller.subscribe(listener), () => controller.version);
  return <SignInMethodsSection controller={controller} legacy={<p>LEGACY</p>} onSessionsChanged={onSessionsChanged} />;
}

const list = () => screen.getByRole("list", { name: "ログイン方法" });
const row = (selector: string) => list().querySelector<HTMLElement>(selector)!;
const field = (label: string, scope: HTMLElement = document.body) => within(scope).getByText(label).parentElement!.querySelector("input")!;

beforeEach(() => {
  history.replaceState(null, "", "/");
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  localStorage.clear();
  sessionStorage.clear();
});

describe("the rules", () => {
  it("counts usable methods, keeps the last one, and reads the window and `reauth_required`", () => {
    const one = methods({ password: { set: false, totp: false } });
    expect(usableCount(one)).toBe(1);
    expect(canUnlink(one, ORG)).toBe(false);
    const dead = identity("dead", { usable: false });
    expect(canUnlink({ ...one, identities: [ORG, dead] }, dead)).toBe(true); // an unusable one never counts
    expect(canUnlink({ ...one, identities: [ORG, dead] }, ORG)).toBe(false);
    expect(canRemovePassword(methods({ identities: [] }))).toBe(false);
    expect(canRemovePassword(methods())).toBe(true);
    expect(organisationOnly(one)).toBe(true);
    expect(organisationOnly(methods())).toBe(false);
    expect(reauthOpen(methods({ reauth_until: LATER() }))).toBe(true);
    expect(reauthOpen(methods({ reauth_until: "2020-01-01T00:00:00Z" }))).toBe(false);
    expect(reauthOpen(methods())).toBe(false);
    expect(reauthMethods(methods({ identities: [ORG, APPLE, identity("off", { usable: false })] }))).toEqual(["password", "google", "apple"]);
    expect(reauthRequired(new ApiError(403, "reauth_required", "x", { methods: ["google", "bogus"] }))).toEqual(["google"]);
    expect(reauthRequired(new ApiError(409, "last_sign_in_method", "x"))).toBeNull();
    expect(methodsSummary(["password", "google_organization", "apple"])).toBe("パスワード・Google（組織）・Apple");
  });
});

describe("「ログイン方法」", () => {
  it("lists the password, 2FA with its note, each account (organisation / personal, Apple's private address, unusable), and the link button", async () => {
    setup(methods({ password: { set: true, totp: true }, identities: [ORG, APPLE, identity("off", { usable: false, email: "old@gmail.com" })] }));
    await flush();
    expect(within(row('[data-method="password"]')).getByText("設定済み")).toBeTruthy();
    const totp = row('[data-method="totp"]');
    expect(within(totp).getByText(/^有効/)).toBeTruthy();
    expect(within(totp).getByText("パスワードでのログインにだけ効きます。Google・Apple はそれぞれの 2 段階認証で守ってください")).toBeTruthy();
    const org = row('[data-identity="org"]');
    expect(org.textContent).toContain("bob@example.ac.jp");
    expect(within(org).getByText("組織")).toBeTruthy();
    expect(within(org).getByText(/^最後に使った日：/)).toBeTruthy();
    const apple = row('[data-identity="apple"]');
    expect(apple.textContent).toContain("Apple");
    expect(apple.textContent).toContain("非公開のアドレス");
    expect(apple.textContent).not.toContain("privaterelay");
    expect(within(apple).getByRole("button", { name: "連携を解除" })).toBeTruthy(); // Apple: shown and unlinkable only
    expect(within(row('[data-identity="off"]')).getByText("このサーバでは使えません")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Google アカウントを連携" })).toBeTruthy();
    expect(screen.getByText("Apple は iPhone・iPad のアプリの「ログイン方法」から連携できます")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Apple で/ })).toBeNull();
  });

  it("greys out the last usable method, and says an organisation-only account ends at graduation", async () => {
    setup(methods({ password: { set: false, totp: false }, identities: [ORG, identity("off", { usable: false })] }));
    await flush();
    const org = row('[data-identity="org"]');
    expect((within(org).getByRole("button", { name: "連携を解除" }) as HTMLButtonElement).disabled).toBe(true);
    expect(within(org).getByText("ほかのログイン方法を追加してから外せます")).toBeTruthy();
    expect((within(row('[data-identity="off"]')).getByRole("button", { name: "連携を解除" }) as HTMLButtonElement).disabled).toBe(false);
    expect(within(row('[data-method="password"]')).getByText("未設定")).toBeTruthy();
    expect(within(row('[data-method="password"]')).getByRole("button", { name: "パスワードを設定" })).toBeTruthy();
    expect(row('[data-method="totp"]')).toBeNull(); // 2FA is the password's only
    expect(document.querySelector("[data-org-only]")?.textContent).toContain("大学のアカウントは卒業すると使えなくなります");

    cleanup();
    setup(methods({ identities: [] }));
    await flush();
    const remove = within(row('[data-method="password"]')).getByRole("button", { name: "削除" }) as HTMLButtonElement;
    expect(remove.disabled).toBe(true);
  });

  it("outside the window, unlinking asks who I am first (password and code), then unlinks", async () => {
    const w = setup(methods({ password: { set: true, totp: true }, identities: [ORG, identity("p1")] }));
    await flush();
    fireEvent.click(within(row('[data-identity="p1"]')).getByRole("button", { name: "連携を解除" }));
    const confirm = screen.getByRole("dialog", { name: "Google（p1@gmail.com）の連携を解除しますか？" });
    fireEvent.click(within(confirm).getByRole("button", { name: "連携を解除" }));
    await flush();
    expect(w.calls.unlink).toEqual([]);
    const dialog = screen.getByRole("dialog", { name: "本人の確認" });
    expect(within(dialog).getByRole("button", { name: "Google で確認" })).toBeTruthy();
    fireEvent.change(field("パスワード", dialog), { target: { value: "pw" } });
    fireEvent.change(field("認証アプリの 6 桁のコード（または回復コード）", dialog), { target: { value: "123 456" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "確認する" }));
    await flush();
    expect(w.calls.reauth).toEqual([{ password: "pw", totp_code: "123456" }]);
    expect(w.calls.unlink).toEqual(["p1"]);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByRole("status").textContent).toBe("Google（p1@gmail.com）の連携を解除しました。");
    expect(document.querySelector('[data-identity="p1"]')).toBeNull();
  });

  it("a wrong password stays in the dialog with its reason", async () => {
    const w = setup(methods({ identities: [ORG, identity("p1")] }), { api: { reauth: vi.fn(async () => { throw new ApiError(422, "invalid_password", "x"); }) } });
    await flush();
    fireEvent.click(within(row('[data-identity="p1"]')).getByRole("button", { name: "連携を解除" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "連携を解除" }));
    await flush();
    const dialog = screen.getByRole("dialog", { name: "本人の確認" });
    fireEvent.change(field("パスワード", dialog), { target: { value: "nope" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "確認する" }));
    await flush();
    expect(within(dialog).getByRole("alert").textContent).toBe("パスワードが違います");
    expect(w.calls.unlink).toEqual([]);
  });

  it("inside the window it unlinks at once; Apple's unlink says where Apple's own record is stopped", async () => {
    const w = setup(methods({ identities: [ORG, APPLE], reauth_until: LATER() }));
    await flush();
    fireEvent.click(within(row('[data-identity="apple"]')).getByRole("button", { name: "連携を解除" }));
    const confirm = screen.getByRole("dialog", { name: "Apple（非公開のアドレス）の連携を解除しますか？" });
    expect(within(confirm).getByText(/ほかのサーバでの Apple のログインはそのまま/)).toBeTruthy();
    fireEvent.click(within(confirm).getByRole("button", { name: "連携を解除" }));
    await flush();
    expect(w.calls.reauth).toEqual([]);
    expect(w.calls.unlink).toEqual(["apple"]);
    expect(screen.getByRole("status").textContent).toContain("Apple でサインインの使用を停止");
  });

  it("`403 reauth_required` (the window ended meanwhile) offers the ways it names; a stale last method is read again", async () => {
    const w = setup(methods({ password: { set: false, totp: false }, identities: [ORG, identity("p1")], reauth_until: LATER() }), {
      api: { unlinkIdentity: vi.fn(async () => { throw new ApiError(403, "reauth_required", "x", { methods: ["google"] }); }) },
    });
    await flush();
    fireEvent.click(within(row('[data-identity="p1"]')).getByRole("button", { name: "連携を解除" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "連携を解除" }));
    await flush();
    const dialog = screen.getByRole("dialog", { name: "本人の確認" });
    expect(within(dialog).queryByText("パスワード")).toBeNull();
    expect(within(dialog).getByRole("button", { name: "Google で確認" })).toBeTruthy();
    fireEvent.click(within(dialog).getByRole("button", { name: "キャンセル" }));
    cleanup();

    const again = setup(methods({ identities: [ORG, identity("p1")], reauth_until: LATER() }), {
      api: { unlinkIdentity: vi.fn(async () => { throw new ApiError(409, "last_sign_in_method", "x"); }) },
    });
    await flush();
    fireEvent.click(within(row('[data-identity="p1"]')).getByRole("button", { name: "連携を解除" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "連携を解除" }));
    await flush();
    expect(screen.getByRole("alert").textContent).toBe(ERROR_MESSAGES["last_sign_in_method"]);
    expect(again.api.signInMethods).toHaveBeenCalledTimes(2);
    expect(w.calls.unlink).toEqual([]);
  });

  it("links Google in the browser build: inside the window straight to Google with purpose=claim, the purpose kept with the verifier", async () => {
    const w = setup(methods({ reauth_until: LATER() }));
    const navigate = vi.fn();
    w.controller.navigate = navigate;
    await flush();
    fireEvent.click(screen.getByRole("button", { name: "Google アカウントを連携" }));
    await waitFor(() => expect(navigate).toHaveBeenCalledOnce());
    const url = new URL(navigate.mock.calls[0]![0] as string);
    expect(url.searchParams.get("purpose")).toBe("claim");
    expect(url.searchParams.get("platform")).toBe("web");
    expect(`${url.origin}${url.pathname}`).toBe(`${location.origin}/api/v1/auth/sso/google/start`);
    expect((JSON.parse(sessionStorage.getItem("chikuwa.sso")!) as { claim: unknown }).claim).toEqual({ kind: "link" });
  });

  it("outside the window, 「Google で確認」 goes to Google for a re-authentication that remembers what follows", async () => {
    const w = setup(methods({ identities: [ORG] }));
    const navigate = vi.fn();
    w.controller.navigate = navigate;
    await flush();
    fireEvent.click(screen.getByRole("button", { name: "Google アカウントを連携" }));
    const dialog = screen.getByRole("dialog", { name: "本人の確認" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Google で確認" }));
    await waitFor(() => expect(navigate).toHaveBeenCalledOnce());
    expect((JSON.parse(sessionStorage.getItem("chikuwa.sso")!) as { claim: unknown }).claim).toEqual({ kind: "reauth", then: { action: "link" } });
  });

  it("a password re-authentication goes on to Google for the link at once", async () => {
    const w = setup(methods({ identities: [ORG] }));
    const navigate = vi.fn();
    w.controller.navigate = navigate;
    await flush();
    fireEvent.click(screen.getByRole("button", { name: "Google アカウントを連携" }));
    const dialog = screen.getByRole("dialog", { name: "本人の確認" });
    fireEvent.change(field("パスワード", dialog), { target: { value: "pw" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "確認する" }));
    await waitFor(() => expect(navigate).toHaveBeenCalledOnce());
    expect(w.calls.reauth).toEqual([{ password: "pw" }]);
    expect((JSON.parse(sessionStorage.getItem("chikuwa.sso")!) as { claim: unknown }).claim).toEqual({ kind: "link" });
  });

  it("sets a password for an account without one (inside the window), and `has_password` follows", async () => {
    const w = setup(methods({ password: { set: false, totp: false }, identities: [ORG], reauth_until: LATER() }));
    await flush();
    fireEvent.click(screen.getByRole("button", { name: "パスワードを設定" }));
    const dialog = screen.getByRole("dialog", { name: "パスワードを設定" });
    fireEvent.change(field("新しいパスワード（8 文字以上）", dialog), { target: { value: "correct horse" } });
    fireEvent.change(field("新しいパスワード（確認）", dialog), { target: { value: "correct horse" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "設定する" }));
    await flush();
    expect(w.calls.setPassword).toEqual(["correct horse"]);
    expect(w.controller.store.me?.has_password).toBe(true);
    expect(screen.getByRole("status").textContent).toBe("パスワードを設定しました");
    expect(within(row('[data-method="password"]')).getByText("設定済み")).toBeTruthy();
  });

  it("removes the password with the password and code (2FA goes with it); a wrong code asks again", async () => {
    let tries = 0;
    const w = setup(methods({ password: { set: true, totp: true }, identities: [ORG] }), {
      api: {
        removePassword: vi.fn(async (current: string, code?: string) => {
          tries += 1;
          if (tries === 1) throw new ApiError(422, "invalid_totp", "x");
          w.calls.removePassword.push([current, code]);
          w.state.methods = { ...w.state.methods, password: { set: false, totp: false } };
        }),
      },
    });
    await flush();
    fireEvent.click(within(row('[data-method="password"]')).getByRole("button", { name: "削除" }));
    const dialog = screen.getByRole("dialog", { name: "パスワードを削除しますか？" });
    fireEvent.change(field("現在のパスワード", dialog), { target: { value: "pw" } });
    fireEvent.change(field("認証アプリの 6 桁のコード（または回復コード）", dialog), { target: { value: "000000" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "削除する" }));
    await flush();
    expect(within(dialog).getByRole("alert").textContent).toBe("認証コードが違います");
    fireEvent.change(field("認証アプリの 6 桁のコード（または回復コード）", dialog), { target: { value: "123456" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "削除する" }));
    await flush();
    expect(w.calls.removePassword).toEqual([["pw", "123456"]]);
    expect(w.controller.store.me?.has_password).toBe(false);
    expect(within(row('[data-method="password"]')).getByText("未設定")).toBeTruthy();
  });

  it("keeps the older blocks on a server before M214", async () => {
    setup(methods(), { api: { signInMethods: vi.fn(async () => { throw new ApiError(404, "not_found", "x"); }) } });
    await flush();
    expect(screen.getByText("LEGACY")).toBeTruthy();
    expect(screen.queryByRole("list", { name: "ログイン方法" })).toBeNull();
  });
});

describe("back from Google (the browser build)", () => {
  function signedIn() {
    saveWorkspaces([{ serverUrl: location.origin, workspaceId: null, name: "研究室", username: "bob", userId: "u-bob" }], location.origin);
  }

  it("boot keeps the claim for 「ログイン方法」 and asks for the settings at 「アカウント」; no sign-in is exchanged", async () => {
    signedIn();
    saveSsoPending({ serverUrl: location.origin, verifier: "the-verifier", claim: { kind: "link" } });
    history.replaceState(null, "", "/#sso_ticket=CLAIM_L");
    const fetch = vi.fn();
    vi.stubGlobal("fetch", fetch);
    const controller = new AppController();
    vi.spyOn(controller as unknown as { restoreWorkspace: () => Promise<void> }, "restoreWorkspace").mockImplementation(async () => {
      (controller as unknown as { screen: string }).screen = "main";
    });
    await controller.boot();
    expect(location.hash).toBe("");
    expect(fetch).not.toHaveBeenCalled();
    expect(controller.openSettingsRequest).toBe("account");
    expect(controller.takeClaimReturn((use) => use.kind === "invite")).toBeNull();
    expect(controller.takeClaimReturn((use) => use.kind === "link")).toEqual({ kind: "ticket", server: location.origin, use: { kind: "link" }, claim: { ticket: "CLAIM_L", verifier: "the-verifier" } });
  });

  it("a session that did not come back drops the claim", async () => {
    signedIn();
    saveSsoPending({ serverUrl: location.origin, verifier: "the-verifier", claim: { kind: "link" } });
    history.replaceState(null, "", "/#sso_ticket=CLAIM_L");
    const controller = new AppController();
    vi.spyOn(controller as unknown as { restoreWorkspace: () => Promise<void> }, "restoreWorkspace").mockImplementation(async () => {
      (controller as unknown as { screen: string }).screen = "login";
    });
    await controller.boot();
    expect(controller.openSettingsRequest).toBeNull();
    expect(controller.takeClaimReturn(() => true)).toBeNull();
  });

  it("the section links the returned claim and says which account", async () => {
    const w = setup(methods({ reauth_until: LATER() }), {});
    cleanup();
    (w.controller as unknown as { claimReturn: unknown }).claimReturn = { kind: "ticket", server: SERVER, use: { kind: "link" }, claim: { ticket: "CLAIM_L", verifier: "v" } };
    render(<Section controller={w.controller} onSessionsChanged={() => {}} />);
    await flush();
    expect(w.calls.link).toEqual([{ ticket: "CLAIM_L", verifier: "v" }]);
    expect(screen.getByRole("status").textContent).toBe("Google（new@gmail.com）を連携しました");
    expect(document.querySelector('[data-identity="new"]')).toBeTruthy();
  });

  it("a returned re-authentication proves who I am, then unlinks what was chosen; a link needs one more trip (a button)", async () => {
    const w = setup(methods({ identities: [ORG, identity("p1")] }));
    cleanup();
    (w.controller as unknown as { claimReturn: unknown }).claimReturn = { kind: "ticket", server: SERVER, use: { kind: "reauth", then: { action: "unlink", identityId: "p1" } }, claim: { ticket: "CLAIM_R", verifier: "v" } };
    render(<Section controller={w.controller} onSessionsChanged={() => {}} />);
    await flush();
    await flush();
    expect(w.calls.reauth).toEqual([{ sso: { ticket: "CLAIM_R", verifier: "v" } }]);
    expect(w.calls.unlink).toEqual(["p1"]);
    cleanup();

    (w.controller as unknown as { claimReturn: unknown }).claimReturn = { kind: "ticket", server: SERVER, use: { kind: "reauth", then: { action: "link" } }, claim: { ticket: "CLAIM_R2", verifier: "v" } };
    const navigate = vi.fn();
    w.controller.navigate = navigate;
    render(<Section controller={w.controller} onSessionsChanged={() => {}} />);
    await flush();
    await flush();
    expect(navigate).not.toHaveBeenCalled(); // never off to Google again by itself
    const prompt = document.querySelector<HTMLElement>("[data-continue-link]")!;
    expect(prompt.textContent).toContain("続けて、連携する Google アカウントを選んでください");
    fireEvent.click(within(prompt).getByRole("button", { name: "Google で続ける" }));
    await waitFor(() => expect(navigate).toHaveBeenCalledOnce());
  });

  it("a returned error is said in the section", async () => {
    const w = setup(methods());
    cleanup();
    (w.controller as unknown as { claimReturn: unknown }).claimReturn = { kind: "error", server: SERVER, use: { kind: "link" }, message: ERROR_MESSAGES["identity_in_use"] };
    render(<Section controller={w.controller} onSessionsChanged={() => {}} />);
    await flush();
    expect(screen.getByRole("alert").textContent).toBe(ERROR_MESSAGES["identity_in_use"]);
    expect(w.calls.link).toEqual([]);
  });
});
