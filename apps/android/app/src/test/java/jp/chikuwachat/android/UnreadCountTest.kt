package jp.chikuwachat.android

import jp.chikuwachat.android.api.MessageOut
import jp.chikuwachat.android.api.SystemEventOut
import jp.chikuwachat.android.sync.MessageState
import jp.chikuwachat.android.sync.ReadGate
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.boolean
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/**
 * SYNC_PROTOCOL.md §10.1 12. (M246): which row counts as unread, by the rules shared with the server and the other
 * clients (apps/shared/unread-count-rules.json): a "user" row from someone else, or someone else's line that added me.
 */
class UnreadCountTest {
    /** The file the other clients test against: from the module (apps/android/app), ../../shared. */
    private val rules: JsonObject by lazy {
        val file = File("../../shared/unread-count-rules.json")
        check(file.isFile) { "apps/shared/unread-count-rules.json not found from ${File("").absolutePath}" }
        Json.parseToJsonElement(file.readText()).jsonObject
    }

    private fun JsonObject.str(key: String): String? = this[key]?.let { if (it is JsonNull) null else it.jsonPrimitive.content }
    private fun JsonObject.strings(key: String): List<String>? =
        (this[key] as? kotlinx.serialization.json.JsonArray)?.map { it.jsonPrimitive.content }

    @Test fun theSharedCases() {
        val me = rules.str("me")
        val cases = rules["cases"]!!.jsonArray.map { it.jsonObject }
        assertTrue(cases.isNotEmpty())
        for (case in cases) {
            val name = case.str("name")!!
            val m = case["message"]!!.jsonObject
            val event = (m["system_event"] as? JsonObject)?.let {
                SystemEventOut(kind = it.str("kind")!!, actorId = it.str("actor_id")!!, userIds = it.strings("user_ids").orEmpty(), channelIds = it.strings("channel_ids"))
            }
            val deleted = m["deleted"]!!.jsonPrimitive.boolean
            val message = MessageOut(
                id = "m", channelId = "c", senderId = m.str("sender_id")!!, seq = 5, updatedSeq = 5,
                parentId = m.str("parent_id"), alsoInChannel = m["also_in_channel"]!!.jsonPrimitive.boolean, type = m.str("type")!!,
                body = "", createdAt = "2026-12-16T00:00:00Z", deleted = deleted, systemEvent = event,
            )
            val expect = case["expect"]!!.jsonPrimitive.boolean
            assertEquals(name, expect, ReadGate.countsAsUnread(MessageState.from(message), me))
            if (!deleted) {
                assertEquals(name, expect, ReadGate.countableRow(message.senderId, message.type, message.parentId, message.alsoInChannel, message.systemEvent, me))
            }
        }
    }
}
