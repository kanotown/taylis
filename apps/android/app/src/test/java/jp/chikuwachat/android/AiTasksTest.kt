package jp.chikuwachat.android

import jp.chikuwachat.android.api.AiStatusOut
import jp.chikuwachat.android.api.AiTaskOut
import jp.chikuwachat.android.api.AiTaskRunOut
import jp.chikuwachat.android.api.AiTaskSchedule
import jp.chikuwachat.android.api.ApiClient
import jp.chikuwachat.android.api.ApiException
import jp.chikuwachat.android.api.Codec
import jp.chikuwachat.android.sync.AiTaskApi
import jp.chikuwachat.android.sync.AiTaskRunEnd
import jp.chikuwachat.android.sync.AiTaskRuns
import jp.chikuwachat.android.ui.AiTaskAction
import jp.chikuwachat.android.ui.AiTaskPreview
import jp.chikuwachat.android.ui.AiTaskRunOutcome
import jp.chikuwachat.android.ui.AiTasks
import kotlinx.coroutines.runBlocking
import okhttp3.Interceptor
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import okio.Buffer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.IOException
import java.time.ZoneId

/** M241 (docs/AI.md §15.14): a channel's 「AI の定期のしごと」 on phones — words, choices, decoding, calls and following a try. */
class AiTasksTest {
    private val tokyo = ZoneId.of("Asia/Tokyo")

    private fun task(
        schedule: AiTaskSchedule = AiTaskSchedule("weekly", listOf(0, 3), "09:00"),
        enabled: Boolean = true,
        canManage: Boolean = true,
        openRunId: String? = null,
        ownerId: String? = "u-owner",
        lastStatus: String? = null,
        lastRunAt: String? = null,
        lastError: String? = null,
    ) = AiTaskOut(
        id = "t1", agentId = "a1", name = "論文ピックアップ", channelId = "c1", schedule = schedule, tz = "Asia/Tokyo", enabled = enabled,
        nextRunAt = "2026-12-14T00:00:00Z", lastRunAt = lastRunAt, lastStatus = lastStatus, lastError = lastError,
        openRunId = openRunId, ownerId = ownerId, canManage = canManage,
    )

    private fun run(status: String, trigger: String = "preview", body: String? = null, error: String? = null, requestedBy: String? = "me") =
        AiTaskRunOut(id = "r1", taskId = "t1", trigger = trigger, status = status, requestedBy = requestedBy, body = body, error = error, candidateCount = 60, pickedCount = 5)

    // --- the schedule in words ---------------------------------------------------------------------------------

    @Test fun schedulesReadLikeTheRecurringPosts() {
        assertEquals("毎週 月・木 9:00", AiTasks.scheduleLabel(AiTaskSchedule("weekly", listOf(3, 0), "09:00"), "Asia/Tokyo", "Asia/Tokyo"))
        assertEquals("毎日 9:00", AiTasks.scheduleLabel(AiTaskSchedule("daily", emptyList(), "09:00"), "Asia/Tokyo", "Asia/Tokyo"))
        // Every weekday is 毎日 too, as for a recurring post.
        assertEquals("毎日 18:30", AiTasks.scheduleLabel(AiTaskSchedule("weekly", (0..6).toList(), "18:30"), "Asia/Tokyo", "Asia/Tokyo"))
        // The task's zone when it is not this device's.
        assertEquals("毎日 8:00 (Europe/Berlin)", AiTasks.scheduleLabel(AiTaskSchedule("daily", emptyList(), "08:00"), "Europe/Berlin", "Asia/Tokyo"))
        // A kind a newer server adds (a monthly one's day is not decoded): its time at least.
        assertEquals("9:00（このアプリでは表示できない予定）", AiTasks.scheduleLabel(AiTaskSchedule("monthly", emptyList(), "09:00"), "Asia/Tokyo", "Asia/Tokyo"))
    }

    @Test fun theScheduleLineNamesTheNextRunUnlessPaused() {
        assertEquals("毎週 月・木 9:00 · 次回 12/14 (月) 9:00", AiTasks.scheduleLine(task(), "Asia/Tokyo", tokyo))
        assertEquals("毎週 月・木 9:00", AiTasks.scheduleLine(task(enabled = false), "Asia/Tokyo", tokyo))
        assertEquals("毎週 月・木 9:00", AiTasks.scheduleLine(task().copy(nextRunAt = null), "Asia/Tokyo", tokyo))
    }

    // --- who made it, the last result --------------------------------------------------------------------------

    @Test fun theMakerIsNamedOrAnAdministrator() {
        assertEquals("作った人：山田", AiTasks.madeBy(task(), "山田"))
        assertEquals("作った人：?", AiTasks.madeBy(task(), null))
        assertEquals("作った人：管理者", AiTasks.madeBy(task(ownerId = null), "誰か"))
    }

    @Test fun theLastResultInOneLine() {
        assertNull(AiTasks.lastLine(task(), tokyo))
        assertNull(AiTasks.lastLine(task(lastStatus = "posted"), tokyo)) // no time: not shown
        val at = "2026-12-07T00:00:00Z"
        assertEquals("前回：12/7 (月) 9:00 · 投稿しました", AiTasks.lastLine(task(lastStatus = "posted", lastRunAt = at), tokyo))
        assertEquals("前回：12/7 (月) 9:00 · 新しい論文なし", AiTasks.lastLine(task(lastStatus = "empty", lastRunAt = at), tokyo))
        val failed = task(lastStatus = "failed", lastRunAt = at, lastError = "作った人がこのチャンネルにいません")
        assertEquals("前回：12/7 (月) 9:00 · 失敗：作った人がこのチャンネルにいません", AiTasks.lastLine(failed, tokyo))
        assertTrue(AiTasks.lastFailed(failed))
        assertEquals("前回：12/7 (月) 9:00 · 失敗", AiTasks.lastLine(task(lastStatus = "failed", lastRunAt = at, lastError = " "), tokyo))
        assertFalse(AiTasks.lastFailed(task(lastStatus = "posted", lastRunAt = at)))
    }

    // --- which actions show -------------------------------------------------------------------------------------

    @Test fun actionsFollowCanManagePausedAndRunning() {
        assertEquals(emptyList<AiTaskAction>(), AiTasks.actions(task(canManage = false), following = false))
        assertEquals(emptyList<AiTaskAction>(), AiTasks.actions(task(canManage = false, openRunId = "r"), following = false))
        assertEquals(listOf(AiTaskAction.PREVIEW, AiTaskAction.PAUSE, AiTaskAction.DELETE), AiTasks.actions(task(), following = false))
        // A paused task can still be tried (§15.3); 再開 instead of 止める.
        assertEquals(listOf(AiTaskAction.PREVIEW, AiTaskAction.RESUME, AiTaskAction.DELETE), AiTasks.actions(task(enabled = false), following = false))
        // While a run is under way (open on the server, or a try this page follows) there is no 今すぐ試す (409 ai_task_busy).
        assertEquals(listOf(AiTaskAction.PAUSE, AiTaskAction.DELETE), AiTasks.actions(task(openRunId = "r9"), following = false))
        // The administrator's switch off: a member may only pause and delete (§15.14), as on the desktop.
        assertEquals(listOf(AiTaskAction.PAUSE, AiTaskAction.DELETE), AiTasks.actions(task(), following = false, membersOff = true))
        assertEquals(listOf(AiTaskAction.DELETE), AiTasks.actions(task(enabled = false), following = false, membersOff = true))
        val on = AiStatusOut(available = true, memberTasks = true)
        val off = AiStatusOut(available = true, memberTasks = false)
        assertEquals(false, AiTasks.membersOff(on, isAdmin = false))
        assertEquals(true, AiTasks.membersOff(off, isAdmin = false))
        assertEquals(false, AiTasks.membersOff(off, isAdmin = true))
        assertEquals(false, AiTasks.membersOff(AiStatusOut(available = false, memberTasks = false), isAdmin = false))
        assertEquals(listOf(AiTaskAction.RESUME, AiTaskAction.DELETE), AiTasks.actions(task(enabled = false), following = true))
        assertTrue(AiTasks.running(task(openRunId = "r9"), following = false))
        assertTrue(AiTasks.running(task(), following = true))
        assertFalse(AiTasks.running(task(), following = false))
    }

    @Test fun theEditNoteOnlyWhereMembersMakeTasks() {
        assertTrue(AiTasks.editNoteShown(AiStatusOut(available = true, summaryAvailable = true, memberTasks = true)))
        assertFalse(AiTasks.editNoteShown(AiStatusOut(available = true, summaryAvailable = true)))
        assertFalse(AiTasks.editNoteShown(null))
    }

    // --- the list's reads ---------------------------------------------------------------------------------------

    @Test fun aMissingRouteShowsNothingAndAFailureKeepsTheList() {
        val rows = listOf(task())
        assertEquals(rows, AiTasks.listAfterRead(null, Result.success(rows)))
        assertEquals(emptyList<AiTaskOut>(), AiTasks.listAfterRead(rows, Result.success(emptyList())))
        // A server before M241 (or a channel I may not read): nothing.
        assertEquals(emptyList<AiTaskOut>(), AiTasks.listAfterRead(null, Result.failure(ApiException.Api(404, "http_404", "Not Found"))))
        assertEquals(emptyList<AiTaskOut>(), AiTasks.listAfterRead(rows, Result.failure(ApiException.Api(404, "ai_task_not_found", "x"))))
        // The network: what was shown stays (hidden before the first read).
        assertEquals(rows, AiTasks.listAfterRead(rows, Result.failure(ApiException.Network(IOException("offline")))))
        assertNull(AiTasks.listAfterRead(null, Result.failure(ApiException.Network(IOException("offline")))))
    }

    // --- decoding -----------------------------------------------------------------------------------------------

    @Test fun decodesTheServersShapesAndOlderOnes() {
        val json = """{"id":"t1","agent_id":"a1","kind":"paper_digest","name":"論文","channel_id":"c1","instructions":"歯科","keywords":["dental"],
            "schedule":{"kind":"weekly","weekdays":[0,3],"time":"09:00"},"tz":"Asia/Tokyo","max_items":5,"sources":{"arxiv":true},"arxiv_categories":[],
            "venues":[],"feeds":[],"language":"ja","post_when_empty":false,"enabled":false,"next_run_at":"2026-12-14T00:00:00Z","last_run_at":"2026-12-07T00:00:05Z",
            "last_status":"failed","last_error":"予算","last_cost_usd":0.02,"open_run_id":"r9","created_by":"u1","owner_id":"u1","can_manage":true,
            "created_at":"2026-12-01T00:00:00Z","updated_at":"2026-12-01T00:00:00Z"}"""
        val full = Codec.snake.decodeFromString(AiTaskOut.serializer(), json)
        assertEquals(AiTaskSchedule("weekly", listOf(0, 3), "09:00"), full.schedule)
        assertFalse(full.enabled)
        assertEquals("failed", full.lastStatus)
        assertEquals("予算", full.lastError)
        assertEquals("r9", full.openRunId)
        assertEquals("u1", full.ownerId)
        assertTrue(full.canManage)
        // Without owner_id and can_manage (a server before M241): an administrator's, not mine to manage.
        val old = Codec.snake.decodeFromString(AiTaskOut.serializer(), """{"id":"t2","name":"x","schedule":{"kind":"daily","time":"07:30"},"next_run_at":"2026-12-10T22:30:00Z"}""")
        assertNull(old.ownerId)
        assertFalse(old.canManage)
        assertEquals(AiTaskSchedule("daily", emptyList(), "07:30"), old.schedule)
        assertNull(old.lastStatus)

        val status = Codec.snake.decodeFromString(AiStatusOut.serializer(), """{"available":true,"summary_available":true,"agents":[],"member_tasks":true}""")
        assertTrue(status.memberTasks)
        assertFalse(Codec.snake.decodeFromString(AiStatusOut.serializer(), """{"available":true,"summary_available":true,"agents":[]}""").memberTasks)

        val runJson = """{"id":"r1","task_id":"t1","trigger":"preview","status":"preview","requested_by":"u1","created_at":"x","started_at":"x","finished_at":"x",
            "since":null,"until":null,"candidate_count":60,"picked_count":5,"source_counts":{"arxiv":{"found":3,"error":null,"requests":1}},"message_id":null,
            "body":"**論文** https://doi.org/10.1/x","error":null,"cost_usd":0.03}"""
        val done = Codec.snake.decodeFromString(AiTaskRunOut.serializer(), runJson)
        assertTrue(done.finished)
        assertEquals(60, done.candidateCount)
        assertEquals(5, done.pickedCount)
        assertEquals("**論文** https://doi.org/10.1/x", done.body)
        assertFalse(Codec.snake.decodeFromString(AiTaskRunOut.serializer(), """{"id":"r2","status":"running"}""").finished)
        assertFalse(Codec.snake.decodeFromString(AiTaskRunOut.serializer(), """{"id":"r3"}""").finished)
    }

    // --- the calls ----------------------------------------------------------------------------------------------

    @Test fun callsTheMemberEndpoints() = runBlocking {
        val seen = ArrayList<Triple<String, String, String>>()
        val row = """{"id":"t1","name":"論文","schedule":{"kind":"daily","time":"09:00"},"next_run_at":"2026-12-10T00:00:00Z","owner_id":"u1","can_manage":true}"""
        val pending = """{"id":"r1","task_id":"t1","trigger":"preview","status":"pending","candidate_count":0,"picked_count":0}"""
        val http = OkHttpClient.Builder().addInterceptor(Interceptor { chain ->
            val request = chain.request()
            val buffer = Buffer()
            request.body?.writeTo(buffer)
            seen.add(Triple(request.method, request.url.encodedPath, buffer.readUtf8()))
            val (status, text) = when {
                request.method == "DELETE" -> 204 to ""
                request.url.encodedPath.endsWith("/ai-tasks") -> 200 to "[$row]"
                request.url.encodedPath.endsWith("/preview") -> 202 to pending
                request.url.encodedPath.contains("/ai-task-runs/") -> 200 to pending
                else -> 200 to row
            }
            Response.Builder().request(request).protocol(Protocol.HTTP_1_1).code(status).message("stub")
                .body(text.toResponseBody("application/json".toMediaType())).build()
        }).build()
        val api = ApiClient("http://server", http)
        api.accessToken = "a"
        assertEquals("論文", api.channelAiTasks("c1").single().name)
        assertTrue(api.setAiTaskEnabled("t1", false).canManage)
        api.deleteAiTask("t1")
        assertEquals("pending", api.previewAiTask("t1").status)
        assertEquals("r1", api.aiTaskRun("r1").id)
        assertEquals(
            listOf(
                "GET" to "/api/v1/channels/c1/ai-tasks",
                "PATCH" to "/api/v1/ai-tasks/t1",
                "DELETE" to "/api/v1/ai-tasks/t1",
                "POST" to "/api/v1/ai-tasks/t1/preview",
                "GET" to "/api/v1/ai-task-runs/r1",
            ),
            seen.map { it.first to it.second },
        )
        assertEquals("""{"enabled":false}""", seen[1].third)
    }

    // --- following a try ----------------------------------------------------------------------------------------

    /** Answers the preview with [start] (or throws it) and each read of the run with the next of [reads]. */
    private class FakeTaskApi(private val start: Any, reads: List<Any>) : AiTaskApi {
        private val left = ArrayDeque(reads)
        var previews = 0
        var runReads = 0

        override suspend fun channelAiTasks(channelId: String): List<AiTaskOut> = emptyList()
        override suspend fun setAiTaskEnabled(taskId: String, enabled: Boolean): AiTaskOut = throw UnsupportedOperationException()
        override suspend fun deleteAiTask(taskId: String) = throw UnsupportedOperationException()

        override suspend fun previewAiTask(taskId: String): AiTaskRunOut {
            previews += 1
            return answer(start)
        }

        override suspend fun aiTaskRun(runId: String): AiTaskRunOut {
            runReads += 1
            return answer(left.removeFirst())
        }

        private fun answer(value: Any): AiTaskRunOut = when (value) {
            is AiTaskRunOut -> value
            is Throwable -> throw value
            else -> error("unexpected $value")
        }
    }

    @Test fun aTryIsReadEveryTwoSecondsUntilItsPostIsReady() = runBlocking {
        val api = FakeTaskApi(run("pending"), listOf(run("pending"), run("running"), run("preview", body = "# 今週の論文")))
        val slept = ArrayList<Long>()
        val seen = ArrayList<String>()
        val end = AiTaskRuns.preview(api, "t1", sleep = { slept.add(it) }, onUpdate = { seen.add(it.status) })
        assertTrue(end is AiTaskRunEnd.Finished)
        val done = (end as AiTaskRunEnd.Finished).run
        assertEquals("preview", done.status)
        assertEquals(1, api.previews)
        assertEquals(3, api.runReads)
        assertEquals(listOf(2_000L, 2_000L, 2_000L), slept)
        // The first answer, then each change (the second "pending" is not news).
        assertEquals(listOf("pending", "running", "preview"), seen)
        assertEquals("# 今週の論文", AiTasks.previewBody(done))
        assertNull(AiTasks.previewFailure(done))
        assertEquals("候補 60 件から 5 件", AiTasks.previewStats(done))
    }

    @Test fun aTryThatFindsNothingOrFailsEndsToo() = runBlocking {
        val nothing = AiTaskRuns.preview(FakeTaskApi(run("pending"), listOf(run("preview", body = null))), "t1", sleep = {})
        val empty = (nothing as AiTaskRunEnd.Finished).run
        assertNull(AiTasks.previewBody(empty))
        assertNull(AiTasks.previewFailure(empty))

        val failing = AiTaskRuns.preview(FakeTaskApi(run("pending"), listOf(run("running"), run("failed", error = "今月の予算を超えています"))), "t1", sleep = {})
        val failed = (failing as AiTaskRunEnd.Finished).run
        assertEquals("失敗しました：今月の予算を超えています", AiTasks.previewFailure(failed))
        assertNull(AiTasks.previewBody(failed.copy(body = "x")))
        assertEquals("失敗しました：失敗", AiTasks.previewFailure(run("failed")))
    }

    @Test fun aRefusedTryIsNotFollowed() = runBlocking {
        for (code in listOf("ai_task_busy", "ai_task_run_limit", "ai_member_tasks_disabled", "ai_unavailable", "ai_task_manage_restricted")) {
            val status = when (code) { "ai_task_run_limit" -> 429; "ai_task_busy", "ai_unavailable" -> 409; else -> 403 }
            val api = FakeTaskApi(ApiException.Api(status, code, "no"), emptyList())
            val end = AiTaskRuns.preview(api, "t1", sleep = { error("nothing to wait for") })
            assertEquals(code, ((end as AiTaskRunEnd.Lost).error as ApiException.Api).code)
            assertEquals(0, api.runReads)
        }
    }

    @Test fun aReadThatFailsForTheMomentIsTriedAgain() = runBlocking {
        val api = FakeTaskApi(
            run("pending"),
            listOf(ApiException.Network(IOException("offline")), ApiException.Api(503, "http_503", "busy"), ApiException.Api(429, "rate_limited", "slow"), run("preview", body = "x")),
        )
        val end = AiTaskRuns.preview(api, "t1", sleep = {})
        assertEquals("preview", (end as AiTaskRunEnd.Finished).run.status)
        assertEquals(4, api.runReads)
    }

    @Test fun aRunThatCanNoLongerBeReadEndsTheFollowing() = runBlocking {
        // The task was deleted elsewhere (its run is gone), or the answer cannot be read: no endless asking.
        val gone = AiTaskRuns.preview(FakeTaskApi(run("pending"), listOf(run("running"), ApiException.Api(404, "ai_task_run_not_found", "x"))), "t1", sleep = {})
        assertEquals("ai_task_run_not_found", ((gone as AiTaskRunEnd.Lost).error as ApiException.Api).code)
        val unreadable = AiTaskRuns.preview(FakeTaskApi(run("pending"), listOf(ApiException.Api(0, "decode_error", "x"))), "t1", sleep = {})
        assertTrue(unreadable is AiTaskRunEnd.Lost)
    }

    @Test fun anOpenRunIsReadThenFollowed() = runBlocking {
        val finished = FakeTaskApi(run("pending"), listOf(run("posted", trigger = "schedule")))
        val slept = ArrayList<Long>()
        val end = AiTaskRuns.followOpen(finished, "r1", sleep = { slept.add(it) })
        assertEquals("posted", (end as AiTaskRunEnd.Finished).run.status)
        assertEquals(emptyList<Long>(), slept) // already over: no wait
        val following = FakeTaskApi(run("pending"), listOf(run("running"), run("empty", trigger = "manual")))
        assertEquals("empty", (AiTaskRuns.followOpen(following, "r1", sleep = {}) as AiTaskRunEnd.Finished).run.status)
        assertEquals(2, following.runReads)
        // A first read that fails (not mine to read any more, the network) ends it: the page does not ask again.
        val lost = AiTaskRuns.followOpen(FakeTaskApi(run("pending"), listOf(ApiException.Network(IOException("offline")))), "r1", sleep = { error("no wait") })
        assertTrue(lost is AiTaskRunEnd.Lost)
    }

    // --- what the page does when a run ends ---------------------------------------------------------------------

    @Test fun myTryOpensTheSheetAndOtherRunsAreSaidByTheirRow() {
        val describe: (Throwable) -> String = { (it as? ApiException.Api)?.code ?: "network" }
        val tried = run("preview", body = "x")
        assertEquals(
            AiTaskRunOutcome.Sheet(AiTaskPreview("論文", tried)),
            AiTasks.outcome("論文", AiTaskRunEnd.Finished(tried), mine = true, meId = "me", describe = describe),
        )
        // A try of mine asked for before the page was opened again: requested_by is me.
        assertTrue(AiTasks.outcome("論文", AiTaskRunEnd.Finished(tried), mine = false, meId = "me", describe = describe) is AiTaskRunOutcome.Sheet)
        // Someone else's try, or a real run: the row's last result says it.
        assertEquals(AiTaskRunOutcome.Quiet, AiTasks.outcome("論文", AiTaskRunEnd.Finished(tried.copy(requestedBy = "other")), mine = false, meId = "me", describe = describe))
        assertEquals(AiTaskRunOutcome.Quiet, AiTasks.outcome("論文", AiTaskRunEnd.Finished(run("posted", trigger = "manual")), mine = false, meId = "me", describe = describe))
        assertEquals(AiTaskRunOutcome.Quiet, AiTasks.outcome("論文", AiTaskRunEnd.Finished(tried), mine = false, meId = null, describe = describe))
        // My try refused: said under the list; another run lost: nothing.
        val busy = AiTaskRunEnd.Lost(ApiException.Api(409, "ai_task_busy", "x"))
        assertEquals(AiTaskRunOutcome.Said("ai_task_busy"), AiTasks.outcome("論文", busy, mine = true, meId = "me", describe = describe))
        assertEquals(AiTaskRunOutcome.Quiet, AiTasks.outcome("論文", busy, mine = false, meId = "me", describe = describe))
    }
}
