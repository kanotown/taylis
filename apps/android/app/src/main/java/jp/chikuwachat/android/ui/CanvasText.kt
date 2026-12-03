package jp.chikuwachat.android.ui

import jp.chikuwachat.android.api.CanvasMeta
import jp.chikuwachat.android.api.GroupOut
import jp.chikuwachat.android.api.UserPublic
import jp.chikuwachat.android.sync.ChannelState
import kotlin.math.abs
import jp.chikuwachat.android.R
import jp.chikuwachat.android.L10n

/**
 * M46: pure text helpers of the canvas screen (CANVAS.md §4.4 / §5), the desktop's src/ui/canvasText.ts: ticking a task
 * line, keeping the caret where it was when the body is replaced by the server's merged one, the headings for the
 * outline, the toolbar's edits and the sections a phone edits one at a time. apps/shared/canvas_markdown.json holds the
 * cases the three clients share (CanvasMarkdownTest).
 */
object CanvasText {
    /** The server's limit on a canvas title (`canvases.title varchar(200)`, characters = code points). */
    const val TITLE_MAX = 200

    /** [typed] cut to [TITLE_MAX] code points (never in the middle of a surrogate pair). */
    fun clipTitle(typed: String): String =
        if (typed.codePointCount(0, typed.length) <= TITLE_MAX) typed else typed.substring(0, typed.offsetByCodePoints(0, TITLE_MAX))

    /**
     * The name typed when creating a canvas (2026-11-03), as sent: trimmed and cut to the limit; empty → null (the
     * template's title or 「無題のキャンバス」, the server's default).
     */
    fun createTitle(typed: String): String? = clipTitle(typed.trim()).trim().ifEmpty { null }

    /** A text and its selection (start ≤ end, UTF-16 offsets like TextRange). */
    data class Edit(val text: String, val start: Int, val end: Int = start)

    /**
     * The body with the task on `line` (0-based) ticked or unticked; null when that line is not a task (any more). Only
     * the box changes, so a member who may only tick (§4.7) sends a body the server accepts from them.
     */
    fun toggleTaskLine(body: String, line: Int, done: Boolean? = null): String? {
        val lines = body.split("\n").toMutableList()
        val current = lines.getOrNull(line) ?: return null
        val match = TASK_LINE.find(current) ?: return null
        val box = match.groupValues[1].length + 3 // "- [" then the mark
        val wasDone = match.groupValues[2] != " "
        val next = done ?: !wasDone
        if (next == wasDone) return body
        lines[line] = current.substring(0, box) + (if (next) "x" else " ") + current.substring(box + 1)
        return lines.joinToString("\n")
    }

    /**
     * Where the caret goes when the editor's text changes from `before` to `after` under it (a merge brought someone else's
     * edits, CANVAS.md §24): before the first difference it stays; after the last one it keeps its distance from the end.
     * Inside the changed stretch it follows its own line through the lines both texts keep (a line diff). A line that
     * changed itself (someone typed on it too) is matched to its new form and the caret follows the characters both keep,
     * so it stays where it was typing instead of jumping to the end of the whole change (another person's line). A line
     * that is gone puts it at the end of the line before; a line rewritten as a whole, at the end of the new line.
     * The same rule on the three clients (apps/shared/canvas_markdown.json `caret`; the desktop's canvasText.ts).
     */
    fun preserveCaret(before: String, after: String, caret: Int): Int {
        if (before == after) return minOf(caret, after.length)
        val (prefix, suffix) = commonEnds(before.length, after.length) { i, j -> before[i] == after[j] }
        if (caret <= prefix) return caret
        if (caret >= before.length - suffix) return maxOf(0, after.length - (before.length - caret))
        val beforeLines = before.split("\n")
        val afterLines = after.split("\n")
        val line = before.substring(0, caret).count { it == '\n' }
        val column = caret - (before.lastIndexOf('\n', caret - 1) + 1)
        fun offset(k: Int): Int {
            var at = 0
            for (n in 0 until k) at += afterLines[n].length + 1
            return at
        }
        val (p, s) = commonEnds(beforeLines.size, afterLines.size) { i, j -> beforeLines[i] == afterLines[j] }
        if (line < p) return offset(line) + column
        if (line >= beforeLines.size - s) return offset(line + afterLines.size - beforeLines.size) + column
        val midBefore = beforeLines.subList(p, beforeLines.size - s)
        val midAfter = afterLines.subList(p, afterLines.size - s)
        val i = line - p
        var prevA = -1
        var prevB = -1
        var nextA = midBefore.size
        var nextB = midAfter.size
        for ((a, b) in keptPairs(midBefore, midAfter)) {
            if (a == i) return offset(p + b) + column
            if (a < i) {
                prevA = a
                prevB = b
            } else {
                nextA = a
                nextB = b
                break
            }
        }
        val gapBefore = nextA - prevA - 1
        val gapAfter = nextB - prevB - 1
        if (gapAfter <= 0) {
            // The caret's line went: the end of the line before it (or the start).
            val k = p + prevB
            return if (k < 0) 0 else offset(k) + afterLines[k].length
        }
        var k = prevB + 1 + (i - prevA - 1)
        if (gapBefore != gapAfter) {
            // The new line most like the caret's (most characters kept at its ends), nearest to the same place in the gap.
            val own = beforeLines[line]
            val where = (i - prevA - 1).toDouble() / maxOf(1, gapBefore)
            var bestScore = -1
            var bestDistance = Double.POSITIVE_INFINITY
            for (j in prevB + 1 until nextB) {
                val candidate = midAfter[j]
                val (a, b) = commonEnds(own.length, candidate.length) { x, y -> own[x] == candidate[y] }
                val distance = abs((j - prevB - 1).toDouble() / maxOf(1, gapAfter) - where)
                if (a + b > bestScore || (a + b == bestScore && distance < bestDistance)) {
                    k = j
                    bestScore = a + b
                    bestDistance = distance
                }
            }
        }
        return offset(p + k) + caretInLine(beforeLines[line], afterLines[p + k], column)
    }

    /**
     * The lengths of the common start and end of two sequences of these lengths (`same(i, j)`: element i of the first
     * equals element j of the second), not overlapping.
     */
    private inline fun commonEnds(aLength: Int, bLength: Int, same: (Int, Int) -> Boolean): Pair<Int, Int> {
        val max = minOf(aLength, bLength)
        var prefix = 0
        while (prefix < max && same(prefix, prefix)) prefix++
        var suffix = 0
        while (suffix < max - prefix && same(aLength - 1 - suffix, bLength - 1 - suffix)) suffix++
        return prefix to suffix
    }

    /** Past this many cells (a × b) the diff is not run; what lies between is taken as replaced. */
    private const val CARET_DIFF_CELLS = 250_000

    /** The pairs (index in a, index in b) of a longest common subsequence, in order. */
    internal fun <T> keptPairs(a: List<T>, b: List<T>): List<Pair<Int, Int>> {
        val n = a.size
        val m = b.size
        if (n == 0 || m == 0 || n.toLong() * m > CARET_DIFF_CELLS) return emptyList()
        val width = m + 1
        val table = IntArray((n + 1) * width)
        for (i in n - 1 downTo 0) {
            for (j in m - 1 downTo 0) {
                table[i * width + j] =
                    if (a[i] == b[j]) table[(i + 1) * width + j + 1] + 1 else maxOf(table[(i + 1) * width + j], table[i * width + j + 1])
            }
        }
        val pairs = ArrayList<Pair<Int, Int>>()
        var i = 0
        var j = 0
        while (i < n && j < m) {
            if (a[i] == b[j]) {
                pairs.add(i to j)
                i++
                j++
            } else if (table[(i + 1) * width + j] >= table[i * width + j + 1]) i++ else j++
        }
        return pairs
    }

    /** The caret's column in a line that changed: through the characters both keep (the last one before it). */
    private fun caretInLine(before: String, after: String, column: Int): Int {
        val (p, s) = commonEnds(before.length, after.length) { i, j -> before[i] == after[j] }
        if (column <= p) return column
        if (column >= before.length - s) return after.length - (before.length - column)
        val pairs = keptPairs(before.substring(p, before.length - s).toList(), after.substring(p, after.length - s).toList())
        if (pairs.isEmpty()) return after.length - s // rewritten as a whole: after the new text
        var at = p
        for ((i, j) in pairs) {
            if (p + i < column) at = p + j + 1 else break
        }
        return at
    }

    data class OutlineEntry(val level: Int, val text: String, val line: Int)

    /**
     * The headings of a body, for the outline beside a long canvas or page and the `[[toc]]` block. M156
     * (apps/shared/canvas_markdown.json `m156.outline`, the desktop's canvasText.outline): the headings the reader draws —
     * at any depth in callouts and toggles, and toggle headings (`::: toggle ## 見出し`, their opener's line) — never in
     * code, quotes or lists; the text as the reader sees it. Before M156 it was a regex over the lines (it dropped the
     * headings after an unclosed fence and listed headings in containers the reader did not draw as such).
     */
    fun outline(body: String): List<OutlineEntry> {
        val entries = ArrayList<OutlineEntry>()
        fun text(tokens: List<BodyToken>) = CanvasMarkers.stripStandIns(visibleText(tokens)).trim()
        fun walk(blocks: List<BodyBlock>) {
            for (block in blocks) when (block) {
                is BodyBlock.Heading -> block.line?.let { entries.add(OutlineEntry(block.level, text(block.tokens), it)) }
                is BodyBlock.Toggle -> {
                    block.heading?.let { entries.add(OutlineEntry(it, text(block.title), block.line)) }
                    walk(block.blocks)
                }
                is BodyBlock.Callout -> walk(block.blocks)
                else -> Unit
            }
        }
        walk(parseBlocks(body, canvas = true))
        return entries
    }

    /** M156: the toggles (their openers' lines) a heading on `line` is in, outermost first (empty: none, or no such heading). */
    fun togglesAround(blocks: List<BodyBlock>, line: Int): List<Int> {
        for (block in blocks) {
            when (block) {
                is BodyBlock.Heading -> if (block.line == line) return emptyList()
                is BodyBlock.Toggle -> {
                    if (block.heading != null && block.line == line) return emptyList()
                    val inner = togglesAround(block.blocks, line)
                    if (inner.isNotEmpty() || holds(block.blocks, line)) return listOf(block.line) + inner
                }
                is BodyBlock.Callout -> {
                    val inner = togglesAround(block.blocks, line)
                    if (inner.isNotEmpty() || holds(block.blocks, line)) return inner
                }
                else -> Unit
            }
        }
        return emptyList()
    }

    /** Whether `blocks` draw the heading (or toggle heading) on `line`, at any depth. */
    fun holds(blocks: List<BodyBlock>, line: Int): Boolean = blocks.any { block ->
        when (block) {
            is BodyBlock.Heading -> block.line == line
            is BodyBlock.Toggle -> (block.heading != null && block.line == line) || holds(block.blocks, line)
            is BodyBlock.Callout -> holds(block.blocks, line)
            else -> false
        }
    }

    /** The first and last line of the selection (or the caret's line), as offsets of their start and end. */
    private fun lineSpan(state: Edit): Pair<Int, Int> {
        val lineStart = state.text.lastIndexOf('\n', state.start - 1) + 1
        val lineEndIndex = state.text.indexOf('\n', maxOf(state.end - 1, state.start))
        return lineStart to (if (lineEndIndex == -1) state.text.length else lineEndIndex)
    }

    /** The caret's line (or the selected lines) as a heading of `level`; the same level again makes it text. */
    fun setHeading(state: Edit, level: Int): Edit {
        val (lineStart, lineEnd) = lineSpan(state)
        val lines = state.text.substring(lineStart, lineEnd).split("\n")
        val marker = "#".repeat(level) + " "
        val same = lines.all { it.startsWith(marker) }
        val next = lines.map { line ->
            val bare = line.replace(Regex("""^#{1,4}\s+"""), "")
            if (same) bare else marker + bare
        }
        val joined = next.joinToString("\n")
        val firstDelta = next[0].length - lines[0].length
        return Edit(state.text.substring(0, lineStart) + joined + state.text.substring(lineEnd), maxOf(lineStart, state.start + firstDelta), state.end + joined.length - (lineEnd - lineStart))
    }

    /** The selected lines as tasks ("- [ ] "; a bullet becomes one), or back to text when they all are tasks already. */
    fun toggleTasks(state: Edit): Edit {
        val (lineStart, lineEnd) = lineSpan(state)
        val lines = state.text.substring(lineStart, lineEnd).split("\n")
        val all = lines.all { TASK_LINE.matches(it) }
        val next = lines.map { line ->
            when {
                all -> line.replaceFirst(Regex("""^(\s*)[-*] \[[ xX]\] ?"""), "$1")
                TASK_LINE.matches(line) -> line
                else -> {
                    val m = Regex("""^(\s*)(?:[-*•]\s+)?(.*)$""").find(line)
                    "${m?.groupValues?.get(1).orEmpty()}- [ ] ${m?.groupValues?.get(2).orEmpty()}"
                }
            }
        }
        val joined = next.joinToString("\n")
        val firstDelta = next[0].length - lines[0].length
        return Edit(
            state.text.substring(0, lineStart) + joined + state.text.substring(lineEnd),
            maxOf(lineStart, state.start + firstDelta),
            maxOf(lineStart, state.end + joined.length - (lineEnd - lineStart)),
        )
    }

    /** Prefix every selected line (or the caret's line) with `marker` ("- "); when all have it already, take it off. */
    fun toggleLinePrefix(state: Edit, marker: String): Edit {
        val (lineStart, lineEnd) = lineSpan(state)
        val lines = state.text.substring(lineStart, lineEnd).split("\n")
        val allHave = lines.all { it.startsWith(marker) }
        val next = lines.joinToString("\n") { if (allHave) it.removePrefix(marker) else marker + it }
        val delta = next.length - (lineEnd - lineStart)
        return Edit(
            state.text.substring(0, lineStart) + next + state.text.substring(lineEnd),
            maxOf(lineStart, state.start + if (allHave) -marker.length else marker.length),
            maxOf(lineStart, state.end + delta),
        )
    }

    /** Wrap the selection in `mark` (bold: "**"), or unwrap it when it is wrapped already. */
    fun toggleWrap(state: Edit, mark: String): Edit {
        val (text, start, end) = state
        val selected = text.substring(start, end)
        val before = text.substring(0, start)
        val after = text.substring(end)
        if (before.endsWith(mark) && after.startsWith(mark)) {
            return Edit(before.dropLast(mark.length) + selected + after.drop(mark.length), start - mark.length, end - mark.length)
        }
        if (selected.length >= mark.length * 2 && selected.startsWith(mark) && selected.endsWith(mark)) {
            val inner = selected.substring(mark.length, selected.length - mark.length)
            return Edit(before + inner + after, start, start + inner.length)
        }
        return Edit(before + mark + selected + mark + after, start + mark.length, end + mark.length)
    }

    /** A Markdown link around the selection (or 「リンク」), the url part selected. */
    fun insertLink(state: Edit, url: String = "https://"): Edit {
        val selected = state.text.substring(state.start, state.end).ifEmpty { L10n.str(R.string.common_link) }
        val inserted = "[$selected]($url)"
        val urlStart = state.start + selected.length + 3
        return Edit(state.text.substring(0, state.start) + inserted + state.text.substring(state.end), urlStart, urlStart + url.length)
    }

    /** An `@` at the caret (after a space when it follows a word), for the mention completion. */
    fun insertMention(state: Edit): Edit {
        val lead = if (state.start > 0 && !state.text[state.start - 1].isWhitespace()) " @" else "@"
        val at = state.start + lead.length
        return Edit(state.text.substring(0, state.start) + lead + state.text.substring(state.end), at, at)
    }

    /** A rule ("---") on a line of its own between blank lines, after the caret's line; the caret goes below it. */
    fun insertRule(state: Edit): Edit {
        val lineEndIndex = state.text.indexOf('\n', state.end)
        val at = if (lineEndIndex == -1) state.text.length else lineEndIndex
        val before = state.text.substring(0, at)
        val after = state.text.substring(at)
        val lead = when {
            before.isEmpty() -> ""
            before.endsWith("\n\n") -> ""
            before.endsWith("\n") -> "\n"
            else -> "\n\n"
        }
        val inserted = "$lead---\n\n"
        val rest = if (after.startsWith("\n")) after.drop(1) else after
        val caret = before.length + inserted.length
        return Edit(before + inserted + rest, caret)
    }

    /** M149 (WIKI.md §22.7): 「コールアウト」 — `::: callout 💡` / the selected lines (or an empty line) / `:::`, the caret inside. */
    fun insertCallout(state: Edit, icon: String = "💡"): Edit = insertContainer(state, "::: callout $icon", caretOnOpener = false)

    /** M149: 「トグル」 — `::: toggle ` / the selected lines (or an empty line) / `:::`, the caret where its title goes. */
    fun insertToggle(state: Edit): Edit = insertContainer(state, "::: toggle ", caretOnOpener = true)

    /**
     * A container (BodyTokenizer CONTAINER_OPEN) on lines of its own: around the selected lines, else (nothing selected) on
     * the caret's line when it is blank or after it, with an empty line inside. The caret goes to the end of the opener
     * (`caretOnOpener`, a toggle's title) or of the inner lines.
     */
    private fun insertContainer(state: Edit, opener: String, caretOnOpener: Boolean): Edit {
        val text = state.text
        val start = state.start.coerceIn(0, text.length)
        val end = state.end.coerceIn(start, text.length)
        if (end > start) {
            val (lineStart, lineEnd) = lineSpan(Edit(text, start, end))
            val inner = text.substring(lineStart, lineEnd)
            val caret = lineStart + opener.length + if (caretOnOpener) 0 else 1 + inner.length
            return Edit(text.substring(0, lineStart) + opener + "\n" + inner + "\n:::" + text.substring(lineEnd), caret)
        }
        val lineStart = text.lastIndexOf('\n', start - 1) + 1
        val lineEnd = text.indexOf('\n', start).let { if (it == -1) text.length else it }
        val block = "$opener\n\n:::"
        val (out, at) = if (text.substring(lineStart, lineEnd).isBlank()) {
            text.substring(0, lineStart) + block + text.substring(lineEnd) to lineStart
        } else {
            text.substring(0, lineEnd) + "\n" + block + text.substring(lineEnd) to lineEnd + 1
        }
        return Edit(out, at + opener.length + if (caretOnOpener) 0 else 1)
    }

    private val TASK_ITEM = Regex("""^(\s*)([-*]) \[[ xX]\](?: (.*))?$""")
    private val LIST_LINE = Regex("""^(\s*)(?:([-*•])|(\d{1,3})\.)\s(.*)$""")
    private val QUOTE_LINE = Regex("""^(>\s?)(.*)$""")

    /**
     * Enter inside a list, a checklist or a quote: continue it on the next line (a new open box, numbers counting up);
     * Enter on an empty item ends it instead. Null when Enter should just break the line.
     */
    fun continueStructure(state: Edit): Edit? {
        val (text, start) = state
        val lineStart = text.lastIndexOf('\n', start - 1) + 1
        val line = text.substring(lineStart, start)
        fun end() = Edit(text.substring(0, lineStart) + text.substring(start), lineStart)
        fun insert(marker: String): Edit {
            val inserted = "\n" + marker
            return Edit(text.substring(0, start) + inserted + text.substring(start), start + inserted.length)
        }
        TASK_ITEM.find(line)?.let { m ->
            return if (m.groupValues[3].isBlank()) end() else insert("${m.groupValues[1]}${m.groupValues[2]} [ ] ")
        }
        LIST_LINE.find(line)?.let { m ->
            if (m.groupValues[4].isBlank()) return end()
            val bullet = m.groupValues[2]
            return insert(if (bullet.isNotEmpty()) "${m.groupValues[1]}$bullet " else "${m.groupValues[1]}${m.groupValues[3].toInt() + 1}. ")
        }
        QUOTE_LINE.find(line)?.let { m -> return if (m.groupValues[2].isBlank()) end() else insert(m.groupValues[1]) }
        return null
    }

    /**
     * The editor's `@username` back to the stored `<@uuid>` (§4.2): the composer's [Mentions.encode]. A handle right after
     * Japanese text counts too: the editor shows every stored mention as `@username` (「…まとめます。@android2 さん」), and
     * an older rule turned such a mention into plain text at the first save after any edit (M46, found on the emulator).
     */
    fun encodeMentions(text: String, users: Collection<UserPublic>, groups: Collection<GroupOut> = emptyList()): String =
        Mentions.encode(text, users, groups)

    /** Task counts as the server makes them for a list (the "3/8" beside a canvas). */
    fun taskProgress(total: Int, done: Int): String? = if (total > 0) "$done/$total" else null

    /** The canvas the tab opens on: the conversation's tab canvas, else the most recently updated one. */
    fun defaultCanvasId(list: List<CanvasMeta>): String? = (list.firstOrNull { it.isChannelTab } ?: list.firstOrNull())?.id

    /**
     * CANVAS.md §24.4: the canvas the open tab keeps showing — the one it opened on ([shown]) while it is still in the
     * list, whatever was updated since; else the default. Never another canvas under the reader's (or editor's) hands.
     */
    fun keptDefault(list: List<CanvasMeta>, shown: String?): String? =
        shown?.takeIf { id -> list.any { it.id == id } } ?: defaultCanvasId(list)

    // --- images (M58, CANVAS.md §4.10; the desktop's M44 canvasText.ts) ---------------------------

    /** How many attachments one canvas may name (the server's `too_many_canvas_images`). */
    const val MAX_IMAGES = 100

    // M156: an image's fragment (`#w=60&align=center`) may follow the id (before, such an image was not counted).
    private val ATTACHMENT_REF = Regex("""\(attachment:([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})(?:#[^)\s]*)?\)""", RegexOption.IGNORE_CASE)

    /** The distinct attachments a body names (`attachment:<id>`, as the server counts them when it binds). */
    fun attachmentRefs(body: String): Set<String> = ATTACHMENT_REF.findAll(body).map { it.groupValues[1].lowercase() }.toSet()

    /** Whether `adding` more images keep the body within [MAX_IMAGES] (else nothing is uploaded). */
    fun imagesFit(body: String, adding: Int): Boolean = attachmentRefs(body).size + adding <= MAX_IMAGES

    /**
     * An image `![alt](attachment:<id>)` on a line of its own at the caret (replacing a selection); the caret goes to the
     * line after it. The same text the desktop's insertImageLine makes.
     */
    fun insertImageLine(state: Edit, attachmentId: String, alt: String = ""): Edit {
        val text = state.text
        val start = state.start.coerceIn(0, text.length)
        val end = state.end.coerceIn(start, text.length)
        val before = text.substring(0, start)
        val after = text.substring(end)
        val lead = if (before.isEmpty() || before.endsWith("\n")) "" else "\n"
        val trail = if (after.startsWith("\n")) "" else "\n"
        val line = "![" + alt.replace(Regex("[\\]\n]"), " ") + "](attachment:" + attachmentId + ")"
        val caret = before.length + lead.length + line.length + 1
        return Edit(before + lead + line + trail + after, caret)
    }

    /**
     * The server's excerpt is the body's plain text: an image reference reads as 「[画像]」 instead of its id. M223: a link
     * to a file (a file block, or a link in a line) reads as its name.
     */
    fun readableSnippet(snippet: String): String =
        snippet.replace(Regex("""!\[([^\]\n]*)\]\(attachment:[0-9a-fA-F-]*(?:#[^)\s]*)?\)?""")) { match ->
            val alt = match.groupValues[1]
            if (alt.isNotEmpty()) L10n.str(R.string.canvas_text_image, alt) else L10n.str(R.string.canvas_text_image_2)
        }.replace(FILE_LINK_SNIPPET, "$1")

    private val FILE_LINK_SNIPPET = Regex("""(?<!!)\[([^\[\]\n]+)\]\(attachment:[0-9a-fA-F-]*(?:#[^)\s]*)?\)?""")
}

/**
 * M46 (CANVAS.md §5 Android 「既定はセクション編集」): a phone edits a long canvas one heading at a time. A section is a
 * heading line (outside code fences) and the lines up to the next heading of any level; the text before the first
 * heading is not a section (the whole-body editor covers it). The section's body is put back into the whole body, which
 * is what is saved (§4.4): the server merges it with what others changed meanwhile, in this section or another.
 */
object CanvasSections {
    /** Which section: its heading line as written, and which of the headings with that line it is (0 = the first). */
    data class Key(val heading: String, val occurrence: Int)

    private val HEADING_LINE = Regex("""^#{1,4}\s+\S""")

    /** The heading lines of a body, outside code fences. */
    fun headingLines(body: String): List<Int> {
        val result = ArrayList<Int>()
        var fenced = false
        body.split("\n").forEachIndexed { index, line ->
            if (line.startsWith("```")) fenced = !fenced
            else if (!fenced && HEADING_LINE.containsMatchIn(line)) result.add(index)
        }
        return result
    }

    /** The key of the section whose heading is on `line`; null when that line is no heading. */
    fun keyAt(body: String, line: Int): Key? {
        val lines = body.split("\n")
        val headings = headingLines(body)
        if (line !in headings) return null
        val heading = lines[line]
        return Key(heading, headings.filter { it < line }.count { lines[it] == heading })
    }

    /**
     * The lines under the heading of the section `key` names, up to the next heading ([start, end); empty when none).
     * The heading itself is not edited in the section's sheet, so the section keeps its name while it is open. Null when
     * no heading with that line is left (someone else changed or removed it).
     */
    fun find(body: String, key: Key): IntRange? {
        val lines = body.split("\n")
        val headings = headingLines(body)
        val same = headings.filter { lines[it] == key.heading }
        val heading = same.getOrNull(key.occurrence) ?: same.lastOrNull() ?: return null
        val end = headings.firstOrNull { it > heading } ?: lines.size
        return heading + 1 until end
    }

    /** The section's text (its lines joined). */
    fun text(body: String, range: IntRange): String = body.split("\n").subList(range.first, range.last + 1).joinToString("\n")

    /** The body with the section's lines replaced by `section` (an emptied section takes its lines away). */
    fun replace(body: String, range: IntRange, section: String): String {
        val lines = body.split("\n")
        val middle = if (section.isEmpty()) emptyList() else section.split("\n")
        return (lines.subList(0, range.first) + middle + lines.subList(range.last + 1, lines.size)).joinToString("\n")
    }
}

/**
 * M46: who may do what with a conversation's canvases (CANVAS.md §4.7), as the server decides it
 * (server/app/modules/canvases/service.py), the desktop's src/ui/canvasAccess.ts. The screen only hides what would be
 * refused; the server checks every call.
 */
data class CanvasRights(
    /** Make a canvas in the conversation. */
    val create: Boolean = false,
    /** Change the body (the editor). */
    val edit: Boolean = false,
    /** Tick tasks (everyone but guests, whatever edit_policy says; in a DM its members). */
    val tick: Boolean = false,
    /** Title, edit_policy, the conversation's tab. */
    val manage: Boolean = false,
    /** To the trash and back. */
    val trash: Boolean = false,
    /** M58: erase a version's body (§4.7: owners and administrators; in a DM its creator). */
    val erase: Boolean = false,
    /** M58: 「会話に共有」 (posting the link is posting a message: not where only owners post, unless one). */
    val share: Boolean = false,
) {
    /** Ticking is all this member may do (the conflict choice is then only 「相手のバージョン」). */
    val tickOnly: Boolean get() = tick && !edit

    companion object {
        val NONE = CanvasRights()

        /** Rights in the conversation for a canvas (null: only whether one can be made). `role`: my system role. */
        fun of(channel: ChannelState, myId: String?, role: String?, canvas: CanvasMeta?): CanvasRights {
            if (!channel.isMember || channel.channel.archived) return NONE // an archived conversation's canvases are read only
            if (channel.channel.isDm) {
                val creator = canvas != null && canvas.createdBy == myId
                return CanvasRights(create = true, edit = true, tick = true, manage = true, trash = canvas != null && creator, erase = creator, share = canvas != null)
            }
            val guest = role == "guest"
            val manager = role == "admin" || channel.channel.membership?.role == "owner"
            val create = !guest && (channel.channel.postingPolicy != "owners" || manager)
            if (canvas == null) return NONE.copy(create = create)
            val creator = canvas.createdBy == myId
            val edit = if (canvas.editPolicy == "owners") !guest && (creator || manager) else create
            val manage = !guest && (creator || manager)
            // Sharing posts a message: whoever may post at the top level (a guest may post in a channel they are in).
            val share = channel.channel.postingPolicy != "owners" || manager
            return CanvasRights(create = create, edit = edit, tick = edit || !guest, manage = manage, trash = manage, erase = manager, share = share)
        }
    }
}
