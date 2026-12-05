package jp.chikuwachat.android.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.interaction.DragInteraction
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListLayoutInfo
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.KeyboardArrowDown
import androidx.compose.material3.ExtendedFloatingActionButton
import androidx.compose.material3.Icon
import androidx.compose.material3.SmallFloatingActionButton
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.snapshots.Snapshot
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import jp.chikuwachat.android.api.MessageOut
import jp.chikuwachat.android.app.AppController
import jp.chikuwachat.android.sync.EngineStatus
import jp.chikuwachat.android.sync.MessageState
import jp.chikuwachat.android.sync.Store
import jp.chikuwachat.android.sync.ReadGate
import jp.chikuwachat.android.sync.toOut
import jp.chikuwachat.android.sync.isRootGone
import androidx.compose.ui.text.style.TextAlign
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.launch
import java.time.ZoneId
import jp.chikuwachat.android.R
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.res.pluralStringResource

/** Thread list rows (SYNC_PROTOCOL.md §10.2, §10.3): the parent and the reply count line come before the replies. */
object ThreadRows {
    fun header(hasParent: Boolean): Int = if (hasParent) 2 else 1

    /**
     * The parent above the replies: the store's row, the threads list's, a reveal's context, else (L8) the Times feed's
     * row (a post held only there) or the one fetched by its id (a reply also in the channel opened from the feed, whose
     * parent is nowhere here). Without one the thread's state is never read, so neither is its read position committed.
     */
    fun parent(
        store: Store, channelId: String, parentId: String, focus: List<MessageState>?, feed: List<MessageOut>, fetched: MessageState?,
    ): MessageState? =
        store.message(channelId, parentId)
            ?: store.threads[parentId]?.parent?.let { MessageState.from(it) }
            ?: focus?.firstOrNull { it.id == parentId }
            ?: feed.firstOrNull { it.id == parentId && it.channelId == channelId }?.let { MessageState.from(it) }
            ?: fetched?.takeIf { it.id == parentId && it.channelId == channelId }

    /** M238: the list's item keys, in its order: the parent and the reply count line (or the 「not found」 row), the replies. */
    fun keys(hasParent: Boolean, replies: List<MessageState>): List<String> =
        (if (hasParent) listOf(PARENT_KEY, DIVIDER_KEY) else listOf(MISSING_KEY)) + replies.map { it.rowKey }

    const val PARENT_KEY = "parent"
    const val DIVIDER_KEY = "divider"
    private const val MISSING_KEY = "missing"

    /**
     * M238 (MOBILE_UI.md §33.9): the index a thread opened again starts at — the row it was left at ([ListPlaces.Memory],
     * null when left at its newest reply), while it is among `keys`. A message to show (a link, a search hit, a
     * notification: `focusId`) wins, as on the desktop.
     */
    fun reopenIndex(keys: List<String>, place: ListPlace?, focusId: String?): Int? =
        if (focusId != null || place == null) null else keys.indexOf(place.key).takeIf { it >= 0 }

    /**
     * Whether a placed thread scrolls to the message in focus (a link in it, a reveal into it while open): a new request
     * only. M238: the one it was scrolled to already (`centeredFor`, kept with the page) is not scrolled to again when
     * the thread comes back on screen (back from a page opened from it, a rotation).
     */
    fun scrollsToFocus(request: String?, positioned: Boolean, centeredFor: String?): Boolean =
        request != null && positioned && request != centeredFor

    /** The reply at a LazyColumn index. By index, never by key: keys are rowKeys, which no message id equals. */
    fun replyAt(replies: List<MessageState>, header: Int, index: Int): MessageState? = if (index < header) null else replies.getOrNull(index - header)

    /**
     * The focus centred, else the first unread reply (「新しい返信」 above it) at the top, else the last reply.
     * `lastReadSeq` null = the thread is not ready yet, so no unread reply is looked for.
     */
    fun openPosition(replies: List<MessageState>, header: Int, focusId: String?, lastReadSeq: Int?, meId: String?): OpenPosition {
        val focus = focusId?.let { id -> replies.indexOfFirst { it.id == id } } ?: -1
        if (focus >= 0) return OpenPosition.Center(focus + header)
        val first = lastReadSeq?.let { ReadGate.firstUnreadRow(replies, it, meId) } ?: return OpenPosition.Bottom
        return OpenPosition.Top(replies.indexOf(first) + header)
    }

    /**
     * The list index of a message linked from the thread: its parent (the first row, when shown) or one of its replies;
     * null when it is not among them (yet).
     */
    fun focusIndex(replies: List<MessageState>, header: Int, parentId: String, messageId: String): Int? {
        if (messageId == parentId) return if (header == 2) 0 else null
        val index = replies.indexOfFirst { it.id == messageId }
        return if (index >= 0) index + header else null
    }

    /**
     * Where 「新しい返信」 goes for this open, like the channel's divider (SYNC_PROTOCOL.md §10.1 rule 3): my read position
     * when the thread was positioned, only when a reply from someone else was unread then; null = no divider. Taken
     * from the live position instead, a reply arriving while the thread was on screen got the divider until it was read
     * a moment later, and the row jumped (found while checking the iOS arrival jolt, 2026-09-30).
     */
    fun dividerMark(replies: List<MessageState>, lastReadSeq: Int?, meId: String?): Int? =
        lastReadSeq?.takeIf { ReadGate.firstUnreadRow(replies, it, meId) != null }

    /**
     * M47: the replies drawn without their picture and name (by rowKey), with the channel's rule (Timeline.continues);
     * 「新しい返信」 before `firstUnreadId` starts a new group. None when the device does not group; the parent is never among them.
     */
    fun compactKeys(replies: List<MessageState>, firstUnreadId: String?, grouping: Boolean, zone: ZoneId = ZoneId.systemDefault()): Set<String> {
        if (!grouping) return emptySet()
        val keys = HashSet<String>()
        replies.forEachIndexed { index, reply ->
            val previous = replies.getOrNull(index - 1)?.takeIf { reply.id != firstUnreadId }
            if (Timeline.continues(previous, reply, zone, inThread = true)) keys.add(reply.rowKey)
        }
        return keys
    }

    /**
     * At the newest end of the thread (the list is laid out from the top, oldest first): the last item is laid out and
     * its bottom is no further below the content's end than `slopPx` (Timeline.NEWEST_EDGE_SLOP_DP, as in the channel).
     * `lastVisibleIndex` null = nothing laid out yet.
     */
    fun atNewestEnd(lastVisibleIndex: Int?, lastVisibleEnd: Int, lastIndex: Int, contentEnd: Int, slopPx: Int): Boolean =
        lastVisibleIndex != null && lastVisibleIndex == lastIndex && lastVisibleEnd - contentEnd <= slopPx

    /**
     * The button to the newest reply (testers, 2026-10-07: long threads had none while reading older replies): with more
     * than two items below the lowest one laid out, as the channel's 「最新のメッセージへ」 (its first visible index > 2 in
     * the reversed list); with replies from others below the end it shows anyway, as 「新着 N 件」.
     */
    fun jumpShown(lastVisibleIndex: Int?, lastIndex: Int, atNewestEnd: Boolean, unseenBelow: Int): Boolean =
        !atNewestEnd && (unseenBelow > 0 || (lastVisibleIndex != null && lastIndex - lastVisibleIndex > 2))

    /**
     * Replies came in at the newest end: the last key changed and the reply that was last is still there, now further
     * up (not a reload, another thread or the last reply deleted). The first reply of a thread that had none counts.
     * Keys oldest first, as the replies are.
     */
    fun arrivedAtEnd(before: List<String>, after: List<String>): Boolean =
        if (before.isEmpty()) after.isNotEmpty() else Timeline.arrivedAtNewest(before.asReversed(), after.asReversed())

    /** My reply made on this device: its pending row (the outbox) or a post through an endpoint of its own (`postedHere`). */
    fun sentHere(reply: MessageState?, meId: String?, postedHere: String?): Boolean =
        reply != null && meId != null && reply.senderId == meId && (reply.pending || reply.id == postedHere)

    /**
     * §10.1 2-4 for a thread: a reply that arrives while the reader is at the newest end is shown there (the list follows
     * it); scrolled up, the reader stays where they are (and gets 「新着 N 件」). My own reply sent from here always goes
     * to the end. Never before the thread was first placed (the open positioning decides the first position).
     */
    fun followsArrival(atNewestEnd: Boolean, arrived: Boolean, settled: Boolean, sentHere: Boolean): Boolean =
        arrived && settled && (atNewestEnd || sentHere)
}

/**
 * One thread: the parent, its replies (oldest first) and a composer that posts with parent_id.
 * Replies that were fully shown advance the thread read position (THREADS.md §5) once the whole thread is loaded
 * and the first unread reply was on screen (§10.2); the follow toggle lives in the app bar (MainScreen).
 */
@Composable
fun ThreadPane(controller: AppController, channelId: String, parentId: String, version: Int) {
    val store = controller.store
    // THREADS.md: the root deleted (an event, a tombstone, my delete, a 404 for it). Shown live here, the thread closes
    // (ThreadRootWatch); opened on a root already deleted, it shows that instead of an empty thread.
    val rootDeleted = store.isRootDeleted(parentId)
    DisposableEffect(controller, parentId) {
        controller.threadRoots.opened(parentId)
        onDispose { controller.threadRoots.left(parentId) }
    }
    LaunchedEffect(parentId, rootDeleted) { if (rootDeleted) controller.threadRootDeleted(parentId) }
    // L8: a parent known nowhere on this device (a reply also in the channel, opened from the Times feed) is fetched.
    var fetched by remember(parentId) { mutableStateOf<MessageState?>(null) }
    val parent = ThreadRows.parent(store, channelId, parentId, controller.messageFocus?.context, controller.timesFeedState.rows, fetched)
    // Successful reply fetches in this open: a fetch that changed no row bumps no store version, yet makes the thread complete.
    var loads by remember(parentId) { mutableIntStateOf(0) }
    // The rows, my read position and the engine's complete flag in one read, so the read gate judges the rows the
    // list shows (the store is live, and a scroll can lay out the old rows before the next recomposition). The same
    // instance while nothing changed (M28c): the read effect below is keyed on it.
    val shown = rememberUnchanged(version, parentId, loads) {
        ThreadShown(store.replies(channelId, parentId), store.threads[parentId]?.state?.lastReadSeq, controller.engine?.threadComplete(parentId) == true)
    }
    val replies = shown.replies
    val listState = rememberLazyListState()
    val header = ThreadRows.header(parent != null)
    // 「新しい返信」 sits before the first reply from someone else past my read position when the thread was positioned,
    // and stays there for this open (ThreadRows.dividerMark).
    val me = store.me?.id
    // M238 (MOBILE_UI.md §33.9): the placement and the read marks are saveable, kept with the page's state while it is on
    // its stack (PageStates) and across a rotation: before, a rotation placed the thread again (at its newest reply).
    var dividerMark by rememberSaveable(parentId) { mutableStateOf<Int?>(null) }
    val firstUnreadId = dividerMark?.let { ReadGate.firstUnreadRow(replies, it, me)?.id }
    val grouping = controller.groupPosts
    val compactKeys = remember(replies, firstUnreadId, grouping) { ThreadRows.compactKeys(replies, firstUnreadId, grouping) }
    val focusId = controller.messageFocus?.takeIf { it.parentId == parentId }?.messageId
    // Changes with every reveal into this thread, also of the message already in focus (a link tapped again).
    val focusRequest = controller.messageFocus?.takeIf { it.parentId == parentId }?.request
    // §10.2: the whole thread was fetched in this open (the engine drops it with the channel's rows) and my read
    // position is known; before that the held replies may be only the new ones that arrived live.
    val complete = shown.complete
    val threadReady = loads > 0 && complete && shown.lastReadSeq != null
    var placed by rememberSaveable(parentId) { mutableStateOf(false) }
    var positioned by rememberSaveable(parentId) { mutableStateOf(false) }
    var userScrolled by rememberSaveable(parentId) { mutableStateOf(false) }
    var anchored by rememberSaveable(parentId) { mutableStateOf(false) }
    var seenSeq by rememberSaveable(parentId) { mutableIntStateOf(0) }
    val maxSeq = replies.maxOfOrNull { it.seq ?: 0 } ?: 0
    // The keyboard and the input growing: the newest reply (or the one read last) stays above the input.
    KeepBottomOnResize(listState, enabled = placed || positioned)
    // M238: the list's place by its rows' keys (replies that came meanwhile moved the saved index), and where the thread
    // was left when it was opened before in this session (desktop parity, MOBILE_UI.md §33.2): opened again without a
    // message to show, it starts there instead of at its first new reply or its newest one.
    val keys = remember(parent != null, replies) { ThreadRows.keys(parent != null, replies) }
    KeepListPlace(listState, keys, parentId)
    val reopened = remember(parentId) { controller.threadPlaces.reopen(parentId) }

    suspend fun scrollTo(at: OpenPosition) {
        when (at) {
            is OpenPosition.Center -> listState.centerOn(at.index)
            is OpenPosition.Top -> listState.scrollToItem(at.index)
            OpenPosition.Bottom -> listState.scrollToItem(header + replies.size - 1)
        }
    }
    // §10.1 2-4 (BACKLOG §5, 2026-10-02): the list keeps its first visible item in place by key, so a reply appended
    // below the newest one went off the bottom unseen. Asked for in the composition that brings the reply (the list's
    // position is still the one before it), the list lays it out at the end in the same frame, as the channel does.
    val edgeSlop = with(LocalDensity.current) { Timeline.NEWEST_EDGE_SLOP_DP.dp.roundToPx() }
    val atEnd by remember(listState) { derivedStateOf { listState.layoutInfo.atThreadEnd(edgeSlop) } }
    val followed = remember(parentId) { LastShown<List<MessageState>>() }
    followed.value?.let { before ->
        if (before !== replies) {
            val arrived = ThreadRows.arrivedAtEnd(before.map { it.rowKey }, replies.map { it.rowKey })
            val wasAtEnd = Snapshot.withoutReadObservation { listState.layoutInfo.atThreadEnd(edgeSlop) }
            val mine = ThreadRows.sentHere(replies.lastOrNull(), me, Snapshot.withoutReadObservation { controller.postedHere })
            if (ThreadRows.followsArrival(wasAtEnd, arrived, placed || positioned, mine)) listState.requestScrollToItem(header + replies.size - 1)
        }
    }
    SideEffect { followed.value = replies }
    // My poll in the thread (an endpoint of its own) may name itself a frame after its row came.
    LaunchedEffect(parentId, controller.postedHere) {
        val last = replies.lastOrNull() ?: return@LaunchedEffect
        if ((placed || positioned) && last.id == controller.postedHere) listState.scrollToItem(header + replies.size - 1)
    }
    // 「新着 N 件」 (§10.1 rule 7, as in the channel): replies from others past the newest one seen at the end.
    LaunchedEffect(atEnd, maxSeq, positioned) { seenSeq = ReadGate.nextSeenSeq(seenSeq, positioned, atEnd, maxSeq) }
    val unseenBelow = if (positioned) ReadGate.newBelow(replies, seenSeq, me) else 0
    val lastVisible by remember(listState) { derivedStateOf { listState.layoutInfo.visibleItemsInfo.lastOrNull()?.index } }
    val showJump = (placed || positioned) && ThreadRows.jumpShown(lastVisible, header + replies.size - 1, atEnd, unseenBelow)
    val scope = rememberCoroutineScope()
    LaunchedEffect(parentId) {
        listState.interactionSource.interactions.collect { if (it is DragInteraction.Start) userScrolled = true }
    }
    // §10.2: while on screen, a threads-list refresh keeps this thread's state (the read gate needs it).
    val engine = controller.engine
    DisposableEffect(engine, parentId) {
        engine?.threadShown(parentId, true)
        onDispose { engine?.threadShown(parentId, false) }
    }
    // §7.7: the channel keeps its rows (these replies among them) while the thread is on screen; trimmed after if not open.
    DisposableEffect(engine, channelId) {
        val release = engine?.viewing(channelId)
        onDispose { release?.invoke() }
    }
    // The held rows at the bottom (or the focus) at once; the §10.2 position once, when the thread is ready,
    // unless the reader has scrolled meanwhile.
    // M238: the reveal the thread was last scrolled to (saveable): back on screen (PageStates, a rotation) it is not
    // scrolled to again — that pulled the reader back to a notification's reply after reading on.
    var centeredFor by rememberSaveable(parentId) { mutableStateOf<String?>(null) }
    LaunchedEffect(parentId, replies.size, threadReady) {
        if (positioned) return@LaunchedEffect
        // M238: where it was left (not a landing: §10.2 reads the new replies below only once they are on screen).
        val back = ThreadRows.reopenIndex(keys, reopened, focusId)
        if (threadReady) {
            positioned = true
            dividerMark = ThreadRows.dividerMark(replies, shown.lastReadSeq, me)
            seenSeq = shown.lastReadSeq ?: 0
            if (userScrolled) return@LaunchedEffect
            if (back != null && reopened != null) {
                listState.scrollToItem(back, reopened.offset)
                return@LaunchedEffect
            }
            val at = ThreadRows.openPosition(replies, header, focusId, shown.lastReadSeq, me)
            if (at == OpenPosition.Bottom) seenSeq = maxOf(seenSeq, maxSeq)
            scrollTo(at)
            if (at is OpenPosition.Top) anchored = true
            if (at is OpenPosition.Center) centeredFor = focusRequest
        } else if (!placed && replies.isNotEmpty()) {
            placed = true
            if (back != null && reopened != null) listState.scrollToItem(back, reopened.offset)
            else scrollTo(ThreadRows.openPosition(replies, header, focusId, null, me).also { if (it is OpenPosition.Center) centeredFor = focusRequest })
        }
    }
    // M238: where the thread is left, for opening it again (ListPlaces.Memory); not before it was placed at all.
    val currentKeys by rememberUpdatedState(keys)
    DisposableEffect(parentId) {
        onDispose {
            if (placed || positioned) {
                val atEndNow = listState.layoutInfo.atThreadEnd(edgeSlop)
                controller.threadPlaces.save(parentId, ListPlaces.of(currentKeys, listState.firstVisibleItemIndex, listState.firstVisibleItemScrollOffset, atEndNow))
            }
        }
    }
    // A link in this thread to another of its messages (PermalinkJump.Thread), or a reveal into it while it is open: the
    // thread is placed already, so the placement above does nothing more; it scrolls to the message here (the parent is
    // the first row). The highlight is the row's (the focus). User report 2026-10-21.
    LaunchedEffect(parentId, focusRequest) {
        if (!ThreadRows.scrollsToFocus(focusRequest, positioned, centeredFor)) return@LaunchedEffect
        val id = focusId ?: return@LaunchedEffect
        val index = ThreadRows.focusIndex(replies, header, parentId, id) ?: return@LaunchedEffect
        listState.centerOn(index)
        centeredFor = focusRequest
    }
    suspend fun load() {
        try {
            if (controller.engine?.loadReplies(channelId, parentId) == true) {
                controller.threadRoots.loaded(parentId, store.isRootDeleted(parentId))
                loads += 1
            }
        } catch (e: Exception) { controller.report(e) }
    }
    LaunchedEffect(parentId, controller.engineStatus) { load() }
    // A §7.3 reload of the channel dropped the fetched thread: fetch it again.
    LaunchedEffect(parentId, complete) { if (!complete && loads > 0) load() }
    LaunchedEffect(parentId, controller.engineStatus, parent == null, rootDeleted) {
        if (parent != null || rootDeleted || controller.engineStatus != EngineStatus.ONLINE) return@LaunchedEffect
        controller.fetchThreadParent(channelId, parentId)?.let { fetched = MessageState.from(it) }
    }
    // THREADS.md §5: my relation to the thread (follow flag, read position) is fetched once per thread.
    LaunchedEffect(parentId, controller.engineStatus, parent?.seq) {
        if (store.threads[parentId] != null || store.isRootDeleted(parentId)) return@LaunchedEffect
        val out = parent?.toOut() ?: return@LaunchedEffect
        try { controller.engine?.loadThreadState(parentId, out) }
        catch (e: jp.chikuwachat.android.api.ApiException.Api) { if (e.isRootGone()) store.dropDeletedRoot(channelId, parentId) else controller.report(e) }
        catch (e: Exception) { controller.report(e) }
    }
    // Read position = the newest reply fully shown (never just "opened"), like the timeline, and only anchored.
    LaunchedEffect(parentId, threadReady, controller.engineStatus, controller.appForeground, shown, header) {
        if (!controller.appForeground) return@LaunchedEffect
        val first = shown.lastReadSeq?.let { ReadGate.firstUnreadRow(replies, it, me) }
        snapshotFlow { listState.layoutInfo }.collectLatest { layout ->
            val seen = layout.seenIndexes().mapNotNull { ThreadRows.replyAt(replies, header, it) }
            // Partly shown replies too: the first unread one above every shown reply and not even partly on screen was
            // passed unseen (new replies arrived while away and the list followed them), and the anchor drops.
            val onScreen = layout.onScreenIndexes().mapNotNullTo(HashSet()) { ThreadRows.replyAt(replies, header, it)?.id }
            anchored = ReadGate.nextThreadAnchored(anchored, threadReady, first, seen, onScreen)
            if (anchored) seen.mapNotNull { it.seq }.maxOrNull()?.let { controller.engine?.markThreadRead(parentId, it) }
        }
    }

    if (rootDeleted) {
        // No parent row, no replies, no composer: only what happened.
        Box(Modifier.fillMaxSize().padding(24.dp), contentAlignment = Alignment.Center) {
            Text(
                stringResource(R.string.thread_pane_root_deleted),
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                textAlign = TextAlign.Center,
            )
        }
        return
    }

    Column(Modifier.fillMaxSize().imePadding()) {
        Box(Modifier.weight(1f).fillMaxWidth()) {
            // The channel's 8 dp above and below (ChannelPane): the newest reply sits as far above the input as a channel's
            // newest message (2026-10-02: the thread had none).
            CompositionLocalProvider(LocalMessageLinkContext provides MessageLinkContext.Thread(channelId, parentId)) {
                LazyColumn(
                    Modifier.fillMaxSize().closesKeyboardOnTap(LocalFocusManager.current, rememberKeyboardUp()), state = listState,
                    contentPadding = PaddingValues(vertical = 8.dp),
                ) {
                    if (parent != null) {
                        item(key = ThreadRows.PARENT_KEY) { ThreadMessage(parent, store, controller, version, isRoot = true) }
                        item(key = ThreadRows.DIVIDER_KEY) {
                            Text(
                                if (replies.isEmpty()) stringResource(R.string.common_no_replies_yet) else pluralStringResource(R.plurals.common_replies_count, replies.size, replies.size),
                                style = MaterialTheme.typography.labelMedium,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                                modifier = Modifier.padding(horizontal = 16.dp, vertical = 6.dp),
                            )
                            HorizontalDivider()
                        }
                    } else {
                        item { Text(stringResource(R.string.thread_pane_message_not_found), modifier = Modifier.padding(16.dp)) }
                    }
                    items(replies, key = { it.rowKey }) { reply ->
                        Column {
                            if (reply.id == firstUnreadId) NewRepliesDivider()
                            ThreadMessage(reply, store, controller, version, compact = reply.rowKey in compactKeys)
                        }
                    }
                }
            }
            if (showJump && replies.isNotEmpty()) {
                // As in the channel (ChannelPane): 「新着 N 件」 when replies from others came below, else the small button.
                val toEnd: () -> Unit = { scope.launch { listState.animateScrollToItem(header + replies.size - 1) } }
                if (unseenBelow > 0) {
                    ExtendedFloatingActionButton(
                        onClick = toEnd,
                        icon = { Icon(Icons.Default.KeyboardArrowDown, contentDescription = null) },
                        text = { Text(stringResource(R.string.common_new, unseenBelow)) },
                        modifier = Modifier.align(Alignment.BottomEnd).padding(12.dp),
                    )
                } else {
                    SmallFloatingActionButton(onClick = toEnd, modifier = Modifier.align(Alignment.BottomEnd).padding(12.dp)) {
                        Icon(Icons.Default.KeyboardArrowDown, contentDescription = stringResource(R.string.thread_pane_go_to_the_latest_reply))
                    }
                }
            }
        }
        HorizontalDivider()
        val channel = store.channel(channelId)
        if (parent != null && channel?.isMember == true && !channel.channel.archived) {
            TypingLine(controller, channelId, parentId, version)
            ConversationComposer(controller, channelId, version, parentId)
        }
    }
}

/** At the thread's newest end ([ThreadRows.atNewestEnd]); an empty list is at it. */
private fun LazyListLayoutInfo.atThreadEnd(slopPx: Int): Boolean {
    if (totalItemsCount == 0) return true
    val last = visibleItemsInfo.lastOrNull()
    return ThreadRows.atNewestEnd(last?.index, last?.let { it.offset + it.size } ?: 0, totalItemsCount - 1, viewportEndOffset - afterContentPadding, slopPx)
}

/** What one store version shows of a thread (see ThreadPane). */
private data class ThreadShown(val replies: List<MessageState>, val lastReadSeq: Int?, val complete: Boolean)

@Composable
private fun NewRepliesDivider() {
    Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
        Box(Modifier.weight(1f).height(1.dp).background(MaterialTheme.colorScheme.error.copy(alpha = 0.6f)))
        Text(
            stringResource(R.string.thread_pane_new_replies),
            style = MaterialTheme.typography.labelSmall,
            color = MaterialTheme.colorScheme.error,
            fontWeight = FontWeight.Bold,
        )
    }
}

@Composable
private fun ThreadMessage(message: MessageState, store: jp.chikuwachat.android.sync.Store, controller: AppController, version: Int, compact: Boolean = false, isRoot: Boolean = false) {
    MessageRow(
        message, store, controller, version, compact = compact,
        canEdit = !message.pending && message.senderId == store.me?.id,
        canDelete = !message.pending && (message.senderId == store.me?.id || controller.isAdmin),
        onRetry = { message.clientMsgId?.let { key -> controller.scope.launch { controller.engine?.retryFailed(key) } } },
        onDiscard = { controller.engine?.discardFailed(message.clientMsgId ?: "") },
        onReact = { emoji -> controller.scope.launch { controller.toggleReaction(message, emoji) } },
        onEdit = { body, files -> controller.editMessage(message.id, Mentions.encode(straightenCode(body), store.users.values, store.groups.values), files).isSuccess },
        // The root row: its deletion closes this thread without the notice (ThreadRootWatch).
        onDelete = { driveFiles -> controller.scope.launch { controller.deleteMessage(message.id, fromThreadRoot = isRoot, driveFiles = driveFiles) } },
    )
}
