package jp.chikuwachat.android.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.OpenInNew
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.outlined.Description
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import jp.chikuwachat.android.api.ReminderOut
import jp.chikuwachat.android.app.AppController
import kotlinx.coroutines.launch
import jp.chikuwachat.android.R
import jp.chikuwachat.android.L10n
import androidx.compose.ui.res.stringResource

/**
 * M233 (docs/WIKI.md §34.24): the words of a page's reminder — about a date mention on a page of 「ドキュメント」 — in the
 * list and in the notice of one that fires while the app is open (pure; the tests use it).
 */
object ReminderRows {
    /** A page row's title: the page's, 「無題」 when it has none (or I can no longer read it). */
    fun pageTitle(row: ReminderOut): String = row.pageTitle?.takeIf { it.isNotBlank() } ?: L10n.str(R.string.docs_untitled)

    /**
     * The line a fired reminder's notice shows: a message's preview, or for a page 「題名」：its line with the date (the
     * server's push `push.reminder.page`; the date's plain text when the line is gone).
     */
    fun line(row: ReminderOut): String {
        if (!row.isPage) return row.preview
        val text = row.preview.ifBlank { row.mention?.let(DateMentions::reading).orEmpty() }
        return L10n.str(R.string.reminders_page_line, pageTitle(row), text)
    }
}

/**
 * 「リマインダー」 (M12e): fired nudges wait for 完了 on top; pending ones list their time. M233: a page's reminder (a date
 * on a page) is a row of its own kind ([ReminderRow]); [onOpen] opens its page instead of a message.
 */
@Composable
fun RemindersPane(controller: AppController, version: Int, onOpen: (ReminderOut) -> Unit) {
    val store = controller.store
    val rows = remember(version) { store.listReminders() }
    val fired = rows.filter { it.status == "fired" }
    val pending = rows.filter { it.status == "pending" }
    LazyColumn(Modifier.fillMaxSize()) {
        if (rows.isEmpty()) {
            item {
                Column(Modifier.fillMaxWidth().padding(horizontal = 24.dp, vertical = 48.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                    Text(stringResource(R.string.reminders_pane_no_reminders), style = MaterialTheme.typography.titleSmall)
                    Text(stringResource(R.string.reminders_pane_long_press_a_message_and_choose), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, textAlign = TextAlign.Center, modifier = Modifier.padding(top = 4.dp))
                }
            }
        }
        if (fired.isNotEmpty()) {
            item { Text(stringResource(R.string.reminders_pane_delivered_reminders), style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(horizontal = 16.dp, vertical = 8.dp)) }
            items(fired, key = { "f:" + it.id }) { row -> ReminderRow(row, controller, onOpen) }
            item { Text(stringResource(R.string.reminders_pane_done_hint), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(horizontal = 16.dp, vertical = 8.dp)) }
        }
        if (pending.isNotEmpty()) {
            item { Text(stringResource(R.string.common_event), style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(horizontal = 16.dp, vertical = 8.dp)) }
            items(pending, key = { "p:" + it.id }) { row -> ReminderRow(row, controller, onOpen) }
        }
    }
}

/**
 * The row opens the message; 完了 (fired) / 取り消し (pending) sits at its trailing edge, and a long press offers the same
 * (2026-10-17: the action read as part of the text below it, and the badge seemed impossible to clear). M233: a page's
 * reminder shows a page icon and the page's title where a message's shows its conversation, its note, the page's line
 * with the date, and 「本文から日付が消えました」 once the date is gone from the page (it still reminds at its time); the
 * row opens the page.
 */
@Composable
private fun ReminderRow(row: ReminderOut, controller: AppController, onOpen: (ReminderOut) -> Unit) {
    val store = controller.store
    val fired = row.status == "fired"
    val action = stringResource(if (fired) R.string.common_done_2 else R.string.common_cancel_2)
    val close = { controller.scope.launch { controller.closeReminder(row) }; Unit }
    var menuOpen by remember { mutableStateOf(false) }
    Box {
        Row(
            Modifier.fillMaxWidth()
                .combinedClickable(onClick = { onOpen(row) }, onLongClick = { menuOpen = true }, onLongClickLabel = action)
                .padding(start = 16.dp, end = 12.dp, top = 8.dp, bottom = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Column(Modifier.weight(1f)) {
                // L4 (M31): the author asked me to acknowledge the message (not a reminder I set); L6 (M60): a recurring post's
                // due time passed without my reply in its thread (提出のお願い; the note names it and the due time).
                Recurring.reminderBadge(row.kind)?.let { badge ->
                    Text(
                        badge, style = MaterialTheme.typography.labelSmall, fontWeight = FontWeight.Bold, color = MaterialTheme.colorScheme.primary,
                        modifier = Modifier.padding(bottom = 2.dp).background(MaterialTheme.colorScheme.primary.copy(alpha = 0.12f), RoundedCornerShape(4.dp)).padding(horizontal = 6.dp, vertical = 2.dp),
                    )
                }
                Row(verticalAlignment = Alignment.CenterVertically) {
                    if (row.isPage) {
                        Icon(Icons.Outlined.Description, contentDescription = null, tint = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(end = 4.dp).size(16.dp))
                        Text(ReminderRows.pageTitle(row), style = MaterialTheme.typography.labelLarge, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f, fill = false))
                    } else {
                        Text(row.channelId?.let(store::channel)?.let { channelTitle(it, store) } ?: "?", style = MaterialTheme.typography.labelLarge, fontWeight = FontWeight.SemiBold)
                    }
                    Text(stringResource(if (fired) R.string.reminders_pane_reminded_at else R.string.reminders_pane_reminds_at, Schedule.label(row.remindAt)), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
                row.note?.takeIf { it.isNotBlank() }?.let { Text(it, style = MaterialTheme.typography.bodyMedium, fontWeight = FontWeight.Medium, modifier = Modifier.padding(top = 2.dp)) }
                // M233: a page's line is empty once its date is gone (the line below says so).
                if (!row.isPage || row.preview.isNotBlank()) {
                    Text(row.preview, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 2, overflow = TextOverflow.Ellipsis, modifier = Modifier.padding(top = 2.dp))
                }
                if (row.isPage && row.isOrphaned) {
                    Text(stringResource(R.string.reminders_pane_date_gone), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = 2.dp))
                }
            }
            Spacer(Modifier.width(8.dp))
            if (fired) {
                OutlinedButton(onClick = close, contentPadding = PaddingValues(horizontal = 12.dp)) {
                    Icon(Icons.Default.Check, contentDescription = null, modifier = Modifier.size(18.dp))
                    Spacer(Modifier.width(4.dp))
                    Text(action)
                }
            } else {
                TextButton(onClick = close, contentPadding = PaddingValues(horizontal = 12.dp)) { Text(action, color = MaterialTheme.colorScheme.onSurfaceVariant) }
            }
        }
        DropdownMenu(expanded = menuOpen, onDismissRequest = { menuOpen = false }) {
            DropdownMenuItem(
                text = { Text(stringResource(if (row.isPage) R.string.docs_open_page else R.string.task_form_screen_open_message)) },
                leadingIcon = { Icon(Icons.AutoMirrored.Filled.OpenInNew, contentDescription = null) },
                onClick = { menuOpen = false; onOpen(row) },
            )
            DropdownMenuItem(
                text = { Text(action) },
                leadingIcon = { Icon(if (fired) Icons.Default.Check else Icons.Default.Close, contentDescription = null) },
                onClick = { menuOpen = false; close() },
            )
        }
    }
    HorizontalDivider()
}
