package jp.chikuwachat.android.ui

import android.graphics.BitmapFactory
import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Add
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material.icons.outlined.Lock
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import jp.chikuwachat.android.L10n
import jp.chikuwachat.android.R
import jp.chikuwachat.android.api.DbProperty
import jp.chikuwachat.android.app.AppController
import jp.chikuwachat.android.platform.BoundedImage
import jp.chikuwachat.android.sync.DbFileRef
import jp.chikuwachat.android.sync.DbRollupValue
import jp.chikuwachat.android.sync.DriveNames
import jp.chikuwachat.android.sync.RowSession
import jp.chikuwachat.android.sync.WikiDbTypes
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.time.ZoneId

/*
 * M229 (docs/WIKI.md §34.16.3, §34.21): the database cells of the new property types — a status group's mark, a unique
 * ID, a files cell's chips (a tap opens the file as a page's file does: the photo viewer, the player, another app) and
 * its editor (「ファイルを追加」 uploads, × takes one off), a rollup's value (the related values as chips, 🔒 when some
 * links are not counted). The values are the server's (`RowOut.computed`).
 */

/** A status group's name (未着手・進行中・完了, the desktop's words). */
fun dbStatusGroupWord(group: String): String = L10n.str(
    when (group) {
        "doing" -> R.string.docs_db_status_doing
        "done" -> R.string.docs_db_status_done
        else -> R.string.docs_db_status_todo
    },
)

/** A status group's mark (the desktop's): an empty dashed ring (未着手), a half (進行中), a full one (完了). */
@Composable
fun DbStatusMark(group: String, modifier: Modifier = Modifier, color: Color = MaterialTheme.colorScheme.onSurfaceVariant) {
    Canvas(modifier.size(10.dp)) {
        val stroke = 1.5.dp.toPx()
        val radius = size.minDimension / 2 - stroke / 2
        val dashed = if (group == "todo") PathEffect.dashPathEffect(floatArrayOf(2.dp.toPx(), 1.5.dp.toPx())) else null
        drawCircle(color, radius, style = Stroke(stroke, pathEffect = dashed))
        when (group) {
            "doing" -> drawArc(
                color, startAngle = -90f, sweepAngle = 180f, useCenter = true,
                topLeft = Offset(stroke, stroke), size = Size(size.width - 2 * stroke, size.height - 2 * stroke),
            )
            "done" -> drawCircle(color, radius - stroke)
        }
    }
}

/** A rollup cell: its value (a list as chips), 🔒 when some links are not counted. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun DbRollupValueView(prop: DbProperty, rolled: DbRollupValue) {
    val list = WikiDbTypes.rollupList(rolled, L10n.locale)
    FlowRow(horizontalArrangement = Arrangement.spacedBy(4.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        if (list != null) {
            list.forEach { text ->
                Text(
                    text, style = MaterialTheme.typography.labelMedium, maxLines = 1, overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.background(MaterialTheme.colorScheme.surfaceVariant, RoundedCornerShape(6.dp)).padding(horizontal = 8.dp, vertical = 3.dp),
                )
            }
        } else {
            val text = WikiDbTypes.rollupText(
                prop, rolled, L10n.locale, ZoneId.systemDefault(), L10n.str(R.string.docs_db_date_pattern),
            ) { days -> L10n.plural(R.plurals.docs_db_calc_days, days, days) }
            Text(
                text.ifEmpty { "—" },
                style = if (WikiDbTypes.rollupIsNumeric(prop)) MaterialTheme.typography.bodyMedium.copy(fontFeatureSettings = "tnum") else MaterialTheme.typography.bodyMedium,
                color = if (text.isEmpty()) MaterialTheme.colorScheme.outline else MaterialTheme.colorScheme.onSurface,
            )
        }
        if (rolled.partial) {
            Icon(
                Icons.Outlined.Lock, contentDescription = stringResource(R.string.docs_db_rollup_partial), Modifier.size(14.dp).align(Alignment.CenterVertically),
                tint = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
}

/** A file of a files cell: an image's thumbnail (or the type's icon) and its name; a tap opens it. */
@Composable
fun DbFileChip(controller: AppController, file: DbFileRef, modifier: Modifier = Modifier) {
    Row(
        modifier.clip(RoundedCornerShape(6.dp)).background(MaterialTheme.colorScheme.surfaceVariant)
            .clickable(onClickLabel = stringResource(R.string.docs_db_open_file, file.filename)) { controller.openAttachmentById(file.id) }
            .padding(start = 4.dp, end = 8.dp, top = 3.dp, bottom = 3.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Box(Modifier.size(20.dp).clip(CircleShape), contentAlignment = Alignment.Center) {
            val path = file.thumbnailPath
            var bitmap by remember(file.id) { mutableStateOf<ImageBitmap?>(null) }
            if (path != null) {
                LaunchedEffect(file.id) {
                    bitmap = try {
                        val bytes = controller.fetchBytes(path)
                        withContext(Dispatchers.Default) {
                            val (w, h) = BoundedImage.bounds(bytes)?.takeIf { (w, h) -> BoundedImage.allowed(w, h, BoundedImage.MAX_PIXELS) }
                                ?: return@withContext null
                            var sample = 1
                            while (w / (sample * 2) >= CHIP_PIXELS && h / (sample * 2) >= CHIP_PIXELS) sample *= 2
                            runCatching { BitmapFactory.decodeByteArray(bytes, 0, bytes.size, BitmapFactory.Options().apply { inSampleSize = sample })?.asImageBitmap() }.getOrNull()
                        }
                    } catch (e: CancellationException) {
                        throw e
                    } catch (e: Exception) {
                        null
                    }
                }
            }
            val shown = bitmap
            if (shown != null) Image(shown, contentDescription = null, contentScale = ContentScale.Crop, modifier = Modifier.size(20.dp))
            else Icon(driveIconVector(DriveNames.fileIcon(file.contentType, file.filename)), null, Modifier.size(14.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        Spacer(Modifier.width(4.dp))
        Text(file.filename.ifBlank { L10n.str(R.string.docs_db_file) }, style = MaterialTheme.typography.labelMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
    }
}

/** A chip's picture is decoded at about this many pixels (20 dp, three times over). */
private const val CHIP_PIXELS = 64

/** A files cell's chips. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun DbFileChips(controller: AppController, files: List<DbFileRef>) {
    FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        files.forEach { DbFileChip(controller, it) }
    }
}

/**
 * A files cell's editor on the row's page: its files (a tap opens one, × takes it off) and 「ファイルを追加」 — each pick is
 * uploaded, then the cell names it after the others (the server binds my upload to the row's page; whoever reads the row
 * reads its files). Each change is written at once (the cell's own save: one op id, retried).
 */
@Composable
fun DbFilesDialog(controller: AppController, session: RowSession, prop: DbProperty, onDismiss: () -> Unit) {
    val rowVersion by session.version.collectAsState()
    val row = remember(rowVersion) { session.detail?.row }
    val files = row?.let { WikiDbTypes.filesOf(prop, it) }.orEmpty()
    var uploading by remember { mutableIntStateOf(0) }
    val scope = rememberCoroutineScope()
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { uris: List<Uri> ->
        if (uris.isEmpty()) return@rememberLauncherForActivityResult
        uploading += uris.size
        scope.launch {
            val added = ArrayList<String>()
            for (uri in uris) {
                try {
                    controller.uploadAttachment(uri).getOrNull()?.let { added += it.id }
                } finally {
                    uploading -= 1
                }
            }
            val current = session.detail?.row ?: return@launch
            if (added.isNotEmpty()) session.save(prop.id, WikiDbTypes.filesValue(WikiDbTypes.fileIds(prop, current), added = added))
        }
    }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(DbUi.propName(prop)) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                if (files.isEmpty() && uploading == 0) {
                    Text(stringResource(R.string.docs_db_no_files), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
                files.forEach { file ->
                    Row(Modifier.fillMaxWidth().heightIn(min = 40.dp), verticalAlignment = Alignment.CenterVertically) {
                        DbFileChip(controller, file, Modifier.weight(1f, fill = false))
                        Spacer(Modifier.weight(1f))
                        if (file.sizeBytes > 0) {
                            Text(formatSize(file.sizeBytes), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        }
                        IconButton(onClick = {
                            val current = session.detail?.row ?: return@IconButton
                            session.set(prop.id, WikiDbTypes.filesValue(WikiDbTypes.fileIds(prop, current), removed = file.id))
                        }) { Icon(Icons.Outlined.Close, stringResource(R.string.docs_db_remove_file, file.filename), Modifier.size(18.dp)) }
                    }
                }
                if (uploading > 0) {
                    Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.semantics(mergeDescendants = true) {}) {
                        CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp)
                        Spacer(Modifier.width(8.dp))
                        Text(stringResource(R.string.docs_db_uploading), style = MaterialTheme.typography.bodySmall)
                    }
                }
                OutlinedButton(onClick = { picker.launch(arrayOf("*/*")) }, enabled = row != null) {
                    Icon(Icons.Outlined.Add, null, Modifier.size(16.dp))
                    Spacer(Modifier.width(4.dp))
                    Text(stringResource(R.string.docs_db_add_file))
                }
                Text(stringResource(R.string.docs_db_files_readers), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        },
        confirmButton = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.docs_db_done)) } },
    )
}

/** A unique ID as the cell shows it (「EQ-12」): quiet, with tabular figures. */
@Composable
fun DbUniqueIdText(text: String) {
    Text(
        text, style = MaterialTheme.typography.bodyMedium.copy(fontFeatureSettings = "tnum"), color = MaterialTheme.colorScheme.onSurfaceVariant,
        modifier = Modifier.semantics { contentDescription = text },
    )
}
