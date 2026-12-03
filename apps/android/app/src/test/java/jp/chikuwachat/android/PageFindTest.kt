package jp.chikuwachat.android

import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import jp.chikuwachat.android.api.PageActivityItem
import jp.chikuwachat.android.api.PageCrumb
import jp.chikuwachat.android.api.UserPublic
import jp.chikuwachat.android.ui.BodyInline
import jp.chikuwachat.android.ui.BodyToken
import jp.chikuwachat.android.ui.FindPlace
import jp.chikuwachat.android.ui.PageFind
import jp.chikuwachat.android.ui.PageInfoText
import jp.chikuwachat.android.ui.findInline
import jp.chikuwachat.android.ui.parseBlocks
import jp.chikuwachat.android.ui.visibleText
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.Locale

/**
 * M225 (docs/WIKI.md §34.3-7, the desktop's §29.3): 「ページ内を検索」 — matches in the text as drawn, case ignored and not
 * overlapping, in each piece of text on its own (a paragraph's line, a heading, a list item, a table cell, a toggle's
 * title; inside closed toggles too, with the toggles to open), numbered across the page, around the ends; the marks
 * over the drawing. And 「ページの情報」's counts of the text as shown and its record's sentences.
 */
class PageFindTest {
    @Test
    fun matchesIgnoreCaseAndDoNotOverlap() {
        assertEquals(listOf(0..2, 6..8), PageFind.matches("GPU と gpu 予約", "gpu"))
        assertEquals(1, PageFind.matches("aaaa", "aaa").size)
        assertEquals(2, PageFind.matches("aaaaaa", "aaa").size)
        assertEquals(listOf(3..4), PageFind.matches("研究室の手順", "の手"))
        assertTrue(PageFind.matches("text", " ").isEmpty())
        assertTrue(PageFind.matches("text", "").isEmpty())
        assertTrue(PageFind.matches("ab", "abc").isEmpty())
    }

    private val body = """
        # 計算機の使い方
        GPU の予約は前日まで。
        gpu は 2 台。

        - 予約の手順
        - [ ] GPU を確かめる

        | 名前 | GPU |
        | --- | --- |
        | 甲 | あり |

        ::: toggle 詳しく
        中にも GPU がある
        :::

        ```
        gpu in code
        ```
    """.trimIndent()

    @Test
    fun theUnitsAreThePiecesTheReaderDrawsInOrder() {
        val blocks = parseBlocks(body, canvas = true)
        val units = PageFind.units(blocks)
        val texts = units.map { visibleText(it.tokens) }
        // The code block is not a unit (drawn as code, not marked).
        assertTrue(texts.none { it.contains("in code") })
        val gpu = units.map { PageFind.matches(visibleText(it.tokens), "gpu").size }
        assertEquals(5, gpu.sum()) // two lines of the paragraph, the checklist item, the header cell, the toggle's content
        // The toggle's content knows its toggle (to open it) and its top block.
        val inside = units.single { visibleText(it.tokens).contains("中にも") }
        assertEquals(1, inside.toggles.size)
        assertEquals(blocks.indexOfFirst { it is jp.chikuwachat.android.ui.BodyBlock.Toggle }, inside.topIndex)
        // Headings and paragraphs are on their own top blocks.
        assertEquals(0, units.first().topIndex)
    }

    @Test
    fun theNthMatchIsFoundAcrossUnitsAndStepsGoAround() {
        val counts = listOf(0, 2, 0, 3)
        assertEquals(FindPlace(1, 0), PageFind.locate(counts, 0))
        assertEquals(FindPlace(1, 1), PageFind.locate(counts, 1))
        assertEquals(FindPlace(3, 2), PageFind.locate(counts, 4))
        assertNull(PageFind.locate(counts, 5))
        assertNull(PageFind.locate(counts, -1))
        assertEquals(listOf(0, 0, 2, 2), PageFind.starts(counts).toList())
        assertEquals(1, PageFind.step(0, 5, 1))
        assertEquals(0, PageFind.step(4, 5, 1))
        assertEquals(4, PageFind.step(0, 5, -1))
        assertEquals(0, PageFind.step(3, 0, 1))
        // After the page changed: the same place while it is there, else the last.
        assertEquals(2, PageFind.keep(2, 5))
        assertEquals(1, PageFind.keep(4, 2))
        assertEquals(0, PageFind.keep(4, 0))
    }

    private val all = SpanStyle(background = Color.Yellow)
    private val now = SpanStyle(background = Color.Red)

    @Test
    fun theMarksAreSpansOverTheDrawnText() {
        val marked = PageFind.mark(AnnotatedString("GPU と gpu"), "gpu", first = 3, current = 4, all, now)
        assertEquals("GPU と gpu", marked.text)
        val spans = marked.spanStyles.map { Triple(it.start, it.end, it.item) }
        assertEquals(listOf(Triple(0, 3, all), Triple(6, 9, now)), spans)
        // Without a known first number nothing is the current match.
        assertEquals(listOf(all, all), PageFind.mark(AnnotatedString("GPU と gpu"), "gpu", null, 0, all, now).spanStyles.map { it.item })
    }

    @Test
    fun theDrawingKnowsEachPiecesNumberByItsTokens() {
        val blocks = parseBlocks("gpu one\n\n# gpu gpu\n\nnone", canvas = true)
        val units = PageFind.units(blocks)
        val base = BodyInline({ tokens -> AnnotatedString(visibleText(tokens)) }, emptyMap())
        val counts = units.map { PageFind.matches(base.build(it.tokens).text, "gpu").size }
        assertEquals(3, counts.sum())
        // The current match is the heading's second (number 2): only that one is marked as current.
        val inline = findInline(base, units, counts, "gpu", current = 2, all, now)
        val heading = units.single { visibleText(it.tokens).startsWith("gpu gpu") }
        assertEquals(listOf(all, now), inline.build(heading.tokens).spanStyles.map { it.item })
        assertEquals(listOf(all), inline.build(units.first().tokens).spanStyles.map { it.item })
        // Tokens drawn that are not a unit (a new list) are marked without a current one.
        assertEquals(listOf(all), inline.build(listOf(BodyToken.Text("gpu"))).spanStyles.map { it.item })
        // A blank query draws as it was.
        assertTrue(findInline(base, units, counts, " ", 0, all, now) === base)
    }

    // --- 「ページの情報」 -----------------------------------------------------------------------------------------

    private val users = mapOf(
        "11111111-1111-1111-1111-111111111111" to UserPublic(
            id = "11111111-1111-1111-1111-111111111111", username = "kano", displayName = "加納", role = "member", createdAt = "", updatedAt = "",
        ),
    )

    @Test
    fun theReadingTextIsWhatAReaderSees() {
        val text = PageInfoText.readingText(
            """
            # 見出し
            ::: callout 💡 tone=blue
            **大事** な <@11111111-1111-1111-1111-111111111111> の話
            :::
            [[toc]]

            - [x] 済み <!--task:22222222-2222-2222-2222-222222222222-->

            ==印== と [リンク](https://example.com)

            ```
            code()
            ```
            """.trimIndent(),
            users, emptyMap(),
        )
        assertEquals(listOf("見出し", "大事 な @加納 の話", "済み", "印 と リンク", "code()"), text.lines())
    }

    @Test
    fun countsAreCharactersWithoutSpacesAndWords() {
        val (chars, words) = PageInfoText.counts("Hello world, again.\n日本語", Locale.ENGLISH)
        assertEquals("Helloworld,again.日本語".length, chars)
        assertTrue(words >= 4) // Hello, world, again and the Japanese (one word or more by the platform's dictionary)
        // An emoji with a modifier is one character.
        assertEquals(1, PageInfoText.counts("👍🏽", Locale.ENGLISH).first)
        assertEquals(0 to 0, PageInfoText.counts("  \n ", Locale.ENGLISH))
    }

    @Test
    fun theRecordReadsAsSentences() {
        val nameOf = { id: String? -> if (id == "u1") "加納" else "メンバー" }
        fun say(item: PageActivityItem) = PageInfoText.activityText(item, nameOf)
        assertEquals("加納 がページを作成", say(PageActivityItem("created", actorId = "u1")))
        assertEquals("加納 が編集（3 版）", say(PageActivityItem("edited", actorId = "u1", count = 3)))
        assertEquals("加納 が編集", say(PageActivityItem("edited", actorId = "u1")))
        assertEquals("加納 が題名を「無題」から「手順」に変更", say(PageActivityItem("renamed", actorId = "u1", titleBefore = "", titleAfter = "手順")))
        // A place I cannot read is 「…」 (never its title); none is the top level.
        assertEquals(
            "加納 が「…」から「最上位」へ移動",
            say(PageActivityItem("moved", actorId = "u1", fromParent = PageCrumb(readable = false), toParent = null)),
        )
        assertEquals(
            "加納 が「最上位」から「研究室」へ移動",
            say(PageActivityItem("moved", actorId = "u1", fromParent = null, toParent = PageCrumb("p", "研究室", null, true))),
        )
        assertEquals("加納 がゴミ箱に移動（下のページを含めて 4 ページ）", say(PageActivityItem("trashed", actorId = "u1", count = 4)))
        assertEquals("メンバー が共有の設定を変更", say(PageActivityItem("access_changed", actorId = null)))
        // A kind this app does not know: who did it.
        assertEquals("加納", say(PageActivityItem("future_kind", actorId = "u1")))
    }
}
