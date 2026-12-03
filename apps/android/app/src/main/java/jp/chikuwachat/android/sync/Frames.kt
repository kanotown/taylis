package jp.chikuwachat.android.sync

import jp.chikuwachat.android.api.Codec
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put

/** WebSocket frames (SYNC_PROTOCOL.md §5.2). Payload keys are kept as sent (snake_case). */
data class EventFrame(val id: Long, val event: String, val ts: String, val channelId: String?, val seq: Int?, val data: JsonObject)

sealed class ServerFrame {
    data class Hello(val sessionId: String, val heartbeatIntervalSec: Int) : ServerFrame()
    object Pong : ServerFrame()
    data class Error(val code: String, val message: String) : ServerFrame()
    data class Event(val frame: EventFrame) : ServerFrame()
    /** Volatile (M11b): shown for a few seconds, never stored. */
    data class Typing(val channelId: String, val parentId: String?, val userId: String) : ServerFrame()
    data class Presence(val userId: String, val status: String) : ServerFrame()
    /** M73 (CANVAS.md §18.2): someone else edits a canvas (or stopped). Volatile: dropped 45 s after the last refresh. */
    data class CanvasPresence(
        val canvasId: String, val channelId: String?, val userId: String, val editing: Boolean, val section: String?,
        /** CANVAS.md §25: where their caret is in the stored body (null: not said, or not editing). */
        val caret: CanvasCaret? = null,
    ) : ServerFrame()
    /** M157 (WIKI.md §33.3): someone else on a Docs page (`state` null: left). Volatile: dropped 45 s after the last refresh. */
    data class WikiPresence(val pageId: String, val userId: String, val state: WikiPresenceState?) : ServerFrame()

    companion object {
        fun parse(text: String): ServerFrame? {
            val obj = runCatching { Codec.plain.parseToJsonElement(text).jsonObject }.getOrNull() ?: return null
            return when (obj["type"]?.jsonPrimitive?.contentOrNull) {
                "hello" -> Hello(obj["session_id"]?.jsonPrimitive?.contentOrNull ?: "", obj["heartbeat_interval_sec"]?.jsonPrimitive?.intOrNull ?: 30)
                "pong" -> Pong
                "error" -> Error(obj["code"]?.jsonPrimitive?.contentOrNull ?: "error", obj["message"]?.jsonPrimitive?.contentOrNull ?: "")
                "event" -> Event(
                    EventFrame(
                        id = obj["id"]?.jsonPrimitive?.contentOrNull?.toLongOrNull() ?: 0L,
                        event = obj["event"]?.jsonPrimitive?.contentOrNull ?: "",
                        ts = obj["ts"]?.jsonPrimitive?.contentOrNull ?: "",
                        channelId = obj["channel_id"]?.let { if (it is JsonPrimitive) it.contentOrNull else null },
                        seq = obj["seq"]?.let { if (it is JsonPrimitive) it.intOrNull else null },
                        data = obj["data"]?.jsonObject ?: JsonObject(emptyMap()),
                    ),
                )
                "typing" -> Typing(obj.str("channel_id") ?: return null, obj.str("parent_id"), obj.str("user_id") ?: return null)
                "presence" -> Presence(obj.str("user_id") ?: return null, obj.str("status") ?: return null)
                // Lenient: no `editing` reads as a stop (the safe side: an indicator that goes rather than one that stays).
                "canvas_presence" -> CanvasPresence(
                    obj.str("canvas_id") ?: return null, obj.str("channel_id"), obj.str("user_id") ?: return null,
                    obj.bool("editing") ?: false, obj.str("section")?.takeIf { it.isNotBlank() },
                    caret = (obj["caret"] as? JsonObject)?.let { at ->
                        val line = at.int("line")
                        val column = at.int("column")
                        if (line != null && column != null && line >= 0 && column >= 0) CanvasCaret(line, column) else null
                    }.takeIf { obj.bool("editing") == true },
                )
                // M157: an unknown state is no frame (a later server's words are not read as a leave or a stay).
                "wiki_presence" -> WikiPresence(
                    obj.str("page_id") ?: return null, obj.str("user_id") ?: return null,
                    PagePeople.parseState(obj.str("state")).getOrElse { return null },
                )
                else -> null
            }
        }
    }
}

object ClientFrame {
    fun auth(token: String): String = Codec.plain.encodeToString(JsonObject.serializer(), buildJsonObject { put("type", "auth"); put("token", token) })
    fun ping(active: Boolean): String = Codec.plain.encodeToString(JsonObject.serializer(), buildJsonObject { put("type", "ping"); put("active", active) })
    fun typing(channelId: String, parentId: String?): String = Codec.plain.encodeToString(
        JsonObject.serializer(),
        buildJsonObject { put("type", "typing"); put("channel_id", channelId); if (parentId != null) put("parent_id", parentId) },
    )

    /**
     * M73: `{type: "canvas_presence", canvas_id, editing, section}` (section null when none, or on a stop). CANVAS.md §25:
     * with `caret: {line, column}` while editing when the editor knows it (left out otherwise).
     */
    fun canvasPresence(frame: CanvasPresenceOut): String = Codec.plain.encodeToString(
        JsonObject.serializer(),
        buildJsonObject {
            put("type", "canvas_presence"); put("canvas_id", frame.canvasId); put("editing", frame.editing)
            put("section", frame.section?.let { JsonPrimitive(it) } ?: JsonNull)
            val caret = frame.caret
            if (frame.editing && caret != null) put("caret", buildJsonObject { put("line", caret.line); put("column", caret.column) })
        },
    )
}

/** M157 (WIKI.md §33.3): `{type: "wiki_presence", page_id, state: "viewing" | "editing" | "left"}`. */
fun ClientFrame.wikiPresence(frame: WikiPresenceOut): String = Codec.plain.encodeToString(
    JsonObject.serializer(),
    buildJsonObject { put("type", "wiki_presence"); put("page_id", frame.pageId); put("state", frame.stateKey) },
)

const val CLOSE_RECONNECT = 4000
const val CLOSE_AUTH_FAILED = 4001
const val CLOSE_SESSION_REVOKED = 4003

internal fun JsonObject.str(key: String): String? = this[key]?.let { if (it is JsonPrimitive) it.contentOrNull else null }
internal fun JsonObject.int(key: String): Int? = this[key]?.let { if (it is JsonPrimitive) it.intOrNull else null }
internal fun JsonObject.bool(key: String): Boolean? = this[key]?.let { if (it is JsonPrimitive) it.booleanOrNull else null }
