package jp.chikuwachat.android

import jp.chikuwachat.android.api.Codec
import jp.chikuwachat.android.api.PageActivityPage
import jp.chikuwachat.android.api.PageInfoOut
import jp.chikuwachat.android.api.PageItem
import jp.chikuwachat.android.api.PageRevisionOut
import jp.chikuwachat.android.api.PageRevisionPage
import jp.chikuwachat.android.api.WikiAccessChange
import jp.chikuwachat.android.api.WikiAccessOut
import jp.chikuwachat.android.api.WikiEffectiveGrant
import jp.chikuwachat.android.api.WikiMoveOut
import jp.chikuwachat.android.sync.MoveDecision
import jp.chikuwachat.android.sync.MoveTarget
import jp.chikuwachat.android.sync.WikiManage
import jp.chikuwachat.android.ui.revisionKindLabel
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * M225 (docs/WIKI.md §34.3-7, §34.6 U7): what a phone may do to a page besides its text — who may restore a version,
 * move a page or put it in the trash (a lock stops them, §33.4), the 「移動先」 choices and places (the desktop's
 * `moveTargets` / `endOf`), when a move asks first (the dry run's changes), the sharing list's order, and the shapes
 * the server answers (history, move, access, info, activity).
 */
class WikiManageTest {
    private fun tree(vararg pages: PageItem): Map<String, PageItem> = pages.associateBy { it.id }

    // --- rights -----------------------------------------------------------------------------------------------------

    @Test
    fun historyRightsFollowTheLevelAndTheLock() {
        assertTrue(WikiManage.canRestoreVersion("edit", locked = false))
        assertTrue(WikiManage.canRestoreVersion("full", locked = false))
        assertFalse(WikiManage.canRestoreVersion("view", locked = false))
        // A locked page refuses a restore (409 wiki_page_locked), full access too.
        assertFalse(WikiManage.canRestoreVersion("full", locked = true))
        // Naming a version is not the page's content: a lock does not stop it; view may not.
        assertTrue(WikiManage.canLabelVersion("edit"))
        assertFalse(WikiManage.canLabelVersion("view"))
        // Erasing a version's body is full access's (audited).
        assertTrue(WikiManage.canEraseVersion("full"))
        assertFalse(WikiManage.canEraseVersion("edit"))
    }

    @Test
    fun trashAndMoveNeedFullAccessAndNoLock() {
        assertTrue(WikiManage.canTrash("full", locked = false, kind = "page"))
        assertTrue(WikiManage.canTrash("full", locked = false, kind = "database"))
        assertFalse(WikiManage.canTrash("edit", locked = false, kind = "page"))
        assertFalse(WikiManage.canTrash("view", locked = false, kind = "page"))
        // A locked page does not go to the trash on its own (with its parent it does: that is the server's).
        assertFalse(WikiManage.canTrash("full", locked = true, kind = "page"))
        // A row goes with edit (rows are added and changed with edit), never a locked row.
        assertTrue(WikiManage.canTrash("edit", locked = false, kind = "row"))
        assertFalse(WikiManage.canTrash("view", locked = false, kind = "row"))
        assertFalse(WikiManage.canTrash("full", locked = true, kind = "row"))

        assertTrue(WikiManage.canMove("full", locked = false, kind = "page", isTemplate = false))
        assertTrue(WikiManage.canMove("full", locked = false, kind = "database", isTemplate = false))
        assertFalse(WikiManage.canMove("edit", locked = false, kind = "page", isTemplate = false))
        assertFalse(WikiManage.canMove("full", locked = true, kind = "page", isTemplate = false))
        assertFalse(WikiManage.canMove("full", locked = false, kind = "row", isTemplate = false))
        assertFalse(WikiManage.canMove("full", locked = false, kind = "page", isTemplate = true))

        // The icon is the page's look: edit, not locked.
        assertTrue(WikiManage.canChangeIcon("edit", locked = false))
        assertFalse(WikiManage.canChangeIcon("edit", locked = true))
        assertFalse(WikiManage.canChangeIcon("view", locked = false))

        // Deleting from the trash for good is an administrator's.
        assertTrue(WikiManage.canPurge("admin"))
        assertFalse(WikiManage.canPurge("member"))
        assertFalse(WikiManage.canPurge(null))
    }

    // --- 「移動先」 ----------------------------------------------------------------------------------------------

    private val lab = tree(
        page("a", title = "研究室", level = "full", position = "a"),
        page("b", parent = "a", title = "マニュアル", level = "full", position = "a"),
        page("c", parent = "b", title = "計算機", level = "edit", position = "a"),
        page("d", parent = "a", title = "議事録", level = "edit", position = "b"),
        page("e", title = "読むだけ", level = "view", position = "b"),
        page("f", title = "研究ノート", level = "edit", private = true, position = "c"),
        page("g", title = "論文", level = "edit", kind = "database", position = "d"),
        page("h", parent = "d", title = "2026 年度", level = "edit", position = "a"),
    )

    @Test
    fun targetsArePagesICanEditOutsideTheMovedSubtree() {
        // Moving マニュアル (under 研究室): not itself or 計算機 below it, not 研究室 where it is, not a page I only read,
        // not a database.
        val ids = WikiManage.targets(lab, "b", "").map { it.page.id }.toSet()
        assertEquals(setOf("d", "f", "h"), ids)
        // With the titles above each (root first).
        assertEquals(listOf("研究室", "議事録"), WikiManage.targets(lab, "b", "").first { it.page.id == "h" }.path)
        // A template is never a place.
        val withTemplate = lab + ("t" to page("t", title = "テンプレ", level = "full").copy(isTemplate = true))
        assertFalse(WikiManage.targets(withTemplate, "b", "").any { it.page.id == "t" })
    }

    @Test
    fun targetsMatchEveryWordInTheTitleOrAbove() {
        // 「研究」 is in 研究ノート's title and in 2026 年度's and 議事録's path: the title's own match first.
        assertEquals(listOf("f", "d", "h"), WikiManage.targets(lab, "b", "研究").map { it.page.id })
        // Every word must be there (title or path); case and width folded.
        assertEquals(listOf("h"), WikiManage.targets(lab, "b", "議事録 ２０２６").map { it.page.id })
        assertTrue(WikiManage.targets(lab, "b", "存在しない").isEmpty())
    }

    @Test
    fun theTopLevelIsOfferedOnlyWhenItIsAMove() {
        assertTrue(WikiManage.offersTopLevel(lab, "b", "member", ""))
        // Already at the top, a guest (§4.4), or while searching: not offered.
        assertFalse(WikiManage.offersTopLevel(lab, "a", "member", ""))
        assertFalse(WikiManage.offersTopLevel(lab, "b", "guest", ""))
        assertFalse(WikiManage.offersTopLevel(lab, "b", "member", "議事"))
    }

    @Test
    fun thePlaceIsTheEndOfTheNewParentOrTheTopOfItsSection() {
        // Under 議事録: after its last child (2026 年度).
        assertEquals(MoveTarget("d", afterId = "h"), WikiManage.endOf(lab, "b", "d"))
        // Under a page with no children: no neighbour.
        assertEquals(MoveTarget("f"), WikiManage.endOf(lab, "b", "f"))
        // To the top level: first among the shared roots (the desktop's drop on the 「共有」 heading).
        assertEquals(MoveTarget(null, beforeId = "a"), WikiManage.endOf(lab, "b", null))
        // A private page goes first among the private roots (研究ノート here).
        assertEquals(MoveTarget(null, beforeId = "f"), WikiManage.endOf(lab + ("p" to page("p", parent = "a", private = true)), "p", null))
        // With no root of its section, no neighbour.
        assertEquals(MoveTarget(null), WikiManage.endOf(tree(page("x", parent = "y", private = true), page("y", title = "共有")), "x", null))
    }

    @Test
    fun theMoveBodyNamesTheTopLevelAndHowToMove() {
        assertEquals(
            """{"parent_id":null,"before_id":"a","keep_access":false,"dry_run":true}""",
            WikiManage.moveBody(MoveTarget(null, beforeId = "a"), keepAccess = false, dryRun = true).toString(),
        )
        assertEquals(
            """{"parent_id":"d","after_id":"h","keep_access":true,"dry_run":false}""",
            WikiManage.moveBody(MoveTarget("d", afterId = "h"), keepAccess = true, dryRun = false).toString(),
        )
    }

    @Test
    fun aMoveAsksOnlyWhenSomeonesAccessChanges() {
        assertEquals(MoveDecision.MoveNow, WikiManage.decide(WikiMoveOut(dryRun = true)))
        val everyoneGains = WikiAccessChange("workspace", null, null, "edit")
        val guestLoses = WikiAccessChange("user", "u9", "view", null)
        val ownerLowered = WikiAccessChange("user", "u1", "full", "edit")
        val asked = WikiManage.decide(WikiMoveOut(dryRun = true, changes = listOf(everyoneGains, guestLoses, ownerLowered)))
        assertEquals(MoveDecision.Confirm(listOf(everyoneGains), listOf(guestLoses, ownerLowered), managerLost = false), asked)
        // Nobody with full access would be left: asked even without a change listed (only keep_access works).
        assertEquals(MoveDecision.Confirm(emptyList(), emptyList(), managerLost = true), WikiManage.decide(WikiMoveOut(dryRun = true, managerLost = true)))
    }

    // --- sharing (read only) ---------------------------------------------------------------------------------------

    @Test
    fun theSharingListIsEveryoneGroupsThenPeopleStrongerFirst() {
        val entries = listOf(
            WikiEffectiveGrant("user", "u2", "edit", "p1", inherited = false),
            WikiEffectiveGrant("group", "g1", "view", null, inherited = true),
            WikiEffectiveGrant("user", "u1", "full", "root", inherited = true, sourceTitle = "研究室"),
            WikiEffectiveGrant("workspace", null, "edit", "root", inherited = true, sourceTitle = "研究室"),
            WikiEffectiveGrant("user", "u3", "edit", "p1", inherited = false),
        )
        val names = mapOf("u1" to "加納", "u2" to "海老", "u3" to "伊藤", "g1" to "M2")
        val sorted = WikiManage.sortedEntries(entries) { names[it.principalId] ?: "全員" }
        assertEquals(listOf("workspace:", "group:g1", "user:u1", "user:u3", "user:u2"), sorted.map { WikiManage.principalKey(it.principalType, it.principalId) })
    }

    // --- the tree on this device ------------------------------------------------------------------------------------

    @Test
    fun aPageTrashedHereLeavesTheTreeWithItsSubtreeAtOnce() = kotlinx.coroutines.runBlocking {
        val scope = kotlinx.coroutines.CoroutineScope(kotlinx.coroutines.SupervisorJob() + kotlinx.coroutines.Dispatchers.Unconfined)
        val api = FakeWikiApi().apply { tree = jp.chikuwachat.android.api.WikiTreeOut(lab.values.toList(), 5) }
        api.favorites.addAll(listOf(page("c"), page("d")))
        val hub = jp.chikuwachat.android.sync.WikiHub(api, jp.chikuwachat.android.sync.Store(MemoryPersistence()), scope, jp.chikuwachat.android.sync.CanvasSaverOptions(now = { 1_000L }), changesDelayMs = 0)
        hub.applyBootstrap(jp.chikuwachat.android.api.WikiBootstrap(5))
        val before = hub.version.value
        hub.removeLocal("b")
        // マニュアル and 計算機 below it are gone; the rest stays; 計算機 leaves the favorites too.
        assertEquals(setOf("a", "d", "e", "f", "g", "h"), hub.pages.keys)
        assertEquals(listOf("d"), hub.favorites!!.map { it.id })
        assertTrue(hub.version.value > before)
        // A page this device does not know changes nothing.
        val now = hub.version.value
        hub.removeLocal("zzz")
        assertEquals(now, hub.version.value)
        // A move's answer takes the page's new place at once.
        hub.noteMoved(page("d", parent = null, title = "議事録", level = "edit", position = "z"))
        assertNull(hub.pages.getValue("d").parentId)
        assertEquals("z", hub.pages.getValue("d").position)
        scope.coroutineContext[kotlinx.coroutines.Job]!!.cancel()
    }

    // --- the server's shapes ----------------------------------------------------------------------------------------

    @Test
    fun aPagesHistoryDecodesIntoTheCanvasShape() {
        val page = Codec.snake.decodeFromString(
            PageRevisionPage.serializer(),
            """{"items":[
                {"id":"r3","page_id":"p1","version":7,"kind":"props","parent_rev_id":"r2","author_id":"u1","title":"行","label":null,
                 "lines_added":0,"lines_removed":0,"created_at":"2026-12-04T01:00:00Z"},
                {"id":"r2","page_id":"p1","version":null,"kind":"import","parent_rev_id":null,"author_id":"u2","title":"行","label":"提出版",
                 "lines_added":12,"lines_removed":3,"created_at":"2026-12-03T01:00:00Z","future":1}
               ],"next_cursor":"c2"}""",
        ).toCanvas()
        assertEquals("c2", page.nextCursor)
        val (props, import) = page.items
        assertEquals("p1", props.canvasId)
        assertEquals("r2", props.parentRevId)
        assertEquals(7L, props.version)
        assertNull(import.version)
        assertEquals("提出版", import.label)
        assertEquals(12, import.linesAdded)
        // The page's kinds have their words in the history.
        assertEquals("プロパティ", revisionKindLabel(props.kind))
        assertEquals("取り込み", revisionKindLabel(import.kind))
        val body = Codec.snake.decodeFromString(
            PageRevisionOut.serializer(),
            """{"id":"r2","page_id":"p1","version":null,"kind":"save","parent_rev_id":"r1","author_id":"u2","title":"t","label":null,
               "lines_added":1,"lines_removed":0,"created_at":"2026-12-03T01:00:00Z","body":"# 見出し"}""",
        ).toCanvas()
        assertEquals("# 見出し", body.body)
        assertEquals("p1", body.canvasId)
    }

    @Test
    fun moveAccessInfoAndActivityDecode() {
        val dry = Codec.snake.decodeFromString(
            WikiMoveOut.serializer(),
            """{"dry_run":true,"page":null,"changes":[{"principal_type":"workspace","principal_id":null,"before":null,"after":"edit"}],"manager_lost":false}""",
        )
        assertEquals(listOf(WikiAccessChange("workspace", null, null, "edit")), dry.changes)
        val access = Codec.snake.decodeFromString(
            WikiAccessOut.serializer(),
            """{"page_id":"p1","inherit_access":false,"own":[{"principal_type":"user","principal_id":"u1","level":"full"}],
               "effective":[{"principal_type":"user","principal_id":"u1","level":"full","source_page_id":"p1","inherited":false,"source_title":null},
                            {"principal_type":"group","principal_id":"g1","level":"view","source_page_id":null,"inherited":true,"source_title":null}],
               "my_level":"full"}""",
        )
        assertFalse(access.inheritAccess)
        assertEquals("full", access.own.single().level)
        assertTrue(access.effective[1].inherited)
        assertNull(access.effective[1].sourcePageId) // an ancestor I cannot read: 「上位のページから」
        val info = Codec.snake.decodeFromString(
            PageInfoOut.serializer(),
            """{"page_id":"p1","created_at":"2026-12-01T00:00:00Z","created_by":"u1","updated_at":"2026-12-04T00:00:00Z","updated_by":"u2",
               "versions":5,"backlinks":2,"children":3,"editors":[{"user_id":"u2","versions":4,"last_edited_at":"2026-12-04T00:00:00Z"}],
               "views":{"days":30,"viewers":4,"views":11}}""",
        )
        assertEquals(4, info.views.viewers)
        assertEquals("u2", info.editors.single().userId)
        val activity = Codec.snake.decodeFromString(
            PageActivityPage.serializer(),
            """{"items":[{"kind":"moved","at":"2026-12-04T00:00:00Z","actor_id":"u1","count":1,"since":null,"title_before":null,"title_after":null,
                 "icon_before":null,"icon_after":null,"from_parent":{"id":null,"title":null,"icon":null,"readable":false},"to_parent":null}],"next_cursor":null}""",
        )
        assertFalse(activity.items.single().fromParent!!.readable)
        assertNull(activity.items.single().toParent)
    }
}
