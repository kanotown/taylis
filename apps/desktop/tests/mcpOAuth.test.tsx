// @vitest-environment jsdom
/**
 * M195-2 (docs/MCP.md §11): an AI app's sign-in — the consent page (/connect/<id>: what it shows, allow, allow reading
 * only, deny, and the states where it cannot be allowed), its memory across a Google sign-in, and the settings with the
 * OAuth connections (「接続を解除」) and the claude.ai steps without a token.
 */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "../src/api/errors";
import type { McpOAuthRequestOut, McpStatusOut, McpTokenCreated, McpTokenOut } from "../src/api/types";
import { setLocale } from "../src/i18n";
import type { AppController } from "../src/state/app";
import { McpConsentScreen } from "../src/ui/McpConsentScreen";
import { McpSection } from "../src/ui/McpSettings";
import { claudeCodeCommand, isConnection } from "../src/ui/mcp";
import { forgetConsent, recalledConsent, rememberConsent } from "../src/ui/mcpConsent";
import { parseEntryPath } from "../src/ui/routes";

const ID = "0b8f3c1e-5d2a-4f6b-9c7d-1e2f3a4b5c6d";
const BACK = "https://claude.ai/api/mcp/auth_callback?code=abc&state=xyz&iss=https%3A%2F%2Fchat.example.ac.jp";
const REQUEST: McpOAuthRequestOut = {
  id: ID,
  client: { name: "Claude", kind: "cimd", metadata_host: "claude.ai", redirect_host: "claude.ai", loopback: false },
  scope: "read_write",
  expires_at: "2026-11-29T10:10:00Z",
  state: "ready",
  allow_private: false,
};

function controllerWith(api: Record<string, unknown>) {
  return {
    api,
    serverUrl: "https://chat.example.ac.jp",
    describe: (error: unknown) => (error instanceof Error ? error.message : String(error)),
    copyToClipboard: vi.fn(async () => true),
    finishConsent: vi.fn(),
    store: { me: { display_name: "加納 徹", username: "kano" } },
  } as unknown as AppController & { finishConsent: ReturnType<typeof vi.fn>; copyToClipboard: ReturnType<typeof vi.fn> };
}

afterEach(() => {
  cleanup();
  setLocale("ja");
  forgetConsent();
});

describe("the consent page's address and memory", () => {
  it("reads /connect/<id> and keeps it across a Google sign-in for a while", () => {
    expect(parseEntryPath(`/connect/${ID.toUpperCase()}`)).toEqual({ kind: "connect", id: ID });
    expect(parseEntryPath("/connect/not-a-uuid")).toBeNull();
    expect(parseEntryPath(`/m/${ID}`)).toEqual({ kind: "message", id: ID });
    rememberConsent(ID, 1_000);
    expect(recalledConsent(1_000 + 60_000)).toBe(ID);
    expect(recalledConsent(1_000 + 16 * 60_000)).toBeNull(); // too old: dropped
    expect(recalledConsent(1_000)).toBeNull();
    rememberConsent(ID);
    forgetConsent();
    expect(recalledConsent()).toBeNull();
  });
});

describe("the consent page", () => {
  it("names the app, who vouches for it, where it returns, me, what it asks; allows all it asked for", async () => {
    const approveMcpOAuth = vi.fn(async () => ({ redirect_to: BACK }));
    const controller = controllerWith({ mcpOAuthRequest: vi.fn(async () => REQUEST), approveMcpOAuth, denyMcpOAuth: vi.fn() });
    const navigate = vi.fn();
    render(<McpConsentScreen controller={controller} requestId={ID} navigate={navigate} />);
    expect(await screen.findByRole("heading", { name: "Claude が Taylis への接続を求めています" })).toBeTruthy();
    const page = document.querySelector("[data-mcp-consent]")!;
    expect(page.textContent).toContain("名前は claude.ai が公開している説明によるものです");
    expect(page.textContent).toContain("答えたあとに戻る先claude.ai");
    expect(page.textContent).toContain("加納 徹 @kano");
    expect(page.textContent).toContain("メッセージ・チャンネル・スレッド・メンション・在室状況・予定・タスク・締切・リマインダー・キャンバス・ページ・ドライブのファイルを読む"); // M199
    expect(page.textContent).toContain("タスクと締切を作る・変える・完了にする"); // M198
    expect(page.textContent).toContain("キャンバスやページを作る・末尾に追記する・データベースを作る・行を足す・ドライブにテキストのファイルを保存する（削除・置き換え・移動はしない）"); // M199, M247
    expect(page.textContent).toContain("あなたとして投稿する");
    expect(page.textContent).toContain("Anthropic");
    expect(page.textContent).toContain("AI から見えるのは公開チャンネルだけです");
    expect(document.querySelector("[data-consent-loopback]")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "許可する（読む・書く）" }));
    await waitFor(() => expect(navigate).toHaveBeenCalledWith(BACK));
    expect(approveMcpOAuth).toHaveBeenCalledWith(ID, "read_write");
    expect(controller.finishConsent).toHaveBeenCalled();
    expect(screen.getByRole("status").textContent).toBe("AI アプリに戻っています…");
  });

  it("allows reading only, denies, and warns about a program on this computer", async () => {
    const approveMcpOAuth = vi.fn(async () => ({ redirect_to: BACK }));
    const loopback = { ...REQUEST, client: { name: "Claude Code", kind: "dcr" as const, metadata_host: null, redirect_host: "localhost", loopback: true } };
    const navigate = vi.fn();
    let controller = controllerWith({ mcpOAuthRequest: vi.fn(async () => loopback), approveMcpOAuth });
    render(<McpConsentScreen controller={controller} requestId={ID} navigate={navigate} />);
    expect(await screen.findByText(/このパソコンの中のプログラム/)).toBeTruthy();
    expect(document.body.textContent).toContain("名前はアプリが自分で名乗ったものです");
    fireEvent.click(screen.getByRole("button", { name: "読むだけ許可する" }));
    await waitFor(() => expect(approveMcpOAuth).toHaveBeenCalledWith(ID, "read"));
    cleanup();

    const denyMcpOAuth = vi.fn(async () => ({ redirect_to: "https://claude.ai/api/mcp/auth_callback?error=access_denied" }));
    controller = controllerWith({ mcpOAuthRequest: vi.fn(async () => ({ ...REQUEST, scope: "read" })), denyMcpOAuth });
    render(<McpConsentScreen controller={controller} requestId={ID} navigate={navigate} />);
    // Asked for reading only: one way to allow, and no write line.
    expect(await screen.findByRole("button", { name: "許可する（読むだけ）" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "読むだけ許可する" })).toBeNull();
    expect(document.body.textContent).not.toContain("あなたとして投稿する");
    fireEvent.click(screen.getByRole("button", { name: "拒否する" }));
    await waitFor(() => expect(navigate).toHaveBeenLastCalledWith("https://claude.ai/api/mcp/auth_callback?error=access_denied"));
    expect(denyMcpOAuth).toHaveBeenCalledWith(ID);
  });

  it("says why it cannot be allowed and still goes back; a refusal or a lost request is shown", async () => {
    const cases: [McpOAuthRequestOut["state"], string][] = [
      ["expired", "この接続の依頼は期限が切れました。AI アプリに戻って、もう一度つないでください。"],
      ["mcp_disabled", "このサーバでは AI とつなぐ機能がオフになっています。管理者がオンにすると使えます。"],
      ["not_allowed", "ゲストのアカウントでは使えません。"],
    ];
    for (const [state, text] of cases) {
      const denyMcpOAuth = vi.fn(async () => ({ redirect_to: BACK }));
      const navigate = vi.fn();
      const controller = controllerWith({ mcpOAuthRequest: vi.fn(async () => ({ ...REQUEST, state })), denyMcpOAuth });
      render(<McpConsentScreen controller={controller} requestId={ID} navigate={navigate} />);
      expect((await screen.findByRole("alert")).textContent).toBe(text);
      expect(screen.queryByRole("button", { name: "許可する（読む・書く）" })).toBeNull();
      fireEvent.click(screen.getByRole("button", { name: "AI アプリに戻る" }));
      await waitFor(() => expect(navigate).toHaveBeenCalledWith(BACK));
      cleanup();
    }

    const lost = controllerWith({ mcpOAuthRequest: vi.fn(async () => { throw new ApiError(409, "oauth_request_answered", "この接続の依頼にはもう答えています"); }) });
    render(<McpConsentScreen controller={lost} requestId={ID} navigate={vi.fn()} />);
    expect((await screen.findByRole("alert")).textContent).toContain("もう答えています");
    fireEvent.click(screen.getByRole("button", { name: "Taylis を開く" }));
    expect(lost.finishConsent).toHaveBeenCalled();
    cleanup();

    const full = controllerWith({
      mcpOAuthRequest: vi.fn(async () => REQUEST),
      approveMcpOAuth: vi.fn(async () => { throw new ApiError(409, "mcp_connection_limit", "接続の数が上限に達しました"); }),
    });
    const navigate = vi.fn();
    render(<McpConsentScreen controller={full} requestId={ID} navigate={navigate} />);
    fireEvent.click(await screen.findByRole("button", { name: "許可する（読む・書く）" }));
    expect((await screen.findByRole("alert")).textContent).toContain("上限");
    expect(navigate).not.toHaveBeenCalled();
    expect((screen.getByRole("button", { name: "拒否する" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("speaks English", async () => {
    setLocale("en");
    const controller = controllerWith({ mcpOAuthRequest: vi.fn(async () => REQUEST) });
    render(<McpConsentScreen controller={controller} requestId={ID} navigate={vi.fn()} />);
    expect(await screen.findByRole("heading", { name: "Claude wants to connect to Taylis" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Allow reading only" })).toBeTruthy();
  });
});

describe("the settings with OAuth", () => {
  const STATUS: McpStatusOut = { enabled: true, allow_private: false, endpoint_url: "https://chat.example.ac.jp/mcp", can_create: true, max_tokens: 10, oauth: true };
  const CONNECTION: McpTokenOut = {
    id: "c1",
    kind: "oauth",
    name: "Claude",
    scope: "read_write",
    created_at: "2026-11-29T01:00:00Z",
    expires_at: "2027-02-27T01:00:00Z",
    last_used_at: null,
    expired: false,
    client_host: "claude.ai",
  };
  const TOKEN: McpTokenOut = { ...CONNECTION, id: "t1", kind: "personal", name: "CLI", scope: "read", client_host: null };

  it("lists connections apart from tokens, disconnects after asking, and gives the claude.ai steps without a token", async () => {
    const revokeMcpToken = vi.fn(async () => undefined);
    const created: McpTokenCreated = { ...TOKEN, id: "t2", name: "Claude Code", token: "tlp_" + "y".repeat(43) };
    const createMcpToken = vi.fn(async () => created);
    const controller = controllerWith({ mcpStatus: vi.fn(async () => STATUS), mcpTokens: vi.fn(async () => [CONNECTION, TOKEN]), revokeMcpToken, createMcpToken });
    render(<McpSection controller={controller} />);
    const steps = (await screen.findByRole("region", { name: "claude.ai につなぐ（サインインで、トークンは不要）" })) as HTMLElement;
    expect(steps.textContent).toContain("Add custom connector");
    expect(steps.textContent).toContain("Use Claude's published identity");
    expect(steps.textContent).toContain("https://chat.example.ac.jp/mcp");
    expect(steps.textContent).not.toContain("No sign-in");
    expect(within(steps).getByDisplayValue("claude mcp add --transport http taylis https://chat.example.ac.jp/mcp")).toBeTruthy();

    const connections = screen.getByRole("region", { name: "AI アプリとの接続" });
    const row = within(connections).getByText(/Claude/).closest("li")!;
    expect(row.textContent).toContain("claude.ai");
    expect(row.textContent).toContain("読む・書く");
    expect(row.textContent).toContain("に接続");
    expect(within(screen.getByRole("region", { name: "作ったトークン" })).getByText(/CLI/)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "「Claude」との接続を解除" }));
    const ask = await screen.findByRole("dialog");
    expect(ask.textContent).toContain("もう一度つないでください");
    fireEvent.click(within(ask).getByRole("button", { name: "接続を解除" }));
    await waitFor(() => expect(revokeMcpToken).toHaveBeenCalledWith("c1"));
    await waitFor(() => expect(document.querySelector("[data-mcp-token='c1']")).toBeNull());
    expect(screen.getByText("つないでいる AI アプリはありません")).toBeTruthy();

    // A token is for clients that send a header (Claude Code's command with it).
    fireEvent.click(screen.getByRole("button", { name: "トークンを作る" }));
    await waitFor(() => expect(createMcpToken).toHaveBeenCalledWith({ name: "Claude Code", scope: "read", expires_in_days: 90 }));
    const made = document.querySelector("[data-mcp-made]") as HTMLElement;
    expect(within(made).getByDisplayValue(claudeCodeCommand("https://chat.example.ac.jp/mcp", created.token))).toBeTruthy();
    expect(made.textContent).not.toContain("No sign-in");
  });

  it("the helpers", () => {
    expect(isConnection({ kind: "oauth" } as McpTokenOut)).toBe(true);
    expect(isConnection({} as McpTokenOut)).toBe(false); // a server before M195-2
    expect(claudeCodeCommand("https://a.example/mcp", "tlp_x")).toBe('claude mcp add --transport http taylis https://a.example/mcp --header "Authorization: Bearer tlp_x"');
  });
});
