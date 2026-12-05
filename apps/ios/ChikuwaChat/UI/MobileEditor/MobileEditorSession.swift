import Foundation
import Observation

/// What the session asks the app for (AppController in the app; a fake in the tests).
@MainActor
protocol MobileEditorHost: AnyObject {
    /// The people and groups `@` offers.
    func editorPeople() -> [BridgePerson]
    /// The workspace's custom emoji.
    func editorEmoji() -> [BridgeEmoji]
    /// The pages `[[` / `@` offer for `query` (empty: a first page of them).
    func editorPages(query: String) -> [BridgePage]
    /// The locale the editor's texts are in ("ja" / "en" / "zh-Hans").
    var editorLocale: String { get }
}

/// M153a (docs/WIKI.md §30.4): one page's editing in the bundled editor — the bridge's messages on one side and the
/// page's save loop (CanvasSaver: the same debounce, merge, version and conflict handling as the Markdown editor) on
/// the other. The WebView is made and the page read when the page screen opens (warm-up); `attach` sends the people,
/// the emoji and `load` when 編集 is tapped. The saver's merged bodies go in as `replace`; the editor's `changed` goes
/// to `saver.edit`; leaving (完了, the Markdown switch, the app going inactive) asks the body back (`requestBody`) and
/// flushes.
///
/// M153b (§30.6): merges go in while the editor is focused too, between keystrokes as on Desktop. The editor holds a
/// `replace` while an IME composition is open or an edit waits to be written, and drops it when that edit goes out
/// first; the edit's `baseGen` then names the body it was written on and the loop saves it on that body's version (the
/// server merges again). A `replace` computed before the editor's latest text reached the app carries the `seq` of the
/// last text the app had, and the editor drops it too.
@MainActor
@Observable
final class MobileEditorSession {
    let transport: EditorTransport
    @ObservationIgnored private weak var host: MobileEditorHost?
    @ObservationIgnored private(set) var saver: CanvasSaver?
    /// The body line the caret was last on (the Markdown editor opens there when switching).
    private(set) var caretLine: Int?
    /// The editor asked for a picture (`pickImage`): the screen shows the picker, then `insertImage(_:)`.
    var imageRequested = false
    /// A link the editor opened that the screen shows (`page:` goes to `onOpenPage`, `attachment:` and https here).
    var openedLink: String?
    var onOpenPage: ((String) -> Void)?
    /// The editor said so (`log`), or a message failed: for the console and the trace.
    var onLog: ((String) -> Void)?
    /// M153b: the format row's state the editor reported (`selection`; nil until it did).
    var selection: EditorSelection?
    @ObservationIgnored private var theme: EditorTheme = .light
    @ObservationIgnored private var readOnly = false
    /// A `requestBody` waiting for its answer: the saver it was asked for, and `commit` waiting on it (resumed once the
    /// answer is in that saver, or there is none).
    private struct BodyWaiter {
        let saver: CanvasSaver
        let continuation: CheckedContinuation<Void, Never>
    }
    /// The `requestBody`s waiting for their answer, by id (an answer to another id — one from before a reload — is not
    /// theirs).
    @ObservationIgnored private var bodyWaiters: [Int: BodyWaiter] = [:]
    @ObservationIgnored private var lastRequestId = 0
    /// The page's web process ended (review v0.1.49 #2): the page is read again and has no editor until the next
    /// `ready`, when the body (the saver's text) is loaded again. Until then nothing is asked of it.
    @ObservationIgnored private(set) var pageLost = false
    @ObservationIgnored private var watching: CanvasSaver?
    @ObservationIgnored private(set) var loadCount = 0
    /// M153b: the `seq` of the last text the editor handed over (`changed` / `bodyRequested`) since the last `load`; sent
    /// back with `replace`, so the editor can tell a body computed before its latest text arrived.
    @ObservationIgnored private(set) var editorSeq: Int?

    init(transport: EditorTransport, host: MobileEditorHost?) {
        self.transport = transport
        self.host = host
        transport.onMessage = { [weak self] message in self?.receive(message) }
        transport.onPageLost = { [weak self] in self?.lostPage() }
    }

    // MARK: the page's body in and out

    /// 編集: the body into the editor (a new one each time), with the people and emoji before it, the caret on
    /// `caretLine` (from the Markdown editor; nil: the start). The saver's later replacements are followed.
    func attach(saver: CanvasSaver, caretLine: Int?, theme: EditorTheme, readOnly: Bool = false) {
        detachWatching()
        self.saver = saver
        self.theme = theme
        self.caretLine = caretLine
        self.readOnly = readOnly
        pageLost = false // the load below goes to the page read again, once it is up
        // M153b: the loop puts a merged body in whenever it has one, focused or not (until then it waited for the
        // keyboard to go, `editorQuiet`). The editor holds it back itself while it composes or has an edit to write, and
        // what it drops is never lost (`baseGen`, `seq`; docs/WIKI.md §30.6). A rule the Markdown editor left is replaced.
        saver.canReplace = { true }
        sendLoad(saver)
        watch(saver)
    }

    /// The keyboard into the editor (after the switch from the Markdown editor, whose keyboard was up): queued after
    /// `load`, the caret where `load.caretLine` put it.
    func focusAfterLoad() {
        transport.send(.focus)
    }

    /// The people, the emoji and the saver's text (with its generation) into a new editor.
    private func sendLoad(_ saver: CanvasSaver) {
        if let host {
            transport.send(.providePeople(host.editorPeople()))
            transport.send(.provideEmoji(host.editorEmoji()))
        }
        loadCount += 1
        editorSeq = nil // a new editor counts from 0
        let load = EditorNativeMessage.load(body: saver.text, title: nil, theme: theme, readOnly: readOnly, caretLine: caretLine,
                                            locale: host?.editorLocale, attachmentUrl: EditorBridge.attachmentURLTemplate,
                                            gen: saver.textLineage)
        if MobileEditorTrace.enabled, let controller = transport as? MobileEditorController, controller.isReady {
            // The measurements: `load` timed inside the page to the frame after the editor is painted.
            let chars = saver.text.count
            MobileEditorTrace.log("load.sent chars=\(chars) caretLine=\(caretLine.map(String.init) ?? "nil")")
            Task { @MainActor in
                do {
                    let painted = try await controller.evaluateAsync(try MobileEditorTrace.timedLoadScript(load))
                    MobileEditorTrace.log("load.painted chars=\(chars) ms=\(painted.map { String(describing: $0) } ?? "?")")
                } catch {
                    MobileEditorTrace.log("load.failed \(error)")
                }
            }
        } else {
            MobileEditorTrace.log("load.queued chars=\(saver.text.count)")
            transport.send(load)
        }
    }

    /// The saver's text changed by itself (a merge, someone else's version, a tick in the reading view): into the editor,
    /// with its generation (the editor's next `changed` says whether it took it).
    func textReplaced() {
        guard let saver else { return }
        transport.send(.replace(body: saver.text, gen: saver.textLineage, seq: editorSeq))
    }

    /// The body as the editor holds it now, into the saver (and the caret line kept): 完了, the Markdown switch, the
    /// app going inactive. Waits for the editor's answer (`bodyRequested` with this request's id) up to `timeout`;
    /// without one (the page is gone), with a page that has no editor (`loaded: false`) or while the page is being read
    /// again after its process ended, the saver keeps what it has — never an empty body for a missing one.
    ///
    /// Review v0.1.105-main #1: the answer goes into the saver where it arrives (`receive`), in the order of the editor's
    /// messages, not here after the wait — a `changed` the editor sent after answering (the next keystroke, a
    /// composition ending) can reach the app before this task runs again, and putting the older answer in after it took
    /// that text away (and saved it so on 完了).
    @discardableResult
    func commit(timeout: TimeInterval = 1.5) async -> Int? {
        guard let saver else { return caretLine }
        guard !pageLost else {
            MobileEditorTrace.log("requestBody skipped: the page is being read again")
            return caretLine
        }
        if MobileEditorTrace.enabled, let controller = transport as? MobileEditorController {
            // The typing latency the hook gathered (MobileEditorTrace.timedLoadScript), before the body is asked.
            if let frames = try? await controller.evaluate("JSON.stringify(window.__taylisFrames || [])") as? String {
                MobileEditorTrace.log("frames \(frames)")
            }
        }
        lastRequestId += 1
        let id = lastRequestId
        MobileEditorTrace.log("requestBody id=\(id)")
        await withCheckedContinuation { (continuation: CheckedContinuation<Void, Never>) in
            bodyWaiters[id] = BodyWaiter(saver: saver, continuation: continuation)
            transport.send(.requestBody(id: id))
            Task { [weak self] in
                try? await Task.sleep(nanoseconds: UInt64(timeout * 1_000_000_000))
                self?.answerWaiter(id)
            }
        }
        return caretLine
    }

    /// 完了 / the Markdown switch / the screen closing: the body back into the saver and saved now.
    func detach() async {
        guard let saver else { return }
        await commit()
        detachWatching()
        // `canReplace` is left as it is: the Markdown editor taking over may have put its own rule in already.
        self.saver = nil
        await saver.flush()
    }

    private func answerWaiter(_ id: Int) {
        bodyWaiters.removeValue(forKey: id)?.continuation.resume()
    }

    private func answerAllWaiters() {
        let waiters = bodyWaiters
        bodyWaiters = [:]
        for waiter in waiters.values { waiter.continuation.resume() }
    }

    /// One text the editor handed over (`changed`, or the answer to a `requestBody`) into the saver, where it arrives.
    /// Review v0.1.105-main #1: the bridge brings the editor's messages in the order it sent them, so taking each one as
    /// it comes leaves the saver with the editor's latest text, with `seq` or without (a bundle before M153b). Not by
    /// comparing `seq`: a `load` takes the previous editor down, and it writes a text still waiting (the 300 ms) with
    /// its own count after the app started counting again — a lower `seq` there is the new editor's newer text.
    private func take(_ body: String, baseGen: Int?, seq: Int?, into saver: CanvasSaver) {
        // The editor's text is the saver's from here: a `replace` from now on is computed with it.
        if let seq { editorSeq = seq }
        saver.edit(body, basedOn: baseGen)
    }

    /// The web process ended (MobileEditorController reads the page again): what was asked of it will not be answered,
    /// and the page has no editor until its `ready`, when the body is loaded again.
    private func lostPage() {
        pageLost = true
        answerAllWaiters()
        onLog?("[warn] the editor's page ended; it is read again and the body loaded again")
    }

    // MARK: the screen's doings

    func setTheme(_ next: EditorTheme) {
        guard next != theme else { return }
        theme = next
        transport.send(.setTheme(next))
    }

    /// What the keyboard covers when the WebView is not resized above it (the screen resizes it: 0).
    func setViewport(keyboardHeight: Double, safeBottom: Double) {
        transport.send(.setViewport(keyboardHeight: keyboardHeight, safeBottom: safeBottom))
    }

    func command(_ name: EditorCommand) {
        transport.send(.command(name))
    }
    func focus() { transport.send(.focus) }
    func blur() { transport.send(.blur) }

    /// The picked picture is on the server: its block at the caret.
    func insertImage(_ attachmentId: String) {
        transport.send(.insertImage(attachmentId: attachmentId, url: EditorBridge.attachmentURL(attachmentId), alt: ""))
    }

    /// The people changed (the directory, a group): the `@` list follows.
    func peopleChanged() {
        guard let host, saver != nil else { return }
        transport.send(.providePeople(host.editorPeople()))
    }

    // MARK: the editor's messages

    private func receive(_ message: EditorWebMessage) {
        switch message {
        case .ready:
            // The page read again after its process ended: the people, the emoji and the body (the saver's text, the
            // caret's line) go in again — without them its editor does not exist and has nothing to give back.
            guard pageLost else { break }
            pageLost = false
            if let saver { sendLoad(saver) }
        case .changed(let body, let dirty, let baseGen, let seq):
            MobileEditorTrace.log("changed chars=\(body.count) dirty=\(dirty) baseGen=\(baseGen.map(String.init) ?? "nil") seq=\(seq.map(String.init) ?? "nil")")
            if let saver { take(body, baseGen: baseGen, seq: seq, into: saver) }
        case .bodyRequested(let body, let dirty, let line, let baseGen, let id, let seq):
            MobileEditorTrace.log("bodyRequested chars=\(body.count) dirty=\(dirty) caretLine=\(line) baseGen=\(baseGen.map(String.init) ?? "nil") id=\(id.map(String.init) ?? "nil") seq=\(seq.map(String.init) ?? "nil")")
            // An id no one waits for (asked before a reload, given up) is ignored; a bundle without ids answers them all.
            let asked = id.map { bodyWaiters[$0].map { [$0] } ?? [] } ?? Array(bodyWaiters.values)
            guard !asked.isEmpty else { break }
            // Taken now, before any later message of the editor (review v0.1.105-main #1), into the saver it was asked
            // for if that is still this session's (`attach` may have moved on while it was on its way).
            if let saver, asked.contains(where: { $0.saver === saver }) {
                caretLine = line
                take(body, baseGen: baseGen, seq: seq, into: saver)
            }
            if let id { answerWaiter(id) } else { answerAllWaiters() }
        case .bodyUnavailable(let id):
            // A page without an editor: no body (never an empty one); the saver keeps its text.
            onLog?("[warn] requestBody answered by a page without an editor")
            if let id { answerWaiter(id) } else { answerAllWaiters() }
            if let saver, !pageLost { sendLoad(saver) } // it should have one: the body goes in again
        case .caret(let line):
            caretLine = line
        case .height(let px):
            MobileEditorTrace.log("height px=\(Int(px))")
        case .needPeople:
            if let host { transport.send(.providePeople(host.editorPeople())) }
        case .needPages(let query):
            transport.send(.providePages(query: query, pages: host?.editorPages(query: query) ?? []))
        case .pickImage:
            imageRequested = true
        case .openLink(let url):
            if url.hasPrefix("page:") {
                onOpenPage?(String(url.dropFirst("page:".count)))
            } else {
                openedLink = url
            }
        case .focusTitle:
            break // the title is the navigation bar's (題名とアイコンを変更…)
        case .log(let level, let text, let detail):
            MobileEditorTrace.log("log [\(level)] \(text)")
            onLog?("[\(level)] \(text)" + (detail.map { "\n" + $0 } ?? ""))
        case .selection(let state):
            if selection != state { selection = state }
        }
    }

    // MARK: following the saver

    private func watch(_ saver: CanvasSaver) {
        watching = saver
        withObservationTracking {
            _ = saver.textRevision
        } onChange: { [weak self] in
            Task { @MainActor [weak self] in
                guard let self, self.watching === saver else { return }
                self.textReplaced()
                self.watch(saver)
            }
        }
    }

    private func detachWatching() {
        watching = nil
    }
}
