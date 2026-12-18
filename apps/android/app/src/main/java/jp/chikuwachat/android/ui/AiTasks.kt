package jp.chikuwachat.android.ui

import jp.chikuwachat.android.L10n
import jp.chikuwachat.android.R
import jp.chikuwachat.android.api.AiStatusOut
import jp.chikuwachat.android.api.AiTaskOut
import jp.chikuwachat.android.api.AiTaskRunOut
import jp.chikuwachat.android.api.AiTaskSchedule
import jp.chikuwachat.android.api.ApiException
import jp.chikuwachat.android.api.RecurringSchedule
import jp.chikuwachat.android.sync.AiTaskRunEnd
import java.time.ZoneId

/** What a row of 「AI の定期のしごと」 offers to someone who manages it, in the menu's order. */
enum class AiTaskAction { PREVIEW, PAUSE, RESUME, DELETE }

/** The 今すぐ試す sheet: the task's name and its finished run (the would-be post, nothing new, or why it failed). */
data class AiTaskPreview(val taskName: String, val run: AiTaskRunOut)

/** What the page does once a run it followed has ended. */
sealed interface AiTaskRunOutcome {
    /** A try of mine: its result in the sheet. */
    data class Sheet(val preview: AiTaskPreview) : AiTaskRunOutcome

    /** Said under the list (my try could not be asked for or followed). */
    data class Said(val text: String) : AiTaskRunOutcome

    /** Nothing to say: the list, read again, shows the run's result in its row. */
    data object Quiet : AiTaskRunOutcome
}

/**
 * M248: a row's database line — 「データベース：論文リスト」 (`name`) and how the last run's papers went there (`last`,
 * null before any or on a state a newer server adds); `failed` draws `last` in the error colour.
 */
data class AiTaskDatabaseLine(val name: String, val last: String?, val failed: Boolean) {
    val text: String get() = if (last == null) name else "$name · $last"
}

/**
 * M241 (docs/AI.md §15.14): the words and the choices of a channel's 「AI の定期のしごと」 on phones, which list the
 * tasks and let those who manage one pause, resume, delete or try it (the form is the desktop's and the web's). Kept
 * apart from the views for the unit tests; the desktop's ui/aiTaskRules.ts says the same lines.
 */
object AiTasks {
    /**
     * 「毎週 月・木 9:00」 / 「毎日 9:00」 in the recurring posts' words (a daily task reads as every weekday, as on the
     * desktop), with the zone when it is not this device's. A kind a newer server adds reads as unknown (even a
     * 「毎月」: its day is not decoded here, so the recurring posts' monthly words would name the wrong one).
     */
    fun scheduleLabel(schedule: AiTaskSchedule, tz: String?, localTz: String?): String {
        val asRecurring = when (schedule.kind) {
            "daily" -> RecurringSchedule("weekly", (0..6).toList(), time = schedule.time)
            "weekly" -> RecurringSchedule("weekly", schedule.weekdays, time = schedule.time)
            else -> RecurringSchedule("unknown", time = schedule.time)
        }
        return Recurring.scheduleSummary(asRecurring, tz, localTz)
    }

    /** The schedule and, while it is not paused, 「 · 次回 12/15 (月) 9:00」. */
    fun scheduleLine(task: AiTaskOut, localTz: String?, zone: ZoneId = ZoneId.systemDefault()): String {
        val next = Recurring.shortDateTime(task.nextRunAt, zone)
        return scheduleLabel(task.schedule, task.tz, localTz) + if (task.enabled && next.isNotEmpty()) L10n.str(R.string.ai_tasks_next, next) else ""
    }

    /** 「作った人：山田」, or 「作った人：管理者」 for one made in the admin screen (no `owner_id`). */
    fun madeBy(task: AiTaskOut, ownerName: String?): String =
        if (task.ownerId == null) L10n.str(R.string.ai_tasks_made_by_admin) else L10n.str(R.string.ai_tasks_made_by, ownerName ?: "?")

    fun statusLabel(status: String): String? = when (status) {
        "posted" -> L10n.str(R.string.ai_tasks_status_posted)
        "empty" -> L10n.str(R.string.ai_tasks_status_empty)
        "failed" -> L10n.str(R.string.ai_tasks_status_failed)
        else -> null
    }

    /**
     * 「前回：12/8 (月) 9:00 · 投稿しました」 (M250: 「… · データベースに足しました」 for a task that only adds to its database),
     * a failure with its reason; null before any run.
     */
    fun lastLine(task: AiTaskOut, zone: ZoneId = ZoneId.systemDefault()): String? {
        val status = task.lastStatus ?: return null
        if (task.lastRunAt == null) return null
        val label = if (status == "posted" && !task.postToChannel) L10n.str(R.string.ai_tasks_status_added) else statusLabel(status)
        val line = listOfNotNull(Recurring.shortDateTime(task.lastRunAt, zone).ifEmpty { null }, label).joinToString(" · ")
        if (line.isEmpty()) return null
        val error = task.lastError?.takeIf { it.isNotBlank() }
        return if (status == "failed" && error != null) L10n.str(R.string.ai_tasks_last_failed, line, error) else L10n.str(R.string.ai_tasks_last, line)
    }

    fun lastFailed(task: AiTaskOut): Boolean = task.lastStatus == "failed"

    /**
     * M248 (§15.14): the database the posted papers also go to, null when the task has none. Its title, or
     * 「（読めないデータベース）」 when I may not read it; then 「前回 3 件を追加（1 件は既にあり）」 (with the error of a
     * partly failed add), 「データベースに追加中」 or 「データベースに足せませんでした：…」. M250: 「データベースにだけ：…」 for a
     * task that posts nothing. Choosing the database stays on the desktop and the web, as the rest of the form.
     */
    fun databaseLine(task: AiTaskOut): AiTaskDatabaseLine? {
        if (task.databaseId == null) return null
        val title = task.databaseTitle ?: L10n.str(R.string.ai_tasks_database_unreadable)
        val name = L10n.str(if (task.postToChannel) R.string.ai_tasks_database else R.string.ai_tasks_database_only, title)
        val error = task.lastDatabaseError?.takeIf { it.isNotBlank() }
        val last = when (task.lastDatabaseState) {
            "done" -> {
                val added = task.lastDatabaseAdded ?: 0
                val merged = task.lastDatabaseMerged ?: 0
                val counts = if (merged > 0) L10n.str(R.string.ai_tasks_database_added_merged, added, merged) else L10n.str(R.string.ai_tasks_database_added, added)
                if (error != null) "$counts · $error" else counts
            }
            "pending" -> L10n.str(R.string.ai_tasks_database_pending)
            "failed" -> if (error != null) L10n.str(R.string.ai_tasks_database_failed, error) else L10n.str(R.string.ai_tasks_database_failed_plain)
            else -> null
        }
        return AiTaskDatabaseLine(name, last, failed = task.lastDatabaseState == "failed")
    }

    /** Under way: the server says a run is open, or this page follows one (a try it asked for a moment ago). */
    fun running(task: AiTaskOut, following: Boolean): Boolean = following || task.openRunId != null

    /**
     * The menu of a row (§15.14): nothing unless I manage the task; 今すぐ試す while no run is under way (the server
     * would answer 409 ai_task_busy) — a paused task can be tried too (§15.3); 止める or 再開; 削除 always. With the
     * administrator's switch off (`membersOff`), a member may only pause and delete, as on the desktop.
     */
    fun actions(task: AiTaskOut, following: Boolean, membersOff: Boolean = false): List<AiTaskAction> {
        if (!task.canManage) return emptyList()
        return buildList {
            if (!membersOff && !running(task, following)) add(AiTaskAction.PREVIEW)
            if (task.enabled) add(AiTaskAction.PAUSE) else if (!membersOff) add(AiTaskAction.RESUME)
            add(AiTaskAction.DELETE)
        }
    }

    /** The administrator's switch is off while AI works, and I am not an administrator (§15.14). */
    fun membersOff(status: AiStatusOut?, isAdmin: Boolean): Boolean =
        !isAdmin && status?.available == true && !status.memberTasks

    /**
     * The list after a read. A 404 (a server before M241, a channel I may not read) shows nothing; another failure (the
     * network) keeps what was shown — and before anything was read the section stays hidden: it is there only for a
     * channel with tasks, so 「読み込めませんでした」 on every channel would wrongly suggest some.
     */
    fun listAfterRead(previous: List<AiTaskOut>?, read: Result<List<AiTaskOut>>): List<AiTaskOut>? =
        read.fold(
            onSuccess = { it },
            onFailure = { if (it is ApiException.Api && it.status == 404) emptyList() else previous },
        )

    /** 「追加・編集はパソコンか Web のチャンネルの設定から」 only where members may make tasks (/ai/status `member_tasks`). */
    fun editNoteShown(status: AiStatusOut?): Boolean = status?.memberTasks == true

    /** 「候補 60 件から 5 件」. */
    fun previewStats(run: AiTaskRunOut): String = L10n.str(R.string.ai_tasks_preview_stats, run.candidateCount, run.pickedCount)

    /** Why the try failed, in words; null when it did not. */
    fun previewFailure(run: AiTaskRunOut): String? =
        if (run.status == "failed") L10n.str(R.string.ai_tasks_preview_failed, run.error?.takeIf { it.isNotBlank() } ?: L10n.str(R.string.ai_tasks_status_failed)) else null

    /** The would-be post (Markdown, drawn like a message); null when nothing new was found (nothing would be posted). */
    fun previewBody(run: AiTaskRunOut): String? = run.body?.takeIf { run.status != "failed" && it.isNotBlank() }

    /**
     * What to do once following a run has ended. `mine`: this page asked for it. A try shows in the sheet when it is
     * mine (also one asked for before the page was opened again: `requested_by` is me); a real run is said by its row.
     */
    fun outcome(taskName: String, end: AiTaskRunEnd, mine: Boolean, meId: String?, describe: (Throwable) -> String): AiTaskRunOutcome = when (end) {
        is AiTaskRunEnd.Finished -> {
            val run = end.run
            val myTry = run.trigger == "preview" && (mine || (meId != null && run.requestedBy == meId))
            if (myTry) AiTaskRunOutcome.Sheet(AiTaskPreview(taskName, run)) else AiTaskRunOutcome.Quiet
        }
        is AiTaskRunEnd.Lost -> if (mine) AiTaskRunOutcome.Said(describe(end.error)) else AiTaskRunOutcome.Quiet
    }
}
