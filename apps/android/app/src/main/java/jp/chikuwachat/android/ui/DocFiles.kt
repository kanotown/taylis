package jp.chikuwachat.android.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.InsertDriveFile
import androidx.compose.material.icons.outlined.AudioFile
import androidx.compose.material.icons.outlined.Block
import androidx.compose.material.icons.outlined.OpenInNew
import androidx.compose.material.icons.outlined.Refresh
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import jp.chikuwachat.android.R
import jp.chikuwachat.android.api.ApiException
import jp.chikuwachat.android.api.AttachmentOut
import jp.chikuwachat.android.app.AppController
import jp.chikuwachat.android.sync.DriveNames
import kotlinx.coroutines.delay

/**
 * M223 (docs/WIKI.md §34.3-4): how a file block of a canvas or a page (`[name](attachment:<id>)` alone on its line) is
 * drawn, apart from Compose so it can be unit tested. The block reads the file's metadata (GET /attachments/{id}) and
 * shows it as a message shows its attachment: a photo's thumbnail, a video's tile and player, a PDF's or Office file's
 * first page; any other file (a sound too: the phones play none in place, PREVIEWS.md §13) a card that downloads and
 * opens it in another app.
 */
object FileBlocks {
    enum class Look { IMAGE, VIDEO, DOCUMENT, FILE }

    /** What the block draws, by the type the server sniffed (as [AttachmentList] does for a message). */
    fun look(attachment: AttachmentOut): Look = when {
        attachment.isImage -> Look.IMAGE
        attachment.isVideo -> Look.VIDEO
        DocumentCards.showsCard(attachment) -> Look.DOCUMENT
        else -> Look.FILE
    }

    /** A sound (an `audio/` type; MIDI is a score, PREVIEWS.md §13): the card's icon only, it opens in another app. */
    fun isAudio(contentType: String): Boolean = contentType.trim().lowercase().let { it.startsWith("audio/") && "midi" !in it }

    /** The label written in the body differs from the file's own name: both are shown. */
    fun labelDiffers(label: String, filename: String): Boolean = label.trim().isNotEmpty() && label.trim() != filename

    /** The card's first line: the label as written, else the file's name. */
    fun title(label: String, filename: String): String = label.trim().ifEmpty { filename }

    /**
     * How the block ended reading the metadata: the file, one the server refuses or does not have (403 / 404 and the
     * like: 「このファイルは表示できません」, no retry), or a failure worth another try (the network, the server's 5xx).
     */
    sealed interface State {
        data object Loading : State
        data class Ready(val attachment: AttachmentOut) : State
        data object Unavailable : State
        data object Failed : State
    }

    fun state(result: Result<AttachmentOut>): State = result.fold(
        onSuccess = { State.Ready(it) },
        onFailure = { e -> if (e is ApiException.Api && !e.isRetryable && !e.isAuth) State.Unavailable else State.Failed },
    )

    /**
     * A preview still being made is read again now and then (a page's files get no events): after 5 s, doubling up to a
     * minute, at most [POLL_ROUNDS] times (about a quarter of an hour) while the block is on the screen.
     */
    const val POLL_ROUNDS = 20

    fun pollDelayMs(round: Int): Long = minOf(60_000L, 5_000L shl round.coerceIn(0, 4))
}

/**
 * M223: a file block. While the metadata comes: its name and a spinner; refused: 「このファイルは表示できません」 (the name
 * written in the body under it); failed: a tap (or the connection coming back) asks again. The message's own composables
 * draw the file ([ThumbnailImage], [VideoAttachment], [DocumentCard]); the label written in the body goes under them when
 * it is not the file's name.
 */
@Composable
fun FileBlock(block: BodyBlock.File, controller: AppController) {
    val id = block.attachmentId
    var state by remember(id) { mutableStateOf(controller.peekPageFile(id)?.let { FileBlocks.State.Ready(it) } ?: FileBlocks.State.Loading) }
    var tries by remember(id) { mutableIntStateOf(0) }
    val retryTick = controller.mediaRetry
    LaunchedEffect(id, retryTick) { if (state == FileBlocks.State.Failed) tries++ }
    LaunchedEffect(id, tries) {
        if (state is FileBlocks.State.Ready) return@LaunchedEffect
        state = FileBlocks.State.Loading
        state = FileBlocks.state(controller.pageFile(id))
    }
    val ready = (state as? FileBlocks.State.Ready)?.attachment
    if (ready?.preview?.isPending == true) LaunchedEffect(id) {
        for (round in 0 until FileBlocks.POLL_ROUNDS) {
            delay(FileBlocks.pollDelayMs(round))
            val next = controller.pageFile(id, fresh = true).getOrNull() ?: continue
            state = FileBlocks.State.Ready(next)
            if (next.preview?.isPending != true) break
        }
    }
    val muted = MaterialTheme.colorScheme.onSurfaceVariant
    Column(Modifier.fillMaxWidth().padding(vertical = 4.dp)) {
        when (val shown = state) {
            FileBlocks.State.Loading -> FileStatusRow(Icons.AutoMirrored.Outlined.InsertDriveFile, block.name, stringResource(R.string.common_loading), busy = true)
            FileBlocks.State.Unavailable -> FileStatusRow(Icons.Outlined.Block, stringResource(R.string.docs_file_unavailable), block.name)
            FileBlocks.State.Failed -> FileStatusRow(Icons.Outlined.Refresh, block.name, stringResource(R.string.docs_file_failed), onClick = { tries++ })
            is FileBlocks.State.Ready -> {
                val attachment = shown.attachment
                val look = FileBlocks.look(attachment)
                when (look) {
                    FileBlocks.Look.IMAGE -> ThumbnailImage(attachment, controller)
                    FileBlocks.Look.VIDEO -> VideoAttachment(attachment, controller)
                    FileBlocks.Look.DOCUMENT -> DocumentCard(attachment, controller)
                    FileBlocks.Look.FILE -> FileCard(block.name, attachment, controller)
                }
                if (look != FileBlocks.Look.FILE && FileBlocks.labelDiffers(block.name, attachment.filename)) {
                    Text(block.name, style = MaterialTheme.typography.bodySmall, color = muted, maxLines = 2, overflow = TextOverflow.Ellipsis, modifier = Modifier.padding(top = 4.dp))
                }
            }
        }
    }
}

/** The card of a file the block cannot show in place: the type's icon, the label (and the file's name when it differs), the size; a tap opens it. */
@Composable
private fun FileCard(label: String, attachment: AttachmentOut, controller: AppController) {
    val shape = RoundedCornerShape(8.dp)
    val muted = MaterialTheme.colorScheme.onSurfaceVariant
    val icon = if (FileBlocks.isAudio(attachment.contentType)) Icons.Outlined.AudioFile
    else driveIconVector(DriveNames.fileIcon(attachment.contentType, attachment.filename))
    Row(
        Modifier.widthIn(max = 420.dp).fillMaxWidth().clip(shape).border(1.dp, MaterialTheme.colorScheme.outlineVariant, shape)
            // As the message's file row: downloaded to the cache, then handed to another app (ACTION_VIEW).
            .clickable(onClickLabel = stringResource(R.string.common_open_in_another_app)) { controller.openAttachment(attachment) }
            .padding(10.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Box(
            Modifier.size(40.dp).clip(RoundedCornerShape(8.dp)).background(MaterialTheme.colorScheme.surfaceVariant),
            contentAlignment = Alignment.Center,
        ) { Icon(icon, contentDescription = null, tint = muted, modifier = Modifier.size(22.dp)) }
        Column(Modifier.weight(1f)) {
            FileNameText(FileBlocks.title(label, attachment.filename), style = MaterialTheme.typography.bodyMedium, fontWeight = FontWeight.Medium)
            if (FileBlocks.labelDiffers(label, attachment.filename)) FileNameText(attachment.filename, style = MaterialTheme.typography.labelSmall, color = muted)
            Text(formatSize(attachment.sizeBytes), style = MaterialTheme.typography.labelSmall, color = muted)
        }
        Icon(Icons.Outlined.OpenInNew, contentDescription = null, tint = muted, modifier = Modifier.size(18.dp))
    }
}

/** A file block that shows no file (yet): an icon, a line and a muted note; with [onClick] a tap asks again. */
@Composable
private fun FileStatusRow(icon: ImageVector, title: String, note: String, busy: Boolean = false, onClick: (() -> Unit)? = null) {
    val shape = RoundedCornerShape(8.dp)
    val muted = MaterialTheme.colorScheme.onSurfaceVariant
    Row(
        Modifier.widthIn(max = 420.dp).fillMaxWidth().clip(shape).border(1.dp, MaterialTheme.colorScheme.outlineVariant, shape)
            .then(if (onClick != null) Modifier.clickable(onClickLabel = stringResource(R.string.common_retry), onClick = onClick) else Modifier)
            .heightIn(min = 48.dp).padding(horizontal = 10.dp, vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        if (busy) CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
        else Icon(icon, contentDescription = null, tint = muted, modifier = Modifier.size(20.dp))
        Column(Modifier.weight(1f)) {
            Text(title, style = MaterialTheme.typography.bodyMedium, color = muted, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(note, style = MaterialTheme.typography.labelSmall, color = muted, maxLines = 2, overflow = TextOverflow.Ellipsis)
        }
    }
}
