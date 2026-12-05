package jp.chikuwachat.android.ui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.saveable.SaveableStateHolder
import androidx.compose.runtime.saveable.Saver
import jp.chikuwachat.android.app.AppController

/**
 * M238 (Android, docs/MOBILE_UI.md §33.9): every page on a tab's stack keeps its state — a timeline's or a thread's
 * place and read marks, a Docs page's reading position, a list's scroll, a drive folder's — while it is on the stack, as
 * a page under a pushed one does on iOS. The phone composes only the page on top (MainScreen, SwipeNavHost), so before,
 * a page coming back (back from a thread, a Docs page, a folder; a tab chosen again) was built anew: the conversation
 * jumped to its newest row or first unread one, a page or a list to its top.
 *
 * Each page is composed under its entry's key ([key], a SaveableStateHolder in MainScreen); the key goes, and with it
 * the state, once the entry leaves every stack ([live]): opening it again lands as before. A tab whose stack is replaced
 * from outside (a notification, a link, a widget: [MainTabs]' lands) counts its landings, so its pages start over too.
 */
object PageStates {
    /**
     * The key of the page `stack` shows on top, on `tab`: the tab's root is one page for good; any other is its path on
     * the stack (the routes' own keys, [routeKey]) under the tab's [TabStacks.landings].
     */
    fun key(tab: MainTab, landing: Int, stack: List<Route>): String =
        if (stack.size <= 1) "${tab.name}:root"
        else "${tab.name}.$landing:" + stack.joinToString("/") { routeKey(it) }

    /** The key of the page on top of `tab`'s stack. */
    fun keyOf(state: TabStacks, tab: MainTab = state.selected, stack: List<Route> = MainTabs.stack(state, tab)): String =
        key(tab, state.landings[tab] ?: 0, stack)

    /** Every page on every tab's stack (the ones under the top too): their states are kept. */
    fun live(state: TabStacks): Set<String> = MainTab.entries.flatMapTo(HashSet()) { tab ->
        val stack = MainTabs.stack(state, tab)
        (1..stack.size).map { keyOf(state, tab, stack.take(it)) }
    }

    /**
     * What makes a route the same page: what changes in place on it (a conversation's tab and details page, a search's
     * words, a folder's file details, the 「ファイル」 scope, the activity's filter) does not.
     */
    fun routeKey(route: Route): String = when (route) {
        Route.ChannelList -> "home"
        Route.DmList -> "dms"
        is Route.Activity -> "activity"
        Route.You -> "you"
        Route.SearchHome -> "search-tab"
        is Route.Settings -> "settings:${route.page.name}"
        is Route.Channel -> "channel:${route.id}"
        is Route.Thread -> "thread:${route.parentId}"
        is Route.Search -> "search"
        is Route.DocPage -> "page:${route.id}"
        is Route.Drive -> "drive:${route.locationId}:${route.folderId}"
        is Route.Lending -> "lending:${route.itemId}:${route.loanId}:${route.overdue}"
        is Route.Files -> "files"
        is Route.Pane -> "pane:${route::class.simpleName}"
    }

    /**
     * The message a tab showed in its conversation (null: none), as of its landing, recorded as they change. The focus
     * is one for the whole screen: a tab left with a search hit or a link's message shown in its conversation lost it
     * when another tab was chosen (its timeline then landed again), and a tab chosen again could show another tab's
     * reveal of the same conversation.
     */
    data class FocusRecord(val tab: MainTab, val landing: Int, val conversationId: String?, val focus: AppController.MessageFocus?) {
        companion object {
            fun of(state: TabStacks, focus: AppController.MessageFocus?): FocusRecord {
                val conversation = MainTabs.openConversation(state)?.id
                return FocusRecord(state.selected, state.landings[state.selected] ?: 0, conversation, focus?.takeIf { it.channelId == conversation })
            }
        }
    }

    /**
     * What a tab chosen again (the bar, back to the home tab) shows: the record it was left with, while it shows the same
     * conversation and was not landed on since; null when none holds (the focus stays as the move set it: none).
     */
    fun focusOnArrival(record: FocusRecord?, state: TabStacks): FocusRecord? {
        if (record == null || record.tab != state.selected) return null
        val conversation = MainTabs.openConversation(state)?.id ?: return null
        return record.takeIf { it.landing == (state.landings[state.selected] ?: 0) && it.conversationId == conversation }
    }

    /** The keys kept with the screen's saved state (a rotation, the process ending in the background). */
    val KeysSaver: Saver<Set<String>, String> = Saver(save = { it.joinToString("\n") }, restore = { raw -> raw.split("\n").filter { it.isNotEmpty() }.toSet() })
}

/**
 * M238: `content`, the page of key `key`, with its state kept in `holder` while the page is on a stack ([PageStates]).
 * A page leaving the screen that is on no stack any more (back from it, a forward swipe given up) forgets it at once.
 */
@Composable
fun PageState(holder: SaveableStateHolder, key: String, live: () -> Set<String>, content: @Composable () -> Unit) {
    holder.SaveableStateProvider(key, content)
    DisposableEffect(holder, key) {
        onDispose { if (key !in live()) holder.removeState(key) }
    }
}
