package jp.chikuwachat.android.api

import kotlinx.serialization.Serializable

// M66 (docs/AI.md §5): the AI bot and private summaries. Every field has a default so a server that adds or leaves out
// a key still decodes (Codec.snake ignores unknown keys).

/** An AI bot as everyone sees it: `bot_user_id` is its user (role "bot"), shown with 「AI」 instead of 「BOT」. */
@Serializable
data class AiAgentPublic(
    val id: String,
    val botUserId: String,
    val name: String = "",
    val model: String = "",
    /** docs/AI.md §14: its mention replies may search the web (for the notice). False on an older server. */
    val webSearch: Boolean = false,
)

/**
 * GET /ai/status. `summary_available`: AI is on and this month's budget is not spent. M241 (docs/AI.md §15.14):
 * `member_tasks`, members may make the bots' scheduled tasks here (false on an older server).
 */
@Serializable
data class AiStatusOut(
    val available: Boolean = false,
    val summaryAvailable: Boolean = false,
    val agents: List<AiAgentPublic> = emptyList(),
    val memberTasks: Boolean = false,
)

/** A summary (or mention) run; `output` is Markdown once `status` is "done", `error` when "failed". */
@Serializable
data class AiRunOut(
    val id: String,
    val kind: String = "summary",
    val status: String = "pending",
    val channelId: String? = null,
    val threadId: String? = null,
    val scope: String? = null,
    val days: Int? = null,
    val output: String? = null,
    val error: String? = null,
    val omittedCount: Int = 0,
    val createdAt: String = "",
    val finishedAt: String? = null,
    /** Review v0.1.18 #2: where the run is sent ("anthropic" | "openai"), fixed when asked. Null on an older server. */
    val provider: String? = null,
    val model: String? = null,
    /** M70 (docs/AI.md §13.5): the question of an "ask" run (null for the other kinds and on an older server). */
    val question: String? = null,
    /** M70: the messages a done ask run's answer cites as [n]; null or empty otherwise (lenient: null is accepted). */
    val sources: List<AiSourceOut>? = null,
    /**
     * M202 (docs/AI.md §17.2): the wiki pages and drive files it cites, numbered together with [sources]. Absent on a
     * server before M202 (null: none).
     */
    val docSources: List<AiDocSourceOut>? = null,
) {
    /** "done" and "failed" are final: nothing changes the run after them. */
    val finished: Boolean get() = status == "done" || status == "failed"

    /** The cited messages that can be opened (an entry without a message id or number is dropped), by number. */
    val citedSources: List<AiSourceOut> get() = sources.orEmpty().filter { it.messageId.isNotBlank() && it.n > 0 }.sortedBy { it.n }

    /** M203: the cited pages and files that can be opened (a kind this app knows, with its id and a number), by number. */
    val citedDocs: List<AiDocSourceOut> get() = docSources.orEmpty().filter { it.n > 0 && it.openable }.sortedBy { it.n }

    /** M203 (docs/AI.md §17.3): the sources list — messages, pages and files mixed in [n] order. */
    val askSources: List<AskSource> get() =
        (citedSources.map { AskSource.Message(it) } + citedDocs.map { AskSource.Doc(it) }).sortedBy { it.n }
}

/** M70 (docs/AI.md §13.3): a message an answer cites as [n]; `excerpt` is plain text around the first matching word. */
@Serializable
data class AiSourceOut(
    val n: Int = 0,
    val messageId: String = "",
    val channelId: String = "",
    val parentId: String? = null,
    val senderId: String = "",
    val createdAt: String = "",
    val excerpt: String = "",
)

/**
 * M202 (docs/AI.md §17.2): a wiki page (`kind` "page", [pageId]) or a drive file (`kind` "file", [fileId] in
 * [locationId]) an answer cites as [n]. `path` is the server's place in Japanese (「ドキュメント / 手引き」,
 * 「ドライブ / 研究室ドライブ / 2025 年度」); `page_number` the cited page of a PDF (null otherwise); `updated_at` when its
 * content last changed. Lenient like [AiSourceOut]: a kind added later decodes and is left out ([openable]).
 */
@Serializable
data class AiDocSourceOut(
    val n: Int = 0,
    val kind: String = "",
    val title: String = "",
    val path: String = "",
    val pageId: String? = null,
    val fileId: String? = null,
    val locationId: String? = null,
    val pageNumber: Int? = null,
    val updatedAt: String = "",
    val excerpt: String = "",
) {
    val isPage: Boolean get() = kind == KIND_PAGE
    val isFile: Boolean get() = kind == KIND_FILE

    /** A page with its id or a file with its id: something this app can open. */
    val openable: Boolean get() = (isPage && !pageId.isNullOrBlank()) || (isFile && !fileId.isNullOrBlank())

    companion object {
        const val KIND_PAGE = "page"
        const val KIND_FILE = "file"
    }
}

/** M203 (docs/AI.md §17.3): one row of an answer's sources, a message or a page / file, by its number [n]. */
sealed interface AskSource {
    val n: Int

    data class Message(val message: AiSourceOut) : AskSource {
        override val n: Int get() = message.n
    }

    data class Doc(val doc: AiDocSourceOut) : AskSource {
        override val n: Int get() = doc.n
    }
}

/** POST /ai/ask (M70, docs/AI.md §13.5): the question with its modifiers; `channel_id` when the search is narrowed to one. */
@Serializable
data class AiAskIn(
    val q: String,
    val tzOffsetMinutes: Int? = null,
    val channelId: String? = null,
)

/** GET /ai/ask/target?q=&channel_id= (M70): the same shape and reasons as the summary's target. */
typealias AiAskTargetOut = AiSummaryTargetOut

/**
 * GET /ai/summaries/target?channel_id= (review v0.1.18 #2, docs/AI.md §5): where a summary of this conversation would go.
 * `reason` (ai_unavailable / ai_private_not_allowed / ai_budget_exceeded) when it cannot be asked for now. Lenient: a
 * missing `available` counts as true (nothing disabled by mistake), the rest null.
 */
@Serializable
data class AiSummaryTargetOut(
    val available: Boolean = true,
    val provider: String? = null,
    val model: String? = null,
    val agentName: String? = null,
    val reason: String? = null,
)

/** POST /ai/summaries. Absent fields are left out (Codec.snake drops nulls). */
@Serializable
data class AiSummaryIn(
    val channelId: String,
    val scope: String,
    val threadId: String? = null,
    val days: Int? = null,
    val tzOffsetMinutes: Int? = null,
)

/** The ai.run_updated event (to the person who asked only). */
@Serializable
data class AiRunUpdated(val run: AiRunOut)

// --- scheduled tasks (M196, M241: docs/AI.md §15, §15.14) -------------------------------------------------------
// Phones read a channel's tasks and pause / resume / delete / try them; the form is the desktop's and the web's, so
// only what the list and the preview show is decoded here.

/**
 * DailySchedule (`time`) or WeeklySchedule (`weekdays`, 0 = Monday, and `time`), "HH:MM" in the task's zone. One class
 * for both, as [RecurringSchedule], so a kind a newer server adds still decodes.
 */
@Serializable
data class AiTaskSchedule(val kind: String = "weekly", val weekdays: List<Int> = emptyList(), val time: String = "09:00")

/**
 * GET /channels/{id}/ai-tasks (M241): a task posting to the channel. `owner_id` null: an administrator's (made in the
 * admin screen). `can_manage`: whether I may pause, delete or try it — absent on an older server, read as no.
 * `open_run_id`: a run is under way. `last_status` posted / empty / failed, null before any run.
 *
 * M248: `database_id`, the Docs database the posted papers also go to (null: none); `database_title` its title, null
 * when I may not read it; `last_database_state` pending / done / failed (a String, so a state a newer server adds
 * never breaks decoding), with `last_database_added` / `_merged` (already there) and `_error`. All absent before M248.
 *
 * M250: `post_to_channel` false for a task that only adds its papers to its database, posting nothing (its runs end
 * posted without a message); absent before M250, read as true (every task posted).
 */
@Serializable
data class AiTaskOut(
    val id: String,
    val agentId: String = "",
    val name: String = "",
    val channelId: String = "",
    val schedule: AiTaskSchedule = AiTaskSchedule(),
    val tz: String = "",
    val enabled: Boolean = true,
    val nextRunAt: String? = null,
    val lastRunAt: String? = null,
    val lastStatus: String? = null,
    val lastError: String? = null,
    val openRunId: String? = null,
    val ownerId: String? = null,
    val canManage: Boolean = false,
    val databaseId: String? = null,
    val databaseTitle: String? = null,
    val lastDatabaseState: String? = null,
    val lastDatabaseAdded: Int? = null,
    val lastDatabaseMerged: Int? = null,
    val lastDatabaseError: String? = null,
    val postToChannel: Boolean = true,
)

/**
 * POST /ai-tasks/{id}/preview and GET /ai-task-runs/{id}: one run of a task. `status` pending / running while under way,
 * then posted / empty (a real run), preview (a try: `body` is the would-be post, Markdown like a message; null when
 * nothing new was found) or failed (`error`). M248: `database_state` pending / done / failed (null: the task has no
 * database), `database_added` / `database_merged` / `database_error` — absent before M248.
 */
@Serializable
data class AiTaskRunOut(
    val id: String,
    val taskId: String = "",
    val trigger: String = "",
    val status: String = "pending",
    val requestedBy: String? = null,
    val body: String? = null,
    val error: String? = null,
    val candidateCount: Int = 0,
    val pickedCount: Int = 0,
    val databaseState: String? = null,
    val databaseAdded: Int? = null,
    val databaseMerged: Int? = null,
    val databaseError: String? = null,
) {
    /** Nothing changes the run after these (a status a newer server adds counts as ended too). */
    val finished: Boolean get() = status != "pending" && status != "running"
}
