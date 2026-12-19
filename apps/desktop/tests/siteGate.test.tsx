// @vitest-environment jsdom
/**
 * M255 (docs/SITE_GATE.md): 外部サイトの門番 — the way back to a gated site (`/site-gate?return=…&nonce=…`, its memory across
 * a Google sign-in, the ticket and the reasons it may be refused), the administrator's tab (address, key shown once with
 * config.php, guests, sign-in length, the switch, the sites) and the owner's 「自分のサイト」 with its share links (M256).
 */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "../src/api/errors";
import type { MySitesOut, SiteGateSettingsOut, SiteLinkOut, SiteOut } from "../src/api/types";
import { setLocale } from "../src/i18n";
import type { AppController } from "../src/state/app";
import { MySitesSection } from "../src/ui/MySites";
import { SiteGateScreen } from "../src/ui/SiteGateScreen";
import { SitesAdminTab } from "../src/ui/SitesAdminTab";
import { forgetSiteGate, gateConfigSnippet, parseSiteGate, recalledSiteGate, rememberSiteGate, sessionLabel, siteGateHost } from "../src/ui/siteGate";

const NONCE = "AbCdEfGhIjKlMnOpQrStUvWx";
const PAGE = "https://sites.example.org/tanaka/posts/week-1/";
const REQUEST = { returnUrl: PAGE, nonce: NONCE };
const ALICE = { id: "u-alice", username: "tanaka", display_name: "田中 花子", role: "member", deactivated_at: null };
const BOT = { id: "u-bot", username: "helper", display_name: "Helper", role: "bot", deactivated_at: null };

function site(over: Partial<SiteOut> = {}): SiteOut {
  return { id: "s1", folder: "tanaka", owner_id: ALICE.id, public: false, url: "https://sites.example.org/tanaka/", updated_at: "2026-12-19T00:00:00Z", ...over };
}

function link(over: Partial<SiteLinkOut> = {}): SiteLinkOut {
  return {
    id: "l1",
    site_id: "s1",
    label: "山田先生",
    expires_at: new Date(Date.now() + 30 * 86400_000).toISOString(),
    created_at: "2026-12-19T00:00:00Z",
    url: "https://sites.example.org/tanaka/?taylis_link=abc.def",
    ...over,
  };
}

function controllerWith(api: Record<string, unknown>) {
  return {
    api,
    serverUrl: "https://taylis.example.org",
    describe: (error: unknown) => (error instanceof Error ? error.message : String(error)),
    setError: vi.fn(),
    copyToClipboard: vi.fn(async () => true),
    finishSiteGate: vi.fn(),
    store: { users: new Map([[ALICE.id, ALICE], [BOT.id, BOT]]) },
  } as unknown as AppController & { finishSiteGate: ReturnType<typeof vi.fn>; copyToClipboard: ReturnType<typeof vi.fn>; setError: ReturnType<typeof vi.fn> };
}

/** The element once it is there (waitFor retries while this throws). */
function element(selector: string): Promise<HTMLElement> {
  return waitFor(() => {
    const found = document.querySelector<HTMLElement>(selector);
    if (!found) throw new Error(`no ${selector}`);
    return found;
  });
}

afterEach(() => {
  cleanup();
  setLocale("ja");
  forgetSiteGate();
  vi.restoreAllMocks();
});

describe("the way back's address and memory", () => {
  it("reads /site-gate with an address and a nonce, and keeps it across a Google sign-in for a while", () => {
    const search = `?return=${encodeURIComponent(PAGE)}&nonce=${NONCE}`;
    expect(parseSiteGate("/site-gate", search)).toEqual(REQUEST);
    expect(parseSiteGate("/site-gate/", search)).toEqual(REQUEST);
    expect(parseSiteGate("/connect/x", search)).toBeNull();
    expect(parseSiteGate("/site-gate", `?return=${encodeURIComponent(PAGE)}&nonce=short`)).toBeNull();
    expect(parseSiteGate("/site-gate", `?return=javascript%3Aalert(1)&nonce=${NONCE}`)).toBeNull();
    expect(parseSiteGate("/site-gate", `?nonce=${NONCE}`)).toBeNull();
    expect(siteGateHost(REQUEST)).toBe("sites.example.org");
    rememberSiteGate(REQUEST, 1_000);
    expect(recalledSiteGate(1_000 + 60_000)).toEqual(REQUEST);
    expect(recalledSiteGate(1_000 + 16 * 60_000)).toBeNull(); // too old: dropped
    expect(recalledSiteGate(1_000)).toBeNull();
  });

  it("names sign-in lengths in hours, and whole days from two up in days (up to 14 days)", () => {
    expect([1, 8, 24, 72, 168, 336].map(sessionLabel)).toEqual(["1 時間", "8 時間", "24 時間", "3 日", "7 日", "14 日"]);
    expect(sessionLabel(36)).toBe("36 時間");
  });

  it("writes the gate's config.php with this server, the address and the key", () => {
    const text = gateConfigSnippet("https://taylis.example.org/", "https://sites.example.org", "k'ey\\x");
    expect(text).toContain("'taylis_url' => 'https://taylis.example.org',");
    expect(text).toContain("'base_url' => 'https://sites.example.org',");
    expect(text).toContain("'key' => 'k\\'ey\\\\x',");
    expect(text.startsWith("<?php\nreturn [")).toBe(true);
  });
});

describe("the way-back page", () => {
  it("asks for a ticket and goes back to the gate at once", async () => {
    const siteGateTicket = vi.fn(async () => ({ redirect_url: "https://sites.example.org/__taylis/callback?ticket=t" }));
    const controller = controllerWith({ siteGateTicket });
    const navigate = vi.fn();
    render(<SiteGateScreen controller={controller} request={REQUEST} navigate={navigate} />);
    expect(screen.getByRole("heading", { name: "サイトに戻ります" })).toBeTruthy();
    expect(screen.getByText("sites.example.org を読むために Taylis にサインインしました。")).toBeTruthy();
    await waitFor(() => expect(navigate).toHaveBeenCalledWith("https://sites.example.org/__taylis/callback?ticket=t"));
    expect(siteGateTicket).toHaveBeenCalledWith(PAGE, NONCE);
    expect(controller.finishSiteGate).toHaveBeenCalled();
  });

  it("says why it cannot go back and opens Taylis instead", async () => {
    const refusal = new ApiError(403, "site_gate_guests_not_allowed", "ゲストはこのサイトを閲覧できません");
    const controller = controllerWith({ siteGateTicket: vi.fn(async () => Promise.reject(refusal)) });
    const navigate = vi.fn();
    render(<SiteGateScreen controller={controller} request={REQUEST} navigate={navigate} />);
    expect((await screen.findByRole("alert")).textContent).toBe("ゲストはこのサイトを閲覧できません");
    fireEvent.click(screen.getByRole("button", { name: "Taylis を開く" }));
    expect(controller.finishSiteGate).toHaveBeenCalled();
    expect(navigate).not.toHaveBeenCalled();
  });
});

describe("administration → 外部サイト", () => {
  const settings = (over: Partial<SiteGateSettingsOut> = {}): SiteGateSettingsOut => ({
    enabled: false,
    base_url: null,
    has_key: false,
    key_created_at: null,
    allow_guests: true,
    session_hours: 24,
    ...over,
  });

  it("saves the address, makes the key and shows config.php once, then turns the gate on", async () => {
    let current = settings();
    const adminSiteGate = vi.fn(async () => current);
    const adminUpdateSiteGate = vi.fn(async (patch: Partial<SiteGateSettingsOut>) => (current = { ...current, ...patch }));
    const adminMakeSiteGateKey = vi.fn(async () => {
      current = { ...current, has_key: true, key_created_at: "2026-12-19T06:00:00Z" };
      return { secret: "S".repeat(43), key_created_at: "2026-12-19T06:00:00Z" };
    });
    const controller = controllerWith({ adminSiteGate, adminUpdateSiteGate, adminMakeSiteGateKey, adminSites: vi.fn(async () => []) });
    render(<SitesAdminTab controller={controller} />);
    const toggle = (await screen.findByRole("switch")) as HTMLInputElement;
    expect(toggle.disabled).toBe(true); // no address, no key yet
    expect(screen.getByText("オンにするには、門番のアドレスを保存し、鍵を作ってください。")).toBeTruthy();

    fireEvent.change(document.querySelector("[data-site-gate-base-url]")!, { target: { value: "https://sites.example.org" } });
    fireEvent.click(screen.getByRole("button", { name: "保存" }));
    await waitFor(() => expect(adminUpdateSiteGate).toHaveBeenCalledWith({ base_url: "https://sites.example.org" }));

    fireEvent.click(screen.getByRole("button", { name: "鍵を作る" }));
    const shown = await element("[data-site-gate-key]");
    expect(shown.textContent).toContain(`'key' => '${"S".repeat(43)}'`);
    expect(shown.textContent).toContain("'taylis_url' => 'https://taylis.example.org'");
    fireEvent.click(within(shown).getByRole("button", { name: "config.php をコピー" }));
    expect(controller.copyToClipboard).toHaveBeenCalledWith(expect.stringContaining("S".repeat(43)));

    await waitFor(() => expect((screen.getByRole("switch") as HTMLInputElement).disabled).toBe(false));
    fireEvent.click(screen.getByRole("switch"));
    await waitFor(() => expect(adminUpdateSiteGate).toHaveBeenCalledWith({ enabled: true }));

    // A second key asks first: the old one stops working at once.
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    fireEvent.click(screen.getByRole("button", { name: "鍵を作り直す" }));
    expect(confirm).toHaveBeenCalled();
    expect(adminMakeSiteGateKey).toHaveBeenCalledTimes(1);
  });

  it("lists the sites with their owners, adds one for a person (never a bot), opens one, removes one after asking", async () => {
    let sites = [site()];
    const adminCreateSite = vi.fn(async (body: { folder: string; owner_id: string }) => {
      const made = site({ id: "s2", folder: body.folder, owner_id: body.owner_id });
      sites = [...sites, made];
      return made;
    });
    const updateSite = vi.fn(async (id: string, patch: { public?: boolean }) => (sites = sites.map((s) => (s.id === id ? { ...s, ...patch } : s)))[0]);
    const adminDeleteSite = vi.fn(async () => undefined);
    const controller = controllerWith({
      adminSiteGate: vi.fn(async () => settings({ base_url: "https://sites.example.org", has_key: true, enabled: true })),
      adminSites: vi.fn(async () => sites),
      adminCreateSite,
      updateSite,
      adminDeleteSite,
    });
    render(<SitesAdminTab controller={controller} />);
    const row = await element("[data-admin-site='tanaka']");
    expect(row.textContent).toContain("田中 花子 (@tanaka)");
    expect(row.textContent).toContain("メンバーのみ");

    const form = document.querySelector("[data-site-add]") as HTMLElement;
    const owner = within(form).getByRole("combobox") as HTMLSelectElement;
    expect([...owner.options].map((o) => o.textContent)).toEqual(["選んでください", "田中 花子 (@tanaka)"]);
    fireEvent.change(within(form).getByPlaceholderText("tanaka"), { target: { value: "suzuki" } });
    fireEvent.change(owner, { target: { value: ALICE.id } });
    fireEvent.click(within(form).getByRole("button", { name: "追加" }));
    await waitFor(() => expect(adminCreateSite).toHaveBeenCalledWith({ folder: "suzuki", owner_id: ALICE.id, public: false }));

    fireEvent.click(within(row).getByRole("checkbox"));
    await waitFor(() => expect(updateSite).toHaveBeenCalledWith("s1", { public: true }));

    vi.spyOn(window, "confirm").mockReturnValue(true);
    fireEvent.click(within(document.querySelector("[data-admin-site='tanaka']") as HTMLElement).getByRole("button", { name: "削除" }));
    await waitFor(() => expect(adminDeleteSite).toHaveBeenCalledWith("s1"));
  });

  it("lets an administrator make and stop any site's share links (M257)", async () => {
    const createSiteLink = vi.fn(async () => link({ id: "l9", label: "審査員" }));
    const deleteSiteLink = vi.fn(async () => undefined);
    const controller = controllerWith({
      adminSiteGate: vi.fn(async () => settings({ base_url: "https://sites.example.org", has_key: true, enabled: true })),
      adminSites: vi.fn(async () => [site()]),
      siteLinks: vi.fn(async () => [link()]),
      createSiteLink,
      deleteSiteLink,
    });
    render(<SitesAdminTab controller={controller} />);
    const row = await element("[data-admin-site='tanaka']");
    const panel = within(row).getByRole("button", { name: /共有リンク/ });
    fireEvent.click(panel);
    await element("[data-admin-site='tanaka'] [data-site-link='山田先生']");
    fireEvent.change(within(row).getByLabelText("誰に送るか"), { target: { value: "審査員" } });
    fireEvent.click(within(row).getByRole("button", { name: "リンクを作る" }));
    await waitFor(() => expect(createSiteLink).toHaveBeenCalledWith("s1", { label: "審査員", expires_in_days: 90 }));
    vi.spyOn(window, "confirm").mockReturnValue(true);
    fireEvent.click(within(document.querySelector("[data-site-link='山田先生']") as HTMLElement).getByRole("button", { name: "止める" }));
    await waitFor(() => expect(deleteSiteLink).toHaveBeenCalledWith("s1", "l1"));
  });
});

describe("settings → 自分のサイト", () => {
  it("shows nothing without sites, and lets the owner open a site to everyone", async () => {
    const none = controllerWith({ mySites: vi.fn(async (): Promise<MySitesOut> => ({ enabled: true, sites: [] })) });
    const { unmount } = render(<MySitesSection controller={none} headingClass="" cardClass="" />);
    await waitFor(() => expect(none.api!.mySites).toHaveBeenCalled());
    expect(document.querySelector("[data-my-sites]")).toBeNull();
    unmount();

    const updateSite = vi.fn(async () => site({ public: true }));
    const controller = controllerWith({ mySites: vi.fn(async () => ({ enabled: false, sites: [site()] })), updateSite });
    render(<MySitesSection controller={controller} headingClass="" cardClass="" />);
    const row = await element("[data-my-site='tanaka']");
    expect(row.textContent).toContain("https://sites.example.org/tanaka/");
    expect(row.textContent).toContain("Taylis のアカウントがある人だけが読めます");
    expect(screen.getByText(/門番はいまオフです/)).toBeTruthy();
    fireEvent.click(within(row).getByRole("switch"));
    await waitFor(() => expect(updateSite).toHaveBeenCalledWith("s1", { public: true }));
    await waitFor(() => expect(row.textContent).toContain("誰でも読めます"));
  });

  it("makes a share link per person, copies it at once, and stops it", async () => {
    const siteLinks = vi.fn(async () => [
      link(),
      link({ id: "l2", label: "昔の共同研究", expires_at: "2026-01-01T00:00:00Z" }),
      link({ id: "l3", label: "門番の前", expires_at: null, url: null }),
    ]);
    const made = link({ id: "l4", label: "鈴木さん", expires_at: null, url: "https://sites.example.org/tanaka/?taylis_link=new.sig" });
    const createSiteLink = vi.fn(async () => made);
    const deleteSiteLink = vi.fn(async () => undefined);
    const controller = controllerWith({ mySites: vi.fn(async () => ({ enabled: true, sites: [site()] })), siteLinks, createSiteLink, deleteSiteLink });
    render(<MySitesSection controller={controller} headingClass="" cardClass="" />);
    const panel = await element("[data-site-links='tanaka']");
    expect(siteLinks).not.toHaveBeenCalled(); // only once opened
    fireEvent.click(within(panel).getByRole("button", { name: /共有リンク/ }));
    await waitFor(() => expect(siteLinks).toHaveBeenCalledWith("s1"));
    const yamada = await element("[data-site-link='山田先生']");
    expect(yamada.textContent).toContain("まで");
    const old = document.querySelector("[data-site-link='昔の共同研究']") as HTMLElement;
    expect(old.textContent).toContain("期限切れ");
    expect(within(old).queryByRole("button", { name: /コピー/ })).toBeNull();
    expect((document.querySelector("[data-site-link='門番の前']") as HTMLElement).textContent).toContain("門番の設定が済むと");

    fireEvent.click(within(yamada).getByRole("button", { name: /コピー/ }));
    expect(controller.copyToClipboard).toHaveBeenCalledWith("https://sites.example.org/tanaka/?taylis_link=abc.def", expect.any(String));

    const create = within(panel).getByRole("button", { name: "リンクを作る" }) as HTMLButtonElement;
    expect(create.disabled).toBe(true);
    fireEvent.change(within(panel).getByLabelText("誰に送るか"), { target: { value: " 鈴木さん " } });
    fireEvent.change(within(panel).getByLabelText("期限"), { target: { value: "0" } });
    fireEvent.click(create);
    await waitFor(() => expect(createSiteLink).toHaveBeenCalledWith("s1", { label: "鈴木さん", expires_in_days: null }));
    await waitFor(() => expect(controller.copyToClipboard).toHaveBeenCalledWith(made.url, "リンクを作ってコピーしました"));
    expect((await element("[data-site-link='鈴木さん']")).textContent).toContain("期限なし");

    fireEvent.change(within(panel).getByLabelText("誰に送るか"), { target: { value: "一週間だけ" } });
    fireEvent.change(within(panel).getByLabelText("期限"), { target: { value: "7" } });
    fireEvent.click(create);
    await waitFor(() => expect(createSiteLink).toHaveBeenLastCalledWith("s1", { label: "一週間だけ", expires_in_days: 7 }));

    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    fireEvent.click(within(yamada).getByRole("button", { name: "止める" }));
    expect(confirm).toHaveBeenCalledWith(expect.stringContaining("山田先生"));
    await waitFor(() => expect(deleteSiteLink).toHaveBeenCalledWith("s1", "l1"));
    await waitFor(() => expect(document.querySelector("[data-site-link='山田先生']")).toBeNull());
  });

  it("says a public site needs no link, and survives a server without links", async () => {
    const controller = controllerWith({
      mySites: vi.fn(async () => ({ enabled: true, sites: [site({ public: true })] })),
      siteLinks: vi.fn(async () => {
        throw new ApiError(404, "not_found", "Not found");
      }),
    });
    render(<MySitesSection controller={controller} headingClass="" cardClass="" />);
    const panel = await element("[data-site-links='tanaka']");
    fireEvent.click(within(panel).getByRole("button", { name: /共有リンク/ }));
    expect(await within(panel).findByText(/リンクがなくても誰でも読めます/)).toBeTruthy();
    expect(await within(panel).findByText("まだ共有リンクはありません。")).toBeTruthy();
    expect(controller.setError).toHaveBeenCalled();
  });

  it("speaks English", async () => {
    setLocale("en");
    const controller = controllerWith({ mySites: vi.fn(async () => ({ enabled: true, sites: [site({ public: true })] })) });
    render(<MySitesSection controller={controller} headingClass="" cardClass="" />);
    expect(await screen.findByText("My sites")).toBeTruthy();
    expect(screen.getByText("Anyone can read it")).toBeTruthy();
  });
});
