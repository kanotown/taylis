package jp.chikuwachat.android.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import jp.chikuwachat.android.api.SystemEventOut
import jp.chikuwachat.android.sync.MessageState
import jp.chikuwachat.android.sync.Store
import jp.chikuwachat.android.R
import jp.chikuwachat.android.L10n

/**
 * M89 (MEMBERSHIP.md §5 items 2 and 3): a system row (`type != "user"`: the join / leave lines of M88, M245's merge
 * lines). The line is written from its `system_event` with the directory's names today (a renamed person reads with the
 * new name), the same rules as the desktop's `systemMessageText` (apps/desktop/src/ui/systemMessage.ts). The body (names
 * as they were, written by the server) stands in when the event is missing, of a kind this version does not know, or
 * names someone (or a channel) the directory does not have.
 */
object SystemMessages {
    /** 「A、B」 as the server writes the list (the Japanese comma, no 「と」). */
    fun joinNames(names: List<String>): String = names.joinToString(L10n.str(R.string.common_list_separator))

    /**
     * `channelOf` (M245, MEMBERSHIP.md §7): a channel's name for the merge lines, written 「#a、#b」; a channel it does not
     * know (or an event naming none) leaves the body, as an unknown person does.
     */
    fun text(body: String, event: SystemEventOut?, nameOf: (String) -> String?, channelOf: (String) -> String? = { null }): String {
        if (event == null) return body
        val actor = nameOf(event.actorId) ?: return body
        val others = event.userIds.map { nameOf(it) ?: return body }
        val list = joinNames(others)
        return when (event.kind) {
            "member_joined" -> L10n.str(R.string.system_messages_joined, actor)
            "member_left" -> L10n.str(R.string.system_messages_left, actor)
            "members_added" -> L10n.str(R.string.system_messages_added, actor, list)
            "member_removed" -> L10n.str(R.string.system_messages_removed, actor, list)
            "channels_merged" -> {
                val channels = channelList(event, channelOf) ?: return body
                L10n.str(R.string.system_messages_merged, actor, channels) +
                    (if (others.isNotEmpty()) L10n.str(R.string.system_messages_merged_joined, list) else "")
            }
            "channel_merged_into" -> channelList(event, channelOf)?.let { L10n.str(R.string.system_messages_merged_into, actor, it) } ?: body
            else -> body
        }
    }

    /** The event's channels as 「#a、#b」; null when it names none, or one without a name here. */
    private fun channelList(event: SystemEventOut, channelOf: (String) -> String?): String? {
        val ids = event.channelIds.orEmpty().ifEmpty { return null }
        val names = ids.map { id -> channelOf(id)?.takeIf { it.isNotEmpty() } ?: return null }
        return names.joinToString(L10n.str(R.string.common_list_separator)) { "#$it" }
    }

    /** [text] with the Store's directory (the people bootstrap listed, and me) and its channels' names. */
    fun text(message: MessageState, store: Store): String = text(
        message.body, message.systemEvent,
        nameOf = { id -> store.users[id]?.displayName ?: store.me?.takeIf { it.id == id }?.displayName },
        channelOf = { id -> store.channel(id)?.channel?.name },
    )
}

/**
 * One centered, muted line with its time: no picture, name, reactions, thread line, tap or long press (no actions sheet,
 * no 「ここから未読にする」). `highlighted`: the message a link or a search result points at.
 */
@Composable
fun SystemMessageRow(message: MessageState, store: Store, highlighted: Boolean = false) {
    val text = SystemMessages.text(message, store)
    val time = Timeline.timeLabel(message.createdAt)
    val muted = MaterialTheme.colorScheme.onSurfaceVariant
    Box(
        Modifier.fillMaxWidth().background(if (highlighted) MaterialTheme.colorScheme.tertiaryContainer else Color.Transparent)
            .padding(horizontal = 24.dp, vertical = 6.dp)
            .clearAndSetSemantics { contentDescription = "$text $time" },
        contentAlignment = Alignment.Center,
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(text, style = MaterialTheme.typography.bodySmall, color = muted, textAlign = TextAlign.Center, modifier = Modifier.weight(1f, fill = false))
            Box(Modifier.width(6.dp))
            Text(time, style = MaterialTheme.typography.labelSmall, color = muted.copy(alpha = 0.7f))
        }
    }
}
