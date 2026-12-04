package jp.chikuwachat.android

import androidx.compose.ui.text.buildAnnotatedString
import jp.chikuwachat.android.api.Codec
import jp.chikuwachat.android.ui.BodyToken
import jp.chikuwachat.android.ui.CanvasText
import jp.chikuwachat.android.ui.DATE_SPOKEN_TAG
import jp.chikuwachat.android.ui.DateMentions
import jp.chikuwachat.android.ui.dateReading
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
class InlineFormatTest {
    private fun simple(tokens: List<BodyToken>): JsonArray = JsonArray(
        tokens.map { token ->
            val parts = when (token) {
                is BodyToken.Text -> listOf("text", token.text)
                is BodyToken.Bold -> listOf("bold", token.text)
                is BodyToken.Italic -> listOf("italic", token.text)
                is BodyToken.Strike -> listOf("strike", token.text)
                is BodyToken.Highlight -> listOf("highlight", token.text)
                is BodyToken.Code -> listOf("code", token.text)
                is BodyToken.CodeBlock -> listOf("codeblock", token.text)
                is BodyToken.Link -> if (token.label != null) listOf("link", token.url, token.label) else listOf("link", token.url)
                is BodyToken.Mention -> listOf("mention", token.userId)
                is BodyToken.MentionGroup -> listOf("mention_group", token.groupId)
                is BodyToken.MentionAll -> listOf("mention_all", token.target)
                is BodyToken.DateMention -> listOf("date", token.value)
                is BodyToken.Math -> if (token.display) listOf("math", token.tex, "display") else listOf("math", token.tex)
                BodyToken.Newline -> listOf("newline")
            }
            JsonArray(parts.map { JsonPrimitive(it) })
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
                val started = System.nanoTime()
                run()
                val ms = (System.nanoTime() - started) / 1_000_000
                assertTrue("$name ($what): $ms ms > $maxMs ms", ms <= maxMs)
            }
        }
    }
}
