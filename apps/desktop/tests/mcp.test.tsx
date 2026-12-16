// @vitest-environment jsdom
/**
 * M195-1 (docs/MCP.md §7): 「Claude などの AI とつなぐ（MCP）」 — the settings section (the URL, making a token shown once,
 * the list and revoking) and the administrator's two switches.
 */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "../src/api/errors";
import type { McpStatusOut, McpTokenCreated, McpTokenOut } from "../src/api/types";
import { setLocale } from "../src/i18n";
import type { AppController } from "../src/state/app";
import { McpAdminSection, McpSection } from "../src/ui/McpSettings";
import { headerValue, mcpEndpoint, mcpOn, withNewToken } from "../src/ui/mcp";
import { menuSections } from "../src/ui/Settings";

// A server of M195-1 (before OAuth): `oauth` false.
const STATUS: McpStatusOut = { enabled: true, allow_private: false, endpoint_url: "https://chat.example.ac.jp/mcp", can_create: true, max_tokens: 10, oauth: false };
const OLD: McpTokenOut = {
  id: "t1",
  kind: "personal",
  name: "ノート PC",
  scope: "read",
  created_at: "2026-11-01T01:00:00Z",
  expires_at: "2027-01-30T01:00:00Z",
  last_used_at: null,
  expired: false,
};
const SECRET = "tlp_" + "x".repeat(43);

function controllerWith(api: Record<string, unknown>, extra: Record<string, unknown> = {}) {
  return {
    api,
    serverUrl: "https://chat.example.ac.jp",
    describe: (error: unknown) => (error instanceof Error ? error.message : String(error)),
    copyToClipboard: vi.fn(async () => true),
    setError: vi.fn(),
    can: vi.fn(() => true),
    store: { workspaceSettings: { mcp_enabled: false }, setWorkspaceSettings: vi.fn() },
    ...extra,
  } as unknown as AppController & { copyToClipboard: ReturnType<typeof vi.fn>; setError: ReturnType<typeof vi.fn> };
}

afterEach(() => {
  cleanup();
  setLocale("ja");
});

describe("the helpers", () => {
  it("shows the section only while the server has MCP on", () => {
    expect(mcpOn({ mcp_enabled: true } as never)).toBe(true);
    expect(mcpOn({} as never)).toBe(false); // a server before M195-1
    expect(mcpOn(null)).toBe(false);
    expect(menuSections(false, false, true)).toEqual(["notifications", "appearance", "input", "profile", "account", "mcp", "workspaces"]);
    expect(menuSections(false, false)).not.toContain("mcp");
  });

  it("the URL, the header value and the list order", () => {
    expect(mcpEndpoint("https://a.example/mcp", "https://b.example")).toBe("https://a.example/mcp");
    expect(mcpEndpoint(null, "https://b.example/")).toBe("https://b.example/mcp");
    expect(headerValue("tlp_abc")).toBe("Bearer tlp_abc");
    const made = { ...OLD, id: "t2" };
    expect(withNewToken([OLD], made).map((t) => t.id)).toEqual(["t2", "t1"]);
    expect(withNewToken(null, made).map((t) => t.id)).toEqual(["t2"]);
  });
});

describe("the settings section", () => {
  it("makes a token, shows it once with the claude.ai steps, lists and revokes", async () => {
    const created: McpTokenCreated = { ...OLD, id: "t2", name: "Claude", scope: "read_write", token: SECRET, created_at: "2026-11-29T01:00:00Z", expires_at: "2027-11-29T01:00:00Z" };
    const createMcpToken = vi.fn(async () => created);
    const revokeMcpToken = vi.fn(async () => undefined);
    const controller = controllerWith({ mcpStatus: vi.fn(async () => STATUS), mcpTokens: vi.fn(async () => [OLD]), createMcpToken, revokeMcpToken });
    render(<McpSection controller={controller} />);
    expect(await screen.findByDisplayValue("https://chat.example.ac.jp/mcp")).toBeTruthy();
    // What leaves the server, and that private conversations stay out here.
    expect(document.body.textContent).toContain("Anthropic");
    expect(document.body.textContent).toContain("AI から見えるのは公開チャンネルだけです");
    const row = document.querySelector("[data-mcp-token='t1']")!;
    expect(row.textContent).toContain("ノート PC");
    expect(row.textContent).toContain("読むだけ");
    expect(row.textContent).toContain("まだ使われていません");

    fireEvent.click(screen.getByLabelText("読む・書く（投稿・リアクション・自分の在室状況の変更、タスクと締切の作成・変更・完了、予定の作成・変更、リマインダー、キャンバスとページの作成・追記、データベースの作成と行の追加、ドライブへのテキストの保存も）"));
    // M199: what a connection reads includes the calendar, reminders, canvases, pages and the drive.
    expect(document.body.textContent).toContain("リマインダー・キャンバスとページ・ドライブのファイル");
    expect(document.body.textContent).toContain("一部の人にだけ共有したページは見えません");
    fireEvent.change(screen.getByRole("combobox"), { target: { value: "365" } });
    fireEvent.click(screen.getByRole("button", { name: "トークンを作る" }));
    await waitFor(() => expect(createMcpToken).toHaveBeenCalledWith({ name: "Claude", scope: "read_write", expires_in_days: 365 }));
    const made = document.querySelector("[data-mcp-made]") as HTMLElement;
    expect(within(made).getByDisplayValue(SECRET)).toBeTruthy();
    expect(within(made).getByDisplayValue(`Bearer ${SECRET}`)).toBeTruthy();
    expect(made.textContent).toContain("いまだけ表示します");
    expect(made.textContent).toContain("Add custom connector");
    expect(made.textContent).toContain("No sign-in");
    expect(made.textContent).toContain("https://chat.example.ac.jp/mcp");
    fireEvent.click(within(made).getAllByRole("button", { name: /コピー/ })[0]!);
    await waitFor(() => expect(controller.copyToClipboard).toHaveBeenCalledWith(SECRET));
    expect([...document.querySelectorAll("[data-mcp-token]")].map((el) => el.getAttribute("data-mcp-token"))).toEqual(["t2", "t1"]);

    // Revoking asks first; the shown token goes with it.
    fireEvent.click(screen.getByRole("button", { name: "トークン「Claude」を取り消す" }));
    const ask = await screen.findByRole("dialog");
    fireEvent.click(within(ask).getByRole("button", { name: "取り消す" }));
    await waitFor(() => expect(revokeMcpToken).toHaveBeenCalledWith("t2"));
    await waitFor(() => expect(document.querySelector("[data-mcp-token='t2']")).toBeNull());
    expect(document.querySelector("[data-mcp-made]")).toBeNull();
  });

  it("says why nothing can be made: MCP off, a guest, an older server; a refusal is shown", async () => {
    const off = controllerWith({ mcpStatus: vi.fn(async () => ({ ...STATUS, enabled: false, can_create: false })), mcpTokens: vi.fn(async () => [OLD]) });
    render(<McpSection controller={off} />);
    expect(await screen.findByText("このサーバでは AI とつなぐ機能がオフになっています。管理者がオンにすると使えます。")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "トークンを作る" })).toBeNull();
    // The tokens are still listed (and can be revoked) while off.
    expect(await screen.findByText(/ノート PC/)).toBeTruthy();
    cleanup();

    const guest = controllerWith({ mcpStatus: vi.fn(async () => ({ ...STATUS, can_create: false })), mcpTokens: vi.fn(async () => []) });
    render(<McpSection controller={guest} />);
    expect(await screen.findByText("ゲストのアカウントでは使えません。")).toBeTruthy();
    cleanup();

    const old = controllerWith({
      mcpStatus: vi.fn(async () => { throw new ApiError(404, "not_found", "Not Found"); }),
      mcpTokens: vi.fn(async () => { throw new ApiError(404, "not_found", "Not Found"); }),
    });
    render(<McpSection controller={old} />);
    expect(await screen.findByText("このサーバはまだ AI とつなぐ機能（MCP）に対応していません。")).toBeTruthy();
    cleanup();

    const full = controllerWith({
      mcpStatus: vi.fn(async () => ({ ...STATUS, allow_private: true })),
      mcpTokens: vi.fn(async () => []),
      createMcpToken: vi.fn(async () => { throw new ApiError(409, "mcp_token_limit", "limit"); }),
    });
    render(<McpSection controller={full} />);
    expect(await screen.findByText(/非公開チャンネル・DM・グループ DM も AI から見えます/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "トークンを作る" }));
    expect((await screen.findByRole("alert")).textContent).toContain("limit");
  });
});

describe("the administrator's switches", () => {
  it("turns MCP on and lets private conversations through; this device's list follows", async () => {
    let saved = { mcp_enabled: false, mcp_allow_private: false };
    const adminUpdateWorkspaceSettings = vi.fn(async (patch: Record<string, boolean>) => (saved = { ...saved, ...patch }));
    const controller = controllerWith({ adminWorkspaceSettings: vi.fn(async () => saved), adminUpdateWorkspaceSettings });
    render(<McpAdminSection controller={controller} />);
    const enable = (await screen.findByRole("switch", { name: "AI とつなぐ（MCP）を使えるようにする" })) as HTMLInputElement;
    const priv = screen.getByRole("switch", { name: "非公開チャンネルと DM も AI から見えるようにする" }) as HTMLInputElement;
    expect(enable.checked).toBe(false);
    expect(priv.disabled).toBe(true); // nothing to let through while MCP is off
    expect(document.body.textContent).toContain("提供元に送られます");
    fireEvent.click(enable);
    await waitFor(() => expect(adminUpdateWorkspaceSettings).toHaveBeenCalledWith({ mcp_enabled: true }));
    await waitFor(() => expect(controller.store.setWorkspaceSettings).toHaveBeenCalledWith({ mcp_enabled: true, mcp_allow_private: false }));
    expect(await screen.findByText("MCP の URL：https://chat.example.ac.jp/mcp")).toBeTruthy();
    await waitFor(() => expect((screen.getByRole("switch", { name: "非公開チャンネルと DM も AI から見えるようにする" }) as HTMLInputElement).disabled).toBe(false));
    fireEvent.click(screen.getByRole("switch", { name: "非公開チャンネルと DM も AI から見えるようにする" }));
    await waitFor(() => expect(adminUpdateWorkspaceSettings).toHaveBeenLastCalledWith({ mcp_allow_private: true }));
  });

  it("shows nothing on a server before M195-1, and puts a refused switch back", async () => {
    const old = controllerWith({ adminWorkspaceSettings: vi.fn(async () => ({ show_membership_messages: true })) });
    const { container } = render(<McpAdminSection controller={old} />);
    await waitFor(() => expect(old.api!.adminWorkspaceSettings).toHaveBeenCalled());
    expect(container.textContent).toBe("");
    cleanup();

    const refused = controllerWith({
      adminWorkspaceSettings: vi.fn(async () => ({ mcp_enabled: false, mcp_allow_private: false })),
      adminUpdateWorkspaceSettings: vi.fn(async () => { throw new ApiError(403, "admin_required", "no"); }),
    });
    render(<McpAdminSection controller={refused} />);
    const enable = (await screen.findByRole("switch", { name: "AI とつなぐ（MCP）を使えるようにする" })) as HTMLInputElement;
    fireEvent.click(enable);
    await waitFor(() => expect(refused.setError).toHaveBeenCalled());
    expect(enable.checked).toBe(false);
  });

  it("speaks English", async () => {
    setLocale("en");
    const controller = controllerWith({ mcpStatus: vi.fn(async () => STATUS), mcpTokens: vi.fn(async () => []) });
    render(<McpSection controller={controller} />);
    expect(await screen.findByRole("button", { name: "Make a token" })).toBeTruthy();
    expect(document.body.textContent).toContain("the AI sees public channels only");
  });
});
