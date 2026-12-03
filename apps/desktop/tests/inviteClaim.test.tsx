// @vitest-environment jsdom
/**
 * M215 (docs/SIGN_IN.md §9.2, §5.5 and §5.6): the invite screen's 「参加のしかた」 on Desktop / Web — 「Google で続ける」 (a
 * claim: `purpose=claim`, `ticket-info`, then the acceptance with `sso`) and 「パスワードを決めて参加」, the recovery link
 * (`kind = recover`: no name fields, 「新しいパスワードを決める」 or Google, POST /invites/{token}/recover), the
 * organisation-only wording, a server without Google, and the errors (a spent claim goes back to the choice).
 * The browser build leaves the tab and comes back through `#sso_ticket=`; the Tauri app waits for `chikuwachat://sso`.
 */
import { createHash } from "node:crypto";
import { StrictMode, useSyncExternalStore } from "react";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ERROR_MESSAGES } from "../src/api/errorMessages";
import type { AuthMethodsOut, InvitePreviewOut, TicketInfoOut, TokenResponse, UserMe } from "../src/api/types";
import { AppController } from "../src/state/app";
import { inviteLink } from "../src/ui/invite";
import { InviteScreen } from "../src/ui/InviteScreen";
import { saveSsoPending } from "../src/ui/sso";

const tauri = vi.hoisted(() => ({
  linkHandler: null as ((urls: string[]) => void) | null,
  invoke: vi.fn(async (_command: string, _args?: unknown): Promise<unknown> => null),
}));
vi.mock("@tauri-apps/plugin-deep-link", () => ({
  onOpenUrl: async (handler: (urls: string[]) => void) => {
    tauri.linkHandler = handler;
    return () => {
      tauri.linkHandler = null;
    };
  },
  getCurrent: async () => null,
}));
vi.mock("@tauri-apps/api/core", () => ({ invoke: tauri.invoke }));

const TOKEN = "abcdefghijklmnopqrstuvwxyz012345";
const s256 = (value: string) => createHash("sha256").update(value).digest("base64url");
const flush = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const apiError = (code: string, status: number) => json({ error: { code, message: "x", details: {} } }, status);

const ME: UserMe = {
  id: "u-taro", username: "taro", display_name: "山田 太郎", role: "member", deactivated_at: null, created_at: "", updated_at: "",
  email: null, must_change_password: false, notify_keywords: [], presence_hidden: false, notification_default: "mentions", notify_reactions: false, notify_tasks: true, has_password: false,
};

function tokens(platform: string, user: UserMe = ME): TokenResponse {
  return {
    access_token: "a", refresh_token: platform === "web" ? "" : "r-token", token_type: "bearer", expires_in: 900, session_id: "s",
    device: { id: "d", platform, device_name: "x", app_version: "0.1.0", enabled: true, disabled_reason: null, push_provider: "none", push_environment: null, push_registered: false, last_seen_at: null, created_at: "", updated_at: "" },
    user,
  };
}

const JOIN: InvitePreviewOut = {
  invited_by: "加納", role: "member", channels: ["general"], expires_at: "2026-12-10T00:00:00Z", password_min_length: 8,
  kind: "join", account: null, methods: { password: true, google: true, apple: true },
};
const RECOVER: InvitePreviewOut = {
  invited_by: "加納", role: "member", channels: [], expires_at: "2026-12-06T00:00:00Z", password_min_length: 8,
  kind: "recover", account: { username: "taro", display_name: "山田 太郎" }, methods: { password: true, google: true, apple: true },
};
const PERSONAL: AuthMethodsOut = { password: true, google: { enabled: true, domains: ["example.ac.jp"], label: "例示大学", personal: "invite" }, apple: { enabled: true } };
const ORG_ONLY: AuthMethodsOut = { password: true, google: { enabled: true, domains: ["example.ac.jp"], label: "例示大学", personal: "off" }, apple: { enabled: false } };
const GMAIL: TicketInfoOut = { provider: "google", kind: "personal", email: "taro@gmail.com", is_private_email: false, name: "山田 太郎" };

type Call = { method: string; url: string; path: string; body: Record<string, unknown> | undefined };

/** The server: each route answers as given (any other path 404); every request recorded. */
function serve(routes: Record<string, (body: Record<string, unknown> | undefined) => Response | Promise<Response>>): Call[] {
  const calls: Call[] = [];
  vi.stubGlobal("fetch", vi.fn(async (input: string, init?: RequestInit) => {
    const url = new URL(input);
    const method = init?.method ?? "GET";
    const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : undefined;
    calls.push({ method, url: input, path: url.pathname, body });
    const route = routes[`${method} ${url.pathname}`];
    return route ? route(body) : apiError("not_found", 404);
  }));
  return calls;
}

/** The first answer at once, the later ones a little later (a second look-up that finishes after the first one). */
function slowerLater(answer: () => Response): () => Promise<Response> {
  let count = 0;
  return async () => {
    count += 1;
    if (count > 1) await new Promise((resolve) => setTimeout(resolve, 20));
    return answer();
  };
}

function routes(preview: InvitePreviewOut, extra: Record<string, (body: Record<string, unknown> | undefined) => Response | Promise<Response>> = {}, methods: AuthMethodsOut = PERSONAL) {
  return {
    [`GET /api/v1/invites/${TOKEN}`]: () => json(preview),
    "GET /api/v1/auth/methods": () => json(methods),
    "POST /api/v1/auth/sso/ticket-info": () => json(GMAIL),
    "GET /api/v1/server": () => json({ product: "chikuwachat", workspace_id: "w1", name: "研究室" }),
    ...extra,
  };
}

const enterSpy = (controller: AppController) =>
  vi.spyOn(controller as unknown as { enterNewSession: (...args: unknown[]) => Promise<void> }, "enterNewSession").mockResolvedValue(undefined);

function Invite({ controller, link, onDone = () => {} }: { controller: AppController; link: string; onDone?: () => void }) {
  useSyncExternalStore((listener) => controller.subscribe(listener), () => controller.version);
  return <InviteScreen controller={controller} initialLink={link} onBack={() => {}} onDone={onDone} />;
}

const USERNAME = "ユーザー名（3〜32 文字、a-z 0-9 . _ -）";
const field = (label: string) => screen.getByText(label).parentElement!.querySelector("input")!;
const type = (label: string, value: string) => fireEvent.change(field(label), { target: { value } });

beforeEach(() => {
  history.replaceState(null, "", "/");
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  localStorage.clear();
  sessionStorage.clear();
  delete (window as unknown as Record<string, unknown>)["__TAURI_INTERNALS__"];
});

describe("the browser build", () => {
  const link = () => inviteLink(location.origin, TOKEN);

  it("offers 「参加のしかた」: 「Google で続ける」 starts a claim (purpose=claim) and keeps the link's token with its verifier", async () => {
    serve(routes(JOIN));
    const controller = new AppController();
    const navigate = vi.fn();
    controller.navigate = navigate;
    render(<Invite controller={controller} link={link()} />);
    await flush();
    expect(screen.getByRole("heading", { name: "参加のしかた" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "パスワードを決めて参加" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Apple/ })).toBeNull(); // decision 6: Apple is the iPhone / iPad's only
    expect(screen.queryByText(USERNAME)).toBeNull(); // the form comes after the choice

    fireEvent.click(screen.getByRole("button", { name: "Google で続ける" }));
    await waitFor(() => expect(navigate).toHaveBeenCalledOnce());
    const url = new URL(navigate.mock.calls[0]![0] as string);
    expect(`${url.origin}${url.pathname}`).toBe(`${location.origin}/api/v1/auth/sso/google/start`);
    expect(url.searchParams.get("purpose")).toBe("claim");
    expect(url.searchParams.get("platform")).toBe("web");
    const pending = JSON.parse(sessionStorage.getItem("chikuwa.sso")!) as { verifier: string; claim: unknown };
    expect(pending.claim).toEqual({ kind: "invite", token: TOKEN });
    expect(url.searchParams.get("challenge")).toBe(s256(pending.verifier));
  });

  it("back from Google: no sign-in; the invite screen shows whose account it is, prefills the name and joins with `sso`", async () => {
    saveSsoPending({ serverUrl: location.origin, verifier: "the-verifier", claim: { kind: "invite", token: TOKEN } });
    history.replaceState(null, "", "/#sso_ticket=CLAIM_1");
    const calls = serve(routes(JOIN, {
      [`GET /api/v1/invites/${TOKEN}`]: slowerLater(() => json(JOIN)),
      [`POST /api/v1/invites/${TOKEN}/accept`]: () => json(tokens("web", { ...ME, username: "taro-g" }), 201),
    }));
    const controller = new AppController();
    await controller.boot();
    expect(location.hash).toBe("");
    expect(controller.screen).toBe("login");
    expect(controller.error).toBeNull();
    expect(controller.entryInvite).toBe(TOKEN);
    expect(calls.some((c) => c.path.endsWith("/sso/exchange"))).toBe(false); // a claim is never exchanged for a session

    const enter = enterSpy(controller);
    const done = vi.fn();
    // StrictMode (the dev build) looks the link up twice, the second answer later: the returned claim must survive
    // the first look-up, and the later one must not put the choice back.
    render(<StrictMode><Invite controller={controller} link={inviteLink(controller.serverUrl, controller.entryInvite!)} onDone={done} /></StrictMode>);
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 80)); });
    expect(calls.filter((c) => c.path === `/api/v1/invites/${TOKEN}`)).toHaveLength(2);
    const info = calls.find((c) => c.path === "/api/v1/auth/sso/ticket-info")!;
    expect(info.body).toEqual({ ticket: "CLAIM_1", verifier: "the-verifier" });
    expect(screen.getByText("Google（taro@gmail.com）で参加します")).toBeTruthy();
    expect(field("表示名").value).toBe("山田 太郎"); // Google's name as the first value
    expect(screen.queryByText(/パスワード（/)).toBeNull();

    type(USERNAME, "taro-g");
    fireEvent.click(screen.getByRole("button", { name: "参加する" }));
    await flush();
    const accept = calls.find((c) => c.path === `/api/v1/invites/${TOKEN}/accept`)!;
    expect(accept.body).toMatchObject({ username: "taro-g", display_name: "山田 太郎", sso: { ticket: "CLAIM_1", verifier: "the-verifier" }, device: { platform: "web" } });
    expect(accept.body).not.toHaveProperty("password");
    expect(enter).toHaveBeenCalledOnce();
    expect(done).toHaveBeenCalledOnce();
  });

  it("a refused acceptance spends the claim: back to the choice with the reason; the names typed stay", async () => {
    saveSsoPending({ serverUrl: location.origin, verifier: "the-verifier", claim: { kind: "invite", token: TOKEN } });
    history.replaceState(null, "", "/#sso_ticket=CLAIM_1");
    const calls = serve(routes(JOIN, { [`POST /api/v1/invites/${TOKEN}/accept`]: () => apiError("identity_in_use", 409) }));
    const controller = new AppController();
    await controller.boot();
    render(<Invite controller={controller} link={inviteLink(controller.serverUrl, TOKEN)} />);
    await flush();
    type(USERNAME, "taro-g");
    fireEvent.click(screen.getByRole("button", { name: "参加する" }));
    await flush();
    expect(calls.filter((c) => c.path.endsWith("/accept"))).toHaveLength(1);
    expect(screen.getByRole("alert").textContent).toBe(ERROR_MESSAGES["identity_in_use"]);
    expect(screen.getByRole("button", { name: "Google で続ける" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "パスワードを決めて参加" }));
    expect(field(USERNAME).value).toBe("taro-g");
  });

  it("a returned sso_error is said on the invite screen (the choice stays)", async () => {
    saveSsoPending({ serverUrl: location.origin, verifier: "the-verifier", claim: { kind: "invite", token: TOKEN } });
    history.replaceState(null, "", "/#sso_error=domain_not_allowed");
    serve(routes(JOIN));
    const controller = new AppController();
    await controller.boot();
    expect(controller.screen).toBe("login");
    expect(controller.error).toBeNull(); // not the login form's error
    render(<Invite controller={controller} link={inviteLink(controller.serverUrl, TOKEN)} />);
    await flush();
    expect(screen.getByRole("alert").textContent).toBe(ERROR_MESSAGES["domain_not_allowed"]);
    expect(screen.getByRole("button", { name: "Google で続ける" })).toBeTruthy();
  });

  it("a server that takes only its organisation's accounts says 「<組織> のアカウントで参加」 with the neutral mark", async () => {
    serve(routes(JOIN, {}, ORG_ONLY));
    const controller = new AppController();
    render(<Invite controller={controller} link={link()} />);
    await flush();
    const button = screen.getByRole("button", { name: "例示大学 のアカウントで参加" });
    expect(button.querySelector("svg path[fill='#4285F4']")).toBeNull();
    expect(screen.queryByRole("button", { name: "Google で続ける" })).toBeNull();
  });

  it("without Google (or on a server before M214) the password form comes at once, as before", async () => {
    for (const preview of [{ ...JOIN, methods: { password: true, google: false, apple: false } }, { ...JOIN, methods: undefined, kind: undefined }]) {
      const calls = serve(routes(preview as InvitePreviewOut, { [`POST /api/v1/invites/${TOKEN}/accept`]: () => json(tokens("web"), 201) }));
      const controller = new AppController();
      const enter = enterSpy(controller);
      render(<Invite controller={controller} link={link()} />);
      await flush();
      expect(screen.queryByText("参加のしかた")).toBeNull();
      expect(calls.some((c) => c.path === "/api/v1/auth/methods")).toBe(false);
      type(USERNAME, "hanako");
      type("表示名", "鈴木 花子");
      type("パスワード（8 文字以上）", "correct horse");
      type("パスワード（確認）", "correct horse");
      fireEvent.click(screen.getByRole("button", { name: "参加する" }));
      await flush();
      const accept = calls.find((c) => c.path.endsWith("/accept"))!;
      expect(accept.body).toMatchObject({ username: "hanako", display_name: "鈴木 花子", password: "correct horse" });
      expect(accept.body).not.toHaveProperty("sso");
      expect(enter).toHaveBeenCalledOnce();
      cleanup();
    }
  });

  it("a recovery link names the account and sets a new password (POST /recover), signing in as that account", async () => {
    const calls = serve(routes(RECOVER, { [`POST /api/v1/invites/${TOKEN}/recover`]: () => json(tokens("web")) }));
    const controller = new AppController();
    const enter = enterSpy(controller);
    render(<Invite controller={controller} link={link()} />);
    await flush();
    expect(screen.getByRole("heading", { name: "復帰リンク" })).toBeTruthy();
    expect(document.body.textContent).toContain("@taro（山田 太郎）のログイン方法を設定します");
    expect(screen.queryByText("加納")).toBeNull(); // no role, channels or roster line
    fireEvent.click(screen.getByRole("button", { name: "新しいパスワードを決める" }));
    expect(screen.queryByText(USERNAME)).toBeNull();
    type("新しいパスワード（8 文字以上）", "correct horse");
    type("パスワード（確認）", "correct horse");
    fireEvent.click(screen.getByRole("button", { name: "設定してログイン" }));
    await flush();
    const recover = calls.find((c) => c.path === `/api/v1/invites/${TOKEN}/recover`)!;
    expect(recover.body).toEqual({ password: "correct horse", device: expect.objectContaining({ platform: "web" }) });
    expect(enter).toHaveBeenCalledOnce();
    const [api, username] = enter.mock.calls[0]! as [{ baseUrl: string; accessToken: string | null }, string];
    expect(username).toBe("taro"); // from the answer: the link's account
    expect(api.accessToken).toBe("a");
  });

  it("the link's errors in words: another use's link, a deactivated account", async () => {
    serve(routes(JOIN, { [`POST /api/v1/invites/${TOKEN}/accept`]: () => apiError("invite_kind_mismatch", 409) }));
    let controller = new AppController();
    render(<Invite controller={controller} link={link()} />);
    await flush();
    fireEvent.click(screen.getByRole("button", { name: "パスワードを決めて参加" }));
    type(USERNAME, "hanako");
    type("表示名", "鈴木 花子");
    type("パスワード（8 文字以上）", "correct horse");
    type("パスワード（確認）", "correct horse");
    fireEvent.click(screen.getByRole("button", { name: "参加する" }));
    await flush();
    expect(screen.getByRole("alert").textContent).toBe(ERROR_MESSAGES["invite_kind_mismatch"]);
    cleanup();

    serve({ [`GET /api/v1/invites/${TOKEN}`]: () => apiError("account_disabled", 403) });
    controller = new AppController();
    render(<Invite controller={controller} link={link()} />);
    await flush();
    expect(screen.getByRole("alert").textContent).toBe(ERROR_MESSAGES["account_disabled"]);
  });
});

describe("the Tauri app", () => {
  const SERVER = "https://chat.example.com";
  const ISS = encodeURIComponent(SERVER);

  beforeEach(() => {
    (window as unknown as Record<string, unknown>)["__TAURI_INTERNALS__"] = {};
    tauri.linkHandler = null;
    tauri.invoke.mockClear();
  });

  async function listening() {
    const controller = new AppController();
    const openBrowser = vi.fn(async (_url: string) => {});
    controller.openBrowser = openBrowser;
    await controller.watchSsoLinks();
    return { controller, openBrowser };
  }
  const link = async (controller: AppController, url: string) => {
    const handled = vi.spyOn(controller, "handleSsoLink");
    tauri.linkHandler!([url]);
    await handled.mock.results.at(-1)!.value;
    handled.mockRestore();
    await flush();
  };

  it("a recovery link with Google: the start page in the browser, the wait, the link back, then POST /recover with `sso`", async () => {
    const calls = serve(routes(RECOVER, { [`POST /api/v1/invites/${TOKEN}/recover`]: () => json(tokens("desktop")) }));
    const { controller, openBrowser } = await listening();
    const enter = enterSpy(controller);
    render(<Invite controller={controller} link={`${SERVER}/invite/${TOKEN}`} />);
    await flush();
    fireEvent.click(screen.getByRole("button", { name: "Google で続ける" }));
    await waitFor(() => expect(openBrowser).toHaveBeenCalledOnce());
    await flush();
    const start = new URL(openBrowser.mock.calls[0]![0]);
    expect(`${start.origin}${start.pathname}`).toBe(`${SERVER}/api/v1/auth/sso/google/start`);
    expect(start.searchParams.get("purpose")).toBe("claim");
    expect(start.searchParams.get("platform")).toBe("desktop");
    expect(sessionStorage.getItem("chikuwa.sso")).toBeNull(); // the verifier stays in memory
    expect(screen.getByRole("status").textContent).toContain("ブラウザでログインを続けてください");
    expect(controller.claimState).toBe("waiting");

    await link(controller, `chikuwachat://sso?ticket=CLAIM_9&iss=${ISS}`);
    expect(controller.claimState).toBe("idle");
    const info = calls.find((c) => c.path === "/api/v1/auth/sso/ticket-info")!;
    expect(info.body!["ticket"]).toBe("CLAIM_9");
    expect(s256(String(info.body!["verifier"]))).toBe(start.searchParams.get("challenge"));
    expect(screen.getByText("Google（taro@gmail.com）を @taro のログイン方法にします")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "設定してログイン" }));
    await flush();
    const recover = calls.find((c) => c.path === `/api/v1/invites/${TOKEN}/recover`)!;
    expect(recover.body).toMatchObject({ sso: { ticket: "CLAIM_9", verifier: info.body!["verifier"] }, device: { platform: "desktop" } });
    expect(recover.body).not.toHaveProperty("password");
    expect(enter).toHaveBeenCalledOnce();
  });

  it("refuses an answer from another server (nothing is sent), and キャンセル gives up the wait", async () => {
    const calls = serve(routes(JOIN));
    const { controller } = await listening();
    vi.spyOn(console, "warn").mockImplementation(() => {});
    render(<Invite controller={controller} link={`${SERVER}/invite/${TOKEN}`} />);
    await flush();
    fireEvent.click(screen.getByRole("button", { name: "Google で続ける" }));
    await flush();
    await link(controller, "chikuwachat://sso?ticket=FROM_B&iss=https%3A%2F%2Fb.example.com");
    expect(screen.getByRole("alert").textContent).toBe("別のサーバからの応答なので、中止しました");
    expect(calls.some((c) => c.path === "/api/v1/auth/sso/ticket-info")).toBe(false);

    fireEvent.click(screen.getByRole("button", { name: "Google で続ける" }));
    await flush();
    fireEvent.click(screen.getByRole("button", { name: "キャンセル" }));
    await flush();
    expect(controller.claimState).toBe("idle");
    expect(screen.getByRole("button", { name: "Google で続ける" })).toBeTruthy();
    await link(controller, `chikuwachat://sso?ticket=LATE&iss=${ISS}`);
    expect(calls.some((c) => c.path === "/api/v1/auth/sso/ticket-info")).toBe(false);
  });
});
