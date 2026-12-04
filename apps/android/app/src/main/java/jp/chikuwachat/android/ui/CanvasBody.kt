package jp.chikuwachat.android.ui

import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.material.icons.outlined.AddTask
import androidx.compose.material.icons.outlined.BrokenImage
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.semantics.CustomAccessibilityAction
import androidx.compose.ui.semantics.customActions
import androidx.compose.material.icons.outlined.Edit
import androidx.compose.material.icons.outlined.Image
import androidx.compose.material3.Checkbox
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.ImageBitmap
import jp.chikuwachat.android.platform.BoundedImage
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.semantics
import androidx.compose.foundation.layout.Column
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.unit.dp
import jp.chikuwachat.android.api.AttachmentOut
import jp.chikuwachat.android.app.AppController
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import jp.chikuwachat.android.R
import androidx.compose.ui.res.stringResource
import jp.chikuwachat.android.L10n

/**
 * M46: one block of a canvas (CANVAS.md §4.2): the message renderer's blocks ([BodyBlockView]) plus tasks with boxes that
 * tick (§4.4 「チェックの切り替え」: `onToggle` null = the boxes only show), images of the canvas (the authenticated
 * loader; [CanvasImage]) and rules. A heading offers 「このセクションを編集」 when `onEditSection` is given.
 * M73 (CANVAS.md §18.3 / §18.5): an open checklist item's long press (and its accessibility action) offers
 * 「タスクにする」 when `onMakeTask` is given.
 * M227 (docs/WIKI.md §34.3-8): a page's reader gives a top-level block its [comments] — each part it draws on its own
 * (DocComments.kt) offers 「コメント」 on a long press and shows its threads' 💬.
 */
@Composable
fun CanvasBlockView(
    block: BodyBlock,
    inline: BodyInline,
    controller: AppController,
    onToggle: ((line: Int, done: Boolean) -> Unit)?,
    onEditSection: ((line: Int) -> Unit)?,
    onMakeTask: ((line: Int) -> Unit)? = null,
    comments: BlockComments? = null,
) {
    if (comments != null) {
        CommentedBlock(block, inline, controller, onToggle, onEditSection, comments)
        return
    }
    when (block) {
        is BodyBlock.Tasks -> CanvasTasksView(block, inline, onToggle, onMakeTask)
        is BodyBlock.Image -> CanvasImage(block.attachmentId, block.alt, controller, width = block.width, align = block.align, caption = true)
        // M156 (WIKI.md §32): a bookmark's card, `[[toc]]`, and code with its language and 「コピー」. M223 (§34.3-5): an
        // allowed provider's bookmark is its embed's card (opened in Custom Tabs), a file alone on its line the file.
        is BodyBlock.Bookmark -> block.embed?.let { EmbedBlock(block.url, it, controller) } ?: BookmarkBlock(block.url, inline, controller)
        is BodyBlock.File -> FileBlock(block, controller)
        is BodyBlock.Toc -> TocBlock()
        is BodyBlock.CodeBlock -> CanvasCodeBlock(block, controller)
        is BodyBlock.Heading -> CanvasHeading(block, inline, onEditSection)
        // M149 (WIKI.md §22.5): what a container holds is drawn here too (boxes tick with their lines in the body, images
        // load); a heading inside one offers no section editing (its section would run past the container's close).
        is BodyBlock.Callout -> CalloutBox(block, inline) { CanvasBlockView(it, inline, controller, onToggle, null, onMakeTask) }
        is BodyBlock.Toggle -> ToggleBox(block, inline) { CanvasBlockView(it, inline, controller, onToggle, null, onMakeTask) }
        is BodyBlock.Embed -> EmbeddedDatabase(block, controller)
        else -> BodyBlockView(block, inline)
    }
}

/** A canvas's (and a page's) checklist: boxes that tick; M227: [wrap] wraps each item (a page's comment unit). */
@Composable
internal fun CanvasTasksView(
    block: BodyBlock.Tasks, inline: BodyInline, onToggle: ((line: Int, done: Boolean) -> Unit)?, onMakeTask: ((line: Int) -> Unit)?,
    wrap: PartWrap? = null,
) {
    androidx.compose.foundation.layout.Column(Modifier.padding(vertical = 2.dp)) {
            block.items.forEachIndexed { index, item ->
                val label = visibleText(item.tokens)
                var menu by remember { mutableStateOf(false) }
                val makeTask = onMakeTask?.takeIf { !item.done }
                val row = @Composable { Box {
                    Row(
                        Modifier
                            .padding(start = (item.level * 24).dp)
                            .then(
                                if (makeTask == null) Modifier else Modifier
                                    // Under the box and the links (they take their own taps first): only a long press here.
                                    .pointerInput(item.line) { detectTapGestures(onLongPress = { menu = true }) }
                                    .semantics { customActions = listOf(CustomAccessibilityAction(L10n.str(R.string.common_make_a_task)) { makeTask(item.line); true }) },
                            ),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Checkbox(
                            checked = item.done,
                            onCheckedChange = onToggle?.let { toggle -> { done: Boolean -> toggle(item.line, done) } },
                            enabled = onToggle != null,
                            modifier = Modifier.semantics { contentDescription = (if (item.done) L10n.str(R.string.canvas_body_mark_not_done) else L10n.str(R.string.canvas_body_mark_done)) + label },
                        )
                        val built = inline.build(item.tokens)
                        Text(
                            built,
                            inlineContent = inline.inlineContent,
                            style = MaterialTheme.typography.bodyLarge,
                            color = if (item.done) MaterialTheme.colorScheme.onSurfaceVariant else MaterialTheme.colorScheme.onSurface,
                            textDecoration = if (item.done) TextDecoration.LineThrough else null,
                            // M233: a date chip read as its full date.
                            modifier = Modifier.weight(1f).spokenDates(built),
                        )
                    }
                    if (makeTask != null) {
                        DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                            DropdownMenuItem(
                                text = { Text(stringResource(R.string.common_make_a_task)) },
                                leadingIcon = { Icon(Icons.Outlined.AddTask, contentDescription = null) },
                                onClick = { menu = false; makeTask(item.line) },
                            )
                        }
                    }
                } }
                if (wrap == null) row() else wrap(index, row)
            }
    }
}

/** A heading of a canvas or page, with 「このセクションを編集」 when [onEditSection] is given. */
@Composable
private fun CanvasHeading(block: BodyBlock.Heading, inline: BodyInline, onEditSection: ((line: Int) -> Unit)?) {
    Row(
        verticalAlignment = Alignment.CenterVertically,
        modifier = Modifier.padding(top = if (block.level == 1) 10.dp else 6.dp).headingTarget(block.line),
    ) {
        val built = inline.build(block.tokens)
        Text(
            built,
            inlineContent = inline.inlineContent,
            // h4 (2026-10-16): the body's size and bold, as the message body's h4.
            style = when (block.level) { 1 -> MaterialTheme.typography.headlineSmall; 2 -> MaterialTheme.typography.titleLarge; 3 -> MaterialTheme.typography.titleMedium; else -> MaterialTheme.typography.bodyLarge },
            fontWeight = FontWeight.Bold,
            // M233: a date chip read as its full date.
            modifier = Modifier.weight(1f).spokenDates(built),
        )
        val line = block.line
        if (onEditSection != null && line != null) {
            IconButton(onClick = { onEditSection(line) }) {
                Icon(Icons.Outlined.Edit, contentDescription = stringResource(R.string.canvas_body_edit_this_section) + visibleText(block.tokens), tint = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.size(18.dp))
            }
        }
    }
}

/**
 * An image of the canvas (`![alt](attachment:<id>)`): its thumbnail, fetched with the session (the image is only
 * readable by the conversation's members, §4.10), the full image on a tap. One that cannot be read (someone else's
 * pending upload, another canvas's) shows as 「表示できない画像」. M193: one that failed (a poor network as well) is asked
 * again with a tap and when the connection comes back ([AppController.mediaRetry]); it stayed broken until the canvas
 * was opened again.
 */
@Composable
fun CanvasImage(
    attachmentId: String, alt: String, controller: AppController,
    /** M156 (WIKI.md §32.1): percent of the text column (null: as wide as the column allows, up to 480 dp). */
    width: Int? = null,
    /** M156: where a narrower image sits (null: left, the default). */
    align: ImageAlign? = null,
    /** M156: the alt text drawn under the image as its caption (a canvas's and a page's images). */
    caption: Boolean = false,
) {
    var attachment by remember(attachmentId) { mutableStateOf<AttachmentOut?>(null) }
    var bitmap by remember(attachmentId) { mutableStateOf<ImageBitmap?>(null) }
    var failed by remember(attachmentId) { mutableStateOf(false) }
    var viewing by remember(attachmentId) { mutableStateOf(false) }
    var tries by remember(attachmentId) { mutableIntStateOf(0) }
    val retryTick = controller.mediaRetry
    LaunchedEffect(attachmentId, retryTick) { if (failed) tries++ }
    LaunchedEffect(attachmentId, tries) {
        if (bitmap != null) return@LaunchedEffect
        failed = false
        val meta = controller.canvasAttachment(attachmentId)
        if (meta == null || !meta.contentType.startsWith("image/")) { failed = true; return@LaunchedEffect }
        attachment = meta
        val path = if (meta.hasThumbnail) "/api/v1/attachments/$attachmentId/thumbnail" else "/api/v1/attachments/$attachmentId/content?inline=1"
        bitmap = runCatching {
            val bytes = controller.fetchBytes(path)
            // Bounded (2026-11-16): the full image when there is no thumbnail, sampled down to what the column shows.
            withContext(Dispatchers.Default) { BoundedImage.image(bytes, THUMBNAIL_MAX_SIDE) }
        }.getOrNull()
        if (bitmap == null) failed = true
    }
    val shape = RoundedCornerShape(8.dp)
    val image = bitmap
    val shown = attachment
    // M156: a narrower image sits left, in the middle or right of the column; its caption under it.
    val place = when (align) {
        ImageAlign.CENTER -> Alignment.Center
        ImageAlign.RIGHT -> Alignment.CenterEnd
        else -> Alignment.CenterStart
    }
    Box(Modifier.fillMaxWidth().padding(vertical = 4.dp), contentAlignment = place) {
        when {
            image != null && shown != null -> Column(
                // As wide as the column allows (up to 480 dp), or the share written (`#w=`), in the image's own
                // proportions; a thumbnail is scaled up.
                if (width != null) Modifier.fillMaxWidth(width / 100f) else Modifier.widthIn(max = 480.dp).fillMaxWidth(),
                horizontalAlignment = if (align == ImageAlign.CENTER) Alignment.CenterHorizontally else Alignment.Start,
            ) {
                val w = shown.width ?: image.width
                val h = shown.height ?: image.height
                Image(
                    image, contentDescription = alt.ifEmpty { shown.filename }, contentScale = ContentScale.Fit,
                    modifier = Modifier.fillMaxWidth().aspectRatio(if (w > 0 && h > 0) w.toFloat() / h else 1.5f)
                        .clip(shape).clickable { viewing = true },
                )
                if (caption && alt.isNotBlank()) {
                    Text(
                        alt, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                        textAlign = if (align == ImageAlign.CENTER) androidx.compose.ui.text.style.TextAlign.Center else null,
                        modifier = Modifier.padding(top = 4.dp).clearAndSetSemantics {},
                    )
                }
            }
            else -> Row(
                Modifier.background(MaterialTheme.colorScheme.surfaceVariant, shape)
                    .then(if (failed) Modifier.clip(shape).clickable(onClickLabel = stringResource(R.string.common_retry)) { tries++ } else Modifier)
                    .padding(horizontal = 12.dp, vertical = 10.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Icon(if (failed) Icons.Outlined.BrokenImage else Icons.Outlined.Image, contentDescription = null, tint = MaterialTheme.colorScheme.onSurfaceVariant)
                Text(
                    if (failed) stringResource(R.string.canvas_body_image_cant_be_shown) + (alt.takeIf { it.isNotEmpty() }?.let { ": $it" } ?: "") else stringResource(R.string.canvas_body_loading_image),
                    style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
    }
    if (viewing && shown != null) ImageViewer(shown, controller, onDismiss = { viewing = false })
}

/** The width a canvas's text keeps on a wide screen (a line of Japanese stays readable). */
val CANVAS_TEXT_WIDTH = 760.dp

/** Full width up to [CANVAS_TEXT_WIDTH], centred. */
fun Modifier.canvasColumn(): Modifier = this.fillMaxWidth().widthIn(max = CANVAS_TEXT_WIDTH)
