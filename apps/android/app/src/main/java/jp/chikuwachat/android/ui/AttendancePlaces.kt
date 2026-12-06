package jp.chikuwachat.android.ui

import jp.chikuwachat.android.api.AttendanceEntryOut
import jp.chikuwachat.android.api.AttendanceStateOut

/**
 * M240 (docs/PRESENCE.md §12): rooms on several campuses — the pure rules every client shares (the cases are
 * apps/shared/attendance-places.json, AttendancePlacesTest runs them all).
 *
 * - P2: the breakdown shows when the workspace's live in_room states carry at least two different places; the places in
 *   the order of the first state (by position) that has each.
 * - P3: per place, the people in a workspace in_room state of that place; people in an in_room state without a place (or
 *   in a personal one) count in the total only. The total is everyone in an in_room state, as before.
 * - P5: my buttons — the workspace's live states in position order, with the states of the other places (a place, not my
 *   usual room; any kind) moved after the rest, then my own states. Reordered only while the breakdown shows and my
 *   usual room is one of its places (none, or a name no state has any more: the administrator's order).
 *
 * Names compare as written (the server stores my usual room as the state writes it).
 */
object AttendancePlaces {
    /** A state's place for these rules: the workspace's only (a personal state has none), blank = none. */
    fun placeOf(state: AttendanceStateOut): String? = state.place?.takeIf { state.ownerId == null && it.isNotBlank() }

    /** P2: the places of the breakdown in order; null when there are fewer than two (no breakdown, no reordering). */
    fun places(states: List<AttendanceStateOut>): List<String>? =
        states.filter { it.ownerId == null && !it.archived && it.kind == "in_room" }
            .sortedBy { it.position }
            .mapNotNull(::placeOf)
            .distinct()
            .takeIf { it.size >= 2 }

    /** 「在室 n 人」 and, with a breakdown (P2), the people per place in place order (0 included). */
    data class Counts(val total: Int, val places: List<Pair<String, Int>>?)

    /** P3 over [entries] (the caller keeps only the board's people). An entry of an unknown state counts nowhere. */
    fun counts(states: List<AttendanceStateOut>, entries: List<AttendanceEntryOut>): Counts {
        val byId = states.associateBy { it.id }
        val inRoom = entries.mapNotNull { byId[it.stateId] }.filter { it.kind == "in_room" }
        val places = places(states) ?: return Counts(inRoom.size, null)
        val perPlace = inRoom.groupingBy(::placeOf).eachCount()
        return Counts(inRoom.size, places.map { it to (perPlace[it] ?: 0) })
    }

    /** P5: my buttons in order ([meId]'s own states last; archived states never). */
    fun buttons(states: List<AttendanceStateOut>, homePlace: String?, meId: String?): List<AttendanceStateOut> {
        val live = states.filter { !it.archived }
        val workspace = live.filter { it.ownerId == null }.sortedBy { it.position }
        val own = live.filter { meId != null && it.ownerId == meId }.sortedBy { it.position }
        val places = places(states)
        if (homePlace == null || places == null || homePlace !in places) return workspace + own
        val (elsewhere, rest) = workspace.partition { placeOf(it).let { place -> place != null && place != homePlace } }
        return rest + elsewhere + own
    }

    /** The usual room as it applies now: one of the breakdown's places, else null (the picker shows 「指定しない」). */
    fun homePlaceShown(states: List<AttendanceStateOut>, homePlace: String?): String? =
        homePlace?.takeIf { places(states)?.contains(it) == true }
}
