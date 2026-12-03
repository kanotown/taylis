import AVFoundation
import Foundation
import Speech

// M209 (docs/RECORDING.md §5): the on-device recognizers behind `LiveTranscriber`, the microphone, the permissions
// and what this device can do. R1: iOS 26's SpeechAnalyzer + SpeechTranscriber with the language's model on the device,
// else SFSpeechRecognizer with `requiresOnDeviceRecognition`. R4: there is no server fallback, and the audio buffers
// go from the microphone to the recognizer and nowhere else (no file, no copy kept).
// None of this can be exercised in the simulator (no on-device recognition there): real devices only.

// MARK: - permissions and capability

enum RecordingPermissions {
    static var microphone: RecordingRules.Permission {
        switch AVAudioApplication.shared.recordPermission {
        case .granted: return .granted
        case .denied: return .denied
        default: return .undetermined
        }
    }

    static var speech: RecordingRules.Permission {
        switch SFSpeechRecognizer.authorizationStatus() {
        case .authorized: return .granted
        case .denied, .restricted: return .denied
        default: return .undetermined
        }
    }

    static func requireMicrophone() async throws {
        switch microphone {
        case .granted: return
        case .denied: throw RecordingFailure.microphoneDenied
        case .undetermined:
            guard await AVAudioApplication.requestRecordPermission() else { throw RecordingFailure.microphoneDenied }
        }
    }

    static func requireSpeech() async throws {
        switch speech {
        case .granted: return
        case .denied: throw RecordingFailure.speechDenied
        case .undetermined:
            let status = await withCheckedContinuation { continuation in
                SFSpeechRecognizer.requestAuthorization { continuation.resume(returning: $0) }
            }
            guard status == .authorized else { throw RecordingFailure.speechDenied }
        }
    }
}

enum RecordingDevice {
    /// What this device can do for `candidates` (RecordingRules.candidateLanguages): SpeechTranscriber's languages on
    /// iOS 26 where the device has it, else those SFSpeechRecognizer recognizes on the device. The permissions as now.
    static func capability(candidates: [String]) async -> RecordingRules.Capability {
        var engine: RecordingRules.Engine?
        var languages: [String] = []
        if #available(iOS 26.0, *), SpeechTranscriber.isAvailable {
            for candidate in candidates where await SpeechTranscriber.supportedLocale(equivalentTo: Locale(identifier: candidate)) != nil {
                languages.append(candidate)
            }
            if !languages.isEmpty { engine = .analyzer }
        }
        if engine == nil {
            languages = candidates.filter { SFSpeechRecognizer(locale: Locale(identifier: $0))?.supportsOnDeviceRecognition == true }
            if !languages.isEmpty { engine = .legacy }
        }
        return RecordingRules.Capability(engine: engine, languages: languages, hasMicrophone: AVAudioSession.sharedInstance().isInputAvailable,
                                         microphone: RecordingPermissions.microphone, speech: RecordingPermissions.speech)
    }

    /// The recognizer for `engine` (the analyzer only exists on iOS 26).
    @MainActor
    static func transcriber(_ engine: RecordingRules.Engine?, language: String) -> LiveTranscriber {
        if engine == .analyzer, #available(iOS 26.0, *) { return AnalyzerTranscriber(language: language) }
        return LegacyTranscriber(language: language)
    }

    /// A language's name in the UI language (「日本語」, "Japanese").
    static func languageName(_ language: String) -> String {
        let code = Locale(identifier: language).language.languageCode?.identifier ?? language
        return UILanguage.shared.locale.localizedString(forLanguageCode: code) ?? language
    }
}

// MARK: - the microphone

/// The audio session and the engine's input tap. Each buffer goes to `onBuffer` on the audio thread and is not kept.
/// The session is `.record`, so another app's sound stops while recording; `UIBackgroundModes` audio keeps it going
/// with the screen off (R3). A call, another app taking the audio, a change of route or a reset of the media services
/// stops the engine and calls `onInterruption` (the screen shows 「一時停止」 and 「再開」 starts it again).
final class MicrophoneCapture {
    private let engine = AVAudioEngine()
    private var observers: [NSObjectProtocol] = []
    /// Called on the audio thread.
    var onBuffer: ((AVAudioPCMBuffer) -> Void)?
    /// Called on the main thread.
    var onInterruption: (() -> Void)?
    private(set) var running = false

    init() {
        let center = NotificationCenter.default
        observers.append(center.addObserver(forName: AVAudioSession.interruptionNotification, object: nil, queue: .main) { [weak self] note in
            guard let raw = note.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt,
                  AVAudioSession.InterruptionType(rawValue: raw) == .began else { return }
            self?.interrupted()
        })
        observers.append(center.addObserver(forName: .AVAudioEngineConfigurationChange, object: engine, queue: .main) { [weak self] _ in
            self?.interrupted()
        })
        observers.append(center.addObserver(forName: AVAudioSession.mediaServicesWereResetNotification, object: nil, queue: .main) { [weak self] _ in
            self?.interrupted()
        })
    }

    deinit {
        for observer in observers { NotificationCenter.default.removeObserver(observer) }
        if engine.isRunning { engine.stop() }
    }

    private func interrupted() {
        guard running else { return }
        halt()
        onInterruption?()
    }

    func start() throws {
        let session = AVAudioSession.sharedInstance()
        do {
            try session.setCategory(.record, mode: .default, options: [])
            try session.setActive(true)
        } catch {
            throw RecordingFailure.audio
        }
        let input = engine.inputNode
        let format = input.outputFormat(forBus: 0)
        guard format.sampleRate > 0, format.channelCount > 0 else { throw RecordingFailure.noMicrophone }
        input.removeTap(onBus: 0)
        let sink = onBuffer
        input.installTap(onBus: 0, bufferSize: 4096, format: format) { buffer, _ in sink?(buffer) }
        engine.prepare()
        do {
            try engine.start()
        } catch {
            input.removeTap(onBus: 0)
            throw RecordingFailure.audio
        }
        running = true
    }

    /// Stops listening; the session stays ours (「再開」 starts again at once).
    func pause() { halt() }

    /// Stops and gives the audio back to other apps.
    func stop() {
        halt()
        try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
    }

    private func halt() {
        if engine.isRunning { engine.stop() }
        engine.inputNode.removeTap(onBus: 0)
        running = false
    }
}

/// The input level, written on the audio thread and read on the main one: a piece of SFSpeechRecognizer is ended at a
/// quiet moment (a word is not cut in two).
final class InputLevel: @unchecked Sendable {
    private let lock = NSLock()
    private var lastLoud = CACurrentMediaTime()

    func note(_ buffer: AVAudioPCMBuffer) {
        guard let channel = buffer.floatChannelData?[0], buffer.frameLength > 0 else { return }
        var sum: Float = 0
        for i in 0..<Int(buffer.frameLength) { sum += channel[i] * channel[i] }
        let rms = (sum / Float(buffer.frameLength)).squareRoot()
        guard rms > 0.01 else { return }  // about -40 dBFS
        lock.lock()
        lastLoud = CACurrentMediaTime()
        lock.unlock()
    }

    var quietFor: TimeInterval {
        lock.lock()
        defer { lock.unlock() }
        return CACurrentMediaTime() - lastLoud
    }
}

// MARK: - iOS 17–25 (and iOS 26 devices without SpeechTranscriber): SFSpeechRecognizer on the device

/// The request the microphone feeds, swapped on the main thread while the audio thread appends to it.
private final class RequestFeed: @unchecked Sendable {
    private let lock = NSLock()
    private var request: SFSpeechAudioBufferRecognitionRequest?

    func swap(_ next: SFSpeechAudioBufferRecognitionRequest?) -> SFSpeechAudioBufferRecognitionRequest? {
        lock.lock()
        defer { lock.unlock() }
        let previous = request
        request = next
        return previous
    }

    func append(_ buffer: AVAudioPCMBuffer) {
        lock.lock()
        let current = request
        lock.unlock()
        current?.append(buffer)
    }
}

/// SFSpeechRecognizer with `requiresOnDeviceRecognition` (never the server). One recognition task per piece of about a
/// minute: a long task grows and may end by itself, so a new one starts at a quiet moment after 45 s (at 58 s at the
/// latest), when the recognizer ends one by itself (a long silence), and after 「再開」. The microphone feeds the new
/// request before the old one is ended, so no audio falls between two pieces; the pieces are delivered in order.
@MainActor
final class LegacyTranscriber: LiveTranscriber {
    var onUpdate: ((TranscriptUpdate) -> Void)?
    var onInterruption: (() -> Void)?
    var onFailure: ((RecordingFailure) -> Void)?

    private struct Piece {
        let generation: Int
        var text = ""
        var done = false
        var task: SFSpeechRecognitionTask?
    }

    private let language: String
    private var recognizer: SFSpeechRecognizer?
    private let microphone = MicrophoneCapture()
    private let feed = RequestFeed()
    private let level = InputLevel()
    private var pieces: [Piece] = []
    private var generation = 0
    private var pieceStarted = Date()
    private var listening = false
    private var rotation: Task<Void, Never>?
    private var restarts: [Date] = []

    init(language: String) {
        self.language = language
    }

    func prepare(progress: @escaping @MainActor (Double) -> Void) async throws {
        try await RecordingPermissions.requireMicrophone()
        try await RecordingPermissions.requireSpeech()
        guard let recognizer = SFSpeechRecognizer(locale: Locale(identifier: language)), recognizer.supportsOnDeviceRecognition else {
            throw RecordingFailure.unsupported
        }
        recognizer.queue = .main
        recognizer.defaultTaskHint = .dictation
        self.recognizer = recognizer
        let feed = feed, level = level
        microphone.onBuffer = { buffer in
            level.note(buffer)
            feed.append(buffer)
        }
        microphone.onInterruption = { [weak self] in
            guard let self else { return }
            self.stopListening()
            self.onInterruption?()
        }
    }

    func start() throws {
        guard recognizer != nil else { throw RecordingFailure.unsupported }
        try microphone.start()
        listening = true
        restarts = []
        beginPiece()
        rotation?.cancel()
        rotation = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: 500_000_000)
                guard let self else { return }
                self.rotateIfDue()
            }
        }
    }

    private func rotateIfDue() {
        guard listening else { return }
        let age = Date().timeIntervalSince(pieceStarted)
        if age >= 58 || age >= 45 && level.quietFor >= 0.4 { beginPiece() }
    }

    /// A new request takes the microphone; the one before is ended and finishes with what it heard.
    private func beginPiece() {
        guard let recognizer else { return }
        let request = SFSpeechAudioBufferRecognitionRequest()
        request.requiresOnDeviceRecognition = true  // R4: never the server
        request.shouldReportPartialResults = true
        request.addsPunctuation = true
        request.taskHint = .dictation
        generation += 1
        let current = generation
        feed.swap(request)?.endAudio()
        pieceStarted = Date()
        pieces.append(Piece(generation: current))
        let task = recognizer.recognitionTask(with: request) { [weak self] result, error in
            // The recognizer's queue is the main one.
            let text = result?.bestTranscription.formattedString
            let isFinal = result?.isFinal ?? false
            MainActor.assumeIsolated { self?.handle(current, text: text, isFinal: isFinal, failed: error != nil) }
        }
        if let index = pieces.firstIndex(where: { $0.generation == current }) { pieces[index].task = task }
    }

    private func handle(_ piece: Int, text: String?, isFinal: Bool, failed: Bool) {
        guard let index = pieces.firstIndex(where: { $0.generation == piece }) else { return }
        if let text { pieces[index].text = text }
        guard isFinal || failed else { return publish() }
        pieces[index].done = true
        if piece == generation && listening {
            // The recognizer ended the current piece by itself (a long silence, an error): go on with a new one, unless
            // it keeps failing at once.
            let now = Date()
            restarts = restarts.filter { now.timeIntervalSince($0) < 10 } + [now]
            if restarts.count > 5 {
                stopListening()
                publish()
                onFailure?(.recognizer)
                return
            }
            beginPiece()
        }
        publish()
    }

    /// Finished pieces in order as `.final`, the rest as the one volatile text.
    private func publish() {
        while let first = pieces.first, first.done {
            pieces.removeFirst()
            let text = first.text.trimmingCharacters(in: .whitespacesAndNewlines)
            if !text.isEmpty { onUpdate?(.final(text)) }
        }
        onUpdate?(.volatile(RecordingRules.join(pieces.map(\.text))))
    }

    private func stopListening() {
        listening = false
        rotation?.cancel()
        rotation = nil
        microphone.pause()
        feed.swap(nil)?.endAudio()
    }

    func pause() async {
        stopListening()
        await settle()
    }

    func finish() async {
        stopListening()
        microphone.stop()
        await settle()
    }

    /// Waits (up to 3 s) for the ended pieces' last results; what is still out then counts as it last read.
    private func settle() async {
        for _ in 0..<60 where !pieces.isEmpty {
            try? await Task.sleep(nanoseconds: 50_000_000)
        }
        for index in pieces.indices {
            pieces[index].done = true
            pieces[index].task?.finish()
        }
        publish()
    }

    func cancel() {
        listening = false
        rotation?.cancel()
        rotation = nil
        for piece in pieces { piece.task?.cancel() }
        pieces = []
        feed.swap(nil)?.endAudio()
        microphone.stop()
        onUpdate = nil
    }
}

// MARK: - iOS 26: SpeechAnalyzer + SpeechTranscriber

/// Converts the microphone's buffers to the analyzer's format on the audio thread (a new buffer each time: the tap's
/// buffer is not kept past the call).
@available(iOS 26.0, *)
private final class AnalyzerFeed: @unchecked Sendable {
    private let target: AVAudioFormat
    private let continuation: AsyncStream<AnalyzerInput>.Continuation
    private var converter: AVAudioConverter?
    private var source: AVAudioFormat?

    init(target: AVAudioFormat, continuation: AsyncStream<AnalyzerInput>.Continuation) {
        self.target = target
        self.continuation = continuation
    }

    func append(_ buffer: AVAudioPCMBuffer) {
        if source != buffer.format {
            converter = AVAudioConverter(from: buffer.format, to: target)
            converter?.primeMethod = .none
            source = buffer.format
        }
        guard let converter, buffer.frameLength > 0 else { return }
        let ratio = target.sampleRate / buffer.format.sampleRate
        let capacity = AVAudioFrameCount((Double(buffer.frameLength) * ratio).rounded(.up)) + 16
        guard let out = AVAudioPCMBuffer(pcmFormat: target, frameCapacity: capacity) else { return }
        var given = false
        var error: NSError?
        let status = converter.convert(to: out, error: &error) { _, inputStatus in
            if given {
                inputStatus.pointee = .noDataNow
                return nil
            }
            given = true
            inputStatus.pointee = .haveData
            return buffer
        }
        guard status != .error, out.frameLength > 0 else { return }
        continuation.yield(AnalyzerInput(buffer: out))
    }

    func finish() { continuation.finish() }
}

/// SpeechAnalyzer with a SpeechTranscriber for the language, its model installed through AssetInventory (downloaded
/// once with progress, then kept and updated by the system for every app). Volatile results show as they come and
/// are replaced by the final ones.
@available(iOS 26.0, *)
@MainActor
final class AnalyzerTranscriber: LiveTranscriber {
    var onUpdate: ((TranscriptUpdate) -> Void)?
    var onInterruption: (() -> Void)?
    var onFailure: ((RecordingFailure) -> Void)?

    private let language: String
    private let microphone = MicrophoneCapture()
    private var analyzer: SpeechAnalyzer?
    private var feed: AnalyzerFeed?
    private var results: Task<Void, Never>?
    private var finishing = false

    init(language: String) {
        self.language = language
    }

    func prepare(progress: @escaping @MainActor (Double) -> Void) async throws {
        try await RecordingPermissions.requireMicrophone()
        guard SpeechTranscriber.isAvailable, let locale = await SpeechTranscriber.supportedLocale(equivalentTo: Locale(identifier: language)) else {
            throw RecordingFailure.unsupported
        }
        let transcriber = SpeechTranscriber(locale: locale, transcriptionOptions: [], reportingOptions: [.volatileResults], attributeOptions: [])
        do {
            if let request = try await AssetInventory.assetInstallationRequest(supporting: [transcriber]) {
                progress(0)
                let observation = request.progress.observe(\.fractionCompleted, options: [.new]) { reported, _ in
                    let fraction = reported.fractionCompleted
                    Task { @MainActor in progress(fraction) }
                }
                defer { observation.invalidate() }
                try await request.downloadAndInstall()
            }
        } catch {
            throw RecordingFailure.model
        }
        guard let format = await SpeechAnalyzer.bestAvailableAudioFormat(compatibleWith: [transcriber]) else { throw RecordingFailure.unsupported }
        let (stream, continuation) = AsyncStream.makeStream(of: AnalyzerInput.self)
        let analyzer = SpeechAnalyzer(modules: [transcriber])
        do {
            try await analyzer.prepareToAnalyze(in: format)
            try await analyzer.start(inputSequence: stream)
        } catch {
            continuation.finish()
            throw RecordingFailure.model
        }
        self.analyzer = analyzer
        let feed = AnalyzerFeed(target: format, continuation: continuation)
        self.feed = feed
        results = Task { [weak self] in
            do {
                for try await result in transcriber.results {
                    let text = String(result.text.characters)
                    self?.onUpdate?(result.isFinal ? .final(text) : .volatile(text))
                }
            } catch {
                guard let self, !self.finishing, !Task.isCancelled else { return }
                self.microphone.pause()
                self.onFailure?(.recognizer)
            }
        }
        microphone.onBuffer = { buffer in feed.append(buffer) }
        microphone.onInterruption = { [weak self] in self?.onInterruption?() }
    }

    func start() throws {
        guard analyzer != nil else { throw RecordingFailure.unsupported }
        try microphone.start()
    }

    func pause() async {
        microphone.pause()
        // What was heard so far becomes final (shown as such and kept in the copy on the device).
        try? await analyzer?.finalize(through: nil)
    }

    func finish() async {
        finishing = true
        microphone.stop()
        feed?.finish()
        try? await analyzer?.finalizeAndFinishThroughEndOfInput()
        // The results end once the analyzer has finished; not waited for longer than 10 s.
        let waiting = results
        let timeout = Task {
            try? await Task.sleep(nanoseconds: 10_000_000_000)
            waiting?.cancel()
        }
        await waiting?.value
        timeout.cancel()
    }

    func cancel() {
        finishing = true
        onUpdate = nil
        microphone.stop()
        feed?.finish()
        results?.cancel()
        let analyzer = analyzer
        Task { await analyzer?.cancelAndFinishNow() }
    }
}
