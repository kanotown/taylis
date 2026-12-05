package jp.chikuwachat.android

import jp.chikuwachat.android.api.ActivityItem
import jp.chikuwachat.android.api.ApiClient
import jp.chikuwachat.android.api.ApiException
import jp.chikuwachat.android.api.Codec
import jp.chikuwachat.android.api.CommentAnchorIn
import jp.chikuwachat.android.api.CommentAnchorOut
import jp.chikuwachat.android.api.CommentOut
import jp.chikuwachat.android.api.CommentThreadOut
import jp.chikuwachat.android.api.CommentsOut
import jp.chikuwachat.android.api.CommentsReadOut
import jp.chikuwachat.android.api.GroupOut
import jp.chikuwachat.android.api.UserPublic
import jp.chikuwachat.android.api.WikiCommented
import jp.chikuwachat.android.platform.PushMessage
import jp.chikuwachat.android.sync.CommentText
import jp.chikuwachat.android.sync.EngineOptions
import jp.chikuwachat.android.sync.PageCommentsSession
import jp.chikuwachat.android.sync.Store
import jp.chikuwachat.android.sync.SyncEngine
import jp.chikuwachat.android.sync.WikiComments
import jp.chikuwachat.android.sync.WikiCommentsApi
import jp.chikuwachat.android.sync.WikiCommentsOptions
import jp.chikuwachat.android.ui.ActivityTarget
import jp.chikuwachat.android.ui.ActivityText
import jp.chikuwachat.android.ui.BodyToken
import jp.chikuwachat.android.ui.CommentBlocks
import jp.chikuwachat.android.ui.CommentUnit
import jp.chikuwachat.android.ui.parseBlockSpans
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.yield
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import okhttp3.Interceptor
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import okio.Buffer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.io.IOException

/**
 * M227 (docs/WIKI.md §34.3-8, §34.11): page comments on Android — the shared text rules (apps/shared/comment-anchors.json),
 * a block's anchor (its lines and the first 60 characters of its text), where the 💬 go, the API as sent and read, the
 * session's flows against a pretend server (create / reply / resolve / read, one client id per comment), the events,
 * pushes and activity items that open a thread.
 */
class DocCommentsTest {
    private val shared by lazy {
        val file = File("../../shared/comment-anchors.json")
        check(file.isFile) { "apps/shared/comment-anchors.json not found from ${File("").absolutePath}" }
        Codec.plain.parseToJsonElement(file.readText()).jsonObject
    }

    // --- the shared rules -----------------------------------------------------------------------------------------

    @Test
    fun looseIsTheSharedRule() {
        val cases = shared["loose"]!!.jsonArray
        assertTrue(cases.size >= 10)
        for (case in cases) {
            val input = case.jsonObject["in"]!!.jsonPrimitive.content
            assertEquals("loose($input)", case.jsonObject["out"]!!.jsonPrimitive.content, CommentText.loose(input))
        }
        assertEquals(shared["emoji_name"]!!.jsonPrimitive.content, CommentText.EMOJI_NAME.pattern)
    }

    @Test
    fun locateIsTheSharedRule() {
        val cases = shared["locate"]!!.jsonArray
        assertTrue(cases.size >= 10)
        for (case in cases) {
            val c = case.jsonObject
            val text = c["text"]!!.jsonPrimitive.content
            val found = CommentText.locate(text, c["quote"]!!.jsonPrimitive.content, c["prefix"]!!.jsonPrimitive.content, c["suffix"]!!.jsonPrimitive.content)
            val expected = c["found"]
            if (expected == null || expected is JsonNull) {
                assertNull("locate in $text", found)
                continue
            }
            assertNotNull("locate in $text", found)
            assertEquals(expected.jsonPrimitive.content, text.substring(found!!.start, found.end))
            c["found_at"]?.let { assertEquals(it.jsonPrimitive.int, found.start) }
        }
    }

    @Test
    fun aBlockQuoteIsItsFirstSixtyCharactersSquashed() {
        assertEquals("a b c", CommentText.squash("  a \n\t b  c  "))
        val long = "あ".repeat(70)
        assertEquals("あ".repeat(60), CommentText.blockQuote(long))
        // Never half a surrogate pair: 60 characters, each two UTF-16 units.
        val astral = "𠮷".repeat(61)
        assertEquals(60, CommentText.blockQuote(astral).codePointCount(0, CommentText.blockQuote(astral).length))
        assertEquals("短い 文", CommentText.blockQuote("短い\n\n文"))
    }

    // --- units and anchors ------------------------------------------------------------------------------------

    private val alice = UserPublic("0190a0b0-0000-7000-8000-000000000001", "alice", "Alice", "member", null, "t", "t")
    private val users = mapOf(alice.id to alice)
    private val groups = emptyMap<String, GroupOut>()

    private val body = listOf(
        "# 研究計画", // 0
        "", // 1
        "来週までに **提出** する。", // 2
        "二行目。", // 3
        "", // 4
        "次の段落 <@${alice.id}> さん", // 5
        "", // 6
        "- 項目 A", // 7
        "- [リンク](https://example.com) B", // 8
        "- [ ] タスク <!--task:0190a0b0-0000-7000-8000-0000000000aa-->", // 9
        "- [x] 済み", // 10
        "", // 11
        "| a | b |", // 12
        "| --- | --- |", // 13
        "| 1 | 2 |", // 14
        "", // 15
        "::: callout 💡", // 16
        "中身", // 17
        ":::", // 18
    ).joinToString("\n")

    @Test
    fun unitsFollowWhatTheReaderDrawsOnItsOwn() {
        val spans = parseBlockSpans(body, canvas = true)
        val units = CommentBlocks.units(spans)
        assertEquals(
            listOf(
                CommentUnit(0, 0), // the heading
                CommentUnit(2, 3), CommentUnit(5, 5), // the paragraph's two runs (blank lines are no unit)
                CommentUnit(7, 7), CommentUnit(8, 8), // each list item
                CommentUnit(9, 9), CommentUnit(10, 10), // each task
                CommentUnit(12, 14), // the whole table
                CommentUnit(16, 18), // the callout with what it holds
            ),
            units,
        )
        assertEquals(CommentUnit(2, 3), CommentBlocks.unitAt(units, 3))
        assertEquals(CommentUnit(2, 3), CommentBlocks.unitAt(units, 4)) // a blank line: the unit before it
        assertEquals(CommentUnit(16, 18), CommentBlocks.unitAt(units, 17))
        assertEquals(CommentUnit(1, 1), CommentBlocks.unitAt(listOf(CommentUnit(1, 1)), 0)) // before all: the first
        assertNull(CommentBlocks.unitAt(emptyList(), 0))
    }

    @Test
    fun aBlocksAnchorIsItsLinesAndTheTextAReaderSees() {
        val spans = parseBlockSpans(body, canvas = true)
        fun draft(line: Int) = CommentBlocks.draftAt(body, line, users, groups)!!.anchor
        // A paragraph's run: its lines, the text without the marks, line breaks as spaces.
        assertEquals(CommentAnchorIn(2, 3, "来週までに 提出 する。 二行目。"), draft(2))
        // Mentions by name (as the server's visible text), the second run on its own.
        assertEquals(CommentAnchorIn(5, 5, "次の段落 @Alice さん"), draft(5))
        // A list item: a link by its label; a task without its hidden marker.
        assertEquals(CommentAnchorIn(8, 8, "リンク B"), draft(8))
        assertEquals(CommentAnchorIn(9, 9, "タスク"), draft(9))
        // A table and a callout as a whole.
        assertEquals(CommentAnchorIn(12, 14, "a b 1 2"), draft(13))
        assertEquals(CommentAnchorIn(16, 18, "中身"), draft(18))
        assertEquals("研究計画", CommentBlocks.unitText(spans[0], CommentUnit(0, 0)) { CommentBlocks.readerText(it, users, groups) })
        // The server's loose comparison finds the quote in the line it came from.
        assertEquals("来週までに提出する二行目", CommentText.loose(draft(2).quote))
        // The version goes with it when sent; an empty body has no block.
        assertEquals("r9", CommentBlocks.anchor(CommentUnit(0, 0), "x", "r9").revId)
        assertNull(CommentBlocks.draftAt("", 0, users, groups))
        assertEquals("@Alice と @研究室", CommentBlocks.readerText(
            listOf(BodyToken.Mention(alice.id), BodyToken.Text(" と "), BodyToken.MentionGroup("g1")), users,
            mapOf("g1" to GroupOut("g1", "研究室", createdBy = "", createdAt = "", updatedAt = "")),
        ))
        // M230: colours read as the text they hold (a mention in a coloured span by name), as the server's visible text.
        assertEquals(
            CommentAnchorIn(0, 0, "これは重要 @Aliceで背景"),
            CommentBlocks.draftAt("これは{red}**重要** <@${alice.id}>{/}で=={blue}背景==", 0, users, groups)!!.anchor,
        )
    }

    private fun thread(id: String, line: Int?, state: String = "ok", resolved: Boolean = false, author: String = "u2", at: String = "2026-12-04T01:00:00Z") =
        CommentThreadOut(
            id = id, pageId = "p1", anchor = line?.let { CommentAnchorOut(it, it, "q", state = state, revId = "r1") },
            resolvedAt = if (resolved) "2026-12-04T02:00:00Z" else null, createdAt = at, lastAt = at,
            comments = listOf(CommentOut(id, id, author, "本文", at)),
        )

    @Test
    fun theBadgesGoToTheUnitHoldingAnOpenThreadsFirstLine() {
        val units = CommentBlocks.units(parseBlockSpans(body, canvas = true))
        val badges = CommentBlocks.badges(
            units,
            listOf(
                thread("t1", 3), thread("t2", 2), thread("t3", 17),
                thread("gone", 7, state = "orphaned"), thread("done", 8, resolved = true), thread("whole", null),
            ),
        )
        assertEquals(mapOf(2 to listOf("t1", "t2"), 16 to listOf("t3")), badges)
        assertEquals(0, CommentBlocks.blockAt(parseBlockSpans(body, canvas = true), 0))
    }

    // --- rights ----------------------------------------------------------------------------------------------

    @Test
    fun whoMayResolveEditAndDelete() {
        val t = thread("t1", 2, author = "me")
        assertTrue(WikiComments.canResolve("view", t, "me")) // who started it
        assertFalse(WikiComments.canResolve("view", t, "other"))
        assertTrue(WikiComments.canResolve("edit", t, "other")) // an editor
        val mine = t.comments.single()
        assertTrue(WikiComments.canEdit(mine, "me"))
        assertFalse(WikiComments.canEdit(mine, "other"))
        assertFalse(WikiComments.canEdit(mine.copy(deleted = true), "me"))
        assertTrue(WikiComments.canDelete(mine, "me", "view"))
        assertFalse(WikiComments.canDelete(mine, "other", "edit"))
        assertTrue(WikiComments.canDelete(mine, "other", "full")) // full access deletes anyone's
        assertFalse(WikiComments.canReply(thread("x", 1, resolved = true)))
        // The sheet's dot: someone else's live comment after the position read when it opened.
        assertTrue(WikiComments.unread(t.copy(comments = listOf(mine.copy(authorId = "u2"))), "me", null))
        assertFalse(WikiComments.unread(t, "me", null)) // mine
        assertFalse(WikiComments.unread(thread("y", 1, at = "2026-12-04T01:00:00Z"), "me", "2026-12-04T01:00:00Z"))
        assertTrue(WikiComments.unread(thread("y", 1, at = "2026-12-04T01:00:01.5Z"), "me", "2026-12-04T01:00:00+00:00"))
    }

    // --- the API as sent and read ------------------------------------------------------------------------------

    private class Seen(val method: String, val path: String, val body: JsonObject?)

    private fun client(seen: MutableList<Seen>, answer: (String, String) -> Pair<Int, String>): ApiClient {
        val http = OkHttpClient.Builder().addInterceptor(Interceptor { chain ->
            val request = chain.request()
            val raw = request.body?.let { Buffer().also { buffer -> it.writeTo(buffer) }.readUtf8() }
            seen.add(Seen(request.method, request.url.encodedPath, raw?.takeIf { it.isNotEmpty() }?.let { Codec.plain.parseToJsonElement(it).jsonObject }))
            val (status, body) = answer(request.method, request.url.encodedPath)
            Response.Builder().request(request).protocol(Protocol.HTTP_1_1).code(status).message("stub")
                .body(body.toResponseBody("application/json".toMediaType())).build()
        }).build()
        return ApiClient("http://server", http).also { it.accessToken = "t" }
    }

    private val threadJson = """{"id":"t1","page_id":"p1","anchor":{"line_start":2,"line_end":3,"quote":"来週までに","prefix":"","suffix":"","state":"ok","rev_id":"r1"},
        "resolved_at":null,"resolved_by":null,"created_at":"2026-12-04T01:00:00Z","last_at":"2026-12-04T01:05:00Z","unread_count":1,
        "comments":[{"id":"t1","thread_id":"t1","author_id":"u1","body":"<@u2> 確認を","created_at":"2026-12-04T01:00:00Z","edited_at":null,"deleted":false},
        {"id":"c2","thread_id":"t1","author_id":"u2","body":"","created_at":"2026-12-04T01:05:00Z","edited_at":null,"deleted":true}]}"""

    @Test
    fun theRequestsAndAnswersAreTheServers() = runBlocking {
        val seen = ArrayList<Seen>()
        val api = client(seen) { method, path ->
            when {
                method == "GET" -> 200 to """{"page_id":"p1","head_rev_id":"r1","threads":[$threadJson,{"id":"t2","page_id":"p1","anchor":null,"resolved_at":"2026-12-04T03:00:00Z",
                    "resolved_by":"u1","created_at":"2026-12-04T00:00:00Z","last_at":"2026-12-04T00:00:00Z","unread_count":0,"comments":[]}],
                    "open_count":1,"resolved_count":1,"read_at":null,"unread_count":1,"future":true}"""
                method == "DELETE" -> 204 to ""
                path.endsWith("/read") -> 200 to """{"read_at":"2026-12-04T01:05:00Z"}"""
                else -> 200 to threadJson
            }
        }
        val out = api.wikiComments("p1")
        assertEquals("/api/v1/wiki/pages/p1/comments", seen.last().path)
        assertEquals(1, out.openCount)
        assertEquals(1, out.unreadCount)
        assertNull(out.readAt)
        val first = out.threads[0]
        assertEquals(CommentAnchorOut(2, 3, "来週までに", "", "", "ok", "r1"), first.anchor)
        assertTrue(first.comments[1].deleted)
        assertNull(out.threads[1].anchor) // the whole page
        assertEquals("2026-12-04T03:00:00Z", out.threads[1].resolvedAt)

        // A new thread on a block: its lines, quote and version, a client id; a reply: thread_id, no anchor.
        api.createWikiComment("p1", null, "見てください", CommentAnchorIn(2, 3, "来週までに", revId = "r1"), "k1")
        assertEquals("POST", seen.last().method)
        assertEquals(
            Codec.plain.parseToJsonElement("""{"body":"見てください","anchor":{"line_start":2,"line_end":3,"quote":"来週までに","prefix":"","suffix":"","rev_id":"r1"},"client_id":"k1"}"""),
            seen.last().body,
        )
        api.createWikiComment("p1", "t1", "了解", null, "k2")
        assertEquals(Codec.plain.parseToJsonElement("""{"thread_id":"t1","body":"了解","client_id":"k2"}"""), seen.last().body)
        // The whole page: no anchor at all (a version without lines would mean nothing).
        api.createWikiComment("p1", null, "全体に", null, "k3")
        assertFalse(seen.last().body!!.containsKey("anchor"))
        api.editWikiComment("c1", "直した")
        assertEquals("PATCH /api/v1/wiki/comments/c1", seen.last().let { "${it.method} ${it.path}" })
        assertEquals("直した", seen.last().body!!["body"]!!.jsonPrimitive.content)
        api.deleteWikiComment("c1")
        assertEquals("DELETE /api/v1/wiki/comments/c1", seen.last().let { "${it.method} ${it.path}" })
        api.resolveWikiThread("t1", true)
        assertEquals("POST /api/v1/wiki/comments/t1/resolve", seen.last().let { "${it.method} ${it.path}" })
        api.resolveWikiThread("t1", false)
        assertEquals("POST /api/v1/wiki/comments/t1/reopen", seen.last().let { "${it.method} ${it.path}" })
        assertEquals("2026-12-04T01:05:00Z", api.readWikiComments("p1", "2026-12-04T01:05:00Z").readAt)
        assertEquals("PUT /api/v1/wiki/pages/p1/comments/read", seen.last().let { "${it.method} ${it.path}" })
        assertEquals("2026-12-04T01:05:00Z", seen.last().body!!["read_at"]!!.jsonPrimitive.content)
    }

    // --- the session against a pretend server ---------------------------------------------------------------------

    /** The M226 API reduced to what the phone uses: threads in memory, one comment per client id, errors on demand. */
    private class FakeCommentsApi : WikiCommentsApi {
        val calls = ArrayList<String>()
        val failures = ArrayDeque<Throwable>()
        var threads = ArrayList<CommentThreadOut>()
        var readAt: String? = null
        var unread = 0
        private val byClient = HashMap<String, CommentThreadOut>()
        private var n = 0
        private var clock = 0
        private fun now() = "2026-12-04T01:%02d:00Z".format(++clock)
        private fun fail() { failures.removeFirstOrNull()?.let { throw it } }

        override suspend fun wikiComments(pageId: String): CommentsOut {
            calls.add("list")
            fail()
            val open = threads.filter { it.resolvedAt == null }
            return CommentsOut(pageId, "r1", open + threads.filter { it.resolvedAt != null }, open.size, threads.size - open.size, readAt, unread)
        }

        override suspend fun createWikiComment(pageId: String, threadId: String?, body: String, anchor: CommentAnchorIn?, clientId: String): CommentThreadOut {
            calls.add("create ${threadId ?: "-"} ${anchor?.let { "${it.lineStart}-${it.lineEnd} ${it.revId}" } ?: "-"} $clientId")
            byClient[clientId]?.let { return it }
            val at = now()
            val thread = if (threadId == null) {
                val id = "t${++n}"
                CommentThreadOut(id, pageId, anchor?.let { CommentAnchorOut(it.lineStart, it.lineEnd, it.quote, revId = it.revId) }, createdAt = at, lastAt = at,
                    comments = listOf(CommentOut(id, id, "me", body, at)))
            } else {
                val known = threads.first { it.id == threadId }
                if (known.resolvedAt != null) throw ApiException.Api(409, "wiki_comment_resolved", "resolved")
                known.copy(lastAt = at, comments = known.comments + CommentOut("c${++n}", threadId, "me", body, at))
            }
            threads.removeAll { it.id == thread.id }
            threads.add(thread)
            byClient[clientId] = thread
            fail() // the comment is made, the answer may still be lost
            return thread
        }

        override suspend fun editWikiComment(commentId: String, body: String): CommentThreadOut {
            calls.add("edit $commentId")
            val thread = threads.first { t -> t.comments.any { it.id == commentId } }
            val next = thread.copy(comments = thread.comments.map { if (it.id == commentId) it.copy(body = body, editedAt = now()) else it })
            threads.replaceAll { if (it.id == thread.id) next else it }
            return next
        }

        override suspend fun deleteWikiComment(commentId: String) {
            calls.add("delete $commentId")
            threads.removeAll { it.id == commentId }
        }

        override suspend fun resolveWikiThread(threadId: String, resolved: Boolean): CommentThreadOut {
            calls.add((if (resolved) "resolve " else "reopen ") + threadId)
            val next = threads.first { it.id == threadId }.copy(resolvedAt = if (resolved) now() else null, resolvedBy = if (resolved) "me" else null)
            threads.replaceAll { if (it.id == threadId) next else it }
            return next
        }

        override suspend fun readWikiComments(pageId: String, readAt: String): CommentsReadOut {
            calls.add("read $readAt")
            this.readAt = readAt
            unread = 0
            return CommentsReadOut(readAt)
        }
    }

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Unconfined)
    private var ids = 0

    private fun session(api: FakeCommentsApi) =
        PageCommentsSession("p1", api, scope, WikiCommentsOptions(newId = { "k${++ids}" }, retryWait = {}))

    @Test
    fun aBlockThreadARepliesAndResolveAgainstTheServer() = runBlocking {
        val api = FakeCommentsApi()
        val session = session(api)
        assertTrue(session.refresh())
        assertEquals(0, session.openCount)
        // A new thread on a block (with the version of the lines), then a reply in it.
        val made = session.send("  見てください  ", anchor = CommentAnchorIn(2, 3, "来週までに", revId = "r7"))
        assertEquals("create - 2-3 r7 k1", api.calls[1])
        assertEquals("見てください", made.comments.single().body)
        assertEquals(1, session.openCount)
        session.send("了解", threadId = made.id, anchor = CommentAnchorIn(0, 0, "x")) // a reply never sends a place
        assertEquals("create ${made.id} - k2", api.calls.first { it.startsWith("create ${made.id}") })
        assertEquals(2, session.thread(made.id)!!.comments.size)
        // A comment on the whole page.
        val whole = session.send("全体に")
        assertNull(whole.anchor)
        assertEquals(2, session.openCount)
        // Resolved: off the open list, a reply refused (said by the server), reopened.
        session.resolve(made.id, true)
        assertEquals(1, session.openCount)
        assertEquals(1, session.data!!.resolvedCount)
        val refused = runCatching { session.send("まだ", threadId = made.id) }.exceptionOrNull()
        assertEquals("wiki_comment_resolved", (refused as ApiException.Api).code)
        session.resolve(made.id, false)
        assertEquals(2, session.openCount)
        // Edited and deleted.
        session.edit(whole.id, "直した")
        assertEquals("直した", session.thread(whole.id)!!.comments.single().body)
        session.delete(whole.id)
        assertNull(session.thread(whole.id))
        assertEquals(1, session.openCount)
        scope.cancel()
    }

    @Test
    fun aLostAnswerIsSentAgainWithTheSameClientIdAndMakesOneComment() = runBlocking {
        val api = FakeCommentsApi()
        val session = session(api)
        session.refresh()
        api.failures.add(ApiException.Network(IOException("lost")))
        val made = session.send("一度だけ")
        val creates = api.calls.filter { it.startsWith("create") }
        assertEquals(listOf("create - - k1", "create - - k1"), creates)
        assertEquals(1, api.threads.size)
        assertEquals(made.id, api.threads.single().id)
        // Another comment: a new id.
        session.send("二つ目")
        assertTrue(api.calls.last { it.startsWith("create") }.endsWith("k2"))
        scope.cancel()
    }

    @Test
    fun openingTheSheetReadsUpToTheNewestCommentOnlyWhenSomethingIsUnread() = runBlocking {
        val api = FakeCommentsApi()
        api.threads.add(thread("t1", 2, at = "2026-12-04T01:00:00Z"))
        api.threads.add(thread("t2", 5, at = "2026-12-04T03:00:00Z"))
        val session = session(api)
        session.refresh()
        assertFalse(session.markRead()) // nothing unread: nothing sent
        assertTrue(api.calls.none { it.startsWith("read") })
        api.unread = 2
        session.refresh()
        assertTrue(session.unread)
        assertTrue(session.markRead())
        assertEquals("read 2026-12-04T03:00:00Z", api.calls.first { it.startsWith("read") })
        assertFalse(session.unread) // read again after: the bar's dot goes
        // Already read that far: not again.
        api.unread = 1
        session.refresh()
        assertFalse(session.markRead())
        scope.cancel()
    }

    @Test
    fun aServerWithoutCommentsHidesThemAndAFailureKeepsWhatWasShown() = runBlocking {
        val api = FakeCommentsApi()
        val session = session(api)
        api.threads.add(thread("t1", 2))
        session.refresh()
        api.failures.add(ApiException.Network(IOException("offline")))
        assertFalse(session.refresh())
        assertNotNull(session.failed)
        assertEquals(1, session.data!!.threads.size) // still shown
        assertTrue(session.supported)
        // The page is gone (page_not_found): a failure, comments still supported.
        api.failures.add(ApiException.Api(404, "page_not_found", "gone"))
        session.refresh()
        assertTrue(session.supported)
        // A server before M226: its 404 is not page_not_found.
        api.failures.add(ApiException.Api(404, "http_404", "Not Found"))
        session.refresh()
        assertFalse(session.supported)
        assertFalse(session.refresh()) // asked no more
        assertEquals(3, api.calls.count { it == "list" } - 1)
        scope.cancel()
    }

    // --- events, pushes, activity ----------------------------------------------------------------------------

    @Test
    fun theEventsMoveTheOpenPageAndSayAComment() = runBlocking {
        val server = FakeServer()
        val alice = server.addUser("alice")
        val bob = server.addUser("bob")
        val store = Store()
        val engineScope = CoroutineScope(SupervisorJob() + Dispatchers.Unconfined)
        val engine = SyncEngine(server.api(bob.id), server.connector(bob.id), "ws://fake", store, { "token" }, engineScope, EngineOptions(reconnectMinMs = 0, sleep = {}, random = { 0.5 }))
        engine.isActive = { false }
        val said = ArrayList<WikiCommented>()
        engine.onWikiCommented = { said.add(it) }
        engine.start()
        repeat(20) { engine.idle(); yield() }
        server.emitUserEvent(setOf(bob.id), "wiki.comments.changed", buildJsonObject { put("page_id", "P1"); put("thread_id", "t1"); put("open_count", 2) })
        repeat(20) { engine.idle(); yield() }
        assertEquals(1L, engine.wiki.commentsSignal.value["p1"])
        val data = buildJsonObject {
            put("page_id", "p1"); put("thread_id", "t1"); put("comment_id", "c1"); put("title", "手順"); put("by_user_id", alice.id); put("reason", "mention")
        }
        server.emitUserEvent(setOf(bob.id), "wiki.commented", data)
        repeat(20) { engine.idle(); yield() }
        assertEquals(listOf(WikiCommented("p1", "t1", "c1", "手順", alice.id, "mention")), said)
        // My own comment (another device of mine) is not said.
        server.emitUserEvent(setOf(bob.id), "wiki.commented", JsonObject(data + ("by_user_id" to kotlinx.serialization.json.JsonPrimitive(bob.id))))
        repeat(20) { engine.idle(); yield() }
        assertEquals(1, said.size)
        engine.stop()
        engineScope.cancel()
    }

    @Test
    fun aCommentPushOpensItsThreadAndIsOnePerThread() {
        val push = PushMessage.parse(
            mapOf(
                "kind" to "page", "page_id" to "p1", "comment_thread_id" to "t1", "title" to "ドキュメント",
                "body" to "佐藤 が「手順」にコメントしました：確認を", "collapse_key" to "page_comment:t1",
            ),
        )!!
        assertTrue(push.isPage)
        assertTrue(push.shown)
        assertEquals("t1", push.commentThreadId)
        assertEquals("page_comment:t1", push.notificationKey)
        assertEquals("page_comment:t2", push.copy(collapseKey = null, commentThreadId = "t2").notificationKey)
        // An older server's page push: the page only.
        val older = PushMessage.parse(mapOf("kind" to "page", "page_id" to "p1", "title" to "t", "body" to "b"))!!
        assertNull(older.commentThreadId)
        assertEquals("page:p1", older.notificationKey)
    }

    @Test
    fun aCommentActivityItemSaysWhoAndOpensTheThread() {
        val json = """{"kind":"page_comment","at":"2026-12-04T01:00:00Z","message":null,"actor_ids":["u2"],
            "page":{"item_id":"i1","page_id":"p1","title":"手順","icon":null,"excerpt":"確認をお願いします","rev_id":null,"level":null,"thread_id":"t1","comment_id":"c1"}}"""
        val item = Codec.snake.decodeFromString(ActivityItem.serializer(), json)
        assertTrue(item.isShown)
        assertEquals("page_comment:i1", item.key)
        val name = { id: String -> if (id == "u2") "佐藤" else null }
        assertEquals("佐藤 が「手順」にコメントしました", ActivityText.lead(item, name))
        assertEquals(ActivityTarget.Page("p1", "t1"), ActivityText.target(item))
        assertEquals("確認をお願いします", ActivityText.excerpt(item, emptySet()) { "" })
        // A mention's item keeps opening the page only.
        assertEquals(ActivityTarget.Page("p1"), ActivityText.target(item.copy(kind = "page_mention")))
        assertFalse(item.copy(page = null).isShown)
        assertTrue("include=page_comment" in jp.chikuwachat.android.api.ActivityInclude.query("include"))
    }

    @Test
    fun theCommentsAnswerIsReadLeniently() {
        // Fields the phone does not know are skipped; missing optional ones default.
        val out = Codec.snake.decodeFromString(CommentsOut.serializer(), """{"page_id":"p1","threads":[{"id":"t1","comments":[{"id":"t1","thread_id":"t1","author_id":"u1"}],"x":1}]}""")
        assertEquals(0, out.unreadCount)
        assertEquals("", out.threads.single().comments.single().body)
        val commented = Codec.snake.decodeFromJsonElement(WikiCommented.serializer(), buildJsonObject { put("page_id", "p1"); put("thread_id", "t1") })
        assertEquals("mention", commented.reason)
        assertTrue(JsonArray(emptyList()).isEmpty())
    }
}
