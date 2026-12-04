package jp.chikuwachat.android.sync

import jp.chikuwachat.android.api.ApiException
import jp.chikuwachat.android.api.Codec
import jp.chikuwachat.android.api.CommentAnchorIn
import jp.chikuwachat.android.api.CommentOut
import jp.chikuwachat.android.api.CommentThreadOut
import jp.chikuwachat.android.api.CommentsOut
import jp.chikuwachat.android.api.CommentsReadOut
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import java.text.Normalizer
import java.util.UUID

/*
 * M227 (docs/WIKI.md §34.3-8, §34.11): page comments on Android, over M226's API unchanged. Anyone who reads the page
 * comments — on a block (a long press in the reading view, or the editor's 「コメント」 on the caret's block) or on the
 * whole page. Where a thread points is the server's: it narrows a block's lines to the ones holding the quote and moves
 * them with every new head; the phone only finds the block that holds `line_start` to put its 💬 there.
 */

/** The page comments' endpoints (docs/WIKI.md §34.11), apart from [WikiApi] like [WikiDbApi]. */
interface WikiCommentsApi {
    /** GET /wiki/pages/{id}/comments: open threads, then the latest resolved ones; my read position and unread count. */
    suspend fun wikiComments(pageId: String): CommentsOut
    /** POST …/comments: a new thread (no `threadId`; `anchor` null for the whole page) or a reply. Idempotent on `clientId`. */
    suspend fun createWikiComment(pageId: String, threadId: String?, body: String, anchor: CommentAnchorIn?, clientId: String): CommentThreadOut
    /** PATCH /wiki/comments/{id} (the author only). */
    suspend fun editWikiComment(commentId: String, body: String): CommentThreadOut
    /** DELETE /wiki/comments/{id} (the author, or full access). 204, also when already deleted. */
    suspend fun deleteWikiComment(commentId: String)
    /** POST /wiki/comments/{thread}/resolve | reopen (edit access, or whoever started the thread). */
    suspend fun resolveWikiThread(threadId: String, resolved: Boolean): CommentThreadOut
    /** PUT …/comments/read: how far I have read this page's comments (never moves back). */
    suspend fun readWikiComments(pageId: String, readAt: String): CommentsReadOut
}

/**
 * The text rules of apps/shared/comment-anchors.json (the server's core/doctext/anchors.py, the Desktop's
 * ui/commentAnchors.ts): `loose` compares text without marks, spaces and emoji names; `locate` finds a quote in a
 * block's drawn text. A phone's new thread sends a block's lines and [blockQuote] of its text.
 */
object CommentText {
    /** A workspace (or standard) emoji written by name: drawn as a picture, never read as text. */
    val EMOJI_NAME = Regex(":[a-z0-9][a-z0-9_+-]{1,31}:")

    /** How much of a block's text a phone sends as the quote (§34.3-8: the first 60 characters). */
    const val BLOCK_QUOTE = 60

    /** The loose form of a text, and for each of its UTF-16 units the offset and length (in [text]) of its character. */
    class LooseMap(val chars: String, val origin: IntArray, val size: IntArray)

    fun looseMap(text: String): LooseMap {
        val masked = BooleanArray(text.length)
        EMOJI_NAME.findAll(text).forEach { match -> for (k in match.range) masked[k] = true }
        val chars = StringBuilder()
        val origin = ArrayList<Int>()
        val size = ArrayList<Int>()
        var i = 0
        while (i < text.length) {
            val cp = text.codePointAt(i)
            val length = Character.charCount(cp)
            if (!masked[i]) {
                // Each character on its own (a combining mark is not joined to the letter before it), then lower case.
                val folded = Normalizer.normalize(String(Character.toChars(cp)), Normalizer.Form.NFKC).lowercase()
                var j = 0
                while (j < folded.length) {
                    val c = folded.codePointAt(j)
                    val units = Character.charCount(c)
                    if (letterOrDigit(c)) {
                        chars.appendCodePoint(c)
                        repeat(units) {
                            origin.add(i)
                            size.add(length)
                        }
                    }
                    j += units
                }
            }
            i += length
        }
        return LooseMap(chars.toString(), origin.toIntArray(), size.toIntArray())
    }

    /** Only the letters and digits of [text] (comment-anchors.json `loose`). */
    fun loose(text: String): String = looseMap(text).chars

    private fun letterOrDigit(cp: Int): Boolean = when (Character.getType(cp)) {
        Character.UPPERCASE_LETTER.toInt(), Character.LOWERCASE_LETTER.toInt(), Character.TITLECASE_LETTER.toInt(),
        Character.MODIFIER_LETTER.toInt(), Character.OTHER_LETTER.toInt(),
        Character.DECIMAL_DIGIT_NUMBER.toInt(), Character.LETTER_NUMBER.toInt(), Character.OTHER_NUMBER.toInt() -> true
        else -> false
    }

    /** Runs of white space (line breaks, thin and no-break spaces too) as one space, trimmed. */
    fun squash(text: String): String {
        val out = StringBuilder()
        var space = false
        for (ch in text) {
            if (ch.isWhitespace()) space = true
            else {
                if (space && out.isNotEmpty()) out.append(' ')
                space = false
                out.append(ch)
            }
        }
        return out.toString()
    }

    /** A block's text as a new thread's quote: squashed, its first [BLOCK_QUOTE] characters (never half a pair). */
    fun blockQuote(text: String): String {
        val squashed = squash(text)
        val count = squashed.codePointCount(0, squashed.length)
        return if (count <= BLOCK_QUOTE) squashed else squashed.substring(0, squashed.offsetByCodePoints(0, BLOCK_QUOTE)).trimEnd()
    }

    /** Where a quote is in [text] (UTF-16 offsets, [end] exclusive). */
    data class Found(val start: Int, val end: Int)

    /**
     * The stretch of [text] whose loose form is the quote's: the only hit, else the only one with the prefix right before
     * it and the suffix right after it, else the first; null when there is none (or the quote has no letters).
     */
    fun locate(text: String, quote: String, prefix: String = "", suffix: String = ""): Found? {
        val q = loose(quote)
        if (q.isEmpty()) return null
        val map = looseMap(text)
        val chars = map.chars
        val hits = ArrayList<Int>()
        var at = chars.indexOf(q)
        while (at >= 0 && hits.size <= 200) {
            hits.add(at)
            at = chars.indexOf(q, at + 1)
        }
        if (hits.isEmpty()) return null
        var pick = hits[0]
        val before = loose(prefix)
        val after = loose(suffix)
        if (hits.size > 1 && (before.isNotEmpty() || after.isNotEmpty())) {
            val fitting = hits.filter { h ->
                (before.isEmpty() || chars.substring(0, h).endsWith(before)) && (after.isEmpty() || chars.startsWith(after, h + q.length))
            }
            if (fitting.size == 1) pick = fitting[0]
        }
        val last = pick + q.length - 1
        return Found(map.origin[pick], map.origin[last] + map.size[last])
    }
}

/** What a person may do with the threads (the server decides; these only show or hide the buttons). */
object WikiComments {
    /** POST …/comments's body: `thread_id` for a reply, `anchor` for a new thread on a block (none: the whole page). */
    fun createBody(threadId: String?, body: String, anchor: CommentAnchorIn?, clientId: String): JsonObject = buildJsonObject {
        if (threadId != null) put("thread_id", threadId)
        put("body", body)
        if (anchor != null) put("anchor", Codec.snake.encodeToJsonElement(CommentAnchorIn.serializer(), anchor))
        put("client_id", clientId)
    }

    /** Who started a thread (its first comment's author). */
    fun starter(thread: CommentThreadOut): String? = thread.comments.firstOrNull { it.id == thread.id }?.authorId

    /** ✓ 解決 / ↺ 再開: edit access to the page, or whoever started the thread. */
    fun canResolve(level: String?, thread: CommentThreadOut, me: String?): Boolean =
        WikiLevels.canEdit(level) || (me != null && starter(thread) == me)

    /** 編集: the author only. */
    fun canEdit(comment: CommentOut, me: String?): Boolean = !comment.deleted && me != null && comment.authorId == me

    /** 削除: the author, or full access to the page. */
    fun canDelete(comment: CommentOut, me: String?, level: String?): Boolean =
        !comment.deleted && ((me != null && comment.authorId == me) || WikiLevels.rank(level) >= 3)

    /** A resolved thread takes no reply (409 wiki_comment_resolved): reopened first. */
    fun canReply(thread: CommentThreadOut): Boolean = thread.resolvedAt == null

    fun open(threads: List<CommentThreadOut>): List<CommentThreadOut> = threads.filter { it.resolvedAt == null }
    fun resolved(threads: List<CommentThreadOut>): List<CommentThreadOut> = threads.filter { it.resolvedAt != null }

    /** The newest comment's time of all the threads (what opening the sheet reads up to). */
    fun newest(threads: List<CommentThreadOut>): String? =
        threads.mapNotNull { thread -> ActivityRules.parse(thread.lastAt)?.let { thread.lastAt to it } }.maxByOrNull { it.second }?.first

    /** The position to send when the sheet opens: the newest comment while something is unread and it is past my position. */
    fun readUpTo(data: CommentsOut?): String? {
        if (data == null || data.unreadCount <= 0) return null
        val newest = newest(data.threads) ?: return null
        val at = ActivityRules.parse(newest) ?: return null
        val read = data.readAt?.let { ActivityRules.parse(it) }
        return if (read == null || at.isAfter(read)) newest else null
    }

    /** A thread's dot in the sheet: a live comment by someone else written after [seenFrom] (null: never read). */
    fun unread(thread: CommentThreadOut, me: String?, seenFrom: String?): Boolean {
        val from = seenFrom?.let { ActivityRules.parse(it) }
        return thread.comments.any { comment ->
            !comment.deleted && comment.authorId != me && (from == null || ActivityRules.parse(comment.createdAt)?.isAfter(from) == true)
        }
    }

    /** A thread whose 💬 is in the text: open, on a range, its words still there. */
    fun marked(thread: CommentThreadOut): Boolean = thread.resolvedAt == null && thread.anchor?.state == "ok"
}

/** Timing and ids for [PageCommentsSession] (tests replace them). */
class WikiCommentsOptions(
    val newId: () -> String = { UUID.randomUUID().toString() },
    val retryWait: suspend (Int) -> Unit = { delay(1_000L * it) },
)

/**
 * One open page's comments: read when the page shows, again on wiki.comments.changed and after reconnecting (the screen
 * folds those); answers to an older read are dropped. Writing goes through here: a new comment carries one client id
 * for all its tries (a lost answer is one comment, never two), and every change reads the list again.
 */
class PageCommentsSession(
    val pageId: String,
    private val api: WikiCommentsApi,
    private val scope: CoroutineScope,
    private val options: WikiCommentsOptions = WikiCommentsOptions(),
) {
    /** The page's threads as last read (null: not yet). */
    var data: CommentsOut? = null
        private set
    /** The last read failed (the list shown, if any, is the one before). */
    var failed: Throwable? = null
        private set
    /** False on a server before M226 (no such path): no 💬 at all. */
    var supported = true
        private set
    private var generation = 0
    private var job: Job? = null
    private val _version = MutableStateFlow(0)
    val version: StateFlow<Int> = _version

    private fun emit() {
        _version.value = _version.value + 1
    }

    /** The bar's number: the open threads. */
    val openCount: Int get() = data?.openCount ?: 0

    /** The bar's dot: a comment by someone else after my read position. */
    val unread: Boolean get() = (data?.unreadCount ?: 0) > 0

    fun thread(id: String): CommentThreadOut? = data?.threads?.firstOrNull { it.id == id }

    /** Reads the threads again; a read on its way is replaced. */
    fun reload() {
        job?.cancel()
        job = scope.launch { refresh() }
    }

    /** Reads the threads: true when the answer is what is shown now. */
    suspend fun refresh(): Boolean {
        if (!supported) return false
        val mine = ++generation
        try {
            val got = api.wikiComments(pageId)
            if (mine != generation) return false
            data = got
            failed = null
            return true
        } catch (e: CancellationException) {
            throw e
        } catch (e: Throwable) {
            if (mine != generation) return false
            // A server before M226 has no such path (its 404 is not page_not_found).
            if (e is ApiException.Api && e.status == 404 && e.code != "page_not_found") supported = false
            else failed = e
            return false
        } finally {
            if (mine == generation) emit()
        }
    }

    /** A thread the server answered with, shown at once (the list is read again for the counts). */
    private fun take(thread: CommentThreadOut) {
        val known = data ?: return
        val threads = known.threads
        data = known.copy(threads = if (threads.any { it.id == thread.id }) threads.map { if (it.id == thread.id) thread else it } else threads + thread)
        emit()
    }

    /**
     * A new thread (no [threadId]: on [anchor]'s block, or the whole page without one) or a reply. One client id for every
     * try; a failure on the network is sent again with it. Throws what the server said.
     */
    suspend fun send(body: String, threadId: String? = null, anchor: CommentAnchorIn? = null): CommentThreadOut {
        val text = body.trim()
        require(text.isNotEmpty())
        val out = CanvasRequests.sameKey(options.newId(), wait = options.retryWait) { key ->
            api.createWikiComment(pageId, threadId, text, if (threadId == null) anchor else null, key)
        }
        take(out)
        refresh()
        return out
    }

    /** My comment's new text (the author only). */
    suspend fun edit(commentId: String, body: String): CommentThreadOut {
        val out = api.editWikiComment(commentId, body.trim())
        take(out)
        refresh()
        return out
    }

    suspend fun delete(commentId: String) {
        api.deleteWikiComment(commentId)
        refresh()
    }

    /** ✓ 解決 (true) / ↺ 再開 (false). */
    suspend fun resolve(threadId: String, resolved: Boolean): CommentThreadOut {
        val out = api.resolveWikiThread(threadId, resolved)
        take(out)
        refresh()
        return out
    }

    /**
     * The sheet is open: what is unread is read up to the newest comment (the same on every device), then the list again
     * (the bar's dot goes). Nothing is sent when nothing is unread. Failures are quiet (the dot stays).
     */
    suspend fun markRead(): Boolean {
        val upTo = WikiComments.readUpTo(data) ?: return false
        val ok = runCatching { api.readWikiComments(pageId, upTo) }.onFailure { if (it is CancellationException) throw it }.isSuccess
        if (ok) refresh()
        return ok
    }

    fun stop() {
        job?.cancel()
        generation++
    }
}
