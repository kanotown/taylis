package jp.chikuwachat.android

import jp.chikuwachat.android.api.Codec
import jp.chikuwachat.android.api.PageOut
import jp.chikuwachat.android.api.WikiBootstrap
import jp.chikuwachat.android.api.WikiChangesOut
import jp.chikuwachat.android.api.WikiTreeOut
import jp.chikuwachat.android.sync.CanvasSaverOptions
import jp.chikuwachat.android.sync.ClientFrame
import jp.chikuwachat.android.sync.PagePeople
import jp.chikuwachat.android.sync.PagePerson
import jp.chikuwachat.android.sync.ServerFrame
import jp.chikuwachat.android.sync.Store
import jp.chikuwachat.android.sync.WIKI_PRESENCE_REFRESH_MS
import jp.chikuwachat.android.sync.WIKI_PRESENCE_TTL_MS
import jp.chikuwachat.android.sync.WikiHub
import jp.chikuwachat.android.sync.WikiLook
import jp.chikuwachat.android.sync.WikiPresenceOut
import jp.chikuwachat.android.sync.WikiPresenceSender
import jp.chikuwachat.android.sync.WikiPresenceState.EDITING
import jp.chikuwachat.android.sync.WikiPresenceState.VIEWING
import jp.chikuwachat.android.sync.WikiTree
import jp.chikuwachat.android.sync.wikiPresence
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * M157 (docs/WIKI.md §33): a page's look, lock, favorites and presence on Android — the `wiki_presence` frames (the
 * desktop's docsLook.test.tsx's sender and receiver), the PageMeta fields, what the lock allows, and the favorites the
 * hub keeps (read on connecting and after the feed, ☆, moves, pages the feed removes).
 */
class WikiLookTest {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Unconfined)

    // --- presence: sending ------------------------------------------------------------------------------

    @Test
    fun theStrongestStateGoesOutAtOnceAndAgainEveryTwentySeconds() {
        val sender = WikiPresenceSender()
        assertEquals(WikiPresenceOut("p", VIEWING), sender.hold("p", "reader", VIEWING, 0))
        // The same state again is not said before 20 s; a second screen viewing changes nothing.
        assertNull(sender.hold("p", "side", VIEWING, 1_000))
        assertNull(sender.next("p", WIKI_PRESENCE_REFRESH_MS - 1))
        // The editor opens: editing at once (the stronger state), whatever the time.
        assertEquals(WikiPresenceOut("p", EDITING), sender.hold("p", "reader", EDITING, 2_000))
        assertEquals(listOf<WikiPresenceOut>(), sender.due(2_000 + WIKI_PRESENCE_REFRESH_MS - 1))
        assertEquals(listOf(WikiPresenceOut("p", EDITING)), sender.due(2_000 + WIKI_PRESENCE_REFRESH_MS))
        // The editor closes: viewing again (the other screen still shows it).
        assertEquals(WikiPresenceOut("p", VIEWING), sender.hold("p", "reader", VIEWING, 30_000))
        // One screen lets go: nothing (the other still holds); the last one: left.
        assertNull(sender.hold("p", "side", null, 31_000))
        assertEquals(WikiPresenceOut("p", null), sender.hold("p", "reader", null, 32_000))
        assertFalse(sender.holding)
        // Nothing went out for a page: no left either.
        assertNull(sender.hold("q", "x", null, 33_000))
    }

    @Test
    fun aNewConnectionSaysEveryHeldPageAgainAndTheBackgroundLeaves() {
        val sender = WikiPresenceSender()
        sender.hold("a", "1", VIEWING, 0)
        sender.hold("b", "2", EDITING, 0)
        assertEquals(listOf<WikiPresenceOut>(), sender.due(1_000))
        sender.reset()
        assertEquals(listOf(WikiPresenceOut("a", VIEWING), WikiPresenceOut("b", EDITING)), sender.due(1_000))
        // In the background: a left for each page said; back in front, they go out again at once.
        assertEquals(setOf(WikiPresenceOut("a", null), WikiPresenceOut("b", null)), sender.leaveAll().toSet())
        assertEquals(listOf<WikiPresenceOut>(), sender.leaveAll())
        assertEquals(2, sender.due(2_000).size)
        assertTrue(sender.holding)
    }

    // --- presence: receiving and the frames ------------------------------------------------------------

    @Test
    fun peopleGoFortyFiveSecondsAfterTheirLastFrameOrWhenTheyLeave() {
        val people = PagePeople()
        assertTrue(people.note("p", "alice", VIEWING, 0))
        assertTrue(people.note("p", "bob", EDITING, 1_000))
        assertFalse(people.note("p", "alice", VIEWING, 2_000)) // a refresh changes nothing shown
        // Editors first, then in the order they came.
        assertEquals(listOf(PagePerson("bob", EDITING), PagePerson("alice", VIEWING)), people.of("p", 3_000))
        assertEquals(listOf(PagePerson("alice", VIEWING)), people.of("p", 1_000 + WIKI_PRESENCE_TTL_MS))
        assertEquals(listOf<PagePerson>(), people.of("p", 2_000 + WIKI_PRESENCE_TTL_MS))
        people.note("p", "carol", VIEWING, 100_000)
        assertTrue(people.note("p", "carol", null, 100_500))
        assertEquals(listOf<PagePerson>(), people.of("p", 100_600))
        assertEquals(listOf<PagePerson>(), people.of("other", 0))
    }

    @Test
    fun theFramesAsTheServerSendsAndTakesThem() {
        val frame = ServerFrame.parse("""{"type":"wiki_presence","page_id":"p1","user_id":"u1","state":"editing"}""")
        assertEquals(ServerFrame.WikiPresence("p1", "u1", EDITING), frame)
        assertEquals(ServerFrame.WikiPresence("p1", "u1", null), ServerFrame.parse("""{"type":"wiki_presence","page_id":"p1","user_id":"u1","state":"left"}"""))
        // An unknown state or a missing id is no frame at all.
        assertNull(ServerFrame.parse("""{"type":"wiki_presence","page_id":"p1","user_id":"u1","state":"typing"}"""))
        assertNull(ServerFrame.parse("""{"type":"wiki_presence","user_id":"u1","state":"viewing"}"""))
        val out = Codec.plain.parseToJsonElement(ClientFrame.wikiPresence(WikiPresenceOut("p1", null))).jsonObject
        assertEquals("wiki_presence", out["type"]!!.jsonPrimitive.content)
        assertEquals("p1", out["page_id"]!!.jsonPrimitive.content)
        assertEquals("left", out["state"]!!.jsonPrimitive.content)
        assertEquals("viewing", Codec.plain.parseToJsonElement(ClientFrame.wikiPresence(WikiPresenceOut("p1", VIEWING))).jsonObject["state"]!!.jsonPrimitive.content)
    }

    @Test
    fun theStoreKeepsOthersOnAPage() {
        val store = Store(MemoryPersistence())
        val before = store.version.value
        store.notePagePresence("p", "u2", EDITING, 0)
        assertTrue(store.version.value > before)
        assertEquals(listOf(PagePerson("u2", EDITING)), store.pagePeople("p", 1))
        store.notePagePresence("p", "u2", null, 2)
        assertEquals(listOf<PagePerson>(), store.pagePeople("p", 3))
    }

    // --- the PageMeta fields and the lock ------------------------------------------------------------------

    @Test
    fun thePageMetaFieldsAreReadAndAnUpdateReplacesThemAll() {
        val json = """{"id":"p1","title":"T","version":3,"cover_attachment_id":"c1","cover_offset":20,"full_width":true,"small_text":true,"font":"serif","locked":true,"locked_by":"u1","locked_at":"2026-12-03T00:00:00Z"}"""
        val item = Codec.snake.decodeFromString(jp.chikuwachat.android.api.PageItem.serializer(), json)
        assertEquals("c1", item.coverAttachmentId)
        assertEquals(20, item.coverOffset)
        assertTrue(item.fullWidth && item.smallText && item.locked)
        assertEquals("serif", item.font)
        assertEquals("u1", item.lockedBy)
        // An older server: the defaults (no cover, the middle, the app's font, not locked).
        val old = Codec.snake.decodeFromString(jp.chikuwachat.android.api.PageItem.serializer(), """{"id":"p1"}""")
        assertEquals(listOf(null, 50, false, "default"), listOf(old.coverAttachmentId, old.coverOffset, old.locked, old.font))
        // wiki.page.updated: the tree's row takes all of them — an unlock leaves no lock behind.
        val tree = mapOf("p1" to item)
        val unlocked = WikiTree.applyMeta(tree, item.copy(locked = false, lockedBy = null, lockedAt = null, coverAttachmentId = null, font = "mono"))["p1"]!!
        assertEquals(listOf(false, null, null, null, "mono"), listOf(unlocked.locked, unlocked.lockedBy, unlocked.lockedAt, unlocked.coverAttachmentId, unlocked.font))
        // The page's own copy takes it too (PageOut.withLook).
        val page = PageOut(id = "p1", version = 3, locked = true, body = "本文")
        assertEquals(false, page.withLook(unlocked).locked)
        assertEquals("本文", page.withLook(unlocked).body)
    }

    @Test
    fun whatTheLockAllows() {
        assertTrue(WikiLook.canLock("full"))
        assertFalse(WikiLook.canLock("edit"))
        assertFalse(WikiLook.canLock("view"))
        assertTrue(WikiLook.canChange("edit", locked = false))
        assertFalse(WikiLook.canChange("full", locked = true)) // full access too: unlock first
        assertFalse(WikiLook.canChange("view", locked = false))
        // The cover's focus as an alignment bias; the font as drawn.
        assertEquals(-1f, WikiLook.coverBias(0))
        assertEquals(0f, WikiLook.coverBias(50))
        assertEquals(1f, WikiLook.coverBias(100))
        assertEquals(1f, WikiLook.coverBias(140))
        assertEquals(listOf("serif", "mono", "default", "default"), listOf("serif", "mono", "default", "comic").map(WikiLook::font))
    }

    @Test
    fun theOpenPageTakesALockFromAnEventWithoutReadingAgain() {
        val api = FakeWikiApi().apply { tree = WikiTreeOut(listOf(page("p1")), 5); body = "本文" }
        val hub = WikiHub(api, Store(MemoryPersistence()), scope, CanvasSaverOptions(now = { 1_000L }), changesDelayMs = 0)
        hub.applyBootstrap(WikiBootstrap(5))
        val (_, source, release) = hub.hold("p1")
        val reads = api.calls.count { it.startsWith("page ") }
        hub.pageUpdated(page("p1").copy(locked = true, lockedBy = "u9"))
        assertTrue(source!!.page.value!!.locked)
        assertEquals("u9", source.page.value!!.lockedBy)
        assertTrue(hub.pages.getValue("p1").locked)
        assertEquals(reads, api.calls.count { it.startsWith("page ") }) // the same version: no read
        // The feed brings the unlock (an event missed): the open page takes it too.
        api.changes[5] = WikiChangesOut(pages = listOf(page("p1").copy(locked = false)), cursor = 6)
        hub.changed(6)
        assertFalse(source.page.value!!.locked)
        release()
    }

    @Test
    fun lockingIsFullAccessAndTheAnswerShowsAtOnce() = runBlocking {
        val api = FakeWikiApi().apply { tree = WikiTreeOut(listOf(page("p1", level = "full")), 5); level = "full" }
        val hub = WikiHub(api, Store(MemoryPersistence()), scope, CanvasSaverOptions(now = { 1_000L }), changesDelayMs = 0)
        hub.applyBootstrap(WikiBootstrap(5))
        val (_, source, release) = hub.hold("p1")
        hub.noteMeta(api.setWikiPageLocked("p1", true))
        assertTrue(hub.pages.getValue("p1").locked)
        assertTrue(source!!.page.value!!.locked)
        api.level = "edit"
        val refused = runCatching { api.setWikiPageLocked("p1", false) }.exceptionOrNull()
        assertEquals("page_manage_restricted", (refused as jp.chikuwachat.android.api.ApiException.Api).code)
        release()
    }

    // --- favorites -----------------------------------------------------------------------------------------

    @Test
    fun favoritesAreReadOnConnectingAndFollowTheFeed() = runBlocking {
        val api = FakeWikiApi().apply { tree = WikiTreeOut(listOf(page("a"), page("b"), page("c")), 5) }
        api.favorites.addAll(listOf(page("b"), page("a")))
        val hub = WikiHub(api, Store(MemoryPersistence()), scope, CanvasSaverOptions(now = { 1_000L }), changesDelayMs = 0)
        assertNull(hub.favorites)
        hub.applyBootstrap(WikiBootstrap(5))
        assertEquals(listOf("b", "a"), hub.favorites!!.map { it.id })
        assertTrue(hub.isFavorite("a"))
        assertFalse(hub.isFavorite("c"))

        // ☆ adds at the end, a move puts it before / after its neighbour, ☆ again removes it.
        hub.setFavorite("c", on = true)
        assertEquals(listOf("b", "a", "c"), hub.favorites!!.map { it.id })
        hub.moveFavorite("c", up = true)
        assertEquals(listOf("b", "c", "a"), hub.favorites!!.map { it.id })
        assertEquals("favorite c a -", api.favoriteCalls.last())
        hub.moveFavorite("b", up = false)
        assertEquals(listOf("c", "b", "a"), hub.favorites!!.map { it.id })
        hub.moveFavorite("c", up = true) // already first: nothing asked
        assertEquals("favorite b - c", api.favoriteCalls.last())
        hub.setFavorite("b", on = false)
        assertEquals(listOf("c", "a"), hub.favorites!!.map { it.id })

        // A page the feed removes leaves the list at once; the list is read again after the feed.
        val reads = api.favoriteCalls.count { it == "favorites" }
        api.favorites.removeAll { it.id == "a" }
        api.changes[5] = WikiChangesOut(removed = listOf("a"), cursor = 6)
        hub.changed(6)
        assertEquals(listOf("c"), hub.favorites!!.map { it.id })
        assertEquals(reads + 1, api.favoriteCalls.count { it == "favorites" })
        // wiki.favorites.updated (another device): read again.
        api.favorites.add(page("b"))
        hub.reloadFavorites()
        assertEquals(listOf("c", "b"), hub.favorites!!.map { it.id })
        hub.stop()
        assertNull(hub.favorites)
    }

    @Test
    fun aFavoriteMovesBeforeOrAfterItsNeighbour() {
        val list = listOf(page("a"), page("b"), page("c"))
        assertEquals("a" to null, WikiLook.moveTarget(list, "b", up = true))
        assertEquals(null to "c", WikiLook.moveTarget(list, "b", up = false))
        assertNull(WikiLook.moveTarget(list, "a", up = true))
        assertNull(WikiLook.moveTarget(list, "c", up = false))
        assertNull(WikiLook.moveTarget(list, "z", up = true))
        assertEquals(listOf("a", "c"), WikiLook.withoutRemoved(list, listOf("b"))!!.map { it.id })
        assertNull(WikiLook.withoutRemoved(null, listOf("b")))
    }
}
