import SwiftUI
import XCTest
@testable import ChikuwaChat

/// A fake of the recognizer: the test says what was heard, and how the steps go.
@MainActor
final class FakeTranscriber: LiveTranscriber {
    var onUpdate: ((TranscriptUpdate) -> Void)?
    var onInterruption: (() -> Void)?
    var onFailure: ((RecordingFailure) -> Void)?
    var prepareError: RecordingFailure?
    var progressSteps: [Double] = []
    /// What `finish` delivers last (the recognizer's final pieces).
    var lastPieces: [String] = []
    private(set) var calls: [String] = []

    func prepare(progress: @escaping @MainActor (Double) -> Void) async throws {
        calls.append("prepare")
        for step in progressSteps { progress(step) }
        if let prepareError { throw prepareError }
    }

    func start() throws { calls.append("start") }

    func pause() async { calls.append("pause") }

    func finish() async {
        calls.append("finish")
        for piece in lastPieces { onUpdate?(.final(piece)) }
    }

    func cancel() { calls.append("cancel") }

    func hear(_ update: TranscriptUpdate) { onUpdate?(update) }
}

/// A fake of the post's calls: what each answers, and what was sent.
@MainActor
final class FakeRecordingApi: RecordingApi {
    var uploadResults: [Result<AttachmentOut, Error>] = []
    var postResults: [Result<MessageOut, Error>] = []
    var minutesResults: [Result<AiRunOut, Error>] = []
    var target: Result<AiSummaryTargetOut, Error> = .failure(ApiError.api(status: 404, code: "http_404", message: ""))
    private(set) var uploads: [(name: String, type: String, text: String)] = []
    private(set) var posts: [(channelId: String, clientMsgId: String, body: String, parentId: String?, attachmentIds: [String])] = []
    private(set) var minutesRequests: [String] = []
    private(set) var targetReads: [String] = []

    static func attachment(_ id: String) -> AttachmentOut {
        AttachmentOut(id: id, filename: "f.md", contentType: "text/markdown", sizeBytes: 10, width: nil, height: nil, hasThumbnail: false,
                      status: "ready", createdAt: "")
    }

    static func message(_ id: String, clientMsgId: String, body: String = "") -> MessageOut {
        MessageOut(id: id, channelId: "c1", senderId: "me", seq: 5, updatedSeq: 5, clientMsgId: clientMsgId, body: body,
                   createdAt: "2026-12-03T05:42:00Z", editedAt: nil, deleted: false)
    }

    private func next<T>(_ results: inout [Result<T, Error>], _ fallback: T) throws -> T {
        guard !results.isEmpty else { return fallback }
        return try results.removeFirst().get()
    }

    func uploadAttachment(data: Data, filename: String, contentType: String) async throws -> AttachmentOut {
        uploads.append((filename, contentType, String(decoding: data, as: UTF8.self)))
        return try next(&uploadResults, Self.attachment("a\(uploads.count)"))
    }

    func postMessage(channelId: String, clientMsgId: String, body: String, parentId: String?, attachmentIds: [String],
                     options: SendOptions) async throws -> (MessageOut, Bool) {
        posts.append((channelId, clientMsgId, body, parentId, attachmentIds))
        return (try next(&postResults, Self.message("m1", clientMsgId: clientMsgId, body: body)), true)
    }

    func minutesTarget(channelId: String) async throws -> AiSummaryTargetOut {
        targetReads.append(channelId)
        return try target.get()
    }

    func requestMinutes(messageId: String) async throws -> AiRunOut {
        minutesRequests.append(messageId)
        return try next(&minutesResults, AiRunOut(id: "run1", kind: "minutes", status: "pending", channelId: "c1"))
    }
}

/// A clock the test moves.
@MainActor
final class FakeClock {
    var now: Date
    init(_ now: Date) { self.now = now }
    func advance(_ seconds: TimeInterval) { now = now.addingTimeInterval(seconds) }
}

@MainActor
final class RecordingTests: XCTestCase {
    private var tokyo: Calendar {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "Asia/Tokyo")!
        return calendar
    }

    /// 2026-12-03 14:00 in Tokyo.
    private var start: Date { tokyo.date(from: DateComponents(year: 2026, month: 12, day: 3, hour: 14, minute: 0))! }

    private var folder: URL!

    override func setUp() {
        super.setUp()
        folder = FileManager.default.temporaryDirectory.appendingPathComponent("recordings-\(UUID().uuidString)", isDirectory: true)
    }

    override func tearDown() {
        try? FileManager.default.removeItem(at: folder)
        super.tearDown()
    }

    // MARK: title, file name, durations

    func testTitleAndFileName() {
        XCTAssertEqual(RecordingRules.title(start: start, duration: 42 * 60, calendar: tokyo), "録音 12月3日 14:00（42分）")
        XCTAssertEqual(RecordingRules.fileName(start: start, calendar: tokyo), "録音 2026-12-03 1400.md")
        let morning = tokyo.date(from: DateComponents(year: 2027, month: 1, day: 9, hour: 9, minute: 5))!
        XCTAssertEqual(RecordingRules.title(start: morning, duration: 95 * 60, calendar: tokyo), "録音 1月9日 09:05（1時間35分）")
        XCTAssertEqual(RecordingRules.fileName(start: morning, calendar: tokyo), "録音 2027-01-09 0905.md")
    }

    func testDurationLabels() {
        XCTAssertEqual(RecordingRules.durationLabel(0), "1分未満")
        XCTAssertEqual(RecordingRules.durationLabel(29), "1分未満")
        XCTAssertEqual(RecordingRules.durationLabel(31), "1分")
        XCTAssertEqual(RecordingRules.durationLabel(42 * 60 + 20), "42分")
        XCTAssertEqual(RecordingRules.durationLabel(59 * 60 + 40), "1時間")
        XCTAssertEqual(RecordingRules.durationLabel(125 * 60), "2時間5分")
    }

    func testElapsedLabel() {
        XCTAssertEqual(RecordingRules.elapsedLabel(0), "0:00")
        XCTAssertEqual(RecordingRules.elapsedLabel(65.7), "1:05")
        XCTAssertEqual(RecordingRules.elapsedLabel(42 * 60 + 5), "42:05")
        XCTAssertEqual(RecordingRules.elapsedLabel(3723), "1:02:03")
        XCTAssertEqual(RecordingRules.elapsedLabel(-3), "0:00")
    }

    // MARK: joining the pieces

    func testJoiningJapanesePieces() {
        XCTAssertEqual(RecordingRules.join(["今日の議題は", "二つです。", "まず予算。", " ", "次に日程"]),
                       "今日の議題は二つです。\nまず予算。\n次に日程")
    }

    func testJoiningLatinPieces() {
        XCTAssertEqual(RecordingRules.join(["the budget", "is fine.", "Next", "week"]), "the budget is fine.\nNext week")
        XCTAssertEqual(RecordingRules.join(["AI", "の話", "GPU 2", "枚"]), "AIの話GPU 2枚")
        XCTAssertEqual(RecordingRules.join(["  hello ", "", "\n", "world?"]), "hello world?")
        XCTAssertEqual(RecordingRules.join([]), "")
    }

    // MARK: body and file

    func testBodyIsTheTitleAndTheFirstLines() {
        let transcript = "一行目。\n\n二行目。\n三行目。\n四行目。"
        XCTAssertEqual(RecordingRules.body(title: "定例", transcript: transcript), "定例\n\n一行目。\n二行目。\n三行目。\n…")
        XCTAssertEqual(RecordingRules.body(title: "定例", transcript: "一行目。\n二行目。"), "定例\n\n一行目。\n二行目。")
        XCTAssertEqual(RecordingRules.body(title: " 定例\n第3回 ", transcript: "  "), "定例 第3回")
        let long = String(repeating: "あ", count: 300)
        XCTAssertEqual(RecordingRules.body(title: "t", transcript: long), "t\n\n" + String(repeating: "あ", count: 120) + "…")
        XCTAssertEqual(RecordingRules.cleanTitle(String(repeating: "x", count: 250)).count, 200)
        XCTAssertLessThan(RecordingRules.body(title: String(repeating: "題", count: 1000), transcript: String(repeating: "文\n", count: 9000)).count, 20_000)
    }

    func testMarkdownFile() {
        XCTAssertEqual(RecordingRules.markdown(title: "録音 12月3日 14:00（42分）", transcript: "\n一行目。\n二行目。\n"),
                       "# 録音 12月3日 14:00（42分）\n\n一行目。\n二行目。\n")
    }

    // MARK: where the entry shows

    private func channel(archived: Bool = false, member: Bool = true, policy: String? = nil, role: String = "member") -> ChannelState {
        var out = ChannelOut(id: "c1", type: "public", name: "lab", topic: nil, purpose: nil, archived: archived, createdBy: nil, lastSeq: 0,
                             lastMessageAt: nil, createdAt: "", updatedAt: "", membership: MembershipOut(role: role, joinedAt: ""), dmUserIds: nil)
        out.postingPolicy = policy
        return ChannelState(channel: out, isMember: member, syncedSeq: nil, lastSeq: 0, hasOlder: false)
    }

    func testEntryShowsOnlyWhereRecordingAndPostingWork() {
        let able = RecordingRules.Capability(engine: .analyzer, languages: ["ja-JP"], microphone: .granted)
        XCTAssertEqual(RecordingRules.entry(able, channel: channel(), parentId: nil, isAdmin: false), .available)
        // Not yet known, no recognizer, no language, no microphone.
        XCTAssertEqual(RecordingRules.entry(nil, channel: channel(), parentId: nil, isAdmin: false), .hidden)
        XCTAssertEqual(RecordingRules.entry(.init(engine: nil, languages: []), channel: channel(), parentId: nil, isAdmin: false), .hidden)
        XCTAssertEqual(RecordingRules.entry(.init(engine: .legacy, languages: []), channel: channel(), parentId: nil, isAdmin: false), .hidden)
        XCTAssertEqual(RecordingRules.entry(.init(engine: .analyzer, languages: ["ja-JP"], hasMicrophone: false), channel: channel(), parentId: nil,
                                            isAdmin: false), .hidden)
        // A thread's composer, an archived conversation, one I am not in, an announcement channel I may not post in.
        XCTAssertEqual(RecordingRules.entry(able, channel: channel(), parentId: "p1", isAdmin: false), .hidden)
        XCTAssertEqual(RecordingRules.entry(able, channel: channel(archived: true), parentId: nil, isAdmin: false), .hidden)
        XCTAssertEqual(RecordingRules.entry(able, channel: channel(member: false), parentId: nil, isAdmin: false), .hidden)
        XCTAssertEqual(RecordingRules.entry(able, channel: nil, parentId: nil, isAdmin: false), .hidden)
        XCTAssertEqual(RecordingRules.entry(able, channel: channel(policy: "owners"), parentId: nil, isAdmin: false), .hidden)
        XCTAssertEqual(RecordingRules.entry(able, channel: channel(policy: "owners"), parentId: nil, isAdmin: true), .available)
        XCTAssertEqual(RecordingRules.entry(able, channel: channel(policy: "owners", role: "owner"), parentId: nil, isAdmin: false), .available)
    }

    func testRefusedPermissionsKeepTheRowWithWhereToAllowIt() {
        let micDenied = RecordingRules.Capability(engine: .analyzer, languages: ["ja-JP"], microphone: .denied)
        XCTAssertEqual(RecordingRules.entry(micDenied, channel: channel(), parentId: nil, isAdmin: false),
                       .needsPermission("マイクが許可されていません。設定の Taylis で「マイク」をオンにしてください"))
        // Speech recognition is asked for only on the SFSpeechRecognizer path.
        let speechDenied = RecordingRules.Capability(engine: .legacy, languages: ["ja-JP"], microphone: .granted, speech: .denied)
        XCTAssertEqual(RecordingRules.entry(speechDenied, channel: channel(), parentId: nil, isAdmin: false),
                       .needsPermission("音声認識が許可されていません。設定の Taylis で「音声認識」をオンにしてください"))
        var analyzer = speechDenied
        analyzer.engine = .analyzer
        XCTAssertEqual(RecordingRules.entry(analyzer, channel: channel(), parentId: nil, isAdmin: false), .available)
        // Not asked yet: available (the screen asks).
        XCTAssertEqual(RecordingRules.entry(.init(engine: .legacy, languages: ["ja-JP"]), channel: channel(), parentId: nil, isAdmin: false), .available)
    }

    func testLanguagesOffered() {
        XCTAssertEqual(RecordingRules.candidateLanguages(ui: .ja), ["ja-JP"])
        XCTAssertEqual(RecordingRules.candidateLanguages(ui: .en), ["en-US", "ja-JP"])
        XCTAssertEqual(RecordingRules.candidateLanguages(ui: .zhHans), ["zh-CN", "ja-JP"])
        XCTAssertEqual(RecordingRules.initialLanguage(["en-US", "ja-JP"], remembered: "ja-JP"), "ja-JP")
        XCTAssertEqual(RecordingRules.initialLanguage(["en-US", "ja-JP"], remembered: "zh-CN"), "en-US")
        XCTAssertEqual(RecordingRules.initialLanguage(["ja-JP"], remembered: nil), "ja-JP")
        XCTAssertNil(RecordingRules.initialLanguage([], remembered: "ja-JP"))
    }

    // MARK: the minutes target

    func testMinutesTargetDecodingAndLine() throws {
        let full = try JSON.snakeDecoder.decode(AiMinutesTargetOut.self, from: Data(#"""
            {"available": true, "provider": "anthropic", "model": "claude-x", "agent_name": "研究室 AI", "reason": null, "extra": 1}
            """#.utf8))
        XCTAssertEqual(full, AiMinutesTargetOut(available: true, provider: "anthropic", model: "claude-x", agentName: "研究室 AI"))
        XCTAssertTrue(RecordingRules.offersMinutes(full))
        XCTAssertEqual(RecordingRules.minutesTargetLine(full), "文字起こしは 研究室 AI（Anthropic）に送られます")
        let noName = AiMinutesTargetOut(available: true, provider: "openai")
        XCTAssertEqual(RecordingRules.minutesTargetLine(noName), "文字起こしは OpenAI に送られます")
        let refused = try JSON.snakeDecoder.decode(AiMinutesTargetOut.self, from: Data(#"{"available": false, "reason": "ai_no_bot_in_channel"}"#.utf8))
        XCTAssertFalse(RecordingRules.offersMinutes(refused))
        XCTAssertNil(RecordingRules.minutesTargetLine(refused))
        XCTAssertFalse(RecordingRules.offersMinutes(nil))
    }

    func testOlderServerHidesTheToggle() async {
        let api = FakeRecordingApi()
        let session = RecordingSession(restoring: backup(), backups: nil) { _ in FakeTranscriber() }
        await session.loadMinutesTarget(api)
        XCTAssertEqual(api.targetReads, ["c1"])
        XCTAssertNil(session.minutesTarget)
        XCTAssertFalse(session.offersMinutes)
        api.target = .success(AiMinutesTargetOut(available: true, provider: "anthropic"))
        await session.loadMinutesTarget(api)
        XCTAssertTrue(session.offersMinutes)
        api.target = .failure(URLError(.notConnectedToInternet))
        await session.loadMinutesTarget(api)
        XCTAssertFalse(session.offersMinutes)
    }

    // MARK: texts

    func testTexts() {
        XCTAssertEqual(AiRules.errorText(ApiError.api(status: 409, code: "ai_no_bot_in_channel", message: "")), "この会話には AI のボットがいません")
        XCTAssertEqual(RecordingRules.minutesErrorText(ApiError.api(status: 409, code: "ai_no_bot_in_channel", message: "")),
                       "この会話には AI のボットがいません")
        XCTAssertEqual(RecordingRules.minutesErrorText(ApiError.api(status: 429, code: "ai_daily_limit", message: "")),
                       "今日の AI の利用回数の上限に達しました。明日またお試しください")
        XCTAssertEqual(RecordingRules.minutesFailureText(nil), "AI の要約を付けられませんでした")
        XCTAssertEqual(RecordingRules.minutesFailureText(" 時間切れ "), "AI の要約を付けられませんでした：時間切れ")
        let failures: [RecordingFailure] = [.microphoneDenied, .speechDenied, .unsupported, .noMicrophone, .model, .audio, .recognizer]
        XCTAssertEqual(Set(failures.map(\.text)).count, failures.count)
        XCTAssertEqual(failures.filter(\.opensSettings), [.microphoneDenied, .speechDenied])
    }

    // MARK: the post (R5, R6)

    private func backup(text: String = "一行目。\n二行目。") -> RecordingBackup {
        RecordingBackup(channelId: "c1", startedAt: start, duration: 42 * 60, language: "ja-JP", text: text, title: nil)
    }

    func testPostUploadsTheFileThenPostsThenAsksForTheMinutes() async {
        let api = FakeRecordingApi()
        let poster = RecordingPoster(clientMsgId: "k1")
        var posted: [MessageOut] = []
        var runs: [AiRunOut] = []
        let outcome = await poster.post(channelId: "c1", title: "定例", transcript: "一行目。\n二行目。", fileName: "録音 2026-12-03 1400.md",
                                        minutes: true, api: api, posted: { posted.append($0) }, minutesStarted: { runs.append($0) })
        XCTAssertEqual(outcome, .posted)
        XCTAssertEqual(api.uploads.map(\.name), ["録音 2026-12-03 1400.md"])
        XCTAssertEqual(api.uploads.first?.type, "text/markdown")
        XCTAssertEqual(api.uploads.first?.text, "# 定例\n\n一行目。\n二行目。\n")
        XCTAssertEqual(api.posts.count, 1)
        XCTAssertEqual(api.posts.first?.clientMsgId, "k1")
        XCTAssertEqual(api.posts.first?.body, "定例\n\n一行目。\n二行目。")
        XCTAssertNil(api.posts.first?.parentId)
        XCTAssertEqual(api.posts.first?.attachmentIds, ["a1"])
        XCTAssertEqual(api.minutesRequests, ["m1"])
        XCTAssertEqual(posted.map(\.id), ["m1"])
        XCTAssertEqual(runs.map(\.id), ["run1"])
        // Pressed again: nothing more goes out.
        _ = await poster.post(channelId: "c1", title: "定例", transcript: "x", fileName: "f.md", minutes: true, api: api)
        XCTAssertEqual(api.uploads.count, 1)
        XCTAssertEqual(api.posts.count, 1)
        XCTAssertEqual(api.minutesRequests.count, 1)
    }

    func testRetryAfterAFailedPostKeepsTheFileAndTheKey() async {
        let api = FakeRecordingApi()
        api.postResults = [.failure(URLError(.timedOut))]
        let poster = RecordingPoster(clientMsgId: "k1")
        let first = await poster.post(channelId: "c1", title: "t", transcript: "x", fileName: "f.md", minutes: false, api: api)
        XCTAssertEqual(first, .failed(ErrorMessages.text(for: URLError(.timedOut))))
        XCTAssertTrue(poster.messageSent)
        let second = await poster.post(channelId: "c1", title: "t", transcript: "x", fileName: "f.md", minutes: false, api: api)
        XCTAssertEqual(second, .posted)
        XCTAssertEqual(api.uploads.count, 1)
        XCTAssertEqual(api.posts.map(\.clientMsgId), ["k1", "k1"])
        XCTAssertEqual(api.posts.map(\.attachmentIds), [["a1"], ["a1"]])
        XCTAssertEqual(api.minutesRequests, [])
    }

    func testRetryAfterAFailedUploadUploadsAgainOnly() async {
        let api = FakeRecordingApi()
        api.uploadResults = [.failure(ApiError.api(status: 503, code: "http_503", message: ""))]
        let poster = RecordingPoster(clientMsgId: "k1")
        if case .failed = await poster.post(channelId: "c1", title: "t", transcript: "x", fileName: "f.md", minutes: true, api: api) {} else {
            XCTFail("the upload failed")
        }
        XCTAssertFalse(poster.messageSent)
        XCTAssertEqual(api.posts.count, 0)
        let outcome = await poster.post(channelId: "c1", title: "t", transcript: "x", fileName: "f.md", minutes: true, api: api)
        XCTAssertEqual(outcome, .posted)
        XCTAssertEqual(api.uploads.count, 2)
        XCTAssertEqual(api.posts.count, 1)
        XCTAssertEqual(api.minutesRequests.count, 1)
    }

    func testAnUploadTheServerNoLongerTakesGoesUpAgain() async {
        let api = FakeRecordingApi()
        api.postResults = [.failure(ApiError.api(status: 400, code: "attachment_invalid", message: ""))]
        let poster = RecordingPoster(clientMsgId: "k1")
        _ = await poster.post(channelId: "c1", title: "t", transcript: "x", fileName: "f.md", minutes: false, api: api)
        _ = await poster.post(channelId: "c1", title: "t", transcript: "x", fileName: "f.md", minutes: false, api: api)
        XCTAssertEqual(api.uploads.count, 2)
        XCTAssertEqual(api.posts.map(\.attachmentIds), [["a1"], ["a2"]])
        XCTAssertEqual(api.posts.map(\.clientMsgId), ["k1", "k1"])
    }

    func testRefusedMinutesLeaveThePostAndAreAskedAgainAlone() async {
        let api = FakeRecordingApi()
        api.minutesResults = [.failure(ApiError.api(status: 409, code: "ai_no_bot_in_channel", message: ""))]
        let poster = RecordingPoster(clientMsgId: "k1")
        let first = await poster.post(channelId: "c1", title: "t", transcript: "x", fileName: "f.md", minutes: true, api: api)
        XCTAssertEqual(first, .minutesFailed("この会話には AI のボットがいません"))
        XCTAssertNotNil(poster.message)
        let second = await poster.post(channelId: "c1", title: "t", transcript: "x", fileName: "f.md", minutes: true, api: api)
        XCTAssertEqual(second, .posted)
        XCTAssertEqual(api.uploads.count, 1)
        XCTAssertEqual(api.posts.count, 1)
        XCTAssertEqual(api.minutesRequests, ["m1", "m1"])
    }

    func testSessionPostAsksForMinutesOnlyWhereOfferedAndWanted() async {
        let store = RecordingBackupStore(directory: folder)
        store.save(backup())
        // No target (an older server): no minutes, whatever the toggle says.
        let api = FakeRecordingApi()
        let session = RecordingSession(restoring: backup(), backups: store) { _ in FakeTranscriber() }
        XCTAssertEqual(session.title, RecordingRules.title(start: start, duration: 42 * 60))
        let done = await session.post(api: api)
        XCTAssertTrue(done)
        XCTAssertEqual(session.postState, .done)
        XCTAssertEqual(api.minutesRequests, [])
        XCTAssertNil(store.load("c1"))  // posted: the copy goes
        // Offered and wanted: asked for; switched off: not.
        let offered = FakeRecordingApi()
        offered.target = .success(AiMinutesTargetOut(available: true, provider: "anthropic"))
        let second = RecordingSession(restoring: backup(), backups: nil) { _ in FakeTranscriber() }
        await second.loadMinutesTarget(offered)
        XCTAssertTrue(second.minutesWanted)
        _ = await second.post(api: offered)
        XCTAssertEqual(offered.minutesRequests, ["m1"])
        let third = RecordingSession(restoring: backup(), backups: nil) { _ in FakeTranscriber() }
        let off = FakeRecordingApi()
        off.target = offered.target
        await third.loadMinutesTarget(off)
        third.minutesWanted = false
        _ = await third.post(api: off)
        XCTAssertEqual(off.minutesRequests, [])
    }

    func testSessionLocksTheTextOnceTheMessageWentOut() async {
        let api = FakeRecordingApi()
        api.postResults = [.failure(URLError(.networkConnectionLost))]
        let session = RecordingSession(restoring: backup(), backups: nil) { _ in FakeTranscriber() }
        XCTAssertFalse(session.locked)
        let done = await session.post(api: api)
        XCTAssertFalse(done)
        XCTAssertEqual(session.postState, .failed(ErrorMessages.text(for: URLError(.networkConnectionLost))))
        XCTAssertTrue(session.locked)
        session.title = "  "
        _ = await session.post(api: api)
        XCTAssertEqual(api.posts.map(\.clientMsgId).count, 2)
        XCTAssertEqual(Set(api.posts.map(\.clientMsgId)).count, 1)
        XCTAssertFalse(api.posts[1].body.hasPrefix("  "))  // an emptied title falls back to the default
    }

    // MARK: the screen while recording

    /// The red 「録音中」 strip sits above the navigation bar: it used to cover the title and キャンセル (2026-12-07).
    /// Run with TEST_RUNNER_SNAPSHOT_DIR=<dir> to look at it.
    func testRecordingStripLeavesTheNavigationBarFree() async throws {
        let transcriber = FakeTranscriber()
        let session = RecordingSession(channelId: "c1", language: "ja-JP", backups: nil) { _ in transcriber }
        await session.start()
        XCTAssertEqual(session.phase, .recording)
        transcriber.hear(.final("今日の議題です。"))

        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: CGRect(x: 0, y: 0, width: 402, height: 874))
        let host = UIHostingController(rootView: RecordingScreen(controller: AppController(), session: session))
        window.rootViewController = host
        window.makeKeyAndVisible()
        defer { window.isHidden = true }
        RunLoop.current.run(until: Date().addingTimeInterval(0.8))

        func bars(in view: UIView) -> [UINavigationBar] {
            (view as? UINavigationBar).map { [$0] } ?? view.subviews.flatMap(bars)
        }
        let bar = try XCTUnwrap(bars(in: window).first)
        let top = bar.convert(bar.bounds, to: window).minY
        // The strip (about 36 pt) lies between the status bar and the navigation bar.
        XCTAssertGreaterThanOrEqual(top, window.safeAreaInsets.top + 24)

        if let dir = ProcessInfo.processInfo.environment["SNAPSHOT_DIR"] {
            let image = UIGraphicsImageRenderer(bounds: window.bounds).image { context in
                if !window.drawHierarchy(in: window.bounds, afterScreenUpdates: true) { window.layer.render(in: context.cgContext) }
            }
            let url = URL(fileURLWithPath: dir).appendingPathComponent("recording-strip.png")
            try image.pngData()?.write(to: url)
            print("snapshot written: \(url.path)")
        }
    }

    /// The 「録音中 … 戻る」 bar on the main screen (and the connection banner in the same place) sits above the tabs'
    /// navigation bars: it used to cover their titles and buttons (2026-12-07).
    func testRecordingBarLeavesTheTabsNavigationBarsFree() async throws {
        let transcriber = FakeTranscriber()
        let session = RecordingSession(channelId: "c1", language: "ja-JP", backups: nil) { _ in transcriber }
        await session.start()
        let controller = AppController()
        controller.store.setMe(UserMe(id: "me", username: "kano", displayName: "加納", role: "member", deactivatedAt: nil,
                                      createdAt: "", updatedAt: "", email: nil, mustChangePassword: false))
        controller.recording = session

        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: CGRect(x: 0, y: 0, width: 402, height: 874))
        window.rootViewController = UIHostingController(rootView: MainView(controller: controller))
        window.makeKeyAndVisible()
        defer { window.isHidden = true }
        RunLoop.current.run(until: Date().addingTimeInterval(0.8))

        func bars(in view: UIView) -> [UINavigationBar] {
            (view as? UINavigationBar).map { [$0] } ?? view.subviews.flatMap(bars)
        }
        let shown = bars(in: window).filter { !$0.isHidden && $0.window != nil && $0.bounds.height > 0 }
        XCTAssertFalse(shown.isEmpty)
        for bar in shown {
            XCTAssertGreaterThanOrEqual(bar.convert(bar.bounds, to: window).minY, window.safeAreaInsets.top + 24)
        }
    }

    // MARK: the session with a fake recognizer

    func testRecordingPauseResumeFinish() async {
        let clock = FakeClock(start)
        let transcriber = FakeTranscriber()
        transcriber.progressSteps = [0.5]
        transcriber.lastPieces = ["最後の一言。"]
        let store = RecordingBackupStore(directory: folder)
        let session = RecordingSession(channelId: "c1", language: "ja-JP", backups: store, now: { clock.now }) { language in
            XCTAssertEqual(language, "ja-JP")
            return transcriber
        }
        XCTAssertEqual(session.phase, .ready)
        await session.start()
        XCTAssertEqual(session.phase, .recording)
        XCTAssertEqual(transcriber.calls, ["prepare", "start"])
        transcriber.hear(.volatile("今日の"))
        XCTAssertEqual(session.transcript, "今日の")
        transcriber.hear(.final("今日の議題です。"))
        transcriber.hear(.volatile("予算に"))
        XCTAssertEqual(session.transcript, "今日の議題です。\n予算に")
        XCTAssertEqual(store.load("c1")?.text, "今日の議題です。")  // each finished piece is kept as it comes
        clock.advance(60)
        XCTAssertEqual(session.elapsed(at: clock.now), 60)
        await session.pause()
        XCTAssertEqual(session.phase, .paused(interrupted: false))
        XCTAssertEqual(store.load("c1")?.text, "今日の議題です。\n予算に")  // and everything heard at a pause
        clock.advance(600)  // a pause does not count
        XCTAssertEqual(session.elapsed(at: clock.now), 60)
        session.resume()
        XCTAssertEqual(session.phase, .recording)
        clock.advance(30)
        transcriber.hear(.final("予算について。"))
        await session.finish()
        XCTAssertEqual(transcriber.calls, ["prepare", "start", "pause", "start", "finish"])
        XCTAssertEqual(session.phase, .review)
        XCTAssertEqual(session.text, "今日の議題です。\n予算について。\n最後の一言。")
        XCTAssertEqual(session.title, RecordingRules.title(start: start, duration: 90))
        XCTAssertEqual(store.load("c1")?.text, session.text)
        XCTAssertEqual(store.load("c1")?.duration, 90)
        XCTAssertEqual(store.load("c1")?.title, session.title)
        XCTAssertEqual(store.load("c1")?.clientMsgId, session.poster.clientMsgId)
        session.discard()
        XCTAssertNil(store.load("c1"))
    }

    func testAnInterruptionPauses() async {
        let transcriber = FakeTranscriber()
        let session = RecordingSession(channelId: "c1", language: "ja-JP", backups: nil) { _ in transcriber }
        await session.start()
        transcriber.onInterruption?()
        for _ in 0..<20 where session.phase == .recording { await Task.yield() }
        XCTAssertEqual(session.phase, .paused(interrupted: true))
        session.resume()
        XCTAssertEqual(session.phase, .recording)
        transcriber.onFailure?(.recognizer)
        for _ in 0..<20 where session.phase == .recording { await Task.yield() }
        XCTAssertEqual(session.phase, .paused(interrupted: false))
        XCTAssertEqual(session.problem, .recognizer)
    }

    func testAFailedStartSaysWhy() async {
        let transcriber = FakeTranscriber()
        transcriber.prepareError = .microphoneDenied
        let session = RecordingSession(channelId: "c1", language: "ja-JP", backups: nil) { _ in transcriber }
        await session.start()
        XCTAssertEqual(session.phase, .failed(.microphoneDenied))
        XCTAssertEqual(transcriber.calls, ["prepare", "cancel"])
        XCTAssertFalse(session.hasText)
    }

    // MARK: the copy on the device

    func testBackupStoreKeepsOneCopyPerConversation() {
        let store = RecordingBackupStore(directory: folder)
        XCTAssertNil(store.load("c1"))
        store.save(backup())
        store.save(RecordingBackup(channelId: "../c2", startedAt: start, duration: 5, language: "en-US", text: "hello", title: "t"))
        XCTAssertEqual(store.load("c1"), backup())
        XCTAssertEqual(store.load("../c2")?.text, "hello")
        // Nothing climbs out of the folder.
        let files = (try? FileManager.default.contentsOfDirectory(atPath: folder.path)) ?? []
        XCTAssertEqual(files.count, 2)
        store.save(backup(text: "  "))
        XCTAssertNil(store.load("c1"))  // nothing worth restoring
        store.remove("../c2")
        XCTAssertNil(store.load("../c2"))
        store.save(backup())
        store.removeAll()
        XCTAssertFalse(FileManager.default.fileExists(atPath: folder.path))
    }

    func testRestoredSessionOpensTheReview() {
        let session = RecordingSession(restoring: RecordingBackup(channelId: "c1", startedAt: start, duration: 300, language: "ja-JP",
                                                                  text: "残っていた文。", title: "前の題名", clientMsgId: "k9"),
                                       backups: nil) { _ in FakeTranscriber() }
        XCTAssertEqual(session.poster.clientMsgId, "k9")  // a post retried after the app was closed is the same message
        XCTAssertEqual(session.phase, .review)
        XCTAssertEqual(session.title, "前の題名")
        XCTAssertEqual(session.text, "残っていた文。")
        XCTAssertTrue(session.hasText)
        XCTAssertEqual(session.fileName, RecordingRules.fileName(start: start))
    }

    // MARK: the minutes run (ai.run_updated)

    private func runEvent(_ id: String, status: String, error: String? = nil) -> JSONValue {
        var run: [String: JSONValue] = ["id": .string(id), "kind": .string("minutes"), "status": .string(status), "channel_id": .string("c1")]
        if let error { run["error"] = .string(error) }
        return .object(["run": .object(run)])
    }

    func testAFailedMinutesRunIsSaidOnce() {
        let hub = AiHub(api: FakeAiApi())
        var said: [String] = []
        hub.onMinutesFailed = { said.append($0) }
        hub.followMinutes(AiRunOut(id: "r1", kind: "minutes", status: "pending", channelId: "c1"))
        hub.applyEvent(runEvent("r1", status: "running"))
        hub.applyEvent(runEvent("r1", status: "failed", error: "上限"))
        hub.applyEvent(runEvent("r1", status: "failed", error: "上限"))
        XCTAssertEqual(said, ["AI の要約を付けられませんでした：上限"])
        // Done: nothing to say (the bot replied in the thread); another device's run: not followed here.
        hub.followMinutes(AiRunOut(id: "r2", kind: "minutes", status: "pending", channelId: "c1"))
        hub.applyEvent(runEvent("r2", status: "done"))
        hub.applyEvent(runEvent("r3", status: "failed"))
        XCTAssertEqual(said.count, 1)
        // The event came before the POST answered.
        hub.applyEvent(runEvent("r4", status: "failed"))
        hub.followMinutes(AiRunOut(id: "r4", kind: "minutes", status: "pending", channelId: "c1"))
        XCTAssertEqual(said, ["AI の要約を付けられませんでした：上限", "AI の要約を付けられませんでした"])
        // A minutes event never touches the summary sheet.
        XCTAssertNil(hub.summary)
    }
}
