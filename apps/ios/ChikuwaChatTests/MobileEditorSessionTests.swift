import XCTest
@testable import ChikuwaChat

/// M153a (docs/WIKI.md §30.4): the session between the bundled editor's bridge and the page's save loop (CanvasSaver):
/// what goes into the editor (people, emoji, the body, merges), what comes out of it (`changed` → the loop, the body
/// asked back on leave, the caret line, the pages and pictures it asks for, the links). The editor is a fake transport
/// that records the messages and lets the test answer; the server and the clock are the canvas tests' fakes.
final class MobileEditorSessionTests: XCTestCase {
    private static let body = "# 手順\n\n最初の行\n\n- [ ] 資料\n- [ ] 練習\n"

    @MainActor
    final class FakeTransport: EditorTransport {
        var sent: [EditorNativeMessage] = []
        var onMessage: ((EditorWebMessage) -> Void)?
        var onPageLost: (() -> Void)?
        func send(_ message: EditorNativeMessage) { sent.append(message) }
        /// The editor says so.
        func web(_ message: EditorWebMessage) { onMessage?(message) }
        /// The web process ended (the page is read again).
        func lose() { onPageLost?() }
        var types: [String] { sent.map(\.type) }
    }

    @MainActor
    final class FakeHost: MobileEditorHost {
        var people = [BridgePerson(id: "u1", username: "hanako", displayName: "花子")]
        var emoji = [BridgeEmoji(name: "lab", url: EditorBridge.emojiURL("lab"), label: "研究室", kind: "image", width: 32, height: 32)]
        var pages = [BridgePage(id: "p1", title: "設計メモ", icon: "📐", kind: "page")]
        var pageQueries: [String] = []
        func editorPeople() -> [BridgePerson] { people }
        func editorEmoji() -> [BridgeEmoji] { emoji }
        func editorPages(query: String) -> [BridgePage] {
            pageQueries.append(query)
            return pages
        }
        var editorLocale: String { "ja" }
    }

    @MainActor
    private struct Harness {
        let server: FakeCanvasServer
        let api: FakeCanvasApi
        let clock: ManualCanvasClock
        let saver: CanvasSaver
        let canvas: CanvasOut
        let transport: FakeTransport
        let host: FakeHost
        let session: MobileEditorSession
        var head: CanvasOut { server.head(canvas.id) }
    }

    private var cleanups: [() -> Void] = []

    override func tearDown() async throws {
        for cleanup in cleanups { cleanup() }
        cleanups = []
    }

    @MainActor
    private func harness(body: String = MobileEditorSessionTests.body, attach: Bool = true, caretLine: Int? = nil) async -> Harness {
        let server = FakeCanvasServer()
        let canvas = server.create(by: "alice", channelId: "lab", body: body)
        let api = FakeCanvasApi(server: server, userId: "bob")
        let clock = ManualCanvasClock()
        var options = CanvasSaverOptions()
        options.debounce = 2
        options.refreshDebounce = 0.5
        options.retryDelays = [1, 2]
        let saver = CanvasSaver(id: canvas.id, channelId: "lab", api: api, clock: clock, options: options)
        saver.load()
        await saver.settled()
        let transport = FakeTransport()
        let host = FakeHost()
        let session = MobileEditorSession(transport: transport, host: host)
        if attach { session.attach(saver: saver, caretLine: caretLine, theme: .dark) }
        cleanups.append {
            saver.dispose()
            clock.drain()
        }
        return Harness(server: server, api: api, clock: clock, saver: saver, canvas: canvas, transport: transport, host: host, session: session)
    }

    /// The observation of the saver's text lands on the main actor a tick later.
    @MainActor
    private func settle() async {
        for _ in 0..<20 { await Task.yield() }
    }

    /// Until the session asked the editor for its body (`commit` / `detach` started with `async let` run as a child task:
    /// a few yields are not always enough for it to get there under a full run's load, and an answer sent before the
    /// question finds no one waiting).
    @MainActor
    private func asked(_ h: Harness, id: Int = 1) async {
        let deadline = Date().addingTimeInterval(5)
        while !h.transport.sent.contains(.requestBody(id: id)), Date() < deadline {
            await Task.yield()
            try? await Task.sleep(nanoseconds: 1_000_000)
        }
    }

    /// The bundled editor as far as the merge rules go (apps/desktop/src/mobileEditor/bridgeEnv.tsx BridgeSink and
    /// PageEditor's canReplace): what it shows, the body (`gen`) it writes on, the texts it handed over (`seq`), a
    /// `replace` held while a composition is open or an edit waits to be written, dropped by that edit or when it is
    /// stale (`seq`). What it sends waits in `outbox` until `deliver()` (a message on its way to the app); `pump()` takes
    /// what the session sent since.
    @MainActor
    private final class EditorModel {
        private let h: Harness
        private var read = 0
        private(set) var text = ""
        private var handed = ""
        private var baseGen: Int?
        private var seq = 0
        private var composing = false
        private var unwritten = false
        private var held: (body: String, gen: Int?, seq: Int?)?
        var checksSeq = true
        private var outbox: [EditorWebMessage] = []
        var holding: Bool { held != nil }

        init(_ h: Harness) {
            self.h = h
            pump()
        }

        func pump() {
            while read < h.transport.sent.count {
                let message = h.transport.sent[read]
                read += 1
                switch message {
                case .load(let body, _, _, _, _, _, _, let gen):
                    text = body
                    handed = body
                    baseGen = gen
                    seq = 0
                    held = nil
                case .replace(let body, let gen, let seq):
                    replace(body, gen: gen, seq: seq)
                default: break
                }
            }
        }

        private func stale(_ seq: Int?) -> Bool { checksSeq && seq.map { $0 < self.seq } == true }

        private func replace(_ body: String, gen: Int?, seq: Int?) {
            if body == text {
                handed = body
                baseGen = gen
                held = nil
                return
            }
            if stale(seq) {
                held = nil
                return
            }
            if composing || unwritten {
                held = (body, gen, seq)
                return
            }
            apply(body, gen: gen)
        }

        private func apply(_ body: String, gen: Int?) {
            held = nil
            text = body
            handed = body
            baseGen = gen
        }

        /// A keystroke (not written out yet).
        func type(_ next: String) {
            text = next
            unwritten = true
        }

        /// Typing inside an IME composition.
        func compose(_ next: String) {
            composing = true
            type(next)
        }

        /// The composition is converted (the text as converted, still to be written out).
        func endComposition(_ converted: String) {
            composing = false
            type(converted)
        }

        /// The 300 ms write-out: `changed` (a held body is dropped by it).
        func writeOut() {
            unwritten = false
            guard text != handed else {
                if let held, !composing, !stale(held.seq) { apply(held.body, gen: held.gen) }
                return
            }
            held = nil
            handed = text
            seq += 1
            outbox.append(.changed(body: text, dirty: true, baseGen: baseGen, seq: seq))
        }

        func deliver() {
            let messages = outbox
            outbox = []
            for message in messages { h.transport.web(message) }
        }
    }

    // MARK: into the editor

    @MainActor
    func testAttachSendsPeopleEmojiThenTheBody() async {
        let h = await harness(caretLine: 4)
        XCTAssertEqual(h.transport.types, ["providePeople", "provideEmoji", "load"])
        XCTAssertEqual(h.transport.sent[0], .providePeople(h.host.people))
        XCTAssertEqual(h.transport.sent[1], .provideEmoji(h.host.emoji))
        XCTAssertEqual(h.transport.sent[2], .load(body: Self.body, title: nil, theme: .dark, readOnly: false, caretLine: 4, locale: "ja",
                                                  attachmentUrl: "taylis-editor://app/attachment/{id}", gen: 1))
        XCTAssertEqual(h.session.caretLine, 4)
        XCTAssertEqual(h.session.loadCount, 1)
    }

    @MainActor
    func testAMergedBodyFromTheServerGoesInAsReplace() async throws {
        let h = await harness()
        // Bob types on one line; alice saves another line on the head meanwhile.
        let typed = Self.body.replacingOccurrences(of: "最初の行", with: "最初の行を直した")
        h.transport.web(.changed(body: typed, dirty: true))
        XCTAssertEqual(h.saver.text, typed)
        XCTAssertEqual(h.saver.status, .editing)
        try h.server.saveOnHead("alice", h.canvas.id, Self.body.replacingOccurrences(of: "- [ ] 練習", with: "- [x] 練習"))
        await h.clock.advance(2)
        await h.saver.settled()
        await settle()
        XCTAssertEqual(h.saver.status, .saved)
        let merged = h.head.body
        XCTAssertTrue(merged.contains("最初の行を直した") && merged.contains("- [x] 練習"), merged)
        XCTAssertEqual(h.saver.text, merged)
        XCTAssertEqual(h.transport.types.last, "replace")
        XCTAssertEqual(h.transport.sent.last, .replace(body: merged, gen: h.saver.textLineage))
    }

    /// The simulator's data loss (2026-10-10, §30.4) with M153b's rule (§30.6): the merge goes in while the editor is
    /// focused and composing. The editor holds it (IME), the converted text drops it (written on the body before the
    /// merge, `baseGen` 1), the loop saves that text on the version it was written on and the server merges again: the
    /// other person's line survives, and the merged body comes in at once, keyboard up.
    @MainActor
    func testAMergeGoesInWhileTheEditorComposesAndNothingIsLost() async throws {
        let h = await harness()
        let editor = EditorModel(h)
        editor.compose(Self.body.replacingOccurrences(of: "最初の行", with: "最初の行にほん"))
        editor.writeOut() // the 300 ms write-out of the text being composed (`changed`, seq 1)
        editor.deliver()
        try h.server.saveOnHead("alice", h.canvas.id, Self.body + "\n相手の行\n")
        await h.clock.advance(2)
        await h.saver.settled()
        await settle()
        XCTAssertTrue(h.head.body.contains("相手の行") && h.head.body.contains("最初の行にほん"), h.head.body)
        XCTAssertEqual(h.transport.types.last, "replace", "the merge goes out while the editor is focused")
        editor.pump()
        XCTAssertTrue(editor.holding, "held: a composition is open")
        XCTAssertFalse(editor.text.contains("相手の行"))
        // The composition is converted: the edit drops the held body (its text is still on gen 1).
        editor.endComposition(Self.body.replacingOccurrences(of: "最初の行", with: "最初の行日本"))
        XCTAssertTrue(editor.holding, "still held: the converted text waits to be written")
        editor.writeOut()
        XCTAssertFalse(editor.holding, "dropped by the edit")
        editor.deliver()
        await h.clock.advance(2)
        await h.saver.settled()
        await settle()
        XCTAssertTrue(h.head.body.contains("相手の行"), "the other person's line survives: \(h.head.body)")
        XCTAssertTrue(h.head.body.contains("最初の行日本") && !h.head.body.contains("にほん"), h.head.body)
        // The merged body is in the editor without the keyboard going away.
        editor.pump()
        XCTAssertEqual(editor.text, h.head.body)
        XCTAssertEqual(h.saver.text, h.head.body)
    }

    /// M153b: a merge computed before the editor's latest text reached the app (its `changed` on the way) carries the
    /// `seq` of the text the app had; the editor drops it instead of taking that text off the screen. Without the check
    /// (the bundle of M153a), the text typed after that went on the merged body and the text on the way was lost.
    @MainActor
    func testAMergeComputedBeforeTheEditorsLatestTextArrivedIsDropped() async throws {
        for checksSeq in [true, false] {
            let h = await harness(body: "a\nb\nc")
            let editor = EditorModel(h)
            editor.checksSeq = checksSeq
            editor.type("A\nb\nc")
            editor.writeOut()
            editor.deliver()
            XCTAssertEqual(h.saver.text, "A\nb\nc")
            // "B" is written out (seq 2) but still on its way when the save of "A" lands with alice's line merged in.
            editor.type("AB\nb\nc")
            editor.writeOut()
            try h.server.saveOnHead("alice", h.canvas.id, "a\nb\nREMOTE")
            await h.clock.advance(2)
            await h.saver.settled()
            await settle()
            XCTAssertEqual(h.head.body, "A\nb\nREMOTE")
            XCTAssertEqual(h.transport.sent.last, .replace(body: "A\nb\nREMOTE", gen: 2, seq: 1))
            editor.pump()
            if checksSeq {
                XCTAssertEqual(editor.text, "AB\nb\nc", "dropped: the text on its way stays on screen")
                editor.type("ABC\nb\nc")
            } else {
                XCTAssertEqual(editor.text, "A\nb\nREMOTE", "the old bundle took it: 「B」 went off the screen")
                editor.type("AC\nb\nREMOTE")
            }
            editor.writeOut()
            editor.deliver()
            await h.clock.advance(2)
            await h.saver.settled()
            await settle()
            if checksSeq {
                XCTAssertEqual(h.head.body, "ABC\nb\nREMOTE")
                editor.pump()
                XCTAssertEqual(editor.text, "ABC\nb\nREMOTE", "the merge with every text comes in")
            } else {
                XCTAssertEqual(h.head.body, "AC\nb\nREMOTE", "the hazard the seq check removes: 「B」 lost")
            }
        }
    }

    @MainActor
    func testSomeoneElsesVersionWhileIdleGoesInAsReplace() async throws {
        let h = await harness()
        let theirs = Self.body + "\n追記\n"
        try h.server.saveOnHead("alice", h.canvas.id, theirs)
        h.saver.remoteVersion(2)
        await h.clock.advance(0.5)
        await h.saver.settled()
        await settle()
        XCTAssertEqual(h.saver.text, theirs)
        XCTAssertEqual(h.transport.sent.last, .replace(body: theirs, gen: 2))
        // The editor's own `changed` never comes back as a replace.
        let count = h.transport.sent.count
        h.transport.web(.changed(body: theirs + "x", dirty: true))
        await settle()
        XCTAssertEqual(h.transport.sent.count, count)
    }

    @MainActor
    func testATickInTheReadingViewGoesInAsReplace() async {
        let h = await harness()
        let ticked = Self.body.replacingOccurrences(of: "- [ ] 資料", with: "- [x] 資料")
        h.saver.edit(ticked, external: true)
        await settle()
        XCTAssertEqual(h.transport.sent.last, .replace(body: ticked, gen: 2))
    }

    @MainActor
    func testThemeIsSentOnlyWhenItChanges() async {
        let h = await harness()
        let count = h.transport.sent.count
        h.session.setTheme(.dark)
        XCTAssertEqual(h.transport.sent.count, count)
        h.session.setTheme(.light)
        XCTAssertEqual(h.transport.sent.last, .setTheme(.light))
        h.session.setViewport(keyboardHeight: 0, safeBottom: 34)
        XCTAssertEqual(h.transport.sent.last, .setViewport(keyboardHeight: 0, safeBottom: 34))
        h.session.command(.bold)
        XCTAssertEqual(h.transport.sent.last, .command(.bold))
    }

    // MARK: out of the editor

    @MainActor
    func testChangedGoesToTheSaveLoopAndIsSavedAfterThePause() async {
        let h = await harness()
        let typed = Self.body + "\n書き足した\n"
        h.transport.web(.changed(body: typed, dirty: true))
        XCTAssertEqual(h.saver.status, .editing)
        XCTAssertEqual(h.api.calls.count, 0)
        await h.clock.advance(2)
        await h.saver.settled()
        XCTAssertEqual(h.api.calls.count, 1)
        XCTAssertEqual(h.head.body, typed)
        XCTAssertEqual(h.saver.status, .saved)
    }

    @MainActor
    func testCommitAsksTheBodyBackAndKeepsTheCaretLine() async {
        let h = await harness()
        let typed = Self.body + "\n最後の言葉\n"
        async let line = h.session.commit(timeout: 1)
        await asked(h)
        XCTAssertEqual(h.transport.sent.last, .requestBody(id: 1))
        h.transport.web(.bodyRequested(body: typed, dirty: true, caretLine: 7))
        let got = await line
        XCTAssertEqual(got, 7)
        XCTAssertEqual(h.session.caretLine, 7)
        XCTAssertEqual(h.saver.text, typed)
        XCTAssertEqual(h.saver.status, .editing)
    }

    @MainActor
    func testCommitGivesUpWhenTheEditorDoesNotAnswer() async {
        let h = await harness()
        h.transport.web(.caret(line: 3))
        let started = Date()
        let line = await h.session.commit(timeout: 0.05)
        XCTAssertLessThan(Date().timeIntervalSince(started), 1)
        XCTAssertEqual(line, 3)
        XCTAssertEqual(h.saver.text, Self.body)
    }

    @MainActor
    func testDetachTakesTheBodyAndSavesAtOnce() async {
        let h = await harness()
        let typed = Self.body + "\n閉じる前\n"
        async let done: Void = h.session.detach()
        await asked(h)
        h.transport.web(.bodyRequested(body: typed, dirty: true, caretLine: 1))
        await done
        XCTAssertEqual(h.head.body, typed, "saved without waiting for the pause")
        XCTAssertEqual(h.saver.status, .saved)
        // Detached: nothing more goes in.
        let count = h.transport.sent.count
        h.saver.edit(typed + "x", external: true)
        await settle()
        XCTAssertEqual(h.transport.sent.count, count)
    }

    @MainActor
    func testPagesPeopleAndPicturesAreAnswered() async {
        let h = await harness()
        h.transport.web(.needPages(query: "設計"))
        XCTAssertEqual(h.host.pageQueries, ["設計"])
        XCTAssertEqual(h.transport.sent.last, .providePages(query: "設計", pages: h.host.pages))
        h.host.people.append(BridgePerson(id: "g1", username: "m2", displayName: "M2", kind: "group", members: 4))
        h.transport.web(.needPeople(query: "m"))
        XCTAssertEqual(h.transport.sent.last, .providePeople(h.host.people))
        XCTAssertFalse(h.session.imageRequested)
        h.transport.web(.pickImage)
        XCTAssertTrue(h.session.imageRequested)
        h.session.insertImage("a1")
        XCTAssertEqual(h.transport.sent.last, .insertImage(attachmentId: "a1", url: "taylis-editor://app/attachment/a1", alt: ""))
    }

    @MainActor
    func testLinksGoToThePageOrTheScreen() async {
        let h = await harness()
        var opened: [String] = []
        h.session.onOpenPage = { opened.append($0) }
        h.transport.web(.openLink(url: "page:p1"))
        XCTAssertEqual(opened, ["p1"])
        XCTAssertNil(h.session.openedLink)
        h.transport.web(.openLink(url: "attachment:a1"))
        XCTAssertEqual(h.session.openedLink, "attachment:a1")
        h.transport.web(.openLink(url: "https://example.com/"))
        XCTAssertEqual(h.session.openedLink, "https://example.com/")
        XCTAssertEqual(opened, ["p1"])
    }

    @MainActor
    func testLogLinesReachTheApp() async {
        let h = await harness()
        var lines: [String] = []
        h.session.onLog = { lines.append($0) }
        h.transport.web(.log(level: "warn", message: "message refused: unknown type \"ping\""))
        XCTAssertEqual(lines, ["[warn] message refused: unknown type \"ping\""])
        h.transport.web(.focusTitle)
        h.transport.web(.height(px: 1240))
        XCTAssertEqual(lines.count, 1)
    }

    @MainActor
    func testASecondAttachLoadsAgain() async {
        let h = await harness()
        h.session.attach(saver: h.saver, caretLine: nil, theme: .light)
        XCTAssertEqual(h.session.loadCount, 2)
        XCTAssertEqual(h.transport.types, ["providePeople", "provideEmoji", "load", "providePeople", "provideEmoji", "load"])
        if case .load(_, _, let theme, _, let caretLine, _, _, _) = h.transport.sent[5] {
            XCTAssertEqual(theme, .light)
            XCTAssertNil(caretLine)
        } else {
            XCTFail("load expected")
        }
    }

    // MARK: review v0.1.49 #1 — a merge the editor drops never deletes the other person's lines

    /// The generation the editor took last (`load.gen` / the `replace.gen` it applied), as the bundled editor tracks it.
    @MainActor
    private func gen(of message: EditorNativeMessage?) -> Int? {
        switch message {
        case .load(_, _, _, _, _, _, _, let gen)?: gen
        case .replace(_, let gen, _)?: gen
        default: nil
        }
    }

    @MainActor
    private func lastReplace(_ h: Harness) -> EditorNativeMessage? {
        h.transport.sent.last { $0.type == "replace" }
    }

    /// The reviewer's scenario up to the answer: base `a\nb\nc`, I save `A\nb\nc` (on gen 1, the body of the first
    /// read), someone else saves `a\nb\nREMOTE` before the answer, the answer merges to `A\nb\nREMOTE` and goes out as
    /// `replace` (M153b: focused or not); the editor may still hold and drop it.
    @MainActor
    private func mergeLands() async throws -> Harness {
        let h = await harness(body: "a\nb\nc")
        XCTAssertEqual(gen(of: h.transport.sent.last), 1, "gen 1: the first read put the body in")
        h.transport.web(.changed(body: "A\nb\nc", dirty: true, baseGen: 1))
        try h.server.saveOnHead("alice", h.canvas.id, "a\nb\nREMOTE")
        await h.clock.advance(2)
        await h.saver.settled()
        await settle()
        XCTAssertEqual(h.head.body, "A\nb\nREMOTE")
        return h
    }

    /// Typing on during the save (the edit still in the web view's 300 ms write-out when the answer lands).
    @MainActor
    func testReview1TypingOnWhileTheSaveIsOutKeepsTheOtherPersonsLine() async throws {
        let h = try await mergeLands()
        XCTAssertEqual(lastReplace(h), .replace(body: "A\nb\nREMOTE", gen: 2))
        // The editor held the replace back (an edit waited to be written) and dropped it: its text is on gen 1.
        h.transport.web(.changed(body: "AA\nb\nc", dirty: true, baseGen: 1))
        await h.clock.advance(2)
        await h.saver.settled()
        await settle()
        XCTAssertEqual(h.head.body, "AA\nb\nREMOTE")
        XCTAssertEqual(h.saver.status, .saved)
        // The merged body comes in again with a new gen; taken this time, the next edit is saved on the head.
        let again = try XCTUnwrap(lastReplace(h))
        XCTAssertEqual(again, .replace(body: "AA\nb\nREMOTE", gen: 3))
        h.transport.web(.changed(body: "AAA\nb\nREMOTE", dirty: true, baseGen: gen(of: again)))
        try h.server.saveOnHead("alice", h.canvas.id, "AA\nb\nREMOTE2")
        await h.clock.advance(2)
        await h.saver.settled()
        XCTAssertEqual(h.head.body, "AAA\nb\nREMOTE2")
    }

    /// An IME composition held the replace: dropped by the converted text (on gen 1), or let in when it ends (gen 2).
    @MainActor
    func testReview1AMergeHeldThroughACompositionKeepsTheOtherPersonsLine() async throws {
        do {
            let h = try await mergeLands()
            h.transport.web(.changed(body: "A日本\nb\nc", dirty: true, baseGen: 1))
            await h.clock.advance(2)
            await h.saver.settled()
            await settle()
            XCTAssertEqual(h.head.body, "A日本\nb\nREMOTE")
        }
        // The composition ended without an edit of its own and the editor let the held body in: written on gen 2.
        let h = try await mergeLands()
        XCTAssertEqual(gen(of: lastReplace(h)), 2)
        h.transport.web(.changed(body: "A\nb\nREMOTE。", dirty: true, baseGen: 2))
        await h.clock.advance(2)
        await h.saver.settled()
        XCTAssertEqual(h.head.body, "A\nb\nREMOTE。")
    }

    /// 完了 / the Markdown switch / the app going away right after typing: `requestBody` writes the edit at once.
    @MainActor
    func testReview1RequestBodyRightAfterTypingKeepsTheOtherPersonsLine() async throws {
        let h = try await mergeLands()
        async let done: Void = h.session.detach()
        await asked(h)
        XCTAssertEqual(h.transport.sent.last, .requestBody(id: 1))
        h.transport.web(.bodyRequested(body: "AA\nb\nc", dirty: true, caretLine: 0, baseGen: 1, id: 1))
        await done
        XCTAssertEqual(h.head.body, "AA\nb\nREMOTE")
        XCTAssertFalse(h.saver.unsaved)
    }

    /// Someone else's version read while idle goes in as `replace`; a text the editor wrote on the body before it is
    /// merged with it (not saved over it).
    @MainActor
    func testReview1AnEditOnTheBodyBeforeSomeoneElsesVersionIsMergedWithIt() async throws {
        let h = await harness(body: "a\nb\nc")
        try h.server.saveOnHead("alice", h.canvas.id, "a\nb\nREMOTE")
        h.saver.remoteVersion(2)
        await h.clock.advance(0.5)
        await h.saver.settled()
        await settle()
        XCTAssertEqual(lastReplace(h), .replace(body: "a\nb\nREMOTE", gen: 2))
        h.transport.web(.changed(body: "A\nb\nc", dirty: true, baseGen: 1))
        await h.clock.advance(2)
        await h.saver.settled()
        XCTAssertEqual(h.head.body, "A\nb\nREMOTE")
    }

    /// A text that names no generation (a bundle of bridge version 1) is taken as before: on the saver's base.
    @MainActor
    func testATextWithoutBaseGenIsWrittenOnTheCurrentBody() async throws {
        let h = try await mergeLands()
        h.transport.web(.changed(body: "A\nb\nREMOTE!", dirty: true))
        await h.clock.advance(2)
        await h.saver.settled()
        XCTAssertEqual(h.head.body, "A\nb\nREMOTE!")
    }

    // MARK: M153b

    @MainActor
    func testTheEditorsLastSeqGoesBackWithReplaceAndALoadStartsAgain() async throws {
        let h = await harness()
        h.transport.web(.changed(body: Self.body + "x", dirty: true, baseGen: 1, seq: 4))
        XCTAssertEqual(h.session.editorSeq, 4)
        h.saver.edit(Self.body + "y", external: true)
        await settle()
        XCTAssertEqual(h.transport.sent.last, .replace(body: Self.body + "y", gen: h.saver.textLineage, seq: 4))
        // A body asked back counts once it is the saver's.
        async let line = h.session.commit(timeout: 5)
        await asked(h)
        h.transport.web(.bodyRequested(body: Self.body + "yz", dirty: true, caretLine: 1, baseGen: h.saver.textLineage, id: 1, seq: 5))
        _ = await line
        XCTAssertEqual(h.session.editorSeq, 5)
        // A new editor counts from 0: no seq until it hands a text over.
        h.session.attach(saver: h.saver, caretLine: nil, theme: .light)
        XCTAssertNil(h.session.editorSeq)
        h.saver.edit(Self.body, external: true)
        await settle()
        XCTAssertEqual(h.transport.sent.last, .replace(body: Self.body, gen: h.saver.textLineage))
    }

    @MainActor
    func testTheLoopTakesMergesWhileTheEditorIsOnAndKeepsTheMarkdownEditorsRuleAfter() async {
        let h = await harness(attach: false)
        h.saver.canReplace = { false } // a rule the Markdown editor left behind
        h.session.attach(saver: h.saver, caretLine: nil, theme: .light)
        XCTAssertTrue(h.saver.canReplace())
        async let done: Void = h.session.detach()
        // The Markdown editor takes over before the 見たまま editor has let go.
        h.saver.canReplace = { false }
        await asked(h)
        h.transport.web(.bodyRequested(body: Self.body, dirty: false, caretLine: 0, baseGen: 1, id: 1))
        await done
        XCTAssertFalse(h.saver.canReplace(), "detach leaves the next editor's rule")
    }

    @MainActor
    func testFocusAfterLoadAndTheFormatRowsState() async {
        let h = await harness()
        h.session.focusAfterLoad()
        XCTAssertEqual(Array(h.transport.types.suffix(2)), ["load", "focus"])
        XCTAssertNil(h.session.selection)
        let state = EditorSelection(active: ["bold", "h2"], block: "h2", canUndo: true, canRedo: false)
        h.transport.web(.selection(state))
        XCTAssertEqual(h.session.selection, state)
        XCTAssertTrue(h.session.selection?.isActive(.bold) == true)
        XCTAssertFalse(h.session.selection?.isActive(.italic) == true)
        h.session.command(.turnInto)
        XCTAssertEqual(h.transport.sent.last, .command(.turnInto))
        h.session.command(.pageLink)
        XCTAssertEqual(h.transport.sent.last, .command(.pageLink))
    }

    /// The per-device switch: on unless turned off (the prototype's `false` stays).
    func testTheSwitchIsOnUnlessTurnedOff() throws {
        let name = "MobileEditorSettingsTests"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: name))
        defaults.removePersistentDomain(forName: name)
        defer { defaults.removePersistentDomain(forName: name) }
        XCTAssertTrue(MobileEditorSettings.enabled(in: defaults), "never touched: on")
        defaults.set(false, forKey: MobileEditorSettings.enabledKey)
        XCTAssertFalse(MobileEditorSettings.enabled(in: defaults), "turned off in the prototype: stays off")
        defaults.set(true, forKey: MobileEditorSettings.enabledKey)
        XCTAssertTrue(MobileEditorSettings.enabled(in: defaults))
    }

    // MARK: review v0.1.49 #2 — a page read again never gives an empty body

    @MainActor
    func testAfterThePageEndedTheBodyIsLoadedAgainOnReady() async throws {
        let h = await harness(caretLine: 2)
        h.transport.web(.changed(body: Self.body + "\n打った\n", dirty: true, baseGen: 1))
        h.transport.lose()
        XCTAssertTrue(h.session.pageLost)
        // 完了 while the page is read again: nothing is asked of it, the saver keeps its text.
        let count = h.transport.sent.count
        let line = await h.session.commit(timeout: 1)
        XCTAssertEqual(line, 2)
        XCTAssertEqual(h.transport.sent.count, count)
        XCTAssertEqual(h.saver.text, Self.body + "\n打った\n")
        // The page is up again: the people, the emoji and the saver's text with its generation and the caret's line.
        h.transport.web(.ready(version: EditorBridge.version))
        XCTAssertFalse(h.session.pageLost)
        XCTAssertEqual(Array(h.transport.types.suffix(3)), ["providePeople", "provideEmoji", "load"])
        XCTAssertEqual(h.transport.sent.last, .load(body: Self.body + "\n打った\n", title: nil, theme: .dark, readOnly: false, caretLine: 2,
                                                    locale: "ja", attachmentUrl: EditorBridge.attachmentURLTemplate, gen: 1))
        XCTAssertEqual(h.session.loadCount, 2)
        // A second ready (not after a loss) loads nothing.
        h.transport.web(.ready(version: EditorBridge.version))
        XCTAssertEqual(h.session.loadCount, 2)
    }

    @MainActor
    func testARequestWaitingWhenThePageEndsGivesUpAndKeepsTheText() async throws {
        let h = await harness()
        async let line = h.session.commit(timeout: 5)
        await asked(h)
        XCTAssertEqual(h.transport.sent.last, .requestBody(id: 1))
        h.transport.lose()
        _ = await line
        XCTAssertEqual(h.saver.text, Self.body)
        // A late answer of the old page is no one's.
        h.transport.web(.bodyRequested(body: "", dirty: true, caretLine: 0, baseGen: 1, id: 1))
        XCTAssertEqual(h.saver.text, Self.body)
    }

    @MainActor
    func testAnAnswerWithoutABodyIsNeverSavedAndTheBodyGoesInAgain() async throws {
        let h = await harness()
        async let line = h.session.commit(timeout: 5)
        await asked(h)
        h.transport.web(.bodyUnavailable(id: 1))
        _ = await line
        XCTAssertEqual(h.saver.text, Self.body)
        XCTAssertFalse(h.saver.unsaved)
        XCTAssertEqual(h.transport.types.last, "load")
        XCTAssertEqual(h.session.loadCount, 2)
    }

    @MainActor
    func testAnAnswerToAnotherRequestIsIgnored() async throws {
        let h = await harness()
        async let line = h.session.commit(timeout: 5)
        await asked(h)
        h.transport.web(.bodyRequested(body: "", dirty: true, caretLine: 9, baseGen: 1, id: 99))
        await settle()
        XCTAssertEqual(h.saver.text, Self.body)
        h.transport.web(.bodyRequested(body: Self.body + "x", dirty: true, caretLine: 3, baseGen: 1, id: 1))
        let got = await line
        XCTAssertEqual(got, 3)
        XCTAssertEqual(h.saver.text, Self.body + "x")
    }

    // MARK: review v0.1.105-main #1 (docs/WIKI.md §30.6): the answer and a later `changed`

    private static let baseA = body + "A"
    private static let baseAB = body + "AB"

    /// The reviewer's order: closing asks the body back; its answer (`baseA`, seq 1) and then the editor's next `changed`
    /// (`baseAB`, seq 2) both arrive before the waiting `detach` runs again. The answer used to go into the saver after
    /// the wait, over `baseAB`, and `baseA` was saved.
    @MainActor
    func testReviewV0105_1ALaterChangedIsKeptWhenTheEditorCloses() async {
        let h = await harness()
        async let done: Void = h.session.detach()
        await asked(h)
        h.transport.web(.bodyRequested(body: Self.baseA, dirty: true, caretLine: 1, baseGen: 1, id: 1, seq: 1))
        h.transport.web(.changed(body: Self.baseAB, dirty: true, baseGen: 1, seq: 2))
        XCTAssertEqual(h.saver.text, Self.baseAB)
        await done
        XCTAssertEqual(h.head.body, Self.baseAB, "saved with the last keystroke")
        XCTAssertEqual(h.saver.text, Self.baseAB)
        XCTAssertFalse(h.saver.unsaved)
        XCTAssertEqual(h.session.editorSeq, 2)
        XCTAssertEqual(h.session.caretLine, 1)
    }

    /// The same order on the Markdown switch / the app going inactive (`commit` alone): the saver keeps `baseAB`, and a
    /// `replace` from then on carries seq 2.
    @MainActor
    func testReviewV0105_1ALaterChangedIsKeptWhenTheBodyIsAskedBack() async {
        let h = await harness()
        async let line = h.session.commit(timeout: 5)
        await asked(h)
        h.transport.web(.bodyRequested(body: Self.baseA, dirty: true, caretLine: 4, baseGen: 1, id: 1, seq: 1))
        h.transport.web(.changed(body: Self.baseAB, dirty: true, baseGen: 1, seq: 2))
        let got = await line
        XCTAssertEqual(got, 4)
        XCTAssertEqual(h.saver.text, Self.baseAB)
        XCTAssertEqual(h.session.editorSeq, 2)
        h.saver.edit(Self.baseAB + "!", external: true)
        await settle()
        XCTAssertEqual(h.transport.sent.last, .replace(body: Self.baseAB + "!", gen: h.saver.textLineage, seq: 2))
    }

    /// A bundle without `seq` (nor ids): the editor's texts go in in the order they arrive, the answer included.
    @MainActor
    func testReviewV0105_1ABundleWithoutSeqKeepsTheOrderOfArrival() async {
        let h = await harness()
        async let done: Void = h.session.detach()
        await asked(h)
        h.transport.web(.bodyRequested(body: Self.baseA, dirty: true, caretLine: 1))
        h.transport.web(.changed(body: Self.baseAB, dirty: true))
        await done
        XCTAssertEqual(h.head.body, Self.baseAB)
        XCTAssertNil(h.session.editorSeq)
    }

    /// The order is the order of arrival, not of `seq`: a `load` takes the previous editor down and it writes a text
    /// still waiting with its own count (PageEditor's cleanup) after the app started counting again; the new editor's
    /// texts (seq 1, 2…) come after it and are newer. An answer no one waits for is still not taken.
    @MainActor
    func testReviewV0105_1TheOrderIsTheOrderOfArrivalAcrossALoad() async {
        let h = await harness()
        h.transport.web(.changed(body: Self.baseA, dirty: true, baseGen: 1, seq: 2))
        h.session.attach(saver: h.saver, caretLine: nil, theme: .light) // a new editor in the same page
        XCTAssertNil(h.session.editorSeq)
        h.transport.web(.changed(body: Self.baseAB, dirty: true, baseGen: 1, seq: 3)) // the previous editor's last text
        h.transport.web(.changed(body: Self.baseAB + "C", dirty: true, baseGen: 1, seq: 1)) // the new editor's first
        XCTAssertEqual(h.saver.text, Self.baseAB + "C")
        XCTAssertEqual(h.session.editorSeq, 1)
        async let line = h.session.commit(timeout: 5)
        await asked(h)
        h.transport.web(.bodyRequested(body: "", dirty: true, caretLine: 0, baseGen: 1, id: 7, seq: 9)) // asked by no one
        h.transport.web(.bodyRequested(body: Self.baseAB + "CD", dirty: true, caretLine: 3, baseGen: 1, id: 1, seq: 2))
        let got = await line
        XCTAssertEqual(got, 3)
        XCTAssertEqual(h.saver.text, Self.baseAB + "CD")
        XCTAssertEqual(h.session.editorSeq, 2)
    }

    /// The reviewer's `testReloadedRealWebViewCanSaveEmptyBody` with the real bundle, WKWebView, controller, session and
    /// saver: after the web process's end (the product's callback, the page read again for real) the body is loaded
    /// again and 完了 keeps it; a page that has no editor answers `loaded: false`.
    @MainActor
    func testReloadedRealWebViewKeepsTheBody() async throws {
        try XCTSkipUnless(MobileEditorBundle.isAvailable, "the bundled editor is not built (cd apps/desktop && npm run build:mobile-editor)")
        let server = FakeCanvasServer()
        let original = "# 保存してある本文\n\n消してはいけない段落\n"
        let canvas = server.create(by: "alice", channelId: "lab", body: original)
        let saver = CanvasSaver(id: canvas.id, channelId: "lab", api: FakeCanvasApi(server: server, userId: "bob"))
        saver.load()
        await saver.settled()
        defer { saver.dispose() }
        let controller = MobileEditorController()
        let session = MobileEditorSession(transport: controller, host: FakeHost())
        controller.start()
        func ready() async throws {
            for _ in 0..<1000 where !controller.isReady { try await Task.sleep(nanoseconds: 10_000_000) }
            XCTAssertTrue(controller.isReady)
        }
        func editorShown() async throws -> Bool {
            for _ in 0..<300 {
                if try await controller.evaluate("!!document.querySelector('.page-editor')") as? Bool == true { return true }
                try await Task.sleep(nanoseconds: 10_000_000)
            }
            return false
        }
        try await ready()
        session.attach(saver: saver, caretLine: nil, theme: .light)
        let shown = try await editorShown()
        XCTAssertTrue(shown)
        await session.commit()
        XCTAssertEqual(saver.text, original)

        controller.webViewWebContentProcessDidTerminate(controller.webView)
        XCTAssertFalse(controller.isReady)
        XCTAssertTrue(session.pageLost)
        await session.commit() // during the reload: nothing asked, nothing taken
        XCTAssertEqual(saver.text, original)
        try await ready()
        let shownAgain = try await editorShown()
        XCTAssertTrue(shownAgain, "the body is loaded again into the page read again")
        await session.commit()
        await saver.flush()
        await saver.settled()
        XCTAssertEqual(saver.text, original)
        XCTAssertEqual(server.head(canvas.id).body, original)
        XCTAssertEqual(server.head(canvas.id).version, 1, "nothing saved")

        // The page itself: requestBody before any load answers `loaded: false` (never an empty body).
        let bare = MobileEditorController()
        var answers: [EditorWebMessage] = []
        bare.onMessage = { answers.append($0) }
        bare.start()
        for _ in 0..<1000 where !bare.isReady { try await Task.sleep(nanoseconds: 10_000_000) }
        bare.send(.requestBody(id: 42))
        for _ in 0..<300 where !answers.contains(where: { $0.type == "bodyRequested" }) { try await Task.sleep(nanoseconds: 10_000_000) }
        XCTAssertEqual(answers.last { $0.type == "bodyRequested" }, .bodyUnavailable(id: 42))
    }
}
