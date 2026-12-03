package jp.chikuwachat.android

import jp.chikuwachat.android.api.ApiException
import jp.chikuwachat.android.api.PageItem
import jp.chikuwachat.android.api.RecentPage
import jp.chikuwachat.android.api.WikiBootstrap
import jp.chikuwachat.android.api.WikiChangesOut
import jp.chikuwachat.android.api.WikiTreeOut
import jp.chikuwachat.android.sync.CanvasSaverOptions
import jp.chikuwachat.android.sync.Store
import jp.chikuwachat.android.sync.WikiHub
import jp.chikuwachat.android.sync.WikiRecent
import jp.chikuwachat.android.ui.Jump
import jp.chikuwachat.android.ui.MainNav
import jp.chikuwachat.android.ui.MainTab
import jp.chikuwachat.android.ui.MainTabs
import jp.chikuwachat.android.ui.Route
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.Instant

/**
 * M224 (docs/WIKI.md §34.3-6): Docs pages on the jump screen (the local tree by jump-match.json's rule, with their
 * place), and 「最近」 — GET /wiki/recent merged with this device's visits, a page opened going first at once, and the
 * list following the feed, reconnects and sign-out.
 */
class WikiRecentTest {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Unconfined)

    private fun tree(vararg pages: PageItem): Map<String, PageItem> = pages.associateBy { it.id }

    private fun recent(id: String, visitedAt: String, title: String = id, kind: String = "page", template: Boolean = false, parent: String? = null) =
        RecentPage(id = id, parentId = parent, kind = kind, title = title, isTemplate = template, myLevel = "edit", visitedAt = visitedAt)

    // --- the jump screen's 「ドキュメント」 ----------------------------------------------------------------

    @Test
    fun pagesMatchByTitleInTheJumpOrder() {
        val pages = tree(
            page("a", title = "研究室の手順"), // contains 手順: 2
            page("b", title = "手順書"), // starts with it: 0
            page("c", title = "実験 手順"), // a word starts with it: 1
            page("d", title = "てじゅん"), // no match
            page("e", title = "手順"), // 0, sorts before 手順書 by title
            page("f", title = "会議"),
        )
        assertEquals(listOf("e", "b", "c", "a"), Jump.pages("手順", pages).map { it.id })
        // The rule's folding: katakana as hiragana, full-width as half-width, case.
        val folded = tree(page("k", title = "ゼミ資料"), page("m", title = "ＧＰＵ予約"))
        assertEquals(listOf("k"), Jump.pages("ぜみ", folded).map { it.id })
        assertEquals(listOf("m"), Jump.pages("gpu", folded).map { it.id })
        // An empty field lists none (the recent pages show instead).
        assertTrue(Jump.pages("  ", pages).isEmpty())
        // An untitled page is found as it shows: 「無題」.
        assertEquals(listOf("u"), Jump.pages("無題", tree(page("u", title = ""))).map { it.id })
    }

    @Test
    fun rowsAndTemplatesAreNeverOfferedAndAtMostEightShow() {
        val many = (1..12).map { page("p%02d".format(it), title = "議事録 $it") }
        val pages = tree(
            *many.toTypedArray(),
            page("row", title = "議事録の行", kind = "row"),
            page("tpl", title = "議事録").copy(isTemplate = true),
            page("db", title = "議事録DB", kind = "database"),
        )
        val found = Jump.pages("議事録", pages)
        assertEquals(Jump.MAX_PAGES, found.size)
        assertTrue(found.none { it.id == "row" || it.id == "tpl" })
        // All start with the query (0): by the normalized title in code-point order (" 1" < " 10" < " 2", and " " < "d").
        assertEquals(listOf("p01", "p10", "p11", "p12", "p02", "p03", "p04", "p05"), found.map { it.id })
        // A database is a page of the tree: offered like the others.
        assertEquals(listOf("db"), Jump.pages("議事録DB", pages).map { it.id })
    }

    @Test
    fun aPagesPathIsItsAncestorsFromTheLocalTree() {
        val lab = page("lab", title = "研究室")
        val howto = page("howto", parent = "lab", title = "手順")
        val gpu = page("gpu", parent = "howto", title = "GPU の予約")
        val untitled = page("blank", parent = "lab", title = "")
        val under = page("under", parent = "blank", title = "メモ")
        val orphan = page("orphan", parent = "unreadable", title = "孤児")
        val db = page("db", parent = "howto", title = "機器", kind = "database")
        val pages = tree(lab, howto, gpu, untitled, under, orphan, db)
        assertEquals("研究室 / 手順", Jump.pagePath(pages, gpu))
        assertEquals("研究室", Jump.pagePath(pages, howto))
        assertEquals("", Jump.pagePath(pages, lab))
        // An untitled ancestor shows as 「無題」; a parent not in the tree (one I cannot read) ends the path.
        assertEquals("研究室 / 無題", Jump.pagePath(pages, under))
        assertEquals("", Jump.pagePath(pages, orphan))
        // A database's row (not in the tree): its database, then the database's place.
        assertEquals("研究室 / 手順 / 機器", Jump.pagePath(pages, page("row", parent = "db", kind = "row")))
        // A cycle cannot loop.
        val loop = tree(page("x", parent = "y", title = "X"), page("y", parent = "x", title = "Y"))
        assertEquals("Y", Jump.pagePath(loop, loop.getValue("x")))
    }

    @Test
    fun aPagePickedOnTheJumpScreenOpensOverTheSearch() {
        val onSearch = MainTabs.tap(MainTabs.initial, MainTab.SEARCH).state
        val root = listOf(Route.SearchHome, Route.Search(jump = true))
        val picked = MainTabs.landPageFromJump(onSearch, "p1")
        assertEquals(MainTab.SEARCH, picked.selected)
        assertEquals(root + Route.DocPage("p1"), MainTabs.stack(picked))
        // Back: the jump screen as it was.
        assertEquals(root, MainTabs.stack(MainTabs.back(picked)))
        // A link in the page opens another over it.
        assertEquals(root + Route.DocPage("p1") + Route.DocPage("p2"), MainTabs.stack(MainTabs.update(picked) { MainNav.openPage(it, "p2") }))
        // A jump screen left over another tab: the page lands like its notification (over 「ドキュメント」 on the home tab).
        val home = MainTabs.landPageFromJump(MainTabs.initial, "p1")
        assertEquals(MainTabs.stack(MainTabs.landPage(MainTabs.initial, "p1")), MainTabs.stack(home))
        assertEquals(MainTab.HOME, home.selected)
    }

    // --- the list's rules --------------------------------------------------------------------------------

    @Test
    fun myVisitsHereKeepAPageOpenedAgainFirst() {
        val server = listOf(
            recent("b", "2026-12-04T10:00:00Z"),
            recent("a", "2026-12-04T09:55:00Z"),
            recent("c", "2026-12-04T09:00:00Z"),
        )
        // Nothing opened here: the server's order.
        assertEquals(listOf("b", "a", "c"), WikiRecent.merge(server, emptyMap()).map { it.id })
        // 「a」 opened again at 10:02 (the server's 10 minutes kept it at 09:55): first, with my time.
        val merged = WikiRecent.merge(server, mapOf("a" to Instant.parse("2026-12-04T10:02:00Z"), "c" to Instant.parse("2026-12-04T08:00:00Z")))
        assertEquals(listOf("a", "b", "c"), merged.map { it.id })
        assertEquals("2026-12-04T10:02:00Z", merged.first().visitedAt)
        // An older visit here changes nothing; a page the server left out (trash, unshared) stays out.
        assertEquals("2026-12-04T09:00:00Z", merged.last().visitedAt)
        assertEquals(listOf("b", "a"), WikiRecent.merge(server.take(2), mapOf("gone" to Instant.parse("2026-12-04T11:00:00Z"))).map { it.id })
        // Ties keep the server's order; a repeated id shows once; the limit holds.
        val ties = listOf(recent("x", "2026-12-04T10:00:00Z"), recent("y", "2026-12-04T10:00:00Z"), recent("x", "2026-12-04T09:00:00Z"))
        assertEquals(listOf("x", "y"), WikiRecent.merge(ties, emptyMap()).map { it.id })
        assertEquals(listOf("b"), WikiRecent.merge(server, emptyMap(), limit = 1).map { it.id })
        // An unreadable time sorts last.
        assertEquals(listOf("b", "z"), WikiRecent.merge(listOf(recent("z", "?"), recent("b", "2026-12-04T10:00:00Z")), emptyMap()).map { it.id })
    }

    @Test
    fun aPageOpenedGoesFirstOnce() {
        val list = listOf(recent("a", "2026-12-04T10:00:00Z"), recent("b", "2026-12-04T09:00:00Z"), recent("c", "2026-12-04T08:00:00Z"))
        val at = Instant.parse("2026-12-04T11:00:00Z")
        val moved = WikiRecent.visit(list, list[2].item, at)
        assertEquals(listOf("c", "a", "b"), moved.map { it.id })
        assertEquals("2026-12-04T11:00:00Z", moved.first().visitedAt)
        // A page not in the list yet comes first; the list keeps at most LIMIT.
        val full = (1..WikiRecent.LIMIT).map { recent("p$it", "2026-12-04T00:00:00Z") }
        val added = WikiRecent.visit(full, page("new", title = "新しい"), at)
        assertEquals(WikiRecent.LIMIT, added.size)
        assertEquals("new", added.first().id)
        assertEquals("新しい", added.first().title)
        assertEquals("p19", added.last().id)
        // What the lists show: the tree's row when it has the page (today's title), else the answer's.
        val shown = WikiRecent.shown(list, tree(page("b", title = "改名した")), WikiRecent.SHOWN)
        assertEquals(listOf("a", "改名した", "c"), shown.map { if (it.id == "b") it.title else it.id })
        assertEquals(2, WikiRecent.shown(list, emptyMap(), 2).size)
        // The feed's removed pages leave at once.
        assertEquals(listOf("a", "c"), WikiRecent.withoutRemoved(list, listOf("b"))!!.map { it.id })
        assertNull(WikiRecent.withoutRemoved(null, listOf("b")))
    }

    // --- the hub -----------------------------------------------------------------------------------------

    private var now = Instant.parse("2026-12-04T12:00:00Z").toEpochMilli()

    private fun hub(api: FakeWikiApi) =
        WikiHub(api, Store(MemoryPersistence()), scope, CanvasSaverOptions(now = { now }), changesDelayMs = 0)

    @Test
    fun theListIsReadWhenAskedAndAPageOpenedGoesFirstAtOnce() {
        val api = FakeWikiApi().apply { tree = WikiTreeOut(listOf(page("a", title = "A"), page("b", title = "B"), page("c", title = "C")), 5) }
        api.recent.addAll(listOf(recent("b", "2026-12-04T11:00:00Z"), recent("row1", "2026-12-04T10:00:00Z", kind = "row", parent = "c"), recent("tpl", "2026-12-04T09:00:00Z", template = true)))
        val hub = hub(api)
        hub.applyBootstrap(WikiBootstrap(5))
        // Nothing showed it yet: not read on connecting.
        assertNull(hub.recent)
        assertTrue(api.recentCalls.isEmpty())
        hub.reloadRecent()
        assertEquals(listOf(WikiRecent.LIMIT), api.recentCalls)
        // Rows and templates stay (Android opens both by id, like a favorite).
        assertEquals(listOf("b", "row1", "tpl"), hub.recent!!.map { it.id })

        // 「a」 opened (a page of the tree): first at once, before the server is asked again.
        hub.visited("a")
        assertEquals(listOf("a", "b", "row1", "tpl"), hub.recent!!.map { it.id })
        assertEquals("A", hub.recent!!.first().title)
        // 「tpl」 opened: it moves up, once.
        now += 60_000
        hub.visited("tpl")
        assertEquals(listOf("tpl", "a", "b", "row1"), hub.recent!!.map { it.id })

        // Read again while the server still has its older times (10 minutes): my visits keep the order.
        api.recent.add(0, recent("a", "2026-12-04T11:59:00Z"))
        hub.reloadRecent()
        assertEquals(listOf("tpl", "a", "b", "row1"), hub.recent!!.map { it.id })
    }

    @Test
    fun aPageThisDeviceDidNotKnowGoesFirstOnceRead() {
        val api = FakeWikiApi().apply { tree = WikiTreeOut(listOf(page("a")), 5); pageId = "row9" }
        api.recent.add(recent("a", "2026-12-04T11:00:00Z"))
        val hub = hub(api)
        hub.applyBootstrap(WikiBootstrap(5))
        hub.reloadRecent()
        // A row from a link: neither in the tree nor the list — it goes first once its read answers (the fake reads at once).
        hub.visited("row9")
        val release = hub.hold("row9").third
        assertEquals(listOf("row9", "a"), hub.recent!!.map { it.id })
        assertEquals("マニュアル", hub.recent!!.first().title)
        release()
    }

    @Test
    fun theListFollowsTheFeedReconnectsAndSignOut() {
        val api = FakeWikiApi().apply { tree = WikiTreeOut(listOf(page("a"), page("b"), page("c")), 5) }
        api.recent.addAll(listOf(recent("a", "2026-12-04T11:00:00Z"), recent("b", "2026-12-04T10:00:00Z"), recent("c", "2026-12-04T09:00:00Z")))
        val hub = hub(api)
        hub.applyBootstrap(WikiBootstrap(5))
        hub.reloadRecent()
        assertEquals(1, api.recentCalls.size)

        // A failed read keeps the list as it is.
        api.recentFailures.add(ApiException.Network(java.io.IOException("offline")))
        hub.reloadRecent()
        assertEquals(listOf("a", "b", "c"), hub.recent!!.map { it.id })

        // The feed removes 「b」: it leaves at once (even before the server answers again), then the list is read again.
        api.recentFailures.add(ApiException.Network(java.io.IOException("offline")))
        api.changes[5] = WikiChangesOut(removed = listOf("b"), cursor = 6)
        hub.changed(6)
        assertEquals(listOf("a", "c"), hub.recent!!.map { it.id })
        assertEquals(3, api.recentCalls.size)
        api.recent.removeAll { it.id == "b" }

        // Reconnecting reads it again once it was read.
        api.recent.removeAll { it.id == "c" }
        api.recent.add(0, recent("c", "2026-12-04T11:30:00Z"))
        hub.applyBootstrap(WikiBootstrap(6))
        assertEquals(4, api.recentCalls.size)
        assertEquals(listOf("c", "a"), hub.recent!!.map { it.id })

        // Signed out: nothing of it stays for the next account.
        hub.stop()
        assertNull(hub.recent)
        // A server without 「ドキュメント」: nothing is asked.
        val none = hub(FakeWikiApi())
        none.applyBootstrap(null)
        none.reloadRecent()
        assertNull(none.recent)
    }

    @Test
    fun aServerWithoutDocsDropsTheList() {
        val api = FakeWikiApi().apply { tree = WikiTreeOut(listOf(page("a")), 5) }
        api.recent.add(recent("a", "2026-12-04T11:00:00Z"))
        val hub = hub(api)
        hub.applyBootstrap(WikiBootstrap(5))
        hub.reloadRecent()
        assertEquals(1, hub.recent!!.size)
        hub.applyBootstrap(null)
        assertNull(hub.recent)
        hub.reloadRecent()
        assertEquals(1, api.recentCalls.size)
    }
}
