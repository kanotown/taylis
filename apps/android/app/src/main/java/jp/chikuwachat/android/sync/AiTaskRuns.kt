package jp.chikuwachat.android.sync

import android.util.Log
import jp.chikuwachat.android.api.AiTaskOut
import jp.chikuwachat.android.api.AiTaskRunOut
import jp.chikuwachat.android.api.isRetryable
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay

/**
 * M241 (docs/AI.md §15.14): the member endpoints of the AI bots' scheduled tasks that phones use — the channel's list,
 * 止める / 再開, 削除 and 今すぐ試す with its run. Apart from SyncApi like [AiApi] (ApiClient and the test fakes).
 */
interface AiTaskApi {
    /** GET /channels/{id}/ai-tasks, oldest first. 404 on a server before M241 and for a channel I cannot read. */
    suspend fun channelAiTasks(channelId: String): List<AiTaskOut>

    /** PATCH /ai-tasks/{id} with only `enabled` (pausing is allowed even while the administrator's switch is off). */
    suspend fun setAiTaskEnabled(taskId: String, enabled: Boolean): AiTaskOut

    /** DELETE /ai-tasks/{id} (204; what it posted stays). */
    suspend fun deleteAiTask(taskId: String)

    /** POST /ai-tasks/{id}/preview: 202 with the pending run (409 ai_task_busy while one is open). */
    suspend fun previewAiTask(taskId: String): AiTaskRunOut

    /** GET /ai-task-runs/{id} (for those who manage its task; 404 ai_task_run_not_found otherwise). */
    suspend fun aiTaskRun(runId: String): AiTaskRunOut
}

/** How following a run ended: the run once it finished, or why it can no longer be read. */
sealed interface AiTaskRunEnd {
    data class Finished(val run: AiTaskRunOut) : AiTaskRunEnd

    data class Lost(val error: Throwable) : AiTaskRunEnd
}

/**
 * Following a run until it ends. The server sends no event for it (§15.9), so it is read every [INTERVAL_MS], as the
 * desktop does. A read that fails for the moment (the network, 429, 5xx) is tried again on the next turn; any other
 * failure (the run or its task is gone, I may no longer manage it, an answer that cannot be read) ends the following
 * rather than asking every 2 s for good.
 */
object AiTaskRuns {
    const val INTERVAL_MS = 2_000L

    suspend fun follow(
        api: AiTaskApi,
        first: AiTaskRunOut,
        intervalMs: Long = INTERVAL_MS,
        sleep: suspend (Long) -> Unit = { delay(it) },
        onUpdate: (AiTaskRunOut) -> Unit = {},
    ): AiTaskRunEnd {
        var current = first
        while (!current.finished) {
            sleep(intervalMs)
            try {
                val next = api.aiTaskRun(current.id)
                if (next != current) onUpdate(next)
                current = next
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                if (!e.isRetryable()) return AiTaskRunEnd.Lost(e)
                Log.w("AiTaskRuns", "could not read the run; trying again", e)
            }
        }
        return AiTaskRunEnd.Finished(current)
    }

    /** 今すぐ試す: asks for the preview, then follows it to its end; a refusal of the request itself is [AiTaskRunEnd.Lost]. */
    suspend fun preview(
        api: AiTaskApi,
        taskId: String,
        intervalMs: Long = INTERVAL_MS,
        sleep: suspend (Long) -> Unit = { delay(it) },
        onUpdate: (AiTaskRunOut) -> Unit = {},
    ): AiTaskRunEnd {
        val first = try {
            api.previewAiTask(taskId)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            return AiTaskRunEnd.Lost(e)
        }
        onUpdate(first)
        return follow(api, first, intervalMs, sleep, onUpdate)
    }

    /**
     * A run the list says is under way (`open_run_id`: started elsewhere, or before the page was opened again): read,
     * then followed. A first read that fails ends it, so the page does not keep asking for a run it cannot see.
     */
    suspend fun followOpen(
        api: AiTaskApi,
        runId: String,
        intervalMs: Long = INTERVAL_MS,
        sleep: suspend (Long) -> Unit = { delay(it) },
    ): AiTaskRunEnd {
        val first = try {
            api.aiTaskRun(runId)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            return AiTaskRunEnd.Lost(e)
        }
        return follow(api, first, intervalMs, sleep)
    }
}
