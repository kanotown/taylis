import Foundation
import UniformTypeIdentifiers

/// M71 (docs/AI.md §13): the question followed on the search screen and what came of it.
struct AiAskSession: Equatable {
    enum Phase: Equatable {
        /// POST /ai/ask is on its way.
        case starting
        /// The run exists and is looking for messages (`running` false) or writing the answer.
        case working(running: Bool)
        /// `sources`: the cited messages, pages and files in [n] order (M203).
        case done(output: String, omittedCount: Int, sources: [AskSource])
        /// In Japanese, ready to show.
        case failed(String)

        /// Asked and not answered yet: the bar shows it working and takes no other question meanwhile.
        var inProgress: Bool {
            switch self {
            case .starting, .working: true
            case .done, .failed: false
            }
        }
    }

    let request: AiAskRequest
    var run: AiRunOut?
    /// The request itself failed (in Japanese).
    var failure: String?

    init(request: AiAskRequest, run: AiRunOut? = nil, failure: String? = nil) {
        self.request = request
        self.run = run
        self.failure = failure
    }

    /// The question as the server kept it (a past one), else as it was sent.
    var question: String {
        if let asked = run?.question, !asked.isEmpty { return asked }
        return request.question
    }

    var phase: Phase {
        if let failure { return .failed(failure) }
        guard let run else { return .starting }
        switch run.status {
        case "done": return .done(output: run.output ?? "", omittedCount: run.omittedCount, sources: AskRules.sources(run))
        case "failed": return .failed(AskRules.runFailureText(run.error))
        case "running": return .working(running: true)
        default: return .working(running: false)
        }
    }
}

/// M203 (docs/AI.md §17.3): one of an answer's sources — a message, or a wiki page or a drive file — in [n] order.
enum AskSource: Equatable, Identifiable {
    case message(AiSourceOut)
    case doc(AiDocSourceOut)

    var n: Int {
        switch self {
        case .message(let source): source.n
        case .doc(let doc): doc.n
        }
    }

    var id: Int { n }

    /// Where its [n] links to on this server: `<server>/m/<id>`, `<server>/p/<id>` (a page) or `<server>/d/<id>` (a file),
    /// the links the app already opens in place.
    func link(base: URL) -> String {
        switch self {
        case .message(let source): Permalink.url(base: base, messageId: source.messageId)
        case .doc(let doc) where doc.kind == .page: PageLink.url(base: base, pageId: doc.itemId)
        case .doc(let doc): DriveLink.url(base: base, itemId: doc.itemId)
        }
    }

    /// What a tap on it opens.
    var target: AskOpenTarget {
        switch self {
        case .message(let source): .message(source)
        case .doc(let doc) where doc.kind == .page: .page(doc.itemId)
        case .doc(let doc): .file(doc.itemId, page: doc.pageNumber)
        }
    }
}

/// What a tap in the answer (a source, an [n], a page or drive link of this server) opens once the sheet has gone: a
/// cited message in its conversation, a page in ドキュメント's page screen, a file in the drive's viewer (`page`: a PDF's
/// page to start on).
enum AskOpenTarget: Equatable {
    case message(AiSourceOut)
    case page(String)
    case file(String, page: Int?)
}

/// M71: the words and small rules of 「AI に聞く」 (as apps/desktop/src/api/ai.ts and ui/search.ts; tested on their own).
enum AskRules {
    /// docs/AI.md §13.1: the question is the words as typed plus the filters picked from the chips as the modifiers the
    /// server reads (`from:@name`, `after:` / `before:` in the viewer's days, `has:`, `is:thread`, `is:times`). The
    /// conversation goes apart, as `channel_id`.
    static func question(_ params: SearchParams, usernameOf: (String) -> String?, now: Date = Date(), calendar: Calendar = .current) -> String {
        var parts = [params.words]
        if let id = params.fromUserId, let username = usernameOf(id), !username.isEmpty { parts.append("from:@\(username)") }
        // `after:D` is from the day after D, `before:D` until D (exclusive), as in the search box.
        let range = SearchLogic.dateRange(params.date, now: now, calendar: calendar)
        if let after = range.after, let day = calendar.date(byAdding: .day, value: -1, to: after) {
            parts.append("after:\(SearchLogic.dayString(day, calendar: calendar))")
        }
        if let before = range.before { parts.append("before:\(SearchLogic.dayString(before, calendar: calendar))") }
        parts += params.has.map { "has:\($0.rawValue)" }
        if params.isThread { parts.append("is:thread") }
        if params.isTimes { parts.append("is:times") }
        return parts.filter { !$0.isEmpty }.joined(separator: " ")
    }

    /// An answer's citations: [3], [1][4], [1, 4], [1、4].
    private static let citation = try! NSRegularExpression(pattern: #"\[(\d+(?:\s*[,、]\s*\d+)*)\]"#)  // i18n-ignore

    /// M203 (docs/AI.md §17.3): a run's messages, pages and files mixed in [n] order (a message first on a tie).
    static func sources(_ run: AiRunOut) -> [AskSource] {
        let rows = run.sources.map(AskSource.message) + run.docSources.map(AskSource.doc)
        return rows.enumerated().sorted { ($0.element.n, $0.offset) < ($1.element.n, $1.offset) }.map(\.element)
    }

    /// docs/AI.md §13.3: the answer's citations as links on this server, labelled with the number, one link per number:
    /// a message's `<base>/m/<id>`, M203 (§17.3) a page's `<base>/p/<id>` and a file's `<base>/d/<id>` (MessageBodyView
    /// draws them all as 「[n]」). A group with a number that is not among the sources stays as it was.
    static func linkCitations(_ output: String, sources: [AskSource], base: URL?) -> String {
        guard let base, !sources.isEmpty else { return output }
        var byNumber: [Int: AskSource] = [:]
        for source in sources where byNumber[source.n] == nil { byNumber[source.n] = source }
        let ns = output as NSString
        var result = ""
        var last = 0
        for match in citation.matches(in: output, range: NSRange(location: 0, length: ns.length)) {
            let group = ns.substring(with: match.range(at: 1))
            let numbers = group.components(separatedBy: CharacterSet(charactersIn: ",、")).map { Int($0.trimmingCharacters(in: .whitespaces)) }  // i18n-ignore
            guard numbers.allSatisfy({ $0.flatMap { byNumber[$0] } != nil }) else { continue }
            result += ns.substring(with: NSRange(location: last, length: match.range.location - last))
            result += numbers.compactMap { $0 }.map { "[\($0)](\(byNumber[$0]!.link(base: base)))" }.joined(separator: " ")
            last = match.range.location + match.range.length
        }
        return result + ns.substring(from: last)
    }

    /// What a tapped in-app link of the answer opens (MessageBodyView's `chikuwa-…://<id>`): a cited message; M203 a
    /// page, or a file at its cited PDF page (a page or file link that is not a source opens too, a file at its start).
    /// nil: a message that is not one of this answer's (opened as any permalink), or not an in-app link.
    static func target(_ url: URL, in sources: [AskSource]) -> AskOpenTarget? {
        guard let id = url.host?.lowercased(), !id.isEmpty else { return nil }
        switch url.scheme {
        case Permalink.scheme:
            for case .message(let source) in sources where source.messageId.lowercased() == id { return .message(source) }
            return nil
        case PageLink.scheme:
            return .page(id)
        case DriveLink.scheme:
            for case .doc(let doc) in sources where doc.kind == .file && doc.itemId.lowercased() == id {
                return .file(doc.itemId, page: doc.pageNumber)
            }
            return .file(id, page: nil)
        default:
            return nil
        }
    }

    /// M203: a cited page's or file's place in the UI's language. The server writes it in Japanese (「ドキュメント /
    /// 手引き」, 「ドライブ / 研究室ドライブ / 2025 年度」); its first parts are named here, the rest are titles.
    static func docPath(_ doc: AiDocSourceOut) -> String {
        var parts = doc.path.components(separatedBy: " / ")
        guard !parts.isEmpty else { return doc.path }
        if doc.kind == .page, parts[0] == "ドキュメント" { parts[0] = tr("ドキュメント") }  // i18n-ignore (the server's word)
        if doc.kind == .file, parts[0] == "ドライブ" {  // i18n-ignore (the server's word)
            parts[0] = tr("ドライブ")
            if parts.count > 1, parts[1] == "研究室ドライブ" { parts[1] = tr("研究室ドライブ") }  // i18n-ignore (the server's word)
            else if parts.count > 1, parts[1] == "マイドライブ" { parts[1] = tr("マイドライブ") }  // i18n-ignore (the server's word)
        }
        return parts.joined(separator: " / ")
    }

    /// M203: a cited file's icon, the drive's for its kind (the type guessed from the name's extension).
    static func fileIcon(_ doc: AiDocSourceOut) -> String {
        DriveRules.icon(name: doc.title, contentType: UTType(filenameExtension: (doc.title as NSString).pathExtension)?.preferredMIMEType)
    }

    /// M203: a page's or file's 「9月26日 (金) 更新」 (the day as the timeline's separators say it); nil when the time does not parse.
    static func updatedLabel(_ doc: AiDocSourceOut, now: Date = Date(), calendar: Calendar = .current) -> String? {
        guard let date = parseIsoDate(doc.updatedAt) else { return nil }
        return tr("\(Timeline.dayLabel(date, now: now, calendar: calendar)) 更新")
    }

    /// Whether 「AI に聞く」 can be tapped: the server said where the question would go.
    static func canAsk(_ target: AiAskTargetOut?) -> Bool { target?.available == true }

    /// The line beside 「AI に聞く」: where the question goes, or why it cannot be asked (nil: nothing to say).
    static func targetLine(_ target: AiAskTargetOut) -> String? {
        if !target.available {
            switch target.reason ?? "" {
            case "ai_private_not_allowed": return tr("この会話のボットは非公開の会話を読めないため、ここでは聞けません")
            case "ai_budget_exceeded": return tr("今月の AI の利用上限に達しました")
            default: return target.reason.flatMap { ErrorMessages.byCode[$0] ?? AiRules.byCode[$0] } ?? tr("今は AI に聞けません")
            }
        }
        guard let provider = target.provider, !provider.isEmpty else { return nil }
        let label = AiRules.providerLabel(provider)
        let destination = target.agentName.flatMap { $0.isEmpty ? nil : "\($0) (\(label))" } ?? label
        return tr("質問と見つかったメッセージ・ドキュメント・ファイルは \(destination) に送られます")
    }

    /// An error of the AI routes: the shared table first, then the AI texts, else as every other error.
    static func errorText(_ error: Error) -> String {
        if case ApiError.api(_, let code, _) = error {
            if let text = ErrorMessages.byCode[code] { return text }
            if let text = AiRules.byCode[code] { return text }
        }
        return ErrorMessages.text(for: error)
    }

    /// A question that failed on the server: its reason when it gave one.
    static func runFailureText(_ reason: String?) -> String {
        guard let reason = reason?.trimmingCharacters(in: .whitespacesAndNewlines), !reason.isEmpty else { return tr("答えられませんでした") }
        return tr("答えられませんでした：\(reason)")
    }

    static var startingText: String { tr("質問を送っています…") }

    static func progressText(running: Bool) -> String { running ? tr("答えを書いています…") : tr("メッセージを探しています…") }

    /// docs/AI.md §13.2 5: the hits in conversations the bot may not read; M203 (§17.2) private pages and files too.
    static func omittedNote(_ count: Int) -> String? { count > 0 ? tr("非公開の \(count) 件は、このボットに送れないため除きました") : nil }

    static var footer: String { tr("この答えはあなたにだけ表示されます。AI が書いた答えです。間違いがあるかもしれません。") }
}
