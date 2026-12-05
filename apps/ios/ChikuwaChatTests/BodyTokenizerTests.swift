import SwiftUI
import XCTest
@testable import ChikuwaChat

/// 2026-10-05: blank lines are one paragraph gap, not empty lines (apps/shared/body-paragraphs.json, as the desktop's
/// bodySpacing.test.tsx and Android's BodyParagraphsTest read it).
final class BodyParagraphsFixtureTests: XCTestCase {
    private struct Fixture: Decodable {
        struct Paragraph: Decodable, Equatable { let gap_before: Bool; let gap_after: Bool; let groups: [[String]] }
        struct Case: Decodable { let name: String; let body: String; let paragraphs: [Paragraph] }
        let cases: [Case]
    }

    func testTheSharedCases() throws {
        let url = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("shared/body-paragraphs.json")
        let fixture = try JSONDecoder().decode(Fixture.self, from: Data(contentsOf: url))
        XCTAssertFalse(fixture.cases.isEmpty)
        for c in fixture.cases {
            let paragraphs = BodyTokenizer.parseBlocks(c.body).compactMap { block -> Fixture.Paragraph? in
                guard case .paragraph(let lines) = block else { return nil }
                let layout = BodyTokenizer.paragraphLayout(lines)
                return Fixture.Paragraph(gap_before: layout.gapBefore, gap_after: layout.gapAfter,
                                         groups: layout.groups.map { $0.map(CanvasMarkdownFixtureTests.plain) })
            }
            XCTAssertEqual(paragraphs, c.paragraphs, c.name)
        }
    }
}

/// M107: inline markup — `_` emphasis never inside a word, URLs and e-mail addresses never read for emphasis, backslash
/// escapes — against the cases every client and the server share (apps/shared/inline-format.json).
final class InlineFormatFixtureTests: XCTestCase {
    private struct Fixture: Decodable {
        struct Case: Decodable { let name: String; let line: String; let tokens: [[String]]; let plain: String }
        let cases: [Case]
    }

    private func simple(_ tokens: [BodyToken]) -> [[String]] {
        tokens.map { token in
            switch token {
            case .text(let text): return ["text", text]
            case .bold(let text): return ["bold", text]
            case .italic(let text): return ["italic", text]
            case .strike(let text): return ["strike", text]
            case .code(let text): return ["code", text]
            case .codeBlock(let text, _): return ["codeblock", text]
            case .link(let url, let label): return label.map { ["link", url, $0] } ?? ["link", url]
            case .mention(let id): return ["mention", id]
            case .mentionGroup(let id): return ["mention_group", id]
            case .mentionAll(let target): return ["mention_all", target]
            case .math(let tex, let display): return display ? ["math", tex, "display"] : ["math", tex]
            case .newline: return ["newline"]
            case .highlight(let text, let color): return color.map { ["highlight", text, $0] } ?? ["highlight", text]
            case .date(let value): return ["date", value]
            // M230: the inner tokens as written in the shared cases (`shape` compares them as they are nested there).
            case .color(let name, let inner): return ["color", name] + simple(inner).map { $0.joined(separator: "|") }
            }
        }
    }

    private struct Highlights: Decodable {
        struct Case: Decodable { let name: String; let line: String; let tokens: [[String]]; let canvas: Bool? }
        struct Section: Decodable { let cases: [Case] }
        let highlight: Section
    }

    /// M156 (`highlight`): `==text==` in the canvas dialect only (canvases and Docs pages); `\=` is a literal `=` there.
    func testHighlights() throws {
        let url = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("shared/inline-format.json")
        let fixture = try JSONDecoder().decode(Highlights.self, from: Data(contentsOf: url))
        XCTAssertEqual(fixture.highlight.cases.count, 12)
        for c in fixture.highlight.cases {
            XCTAssertEqual(simple(BodyTokenizer.tokenizeInline(c.line, canvas: c.canvas ?? true)), c.tokens, c.name)
        }
        // Messages never read a highlight, whatever the rest of the body is.
        XCTAssertEqual(simple(BodyTokenizer.tokenize("==a== b")), [["text", "==a== b"]])
        // Linear time: an opener repeated without a closer.
        let started = Date()
        _ = BodyTokenizer.tokenizeInline(String(repeating: "==a ", count: 5000), canvas: true)
        XCTAssertLessThan(Date().timeIntervalSince(started), 1.0)
    }

    // MARK: M230 colours (`color`)

    /// A token as the shared cases write it: strings, and a text colour's tokens as a list in it.
    private indirect enum CaseToken: Decodable, Equatable, CustomStringConvertible {
        case string(String)
        case list([CaseToken])

        init(from decoder: Decoder) throws {
            let container = try decoder.singleValueContainer()
            if let value = try? container.decode(String.self) { self = .string(value) } else { self = .list(try container.decode([CaseToken].self)) }
        }

        var description: String {
            switch self {
            case .string(let value): "\"\(value)\""
            case .list(let items): "[" + items.map(\.description).joined(separator: ", ") + "]"
            }
        }
    }

    private func shape(_ tokens: [BodyToken]) -> [CaseToken] {
        tokens.map { token in
            if case .color(let name, let inner) = token { return .list([.string("color"), .string(name), .list(shape(inner))]) }
            return .list(simple([token])[0].map(CaseToken.string))
        }
    }

    private struct Colours: Decodable {
        struct Case: Decodable { let name: String; let line: String; let tokens: [CaseToken]; let canvas: Bool? }
        struct Timing: Decodable {
            let name: String
            let unit: String
            let count: Int
            let max_ms: Double
            enum CodingKeys: String, CodingKey { case name, unit, count = "repeat", max_ms }
        }
        struct Pair: Decodable { let light: String; let dark: String }
        struct Colour: Decodable { let text: Pair; let background: Pair }
        struct Section: Decodable { let names: [String]; let palette: [String: Colour]; let cases: [Case]; let timing: [Timing] }
        let color: Section
    }

    private func colours() throws -> Colours.Section {
        let url = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("shared/inline-format.json")
        return try JSONDecoder().decode(Colours.self, from: Data(contentsOf: url)).color
    }

    /// M230 (`color`): `{red}text{/}` is a text colour holding the canvas dialect's tokens, `=={red}text==` a background
    /// colour, `\{` before a name or `/}` a literal `{` — in canvases and Docs pages only; messages keep them as text.
    func testColours() throws {
        let fixture = try colours()
        XCTAssertEqual(fixture.names, TextColors.names)
        XCTAssertEqual(fixture.names, CalloutTone.allCases.map(\.rawValue))  // the callouts' `tone=` names
        XCTAssertGreaterThanOrEqual(fixture.cases.count, 21)
        for c in fixture.cases {
            XCTAssertEqual(shape(BodyTokenizer.tokenizeInline(c.line, canvas: c.canvas ?? true)), c.tokens, c.name)
        }
        // A message's whole body never reads one.
        XCTAssertEqual(simple(BodyTokenizer.tokenize("{red}x{/} =={red}y== \\{red}")), [["text", "{red}x{/} =={red}y== \\{red}"]])
        // A page's blocks do (a heading, a list item, a table cell, a toggle's title); their words are the span's.
        let blocks = BodyTokenizer.parseLinedBlocks("# 見出し{red}赤{/}\n- {blue}**青**{/}\n\n| a |\n| - |\n| =={green}緑== |\n\n::: toggle {pink}桃{/}\n中\n:::",
                                                   canvas: true).map(\.block).filter { if case .paragraph = $0 { false } else { true } }
        guard blocks.count == 4, case .heading(1, let heading) = blocks[0], case .list(_, _, let items) = blocks[1],
              case .table(_, _, let rows) = blocks[2], case .toggle(let title, _, _) = blocks[3] else {
            return XCTFail("blocks: \(blocks)")
        }
        XCTAssertEqual(heading, [.text("見出し"), .color("red", [.text("赤")])])
        XCTAssertEqual(items.first?.tokens, [.color("blue", [.bold("青")])])
        XCTAssertEqual(rows.first?.first, [.highlight("緑", color: "green")])
        XCTAssertEqual(title, [.color("pink", [.text("桃")])])
        XCTAssertEqual(CanvasText.visibleText(heading), "見出し赤")
        XCTAssertEqual(CanvasText.outline("## {red}重要{/}な話").map(\.text), ["重要な話"])
        // 「ページ内を検索」 and a comment's quote read its words, a mention inside by its name.
        let body = "{red}確認 <@0199a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b>{/} と =={blue}背景=="
        XCTAssertEqual(WikiPageText.pieces(body, user: { _ in "山田" }, group: { _ in nil }).map(\.text), ["確認 @山田 と 背景"])
        XCTAssertEqual(CommentBlocks.blocks(body, user: { _ in "山田" }, group: { _ in nil }).first?.text, "確認 @山田 と 背景")
    }

    /// M230 (`color.timing`): `unit` repeated is read within `max_ms` in a page, a page's blocks and a message (the best
    /// of three runs).
    func testColourTiming() throws {
        let timing = try colours().timing
        XCTAssertFalse(timing.isEmpty)
        func best(_ run: () -> Void) -> Double {
            (0..<3).map { _ in
                let start = Date()
                run()
                return Date().timeIntervalSince(start) * 1000
            }.min() ?? .infinity
        }
        for c in timing {
            let line = String(repeating: c.unit, count: c.count)
            let canvas = best { _ = BodyTokenizer.tokenizeInline(line, canvas: true) }
            XCTAssertLessThan(canvas, c.max_ms, "\(c.name): tokenizeInline(canvas) took \(Int(canvas)) ms")
            let blocks = best { _ = BodyTokenizer.parseBlocks(line, canvas: true) }
            XCTAssertLessThan(blocks, c.max_ms, "\(c.name): parseBlocks(canvas) took \(Int(blocks)) ms")
            let message = best { _ = BodyTokenizer.tokenizeInline(line) }
            XCTAssertLessThan(message, c.max_ms, "\(c.name): tokenizeInline took \(Int(message)) ms")
        }
    }

    /// M230 (`color.palette`): the colours drawn, text and background, light and dark, are the JSON's.
    func testColourPalette() throws {
        let fixture = try colours()
        XCTAssertEqual(Set(fixture.palette.keys), Set(TextColors.names))
        XCTAssertEqual(Set(TextColors.palette.keys), Set(TextColors.names))
        func hex(_ value: String) throws -> UInt32 {
            XCTAssertTrue(value.hasPrefix("#") && value.count == 7, value)
            return try XCTUnwrap(UInt32(value.dropFirst(), radix: 16), value)
        }
        func rgb(_ color: Color, _ style: UIUserInterfaceStyle) -> UInt32 {
            let resolved = UIColor(color).resolvedColor(with: UITraitCollection(userInterfaceStyle: style))
            var r: CGFloat = 0, g: CGFloat = 0, b: CGFloat = 0, a: CGFloat = 0
            resolved.getRed(&r, green: &g, blue: &b, alpha: &a)
            return UInt32((r * 255).rounded()) << 16 | UInt32((g * 255).rounded()) << 8 | UInt32((b * 255).rounded())
        }
        for name in TextColors.names {
            let json = try XCTUnwrap(fixture.palette[name], name)
            let expected = TextColors.Entry(textLight: try hex(json.text.light), textDark: try hex(json.text.dark),
                                            backgroundLight: try hex(json.background.light), backgroundDark: try hex(json.background.dark))
            XCTAssertEqual(TextColors.palette[name], expected, name)
            // The Colors the reader draws with resolve to them in each appearance.
            let text = try XCTUnwrap(TextColors.text(name), name), background = try XCTUnwrap(TextColors.background(name), name)
            XCTAssertEqual(rgb(text, .light), expected.textLight, "\(name) text light")
            XCTAssertEqual(rgb(text, .dark), expected.textDark, "\(name) text dark")
            XCTAssertEqual(rgb(background, .light), expected.backgroundLight, "\(name) background light")
            XCTAssertEqual(rgb(background, .dark), expected.backgroundDark, "\(name) background dark")
        }
        XCTAssertNil(TextColors.text("teal"))
        XCTAssertNil(TextColors.background("Red"))
    }

    /// M230: a page draws a text colour in the palette's text colour and a background colour behind its text, in the
    /// light and the dark appearance (`==text==` keeps the marker's yellow).
    @MainActor
    func testThePageDrawsTheColours() throws {
        func count(_ body: String, _ scheme: ColorScheme, _ rgb: UInt32) throws -> Int {
            let view = MessageBodyView(text: "", users: [:], preparsed: BodyTokenizer.parseBlocks(body, canvas: true))
                .frame(width: 240).environment(\.colorScheme, scheme)
            let renderer = ImageRenderer(content: view)
            renderer.scale = 1
            let image = try XCTUnwrap(renderer.cgImage, body)
            let (width, height) = (image.width, image.height)
            var data = [UInt8](repeating: 0, count: width * height * 4)
            let drawn = data.withUnsafeMutableBytes { bytes -> Bool in
                guard let context = CGContext(data: bytes.baseAddress, width: width, height: height, bitsPerComponent: 8, bytesPerRow: width * 4,
                                              space: CGColorSpace(name: CGColorSpace.sRGB)!, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)
                else { return false }
                context.draw(image, in: CGRect(x: 0, y: 0, width: width, height: height))
                return true
            }
            XCTAssertTrue(drawn, body)
            let want: [Int] = [Int((rgb >> 16) & 0xff), Int((rgb >> 8) & 0xff), Int(rgb & 0xff)]
            func near(_ i: Int) -> Bool {
                guard data[i + 3] == 255 else { return false }
                return (0..<3).allSatisfy { (k: Int) -> Bool in abs(Int(data[i + k]) - want[k]) <= 2 }
            }
            return stride(from: 0, to: data.count, by: 4).filter(near).count
        }
        let red = try XCTUnwrap(TextColors.palette["red"]), blue = try XCTUnwrap(TextColors.palette["blue"])
        for (scheme, dark) in [(ColorScheme.light, false), (.dark, true)] {
            XCTAssertGreaterThan(try count("{red}████{/}", scheme, dark ? red.textDark : red.textLight), 40, "text colour \(scheme)")
            XCTAssertEqual(try count("████", scheme, dark ? red.textDark : red.textLight), 0, "no colour \(scheme)")
            XCTAssertGreaterThan(try count("=={blue}背景の色==", scheme, dark ? blue.backgroundDark : blue.backgroundLight), 40, "background \(scheme)")
            XCTAssertEqual(try count("==背景の色==", scheme, dark ? blue.backgroundDark : blue.backgroundLight), 0, "marker \(scheme)")
        }
    }

    private struct DateMentions: Decodable {
        struct Case: Decodable { let name: String; let line: String; let tokens: [[String]]; let canvas: Bool?; let reading: String? }
        struct Label: Decodable { let name: String; let value: String; let now: String; let zone: String; let locale: String; let text: String }
        struct Section: Decodable { let cases: [Case]; let labels: [Label] }
        let date_mention: Section
    }

    private func dateMentions() throws -> DateMentions.Section {
        let url = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("shared/inline-format.json")
        return try JSONDecoder().decode(DateMentions.self, from: Data(contentsOf: url)).date_mention
    }

    /// M233 (`date_mention`): `<@date:…>` is a date token in the canvas dialect only, a real date or the text it was;
    /// the reading (excerpts) has `2026-12-04` / `2026-12-04 15:00`. Messages (and old apps) keep the text.
    func testDateMentions() throws {
        let fixture = try dateMentions()
        XCTAssertGreaterThanOrEqual(fixture.cases.count, 13)
        for c in fixture.cases {
            let canvas = c.canvas ?? true
            XCTAssertEqual(simple(BodyTokenizer.tokenizeInline(c.line, canvas: canvas)), c.tokens, c.name)
            if let reading = c.reading { XCTAssertEqual(DateMention.readable(c.line), reading, "\(c.name) (reading)") }
        }
        // Full-width (any non-ASCII) digits are no date: `[0-9]`, as JavaScript's `\d` (NSRegularExpression's `\d` and
        // Int(_:) would take other digits).
        let wide = "<@date:２０２６-１２-０４> <@date:٢٠٢٦-١٢-٠٤>"
        XCTAssertEqual(simple(BodyTokenizer.tokenizeInline(wide, canvas: true)), [["text", wide]])
        XCTAssertEqual(DateMention.readable(wide), wide)
        XCTAssertNil(DateMention.parse("２０２６-１２-０４"))
        // A message's whole body never reads one, nor does a block of a message.
        XCTAssertEqual(simple(BodyTokenizer.tokenize("<@date:2026-12-04>")), [["text", "<@date:2026-12-04>"]])
        // A page's blocks do (a heading, a list item, a table cell, a toggle's title), and their text is the reading.
        let blocks = BodyTokenizer.parseLinedBlocks("# 締切 <@date:2026-12-04>\n- <@date:2026-12-05T09:00+09:00>\n\n| a |\n| - |\n| <@date:2026-12-06> |\n\n::: toggle <@date:2026-12-07>\n中\n:::",
                                                   canvas: true).map(\.block).filter { if case .paragraph = $0 { false } else { true } }
        guard blocks.count == 4, case .heading(1, let heading) = blocks[0], case .list(_, _, let items) = blocks[1],
              case .table(_, _, let rows) = blocks[2], case .toggle(let title, _, _) = blocks[3] else {
            return XCTFail("blocks: \(blocks)")
        }
        XCTAssertEqual(heading.last, .date("2026-12-04"))
        XCTAssertEqual(items.first?.tokens, [.date("2026-12-05T09:00+09:00")])
        XCTAssertEqual(rows.first?.first, [.date("2026-12-06")])
        XCTAssertEqual(title, [.date("2026-12-07")])
        XCTAssertEqual(CanvasText.visibleText(heading), "締切 2026-12-04")
        XCTAssertEqual(CanvasText.outline("## 会議 <@date:2026-12-04T15:00+09:00>").map(\.text), ["会議 2026-12-04 15:00"])
        // Search hits and activity excerpts: the reading (an older server's raw text too).
        XCTAssertEqual(CanvasSearchResults.readableSnippet("締切 <@date:2026-12-04> ![図](attachment:\(UUID().uuidString.lowercased()))"),
                       "締切 2026-12-04 [画像：図]")
    }

    /// M233 (`date_mention.labels`): the chip's words by the reader's day, zone and UI language.
    func testDateMentionLabels() throws {
        let fixture = try dateMentions()
        XCTAssertEqual(fixture.labels.count, 27)
        let iso = ISO8601DateFormatter()
        for c in fixture.labels {
            let now = try XCTUnwrap(iso.date(from: c.now), c.name)
            let zone = try XCTUnwrap(TimeZone(identifier: c.zone), c.name)
            XCTAssertEqual(DateMention.label(c.value, now: now, timeZone: zone, locale: c.locale), c.text, c.name)
        }
        XCTAssertNil(DateMention.label("2027-02-29", now: Date(), timeZone: .current, locale: "ja"))
        // The proleptic Gregorian calendar, as the server's: 0001-01-01 was a Monday, 1500-02-29 is no date.
        let now = try XCTUnwrap(iso.date(from: "2026-12-03T10:00:00+09:00"))
        let tokyo = try XCTUnwrap(TimeZone(identifier: "Asia/Tokyo"))
        XCTAssertEqual(DateMention.label("0001-01-01", now: now, timeZone: tokyo, locale: "en"), "Mon, Jan 1, 1")
        XCTAssertEqual(DateMention.label("1582-10-04", now: now, timeZone: tokyo, locale: "ja"), "1582年10月4日（月）")
        XCTAssertNil(DateMention.parse("1500-02-29"))
        XCTAssertNotNil(DateMention.parse("2000-02-29"))
        XCTAssertEqual(DateMention.civil(DateMention.days(9999, 12, 31)).year, 9999)
        // VoiceOver: the full date, with the time in the reader's zone.
        let spoken = try XCTUnwrap(DateMention.spoken("2026-12-04T15:00+09:00", timeZone: tokyo, locale: Locale(identifier: "en_US")))
        XCTAssertTrue(spoken.contains("December 4, 2026") && spoken.contains("3:00"), spoken)
        let day = try XCTUnwrap(DateMention.spoken("2026-12-04", timeZone: TimeZone(identifier: "America/Los_Angeles")!, locale: Locale(identifier: "ja_JP")))
        XCTAssertTrue(day.contains("2026年12月4日"), day)  // a date alone is not moved between zones
    }

    func testTheSharedCases() throws {
        let url = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("shared/inline-format.json")
        let fixture = try JSONDecoder().decode(Fixture.self, from: Data(contentsOf: url))
        XCTAssertGreaterThan(fixture.cases.count, 20)
        for c in fixture.cases {
            XCTAssertEqual(simple(BodyTokenizer.tokenizeInline(c.line)), c.tokens, c.name)
            XCTAssertEqual(simple(BodyTokenizer.tokenize(c.line)), c.tokens, "\(c.name) (whole body)")
            XCTAssertEqual(Timeline.plainText(c.line, limit: 200), c.plain, "\(c.name) (plain)")
        }
    }

    private struct Timing: Decodable {
        struct Case: Decodable {
            let name: String
            let unit: String
            let count: Int
            let max_ms: Double
            enum CodingKeys: String, CodingKey { case name, unit, count = "repeat", max_ms }
        }
        let timing: [Case]
    }

    /// 2026-11-16 (a hostile-server review): `unit` repeated must tokenize within `max_ms` (the italic rule ran in
    /// quadratic time: a body of `_a ` repeated took seconds to draw). The best of three runs, so a busy machine's pause
    /// is not a failure. Two cases of this client's own: the math alternatives, timed slow on iOS by the review.
    func testTheSharedTimingList() throws {
        let url = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("shared/inline-format.json")
        let fixture = try JSONDecoder().decode(Timing.self, from: Data(contentsOf: url))
        XCTAssertFalse(fixture.timing.isEmpty)
        let own = [Timing.Case(name: "inline math openers without a closer", unit: "$a ", count: 6667, max_ms: 250),
                   Timing.Case(name: "display math openers without a closer", unit: "$$a ", count: 5000, max_ms: 250)]
        func best(_ run: () -> Void) -> Double {
            (0..<3).map { _ in
                let start = Date()
                run()
                return Date().timeIntervalSince(start) * 1000
            }.min() ?? .infinity
        }
        for c in fixture.timing + own {
            let line = String(repeating: c.unit, count: c.count)
            let inline = best { _ = BodyTokenizer.tokenizeInline(line) }
            XCTAssertLessThan(inline, c.max_ms, "\(c.name): tokenizeInline took \(Int(inline)) ms")
            let whole = best { _ = BodyTokenizer.tokenize(line) }
            XCTAssertLessThan(whole, c.max_ms, "\(c.name): tokenize took \(Int(whole)) ms")
            let blocks = best { _ = BodyTokenizer.parseBlocks(line) }
            XCTAssertLessThan(blocks, c.max_ms, "\(c.name): parseBlocks took \(Int(blocks)) ms")
            let plain = best { _ = Timeline.plainText(line, limit: 200) }
            XCTAssertLessThan(plain, c.max_ms, "\(c.name): plainText took \(Int(plain)) ms")
        }
    }

    /// A body's blocks and links are read once per text (the row evaluates its body again and again).
    func testBlocksAndLinksAreKeptPerBody() {
        let body = "**太字** と https://example.com/a と _斜体_ " + UUID().uuidString
        XCTAssertEqual(BodyTokenizer.cachedBlocks(body), BodyTokenizer.parseBlocks(body))
        XCTAssertEqual(BodyTokenizer.cachedBlocks(body), BodyTokenizer.parseBlocks(body)) // from the cache
        XCTAssertEqual(Links.all(in: body), ["https://example.com/a"])
        XCTAssertEqual(Links.all(in: body), ["https://example.com/a"])
        XCTAssertEqual(Links.all(in: body + " https://example.com/b"), ["https://example.com/a", "https://example.com/b"])
    }

    private struct EmphasisMentions: Decodable {
        struct Case: Decodable { let name: String; let text: String; let pieces: [[String]] }
        let emphasis_mentions: [Case]
    }

    /// M188: a mention inside bold, italic or strike is a piece of its own, drawn as the mention.
    func testTheSharedEmphasisMentions() throws {
        let url = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("shared/inline-format.json")
        let fixture = try JSONDecoder().decode(EmphasisMentions.self, from: Data(contentsOf: url))
        XCTAssertFalse(fixture.emphasis_mentions.isEmpty)
        for c in fixture.emphasis_mentions {
            XCTAssertEqual(simple(BodyTokenizer.emphasisPieces(c.text)), c.pieces, c.name)
        }
        // The topic names them too.
        let pieces = TopicText.pieces("**確認 <@01a0f811-c836-755b-925c-0d71f4c5cd22>**", nameOf: { _ in "山田 太郎" })
        XCTAssertEqual(TopicText.plain("**確認 <@01a0f811-c836-755b-925c-0d71f4c5cd22>**", nameOf: { _ in "山田 太郎" }), "確認 @山田 太郎")
        XCTAssertEqual(pieces.count, 1)
    }

    private struct CodeBlocks: Decodable {
        struct Case: Decodable { let name: String; let body: String; let text: String }
        let code_blocks: [Case]
    }

    /// 2026-10-06: quotes a keyboard curled are straight again in code blocks too.
    func testTheSharedCodeBlocks() throws {
        let url = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("shared/inline-format.json")
        let fixture = try JSONDecoder().decode(CodeBlocks.self, from: Data(contentsOf: url))
        XCTAssertFalse(fixture.code_blocks.isEmpty)
        for c in fixture.code_blocks {
            let code = BodyTokenizer.parseBlocks(c.body).compactMap { block -> String? in
                if case .codeBlock(let text, _) = block { return text } else { return nil }
            }.first
            XCTAssertEqual(code, c.text, c.name)
            XCTAssertEqual(BodyTokenizer.tokenize(c.body).compactMap { token -> String? in
                if case .codeBlock(let text, _) = token { return text } else { return nil }
            }.first, c.text, "\(c.name) (whole body)")
        }
    }
}

/// 2026-10-06: list levels, numbers and markers (apps/shared/lists.json, as the desktop's lists.test.tsx and Android's
/// ListsTest read it): nested numbers are 1. a. i., each nested list counts from its own start.
final class ListsFixtureTests: XCTestCase {
    private struct Item: Decodable, Equatable {
        let level: Int; let marker: String; let text: String
        init(level: Int, marker: String, text: String) { self.level = level; self.marker = marker; self.text = text }
        init(from decoder: Decoder) throws {
            var row = try decoder.unkeyedContainer()
            level = try row.decode(Int.self); marker = try row.decode(String.self); text = try row.decode(String.self)
        }
    }

    private struct Fixture: Decodable {
        struct Case: Decodable { let name: String; let body: String; let blocks: [String]; let lists: [[Item]] }
        let cases: [Case]
        struct Quoted: Decodable { let name: String; let body: String; let blocks: [String]; let quotes: JSONValue }
        let quoted: [Quoted]
    }

    private func kind(_ block: BodyBlock) -> String {
        switch block {
        case .heading: "heading"
        case .paragraph: "paragraph"
        case .quote: "quote"
        case .list: "list"
        case .codeBlock: "codeblock"
        case .table: "table"
        case .task: "task"
        case .image: "image"
        case .rule: "hr"
        case .callout: "callout"
        case .toggle: "toggle"
        case .embed: "embed"
        case .bookmark: "bookmark"
        case .toc: "toc"
        case .file: "file"
        case .math: "math"
        }
    }

    func testTheSharedCases() throws {
        let url = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("shared/lists.json")
        let fixture = try JSONDecoder().decode(Fixture.self, from: Data(contentsOf: url))
        XCTAssertGreaterThan(fixture.cases.count, 20)
        for c in fixture.cases {
            let blocks = BodyTokenizer.parseBlocks(c.body)
            XCTAssertEqual(blocks.map(kind), c.blocks, c.name)
            let lists = blocks.compactMap { block -> [Item]? in
                guard case .list(_, _, let items) = block else { return nil }
                return items.map { Item(level: $0.level, marker: $0.marker, text: CanvasMarkdownFixtureTests.plain($0.tokens)) }
            }
            XCTAssertEqual(lists, c.lists, c.name)
        }
    }

    /// 2026-10-08: lists inside quotes (`quoted`): ["list", [[level, marker, text]…]] or ["paragraph", [line…]] per block.
    func testTheSharedQuotedLists() throws {
        let url = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("shared/lists.json")
        let fixture = try JSONDecoder().decode(Fixture.self, from: Data(contentsOf: url))
        XCTAssertGreaterThan(fixture.quoted.count, 10)
        for c in fixture.quoted {
            let blocks = BodyTokenizer.parseBlocks(c.body)
            XCTAssertEqual(blocks.map(kind), c.blocks, c.name)
            let quotes = blocks.compactMap { block -> JSONValue? in
                guard case .quote(let inner) = block else { return nil }
                return .array(inner.map { block -> JSONValue in
                    switch block {
                    case .list(_, _, let items):
                        return .array([.string("list"), .array(items.map {
                            .array([.number(Double($0.level)), .string($0.marker), .string(CanvasMarkdownFixtureTests.plain($0.tokens))])
                        })])
                    case .paragraph(let lines):
                        return .array([.string("paragraph"), .array(lines.map { .string(CanvasMarkdownFixtureTests.plain($0)) })])
                    default:
                        return .string(kind(block))
                    }
                })
            }
            XCTAssertEqual(JSONValue.array(quotes), c.quotes, c.name)
        }
    }
}

final class BodyTokenizerTests: XCTestCase {
    func testInlineSubsetMentionsLinksAndNewlines() {
        let body = "hi *bold* and _it_ `code` <@00000000-0000-7000-8000-000000000001> <!channel>\nhttps://example.com/x?y=1 done"
        XCTAssertEqual(BodyTokenizer.tokenize(body), [
            .text("hi "), .bold("bold"), .text(" and "), .italic("it"), .text(" "), .code("code"), .text(" "),
            .mention("00000000-0000-7000-8000-000000000001"), .text(" "), .mentionAll("channel"), .newline,
            .link("https://example.com/x?y=1"), .text(" done"),
        ])
    }

    func testCodeBlocksAndUnmatchedMarkers() {
        XCTAssertEqual(BodyTokenizer.tokenize("```\nlet *x* = 1\n```"), [.codeBlock("let *x* = 1")])
        XCTAssertEqual(BodyTokenizer.tokenize("```py\nprint(1)\n```"), [.codeBlock("print(1)", lang: "py")])
        XCTAssertEqual(BodyTokenizer.tokenize("<script>alert(1)</script>"), [.text("<script>alert(1)</script>")])
        XCTAssertEqual(BodyTokenizer.tokenizeInline("**both** ~~gone~~ [docs](https://example.com/d) 2 * 3"), [
            .bold("both"), .text(" "), .strike("gone"), .text(" "), .link("https://example.com/d", label: "docs"), .text(" 2 * 3"),
        ])
    }

    func testBlocksQuotesListsAndFences() {
        let body = ["plan:", "- one **strong**", "- two", "  - nested", "1. first", "2. second", "> quoted _q_", "> more", "```ts", "const x = 1;", "```", "tail"].joined(separator: "\n")
        let blocks = BodyTokenizer.parseBlocks(body)
        XCTAssertEqual(blocks.count, 6)
        XCTAssertEqual(blocks[0], .paragraph([[.text("plan:")]]))
        XCTAssertEqual(blocks[1], .list(ordered: false, start: 1, items: [
            BodyListItem(level: 0, tokens: [.text("one "), .bold("strong")]),
            BodyListItem(level: 0, tokens: [.text("two")]),
            BodyListItem(level: 1, marker: "◦", tokens: [.text("nested")]),
        ]))
        XCTAssertEqual(blocks[2], .list(ordered: true, start: 1, items: [
            BodyListItem(level: 0, ordered: true, number: 1, marker: "1.", tokens: [.text("first")]),
            BodyListItem(level: 0, ordered: true, number: 2, marker: "2.", tokens: [.text("second")]),
        ]))
        XCTAssertEqual(blocks[3], .quote([.paragraph([[.text("quoted "), .italic("q")], [.text("more")]])]))
        XCTAssertEqual(blocks[4], .codeBlock("const x = 1;", lang: "ts"))
        XCTAssertEqual(blocks[5], .paragraph([[.text("tail")]]))
        XCTAssertEqual(BodyTokenizer.parseBlocks("```\nopen"), [.paragraph([[.text("```")], [.text("open")]])])
        XCTAssertEqual(BodyTokenizer.parseBlocks("# Title\n## Sub **b**\n#### Four\n##### not"), [
            .heading(1, [.text("Title")]), .heading(2, [.text("Sub "), .bold("b")]), .heading(4, [.text("Four")]), .paragraph([[.text("##### not")]]),
        ])
    }

    func testIsoDatesWithMicroseconds() {
        XCTAssertNotNil(parseIsoDate("2026-09-25T13:00:00.123456Z"))
        XCTAssertNotNil(parseIsoDate("2026-09-25T13:00:00Z"))
        XCTAssertNotNil(parseIsoDate("2026-09-25T13:00:00.5+00:00"))
    }

    func testGroupMentionTokens() {
        XCTAssertEqual(BodyTokenizer.tokenize("<@group:00000000-0000-7000-8000-00000000000a> and <@00000000-0000-7000-8000-000000000001>"), [
            .mentionGroup("00000000-0000-7000-8000-00000000000a"), .text(" and "), .mention("00000000-0000-7000-8000-000000000001"),
        ])
    }

    func testTablesWithAlignmentEscapesAndRaggedRows() {  // M15g
        let body = "予定:\n| 項目 | 担当 | 期限 |\n| :--- | :-: | ---: |\n| API | <@01234567-89ab-cdef-0123-456789abcdef> | 10/2 |\n| a \\| b | **UI** |\n| x | y | z | extra |\n後書き"
        let blocks = BodyTokenizer.parseBlocks(body)
        XCTAssertEqual(blocks.count, 3)
        guard case .table(let align, let header, let rows) = blocks[1] else { return XCTFail("no table: \(blocks)") }
        XCTAssertEqual(align, [.left, .center, .right])
        XCTAssertEqual(header, [[.text("項目")], [.text("担当")], [.text("期限")]])
        XCTAssertEqual(rows.count, 3)
        XCTAssertEqual(rows[0][1], [.mention("01234567-89ab-cdef-0123-456789abcdef")])
        XCTAssertEqual(rows[1][0], [.text("a | b")])
        XCTAssertEqual(rows[1][1], [.bold("UI")])
        XCTAssertEqual(rows[1][2], [])
        XCTAssertEqual(rows[2].count, 3)
        // Without a matching separator the pipes are text.
        if case .paragraph = BodyTokenizer.parseBlocks("a | b\nc | d")[0] {} else { XCTFail("expected a paragraph") }
        XCTAssertEqual(BodyTokenizer.parseBlocks("| a | b |\n| --- |").count, 1)
        XCTAssertEqual(Timeline.excerpt("| 項目 | 担当 |\n| --- | --- |\n| API | 田中 |", attachments: [], users: [:]), "項目 担当 API 田中")
    }

    /// The one-line excerpt matches the web and Android (parity audit 2026-09-29): italics and links keep their text,
    /// and it stops at 80 characters.
    func testExcerptDropsItalicsAndLinkMarkersAndStopsAtEighty() {
        XCTAssertEqual(Timeline.excerpt("*強調* と _斜体_ と [資料](https://example.com/a)", attachments: [], users: [:]), "強調 と 斜体 と 資料")
        let long = String(repeating: "あ", count: 100)
        let excerpt = Timeline.excerpt(long, attachments: [], users: [:])
        XCTAssertEqual(excerpt.count, 80)
        XCTAssertTrue(excerpt.hasSuffix("…"))
    }

    /// M28d: keyword pieces, case-insensitive, the longest keyword first, the rest of the text kept.
    func testKeywordPiecesCutTheTextWhereTheKeywordsAre() {
        let pieces = NotifyKeywords.pieces("Deadline は来週。deadline extension は無し", ["deadline", "deadline extension"])
        XCTAssertEqual(pieces.map(\.text), ["Deadline", " は来週。", "deadline extension", " は無し"])
        XCTAssertEqual(pieces.map(\.hit), [true, false, true, false])
        XCTAssertEqual(NotifyKeywords.pieces("plain", nil).map(\.hit), [false])
        XCTAssertEqual(NotifyKeywords.pieces("plain", [" "]).map(\.text), ["plain"])
    }

    /// A message without text says what was sent (tester, 2026-09-30); the same words as the server's push.
    func testExcerptOfAMessageWithoutTextSaysWhatWasSent() {
        func files(_ types: String...) -> [AttachmentOut] {
            types.enumerated().map { AttachmentOut(id: "\($0.offset)", filename: "f", contentType: $0.element, sizeBytes: 1, width: nil, height: nil,
                                                   hasThumbnail: false, status: "attached", createdAt: "") }
        }
        XCTAssertEqual(Timeline.excerpt("", attachments: [], users: [:]), "")
        XCTAssertEqual(Timeline.excerpt("", attachments: files("image/png"), users: [:]), "画像を送信しました")
        XCTAssertEqual(Timeline.excerpt("", attachments: files("image/png", "image/jpeg", "image/heic"), users: [:]), "画像を 3 枚送信しました")
        XCTAssertEqual(Timeline.excerpt("", attachments: files("video/mp4"), users: [:]), "動画を送信しました")
        XCTAssertEqual(Timeline.excerpt("", attachments: files("video/mp4", "video/quicktime"), users: [:]), "動画を 2 本送信しました")
        XCTAssertEqual(Timeline.excerpt("", attachments: files("application/pdf"), users: [:]), "ファイルを送信しました")
        XCTAssertEqual(Timeline.excerpt("", attachments: files("image/png", "video/mp4"), users: [:]), "ファイルを 2 件送信しました")
        XCTAssertEqual(Timeline.excerpt("写真です", attachments: files("image/png"), users: [:]), "写真です")
    }
}

/// 2026-10-06: smart punctuation out of code before sending (apps/shared/composer-code-punctuation.json, as Android's
/// ComposerCodePunctuationTest reads it).
final class StraightenCodeTests: XCTestCase {
    private struct Fixture: Decodable {
        struct Case: Decodable { let name: String; let input: String; let output: String }
        let cases: [Case]
    }

    func testTheSharedCases() throws {
        let url = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("shared/composer-code-punctuation.json")
        let fixture = try JSONDecoder().decode(Fixture.self, from: Data(contentsOf: url))
        XCTAssertFalse(fixture.cases.isEmpty)
        for c in fixture.cases {
            XCTAssertEqual(BodyTokenizer.straightenCode(c.input), c.output, c.name)
        }
    }

    func testTheCodeStillRendersAsCode() {
        XCTAssertEqual(BodyTokenizer.tokenizeInline(BodyTokenizer.straightenCode("`it’s` “x”")), [.code("it's"), .text(" “x”")])
    }
}

/// TeX math (apps/shared/math.json, as the desktop's math.test.ts and Android's MathTest read it): `$…$` inline and
/// `$$…$$` display, prices, escapes and code left alone; one-line text keeps the source.
final class MathFixtureTests: XCTestCase {
    private struct Fixture: Decodable {
        struct Inline: Decodable { let name: String; let line: String; let tokens: [[String]]; let plain: String }
        struct Blocks: Decodable { let name: String; let body: String; let blocks: [[String]] }
        let inline: [Inline]
        let blocks: [Blocks]
    }

    private func simple(_ tokens: [BodyToken]) -> [[String]] {
        tokens.map { token in
            switch token {
            case .math(let tex, let display): return display ? ["math", tex, "display"] : ["math", tex]
            case .link(let url, let label): return label.map { ["link", url, $0] } ?? ["link", url]
            case .text(let s): return ["text", s]
            case .bold(let s): return ["bold", s]
            case .italic(let s): return ["italic", s]
            case .strike(let s): return ["strike", s]
            case .code(let s): return ["code", s]
            case .codeBlock(let s, _): return ["codeblock", s]
            case .mention(let id): return ["mention", id]
            case .mentionGroup(let id): return ["mention_group", id]
            case .mentionAll(let target): return ["mention_all", target]
            case .newline: return ["newline"]
            case .highlight(let text, let color): return color.map { ["highlight", text, $0] } ?? ["highlight", text]
            case .date(let value): return ["date", value]
            case .color(let name, let inner): return ["color", name] + simple(inner).map { $0.joined(separator: "|") }
            }
        }
    }

    private func kind(_ block: BodyBlock) -> [String] {
        switch block {
        case .math(let tex): ["math", tex]
        case .heading: ["heading"]
        case .paragraph: ["paragraph"]
        case .quote: ["quote"]
        case .list: ["list"]
        case .codeBlock: ["codeblock"]
        case .table: ["table"]
        case .task: ["task"]
        case .image: ["image"]
        case .rule: ["hr"]
        case .callout: ["callout"]
        case .toggle: ["toggle"]
        case .embed: ["embed"]
        case .bookmark: ["bookmark"]
        case .toc: ["toc"]
        case .file: ["file"]
        }
    }

    func testTheSharedCases() throws {
        let url = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("shared/math.json")
        let fixture = try JSONDecoder().decode(Fixture.self, from: Data(contentsOf: url))
        XCTAssertGreaterThan(fixture.inline.count, 20)
        XCTAssertGreaterThan(fixture.blocks.count, 10)
        for c in fixture.inline {
            XCTAssertEqual(simple(BodyTokenizer.tokenizeInline(c.line)), c.tokens, c.name)
            XCTAssertEqual(simple(BodyTokenizer.tokenize(c.line)), c.tokens, "\(c.name) (whole body)")
            XCTAssertEqual(Timeline.plainText(c.line, limit: 200), c.plain, "\(c.name) (plain)")
        }
        for c in fixture.blocks {
            XCTAssertEqual(BodyTokenizer.parseBlocks(c.body).map(kind), c.blocks, c.name)
            XCTAssertEqual(BodyTokenizer.parseBlocks(c.body, canvas: true).map(kind), c.blocks, "\(c.name) (canvas)")
        }
    }

    func testAFormulaOverTheLimitStaysText() {
        let long = String(repeating: "x", count: BodyTokenizer.mathMaxLength + 1)
        XCTAssertEqual(simple(BodyTokenizer.tokenizeInline("$" + long + "$")), [["text", "$" + long + "$"]])
        XCTAssertEqual(BodyTokenizer.parseBlocks("$$" + long + "$$").map(kind), [["paragraph"]])
    }

    @MainActor
    func testSwiftMathDrawsAFormulaAndRefusesABrokenOne() {
        let drawn = MathRender.render(#"\frac{a}{b} + x_1^2"#, fontSize: 17, display: false)
        XCTAssertNotNil(drawn)
        XCTAssertGreaterThan(drawn?.image.size.width ?? 0, 10)
        XCTAssertGreaterThan(drawn?.descent ?? 0, 0)
        XCTAssertNil(MathRender.render(#"\frac{1}{"#, fontSize: 17, display: false))
    }
}
