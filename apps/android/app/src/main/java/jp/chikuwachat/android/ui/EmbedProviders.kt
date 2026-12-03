package jp.chikuwachat.android.ui

import jp.chikuwachat.android.L10n

/** M223: the provider a URL embeds as, and the player's or viewer's URL (the web clients' iframe `src`). */
data class EmbedMatch(val provider: EmbedProviderData, val src: String)

/**
 * M223 (docs/WIKI.md §34.3-5, apps/shared/embed-providers.json `_comment`): which bookmarks are an allowed provider's
 * embed. Providers in order, each provider's rules in order; the first rule whose pattern matches the whole URL as written
 * (case-insensitively) wins. Its embed URL is the rule's template with `{1}`, `{2}`, … the pattern's groups (an unmatched
 * one empty), then each `keep` piece of the query whose value is a [EmbedProvidersData.KEEP_VALUE], then a provider's
 * start time (`start=<seconds>`, more than 0). The phones never load the embed URL: the card opens the URL as written in
 * Custom Tabs ([openInAppBrowser]); [EmbedMatch.src] is for the tests, the same cases as the desktop's and iOS's.
 */
object EmbedProviders {
    /** Every rule's pattern compiled once, case-insensitively, in the table's order. */
    private val rules: List<Triple<EmbedProviderData, EmbedRuleData, Regex>> by lazy {
        EmbedProvidersData.PROVIDERS.flatMap { provider -> provider.rules.map { Triple(provider, it, Regex(it.pattern, RegexOption.IGNORE_CASE)) } }
    }
    private val keepValue by lazy { Regex(EmbedProvidersData.KEEP_VALUE) }
    private val time by lazy { Regex(EmbedProvidersData.TIME) }
    private val slot = Regex("""\{(\d)\}""")

    /** The provider `id` of the table, else null. */
    fun provider(id: String): EmbedProviderData? = EmbedProvidersData.PROVIDERS.firstOrNull { it.id == id }

    /** The provider [url] embeds as and its embed URL; null for any other URL (a plain bookmark card). */
    fun match(url: String): EmbedMatch? = try {
        matchRules(url)
    } catch (_: StackOverflowError) {
        null // java.util.regex recurses on some patterns; a URL it cannot read stays a plain bookmark
    }

    private fun matchRules(url: String): EmbedMatch? {
        for ((provider, rule, pattern) in rules) {
            val found = pattern.find(url) ?: continue
            var out = slot.replace(rule.embed) { slotMatch ->
                val group = slotMatch.groupValues[1].toInt()
                (if (group < found.groups.size) found.groups[group]?.value else null).orEmpty()
            }
            val pieces = queryPieces(url)
            fun add(name: String, value: String) {
                out += (if ('?' in out) "&" else "?") + "$name=$value"
            }
            for (name in rule.keep) {
                pieces.firstOrNull { (n, v) -> n == name && keepValue.containsMatchIn(v) }?.let { add(name, it.second) }
            }
            val start = pieces.firstNotNullOfOrNull { (n, v) -> seconds(v).takeIf { n in provider.start && it > 0 } } ?: 0
            if (start > 0) add("start", start.toString())
            return EmbedMatch(provider, out)
        }
        return null
    }

    /** The URL's query (cut at its first `#`, after the first `?` of the rest) as its `name=value` pieces, in order. */
    internal fun queryPieces(url: String): List<Pair<String, String>> {
        val rest = url.substringBefore('#')
        if ('?' !in rest) return emptyList()
        return rest.substringAfter('?').split('&').mapNotNull { piece ->
            val at = piece.indexOf('=')
            if (at < 0) null else piece.substring(0, at) to piece.substring(at + 1)
        }
    }

    /** A start time as written (`90`, `90s`, `1m30s`, `1h2m3s`) in seconds; 0 for anything else. */
    internal fun seconds(value: String): Long {
        if (value.isEmpty()) return 0
        val m = time.matchEntire(value) ?: return 0
        fun part(index: Int) = m.groups[index]?.value?.toLong() ?: 0L
        return part(1) * 3600 + part(2) * 60 + part(3)
    }

    /** The provider's name in the UI language ("ja", "en", "zh-Hans"; Japanese when the table has none for it). */
    fun name(provider: EmbedProviderData, language: String = L10n.language): String =
        provider.name[language] ?: provider.name[L10n.DEFAULT] ?: provider.id
}
