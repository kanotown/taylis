package jp.chikuwachat.android.ui
import jp.chikuwachat.android.R
import jp.chikuwachat.android.L10n
import jp.chikuwachat.android.sync.ChannelState

/**
 * The composer's 「書式」 menu (仕上げ B, MOBILE_POLISH C2 / MUI-5; the same marks as iOS ComposerFormat.swift and the
 * web): the markdown the message body shows (BodyTokenizer), put around the selected text or at the cursor. A line
 * style goes at the start of each line the selection touches. Offsets are the text field's (UTF-16).
 */
enum class ComposerFormat(private val labelRes: Int) {
    BOLD(R.string.common_bold),
    ITALIC(R.string.composer_format_italic),
    STRIKE(R.string.composer_format_strikethrough),
    CODE(R.string.composer_format_code),
    CODE_BLOCK(R.string.composer_format_code_block),
    HEADING(R.string.common_heading),
    QUOTE(R.string.common_quote),
    BULLET(R.string.common_bulleted_list),
    NUMBERED(R.string.common_numbered_list),
    LINK(R.string.common_link);

    val label: String get() = L10n.str(labelRes)

    /** A text and its selection (`start == end`: the cursor). */
    data class Result(val text: String, val start: Int, val end: Int)

    /** The text with this format applied to [start]..[end]; where the cursor or selection goes after it. */
    fun apply(text: String, start: Int, end: Int): Result {
        val lower = minOf(start, end).coerceIn(0, text.length)
        val upper = maxOf(start, end).coerceIn(lower, text.length)
        val selected = text.substring(lower, upper)
        fun wrap(open: String, close: String): Result {
            val at = lower + open.length
            return Result(text.substring(0, lower) + open + selected + close + text.substring(upper), at, at + selected.length)
        }
        return when (this) {
            BOLD -> wrap("**", "**")
            ITALIC -> wrap("_", "_")
            STRIKE -> wrap("~~", "~~")
            CODE -> wrap("`", "`")
            CODE_BLOCK -> wrap((if (lower > 0 && text[lower - 1] != '\n') "\n" else "") + "```\n", "\n```")
            LINK -> if (selected.isEmpty()) wrap("[", "](https://)") else {
                val cursor = lower + selected.length + "[](https://".length
                Result(text.substring(0, lower) + "[" + selected + "](https://)" + text.substring(upper), cursor, cursor)
            }
            HEADING, QUOTE, BULLET, NUMBERED -> {
                // Every line the selection touches, from the start of the first one.
                var from = lower
                while (from > 0 && text[from - 1] != '\n') from--
                var to = upper
                while (to < text.length && text[to] != '\n') to++
                val lines = text.substring(from, to).split("\n")
                val marked = lines.mapIndexed { index, line ->
                    when (this) {
                        HEADING -> "## "
                        QUOTE -> "> "
                        BULLET -> "- "
                        else -> "${index + 1}. "
                    } + line
                }.joinToString("\n")
                val result = text.substring(0, from) + marked + text.substring(to)
                // One line: the cursor keeps its place after the mark; several: they stay selected.
                if (lines.size == 1) {
                    val shift = marked.length - lines[0].length
                    Result(result, lower + shift, upper + shift)
                } else {
                    Result(result, from, to + marked.length - (to - from))
                }
            }
        }
    }
}

/** What the composer shows and where text goes in (仕上げ B). */
object ComposerText {
    /**
     * The input's placeholder, as on iOS: 「#general へのメッセージ」, a DM 「山田 へのメッセージ」 (the conversation's
     * title, [channelTitle]), a thread 「スレッドに返信」.
     */
    fun placeholder(title: String?, inThread: Boolean): String = when {
        inThread -> L10n.str(R.string.composer_format_reply_in_thread)
        title.isNullOrBlank() || title == "#" -> L10n.str(R.string.common_message)
        else -> L10n.str(R.string.composer_format_message, title)
    }

    /**
     * M15c: a thread reply's 「#general にも送信」 (a DM's 「会話にも送信」), an item of the ＋ sheet with a checkbox, and a
     * chip over the input while it is on (MOBILE_UI.md §32, as iOS AlsoSendChoice). Null where a reply cannot also go to
     * the conversation: not a thread, not loaded, or a channel only its owners post in (M15a).
     */
    fun alsoSendLabel(channel: ChannelState?, inThread: Boolean, isAdmin: Boolean): String? = when {
        !inThread || channel == null || !channel.canPostTopLevel(isAdmin) -> null
        channel.channel.isDm -> L10n.str(R.string.composer_also_send_to_the_conversation)
        else -> L10n.str(R.string.composer_also_send_to, channel.channel.name ?: "")
    }

    /**
     * [inserted] in place of the selection [start]..[end] (clamped: a selection from before a send may be past the
     * end), the cursor after it.
     */
    fun insert(text: String, start: Int, end: Int, inserted: String): ComposerFormat.Result {
        val lower = minOf(start, end).coerceIn(0, text.length)
        val upper = maxOf(start, end).coerceIn(lower, text.length)
        val cursor = lower + inserted.length
        return ComposerFormat.Result(text.substring(0, lower) + inserted + text.substring(upper), cursor, cursor)
    }

    /**
     * The tool row's 「@」: an `@` at the cursor, after a space when the text before would join it to a word
     * (`abc@` is not a mention, [Mentions]); the completions then show as the name is typed.
     */
    fun mention(text: String, start: Int, end: Int): ComposerFormat.Result {
        val at = minOf(start, end).coerceIn(0, text.length)
        val before = text.getOrNull(at - 1)
        val joins = before != null && (before.isLetterOrDigit() && before.code < 0x80 || before in "._@<-")
        return insert(text, start, end, if (joins) " @" else "@")
    }
}
