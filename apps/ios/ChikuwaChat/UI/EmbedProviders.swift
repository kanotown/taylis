import Foundation

/// M223 (docs/WIKI.md §34.3-5, apps/shared/embed-providers.json): which outside player or viewer a bookmark of a canvas
/// or Docs page is — its provider and the URL the provider's player loads — over the generated table
/// (EmbedProvidersData, `python3 apps/shared/gen_embed_providers.py`), by the rule the JSON's `_comment` states (the
/// same few lines on the desktop and Android, the same `cases`). The phones never load the player: the reader's card
/// opens the URL as written in the in-app browser (CanvasEmbedCard); `src` is the desktop's iframe URL, kept so the
/// shared cases check the whole rule.
enum EmbedProviders {
    private struct Rule {
        let regex: NSRegularExpression
        let data: EmbedRuleData
    }

    /// Every provider's rules, compiled once: case-insensitive, the captures as written.
    private static let compiled: [(provider: EmbedProviderData, rules: [Rule])] = EmbedProvidersData.providers.map { provider in
        (provider, provider.rules.map { Rule(regex: try! NSRegularExpression(pattern: $0.pattern, options: [.caseInsensitive]), data: $0) })
    }
    private static let keepValue = try! NSRegularExpression(pattern: EmbedProvidersData.keepValue)
    private static let time = try! NSRegularExpression(pattern: EmbedProvidersData.time)
    private static let placeholder = try! NSRegularExpression(pattern: #"\{([0-9])\}"#)

    /// The provider of `url` (as written in the body) and its player's URL; nil for any other URL (a plain bookmark).
    /// Providers in order, each one's rules in order: the first rule whose pattern matches the whole URL wins. Its
    /// `embed` with {1}, {2}, … its captures (an unmatched one empty), then each `keep` name's first query piece with a
    /// good value, then (a provider with `start`) the first time of more than 0 seconds as `start=<seconds>`.
    static func match(_ url: String) -> (provider: EmbedProviderData, src: String)? {
        let ns = url as NSString
        for (provider, rules) in compiled {
            for rule in rules {
                guard let found = rule.regex.firstMatch(in: url, options: [.anchored], range: NSRange(location: 0, length: ns.length)) else { continue }
                var src = fill(rule.data.embed, with: found, in: ns)
                func add(_ name: String, _ value: String) { src += (src.contains("?") ? "&" : "?") + name + "=" + value }
                let pieces = queryPieces(url)
                for name in rule.data.keep {
                    if let piece = pieces.first(where: { $0.name == name && whole(keepValue, $0.value) }) { add(name, piece.value) }
                }
                if let start = pieces.lazy.filter({ provider.start.contains($0.name) }).map({ seconds($0.value) }).first(where: { $0 > 0 }) {
                    add("start", String(start))
                }
                return (provider, src)
            }
        }
        return nil
    }

    /// The provider of this id (a bookmark's `embed`).
    static func provider(_ id: String) -> EmbedProviderData? { EmbedProvidersData.providers.first { $0.id == id } }

    /// The provider's name in the UI language (自分 → 表示 → 言語), English for one the table lacks.
    static func name(_ provider: EmbedProviderData, language: AppLanguage = UILanguage.shared.effective) -> String {
        provider.name[language.rawValue] ?? provider.name["en"] ?? provider.id
    }

    /// The SF Symbol the card draws for the provider's kind of picture (`icon`).
    static func symbol(_ icon: String) -> String {
        switch icon {
        case "video": "play.rectangle"
        case "map": "map"
        case "document": "doc.text"
        case "slides": "rectangle.on.rectangle"
        case "sheet": "tablecells"
        case "design": "pencil.and.ruler"
        default: "globe"
        }
    }

    /// The pieces `name=value` of the URL's query: the URL cut at its first `#`, what follows the first `?` of the rest,
    /// split on `&`, each piece at its first `=` (a piece without one is left out). By UTF-16 units, as the JSON's rule
    /// reads characters (a `#` before a combining mark is still the cut).
    static func queryPieces(_ url: String) -> [(name: String, value: String)] {
        var rest = url as NSString
        let hash = rest.range(of: "#", options: .literal)
        if hash.location != NSNotFound { rest = rest.substring(to: hash.location) as NSString }
        let question = rest.range(of: "?", options: .literal)
        guard question.location != NSNotFound else { return [] }
        let query = rest.substring(from: question.location + 1) as NSString
        return query.components(separatedBy: "&").compactMap { piece in
            let text = piece as NSString
            let equals = text.range(of: "=", options: .literal)
            guard equals.location != NSNotFound else { return nil }
            return (text.substring(to: equals.location), text.substring(from: equals.location + 1))
        }
    }

    /// A time of the query (`time`: 90, 90s, 1m30s, 1h2m3s) in seconds; 0 for anything else (and for an empty value).
    static func seconds(_ value: String) -> Int {
        let ns = value as NSString
        guard ns.length > 0, let found = time.firstMatch(in: value, options: [.anchored], range: NSRange(location: 0, length: ns.length)),
              found.range.length == ns.length else { return 0 }
        func part(_ index: Int) -> Int {
            let range = found.range(at: index)
            return range.location == NSNotFound ? 0 : Int(ns.substring(with: range)) ?? 0
        }
        return part(1) * 3600 + part(2) * 60 + part(3)
    }

    /// Whether `regex` matches all of `value` (matched as written, case-sensitively).
    private static func whole(_ regex: NSRegularExpression, _ value: String) -> Bool {
        let length = (value as NSString).length
        guard let found = regex.firstMatch(in: value, options: [.anchored], range: NSRange(location: 0, length: length)) else { return false }
        return found.range.length == length
    }

    /// `template` with {n} the match's group n as written in `url` (empty when that group did not take part).
    private static func fill(_ template: String, with found: NSTextCheckingResult, in url: NSString) -> String {
        let text = template as NSString
        var out = ""
        var last = 0
        for slot in placeholder.matches(in: template, range: NSRange(location: 0, length: text.length)) {
            out += text.substring(with: NSRange(location: last, length: slot.range.location - last))
            let index = Int(text.substring(with: slot.range(at: 1))) ?? 0
            if index < found.numberOfRanges, found.range(at: index).location != NSNotFound {
                out += url.substring(with: found.range(at: index))
            }
            last = slot.range.location + slot.range.length
        }
        return out + text.substring(from: last)
    }
}
