package jp.chikuwachat.android.ui

import jp.chikuwachat.android.api.ChannelOut
import jp.chikuwachat.android.sync.ChannelState

/**
 * M244 (docs/SECURITY.md §3.1, MOBILE_UI.md 「参加できるチャンネル」): channels open to guests. Administrators and managers
 * open a public channel that is not a times to guests in its channel info; guests find it in 「チャンネルを探す」 and join
 * it themselves. A guest reads one only once in (no preview: its people are not theirs to see before), so in their
 * browser a row they are not in opens nothing and 「参加」 joins. The same rules as desktop's `canSetGuestJoinable` and
 * ChannelBrowserDialog.
 */
object GuestJoinable {
    /** The capability that switches it (docs/ROLES.md: administrators and managers). */
    const val CAPABILITY = "channels.manage"

    /** Whether I may open the channel to guests (or close it): channels.manage, a public channel, not a times, not archived. */
    fun canSet(channel: ChannelOut, can: (String) -> Boolean): Boolean =
        channel.type == "public" && channel.timesOwnerId == null && !channel.archived && can(CAPABILITY)

    /** What channel info shows a member: the switch, the one line 「ゲストも参加できるチャンネルです」, or nothing. */
    enum class Info { SWITCH, LINE, NONE }

    /** The switch for those who may set it; the line for the other members of an open channel; nothing otherwise. */
    fun info(channel: ChannelState, can: (String) -> Boolean): Info = when {
        channel.channel.isDm || !channel.isMember -> Info.NONE
        canSet(channel.channel, can) -> Info.SWITCH
        channel.channel.guestJoinable -> Info.LINE
        else -> Info.NONE
    }

    /** Whether a browser row opens its channel: mine, or a public one to read first (§7.6.1), never a guest's. */
    fun rowOpens(channel: ChannelOut, mine: Boolean, guest: Boolean): Boolean = mine || (channel.type == "public" && !guest)

    /** 「ゲストも参加可」 on a browser row: for everyone but guests (to them every channel they may join is one). */
    fun badge(channel: ChannelOut, guest: Boolean): Boolean = channel.guestJoinable && !guest

    /** The line under the browser's rows: nothing matched the filter, or (a guest, no filter) nothing to join. */
    enum class Empty { NOTHING_FOUND, NOTHING_TO_JOIN }

    /**
     * Which line ends the browser's list, if any: a guest with no filter typed sees 「参加できるチャンネルはまだありません。…」
     * while every row is one they are in (their own channels still listed above it); otherwise 「見つかりません」 when no
     * row is left. `mine`: whether I am in a row's channel.
     */
    fun emptyLine(rows: List<ChannelOut>, query: String, guest: Boolean, mine: (ChannelOut) -> Boolean): Empty? = when {
        guest && query.isBlank() -> if (rows.all(mine)) Empty.NOTHING_TO_JOIN else null
        rows.isEmpty() -> Empty.NOTHING_FOUND
        else -> null
    }
}
