import Foundation

/// Pure text helpers of the canvas (CANVAS.md §4.4 / §5), the same as the desktop's (apps/desktop/src/ui/canvasText.ts
/// and composerEdit.ts): ticking a task line, keeping the caret where it was when the body is replaced by the server's
/// merged one, the outline, the editor's toolbar edits, and one heading's section (the phone's section editing).
/// apps/shared/canvas_markdown.json holds the cases the three clients share. Offsets are UTF-16 (NSString, UITextView
/// and JavaScript count the same way).
enum CanvasText {
    /// A task line, as the server counts it (server/app/modules/canvases/service.py TASK_LINE).
    static let taskLine = try! NSRegularExpression(pattern: #"^([ \t]*)[-*] \[([ xX])\](?: (.*))?$"#)

    /// The server's limit on a canvas title (`canvases.title varchar(200)`, characters = Unicode scalars).
    static let titleMax = 200

    /// The name typed when creating a canvas (2026-11-03), as sent: trimmed and cut to the limit; empty → nil (the
    /// template's title or 「無題のキャンバス」, the server's default).
    static func createTitle(_ typed: String) -> String? {
        let trimmed = typed.trimmingCharacters(in: .whitespacesAndNewlines)
        let cut = String(String.UnicodeScalarView(trimmed.unicodeScalars.prefix(titleMax)))
            .trimmingCharacters(in: .whitespacesAndNewlines)
        return cut.isEmpty ? nil : cut
    }

    /// The text and a selection in it (UTF-16 offsets).
    struct EditState: Equatable {
        var text: String
        var start: Int
        var end: Int
    }

    // MARK: ticks

    /// The body with the task on `line` (0-based) ticked or unticked (`done` nil: flipped); nil when that line is not a
    /// task (any more). Only the box changes, so a member who may only tick (§4.7) sends a body the server accepts.
    static func toggleTaskLine(_ body: String, line: Int, done: Bool? = nil) -> String? {
        var lines = body.components(separatedBy: "\n")
        guard line >= 0, line < lines.count else { return nil }
        let current = lines[line] as NSString
        guard let match = taskLine.firstMatch(in: current as String, range: NSRange(location: 0, length: current.length)) else { return nil }
        let indent = match.range(at: 1).length
        let wasDone = current.substring(with: match.range(at: 2)) != " "
        let next = done ?? !wasDone
        if next == wasDone { return body }
        let box = indent + 3 // "- [" then the mark
        lines[line] = current.replacingCharacters(in: NSRange(location: box, length: 1), with: next ? "x" : " ")
        return lines.joined(separator: "\n")
    }

    /// Task counts as the server makes them for a list (the 「3/8」 beside a canvas).
    static func taskProgress(total: Int, done: Int) -> String? { total > 0 ? "\(done)/\(total)" : nil }

    // MARK: images (M58, §4.10)

    /// The server binds at most this many attachments to one canvas (too_many_canvas_images).
    static let maxImages = 100

    /// M156: an image's fragment after the id (`#w=60`) too, as the server counts it (it does not look past the id).
    private static let attachmentRef = try! NSRegularExpression(
        pattern: #"\(attachment:([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})(?:#[^)\s]*)?\)"#)

    /// The distinct attachments a body names (`attachment:<id>`, as the server counts them when it binds).
    static func attachmentRefs(_ body: String) -> Set<String> {
        let ns = body as NSString
        return Set(attachmentRef.matches(in: body, range: NSRange(location: 0, length: ns.length)).map { ns.substring(with: $0.range(at: 1)).lowercased() })
    }

    /// An image `![alt](attachment:<id>)` on a line of its own at the caret (replacing a selection); the caret goes on the
    /// line below it (the desktop's insertImageLine).
    static func insertImageLine(_ state: EditState, attachmentId: String, alt: String = "") -> EditState {
        let ns = state.text as NSString
        let start = min(max(state.start, 0), ns.length)
        let end = min(max(state.end, start), ns.length)
        let before = ns.substring(to: start)
        let after = ns.substring(from: end)
        let lead = before.isEmpty || before.hasSuffix("\n") ? "" : "\n"
        let trail = after.hasPrefix("\n") ? "" : "\n"
        let cleanAlt = alt.replacingOccurrences(of: "]", with: " ").replacingOccurrences(of: "\n", with: " ")
        let line = "![\(cleanAlt)](attachment:\(attachmentId))"
        let caret = (before as NSString).length + (lead as NSString).length + (line as NSString).length + 1
        return EditState(text: before + lead + line + trail + after, start: caret, end: caret)
    }

    // MARK: the caret

    /// Where the caret goes when the editor's text changes from `before` to `after` under it (a merge brought someone
    /// else's edits, CANVAS.md §24): before the first difference it stays; after the last one it keeps its distance from
    /// the end. Inside the changed stretch it follows its own line through the lines both texts keep (a line diff). A line
    /// that changed itself (someone typed on it too) is matched to its new form and the caret follows the characters both
    /// keep, so it stays where it was typing instead of jumping to the end of the whole change (another person's line). A
    /// line that is gone puts it at the end of the line before; a line rewritten as a whole, at the end of the new line.
    /// The same rule on the three clients (apps/shared/canvas_markdown.json `caret`; the desktop's canvasText.ts).
    /// Offsets are UTF-16 units.
    static func preserveCaret(_ before: String, _ after: String, _ caret: Int) -> Int {
        let a = Array(before.utf16), b = Array(after.utf16)
        if a == b { return min(caret, b.count) }
        let (prefix, suffix) = commonEnds(a, b)
        if caret <= prefix { return caret }
        if caret >= a.count - suffix { return max(0, b.count - (a.count - caret)) }
        let beforeLines = splitLines(a)
        let afterLines = splitLines(b)
        var line = 0
        var lineStart = 0
        for index in 0..<caret where a[index] == newline {
            line += 1
            lineStart = index + 1
        }
        let column = caret - lineStart
        func offset(_ k: Int) -> Int {
            var at = 0
            for n in 0..<k { at += afterLines[n].count + 1 }
            return at
        }
        let (p, s) = commonEnds(beforeLines, afterLines)
        if line < p { return offset(line) + column }
        if line >= beforeLines.count - s { return offset(line + afterLines.count - beforeLines.count) + column }
        let midBefore = Array(beforeLines[p..<(beforeLines.count - s)])
        let midAfter = Array(afterLines[p..<(afterLines.count - s)])
        let i = line - p
        var prev = (-1, -1)
        var next = (midBefore.count, midAfter.count)
        for (x, y) in keptPairs(midBefore, midAfter) {
            if x == i { return offset(p + y) + column }
            if x < i {
                prev = (x, y)
            } else {
                next = (x, y)
                break
            }
        }
        let gapBefore = next.0 - prev.0 - 1
        let gapAfter = next.1 - prev.1 - 1
        if gapAfter <= 0 {
            // The caret's line went: the end of the line before it (or the start).
            let k = p + prev.1
            return k < 0 ? 0 : offset(k) + afterLines[k].count
        }
        var k = prev.1 + 1 + (i - prev.0 - 1)
        if gapBefore != gapAfter {
            // The new line most like the caret's (most characters kept at its ends), nearest to the same place in the gap.
            let own = beforeLines[line]
            let place = Double(i - prev.0 - 1) / Double(max(1, gapBefore))
            var bestScore = -1
            var bestDistance = Double.infinity
            for j in (prev.1 + 1)..<next.1 {
                let (x, y) = commonEnds(own, midAfter[j])
                let distance = abs(Double(j - prev.1 - 1) / Double(max(1, gapAfter)) - place)
                if x + y > bestScore || (x + y == bestScore && distance < bestDistance) {
                    k = j
                    bestScore = x + y
                    bestDistance = distance
                }
            }
        }
        return offset(p + k) + caretInLine(beforeLines[line], afterLines[p + k], column)
    }

    private static let newline = UInt16(UInt8(ascii: "\n"))

    /// The lines of a text as UTF-16 units (as `split("\n")`: n newlines make n + 1 lines).
    private static func splitLines(_ units: [UInt16]) -> [[UInt16]] {
        units.split(separator: newline, omittingEmptySubsequences: false).map(Array.init)
    }

    /// The lengths of the common start and end of two sequences, not overlapping.
    private static func commonEnds<T: Equatable>(_ a: [T], _ b: [T]) -> (Int, Int) {
        let maxCommon = min(a.count, b.count)
        var prefix = 0
        while prefix < maxCommon && a[prefix] == b[prefix] { prefix += 1 }
        var suffix = 0
        while suffix < maxCommon - prefix && a[a.count - 1 - suffix] == b[b.count - 1 - suffix] { suffix += 1 }
        return (prefix, suffix)
    }

    /// Past this many cells (a × b) the diff is not run; what lies between is taken as replaced.
    private static let caretDiffCells = 250_000

    /// The pairs (index in a, index in b) of a longest common subsequence, in order.
    private static func keptPairs<T: Equatable>(_ a: [T], _ b: [T]) -> [(Int, Int)] {
        let n = a.count, m = b.count
        if n == 0 || m == 0 || n * m > caretDiffCells { return [] }
        let width = m + 1
        var table = [UInt32](repeating: 0, count: (n + 1) * width)
        for i in stride(from: n - 1, through: 0, by: -1) {
            for j in stride(from: m - 1, through: 0, by: -1) {
                table[i * width + j] = a[i] == b[j] ? table[(i + 1) * width + j + 1] + 1 : max(table[(i + 1) * width + j], table[i * width + j + 1])
            }
        }
        var pairs: [(Int, Int)] = []
        var i = 0, j = 0
        while i < n && j < m {
            if a[i] == b[j] {
                pairs.append((i, j))
                i += 1
                j += 1
            } else if table[(i + 1) * width + j] >= table[i * width + j + 1] {
                i += 1
            } else {
                j += 1
            }
        }
        return pairs
    }

    /// The caret's column in a line that changed: through the characters both keep (the last one before it).
    private static func caretInLine(_ before: [UInt16], _ after: [UInt16], _ column: Int) -> Int {
        let (p, s) = commonEnds(before, after)
        if column <= p { return column }
        if column >= before.count - s { return after.count - (before.count - column) }
        let pairs = keptPairs(Array(before[p..<(before.count - s)]), Array(after[p..<(after.count - s)]))
        if pairs.isEmpty { return after.count - s } // rewritten as a whole: after the new text
        var at = p
        for (i, j) in pairs {
            if p + i < column { at = p + j + 1 } else { break }
        }
        return at
    }

    // MARK: the outline

    struct OutlineEntry: Equatable, Identifiable {
        let level: Int
        let text: String
        let line: Int
        var id: Int { line }
    }

    /// The headings of a body, for the outline of a long canvas or page and the `[[toc]]` block. M156
    /// (apps/shared/canvas_markdown.json `m156.outline`, the desktop's canvasText.outline): the headings the reader draws —
    /// at any depth in callouts and toggles, and toggle headings (`::: toggle ## 見出し`, their opener's line) — never in
    /// code, quotes or lists; the text as the reader sees it. Before, a line pattern (it lost the headings after an
    /// unclosed ```). Once per body (the editor asks for the caret's heading as it moves).
    static func outline(_ body: String) -> [OutlineEntry] {
        let key = body as NSString
        if let hit = outlineCache.object(forKey: key) { return hit.entries }
        var entries: [OutlineEntry] = []
        func walk(_ blocks: [BodyLinedBlock]) {
            for entry in blocks {
                switch entry.block {
                case .heading(let level, let tokens):
                    entries.append(OutlineEntry(level: level, text: visibleText(tokens), line: entry.line))
                case .toggle(let title, let heading, let inner):
                    if let heading { entries.append(OutlineEntry(level: heading, text: visibleText(title), line: entry.line)) }
                    walk(inner)
                case .callout(_, _, let inner):
                    walk(inner)
                default:
                    break
                }
            }
        }
        walk(BodyTokenizer.parseLinedBlocks(body, canvas: true).map { BodyLinedBlock(block: $0.block, line: $0.line) })
        outlineCache.setObject(Outline(entries), forKey: key, cost: key.length)
        return entries
    }

    private final class Outline {
        let entries: [OutlineEntry]
        init(_ entries: [OutlineEntry]) { self.entries = entries }
    }

    private static let outlineCache: NSCache<NSString, Outline> = {
        let cache = NSCache<NSString, Outline>()
        cache.countLimit = 8
        return cache
    }()

    /// What a reader sees of inline tokens as one line (a link's label, emphasis and highlights without their marks; the
    /// editor's stand-ins gone).
    static func visibleText(_ tokens: [BodyToken]) -> String {
        let text = tokens.map { $0 == .newline ? " " : BodyTokenizer.inlineText($0) }.joined()
        return CanvasMarkers.stripStandIns(text).trimmingCharacters(in: .whitespaces)
    }

    /// M156: the toggles a heading on `line` is inside (their openers' lines, outermost first): the outline and `[[toc]]`
    /// open them before scrolling to it.
    static func togglesAround(_ body: String, line: Int) -> [Int] {
        func path(_ blocks: [BodyLinedBlock]) -> [Int]? {
            for entry in blocks {
                switch entry.block {
                case .heading where entry.line == line:
                    return []
                case .toggle(_, _, let inner):
                    if entry.line == line { return [] }
                    if let inside = path(inner) { return [entry.line] + inside }
                case .callout(_, _, let inner):
                    if entry.line == line { return [] }
                    if let inside = path(inner) { return inside }
                default:
                    break
                }
            }
            return nil
        }
        return path(BodyTokenizer.parseLinedBlocks(body, canvas: true).map { BodyLinedBlock(block: $0.block, line: $0.line) }) ?? []
    }

    /// The line holding UTF-16 offset `offset` (0-based).
    static func lineIndex(_ text: String, at offset: Int) -> Int {
        let ns = text as NSString
        let end = max(0, min(offset, ns.length))
        return ns.substring(to: end).components(separatedBy: "\n").count - 1
    }

    /// M73 (§18.2): the heading the caret (a UTF-16 offset) is under — the `section` of `canvas_presence`; nil above the
    /// first heading.
    static func sectionAt(_ text: String, caret: Int) -> String? {
        let line = lineIndex(text, at: caret)
        return outline(text).last { $0.line <= line }?.text
    }

    // MARK: sections (§5 「見出しごとの「このセクションを編集」」)

    /// The section of the heading on `headingLine`: from that line up to the next heading of the same or a higher level
    /// (outside code fences), without the newline before it. nil when the line is not a heading.
    static func section(_ body: String, headingLine line: Int) -> NSRange? {
        let heads = outline(body)
        guard let head = heads.first(where: { $0.line == line }) else { return nil }
        let next = heads.first { $0.line > line && $0.level <= head.level }
        let lines = body.components(separatedBy: "\n")
        let start = lineOffset(lines, line)
        let end = next.map { lineOffset(lines, $0.line) - 1 } ?? (body as NSString).length
        return NSRange(location: start, length: max(0, end - start))
    }

    /// Where a section went when the body changed under it (someone else's edits merged in): its heading line found
    /// again (the copy nearest to where it would have moved), up to the line that followed it before (the next heading),
    /// so lines others added at its end belong to it; failing that, both ends move as a caret would.
    static func relocateSection(_ before: String, _ after: String, _ range: NSRange) -> NSRange {
        if before == after { return range }
        let a = before as NSString, b = after as NSString
        let beforeLines = before.components(separatedBy: "\n")
        let afterLines = after.components(separatedBy: "\n")
        let startLine = a.substring(to: min(range.location, a.length)).components(separatedBy: "\n").count - 1
        let heading = beforeLines[min(startLine, beforeLines.count - 1)]
        let endOffset = min(range.location + range.length, a.length)
        let followingLine: String? = endOffset < a.length ? beforeLines[a.substring(to: endOffset + 1).components(separatedBy: "\n").count - 1] : nil
        // The heading line again, nearest to where it would have moved.
        let moved = preserveCaret(before, after, range.location)
        let movedLine = b.substring(to: min(moved, b.length)).components(separatedBy: "\n").count - 1
        var newStartLine = -1
        for (k, line) in afterLines.enumerated() where line == heading {
            if newStartLine == -1 || abs(k - movedLine) < abs(newStartLine - movedLine) { newStartLine = k }
        }
        if newStartLine == -1 { newStartLine = movedLine }
        let start = lineOffset(afterLines, newStartLine)
        var end: Int
        if let followingLine {
            if let k = afterLines.indices.first(where: { $0 > newStartLine && afterLines[$0] == followingLine }) {
                end = lineOffset(afterLines, k) - 1
            } else {
                end = preserveCaret(before, after, endOffset)
            }
        } else {
            end = b.length
        }
        end = min(max(end, start), b.length)
        return NSRange(location: start, length: end - start)
    }

    /// `body` with `range` replaced by `text`.
    static func replacing(_ body: String, _ range: NSRange, with text: String) -> String {
        (body as NSString).replacingCharacters(in: range, with: text)
    }

    static func slice(_ body: String, _ range: NSRange) -> String {
        let ns = body as NSString
        let location = min(range.location, ns.length)
        return ns.substring(with: NSRange(location: location, length: min(range.length, ns.length - location)))
    }

    // MARK: the editor's toolbar

    /// The caret's line (or the selected lines) as a heading of `level`; the same level again makes it text.
    static func setHeading(_ state: EditState, level: Int) -> EditState {
        let ns = state.text as NSString
        let (lineStart, lineEnd) = selectedLines(ns, state.start, state.end)
        let lines = ns.substring(with: NSRange(location: lineStart, length: lineEnd - lineStart)).components(separatedBy: "\n")
        let marker = String(repeating: "#", count: level) + " "
        let same = lines.allSatisfy { $0.hasPrefix(marker) }
        let next = lines.map { line -> String in
            let bare = line.replacingOccurrences(of: #"^#{1,4}\s+"#, with: "", options: .regularExpression)
            return same ? bare : marker + bare
        }
        let joined = next.joined(separator: "\n")
        let firstDelta = (next[0] as NSString).length - (lines[0] as NSString).length
        let text = ns.replacingCharacters(in: NSRange(location: lineStart, length: lineEnd - lineStart), with: joined)
        return EditState(text: text, start: max(lineStart, state.start + firstDelta),
                         end: state.end + (joined as NSString).length - (lineEnd - lineStart))
    }

    /// The selected lines as tasks ("- [ ] "; a bullet becomes one), or back to text when they all are tasks already.
    static func toggleTasks(_ state: EditState) -> EditState {
        let ns = state.text as NSString
        let (lineStart, lineEnd) = selectedLines(ns, state.start, state.end)
        let lines = ns.substring(with: NSRange(location: lineStart, length: lineEnd - lineStart)).components(separatedBy: "\n")
        let all = lines.allSatisfy { isTask($0) }
        let next = lines.map { line -> String in
            if all { return line.replacingOccurrences(of: #"^(\s*)[-*] \[[ xX]\] ?"#, with: "$1", options: .regularExpression) }
            if isTask(line) { return line }
            let bare = line as NSString
            let indent = line.prefix { $0 == " " || $0 == "\t" }
            var rest = bare.substring(from: (String(indent) as NSString).length)
            if let bullet = rest.range(of: #"^[-*•]\s+"#, options: .regularExpression) { rest.removeSubrange(bullet) }
            return "\(indent)- [ ] \(rest)"
        }
        let joined = next.joined(separator: "\n")
        let firstDelta = (next[0] as NSString).length - (lines[0] as NSString).length
        let text = ns.replacingCharacters(in: NSRange(location: lineStart, length: lineEnd - lineStart), with: joined)
        return EditState(text: text, start: max(lineStart, state.start + firstDelta),
                         end: max(lineStart, state.end + (joined as NSString).length - (lineEnd - lineStart)))
    }

    /// Every selected line (or the caret's) prefixed with `marker`; if all have it already, it comes off.
    static func toggleLinePrefix(_ state: EditState, marker: String) -> EditState {
        let ns = state.text as NSString
        let (lineStart, lineEnd) = selectedLines(ns, state.start, state.end)
        let lines = ns.substring(with: NSRange(location: lineStart, length: lineEnd - lineStart)).components(separatedBy: "\n")
        let allHave = lines.allSatisfy { $0.hasPrefix(marker) }
        let length = (marker as NSString).length
        let next = lines.map { allHave ? ($0 as NSString).substring(from: length) : marker + $0 }.joined(separator: "\n")
        let delta = (next as NSString).length - (lineEnd - lineStart)
        let text = ns.replacingCharacters(in: NSRange(location: lineStart, length: lineEnd - lineStart), with: next)
        return EditState(text: text, start: max(lineStart, state.start + (allHave ? -length : length)), end: state.end + delta)
    }

    /// Wrap the selection with markers, or unwrap it when it is wrapped already; no selection puts an empty pair.
    static func toggleWrap(_ state: EditState, _ mark: String) -> EditState {
        let ns = state.text as NSString
        let length = (mark as NSString).length
        let selected = ns.substring(with: NSRange(location: state.start, length: state.end - state.start))
        let before = ns.substring(to: state.start), after = ns.substring(from: state.end)
        if before.hasSuffix(mark) && after.hasPrefix(mark) {
            let text = (before as NSString).substring(to: (before as NSString).length - length) + selected + (after as NSString).substring(from: length)
            return EditState(text: text, start: state.start - length, end: state.end - length)
        }
        if selected.hasPrefix(mark) && selected.hasSuffix(mark) && (selected as NSString).length >= 2 * length {
            let inner = (selected as NSString).substring(with: NSRange(location: length, length: (selected as NSString).length - 2 * length))
            return EditState(text: before + inner + after, start: state.start, end: state.start + (inner as NSString).length)
        }
        return EditState(text: before + mark + selected + mark + after, start: state.start + length, end: state.end + length)
    }

    /// A Markdown link around the selection (or 「リンク」), with its URL part selected.
    static func insertLink(_ state: EditState, url: String = "https://") -> EditState {
        let ns = state.text as NSString
        var selected = ns.substring(with: NSRange(location: state.start, length: state.end - state.start))
        if selected.isEmpty { selected = tr("リンク") }
        let inserted = "[\(selected)](\(url))"
        let urlStart = state.start + (selected as NSString).length + 3
        let text = ns.replacingCharacters(in: NSRange(location: state.start, length: state.end - state.start), with: inserted)
        return EditState(text: text, start: urlStart, end: urlStart + (url as NSString).length)
    }

    /// 「@」 at the caret (after a space when it follows a word), for the mention candidates to take over.
    static func insertMentionMark(_ state: EditState) -> EditState {
        let ns = state.text as NSString
        let previous = state.start > 0 ? ns.substring(with: NSRange(location: state.start - 1, length: 1)) : ""
        let lead = previous.isEmpty || previous.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? "@" : " @"
        let text = ns.replacingCharacters(in: NSRange(location: state.start, length: state.end - state.start), with: lead)
        let caret = state.start + (lead as NSString).length
        return EditState(text: text, start: caret, end: caret)
    }

    /// A rule ("---") on a line of its own between blank lines, after the caret's line; the caret goes below it.
    static func insertRule(_ state: EditState) -> EditState {
        let ns = state.text as NSString
        let newline = ns.range(of: "\n", range: NSRange(location: state.end, length: ns.length - state.end))
        let at = newline.location == NSNotFound ? ns.length : newline.location
        let before = ns.substring(to: at), after = ns.substring(from: at)
        let lead = before.isEmpty ? "" : before.hasSuffix("\n\n") ? "" : before.hasSuffix("\n") ? "\n" : "\n\n"
        let inserted = lead + "---\n\n"
        let rest = after.hasPrefix("\n") ? String(after.dropFirst()) : after
        let caret = (before as NSString).length + (inserted as NSString).length
        return EditState(text: before + inserted + rest, start: caret, end: caret)
    }

    /// M149 (WIKI.md §22.5 / §22.7): a callout on lines of its own — `::: callout 💡`, the selected lines (or an empty
    /// line), `:::` — with the caret at the end of its inside.
    static func insertCallout(_ state: EditState, icon: String = "💡") -> EditState {
        insertContainer(state, opener: "::: callout \(icon)", caretOnOpener: false)
    }

    /// M149: a toggle on lines of its own — `::: toggle `, the selected lines (or an empty line), `:::` — with the caret
    /// after 「toggle 」 for its title.
    static func insertToggle(_ state: EditState) -> EditState {
        insertContainer(state, opener: "::: toggle ", caretOnOpener: true)
    }

    /// The selected lines put inside a container; without a selection an empty one replaces the caret's blank line or
    /// goes below the caret's line.
    private static func insertContainer(_ state: EditState, opener: String, caretOnOpener: Bool) -> EditState {
        let ns = state.text as NSString
        let start = min(max(state.start, 0), ns.length)
        let end = min(max(state.end, start), ns.length)
        var before: String, inner: String, after: String
        if start != end {
            let (lineStart, lineEnd) = selectedLines(ns, start, end)
            before = ns.substring(to: lineStart)
            inner = ns.substring(with: NSRange(location: lineStart, length: lineEnd - lineStart))
            after = ns.substring(from: lineEnd)
        } else {
            let lineStart = lineStartOffset(ns, start), lineEnd = lineEndOffset(ns, start)
            let current = ns.substring(with: NSRange(location: lineStart, length: lineEnd - lineStart))
            inner = ""
            after = ns.substring(from: lineEnd)
            before = current.trimmingCharacters(in: .whitespaces).isEmpty ? ns.substring(to: lineStart) : ns.substring(to: lineEnd) + "\n"
        }
        let head = (before as NSString).length + (opener as NSString).length
        let caret = caretOnOpener ? head : head + 1 + (inner as NSString).length
        return EditState(text: before + opener + "\n" + inner + "\n:::" + after, start: caret, end: caret)
    }

    private static let listLine = try! NSRegularExpression(pattern: #"^(\s*)(?:([-*•])|(\d{1,3})\.)\s(.*)$"#)
    private static let taskItem = try! NSRegularExpression(pattern: #"^(\s*)([-*]) \[[ xX]\](?: (.*))?$"#)
    private static let quoteLine = try! NSRegularExpression(pattern: #"^(>\s?)(.*)$"#)

    /// Return inside a task, list or quote: it goes on on the next line (a task with a new open box, a numbered list
    /// counting up); Return on an empty item ends it instead. nil: Return behaves as usual.
    static func continueStructure(_ state: EditState) -> EditState? {
        let ns = state.text as NSString
        let lineStart = lineStartOffset(ns, state.start)
        let line = ns.substring(with: NSRange(location: lineStart, length: state.start - lineStart))
        let lineNs = line as NSString
        let whole = NSRange(location: 0, length: lineNs.length)
        func group(_ match: NSTextCheckingResult, _ index: Int) -> String? {
            let range = match.range(at: index)
            return range.location == NSNotFound ? nil : lineNs.substring(with: range)
        }
        func endItem() -> EditState {
            EditState(text: ns.replacingCharacters(in: NSRange(location: lineStart, length: state.start - lineStart), with: ""), start: lineStart, end: lineStart)
        }
        func insert(_ inserted: String) -> EditState {
            let caret = state.start + (inserted as NSString).length
            return EditState(text: ns.replacingCharacters(in: NSRange(location: state.start, length: 0), with: inserted), start: caret, end: caret)
        }
        if let task = taskItem.firstMatch(in: line, range: whole) {
            if (group(task, 3) ?? "").trimmingCharacters(in: .whitespaces).isEmpty { return endItem() }
            return insert("\n\(group(task, 1) ?? "")\(group(task, 2) ?? "-") [ ] ")
        }
        if let list = listLine.firstMatch(in: line, range: whole) {
            if (group(list, 4) ?? "").trimmingCharacters(in: .whitespaces).isEmpty { return endItem() }
            let indent = group(list, 1) ?? ""
            if let bullet = group(list, 2) { return insert("\n\(indent)\(bullet) ") }
            return insert("\n\(indent)\((Int(group(list, 3) ?? "0") ?? 0) + 1). ")
        }
        if let quote = quoteLine.firstMatch(in: line, range: whole) {
            if (group(quote, 2) ?? "").trimmingCharacters(in: .whitespaces).isEmpty { return endItem() }
            return insert("\n" + (group(quote, 1) ?? "> "))
        }
        return nil
    }

    // MARK: helpers

    static func isTask(_ line: String) -> Bool {
        taskLine.firstMatch(in: line, range: NSRange(location: 0, length: (line as NSString).length)) != nil
    }

    /// The start of the line holding `offset`.
    static func lineStartOffset(_ text: NSString, _ offset: Int) -> Int {
        guard offset > 0 else { return 0 }
        let found = text.range(of: "\n", options: .backwards, range: NSRange(location: 0, length: min(offset, text.length)))
        return found.location == NSNotFound ? 0 : found.location + 1
    }

    /// The end of the line holding `offset` (its newline, or the end of the text).
    static func lineEndOffset(_ text: NSString, _ offset: Int) -> Int {
        let from = min(max(offset, 0), text.length)
        let found = text.range(of: "\n", range: NSRange(location: from, length: text.length - from))
        return found.location == NSNotFound ? text.length : found.location
    }

    /// The lines a selection touches (a selection ending just after a newline leaves the next line out).
    private static func selectedLines(_ text: NSString, _ start: Int, _ end: Int) -> (Int, Int) {
        (lineStartOffset(text, start), lineEndOffset(text, max(end - 1, start)))
    }

    /// The offset of line `index` (0-based) in `lines` joined with newlines.
    private static func lineOffset(_ lines: [String], _ index: Int) -> Int {
        lines[..<min(index, lines.count)].reduce(0) { $0 + ($1 as NSString).length + 1 }
    }
}

// MARK: - date mentions (M233)

/// M233 (docs/WIKI.md §34.24, CANVAS.md §4.2, apps/shared/inline-format.json `date_mention`): `<@date:2026-12-04>`, or
/// with a time `<@date:2026-12-04T15:00+09:00>` (hours and minutes and the offset it was written in), is a chip in the
/// canvas dialect only (canvases and Docs pages: BodyTokenizer reads the token; messages keep it as text). Only a real
/// date (and time and offset) is one; anything else stays the text it was. Pure functions, as the server's
/// `doctext/dates.py`: the value, what a reader's plain text has of it (`reading`) and the chip's words (`label`),
/// written out by hand from fixed tables (not DateFormatter) so the three clients say exactly the same.
/// The calendar is the proleptic Gregorian one, as Python's `date`: Foundation's Gregorian calendar turns Julian before
/// October 1582, which would move an old date's weekday and leap days.
enum DateMention {
    /// A value as written: its day, and its time with the offset (minutes east of UTC) when it has one.
    struct Value: Equatable {
        let year: Int
        let month: Int
        let day: Int
        let time: Time?
    }

    struct Time: Equatable {
        let hour: Int
        let minute: Int
        let offset: Int
    }

    /// The value's shape (ASCII digits, as the desktop's JavaScript `\d`); `parse` checks the numbers.
    static let valuePattern = #"[0-9]{4}-[0-9]{2}-[0-9]{2}(?:T[0-9]{2}:[0-9]{2}[+-][0-9]{2}:[0-9]{2})?"#
    private static let shape = try! NSRegularExpression(
        pattern: #"^([0-9]{4})-([0-9]{2})-([0-9]{2})(?:T([0-9]{2}):([0-9]{2})([+-])([0-9]{2}):([0-9]{2}))?\z"#)
    private static let token = try! NSRegularExpression(pattern: "<@date:(" + valuePattern + ")>")
    /// A code span as the server's reading skips it (`dates._sub_outside_code`).
    private static let codeSpan = try! NSRegularExpression(pattern: #"(`+)(?:(?!\1).)+?\1"#)

    /// The value of `<@date:value>` when it is a real date (year 0001–9999, the month's days), hour 00–23, minute 00–59
    /// and offset ±00:00–±14:59; nil otherwise.
    static func parse(_ value: String) -> Value? {
        let ns = value as NSString
        guard ns.length <= 22, let match = shape.firstMatch(in: value, range: NSRange(location: 0, length: ns.length)) else { return nil }
        func number(_ index: Int) -> Int? {
            let range = match.range(at: index)
            return range.location == NSNotFound ? nil : Int(ns.substring(with: range))
        }
        guard let year = number(1), let month = number(2), let day = number(3), (1...9999).contains(year), (1...12).contains(month),
              (1...daysIn(year, month)).contains(day) else { return nil }
        guard let hour = number(4) else { return Value(year: year, month: month, day: day, time: nil) }
        guard let minute = number(5), let offsetHours = number(7), let offsetMinutes = number(8),
              hour <= 23, minute <= 59, offsetHours <= 14, offsetMinutes <= 59 else { return nil }
        let sign = ns.substring(with: match.range(at: 6)) == "-" ? -1 : 1
        return Value(year: year, month: month, day: day,
                     time: Time(hour: hour, minute: minute, offset: sign * (offsetHours * 60 + offsetMinutes)))
    }

    /// What a reader's plain text has of a value: `2026-12-04`, with a time `2026-12-04 15:00` (the clock it was written
    /// in); nil when it is not a date.
    static func reading(_ value: String) -> String? {
        guard parse(value) != nil else { return nil }
        let ns = value as NSString
        guard ns.length > 10 else { return value }
        return ns.substring(to: 10) + " " + ns.substring(with: NSRange(location: 11, length: 5))
    }

    /// A line with its date mentions as their readings, code spans kept as written (`reading` in the shared cases):
    /// the phone's excerpts of a page or canvas (search hits, activity rows, a reminder's line).
    static func readable(_ line: String) -> String {
        guard line.contains("<@date:") else { return line }
        let ns = line as NSString
        var out = ""
        var last = 0
        func outside(_ end: Int) {
            guard end > last else { return }
            let piece = ns.substring(with: NSRange(location: last, length: end - last))
            let pieceNs = piece as NSString
            var at = 0
            for match in token.matches(in: piece, range: NSRange(location: 0, length: pieceNs.length)) {
                out += pieceNs.substring(with: NSRange(location: at, length: match.range.location - at))
                out += reading(pieceNs.substring(with: match.range(at: 1))) ?? pieceNs.substring(with: match.range)
                at = match.range.location + match.range.length
            }
            out += pieceNs.substring(from: at)
        }
        for span in codeSpan.matches(in: line, range: NSRange(location: 0, length: ns.length)) {
            outside(span.range.location)
            out += ns.substring(with: span.range)
            last = span.range.location + span.range.length
        }
        outside(ns.length)
        return out
    }

    /// The chip's words for a reader at `now` in `timeZone` whose UI language is `locale` ("ja", "en", "zh-Hans"; any
    /// other reads as Japanese): 昨日 / 今日 / 明日 by the reader's own calendar day, else the month, day and weekday
    /// (12月25日（金）, Fri, Dec 25, 12月25日（周五）) with the year when it is not the reader's current year. A date alone
    /// is never moved between zones; a time is the instant in the reader's zone (its day too), `H:mm` after the day (a
    /// space after a relative word and in English, none after the full-width parenthesis). nil when it is not a date.
    static func label(_ value: String, now: Date, timeZone: TimeZone, locale: String) -> String? {
        guard let parsed = parse(value) else { return nil }
        let language = locale == "en" || locale == "zh-Hans" ? locale : "ja"
        var dayNumber = days(parsed.year, parsed.month, parsed.day)
        var clock: String?
        if let time = parsed.time {
            let instant = dayNumber * 86400 + time.hour * 3600 + time.minute * 60 - time.offset * 60
            let local = instant + timeZone.secondsFromGMT(for: Date(timeIntervalSince1970: TimeInterval(instant)))
            dayNumber = floorDiv(local, 86400)
            let seconds = local - dayNumber * 86400
            clock = "\(seconds / 3600):" + String(format: "%02d", seconds % 3600 / 60)
        }
        let nowSeconds = Int(now.timeIntervalSince1970.rounded(.down))
        let today = floorDiv(nowSeconds + timeZone.secondsFromGMT(for: now), 86400)
        let relative: [String]
        switch language {
        case "en": relative = ["Yesterday", "Today", "Tomorrow"]
        case "zh-Hans": relative = ["昨天", "今天", "明天"]  // i18n-ignore
        default: relative = ["昨日", "今日", "明日"]  // i18n-ignore
        }
        if (-1...1).contains(dayNumber - today) {
            let word = relative[dayNumber - today + 1]
            return clock.map { word + " " + $0 } ?? word
        }
        let (year, month, day) = civil(dayNumber)
        let weekday = ((dayNumber % 7) + 7 + 4) % 7  // 1970-01-01 was a Thursday; 0 = Sunday
        let otherYear = year != civil(today).year
        let date: String
        switch language {
        case "en":
            date = "\(enWeekdays[weekday]), \(enMonths[month - 1]) \(day)" + (otherYear ? ", \(year)" : "")
            return clock.map { date + " " + $0 } ?? date
        case "zh-Hans":
            date = (otherYear ? "\(year)年" : "") + "\(month)月\(day)日（\(zhWeekdays[weekday])）"  // i18n-ignore
        default:
            date = (otherYear ? "\(year)年" : "") + "\(month)月\(day)日（\(jaWeekdays[weekday])）"  // i18n-ignore
        }
        return date + (clock ?? "")
    }

    /// What VoiceOver reads of a chip: the full date (its year and weekday) in the UI language, with the time in the
    /// reader's zone when it has one. nil when it is not a date.
    static func spoken(_ value: String, timeZone: TimeZone, locale: Locale) -> String? {
        guard let parsed = parse(value) else { return nil }
        let formatter = DateFormatter()
        formatter.locale = locale
        formatter.calendar = Calendar(identifier: .gregorian)
        formatter.gregorianStartDate = .distantPast  // proleptic, as `label`
        formatter.dateStyle = .full
        let dayNumber = days(parsed.year, parsed.month, parsed.day)
        guard let time = parsed.time else {
            formatter.timeZone = TimeZone(secondsFromGMT: 0)
            formatter.timeStyle = .none
            return formatter.string(from: Date(timeIntervalSince1970: TimeInterval(dayNumber * 86400 + 43200)))
        }
        formatter.timeZone = timeZone
        formatter.timeStyle = .short
        let instant = dayNumber * 86400 + time.hour * 3600 + time.minute * 60 - time.offset * 60
        return formatter.string(from: Date(timeIntervalSince1970: TimeInterval(instant)))
    }

    private static let jaWeekdays = ["日", "月", "火", "水", "木", "金", "土"]  // i18n-ignore
    private static let zhWeekdays = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"]  // i18n-ignore
    private static let enWeekdays = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
    private static let enMonths = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

    private static func isLeap(_ year: Int) -> Bool { year % 4 == 0 && (year % 100 != 0 || year % 400 == 0) }

    private static func daysIn(_ year: Int, _ month: Int) -> Int {
        switch month {
        case 2: isLeap(year) ? 29 : 28
        case 4, 6, 9, 11: 30
        default: 31
        }
    }

    private static func floorDiv(_ a: Int, _ b: Int) -> Int { a >= 0 ? a / b : -((-a + b - 1) / b) }

    /// Days since 1970-01-01 of a proleptic Gregorian date (H. Hinnant's `days_from_civil`).
    static func days(_ year: Int, _ month: Int, _ day: Int) -> Int {
        let y = month <= 2 ? year - 1 : year
        let era = (y >= 0 ? y : y - 399) / 400
        let yearOfEra = y - era * 400
        let dayOfYear = (153 * (month > 2 ? month - 3 : month + 9) + 2) / 5 + day - 1
        let dayOfEra = yearOfEra * 365 + yearOfEra / 4 - yearOfEra / 100 + dayOfYear
        return era * 146097 + dayOfEra - 719468
    }

    /// The proleptic Gregorian date `days` after 1970-01-01 (`civil_from_days`).
    static func civil(_ days: Int) -> (year: Int, month: Int, day: Int) {
        let z = days + 719468
        let era = (z >= 0 ? z : z - 146096) / 146097
        let dayOfEra = z - era * 146097
        let yearOfEra = (dayOfEra - dayOfEra / 1460 + dayOfEra / 36524 - dayOfEra / 146096) / 365
        let dayOfYear = dayOfEra - (365 * yearOfEra + yearOfEra / 4 - yearOfEra / 100)
        let mp = (5 * dayOfYear + 2) / 153
        let day = dayOfYear - (153 * mp + 2) / 5 + 1
        let month = mp < 10 ? mp + 3 : mp - 9
        return (yearOfEra + era * 400 + (month <= 2 ? 1 : 0), month, day)
    }
}
