package jp.chikuwachat.android

import jp.chikuwachat.android.api.Codec
import jp.chikuwachat.android.ui.BodyBlock
import jp.chikuwachat.android.ui.CanvasSections
import jp.chikuwachat.android.ui.CalloutTone
import jp.chikuwachat.android.ui.CanvasText
import jp.chikuwachat.android.ui.calloutTone
import jp.chikuwachat.android.ui.parseBlocks
import jp.chikuwachat.android.ui.visibleText
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.boolean
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import java.io.File

/**
 * M46 (CANVAS.md §4.2 / §5 「3 端末で共通にするもの」): the shared cases in apps/shared/canvas_markdown.json — the canvas
 * dialect's blocks, ticking a task line and keeping the caret — as the desktop's canvasMarkdown.test.ts reads them.
 */
class CanvasMarkdownTest {
    private val fixture: JsonObject by lazy {
        val file = File("../../shared/canvas_markdown.json")
        check(file.isFile) { "apps/shared/canvas_markdown.json not found from ${File("").absolutePath}" }
        Codec.plain.parseToJsonElement(file.readText()).jsonObject
    }

    /** A block as the fixture describes it (`text` is what the reader sees of the inline tokens). */
    private fun describe(block: BodyBlock): JsonObject = when (block) {
        is BodyBlock.Heading -> buildJsonObject { put("kind", "heading"); put("level", block.level); put("text", visibleText(block.tokens)) }
        is BodyBlock.Paragraph -> buildJsonObject { put("kind", "paragraph"); put("lines", buildJsonArray { block.lines.forEach { add(kotlinx.serialization.json.JsonPrimitive(visibleText(it))) } }) }
        is BodyBlock.ListBlock -> buildJsonObject {
            put("kind", "list"); put("ordered", block.ordered)
            put("items", buildJsonArray { block.items.forEach { add(kotlinx.serialization.json.JsonPrimitive(visibleText(it.tokens))) } })
        }
        is BodyBlock.Tasks -> buildJsonObject {
            put("kind", "task")
            put("items", buildJsonArray {
                block.items.forEach { item -> add(buildJsonObject { put("level", item.level); put("done", item.done); put("text", visibleText(item.tokens)); put("line", item.line) }) }
            })
        }
        is BodyBlock.Image -> buildJsonObject {
            put("kind", "image"); put("alt", block.alt); put("attachment_id", block.attachmentId); put("line", block.line)
            // M156: each only when written (and readable).
            block.width?.let { put("width", it) }
            block.align?.let { put("align", it.key) }
        }
        BodyBlock.Rule -> buildJsonObject { put("kind", "hr") }
        is BodyBlock.Bookmark -> buildJsonObject {
            put("kind", "bookmark"); put("url", block.url); put("line", block.line)
            block.embed?.let { put("embed", it.provider.id) } // M223: an allowed provider's (absent for any other bookmark)
        }
        // M223: a link to a file alone on its line.
        is BodyBlock.File -> buildJsonObject { put("kind", "file"); put("name", block.name); put("attachment_id", block.attachmentId); put("line", block.line) }
        is BodyBlock.Toc -> buildJsonObject { put("kind", "toc"); put("line", block.line) }
        is BodyBlock.Math -> buildJsonObject { put("kind", "math"); put("tex", block.tex) }
        is BodyBlock.CodeBlock -> buildJsonObject { put("kind", "codeblock"); put("text", block.text) }
        is BodyBlock.Quote -> buildJsonObject { put("kind", "quote") }
        is BodyBlock.Table -> buildJsonObject { put("kind", "table") }
        // M149 (`containers`): callouts, toggles and embedded databases.
        is BodyBlock.Callout -> buildJsonObject {
            put("kind", "callout"); put("icon", block.icon); put("tone", block.tone.key)
            put("blocks", JsonArray(block.blocks.map(::describe)))
        }
        is BodyBlock.Toggle -> buildJsonObject {
            put("kind", "toggle"); put("title", visibleText(block.title))
            block.heading?.let { put("heading", it) } // M156: a toggle heading's level (none for a plain toggle)
            put("blocks", JsonArray(block.blocks.map(::describe)))
        }
        is BodyBlock.Embed -> buildJsonObject { put("kind", "embed"); put("label", block.label); put("page_id", block.pageId); put("view_id", block.viewId); put("line", block.line) }
    }

    @Test
    fun calloutsTogglesAndEmbedsAreTheSharedOnes() {
        val cases = fixture["containers"]!!.jsonObject["cases"]!!.jsonArray
        check(cases.size >= 15)
        for (case in cases.map { it.jsonObject }) {
            val name = case["name"]!!.jsonPrimitive.content
            val canvas = case["canvas"]?.jsonPrimitive?.boolean ?: true
            val got = JsonArray(parseBlocks(case["body"]!!.jsonPrimitive.content, canvas = canvas).map(::describe))
            assertEquals(name, case["blocks"]!!, got)
        }
    }

    @Test
    fun aCalloutsToneIsItsIcons() {
        val tones = fixture["containers"]!!.jsonObject["tones"]!!.jsonObject
        for ((tone, icons) in tones) {
            for (icon in icons.jsonArray.map { it.jsonPrimitive.content }) {
                assertEquals(icon, tone, calloutTone(icon).key)
                assertEquals("$icon + U+FE0F", tone, calloutTone(icon + "️").key)
            }
        }
        // Everything else is gray: no icon, a custom emoji, a word, an emoji not in the table.
        for (icon in listOf(null, ":chikuwa:", "注意", "🍤")) assertEquals(icon.toString(), "gray", calloutTone(icon).key)
        // The icons' tones are tones of the palette (M156 added brown, orange, purple and pink, which no icon has).
        assertEquals(setOf("yellow", "red", "green", "blue"), tones.keys)
        assert(CalloutTone.entries.map { it.key }.containsAll(tones.keys))
    }

    /** M156 (WIKI.md §32): the palette `tone=` names, in the menu's order — every one a tone, none other. */
    @Test
    fun theCalloutPaletteIsTheSharedOne() {
        val tones = fixture["m156"]!!.jsonObject["tones"]!!.jsonArray.map { it.jsonPrimitive.content }
        assertEquals(tones, CalloutTone.entries.map { it.key })
    }

    /** M156: callout colours, toggle headings, image fragments, bookmarks, `[[toc]]` and highlights, as the shared cases. */
    @Test
    fun theM156BlocksAreTheSharedOnes() {
        val cases = fixture["m156"]!!.jsonObject["cases"]!!.jsonArray
        check(cases.size >= 26)
        for (case in cases.map { it.jsonObject }) {
            val name = case["name"]!!.jsonPrimitive.content
            val canvas = case["canvas"]?.jsonPrimitive?.boolean ?: true
            val got = JsonArray(parseBlocks(case["body"]!!.jsonPrimitive.content, canvas = canvas).map(::describe))
            assertEquals(name, case["blocks"]!!, got)
        }
    }

    /** M223 (WIKI.md §34.3-4 / -5): file blocks, and bookmarks of an allowed provider carrying their embed. */
    @Test
    fun theM223BlocksAreTheSharedOnes() {
        val cases = fixture["m223"]!!.jsonObject["cases"]!!.jsonArray
        check(cases.size >= 11)
        for (case in cases.map { it.jsonObject }) {
            val name = case["name"]!!.jsonPrimitive.content
            val canvas = case["canvas"]?.jsonPrimitive?.boolean ?: true
            val got = JsonArray(parseBlocks(case["body"]!!.jsonPrimitive.content, canvas = canvas).map(::describe))
            assertEquals(name, case["blocks"]!!, got)
        }
    }

    /** M223: a file block is counted as the attachment it names, and the search's excerpt reads it as its name. */
    @Test
    fun aFileBlockIsCountedAndReadsAsItsName() {
        val body = "[実験計画.pdf](attachment:0190A2B4-0000-7000-8000-00000000F001)\n![](attachment:0190a2b4-0000-7000-8000-000000000002)"
        assertEquals(setOf("0190a2b4-0000-7000-8000-00000000f001", "0190a2b4-0000-7000-8000-000000000002"), CanvasText.attachmentRefs(body))
        assertEquals(listOf(BodyBlock.File::class, BodyBlock.Image::class), parseBlocks(body, canvas = true).map { it::class })
        assertEquals("前 実験計画.pdf 後", CanvasText.readableSnippet("前 [実験計画.pdf](attachment:0190a2b4-0000-7000-8000-00000000f001) 後"))
        // Cut off by the excerpt: still the name.
        assertEquals("資料 a.pdf", CanvasText.readableSnippet("資料 [a.pdf](attachment:0190a2b4-0000"))
        // A link to a page or a site stays as it is (the excerpt's other rules are the server's).
        assertEquals("[x](https://example.com)", CanvasText.readableSnippet("[x](https://example.com)"))
        // The outline does not list it; a message keeps it as text.
        assertEquals(emptyList<CanvasText.OutlineEntry>(), CanvasText.outline(body))
        assertEquals(listOf(BodyBlock.Paragraph::class), parseBlocks(body).map { it::class })
    }

    /** M156: the outline (the `[[toc]]` block and the side outline): headings the reader draws, toggle headings too. */
    @Test
    fun theOutlineIsTheSharedOne() {
        val cases = fixture["m156"]!!.jsonObject["outline"]!!.jsonArray
        check(cases.size >= 3)
        for (case in cases.map { it.jsonObject }) {
            val expected = case["entries"]!!.jsonArray.map { it.jsonObject }.map {
                CanvasText.OutlineEntry(it["level"]!!.jsonPrimitive.int, it["text"]!!.jsonPrimitive.content, it["line"]!!.jsonPrimitive.int)
            }
            assertEquals(case["name"]!!.jsonPrimitive.content, expected, CanvasText.outline(case["body"]!!.jsonPrimitive.content))
        }
    }

    /** M156: a heading in a closed toggle is reached by opening the toggles around it (outermost first). */
    @Test
    fun theTogglesAroundAHeading() {
        val body = "# 一\n::: callout\n::: toggle ## 外\n### 中\n:::\n:::\n::: toggle 題\n## 奥\n:::"
        val blocks = parseBlocks(body, canvas = true)
        assertEquals(emptyList<Int>(), CanvasText.togglesAround(blocks, 0))
        assertEquals(emptyList<Int>(), CanvasText.togglesAround(blocks, 2)) // the toggle heading itself shows
        assertEquals(listOf(2), CanvasText.togglesAround(blocks, 3))
        assertEquals(listOf(6), CanvasText.togglesAround(blocks, 7))
        assertEquals(emptyList<Int>(), CanvasText.togglesAround(blocks, 5)) // no heading there
    }

    /** M156: the Markdown editor's marker wraps the selection in `==` (and unwraps it), which reads as a highlight. */
    @Test
    fun theMarkerButtonWrapsInEqualsSigns() {
        val on = CanvasText.toggleWrap(CanvasText.Edit("大事な締め切り", 3, 7), "==")
        assertEquals("大事な==締め切り==", on.text)
        assertEquals("締め切り", on.text.substring(on.start, on.end))
        assertEquals("大事な締め切り", CanvasText.toggleWrap(on, "==").text)
        val line = (parseBlocks(on.text, canvas = true).single() as BodyBlock.Paragraph).lines.single()
        assertEquals(listOf(jp.chikuwachat.android.ui.BodyToken.Text("大事な"), jp.chikuwachat.android.ui.BodyToken.Highlight("締め切り")), line)
    }

    /** M156: the old app's break (WIKI.md §32.1): an image with a fragment is an image, and counts toward the limit. */
    @Test
    fun anImageWithAFragmentIsCounted() {
        val body = "![a](attachment:0190A2B4-0000-7000-8000-000000000001#w=60&align=center)\n![b](attachment:0190a2b4-0000-7000-8000-000000000002)\n![c](attachment:0190a2b4-0000-7000-8000-000000000003#future=1)"
        assertEquals(
            setOf("0190a2b4-0000-7000-8000-000000000001", "0190a2b4-0000-7000-8000-000000000002", "0190a2b4-0000-7000-8000-000000000003"),
            CanvasText.attachmentRefs(body),
        )
        val images = parseBlocks(body, canvas = true).filterIsInstance<BodyBlock.Image>()
        assertEquals(listOf("0190a2b4-0000-7000-8000-000000000001", "0190a2b4-0000-7000-8000-000000000002", "0190a2b4-0000-7000-8000-000000000003"), images.map { it.attachmentId })
        assertEquals(listOf(60, null, null), images.map { it.width })
        // The search's excerpt reads as the image, the fragment not left behind.
        assertEquals("前 [画像] 後", CanvasText.readableSnippet("前 ![](attachment:0190a2b4-0000-7000-8000-000000000001#w=60&align=center) 後"))
    }

    @Test
    fun theDialectsBlocksAreTheSharedOnes() {
        val cases = fixture["blocks"]!!.jsonArray
        check(cases.size >= 10)
        for (case in cases.map { it.jsonObject }) {
            val name = case["name"]!!.jsonPrimitive.content
            val canvas = case["canvas"]?.jsonPrimitive?.boolean ?: true
            val got = JsonArray(parseBlocks(case["body"]!!.jsonPrimitive.content, canvas = canvas).map(::describe))
            assertEquals(name, case["blocks"]!!, got)
        }
    }

    @Test
    fun tickingATaskChangesOnlyItsBox() {
        for (case in fixture["toggle"]!!.jsonArray.map { it.jsonObject }) {
            val expected: JsonElement = case["expected"]!!
            val got = CanvasText.toggleTaskLine(case["body"]!!.jsonPrimitive.content, case["line"]!!.jsonPrimitive.int)
            if (expected is JsonNull) assertNull(case.toString(), got) else assertEquals(case.toString(), expected.jsonPrimitive.content, got)
        }
    }

    @Test
    fun theCaretStaysWhereItWasWhenTheBodyIsReplaced() {
        for (case in fixture["caret"]!!.jsonArray.map { it.jsonObject }) {
            val got = CanvasText.preserveCaret(case["before"]!!.jsonPrimitive.content, case["after"]!!.jsonPrimitive.content, case["caret"]!!.jsonPrimitive.int)
            assertEquals(case["name"]!!.jsonPrimitive.content, case["expected"]!!.jsonPrimitive.int, got)
        }
    }

    /** 2026-11-03: the name typed in 「新しいキャンバス」, as sent — empty keeps the server's default title. */
    @Test
    fun theNameOfANewCanvas() {
        assertNull(CanvasText.createTitle(""))
        assertNull(CanvasText.createTitle("  \n "))
        assertEquals("第3回 輪講", CanvasText.createTitle(" 第3回 輪講 "))
        assertEquals("あ".repeat(200), CanvasText.createTitle("あ".repeat(250)))
        val emoji = CanvasText.createTitle("😀".repeat(201))!!
        assertEquals(200, emoji.codePointCount(0, emoji.length)) // whole pairs, cut by code points like the server
        assertEquals("😀".repeat(200), CanvasText.clipTitle("😀".repeat(201)))
        assertEquals("abc", CanvasText.clipTitle("abc"))
    }

    @Test
    fun tickingWithAnExplicitStateAndMessagesStayUntouched() {
        assertEquals("- [x] a", CanvasText.toggleTaskLine("- [ ] a", 0, done = true))
        assertEquals("- [ ] a", CanvasText.toggleTaskLine("- [ ] a", 0, done = false)) // already so: the same body
        // Messages (canvas = false) keep images and rules as text.
        assertEquals(listOf(BodyBlock.Paragraph::class), parseBlocks("前\n\n---\n\n後").map { it::class })
    }

    @Test
    fun theOutlineListsHeadingsOutsideCodeFences() {
        val body = "# 議事録\n```\n# コード\n```\n## 決定事項 **重要**\n本文\n### TODO\n#### 細目\n##### 段落"
        assertEquals(
            listOf(CanvasText.OutlineEntry(1, "議事録", 0), CanvasText.OutlineEntry(2, "決定事項 重要", 4), CanvasText.OutlineEntry(3, "TODO", 6), CanvasText.OutlineEntry(4, "細目", 7)),
            CanvasText.outline(body),
        )
    }

    @Test
    fun toolbarEdits() {
        // Heading: the caret's line becomes one; the same level again makes it text.
        val h = CanvasText.setHeading(CanvasText.Edit("議題\n本文", 1), 2)
        assertEquals("## 議題\n本文", h.text)
        assertEquals("議題\n本文", CanvasText.setHeading(CanvasText.Edit(h.text, 4), 2).text)
        // h4 (2026-10-16): a level-4 heading made and changed to another level.
        val h4 = CanvasText.setHeading(CanvasText.Edit("議題\n本文", 1), 4)
        assertEquals("#### 議題\n本文", h4.text)
        assertEquals("## 議題\n本文", CanvasText.setHeading(CanvasText.Edit(h4.text, 6), 2).text)
        // Checklist: bullets become open boxes; all boxes again become text.
        val t = CanvasText.toggleTasks(CanvasText.Edit("- 資料\n発表", 0, 7))
        assertEquals("- [ ] 資料\n- [ ] 発表", t.text)
        assertEquals("資料\n発表", CanvasText.toggleTasks(CanvasText.Edit(t.text, 0, t.text.length)).text)
        // Bold wraps and unwraps.
        val b = CanvasText.toggleWrap(CanvasText.Edit("重要な点", 0, 2), "**")
        assertEquals("**重要**な点", b.text)
        assertEquals("重要な点", CanvasText.toggleWrap(b, "**").text)
        // Link selects its url; mention adds a space after a word.
        val l = CanvasText.insertLink(CanvasText.Edit("資料", 0, 2))
        assertEquals("[資料](https://)", l.text)
        assertEquals("https://", l.text.substring(l.start, l.end))
        assertEquals("担当 @", CanvasText.insertMention(CanvasText.Edit("担当", 2)).text)
        // A rule between blank lines.
        assertEquals("前\n\n---\n\n後", CanvasText.insertRule(CanvasText.Edit("前\n後", 0)).text)
        // Enter goes on with a checklist, a list and a quote; an empty item ends it.
        assertEquals(CanvasText.Edit("- [x] a\n- [ ] ", 14), CanvasText.continueStructure(CanvasText.Edit("- [x] a", 7)))
        assertEquals(CanvasText.Edit("", 0), CanvasText.continueStructure(CanvasText.Edit("- [ ] ", 6)))
        assertEquals(CanvasText.Edit("1. a\n2. ", 8), CanvasText.continueStructure(CanvasText.Edit("1. a", 4)))
        assertNull(CanvasText.continueStructure(CanvasText.Edit("本文", 2)))
    }

    @Test
    fun calloutAndToggleFromTheToolbar() {
        // Nothing selected on a written line: the callout goes on lines of its own after it, the caret on its empty line.
        val c = CanvasText.insertCallout(CanvasText.Edit("前\n後", 1))
        assertEquals("前\n::: callout 💡\n\n:::\n後", c.text)
        assertEquals("前\n::: callout 💡\n".length, c.start)
        assertEquals(c.start, c.end)
        // On a blank line: that line becomes it.
        assertEquals(CanvasText.Edit("a\n::: callout 💡\n\n:::\nb", "a\n::: callout 💡\n".length), CanvasText.insertCallout(CanvasText.Edit("a\n\nb", 2)))
        // An empty body.
        assertEquals(CanvasText.Edit("::: callout 💡\n\n:::", "::: callout 💡\n".length), CanvasText.insertCallout(CanvasText.Edit("", 0)))
        // Selected lines go inside (whole lines), the caret at their end.
        val wrapped = CanvasText.insertCallout(CanvasText.Edit("前\n一行目\n二行目\n後", 3, 8))
        assertEquals("前\n::: callout 💡\n一行目\n二行目\n:::\n後", wrapped.text)
        assertEquals("前\n::: callout 💡\n一行目\n二行目".length, wrapped.start)
        // A toggle: the caret after "toggle " for its title.
        val t = CanvasText.insertToggle(CanvasText.Edit("本文", 2))
        assertEquals("本文\n::: toggle \n\n:::", t.text)
        assertEquals("本文\n::: toggle ".length, t.start)
        val tw = CanvasText.insertToggle(CanvasText.Edit("詳細\n- [ ] a", 0, 2))
        assertEquals("::: toggle \n詳細\n:::\n- [ ] a", tw.text)
        assertEquals("::: toggle ".length, tw.start)
        // What they insert reads back as a callout and a toggle (the toggle's title empty until typed).
        assertEquals(listOf(BodyBlock.Paragraph::class, BodyBlock.Callout::class, BodyBlock.Paragraph::class), parseBlocks(wrapped.text, canvas = true).map { it::class })
        assertEquals(listOf(BodyBlock.Paragraph::class, BodyBlock.Toggle::class), parseBlocks(t.text, canvas = true).map { it::class })
    }

    @Test
    fun mentionsSurviveTheEditorsRoundTripEvenRightAfterJapaneseText() {
        val bob = jp.chikuwachat.android.api.UserPublic(id = "01a0dcff-b3d8-7c1d-9080-c3f4ec737b45", username = "android2", displayName = "Android android2", role = "member", createdAt = "", updatedAt = "")
        val stored = "まとめます。<@${bob.id}> さん\n(<@${bob.id}>) と <!here>\n連絡先 foo@android2.example"
        val shown = jp.chikuwachat.android.ui.Mentions.decode(stored, mapOf(bob.id to bob))
        assertEquals("まとめます。@android2 さん\n(@android2) と @here\n連絡先 foo@android2.example", shown)
        assertEquals(stored, CanvasText.encodeMentions(shown, listOf(bob)))
        assertEquals("@unknown はそのまま", CanvasText.encodeMentions("@unknown はそのまま", listOf(bob)))
    }

    @Test
    fun aSectionIsTheLinesUnderItsHeading() {
        val body = "前文\n# 議事録\n## 出席\nalice\n\n## 決定事項\n- 予算\n```\n# コード\n```\n## 出席\n二度目"
        assertEquals(listOf(1, 2, 5, 10), CanvasSections.headingLines(body))
        val key = CanvasSections.keyAt(body, 2)!!
        assertEquals(CanvasSections.Key("## 出席", 0), key)
        val range = CanvasSections.find(body, key)!!
        assertEquals(3 until 5, range)
        assertEquals("alice\n", CanvasSections.text(body, range))
        assertEquals(CanvasSections.Key("## 出席", 1), CanvasSections.keyAt(body, 10))
        assertEquals("二度目", CanvasSections.text(body, CanvasSections.find(body, CanvasSections.Key("## 出席", 1))!!))
        // A code fence is not a heading: the section runs through it.
        assertEquals("- 予算\n```\n# コード\n```", CanvasSections.text(body, CanvasSections.find(body, CanvasSections.keyAt(body, 5)!!)!!))
        assertNull(CanvasSections.keyAt(body, 3))
        // Put back: only its lines change; an emptied section takes them away; an empty one takes new lines.
        assertEquals(body.replace("alice\n", "alice\nbob\n"), CanvasSections.replace(body, range, "alice\nbob\n"))
        assertEquals(body.replace("alice\n\n", ""), CanvasSections.replace(body, range, ""))
        val bare = "# A\n# B"
        val empty = CanvasSections.find(bare, CanvasSections.Key("# A", 0))!!
        assertEquals("", CanvasSections.text(bare, empty))
        assertEquals("# A\n新しい行\n# B", CanvasSections.replace(bare, empty, "新しい行"))
    }

    @Test
    fun aSectionIsFoundAgainAfterOthersChangedTheBody() {
        val before = "# A\na\n# B\nb"
        val key = CanvasSections.keyAt(before, 2)!!
        // Someone added lines above and a section of the same name further down.
        val after = "# 新\nx\n# A\na\n# B\nb2\n# C"
        assertEquals("b2", CanvasSections.text(after, CanvasSections.find(after, key)!!))
        // Its heading is gone: nothing (the editor closes).
        assertNull(CanvasSections.find("# A\na", key))
    }
}
