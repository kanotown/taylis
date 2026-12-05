package jp.chikuwachat.android

import jp.chikuwachat.android.app.AppController
import jp.chikuwachat.android.ui.ActivitySegment
import jp.chikuwachat.android.ui.ConversationTab
import jp.chikuwachat.android.ui.MainNav
import jp.chikuwachat.android.ui.MainTab
import jp.chikuwachat.android.ui.MainTabs
import jp.chikuwachat.android.ui.PageStates
import jp.chikuwachat.android.ui.Route
import jp.chikuwachat.android.ui.SearchParams
import jp.chikuwachat.android.ui.SwipeNav
import jp.chikuwachat.android.ui.TabStacks
import jp.chikuwachat.android.ui.ThreadFrom
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * M238 (Android, docs/MOBILE_UI.md §33.8): which page keeps its state while it is on a tab's stack (PageStates), how a
 * tab landed on from outside starts over (TabStacks.landings), and the message a tab chosen again gets back.
 */
class PageStatesTest {
    private fun tabs(vararg stack: Route, tab: MainTab = MainTab.HOME) = MainTabs.withStack(TabStacks(selected = tab), tab, stack.toList())

    private fun focus(channelId: String, messageId: String = "m1", serial: Int = 1) =
        AppController.MessageFocus(channelId, messageId, null, emptyList(), serial = serial)

    // --- keys ---

    @Test
    fun `a page's key is its path on its tab's stack`() {
        val stack = listOf(Route.ChannelList, Route.Channel("c1"), Route.Thread("c1", "p1"))
        assertEquals("HOME.0:home/channel:c1/thread:p1", PageStates.key(MainTab.HOME, 0, stack))
        assertEquals("HOME:root", PageStates.key(MainTab.HOME, 0, stack.take(1)))
        // The same conversation on another tab (a DM on home and on the DM tab) is another page.
        assertNotEquals(PageStates.key(MainTab.HOME, 0, stack.take(2)), PageStates.key(MainTab.DM, 0, listOf(Route.DmList, Route.Channel("c1"))))
    }

    @Test
    fun `what changes in place on a page keeps it the same page`() {
        val base = listOf(Route.ChannelList, Route.Channel("c1"))
        val key = PageStates.key(MainTab.HOME, 0, base)
        assertEquals(key, PageStates.key(MainTab.HOME, 0, listOf(Route.ChannelList, Route.Channel("c1", tab = ConversationTab.CANVAS, detailsOpen = true, canvasId = "x"))))
        assertEquals(
            PageStates.key(MainTab.SEARCH, 0, listOf(Route.SearchHome, Route.Search())),
            PageStates.key(MainTab.SEARCH, 0, listOf(Route.SearchHome, Route.Search(SearchParams(q = "a"), expanded = false))),
        )
        assertEquals(
            PageStates.key(MainTab.HOME, 0, listOf(Route.ChannelList, Route.Drive("l", "f"))),
            PageStates.key(MainTab.HOME, 0, listOf(Route.ChannelList, Route.Drive("l", "f", itemId = "file"))),
        )
        assertEquals(
            PageStates.key(MainTab.ACTIVITY, 0, listOf(Route.Activity(ActivitySegment.ALL), Route.Channel("c1"))),
            PageStates.key(MainTab.ACTIVITY, 0, listOf(Route.Activity(ActivitySegment.MENTIONS), Route.Channel("c1"))),
        )
        // Two pages, two folders: each its own state.
        assertNotEquals(
            PageStates.key(MainTab.HOME, 0, listOf(Route.ChannelList, Route.Docs, Route.DocPage("a"))),
            PageStates.key(MainTab.HOME, 0, listOf(Route.ChannelList, Route.Docs, Route.DocPage("b"))),
        )
        assertNotEquals(
            PageStates.key(MainTab.HOME, 0, listOf(Route.ChannelList, Route.Drive("l", "f1"))),
            PageStates.key(MainTab.HOME, 0, listOf(Route.ChannelList, Route.Drive("l", "f2"))),
        )
    }

    // --- what stays (jumps 2, 3, 5, 6) ---

    @Test
    fun `back from a thread finds the conversation's state still kept`() {
        val conversation = tabs(Route.ChannelList, Route.Channel("c1"))
        val thread = MainTabs.update(conversation) { MainNav.openThread(it, "p1") }
        val conversationKey = PageStates.keyOf(conversation)
        assertTrue(conversationKey in PageStates.live(thread)) // kept while the thread is on top
        val back = MainTabs.back(thread)
        assertEquals(conversationKey, PageStates.keyOf(back))
        assertFalse(PageStates.keyOf(thread) in PageStates.live(back)) // the thread's goes
    }

    @Test
    fun `back from a linked page finds the page under it kept, and the linked one opens fresh next time`() {
        val a = tabs(Route.ChannelList, Route.Docs, Route.DocPage("a"))
        val b = MainTabs.update(a) { MainNav.openPage(it, "b") }
        assertTrue(PageStates.keyOf(a) in PageStates.live(b))
        val back = MainTabs.back(b)
        assertEquals(PageStates.keyOf(a), PageStates.keyOf(back))
        assertFalse(PageStates.keyOf(b) in PageStates.live(back))
    }

    @Test
    fun `a tab chosen again keeps every page on its stack`() {
        val home = tabs(Route.ChannelList, Route.Channel("c1"), Route.DocPage("p"))
        val onDm = MainTabs.tap(home, MainTab.DM).state
        assertTrue(PageStates.live(home).all { it in PageStates.live(onDm) })
        val back = MainTabs.tap(onDm, MainTab.HOME).state
        assertEquals(PageStates.keyOf(home), PageStates.keyOf(back))
    }

    @Test
    fun `a folder under the one opened stays`() {
        val parent = tabs(Route.ChannelList, Route.Drive(), Route.Drive("l", "f1"))
        val child = MainTabs.update(parent) { MainNav.openDriveFolder(it, "l", "f2") }
        assertTrue(PageStates.keyOf(parent) in PageStates.live(child))
        assertEquals(PageStates.keyOf(parent), PageStates.keyOf(MainTabs.back(child)))
    }

    @Test
    fun `every tab's every page is live, the roots for good`() {
        val state = MainTabs.withStack(tabs(Route.ChannelList, Route.Channel("c1")), MainTab.DM, listOf(Route.DmList, Route.Channel("d1")))
        val live = PageStates.live(state)
        for (tab in MainTab.entries) assertTrue(tab.name, PageStates.keyOf(state, tab, MainTabs.stack(state, tab).take(1)) in live)
        assertTrue(PageStates.keyOf(state, MainTab.DM) in live)
        assertTrue("HOME.0:home/channel:c1" in live)
    }

    // --- landings: a tab replaced from outside starts over ---

    @Test
    fun `a notification landing on another tab starts that tab's pages over`() {
        val dm = MainTabs.withStack(tabs(Route.ChannelList), MainTab.DM, listOf(Route.DmList, Route.Channel("d1")))
        val before = PageStates.keyOf(dm, MainTab.DM)
        val landed = MainTabs.land(dm, MainTab.DM, "d1")
        assertEquals(MainTab.DM, landed.selected)
        assertEquals(1, landed.landings[MainTab.DM])
        assertNotEquals(before, PageStates.keyOf(landed)) // the DM opens as a notification's does, not where it was left
        assertFalse(before in PageStates.live(landed))
        assertEquals(PageStates.keyOf(dm, MainTab.DM, listOf(Route.DmList)), PageStates.keyOf(landed, MainTab.DM, listOf(Route.DmList))) // its root stays
    }

    @Test
    fun `a landing that changes nothing on screen leaves the page as it is`() {
        val open = tabs(Route.ChannelList, Route.Channel("c1"))
        val landed = MainTabs.land(open, MainTab.HOME, "c1")
        assertEquals(open, landed)
        assertEquals(PageStates.keyOf(open), PageStates.keyOf(landed))
        // ...but one that pops a thread over it starts over (the notification's message, not the place left).
        val inThread = MainTabs.update(open) { MainNav.openThread(it, "p1") }
        assertNotEquals(PageStates.keyOf(open), PageStates.keyOf(MainTabs.land(inThread, MainTab.HOME, "c1")))
    }

    @Test
    fun `every landing from outside counts`() {
        val start = tabs(Route.ChannelList, Route.Channel("c1"))
        val lands = listOf(
            MainTabs.landPage(start, "p"), MainTabs.landCalendar(start), MainTabs.landTasks(start, "c2"), MainTabs.landReservations(start),
            MainTabs.landLending(start, "i", null), MainTabs.landDrive(start, "l", "f", null), MainTabs.landMyTasks(start),
            MainTabs.landCanvas(start, MainTab.HOME, "c2", "x"), MainTabs.landHome(start),
        )
        for (landed in lands) assertEquals(landed.toString(), 1, landed.landings[MainTab.HOME])
        assertEquals(1, MainTabs.openSearchTab(start).landings[MainTab.SEARCH])
        assertEquals(1, MainTabs.landActivity(start).landings[MainTab.ACTIVITY])
    }

    @Test
    fun `pushes, pops and tab taps never count as landings`() {
        var state = tabs(Route.ChannelList)
        state = MainTabs.update(state) { MainNav.openConversation(it, "c1") }
        state = MainTabs.update(state) { MainNav.openThread(it, "p1") }
        state = MainTabs.back(state)
        state = MainTabs.tap(state, MainTab.DM).state
        state = MainTabs.tap(state, MainTab.HOME).state
        state = MainTabs.tap(state, MainTab.HOME).state // to the root
        assertTrue(state.landings.isEmpty())
    }

    @Test
    fun `landings survive saving`() {
        val landed = MainTabs.land(tabs(Route.ChannelList), MainTab.DM, "d1")
        assertEquals(landed, MainTabs.decode(MainTabs.encode(landed)))
        // An older build's saved tabs (no landings) still read.
        assertEquals(MainTab.DM, MainTabs.decode("""{"selected":"DM","stacks":{}}""").selected)
    }

    // --- the message a tab showed (focus) ---

    @Test
    fun `a tab chosen again gets back the message it showed`() {
        val home = MainTabs.update(tabs(Route.ChannelList, Route.Search(SearchParams(q = "x"), expanded = false))) { it + Route.Channel("c1") }
        val record = PageStates.FocusRecord.of(home, focus("c1"))
        assertEquals("c1", record.focus?.channelId)
        val onDm = MainTabs.tap(home, MainTab.DM).state
        val back = MainTabs.tap(onDm, MainTab.HOME).state
        assertEquals(record, PageStates.focusOnArrival(record, back))
    }

    @Test
    fun `a tab gets no other tab's reveal of its conversation, and none once landed on or moved`() {
        val home = tabs(Route.ChannelList, Route.Channel("c1"))
        // Home showed no message: back on home, an activity row's reveal of the same conversation is not its.
        val homeRecord = PageStates.FocusRecord.of(home, null)
        val fromActivity = MainTabs.withStack(home.copy(selected = MainTab.ACTIVITY), MainTab.ACTIVITY, listOf(Route.Activity()))
        assertNull(PageStates.FocusRecord.of(fromActivity, focus("c1")).focus) // the activity's root holds no conversation
        val arrived = PageStates.focusOnArrival(homeRecord, MainTabs.back(fromActivity))
        assertTrue(arrived != null && arrived.focus == null) // the focus is cleared, not kept
        // A focus of another conversation is not recorded for this one.
        assertNull(PageStates.FocusRecord.of(home, focus("c2")).focus)
        // Landed on since (a notification), or another conversation now: nothing comes back.
        val record = PageStates.FocusRecord.of(home, focus("c1"))
        val landed = MainTabs.land(MainTabs.tap(home, MainTab.DM).state, MainTab.HOME, "c1")
        assertNull(PageStates.focusOnArrival(record, landed))
        assertNull(PageStates.focusOnArrival(record, tabs(Route.ChannelList, Route.Channel("c2"))))
        assertNull(PageStates.focusOnArrival(record, tabs(Route.ChannelList)))
        assertNull(PageStates.focusOnArrival(null, home))
    }

    @Test
    fun `a back swipe to the conversation under a thread keeps its message, other swipes drop it`() {
        val conversation = tabs(Route.ChannelList, Route.Channel("c1"))
        val thread = MainTabs.update(conversation) { MainNav.openThread(it, "p1") }
        assertTrue(SwipeNav.keepsFocus("c1", thread, MainTabs.back(thread)))
        assertFalse(SwipeNav.keepsFocus(null, thread, MainTabs.back(thread)))
        assertFalse(SwipeNav.keepsFocus("c2", thread, MainTabs.back(thread)))
        // Back to the list: the conversation is left.
        assertFalse(SwipeNav.keepsFocus("c1", conversation, MainTabs.back(conversation)))
        // Back from a 「スレッド」 list's thread goes to the list (the conversation under it goes too).
        val fromList = MainTabs.update(tabs(Route.ChannelList, Route.Threads)) { MainNav.openFromThreadList(it, "c1", "p1") }
        assertEquals(ThreadFrom.LIST, (MainNav.top(MainTabs.stack(fromList)) as Route.Thread).from)
        assertFalse(SwipeNav.keepsFocus("c1", fromList, MainTabs.back(fromList)))
        // A left swipe bringing the last conversation back is not back to it.
        val root = tabs(Route.ChannelList)
        assertFalse(SwipeNav.keepsFocus("c1", root, SwipeNav.forwardTarget(root, mapOf(MainTab.HOME to "c1")) { true }!!))
    }
}
