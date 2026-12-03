import XCTest
@testable import ChikuwaChat

// M71 (docs/AI.md §13): 「AI に聞く」 on the phone — the types, the question, the [n] links, the words, the hub's states.
// M203 (§17): the pages and drive files an answer cites too.

private func decode<T: Decodable>(_ type: T.Type, _ json: String) throws -> T {
    try JSON.snakeDecoder.decode(T.self, from: Data(json.utf8))
}

private let m1 = "0199a0b0-0000-7000-8000-000000000001"
private let m4 = "0199a0b0-0000-7000-8000-000000000004"
private let pageId = "0193a000-0000-7000-8000-00000000aaaa"
private let fileId = "0193a000-0000-7000-8000-00000000bbbb"
private let locationId = "0193a000-0000-7000-8000-00000000dddd"

/// M203: a cited page and a cited file as the server sends them (docs/AI.md §17.2).
private let pageSource = AiDocSourceOut(n: 2, kind: .page, title: "GPU サーバの使い方", path: "ドキュメント / 研究室の手引き", pageId: pageId,
                                        updatedAt: "2026-11-02T03:00:00Z", excerpt: "GPU サーバは予約制です")
private let fileSource = AiDocSourceOut(n: 3, kind: .file, title: "運用メモ.pdf", path: "ドライブ / 研究室ドライブ / 2025 年度", fileId: fileId,
                                        locationId: locationId, pageNumber: 2, updatedAt: "2025-12-01T03:00:00Z", excerpt: "電源は月曜に落とします")

/// ai.run_updated for a question, with a field the phone does not know.
private func askEvent(_ id: String, status: String, output: String? = nil, error: String? = nil, sources: [JSONValue] = [],
                      docSources: [JSONValue]? = nil) -> JSONValue {
    var fields: [String: JSONValue] = [
        "id": .string(id), "kind": .string("ask"), "status": .string(status), "channel_id": .null, "omitted_count": .number(0),
        "created_at": .string("2026-10-02T00:00:00Z"), "question": .string("ゼミの日程は?"), "sources": .array(sources), "future": .bool(true),
    ]
    if let docSources { fields["doc_sources"] = .array(docSources) }
    if let output { fields["output"] = .string(output) }
    if let error { fields["error"] = .string(error) }
    return .object(["run": .object(fields)])
}

@MainActor
final class AiAskDecodingTests: XCTestCase {
    func testAskRunDecodesQuestionAndSources() throws {
        let run = try decode(AiRunOut.self, """
        {"id": "q1", "kind": "ask", "status": "done", "channel_id": null, "thread_id": null, "scope": null, "days": null,
         "output": "10/9 です [1]", "error": null, "omitted_count": 2, "created_at": "2026-10-02T00:00:00Z", "finished_at": null,
         "provider": "anthropic", "model": "claude-opus-5-5", "question": "ゼミの日程は? in:#研究室",
         "sources": [{"n": 1, "message_id": "\(m1)", "channel_id": "c1", "parent_id": null, "sender_id": "u1",
                      "created_at": "2026-10-01T03:00:00Z", "excerpt": "ゼミは 10/9 (木)", "extra": 1},
                     {"n": "broken"},
                     {"n": 4, "message_id": "\(m4)", "parent_id": "p1"}]}
        """)
        XCTAssertEqual(run.kind, "ask")
        XCTAssertEqual(run.channelId, "")  // not narrowed to one conversation
        XCTAssertEqual(run.question, "ゼミの日程は? in:#研究室")
        XCTAssertEqual(run.omittedCount, 2)
        // The malformed source is dropped, a sparse one kept with defaults.
        XCTAssertEqual(run.sources, [
            AiSourceOut(n: 1, messageId: m1, channelId: "c1", senderId: "u1", createdAt: "2026-10-01T03:00:00Z", excerpt: "ゼミは 10/9 (木)"),
            AiSourceOut(n: 4, messageId: m4, channelId: "", parentId: "p1"),
        ])
    }

    func testAnOlderServerHasNoQuestionNorSources() throws {
        let run = try decode(AiRunOut.self, #"{"id": "r1", "kind": "summary", "status": "done", "channel_id": "c1"}"#)
        XCTAssertNil(run.question)
        XCTAssertEqual(run.sources, [])
        XCTAssertEqual(run.docSources, [])  // before M202
        let odd = try decode(AiRunOut.self, #"{"id": "r2", "question": 3, "sources": "x", "doc_sources": {"n": 1}}"#)
        XCTAssertNil(odd.question)
        XCTAssertEqual(odd.sources, [])
        XCTAssertEqual(odd.docSources, [])
    }

    /// M203 (docs/AI.md §17.2): the pages and files beside the messages; one of a kind this app does not know, or without
    /// the id it would open, is skipped and the others kept.
    func testAskRunDecodesItsPagesAndFiles() throws {
        let run = try decode(AiRunOut.self, """
        {"id": "q1", "kind": "ask", "status": "done", "channel_id": null, "output": "[1] と [2] と [3]", "omitted_count": 1,
         "sources": [{"n": 1, "message_id": "\(m1)", "channel_id": "c1", "parent_id": null, "sender_id": "u1",
                      "created_at": "2026-10-01T03:00:00Z", "excerpt": "予約は田中さんに"}],
         "doc_sources": [
           {"n": 2, "kind": "page", "title": "GPU サーバの使い方", "path": "ドキュメント / 研究室の手引き", "page_id": "\(pageId)",
            "file_id": null, "location_id": null, "page_number": null, "updated_at": "2026-11-02T03:00:00Z",
            "excerpt": "GPU サーバは予約制です", "private": false},
           {"n": 3, "kind": "file", "title": "運用メモ.pdf", "path": "ドライブ / 研究室ドライブ / 2025 年度", "page_id": null,
            "file_id": "\(fileId)", "location_id": "\(locationId)", "page_number": 2, "updated_at": "2025-12-01T03:00:00Z",
            "excerpt": "電源は月曜に落とします"},
           {"n": 4, "kind": "calendar_event", "title": "ゼミ", "path": "カレンダー", "updated_at": "2026-11-02T03:00:00Z", "excerpt": ""},
           {"n": 5, "kind": "page", "title": "消えたページ", "path": "ドキュメント", "page_id": null},
           {"n": "x", "kind": "file"},
           {"n": 6, "kind": "file", "file_id": "\(fileId)"}
         ]}
        """)
        XCTAssertEqual(run.sources.map(\.n), [1])
        XCTAssertEqual(run.docSources, [
            pageSource,
            fileSource,
            AiDocSourceOut(n: 6, kind: .file, fileId: fileId),  // sparse: the defaults
        ])
        XCTAssertEqual(run.docSources.map(\.itemId), [pageId, fileId, fileId])
    }

    func testAskTargetAndRequestBody() throws {
        let target = try decode(AiAskTargetOut.self, #"{"available": true, "provider": "openai", "model": "gpt-6.1-sol", "agent_name": "そる", "reason": null}"#)
        XCTAssertEqual(target, AiAskTargetOut(available: true, provider: "openai", model: "gpt-6.1-sol", agentName: "そる"))
        let narrowed = AiAskRequest(question: "日程 from:@kano", channelId: "c1", id: "x", tzOffsetMinutes: 540)
        XCTAssertEqual(narrowed.json, .object(["q": .string("日程 from:@kano"), "channel_id": .string("c1"), "tz_offset_minutes": .number(540)]))
        let everywhere = AiAskRequest(question: "日程", id: "x", tzOffsetMinutes: -300)
        XCTAssertNil(everywhere.json["channel_id"])
        XCTAssertEqual(everywhere.json["tz_offset_minutes"], .number(-300))
    }

    func testThePathsCarryTheQuestion() {
        let path = ApiClient.pathWithQuery("/api/v1/ai/ask/target", [URLQueryItem(name: "q", value: "C++ の 日程"), URLQueryItem(name: "channel_id", value: "c1")])
        XCTAssertEqual(path, "/api/v1/ai/ask/target?q=C%2B%2B%20%E3%81%AE%20%E6%97%A5%E7%A8%8B&channel_id=c1")
    }
}

final class AskRulesTests: XCTestCase {
    private let base = URL(string: "https://chat.example.jp/")!
    private let messages = [AiSourceOut(n: 1, messageId: m1, channelId: "c1"), AiSourceOut(n: 4, messageId: m4, channelId: "c2", parentId: "p")]
    private var sources: [AskSource] { messages.map(AskSource.message) }
    /// M203: messages [1] and [4], a page [2] and a file [3].
    private var mixed: [AskSource] {
        AskRules.sources(AiRunOut(id: "q", kind: "ask", status: "done", channelId: "", sources: messages, docSources: [fileSource, pageSource]))
    }

    /// Asked and not answered: the bar spins and 「AI に聞く」 waits (2026-10-06).
    func testAQuestionIsInProgressUntilItIsAnsweredOrFails() {
        XCTAssertTrue(AiAskSession.Phase.starting.inProgress)
        XCTAssertTrue(AiAskSession.Phase.working(running: false).inProgress)
        XCTAssertTrue(AiAskSession.Phase.working(running: true).inProgress)
        XCTAssertFalse(AiAskSession.Phase.done(output: "a", omittedCount: 0, sources: []).inProgress)
        XCTAssertFalse(AiAskSession.Phase.failed("x").inProgress)
    }

    func testCitationsBecomeMessageLinks() {
        let link1 = "[1](https://chat.example.jp/m/\(m1))"
        let link4 = "[4](https://chat.example.jp/m/\(m4))"
        XCTAssertEqual(AskRules.linkCitations("決まりました [1]。", sources: sources, base: base), "決まりました \(link1)。")
        XCTAssertEqual(AskRules.linkCitations("[1][4]", sources: sources, base: base), "\(link1)\(link4)")
        XCTAssertEqual(AskRules.linkCitations("A [1, 4] B [1、4]", sources: sources, base: base), "A \(link1) \(link4) B \(link1) \(link4)")
        // A group with a number that is not a source stays as it was; so does a text with no sources or no server.
        XCTAssertEqual(AskRules.linkCitations("[2] と [1, 2] と [x]", sources: sources, base: base), "[2] と [1, 2] と [x]")
        XCTAssertEqual(AskRules.linkCitations("[1]", sources: [], base: base), "[1]")
        XCTAssertEqual(AskRules.linkCitations("[1]", sources: sources, base: nil), "[1]")
        // The links are this server's permalinks, read back as in-app links, and drawn as 「[n]」.
        let tokens = BodyTokenizer.tokenizeInline(AskRules.linkCitations("答え [4]", sources: sources, base: base))
        XCTAssertEqual(tokens, [.text("答え "), .link("https://chat.example.jp/m/\(m4)", label: "4")])
        XCTAssertEqual(Permalink.messageId(base: base, url: "https://chat.example.jp/m/\(m4)"), m4)
        XCTAssertEqual(AskRules.target(Permalink.internalLink(messageId: m4.uppercased())!, in: sources), .message(messages[1]))
        XCTAssertNil(AskRules.target(Permalink.internalLink(messageId: "other")!, in: sources))  // opened as any permalink
        XCTAssertNil(AskRules.target(URL(string: "https://example.com/x")!, in: sources))
    }

    /// M203 (docs/AI.md §17.3): messages, pages and files in [n] order, whatever order the server sent them in.
    func testSourcesMixInNumberOrder() {
        XCTAssertEqual(mixed.map(\.n), [1, 2, 3, 4])
        XCTAssertEqual(mixed, [.message(messages[0]), .doc(pageSource), .doc(fileSource), .message(messages[1])])
        // An older server: the messages alone.
        XCTAssertEqual(AskRules.sources(AiRunOut(id: "q", kind: "ask", status: "done", channelId: "", sources: messages)), sources)
        // What a tap on each opens: the message, the page, the file at its cited PDF page.
        XCTAssertEqual(mixed.map(\.target), [.message(messages[0]), .page(pageId), .file(fileId, page: 2), .message(messages[1])])
        XCTAssertEqual(AskSource.doc(AiDocSourceOut(n: 9, kind: .file, fileId: fileId)).target, .file(fileId, page: nil))
        // The session's answer carries them so.
        let run = AiRunOut(id: "q", kind: "ask", status: "done", channelId: "", output: "x", omittedCount: 2, sources: messages,
                           docSources: [fileSource, pageSource])
        XCTAssertEqual(AiAskSession(request: AiAskRequest(question: "GPU"), run: run).phase, .done(output: "x", omittedCount: 2, sources: mixed))
    }

    /// M203: a page's [n] links to `<server>/p/<id>`, a file's to `<server>/d/<id>`, numbered with the messages; drawn as
    /// 「[n]」 and opened in the app.
    func testPageAndFileCitationsLinkToThem() {
        let page = "[2](https://chat.example.jp/p/\(pageId))"
        let file = "[3](https://chat.example.jp/d/\(fileId))"
        let message = "[1](https://chat.example.jp/m/\(m1))"
        XCTAssertEqual(AskRules.linkCitations("A [1]、B [2][3]、C [2, 3]、D [5] [1, 5]", sources: mixed, base: base),
                       "A \(message)、B \(page)\(file)、C \(page) \(file)、D [5] [1, 5]")
        let tokens = BodyTokenizer.tokenizeInline(AskRules.linkCitations("手引き [2]", sources: mixed, base: base))
        XCTAssertEqual(tokens, [.text("手引き "), .link("https://chat.example.jp/p/\(pageId)", label: "2")])
        // MessageBodyView's citations: this server's message, page and drive links labelled with a number.
        XCTAssertEqual(MessageBodyView.citationLink("https://chat.example.jp/p/\(pageId)", label: "2", base: base),
                       PageLink.internalLink(pageId: pageId))
        XCTAssertEqual(MessageBodyView.citationLink("https://chat.example.jp/d/\(fileId)", label: "3", base: base),
                       DriveLink.internalLink(itemId: fileId))
        XCTAssertEqual(MessageBodyView.citationLink("https://chat.example.jp/m/\(m1)", label: "1", base: base),
                       Permalink.internalLink(messageId: m1))
        XCTAssertNil(MessageBodyView.citationLink("https://chat.example.jp/p/\(pageId)", label: "手引き", base: base))  // a page's own link
        XCTAssertNil(MessageBodyView.citationLink("https://other.example.jp/p/\(pageId)", label: "2", base: base))
        XCTAssertNil(MessageBodyView.citationLink("https://chat.example.jp/x/1", label: "2", base: base))
        // Tapped: the page; the file at its cited PDF page; a page or drive link that is not a source opens too.
        XCTAssertEqual(AskRules.target(PageLink.internalLink(pageId: pageId)!, in: mixed), .page(pageId))
        XCTAssertEqual(AskRules.target(DriveLink.internalLink(itemId: fileId.uppercased())!, in: mixed), .file(fileId, page: 2))
        let other = "0193a000-0000-7000-8000-00000000eeee"
        XCTAssertEqual(AskRules.target(DriveLink.internalLink(itemId: other)!, in: mixed), .file(other, page: nil))
        XCTAssertEqual(AskRules.target(PageLink.internalLink(pageId: other)!, in: sources), .page(other))
    }

    /// M203: a cited page's and file's place, date and icon.
    func testPageAndFileRows() {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "Asia/Tokyo")!
        let now = calendar.date(from: DateComponents(year: 2026, month: 12, day: 3, hour: 15))!
        XCTAssertEqual(AskRules.docPath(pageSource), "ドキュメント / 研究室の手引き")
        XCTAssertEqual(AskRules.docPath(fileSource), "ドライブ / 研究室ドライブ / 2025 年度")
        var mine = fileSource
        mine.path = "ドライブ / マイドライブ"
        XCTAssertEqual(AskRules.docPath(mine), "ドライブ / マイドライブ")
        mine.path = "ドライブ / #研究ミーティング / 資料"
        XCTAssertEqual(AskRules.docPath(mine), "ドライブ / #研究ミーティング / 資料")
        XCTAssertEqual(AskRules.updatedLabel(pageSource, now: now, calendar: calendar), "11月2日 (月) 更新")
        XCTAssertEqual(AskRules.updatedLabel(fileSource, now: now, calendar: calendar), "2025年12月1日 (月) 更新")
        var today = pageSource
        today.updatedAt = "2026-12-03T01:00:00Z"
        XCTAssertEqual(AskRules.updatedLabel(today, now: now, calendar: calendar), "今日 更新")
        today.updatedAt = "?"
        XCTAssertNil(AskRules.updatedLabel(today, now: now, calendar: calendar))
        // A file's icon is the drive's for its kind, known by its name.
        let icon = { (name: String) in AskRules.fileIcon(AiDocSourceOut(n: 1, kind: .file, title: name, fileId: fileId)) }
        XCTAssertEqual(icon("運用メモ.pdf"), "doc.richtext")
        XCTAssertEqual(icon("集合写真.JPG"), "photo")
        XCTAssertEqual(icon("実験.mp4"), "film")
        XCTAssertEqual(icon("予算.xlsx"), "tablecells")
        XCTAssertEqual(icon("発表.pptx"), "rectangle.on.rectangle")
        XCTAssertEqual(icon("議事録.docx"), "doc.text")
        XCTAssertEqual(icon("README"), "doc")
    }

    func testTheQuestionCarriesTheChipsAsModifiers() {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "Asia/Tokyo")!
        let now = calendar.date(from: DateComponents(year: 2026, month: 10, day: 2, hour: 15))!
        let users = ["u1": "kano"]
        let usernameOf: (String) -> String? = { users[$0] }
        XCTAssertEqual(AskRules.question(SearchParams(q: "  ゼミの日程は?  "), usernameOf: usernameOf, now: now, calendar: calendar), "ゼミの日程は?")
        // The conversation is not in the words (it goes as channel_id); an unknown sender is left out.
        let all = SearchParams(q: "日程", fromUserId: "u1", channelId: "c1", date: .range(from: "2026-09-01", to: "2026-09-30"),
                               has: [.file, .link], isThread: true, isTimes: true)
        XCTAssertEqual(AskRules.question(all, usernameOf: usernameOf, now: now, calendar: calendar),
                       "日程 from:@kano after:2026-08-31 before:2026-10-01 has:file has:link is:thread is:times")
        XCTAssertEqual(AskRules.question(SearchParams(q: "日程", fromUserId: "u9"), usernameOf: usernameOf, now: now, calendar: calendar), "日程")
        XCTAssertEqual(AskRules.question(SearchParams(q: "x", date: .preset(.yesterday)), usernameOf: usernameOf, now: now, calendar: calendar),
                       "x after:2026-09-30 before:2026-10-02")
        XCTAssertEqual(AskRules.question(SearchParams(q: "x", date: .preset(.week)), usernameOf: usernameOf, now: now, calendar: calendar),
                       "x after:2026-09-25")
        // Filters alone still make a question (the words may be empty); a conversation alone does not.
        XCTAssertEqual(AskRules.question(SearchParams(isThread: true), usernameOf: usernameOf, now: now, calendar: calendar), "is:thread")
        XCTAssertEqual(AskRules.question(SearchParams(channelId: "c1"), usernameOf: usernameOf, now: now, calendar: calendar), "")
    }

    func testTargetLine() {
        // M203: the pages and files found go too.
        XCTAssertEqual(AskRules.targetLine(AiAskTargetOut(available: true, provider: "anthropic", model: "claude-opus-5-5", agentName: "ちくわ")),
                       "質問と見つかったメッセージ・ドキュメント・ファイルは ちくわ (Anthropic) に送られます")
        XCTAssertEqual(AskRules.targetLine(AiAskTargetOut(available: true, provider: "openai")),
                       "質問と見つかったメッセージ・ドキュメント・ファイルは OpenAI に送られます")
        XCTAssertNil(AskRules.targetLine(AiAskTargetOut(available: true)))
        XCTAssertEqual(AskRules.targetLine(AiAskTargetOut(available: false, provider: "anthropic", reason: "ai_private_not_allowed")),
                       "この会話のボットは非公開の会話を読めないため、ここでは聞けません")
        XCTAssertEqual(AskRules.targetLine(AiAskTargetOut(available: false, reason: "ai_budget_exceeded")), "今月の AI の利用上限に達しました")
        XCTAssertEqual(AskRules.targetLine(AiAskTargetOut(available: false, reason: "ai_unavailable")), ErrorMessages.byCode["ai_unavailable"])
        XCTAssertEqual(AskRules.targetLine(AiAskTargetOut(available: false, reason: "new_reason")), "今は AI に聞けません")
        XCTAssertTrue(AskRules.canAsk(AiAskTargetOut(available: true, provider: "openai")))
        XCTAssertFalse(AskRules.canAsk(AiAskTargetOut(available: false)))
        XCTAssertFalse(AskRules.canAsk(nil))
    }

    func testWords() {
        XCTAssertEqual(AskRules.errorText(ApiError.api(status: 429, code: "ai_daily_limit", message: "")), ErrorMessages.byCode["ai_daily_limit"])
        XCTAssertEqual(AskRules.errorText(ApiError.api(status: 503, code: "search_busy", message: "busy")), ErrorMessages.byCode["search_busy"])
        XCTAssertEqual(AskRules.errorText(ApiError.network(URLError(.notConnectedToInternet))), ErrorMessages.network)
        XCTAssertEqual(AskRules.runFailureText(nil), "答えられませんでした")
        XCTAssertEqual(AskRules.runFailureText(" ボットが無効になりました "), "答えられませんでした：ボットが無効になりました")
        XCTAssertNil(AskRules.omittedNote(0))
        XCTAssertEqual(AskRules.omittedNote(3), "非公開の 3 件は、このボットに送れないため除きました")  // M203: conversations, pages, files
        XCTAssertEqual(AskRules.progressText(running: false), "メッセージを探しています…")
        XCTAssertEqual(AskRules.progressText(running: true), "答えを書いています…")
    }
}

@MainActor
final class AiAskHubTests: XCTestCase {
    private let source: JSONValue = .object(["n": .number(1), "message_id": .string(m1), "channel_id": .string("c1"), "parent_id": .null,
                                             "sender_id": .string("u1"), "created_at": .string("2026-10-01T03:00:00Z"), "excerpt": .string("10/9")])

    func testAQuestionGoesPendingRunningDoneAndNeverBack() async {
        let api = FakeAiApi()
        let hub = AiHub(api: api)
        let request = AiAskRequest(question: "ゼミの日程は?", channelId: "c1")
        await hub.startAsk(request)
        XCTAssertEqual(api.asked, [request])
        XCTAssertEqual(hub.ask?.phase, .working(running: false))
        hub.applyEvent(askEvent("q1", status: "running"))
        XCTAssertEqual(hub.ask?.phase, .working(running: true))
        hub.applyEvent(askEvent("other", status: "done", output: "別"))  // not this question
        XCTAssertEqual(hub.ask?.phase, .working(running: true))
        hub.applyEvent(askEvent("q1", status: "done", output: "10/9 です [1]", sources: [source]))
        guard case .done(let output, 0, let sources) = hub.ask?.phase else { return XCTFail("\(String(describing: hub.ask?.phase))") }
        XCTAssertEqual(output, "10/9 です [1]")
        XCTAssertEqual(sources, [.message(AiSourceOut(n: 1, messageId: m1, channelId: "c1", senderId: "u1", createdAt: "2026-10-01T03:00:00Z",
                                                      excerpt: "10/9"))])
        hub.applyEvent(askEvent("q1", status: "running"))  // late, out of order
        XCTAssertEqual(hub.ask?.run?.status, "done")
        // A summary's events do not touch the question, nor the question's the summary.
        XCTAssertNil(hub.summary)
        hub.closeAsk()
        XCTAssertNil(hub.ask)
    }

    /// M203: an answer citing a page and a file, from the event: its sources in [n] order.
    func testAnAnswersPagesAndFilesComeWithIt() async {
        let api = FakeAiApi()
        let hub = AiHub(api: api)
        await hub.startAsk(AiAskRequest(question: "GPU サーバ"))
        let page: JSONValue = .object(["n": .number(2), "kind": .string("page"), "title": .string("GPU サーバの使い方"),
                                       "path": .string("ドキュメント / 研究室の手引き"), "page_id": .string(pageId), "file_id": .null,
                                       "location_id": .null, "page_number": .null, "updated_at": .string("2026-11-02T03:00:00Z"),
                                       "excerpt": .string("GPU サーバは予約制です")])
        let file: JSONValue = .object(["n": .number(3), "kind": .string("file"), "title": .string("運用メモ.pdf"),
                                       "path": .string("ドライブ / 研究室ドライブ / 2025 年度"), "page_id": .null, "file_id": .string(fileId),
                                       "location_id": .string(locationId), "page_number": .number(2), "updated_at": .string("2025-12-01T03:00:00Z"),
                                       "excerpt": .string("電源は月曜に落とします")])
        hub.applyEvent(askEvent("q1", status: "done", output: "予約制です [2][3]、予約は [1]", sources: [source], docSources: [file, page]))
        guard case .done(_, _, let sources) = hub.ask?.phase else { return XCTFail("\(String(describing: hub.ask?.phase))") }
        XCTAssertEqual(sources.map(\.n), [1, 2, 3])
        XCTAssertEqual(sources.dropFirst().map(\.target), [.page(pageId), .file(fileId, page: 2)])
    }

    func testAnEventBeforeThePostAnswersIsKept() async {
        let api = FakeAiApi()
        let hub = AiHub(api: api)
        api.beforeAskAnswers = { hub.applyEvent(askEvent("q1", status: "running")) }
        await hub.startAsk(AiAskRequest(question: "日程"))
        XCTAssertEqual(hub.ask?.phase, .working(running: true))
    }

    func testClosingWhileThePostIsOnItsWayDropsTheAnswer() async {
        let api = FakeAiApi()
        let hub = AiHub(api: api)
        api.beforeAskAnswers = { hub.closeAsk() }
        await hub.startAsk(AiAskRequest(question: "日程"))
        XCTAssertNil(hub.ask)
    }

    func testAFailedRunShowsItsReason() async {
        let api = FakeAiApi()
        let hub = AiHub(api: api)
        await hub.startAsk(AiAskRequest(question: "日程"))
        hub.applyEvent(askEvent("q1", status: "failed", error: "質問に使うボットが無効になりました"))
        XCTAssertEqual(hub.ask?.phase, .failed("答えられませんでした：質問に使うボットが無効になりました"))
    }

    func testRefusalsAreWordedRefreshTheStatusAndTheTarget() async {
        let api = FakeAiApi()
        api.status = .success(AiStatusOut(available: true, summaryAvailable: true, agents: []))
        let hub = AiHub(api: api)
        await hub.refreshStatus()
        api.status = .success(AiStatusOut(available: true, summaryAvailable: false, agents: []))
        api.askResult = .failure(ApiError.api(status: 429, code: "ai_budget_exceeded", message: ""))
        await hub.startAsk(AiAskRequest(question: "日程"))
        XCTAssertEqual(hub.ask?.phase, .failed(ErrorMessages.byCode["ai_budget_exceeded"]!))
        XCTAssertFalse(hub.summaryAvailable)  // the entry hides
        XCTAssertEqual(hub.askTargetEpoch, 1)  // the line is read again

        api.askResult = .failure(ApiError.api(status: 503, code: "search_busy", message: ""))
        await hub.retryAsk()
        XCTAssertEqual(hub.ask?.phase, .failed(ErrorMessages.byCode["search_busy"]!))
        XCTAssertEqual(hub.askTargetEpoch, 1)

        // 「もう一度」 that works: the same question, a fresh request.
        api.askResult = .success(AiRunOut(id: "q2", kind: "ask", status: "pending", channelId: ""))
        await hub.retryAsk()
        XCTAssertEqual(hub.ask?.phase, .working(running: false))
        XCTAssertEqual(api.asked.map(\.question), ["日程", "日程", "日程"])
        XCTAssertEqual(Set(api.asked.map(\.id)).count, 3)
    }

    func testReconnectingReadsTheOpenQuestionAgain() async {
        let api = FakeAiApi()
        let hub = AiHub(api: api)
        await hub.startAsk(AiAskRequest(question: "日程"))
        api.runs["q1"] = AiRunOut(id: "q1", kind: "ask", status: "done", channelId: "", output: "答え", question: "日程")
        await hub.resync()
        XCTAssertEqual(api.runReads, ["q1"])
        XCTAssertEqual(hub.ask?.phase, .done(output: "答え", omittedCount: 0, sources: []))
        await hub.resync()
        XCTAssertEqual(api.runReads, ["q1"])  // finished: not read again
    }

    func testTargetAndHistory() async {
        let api = FakeAiApi()
        let hub = AiHub(api: api)
        // An older server (404): nothing known, the entry hidden.
        let none = await hub.loadAskTarget(question: "日程", channelId: nil)
        XCTAssertNil(none)
        let target = AiAskTargetOut(available: true, provider: "anthropic", model: "claude-opus-5-5", agentName: "ちくわ")
        api.askTargetResult = .success(target)
        let read = await hub.loadAskTarget(question: "日程", channelId: "c1")
        XCTAssertEqual(read, target)
        XCTAssertEqual(api.askTargetReads, ["日程|", "日程|c1"])

        let past = AiRunOut(id: "q9", kind: "ask", status: "done", channelId: "c1", output: "前の答え", question: "前の質問")
        api.history = .success([past, AiRunOut(id: "s1", kind: "summary", status: "done", channelId: "c1")])
        let runs = await hub.askHistory()
        XCTAssertEqual(runs, [past])
        XCTAssertEqual(api.historyReads, ["ask"])
        api.history = .failure(ApiError.network(URLError(.timedOut)))
        let failed = await hub.askHistory()
        XCTAssertNil(failed)

        // A past question opens as it is (no POST); a running one is read again.
        hub.showAskRun(past)
        XCTAssertEqual(hub.ask?.question, "前の質問")
        XCTAssertEqual(hub.ask?.request.channelId, "c1")
        XCTAssertEqual(hub.ask?.phase, .done(output: "前の答え", omittedCount: 0, sources: []))
        XCTAssertEqual(api.asked, [])
        XCTAssertEqual(api.runReads, [])
    }
}
