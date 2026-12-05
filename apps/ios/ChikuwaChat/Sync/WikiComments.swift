import Foundation
import Observation

/// M227 (docs/WIKI.md §34.11, §34.17): the comment calls the hub makes (ApiClient and the test fakes). A protocol of its
/// own, as ActivityApi: a fake without it (or a server before M226) has no comments.
@MainActor
protocol WikiCommentsApi: AnyObject {
    /// GET /wiki/pages/{id}/comments (both the open and the resolved threads).
    func pageComments(pageId: String) async throws -> CommentsOut
    /// POST /wiki/pages/{id}/comments: a new thread or a reply (201; a retry with the same client id: 200, the same).
    func createComment(pageId: String, _ create: CommentCreate) async throws -> CommentThread
    /// PATCH /wiki/comments/{id} (the author only).
    func editComment(id: String, body: String) async throws -> CommentThread
    /// DELETE /wiki/comments/{id} (the author, or full access; 204 again for one already deleted).
    func deleteComment(id: String) async throws
    /// POST /wiki/comments/{thread_id}/resolve | reopen (edit access, or whoever started it).
    func resolveCommentThread(id: String, resolved: Bool) async throws -> CommentThread
    /// PUT /wiki/pages/{id}/comments/read: the newest comment read (the server never moves it back); the position kept.
    func readComments(pageId: String, readAt: String) async throws -> String
}

// MARK: the words of an anchor (apps/shared/comment-anchors.json)

/// How a comment's quote is compared with text, as the server and the desktop compare it (apps/shared/comment-anchors.json,
/// server/app/core/doctext/anchors.py, apps/desktop/src/ui/commentAnchors.ts): workspace emoji names dropped, each
/// character NFKC-normalised on its own and lower-cased, only letters and digits kept — marks, spaces and line breaks
/// never stop a match.
enum CommentAnchors {
    /// A workspace (or standard) emoji written by name: drawn as a picture, never read as text.
    static let emojiName = try! NSRegularExpression(pattern: ":[a-z0-9][a-z0-9_+-]{1,31}:")
    static let maxQuote = 500
    static let maxContext = 64
    /// §34.3-8: a thread started on a block quotes its first 60 characters.
    static let blockQuote = 60

    /// The loose form of `text` (as scalars) and, for each, where the character it came from starts and ends in `text`.
    static func looseMap(_ text: String) -> (chars: [Unicode.Scalar], start: [String.Index], end: [String.Index]) {
        let ns = text as NSString
        let masked = emojiName.matches(in: text, range: NSRange(location: 0, length: ns.length)).compactMap { Range($0.range, in: text) }
        var chars: [Unicode.Scalar] = []
        var start: [String.Index] = []
        var end: [String.Index] = []
        let scalars = text.unicodeScalars
        var index = scalars.startIndex
        var mask = 0
        while index < scalars.endIndex {
            let next = scalars.index(after: index)
            while mask < masked.count, masked[mask].upperBound <= index { mask += 1 }
            let hidden = mask < masked.count && masked[mask].contains(index)
            if !hidden {
                let scalar = scalars[index]
                let folded = scalar.isASCII ? String(scalar).lowercased() : String(scalar).precomposedStringWithCompatibilityMapping.lowercased()
                for c in folded.unicodeScalars where isLetterOrDigit(c) {
                    chars.append(c)
                    start.append(index)
                    end.append(next)
                }
            }
            index = next
        }
        return (chars, start, end)
    }

    private static func isLetterOrDigit(_ scalar: Unicode.Scalar) -> Bool {
        switch scalar.properties.generalCategory {
        case .uppercaseLetter, .lowercaseLetter, .titlecaseLetter, .modifierLetter, .otherLetter, .decimalNumber, .letterNumber, .otherNumber:
            return true
        default:
            return false
        }
    }

    /// Only the letters and digits of `text` (comment-anchors.json `loose`).
    static func loose(_ text: String) -> String {
        var out = String.UnicodeScalarView()
        out.append(contentsOf: looseMap(text).chars)
        return String(out)
    }

    /// Runs of white space (line breaks too) as one space, trimmed: a quote as it is sent and shown.
    static func squash(_ text: String) -> String {
        text.split(whereSeparator: { $0.isWhitespace || $0.isNewline }).joined(separator: " ")
    }

    /// The stretch of `text` whose loose form is the quote's: the only hit, else the only one with the prefix right
    /// before it and the suffix right after it, else the first; nil when there is none (or the quote has no letters).
    static func locate(_ text: String, quote: String, prefix: String = "", suffix: String = "") -> Range<String.Index>? {
        let q = looseMap(quote).chars
        guard !q.isEmpty else { return nil }
        let map = looseMap(text)
        let chars = map.chars
        var hits: [Int] = []
        if chars.count >= q.count {
            var at = 0
            while at <= chars.count - q.count, hits.count <= 200 {
                if chars[at] == q[0], Array(chars[at..<(at + q.count)]) == q { hits.append(at) }
                at += 1
            }
        }
        guard var pick = hits.first else { return nil }
        let before = looseMap(prefix).chars
        let after = looseMap(suffix).chars
        if hits.count > 1, !before.isEmpty || !after.isEmpty {
            let fitting = hits.filter { h in
                (before.isEmpty || (h >= before.count && Array(chars[(h - before.count)..<h]) == before))
                    && (after.isEmpty || (h + q.count + after.count <= chars.count && Array(chars[(h + q.count)..<(h + q.count + after.count)]) == after))
            }
            if fitting.count == 1 { pick = fitting[0] }
        }
        return map.start[pick]..<map.end[pick + q.count - 1]
    }
}

// MARK: blocks (a phone comments per block, §34.3-8)

/// The blocks of a page's body as the reader draws them, each with its lines and the words a reader sees in it: a new
/// thread on a block sends its lines and its first 60 characters (the server narrows the lines to the ones that hold
/// them); an open thread's 💬 goes beside the block that holds its `line_start`.
enum CommentBlocks {
    struct Block: Equatable {
        /// The block's first and last body line (0-based, inclusive; blank lines after it are not its own).
        let start: Int
        let end: Int
        /// 0: the top level; inside a callout or a toggle, one more.
        let depth: Int
        /// The toggles around it (their opener lines, the outermost first): what is inside a closed toggle is not drawn.
        let toggles: [Int]
        /// What a reader sees of it as text (marks, a link's target and a mention's id left out), white space squashed.
        let text: String
    }

    /// Every block of `body`, a container before what is inside it, in reading order. `user` / `group`: display names by
    /// id (a mention reads as its @name, as the server reads it; an unknown one as a bare 「@」).
    static func blocks(_ body: String, user: (String) -> String?, group: (String) -> String?) -> [Block] {
        let lines = body.replacingOccurrences(of: "\r\n", with: "\n").replacingOccurrences(of: "\r", with: "\n").components(separatedBy: "\n")
        func blank(_ index: Int) -> Bool { index < 0 || index >= lines.count || lines[index].trimmingCharacters(in: .whitespaces).isEmpty }
        var out: [Block] = []
        func walk(_ entries: [BodyLinedBlock], bound: Int, depth: Int, toggles: [Int]) {
            for (k, entry) in entries.enumerated() {
                // A paragraph is drawn as its runs between blank lines (and blank lines alone as a gap): each run is a
                // block of its own here, as the reader shows it.
                if case .paragraph(let rows) = entry.block {
                    for run in paragraphRuns(rows, start: entry.line) {
                        out.append(Block(start: run.start, end: run.end, depth: depth, toggles: toggles,
                                         text: CommentAnchors.squash(text(.paragraph(run.rows), user: user, group: group))))
                    }
                    continue
                }
                var end = (k + 1 < entries.count ? entries[k + 1].line : bound) - 1
                while end > entry.line, blank(end) { end -= 1 }
                end = max(entry.line, end)
                out.append(Block(start: entry.line, end: end, depth: depth, toggles: toggles,
                                 text: CommentAnchors.squash(text(entry.block, user: user, group: group))))
                switch entry.block {
                case .callout(_, _, let inner): walk(inner, bound: end, depth: depth + 1, toggles: toggles)
                case .toggle(_, _, let inner): walk(inner, bound: end, depth: depth + 1, toggles: toggles + [entry.line])
                default: break
                }
            }
        }
        let top = BodyTokenizer.parseLinedBlocks(body, canvas: true).map { BodyLinedBlock(block: $0.block, line: $0.line) }
        walk(top, bound: lines.count, depth: 0, toggles: [])
        return out
    }

    /// A paragraph's runs of lines between blank lines (BodyTokenizer.paragraphLayout's groups), each with its body lines:
    /// `start` is the paragraph's first line (blank lines included, as the tokenizer gives it).
    struct Run: Equatable {
        let start: Int
        let end: Int
        let rows: [[BodyToken]]
    }

    static func paragraphRuns(_ rows: [[BodyToken]], start: Int) -> [Run] {
        func blank(_ tokens: [BodyToken]) -> Bool {
            tokens.allSatisfy { if case .text(let s) = $0 { return s.trimmingCharacters(in: .whitespaces).isEmpty } else { return false } }
        }
        var runs: [Run] = []
        var first: Int?
        for (offset, row) in rows.enumerated() {
            if blank(row) {
                if let begin = first { runs.append(Run(start: start + begin, end: start + offset - 1, rows: Array(rows[begin..<offset]))) }
                first = nil
            } else if first == nil {
                first = offset
            }
        }
        if let begin = first { runs.append(Run(start: start + begin, end: start + rows.count - 1, rows: Array(rows[begin...]))) }
        return runs
    }

    /// A link or a picture written out in a line's text (one the reader leaves as text, e.g. a picture with a size in a
    /// sentence): its label, as the server reads the line (`visible_line`), never its target.
    private static let writtenLink = try! NSRegularExpression(pattern: #"!?\[([^\[\]\n]*)\]\([^)\s]*\)"#)

    /// The words of a block as the reader draws them (a callout's icon and a database, a rule or a table of contents have
    /// none; a picture its caption; a bookmark (or an outside embed) its address; a file its name; code and formulas as
    /// written).
    static func text(_ block: BodyBlock, user: (String) -> String?, group: (String) -> String?) -> String {
        func inline(_ tokens: [BodyToken]) -> String {
            tokens.map { token in
                switch token {
                case .mention(let id): "@" + (user(id) ?? "")
                case .mentionGroup(let id): "@" + (group(id) ?? "")
                case .mentionAll(let target): "@" + target
                case .math(let tex, _): tex
                case .color(_, let inner): inline(inner) // M230: its words (mentions by name), without the braces
                case .text(let s) where s.contains("]("):
                    writtenLink.stringByReplacingMatches(in: s, range: NSRange(location: 0, length: (s as NSString).length), withTemplate: "$1")
                default: BodyTokenizer.inlineText(token)
                }
            }.joined()
        }
        switch block {
        case .heading(_, let tokens): return inline(tokens)
        case .paragraph(let lines): return lines.map(inline).joined(separator: "\n")
        case .quote(let blocks): return blocks.map { text($0, user: user, group: group) }.joined(separator: "\n")
        case .list(_, _, let items): return items.map { inline($0.tokens) }.joined(separator: "\n")
        case .codeBlock(let code, _): return code
        case .math(let tex): return tex
        case .table(_, let header, let rows):
            return ([header] + rows).map { $0.map(inline).joined(separator: " ") }.joined(separator: "\n")
        case .task(let items): return items.map { inline($0.tokens) }.joined(separator: "\n")
        case .image(let alt, _, _, _, _): return alt
        case .callout(_, _, let blocks): return blocks.map { text($0.block, user: user, group: group) }.joined(separator: "\n")
        case .toggle(let title, _, let blocks):
            return ([inline(title)] + blocks.map { text($0.block, user: user, group: group) }).joined(separator: "\n")
        case .bookmark(let url, _, _): return url
        case .file(let name, _, _): return name // M223: a file block reads as its name (the server reads the link's label)
        case .rule, .embed, .toc: return ""
        }
    }

    /// The block a long press or the editor's caret names: the innermost one that holds `line` (nil: none does).
    static func block(at line: Int, in blocks: [Block]) -> Block? {
        blocks.filter { $0.start <= line && line <= $0.end }.max { $0.depth < $1.depth }
    }

    /// A new thread on `block` (§34.3-8): its lines, its first 60 characters as the quote and the words after them as the
    /// suffix (64 at most), on the version `revId` the lines are of (nil: the head).
    static func anchor(for block: Block, revId: String?) -> CommentAnchorIn {
        let quote = String(block.text.prefix(CommentAnchors.blockQuote))
        let rest = CommentAnchors.squash(String(block.text.dropFirst(quote.count)))
        return CommentAnchorIn(lineStart: block.start, lineEnd: block.end, quote: quote, prefix: "",
                               suffix: String(rest.prefix(CommentAnchors.maxContext)), revId: revId)
    }

    /// The block whose 💬 shows a thread on `line`: the innermost drawn block that holds it — inside callouts, not inside
    /// a toggle (the toggle itself: what it holds is hidden until it is opened); between blocks, the last block before it.
    static func markBlock(line: Int, in blocks: [Block]) -> Int? {
        let shown = blocks.filter(\.toggles.isEmpty)
        if let holder = shown.filter({ $0.start <= line && line <= $0.end }).max(by: { $0.depth < $1.depth }) { return holder.start }
        return shown.filter { $0.depth == 0 && $0.start <= line }.last?.start ?? shown.first?.start
    }

    /// The open threads with their words still there, by the first line of the block that shows their 💬 (each list in
    /// the threads' order: by where they are in the page).
    static func marks(_ threads: [CommentThread], blocks: [Block]) -> [Int: [String]] {
        var out: [Int: [String]] = [:]
        for thread in threads where thread.marked {
            guard let anchor = thread.anchor, let line = markBlock(line: anchor.lineStart, in: blocks) else { continue }
            out[line, default: []].append(thread.id)
        }
        return out
    }
}

// MARK: the hub

/// A thread to open from outside its page (a push, an activity row, the in-app notice): the page's screen takes it
/// when it shows that page.
struct CommentThreadRequest: Equatable {
    let pageId: String
    let threadId: String
    let at: Date
}

/// Why a page's comments are not on screen.
enum CommentsFailure: Equatable {
    case offline
    case failed
}

/// M227 (docs/WIKI.md §34.11, SYNC_PROTOCOL.md §17 「コメント」): the comments of the pages on screen. Nothing is kept on the
/// device: a page's threads are read when its screen shows (and its sheet opens), again on wiki.comments.changed (150 ms
/// folding a burst) and after a reconnect (an event may have been missed). Writes carry a client id kept across
/// retries; their answer goes on screen at once and the list is read again.
@MainActor
@Observable
final class WikiCommentsHub {
    /// The last read of each page's comments (nil: not read yet).
    private(set) var pages: [String: CommentsOut] = [:]
    /// The last read of a page failed (what is on screen, if anything, is older).
    private(set) var failures: [String: CommentsFailure] = [:]
    /// The server has no comments (before M226): nothing is offered.
    private(set) var unsupported = false
    /// A thread asked for from outside its page; taken by the page's screen (`take`).
    private(set) var request: CommentThreadRequest?

    @ObservationIgnored private let api: WikiCommentsApi?
    @ObservationIgnored private let delay: TimeInterval
    @ObservationIgnored private var watchers: [String: Int] = [:]
    @ObservationIgnored private var scheduled: [String: Task<Void, Never>] = [:]
    @ObservationIgnored private var reading: [String: Task<Void, Never>] = [:]
    @ObservationIgnored private var again: Set<String> = []
    @ObservationIgnored private var stopped = false

    /// A request older than this is not taken (the page it named was never opened).
    static let requestLifetime: TimeInterval = 120

    init(api: WikiCommentsApi?, delay: TimeInterval = 0.15) {
        self.api = api
        self.delay = delay
    }

    /// Comments can be read and written here (a server with them, a client that has them).
    var available: Bool { api != nil && !unsupported && !stopped }

    func comments(_ pageId: String) -> CommentsOut? { pages[pageId] }

    /// A page's screen shows: its comments are read (again) and followed until `unwatch`.
    func watch(_ pageId: String) {
        watchers[pageId, default: 0] += 1
        Task { await load(pageId) }
    }

    func unwatch(_ pageId: String) {
        let left = (watchers[pageId] ?? 1) - 1
        watchers[pageId] = left > 0 ? left : nil
        if left <= 0 {
            scheduled.removeValue(forKey: pageId)?.cancel()
        }
    }

    func isWatched(_ pageId: String) -> Bool { watchers[pageId] != nil }

    /// GET …/comments, one read per page at a time (one asked meanwhile reads again after it).
    func load(_ pageId: String) async {
        guard let api, !unsupported, !stopped else { return }
        if let running = reading[pageId] {
            again.insert(pageId)
            await running.value
            return
        }
        let read = Task { @MainActor in
            do {
                let out = try await api.pageComments(pageId: pageId)
                guard !self.stopped else { return }
                self.pages[pageId] = out
                self.failures[pageId] = nil
            } catch ApiError.api(let status, let code, _) where status == 404 && code != "page_not_found" && code != "wiki_comment_not_found" {
                // A server before M226 has no such path (its 404 is not page_not_found).
                self.unsupported = true
            } catch ApiError.api(let status, _, _) where status == 404 || status == 403 {
                // The page went (the trash, the sharing): no comments to show.
                self.pages[pageId] = nil
                self.failures[pageId] = .failed
            } catch {
                if case ApiError.network = error { self.failures[pageId] = .offline } else { self.failures[pageId] = .failed }
            }
        }
        reading[pageId] = read
        await read.value
        reading[pageId] = nil
        if again.remove(pageId) != nil { await load(pageId) }
    }

    /// wiki.comments.changed: a page on screen reads its comments again after a short pause (a burst folds into one).
    func changed(pageId: String) {
        let id = pageId.lowercased()
        guard api != nil, !stopped, watchers[id] != nil || watchers[pageId] != nil else { return }
        let key = watchers[id] != nil ? id : pageId
        guard scheduled[key] == nil else { return }
        scheduled[key] = Task { [weak self] in
            if let delay = self?.delay, delay > 0 { try? await Task.sleep(nanoseconds: UInt64(delay * 1_000_000_000)) }
            guard let self, !Task.isCancelled else { return }
            self.scheduled[key] = nil
            await self.load(key)
        }
    }

    /// Resolves once the reads scheduled by events have finished (tests).
    func settled() async {
        for task in Array(scheduled.values) { await task.value }
        for task in Array(reading.values) { await task.value }
    }

    /// After a reconnect: the pages on screen read their comments again (events may have been missed).
    func online() {
        guard api != nil, !stopped else { return }
        for pageId in watchers.keys { Task { await load(pageId) } }
    }

    func stop() {
        stopped = true
        for task in scheduled.values { task.cancel() }
        scheduled = [:]
        watchers = [:]
    }

    private func requireApi() throws -> WikiCommentsApi {
        guard let api, !stopped else { throw ApiError.network(URLError(.notConnectedToInternet)) }
        return api
    }

    // MARK: writing

    /// A new thread: on a block (`anchor`) or on the whole page (nil). `clientId` is the composer's, kept across retries.
    @discardableResult
    func create(pageId: String, body: String, anchor: CommentAnchorIn?, clientId: String) async throws -> CommentThread {
        let thread = try await requireApi().createComment(pageId: pageId, CommentCreate(threadId: nil, body: body, anchor: anchor, clientId: clientId))
        took(thread, on: pageId)
        await load(pageId)
        return thread
    }

    /// A reply in `threadId` (409 wiki_comment_resolved once it is resolved: reopen it first).
    @discardableResult
    func reply(pageId: String, threadId: String, body: String, clientId: String) async throws -> CommentThread {
        let thread = try await requireApi().createComment(pageId: pageId, CommentCreate(threadId: threadId, body: body, anchor: nil, clientId: clientId))
        took(thread, on: pageId)
        await load(pageId)
        return thread
    }

    /// My comment's new words.
    func edit(pageId: String, commentId: String, body: String) async throws {
        let thread = try await requireApi().editComment(id: commentId, body: body)
        took(thread, on: pageId)
        await load(pageId)
    }

    /// A comment deleted (mine, or anyone's with full access): it shows as deleted while its thread has others; a
    /// thread whose comments are all deleted goes.
    func delete(pageId: String, commentId: String) async throws {
        try await requireApi().deleteComment(id: commentId)
        await load(pageId)
    }

    /// ✓ 解決 / ↺ 再開.
    func setResolved(pageId: String, threadId: String, _ resolved: Bool) async throws {
        let thread = try await requireApi().resolveCommentThread(id: threadId, resolved: resolved)
        took(thread, on: pageId)
        await load(pageId)
    }

    /// The comments seen (their sheet opened, a comment came while it is open): my read position moves to the newest
    /// comment, on every device. Nothing is sent while nothing is unread or the position is there already.
    func markRead(_ pageId: String) async {
        guard let api, !stopped, let out = pages[pageId], out.unreadCount > 0, let newest = out.newest else { return }
        if let readAt = out.readAt, let read = parseIsoDate(readAt), let latest = parseIsoDate(newest), read >= latest { return }
        guard let kept = try? await api.readComments(pageId: pageId, readAt: newest) else { return }
        if var next = pages[pageId] {
            next.readAt = kept
            next.unreadCount = 0
            pages[pageId] = next
        }
        await load(pageId)
    }

    /// A write's answer on screen before the list is read again: the thread replaced (or added).
    private func took(_ thread: CommentThread, on pageId: String) {
        guard var out = pages[pageId] else { return }
        if let index = out.threads.firstIndex(where: { $0.id == thread.id }) {
            out.threads[index] = thread
        } else {
            out.threads.append(thread)
        }
        out.openCount = out.open.count
        out.resolvedCount = max(out.resolvedCount, out.resolved.count)
        pages[pageId] = out
    }

    // MARK: a thread asked for from outside the page

    /// A push, an activity row or the in-app notice names a thread: the page's screen opens its comments at it.
    func requestThread(pageId: String, threadId: String, now: Date = Date()) {
        request = CommentThreadRequest(pageId: pageId.lowercased(), threadId: threadId.lowercased(), at: now)
    }

    /// The thread asked for on this page, once (nil: none, another page's, or too old).
    func take(for pageId: String, now: Date = Date()) -> String? {
        guard let request else { return nil }
        if now.timeIntervalSince(request.at) > Self.requestLifetime {
            self.request = nil
            return nil
        }
        guard request.pageId == pageId.lowercased() else { return nil }
        self.request = nil
        return request.threadId
    }
}
