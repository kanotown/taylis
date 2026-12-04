package jp.chikuwachat.android

import jp.chikuwachat.android.api.Codec
import jp.chikuwachat.android.api.ReminderOut
import jp.chikuwachat.android.platform.PushMessage
import jp.chikuwachat.android.sync.EngineOptions
import jp.chikuwachat.android.sync.Store
import jp.chikuwachat.android.sync.SyncEngine
import jp.chikuwachat.android.ui.CanvasTasks
import jp.chikuwachat.android.ui.ReminderRows
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.yield
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * M233 (docs/WIKI.md §34.24): reminders about a date mention on a page — `ReminderOut` with no message or conversation
 * (`GET /reminders?include=page`), `wiki.reminder.updated`, the list's and the notice's words — and a checklist item's
 * date chip as plain text in the task made from it.
 */
class PageRemindersTest {
    private val pageJson = """
        {"id": "0199a1b2-0000-7000-8000-000000000001", "message_id": null, "channel_id": null, "note": "提出",
         "preview": "締切は 2026-12-04 です", "remind_at": "2026-12-04T00:00:00Z", "status": "pending", "fired_at": null,
         "created_at": "2026-12-03T01:00:00Z", "kind": "personal", "page_id": "0199a1b2-0000-7000-8000-0000000000aa",
         "page_title": "研究計画", "mention": "2026-12-04", "mention_state": "orphaned"}
    """.trimIndent()

    @Test
    fun aPageReminderDecodesWithoutAMessage() {
        val row = Codec.snake.decodeFromString(ReminderOut.serializer(), pageJson)
        assertNull(row.messageId)
        assertNull(row.channelId)
        assertEquals("0199a1b2-0000-7000-8000-0000000000aa", row.pageId)
        assertEquals("研究計画", row.pageTitle)
        assertEquals("2026-12-04", row.mention)
        assertTrue(row.isPage)
        assertTrue(row.isOrphaned)
        // A message's reminder from a server before M233 (no page fields) reads as before.
        val message = Codec.snake.decodeFromString(
            ReminderOut.serializer(),
            """{"id": "r1", "message_id": "m1", "channel_id": "c1", "note": null, "preview": "hi", "remind_at": "2026-12-04T00:00:00Z",
               "status": "fired", "fired_at": "2026-12-04T00:00:00Z", "created_at": "2026-12-03T00:00:00Z"}""",
        )
        assertEquals("m1", message.messageId)
        assertFalse(message.isPage)
        assertFalse(message.isOrphaned)
        assertEquals("personal", message.kind)
    }

    @Test
    fun theNoticeNamesThePage() {
        val row = Codec.snake.decodeFromString(ReminderOut.serializer(), pageJson)
        // As the server's push (push.reminder.page): 「題名」：the page's line.
        assertEquals("「研究計画」：締切は 2026-12-04 です", ReminderRows.line(row))
        // No title (I can no longer read the page) and no line: 「無題」 and the date's plain text.
        assertEquals("「無題」：2026-12-04 15:00", ReminderRows.line(row.copy(pageTitle = null, preview = "", mention = "2026-12-04T15:00+09:00")))
        // A message's reminder keeps its preview.
        assertEquals("hi", ReminderRows.line(row.copy(pageId = null, messageId = "m1", channelId = "c1", preview = "hi")))
    }

    @Test
    fun wikiReminderUpdatedIsAppliedAndNudgesOnce() = runBlocking {
        val server = FakeServer()
        val alice = server.addUser("alice")
        server.createChannel("general", alice.id)
        val store = Store()
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Unconfined)
        val engine = SyncEngine(server.api(alice.id), server.connector(alice.id), "ws://fake", store, { "t" }, scope, EngineOptions(sleep = {}))
        val nudges = ArrayList<String>()
        engine.onReminder = { nudges += it.id }
        engine.start(); settle(engine)
        val pending = Codec.snake.decodeFromString(ReminderOut.serializer(), pageJson).copy(mentionState = "ok")
        server.emitPageReminder(alice.id, pending); settle(engine)
        assertEquals(listOf(pending.id), store.listReminders().map { it.id })
        assertTrue(nudges.isEmpty())
        val fired = pending.copy(status = "fired", firedAt = "2026-12-04T00:00:00Z")
        server.emitPageReminder(alice.id, fired); server.emitPageReminder(alice.id, fired); settle(engine) // replayed event
        assertEquals(listOf(pending.id), nudges)
        assertEquals(1, store.firedReminderCount())
        assertEquals("0199a1b2-0000-7000-8000-0000000000aa", store.listReminders().single().pageId)
        server.emitPageReminder(alice.id, fired.copy(status = "done")); settle(engine)
        assertTrue(store.listReminders().isEmpty())
        engine.stop(); scope.cancel()
    }

    /** A fired page reminder's push is kind page with its page and no conversation (server planner.handle_page_reminder). */
    @Test
    fun aPageReminderPushIsShownAndOpensThePage() {
        val push = PushMessage.parse(
            mapOf(
                "kind" to "page", "page_id" to "0199a1b2-0000-7000-8000-0000000000aa", "title" to "リマインダー",
                "body" to "「研究計画」：締切は 2026-12-04 です", "collapse_key" to "reminder:r1", "workspace_id" to "w1",
            ),
        )!!
        assertNull(push.channelId)
        assertTrue(push.isPage)
        assertTrue(push.shown)
        assertEquals("reminder:r1", push.notificationKey)
    }

    @Test
    fun aChecklistItemsDateIsPlainTextInItsTask() {
        val body = "- [ ] 提出 <@date:2026-12-04T15:00+09:00> `<@date:2026-12-05>`"
        val init = CanvasTasks.taskInit("canvas", body, 0, null, emptyMap(), emptyMap(), isAdmin = false)!!
        assertEquals("提出 2026-12-04 15:00 <@date:2026-12-05>", init.title)
        assertEquals("提出 2026-12-04 15:00 <@date:2026-12-05>", init.sourceCanvasExcerpt)
    }

    private suspend fun settle(engine: SyncEngine) { repeat(20) { engine.idle(); yield() } }
}
