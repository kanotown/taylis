// @vitest-environment jsdom
/**
 * M258 (docs/MOBILE_UI.md §35.6): 「アイコン列の既定」 — the workspace's default spot of each desktop place (a person's own
 * choice wins, then the workspace's, then the app's), and its editor in Administration → 設定.
 */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { AdminWorkspaceSettingsOut, WorkspaceSettingsUpdate } from "../src/api/types";
import type { AppController } from "../src/state/app";
import { Store } from "../src/sync/store";
import { appDefaultSpot, chosenSpot, defaultSpot, type DesktopPlaces, shownSpot, type WorkspacePlaces } from "../src/ui/desktopPlaces";
import { WorkspaceSettingsTab } from "../src/ui/WorkspaceSettingsTab";

afterEach(cleanup);

const WORKSPACE: WorkspacePlaces = { items: [{ key: "calendar", place: "hidden" }, { key: "lending", place: "rail" }, { key: "dms", place: "sidebar" }] };

describe("the default spot of a place", () => {
  it("is mine, else the workspace's, else the app's", () => {
    expect(defaultSpot("calendar", WORKSPACE)).toBe("hidden");
    expect(defaultSpot("lending", WORKSPACE)).toBe("rail");
    expect(defaultSpot("docs", WORKSPACE)).toBe("rail"); // not named: the app's
    expect(defaultSpot("calendar", null)).toBe(appDefaultSpot("calendar"));
    const mine: DesktopPlaces = { rail: true, items: [{ key: "calendar", place: "sidebar" }] };
    expect(chosenSpot(mine, "calendar", WORKSPACE)).toBe("sidebar");
    expect(chosenSpot(mine, "lending", WORKSPACE)).toBe("rail");
    expect(chosenSpot(null, "dms", WORKSPACE)).toBe("sidebar");
    // With the rail hidden, a workspace's rail place is a sidebar row like any other.
    expect(shownSpot({ rail: false, items: [] }, "lending", WORKSPACE)).toBe("sidebar");
  });

  it("follows the workspace's defaults when only they change (2026-12-21: such a change was dropped before)", () => {
    const store = new Store();
    const settings = { show_membership_messages: true, preview_before_join: true, icon_version: "v3", default_desktop_places: null };
    store.setWorkspaceSettings(settings);
    const emitted = vi.fn();
    store.subscribe(emitted);
    store.setWorkspaceSettings({ ...settings, default_desktop_places: WORKSPACE });
    expect(store.workspaceSettings.default_desktop_places).toEqual(WORKSPACE);
    expect(emitted).toHaveBeenCalledTimes(1);
    // The same settings again (a reconnect's bootstrap): nothing to draw again.
    store.setWorkspaceSettings({ ...settings, default_desktop_places: { items: (WORKSPACE.items ?? []).map((item) => ({ ...item })) } });
    expect(emitted).toHaveBeenCalledTimes(1);
    // Any other field likewise (the drive and MCP switches were dropped the same way).
    store.setWorkspaceSettings({ ...settings, default_desktop_places: WORKSPACE, channel_files_to_drive: true });
    expect(store.workspaceSettings.channel_files_to_drive).toBe(true);
    expect(emitted).toHaveBeenCalledTimes(2);
  });
});

const BASE: AdminWorkspaceSettingsOut = {
  show_membership_messages: true,
  preview_before_join: true,
  updated_at: null,
  updated_by: null,
  default_channel_ids: [],
  default_channels: [],
  default_channels_set: false,
  legacy_sso_default_channels: [],
  default_desktop_places: null,
};

function setup(row: AdminWorkspaceSettingsOut) {
  let current = row;
  const adminUpdateWorkspaceSettings = vi.fn(async (patch: WorkspaceSettingsUpdate) => {
    const { default_desktop_places: places, ...rest } = patch;
    current = { ...current, ...rest } as AdminWorkspaceSettingsOut;
    if (places) current = { ...current, default_desktop_places: places.items?.length ? { items: places.items } : null };
    return current;
  });
  let placed = 3;
  const adminResetDesktopPlaces = vi.fn(async (dryRun: boolean) => {
    const count = placed;
    if (!dryRun) placed = 0;
    return { count };
  });
  const api = { adminWorkspaceSettings: vi.fn(async () => current), adminUpdateWorkspaceSettings, adminResetDesktopPlaces, channels: vi.fn(async () => []) };
  const setNotice = vi.fn();
  const controller = { api, store: new Store(), setError: vi.fn(), setNotice, can: (what: string) => what === "workspace.settings" } as unknown as AppController;
  render(<WorkspaceSettingsTab controller={controller} />);
  return { api, setNotice };
}

describe("Administration → 設定 → アイコン列の既定", () => {
  it("saves only the spots that differ from the app's, and goes back to the app's default", async () => {
    const { api } = setup(BASE);
    const section = await screen.findByRole("region", { name: "アイコン列の既定" });
    const calendar = within(section.querySelector("[data-default-place='calendar']") as HTMLElement).getByRole("combobox") as HTMLSelectElement;
    expect(calendar.value).toBe("rail");
    const save = within(section).getByRole("button", { name: "保存" }) as HTMLButtonElement;
    expect(save.disabled).toBe(true);
    fireEvent.change(calendar, { target: { value: "hidden" } });
    const tasks = within(section.querySelector("[data-default-place='tasks']") as HTMLElement).getByRole("combobox");
    fireEvent.change(tasks, { target: { value: "rail" } });
    const docs = within(section.querySelector("[data-default-place='docs']") as HTMLElement).getByRole("combobox");
    fireEvent.change(docs, { target: { value: "sidebar" } });
    fireEvent.change(docs, { target: { value: "rail" } }); // back to the app's: not saved
    fireEvent.click(save);
    await waitFor(() =>
      expect(api.adminUpdateWorkspaceSettings).toHaveBeenCalledWith({
        default_desktop_places: { items: [{ key: "calendar", place: "hidden" }, { key: "tasks", place: "rail" }] },
      }),
    );
    await waitFor(() => expect(save.disabled).toBe(true));
    fireEvent.click(within(section).getByRole("button", { name: "アプリの既定に戻す" }));
    await waitFor(() => expect(api.adminUpdateWorkspaceSettings).toHaveBeenLastCalledWith({ default_desktop_places: { items: [] } }));
    await waitFor(() => expect(calendar.value).toBe("rail"));
  });

  it("keeps the spots of places this app does not list, and is absent on an older server", async () => {
    const { api } = setup({ ...BASE, default_desktop_places: { items: [{ key: "future-place", place: "rail" }] } });
    const section = await screen.findByRole("region", { name: "アイコン列の既定" });
    fireEvent.change(within(section.querySelector("[data-default-place='calendar']") as HTMLElement).getByRole("combobox"), { target: { value: "sidebar" } });
    fireEvent.click(within(section).getByRole("button", { name: "保存" }));
    await waitFor(() =>
      expect(api.adminUpdateWorkspaceSettings).toHaveBeenCalledWith({
        default_desktop_places: { items: [{ key: "calendar", place: "sidebar" }, { key: "future-place", place: "rail" }] },
      }),
    );
    cleanup();
    const older = { ...BASE } as Partial<AdminWorkspaceSettingsOut>;
    delete older.default_desktop_places;
    setup(older as AdminWorkspaceSettingsOut);
    expect((await screen.findAllByText(/参加・退出/)).length).toBeGreaterThan(0);
    expect(screen.queryByRole("region", { name: "アイコン列の既定" })).toBeNull();
  });

  it("a choice not saved yet stays while another setting is saved (2026-12-20)", async () => {
    const { api } = setup(BASE);
    const section = await screen.findByRole("region", { name: "アイコン列の既定" });
    const calendar = within(section.querySelector("[data-default-place='calendar']") as HTMLElement).getByRole("combobox") as HTMLSelectElement;
    fireEvent.change(calendar, { target: { value: "hidden" } });
    fireEvent.click(screen.getByRole("switch", { name: "参加・退出の表示" }));
    await waitFor(() => expect(api.adminUpdateWorkspaceSettings).toHaveBeenCalledWith({ show_membership_messages: false }));
    await waitFor(() => expect((screen.getByRole("switch", { name: "参加・退出の表示" }) as HTMLInputElement).disabled).toBe(false));
    expect(calendar.value).toBe("hidden");
    fireEvent.click(within(section).getByRole("button", { name: "保存" }));
    await waitFor(() => expect(api.adminUpdateWorkspaceSettings).toHaveBeenLastCalledWith({ default_desktop_places: { items: [{ key: "calendar", place: "hidden" }] } }));
  });

  it("「全員の配置を既定に戻す」 (2026-12-20): counts first, asks, then resets; nobody to reset says so; not with the default unsaved", async () => {
    const { api, setNotice } = setup(BASE);
    const section = await screen.findByRole("region", { name: "アイコン列の既定" });
    const reset = within(section).getByRole("button", { name: "全員の配置を既定に戻す" }) as HTMLButtonElement;
    const confirm = vi.spyOn(window, "confirm").mockReturnValueOnce(false);
    fireEvent.click(reset);
    await waitFor(() => expect(confirm).toHaveBeenCalledWith(expect.stringContaining("3 人")));
    expect(api.adminResetDesktopPlaces.mock.calls).toEqual([[true]]);
    await waitFor(() => expect(reset.disabled).toBe(false));
    confirm.mockReturnValueOnce(true);
    fireEvent.click(reset);
    await waitFor(() => expect(setNotice).toHaveBeenCalledWith("3 人の配置を既定に戻しました"));
    expect(api.adminResetDesktopPlaces.mock.calls).toEqual([[true], [true], [false]]);
    await waitFor(() => expect(reset.disabled).toBe(false));
    fireEvent.click(reset);
    await waitFor(() => expect(setNotice).toHaveBeenLastCalledWith("自分で項目を置いた人はいません。全員がこの既定のとおりです"));
    expect(confirm).toHaveBeenCalledTimes(2);
    // A default changed but not saved: save it first (the reset puts people on the saved one).
    fireEvent.change(within(section.querySelector("[data-default-place='calendar']") as HTMLElement).getByRole("combobox"), { target: { value: "hidden" } });
    expect(reset.disabled).toBe(true);
    confirm.mockRestore();
  });
});
