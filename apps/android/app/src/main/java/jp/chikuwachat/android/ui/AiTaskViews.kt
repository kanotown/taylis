package jp.chikuwachat.android.ui

import android.util.Log
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.AutoAwesome
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.material.icons.outlined.TableChart
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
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
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import jp.chikuwachat.android.L10n
import jp.chikuwachat.android.R
import jp.chikuwachat.android.api.AiTaskOut
import jp.chikuwachat.android.app.AppController
import jp.chikuwachat.android.sync.AiTaskRunEnd
import jp.chikuwachat.android.sync.ChannelState
import kotlinx.coroutines.launch
import java.time.ZoneId

/**
 * Channel details (M241, docs/AI.md §15.14): 「AI の定期のしごと」, only when tasks post to this channel. Each row has
 * the name, the schedule and the next time, who made it, the last result, 停止中, and 実行しています… while a run is
 * under way, and the database its papers also go to with how the last run's went there (M248); for those who manage
 * it (its maker, the channel's owners, administrators: `can_manage`) 今すぐ試す, 止める / 再開 and 削除 (confirmed)
 * behind the row's menu. The list is read when the page opens and after each action
 * (its changes send no events, like the recurring posts); a run under way is read every 2 s until it ends, and a try of
 * mine then opens its would-be post in a sheet. Outcomes are said under the list, as in 「定期投稿」.
 */
@Composable
fun AiTasksSection(controller: AppController, channel: ChannelState, version: Int) {
    val store = controller.store
    val scope = rememberCoroutineScope()
    var rows by remember(channel.id) { mutableStateOf<List<AiTaskOut>?>(null) }
    var reload by remember { mutableIntStateOf(0) }
    var busy by remember { mutableStateOf<String?>(null) }
    var result by remember { mutableStateOf<Pair<Boolean, String>?>(null) }
    var confirmDelete by remember { mutableStateOf<AiTaskOut?>(null) }
    // The tasks whose run this page follows, and whether that run is a try it asked for itself.
    var following by remember(channel.id) { mutableStateOf(mapOf<String, Boolean>()) }
    // Runs followed once already: one that cannot be read is not asked for again on every reload, and my own try is
    // not taken up a second time from a list read while it was still open.
    val followed = remember(channel.id) { mutableSetOf<String>() }
    var preview by remember { mutableStateOf<AiTaskPreview?>(null) }
    val localTz = remember { ZoneId.systemDefault().id }
    LaunchedEffect(channel.id, reload) {
        val read = controller.channelAiTasks(channel.id)
        read.exceptionOrNull()?.let { Log.w("AiTasksSection", "could not read the channel's scheduled tasks", it) }
        rows = AiTasks.listAfterRead(rows, read)
    }

    fun watch(task: AiTaskOut, mine: Boolean, work: suspend () -> AiTaskRunEnd) {
        if (task.id in following) return
        following = following + (task.id to mine)
        scope.launch {
            val end = work()
            following = following - task.id
            when (val outcome = AiTasks.outcome(task.name, end, mine, store.me?.id, controller::describe)) {
                is AiTaskRunOutcome.Sheet -> preview = outcome.preview
                is AiTaskRunOutcome.Said -> result = false to outcome.text
                AiTaskRunOutcome.Quiet -> {}
            }
            reload += 1
        }
    }

    // A run under way when the list arrives (started elsewhere, or before the page was opened again) is followed too,
    // so its row's 実行しています… gives way to the result without opening the page again.
    LaunchedEffect(rows) {
        rows.orEmpty().forEach { task ->
            val runId = task.openRunId ?: return@forEach
            if (task.canManage && task.id !in following && followed.add(runId)) watch(task, mine = false) { controller.followAiTaskRun(runId) }
        }
    }

    fun act(task: AiTaskOut, done: String, action: suspend () -> Result<*>) {
        busy = task.id
        result = null
        scope.launch {
            action()
                .onSuccess { result = true to done; reload += 1 }
                .onFailure { result = false to controller.describe(it) }
            busy = null
        }
    }

    val list = rows
    if (!list.isNullOrEmpty()) {
        Text(
            stringResource(R.string.ai_tasks_title), style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.onSurfaceVariant,
            modifier = Modifier.padding(top = 12.dp, bottom = 4.dp).semantics { heading() },
        )
        Column(Modifier.fillMaxWidth().border(1.dp, MaterialTheme.colorScheme.outlineVariant, RoundedCornerShape(10.dp))) {
            list.forEachIndexed { index, task ->
                if (index > 0) HorizontalDivider()
                val ownerName = remember(version, task.ownerId) { task.ownerId?.let { store.users[it]?.displayName } }
                AiTaskRow(
                    task, ownerName, localTz, following = following[task.id], busy = busy == task.id,
                    membersOff = AiTasks.membersOff(controller.aiStatus, controller.isAdmin),
                    onAction = { action ->
                        when (action) {
                            AiTaskAction.PREVIEW -> {
                                result = null
                                watch(task, mine = true) { controller.previewAiTask(task.id) { run -> followed.add(run.id) } }
                            }
                            AiTaskAction.PAUSE -> act(task, L10n.str(R.string.ai_tasks_paused)) { controller.setAiTaskEnabled(task.id, false) }
                            AiTaskAction.RESUME -> act(task, L10n.str(R.string.ai_tasks_resumed)) { controller.setAiTaskEnabled(task.id, true) }
                            AiTaskAction.DELETE -> confirmDelete = task
                        }
                    },
                )
            }
        }
        result?.let { (ok, text) ->
            Text(text, style = MaterialTheme.typography.bodySmall, color = if (ok) MaterialTheme.colorScheme.onSurfaceVariant else MaterialTheme.colorScheme.error, modifier = Modifier.padding(top = 4.dp))
        }
        if (AiTasks.editNoteShown(controller.aiStatus)) {
            Text(stringResource(R.string.ai_tasks_edit_elsewhere), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = 4.dp))
        }
    }
    confirmDelete?.let { task ->
        AlertDialog(
            onDismissRequest = { confirmDelete = null },
            title = { Text(stringResource(R.string.ai_tasks_delete_title, task.name)) },
            text = { Text(stringResource(R.string.ai_tasks_delete_note)) },
            confirmButton = {
                TextButton(onClick = { confirmDelete = null; act(task, L10n.str(R.string.ai_tasks_deleted)) { controller.deleteAiTask(task.id) } }) {
                    Text(stringResource(R.string.ai_tasks_delete_confirm), color = MaterialTheme.colorScheme.error)
                }
            },
            dismissButton = { TextButton(onClick = { confirmDelete = null }) { Text(stringResource(R.string.common_cancel)) } },
        )
    }
    preview?.let { AiTaskPreviewSheet(controller, it, onDismiss = { preview = null }) }
}

/** `following`: null when this page follows no run of the task, true for a try it asked for, false for another run. */
@Composable
private fun AiTaskRow(task: AiTaskOut, ownerName: String?, localTz: String, following: Boolean?, busy: Boolean, membersOff: Boolean, onAction: (AiTaskAction) -> Unit) {
    Row(Modifier.fillMaxWidth().padding(start = 12.dp, top = 8.dp, bottom = 8.dp, end = 4.dp), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(Icons.Default.AutoAwesome, contentDescription = null, tint = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.size(16.dp))
                Text(task.name, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.padding(start = 6.dp).weight(1f, fill = false))
                if (!task.enabled) {
                    Text(
                        stringResource(R.string.common_paused), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                        modifier = Modifier.padding(start = 6.dp).background(MaterialTheme.colorScheme.surfaceVariant, RoundedCornerShape(4.dp)).padding(horizontal = 5.dp, vertical = 1.dp),
                    )
                }
            }
            Text(AiTasks.scheduleLine(task, localTz), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = 2.dp))
            Text(AiTasks.madeBy(task, ownerName), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis)
            if (AiTasks.running(task, following != null)) {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp), modifier = Modifier.padding(top = 2.dp)) {
                    CircularProgressIndicator(modifier = Modifier.size(12.dp), strokeWidth = 1.5.dp)
                    Text(
                        if (following == true) stringResource(R.string.ai_tasks_previewing) else stringResource(R.string.ai_tasks_running),
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.primary,
                    )
                }
            } else {
                AiTasks.lastLine(task)?.let { line ->
                    Text(
                        line, style = MaterialTheme.typography.bodySmall, maxLines = 3, overflow = TextOverflow.Ellipsis,
                        color = if (AiTasks.lastFailed(task)) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
            AiTasks.databaseLine(task)?.let { line ->
                val errorColor = MaterialTheme.colorScheme.error
                // Top-aligned: a long title or error wraps under the text, the icon stays by its first line.
                Row(verticalAlignment = Alignment.Top, horizontalArrangement = Arrangement.spacedBy(6.dp), modifier = Modifier.padding(top = 2.dp)) {
                    Icon(Icons.Outlined.TableChart, contentDescription = null, tint = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = 1.dp).size(14.dp))
                    Text(
                        buildAnnotatedString {
                            append(line.name)
                            line.last?.let { last ->
                                append(" · ")
                                if (line.failed) withStyle(SpanStyle(color = errorColor)) { append(last) } else append(last)
                            }
                        },
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 3, overflow = TextOverflow.Ellipsis,
                    )
                }
            }
        }
        val actions = AiTasks.actions(task, following != null, membersOff)
        if (actions.isNotEmpty()) {
            var menu by remember { mutableStateOf(false) }
            Box {
                IconButton(enabled = !busy, onClick = { menu = true }) { Icon(Icons.Default.MoreVert, contentDescription = stringResource(R.string.ai_tasks_actions_for, task.name)) }
                DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                    actions.forEach { action ->
                        DropdownMenuItem(
                            text = {
                                when (action) {
                                    AiTaskAction.PREVIEW -> Text(stringResource(R.string.ai_tasks_preview))
                                    AiTaskAction.PAUSE -> Text(stringResource(R.string.ai_tasks_pause))
                                    AiTaskAction.RESUME -> Text(stringResource(R.string.common_resume))
                                    AiTaskAction.DELETE -> Text(stringResource(R.string.common_delete), color = MaterialTheme.colorScheme.error)
                                }
                            },
                            onClick = { menu = false; onAction(action) },
                        )
                    }
                }
            }
        }
    }
}

/**
 * 今すぐ試す's result (§15.14): the would-be post drawn as a message body (as the summary sheet draws its Markdown),
 * with how many candidates it picked from — or 「紹介する新しい論文は見つかりませんでした」, or why the try failed.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun AiTaskPreviewSheet(controller: AppController, preview: AiTaskPreview, onDismiss: () -> Unit) {
    val sheet = rememberModalBottomSheetState(skipPartiallyExpanded = true)
    // sheet.hide() animates: the composition's scope (it has the frame clock), not controller.scope (see AiSummarySheet).
    val scope = rememberCoroutineScope()
    val store = controller.store
    val version by store.version.collectAsState()
    val run = preview.run
    fun close() {
        scope.launch { sheet.hide() }.invokeOnCompletion { onDismiss() }
    }
    ModalBottomSheet(onDismissRequest = onDismiss, sheetState = sheet) {
        Column(Modifier.fillMaxWidth().navigationBarsPadding().padding(horizontal = 20.dp).padding(bottom = 16.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(Icons.Default.AutoAwesome, contentDescription = null, tint = MaterialTheme.colorScheme.primary, modifier = Modifier.size(20.dp))
                Column(Modifier.weight(1f).padding(start = 8.dp)) {
                    Text(stringResource(R.string.ai_tasks_preview_title), style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold, modifier = Modifier.semantics { heading() })
                    Text(preview.taskName, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
            }
            Column(Modifier.weight(1f, fill = false).verticalScroll(rememberScrollState()).padding(vertical = 12.dp)) {
                val failure = AiTasks.previewFailure(run)
                if (failure != null) {
                    Text(failure, color = MaterialTheme.colorScheme.error)
                } else {
                    Text(AiTasks.previewStats(run), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(bottom = 8.dp))
                    val body = AiTasks.previewBody(run)
                    if (body == null) {
                        Text(stringResource(R.string.ai_tasks_preview_empty), color = MaterialTheme.colorScheme.onSurfaceVariant)
                    } else {
                        SelectionContainer {
                            MessageBody(
                                body, store.users, groups = store.groups,
                                customEmoji = store.customEmoji, emojiImages = store.emojiImages, emojiAnimations = store.emojiAnimations,
                                onNeedEmojiImage = { controller.loadEmojiImage(it) }, version = version,
                            )
                        }
                    }
                }
            }
            Text(stringResource(R.string.ai_tasks_preview_note), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            Row(Modifier.fillMaxWidth().padding(top = 4.dp), horizontalArrangement = Arrangement.End) {
                TextButton(onClick = ::close) { Text(stringResource(R.string.common_close)) }
            }
        }
    }
}
