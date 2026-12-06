package jp.chikuwachat.android

import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.buildAnnotatedString
import jp.chikuwachat.android.api.Codec
import jp.chikuwachat.android.ui.BodyBlock
import jp.chikuwachat.android.ui.BodyToken
import jp.chikuwachat.android.ui.CalloutTone
import jp.chikuwachat.android.ui.CanvasText
import jp.chikuwachat.android.ui.DATE_SPOKEN_TAG
import jp.chikuwachat.android.ui.DateMentions
import jp.chikuwachat.android.ui.dateReading
import jp.chikuwachat.android.ui.TextColors
import jp.chikuwachat.android.ui.TopicText
import jp.chikuwachat.android.ui.TopicToken
import jp.chikuwachat.android.ui.emphasisPieces
import jp.chikuwachat.android.ui.parseBlocks
import jp.chikuwachat.android.ui.plainText
import jp.chikuwachat.android.ui.spokenDatesText
import jp.chikuwachat.android.ui.tokenizeBody
import jp.chikuwachat.android.ui.tokenizeDocInline
import jp.chikuwachat.android.ui.tokenizeInline
import jp.chikuwachat.android.ui.visibleText
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.time.OffsetDateTime
import java.time.ZoneId

/**
 * M107: inline markup — `_` emphasis never inside a word, URLs and e-mail addresses never read for emphasis, backslash
 * escapes — against the cases every client and the server share (apps/shared/inline-format.json).
 */
/**
 * The fastest of [runs] runs of [block], in milliseconds. A loaded machine (a release build next to the phone builds,
 * a shared CI runner) slows a single run past the limit now and then (261 ms > 250 ms, 2026-12-07); the fastest of
 * three still shows a slow parser, and the limits stay as they are.
 */
private fun fastestMs(runs: Int = 3, block: () -> Unit): Long {
    var best = Long.MAX_VALUE
    repeat(runs) {
        val started = System.nanoTime()
        block()
        best = minOf(best, (System.nanoTime() - started) / 1_000_000)
    }
    return best
}

class InlineFormatTest {
    private fun simple(tokens: List<BodyToken>): JsonArray = JsonArray(
        tokens.map { token ->
            val parts = when (token) {
                is BodyToken.Text -> listOf("text", token.text)
                is BodyToken.Bold -> listOf("bold", token.text)
                is BodyToken.Italic -> listOf("italic", token.text)
                is BodyToken.Strike -> listOf("strike", token.text)
                is BodyToken.Highlight -> if (token.color != null) listOf("highlight", token.text, token.color) else listOf("highlight", token.text)
                is BodyToken.Code -> listOf("code", token.text)
                is BodyToken.CodeBlock -> listOf("codeblock", token.text)
                is BodyToken.Link -> if (token.label != null) listOf("link", token.url, token.label) else listOf("link", token.url)
                is BodyToken.Mention -> listOf("mention", token.userId)
                is BodyToken.MentionGroup -> listOf("mention_group", token.groupId)
                is BodyToken.MentionAll -> listOf("mention_all", token.target)
                is BodyToken.DateMention -> listOf("date", token.value)
                is BodyToken.Color -> listOf("color", token.name, simple(token.tokens))
                is BodyToken.Math -> if (token.display) listOf("math", token.tex, "display") else listOf("math", token.tex)
                BodyToken.Newline -> listOf("newline")
            }
            JsonArray(parts.map { it as? JsonArray ?: JsonPrimitive(it as String) })
        },
    )

    @Test
    fun theSharedCases() {
        val file = File("../../shared/inline-format.json")
        check(file.isFile) { "apps/shared/inline-format.json not found from ${File("").absolutePath}" }
        val cases = Codec.plain.parseToJsonElement(file.readText()).jsonObject["cases"]!!.jsonArray
        assertTrue(cases.size > 20)
        for (case in cases) {
            val c = case.jsonObject
            val name = c["name"]!!.jsonPrimitive.content
            val line = c["line"]!!.jsonPrimitive.content
            assertEquals(name, c["tokens"], simple(tokenizeInline(line)))
            assertEquals("$name (whole body)", c["tokens"], simple(tokenizeBody(line)))
            assertEquals("$name (plain)", c["plain"]!!.jsonPrimitive.content, plainText(line))
        }
    }

    /**
     * M156 (WIKI.md §32): `==text==` in the canvas dialect (tokenizeDocInline) — and `\=` — while messages keep both as
     * text; the shared `highlight` cases (`canvas` true unless said).
     */
    @Test
    fun theSharedHighlights() {
        val file = File("../../shared/inline-format.json")
        val cases = Codec.plain.parseToJsonElement(file.readText()).jsonObject["highlight"]!!.jsonObject["cases"]!!.jsonArray
        assertTrue(cases.size >= 12)
        for (case in cases) {
            val c = case.jsonObject
            val name = c["name"]!!.jsonPrimitive.content
            val line = c["line"]!!.jsonPrimitive.content
            val canvas = c["canvas"]?.jsonPrimitive?.content?.toBooleanStrict() ?: true
            assertEquals(name, c["tokens"], simple(if (canvas) tokenizeDocInline(line) else tokenizeInline(line)))
        }
        // What the reader sees of one (the outline's text): its text, a mention in it as one.
        assertEquals("確認 @", visibleText(tokenizeDocInline("==確認 <@0199a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b>==")))
        // A long highlight stays linear and never overflows the stack (it is one or text, never a crash).
        val long = "==" + "あ\\=".repeat(5_000) + "=="
        assertEquals(1, tokenizeDocInline(long).size)
    }

    /**
     * M233 (WIKI.md §34.24): date mentions — chips in the canvas dialect (tokenizeDocInline), text in messages and when the
     * value is not a real date — and their plain text: the shared `date_mention.cases` (`canvas` true unless said) and
     * their `reading`.
     */
    @Test
    fun theSharedDateMentions() {
        val file = File("../../shared/inline-format.json")
        val cases = Codec.plain.parseToJsonElement(file.readText()).jsonObject["date_mention"]!!.jsonObject["cases"]!!.jsonArray
        assertTrue(cases.size >= 13)
        var readings = 0
        for (case in cases) {
            val c = case.jsonObject
            val name = c["name"]!!.jsonPrimitive.content
            val line = c["line"]!!.jsonPrimitive.content
            val canvas = c["canvas"]?.jsonPrimitive?.content?.toBooleanStrict() ?: true
            assertEquals(name, c["tokens"], simple(if (canvas) tokenizeDocInline(line) else tokenizeInline(line)))
            if (!canvas) {
                // A message's whole body and its notification line keep it as written too.
                assertEquals("$name (whole body)", c["tokens"], simple(tokenizeBody(line)))
                assertEquals("$name (plain)", line, plainText(line))
            }
            val reading = c["reading"]?.jsonPrimitive?.content ?: continue
            assertEquals("$name (reading)", reading, dateReading(line))
            readings++
        }
        assertTrue(readings >= 10)
        // What the reader's plain text has of the chip (the outline, a comment's quote, the page's info): its reading.
        assertEquals("締切は 2026-12-04 です", visibleText(tokenizeDocInline("締切は <@date:2026-12-04> です")))
        assertEquals("会議 2026-12-04 15:00", visibleText(tokenizeDocInline("会議 <@date:2026-12-04T15:00+09:00>")))
        assertEquals(
            listOf(CanvasText.OutlineEntry(2, "締切 2026-12-04", 0)),
            CanvasText.outline("## 締切 <@date:2026-12-04>\n\n本文"),
        )
        // Every block of the canvas dialect reads it (a heading, a list item, a table cell, a toggle's title, a callout).
        val body = listOf(
            "# <@date:2026-12-04>", "", "- <@date:2026-12-05>", "", "| a |", "| - |", "| <@date:2026-12-06> |", "",
            "::: toggle <@date:2026-12-07>", "x", ":::", "", "::: callout 💡", "<@date:2026-12-08>", ":::",
        ).joinToString("\n")
        val dates = ArrayList<String>()
        fun collect(tokens: List<BodyToken>) = tokens.filterIsInstance<BodyToken.DateMention>().forEach { dates += it.value }
        fun walk(blocks: List<jp.chikuwachat.android.ui.BodyBlock>) {
            for (block in blocks) when (block) {
                is jp.chikuwachat.android.ui.BodyBlock.Heading -> collect(block.tokens)
                is jp.chikuwachat.android.ui.BodyBlock.ListBlock -> block.items.forEach { collect(it.tokens) }
                is jp.chikuwachat.android.ui.BodyBlock.Table -> block.rows.flatten().forEach(::collect)
                is jp.chikuwachat.android.ui.BodyBlock.Toggle -> collect(block.title)
                is jp.chikuwachat.android.ui.BodyBlock.Callout -> walk(block.blocks)
                is jp.chikuwachat.android.ui.BodyBlock.Paragraph -> block.lines.forEach(::collect)
                else -> Unit
            }
        }
        walk(parseBlocks(body, canvas = true))
        assertEquals(listOf("2026-12-04", "2026-12-05", "2026-12-06", "2026-12-07", "2026-12-08"), dates)
        // A message's blocks never have one.
        assertTrue(parseBlocks(body).none { it is jp.chikuwachat.android.ui.BodyBlock.Heading && it.tokens.any { t -> t is BodyToken.DateMention } })
        // Full-width digits are not a date (Android's ICU reads any Unicode digit as \d).
        assertEquals(listOf(BodyToken.Text("<@date:２０２６-１２-０４>")), tokenizeDocInline("<@date:２０２６-１２-０４>"))
    }

    private val colors = run {
        val file = File("../../shared/inline-format.json")
        Codec.plain.parseToJsonElement(file.readText()).jsonObject["color"]!!.jsonObject
    }

    /**
     * M230 (WIKI.md §34.26): text colours `{red}…{/}` and background colours `=={red}…==` in the canvas dialect
     * (tokenizeDocInline and every block of parseBlocks), text in messages — the shared `color.cases` (`canvas` true
     * unless said) — and what a reader's plain text has of them: the text they hold.
     */
    @Test
    fun theSharedColors() {
        val cases = colors["cases"]!!.jsonArray
        assertTrue(cases.size >= 21)
        for (case in cases) {
            val c = case.jsonObject
            val name = c["name"]!!.jsonPrimitive.content
            val line = c["line"]!!.jsonPrimitive.content
            val canvas = c["canvas"]?.jsonPrimitive?.content?.toBooleanStrict() ?: true
            assertEquals(name, c["tokens"], simple(if (canvas) tokenizeDocInline(line) else tokenizeInline(line)))
            if (canvas) {
                // A page's paragraph reads its line the same way.
                val paragraph = parseBlocks(line, canvas = true).single() as BodyBlock.Paragraph
                assertEquals("$name (paragraph)", c["tokens"], simple(paragraph.lines.single()))
            } else {
                // A message's whole body and its notification line keep it as written too.
                assertEquals("$name (whole body)", c["tokens"], simple(tokenizeBody(line)))
                assertEquals("$name (plain)", line, plainText(line))
                assertTrue("$name (message blocks)", parseBlocks(line).none { it is BodyBlock.Paragraph && it.lines.flatten().any { t -> t is BodyToken.Color } })
            }
        }
        // What the reader's plain text has of them (the outline, find, a comment's quote, the page's info): their text.
        val id = "0199a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b"
        assertEquals("これは重要です", visibleText(tokenizeDocInline("これは{red}重要{/}です")))
        assertEquals("太字 と リンク と @", visibleText(tokenizeDocInline("{blue}**太字** と [リンク](https://example.com) と <@$id>{/}")))
        assertEquals("大事なのは締め切りです", visibleText(tokenizeDocInline("大事なのは=={red}締め切り==です")))
        assertEquals("締切 2026-12-04", visibleText(tokenizeDocInline("締切 {red}<@date:2026-12-04>{/}")))
        assertEquals(
            listOf(CanvasText.OutlineEntry(2, "重要 背景", 0)),
            CanvasText.outline("## {red}重要{/} =={blue}背景==\n\n本文"),
        )
        // Every block of the canvas dialect reads them (a heading, a list item, a task, a table cell, a toggle's title).
        val body = listOf(
            "# {red}a{/}", "", "- {orange}b{/}", "", "- [ ] {green}c{/}", "", "| x |", "| - |", "| {blue}d{/} |", "",
            "::: toggle {purple}e{/}", "x", ":::", "", "::: callout 💡", "{pink}f{/}", ":::",
        ).joinToString("\n")
        val names = ArrayList<String>()
        fun collect(tokens: List<BodyToken>) = tokens.filterIsInstance<BodyToken.Color>().forEach { names += it.name }
        fun walk(blocks: List<BodyBlock>) {
            for (block in blocks) when (block) {
                is BodyBlock.Heading -> collect(block.tokens)
                is BodyBlock.ListBlock -> block.items.forEach { collect(it.tokens) }
                is BodyBlock.Tasks -> block.items.forEach { collect(it.tokens) }
                is BodyBlock.Table -> block.rows.flatten().forEach(::collect)
                is BodyBlock.Toggle -> collect(block.title)
                is BodyBlock.Callout -> walk(block.blocks)
                is BodyBlock.Paragraph -> block.lines.forEach(::collect)
                else -> Unit
            }
        }
        walk(parseBlocks(body, canvas = true))
        assertEquals(listOf("red", "orange", "green", "blue", "purple", "pink"), names)
        // A date in a coloured span is a chip, so a task made from the line reads it as its date (the braces stay).
        assertEquals("締切{red}2026-12-04{/}", dateReading("締切{red}<@date:2026-12-04>{/}"))
        assertEquals("{red}x{/} <@date:2026-13-01>", dateReading("{red}x{/} <@date:2026-13-01>"))
    }

    /** M230: the nine names (the callouts' `tone=` names, in the menus' order) and the palette the reader draws. */
    @Test
    fun theSharedColorPalette() {
        val names = colors["names"]!!.jsonArray.map { it.jsonPrimitive.content }
        assertEquals(names, CalloutTone.entries.map { it.key })
        assertEquals(names.size, TextColors.palette.size)
        val palette = colors["palette"]!!.jsonObject
        assertEquals(names.toSet(), palette.keys)
        fun rgb(hex: String): Long = 0xFF000000L or hex.removePrefix("#").toLong(16)
        for (name in names) {
            val entry = palette.getValue(name).jsonObject
            fun value(part: String, mode: String) = rgb(entry.getValue(part).jsonObject.getValue(mode).jsonPrimitive.content)
            val tones = TextColors.palette.getValue(CalloutTone.of(name)!!)
            assertEquals("$name text light", value("text", "light"), tones.textLight)
            assertEquals("$name text dark", value("text", "dark"), tones.textDark)
            assertEquals("$name background light", value("background", "light"), tones.backgroundLight)
            assertEquals("$name background dark", value("background", "dark"), tones.backgroundDark)
            assertEquals(Color(value("text", "light")), TextColors.text(name, dark = false))
            assertEquals(Color(value("text", "dark")), TextColors.text(name, dark = true))
            assertEquals(Color(value("background", "light")), TextColors.background(name, dark = false))
            assertEquals(Color(value("background", "dark")), TextColors.background(name, dark = true))
        }
        assertNull(TextColors.text("teal", dark = false))
        assertNull(TextColors.background("Red", dark = true))
    }

    /**
     * M230: the colour patterns run in linear time and never crash — each shared `color.timing` body as a line of a page,
     * as a page and as a message, within its `max_ms`. The unrolled pattern repeats once per escape or other `{` in a
     * span (not per character), so a span of 20,000 letters or 1,000 escapes is read; one with 5,000 escapes may run past
     * the JVM's regex stack and is then the line's text (as a highlight with as many `\=`), never a StackOverflowError.
     */
    @Test
    fun theSharedColorTimings() {
        val cases = colors["timing"]!!.jsonArray
        assertTrue(cases.size >= 4)
        // Class loading and the patterns' compilation are not what is measured.
        tokenizeDocInline("{red}a{/} =={blue}b== _c_")
        parseBlocks("{red}a{/}", canvas = true)
        for (case in cases) {
            val c = case.jsonObject
            val name = c["name"]!!.jsonPrimitive.content
            val repeat = c["repeat"]!!.jsonPrimitive.content.toInt()
            val body = c["unit"]!!.jsonPrimitive.content.repeat(repeat)
            val maxMs = c["max_ms"]!!.jsonPrimitive.content.toLong()
            var tokens: List<BodyToken> = emptyList()
            for ((what, run) in listOf<Pair<String, () -> Unit>>(
                "page line" to { tokens = tokenizeDocInline(body) },
                "page" to { parseBlocks(body, canvas = true) },
                "message" to { tokenizeInline(body) },
            )) {
                val ms = fastestMs(block = run)
                assertTrue("$name ($what): $ms ms > $maxMs ms", ms <= maxMs)
            }
            // Read, not given up on (a stack overflow leaves the line its plain text).
            if (name == "many spans") assertEquals(repeat, tokens.count { it is BodyToken.Color })
        }
        for (count in listOf(1_000, 5_000)) {
            val escapes = "{red}" + "a\\{/}".repeat(count) + "{/}"
            var only: BodyToken? = null
            val ms = fastestMs { only = tokenizeDocInline(escapes).single() }
            assertTrue("$count escapes: $ms ms", ms <= 250)
            if (count == 1_000) assertEquals("a{/}".repeat(count), visibleText((only as BodyToken.Color).tokens))
            else assertTrue(only is BodyToken.Color || only == BodyToken.Text(escapes))
        }
        val long = "{red}" + "あ".repeat(20_000) + "{/}"
        assertEquals(listOf(BodyToken.Color("red", listOf(BodyToken.Text("あ".repeat(20_000))))), tokenizeDocInline(long))
    }

    /** M233: what the chip says — the shared `date_mention.labels` (the reader's day, zone and language). */
    @Test
    fun theSharedDateLabels() {
        val file = File("../../shared/inline-format.json")
        val cases = Codec.plain.parseToJsonElement(file.readText()).jsonObject["date_mention"]!!.jsonObject["labels"]!!.jsonArray
        assertTrue(cases.size >= 26)
        for (case in cases) {
            val c = case.jsonObject
            val now = OffsetDateTime.parse(c["now"]!!.jsonPrimitive.content).toInstant()
            val label = DateMentions.label(c["value"]!!.jsonPrimitive.content, now, ZoneId.of(c["zone"]!!.jsonPrimitive.content), c["locale"]!!.jsonPrimitive.content)
            assertEquals(c["name"]!!.jsonPrimitive.content, c["text"]!!.jsonPrimitive.content, label)
        }
        // What TalkBack reads: the full date with its year (and the time in the reader's zone), never a relative word.
        val tokyo = ZoneId.of("Asia/Tokyo")
        assertEquals("2026年12月4日（金）", DateMentions.spoken("2026-12-04", tokyo, "ja"))
        assertEquals("2026年12月4日（金）15:00", DateMentions.spoken("2026-12-04T15:00+09:00", tokyo, "ja"))
        assertEquals("Fri, Dec 4, 2026 15:00", DateMentions.spoken("2026-12-04T15:00+09:00", tokyo, "en"))
        assertEquals("2026年12月4日（周五）", DateMentions.spoken("2026-12-04", tokyo, "zh-Hans"))
        assertEquals("2026年12月4日（金）1:00", DateMentions.spoken("2026-12-03T11:00-05:00", tokyo, "ja"))
        // A built text with a chip is read with the full date; one without is left to its own reading.
        val built = buildAnnotatedString {
            append("締切は ")
            pushStringAnnotation(DATE_SPOKEN_TAG, "2026年12月4日（金）")
            append("\u2009明日\u2009")
            pop()
            append(" です")
        }
        assertEquals("締切は 2026年12月4日（金） です", spokenDatesText(built))
        assertNull(spokenDatesText(buildAnnotatedString { append("明日") }))
        // Not a date: no value, the text as written.
        assertNull(DateMentions.parse("2027-02-29"))
        assertEquals("2026-13-01", DateMentions.label("2026-13-01", OffsetDateTime.parse("2026-12-03T10:00:00+09:00").toInstant(), tokyo, "ja"))
    }

    /** M188: a mention inside bold, italic or strike is a piece of its own, drawn as the mention. */
    @Test
    fun theSharedEmphasisMentions() {
        val file = File("../../shared/inline-format.json")
        val cases = Codec.plain.parseToJsonElement(file.readText()).jsonObject["emphasis_mentions"]!!.jsonArray
        assertTrue(cases.isNotEmpty())
        for (case in cases) {
            val c = case.jsonObject
            assertEquals(c["name"]!!.jsonPrimitive.content, c["pieces"], simple(emphasisPieces(c["text"]!!.jsonPrimitive.content)))
        }
        // The outline's text and a channel topic name them too.
        val id = "01a0f811-c836-755b-925c-0d71f4c5cd22"
        assertEquals("確認 @ さん", visibleText(tokenizeInline("**確認 <@$id> さん**")))
        assertEquals(listOf(TopicToken.Bold("確認 @山田 太郎")), TopicText.tokens("**確認 <@$id>**") { "山田 太郎" })
    }

    /**
     * 2026-11-16 (a hostile-server review): the italic rule runs in linear time. Each shared `timing` body tokenizes (as a
     * line, as a whole body and as a notification's plain text) within its `max_ms`; `_a ` repeated took seconds before.
     */
    @Test
    fun theSharedTimings() {
        val file = File("../../shared/inline-format.json")
        val cases = Codec.plain.parseToJsonElement(file.readText()).jsonObject["timing"]!!.jsonArray
        assertTrue(cases.isNotEmpty())
        // Class loading and the patterns' compilation are not what is measured.
        tokenizeBody("_a_ **b** `c`")
        plainText("_a_ **b** `c`")
        for (case in cases) {
            val c = case.jsonObject
            val name = c["name"]!!.jsonPrimitive.content
            val body = c["unit"]!!.jsonPrimitive.content.repeat(c["repeat"]!!.jsonPrimitive.content.toInt())
            val maxMs = c["max_ms"]!!.jsonPrimitive.content.toLong()
            for ((what, run) in listOf<Pair<String, () -> Unit>>(
                "line" to { tokenizeInline(body) },
                "body" to { tokenizeBody(body) },
                "plain" to { plainText(body) },
            )) {
                val ms = fastestMs(block = run)
                assertTrue("$name ($what): $ms ms > $maxMs ms", ms <= maxMs)
            }
        }
    }
}
