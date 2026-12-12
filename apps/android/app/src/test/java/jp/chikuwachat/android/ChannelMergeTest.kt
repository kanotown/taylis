package jp.chikuwachat.android

import jp.chikuwachat.android.api.ChannelOut
import jp.chikuwachat.android.api.Codec
import jp.chikuwachat.android.api.MembershipOut
import jp.chikuwachat.android.api.MessageOut
import jp.chikuwachat.android.api.SystemEventOut
import jp.chikuwachat.android.api.UserPublic
import jp.chikuwachat.android.sync.ChannelState
import jp.chikuwachat.android.sync.MessageState
import jp.chikuwachat.android.sync.Store
import jp.chikuwachat.android.ui.MergedChannel
import jp.chikuwachat.android.ui.SystemMessages
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * M245 (docs/MEMBERSHIP.md §7.3): merged channels on Android — the notice in place of the archived line with 「#A を開く」,
 * and the two merge lines in today's names, as the desktop's `MergedNotice` and `systemMessageText`
 * (apps/desktop/tests/channelMerge.test.tsx). Merging itself is the desktop / web's (administrators).
 */
class ChannelMergeTest {
    private fun channel(
        id: String, type: String = "public", archived: Boolean = false, mergedIntoId: String? = null, member: Boolean = true,
    ) = ChannelOut(
        id = id, type = type, name = id, archived = archived, lastSeq = 0, createdAt = "", updatedAt = "",
        membership = if (member) MembershipOut("member", "") else null, mergedIntoId = mergedIntoId,
    )

    private fun state(channel: ChannelOut) = ChannelState(channel, isMember = channel.membership != null)

    // --- the model --------------------------------------------------------------------------------

    @Test fun decodesMergedIntoIdWithAndWithoutTheKeyAndKeepsIt() {
        val json = """{"id":"old","type":"public","name":"old","archived":true,"last_seq":3,"created_at":"","updated_at":""}"""
        assertNull(Codec.snake.decodeFromString(ChannelOut.serializer(), json).mergedIntoId) // a server before M245
        assertNull(Codec.snake.decodeFromString(ChannelOut.serializer(), json.dropLast(1) + ",\"merged_into_id\":null}").mergedIntoId)
        val merged = Codec.snake.decodeFromString(ChannelOut.serializer(), json.dropLast(1) + ",\"merged_into_id\":\"main\"}")
        assertEquals("main", merged.mergedIntoId)
        // The local row (the channel's JSON) keeps it; one persisted before M245 reads as null.
        val persisted = Codec.plain.encodeToString(ChannelState.serializer(), ChannelState(merged, isMember = true))
        assertEquals("main", Codec.plain.decodeFromString(ChannelState.serializer(), persisted).channel.mergedIntoId)
        val before = persisted.replace(",\"mergedIntoId\":\"main\"", "")
        assertFalse(before, before.contains("mergedIntoId"))
        assertNull(Codec.plain.decodeFromString(ChannelState.serializer(), before).channel.mergedIntoId)
    }

    @Test fun theStoreTakesItFromEachAnswerAndUnarchivingClearsIt() {
        val store = Store()
        val live = channel("old", member = true)
        store.upsertChannel(live, isMember = true)
        // The merge: channel.updated (archived, merged_into_id), then channel.archived (the engine copies archived = true).
        store.upsertChannel(live.copy(archived = true, mergedIntoId = "main", membership = null))
        store.updateChannel("old") { it.copy(channel = it.channel.copy(archived = true)) }
        assertEquals("main", store.channel("old")!!.channel.mergedIntoId)
        assertTrue(store.channel("old")!!.isMember)
        // Unarchived: channel.updated says null, which is taken (not kept from before).
        store.upsertChannel(live.copy(archived = false, mergedIntoId = null, membership = null))
        assertNull(store.channel("old")!!.channel.mergedIntoId)
    }

    @Test fun decodesTheEventsChannelIdsAndKeepsThemInTheLocalRow() {
        val json = """{"id":"m","channel_id":"main","sender_id":"a","seq":4,"updated_seq":4,"type":"system","body":"Alice が #old を統合しました",
            |"system_event":{"kind":"channels_merged","actor_id":"a","user_ids":["b"],"channel_ids":["old"]},"created_at":"2026-12-13T00:00:00Z","deleted":false}""".trimMargin()
        val message = Codec.snake.decodeFromString(MessageOut.serializer(), json)
        assertEquals(SystemEventOut("channels_merged", "a", listOf("b"), listOf("old")), message.systemEvent)
        val row = MessageState.from(message)
        val restored = Codec.plain.decodeFromString(MessageState.serializer(), Codec.plain.encodeToString(MessageState.serializer(), row))
        assertEquals(listOf("old"), restored.systemEvent?.channelIds)
        // The older kinds (and a server before M245) send no channel_ids, or null.
        val joined = """{"kind":"member_joined","actor_id":"a","user_ids":["a"]}"""
        assertNull(Codec.snake.decodeFromString(SystemEventOut.serializer(), joined).channelIds)
        assertNull(Codec.snake.decodeFromString(SystemEventOut.serializer(), joined.dropLast(1) + ",\"channel_ids\":null}").channelIds)
        // A row persisted before M245 decodes without them.
        val old = Codec.plain.decodeFromString(SystemEventOut.serializer(), """{"kind":"member_joined","actorId":"a","userIds":["a"]}""")
        assertNull(old.channelIds)
    }

    // --- the notice in place of the archived line -------------------------------------------------

    @Test fun onlyAMergedArchivedChannelHasTheNotice() {
        val targets = mapOf("main" to state(channel("main")))
        assertNull(MergedChannel.notice(channel("c"), targets::get, guest = false))
        assertNull(MergedChannel.notice(channel("c", archived = true), targets::get, guest = false)) // the plain archived line
        // Not archived (unarchiving clears the id; an inconsistent row never shows it either).
        assertNull(MergedChannel.notice(channel("c", mergedIntoId = "main"), targets::get, guest = false))
    }

    @Test fun namesTheChannelAndOffersItWhenIMayOpenIt() {
        val merged = channel("old", archived = true, mergedIntoId = "main")
        // A member of the target: its name and the button.
        val mine = MergedChannel.notice(merged, mapOf("main" to state(channel("main")))::get, guest = false)!!
        assertEquals(MergedChannel.Notice("main", "main"), mine)
        assertEquals("このチャンネルは #main に統合されました（過去のメッセージは読めます）", mine.text)
        assertEquals("#main を開く", mine.openLabel)
        // A public channel I am not in: opened to be read first, but not by a guest (no preview).
        val public = mapOf("main" to state(channel("main", member = false)))
        assertEquals("main", MergedChannel.notice(merged, public::get, guest = false)!!.openId)
        val guests = MergedChannel.notice(merged, public::get, guest = true)!!
        assertEquals(MergedChannel.Notice("main", null), guests)
        assertEquals("このチャンネルは #main に統合されました（過去のメッセージは読めます）", guests.text)
        assertNull(guests.openLabel)
        // A private channel I am not in, or a target archived since: the name, no button.
        assertNull(MergedChannel.notice(merged, mapOf("main" to state(channel("main", type = "private", member = false)))::get, guest = false)!!.openId)
        assertNull(MergedChannel.notice(merged, mapOf("main" to state(channel("main", archived = true)))::get, guest = false)!!.openId)
    }

    @Test fun anUnknownTargetSaysAnotherChannelWithoutAButton() {
        val merged = channel("old", archived = true, mergedIntoId = "gone")
        val notice = MergedChannel.notice(merged, { null }, guest = false)!!
        assertEquals(MergedChannel.Notice(null, null), notice)
        assertEquals("このチャンネルは別のチャンネルに統合されました（過去のメッセージは読めます）", notice.text)
        assertNull(notice.openLabel)
    }

    @Test fun theStoresChannelsDecide() {
        val store = Store()
        store.upsertChannel(channel("main"), isMember = true)
        val merged = channel("old", archived = true, mergedIntoId = "main")
        store.upsertChannel(merged, isMember = true)
        assertEquals(MergedChannel.Notice("main", "main"), MergedChannel.notice(store.channel("old")!!.channel, store::channel, guest = false))
    }

    // --- the two lines ----------------------------------------------------------------------------

    private val names = mapOf("a" to "Alice", "b" to "Bob", "c" to "Carol")
    private val channels = mapOf("main" to "main", "x" to "x", "y" to "y")

    private fun line(kind: String, users: List<String>, channelIds: List<String>?, body: String = "body") =
        SystemMessages.text(body, SystemEventOut(kind, "a", users, channelIds), { names[it] }, { channels[it] })

    @Test fun writesTheMergeLinesWithTodaysNames() {
        assertEquals("Alice が #x、#y を統合しました（Bob、Carol が加わりました）", line("channels_merged", listOf("b", "c"), listOf("x", "y")))
        assertEquals("Alice が #x を統合しました", line("channels_merged", emptyList(), listOf("x"))) // nobody new joined
        assertEquals("Alice がこのチャンネルを #main に統合しました", line("channel_merged_into", emptyList(), listOf("main")))
    }

    @Test fun fallsBackToTheServersBody() {
        // A channel or a person this device does not know, or an event naming no channel.
        assertEquals("body", line("channels_merged", listOf("b"), listOf("x", "unknown")))
        assertEquals("body", line("channels_merged", listOf("zz"), listOf("x")))
        assertEquals("body", line("channel_merged_into", emptyList(), listOf("unknown")))
        assertEquals("body", line("channel_merged_into", emptyList(), null))
        assertEquals("body", line("channels_merged", emptyList(), emptyList()))
        // Without the channels' names (the old three-argument call) the merge lines keep the body.
        assertEquals("body", SystemMessages.text("body", SystemEventOut("channel_merged_into", "a", emptyList(), listOf("main")), { names[it] }))
    }

    @Test fun usesTheStoresNamesAndFollowsARename() {
        val store = Store()
        store.upsertUser(UserPublic(id = "a", username = "a", displayName = "Alice", role = "admin", createdAt = "", updatedAt = ""))
        store.upsertUser(UserPublic(id = "b", username = "b", displayName = "Bob", role = "guest", createdAt = "", updatedAt = ""))
        store.upsertChannel(channel("old", archived = true, mergedIntoId = "main", member = false))
        store.upsertChannel(channel("main"), isMember = true)
        val into = MessageState.from(systemRow("m1", "old", SystemEventOut("channel_merged_into", "a", emptyList(), listOf("main")), "Alice がこのチャンネルを #main に統合しました"))
        val merged = MessageState.from(systemRow("m2", "main", SystemEventOut("channels_merged", "a", listOf("b"), listOf("old")), "old body"))
        assertEquals("Alice がこのチャンネルを #main に統合しました", SystemMessages.text(into, store))
        assertEquals("Alice が #old を統合しました（Bob が加わりました）", SystemMessages.text(merged, store))
        store.upsertChannel(channel("main").copy(name = "lab"))
        assertEquals("Alice がこのチャンネルを #lab に統合しました", SystemMessages.text(into, store))
    }

    @Test fun theTranslationsKeepTheirSpacing() {
        // English's " (… joined)" follows the line, so its leading space must survive aapt (a quoted value).
        assertEquals(" (%1\$s joined)", XmlStrings.load("values-en").strings["system_messages_merged_joined"])
        assertEquals("（%1\$s が加わりました）", XmlStrings.load("values").strings["system_messages_merged_joined"])
        assertEquals("（%1\$s 已加入）", XmlStrings.load("values-b+zh+Hans").strings["system_messages_merged_joined"])
        assertEquals("Open #%1\$s", XmlStrings.load("values-en").strings["channel_pane_open_merged"])
    }

    private fun systemRow(id: String, channelId: String, event: SystemEventOut, body: String) = MessageOut(
        id = id, channelId = channelId, senderId = event.actorId, seq = 1, updatedSeq = 1, type = "system", body = body,
        systemEvent = event, createdAt = "2026-12-13T00:00:00Z", deleted = false,
    )
}
