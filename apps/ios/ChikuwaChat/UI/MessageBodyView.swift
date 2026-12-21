import SwiftUI

/// Message body format (DATA_MODEL.md "本文の形式"): plain text plus a light markdown subset shared with the other clients.
enum BodyToken: Equatable {
    case text(String)
    case bold(String)
    case italic(String)
    case strike(String)
    case code(String)
    case codeBlock(String, lang: String? = nil)
    case link(String, label: String? = nil)
    case mention(String)
    case mentionGroup(String)
    case mentionAll(String)
    /// TeX math (apps/shared/math.json): the formula as written; `display` for `$$…$$` within a line.
    case math(String, display: Bool = false)
    case newline
    /// M156 (apps/shared/inline-format.json `highlight`): `==text==`, one marker colour, in the canvas dialect only
    /// (canvases and Docs pages); its text as written (marks inside stay text, mentions are drawn as mentions).
    /// M230 (`color`): `=={red}text==` is a background colour, a name of `TextColors.names` (nil: the marker).
    case highlight(String, color: String? = nil)
    /// M233 (WIKI.md §34.24, apps/shared/inline-format.json `date_mention`): `<@date:2026-12-04>` /
    /// `<@date:2026-12-04T15:00+09:00>`, a real date (DateMention.parse), in the canvas dialect only; the value as written.
    case date(String)
    /// M230 (WIKI.md §34.26, apps/shared/inline-format.json `color`): `{red}text{/}`, a text colour (a name of
    /// `TextColors.names`) in the canvas dialect only; the text between read again as a line of that dialect (marks,
    /// links, mentions, dates, math and highlights inside, drawn in the colour). Colours never nest.
    indirect case color(String, [BodyToken])
}

/// M230 (apps/shared/inline-format.json `color.palette`): Notion's nine colours of the canvas dialect, as text (on the
/// page's background) and as a background (behind the page's text), each for the light and the dark appearance — the
/// desktop's app.css and Android's TextColors have the same values (InlineFormatFixtureTests compares them with the JSON).
enum TextColors {
    /// The names, lower case, in the menus' order (the callouts' `tone=` names, CalloutTone).
    static let names = ["gray", "brown", "orange", "yellow", "green", "blue", "purple", "pink", "red"]

    /// One colour's values (0xRRGGBB).
    struct Entry: Equatable {
        let textLight: UInt32
        let textDark: UInt32
        let backgroundLight: UInt32
        let backgroundDark: UInt32
    }

    static let palette: [String: Entry] = [
        "gray": Entry(textLight: 0x73726E, textDark: 0x9B9B9B, backgroundLight: 0xEEEEEC, backgroundDark: 0x2F2F2F),
        "brown": Entry(textLight: 0x966450, textDark: 0xBA856F, backgroundLight: 0xF3EAE6, backgroundDark: 0x4A3228),
        "orange": Entry(textLight: 0xAA5604, textDark: 0xC77D48, backgroundLight: 0xFBE7D4, backgroundDark: 0x5C3B23),
        "yellow": Entry(textLight: 0x966A08, textDark: 0xCA9849, backgroundLight: 0xFAEFC8, backgroundDark: 0x564328),
        "green": Entry(textLight: 0x3D7B59, textDark: 0x529E72, backgroundLight: 0xE3F0E2, backgroundDark: 0x243D30),
        "blue": Entry(textLight: 0x2E75A0, textDark: 0x379AD3, backgroundLight: 0xDDEDF6, backgroundDark: 0x143A4E),
        "purple": Entry(textLight: 0x8659A9, textDark: 0xA673D9, backgroundLight: 0xEEE6F6, backgroundDark: 0x3C2D49),
        "pink": Entry(textLight: 0xB24280, textDark: 0xD15796, backgroundLight: 0xF8E4EE, backgroundDark: 0x4E2C3C),
        "red": Entry(textLight: 0xC23E39, textDark: 0xE2605D, backgroundLight: 0xFBE1E0, backgroundDark: 0x522E2A),
    ]

    /// A name's text colour, light and dark in one (nil: not a name).
    static func text(_ name: String) -> Color? { colors[name]?.text }
    /// A name's background colour, light and dark in one (nil: not a name).
    static func background(_ name: String) -> Color? { colors[name]?.background }

    private static let colors: [String: (text: Color, background: Color)] = palette.mapValues { entry in
        (dynamic(light: entry.textLight, dark: entry.textDark), dynamic(light: entry.backgroundLight, dark: entry.backgroundDark))
    }

    /// The UIColor of 0xRRGGBB.
    static func uiColor(_ hex: UInt32) -> UIColor {
        UIColor(red: CGFloat((hex >> 16) & 0xff) / 255, green: CGFloat((hex >> 8) & 0xff) / 255, blue: CGFloat(hex & 0xff) / 255, alpha: 1)
    }

    private static func dynamic(light: UInt32, dark: UInt32) -> Color {
        let lightColor = uiColor(light), darkColor = uiColor(dark)
        return Color(uiColor: UIColor { $0.userInterfaceStyle == .dark ? darkColor : lightColor })
    }
}

/// One list item (apps/shared/lists.json): its level (0–2), its kind, its number (0 for a bullet) and the marker drawn.
struct BodyListItem: Equatable {
    let level: Int
    var ordered: Bool = false
    var number: Int = 0
    var marker: String = "•"
    let tokens: [BodyToken]
}

/// A task of the canvas dialect (CANVAS.md §4.2); `line` is its line in the body (0-based), which a tick changes.
struct BodyTaskItem: Equatable {
    let level: Int
    let done: Bool
    let tokens: [BodyToken]
    let line: Int
}

enum BodyBlock: Equatable {
    case heading(Int, [BodyToken])
    case paragraph([[BodyToken]])
    /// Quoted lines (">" and one space stripped) as paragraphs and lists (apps/shared/lists.json `quoted`).
    case quote([BodyBlock])
    case list(ordered: Bool, start: Int, items: [BodyListItem])
    case codeBlock(String, lang: String?)
    /// Display math: `$$…$$` on a line (or lines) of its own (apps/shared/math.json).
    case math(String)
    /// M15g: a GFM table; rows have exactly as many cells as the header.
    case table(align: [BodyTableAlign], header: [[BodyToken]], rows: [[[BodyToken]]])
    // The canvas dialect (CANVAS.md §4.2, `canvas: true`; messages keep these as text).
    case task([BodyTaskItem])
    /// `![alt](attachment:<uuid>)` on a line of its own: an image of the canvas (other image URLs stay text). M156: a
    /// fragment after the id (`#w=60&align=center`) gives its width (10–100 % of the text column) and alignment; the
    /// alt text is its caption.
    case image(alt: String, attachmentId: String, line: Int, width: Int? = nil, align: BodyImageAlign? = nil)
    /// `---` between blank lines.
    case rule
    // M149 (WIKI.md §22.5, apps/shared/canvas_markdown.json `containers`): the containers and the embedded database.
    /// `::: callout [icon]` … `:::`: its blocks (each with its line in the whole body) in a tinted box.
    case callout(icon: String?, tone: CalloutTone, blocks: [BodyLinedBlock])
    /// `::: toggle [title]` … `:::`: a title that opens and closes its blocks (the state is the device's). M156:
    /// `heading` 1–3 for a toggle heading (`::: toggle ## 見出し`), nil for a plain toggle.
    case toggle(title: [BodyToken], heading: Int? = nil, blocks: [BodyLinedBlock])
    /// `![label](page:<uuid>#view=<id>)` on a line of its own: a database (its view, nil: the first one); the id lower case.
    case embed(label: String, pageId: String, viewId: String?, line: Int)
    // M156 (WIKI.md §32, apps/shared/canvas_markdown.json `m156`).
    /// A bare URL alone in its paragraph (blank lines or the paragraph's ends around it): a bookmark card. M223
    /// (`m223`): `embed`, the provider's id when apps/shared/embed-providers.json matches the URL (EmbedProviders), else
    /// nil.
    case bookmark(url: String, line: Int, embed: String? = nil)
    /// `[[toc]]` on a line of its own: the page's headings (`CanvasText.outline`).
    case toc(line: Int)
    /// M223 (WIKI.md §34.3-4, `m223`): a line that is only `[name](attachment:<uuid>)`: a file of the page drawn by its
    /// type (CanvasFileView); the label as written, the id lower case. Elsewhere (a list, a quote, a heading, a table,
    /// with anything else on its line) it stays the inline link (the 📎 chip).
    case file(name: String, attachmentId: String, line: Int)
}

/// M156: an image's alignment (`#align=`); left when not written.
enum BodyImageAlign: String, Equatable {
    case left, center, right
}

/// A block with the line it starts on in the whole body (0-based): a container's blocks keep their lines (tasks tick
/// them, headings are the outline's anchors).
struct BodyLinedBlock: Equatable {
    let block: BodyBlock
    let line: Int
}

/// M149: a callout's tint, from its icon (apps/shared/canvas_markdown.json `containers.tones`): the icon without U+FE0F
/// looked up; anything else, a custom `:name:` and no icon are gray. M156: Notion's nine colours (`m156.tones`, in the
/// desktop menu's order), written `tone=<name>` after the icon.
enum CalloutTone: String, Equatable, CaseIterable {
    case gray, brown, orange, yellow, green, blue, purple, pink, red

    static let icons: [CalloutTone: [String]] = [
        .yellow: ["💡", "⚠", "⭐", "🔔", "✨"],
        .red: ["❗", "‼", "🚨", "❌", "⛔", "🚫", "🔥"],
        .green: ["✅", "✔", "🌱", "👍", "🎉", "⭕"],
        .blue: ["ℹ", "📝", "💬", "📌", "❓", "🔍", "📘"],
    ]

    private static let byIcon: [String: CalloutTone] = {
        var out: [String: CalloutTone] = [:]
        for (tone, list) in icons { for icon in list { out[icon] = tone } }
        return out
    }()

    static func of(_ icon: String?) -> CalloutTone {
        guard let icon else { return .gray }
        var scalars = String.UnicodeScalarView()
        scalars.append(contentsOf: icon.unicodeScalars.filter { $0 != "\u{FE0F}" })
        return byIcon[String(scalars)] ?? .gray
    }

    private static let toneWord = try! NSRegularExpression(pattern: #"(?:^|[ \t]+)tone=([a-z]+)$"#)

    /// M156: a callout opener's rest as its icon and colour: a last word `tone=<name>` is taken off (a name not in the
    /// palette is ignored: the icon decides); upper case or a word after it stays part of the icon.
    static func parts(_ rest: String) -> (icon: String?, color: CalloutTone?) {
        let trimmed = rest.trimmingCharacters(in: .whitespaces)
        let ns = trimmed as NSString
        guard let match = toneWord.firstMatch(in: trimmed, range: NSRange(location: 0, length: ns.length)) else {
            return (trimmed.isEmpty ? nil : trimmed, nil)
        }
        let icon = ns.substring(to: match.range.location).trimmingCharacters(in: .whitespaces)
        return (icon.isEmpty ? nil : icon, CalloutTone(rawValue: ns.substring(with: match.range(at: 1))))
    }
}

/// M15g: a column's alignment from its separator cell (":--" left, ":-:" center, "--:" right).
enum BodyTableAlign: Equatable {
    case none, left, center, right
}

enum BodyTokenizer {
    // M107 (apps/shared/inline-format.json): `_` emphasis follows CommonMark's word rule: the opening `_` is not preceded and
    // the closing one not followed by a letter, digit or `_`, so snake_case and e-mail addresses stay as they are.
    // `\_` `\*` `\~` `\`` are the literal character (also inside emphasis). E-mail addresses (and the shrug, which keeps its
    // backslash) are text tokens of their own, so emphasis and escapes are never read inside them.
    // Linear time (2026-11-16, the `timing` list): inside `_\u2026_` an `_` counts only after a letter or digit (snake_case);
    // one after anything else could open emphasis itself, so the search for the closer stops there. Before, every `_`
    // searched to the end of the line: a body of `_a ` repeated took seconds to draw.
    private static let inline = #"(\*\*((?:\\.|[^*\n\\])+?)\*\*)|(``(?!`)(?:[^`\n]|`(?!`))+?``(?!`)|`([^`\n]+)`)|(\*((?:\\.|[^*\n\\])+)\*)|((?<![\p{L}\p{N}_])_(?![\s\u3000_])((?:\\.|[^\n\\_]|(?<=[\p{L}\p{N}])_)*?(?:\\.|[^\s\u3000_\\]))_(?![\p{L}\p{N}_]))|(~~((?:\\.|[^~\n\\])+)~~)|(\[([^\[\]\n]+)\]\((https?://[^\s)]+|(?:page|attachment):[0-9a-fA-F-]{36})\))|(<@group:([0-9a-f-]{36})>)|(<@([0-9a-f-]{36})>)|(<!(channel|here)>)|(https?://[^\s<>\u3000-\u303F\uFF00-\uFFEF]+)|(\\([_*~`$]))|([A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63}){1,8}|¯\\_\(ツ\)_/¯)|(\$\$((?:\\.|[^$\n\\])+?)\$\$)|(\$(?![\s$])((?:\\.|[^$\n\\])*?(?:\\.|[^\s$\\]))\$(?![0-9A-Za-z]))"#
    private static let escaped = try! NSRegularExpression(pattern: #"\\([_*~`$])"#)
    /// M156 (apps/shared/inline-format.json `highlight`): the canvas dialect also reads `==text==` (groups 28–29, after
    /// every other construct, so the leftmost one wins as everywhere) and `\=` as a literal `=`. Messages keep both as text.
    /// M233 (`date_mention`): and a date mention `<@date:…>` (groups 30–31, the last alternative: only `<@group:`, `<@id>`
    /// and `<!…>` also start with `<`, and none of them reads it); a value that is not a real date stays text.
    /// M230 (`color`): and a text colour `{red}text{/}` (groups 32–34, the last alternative: only it starts with `{`), and
    /// `\{` before a name and `}` or before `/}` as a literal `{` (the escape's group 22 then holds the `{`). The text
    /// between is read for anything but an opener, so the search for its closer stops at an opener (linear time; colours
    /// never nest).
    private static let colorNames = TextColors.names.joined(separator: "|")
    private static let colorEscape = #"\{(?=(?:"# + colorNames + #"|/)\})"#
    private static let inlineCanvas = inline.replacingOccurrences(of: #"(\\([_*~`$]))"#, with: #"(\\([_*~`$=]|"# + colorEscape + "))")
        + #"|(==(?![\s=])((?:\\.|[^=\n\\])*?(?:\\.|[^\s=\\]))==)"#
        + "|(<@date:(" + DateMention.valuePattern + ")>)"
        + #"|(\{("# + colorNames + #")\}(?!\{/\})([^\\\n{]*(?:(?:\\.|\{(?!(?:"# + colorNames + #"|/)\}))[^\\\n{]*)*)\{/\})"#
    private static let escapedCanvas = try! NSRegularExpression(pattern: #"\\([_*~`$=]|"# + colorEscape + ")")
    /// M230: a highlight's text (as written) that starts with a name and then something that is not white space: that
    /// background colour behind the rest.
    private static let backgroundName = try! NSRegularExpression(pattern: #"^\{("# + colorNames + #")\}(?=\S)"#)
    /// The mention tokens, as the inline pattern reads them (groups 14–19 there).
    private static let mentionTokens = try! NSRegularExpression(pattern: #"<@group:([0-9a-f-]{36})>|<@([0-9a-f-]{36})>|<!(channel|here)>"#)

    /// M188 (apps/shared/inline-format.json `emphasis_mentions`): the text of a bold, italic or strike token as text and
    /// mention pieces. Emphasis holds text; a mention inside it is still drawn as the mention (it showed as `<@…>`).
    static func emphasisPieces(_ text: String) -> [BodyToken] {
        let ns = text as NSString
        var pieces: [BodyToken] = []
        var last = 0
        for match in mentionTokens.matches(in: text, range: NSRange(location: 0, length: ns.length)) {
            if match.range.location > last {
                pieces.append(.text(ns.substring(with: NSRange(location: last, length: match.range.location - last))))
            }
            if match.range(at: 1).location != NSNotFound {
                pieces.append(.mentionGroup(ns.substring(with: match.range(at: 1))))
            } else if match.range(at: 2).location != NSNotFound {
                pieces.append(.mention(ns.substring(with: match.range(at: 2))))
            } else {
                pieces.append(.mentionAll(ns.substring(with: match.range(at: 3))))
            }
            last = match.range.location + match.range.length
        }
        if last < ns.length || pieces.isEmpty { pieces.append(.text(ns.substring(from: last))) }
        return pieces
    }

    /// TeX math (apps/shared/math.json, markdown.ts MATH_MAX_LENGTH): inline `$…$` as Pandoc reads it (the opening `$`
    /// before a non-space, the closing one after a non-space and not before a digit or an ASCII letter), `$$…$$` within a
    /// line, and display blocks (`mathBlock`). A formula longer than this stays text.
    static let mathMaxLength = 2000
    private static let inlinePattern = try! NSRegularExpression(pattern: inline)
    private static let inlineCanvasPattern = try! NSRegularExpression(pattern: inlineCanvas)
    private static let fullPattern = try! NSRegularExpression(pattern: #"(```([\s\S]*?)```)|"# + inline + #"|(\n)"#)
    private static let fenceOpen = try! NSRegularExpression(pattern: #"^```([A-Za-z0-9_+#.-]{0,20})\s*$"#)
    private static let fenceClose = try! NSRegularExpression(pattern: #"^```\s*$"#)
    private static let bullet = try! NSRegularExpression(pattern: #"^(\s*)[-*•]\s+(.*)$"#)
    private static let numbered = try! NSRegularExpression(pattern: #"^(\s*)(\d{1,3})\.\s+(.*)$"#)
    private static let quote = try! NSRegularExpression(pattern: #"^>\s?(.*)$"#)
    private static let heading = try! NSRegularExpression(pattern: #"^(#{1,4})\s+(\S.*)$"#)
    private static let tableSeparator = try! NSRegularExpression(pattern: #"^[ \t]*\|?[ \t]*:?-+:?[ \t]*(?:\|[ \t]*:?-+:?[ \t]*)*\|?[ \t]*$"#)
    // The canvas dialect (CANVAS.md §4.2), as markdown.ts: tasks as the server counts them, images of the canvas, rules.
    // M156: a fragment after the id (`#w=60&align=center`); an upper-case id too (the desktop's `/i`, M44). Before, the
    // `)` had to follow the id, so an image with a fragment was a line of text.
    private static let imageLine = try! NSRegularExpression(pattern: #"^!\[([^\]\n]*)\]\(attachment:([0-9a-f-]{36})(#[^)\s]*)?\)\s*$"#,
                                                            options: [.caseInsensitive])
    /// M156: `[[toc]]` on a line of its own (lower case, nothing before it, spaces or tabs after it).
    private static let tocLine = try! NSRegularExpression(pattern: #"^\[\[toc\]\][ \t]*$"#)
    /// M223 (`m223`): a link to a file of the page alone on its line (nothing before the `[`, spaces and tabs after the
    /// `)`; a label, no `#` after the id).
    private static let fileLine = try! NSRegularExpression(pattern: #"^\[([^\[\]\n]+)\]\(attachment:([0-9a-fA-F-]{36})\)[ \t]*$"#)
    /// M156: a toggle's title that is a heading (`## 見出し`).
    private static let toggleHeading = try! NSRegularExpression(pattern: #"^(#{1,3})[ \t]+(\S.*)$"#)
    private static let ruleLine = try! NSRegularExpression(pattern: #"^-{3,}\s*$"#)
    // M149 (apps/shared/canvas_markdown.json `containers`): callouts and toggles (two deep at most), embedded databases.
    private static let containerOpen = try! NSRegularExpression(pattern: #"^:::[ \t]*(callout|toggle)(?:[ \t]+(.*?))?[ \t]*$"#)
    private static let containerClose = try! NSRegularExpression(pattern: #"^:::[ \t]*$"#)
    private static let embedLine = try! NSRegularExpression(
        pattern: #"^!\[([^\]\n]*)\]\(page:([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})(?:#view=([A-Za-z0-9_-]{1,40}))?\)\s*$"#)
    /// Containers nest this deep at most (a toggle in a callout); inside the deepest an opener and its close are text.
    static let containerDepth = 2

    /// M15g: the cells of a table row; "\|" is a literal pipe, outer pipes are optional.
    static func splitTableRow(_ line: String) -> [String] {
        var text = line.trimmingCharacters(in: .whitespaces)
        if text.hasPrefix("|") { text.removeFirst() }
        if text.hasSuffix("|") && !text.hasSuffix("\\|") { text.removeLast() }
        var cells: [String] = []
        var current = ""
        let chars = Array(text)
        var index = 0
        while index < chars.count {
            let ch = chars[index]
            if ch == "\\", index + 1 < chars.count, chars[index + 1] == "|" {
                current.append("|")
                index += 2
                continue
            }
            if ch == "|" {
                cells.append(current.trimmingCharacters(in: .whitespaces))
                current = ""
            } else {
                current.append(ch)
            }
            index += 1
        }
        cells.append(current.trimmingCharacters(in: .whitespaces))
        return cells
    }

    private static func tableAlign(_ cell: String) -> BodyTableAlign {
        let left = cell.hasPrefix(":"), right = cell.hasSuffix(":")
        return left && right ? .center : right ? .right : left ? .left : .none
    }

    /// Whole-body tokens (inline markup, fenced code and newlines); kept for the search highlighter and tests.
    static func tokenize(_ body: String) -> [BodyToken] { scan(body, pattern: fullPattern, withBlocks: true) }

    /// Inline tokens of a single line. `canvas`: the canvas dialect (M156: `==highlight==` and `\=`; M233 date mentions;
    /// M230 `{red}text{/}`, `=={red}text==` and `\{`).
    static func tokenizeInline(_ line: String, canvas: Bool = false) -> [BodyToken] {
        scan(line, pattern: canvas ? inlineCanvasPattern : inlinePattern, withBlocks: false, canvas: canvas)
    }

    private static func scan(_ body: String, pattern: NSRegularExpression, withBlocks: Bool, canvas: Bool = false) -> [BodyToken] {
        var tokens: [BodyToken] = []
        let ns = body as NSString
        var last = 0
        func text(_ value: String) {
            guard !value.isEmpty else { return }
            if case .text(let previous)? = tokens.last { tokens[tokens.count - 1] = .text(previous + value) } else { tokens.append(.text(value)) }
        }
        let escapes = canvas ? escapedCanvas : escaped
        func unescape(_ value: String) -> String {
            escapes.stringByReplacingMatches(in: value, range: NSRange(location: 0, length: (value as NSString).length), withTemplate: "$1")
        }
        // One match at a time from where the last token ended (transparent bounds: the lookbehinds still see the text
        // before), since a bare URL may end before its match does and the rest is read again (bareUrl).
        while last < ns.length, let match = pattern.firstMatch(in: body, options: [.withTransparentBounds, .withoutAnchoringBounds],
                                                               range: NSRange(location: last, length: ns.length - last)) {
            text(ns.substring(with: NSRange(location: last, length: match.range.location - last)))
            func group(_ index: Int) -> String? {
                let shifted = withBlocks ? index + 2 : index
                let range = match.range(at: shifted)
                return range.location == NSNotFound ? nil : ns.substring(with: range)
            }
            func raw(_ index: Int) -> String? {
                let range = match.range(at: index)
                return range.location == NSNotFound ? nil : ns.substring(with: range)
            }
            if withBlocks, raw(1) != nil {
                let (text, lang) = splitFence(raw(2) ?? "")
                tokens.append(.codeBlock(text, lang: lang))
            } else if group(1) != nil { tokens.append(.bold(unescape(group(2) ?? ""))) }
            else if let whole = group(3) { tokens.append(.code(codeSpan(whole, single: group(4)))) }
            else if group(5) != nil { tokens.append(.bold(unescape(group(6) ?? ""))) }
            else if group(7) != nil { tokens.append(.italic(unescape(group(8) ?? ""))) }
            else if group(9) != nil { tokens.append(.strike(unescape(group(10) ?? ""))) }
            else if group(11) != nil { tokens.append(.link(group(13) ?? "", label: group(12))) }
            else if group(14) != nil { tokens.append(.mentionGroup(group(15) ?? "")) }
            else if group(16) != nil { tokens.append(.mention(group(17) ?? "")) }
            else if group(18) != nil { tokens.append(.mentionAll(group(19) ?? "")) }
            else if let found = group(20) {
                // A bare URL leaves its closing marks to the text, which is read again after it.
                let url = bareUrl(found)
                tokens.append(.link(url))
                let length = (url as NSString).length
                if length < match.range.length {
                    last = match.range.location + length
                    continue
                }
            }
            else if group(21) != nil { text(group(22) ?? "") }
            else if let literal = group(23) { text(literal) }
            else if group(24) != nil || group(26) != nil {
                // TeX math: too long or blank, it stays the text it was.
                let display = group(24) != nil
                let tex = (display ? group(25) : group(27)) ?? ""
                if tex.count > mathMaxLength || tex.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                    text(ns.substring(with: match.range))
                } else {
                    tokens.append(.math(tex, display: display))
                }
            }
            else if canvas, group(28) != nil {
                // M230: `=={red}text==` is the background colour behind `text`; else the marker on the whole text.
                let written = (group(29) ?? "") as NSString
                if let name = backgroundName.firstMatch(in: written as String, range: NSRange(location: 0, length: written.length)) {
                    tokens.append(.highlight(unescape(written.substring(from: name.range.length)), color: written.substring(with: name.range(at: 1))))
                } else {
                    tokens.append(.highlight(unescape(written as String)))
                }
            }
            else if canvas, let whole = group(30) {
                // M233: not a real date (2026-02-30, 24:00, +15:00 …): the text it was.
                if let value = group(31), DateMention.parse(value) != nil { tokens.append(.date(value)) } else { text(whole) }
            }
            else if canvas, group(32) != nil {
                // M230: the text between, read again as a line of the canvas dialect (it holds no opener: no colour).
                tokens.append(.color(group(33) ?? "", tokenizeInline(group(34) ?? "", canvas: true)))
            }
            else { tokens.append(.newline) }
            last = match.range.location + match.range.length
        }
        if last < ns.length { text(ns.substring(from: last)) }
        return tokens
    }

    private static let ownLink = try! NSRegularExpression(
        pattern: #"^(https?://\S*?/(?:m|c|p|e|d|eq)/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})(?![/?#])"#, options: [.caseInsensitive])
    private static let closing: Set<Character> = [".", ",", ":", ";", "!", "?", "'", "\"", "…"]

    /// 2026-11-05 (apps/shared/inline-format.json, markdown.ts bareUrl): what of a bare URL match is the URL. The match
    /// already stops at a space, `<` `>` and the full-width / CJK marks (「」（）、。！？: Japanese puts them right after a
    /// URL); here a link to one of the server's things (`/m/` `/c/` `/p/` `/e/` `/d/` `/eq/` and a UUID) ends with its
    /// UUID unless `/` `?` `#` follows (`…/m/<id>を見て`), and closing punctuation (`.` `,` `)` without its `(` …) goes
    /// back to the text. Before, those stayed in the URL, so a message link was not recognised as one and opened in the
    /// browser (user report 2026-11-05).
    static func bareUrl(_ match: String) -> String {
        let ns = match as NSString
        if let own = ownLink.firstMatch(in: match, range: NSRange(location: 0, length: ns.length)) {
            return ns.substring(with: own.range(at: 1))
        }
        var url = match
        while let last = url.last {
            if closing.contains(last) { url.removeLast() }
            else if last == ")", url.filter({ $0 == ")" }).count > url.filter({ $0 == "(" }).count { url.removeLast() }
            else if last == "]", url.filter({ $0 == "]" }).count > url.filter({ $0 == "[" }).count { url.removeLast() }
            else { break }
        }
        return url
    }

    /// What a reader sees of an inline token as text; mention tokens stay as they are (callers name them first).
    static func inlineText(_ token: BodyToken) -> String {
        switch token {
        case .text(let text), .bold(let text), .italic(let text), .strike(let text), .code(let text), .highlight(let text, _): return text
        case .codeBlock(let text, _): return text
        case .link(let url, let label): return label ?? url
        case .mention(let id): return "<@\(id)>"
        case .mentionGroup(let id): return "<@group:\(id)>"
        case .mentionAll(let target): return "<!\(target)>"
        case .math(let tex, let display): return display ? "$$\(tex)$$" : "$\(tex)$" // the source as written
        case .newline: return "\n"
        case .date(let value): return DateMention.reading(value) ?? "<@date:\(value)>"  // M233: 2026-12-04 (15:00)
        case .color(_, let inner): return inner.map(inlineText).joined()  // M230: its words, without the braces
        }
    }

    /// Display math starting at `lines[index]` (apps/shared/math.json, markdown.ts mathBlockAt): its formula and its last
    /// line. `$$` starts the line (spaces around are ignored) and a later line ends with `$$`, no blank line and no other
    /// `$$` between; one line `$$tex$$` is a block too.
    /// `limit`: the search stops before this line (a container's close; nil: the end of the body).
    static func mathBlock(_ lines: [String], at index: Int, limit: Int? = nil) -> (tex: String, end: Int)? {
        let first = lines[index].trimmingCharacters(in: .whitespaces)
        guard first.hasPrefix("$$") else { return nil }
        func done(_ tex: String, _ end: Int) -> (tex: String, end: Int)? {
            let trimmed = tex.trimmingCharacters(in: .whitespacesAndNewlines)
            return trimmed.isEmpty || trimmed.count > mathMaxLength ? nil : (trimmed, end)
        }
        if first.count >= 4, first.hasSuffix("$$") {
            let tex = String(first.dropFirst(2).dropLast(2))
            return tex.contains("$$") ? nil : done(tex, index)
        }
        let head = String(first.dropFirst(2))
        if head.contains("$$") { return nil }
        var k = index + 1
        while k < min(limit ?? lines.count, lines.count) {
            let trimmed = lines[k].trimmingCharacters(in: .whitespaces)
            if trimmed.isEmpty { return nil } // a blank line ends the search: the $$ was not math
            if trimmed.contains("$$") {
                let tail = String(trimmed.dropLast(2))
                if !trimmed.hasSuffix("$$") || tail.contains("$$") { return nil }
                return done(([head] + lines[(index + 1)..<k] + [tail]).joined(separator: "\n"), k)
            }
            k += 1
        }
        return nil
    }

    private static func splitFence(_ raw: String) -> (String, String?) {
        let lines = raw.split(separator: "\n", omittingEmptySubsequences: false).map(String.init)
        if lines.count > 1, let first = lines.first, !first.isEmpty, first.range(of: #"^[A-Za-z0-9_+#.-]{1,20}$"#, options: .regularExpression) != nil {
            var rest = lines.dropFirst().joined(separator: "\n")
            if rest.hasSuffix("\n") { rest.removeLast() }
            return (straightQuotes(rest), first.lowercased())
        }
        var text = raw
        if text.hasPrefix("\n") { text.removeFirst() }
        if text.hasSuffix("\n") { text.removeLast() }
        return (straightQuotes(text), nil)
    }

    /// The text of an inline code span (apps/shared/inline-format.json, markdown.ts codeSpan): `single` is the text
    /// between single backticks; otherwise `whole` is a ``double`` span, which may hold a backtick and loses one space at
    /// each end when it has one at both ("`` ` ``" is a backtick).
    static func codeSpan(_ whole: String, single: String?) -> String {
        if let single { return straightQuotes(single) }
        var inner = String(whole.dropFirst(2).dropLast(2))
        if inner.count >= 2, inner.hasPrefix(" "), inner.hasSuffix(" "), !inner.trimmingCharacters(in: .whitespaces).isEmpty {
            inner = String(inner.dropFirst().dropLast())
        }
        return straightQuotes(inner)
    }

    /// Code shows the quotes a keyboard curled back straight (2026-10-06): the composer's smart punctuation and the
    /// Japanese keyboards turn ' and " into ‘ ’ “ ”, so `it's` arrived as `it’s`.
    static func straightQuotes(_ text: String) -> String {
        guard text.contains(where: { "‘’“”".contains($0) }) else { return text }
        return String(text.map { $0 == "‘" || $0 == "’" ? "'" : $0 == "“" || $0 == "”" ? "\"" : $0 })
    }

    /// The composer's text before it is sent or saved (2026-10-06): the TextField's smart punctuation (which cannot be
    /// turned off) curls ' and " into ‘ ’ “ ” and turns -- into — (and - into –). Inside code — inline spans and fenced
    /// blocks, found as parseBlocks and the inline pattern find them — those go back to what was typed; the rest of the
    /// text stays as it is. An unclosed backtick or fence is not code, so nothing changes there.
    static func straightenCode(_ body: String) -> String {
        guard body.contains(where: { "‘’“”—–".contains($0) }) else { return body }
        let lines = body.components(separatedBy: "\n")
        var out: [String] = []
        var i = 0
        while i < lines.count {
            if firstMatch(fenceOpen, lines[i]) != nil,
               let close = ((i + 1)..<lines.count).first(where: { firstMatch(fenceClose, lines[$0]) != nil }) {
                out.append(lines[i])
                out += lines[(i + 1)..<close].map(straightPunctuation)
                out.append(lines[close])
                i = close + 1
                continue
            }
            let line = NSMutableString(string: lines[i])
            for match in inlinePattern.matches(in: lines[i], range: NSRange(location: 0, length: line.length)).reversed() {
                let code = match.range(at: 3)
                guard code.location != NSNotFound else { continue }
                line.replaceCharacters(in: code, with: straightPunctuation(line.substring(with: code)))
            }
            out.append(line as String)
            i += 1
        }
        return out.joined(separator: "\n")
    }

    /// ‘ ’ “ ” — – as the keyboard had them before smart punctuation: ' " -- -.
    static func straightPunctuation(_ text: String) -> String {
        var out = ""
        for ch in text {
            switch ch {
            case "‘", "’": out.append("'")
            case "“", "”": out.append("\"")
            case "—": out.append("--")
            case "–": out.append("-")
            default: out.append(ch)
            }
        }
        return out
    }

    /// List lines as list blocks (`from`: the row of its first item): a top-level item of the other kind starts a new
    /// list (as in CommonMark). `canvas`: the items' text in the canvas dialect.
    static func listBlocks(_ rows: [ListLine], canvas: Bool = false) -> [(block: BodyBlock, from: Int)] {
        let items = listItems(rows, canvas: canvas)
        var out: [(block: BodyBlock, from: Int)] = []
        var from = 0
        for k in 1...max(items.count, 1) where !items.isEmpty {
            if k < items.count, !(items[k].level == 0 && items[k].ordered != items[from].ordered) { continue }
            let run = Array(items[from..<k])
            out.append((.list(ordered: run[0].ordered, start: run[0].ordered ? run[0].number : 1, items: run), from))
            from = k
        }
        return out
    }

    /// A quote's lines (its ">" and one space stripped) as paragraphs and lists, read as at the top level: a run of list
    /// lines is a list (nested by indent, numbered, the other kind a new list); any other line, a blank one too, is a
    /// paragraph line (apps/shared/lists.json `quoted`, as markdown.ts quoteBlocks).
    static func quoteBlocks(_ quoted: [String], canvas: Bool = false) -> [BodyBlock] {
        var out: [BodyBlock] = []
        var i = 0
        while i < quoted.count {
            var rows: [ListLine] = []
            while i < quoted.count, let row = listLine(quoted[i]) {
                rows.append(row)
                i += 1
            }
            if !rows.isEmpty {
                out += listBlocks(rows, canvas: canvas).map(\.block)
                continue
            }
            var paragraph: [[BodyToken]] = []
            while i < quoted.count, paragraph.isEmpty || listLine(quoted[i]) == nil {
                paragraph.append(tokenizeInline(quoted[i], canvas: canvas))
                i += 1
            }
            out.append(.paragraph(paragraph))
        }
        return out
    }

    /// A list line: its indent (a tab is 4 columns), its kind, the number written ("3." → 3) and its text.
    struct ListLine {
        let indent: Int
        let ordered: Bool
        let written: Int
        let text: String
    }

    static func listLine(_ line: String) -> ListLine? {
        func width(_ indent: String) -> Int { indent.replacingOccurrences(of: "\t", with: "    ").count }
        if let m = firstMatch(numbered, line) {
            return ListLine(indent: width(group(m, 1, in: line)), ordered: true, written: Int(group(m, 2, in: line)) ?? 1, text: group(m, 3, in: line))
        }
        if let m = firstMatch(bullet, line) {
            return ListLine(indent: width(group(m, 1, in: line)), ordered: false, written: 0, text: group(m, 2, in: line))
        }
        return nil
    }

    static let listLevels = 3

    /// Levels, numbers and markers of consecutive list lines (apps/shared/lists.json, as markdown.ts listItems): an item
    /// indented 2 or more columns past the one before nests one level deeper (2–4 spaces or a tab, three levels at most);
    /// a smaller indent goes back to the level it matches. Each run of items of one kind at one level under one parent
    /// is a list of its own: it starts at the number its first item is written with and counts on by one; a nested
    /// list starts again under every parent item. Numbers are 1. / a. / i. by level, bullets • / ◦ / ▪.
    static func listItems(_ rows: [ListLine], canvas: Bool = false) -> [BodyListItem] {
        var indents: [Int] = []
        var counters: [(ordered: Bool, next: Int)?] = []
        return rows.map { row in
            if indents.isEmpty {
                indents.append(row.indent)
            } else {
                while indents.count > 1, row.indent < indents[indents.count - 1] { indents.removeLast() }
                if row.indent >= indents[indents.count - 1] + 2, indents.count < listLevels { indents.append(row.indent) }
            }
            let level = indents.count - 1
            if counters.count > level + 1 { counters.removeLast(counters.count - level - 1) } // deeper lists end here
            while counters.count < level + 1 { counters.append(nil) }
            let number: Int
            if !row.ordered { number = 0 } else if let counter = counters[level], counter.ordered { number = counter.next } else { number = row.written }
            counters[level] = (row.ordered, number + 1)
            return BodyListItem(level: level, ordered: row.ordered, number: number, marker: listMarker(ordered: row.ordered, level: level, number: number),
                                tokens: tokenizeInline(row.text, canvas: canvas))
        }
    }

    /// "1." / "a." / "i." by level (a number below 1 stays decimal), "•" / "◦" / "▪" for bullets.
    static func listMarker(ordered: Bool, level: Int, number: Int) -> String {
        if !ordered { return ["•", "◦", "▪"][min(level, 2)] }
        if level == 1, number >= 1 {
            var out = ""
            var k = number
            while k > 0 {
                out = String(UnicodeScalar(UInt8(97 + (k - 1) % 26))) + out
                k = (k - 1) / 26
            }
            return out + "."
        }
        if level >= 2, number >= 1, number < 4000 {
            let table: [(Int, String)] = [(1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"), (50, "l"), (40, "xl"), (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i")]
            var out = ""
            var k = number
            for (value, letters) in table { while k >= value { out += letters; k -= value } }
            return out + "."
        }
        return "\(number)."
    }

    private static func firstMatch(_ regex: NSRegularExpression, _ line: String) -> NSTextCheckingResult? {
        regex.firstMatch(in: line, range: NSRange(location: 0, length: (line as NSString).length))
    }

    private static func group(_ match: NSTextCheckingResult, _ index: Int, in line: String) -> String {
        let range = match.range(at: index)
        return range.location == NSNotFound ? "" : (line as NSString).substring(with: range)
    }

    /// Block structure for rendering: paragraphs, quotes, lists and fenced code, in order. `canvas`: the canvas dialect
    /// (tasks, images, rules, callouts, toggles and embedded databases; apps/shared/canvas_markdown.json).
    static func parseBlocks(_ body: String, canvas: Bool = false) -> [BodyBlock] {
        parseLinedBlocks(body, canvas: canvas).map(\.block)
    }

    /// A message body's blocks, parsed once per text (2026-11-16): a row's body is evaluated again on every change around
    /// it (and an animated custom emoji's body 25 times a second), and each evaluation parsed and tokenized the body anew.
    static func cachedBlocks(_ body: String) -> [BodyBlock] {
        let key = body as NSString
        if let hit = blockCache.object(forKey: key) { return hit.blocks }
        let blocks = parseBlocks(body)
        blockCache.setObject(ParsedBody(blocks), forKey: key, cost: key.length)
        return blocks
    }

    private final class ParsedBody {
        let blocks: [BodyBlock]
        init(_ blocks: [BodyBlock]) { self.blocks = blocks }
    }

    /// The bodies on screen and around (NSCache is safe from any thread; it lets go under memory pressure).
    private static let blockCache: NSCache<NSString, ParsedBody> = {
        let cache = NSCache<NSString, ParsedBody>()
        cache.countLimit = 600
        cache.totalCostLimit = 4_000_000 // UTF-16 units of the bodies
        return cache
    }()

    /// The blocks with the line each starts on (0-based): a canvas's outline and section editing find its headings.
    static func parseLinedBlocks(_ body: String, canvas: Bool = false) -> [(block: BodyBlock, line: Int)] {
        let split = body.replacingOccurrences(of: "\r\n", with: "\n").replacingOccurrences(of: "\r", with: "\n").components(separatedBy: "\n")
        // M83 (CANVAS.md §22): a canvas's task markers are never shown; the lines stay where they are (a tick still
        // changes its line of the stored body, the marker with it).
        let lines = canvas ? split.map(CanvasMarkers.strip) : split
        return linedBlocks(lines, from: 0, to: lines.count, canvas: canvas, depth: 0)
    }

    /// The blocks of `lines[from..<to]`, read as a body of their own (a container's inside is read as the top level) with
    /// the lines of the whole body; `depth`: the containers around them.
    private static func linedBlocks(_ lines: [String], from lo: Int, to hi: Int, canvas: Bool, depth: Int) -> [(block: BodyBlock, line: Int)] {
        func blank(_ index: Int) -> Bool { index < 0 || index >= hi || lines[index].trimmingCharacters(in: .whitespaces).isEmpty }
        func isTask(_ index: Int) -> Bool { canvas && index < hi && firstMatch(CanvasText.taskLine, lines[index]) != nil }
        func isImage(_ index: Int) -> Bool { canvas && firstMatch(imageLine, lines[index]) != nil }
        func isFile(_ index: Int) -> Bool { canvas && firstMatch(fileLine, lines[index]) != nil }
        func isEmbed(_ index: Int) -> Bool { canvas && firstMatch(embedLine, lines[index]) != nil }
        func isToc(_ index: Int) -> Bool { canvas && firstMatch(tocLine, lines[index]) != nil }
        func inline(_ text: String) -> [BodyToken] { tokenizeInline(text, canvas: canvas) }
        func isRule(_ index: Int) -> Bool { canvas && firstMatch(ruleLine, lines[index]) != nil && blank(index - 1) && blank(index + 1) }
        func fenceCloseAfter(_ index: Int) -> Int? {
            ((index + 1)..<max(index + 1, hi)).first { firstMatch(fenceClose, lines[$0]) != nil }
        }
        func opensFence(_ index: Int) -> Bool { firstMatch(fenceOpen, lines[index]) != nil && fenceCloseAfter(index) != nil }
        // M15g: a header row with a pipe, directly followed by a separator with as many cells.
        func opensTable(_ index: Int) -> Bool {
            guard index + 1 < hi, lines[index].contains("|"), firstMatch(tableSeparator, lines[index + 1]) != nil else { return false }
            return splitTableRow(lines[index]).count == splitTableRow(lines[index + 1]).count
        }
        // M149: the close of a container opened on `index`: scanning down counting openers and closes, fenced code
        // skipped; nil (the opener is a text line) without one, in a message, or inside the deepest container.
        func containerEnd(_ index: Int) -> Int? {
            guard canvas, depth < containerDepth, firstMatch(containerOpen, lines[index]) != nil else { return nil }
            var open = 1
            var k = index + 1
            while k < hi {
                if firstMatch(fenceOpen, lines[k]) != nil, let close = fenceCloseAfter(k) {
                    k = close + 1
                    continue
                }
                if firstMatch(containerOpen, lines[k]) != nil {
                    open += 1
                } else if firstMatch(containerClose, lines[k]) != nil {
                    open -= 1
                    if open == 0 { return k }
                }
                k += 1
            }
            return nil
        }
        var lined: [(block: BodyBlock, line: Int)] = []
        var i = lo
        while i < hi {
            let line = lines[i]
            let first = i
            func append(_ block: BodyBlock) { lined.append((block, first)) }
            if opensFence(i), let open = firstMatch(fenceOpen, line), let close = fenceCloseAfter(i) {
                let lang = group(open, 1, in: line)
                append(.codeBlock(straightQuotes(lines[(i + 1)..<close].joined(separator: "\n")), lang:lang.isEmpty ? nil : lang.lowercased()))
                i = close + 1
                continue
            }
            if let close = containerEnd(i), let open = firstMatch(containerOpen, line) {
                let rest = group(open, 2, in: line).trimmingCharacters(in: .whitespaces)
                let inner = linedBlocks(lines, from: i + 1, to: close, canvas: canvas, depth: depth + 1).map { BodyLinedBlock(block: $0.block, line: $0.line) }
                if group(open, 1, in: line) == "callout" {
                    // M156: `tone=<name>` after the icon is the callout's colour.
                    let parts = CalloutTone.parts(rest)
                    append(.callout(icon: parts.icon, tone: parts.color ?? CalloutTone.of(parts.icon), blocks: inner))
                } else if let h = firstMatch(toggleHeading, rest) {
                    // M156: `::: toggle ## 見出し` is a toggle heading.
                    append(.toggle(title: inline(group(h, 2, in: rest)), heading: group(h, 1, in: rest).count, blocks: inner))
                } else {
                    append(.toggle(title: inline(rest), blocks: inner))
                }
                i = close + 1
                continue
            }
            if isToc(i) {
                append(.toc(line: i))
                i += 1
                continue
            }
            if isEmbed(i), let m = firstMatch(embedLine, line) {
                let view = group(m, 3, in: line)
                append(.embed(label: group(m, 1, in: line), pageId: group(m, 2, in: line).lowercased(), viewId: view.isEmpty ? nil : view, line: i))
                i += 1
                continue
            }
            if let math = mathBlock(lines, at: i, limit: hi) {
                append(.math(math.tex))
                i = math.end + 1
                continue
            }
            if let h = firstMatch(heading, line) {
                append(.heading(group(h, 1, in: line).count, inline(group(h, 2, in: line))))
                i += 1
                continue
            }
            if isTask(i) {
                var items: [BodyTaskItem] = []
                while i < hi, let m = firstMatch(CanvasText.taskLine, lines[i]) {
                    let indent = group(m, 1, in: lines[i]).replacingOccurrences(of: "\t", with: "  ").count
                    items.append(BodyTaskItem(level: indent >= 2 ? 1 : 0, done: group(m, 2, in: lines[i]) != " ",
                                              tokens: inline(group(m, 3, in: lines[i])), line: i))
                    i += 1
                }
                append(.task(items))
                continue
            }
            if isImage(i), let m = firstMatch(imageLine, line) {
                let fragment = imageFragment(String(group(m, 3, in: line).dropFirst()))
                append(.image(alt: group(m, 1, in: line), attachmentId: group(m, 2, in: line).lowercased(), line: i,
                              width: fragment.width, align: fragment.align))
                i += 1
                continue
            }
            if isFile(i), let m = firstMatch(fileLine, line) {
                // M223: like an image line, a block of its own that ends a paragraph or a list.
                append(.file(name: group(m, 1, in: line), attachmentId: group(m, 2, in: line).lowercased(), line: i))
                i += 1
                continue
            }
            if isRule(i) {
                append(.rule)
                i += 1
                continue
            }
            if firstMatch(quote, line) != nil {
                var quoted: [String] = []
                // A line without ">" ends the quote (no lazy continuation: a reply often follows a quote).
                while i < hi, let q = firstMatch(quote, lines[i]) {
                    quoted.append(group(q, 1, in: lines[i]))
                    i += 1
                }
                append(.quote(quoteBlocks(quoted, canvas: canvas)))
                continue
            }
            if opensTable(i) {
                let header = splitTableRow(line)
                let align = splitTableRow(lines[i + 1]).map(tableAlign)
                var rows: [[[BodyToken]]] = []
                i += 2
                while i < hi, lines[i].contains("|"),!lines[i].trimmingCharacters(in: .whitespaces).isEmpty {
                    let cells = splitTableRow(lines[i])
                    rows.append(header.indices.map { inline($0 < cells.count ? cells[$0] : "") }) // short rows pad, long rows are cut (GFM)
                    i += 1
                }
                append(.table(align: align, header: header.map(inline), rows: rows))
                continue
            }
            if listLine(line) != nil {
                var rows: [ListLine] = []
                while i < hi, !isTask(i), let row = listLine(lines[i]) {
                    rows.append(row)
                    i += 1
                }
                // Each list keeps the line of its first item.
                for run in listBlocks(rows, canvas: canvas) { lined.append((run.block, first + run.from)) }
                continue
            }
            while i < hi {
                let current = lines[i]
                if i > first, opensFence(i) || opensTable(i) || firstMatch(heading, current) != nil || firstMatch(quote, current) != nil || firstMatch(bullet, current) != nil || firstMatch(numbered, current) != nil || isImage(i) || isFile(i) || isEmbed(i) || isToc(i) || isRule(i) || mathBlock(lines, at: i, limit: hi) != nil || containerEnd(i) != nil { break }
                i += 1
            }
            // M156: a URL alone in its paragraph (blank lines or the paragraph's ends around it) is a bookmark: the
            // paragraph is split around it, as around a rule.
            var from = first
            for k in first..<i where canvas {
                if (k > first && !blank(k - 1)) || (k < i - 1 && !blank(k + 1)) { continue }
                guard let url = loneUrl(lines[k]) else { continue }
                if k > from { lined.append((.paragraph(lines[from..<k].map(inline)), from)) }
                // M223: an allowed provider's URL carries the provider (the reader's card opens it in the app's browser).
                lined.append((.bookmark(url: url, line: k, embed: EmbedProviders.match(url)?.provider.id), k))
                from = k + 1
            }
            if from < i { lined.append((.paragraph(lines[from..<i].map(inline)), from)) }
        }
        return lined
    }

    /// M156: an image's fragment (`w=60&align=center`, without its `#`): the first piece with each key counts; a width of
    /// 10–100 written without a leading zero and left / center / right are read, anything else is ignored.
    static func imageFragment(_ fragment: String) -> (width: Int?, align: BodyImageAlign?) {
        var width: Int?
        var align: BodyImageAlign?
        var seen: Set<String> = []
        for piece in fragment.split(separator: "&", omittingEmptySubsequences: false) {
            guard let at = piece.firstIndex(of: "="), at > piece.startIndex else { continue }
            let key = String(piece[..<at])
            guard seen.insert(key).inserted else { continue }
            let value = String(piece[piece.index(after: at)...])
            if key == "w", value.range(of: #"^[1-9][0-9]{0,2}$"#, options: .regularExpression) != nil, let n = Int(value), (10...100).contains(n) {
                width = n
            } else if key == "align" {
                align = BodyImageAlign(rawValue: value)
            }
        }
        return (width, align)
    }

    private static let loneUrlStart = try! NSRegularExpression(pattern: #"^[ \t]*https?://"#)

    /// M156: a line that is only a bare URL (spaces and tabs around it, as the bare-URL rule takes it): the URL, else nil.
    /// A line starting with a zero-width space (the editor's 「リンク」) is not one.
    static func loneUrl(_ line: String) -> String? {
        guard firstMatch(loneUrlStart, line) != nil else { return nil }
        let trimmed = line.trimmingCharacters(in: CharacterSet(charactersIn: " \t"))
        let tokens = tokenizeInline(trimmed, canvas: true)
        guard tokens.count == 1, case .link(let url, .none) = tokens[0], url == trimmed else { return nil }
        return trimmed
    }

    /// How a paragraph block is drawn (apps/shared/body-paragraphs.json, the same in the three clients).
    struct ParagraphLayout: Equatable {
        /// Blank lines before / after it: a paragraph gap there, separating it from the block before / after.
        let gapBefore: Bool
        let gapAfter: Bool
        /// The runs of lines between blank lines; empty when the paragraph is only blank lines (then it is one gap).
        let groups: [[[BodyToken]]]
    }

    /// 2026-10-05: one newline is a line break; one or more blank lines are a paragraph gap (about 0.4 of a line) rather
    /// than empty lines, several blank lines collapsing into one gap (as in Slack and markdown). A line of spaces is blank.
    static func paragraphLayout(_ lines: [[BodyToken]]) -> ParagraphLayout {
        func blank(_ tokens: [BodyToken]) -> Bool {
            tokens.allSatisfy { if case .text(let s) = $0 { return s.trimmingCharacters(in: .whitespaces).isEmpty } else { return false } }
        }
        var groups: [[[BodyToken]]] = []
        var current: [[BodyToken]] = []
        for row in lines {
            if blank(row) {
                if !current.isEmpty { groups.append(current) }
                current = []
            } else {
                current.append(row)
            }
        }
        if !current.isEmpty { groups.append(current) }
        guard let first = lines.first, let last = lines.last, !groups.isEmpty else { return ParagraphLayout(gapBefore: false, gapAfter: false, groups: []) }
        return ParagraphLayout(gapBefore: blank(first), gapAfter: blank(last), groups: groups)
    }
}

struct MessageBodyView: View {
    let text: String
    let users: [String: UserPublic]
    /// M12k: user groups by id, for `<@group:id>`.
    var groups: [String: GroupOut] = [:]
    /// M12b: links on this server (`<base>/m/<id>`) become in-app links; the row's `openURL` handler reveals the message.
    var internalBase: URL? = nil
    /// M12f: custom emoji by name and their cached images; `onNeedEmojiImage` fetches a missing one.
    var customEmoji: [String: CustomEmojiOut] = [:]
    var emojiImages: [String: UIImage] = [:]
    /// The animated ones' frames by id: a body with one of them is drawn again as its frames change (GIF).
    var emojiAnimations: [String: EmojiAnimation] = [:]
    var onNeedEmojiImage: ((CustomEmojiOut) -> Void)? = nil
    /// M12g: my notification keywords, highlighted where they occur (as on the web; M28d).
    var keywords: [String] = []
    /// M45: blocks parsed already (a canvas draws its own blocks and hands the others over one by one); `text` is then
    /// only read for its custom emoji.
    var preparsed: [BodyBlock]? = nil
    /// M71: a message link labelled with a number is an AI answer's citation, drawn as 「[n]」; M203 a page or drive link
    /// too (not the page's 「📄 題名」 nor the drive's name).
    var citations = false
    /// M101 (docs/EMOJI.md §7): an emoji-only body is shown large (the timeline and threads only, not previews).
    var jumbo = false
    /// A mention of someone known is a link (UserLink) the row turns into their profile; where nothing handles it
    /// (previews, search results) mentions stay plain text.
    var userLinks = false
    /// Custom emoji in the text follow the text size in use (`CustomEmoji.inlineScale`).
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    /// M122 (docs/WIKI.md §3.3): what a wiki page link (`page:<id>`, `<server>/p/<id>`) shows — the page's icon and title
    /// now, 「表示できないページ」, or (nil) its own label while not known.
    var pageLabel: ((String) -> WikiHub.LinkState?)? = nil
    /// M166 (docs/DRIVE.md §26): what a drive link (`<server>/d/<id>`) of this server reads as — the item's current name,
    /// 「表示できないファイル」, or 「ドライブのファイル」 while not known — and an in-app link the row opens. nil (a
    /// screen that does not open drive links): the plain link.
    var driveLabel: ((String) -> DriveHub.LinkState?)? = nil
    /// M173 (docs/LENDING.md §17.8): an equipment link (`<server>/eq/<id>`) reads 「📦 備品を開く」 and opens in 「備品」.
    /// false (lending off or not for me, or a screen that does not open it): the plain link.
    var equipmentLinks = false
    /// 2026-12-21 (docs/MOBILE_UI.md §37): a place's link (`<server>/<key>`) reads as the place's icon and name and opens
    /// it (PlaceLink). false (a screen that does not open it), and for a place the phone has no screen for: the plain link.
    var placeLinks = false
    /// M225 (docs/WIKI.md §34.3-7): a page's 「ページ内を検索」 — these words marked in the text (any case).
    var find: String? = nil

    /// The animated custom emoji in this text, by id.
    private var animatedHere: [String: EmojiAnimation] {
        guard !emojiAnimations.isEmpty, text.contains(":") else { return [:] }
        var found: [String: EmojiAnimation] = [:]
        for case .emoji(let name) in CustomEmoji.split(text, known: { customEmoji[$0] != nil }) {
            if let id = customEmoji[name]?.id, let animation = emojiAnimations[id] { found[id] = animation }
        }
        return found
    }

    var body: some View {
        let animated = animatedHere
        let only = jumbo ? EmojiOnly.parse(text, custom: customEmoji) : nil
        if let only, only.stamp {
            stampView  // EmojiImage moves an animated one itself
        } else if animated.isEmpty {
            content(only)
        } else {
            TimelineView(.animation(minimumInterval: 0.04)) { context in
                var moment = self
                let _ = animated.forEach { id, animation in moment.emojiImages[id] = animation.frame(at: context.date.timeIntervalSinceReferenceDate) }
                moment.content(only)
            }
        }
    }

    @ViewBuilder
    private func content(_ only: EmojiOnly.Result?) -> some View {
        if only != nil { jumboText } else { blocks }
    }

    /// M101: an emoji-only body, large: standard emoji at `Jumbo.font`, image emoji `Jumbo.image` high (a wide one wider,
    /// at most 3:1), text emoji as `Jumbo.pill` pills, pack emoji `Jumbo.pack` high. A blank of the same size holds an
    /// image's place until it is cached (nothing moves when it comes); the line grows to hold the tallest.
    private var jumboText: some View {
        let typed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        let pieces = CustomEmoji.split(Emoji.replaceShortcodes(typed), known: { customEmoji[$0] != nil })
        let line = pieces.reduce(Text("")) { acc, piece in
            switch piece {
            case .text(let run): return acc + Text(run).font(.system(size: EmojiOnly.Jumbo.font))
            case .emoji(let name):
                guard let emoji = customEmoji[name] else { return acc + Text(":\(name):") }
                let height = emoji.isText ? EmojiOnly.Jumbo.pill : emoji.packId != nil ? EmojiOnly.Jumbo.pack : EmojiOnly.Jumbo.image
                if let image = emojiImages[emoji.id] { return acc + Text(Image(uiImage: CustomEmoji.sized(image, height: height))) }
                onNeedEmojiImage?(emoji)
                return acc + Text(Image(uiImage: CustomEmoji.blank(size: CustomEmoji.size(of: emoji, height: height))))
            }
        }
        return line
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading)
            .accessibilityElement(children: .combine)
    }

    /// M101: a single pack emoji as a stamp, `Jumbo.stamp` high (its ratio kept, at most 3:1); its box is held while
    /// the image loads.
    @ViewBuilder
    private var stampView: some View {
        if let name = CustomEmoji.split(text.trimmingCharacters(in: .whitespacesAndNewlines), known: { customEmoji[$0] != nil })
            .compactMap({ if case .emoji(let name) = $0 { return name } else { return nil } }).first,
           let emoji = customEmoji[name] {
            let size = CustomEmoji.size(of: emoji, height: EmojiOnly.Jumbo.stamp)
            Group {
                if let still = emojiImages[emoji.id] {
                    EmojiImage(still: still, animation: emojiAnimations[emoji.id], size: size)
                } else {
                    Color.clear.onAppear { onNeedEmojiImage?(emoji) }
                }
            }
            .frame(width: size.width, height: size.height)
            .accessibilityLabel(emoji.label ?? ":\(emoji.name):")
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    private var blocks: some View {
        VStack(alignment: .leading, spacing: Self.blockSpacing) {
            ForEach(Array((preparsed ?? BodyTokenizer.cachedBlocks(text)).enumerated()), id: \.offset) { _, block in
                blockView(block)
                    // M38: every block as wide as the row and as tall as its wrapped text at that width. A quote's
                    // text beside its bar was measured at one width and drawn at another: lines ran past the right
                    // edge or were cut short with 「…」 while the next block had room to spare (testers,
                    // 2026-09-30; worst in the thread and with larger text).
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
        // Not selectable: a long press on a message opens its actions (Slack), which copy the text; iOS's text selection
        // took the long press first (2026-09-28).
    }

    @ViewBuilder
    private func blockView(_ block: BodyBlock) -> some View {
        switch block {
        case .heading(let level, let tokens):
            // Larger than they were (testers, 2026-09-29), custom emoji with them. 2026-10-16: #### is a heading too,
            // body text in bold (one step below ###, as on the desktop).
            inlineText(tokens, style: CustomEmoji.headingStyle(level))
                .font(level == 1 ? .title.bold() : level == 2 ? .title2.bold() : level == 3 ? .title3.bold() : .body.bold())
        case .paragraph(let lines):
            paragraphView(BodyTokenizer.paragraphLayout(lines))
        case .quote(let inner):
            // The bar is drawn beside the text rather than laid out with it: in an HStack the bar (a shape, as tall as
            // it is offered) took part in sharing the width, and the text was measured for one width and drawn in
            // another (M38). 2026-10-08: its lines are paragraphs and lists (apps/shared/lists.json `quoted`), drawn
            // as outside a quote in the secondary colour (the drawn bullets take it too).
            VStack(alignment: .leading, spacing: Self.blockSpacing) {
                ForEach(Array(inner.enumerated()), id: \.offset) { _, block in
                    quotedView(block)
                        .fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
            }
                .foregroundStyle(.secondary)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.leading, Self.quoteIndent)
                .overlay(alignment: .leading) {
                    RoundedRectangle(cornerRadius: 1.5).fill(Color.secondary.opacity(0.35)).frame(width: 3)
                }
        case .list(_, _, let items):
            listView(items)
        case .table(let align, let header, let rows):
            tableView(align: align, header: header, rows: rows)
        case .math(let tex):
            MathBlockView(tex: tex)
        case .task, .image, .rule, .callout, .toggle, .embed, .bookmark, .toc, .file:
            EmptyView() // the canvas dialect: drawn by CanvasBodyView (messages never parse these)
        case .codeBlock(let code, let lang):
            VStack(alignment: .trailing, spacing: 0) {
                if let lang { Text(lang.uppercased()).font(.caption2).foregroundStyle(.secondary) }
                // 2026-10-06: SF Mono (the system's monospaced design) a step smaller than the text, a little more
                // room between lines; a soft box with a hairline edge, as on the web.
                Text(Self.untabbed(code)).font(Self.codeBlockFont)
                    .lineSpacing(3)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 8)
            .background(Self.codeBackground, in: RoundedRectangle(cornerRadius: 8))
            .overlay(RoundedRectangle(cornerRadius: 8).stroke(Color.secondary.opacity(0.2), lineWidth: 0.5))
        }
    }

    /// A quote's paragraphs and lists (a function of its own: `blockView` cannot call itself in a view builder).
    @ViewBuilder
    private func quotedView(_ block: BodyBlock) -> some View {
        switch block {
        case .paragraph(let lines): paragraphView(BodyTokenizer.paragraphLayout(lines))
        case .list(_, _, let items): listView(items)
        default: EmptyView()
        }
    }

    /// apps/shared/lists.json: each item's marker (1. a. i. / • ◦ ▪) comes from the parser; bullets are drawn.
    private func listView(_ items: [BodyListItem]) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            ForEach(Array(items.enumerated()), id: \.offset) { _, item in
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    Group {
                        if item.ordered {
                            Text(item.marker).monospacedDigit().foregroundStyle(.secondary)
                        } else {
                            ListBulletMark(level: item.level).padding(.trailing, 2)
                        }
                    }
                    .frame(minWidth: 20, alignment: .trailing)
                    inlineText(item.tokens)
                        .fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
                .padding(.leading, CGFloat(item.level) * 20)
            }
        }
    }

    /// 2026-10-05: blank lines are this gap (about 0.45 of a body line), not empty lines — between the runs of a
    /// paragraph, and at its ends (with the blocks' own spacing) toward the block before / after; several blank lines
    /// are one gap (apps/shared/body-paragraphs.json).
    static let paragraphGap: CGFloat = 10
    /// The spacing `blocks` puts between any two blocks.
    static let blockSpacing: CGFloat = 4

    @ViewBuilder
    private func paragraphView(_ layout: BodyTokenizer.ParagraphLayout) -> some View {
        if layout.groups.isEmpty {
            // Only blank lines between two blocks: one gap, counting the spacing on both sides.
            Color.clear.frame(height: Self.paragraphGap - 2 * Self.blockSpacing)
        } else {
            VStack(alignment: .leading, spacing: Self.paragraphGap) {
                ForEach(Array(layout.groups.enumerated()), id: \.offset) { _, group in
                    joined(group)
                        .fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
            }
            .padding(.top, layout.gapBefore ? Self.paragraphGap - Self.blockSpacing : 0)
            .padding(.bottom, layout.gapAfter ? Self.paragraphGap - Self.blockSpacing : 0)
        }
    }

    /// Code (2026-10-06): the system's monospaced design (SF Mono) everywhere. A code block a step smaller than the body
    /// text; inline code keeps the size and weight of the text around it (a heading's, a table cell's) on a soft
    /// background, with a thin space either side so the background does not touch the letters.
    static let codeBlockFont: Font = .system(.callout, design: .monospaced)
    static let codeBackground = Color.secondary.opacity(0.12)

    static func inlineCode(_ text: String) -> Text {
        var code = AttributedString("\u{2009}" + untabbed(text) + "\u{2009}")
        code.backgroundColor = Color.secondary.opacity(0.16)
        return Text(code).monospaced()
    }

    /// The text of a quote starts this far right of the row's text (its bar and the gap after it).
    static let quoteIndent: CGFloat = 11
    /// M38: a table cell wraps at this width, so a long cell makes its row taller rather than the table wider.
    static let tableCellMaxWidth: CGFloat = 200

    /// M15g: a bordered grid; a table with more columns than fit scrolls sideways, each cell wrapping at
    /// `tableCellMaxWidth` (M38: a long cell ran the table off the screen).
    private func tableView(align: [BodyTableAlign], header: [[BodyToken]], rows: [[[BodyToken]]]) -> some View {
        ScrollView(.horizontal, showsIndicators: false) {
            Grid(alignment: .leading, horizontalSpacing: 0, verticalSpacing: 0) {
                GridRow {
                    ForEach(header.indices, id: \.self) { column in
                        tableCell(header[column], align: align[column], header: true)
                    }
                }
                ForEach(rows.indices, id: \.self) { row in
                    GridRow {
                        ForEach(rows[row].indices, id: \.self) { column in
                            tableCell(rows[row][column], align: align[column], header: false)
                        }
                    }
                }
            }
            .fixedSize(horizontal: false, vertical: true) // rows only as tall as their content
            .overlay(Rectangle().stroke(Color.secondary.opacity(0.3), lineWidth: 0.5))
        }
    }

    private func tableCell(_ tokens: [BodyToken], align: BodyTableAlign, header: Bool) -> some View {
        let alignment: Alignment = align == .center ? .center : align == .right ? .trailing : .leading
        return CappedWidth(max: Self.tableCellMaxWidth) {
            inlineText(tokens, style: .subheadline).font(header ? .subheadline.bold() : .subheadline)
        }
            .padding(.horizontal, 8)
            .padding(.vertical, 4)
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: alignment) // every cell fills its row
            .background(header ? Color.secondary.opacity(0.1) : Color.clear)
            .border(Color.secondary.opacity(0.25), width: 0.5)
    }

    private func joined(_ lines: [[BodyToken]]) -> Text {
        lines.enumerated().reduce(Text("")) { acc, entry in
            let (index, tokens) = entry
            return acc + (index > 0 ? Text("\n") : Text("")) + inlineText(tokens)
        }
    }

    /// `style`: the text style the tokens are shown in (their custom emoji follow its size and the text size in use).
    private func inlineText(_ tokens: [BodyToken], style: UIFont.TextStyle = .body) -> Text {
        let textSize = CustomEmoji.textSize(style, dynamicTypeSize)
        return tokens.reduce(Text("")) { $0 + render($1, textSize: textSize) }
    }

    /// A tab as spaces: SwiftUI's Text puts what follows a tab at the next tab stop but breaks the line as if it were not
    /// there, so a table pasted with tabs ran past the right edge, cut off (tester, 2026-09-30).
    static func untabbed(_ text: String) -> String {
        text.contains("\t") ? text.replacingOccurrences(of: "\t", with: "    ") : text
    }

    /// M225: what 「ページ内を検索」 found, on its own colour (not the highlight's yellow).
    static let findColor = Color.orange.opacity(0.38)

    private func emojiText(_ text: String, textSize: CGFloat) -> Text {
        let text = Self.untabbed(text)
        if let find, !find.trimmingCharacters(in: .whitespaces).isEmpty {
            return NotifyKeywords.pieces(text, [find]).reduce(Text("")) { sum, piece in
                guard piece.hit else { return sum + plainEmojiText(piece.text, textSize: textSize) }
                var found = AttributedString(piece.text)
                found.backgroundColor = Self.findColor
                return sum + Text(found)
            }
        }
        guard !keywords.isEmpty else { return plainEmojiText(text, textSize: textSize) }
        return NotifyKeywords.pieces(text, keywords).reduce(Text("")) { sum, piece in
            sum + (piece.hit ? Text(piece.text).bold().foregroundStyle(Color.accentColor) : plainEmojiText(piece.text, textSize: textSize))
        }
    }

    /// Custom emoji 1.375 × the text's point size high, as on the desktop (`CustomEmoji.inlineScale`, 2026-10-16).
    private func plainEmojiText(_ text: String, textSize: CGFloat) -> Text {
        CustomEmoji.text(Emoji.replaceShortcodes(text), custom: customEmoji, images: emojiImages, onNeed: onNeedEmojiImage,
                         height: CustomEmoji.inlineHeight(textSize: textSize), textSize: textSize)
    }

    /// M71 / M203: the in-app link of an AI answer's citation — a link of this server to a message, a page or a drive item
    /// labelled with a number (`[4](<server>/p/<id>)`); nil for any other link.
    static func citationLink(_ url: String, label: String, base: URL?) -> URL? {
        guard !label.isEmpty, label.allSatisfy(\.isASCII), Int(label) != nil else { return nil }
        if let id = Permalink.messageId(base: base, url: url) { return Permalink.internalLink(messageId: id) }
        if let id = PageLink.pageId(base: base, url: url) { return PageLink.internalLink(pageId: id) }
        if let id = DriveLink.itemId(base: base, url: url) { return DriveLink.internalLink(itemId: id) }
        return nil
    }

    /// M122: 「📄 題名」 (the page's own emoji when it has one), 「📄 表示できないページ」, or the link's label while the
    /// title is not known (「ページを開く」 for a bare permalink).
    static func pageLinkText(_ state: WikiHub.LinkState?, label: String?) -> String {
        switch state {
        case .page(let title, let icon)?:
            let mark = icon.flatMap { $0.isEmpty || $0.hasPrefix(":") ? nil : $0 } ?? "📄"
            return mark + " " + title
        case .unreadable?:
            return "📄 " + tr("表示できないページ")
        case nil:
            return "📄 " + ((label?.isEmpty == false) ? label! : tr("ページを開く"))
        }
    }

    /// M156: the marker colour of `==text==` (the desktop's `--mark`, soft in the dark appearance too).
    static let markColor = Color(uiColor: UIColor { traits in
        traits.userInterfaceStyle == .dark ? UIColor(red: 0x6b / 255, green: 0x5a / 255, blue: 0x1a / 255, alpha: 1)
            : UIColor(red: 1, green: 0xe5 / 255, blue: 0x8a / 255, alpha: 1)
    })

    /// M156: a highlight's text on the marker colour; mentions in it are drawn as mentions (as in emphasis), custom emoji
    /// as their images (without the colour behind them). M230: `background`, a background colour's (`=={red}text==`).
    private func highlighted(_ text: String, background: Color = Self.markColor, textSize: CGFloat) -> Text {
        func marked(_ run: String, tinted: Bool = false) -> Text {
            var attributed = AttributedString(run)
            attributed.backgroundColor = background
            if tinted { attributed.foregroundColor = Color.accentColor }
            return Text(attributed)
        }
        return BodyTokenizer.emphasisPieces(text).reduce(Text(verbatim: "")) { sum, piece in
            switch piece {
            case .mention(let id): return sum + marked("@" + (users[id]?.displayName ?? "unknown"), tinted: true)
            case .mentionGroup(let id): return sum + marked("@" + (groups[id]?.name ?? tr("グループ")), tinted: true)
            case .mentionAll(let target): return sum + marked("@" + target, tinted: true)
            case .text(let value):
                let pieces = CustomEmoji.split(Emoji.replaceShortcodes(Self.untabbed(value)), known: { customEmoji[$0] != nil })
                return pieces.reduce(sum) { acc, part in
                    switch part {
                    case .text(let run): return acc + marked(run)
                    case .emoji(let name): return acc + plainEmojiText(":\(name):", textSize: textSize)
                    }
                }
            default: return sum
            }
        }
    }

    /// M188: emphasis' text with its mentions drawn as mentions (the style is put on the whole by the caller).
    private func emphasis(_ text: String, textSize: CGFloat) -> Text {
        let pieces = BodyTokenizer.emphasisPieces(text)
        if pieces.count == 1, case .text(let only) = pieces[0] { return emojiText(only, textSize: textSize) }
        return pieces.reduce(Text(verbatim: "")) { $0 + render($1, textSize: textSize) }
    }

    private func render(_ token: BodyToken, textSize: CGFloat) -> Text {
        switch token {
        case .text(let text): return emojiText(text, textSize: textSize)
        case .bold(let text): return emphasis(text, textSize: textSize).bold()
        case .italic(let text): return emphasis(text, textSize: textSize).italic()
        case .strike(let text): return emphasis(text, textSize: textSize).strikethrough()
        case .code(let text): return Self.inlineCode(text)
        case .codeBlock(let text, _): return Text(Self.untabbed(text)).font(Self.codeBlockFont)
        case .link(let url, let label):
            if citations, let label, let link = Self.citationLink(url, label: label, base: internalBase) {
                // M71 / M203: an AI answer's [n], a link to the cited message, page or file (AskRules.linkCitations).
                var attributed = AttributedString("[\(label)]")
                attributed.link = link
                return Text(attributed).foregroundStyle(Color.accentColor)
            }
            if let id = PageLink.pageId(base: internalBase, url: url) {
                // M122: a wiki page opens in the app (its screen, or 「ページが見つかりません」).
                var attributed = AttributedString(Self.pageLinkText(pageLabel?(id), label: label != url ? label : nil))
                attributed.link = PageLink.internalLink(pageId: id)
                return Text(attributed)
            }
            if let driveLabel, let id = DriveLink.itemId(base: internalBase, url: url) {
                // M166: never the label the sender wrote (a reader who cannot open the item must not learn its name).
                var attributed = AttributedString(DriveLink.inlineText(driveLabel(id)))
                attributed.link = DriveLink.internalLink(itemId: id)
                return Text(attributed)
            }
            if let id = FileLink.attachmentId(url) {
                // M122: a page's file (`[name](attachment:<id>)`, not an image): opened in the app.
                var attributed = AttributedString("📎 " + ((label?.isEmpty == false) ? label! : tr("ファイル")))
                attributed.link = FileLink.internalLink(attachmentId: id)
                return Text(attributed)
            }
            if let id = CanvasLink.canvasId(base: internalBase, url: url) {
                // M45: a canvas of this server opens in the app (its screen, or 「メンバーではありません」).
                var attributed = AttributedString("📄 " + ((label != nil && label != url) ? label! : tr("キャンバスを開く")))
                attributed.link = CanvasLink.internalLink(canvasId: id)
                return Text(attributed)
            }
            if let id = EventLink.eventId(base: internalBase, url: url) {
                // A calendar event of this server (the 「予定」 bot's announcement) opens in the app.
                var attributed = AttributedString("📅 " + ((label != nil && label != url) ? label! : tr("予定を開く")))
                attributed.link = EventLink.internalLink(eventId: id)
                return Text(attributed)
            }
            if equipmentLinks, let id = EquipmentLink.itemId(base: internalBase, url: url) {
                // M173: an equipment item of this server (its label's QR code) opens in 「備品」.
                var attributed = AttributedString("📦 " + ((label != nil && label != url) ? label! : tr("備品を開く")))
                attributed.link = EquipmentLink.internalLink(itemId: id)
                return Text(attributed)
            }
            if let id = Permalink.messageId(base: internalBase, url: url) {
                var attributed = AttributedString("💬 " + ((label != nil && label != url) ? label! : tr("メッセージを表示")))
                attributed.link = Permalink.internalLink(messageId: id)
                return Text(attributed)
            }
            if placeLinks, let key = PlaceLink.key(base: internalBase, url: url), let look = PlaceLink.look(key) {
                // 2026-12-21 (MOBILE_UI.md §37): a place of this server (the desktop's 「リンクをコピー」) opens in the
                // app: its tile's icon and its name (or the label the sender wrote).
                var attributed = AttributedString((label != nil && label != url) ? label! : look.name)
                attributed.link = PlaceLink.internalLink(key: key)
                return Text(Image(systemName: look.icon)).foregroundStyle(Color.accentColor) + Text(verbatim: " ") + Text(attributed)
            }
            var attributed = AttributedString(label ?? url)
            attributed.link = URL(string: url)
            return Text(attributed)
        case .mention(let userId):
            if userLinks, let user = users[userId], let link = UserLink.internalLink(userId: userId) {
                var attributed = AttributedString("@" + user.displayName)
                attributed.link = link
                return Text(attributed)  // links take the tint, the accent colour as before
            }
            return Text("@" + (users[userId]?.displayName ?? "unknown")).foregroundStyle(Color.accentColor)
        case .mentionGroup(let groupId): return Text("@" + (groups[groupId]?.name ?? tr("グループ"))).foregroundStyle(Color.accentColor)
        case .mentionAll(let target): return Text("@" + target).foregroundStyle(Color.accentColor)
        case .math(let tex, let display): return MathRender.inlineText(tex, display: display)
        case .newline: return Text("\n")
        case .highlight(let text, let color):
            // M230: a background colour's own (light / dark); `==text==` keeps the marker's yellow.
            return highlighted(text, background: color.flatMap(TextColors.background) ?? Self.markColor, textSize: textSize)
        case .date(let value): return Self.dateChip(value)
        case .color(let name, let inner):
            // M230: what is inside drawn as everywhere (marks, links, mentions, chips, math…) in the text colour; a
            // segment with a colour of its own (a mention, a keyword, a date chip) keeps it.
            let drawn = inner.reduce(Text(verbatim: "")) { $0 + render($1, textSize: textSize) }
            guard let color = TextColors.text(name) else { return drawn }
            return drawn.foregroundStyle(color)
        }
    }

    /// M233: the faint tint behind a date mention's words (the accent colour, as a mention's text).
    static let dateChipColor = Color.accentColor.opacity(0.14)

    /// M233 (WIKI.md §34.24): a date mention as a chip — its words for this reader (今日 / 明日 / 12月25日（金）… in the UI
    /// language and the device's time zone, DateMention.label) in the accent colour on a faint tint, a thin space at
    /// each end; VoiceOver reads the full date (its year, weekday and time). Read only: the phone does not edit them.
    static func dateChip(_ value: String, now: Date = Date(), timeZone: TimeZone = .current) -> Text {
        let language = UILanguage.shared
        guard let label = DateMention.label(value, now: now, timeZone: timeZone, locale: language.effective.rawValue) else {
            return Text(verbatim: "<@date:\(value)>")
        }
        var chip = AttributedString("\u{2009}" + label + "\u{2009}")
        chip.backgroundColor = dateChipColor
        chip.foregroundColor = Color.accentColor
        let text = Text(chip)
        guard let spoken = DateMention.spoken(value, timeZone: timeZone, locale: language.locale) else { return text }
        return text.accessibilityLabel(spoken)
    }
}


/// 2026-10-08: a bullet drawn rather than a glyph ("•" in the secondary colour was small and faint), as the web draws
/// it (styles.css `.md-ul`): a solid dot for the first level, a ring for the second, a small square for the third, in
/// the text's colour, about 0.4 of the body size, its centre on the middle of the first line's lowercase letters. It
/// sits on the row's first text baseline, so a line with a large emoji keeps its dot by the text.
struct ListBulletMark: View {
    let level: Int
    /// About 0.4 of the body text (17 pt at the default size), growing with Dynamic Type.
    @ScaledMetric(relativeTo: .body) private var size: CGFloat = 6.8
    /// How far above the baseline the mark's centre sits: half the x-height and a little (as `vertical-align: middle`).
    @ScaledMetric(relativeTo: .body) private var lift: CGFloat = 5.2

    var body: some View {
        mark
            .accessibilityHidden(true)
            .alignmentGuide(.firstTextBaseline) { d in d.height / 2 + lift }
    }

    @ViewBuilder private var mark: some View {
        switch min(level, 2) {
        case 0: Circle().fill(.foreground).frame(width: size, height: size)
        case 1: Circle().strokeBorder(.foreground, lineWidth: max(1.3, size * 0.2)).frame(width: size * 1.05, height: size * 1.05)
        default: RoundedRectangle(cornerRadius: 1).fill(.foreground).frame(width: size * 0.9, height: size * 0.9)
        }
    }
}

/// M38: its content at most `max` wide, wrapping there, also where it is offered any width (a sideways scroll view):
/// `.frame(maxWidth:)` let a Text take its one-line width there and was then only as wide as `max`, the text beyond it.
struct CappedWidth: Layout {
    let max: CGFloat

    /// The width the content is laid out in: what is offered, at most `max`.
    static func width(offered: CGFloat?, max: CGFloat) -> CGFloat {
        guard let offered, offered.isFinite else { return max }
        return Swift.min(Swift.max(offered, 0), max)
    }

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let width = Self.width(offered: proposal.width, max: max)
        let sizes = subviews.map { $0.sizeThatFits(ProposedViewSize(width: width, height: nil)) }
        return CGSize(width: sizes.map(\.width).max() ?? 0, height: sizes.map(\.height).max() ?? 0)
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        for subview in subviews {
            subview.place(at: bounds.origin, proposal: ProposedViewSize(width: bounds.width, height: nil))
        }
    }
}
