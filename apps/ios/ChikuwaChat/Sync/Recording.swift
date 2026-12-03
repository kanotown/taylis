import CryptoKit
import Foundation
import Observation

// M209 (docs/RECORDING.md §5): 「録音して文字起こし」 on the phone — the session behind the recording screen, the post
// (upload → message → minutes), and the copy of the transcript kept on the device until it is posted or thrown away.
// The recognizer itself (Platform/LiveTranscription.swift) sits behind `LiveTranscriber`, so all of this runs in the
// tests with a fake. Audio never reaches this file: only text.

/// A piece of what was heard: the text the recognizer is still revising (shown, replaced by the next), or a finished
/// piece (added for good).
enum TranscriptUpdate: Equatable {
    case volatile(String)
    case final(String)
}

/// The on-device recognizer (R1: SpeechAnalyzer on iOS 26, else SFSpeechRecognizer with on-device recognition only;
/// never a server, R4). Callbacks on the main actor.
@MainActor
protocol LiveTranscriber: AnyObject {
    var onUpdate: ((TranscriptUpdate) -> Void)? { get set }
    /// The audio was taken away (a call, another app, the route changed): the session pauses.
    var onInterruption: (() -> Void)? { get set }
    /// Recognition stopped by itself and cannot go on.
    var onFailure: ((RecordingFailure) -> Void)? { get set }
    /// The permissions and the language's model (downloaded with `progress` 0…1 when it is not on the device yet).
    func prepare(progress: @escaping @MainActor (Double) -> Void) async throws
    /// Starts listening, or listens again after `pause`.
    func start() throws
    /// Stops listening; what was heard so far is finished when the recognizer can.
    func pause() async
    /// Stops for good, after the last pieces are delivered.
    func finish() async
    /// Stops at once; nothing more is delivered.
    func cancel()
}

/// The calls the post makes (ApiClient; the tests' fake).
@MainActor
protocol RecordingApi: AnyObject {
    func uploadAttachment(data: Data, filename: String, contentType: String) async throws -> AttachmentOut
    func postMessage(channelId: String, clientMsgId: String, body: String, parentId: String?, attachmentIds: [String],
                     options: SendOptions) async throws -> (MessageOut, Bool)
    /// GET /ai/minutes/target?channel_id= (404 on a server before M208).
    func minutesTarget(channelId: String) async throws -> AiSummaryTargetOut
    /// POST /ai/minutes {message_id}: 202 with the run (kind "minutes").
    func requestMinutes(messageId: String) async throws -> AiRunOut
}

// MARK: - the copy on the device

/// The transcript as last saved: enough to show the review again after the app was closed or crashed (the audio is
/// never kept, R4).
struct RecordingBackup: Codable, Equatable {
    var channelId: String
    var startedAt: Date
    var duration: TimeInterval
    var language: String
    var text: String
    /// Set once the review was shown (the title as edited there).
    var title: String?
    /// The message's `client_msg_id`: a post retried after the app was closed is still the same message.
    var clientMsgId: String? = nil
}

/// One file per conversation under the account's folder (Application Support/recordings/<account>/<channel>.json),
/// removed once posted or thrown away, and with the account at sign-out (AppController.forget).
struct RecordingBackupStore {
    let directory: URL

    init(directory: URL) {
        self.directory = directory
    }

    /// The account's folder (its key hashed, as the local store's file name).
    init?(account: String) {
        guard let base = try? FileManager.default.url(for: .applicationSupportDirectory, in: .userDomainMask, appropriateFor: nil, create: true),
              let folder = SafePaths.file(under: base, ["recordings", "h-" + Self.digest(account)], isDirectory: true) else { return nil }
        directory = folder
    }

    private static func digest(_ text: String) -> String {
        SHA256.hash(data: Data(text.utf8)).prefix(16).map { String(format: "%02x", $0) }.joined()
    }

    private func file(_ channelId: String) -> URL? {
        SafePaths.file(under: directory, [SafePaths.idComponent(channelId) + ".json"])
    }

    func save(_ backup: RecordingBackup) {
        guard let url = file(backup.channelId), let data = try? JSONEncoder().encode(backup) else { return }
        do {
            try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
            try data.write(to: url, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
        } catch {
            print("could not keep the transcript: \(error)")
        }
    }

    func load(_ channelId: String) -> RecordingBackup? {
        guard let url = file(channelId), let data = try? Data(contentsOf: url),
              let backup = try? JSONDecoder().decode(RecordingBackup.self, from: data), backup.channelId == channelId else { return nil }
        return backup.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? nil : backup
    }

    func remove(_ channelId: String) {
        guard let url = file(channelId) else { return }
        try? FileManager.default.removeItem(at: url)
    }

    /// Sign-out: every conversation's copy of this account.
    func removeAll() {
        try? FileManager.default.removeItem(at: directory)
    }
}

// MARK: - the post (R5, R6)

/// 「投稿」: the transcript up as a `.md` file, the message with the title and the first lines, then (when asked) the
/// minutes. Each step's result is kept, so 「もう一度」 after a failure goes on from where it stopped: the file is not
/// uploaded twice, the message keeps its `client_msg_id` (the server answers a repeat with the message it stored, as for
/// every send), and the minutes are asked for once they are not yet.
@MainActor
final class RecordingPoster {
    enum Outcome: Equatable {
        case posted
        /// The message is there; only the minutes could not be asked for (in words).
        case minutesFailed(String)
        /// Nothing posted, or not known to be (in words).
        case failed(String)
    }

    let clientMsgId: String
    private(set) var attachment: AttachmentOut?
    private(set) var message: MessageOut?
    private(set) var minutesRun: AiRunOut?
    /// The message's POST went out at least once: what it carries is fixed from then on (a retry must send the same).
    private(set) var messageSent = false

    init(clientMsgId: String = UUID().uuidString.lowercased()) {
        self.clientMsgId = clientMsgId
    }

    func post(channelId: String, title: String, transcript: String, fileName: String, minutes: Bool, api: RecordingApi,
              posted: (MessageOut) -> Void = { _ in }, minutesStarted: (AiRunOut) -> Void = { _ in }) async -> Outcome {
        if message == nil {
            do {
                if attachment == nil {
                    let data = Data(RecordingRules.markdown(title: title, transcript: transcript).utf8)
                    attachment = try await api.uploadAttachment(data: data, filename: fileName, contentType: "text/markdown")
                }
                guard let attachment else { return .failed(ErrorMessages.unknown) }
                messageSent = true
                let (stored, _) = try await api.postMessage(channelId: channelId, clientMsgId: clientMsgId,
                                                            body: RecordingRules.body(title: title, transcript: transcript), parentId: nil,
                                                            attachmentIds: [attachment.id], options: SendOptions())
                message = stored
                posted(stored)
            } catch {
                // An upload the server no longer takes (expired, refused) goes up again with the retry.
                if case ApiError.api(_, let code, _) = error, code == "attachment_invalid" || code == "attachment_not_found" { attachment = nil }
                return .failed(ErrorMessages.text(for: error))
            }
        }
        guard minutes, minutesRun == nil, let message else { return .posted }
        do {
            let run = try await api.requestMinutes(messageId: message.id)
            minutesRun = run
            minutesStarted(run)
            return .posted
        } catch {
            return .minutesFailed(RecordingRules.minutesErrorText(error))
        }
    }
}

// MARK: - the session

/// One recording, from the screen's 「録音を開始」 to the post: its phase, the time recorded (pauses left out), the
/// transcript as it comes, then the review's title and text. Held by the controller, so it goes on whatever screen
/// the app shows (MainView's 「録音中」 bar leads back to it).
@MainActor
@Observable
final class RecordingSession: Identifiable {
    enum Phase: Equatable {
        /// Before 「録音を開始」: the language and the reminder to tell the others.
        case ready
        /// Permissions, the model's download (its fraction when known).
        case preparing(Double?)
        case recording
        /// `interrupted`: a call or another app took the audio.
        case paused(interrupted: Bool)
        case finishing
        /// The title and the text to check, then 「投稿」.
        case review
        /// Recording could not start.
        case failed(RecordingFailure)
    }

    /// The post's state on the review screen.
    enum PostState: Equatable {
        case idle
        case posting
        case failed(String)
        /// The message is posted; the minutes were refused (the review offers to ask again or to close).
        case minutesFailed(String)
        case done
    }

    let id = UUID().uuidString
    let channelId: String
    private(set) var phase: Phase = .ready
    var language: String
    private(set) var pieces: [String] = []
    private(set) var volatile = ""
    /// Recognition stopped by itself while recording (the text so far stays).
    private(set) var problem: RecordingFailure?
    private(set) var startedAt: Date?
    private var recorded: TimeInterval = 0
    private var runningSince: Date?

    // The review (R5, R6).
    var title = ""
    var text = ""
    var minutesWanted = true
    private(set) var minutesTarget: AiSummaryTargetOut?
    private(set) var postState: PostState = .idle
    let poster: RecordingPoster

    private let makeTranscriber: (String) -> LiveTranscriber
    @ObservationIgnored private var transcriber: LiveTranscriber?
    private let backups: RecordingBackupStore?
    private let now: () -> Date
    @ObservationIgnored private var lastSaved: Date?

    init(channelId: String, language: String, backups: RecordingBackupStore?, poster: RecordingPoster? = nil,
         now: @escaping () -> Date = Date.init, makeTranscriber: @escaping (String) -> LiveTranscriber) {
        self.channelId = channelId
        self.language = language
        self.backups = backups
        self.poster = poster ?? RecordingPoster()
        self.now = now
        self.makeTranscriber = makeTranscriber
    }

    /// A transcript kept from before (the app was closed while recording or reviewing): straight to the review.
    convenience init(restoring backup: RecordingBackup, backups: RecordingBackupStore?, now: @escaping () -> Date = Date.init,
                     makeTranscriber: @escaping (String) -> LiveTranscriber) {
        self.init(channelId: backup.channelId, language: backup.language, backups: backups,
                  poster: backup.clientMsgId.map { RecordingPoster(clientMsgId: $0) }, now: now, makeTranscriber: makeTranscriber)
        startedAt = backup.startedAt
        recorded = backup.duration
        text = backup.text
        title = backup.title ?? RecordingRules.title(start: backup.startedAt, duration: backup.duration)
        phase = .review
    }

    /// What was heard so far (the screen's live text).
    var transcript: String { RecordingRules.join(pieces + [volatile]) }

    /// Seconds recorded, pauses left out.
    func elapsed(at date: Date) -> TimeInterval { recorded + (runningSince.map { max(0, date.timeIntervalSince($0)) } ?? 0) }

    var duration: TimeInterval { elapsed(at: now()) }

    var isRecording: Bool { phase == .recording }
    /// Recording or paused: the 「録音中」 bar and the cancel question.
    var isCapturing: Bool {
        switch phase {
        case .recording, .paused, .finishing: return true
        default: return false
        }
    }

    /// Something worth asking about before it is thrown away.
    var hasText: Bool {
        !(phase == .review ? text : transcript).trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    // MARK: recording

    /// 「録音を開始」: permissions, the model, then listening.
    func start() async {
        switch phase {
        case .ready, .failed: break
        default: return
        }
        phase = .preparing(nil)
        problem = nil
        let transcriber = makeTranscriber(language)
        self.transcriber = transcriber
        transcriber.onUpdate = { [weak self] update in self?.apply(update) }
        transcriber.onInterruption = { [weak self] in
            guard let self else { return }
            Task { await self.pause(interrupted: true) }
        }
        transcriber.onFailure = { [weak self] failure in
            guard let self else { return }
            self.problem = failure
            Task { await self.pause(interrupted: false) }
        }
        do {
            try await transcriber.prepare { [weak self] fraction in
                guard let self, case .preparing = self.phase else { return }
                self.phase = .preparing(fraction)
            }
            guard self.transcriber === transcriber, case .preparing = phase else { return }  // cancelled meanwhile
            try transcriber.start()
            startedAt = now()
            runningSince = startedAt
            phase = .recording
        } catch {
            transcriber.cancel()
            self.transcriber = nil
            guard case .preparing = phase else { return }
            phase = .failed(error as? RecordingFailure ?? .audio)
        }
    }

    func apply(_ update: TranscriptUpdate) {
        switch update {
        case .volatile(let text):
            volatile = text
        case .final(let text):
            pieces.append(text)
            volatile = ""
            saveBackup(force: false)
        }
    }

    /// 「一時停止」, or the audio taken away.
    func pause(interrupted: Bool = false) async {
        guard phase == .recording else { return }
        stopClock()
        phase = .paused(interrupted: interrupted)
        await transcriber?.pause()
        saveBackup(force: true)
    }

    /// 「再開」.
    func resume() {
        guard case .paused = phase, let transcriber else { return }
        do {
            try transcriber.start()
            problem = nil
            runningSince = now()
            phase = .recording
        } catch {
            problem = error as? RecordingFailure ?? .audio
        }
    }

    /// 「録音を終了」: the last pieces, then the review with the default title.
    func finish() async {
        guard isCapturing, phase != .finishing else { return }
        stopClock()
        phase = .finishing
        await transcriber?.finish()
        transcriber = nil
        text = RecordingRules.join(pieces + [volatile])
        volatile = ""
        title = RecordingRules.title(start: startedAt ?? now(), duration: recorded)
        phase = .review
        saveBackup(force: true)
    }

    /// 「破棄」 / 「キャンセル」: the recognizer stops and the copy on the device goes.
    func discard() {
        transcriber?.cancel()
        transcriber = nil
        stopClock()
        backups?.remove(channelId)
    }

    /// The app is going away from this recording (sign-out, another workspace): the recognizer stops, the copy stays.
    func stop() {
        transcriber?.cancel()
        transcriber = nil
        stopClock()
        saveBackup(force: true)
    }

    private func stopClock() {
        if let runningSince { recorded += max(0, now().timeIntervalSince(runningSince)) }
        runningSince = nil
    }

    /// The copy on the device: after each finished piece (at most every 5 s) and at each pause and step.
    func saveBackup(force: Bool) {
        guard let backups, let startedAt else { return }
        let at = now()
        if !force, let lastSaved, at.timeIntervalSince(lastSaved) < 5 { return }
        let reviewing = phase == .review
        let saved = reviewing ? text : transcript
        guard !saved.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return }
        lastSaved = at
        backups.save(RecordingBackup(channelId: channelId, startedAt: startedAt, duration: elapsed(at: at), language: language,
                                     text: saved, title: reviewing ? title : nil, clientMsgId: poster.clientMsgId))
    }

    // MARK: the review

    /// GET /ai/minutes/target (R6): the toggle shows only when it says available; an older server's 404 or a failure
    /// hides it.
    func loadMinutesTarget(_ api: RecordingApi?) async {
        guard let api else { return }
        do {
            minutesTarget = try await api.minutesTarget(channelId: channelId)
        } catch {
            if case ApiError.api(404, _, _) = error {} else { print("could not read the minutes target: \(error)") }
            minutesTarget = nil
        }
    }

    var offersMinutes: Bool { RecordingRules.offersMinutes(minutesTarget) }

    /// The title and the text can change until the message has gone out once (a retry sends the same).
    var locked: Bool { poster.messageSent || postState == .posting }

    var fileName: String { RecordingRules.fileName(start: startedAt ?? now()) }

    /// 「投稿」 (and 「もう一度」): see RecordingPoster. true once there is nothing left to do (the screen closes).
    @discardableResult
    func post(api: RecordingApi?, posted: (MessageOut) -> Void = { _ in }, minutesStarted: (AiRunOut) -> Void = { _ in }) async -> Bool {
        guard postState != .posting, postState != .done else { return postState == .done }
        guard let api else {
            postState = .failed(ErrorMessages.network)
            return false
        }
        if RecordingRules.cleanTitle(title).isEmpty { title = RecordingRules.title(start: startedAt ?? now(), duration: recorded) }
        postState = .posting
        saveBackup(force: true)
        let outcome = await poster.post(channelId: channelId, title: title, transcript: text, fileName: fileName,
                                        minutes: minutesWanted && offersMinutes, api: api, posted: posted, minutesStarted: minutesStarted)
        switch outcome {
        case .posted:
            postState = .done
            backups?.remove(channelId)
            return true
        case .minutesFailed(let reason):
            postState = .minutesFailed(reason)
            backups?.remove(channelId)  // the message (with the whole text) is posted
            return false
        case .failed(let reason):
            postState = .failed(reason)
            return false
        }
    }

    /// After a minutes failure: 「閉じる」 leaves the message as it is.
    func closeWithoutMinutes() {
        postState = .done
    }
}
