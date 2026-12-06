/**
 * M240 (docs/PRESENCE.md §12): rooms on several campuses. A workspace state may carry a short `place` (「日立」「水戸」).
 *
 * - P2: the breakdown shows when the workspace's in_room states (not archived) have two places or more; the places in
 *   the order of each place's first state (by position).
 * - P3: per place, the people in an in_room state of that place; people in an in_room state without a place (or a
 *   personal one) count in the total only. The total is every in_room state, as before.
 * - P5: with a breakdown and my home place among its places, the states of the other places (any kind) go after the rest
 *   of the workspace's states, before my own; otherwise the administrator's order.
 *
 * Pure (no i18n, no store): the same cases run on every client (apps/shared/attendance-places.json). Places compare as
 * written (the server stores a home place in its state's spelling).
 */
import type { AttendanceKind } from "../api/types";

/** What these rules read of a state (AttendanceStateOut has it all; `place` is absent on a server before M240). */
export interface PlaceState {
  id: string;
  owner_id: string | null;
  kind: AttendanceKind;
  place?: string | null;
  position: number;
  archived: boolean;
}

/** The people in the room: the total, and per place when there is a breakdown (null otherwise). */
export interface InRoomBreakdown {
  total: number;
  places: Array<[place: string, count: number]> | null;
}

/** By position, keeping the given order for equal ones (the server's: position, then creation). */
function byPosition<T extends PlaceState>(states: readonly T[]): T[] {
  return states.map((state, index) => ({ state, index })).sort((a, b) => a.state.position - b.state.position || a.index - b.index).map((x) => x.state);
}

/** P2: the places of the breakdown, or null when there are fewer than two. */
export function attendancePlaces(states: readonly PlaceState[]): string[] | null {
  const places: string[] = [];
  for (const state of byPosition(states.filter((s) => s.owner_id === null && !s.archived && s.kind === "in_room"))) {
    if (state.place && !places.includes(state.place)) places.push(state.place);
  }
  return places.length >= 2 ? places : null;
}

/**
 * P3: counts the people (one state id each: the board's entries) in the room. A person in an archived in_room state
 * whose place is still one of the places counts for it (they are in that room; the breakdown is about the rooms).
 */
export function inRoomBreakdown(states: readonly PlaceState[], stateIds: Iterable<string>): InRoomBreakdown {
  const byId = new Map(states.map((s) => [s.id, s]));
  const places = attendancePlaces(states);
  const counts = new Map((places ?? []).map((place) => [place, 0]));
  let total = 0;
  for (const stateId of stateIds) {
    const state = byId.get(stateId);
    if (state?.kind !== "in_room") continue;
    total += 1;
    const count = state.place ? counts.get(state.place) : undefined;
    if (count !== undefined) counts.set(state.place!, count + 1);
  }
  return { total, places: places && places.map((place) => [place, counts.get(place) ?? 0]) };
}

/** P5: whether my home place reorders my buttons (a breakdown shows and the home place is one of its places). */
export function homePlaceApplies(states: readonly PlaceState[], homePlace: string | null | undefined): boolean {
  const places = attendancePlaces(states);
  return !!homePlace && !!places && places.includes(homePlace);
}

/** P5: my buttons: the workspace's states (the other places' last when my home place applies), then my own states. */
export function myButtonOrder<T extends PlaceState>(states: readonly T[], meId: string | null | undefined, homePlace: string | null | undefined): T[] {
  const live = states.filter((s) => !s.archived);
  const workspace = byPosition(live.filter((s) => s.owner_id === null));
  const mine = meId ? byPosition(live.filter((s) => s.owner_id === meId)) : [];
  if (!homePlace || !homePlaceApplies(states, homePlace)) return [...workspace, ...mine];
  const elsewhere = (s: T) => !!s.place && s.place !== homePlace;
  return [...workspace.filter((s) => !elsewhere(s)), ...workspace.filter(elsewhere), ...mine];
}
