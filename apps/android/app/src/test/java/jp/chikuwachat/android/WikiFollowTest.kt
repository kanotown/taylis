package jp.chikuwachat.android

import jp.chikuwachat.android.api.ActivityInclude
import jp.chikuwachat.android.api.ActivityItem
import jp.chikuwachat.android.api.ActivityPage
import jp.chikuwachat.android.api.ActivitySummaryOut
import jp.chikuwachat.android.api.ApiClient
import jp.chikuwachat.android.api.ApiException
import jp.chikuwachat.android.api.Codec
import jp.chikuwachat.android.api.FollowOut
import jp.chikuwachat.android.api.PageOut
import jp.chikuwachat.android.api.WikiCommented
import jp.chikuwachat.android.api.WikiNotice
import jp.chikuwachat.android.api.WikiTreeOut
import jp.chikuwachat.android.sync.ActivityApi
import jp.chikuwachat.android.sync.CanvasSaveStatus
import jp.chikuwachat.android.sync.CanvasSaverOptions
import jp.chikuwachat.android.sync.EngineOptions
import jp.chikuwachat.android.sync.Store
import jp.chikuwachat.android.sync.SyncApi
import jp.chikuwachat.android.sync.SyncEngine
import jp.chikuwachat.android.sync.WikiApi
import jp.chikuwachat.android.sync.WikiHub
import jp.chikuwachat.android.sync.WikiPageSource
import jp.chikuwachat.android.ui.ActivityTarget
import jp.chikuwachat.android.ui.ActivityText
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.yield
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import okhttp3.Interceptor
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

/**
 * M228 (docs/WIKI.md §34.3-9, U8): フォローと「更新」 on Android — the page_update activity item (who edited, how many lines,
 * asked for with `include=page_update`, opens the page), ⋯ 「フォロー」 / 「フォローをやめる」 (PUT / DELETE …/follow, the open
 * page takes the answer), the follow state from the page's read (a 304 keeps it, the ETag carries `-f`), and the events:
 * wiki.follow.updated moves the open page's toggle, wiki.edited reads the activity again without saying anything.
 */
class WikiFollowTest {
    private val name = { id: String -> mapOf("u2" to "佐藤", "u3" to "鈴木", "u4" to "田中")[id] }

    private fun updateItem(actors: String, title: String = "手順", added: String = "12", removed: String = "3") = Codec.snake.decodeFromString(
        ActivityItem.serializer(),
        """{"kind":"page_update","at":"2026-12-04T01:00:00Z","message":null,"actor_ids":[$actors],"id":"i1","read":false,
            "page":{"item_id":"i1","page_id":"p1","title":"$title","icon":"📘","excerpt":"","rev_id":"r9","level":null,"thread_id":null,
            "comment_id":null,"from_rev_id":"r5","lines_added":$added,"lines_removed":$removed}}""",
    )

    // --- the activity item ------------------------------------------------------------------------------------------

    @Test
    fun anUpdateItemSaysWhoEditedTheLinesAndOpensThePage() {
        val item = updateItem("\"u2\"")
        assertTrue(item.isShown)
        assertEquals("page_update:i1", item.key)
        assertEquals(ActivityPage("i1", "p1", "手順", "📘", "", "r9", null, null, null, "r5", 12, 3), item.page)
        assertEquals("佐藤 が「手順」を編集しました", ActivityText.lead(item, name))
        assertEquals("佐藤 が「手順」を編集しました", ActivityText.headline(item, name))
        // The second line is the lines the saves changed (an erased excerpt does not blank it: it has none).
        assertEquals("+12 −3 行", ActivityText.excerpt(item, emptySet()) { "" })
        assertEquals("+12 −3 行", ActivityText.excerpt(item, setOf("i1")) { "" })
        // It opens the page (no thread), from 「ドキュメント」.
        assertEquals(ActivityTarget.Page("p1", null), ActivityText.target(item))
        assertEquals(ActivityTarget.Page("p1", null), ActivityText.target(item.copy(page = item.page!!.copy(threadId = "t1"))))
        assertEquals("ドキュメント", ActivityText.where(item, ""))
        // An item without its page is not shown.
        assertFalse(item.copy(page = null).isShown)
    }

    @Test
    fun severalPeopleAnUntitledPageAndNoLines() {
        // Everyone who saved, the newest first: 「佐藤 ほか 2 人が」.
        assertEquals("佐藤 ほか 2 人が「手順」を編集しました", ActivityText.lead(updateItem("\"u2\",\"u3\",\"u4\""), name))
        assertEquals("佐藤 ほか 1 人が「手順」を編集しました", ActivityText.lead(updateItem("\"u2\",\"u3\""), name))
        // An untitled page is 「無題」; someone unknown 「誰か」.
        assertEquals("佐藤 が「無題」を編集しました", ActivityText.lead(updateItem("\"u2\"", title = ""), name))
        assertEquals("誰か が「手順」を編集しました", ActivityText.lead(updateItem("\"u9\""), name))
        // No line changed (a title only), or an older server's item without the numbers: no second line.
        assertEquals("", ActivityText.excerpt(updateItem("\"u2\"", added = "0", removed = "0"), emptySet()) { "x" })
        assertEquals("", ActivityText.excerpt(updateItem("\"u2\"", added = "null", removed = "null"), emptySet()) { "x" })
        assertEquals("+0 −4 行", ActivityText.excerpt(updateItem("\"u2\"", added = "0", removed = "4"), emptySet()) { "" })
        // The other page kinds keep their own words and excerpt.
        val comment = updateItem("\"u2\"").let { it.copy(kind = "page_comment", page = it.page!!.copy(excerpt = "確認を")) }
        assertEquals("佐藤 が「手順」にコメントしました", ActivityText.lead(comment, name))
        assertEquals("確認を", ActivityText.excerpt(comment, emptySet()) { "" })
    }

    @Test
    fun theWordsInEnglishAndChinese() {
        val en = XmlStrings.load("values-en").strings
        val zh = XmlStrings.load("values-b+zh+Hans").strings
        assertEquals("Sato edited “Plan”", String.format(en.getValue("docs_page_edited"), "Sato", "Plan"))
        assertEquals("Sato and 2 others edited “Plan”", String.format(en.getValue("docs_page_edited_others"), "Sato", 2, "Plan"))
        assertEquals("+12 −3 lines", String.format(en.getValue("docs_page_edited_lines"), 12, 3))
        assertEquals("佐藤 编辑了“计划”", String.format(zh.getValue("docs_page_edited"), "佐藤", "计划"))
        assertEquals("佐藤 等 2 人编辑了“计划”", String.format(zh.getValue("docs_page_edited_others"), "佐藤", 2, "计划"))
        assertEquals("+12 −3 行", String.format(zh.getValue("docs_page_edited_lines"), 12, 3))
        assertEquals(listOf("Follow", "Unfollow", "Following this page", "Unfollowed"), listOf("docs_follow", "docs_unfollow", "docs_follow_done", "docs_unfollow_done").map(en::getValue))
        assertEquals(listOf("关注", "取消关注", "已关注此页面", "已取消关注"), listOf("docs_follow", "docs_unfollow", "docs_follow_done", "docs_unfollow_done").map(zh::getValue))
        val ja = XmlStrings.load("values").strings
        assertEquals(listOf("フォロー", "フォローをやめる", "このページをフォローしました", "フォローをやめました"), listOf("docs_follow", "docs_unfollow", "docs_follow_done", "docs_unfollow_done").map(ja::getValue))
    }

    @Test
    fun everyActivityCallAsksForUpdates() {
        assertTrue("page_update" in ActivityInclude.VALUES)
        assertTrue("include=page_update" in ActivityInclude.query("include"))
        assertTrue("include=page_comment" in ActivityInclude.query("include")) // M227's stays
    }

    @Test
    fun theAnswersAreReadLeniently() {
        // An older server's page has no `following`: not followed. A newer one says it.
        val older = Codec.snake.decodeFromString(PageOut.serializer(), """{"id":"p1","title":"手順","version":3}""")
        assertFalse(older.following)
        assertTrue(Codec.snake.decodeFromString(PageOut.serializer(), """{"id":"p1","version":3,"following":true,"later":1}""").following)
        assertEquals(FollowOut("p1", true, "auto"), Codec.snake.decodeFromString(FollowOut.serializer(), """{"page_id":"p1","following":true,"reason":"auto"}"""))
        assertEquals(FollowOut("p1", false, null), Codec.snake.decodeFromString(FollowOut.serializer(), """{"page_id":"p1","following":false,"reason":null}"""))
        // An item's page before M228: no lines, no first version.
        val page = Codec.snake.decodeFromString(ActivityPage.serializer(), """{"item_id":"i1","page_id":"p1","title":"t"}""")
        assertNull(page.fromRevId)
        assertNull(page.linesAdded)
        assertEquals("", ActivityText.pageEditedLines(page))
        // wiki.commented's new reason "follow" reads like the others.
        val commented = Codec.snake.decodeFromJsonElement(WikiCommented.serializer(), buildJsonObject { put("page_id", "p1"); put("thread_id", "t1"); put("reason", "follow") })
        assertEquals("follow", commented.reason)
    }

    // --- the endpoints as sent --------------------------------------------------------------------------------------

    @Test
    fun theToggleIsPutAndDeleteOnFollow() = runBlocking {
        val seen = ArrayList<String>()
        val http = OkHttpClient.Builder().addInterceptor(Interceptor { chain ->
            val request = chain.request()
            seen.add("${request.method} ${request.url.encodedPath}")
            val body = if (request.method == "PUT") """{"page_id":"p1","following":true,"reason":"manual"}""" else """{"page_id":"p1","following":false,"reason":null}"""
            Response.Builder().request(request).protocol(Protocol.HTTP_1_1).code(if (request.method == "PUT") 201 else 200).message("stub")
                .body(body.toResponseBody("application/json".toMediaType())).build()
        }).build()
        val api = ApiClient("http://server", http).also { it.accessToken = "t" }
        assertEquals(FollowOut("p1", true, "manual"), api.followWikiPage("p1"))
        assertEquals("PUT /api/v1/wiki/pages/p1/follow", seen.last())
        assertEquals(FollowOut("p1", false, null), api.unfollowWikiPage("p1"))
        assertEquals("DELETE /api/v1/wiki/pages/p1/follow", seen.last())
    }

    // --- the follow state of an open page ---------------------------------------------------------------------------

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Unconfined)
    private var ids = 0

    private fun hub(api: FakeWikiApi, timers: ManualTimers) =
        WikiHub(api, Store(MemoryPersistence()), scope, CanvasSaverOptions(newId = { "k${++ids}" }, timers = timers, now = { 1_000L }), changesDelayMs = 0)

    @Test
    fun theEtagSaysWhetherIFollowAndA304KeepsIt() {
        assertEquals("\"v12-edit\"", WikiPageSource.etag(12, "edit", following = false))
        assertEquals("\"v12-edit-f\"", WikiPageSource.etag(12, "edit", following = true))

        val api = FakeWikiApi().apply { tree = WikiTreeOut(listOf(page("p1")), 1); body = "# 手順\n"; following = true }
        val timers = ManualTimers()
        val hub = hub(api, timers)
        val (saver, _, release) = hub.hold("p1")
        saver!!
        assertEquals("page p1 -", api.calls.last())
        assertTrue(hub.isFollowing("p1"))
        // Read again (a reconnect): If-None-Match with `-f`, the server's ETag matches (304) and the state stays.
        saver.online()
        timers.advance(0)
        assertEquals("page p1 \"v1-edit-f\"", api.calls.last())
        assertTrue(hub.isFollowing("p1"))
        // A save's answer has no follow state: what was known stays.
        saver.edit("# 手順\n1. 予約する")
        timers.advance(2_000)
        assertEquals(CanvasSaveStatus.SAVED, saver.status)
        assertTrue(hub.isFollowing("p1"))
        // Another device unfollowed while this one missed the event: the ETag no longer matches, the page is read (200).
        api.following = false
        saver.online()
        timers.advance(0)
        assertEquals("page p1 \"v2-edit-f\"", api.calls.last())
        assertFalse(hub.isFollowing("p1"))
        saver.online()
        timers.advance(0)
        assertEquals("page p1 \"v2-edit\"", api.calls.last())
        release()
    }

    @Test
    fun theToggleSendsPutOrDeleteAndThePageTakesTheAnswer() = runBlocking {
        val api = FakeWikiApi().apply { tree = WikiTreeOut(listOf(page("p1")), 1); body = "本文" }
        val timers = ManualTimers()
        val hub = hub(api, timers)
        val (_, source, release) = hub.hold("p1")
        assertFalse(hub.isFollowing("p1"))
        val before = hub.version.value

        assertEquals(FollowOut("p1", true, "manual"), hub.setFollowing("p1", true))
        assertEquals(listOf("PUT p1"), api.followCalls)
        assertTrue(hub.isFollowing("p1"))
        assertTrue(source!!.page.value!!.following)
        assertTrue(hub.version.value > before) // the screen draws ⋯ again

        assertEquals(FollowOut("p1", false, null), hub.setFollowing("p1", false))
        assertEquals(listOf("PUT p1", "DELETE p1"), api.followCalls)
        assertFalse(hub.isFollowing("p1"))

        // A refusal is the caller's to show; the state stays as it was.
        api.followFailures.add(ApiException.Api(404, "page_not_found", "Page not found"))
        try {
            hub.setFollowing("p1", true)
            fail("the refusal is thrown")
        } catch (e: ApiException.Api) {
            assertEquals("page_not_found", e.code)
        }
        assertFalse(hub.isFollowing("p1"))

        // wiki.follow.updated (another device, or a comment written here): the open page follows; a page not open is nothing.
        hub.followUpdated("p1", true)
        assertTrue(hub.isFollowing("p1"))
        hub.followUpdated("P1", false)
        assertFalse(hub.isFollowing("p1"))
        hub.followUpdated("elsewhere", true)
        assertFalse(hub.isFollowing("elsewhere"))
        // And the next read's ETag says so (304: nothing read twice).
        api.following = false
        hub.current("p1")!!.online()
        timers.advance(0)
        assertEquals("page p1 \"v1-edit\"", api.calls.last())
        release()
    }

    // --- the events through the engine -----------------------------------------------------------------------------

    /** The pretend server's sync and activity endpoints with the pretend wiki's (the engine's hub reads pages there). */
    private class WithWiki(sync: FakeServer.Api, wiki: FakeWikiApi) : SyncApi by sync, ActivityApi by sync, WikiApi by wiki

    private suspend fun settle(engine: SyncEngine) { repeat(20) { engine.idle(); yield() } }

    @Test
    fun followUpdatedMovesTheOpenPageAndAnEditReadsTheActivityWithoutSayingIt() = runBlocking {
        val server = FakeServer()
        val alice = server.addUser("alice")
        val bob = server.addUser("bob")
        server.activity[bob.id] = ActivitySummaryOut("2026-12-04T00:00:00Z", 0, false)
        val wiki = FakeWikiApi().apply { body = "本文" }
        val sync = server.api(bob.id)
        val store = Store()
        val engineScope = CoroutineScope(SupervisorJob() + Dispatchers.Unconfined)
        val engine = SyncEngine(
            WithWiki(sync, wiki), server.connector(bob.id), "ws://fake", store, { "token" }, engineScope,
            EngineOptions(sleep = {}, reconnectMinMs = 0, random = { 0.5 }, canvasSave = CanvasSaverOptions(timers = ManualTimers())),
        )
        engine.isActive = { false }
        val notices = ArrayList<WikiNotice>()
        val commented = ArrayList<WikiCommented>()
        engine.onWikiNotice = { notice, _ -> notices.add(notice) }
        engine.onWikiCommented = { commented.add(it) }
        engine.start(); settle(engine)
        val (_, _, release) = engine.wiki.hold("p1")
        assertFalse(engine.wiki.isFollowing("p1"))

        server.emitUserEvent(setOf(bob.id), "wiki.follow.updated", buildJsonObject { put("page_id", "p1"); put("following", true) })
        settle(engine)
        assertTrue(engine.wiki.isFollowing("p1"))
        server.emitUserEvent(setOf(bob.id), "wiki.follow.updated", buildJsonObject { put("page_id", "p1"); put("following", false) })
        settle(engine)
        assertFalse(engine.wiki.isFollowing("p1"))
        // A malformed one changes nothing.
        server.emitUserEvent(setOf(bob.id), "wiki.follow.updated", buildJsonObject { put("page_id", "p1") })
        settle(engine)
        assertFalse(engine.wiki.isFollowing("p1"))

        // wiki.edited: my page_update item was written — the badge and the list read again, and nothing is said (U8).
        val revision = store.activityRevision
        server.activity[bob.id] = ActivitySummaryOut("2026-12-04T00:00:00Z", 1, false)
        server.emitUserEvent(setOf(bob.id), "wiki.edited", buildJsonObject {
            put("page_id", "p1"); put("item_id", "i1"); put("title", "手順"); put("by_user_id", alice.id)
        })
        engine.flushActivity(); settle(engine)
        assertEquals(revision + 1, store.activityRevision)
        assertEquals(1, sync.activitySummaryCalls)
        assertEquals(ActivitySummaryOut("2026-12-04T00:00:00Z", 1, false), store.activity)
        assertTrue(notices.isEmpty())
        assertTrue(commented.isEmpty())

        // A comment on a page I follow (reason "follow") is said like the others.
        server.emitUserEvent(setOf(bob.id), "wiki.commented", buildJsonObject {
            put("page_id", "p1"); put("thread_id", "t1"); put("title", "手順"); put("by_user_id", alice.id); put("reason", "follow")
        })
        settle(engine)
        assertEquals("follow", commented.single().reason)
        release()
        engine.stop()
        engineScope.cancel()
    }
}
