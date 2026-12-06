package jp.chikuwachat.android

import java.io.File
import jp.chikuwachat.android.api.AttendanceBoardOut
import jp.chikuwachat.android.api.AttendanceEntryOut
import jp.chikuwachat.android.api.AttendanceHomePlaceOut
import jp.chikuwachat.android.api.AttendanceStateOut
import jp.chikuwachat.android.api.Codec
import jp.chikuwachat.android.api.UserPublic
import jp.chikuwachat.android.ui.AttendancePlaces
import jp.chikuwachat.android.ui.AttendanceRules
import jp.chikuwachat.android.widget.AttendanceWidgetRules
import jp.chikuwachat.android.widget.AttendanceWidgetSnapshot
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.boolean
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * M240 (docs/PRESENCE.md §12): rooms on several campuses — every case of apps/shared/attendance-places.json (the per-place
 * counts P2–P4 and my button order P5, the same cases as the server's, the web's and iOS's tests) through the pure rules,
 * the app's board rules and the home-screen widget's snapshot; then the texts and the older server's JSON.
 */
class AttendancePlacesTest {
    private val cases = run {
        val file = File("../../shared/attendance-places.json")
        check(file.isFile) { "apps/shared/attendance-places.json not found from ${File("").absolutePath}" }
        Codec.snake.parseToJsonElement(file.readText()).jsonObject.getValue("cases").jsonArray.map { it.jsonObject }
    }

    /** The file's owners: "me" = my own state, "other" = someone else's. */
    private val me = "me"

    private fun JsonObject.str(key: String): String? = this[key]?.takeIf { it !is JsonNull }?.jsonPrimitive?.content

    private fun states(case: JsonObject) = case.getValue("states").jsonArray.map { it.jsonObject }.map {
        val id = it.str("id")!!
        AttendanceStateOut(
            id = id, ownerId = it.str("owner_id"), label = id, kind = it.str("kind")!!, place = it.str("place"),
            position = it.getValue("position").jsonPrimitive.int, archived = it.getValue("archived").jsonPrimitive.boolean,
        )
    }

    private fun entries(case: JsonObject) = case.getValue("entries").jsonArray.map {
        val (user, state) = it.jsonArray.map { part -> part.jsonPrimitive.content }
        AttendanceEntryOut(userId = user, stateId = state, since = "2026-12-06T00:00:00Z")
    }

    private fun expectedPlaces(case: JsonObject): List<Pair<String, Int>>? =
        (case.getValue("expect").jsonObject.getValue("places") as? JsonArray)?.map {
            val pair = it.jsonArray
            pair[0].jsonPrimitive.content to pair[1].jsonPrimitive.int
        }

    private fun expectedTotal(case: JsonObject) = case.getValue("expect").jsonObject.getValue("total").jsonPrimitive.int

    private fun expectedButtons(case: JsonObject) = case.getValue("expect").jsonObject.getValue("buttons").jsonArray.map { it.jsonPrimitive.content }

    private fun board(case: JsonObject) =
        AttendanceBoardOut(enabled = true, states = states(case), entries = entries(case), homePlace = case.str("home_place"))

    private fun person(id: String) = UserPublic(id, id, id, "member", null, "2026-12-01T00:00:00Z", "2026-12-01T00:00:00Z")

    @Test fun theSharedFileHasCases() {
        assertTrue(cases.size >= 7)
    }

    @Test fun pureRulesMatchEverySharedCase() {
        cases.forEach { case ->
            val name = case.str("name")
            val counts = AttendancePlaces.counts(states(case), entries(case))
            assertEquals("$name: places", expectedPlaces(case), counts.places)
            assertEquals("$name: total", expectedTotal(case), counts.total)
            assertEquals("$name: buttons", expectedButtons(case), AttendancePlaces.buttons(states(case), case.str("home_place"), me).map { it.id })
            // P2 alone: the breakdown's places, or none.
            assertEquals("$name: P2", expectedPlaces(case)?.map { it.first }, AttendancePlaces.places(states(case)))
        }
    }

    @Test fun theBoardAndTheButtonsFollowEverySharedCase() {
        cases.forEach { case ->
            val name = case.str("name")
            val b = board(case)
            val people = b.entries.map { person(it.userId) } + person(me)
            val counts = AttendanceRules.placeCounts(b, people)
            assertEquals("$name: places", expectedPlaces(case), counts.places)
            assertEquals("$name: total", expectedTotal(case), counts.total)
            assertEquals("$name: total", expectedTotal(case), AttendanceRules.inRoomCount(b, people))
            // My state buttons on the page and the quick switch's sheet (AttendanceRules.choices) and the widget's.
            assertEquals("$name: buttons", expectedButtons(case), AttendanceRules.myChoices(b, me).map { it.id })
            assertEquals("$name: choices", expectedButtons(case), AttendanceRules.choices(b, me).map { it.state.id })
        }
    }

    @Test fun theWidgetFollowsEverySharedCase() {
        cases.forEach { case ->
            val name = case.str("name")
            val b = board(case)
            // I have no row in the cases: everyone counted is someone else.
            val snapshot = AttendanceWidgetRules.snapshot("https://lab.example.com", "Lab", me, b, users = null, now = 1L)
            assertEquals("$name: buttons", expectedButtons(case), snapshot.states.map { it.id })
            assertEquals("$name: places", expectedPlaces(case), snapshot.counts.places)
            assertEquals("$name: total", expectedTotal(case), snapshot.counts.total)
            // Written and read back by the widget.
            assertEquals("$name: round trip", snapshot.counts, AttendanceWidgetRules.decode(AttendanceWidgetRules.encode(snapshot))!!.counts)
        }
    }

    // --- the people the app leaves out, and me on the widget ------------------------------------------------

    private val twoRooms = listOf(
        AttendanceStateOut(id = "hitachi", label = "在室（日立）", kind = "in_room", place = "日立", position = 0),
        AttendanceStateOut(id = "mito", label = "在室（水戸）", kind = "in_room", place = "水戸", position = 1),
        AttendanceStateOut(id = "home", label = "帰宅", kind = "gone", position = 2),
    )

    private fun entry(user: String, state: String) = AttendanceEntryOut(userId = user, stateId = state, since = "2026-12-06T00:00:00Z")

    @Test fun theBoardCountsOnlyItsPeople() {
        val b = AttendanceBoardOut(true, twoRooms, listOf(entry("a", "hitachi"), entry("guest", "hitachi"), entry("b", "mito")))
        val people = listOf(person("a"), person("b"), UserPublic("guest", "guest", "Guest", "guest", null, "2026-12-01T00:00:00Z", "2026-12-01T00:00:00Z"))
        val counts = AttendanceRules.placeCounts(b, people)
        assertEquals(2, counts.total)
        assertEquals(listOf("日立" to 1, "水戸" to 1), counts.places)
    }

    @Test fun theWidgetCountsMeInMyShownPlace() {
        val b = AttendanceBoardOut(true, twoRooms, listOf(entry("me", "mito"), entry("a", "hitachi")), homePlace = "水戸")
        val snapshot = AttendanceWidgetRules.snapshot("https://lab.example.com", "Lab", "me", b, listOf(person("me"), person("a")), 1L)
        assertEquals(listOf("日立" to 1, "水戸" to 1), snapshot.counts.places)
        assertEquals(listOf("mito", "home", "hitachi"), snapshot.states.map { it.id })
        // A press of 帰宅 is drawn at once: I leave 水戸's count.
        val pressed = AttendanceWidgetRules.pressed(snapshot, "home", 2L)!!
        assertEquals(listOf("日立" to 1, "水戸" to 0), pressed.counts.places)
        assertEquals(1, pressed.counts.total)
        // The compact toggle goes to my usual room's in_room state first.
        assertEquals("mito", AttendanceWidgetRules.toggle(pressed)?.state?.id)
    }

    @Test fun aSnapshotFromBeforeM240HasNoBreakdown() {
        val old = AttendanceWidgetRules.decode(
            """{"serverUrl":"https://lab.example.com","workspaceName":"W","meId":"me","enabled":true,"inRoomOthers":2,""" +
                """"states":[{"id":"room","label":"在室","kind":"in_room"}],"myState":{"id":"room","label":"在室","kind":"in_room"}}""",
        )!!
        assertNull(old.counts.places)
        assertEquals(3, old.counts.total)
        assertEquals("在室 3 人", AttendanceWidgetRules.countText(old, roomDp = 10f))
    }

    // --- the texts (P4) ---------------------------------------------------------------------------------

    @Test fun theCountTexts() {
        assertEquals("在室 15 人（日立 12・水戸 3）", AttendanceRules.inRoomText(AttendancePlaces.Counts(15, listOf("日立" to 12, "水戸" to 3))))
        assertEquals("在室 0 人（日立 0・水戸 0）", AttendanceRules.inRoomText(AttendancePlaces.Counts(0, listOf("日立" to 0, "水戸" to 0))))
        assertEquals("在室 2 人", AttendanceRules.inRoomText(AttendancePlaces.Counts(2, null)))
        // The other languages' resources have the same pieces (the English and Chinese forms of P4).
        mapOf("values-en" to "%1\$d in the room (%2\$s)", "values-b+zh+Hans" to "在室 %1\$d 人（%2\$s）").forEach { (dir, format) ->
            val strings = XmlStrings.load(dir).strings
            assertEquals(dir, format, strings["attendance_in_room_places"])
            assertEquals(dir, "%1\$s %2\$d", strings["attendance_place_count"])
        }
        assertEquals(" · ", XmlStrings.load("values-en").strings["attendance_places_separator"])
    }

    @Test fun theWidgetShowsTheBreakdownWhenItFits() {
        val b = AttendanceBoardOut(true, twoRooms, listOf(entry("a", "hitachi"), entry("b", "hitachi"), entry("c", "mito")))
        val snapshot = AttendanceWidgetRules.snapshot("https://lab.example.com", "Lab", "me", b, null, 1L)
        val full = "在室 3 人（日立 2・水戸 1）"
        assertEquals(full, AttendanceWidgetRules.countText(snapshot)) // TalkBack: always whole
        val width = AttendanceWidgetRules.textWidthDp(full, 12f)
        assertEquals(full, AttendanceWidgetRules.countText(snapshot, roomDp = width, sp = 12f))
        assertEquals("在室 3 人", AttendanceWidgetRules.countText(snapshot, roomDp = width - 1f, sp = 12f))
        // With my note before it on the same line, the note's width counts too.
        assertEquals("在室 3 人", AttendanceWidgetRules.countText(snapshot, roomDp = width, sp = 12f, lead = "15 時まで"))
        // A larger font needs more room.
        assertEquals("在室 3 人", AttendanceWidgetRules.countText(snapshot, roomDp = width, sp = 14f))
    }

    // --- the server's JSON ----------------------------------------------------------------------------

    @Test fun decodesPlacesAndTheUsualRoomAndAnOlderServer() {
        val json = """{"enabled":true,"can_personalize":false,"home_place":"日立",
            "states":[{"id":"s1","owner_id":null,"label":"在室（日立）","icon":"in_room","emoji":null,"color":"green","kind":"in_room","place":"日立","position":0,"archived":false}],
            "entries":[]}"""
        val decoded = Codec.snake.decodeFromString(AttendanceBoardOut.serializer(), json)
        assertEquals("日立", decoded.homePlace)
        assertEquals("日立", decoded.states.single().place)
        // A server before M240 sends neither.
        val older = Codec.snake.decodeFromString(
            AttendanceBoardOut.serializer(),
            """{"enabled":true,"states":[{"id":"s1","label":"在室","color":"green","kind":"in_room","position":0,"archived":false}],"entries":[]}""",
        )
        assertNull(older.homePlace)
        assertNull(older.states.single().place)
        assertEquals("水戸", Codec.snake.decodeFromString(AttendanceHomePlaceOut.serializer(), """{"home_place":"水戸"}""").homePlace)
        assertNull(Codec.snake.decodeFromString(AttendanceHomePlaceOut.serializer(), """{"home_place":null}""").homePlace)
    }

    @Test fun theUsualRoomShownIsOneOfThePlaces() {
        assertEquals("日立", AttendancePlaces.homePlaceShown(twoRooms, "日立"))
        assertNull(AttendancePlaces.homePlaceShown(twoRooms, "東海"))
        assertNull(AttendancePlaces.homePlaceShown(twoRooms, null))
        assertNull(AttendancePlaces.homePlaceShown(twoRooms.take(1), "日立")) // one place: no breakdown, no picker
    }
}
