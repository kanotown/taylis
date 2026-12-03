package jp.chikuwachat.android.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.relocation.BringIntoViewRequester
import androidx.compose.foundation.relocation.bringIntoViewRequester
import androidx.compose.runtime.DisposableEffect
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.ContentCopy
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.compositionLocalOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import jp.chikuwachat.android.L10n
import jp.chikuwachat.android.R
import jp.chikuwachat.android.app.AppController
import jp.chikuwachat.android.sync.WikiLinks
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch

/*
 * M156 (docs/WIKI.md §32): the blocks' finish on the phone's reader — `[[toc]]` (a tap scrolls to the heading, opening the
 * toggles it is in), bookmarks (a URL alone in its paragraph: the app's link cards) and code blocks with their language
 * and 「コピー」. The editor is the bundled one (or the Markdown text), which writes them.
 */

/**
 * The reader's way to a heading: the body's outline (for `[[toc]]`), the toggles asked to open, and the headings drawn
 * (each one registers itself to be brought to the top). One per list of blocks ([rememberBodyNavigator]).
 */
class BodyNavigator internal constructor(private val listState: LazyListState, private val scope: CoroutineScope) {
    /** The body the list shows (stored terms), for the block a line is in. */
    var text: String = ""
    /** The headings the reader draws ([CanvasText.outline]), what `[[toc]]` lists. */
    var outline by mutableStateOf<List<CanvasText.OutlineEntry>>(emptyList())
    /** Toggles (their openers' lines) asked to open, with how often: a new count opens the toggle again. */
    internal val openRequests = mutableStateMapOf<Int, Int>()
    /** The headings on screen by their line (a toggle heading's opener too). */
    internal val headings = HashMap<Int, BringIntoViewRequester>()

    /** Scrolls to the heading on `line`, opening the closed toggles around it first. */
    fun jump(line: Int) {
        scope.launch { scrollToHeading(listState, text, line, this@BodyNavigator) }
    }

    internal fun open(toggles: List<Int>) {
        toggles.forEach { openRequests[it] = (openRequests[it] ?: 0) + 1 }
    }

    /** A heading inside a container, once its toggles opened and it is laid out: brought to the top of the list. */
    internal suspend fun reveal(line: Int) {
        // Two frames: the toggle's content composes, then it is measured and placed.
        repeat(2) { withFrameNanos { } }
        val requester = headings[line] ?: return
        runCatching { requester.bringIntoView(Rect(0f, 0f, 1f, listState.layoutInfo.viewportSize.height.toFloat())) }
    }
}

/** The navigator of the list of blocks around (null outside a canvas's or a page's reader). */
val LocalBodyNavigator = compositionLocalOf<BodyNavigator?> { null }

/** A navigator for the list `state` shows `text` in; its outline follows the text. */
@Composable
fun rememberBodyNavigator(state: LazyListState, text: String, outline: List<CanvasText.OutlineEntry>): BodyNavigator {
    val scope = rememberCoroutineScope()
    val navigator = remember(state, scope) { BodyNavigator(state, scope) }
    SideEffect {
        navigator.text = text
        if (navigator.outline != outline) navigator.outline = outline
    }
    return navigator
}

/** A heading drawn on `line` (null: not the canvas dialect's): where the navigator brings the list for it. */
@Composable
fun Modifier.headingTarget(line: Int?): Modifier {
    val navigator = LocalBodyNavigator.current
    if (navigator == null || line == null) return this
    val requester = remember(navigator, line) { BringIntoViewRequester() }
    DisposableEffect(navigator, line, requester) {
        navigator.headings[line] = requester
        onDispose { if (navigator.headings[line] === requester) navigator.headings.remove(line) }
    }
    return this.bringIntoViewRequester(requester)
}

/** `[[toc]]`: the page's headings, indented by level; a tap scrolls to one (opening the toggle it is in). */
@Composable
fun TocBlock() {
    val navigator = LocalBodyNavigator.current
    val muted = MaterialTheme.colorScheme.onSurfaceVariant
    val entries = navigator?.outline.orEmpty()
    Column(Modifier.fillMaxWidth().padding(vertical = 4.dp).semantics { contentDescription = L10n.str(R.string.docs_toc_label) }) {
        if (navigator == null) {
            Text(stringResource(R.string.docs_toc_label), style = MaterialTheme.typography.bodyMedium, color = muted)
            return@Column
        }
        if (entries.isEmpty()) {
            Text(stringResource(R.string.docs_toc_empty), style = MaterialTheme.typography.bodyMedium, color = muted, modifier = Modifier.padding(vertical = 6.dp))
        }
        entries.forEach { entry ->
            Text(
                entry.text.ifBlank { stringResource(R.string.docs_untitled) },
                style = MaterialTheme.typography.bodyMedium, color = muted, maxLines = 2, overflow = TextOverflow.Ellipsis,
                textDecoration = androidx.compose.ui.text.style.TextDecoration.Underline,
                modifier = Modifier.fillMaxWidth().clickable(role = Role.Button) { navigator.jump(entry.line) }
                    .heightIn(min = 36.dp).padding(start = ((entry.level - 1) * 16).dp, top = 7.dp, bottom = 7.dp),
            )
        }
    }
}

/**
 * A bookmark (WIKI.md §32.1 (4)): a link to this server's message is its card, a canvas its card, a page or a file the
 * body's link (their title), another site the Open Graph card — the link itself while there is none.
 */
@Composable
fun BookmarkBlock(url: String, inline: BodyInline, controller: AppController) {
    val base = controller.serverBase
    val version by controller.store.version.collectAsState()
    @Composable
    fun Plain() {
        Text(inline.build(listOf(BodyToken.Link(url))), inlineContent = inline.inlineContent, style = MaterialTheme.typography.bodyLarge, modifier = Modifier.padding(vertical = 2.dp))
    }
    val message = base?.let { Permalink.messageId(it, url) }
    val canvas = base?.let { Permalink.canvasId(it, url) }
    val page = WikiLinks.idOf(url) ?: base?.let { Permalink.pageId(it, url) }
    val drive = base?.let { Permalink.driveId(it, url) }
    when {
        message != null -> {
            val hub = controller.messagePreviews
            hub?.version?.collectAsState()?.value
            val entry = hub?.peek(message)
            // The card says nothing when it could not be read: the link (「メッセージを表示」) stays then.
            if (hub == null || (entry != null && entry.preview == null)) Plain()
            else MessageLinkCard(controller, message, version, onOpen = { id -> controller.scope.launch { controller.openPermalink(id) } }, onLongPress = null, onRemove = null)
        }
        canvas != null -> CanvasLinkCard(controller, canvas, version)
        drive != null -> DriveLinkCard(controller, drive)
        page != null -> Plain()
        else -> BookmarkPreviewCard(controller, url) { Plain() }
    }
}

/** A code block of a canvas or a page: its language and 「コピー」 above the code (WIKI.md §32.3, without the colours). */
@Composable
fun CanvasCodeBlock(block: BodyBlock.CodeBlock, controller: AppController) {
    val muted = MaterialTheme.colorScheme.onSurfaceVariant
    val shape = RoundedCornerShape(8.dp)
    Column(
        Modifier.fillMaxWidth().padding(vertical = 2.dp)
            .background(MaterialTheme.colorScheme.surfaceVariant, shape)
            .border(0.5.dp, MaterialTheme.colorScheme.outlineVariant, shape)
            .padding(start = 10.dp, end = 2.dp, bottom = 8.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(block.lang ?: "", style = MaterialTheme.typography.labelSmall, color = muted, modifier = Modifier.weight(1f))
            TextButton(
                onClick = { controller.copyToClipboard(block.text) },
                modifier = Modifier.heightIn(min = 36.dp).semantics { contentDescription = L10n.str(R.string.docs_code_copy_label) },
            ) {
                Icon(Icons.Outlined.ContentCopy, contentDescription = null, modifier = Modifier.size(14.dp))
                Spacer(Modifier.width(4.dp))
                Text(stringResource(R.string.docs_code_copy), style = MaterialTheme.typography.labelMedium)
            }
        }
        Text(block.text, style = CodeBlockTextStyle, color = MaterialTheme.colorScheme.onSurface, modifier = Modifier.fillMaxWidth().padding(end = 8.dp))
    }
}
