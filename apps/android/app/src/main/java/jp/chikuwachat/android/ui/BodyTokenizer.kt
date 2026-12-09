package jp.chikuwachat.android.ui

import jp.chikuwachat.android.api.AttachmentOut
import jp.chikuwachat.android.api.GroupOut
import jp.chikuwachat.android.api.UserPublic
import jp.chikuwachat.android.sync.Store
import jp.chikuwachat.android.R
import jp.chikuwachat.android.L10n

/**
 * Message body format (DATA_MODEL.md "本文の形式"): plain text plus a light markdown subset shared with the other clients.
 *
 * The canvas dialect (CANVAS.md §4.2, `parseBlocks(body, canvas = true)`, M46) adds tasks ("- [ ] item" / "- [x] item",
 * "*" too, two leading spaces nest), images of the canvas ("![alt](attachment:<uuid>)" on a line of its own; other image
 * URLs stay text) and rules ("---" between blank lines). Messages keep showing all of these as text.
 * apps/shared/canvas_markdown.json holds the cases the three clients share (CanvasMarkdownTest). M83: the hidden task
 * markers (` <!--task:<id>-->`, CanvasMarkers.kt) are left out in the canvas dialect. M149 (WIKI.md §22.5): callouts
 * (`::: callout 💡` … `:::`), toggles (`::: toggle 見出し` … `:::`) and embedded databases
 * (`![label](page:<uuid>#view=<id>)`), the `containers` cases of the same file. M156 (WIKI.md §32): callout colours
 * (`tone=`), toggle headings (`::: toggle ## 見出し`), an image's width / alignment (`#w=60&align=center`), bookmarks (a
 * URL alone in its paragraph), `[[toc]]` and `==highlight==` — the `m156` cases, and inline-format.json `highlight`.
 * M223 (WIKI.md §34.3-4 / -5): a line that is only a link to a file (`[name](attachment:<uuid>)`) is a file block, and a
 * bookmark of an allowed provider (apps/shared/embed-providers.json) carries its embed — the `m223` cases.
 * M233 (WIKI.md §34.24): date mentions (`<@date:2026-12-04>`, `<@date:2026-12-04T15:00+09:00>`) are chips in the canvas
 * dialect — inline-format.json `date_mention`, [DateMentions].
 * M230 (WIKI.md §34.26): text colours (`{red}text{/}`) and background colours (`=={red}text==`) in the canvas dialect —
 * inline-format.json `color`, [TextColors].
 */
sealed class BodyToken {
    data class Text(val text: String) : BodyToken()
    data class Bold(val text: String) : BodyToken()
    data class Italic(val text: String) : BodyToken()
    data class Strike(val text: String) : BodyToken()
    /**
     * M156: `==text==`, the canvas dialect's marker (inline-format.json `highlight`); never in messages. M230: [color] is
     * a background colour's name (`=={red}text==`, [TextColors]), null for the one marker colour.
     */
    data class Highlight(val text: String, val color: String? = null) : BodyToken()
    data class Code(val text: String) : BodyToken()
    data class CodeBlock(val text: String, val lang: String? = null) : BodyToken()
    data class Link(val url: String, val label: String? = null) : BodyToken()
    data class Mention(val userId: String) : BodyToken()
    data class MentionGroup(val groupId: String) : BodyToken()
    data class MentionAll(val target: String) : BodyToken()
    /**
     * M233 (inline-format.json `date_mention`): a date chip of the canvas dialect, its value as written (a checked date,
     * [DateMentions.parse]); never in messages, nor inside emphasis or a highlight.
     */
    data class DateMention(val value: String) : BodyToken()
    /** TeX math (apps/shared/math.json): the formula as written; [display] for `$$…$$` within a line. */
    data class Math(val tex: String, val display: Boolean = false) : BodyToken()
    /**
     * M230 (inline-format.json `color`): a text colour of the canvas dialect, `{red}text{/}` — its name ([TextColors]) and
     * the text between read again as a line of the canvas dialect (bold, links, mentions, dates, math, highlights; never
     * another colour); never in messages.
     */
    data class Color(val name: String, val tokens: List<BodyToken>) : BodyToken()
    data object Newline : BodyToken()
}

/** One list item (apps/shared/lists.json): its level (0–2), its kind, its number (0 for a bullet) and the marker drawn. */
data class BodyListItem(
    val level: Int,
    val tokens: List<BodyToken>,
    val ordered: Boolean = false,
    val number: Int = 0,
    val marker: String = "•",
)

/** A task of the canvas dialect: `line` is its line in the body (0-based), which a tick changes. */
data class BodyTaskItem(val level: Int, val done: Boolean, val tokens: List<BodyToken>, val line: Int)

sealed class BodyBlock {
    /** `line`: the heading's line in the body (canvas only; the outline and the section editor use it). */
    data class Heading(val level: Int, val tokens: List<BodyToken>, val line: Int? = null) : BodyBlock()
    data class Paragraph(val lines: List<List<BodyToken>>) : BodyBlock()
    /** Quoted lines (">" and one space stripped) as [Paragraph]s and [ListBlock]s (apps/shared/lists.json `quoted`). */
    data class Quote(val blocks: List<BodyBlock>) : BodyBlock()
    data class ListBlock(val ordered: Boolean, val start: Int, val items: List<BodyListItem>) : BodyBlock()
    data class CodeBlock(val text: String, val lang: String?) : BodyBlock()
    /** Display math: `$$…$$` on a line (or lines) of its own (apps/shared/math.json). */
    data class Math(val tex: String) : BodyBlock()
    /** M15g: a GFM table; rows have exactly as many cells as the header. */
    data class Table(val align: List<TableAlign>, val header: List<List<BodyToken>>, val rows: List<List<List<BodyToken>>>) : BodyBlock()
    // The canvas dialect (CANVAS.md §4.2).
    data class Tasks(val items: List<BodyTaskItem>) : BodyBlock()
    /**
     * M156 (canvas_markdown.json `m156`): `width` (10–100, percent of the text column) and `align` from the fragment
     * after the id (`#w=60&align=center`); null when not written (or not readable). The alt text is the caption.
     */
    data class Image(val alt: String, val attachmentId: String, val line: Int, val width: Int? = null, val align: ImageAlign? = null) : BodyBlock()
    data object Rule : BodyBlock()
    /**
     * M156: a URL alone in its paragraph (blank lines or the paragraph's ends around it), drawn as a link card. M223:
     * [embed] is the allowed provider it embeds as ([EmbedProviders]), null for any other URL.
     */
    data class Bookmark(val url: String, val line: Int, val embed: EmbedMatch? = null) : BodyBlock()
    /**
     * M223 (canvas_markdown.json `m223`): a line that is only `[name](attachment:<uuid>)` — a file of the page drawn by
     * its type (a card, a player, a document's first page). [name] is the label as written, [attachmentId] lower case.
     */
    data class File(val name: String, val attachmentId: String, val line: Int) : BodyBlock()
    /** M156: `[[toc]]` on a line of its own: the page's outline ([CanvasText.outline]). */
    data class Toc(val line: Int) : BodyBlock()
    /**
     * M149 (WIKI.md §22.5, apps/shared/canvas_markdown.json `containers`): `::: callout [icon]` … `:::`, its content read
     * as the top level. `line`: the opener's line in the body. M156: [color] is the colour written (`tone=blue`), which
     * [tone] already is; null when none was (the icon's tint).
     */
    data class Callout(val icon: String?, val tone: CalloutTone, val blocks: List<BodyBlock>, val line: Int, val color: CalloutTone? = null) : BodyBlock()
    /**
     * M149: `::: toggle [title]` … `:::` (open or closed per device, never in the body); `line`: the opener's. M156:
     * [heading] 1–3 for a toggle heading (`::: toggle ## 見出し`), null for a plain toggle.
     */
    data class Toggle(val title: List<BodyToken>, val blocks: List<BodyBlock>, val line: Int, val heading: Int? = null) : BodyBlock()
    /** M149: an embedded database `![label](page:<uuid>#view=<view id>)` on a line of its own (no view: the first). */
    data class Embed(val label: String, val pageId: String, val viewId: String?, val line: Int) : BodyBlock()
}

/**
 * A callout's tint (apps/shared/canvas_markdown.json `containers.tones`); M156: Notion's palette, written `tone=<name>`
 * after the icon (`m156.tones`), in the menu's order.
 */
enum class CalloutTone(val key: String) {
    GRAY("gray"), BROWN("brown"), ORANGE("orange"), YELLOW("yellow"), GREEN("green"), BLUE("blue"), PURPLE("purple"), PINK("pink"), RED("red");

    companion object {
        fun of(key: String): CalloutTone? = entries.firstOrNull { it.key == key }
    }
}

/** M156: an image's alignment (`#align=`). */
enum class ImageAlign(val key: String) { LEFT("left"), CENTER("center"), RIGHT("right") }

private val TONES: Map<String, CalloutTone> = buildMap {
    listOf("💡", "⚠", "⭐", "🔔", "✨").forEach { put(it, CalloutTone.YELLOW) }
    listOf("❗", "‼", "🚨", "❌", "⛔", "🚫", "🔥").forEach { put(it, CalloutTone.RED) }
    listOf("✅", "✔", "🌱", "👍", "🎉", "⭕").forEach { put(it, CalloutTone.GREEN) }
    listOf("ℹ", "📝", "💬", "📌", "❓", "🔍", "📘").forEach { put(it, CalloutTone.BLUE) }
}

/** The tint of a callout with this icon: the icon without U+FE0F looked up; anything else (and none) is gray. */
fun calloutTone(icon: String?): CalloutTone = icon?.let { TONES[it.replace("️", "")] } ?: CalloutTone.GRAY

/** M156: a callout opener's rest and its colour word (`💡 tone=blue` → icon 💡, colour blue; an unknown name is dropped). */
fun calloutParts(rest: String): Pair<String?, CalloutTone?> {
    val trimmed = rest.trim()
    val match = TONE_WORD.find(trimmed) ?: return trimmed.ifEmpty { null } to null
    val icon = trimmed.substring(0, match.range.first).trim()
    return icon.ifEmpty { null } to CalloutTone.of(match.groupValues[1])
}
private val TONE_WORD = Regex("""(?:^|[ \t]+)tone=([a-z]+)$""")

/** M156: a toggle's title as a toggle heading (`## 見出し` → 2 and 見出し), else null and the title as written. */
fun toggleParts(rest: String): Pair<Int?, String> {
    val trimmed = rest.trim()
    val match = TOGGLE_HEADING.matchEntire(trimmed) ?: return null to trimmed
    return match.groupValues[1].length to match.groupValues[2]
}
private val TOGGLE_HEADING = Regex("""^(#{1,3})[ \t]+(\S.*)$""")

/**
 * M156: an image's fragment (`w=60&align=center`, without the `#`): split on `&`, each piece at its first `=`; the first
 * piece with a key counts (a later repeat is ignored, even when the first one's value is bad). A width of 10–100 written
 * without a leading zero and left / center / right are read; anything else (unknown keys too) is ignored.
 */
fun imageFragment(fragment: String): Pair<Int?, ImageAlign?> {
    var width: Int? = null
    var align: ImageAlign? = null
    val seen = HashSet<String>()
    for (piece in fragment.split('&')) {
        val at = piece.indexOf('=')
        if (at <= 0) continue
        val key = piece.substring(0, at)
        if (!seen.add(key)) continue
        val value = piece.substring(at + 1)
        when (key) {
            "w" -> if (IMAGE_WIDTH.matches(value) && value.toInt() in 10..100) width = value.toInt()
            "align" -> align = ImageAlign.entries.firstOrNull { it.key == value }
        }
    }
    return width to align
}
private val IMAGE_WIDTH = Regex("""^[1-9][0-9]{0,2}$""")

/**
 * M156: a line that is only a bare URL (spaces and tabs around it) as the bare-URL rule takes it: the URL, else null.
 * A line starting with anything else (a zero-width space: the editor's 「リンク」) is not one.
 */
fun loneUrl(line: String): String? {
    if (!LONE_URL_START.containsMatchIn(line)) return null
    val trimmed = line.trim(' ', '\t')
    val only = tokenizeDocInline(trimmed).singleOrNull() as? BodyToken.Link ?: return null
    return trimmed.takeIf { only.label == null && only.url == trimmed }
}
private val LONE_URL_START = Regex("""^[ \t]*https?://""")

/** M156: `[[toc]]` on a line of its own (lower case, nothing before it, spaces or tabs after it). */
val TOC_LINE = Regex("""^\[\[toc\]\][ \t]*$""")

/** M149: a container's opener (`::: callout 💡`, `::: toggle 見出し`) and its close (`:::`). */
val CONTAINER_OPEN = Regex("""^:::[ \t]*(callout|toggle)(?:[ \t]+(.*?))?[ \t]*$""")
val CONTAINER_CLOSE = Regex("""^:::[ \t]*$""")

/** Containers nest at most this deep (a toggle in a callout; WIKI.md §22.5). */
const val CONTAINER_DEPTH = 2

// The id is read in either case and kept in lower case; `#view=` names the view (none: the database's first).
private val EMBED_LINE = Regex("""^!\[([^\]\n]*)\]\(page:([0-9a-fA-F-]{36})(?:#view=([A-Za-z0-9_-]{1,40}))?\)\s*$""")

/** A task line, as the server counts it (server/app/modules/canvases/service.py TASK_LINE). */
val TASK_LINE = Regex("""^([ \t]*)[-*] \[([ xX])\](?: (.*))?$""")
// M156: a fragment after the id (`#w=60&align=center`); a space or `)` in it makes the line text. The id in either case
// (Swift writes upper case), kept in lower case. Before M156 the `)` had to follow the id: such a line showed as text.
private val IMAGE_LINE = Regex("""^!\[([^\]\n]*)\]\(attachment:([0-9a-f-]{36})(?:#([^)\s\p{Z}]*))?\)\s*$""", RegexOption.IGNORE_CASE)
private val RULE_LINE = Regex("""^-{3,}\s*$""")
// M223: a link to a file alone on its line (nothing before the `[`, spaces and tabs after the `)`): a file block. An
// empty label, a fragment after the id or anything else on the line keeps it the inline link (or text) it was.
private val FILE_LINE = Regex("""^\[([^\[\]\n]+)\]\(attachment:([0-9a-fA-F-]{36})\)[ \t]*$""")

// M107 (apps/shared/inline-format.json): `_` emphasis follows CommonMark's word rule: the opening `_` is not preceded and the
// closing one not followed by a letter, digit or `_`, so snake_case and e-mail addresses stay as they are. `\_` `\*` `\~`
// `\`` are the literal character (also inside emphasis). E-mail addresses (and the shrug, which keeps its backslash) are
// text tokens of their own, so emphasis and escapes are never read inside them. Inside `_…_` an `_` counts only after a
// letter or digit (snake_case): one after anything else could open emphasis itself, so the search for a closer stops there
// and the rule runs in linear time (2026-11-16: `_a ` repeated took seconds; the shared `timing` list).
// The math alternatives are written as unrolled loops (`[^$\n\\]*(?:\\.[^$\n\\]*)*`): java.util.regex recurses once per
// repetition of a group with alternatives, so `(?:\\.|[^$\n\\])*?` overflowed the stack on a formula of MATH_MAX_LENGTH+ chars.
private const val INLINE =
    // i18n: keep (inline-format pattern)
    """(\*\*((?:\\.|[^*\n\\])+?)\*\*)|(``(?!`)(?:[^`\n]|`(?!`))+?``(?!`)|`([^`\n]+)`)|(\*((?:\\.|[^*\n\\])+)\*)|((?<![\p{L}\p{N}_])_(?![\s\u3000_])((?:\\.|[^\n\\_]|(?<=[\p{L}\p{N}])_)*?(?:\\.|[^\s\u3000_\\]))_(?![\p{L}\p{N}_]))|(~~((?:\\.|[^~\n\\])+)~~)|(\[([^\[\]\n]+)\]\((https?://[^\s)]+)\))|(<@group:([0-9a-f-]{36})>)|(<@([0-9a-f-]{36})>)|(<!(channel|here)>)|(https?://[^\s\p{Z}<>\u3000-\u303F\uFF00-\uFFEF]+)|(\\([_*~`$]))|([A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63}){1,8}|¯\\_\(ツ\)_/¯)|(\$\$((?=[^$\n])[^$\n\\]*(?:\\.[^$\n\\]*)*)\$\$)|(\$(?![\s$])([^$\n\\]*(?:\\.[^$\n\\]*)*(?:(?<!\s)|(?<=\\\s)))\$(?![0-9A-Za-z]))"""
private val INLINE_PATTERN = Regex(INLINE)

/**
 * M122 (docs/WIKI.md §2.3): the canvas dialect's links also point at a page (`[名前](page:<uuid>)`) or a file
 * (`[名前](attachment:<uuid>)`); the same groups as [INLINE], only the link's target is wider. Messages keep [INLINE].
 */
private val DOC_INLINE_PATTERN = Regex(
    INLINE.replace("""\((https?://[^\s)]+)\)""", """\((https?://[^\s)]+|(?:page|attachment):[0-9a-fA-F-]{36})\)""")
        // M156: `\=` is a literal `=` in the canvas dialect. M230: so is `\{` right before a colour's name and `}` or
        // before `/}` (the group's numbers stay).
        .replace("""(\\([_*~`$]))""", """(\\([_*~`$=]|\{(?=(?:gray|brown|orange|yellow|green|blue|purple|pink|red|/)\})))""") +
        "|" + HIGHLIGHT + "|" + DATE_MENTION + "|" + COLOR,
)

/**
 * M156 (apps/shared/inline-format.json `highlight`): `==text==` in the canvas dialect (groups 28–29, after every other
 * construct, so the leftmost one wins as everywhere). The opener is followed by neither white space nor `=`, the closer
 * preceded by neither (an escaped character counts as text); no `=` or line break between. Written as an unrolled loop
 * like the math (java.util.regex recurses once per repetition of a group with alternatives): the text runs to the first
 * `=`, so taking as much as it can is the same as the shared pattern's lazy match.
 */
// i18n: keep (inline-format pattern)
private const val HIGHLIGHT = """(==(?![\s\p{Z}=])([^=\n\\]*(?:\\.[^=\n\\]*)*)(?:(?<![\s\p{Z}])|(?<=\\[\s\p{Z}]))==)"""

/**
 * M233 (apps/shared/inline-format.json `date_mention`): `<@date:2026-12-04>` or `<@date:2026-12-04T15:00+09:00>` in the
 * canvas dialect (groups 30–31), after every other alternative but [COLOR]: a code span, a link or emphasis that starts
 * first keeps it as text. Fixed length, so no recursion (unlike the highlight). The value is checked after the match ([DateMentions.parse]);
 * one that is not a real date leaves the whole match the text it was. `[0-9]`, not `\d` (Android's ICU takes any
 * Unicode digit for `\d`).
 */
private const val DATE_MENTION = """(<@date:([0-9]{4}-[0-9]{2}-[0-9]{2}(?:T[0-9]{2}:[0-9]{2}[+-][0-9]{2}:[0-9]{2})?)>)"""

/**
 * M230 (apps/shared/inline-format.json `color`): a text colour `{red}text{/}` in the canvas dialect (groups 32–34: the
 * whole, the name, the text between), the last alternative, so a code span, a link, emphasis, a highlight or a URL that
 * starts first keeps the braces as its text. The opener and the first closer `{/}` on one line, at least one character
 * between and no opener between (one there could start a span itself, so the search stops: colours never nest); an
 * escaped character counts as text. Unrolled like [HIGHLIGHT] (java.util.regex recurses once per repetition of a group
 * with alternatives): it repeats once per backslash or other `{` in the span, not per character.
 */
// i18n: keep (inline-format pattern)
private const val COLOR = """(\{(gray|brown|orange|yellow|green|blue|purple|pink|red)\}(?!\{/\})([^\\\n{]*(?:(?:\\.|\{(?!(?:gray|brown|orange|yellow|green|blue|purple|pink|red|/)\}))[^\\\n{]*)*)\{/\})"""

/**
 * M230: a background colour — a highlight's text as written starting with a colour's name in braces and something that
 * is not white space after it (`=={red}text==`); else the whole is the marker's text.
 */
// i18n: keep (inline-format pattern)
private val BACKGROUND_NAME = Regex("""^\{(gray|brown|orange|yellow|green|blue|purple|pink|red)\}(?=[^\s\p{Z}])""")

/** M156: the canvas dialect's escapes (`\=` too). M230: `\{` before a colour's name and `}`, or before `/}`. */
private val ESCAPED_CANVAS = Regex("""\\([_*~`$=]|\{(?=(?:gray|brown|orange|yellow|green|blue|purple|pink|red|/)\}))""")
private val FULL_PATTERN = Regex("""(```([\s\S]*?)```)|$INLINE|(\n)""")
private val FENCE_OPEN = Regex("""^```([A-Za-z0-9_+#.-]{0,20})\s*$""")
private val FENCE_CLOSE = Regex("""^```\s*$""")
/**
 * The space of a list line's indent and after its marker: JavaScript's `\s` (the desktop reader and the page editor),
 * which also takes the full-width space and the other Unicode spaces; Java's `\s` is ASCII only, so 「-　項目」 and
 * 「　- 項目」 were text here and a list everywhere else (2026-12-10, apps/shared/lists.json).
 */
private const val JS_SPACE = """[\t\n\u000B\f\r \u00A0\u1680\u2000-\u200A\u2028\u2029\u202F\u205F\u3000\uFEFF]"""
private val BULLET = Regex("""^($JS_SPACE*)[-*•]$JS_SPACE+(.*)$""")
private val NUMBERED = Regex("""^($JS_SPACE*)(\d{1,3})\.$JS_SPACE+(.*)$""")
private val QUOTE = Regex("""^>\s?(.*)$""")
private val HEADING = Regex("""^(#{1,4})\s+(\S.*)$""")
private val TABLE_SEPARATOR = Regex("""^[ \t]*\|?[ \t]*:?-+:?[ \t]*(?:\|[ \t]*:?-+:?[ \t]*)*\|?[ \t]*$""")

/** M15g: a column's alignment from its separator cell (":--" left, ":-:" center, "--:" right). */
enum class TableAlign { NONE, LEFT, CENTER, RIGHT }

/** M15g: the cells of a table row; "\|" is a literal pipe, outer pipes are optional. */
fun splitTableRow(line: String): List<String> {
    var text = line.trim()
    if (text.startsWith("|")) text = text.drop(1)
    if (text.endsWith("|") && !text.endsWith("\\|")) text = text.dropLast(1)
    val cells = ArrayList<String>()
    val current = StringBuilder()
    var i = 0
    while (i < text.length) {
        val ch = text[i]
        if (ch == '\\' && i + 1 < text.length && text[i + 1] == '|') {
            current.append('|')
            i += 2
            continue
        }
        if (ch == '|') {
            cells.add(current.toString().trim())
            current.clear()
        } else {
            current.append(ch)
        }
        i++
    }
    cells.add(current.toString().trim())
    return cells
}

private fun tableAlign(cell: String): TableAlign {
    val left = cell.startsWith(":")
    val right = cell.endsWith(":")
    return when {
        left && right -> TableAlign.CENTER
        right -> TableAlign.RIGHT
        left -> TableAlign.LEFT
        else -> TableAlign.NONE
    }
}

/** Whole-body tokens (inline markup, fenced code and newlines); kept for older callers and tests. */
fun tokenizeBody(body: String): List<BodyToken> = scan(body, FULL_PATTERN, withBlocks = true)

/** Inline tokens of a single line. */
fun tokenizeInline(line: String): List<BodyToken> = scan(line, INLINE_PATTERN, withBlocks = false)

/** M122: a line of the canvas dialect — [tokenizeInline] plus links to pages and files (`page:` / `attachment:`). */
fun tokenizeDocInline(line: String): List<BodyToken> = scan(line, DOC_INLINE_PATTERN, withBlocks = false, canvas = true)

/**
 * M233 (apps/shared/inline-format.json `date_mention.reading`): a line of the canvas dialect with each date chip
 * [tokenizeDocInline] reads replaced by its plain text (`2026-12-04`, `2026-12-04 15:00`); everything else stays as
 * written (a code span's `<@date:…>` too). For plain text made from a canvas or page line (a task's title from a
 * checklist item), where the markup is then read as a message's.
 */
fun dateReading(line: String): String {
    if (!line.contains("<@date:")) return line
    return try {
        val out = StringBuilder()
        var last = 0
        var from = 0
        while (from <= line.length) {
            val match = DOC_INLINE_PATTERN.find(line, from) ?: break
            from = match.range.last + 1
            val g = match.groups
            // A bare URL leaves its closing marks to the text, which is read again after it (as scanTokens does).
            val url = g[20]?.value
            if (url != null) {
                val kept = bareUrl(url)
                if (kept.length < match.value.length) from = match.range.first + kept.length
                continue
            }
            // M230: a text colour's text is read on its own (its braces stay as written).
            val colored = g[34]
            if (g[32] != null && colored != null) {
                val read = dateReading(colored.value)
                if (read != colored.value) {
                    out.append(line, last, colored.range.first).append(read)
                    last = colored.range.last + 1
                }
                continue
            }
            val value = g[31]?.value ?: continue
            if (DateMentions.parse(value) == null) continue
            out.append(line, last, match.range.first).append(DateMentions.reading(value))
            last = match.range.last + 1
        }
        out.append(line, last, line.length).toString()
    } catch (_: StackOverflowError) {
        line
    }
}

private val ESCAPED = Regex("""\\([_*~`$])""")

/**
 * TeX math (apps/shared/math.json, markdown.ts MATH_MAX_LENGTH): inline `$…$` as Pandoc reads it (the opening `$` before a
 * non-space, the closing one after a non-space and not before a digit or an ASCII letter), `$$…$$` within a line, and
 * display blocks ([mathBlock]). A formula longer than this stays text.
 */
const val MATH_MAX_LENGTH = 2000

/**
 * Display math starting at `lines[index]` (markdown.ts mathBlockAt): its formula and its last line. `$$` starts the line
 * (spaces around are ignored) and a later line ends with `$$`, no blank line and no other `$$` between; one line
 * `$$tex$$` is a block too.
 */
fun mathBlock(lines: List<String>, index: Int): Pair<String, Int>? {
    val first = lines[index].trim()
    if (!first.startsWith("$$")) return null
    fun done(tex: String, end: Int): Pair<String, Int>? {
        val trimmed = tex.trim()
        return if (trimmed.isEmpty() || trimmed.length > MATH_MAX_LENGTH) null else trimmed to end
    }
    if (first.length >= 4 && first.endsWith("$$")) {
        val tex = first.substring(2, first.length - 2)
        return if ("$$" in tex) null else done(tex, index)
    }
    val head = first.substring(2)
    if ("$$" in head) return null
    for (k in index + 1 until lines.size) {
        val trimmed = lines[k].trim()
        if (trimmed.isEmpty()) return null // a blank line ends the search: the $$ was not math
        if ("$$" !in trimmed) continue
        val tail = trimmed.dropLast(2)
        if (!trimmed.endsWith("$$") || "$$" in tail) return null
        return done((listOf(head) + lines.subList(index + 1, k) + listOf(tail)).joinToString("\n"), k)
    }
    return null
}

/**
 * 2026-11-05 (apps/shared/inline-format.json, markdown.ts bareUrl): what of a bare URL match is the URL. The match already
 * stops at a space (any Unicode one: Java's `\s` is ASCII only), `<` `>` and the full-width / CJK marks (「」（）、。！？:
 * Japanese puts them right after a URL); here a link to one of the server's things (`/m/` `/c/` `/p/` `/e/` `/d/` `/eq/`
 * and a UUID) ends with its UUID unless `/` `?` `#` follows (`…/m/<id>を見て`), and closing punctuation (`.` `,` `)`
 * without its `(` …) goes back to the text. Before, those stayed in the URL, so a message link was not recognised as one
 * and opened in the browser (user report 2026-11-05).
 */
internal fun bareUrl(match: String): String {
    OWN_LINK.find(match)?.let { return it.groupValues[1] }
    var url = match
    while (true) {
        val last = url.lastOrNull() ?: return url
        url = when {
            last in CLOSING -> url.dropLast(1)
            last == ')' && url.count { it == ')' } > url.count { it == '(' } -> url.dropLast(1)
            last == ']' && url.count { it == ']' } > url.count { it == '[' } -> url.dropLast(1)
            else -> return url
        }
    }
}
private val OWN_LINK = Regex(
    """^(https?://\S*?/(?:m|c|p|e|d|eq)/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})(?![/?#])""",
    RegexOption.IGNORE_CASE,
)
private const val CLOSING = ".,:;!?'\"…"

/**
 * java.util.regex recurses once per repetition of a group with alternatives, so a bold / italic / strike span of thousands
 * of characters (a body may hold 20,000) overflows the stack (2026-11-16, a hostile-server review: such a message crashed
 * every screen that drew it, again at each start). That body stays its plain text, lines kept.
 */
private fun scan(body: String, pattern: Regex, withBlocks: Boolean, canvas: Boolean = false): List<BodyToken> = try {
    scanTokens(body, pattern, withBlocks, canvas)
} catch (_: StackOverflowError) {
    if (!withBlocks) {
        listOf(BodyToken.Text(body))
    } else {
        body.split("\n").flatMapIndexed { index, line ->
            listOfNotNull(BodyToken.Newline.takeIf { index > 0 }, line.takeIf { it.isNotEmpty() }?.let { BodyToken.Text(it) })
        }
    }
}

private fun scanTokens(body: String, pattern: Regex, withBlocks: Boolean, canvas: Boolean): List<BodyToken> {
    val tokens = ArrayList<BodyToken>()
    fun text(value: String) {
        if (value.isEmpty()) return
        val previous = tokens.lastOrNull()
        if (previous is BodyToken.Text) tokens[tokens.size - 1] = BodyToken.Text(previous.text + value) else tokens.add(BodyToken.Text(value))
    }
    fun unescape(value: String) = (if (canvas) ESCAPED_CANVAS else ESCAPED).replace(value, "$1")
    var last = 0
    var from = 0
    while (from <= body.length) {
        val match = pattern.find(body, from) ?: break
        from = match.range.last + 1
        // An empty match cannot happen (every alternative takes a character), but never loop on one.
        if (match.value.isEmpty()) from++
        text(body.substring(last, match.range.first))
        val g = match.groups
        fun group(index: Int): String? = g[if (withBlocks) index + 2 else index]?.value
        when {
            withBlocks && g[1] != null -> tokens.add(splitFence(g[2]?.value ?: ""))
            group(1) != null -> tokens.add(BodyToken.Bold(unescape(group(2) ?: "")))
            group(3) != null -> tokens.add(BodyToken.Code(codeSpan(group(3)!!, group(4))))
            group(5) != null -> tokens.add(BodyToken.Bold(unescape(group(6) ?: "")))
            group(7) != null -> tokens.add(BodyToken.Italic(unescape(group(8) ?: "")))
            group(9) != null -> tokens.add(BodyToken.Strike(unescape(group(10) ?: "")))
            group(11) != null -> tokens.add(BodyToken.Link(group(13) ?: "", label = group(12)))
            group(14) != null -> tokens.add(BodyToken.MentionGroup(group(15) ?: ""))
            group(16) != null -> tokens.add(BodyToken.Mention(group(17) ?: ""))
            group(18) != null -> tokens.add(BodyToken.MentionAll(group(19) ?: ""))
            group(20) != null -> {
                // A bare URL leaves its closing marks to the text, which is read again after it (bareUrl).
                val url = bareUrl(group(20) ?: "")
                tokens.add(BodyToken.Link(url))
                if (url.length < match.value.length) {
                    last = match.range.first + url.length
                    from = last
                    continue
                }
            }
            group(21) != null -> text(group(22) ?: "")
            group(23) != null -> text(group(23) ?: "")
            group(24) != null || group(26) != null -> {
                // TeX math: too long or blank, it stays the text it was.
                val display = group(24) != null
                val tex = (if (display) group(25) else group(27)) ?: ""
                if (tex.length > MATH_MAX_LENGTH || tex.isBlank()) text(match.value) else tokens.add(BodyToken.Math(tex, display))
            }
            canvas && group(28) != null -> {
                // M230: `=={red}text==` is that background colour behind the rest (escapes read after the name is found).
                val raw = group(29) ?: ""
                val named = BACKGROUND_NAME.find(raw)
                if (named == null) tokens.add(BodyToken.Highlight(unescape(raw)))
                else tokens.add(BodyToken.Highlight(unescape(raw.substring(named.range.last + 1)), named.groupValues[1]))
            }
            // M233: a date chip when the value is a real date (and time), else the whole token as text.
            canvas && group(30) != null -> {
                val value = group(31) ?: ""
                if (DateMentions.parse(value) != null) tokens.add(BodyToken.DateMention(value)) else text(match.value)
            }
            // M230: a text colour; the text between is a line of the canvas dialect of its own (no colour in it).
            canvas && group(32) != null -> tokens.add(BodyToken.Color(group(33) ?: "", scan(group(34) ?: "", pattern, withBlocks = false, canvas = true)))
            else -> tokens.add(BodyToken.Newline)
        }
        last = match.range.last + 1
    }
    text(body.substring(last))
    return tokens
}

private fun splitFence(raw: String): BodyToken.CodeBlock {
    val lines = raw.split("\n")
    val first = lines.first()
    if (lines.size > 1 && first.isNotEmpty() && Regex("""^[A-Za-z0-9_+#.-]{1,20}$""").matches(first)) {
        return BodyToken.CodeBlock(straightQuotes(lines.drop(1).joinToString("\n").removeSuffix("\n")), first.lowercase())
    }
    return BodyToken.CodeBlock(straightQuotes(raw.trim('\n')))
}

/**
 * The text of an inline code span (apps/shared/inline-format.json, markdown.ts codeSpan): [single] is the text between
 * single backticks; otherwise [whole] is a ``double`` span, which may hold a backtick and loses one space at each end
 * when it has one at both ("`` ` ``" is a backtick).
 */
fun codeSpan(whole: String, single: String?): String {
    if (single != null) return straightQuotes(single)
    var inner = whole.substring(2, whole.length - 2)
    if (inner.length >= 2 && inner.startsWith(" ") && inner.endsWith(" ") && inner.isNotBlank()) inner = inner.substring(1, inner.length - 1)
    return straightQuotes(inner)
}

/**
 * Code shows the quotes a keyboard curled back straight (2026-10-06): iOS's smart punctuation and the Japanese keyboards
 * turn ' and " into ‘ ’ “ ”, so `it's` arrived as `it’s`.
 */
fun straightQuotes(text: String): String =
    if (text.none { it == '‘' || it == '’' || it == '“' || it == '”' }) text
    else text.replace('‘', '\'').replace('’', '\'').replace('“', '"').replace('”', '"')

/**
 * The composer's text before it is sent or saved (2026-10-06, apps/shared/composer-code-punctuation.json): Japanese
 * keyboards type ’ ” for ' " (and iOS's smart punctuation also — for --, – for -). Inside code — inline spans and
 * fenced blocks, found as [parseBlocks] and the inline pattern find them — those go back to what was typed; the rest of
 * the text stays as it is. An unclosed backtick or fence is not code. (ー, which a Japanese keyboard types for -, is a
 * letter and stays.)
 */
fun straightenCode(body: String): String {
    if (body.none { it in "‘’“”—–" }) return body
    val lines = body.split("\n")
    val out = mutableListOf<String>()
    var i = 0
    while (i < lines.size) {
        if (FENCE_OPEN.matches(lines[i])) {
            val close = (i + 1 until lines.size).firstOrNull { FENCE_CLOSE.matches(lines[it]) }
            if (close != null) {
                out.add(lines[i])
                lines.subList(i + 1, close).mapTo(out, ::straightPunctuation)
                out.add(lines[close])
                i = close + 1
                continue
            }
        }
        val line = lines[i]
        val sb = StringBuilder(line)
        for (match in INLINE_PATTERN.findAll(line).toList().asReversed()) {
            val code = match.groups[3] ?: continue
            sb.replace(code.range.first, code.range.last + 1, straightPunctuation(code.value))
        }
        out.add(sb.toString())
        i++
    }
    return out.joinToString("\n")
}

/** ‘ ’ “ ” — – as typed before a keyboard changed them: ' " -- -. */
fun straightPunctuation(text: String): String = buildString {
    for (ch in text) when (ch) {
        '‘', '’' -> append('\'')
        '“', '”' -> append('"')
        '—' -> append("--")
        '–' -> append('-')
        else -> append(ch)
    }
}

/** List lines as list blocks: a top-level item of the other kind starts a new list (as in CommonMark). */
private fun listBlocks(rows: List<ListLine>, inline: (String) -> List<BodyToken>): List<BodyBlock.ListBlock> {
    val items = listItems(rows, inline)
    val out = ArrayList<BodyBlock.ListBlock>()
    var from = 0
    for (k in 1..items.size) {
        if (k < items.size && !(items[k].level == 0 && items[k].ordered != items[from].ordered)) continue
        val run = items.subList(from, k).toList()
        out.add(BodyBlock.ListBlock(run[0].ordered, if (run[0].ordered) run[0].number else 1, run))
        from = k
    }
    return out
}

/**
 * A quote's lines (its ">" and one space stripped) as paragraphs and lists, read as at the top level: a run of list
 * lines is a list (nested by indent, numbered, the other kind a new list); any other line, a blank one too, is a
 * paragraph line (apps/shared/lists.json `quoted`, as markdown.ts quoteBlocks).
 */
private fun quoteBlocks(quoted: List<String>, inline: (String) -> List<BodyToken>): List<BodyBlock> {
    val out = ArrayList<BodyBlock>()
    var i = 0
    while (i < quoted.size) {
        val rows = ArrayList<ListLine>()
        while (i < quoted.size) {
            rows.add(listLine(quoted[i]) ?: break)
            i++
        }
        if (rows.isNotEmpty()) {
            out.addAll(listBlocks(rows, inline))
            continue
        }
        val paragraph = ArrayList<List<BodyToken>>()
        while (i < quoted.size && (paragraph.isEmpty() || listLine(quoted[i]) == null)) {
            paragraph.add(inline(quoted[i]))
            i++
        }
        out.add(BodyBlock.Paragraph(paragraph))
    }
    return out
}

/** A list line: its indent (a tab is 4 columns), its kind, the number written ("3." → 3) and its text. */
class ListLine(val indent: Int, val ordered: Boolean, val written: Int, val text: String)

fun listLine(line: String): ListLine? {
    fun width(indent: String) = indent.replace("\t", "    ").length
    NUMBERED.matchEntire(line)?.let { m -> return ListLine(width(m.groupValues[1]), true, m.groupValues[2].toIntOrNull() ?: 1, m.groupValues[3]) }
    BULLET.matchEntire(line)?.let { m -> return ListLine(width(m.groupValues[1]), false, 0, m.groupValues[2]) }
    return null
}

private const val LIST_LEVELS = 3

/**
 * Levels, numbers and markers of consecutive list lines (apps/shared/lists.json, as markdown.ts listItems): an item
 * indented 2 or more columns past the one before nests one level deeper (2–4 spaces or a tab, three levels at most); a
 * smaller indent goes back to the level it matches. Each run of items of one kind at one level under one parent is a
 * list of its own: it starts at the number its first item is written with and counts on by one; a nested list starts
 * again under every parent item. Numbers are 1. / a. / i. by level, bullets • / ◦ / ▪.
 */
fun listItems(rows: List<ListLine>, inline: (String) -> List<BodyToken> = ::tokenizeInline): List<BodyListItem> {
    val indents = ArrayList<Int>()
    val counters = ArrayList<Pair<Boolean, Int>?>() // (ordered, next number) by level
    return rows.map { row ->
        if (indents.isEmpty()) indents.add(row.indent)
        else {
            while (indents.size > 1 && row.indent < indents.last()) indents.removeAt(indents.size - 1)
            if (row.indent >= indents.last() + 2 && indents.size < LIST_LEVELS) indents.add(row.indent)
        }
        val level = indents.size - 1
        while (counters.size > level + 1) counters.removeAt(counters.size - 1) // the lists deeper than this item end here
        while (counters.size < level + 1) counters.add(null)
        val counter = counters[level]
        val number = if (!row.ordered) 0 else if (counter != null && counter.first) counter.second else row.written
        counters[level] = row.ordered to number + 1
        BodyListItem(level, inline(row.text), row.ordered, number, listMarker(row.ordered, level, number))
    }
}

/** "1." / "a." / "i." by level (a number below 1 stays decimal), "•" / "◦" / "▪" for bullets. */
fun listMarker(ordered: Boolean, level: Int, number: Int): String {
    if (!ordered) return listOf("•", "◦", "▪")[minOf(level, 2)]
    if (level == 1 && number >= 1) {
        val out = StringBuilder()
        var k = number
        while (k > 0) {
            out.insert(0, ('a' + (k - 1) % 26))
            k = (k - 1) / 26
        }
        return "$out."
    }
    if (level >= 2 && number in 1..3999) {
        val table = listOf(1000 to "m", 900 to "cm", 500 to "d", 400 to "cd", 100 to "c", 90 to "xc", 50 to "l", 40 to "xl", 10 to "x", 9 to "ix", 5 to "v", 4 to "iv", 1 to "i")
        val out = StringBuilder()
        var k = number
        for ((value, letters) in table) while (k >= value) { out.append(letters); k -= value }
        return "$out."
    }
    return "$number."
}

/** Block structure for rendering: paragraphs, quotes, lists and fenced code, in order; `canvas`: the canvas dialect too. */
fun parseBlocks(body: String, canvas: Boolean = false): List<BodyBlock> = parseBlockSpans(body, canvas).map { it.block }

/** A block and the source lines it was read from: `start` until `end` (0-based, `end` exclusive; blank lines included). */
data class BlockSpan(val block: BodyBlock, val start: Int, val end: Int)

/** [parseBlocks] with each block's source lines (the canvas's scroll sync between the editor and the preview uses them). */
fun parseBlockSpans(body: String, canvas: Boolean = false): List<BlockSpan> {
    // M83 (CANVAS.md §22): a canvas's hidden task markers are never shown (each line keeps its place).
    val lines = body.replace("\r\n", "\n").replace('\r', '\n').split("\n").let { all -> if (canvas) all.map(CanvasMarkers::strip) else all }
    return readBlocks(lines, 0, 0, canvas)
}

/**
 * The blocks of `lines` from `begin` to their end. M149: a container's content is read by the same function over the
 * lines up to its close (so nothing inside looks past it), from the line after its opener: every `line` stays the line
 * in the whole body. `depth`: the containers around these lines.
 */
private fun readBlocks(lines: List<String>, begin: Int, depth: Int, canvas: Boolean): List<BlockSpan> {
    // M122: the canvas dialect reads `page:` and `attachment:` links too.
    val inlineOf: (String) -> List<BodyToken> = if (canvas) ::tokenizeDocInline else ::tokenizeInline
    fun blank(index: Int) = index < 0 || index >= lines.size || lines[index].isBlank()
    fun isTask(index: Int) = canvas && TASK_LINE.matches(lines[index])
    fun isImage(index: Int) = canvas && IMAGE_LINE.matches(lines[index])
    fun isFile(index: Int) = canvas && FILE_LINE.matches(lines[index])
    fun isRule(index: Int) = canvas && RULE_LINE.matches(lines[index]) && blank(index - 1) && blank(index + 1)
    fun fenceCloseAfter(index: Int): Int = (index + 1 until lines.size).firstOrNull { FENCE_CLOSE.matches(lines[it]) } ?: -1
    fun opensFence(index: Int) = FENCE_OPEN.matches(lines[index]) && fenceCloseAfter(index) != -1
    // M15g: a header row with a pipe, directly followed by a separator with as many cells.
    fun opensTable(index: Int) = index + 1 < lines.size && '|' in lines[index] && TABLE_SEPARATOR.matches(lines[index + 1]) &&
        splitTableRow(lines[index]).size == splitTableRow(lines[index + 1]).size
    fun isEmbed(index: Int) = canvas && EMBED_LINE.matches(lines[index])
    fun isToc(index: Int) = canvas && TOC_LINE.matches(lines[index])
    // M149: a container's close, counting the openers and closes below it and skipping fenced code (-1: none).
    fun containerCloseAfter(index: Int): Int {
        var open = 1
        var k = index + 1
        while (k < lines.size) {
            if (opensFence(k)) {
                k = fenceCloseAfter(k) + 1
                continue
            }
            if (CONTAINER_OPEN.matches(lines[k])) open++
            else if (CONTAINER_CLOSE.matches(lines[k]) && --open == 0) return k
            k++
        }
        return -1
    }
    fun opensContainer(index: Int) =
        canvas && depth < CONTAINER_DEPTH && CONTAINER_OPEN.matches(lines[index]) && containerCloseAfter(index) != -1
    val blocks = ArrayList<BodyBlock>()
    val spans = ArrayList<BlockSpan>()
    var i = begin
    var start = begin
    /** The blocks added since the last call cover `start` until `i` (several only for a list split by kind). */
    fun close() {
        val added = blocks.subList(spans.size, blocks.size)
        if (added.size == 1) spans.add(BlockSpan(added[0], start, i))
        else {
            // A list split into runs: each run has one line per item.
            var from = start
            added.forEachIndexed { k, block ->
                val to = if (k == added.size - 1) i else from + (block as BodyBlock.ListBlock).items.size
                spans.add(BlockSpan(block, from, to))
                from = to
            }
        }
        start = i
    }
    while (i < lines.size) {
        if (spans.size < blocks.size) close()
        start = i
        val line = lines[i]
        if (opensFence(i)) {
            val lang = FENCE_OPEN.find(line)?.groupValues?.get(1).orEmpty()
            val close = fenceCloseAfter(i)
            blocks.add(BodyBlock.CodeBlock(straightQuotes(lines.subList(i + 1, close).joinToString("\n")), lang.ifEmpty { null }?.lowercase()))
            i = close + 1
            continue
        }
        if (opensContainer(i)) {
            val open = CONTAINER_OPEN.matchEntire(line)!!
            val close = containerCloseAfter(i)
            val inner = readBlocks(lines.subList(0, close), i + 1, depth + 1, canvas).map { it.block }
            val rest = open.groups[2]?.value.orEmpty()
            blocks.add(
                if (open.groupValues[1] == "callout") {
                    // M156: `tone=<name>` after the icon is the callout's colour.
                    val (icon, color) = calloutParts(rest)
                    BodyBlock.Callout(icon, color ?: calloutTone(icon), inner, i, color)
                } else {
                    // M156: `::: toggle ## 見出し` is a toggle heading.
                    val (heading, title) = toggleParts(rest)
                    BodyBlock.Toggle(inlineOf(title), inner, i, heading)
                },
            )
            i = close + 1
            continue
        }
        if (isToc(i)) {
            blocks.add(BodyBlock.Toc(i))
            i++
            continue
        }
        if (isEmbed(i)) {
            val m = EMBED_LINE.matchEntire(line)!!
            blocks.add(BodyBlock.Embed(m.groupValues[1], m.groupValues[2].lowercase(), m.groups[3]?.value, i))
            i++
            continue
        }
        val math = mathBlock(lines, i)
        if (math != null) {
            blocks.add(BodyBlock.Math(math.first))
            i = math.second + 1
            continue
        }
        HEADING.find(line)?.let { h ->
            blocks.add(BodyBlock.Heading(h.groupValues[1].length, inlineOf(h.groupValues[2]), if (canvas) i else null))
            i++
            continue
        }
        if (isTask(i)) {
            val items = ArrayList<BodyTaskItem>()
            while (i < lines.size && isTask(i)) {
                val m = TASK_LINE.find(lines[i])!!
                val indent = m.groupValues[1].replace("\t", "  ").length
                items.add(BodyTaskItem(if (indent >= 2) 1 else 0, m.groupValues[2] != " ", inlineOf(m.groupValues[3]), i))
                i++
            }
            blocks.add(BodyBlock.Tasks(items))
            continue
        }
        if (isImage(i)) {
            val m = IMAGE_LINE.find(line)!!
            val (width, align) = imageFragment(m.groups[3]?.value.orEmpty())
            blocks.add(BodyBlock.Image(m.groupValues[1], m.groupValues[2].lowercase(), i, width, align))
            i++
            continue
        }
        if (isFile(i)) {
            // M223: like an image line, a block of its own that ends the paragraph or list before it.
            val m = FILE_LINE.matchEntire(line)!!
            blocks.add(BodyBlock.File(m.groupValues[1], m.groupValues[2].lowercase(), i))
            i++
            continue
        }
        if (isRule(i)) {
            blocks.add(BodyBlock.Rule)
            i++
            continue
        }
        if (QUOTE.matches(line)) {
            val quoted = ArrayList<String>()
            while (i < lines.size) {
                val q = QUOTE.find(lines[i]) ?: break // a line without ">" ends the quote (no lazy continuation)
                quoted.add(q.groupValues[1])
                i++
            }
            blocks.add(BodyBlock.Quote(quoteBlocks(quoted, inlineOf)))
            continue
        }
        if (opensTable(i)) {
            val header = splitTableRow(line)
            val align = splitTableRow(lines[i + 1]).map(::tableAlign)
            val rows = ArrayList<List<List<BodyToken>>>()
            i += 2
            while (i < lines.size && '|' in lines[i] && lines[i].isNotBlank()) {
                val cells = splitTableRow(lines[i])
                rows.add(header.indices.map { inlineOf(cells.getOrElse(it) { "" }) }) // short rows pad, long rows are cut (GFM)
                i++
            }
            blocks.add(BodyBlock.Table(align, header.map(inlineOf), rows))
            continue
        }
        if (listLine(line) != null) {
            val rows = ArrayList<ListLine>()
            while (i < lines.size && !isTask(i)) {
                rows.add(listLine(lines[i]) ?: break)
                i++
            }
            blocks.addAll(listBlocks(rows, inlineOf))
            continue
        }
        while (i < lines.size) {
            val current = lines[i]
            if (i > start && (opensFence(i) || opensTable(i) || HEADING.matches(current) || QUOTE.matches(current) || BULLET.matches(current) || NUMBERED.matches(current) || isImage(i) || isFile(i) || isEmbed(i) || isToc(i) || opensContainer(i) || isRule(i) || mathBlock(lines, i) != null)) break
            i++
        }
        // M156: a URL alone in its paragraph (blank lines or the paragraph's ends around it) is a bookmark: the paragraph
        // is split around it, as around a rule. Each piece is its own span (added here, not by close()).
        val end = i
        var from = start
        fun piece(block: BodyBlock, to: Int) {
            blocks.add(block)
            spans.add(BlockSpan(block, from, to))
            from = to
        }
        for (k in start until end) {
            if (!canvas) break
            if ((k > start && !blank(k - 1)) || (k < end - 1 && !blank(k + 1))) continue
            val url = loneUrl(lines[k]) ?: continue
            if (k > from) piece(BodyBlock.Paragraph(lines.subList(from, k).map(inlineOf)), k)
            piece(BodyBlock.Bookmark(url, k, EmbedProviders.match(url)), k + 1) // M223: an allowed provider's embed
        }
        if (from < end) piece(BodyBlock.Paragraph(lines.subList(from, end).map(inlineOf)), end)
        start = i
    }
    if (spans.size < blocks.size) close()
    return spans
}

/**
 * How a paragraph block is drawn (apps/shared/body-paragraphs.json, the same in the three clients): [gapBefore] /
 * [gapAfter] = blank lines at its start / end (a gap toward the block before / after); [groups] = the runs of lines
 * between blank lines, empty when the paragraph is only blank lines (then it is one gap).
 */
data class ParagraphLayout(val gapBefore: Boolean, val gapAfter: Boolean, val groups: List<List<List<BodyToken>>>)

/**
 * 2026-10-05: one newline is a line break; one or more blank lines are a paragraph gap (about 0.4 of a line) rather
 * than empty lines, several blank lines collapsing into one gap (as in Slack and markdown). A line of spaces is blank.
 */
fun paragraphLayout(lines: List<List<BodyToken>>): ParagraphLayout {
    fun blank(tokens: List<BodyToken>) = tokens.all { it is BodyToken.Text && it.text.isBlank() }
    val groups = mutableListOf<List<List<BodyToken>>>()
    var current = mutableListOf<List<BodyToken>>()
    for (row in lines) {
        if (blank(row)) {
            if (current.isNotEmpty()) groups.add(current)
            current = mutableListOf()
        } else current.add(row)
    }
    if (current.isNotEmpty()) groups.add(current)
    if (groups.isEmpty()) return ParagraphLayout(gapBefore = false, gapAfter = false, groups = emptyList())
    return ParagraphLayout(gapBefore = blank(lines.first()), gapAfter = blank(lines.last()), groups = groups)
}

/** The mention tokens, as the inline pattern reads them. */
private val MENTION_TOKENS = Regex("""<@group:([0-9a-f-]{36})>|<@([0-9a-f-]{36})>|<!(channel|here)>""")

/**
 * M188 (apps/shared/inline-format.json `emphasis_mentions`): the text of a bold, italic or strike token as text and
 * mention pieces. Emphasis holds text; a mention inside it is still drawn as the mention (it showed as `<@…>`).
 */
fun emphasisPieces(text: String): List<BodyToken> {
    val pieces = ArrayList<BodyToken>()
    var last = 0
    for (match in MENTION_TOKENS.findAll(text)) {
        if (match.range.first > last) pieces.add(BodyToken.Text(text.substring(last, match.range.first)))
        val (group, user, all) = match.destructured
        pieces.add(
            when {
                group.isNotEmpty() -> BodyToken.MentionGroup(group)
                user.isNotEmpty() -> BodyToken.Mention(user)
                else -> BodyToken.MentionAll(all)
            },
        )
        last = match.range.last + 1
    }
    if (last < text.length || pieces.isEmpty()) pieces.add(BodyToken.Text(text.substring(last)))
    return pieces
}

/** What a reader sees of inline tokens as text: a link shows its label, emphasis markers are gone (tests, the outline). */
fun visibleText(tokens: List<BodyToken>): String = buildString {
    for (token in tokens) {
        when (token) {
            is BodyToken.Text -> append(token.text)
            // M188: a mention inside emphasis reads as one outside does.
            is BodyToken.Bold -> append(visibleText(emphasisPieces(token.text)))
            is BodyToken.Italic -> append(visibleText(emphasisPieces(token.text)))
            is BodyToken.Strike -> append(visibleText(emphasisPieces(token.text)))
            is BodyToken.Highlight -> append(visibleText(emphasisPieces(token.text)))
            // M230: a coloured span reads as its text.
            is BodyToken.Color -> append(visibleText(token.tokens))
            is BodyToken.Code -> append(token.text)
            is BodyToken.CodeBlock -> append(token.text)
            is BodyToken.Link -> append(token.label ?: token.url)
            is BodyToken.Mention -> append("@")
            is BodyToken.MentionGroup -> append("@")
            is BodyToken.MentionAll -> append("@" + token.target)
            // M233: a date reads as its plain text (inline-format.json `date_mention.reading`), not the chip's words.
            is BodyToken.DateMention -> append(DateMentions.reading(token.value))
            is BodyToken.Math -> append(if (token.display) "$$" + token.tex + "$$" else "$" + token.tex + "$")
            BodyToken.Newline -> append("\n")
        }
    }
}

/** Lines for rendering by older callers: code blocks stand alone, newlines split. */
fun splitIntoLines(tokens: List<BodyToken>): List<List<BodyToken>> {
    val lines = ArrayList<MutableList<BodyToken>>().apply { add(ArrayList()) }
    for (token in tokens) {
        when (token) {
            BodyToken.Newline -> lines.add(ArrayList())
            is BodyToken.CodeBlock -> { lines.add(mutableListOf(token)); lines.add(ArrayList()) }
            else -> lines.last().add(token)
        }
    }
    return lines.filter { it.isNotEmpty() }
}

/** What a reader sees of an inline token as text; mention tokens stay as they are (callers name them first). */
private fun inlineText(token: BodyToken): String = when (token) {
    is BodyToken.Text -> token.text
    is BodyToken.Bold -> token.text
    is BodyToken.Italic -> token.text
    is BodyToken.Strike -> token.text
    is BodyToken.Highlight -> token.text
    is BodyToken.Code -> token.text
    is BodyToken.CodeBlock -> token.text
    is BodyToken.Link -> token.label ?: token.url
    is BodyToken.Mention -> "<@${token.userId}>"
    is BodyToken.MentionGroup -> "<@group:${token.groupId}>"
    is BodyToken.MentionAll -> "<!${token.target}>"
    is BodyToken.DateMention -> "<@date:${token.value}>" // the canvas dialect's only; a message keeps it as text
    is BodyToken.Math -> if (token.display) "$$" + token.tex + "$$" else "$" + token.tex + "$" // the source as written
    is BodyToken.Color -> token.tokens.joinToString("") { inlineText(it) } // the canvas dialect's only
    BodyToken.Newline -> "\n"
}

/** One-line plain text for notifications and previews: markers removed, newlines collapsed. */
fun plainText(body: String, maxLength: Int = 200): String {
    val text = body
        .replace(Regex("""(?m)^```[A-Za-z0-9_+#.-]*\s*$"""), "")
        .replace(Regex("""(?m)^[ \t]*\|?[ \t]*:?-+:?[ \t]*(?:\|[ \t]*:?-+:?[ \t]*)*\|?[ \t]*$"""), "") // M15g: table separators
        .replace(Regex("""(?m)^[ \t]*\|(.*)\|[ \t]*$""")) { match -> splitTableRow(match.value).joinToString(" ") }
        .replace(Regex("""(?m)^#{1,4}\s+"""), "")
        .replace(Regex("""(?m)^>\s?"""), "")
        .replace(Regex("""(?m)^\s*(?:[-*•]|\d{1,3}\.)\s+"""), "")
        // M107: the inline markers are those the tokenizer reads (apps/shared/inline-format.json), not patterns of their own.
        .split("\n")
        .joinToString("\n") { line -> tokenizeInline(line).joinToString("") { inlineText(it) } }
        .replace(Regex("""\s*\n+\s*"""), " ")
        .trim()
    return if (text.length > maxLength) text.take(maxLength - 1) + "…" else text
}

/**
 * What a message with no text but attachments says in one line (the notification, the thread's parent, the activity
 * feed): every attachment an image 「画像を送信しました」 / 「画像を n 枚送信しました」, every one a video 「動画を送信しました」 /
 * 「動画を n 本送信しました」, otherwise 「ファイルを送信しました」 / 「ファイルを n 件送信しました」, from each content_type (the
 * same rule on desktop, iOS and the server). "" with no attachments.
 */
fun attachmentSummary(contentTypes: List<String>): String {
    val count = contentTypes.size
    if (count == 0) return ""
    fun every(prefix: String) = contentTypes.all { it.trim().lowercase().startsWith(prefix) }
    return when {
        every("image/") -> if (count == 1) L10n.str(R.string.body_tokenizer_sent_an_image) else L10n.str(R.string.body_tokenizer_sent_images, count)
        every("video/") -> if (count == 1) L10n.str(R.string.body_tokenizer_sent_a_video) else L10n.str(R.string.body_tokenizer_sent_videos, count)
        else -> if (count == 1) L10n.str(R.string.body_tokenizer_sent_a_file) else L10n.str(R.string.body_tokenizer_sent_files, count)
    }
}

/** A message's one line: its plain text (names for mentions), else what its attachments are ([attachmentSummary]). */
fun messageLine(body: String, attachments: List<AttachmentOut>, store: Store, maxLength: Int = 200): String =
    messageLine(body, attachments.map { it.contentType }, store.users, store.groups, maxLength)

/** The same line from its parts (the DM list's preview, which the Store builds itself, M49). */
fun messageLine(body: String, contentTypes: List<String>, users: Map<String, UserPublic>, groups: Map<String, GroupOut>, maxLength: Int = 200): String =
    plainText(Mentions.toNames(body, users, groups), maxLength).ifEmpty { attachmentSummary(contentTypes) }
