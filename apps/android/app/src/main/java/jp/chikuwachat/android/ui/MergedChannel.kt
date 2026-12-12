package jp.chikuwachat.android.ui

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Merge
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import jp.chikuwachat.android.api.ChannelOut
import jp.chikuwachat.android.sync.ChannelState
import jp.chikuwachat.android.R
import jp.chikuwachat.android.L10n

/**
 * M245 (docs/MEMBERSHIP.md §7.3): an archived channel that was merged into another ([ChannelOut.mergedIntoId]; its history
 * stays here). Where the composer would be, in place of the archived line: 「このチャンネルは #A に統合されました（過去の
 * メッセージは読めます）」 and 「#A を開く」 when I may open A; 「…別のチャンネルに統合されました…」 without a button when A is
 * not in the Store. The same rules as the desktop's `MergedNotice` (apps/desktop/src/ui/MainScreen.tsx). Administrators
 * merge on the desktop / web only.
 */
object MergedChannel {
    /** `targetName`: the channel it went to (null: not in the Store); `openId`: the channel 「#name を開く」 opens (null: no button). */
    data class Notice(val targetName: String?, val openId: String?) {
        val text: String
            get() = targetName?.let { L10n.str(R.string.channel_pane_merged_into, it) } ?: L10n.str(R.string.channel_pane_merged_into_unknown)

        val openLabel: String? get() = if (openId != null && targetName != null) L10n.str(R.string.channel_pane_open_merged, targetName) else null
    }

    /**
     * What replaces the archived line, or null for a channel that is not archived or was not merged (the plain line stays).
     * `targetOf`: the Store's channel; `guest`: I am a guest (a public channel I am not in is not theirs to open).
     */
    fun notice(channel: ChannelOut, targetOf: (String) -> ChannelState?, guest: Boolean): Notice? {
        if (!channel.archived) return null
        val targetId = channel.mergedIntoId ?: return null
        val target = targetOf(targetId)
        val name = target?.channel?.name?.takeIf { it.isNotEmpty() } ?: return Notice(null, null)
        return Notice(name, target.id.takeIf { opens(target, guest) })
    }

    /** Whether I may open the channel merged into: not archived, and mine, or a public one to read first (not a guest's). */
    fun opens(target: ChannelState, guest: Boolean): Boolean =
        !target.channel.archived && (target.isMember || (target.channel.type == "public" && !guest))
}

/** [MergedChannel.Notice] where the composer would be; `onOpen` opens the channel merged into. */
@Composable
fun MergedNotice(notice: MergedChannel.Notice, onOpen: (String) -> Unit, modifier: Modifier = Modifier) {
    val muted = MaterialTheme.colorScheme.onSurfaceVariant
    Column(modifier.fillMaxWidth()) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Icon(Icons.Outlined.Merge, contentDescription = null, tint = muted)
            Text(notice.text, color = muted, style = MaterialTheme.typography.bodyMedium, modifier = Modifier.padding(start = 8.dp))
        }
        val openId = notice.openId
        val label = notice.openLabel
        if (openId != null && label != null) {
            OutlinedButton(onClick = { onOpen(openId) }, modifier = Modifier.fillMaxWidth().padding(top = 8.dp)) {
                Text(label, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
        }
    }
}
