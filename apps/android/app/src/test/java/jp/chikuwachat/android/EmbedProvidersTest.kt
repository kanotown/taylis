package jp.chikuwachat.android

import jp.chikuwachat.android.api.ApiException
import jp.chikuwachat.android.api.AttachmentOut
import jp.chikuwachat.android.api.AttachmentPreviewOut
import jp.chikuwachat.android.api.Codec
import jp.chikuwachat.android.sync.DriveNames
import jp.chikuwachat.android.ui.EmbedCards
import jp.chikuwachat.android.ui.EmbedProviders
import jp.chikuwachat.android.ui.EmbedProvidersData
import jp.chikuwachat.android.ui.FileBlocks
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.boolean
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.io.IOException

/**
 * M223 (docs/WIKI.md §34.3-5): the allowed providers of apps/shared/embed-providers.json — the generated table is the
 * JSON, and the matcher gives every shared case its provider and embed URL (the same cases as the desktop's and iOS's).
 * Also the file block's pure rules (§34.3-4).
 */
class EmbedProvidersTest {
    private val fixture: JsonObject by lazy {
        val file = File("../../shared/embed-providers.json")
        check(file.isFile) { "apps/shared/embed-providers.json not found from ${File("").absolutePath}" }
        Codec.plain.parseToJsonElement(file.readText()).jsonObject
    }

    private fun strings(element: kotlinx.serialization.json.JsonElement?): List<String> =
        element?.jsonArray?.map { it.jsonPrimitive.content }.orEmpty()

    @Test
    fun theGeneratedTableIsTheJson() {
        assertEquals(fixture["referrer_policy"]!!.jsonPrimitive.content, EmbedProvidersData.REFERRER_POLICY)
        assertEquals(fixture["sandbox"]!!.jsonPrimitive.content, EmbedProvidersData.SANDBOX)
        assertEquals(fixture["allow"]!!.jsonPrimitive.content, EmbedProvidersData.ALLOW)
        assertEquals(fixture["keep_value"]!!.jsonPrimitive.content, EmbedProvidersData.KEEP_VALUE)
        assertEquals(fixture["time"]!!.jsonPrimitive.content, EmbedProvidersData.TIME)
        assertEquals(strings(fixture["frame_src"]), EmbedProvidersData.FRAME_SRC)
        val providers = fixture["providers"]!!.jsonArray.map { it.jsonObject }
        assertEquals(providers.map { it["id"]!!.jsonPrimitive.content }, EmbedProvidersData.PROVIDERS.map { it.id })
        for ((json, data) in providers.zip(EmbedProvidersData.PROVIDERS)) {
            val id = data.id
            assertEquals(id, json["name"]!!.jsonObject.mapValues { it.value.jsonPrimitive.content }, data.name)
            assertEquals(id, json["icon"]!!.jsonPrimitive.content, data.icon)
            assertEquals(id, json["aspect"]!!.jsonArray.map { it.jsonPrimitive.int }, listOf(data.aspectWidth, data.aspectHeight))
            assertEquals(id, strings(json["origins"]), data.origins)
            assertEquals(id, json["needs_referrer"]?.jsonPrimitive?.boolean ?: false, data.needsReferrer)
            assertEquals(id, strings(json["start"]), data.start)
            val rules = json["rules"]!!.jsonArray.map { it.jsonObject }
            assertEquals(id, rules.size, data.rules.size)
            for ((rule, kept) in rules.zip(data.rules)) {
                assertEquals(id, rule["pattern"]!!.jsonPrimitive.content, kept.pattern)
                assertEquals(id, rule["embed"]!!.jsonPrimitive.content, kept.embed)
                assertEquals(id, strings(rule["keep"]), kept.keep)
            }
        }
        // `frame_src` is the union of the origins, in order; every embed URL starts with one of its provider's.
        assertEquals(EmbedProvidersData.PROVIDERS.flatMap { it.origins }.distinct(), EmbedProvidersData.FRAME_SRC)
        for (provider in EmbedProvidersData.PROVIDERS) for (rule in provider.rules) {
            assertTrue(rule.embed, provider.origins.any { rule.embed.startsWith("$it/") })
        }
    }

    @Test
    fun everySharedCaseMatchesAsTheJsonSays() {
        val cases = fixture["cases"]!!.jsonArray.map { it.jsonObject }
        assertEquals(47, cases.size)
        for (case in cases) {
            val name = case["name"]!!.jsonPrimitive.content
            val got = EmbedProviders.match(case["url"]!!.jsonPrimitive.content)
            val provider = case["provider"]!!
            if (provider is JsonNull) {
                assertNull(name, got)
                assertTrue(name, case["embed"] is JsonNull)
            } else {
                assertEquals(name, provider.jsonPrimitive.content, got?.provider?.id)
                assertEquals(name, case["embed"]!!.jsonPrimitive.content, got?.src)
            }
        }
    }

    @Test
    fun startTimesAndQueryPieces() {
        assertEquals(90L, EmbedProviders.seconds("90"))
        assertEquals(90L, EmbedProviders.seconds("90s"))
        assertEquals(90L, EmbedProviders.seconds("1m30s"))
        assertEquals(3723L, EmbedProviders.seconds("1h2m3s"))
        assertEquals(3600L, EmbedProviders.seconds("1h"))
        for (bad in listOf("", "s", "abc", "1x", "-5", "1h2h", "1M")) assertEquals(bad, 0L, EmbedProviders.seconds(bad))
        assertEquals(listOf("a" to "1", "b" to "", "" to "c"), EmbedProviders.queryPieces("https://x/?a=1&b=&flag&=c#t=9"))
        assertEquals(emptyList<Pair<String, String>>(), EmbedProviders.queryPieces("https://x/#?a=1"))
        // Only the first `?` starts the query; a later one is part of a value.
        assertEquals(listOf("a" to "1?b=2"), EmbedProviders.queryPieces("https://x/?a=1?b=2"))
    }

    @Test
    fun aProvidersNameFollowsTheUiLanguage() {
        val maps = EmbedProviders.provider("google_maps")!!
        assertEquals("Google マップ", EmbedProviders.name(maps, "ja"))
        assertEquals("Google Maps", EmbedProviders.name(maps, "en"))
        assertEquals("Google 地图", EmbedProviders.name(maps, "zh-Hans"))
        assertEquals("Google マップ", EmbedProviders.name(maps, "fr")) // not a UI language: Japanese, the default
        assertNull(EmbedProviders.provider("dailymotion"))
    }

    @Test
    fun aHostIsShownWithoutWww() {
        assertEquals("youtube.com", EmbedCards.host("http://WWW.YouTube.com/shorts/dQw4w9WgXcQ"))
        assertEquals("maps.google.com", EmbedCards.host("https://maps.google.com/?q=Kyoto+University"))
        // A URL java.net.URI refuses (a `"` in its query) still has its host.
        assertEquals("figma.com", EmbedCards.host("https://www.figma.com/design/AbCdEfGhIjKlMnOpQrStUv/x?node-id=1\"2"))
    }

    // --- file blocks (§34.3-4) -----------------------------------------------------------------------

    private fun file(name: String, type: String, thumbnail: Boolean = false, preview: String? = null) = AttachmentOut(
        id = "0190a2b4-0000-7000-8000-00000000f001", filename = name, contentType = type, sizeBytes = 2048,
        hasThumbnail = thumbnail, preview = preview?.let { AttachmentPreviewOut(it) },
    )

    @Test
    fun aFileBlockIsDrawnByItsType() {
        assertEquals(FileBlocks.Look.IMAGE, FileBlocks.look(file("a.png", "image/png", thumbnail = true)))
        assertEquals(FileBlocks.Look.FILE, FileBlocks.look(file("a.svg", "image/svg+xml"))) // no thumbnail: the card
        assertEquals(FileBlocks.Look.VIDEO, FileBlocks.look(file("b.mp4", "video/mp4", thumbnail = true)))
        assertEquals(FileBlocks.Look.DOCUMENT, FileBlocks.look(file("c.pdf", "application/pdf", preview = "pending")))
        assertEquals(FileBlocks.Look.DOCUMENT, FileBlocks.look(file("c.pptx", "application/vnd.ms-powerpoint", preview = "ready")))
        assertEquals(FileBlocks.Look.FILE, FileBlocks.look(file("c.pdf", "application/pdf", preview = "failed")))
        assertEquals(FileBlocks.Look.FILE, FileBlocks.look(file("c.pdf", "application/pdf")))
        assertEquals(FileBlocks.Look.FILE, FileBlocks.look(file("録音.m4a", "audio/mp4")))
        assertEquals(FileBlocks.Look.FILE, FileBlocks.look(file("データ.zip", "application/zip")))
        assertTrue(FileBlocks.isAudio("audio/mp4"))
        assertTrue(FileBlocks.isAudio("Audio/x-wav"))
        assertFalse(FileBlocks.isAudio("audio/midi"))
        assertFalse(FileBlocks.isAudio("video/webm"))
        // The card's type icon is the drive's.
        assertEquals(DriveNames.Icon.PDF, DriveNames.fileIcon("application/pdf", "c.pdf"))
        assertEquals(DriveNames.Icon.PDF, DriveNames.fileIcon("application/octet-stream", "c.PDF"))
        assertEquals(DriveNames.Icon.ARCHIVE, DriveNames.fileIcon("application/zip", "データ.zip"))
        assertEquals(DriveNames.Icon.SHEET, DriveNames.fileIcon("application/octet-stream", "表.xlsx"))
        assertEquals(DriveNames.Icon.FILE, DriveNames.fileIcon(null, "README"))
    }

    @Test
    fun theLabelAndTheFilesName() {
        assertFalse(FileBlocks.labelDiffers("実験計画.pdf", "実験計画.pdf"))
        assertTrue(FileBlocks.labelDiffers("計画書", "実験計画.pdf"))
        assertFalse(FileBlocks.labelDiffers("  ", "実験計画.pdf"))
        assertEquals("計画書", FileBlocks.title(" 計画書 ", "実験計画.pdf"))
        assertEquals("実験計画.pdf", FileBlocks.title(" ", "実験計画.pdf"))
    }

    @Test
    fun aRefusedFileIsNotAskedAgainAFailedOneIs() {
        val ok = file("a.pdf", "application/pdf")
        assertEquals(FileBlocks.State.Ready(ok), FileBlocks.state(Result.success(ok)))
        for (status in listOf(403, 404, 422)) {
            assertEquals("$status", FileBlocks.State.Unavailable, FileBlocks.state(Result.failure(ApiException.Api(status, "x", "x"))))
        }
        for (status in listOf(401, 429, 500, 503)) {
            assertEquals("$status", FileBlocks.State.Failed, FileBlocks.state(Result.failure(ApiException.Api(status, "x", "x"))))
        }
        assertEquals(FileBlocks.State.Failed, FileBlocks.state(Result.failure(ApiException.Network(IOException("offline")))))
        // A preview still being made is read again after 5 s, doubling up to a minute.
        assertEquals(listOf(5_000L, 10_000L, 20_000L, 40_000L, 60_000L, 60_000L), (0..5).map(FileBlocks::pollDelayMs))
    }
}
