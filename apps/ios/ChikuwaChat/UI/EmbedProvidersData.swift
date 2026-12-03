// Generated from apps/shared/embed-providers.json by apps/shared/gen_embed_providers.py; do not edit by hand.

struct EmbedRuleData {
    let pattern: String
    let embed: String
    let keep: [String]
}

struct EmbedProviderData {
    let id: String
    /// Per UI language ("ja", "en", "zh-Hans").
    let name: [String: String]
    /// "video", "map", "document", "slides", "sheet" or "design".
    let icon: String
    let aspectWidth: Int
    let aspectHeight: Int
    let origins: [String]
    let needsReferrer: Bool
    let start: [String]
    let rules: [EmbedRuleData]
}

enum EmbedProvidersData {
    static let referrerPolicy = "strict-origin-when-cross-origin"
    static let sandbox = "allow-scripts allow-same-origin allow-presentation allow-popups allow-popups-to-escape-sandbox"
    static let allow = "autoplay; encrypted-media; fullscreen; picture-in-picture"
    static let keepValue = "^[A-Za-z0-9._~:%-]{1,200}$"
    static let time = "^(?:([0-9]{1,5})h)?(?:([0-9]{1,5})m)?(?:([0-9]{1,7})s?)?$"
    static let frameSrc: [String] = ["https://www.youtube-nocookie.com", "https://player.vimeo.com", "https://www.google.com", "https://docs.google.com", "https://embed.figma.com"]

    static let providers: [EmbedProviderData] = [
        EmbedProviderData(
            id: "youtube",
            name: ["ja": "YouTube", "en": "YouTube", "zh-Hans": "YouTube"],
            icon: "video",
            aspectWidth: 16,
            aspectHeight: 9,
            origins: ["https://www.youtube-nocookie.com"],
            needsReferrer: true,
            start: ["t", "start"],
            rules: [
                EmbedRuleData(pattern: "^https?://(?:www\\.|m\\.)?youtube\\.com/watch/?\\?(?:[^#]*&)?v=([A-Za-z0-9_-]{11})(?:[&#].*)?$", embed: "https://www.youtube-nocookie.com/embed/{1}?autoplay=1", keep: []),
                EmbedRuleData(pattern: "^https?://youtu\\.be/([A-Za-z0-9_-]{11})/?(?:[?#].*)?$", embed: "https://www.youtube-nocookie.com/embed/{1}?autoplay=1", keep: []),
                EmbedRuleData(pattern: "^https?://(?:www\\.|m\\.)?youtube\\.com/(?:shorts|live|embed)/([A-Za-z0-9_-]{11})/?(?:[?#].*)?$", embed: "https://www.youtube-nocookie.com/embed/{1}?autoplay=1", keep: []),
                EmbedRuleData(pattern: "^https?://(?:www\\.)?youtube-nocookie\\.com/embed/([A-Za-z0-9_-]{11})/?(?:[?#].*)?$", embed: "https://www.youtube-nocookie.com/embed/{1}?autoplay=1", keep: []),
                EmbedRuleData(pattern: "^https?://(?:www\\.|m\\.)?youtube\\.com/playlist/?\\?(?:[^#]*&)?list=([A-Za-z0-9_-]{10,64})(?:[&#].*)?$", embed: "https://www.youtube-nocookie.com/embed/videoseries?list={1}&autoplay=1", keep: []),
            ]
        ),
        EmbedProviderData(
            id: "vimeo",
            name: ["ja": "Vimeo", "en": "Vimeo", "zh-Hans": "Vimeo"],
            icon: "video",
            aspectWidth: 16,
            aspectHeight: 9,
            origins: ["https://player.vimeo.com"],
            needsReferrer: false,
            start: [],
            rules: [
                EmbedRuleData(pattern: "^https?://(?:www\\.)?vimeo\\.com/([0-9]{1,12})/([0-9a-f]{6,20})/?(?:[?#].*)?$", embed: "https://player.vimeo.com/video/{1}?h={2}&dnt=1&autoplay=1", keep: []),
                EmbedRuleData(pattern: "^https?://(?:www\\.)?vimeo\\.com/(?:channels/[A-Za-z0-9_-]{1,64}/|groups/[A-Za-z0-9_-]{1,64}/videos/|showcase/[0-9]{1,12}/video/)?([0-9]{1,12})/?(?:[?#].*)?$", embed: "https://player.vimeo.com/video/{1}?dnt=1&autoplay=1", keep: []),
                EmbedRuleData(pattern: "^https?://player\\.vimeo\\.com/video/([0-9]{1,12})/?(?:[?#].*)?$", embed: "https://player.vimeo.com/video/{1}?dnt=1&autoplay=1", keep: ["h"]),
            ]
        ),
        EmbedProviderData(
            id: "google_maps",
            name: ["ja": "Google マップ", "en": "Google Maps", "zh-Hans": "Google 地图"],
            icon: "map",
            aspectWidth: 4,
            aspectHeight: 3,
            origins: ["https://www.google.com"],
            needsReferrer: false,
            start: [],
            rules: [
                EmbedRuleData(pattern: "^https?://(?:www\\.)?google\\.com/maps/embed/?\\?pb=([A-Za-z0-9!._~%*:-]{1,4000})$", embed: "https://www.google.com/maps/embed?pb={1}", keep: []),
                EmbedRuleData(pattern: "^https?://(?:www\\.)?google\\.(?:com|co\\.jp)/maps/(?:place|search)/([^/?#@&]{1,500})(?:[/?#].*)?$", embed: "https://www.google.com/maps?q={1}&output=embed", keep: []),
                EmbedRuleData(pattern: "^https?://(?:www\\.)?google\\.(?:com|co\\.jp)/maps/@(-?[0-9]{1,3}(?:\\.[0-9]{1,12})?),(-?[0-9]{1,3}(?:\\.[0-9]{1,12})?),([0-9]{1,2})(?:\\.[0-9]{1,6})?z(?:[/?#].*)?$", embed: "https://www.google.com/maps?q={1},{2}&z={3}&output=embed", keep: []),
                EmbedRuleData(pattern: "^https?://(?:(?:www\\.)?google\\.(?:com|co\\.jp)/maps|maps\\.google\\.(?:com|co\\.jp)(?:/maps)?)/?\\?(?:[^#]*&)?q=([^&#]{1,500})(?:[&#].*)?$", embed: "https://www.google.com/maps?q={1}&output=embed", keep: []),
            ]
        ),
        EmbedProviderData(
            id: "google_docs",
            name: ["ja": "Google ドキュメント", "en": "Google Docs", "zh-Hans": "Google 文档"],
            icon: "document",
            aspectWidth: 4,
            aspectHeight: 3,
            origins: ["https://docs.google.com"],
            needsReferrer: false,
            start: [],
            rules: [
                EmbedRuleData(pattern: "^https?://docs\\.google\\.com/document/(?:u/[0-9]{1,2}/)?d/e/([A-Za-z0-9_-]{20,200})/pub/?(?:[?#].*)?$", embed: "https://docs.google.com/document/d/e/{1}/pub?embedded=true", keep: []),
                EmbedRuleData(pattern: "^https?://docs\\.google\\.com/document/(?:u/[0-9]{1,2}/)?d/([A-Za-z0-9_-]{20,200})(?:/[^?#]*)?(?:[?#].*)?$", embed: "https://docs.google.com/document/d/{1}/preview", keep: []),
            ]
        ),
        EmbedProviderData(
            id: "google_slides",
            name: ["ja": "Google スライド", "en": "Google Slides", "zh-Hans": "Google 幻灯片"],
            icon: "slides",
            aspectWidth: 16,
            aspectHeight: 9,
            origins: ["https://docs.google.com"],
            needsReferrer: false,
            start: [],
            rules: [
                EmbedRuleData(pattern: "^https?://docs\\.google\\.com/presentation/(?:u/[0-9]{1,2}/)?d/e/([A-Za-z0-9_-]{20,200})/(?:pub|embed)/?(?:[?#].*)?$", embed: "https://docs.google.com/presentation/d/e/{1}/embed", keep: []),
                EmbedRuleData(pattern: "^https?://docs\\.google\\.com/presentation/(?:u/[0-9]{1,2}/)?d/([A-Za-z0-9_-]{20,200})(?:/[^?#]*)?(?:[?#].*)?$", embed: "https://docs.google.com/presentation/d/{1}/preview", keep: []),
            ]
        ),
        EmbedProviderData(
            id: "google_sheets",
            name: ["ja": "Google スプレッドシート", "en": "Google Sheets", "zh-Hans": "Google 表格"],
            icon: "sheet",
            aspectWidth: 4,
            aspectHeight: 3,
            origins: ["https://docs.google.com"],
            needsReferrer: false,
            start: [],
            rules: [
                EmbedRuleData(pattern: "^https?://docs\\.google\\.com/spreadsheets/(?:u/[0-9]{1,2}/)?d/e/([A-Za-z0-9_-]{20,200})/pubhtml/?(?:[?#].*)?$", embed: "https://docs.google.com/spreadsheets/d/e/{1}/pubhtml?widget=true&headers=false", keep: []),
                EmbedRuleData(pattern: "^https?://docs\\.google\\.com/spreadsheets/(?:u/[0-9]{1,2}/)?d/([A-Za-z0-9_-]{20,200})(?:/[^?#]*)?(?:[?#].*)?$", embed: "https://docs.google.com/spreadsheets/d/{1}/preview", keep: []),
            ]
        ),
        EmbedProviderData(
            id: "figma",
            name: ["ja": "Figma", "en": "Figma", "zh-Hans": "Figma"],
            icon: "design",
            aspectWidth: 16,
            aspectHeight: 9,
            origins: ["https://embed.figma.com"],
            needsReferrer: false,
            start: [],
            rules: [
                EmbedRuleData(pattern: "^https?://(?:www\\.)?figma\\.com/(design|board|proto|slides|deck)/([A-Za-z0-9]{15,64})(?:/[^?#]*)?(?:[?#].*)?$", embed: "https://embed.figma.com/{1}/{2}?embed-host=taylis", keep: ["node-id", "starting-point-node-id"]),
                EmbedRuleData(pattern: "^https?://(?:www\\.)?figma\\.com/file/([A-Za-z0-9]{15,64})(?:/[^?#]*)?(?:[?#].*)?$", embed: "https://embed.figma.com/design/{1}?embed-host=taylis", keep: ["node-id"]),
            ]
        ),
    ]
}
