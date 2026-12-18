package jp.chikuwachat.android

import jp.chikuwachat.android.api.AiTaskOut
import jp.chikuwachat.android.api.AiTaskRunOut
import jp.chikuwachat.android.api.Codec
import jp.chikuwachat.android.ui.AiTaskDatabaseLine
import jp.chikuwachat.android.ui.AiTasks
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** M248 (docs/AI.md §15.15): a scheduled task's database on phones — decoding and the row's line; M250 (§15.16): only to it. */
class AiTaskDatabaseTest {
    private fun task(
        databaseId: String? = "d1",
        title: String? = "論文リスト",
        state: String? = null,
        added: Int? = null,
        merged: Int? = null,
        error: String? = null,
    ) = AiTaskOut(
        id = "t1", name = "論文ピックアップ", databaseId = databaseId, databaseTitle = title,
        lastDatabaseState = state, lastDatabaseAdded = added, lastDatabaseMerged = merged, lastDatabaseError = error,
    )

    @Test fun decodesTheNewFieldsAndTheirAbsence() {
        val json = """{"id":"t1","name":"論文","schedule":{"kind":"daily","time":"09:00"},"next_run_at":"2026-12-18T00:00:00Z",
            "database_id":"0b6f3c1e-1111-2222-3333-444455556666","database_title":"論文リスト","last_database_state":"done",
            "last_database_added":3,"last_database_merged":1,"last_database_error":null}"""
        val full = Codec.snake.decodeFromString(AiTaskOut.serializer(), json)
        assertEquals("0b6f3c1e-1111-2222-3333-444455556666", full.databaseId)
        assertEquals("論文リスト", full.databaseTitle)
        assertEquals("done", full.lastDatabaseState)
        assertEquals(3, full.lastDatabaseAdded)
        assertEquals(1, full.lastDatabaseMerged)
        assertNull(full.lastDatabaseError)

        // A server before M248 sends none of them: no database, no line.
        val old = Codec.snake.decodeFromString(AiTaskOut.serializer(), """{"id":"t2","name":"x","schedule":{"kind":"daily","time":"07:30"}}""")
        assertNull(old.databaseId)
        assertNull(old.databaseTitle)
        assertNull(old.lastDatabaseState)
        assertNull(old.lastDatabaseAdded)
        assertNull(old.lastDatabaseMerged)
        assertNull(old.lastDatabaseError)
        assertNull(AiTasks.databaseLine(old))

        // Explicit nulls, and a state a newer server adds, decode too.
        val unknown = Codec.snake.decodeFromString(
            AiTaskOut.serializer(),
            """{"id":"t3","database_id":"d","database_title":null,"last_database_state":"queued","last_database_added":null,"last_database_merged":null}""",
        )
        assertEquals("queued", unknown.lastDatabaseState)
        assertNull(unknown.databaseTitle)

        val run = Codec.snake.decodeFromString(
            AiTaskRunOut.serializer(),
            """{"id":"r1","status":"posted","database_state":"failed","database_added":0,"database_merged":0,"database_error":"権限がありません"}""",
        )
        assertEquals("failed", run.databaseState)
        assertEquals(0, run.databaseAdded)
        assertEquals("権限がありません", run.databaseError)
        assertNull(Codec.snake.decodeFromString(AiTaskRunOut.serializer(), """{"id":"r2","status":"posted"}""").databaseState)
    }

    @Test fun theRowSaysTheDatabaseAndTheLastAdd() {
        assertNull(AiTasks.databaseLine(task(databaseId = null, state = "done", added = 3)))
        // No run yet (or a state this app does not know): only the name.
        assertEquals(AiTaskDatabaseLine("データベース：論文リスト", null, false), AiTasks.databaseLine(task()))
        assertEquals("データベース：論文リスト", AiTasks.databaseLine(task(state = "queued"))?.text)
        // One I may not read.
        assertEquals("データベース：（読めないデータベース）", AiTasks.databaseLine(task(title = null))?.text)
        assertEquals("データベース：（読めないデータベース） · データベースに追加中", AiTasks.databaseLine(task(title = null, state = "pending"))?.text)

        assertEquals("データベース：論文リスト · 前回 3 件を追加", AiTasks.databaseLine(task(state = "done", added = 3, merged = 0))?.text)
        assertEquals("データベース：論文リスト · 前回 0 件を追加", AiTasks.databaseLine(task(state = "done"))?.text)
        assertEquals("データベース：論文リスト · 前回 2 件を追加（3 件は既にあり）", AiTasks.databaseLine(task(state = "done", added = 2, merged = 3))?.text)
        // Done, but some papers could not be added.
        assertEquals(
            "データベース：論文リスト · 前回 2 件を追加 · 1 件は値が長すぎます",
            AiTasks.databaseLine(task(state = "done", added = 2, error = "1 件は値が長すぎます"))?.text,
        )
        assertFalse(AiTasks.databaseLine(task(state = "done", added = 2))!!.failed)

        assertEquals("データベース：論文リスト · データベースに追加中", AiTasks.databaseLine(task(state = "pending"))?.text)

        val failed = AiTasks.databaseLine(task(state = "failed", error = "データベースが削除されました"))!!
        assertEquals("データベース：論文リスト · データベースに足せませんでした：データベースが削除されました", failed.text)
        assertEquals("データベースに足せませんでした：データベースが削除されました", failed.last)
        assertTrue(failed.failed)
        assertEquals("データベース：論文リスト · データベースに足せませんでした", AiTasks.databaseLine(task(state = "failed", error = " "))?.text)
    }

    /** M250: a task that only adds to its database says so in both lines; true from a server before M250. */
    @Test fun aTaskThatOnlyAddsToItsDatabase() {
        val json = """{"id":"t1","database_id":"d1","database_title":"関連研究","post_to_channel":false,"last_run_at":"2026-12-18T00:00:00Z",
            "last_status":"posted","last_database_state":"done","last_database_added":4,"last_database_merged":0}"""
        val only = Codec.snake.decodeFromString(AiTaskOut.serializer(), json)
        assertFalse(only.postToChannel)
        assertTrue(Codec.snake.decodeFromString(AiTaskOut.serializer(), """{"id":"t2"}""").postToChannel)
        assertEquals("データベースにだけ：関連研究 · 前回 4 件を追加", AiTasks.databaseLine(only)?.text)
        assertTrue(AiTasks.lastLine(only)!!.contains(" · データベースに足しました"))
        assertTrue(AiTasks.lastLine(only.copy(postToChannel = true))!!.contains(" · 投稿しました"))

        val en = XmlStrings.load("values-en")
        val zh = XmlStrings.load("values-b+zh+Hans")
        assertEquals("Only to the database: %1\$s", en.strings["ai_tasks_database_only"])
        assertEquals("Added to the database", en.strings["ai_tasks_status_added"])
        assertEquals("只添加到数据库：%1\$s", zh.strings["ai_tasks_database_only"])
        assertEquals("已添加到数据库", zh.strings["ai_tasks_status_added"])
    }

    @Test fun theWordsAreInEveryLanguage() {
        val en = XmlStrings.load("values-en")
        val zh = XmlStrings.load("values-b+zh+Hans")
        assertEquals("Database: %1\$s", en.strings["ai_tasks_database"])
        assertEquals("(a database you can't read)", en.strings["ai_tasks_database_unreadable"])
        assertEquals("Last time %1\$d added", en.strings["ai_tasks_database_added"])
        assertEquals("Last time %1\$d added (%2\$d already there)", en.strings["ai_tasks_database_added_merged"])
        assertEquals("Adding to the database", en.strings["ai_tasks_database_pending"])
        assertEquals("Couldn't add to the database: %1\$s", en.strings["ai_tasks_database_failed"])
        assertEquals("数据库：%1\$s", zh.strings["ai_tasks_database"])
        assertEquals("（无法读取的数据库）", zh.strings["ai_tasks_database_unreadable"])
        assertEquals("上次添加了 %1\$d 篇", zh.strings["ai_tasks_database_added"])
        assertEquals("上次添加了 %1\$d 篇（%2\$d 篇已存在）", zh.strings["ai_tasks_database_added_merged"])
        assertEquals("正在添加到数据库", zh.strings["ai_tasks_database_pending"])
        assertEquals("无法添加到数据库：%1\$s", zh.strings["ai_tasks_database_failed"])
    }
}
