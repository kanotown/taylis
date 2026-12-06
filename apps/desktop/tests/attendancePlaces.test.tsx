// @vitest-environment jsdom
// M240 (docs/PRESENCE.md §12): rooms on several campuses — the shared cases of the per-place counts and my buttons' order
// (apps/shared/attendance-places.json, the same on iOS and Android), 「在室 n 人」 with the breakdown, 「ふだんの部屋」 and
// the place of a workspace state in the admin tab.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { AttendanceAdminSettingsOut, AttendanceBoardOut, AttendanceStateOut, UserMe, UserPublic } from "../src/api/types";
import type { AppController } from "../src/state/app";
import { Store } from "../src/sync/store";
import { setLocale } from "../src/i18n";
import { inRoomSummary, inRoomText, myChoices } from "../src/ui/attendance";
import { attendancePlaces, inRoomBreakdown, myButtonOrder, type PlaceState } from "../src/ui/attendancePlaces";
import { AttendanceAdminTab } from "../src/ui/AttendanceAdminTab";
import { AttendancePill } from "../src/ui/AttendancePill";
import { AttendanceView } from "../src/ui/AttendanceView";

afterEach(() => {
  cleanup();
  setLocale("ja");
});

interface PlacesCase {
  name: string;
  home_place: string | null;
  states: PlaceState[];
  entries: Array<[user: string, state: string]>;
  expect: { places: Array<[string, number]> | null; total: number; buttons: string[] };
}

const fixture = JSON.parse(readFileSync(join(process.cwd(), "..", "shared", "attendance-places.json"), "utf8")) as { cases: PlacesCase[] };

describe("the shared cases (apps/shared/attendance-places.json)", () => {
  it("has cases", () => {
    expect(fixture.cases.length).toBeGreaterThanOrEqual(8);
  });

  for (const c of fixture.cases) {
    it(c.name, () => {
      const counted = inRoomBreakdown(c.states, c.entries.map(([, state]) => state));
      expect(counted.places).toEqual(c.expect.places);
      expect(counted.total).toBe(c.expect.total);
      expect(attendancePlaces(c.states)).toEqual(c.expect.places && c.expect.places.map(([place]) => place));
      expect(myButtonOrder(c.states, "me", c.home_place).map((s) => s.id)).toEqual(c.expect.buttons);
    });
  }
});

const ME = "11111111-1111-4111-8111-111111111111";
const ALICE = "22222222-2222-4222-8222-222222222222";
const BOB = "33333333-3333-4333-8333-333333333333";
const CAROL = "55555555-5555-4555-8555-555555555555";
const people: UserPublic[] = [
  { id: ME, username: "me", display_name: "わたし", role: "member", deactivated_at: null } as UserPublic,
  { id: ALICE, username: "alice", display_name: "アリス", role: "member", deactivated_at: null } as UserPublic,
  { id: BOB, username: "bob", display_name: "ボブ", role: "member", deactivated_at: null } as UserPublic,
  { id: CAROL, username: "carol", display_name: "キャロル", role: "member", deactivated_at: null } as UserPublic,
];

function state(id: string, label: string, kind: AttendanceStateOut["kind"], over: Partial<AttendanceStateOut> = {}): AttendanceStateOut {
  return { id, owner_id: null, label, icon: null, emoji: null, color: "gray", kind, place: null, position: 0, archived: false, ...over };
}

const HITACHI = state("s-hitachi", "在室（日立）", "in_room", { color: "green", place: "日立", position: 0 });
const MITO = state("s-mito", "在室（水戸）", "in_room", { color: "green", place: "水戸", position: 1 });
const CAMPUS = state("s-campus", "学内", "on_site", { position: 2 });
const HOME = state("s-home", "帰宅", "gone", { position: 3 });
const TRIP = state("s-trip", "出張", "off_site", { owner_id: ME, position: 0 });

function board(over: Partial<AttendanceBoardOut> = {}): AttendanceBoardOut {
  return {
    enabled: true,
    states: [HITACHI, MITO, CAMPUS, HOME, TRIP],
    entries: [
      { user_id: ALICE, state_id: HITACHI.id, since: "2026-12-06T00:15:00Z", note: null, source: "app" },
      { user_id: BOB, state_id: HITACHI.id, since: "2026-12-06T00:20:00Z", note: null, source: "app" },
      { user_id: CAROL, state_id: MITO.id, since: "2026-12-06T00:30:00Z", note: null, source: "app" },
    ],
    can_personalize: true,
    home_place: null,
    ...over,
  };
}

function storeWith(b: AttendanceBoardOut | null): Store {
  const store = new Store();
  store.setMe({ ...people[0]! } as unknown as UserMe);
  for (const user of people) store.upsertUser(user);
  store.setAttendance(b);
  return store;
}

function controllerFor(store: Store, api: Record<string, unknown>, admin = false) {
  return {
    store,
    api,
    isAdmin: admin,
    can: () => admin,
    isGuest: false,
    error: null,
    version: 0,
    subscribe: () => () => {},
    setError: vi.fn(),
    setNotice: vi.fn(),
    engine: { loadAttendance: vi.fn(async () => {}) },
  } as unknown as AppController;
}

function buttonIds(): string[] {
  return within(screen.getByRole("group", { name: "状態を選ぶ" }))
    .getAllByRole("button")
    .map((b) => b.getAttribute("data-attendance-state")!);
}

describe("the count above the board (P4)", () => {
  it("in three languages; one place only says the total", () => {
    const summary = inRoomSummary(board(), people);
    expect(summary).toEqual({ total: 3, places: [["日立", 2], ["水戸", 1]] });
    expect(inRoomText(summary)).toBe("在室 3 人（日立 2・水戸 1）");
    setLocale("en");
    expect(inRoomText(summary)).toBe("3 in the room (日立 2 · 水戸 1)");
    setLocale("zh-Hans");
    expect(inRoomText(summary)).toBe("在室 3 人（日立 2、水戸 1）");
    setLocale("ja");
    const one = board({ states: [HITACHI, { ...MITO, place: null }, CAMPUS, HOME] });
    expect(inRoomText(inRoomSummary(one, people))).toBe("在室 3 人");
  });

  it("the page's header shows the breakdown, an empty place too", () => {
    render(<AttendanceView controller={controllerFor(storeWith(board({ entries: board().entries.slice(0, 2) })), {})} />);
    expect(document.querySelector("[data-attendance-count]")?.textContent).toBe("在室 2 人（日立 2・水戸 0）");
  });

  it("without places: as before, and no 「ふだんの部屋」", () => {
    const plain = board({ states: [{ ...HITACHI, place: null }, { ...MITO, place: null }, CAMPUS, HOME, TRIP] });
    render(<AttendanceView controller={controllerFor(storeWith(plain), {})} />);
    expect(document.querySelector("[data-attendance-count]")?.textContent).toBe("在室 3 人");
    expect(screen.queryByRole("combobox", { name: "ふだんの部屋" })).toBeNull();
    expect(buttonIds()).toEqual([HITACHI.id, MITO.id, CAMPUS.id, HOME.id, TRIP.id]);
  });
});

describe("my buttons with a home place (P5)", () => {
  it("the other places' states go after the workspace's, before mine; the quick switch too", async () => {
    const b = board({ home_place: "水戸" });
    expect(myChoices(b, ME).map((s) => s.id)).toEqual([MITO.id, CAMPUS.id, HOME.id, HITACHI.id, TRIP.id]);
    render(<AttendanceView controller={controllerFor(storeWith(b), {})} />);
    expect(buttonIds()).toEqual([MITO.id, CAMPUS.id, HOME.id, HITACHI.id, TRIP.id]);
    cleanup();
    render(<AttendancePill controller={controllerFor(storeWith(b), {})} placement="sidebar" />);
    fireEvent.click(screen.getByRole("button", { name: "在室状況を変える" }));
    const menu = await screen.findByRole("menu", { name: "状態を選ぶ" });
    expect(within(menu).getAllByRole("menuitemradio").map((i) => i.textContent)).toEqual(["在室（水戸）", "学内", "帰宅", "在室（日立）", "出張（自分用）"]);
  });

  it("a home place no state has any more keeps the administrator's order", () => {
    render(<AttendanceView controller={controllerFor(storeWith(board({ home_place: "東海" })), {})} />);
    expect(buttonIds()).toEqual([HITACHI.id, MITO.id, CAMPUS.id, HOME.id, TRIP.id]);
    expect((screen.getByRole("combobox", { name: "ふだんの部屋" }) as HTMLSelectElement).value).toBe("");
  });
});

describe("「ふだんの部屋」 (§12.4)", () => {
  it("offers the places and 「指定しない」; a choice is saved and reorders my buttons", async () => {
    const store = storeWith(board());
    const setMyHomePlace = vi.fn(async (place: string | null) => ({ home_place: place }));
    const controller = controllerFor(store, { setMyHomePlace });
    render(<AttendanceView controller={controller} />);
    const picker = screen.getByRole("combobox", { name: "ふだんの部屋" }) as HTMLSelectElement;
    expect(picker.closest("[data-home-place]")?.textContent).toContain("ふだんの部屋：");
    expect([...picker.options].map((o) => [o.value, o.textContent])).toEqual([
      ["", "指定しない"],
      ["日立", "日立"],
      ["水戸", "水戸"],
    ]);
    expect(picker.value).toBe("");
    fireEvent.change(picker, { target: { value: "水戸" } });
    await waitFor(() => expect(setMyHomePlace).toHaveBeenCalledWith("水戸"));
    await waitFor(() => expect(store.attendance?.home_place).toBe("水戸"));
    await waitFor(() => expect(buttonIds()).toEqual([MITO.id, CAMPUS.id, HOME.id, HITACHI.id, TRIP.id]));
    expect((screen.getByRole("combobox", { name: "ふだんの部屋" }) as HTMLSelectElement).value).toBe("水戸");

    fireEvent.change(screen.getByRole("combobox", { name: "ふだんの部屋" }), { target: { value: "" } });
    await waitFor(() => expect(setMyHomePlace).toHaveBeenLastCalledWith(null));
    await waitFor(() => expect(buttonIds()).toEqual([HITACHI.id, MITO.id, CAMPUS.id, HOME.id, TRIP.id]));
  });

  it("a refusal is shown and nothing changes", async () => {
    const store = storeWith(board());
    const failure = new Error("attendance_place_invalid");
    const setMyHomePlace = vi.fn(async () => {
      throw failure;
    });
    const controller = controllerFor(store, { setMyHomePlace });
    render(<AttendanceView controller={controller} />);
    fireEvent.change(screen.getByRole("combobox", { name: "ふだんの部屋" }), { target: { value: "日立" } });
    await waitFor(() => expect(controller.setError).toHaveBeenCalledWith(failure));
    expect(store.attendance?.home_place).toBeNull();
  });
});

describe("the admin tab: the place of a workspace state (§12.4)", () => {
  const settings: AttendanceAdminSettingsOut = {
    enabled: true,
    personal_rule: "nobody",
    personal_group_ids: [],
    log_retention_days: 365,
    states: [HITACHI, MITO, CAMPUS, HOME],
  };

  function adminApi() {
    return {
      baseUrl: "https://chat.example.com",
      adminAttendanceSettings: vi.fn(async () => settings),
      adminCreateAttendanceState: vi.fn(async () => HITACHI),
      adminUpdateAttendanceState: vi.fn(async () => HITACHI),
      adminAttendanceIntegrations: vi.fn(async () => []),
      attendanceLog: vi.fn(async () => ({ items: [], next_before_id: null })),
    };
  }

  it("lists the places, adds a state with one and removes one by emptying it", async () => {
    const api = adminApi();
    render(<AttendanceAdminTab controller={controllerFor(storeWith(board()), api, true)} />);
    await screen.findByRole("region", { name: "ワークスペースの状態" });
    expect(document.querySelector(`[data-admin-state="${MITO.id}"] [data-admin-state-place]`)?.textContent).toBe("在室（部屋にいる） · 水戸");

    fireEvent.click(screen.getByRole("button", { name: /^追加$/ }));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByText("部屋やキャンパスが複数あるとき、在室の人数を場所ごとに数えます")).toBeTruthy();
    fireEvent.change(within(dialog).getByRole("textbox", { name: /^名前/ }), { target: { value: "在室（東海）" } });
    fireEvent.change(within(dialog).getByRole("combobox", { name: "分類" }), { target: { value: "in_room" } });
    fireEvent.change(within(dialog).getByRole("textbox", { name: /^場所/ }), { target: { value: " 東海 " } });
    fireEvent.click(within(dialog).getByRole("button", { name: "追加" }));
    await waitFor(() => expect(api.adminCreateAttendanceState).toHaveBeenCalledWith(expect.objectContaining({ label: "在室（東海）", kind: "in_room", place: "東海" })));

    fireEvent.click(screen.getByRole("button", { name: "「在室（水戸）」を編集" }));
    const edit = screen.getByRole("dialog");
    const place = within(edit).getByRole("textbox", { name: /^場所/ }) as HTMLInputElement;
    expect(place.value).toBe("水戸");
    expect(place.maxLength).toBe(20);
    fireEvent.change(place, { target: { value: "" } });
    fireEvent.click(within(edit).getByRole("button", { name: "保存" }));
    await waitFor(() => expect(api.adminUpdateAttendanceState).toHaveBeenCalledWith(MITO.id, expect.objectContaining({ place: null })));
  });

  it("my own states have no place field", () => {
    render(<AttendanceView controller={controllerFor(storeWith(board()), {})} />);
    fireEvent.click(screen.getByRole("button", { name: /自分用の状態を追加/ }));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).queryByRole("textbox", { name: /^場所/ })).toBeNull();
  });
});
