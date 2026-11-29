// @vitest-environment jsdom
/** M197 (docs/AI.md §16): 管理 → AI → 「API キー」 — the states, save / delete / check, the file-managed lock. */
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import type { KeyProvider, ProviderKeyOut, ProviderKeysOut } from "../src/api/ai";
import { ApiError } from "../src/api/errors";
import type { AppController } from "../src/state/app";
import { Store } from "../src/sync/store";
import { AdminBody } from "../src/ui/AdminDialog";
import { ApiKeysSection, checkReason, keyStatusText } from "../src/ui/AiKeys";
import { FakeServer } from "./fakeServer";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const settle = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });

// Made-up keys of the right shape.
const OPENAI_KEY = "sk-proj-" + "NotAReal".repeat(12) + "ab12";

function row(provider: KeyProvider, fields: Partial<ProviderKeyOut> = {}): ProviderKeyOut {
  return { provider, source: "none", hint: null, stored: false, set_at: null, set_by: null, last_checked_at: null, last_check_ok: null, last_check_error: null, ...fields };
}

/** A fake of the four routes, with the server's rules that matter to the screen. */
function fakeKeys(initial: ProviderKeysOut) {
  const state: ProviderKeysOut = { ...initial, providers: initial.providers.map((p) => ({ ...p })) };
  const stored = new Map<KeyProvider, string>();
  const calls: string[] = [];
  const find = (provider: KeyProvider) => state.providers.find((p) => p.provider === provider)!;
  const api = {
    adminAiKeys: vi.fn(async () => structuredClone(state)),
    adminSetAiKey: vi.fn(async (provider: KeyProvider, key: string) => {
      calls.push(`put ${provider}`);
      if (!key.startsWith("sk-")) throw new ApiError(400, "provider_key_invalid", "invalid", { provider, reason: "prefix" });
      stored.set(provider, key);
      Object.assign(find(provider), { source: "admin", hint: key.slice(-4), stored: true, set_at: "2026-11-29T03:00:00Z", set_by: "u-admin", last_checked_at: null, last_check_ok: null, last_check_error: null });
      return { ...find(provider) };
    }),
    adminDeleteAiKey: vi.fn(async (provider: KeyProvider) => {
      calls.push(`delete ${provider}`);
      stored.delete(provider);
      const current = find(provider);
      Object.assign(current, current.source === "file" ? { stored: false, set_at: null, set_by: null } : { source: "none", hint: null, stored: false, set_at: null, set_by: null, last_checked_at: null, last_check_ok: null, last_check_error: null });
      return { ...current };
    }),
    adminCheckAiKey: vi.fn(async (provider: KeyProvider) => {
      calls.push(`check ${provider}`);
      Object.assign(find(provider), { last_checked_at: "2026-11-29T03:05:00Z", last_check_ok: false, last_check_error: "invalid_key" });
      return { ...find(provider) };
    }),
  };
  return { api, state, stored, calls };
}

function controllerWith(api: object) {
  const store = new Store();
  store.upsertUser({ id: "u-admin", username: "admin", display_name: "管理者", role: "admin" } as never);
  const setError = vi.fn();
  const setNotice = vi.fn();
  const controller = { store, api, setError, setNotice, can: () => true, isAdmin: true, version: 0, subscribe: () => () => {} } as unknown as AppController;
  return { controller, setError, setNotice };
}

const FOUR: ProviderKeysOut = {
  can_store: true,
  providers: [
    row("anthropic", { source: "admin", hint: "wxyz", stored: true, set_at: "2026-11-28T01:00:00Z", set_by: "u-admin", last_checked_at: "2026-11-28T01:01:00Z", last_check_ok: true }),
    row("openai"),
    row("openalex", { source: "file", hint: "cd34" }),
    row("ncbi", { source: "unreadable", hint: "ef56", stored: true, set_at: "2026-11-01T00:00:00Z" }),
  ],
};

async function mount(initial: ProviderKeysOut = FOUR) {
  const fake = fakeKeys(initial);
  const { controller, setError, setNotice } = controllerWith(fake.api);
  const onChanged = vi.fn();
  const view = render(<ApiKeysSection controller={controller} onChanged={onChanged} />);
  await settle();
  return { ...fake, setError, setNotice, onChanged, view };
}

const item = (provider: KeyProvider) => screen.getByTestId(`ai-key-${provider}`);
const field = (provider: KeyProvider) => within(item(provider)).getByLabelText(/の API キー$/) as HTMLInputElement;
const button = (provider: KeyProvider, name: string | RegExp) => within(item(provider)).getByRole("button", { name }) as HTMLButtonElement;

it("shows each service's state, never more than the last 4 characters", async () => {
  await mount();
  const section = screen.getByRole("region", { name: "API キー" });
  expect(within(section).getByText(/暗号化して保存し、あとから見えるのは最後の 4 文字だけ/)).toBeTruthy();
  expect(within(item("anthropic")).getByText("設定済み …wxyz")).toBeTruthy();
  expect(within(item("anthropic")).getByText(/^使えることを確かめました（/)).toBeTruthy();
  expect(within(item("anthropic")).getByText(/^管理者 が .* に設定$/)).toBeTruthy();
  expect(within(item("openai")).getByText("未設定")).toBeTruthy();
  expect(within(item("openalex")).getByText("サーバのファイルで設定済み（ここでは変えられません）")).toBeTruthy();
  expect(within(item("ncbi")).getByText("読めません。入れ直してください")).toBeTruthy();
  // The fields are password fields and start empty (the key is never sent back).
  for (const provider of ["anthropic", "openai", "openalex", "ncbi"] as const) {
    expect(field(provider).type).toBe("password");
    expect(field(provider).value).toBe("");
  }
  // Where to get a key.
  expect(within(item("openai")).getByRole("link", { name: /キーを取得/ }).getAttribute("href")).toBe("https://platform.openai.com/api-keys");
});

it("a key in the server's file locks the field; it can still be checked", async () => {
  const { api } = await mount();
  expect(field("openalex").disabled).toBe(true);
  expect(button("openalex", "保存").disabled).toBe(true);
  expect(within(item("openalex")).queryByRole("button", { name: /削除/ })).toBeNull(); // nothing entered here
  expect(button("openalex", /確かめる/).disabled).toBe(false);
  fireEvent.click(button("openalex", /確かめる/));
  await settle();
  expect(api.adminCheckAiKey).toHaveBeenCalledWith("openalex");
  // Not checkable: nothing set, or an unreadable key.
  expect(button("openai", /確かめる/).disabled).toBe(true);
  expect(button("ncbi", /確かめる/).disabled).toBe(true);
});

it("saves a key (trimmed), clears the field and shows only its hint", async () => {
  const { api, onChanged, setNotice, view } = await mount();
  expect(button("openai", "保存").disabled).toBe(true); // nothing typed
  fireEvent.change(field("openai"), { target: { value: `  ${OPENAI_KEY}\n` } });
  fireEvent.click(button("openai", "保存"));
  await settle();
  expect(api.adminSetAiKey).toHaveBeenCalledWith("openai", OPENAI_KEY);
  expect(field("openai").value).toBe("");
  expect(within(item("openai")).getByText("設定済み …ab12")).toBeTruthy();
  expect(onChanged).toHaveBeenCalledTimes(1);
  expect(setNotice).toHaveBeenCalledWith("OpenAI の API キーを保存しました");
  expect(view.container.innerHTML).not.toContain(OPENAI_KEY.slice(0, 20));
});

it("a refused key shows the shared error text and stays in the field", async () => {
  const { setError, onChanged } = await mount();
  fireEvent.change(field("openai"), { target: { value: "not-a-key-at-all" } });
  fireEvent.click(button("openai", "保存"));
  await settle();
  expect(setError).toHaveBeenCalledWith(expect.stringContaining("API キーの形が正しくありません"));
  expect(field("openai").value).toBe("not-a-key-at-all");
  expect(onChanged).not.toHaveBeenCalled();
});

it("deletes after a confirmation", async () => {
  const { api, onChanged } = await mount();
  fireEvent.click(button("anthropic", /削除/));
  await settle();
  const dialog = screen.getByRole("dialog", { name: "Anthropic（Claude） の API キーを削除しますか？" });
  fireEvent.click(within(dialog).getByRole("button", { name: "キャンセル" }));
  await settle();
  expect(api.adminDeleteAiKey).not.toHaveBeenCalled();
  fireEvent.click(button("anthropic", /削除/));
  await settle();
  fireEvent.click(screen.getByRole("button", { name: "削除する" }));
  await settle();
  expect(api.adminDeleteAiKey).toHaveBeenCalledWith("anthropic");
  expect(within(item("anthropic")).getByText("未設定")).toBeTruthy();
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(onChanged).toHaveBeenCalled();
});

it("an unreadable key can be entered again or deleted", async () => {
  const { api } = await mount();
  expect(field("ncbi").disabled).toBe(false);
  expect(button("ncbi", /削除/)).toBeTruthy();
  fireEvent.change(field("ncbi"), { target: { value: "sk-0123456789abcdef" } });
  fireEvent.click(button("ncbi", "保存"));
  await settle();
  expect(api.adminSetAiKey).toHaveBeenCalledWith("ncbi", "sk-0123456789abcdef");
  expect(within(item("ncbi")).getByText("設定済み …cdef")).toBeTruthy();
});

it("checks a key and shows the result", async () => {
  const { api } = await mount();
  fireEvent.click(button("anthropic", /確かめる/));
  await settle();
  expect(api.adminCheckAiKey).toHaveBeenCalledWith("anthropic");
  expect(within(item("anthropic")).getByTestId("ai-key-check-anthropic").textContent).toMatch(/^使えませんでした：キーが正しくありません（/);
});

it("without a SECRET_KEY of the server's own nothing can be entered", async () => {
  await mount({ ...FOUR, can_store: false });
  expect(screen.getByText(/SECRET_KEY が設定されていないため/)).toBeTruthy();
  expect(field("openai").disabled).toBe(true);
  expect(field("anthropic").disabled).toBe(true);
});

it("an older server (404) shows no section", async () => {
  const { controller } = controllerWith({ adminAiKeys: vi.fn(async () => { throw new ApiError(404, "not_found", "Not Found"); }) });
  render(<ApiKeysSection controller={controller} onChanged={() => {}} />);
  await settle();
  expect(screen.queryByRole("region", { name: "API キー" })).toBeNull();
});

it("the words for the states and the check codes", () => {
  expect(keyStatusText(row("openai", { source: "admin", hint: "ab12" }))).toBe("設定済み …ab12");
  expect(checkReason("timeout")).toBe("時間内に応答がありませんでした");
  expect(checkReason("http_418")).toBe("サービスのエラー（418）");
  expect(checkReason("something_new")).toBe("something_new");
});

it("is at the top of 管理 → AI, and a bot's 「API キー未設定」 leads to its field", async () => {
  const server = new FakeServer();
  const admin = server.addUser("admin", "admin");
  server.createAiAgent({ username: "ai-sol", name: "ソル", character: "", model: "gpt-6.1-sol" });
  const fake = fakeKeys(FOUR);
  const store = new Store();
  store.setMe({ ...admin } as never);
  for (const user of server.users.values()) store.upsertUser({ ...user });
  store.setAiStatus(server.aiStatusOut());
  const inner = server.apiFor(admin.id) as unknown as Record<string, unknown>;
  const extra: Record<string, unknown> = {
    ...fake.api,
    adminAiProviders: async () => [{ name: "anthropic", configured: true, models: [] }, { name: "openai", configured: false, models: [] }],
  };
  const api = new Proxy(inner, { get: (target, key: string) => extra[key] ?? target[key] ?? (async () => []) });
  const loadStatus = vi.fn(async () => {});
  const controller = { store, api, engine: { ai: { loadStatus } }, isAdmin: true, can: () => true, version: 0, subscribe: () => () => {}, setError: vi.fn(), setNotice: vi.fn() } as unknown as AppController;
  render(<AdminBody controller={controller} />);
  await settle();
  fireEvent.click(screen.getByRole("tab", { name: "AI" }));
  await settle();
  const section = screen.getByRole("region", { name: "API キー" });
  const bots = screen.getByRole("list", { name: "AI のボット" });
  // The keys come first.
  expect(section.compareDocumentPosition(bots) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  const mark = within(within(bots).getByText("ソル").closest("li")!).getByRole("button", { name: "API キー未設定" });
  expect(mark.getAttribute("title")).toBe("上の「API キー」で設定できます");
  fireEvent.click(mark);
  expect(document.activeElement).toBe(field("openai"));
  // Saving a key reloads the providers and the AI status.
  fireEvent.change(field("openai"), { target: { value: OPENAI_KEY } });
  fireEvent.click(button("openai", "保存"));
  await settle();
  expect(loadStatus).toHaveBeenCalled();
});
