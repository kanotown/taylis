package jp.chikuwachat.android.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.Reply
import androidx.compose.material.icons.outlined.AddComment
import androidx.compose.material.icons.outlined.ChatBubbleOutline
import androidx.compose.material.icons.outlined.Check
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material.icons.outlined.MoreHoriz
import androidx.compose.material.icons.outlined.Refresh
import androidx.compose.material.icons.automirrored.outlined.Undo
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.CustomAccessibilityAction
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.customActions
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.paneTitle
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.TextFieldValue
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.dp
import jp.chikuwachat.android.L10n
import jp.chikuwachat.android.R
import jp.chikuwachat.android.api.CommentAnchorIn
import jp.chikuwachat.android.api.CommentOut
import jp.chikuwachat.android.api.CommentThreadOut
import jp.chikuwachat.android.api.GroupOut
import jp.chikuwachat.android.api.UserPublic
import jp.chikuwachat.android.app.AppController
import jp.chikuwachat.android.sync.CommentText
import jp.chikuwachat.android.sync.PageCommentsSession
import jp.chikuwachat.android.sync.WikiComments
import jp.chikuwachat.android.sync.WikiHub
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlin.math.roundToInt

/*
 * M227 (docs/WIKI.md §34.3-8, §34.11): comments on a Docs page, on the phone. The page's bar has 💬 with the open threads'
 * number and a dot while something is unread; it opens a sheet (未解決 / 解決済み, the threads with their quotes —
 * 「元の文は変わりました」 once the words are gone — replies, 解決 / 再開, the author's 編集 / 削除, @ and : completion, and a box for
 * the whole page at the bottom). The phone comments per block (U1): a long press on a block of the reading view (a
 * paragraph's run of lines, a list item and a task each count as one) offers 「コメント」; the 見たまま editor's format row
 * has 「コメント」 for the caret's block. A block with open threads has a small 💬 beside it (a tap opens the thread); the
 * editor shows none (§34.3-8).
 */

/** One part of a page the reader draws on its own, which the phone comments on: body lines [from]..[to] (inclusive). */
data class CommentUnit(val from: Int, val to: Int)

/** A new thread being written on a block (its lines and the first 60 characters of its text). */
data class CommentDraft(val anchor: CommentAnchorIn)

/**
 * Pure rules of the phone's block comments (tests: DocCommentsTest). Units follow the reader's drawing: each run of lines
 * between blank lines of a paragraph, each list item, each task, else the whole top-level block (a heading, a table, a
 * quote, code, a callout or toggle with what it holds, an image, a file, a bookmark…).
 */
object CommentBlocks {
    private fun blank(tokens: List<BodyToken>) = tokens.all { it is BodyToken.Text && it.text.isBlank() }

    /** The runs of non-blank lines of a paragraph (indexes into its lines, inclusive), as [paragraphLayout] groups them. */
    fun groups(lines: List<List<BodyToken>>): List<Pair<Int, Int>> {
        val out = ArrayList<Pair<Int, Int>>()
        var start = -1
        lines.forEachIndexed { index, tokens ->
            if (blank(tokens)) {
                if (start >= 0) out.add(start to index - 1)
                start = -1
            } else if (start < 0) start = index
        }
        if (start >= 0) out.add(start to lines.size - 1)
        return out
    }

    /** The units of a body's top-level blocks, in order. */
    fun units(spans: List<BlockSpan>): List<CommentUnit> = buildList {
        for (span in spans) {
            when (val block = span.block) {
                is BodyBlock.Paragraph -> groups(block.lines).forEach { (a, b) -> add(CommentUnit(span.start + a, span.start + b)) }
                is BodyBlock.ListBlock -> block.items.indices.forEach { k -> add(CommentUnit(span.start + k, span.start + k)) }
                is BodyBlock.Tasks -> block.items.forEach { add(CommentUnit(it.line, it.line)) }
                else -> if (span.end > span.start) add(CommentUnit(span.start, span.end - 1))
            }
        }
    }

    /** The unit that holds [line]: the last one starting at or before it (the first when none does); null without units. */
    fun unitAt(units: List<CommentUnit>, line: Int): CommentUnit? {
        if (units.isEmpty()) return null
        var low = 0
        var high = units.size - 1
        var found = 0
        while (low <= high) {
            val mid = (low + high) ushr 1
            if (units[mid].from <= line) {
                found = mid
                low = mid + 1
            } else high = mid - 1
        }
        return units[found]
    }

    /** The top-level block (its index in [spans]) whose lines hold [line]; -1 when none. */
    fun blockAt(spans: List<BlockSpan>, line: Int): Int {
        var found = -1
        spans.forEachIndexed { index, span -> if (span.start <= line) found = index }
        return found
    }

    /** Where the 💬 go: each open thread whose words are there, at the unit holding its `line_start` (by the unit's first line). */
    fun badges(units: List<CommentUnit>, threads: List<CommentThreadOut>): Map<Int, List<String>> {
        val out = LinkedHashMap<Int, MutableList<String>>()
        for (thread in threads) {
            if (!WikiComments.marked(thread)) continue
            val unit = unitAt(units, thread.anchor!!.lineStart) ?: continue
            out.getOrPut(unit.from) { ArrayList() }.add(thread.id)
        }
        return out
    }

    /** What a reader sees of inline tokens: links by their label, mentions by name (as the server's quote reads them). */
    fun readerText(tokens: List<BodyToken>, users: Map<String, UserPublic>, groups: Map<String, GroupOut>): String = buildString {
        for (token in tokens) {
            when (token) {
                is BodyToken.Mention -> append("@" + users[token.userId]?.displayName.orEmpty())
                is BodyToken.MentionGroup -> append("@" + groups[token.groupId]?.name.orEmpty())
                is BodyToken.Bold -> append(readerText(emphasisPieces(token.text), users, groups))
                is BodyToken.Italic -> append(readerText(emphasisPieces(token.text), users, groups))
                is BodyToken.Strike -> append(readerText(emphasisPieces(token.text), users, groups))
                is BodyToken.Highlight -> append(readerText(emphasisPieces(token.text), users, groups))
                // M230: a coloured span reads as what it holds (its mentions by name too).
                is BodyToken.Color -> append(readerText(token.tokens, users, groups))
                else -> append(visibleText(listOf(token)))
            }
        }
    }

    /** A block's text as read (a callout's and a toggle's with what they hold). */
    fun blockText(block: BodyBlock, text: (List<BodyToken>) -> String): String = when (block) {
        is BodyBlock.Heading -> text(block.tokens)
        is BodyBlock.Paragraph -> block.lines.joinToString("\n") { text(it) }
        is BodyBlock.Quote -> block.blocks.joinToString("\n") { blockText(it, text) }
        is BodyBlock.ListBlock -> block.items.joinToString("\n") { text(it.tokens) }
        is BodyBlock.Tasks -> block.items.joinToString("\n") { text(it.tokens) }
        is BodyBlock.CodeBlock -> block.text
        is BodyBlock.Math -> block.tex
        is BodyBlock.Table -> (listOf(block.header) + block.rows).joinToString("\n") { row -> row.joinToString(" ") { text(it) } }
        is BodyBlock.Image -> block.alt
        is BodyBlock.File -> block.name
        is BodyBlock.Bookmark -> block.url
        is BodyBlock.Callout -> block.blocks.joinToString("\n") { blockText(it, text) }
        is BodyBlock.Toggle -> (listOf(text(block.title)) + block.blocks.map { blockText(it, text) }).joinToString("\n")
        is BodyBlock.Embed -> block.label
        is BodyBlock.Toc, BodyBlock.Rule -> ""
    }

    /** A unit's text: its lines of a paragraph, its list item or task, else its whole block. */
    fun unitText(span: BlockSpan, unit: CommentUnit, text: (List<BodyToken>) -> String): String = when (val block = span.block) {
        is BodyBlock.Paragraph -> {
            val from = (unit.from - span.start).coerceIn(0, block.lines.size)
            val to = (unit.to - span.start + 1).coerceIn(from, block.lines.size)
            block.lines.subList(from, to).joinToString("\n") { text(it) }
        }
        is BodyBlock.ListBlock -> block.items.getOrNull(unit.from - span.start)?.let { text(it.tokens) }.orEmpty()
        is BodyBlock.Tasks -> block.items.firstOrNull { it.line == unit.from }?.let { text(it.tokens) }.orEmpty()
        else -> blockText(block, text)
    }

    /** A new thread on a unit: its lines and the first 60 characters of its text (the server narrows to the quote's lines). */
    fun anchor(unit: CommentUnit, text: String, revId: String? = null): CommentAnchorIn =
        CommentAnchorIn(unit.from, unit.to, CommentText.blockQuote(text), revId = revId)

    /**
     * The draft for the block at [line] of [body] (the editor's caret line, which is where its block starts), or null for
     * an empty body.
     */
    fun draftAt(body: String, line: Int, users: Map<String, UserPublic>, groups: Map<String, GroupOut>): CommentDraft? {
        val spans = parseBlockSpans(body, canvas = true)
        val unit = unitAt(units(spans), line) ?: return null
        val span = spans.getOrNull(blockAt(spans, unit.from)) ?: return null
        return CommentDraft(anchor(unit, unitText(span, unit) { readerText(it, users, groups) }))
    }
}

/** What the reader's units need for comments: where the 💬 go, the thread shown in the page, and what a press does. */
class CommentUnitHost(
    /** Open threads by the first line of the unit they are on ([CommentBlocks.badges]). */
    val badges: Map<Int, List<String>>,
    /** The thread last shown in the page (its unit is tinted). */
    val active: String?,
    val users: Map<String, UserPublic>,
    val groups: Map<String, GroupOut>,
    /** 「コメント」 on a unit: its lines and its text. */
    val onNew: (CommentUnit, String) -> Unit,
    /** A 💬 tapped: its thread. */
    val onOpen: (String) -> Unit,
) {
    fun text(tokens: List<BodyToken>): String = CommentBlocks.readerText(tokens, users, groups)
}

/** A top-level block of the reader with its lines, and the units' host ([CanvasBlockView]'s `comments`). */
class BlockComments(val span: BlockSpan, val host: CommentUnitHost)

/** How much of the screen the sheet takes (the Desktop's panel is the window's height). */
private const val SHEET_HEIGHT = 0.92f

/** The quotes' tint (as the Desktop's amber), and an open thread's unit in the page. */
private val QUOTE_TINT = Color(0xFFFBBF24).copy(alpha = 0.18f)

/**
 * A top-level block drawn with its comment units: a paragraph's runs, list items and tasks each on their own, anything
 * else as one.
 */
@Composable
internal fun CommentedBlock(
    block: BodyBlock, inline: BodyInline, controller: AppController,
    onToggle: ((line: Int, done: Boolean) -> Unit)?, onEditSection: ((line: Int) -> Unit)?, comments: BlockComments,
) {
    val span = comments.span
    val host = comments.host
    when (block) {
        is BodyBlock.Paragraph -> {
            val groups = remember(block) { CommentBlocks.groups(block.lines) }
            ParagraphView(paragraphLayout(block.lines), inline, wrap = { index, content ->
                val (a, b) = groups[index]
                val unit = CommentUnit(span.start + a, span.start + b)
                CommentUnitBox(host, unit, { CommentBlocks.unitText(span, unit, host::text) }, content)
            })
        }
        is BodyBlock.ListBlock -> ListBlockView(block, inline, wrap = { index, content ->
            val unit = CommentUnit(span.start + index, span.start + index)
            CommentUnitBox(host, unit, { CommentBlocks.unitText(span, unit, host::text) }, content)
        })
        is BodyBlock.Tasks -> CanvasTasksView(block, inline, onToggle, null, wrap = { index, content ->
            val line = block.items[index].line
            val unit = CommentUnit(line, line)
            CommentUnitBox(host, unit, { CommentBlocks.unitText(span, unit, host::text) }, content)
        })
        else -> {
            val unit = CommentUnit(span.start, maxOf(span.start, span.end - 1))
            CommentUnitBox(host, unit, { CommentBlocks.unitText(span, unit, host::text) }) {
                CanvasBlockView(block, inline, controller, onToggle, onEditSection)
            }
        }
    }
}

/**
 * One unit: a long press offers 「コメント」 (and 「コメントを表示」 when it has threads) where the finger is; TalkBack has
 * the same as actions. Its open threads show as a small 💬 at its end; the thread last shown in the page tints it.
 */
@Composable
private fun CommentUnitBox(host: CommentUnitHost, unit: CommentUnit, quote: () -> String, content: @Composable () -> Unit) {
    val threads = host.badges[unit.from].orEmpty()
    var menu by remember { mutableStateOf(false) }
    var pressAt by remember { mutableStateOf(IntOffset.Zero) }
    val addLabel = stringResource(R.string.docs_comments_on_block)
    val showLabel = stringResource(R.string.docs_comments_show, threads.size)
    val active = host.active != null && host.active in threads
    Box {
        Row(
            Modifier.fillMaxWidth()
                .background(if (active) QUOTE_TINT else Color.Transparent, RoundedCornerShape(4.dp))
                .pointerInput(unit) {
                    detectTapGestures(onLongPress = { at ->
                        pressAt = IntOffset(at.x.roundToInt(), at.y.roundToInt())
                        menu = true
                    })
                }
                .semantics {
                    customActions = buildList {
                        add(CustomAccessibilityAction(addLabel) { host.onNew(unit, quote()); true })
                        if (threads.isNotEmpty()) add(CustomAccessibilityAction(showLabel) { host.onOpen(threads.first()); true })
                    }
                },
            verticalAlignment = Alignment.Top,
        ) {
            Box(Modifier.weight(1f)) { content() }
            if (threads.isNotEmpty()) CommentBadge(threads.size) { host.onOpen(threads.first()) }
        }
        Box(Modifier.offset { pressAt }) {
            DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                DropdownMenuItem(
                    text = { Text(addLabel) },
                    leadingIcon = { Icon(Icons.Outlined.AddComment, contentDescription = null) },
                    onClick = {
                        menu = false
                        host.onNew(unit, quote())
                    },
                )
                if (threads.isNotEmpty()) DropdownMenuItem(
                    text = { Text(showLabel) },
                    leadingIcon = { Icon(Icons.Outlined.ChatBubbleOutline, contentDescription = null) },
                    onClick = {
                        menu = false
                        host.onOpen(threads.first())
                    },
                )
            }
        }
    }
}

/** The small 💬 beside a block with open threads (the number from two); a tap opens the first. */
@Composable
private fun CommentBadge(count: Int, onClick: () -> Unit) {
    val label = stringResource(R.string.docs_comments_badge, count)
    Row(
        Modifier.padding(start = 4.dp).heightIn(min = 32.dp).widthIn(min = 32.dp)
            .clickable(onClickLabel = label, onClick = onClick)
            .semantics { contentDescription = label }
            .padding(horizontal = 4.dp, vertical = 6.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.Center,
    ) {
        Icon(Icons.Outlined.ChatBubbleOutline, contentDescription = null, tint = MaterialTheme.colorScheme.primary, modifier = Modifier.size(16.dp))
        if (count > 1) Text(count.toString(), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.primary, modifier = Modifier.padding(start = 2.dp))
    }
}

/** 💬 in the page's bar: the open threads' number, and a dot while a comment is unread. */
@Composable
fun CommentsButton(count: Int, unread: Boolean, onClick: () -> Unit) {
    val label = stringResource(R.string.docs_comments_button, count) + if (unread) " · " + stringResource(R.string.docs_comments_unread) else ""
    Box(
        Modifier.heightIn(min = 48.dp).widthIn(min = 44.dp).clickable(onClickLabel = label, onClick = onClick).semantics { contentDescription = label },
        contentAlignment = Alignment.Center,
    ) {
        Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(horizontal = 6.dp)) {
            Icon(Icons.Outlined.ChatBubbleOutline, contentDescription = null, modifier = Modifier.size(20.dp))
            if (count > 0) Text(count.toString(), style = MaterialTheme.typography.labelMedium, modifier = Modifier.padding(start = 3.dp))
        }
        if (unread) Box(Modifier.align(Alignment.TopEnd).padding(top = 10.dp, end = 4.dp).size(8.dp).background(MaterialTheme.colorScheme.primary, CircleShape))
    }
}

/** The open page's comments: read when it shows, again (150 ms folded) on wiki.comments.changed and after reconnecting. */
@Composable
fun rememberPageComments(hub: WikiHub, pageId: String, enabled: Boolean): PageCommentsSession? {
    val api = hub.commentsApi ?: return null
    val scope = rememberCoroutineScope()
    val session = remember(pageId, api) { PageCommentsSession(pageId, api, scope) }
    val signals by hub.commentsSignal.collectAsState()
    val reconnects by hub.reconnects.collectAsState()
    val mine = signals[pageId.lowercase()] ?: 0L
    LaunchedEffect(session, enabled) { if (enabled) session.refresh() }
    var seen by remember(session) { mutableStateOf(mine to reconnects) }
    LaunchedEffect(session, mine, reconnects, enabled) {
        if (!enabled || seen == (mine to reconnects)) return@LaunchedEffect
        seen = mine to reconnects
        delay(150)
        session.refresh()
    }
    return session
}

/**
 * The comments sheet. [draft]: a new thread on a block being written (on top, its quote and box); [focus]: a thread to
 * show (a 💬, a notification, an activity row). [beforeSend] gives the version a draft's lines are of once what is typed
 * is saved. [onJump]: 「本文の位置へ」 (null while editing: no marks there).
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun CommentsSheet(
    controller: AppController, session: PageCommentsSession, level: String?, draft: CommentDraft?, focus: String?,
    onDraftDone: () -> Unit, onDismiss: () -> Unit, beforeSend: suspend () -> String?, onJump: ((String) -> Unit)?,
) {
    val store = controller.store
    val version by store.version.collectAsState()
    val commentsVersion by session.version.collectAsState()
    val data = session.data
    val me = store.me?.id
    val scope = rememberCoroutineScope()
    var resolvedTab by remember { mutableStateOf(false) }
    var active by remember { mutableStateOf(focus) }
    // What was unread when the sheet opened keeps its dot while it is open (the position moves at once).
    var seenFrom by remember { mutableStateOf<Pair<String?, Boolean>?>(null) }
    LaunchedEffect(Unit) { session.reload() }
    LaunchedEffect(data != null) { if (data != null && seenFrom == null) seenFrom = data.readAt to true }
    // Opening the sheet (and every new comment while it is open) reads the page's comments up to the newest.
    LaunchedEffect(commentsVersion) { session.markRead() }
    LaunchedEffect(focus) { if (focus != null) active = focus }
    val threads = data?.threads.orEmpty()
    LaunchedEffect(active, threads) {
        val thread = threads.firstOrNull { it.id == active } ?: return@LaunchedEffect
        resolvedTab = thread.resolvedAt != null
    }
    LaunchedEffect(draft) { if (draft != null) resolvedTab = false }
    val shown = if (resolvedTab) WikiComments.resolved(threads) else WikiComments.open(threads)
    val listState = rememberLazyListState()
    LaunchedEffect(active, shown.size, draft != null) {
        val index = shown.indexOfFirst { it.id == active }
        if (index >= 0) listState.animateScrollToItem(index + if (draft != null) 1 else 0)
    }
    var deleting by remember { mutableStateOf<CommentOut?>(null) }
    fun call(run: suspend () -> Unit) {
        scope.launch { runCatching { run() }.onFailure { controller.report(it) } }
    }
    val title = stringResource(R.string.docs_comments_title)
    val sheet = rememberModalBottomSheetState(skipPartiallyExpanded = true)
    ModalBottomSheet(onDismissRequest = onDismiss, sheetState = sheet) {
        // A height of its own from the start: what comes later (the threads read, a draft) never leaves it half open.
        Column(Modifier.fillMaxWidth().fillMaxHeight(SHEET_HEIGHT).navigationBarsPadding().imePadding().semantics { paneTitle = title }) {
            Row(Modifier.fillMaxWidth().padding(start = 20.dp, end = 8.dp, bottom = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(title, style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold, modifier = Modifier.semantics { heading() })
                Spacer(Modifier.width(12.dp))
                SingleChoiceSegmentedButtonRow(Modifier.weight(1f)) {
                    val tabs = listOf(
                        false to stringResource(R.string.docs_comments_open) + " " + (data?.openCount ?: 0),
                        true to stringResource(R.string.docs_comments_resolved) + " " + (data?.resolvedCount ?: 0),
                    )
                    tabs.forEachIndexed { index, (value, label) ->
                        SegmentedButton(
                            selected = resolvedTab == value, onClick = { resolvedTab = value }, shape = SegmentedButtonDefaults.itemShape(index, 2), icon = {},
                        ) { Text(label, style = MaterialTheme.typography.labelMedium, maxLines = 1, softWrap = false) }
                    }
                }
                IconButton(onClick = onDismiss) { Icon(Icons.Outlined.Close, contentDescription = stringResource(R.string.docs_comments_close)) }
            }
            HorizontalDivider()
            LazyColumn(
                Modifier.weight(1f).fillMaxWidth(), state = listState,
                contentPadding = PaddingValues(horizontal = 16.dp, vertical = 12.dp), verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                if (draft != null) item(key = "draft") {
                    NewThreadCard(controller, version, draft, onCancel = onDraftDone) { text ->
                        val rev = beforeSend()
                        val out = session.send(Mentions.encode(text.trim(), store.users.values, store.groups.values), null, draft.anchor.copy(revId = rev ?: draft.anchor.revId))
                        active = out.id
                        onDraftDone()
                    }
                }
                if (data == null && session.failed != null) item(key = "failed") {
                    Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(vertical = 16.dp)) {
                        Text(stringResource(R.string.docs_comments_failed), style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.weight(1f))
                        OutlinedButton(onClick = { session.reload() }) {
                            Icon(Icons.Outlined.Refresh, contentDescription = null, modifier = Modifier.size(16.dp))
                            Text(stringResource(R.string.common_retry), modifier = Modifier.padding(start = 4.dp))
                        }
                    }
                }
                if (data != null && shown.isEmpty() && draft == null) item(key = "empty") {
                    Column(Modifier.fillMaxWidth().padding(vertical = 24.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                        Text(stringResource(if (resolvedTab) R.string.docs_comments_empty_resolved else R.string.docs_comments_empty), style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        if (!resolvedTab) Text(stringResource(R.string.docs_comments_empty_hint), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = 4.dp, start = 16.dp, end = 16.dp))
                    }
                }
                items(shown, key = { it.id }) { thread ->
                    ThreadCard(
                        controller, version, thread, level, me, active = active == thread.id, seenFrom = seenFrom?.first,
                        onSelect = { active = thread.id },
                        onJump = onJump?.takeIf { WikiComments.marked(thread) }?.let { jump -> { jump(thread.id) } },
                        onReply = { text -> session.send(Mentions.encode(text.trim(), store.users.values, store.groups.values), thread.id) },
                        onResolve = { on -> call { session.resolve(thread.id, on) } },
                        onEdit = { comment, text -> session.edit(comment.id, Mentions.encode(text.trim(), store.users.values, store.groups.values)) },
                        onDelete = { deleting = it },
                    )
                }
            }
            if (!resolvedTab && draft == null && data != null) {
                HorizontalDivider()
                Box(Modifier.padding(horizontal = 16.dp, vertical = 8.dp)) {
                    CommentBox(controller, version, stringResource(R.string.docs_comments_page_placeholder)) { text ->
                        val out = session.send(Mentions.encode(text.trim(), store.users.values, store.groups.values))
                        active = out.id
                    }
                }
            }
        }
    }
    deleting?.let { comment ->
        AlertDialog(
            onDismissRequest = { deleting = null },
            title = { Text(stringResource(R.string.docs_comments_delete_confirm)) },
            confirmButton = {
                TextButton(onClick = {
                    deleting = null
                    call { session.delete(comment.id) }
                }) { Text(stringResource(R.string.common_delete), color = MaterialTheme.colorScheme.error) }
            },
            dismissButton = { TextButton(onClick = { deleting = null }) { Text(stringResource(R.string.common_cancel)) } },
        )
    }
}

/** The quote a thread is about (a tint, not a bar), 「元の文は変わりました」 struck through, or 「ページ全体」. */
@Composable
private fun ThreadQuote(thread: CommentThreadOut) {
    val anchor = thread.anchor
    val muted = MaterialTheme.colorScheme.onSurfaceVariant
    if (anchor == null) {
        Text(stringResource(R.string.docs_comments_whole), style = MaterialTheme.typography.labelSmall, color = muted)
        return
    }
    val orphaned = anchor.state == "orphaned"
    Column {
        if (orphaned) Text(stringResource(R.string.docs_comments_orphaned), style = MaterialTheme.typography.labelSmall, color = muted, modifier = Modifier.padding(bottom = 2.dp))
        QuoteText(anchor.quote, orphaned)
    }
}

@Composable
private fun QuoteText(quote: String, orphaned: Boolean = false) {
    Text(
        quote, style = MaterialTheme.typography.bodySmall, maxLines = 3, overflow = TextOverflow.Ellipsis,
        color = if (orphaned) MaterialTheme.colorScheme.onSurfaceVariant else MaterialTheme.colorScheme.onSurface,
        textDecoration = if (orphaned) TextDecoration.LineThrough else null,
        modifier = Modifier.fillMaxWidth()
            .background(if (orphaned) MaterialTheme.colorScheme.surfaceVariant else QUOTE_TINT, RoundedCornerShape(6.dp))
            .padding(horizontal = 8.dp, vertical = 4.dp),
    )
}

@Composable
private fun ThreadCard(
    controller: AppController, version: Int, thread: CommentThreadOut, level: String?, me: String?, active: Boolean, seenFrom: String?,
    onSelect: () -> Unit, onJump: (() -> Unit)?, onReply: suspend (String) -> Unit, onResolve: (Boolean) -> Unit,
    onEdit: suspend (CommentOut, String) -> Unit, onDelete: (CommentOut) -> Unit,
) {
    val resolved = thread.resolvedAt != null
    val canResolve = WikiComments.canResolve(level, thread, me)
    val unread = WikiComments.unread(thread, me, seenFrom)
    var replying by remember { mutableStateOf(false) }
    val store = controller.store
    Surface(
        shape = RoundedCornerShape(12.dp),
        border = androidx.compose.foundation.BorderStroke(if (active) 1.5.dp else 1.dp, if (active) MaterialTheme.colorScheme.primary.copy(alpha = 0.6f) else MaterialTheme.colorScheme.outlineVariant),
        modifier = Modifier.fillMaxWidth().clickable(onClick = onSelect),
    ) {
        Column(Modifier.padding(10.dp)) {
            Row(verticalAlignment = Alignment.Top) {
                Box(Modifier.weight(1f)) { ThreadQuote(thread) }
                if (unread) Box(
                    Modifier.padding(start = 6.dp, top = 6.dp).size(8.dp).background(MaterialTheme.colorScheme.primary, CircleShape)
                        .semantics { contentDescription = L10n.str(R.string.docs_comments_unread_thread) },
                )
                if (canResolve) {
                    val label = stringResource(if (resolved) R.string.docs_comments_reopen else R.string.docs_comments_resolve)
                    TextButton(onClick = { onResolve(!resolved) }, contentPadding = PaddingValues(horizontal = 8.dp)) {
                        Icon(if (resolved) Icons.AutoMirrored.Outlined.Undo else Icons.Outlined.Check, contentDescription = null, modifier = Modifier.size(16.dp))
                        Text(label, style = MaterialTheme.typography.labelMedium, modifier = Modifier.padding(start = 2.dp))
                    }
                }
            }
            Spacer(Modifier.size(6.dp))
            thread.comments.forEach { comment ->
                CommentRow(controller, version, comment, level, me, onEdit = { text -> onEdit(comment, text) }, onDelete = { onDelete(comment) })
                Spacer(Modifier.size(6.dp))
            }
            if (resolved) {
                val who = thread.resolvedBy?.let { store.users[it]?.displayName } ?: stringResource(R.string.common_member)
                Text(stringResource(R.string.docs_comments_resolved_by, who, YouSettings.lastUsedLabel(thread.resolvedAt)), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            } else if (replying || active) {
                CommentBox(controller, version, stringResource(R.string.docs_comments_reply_placeholder), autoFocus = replying, onCancel = if (replying) ({ replying = false }) else null) { text ->
                    onReply(text)
                    replying = false
                }
            }
            Row(verticalAlignment = Alignment.CenterVertically) {
                if (!resolved && !replying && !active) TextButton(onClick = { replying = true }, contentPadding = PaddingValues(horizontal = 4.dp)) {
                    Icon(Icons.AutoMirrored.Outlined.Reply, contentDescription = null, modifier = Modifier.size(16.dp))
                    Text(stringResource(R.string.docs_comments_reply_placeholder), style = MaterialTheme.typography.labelMedium, modifier = Modifier.padding(start = 4.dp))
                }
                Spacer(Modifier.weight(1f))
                if (onJump != null) TextButton(onClick = onJump, contentPadding = PaddingValues(horizontal = 4.dp)) {
                    Text(stringResource(R.string.docs_comments_jump), style = MaterialTheme.typography.labelMedium)
                }
            }
        }
    }
}

@Composable
private fun CommentRow(
    controller: AppController, version: Int, comment: CommentOut, level: String?, me: String?,
    onEdit: suspend (String) -> Unit, onDelete: () -> Unit,
) {
    val store = controller.store
    if (comment.deleted) {
        Text(stringResource(R.string.docs_comments_deleted), style = MaterialTheme.typography.bodySmall, fontStyle = FontStyle.Italic, color = MaterialTheme.colorScheme.onSurfaceVariant)
        return
    }
    var editing by remember(comment.id) { mutableStateOf(false) }
    var menu by remember { mutableStateOf(false) }
    val own = WikiComments.canEdit(comment, me)
    val canDelete = WikiComments.canDelete(comment, me, level)
    val name = store.users[comment.authorId]?.displayName ?: stringResource(R.string.common_member)
    Row(verticalAlignment = Alignment.Top) {
        Avatar(comment.authorId, name, size = 24.dp, modifier = Modifier.padding(top = 2.dp))
        Column(Modifier.weight(1f).padding(start = 8.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(name, style = MaterialTheme.typography.labelLarge, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f, fill = false))
                Text(" " + YouSettings.lastUsedLabel(comment.createdAt), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1)
                if (comment.editedAt != null) Text(stringResource(R.string.docs_comments_edited), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1)
                Spacer(Modifier.weight(1f))
                if ((own || canDelete) && !editing) Box {
                    IconButton(onClick = { menu = true }, modifier = Modifier.size(32.dp)) {
                        Icon(Icons.Outlined.MoreHoriz, contentDescription = stringResource(R.string.docs_comments_actions), modifier = Modifier.size(18.dp))
                    }
                    DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                        if (own) DropdownMenuItem(text = { Text(stringResource(R.string.docs_comments_edit)) }, onClick = { menu = false; editing = true })
                        if (canDelete) DropdownMenuItem(text = { Text(stringResource(R.string.common_delete), color = MaterialTheme.colorScheme.error) }, onClick = { menu = false; onDelete() })
                    }
                }
            }
            if (editing) {
                CommentBox(
                    controller, version, stringResource(R.string.docs_comments_placeholder), initial = Mentions.decode(comment.body, store.users, store.groups),
                    autoFocus = true, submitLabel = stringResource(R.string.common_save), onCancel = { editing = false },
                ) { text ->
                    onEdit(text)
                    editing = false
                }
            } else {
                MessageBody(
                    comment.body, store.users, groups = store.groups, internalBase = controller.serverBase,
                    onOpenMessage = { id -> controller.scope.launch { controller.openPermalink(id) } },
                    customEmoji = store.customEmoji, emojiImages = store.emojiImages, emojiAnimations = store.emojiAnimations,
                    onNeedEmojiImage = { controller.loadEmojiImage(it) }, version = version,
                )
            }
        }
    }
}

/** A new thread on a block: its quote and the box (the keyboard comes up). */
@Composable
private fun NewThreadCard(controller: AppController, version: Int, draft: CommentDraft, onCancel: () -> Unit, onSend: suspend (String) -> Unit) {
    Surface(
        shape = RoundedCornerShape(12.dp),
        border = androidx.compose.foundation.BorderStroke(1.5.dp, MaterialTheme.colorScheme.primary.copy(alpha = 0.6f)),
        modifier = Modifier.fillMaxWidth(),
    ) {
        Column(Modifier.padding(10.dp)) {
            if (draft.anchor.quote.isNotBlank()) QuoteText(draft.anchor.quote)
            Spacer(Modifier.size(6.dp))
            CommentBox(controller, version, stringResource(R.string.docs_comments_placeholder), autoFocus = true, onCancel = onCancel, onSend = onSend)
        }
    }
}

/**
 * The box a comment is written in: `@` offers people and groups and `:` emoji (the composer's completions, without a
 * conversation: everyone, me last), sent as a message is written (the caller encodes the mentions). A failure is said
 * and the text stays.
 */
@Composable
private fun CommentBox(
    controller: AppController, version: Int, placeholder: String, initial: String = "", autoFocus: Boolean = false,
    submitLabel: String? = null, onCancel: (() -> Unit)? = null, onSend: suspend (String) -> Unit,
) {
    val store = controller.store
    var field by remember { mutableStateOf(TextFieldValue(initial, TextRange(initial.length))) }
    var sending by remember { mutableStateOf(false) }
    val focus = remember { FocusRequester() }
    val scope = rememberCoroutineScope()
    LaunchedEffect(autoFocus) { if (autoFocus) runCatching { focus.requestFocus() } }
    val ready = field.text.isNotBlank() && field.text.length <= 4000 && !sending
    Column(Modifier.fillMaxWidth()) {
        OutlinedTextField(
            field, { field = it.copy(text = it.text.take(4000)) },
            placeholder = { Text(placeholder, style = MaterialTheme.typography.bodyMedium) },
            textStyle = MaterialTheme.typography.bodyMedium, maxLines = 6, enabled = !sending,
            modifier = Modifier.fillMaxWidth().focusRequester(focus).semantics { contentDescription = placeholder },
        )
        val typed = if (sending) "" else Completions.typed(field.text, field.selection.start, field.selection.end)
        val hits = Completions.find(typed, store.customEmoji.values) { query ->
            Mentions.candidates(query, store.users.values, store.groups.values, aiBotIds = controller.aiBotIdsRead, context = Mentions.documentContext(store, null))
        }
        val rowPadding = PaddingValues(top = 6.dp)
        fun take(result: ComposerFormat.Result) {
            field = TextFieldValue(result.text, TextRange(result.start, result.end))
            runCatching { focus.requestFocus() }
        }
        EmojiCompletionRow(hits.emoji, controller, version, padding = rowPadding, onPick = { take(Completions.emoji(field.text, field.selection.start, it.glyph)) })
        MentionCompletionRow(hits.mentions, padding = rowPadding, onPick = { take(Completions.mention(field.text, field.selection.start, it.username)) })
        if (field.text.isNotEmpty() || onCancel != null) {
            Row(Modifier.fillMaxWidth().padding(top = 6.dp), horizontalArrangement = Arrangement.End, verticalAlignment = Alignment.CenterVertically) {
                if (onCancel != null) TextButton(onClick = onCancel, enabled = !sending) { Text(stringResource(R.string.common_cancel)) }
                Button(
                    enabled = ready,
                    onClick = {
                        sending = true
                        scope.launch {
                            try {
                                onSend(field.text)
                                field = TextFieldValue("")
                            } catch (e: kotlinx.coroutines.CancellationException) {
                                throw e
                            } catch (e: Throwable) {
                                controller.report(e)
                            } finally {
                                sending = false
                            }
                        }
                    },
                ) { Text(submitLabel ?: stringResource(R.string.docs_comments_send)) }
            }
        }
    }
}
