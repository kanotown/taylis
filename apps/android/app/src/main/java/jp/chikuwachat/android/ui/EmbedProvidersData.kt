package jp.chikuwachat.android.ui

// Generated from apps/shared/embed-providers.json by apps/shared/gen_embed_providers.py; do not edit by hand.

data class EmbedRuleData(val pattern: String, val embed: String, val keep: List<String>)

/** [name] per UI language ("ja", "en", "zh-Hans"); [icon] video, map, document, slides, sheet or design. */
data class EmbedProviderData(
    val id: String,
    val name: Map<String, String>,
    val icon: String,
    val aspectWidth: Int,
    val aspectHeight: Int,
    val origins: List<String>,
    val needsReferrer: Boolean,
    val start: List<String>,
    val rules: List<EmbedRuleData>,
)

object EmbedProvidersData {
    const val REFERRER_POLICY = "strict-origin-when-cross-origin"
    const val SANDBOX = "allow-scripts allow-same-origin allow-presentation allow-popups allow-popups-to-escape-sandbox"
    const val ALLOW = "autoplay; encrypted-media; fullscreen; picture-in-picture"
    const val KEEP_VALUE = "^[A-Za-z0-9._~:%-]{1,200}\$"
    const val TIME = "^(?:([0-9]{1,5})h)?(?:([0-9]{1,5})m)?(?:([0-9]{1,7})s?)?\$"
    val FRAME_SRC: List<String> = listOf("https://www.youtube-nocookie.com", "https://player.vimeo.com", "https://www.google.com", "https://docs.google.com", "https://embed.figma.com")

    val PROVIDERS: List<EmbedProviderData> = listOf(
        EmbedProviderData(
            id = "youtube",
            name = mapOf("ja" to "YouTube", "en" to "YouTube", "zh-Hans" to "YouTube"),
            icon = "video",
            aspectWidth = 16,
            aspectHeight = 9,
            origins = listOf("https://www.youtube-nocookie.com"),
            needsReferrer = true,
            start = listOf("t", "start"),
            rules = listOf(
                EmbedRuleData("^https?://(?:www\\.|m\\.)?youtube\\.com/watch/?\\?(?:[^#]*&)?v=([A-Za-z0-9_-]{11})(?:[&#].*)?\$", "https://www.youtube-nocookie.com/embed/{1}?autoplay=1", listOf()),
                EmbedRuleData("^https?://youtu\\.be/([A-Za-z0-9_-]{11})/?(?:[?#].*)?\$", "https://www.youtube-nocookie.com/embed/{1}?autoplay=1", listOf()),
                EmbedRuleData("^https?://(?:www\\.|m\\.)?youtube\\.com/(?:shorts|live|embed)/([A-Za-z0-9_-]{11})/?(?:[?#].*)?\$", "https://www.youtube-nocookie.com/embed/{1}?autoplay=1", listOf()),
                EmbedRuleData("^https?://(?:www\\.)?youtube-nocookie\\.com/embed/([A-Za-z0-9_-]{11})/?(?:[?#].*)?\$", "https://www.youtube-nocookie.com/embed/{1}?autoplay=1", listOf()),
                EmbedRuleData("^https?://(?:www\\.|m\\.)?youtube\\.com/playlist/?\\?(?:[^#]*&)?list=([A-Za-z0-9_-]{10,64})(?:[&#].*)?\$", "https://www.youtube-nocookie.com/embed/videoseries?list={1}&autoplay=1", listOf()),
            ),
        ),
        EmbedProviderData(
            id = "vimeo",
            name = mapOf("ja" to "Vimeo", "en" to "Vimeo", "zh-Hans" to "Vimeo"),
            icon = "video",
            aspectWidth = 16,
            aspectHeight = 9,
            origins = listOf("https://player.vimeo.com"),
            needsReferrer = false,
            start = listOf(),
            rules = listOf(
                EmbedRuleData("^https?://(?:www\\.)?vimeo\\.com/([0-9]{1,12})/([0-9a-f]{6,20})/?(?:[?#].*)?\$", "https://player.vimeo.com/video/{1}?h={2}&dnt=1&autoplay=1", listOf()),
                EmbedRuleData("^https?://(?:www\\.)?vimeo\\.com/(?:channels/[A-Za-z0-9_-]{1,64}/|groups/[A-Za-z0-9_-]{1,64}/videos/|showcase/[0-9]{1,12}/video/)?([0-9]{1,12})/?(?:[?#].*)?\$", "https://player.vimeo.com/video/{1}?dnt=1&autoplay=1", listOf()),
                EmbedRuleData("^https?://player\\.vimeo\\.com/video/([0-9]{1,12})/?(?:[?#].*)?\$", "https://player.vimeo.com/video/{1}?dnt=1&autoplay=1", listOf("h")),
            ),
        ),
        EmbedProviderData(
            id = "google_maps",
            name = mapOf("ja" to "Google マップ", "en" to "Google Maps", "zh-Hans" to "Google 地图"),
            icon = "map",
            aspectWidth = 4,
            aspectHeight = 3,
            origins = listOf("https://www.google.com"),
            needsReferrer = false,
            start = listOf(),
            rules = listOf(
                EmbedRuleData("^https?://(?:www\\.)?google\\.com/maps/embed/?\\?pb=([A-Za-z0-9!._~%*:-]{1,4000})\$", "https://www.google.com/maps/embed?pb={1}", listOf()),
                EmbedRuleData("^https?://(?:www\\.)?google\\.(?:com|co\\.jp)/maps/(?:place|search)/([^/?#@&]{1,500})(?:[/?#].*)?\$", "https://www.google.com/maps?q={1}&output=embed", listOf()),
                EmbedRuleData("^https?://(?:www\\.)?google\\.(?:com|co\\.jp)/maps/@(-?[0-9]{1,3}(?:\\.[0-9]{1,12})?),(-?[0-9]{1,3}(?:\\.[0-9]{1,12})?),([0-9]{1,2})(?:\\.[0-9]{1,6})?z(?:[/?#].*)?\$", "https://www.google.com/maps?q={1},{2}&z={3}&output=embed", listOf()),
                EmbedRuleData("^https?://(?:(?:www\\.)?google\\.(?:com|co\\.jp)/maps|maps\\.google\\.(?:com|co\\.jp)(?:/maps)?)/?\\?(?:[^#]*&)?q=([^&#]{1,500})(?:[&#].*)?\$", "https://www.google.com/maps?q={1}&output=embed", listOf()),
            ),
        ),
        EmbedProviderData(
            id = "google_docs",
            name = mapOf("ja" to "Google ドキュメント", "en" to "Google Docs", "zh-Hans" to "Google 文档"),
            icon = "document",
            aspectWidth = 4,
            aspectHeight = 3,
            origins = listOf("https://docs.google.com"),
            needsReferrer = false,
            start = listOf(),
            rules = listOf(
                EmbedRuleData("^https?://docs\\.google\\.com/document/(?:u/[0-9]{1,2}/)?d/e/([A-Za-z0-9_-]{20,200})/pub/?(?:[?#].*)?\$", "https://docs.google.com/document/d/e/{1}/pub?embedded=true", listOf()),
                EmbedRuleData("^https?://docs\\.google\\.com/document/(?:u/[0-9]{1,2}/)?d/([A-Za-z0-9_-]{20,200})(?:/[^?#]*)?(?:[?#].*)?\$", "https://docs.google.com/document/d/{1}/preview", listOf()),
            ),
        ),
        EmbedProviderData(
            id = "google_slides",
            name = mapOf("ja" to "Google スライド", "en" to "Google Slides", "zh-Hans" to "Google 幻灯片"),
            icon = "slides",
            aspectWidth = 16,
            aspectHeight = 9,
            origins = listOf("https://docs.google.com"),
            needsReferrer = false,
            start = listOf(),
            rules = listOf(
                EmbedRuleData("^https?://docs\\.google\\.com/presentation/(?:u/[0-9]{1,2}/)?d/e/([A-Za-z0-9_-]{20,200})/(?:pub|embed)/?(?:[?#].*)?\$", "https://docs.google.com/presentation/d/e/{1}/embed", listOf()),
                EmbedRuleData("^https?://docs\\.google\\.com/presentation/(?:u/[0-9]{1,2}/)?d/([A-Za-z0-9_-]{20,200})(?:/[^?#]*)?(?:[?#].*)?\$", "https://docs.google.com/presentation/d/{1}/preview", listOf()),
            ),
        ),
        EmbedProviderData(
            id = "google_sheets",
            name = mapOf("ja" to "Google スプレッドシート", "en" to "Google Sheets", "zh-Hans" to "Google 表格"),
            icon = "sheet",
            aspectWidth = 4,
            aspectHeight = 3,
            origins = listOf("https://docs.google.com"),
            needsReferrer = false,
            start = listOf(),
            rules = listOf(
                EmbedRuleData("^https?://docs\\.google\\.com/spreadsheets/(?:u/[0-9]{1,2}/)?d/e/([A-Za-z0-9_-]{20,200})/pubhtml/?(?:[?#].*)?\$", "https://docs.google.com/spreadsheets/d/e/{1}/pubhtml?widget=true&headers=false", listOf()),
                EmbedRuleData("^https?://docs\\.google\\.com/spreadsheets/(?:u/[0-9]{1,2}/)?d/([A-Za-z0-9_-]{20,200})(?:/[^?#]*)?(?:[?#].*)?\$", "https://docs.google.com/spreadsheets/d/{1}/preview", listOf()),
            ),
        ),
        EmbedProviderData(
            id = "figma",
            name = mapOf("ja" to "Figma", "en" to "Figma", "zh-Hans" to "Figma"),
            icon = "design",
            aspectWidth = 16,
            aspectHeight = 9,
            origins = listOf("https://embed.figma.com"),
            needsReferrer = false,
            start = listOf(),
            rules = listOf(
                EmbedRuleData("^https?://(?:www\\.)?figma\\.com/(design|board|proto|slides|deck)/([A-Za-z0-9]{15,64})(?:/[^?#]*)?(?:[?#].*)?\$", "https://embed.figma.com/{1}/{2}?embed-host=taylis", listOf("node-id", "starting-point-node-id")),
                EmbedRuleData("^https?://(?:www\\.)?figma\\.com/file/([A-Za-z0-9]{15,64})(?:/[^?#]*)?(?:[?#].*)?\$", "https://embed.figma.com/design/{1}?embed-host=taylis", listOf("node-id")),
            ),
        ),
    )
}
