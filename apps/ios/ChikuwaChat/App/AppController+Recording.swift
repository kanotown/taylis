import Foundation

/// M209 (docs/RECORDING.md §5): 「録音して文字起こし」 — what this device can do, the recording held while the app shows
/// anything else, and its post.
extension AppController {
    /// The language last chosen on the recording screen (this device's own setting).
    static let recordingLanguageKey = "recording.language"

    /// What this device can do for the entry: the languages once per UI language (SpeechTranscriber's list is read
    /// asynchronously), the permissions as now. Asked by the composers as they show.
    func probeRecording() async {
        let candidates = RecordingRules.candidateLanguages(ui: UILanguage.shared.effective)
        if let known = recordingCapability, known.candidates == candidates { return refreshRecordingPermissions() }
        var capability = await RecordingDevice.capability(candidates: candidates)
        capability.candidates = candidates
        recordingCapability = capability
    }

    /// Back in the app (or after the screen asked): a permission may have been allowed or refused meanwhile.
    func refreshRecordingPermissions() {
        guard var capability = recordingCapability else { return }
        capability.microphone = RecordingPermissions.microphone
        capability.speech = RecordingPermissions.speech
        if capability != recordingCapability { recordingCapability = capability }
    }

    /// The ＋ menu's 「録音して文字起こし」 in this composer.
    func recordingEntry(channelId: String, parentId: String?) -> RecordingRules.Entry {
        RecordingRules.entry(recordingCapability, channel: store.channel(channelId), parentId: parentId, isAdmin: isAdmin)
    }

    /// The account's transcripts not posted yet.
    var recordingBackups: RecordingBackupStore? { activeWorkspace.flatMap { RecordingBackupStore(account: $0.account) } }

    /// A transcript of this conversation left from before (the app closed while recording or reviewing).
    func recordingBackup(_ channelId: String) -> RecordingBackup? {
        guard recording?.channelId != channelId else { return nil }
        return recordingBackups?.load(channelId)
    }

    /// The recording screen for this conversation: a new recording, or the review of `backup`. One at a time.
    func openRecording(_ channelId: String, restoring backup: RecordingBackup? = nil) {
        if let recording {
            if recording.channelId == channelId {
                recordingRaised = true
            } else {
                error = tr("ほかの会話で録音しています。先にそちらを終えてください")
            }
            return
        }
        let engine = recordingCapability?.engine
        let make: (String) -> LiveTranscriber = { RecordingDevice.transcriber(engine, language: $0) }
        if let backup {
            recording = RecordingSession(restoring: backup, backups: recordingBackups, makeTranscriber: make)
        } else {
            let remembered = UserDefaults.standard.string(forKey: Self.recordingLanguageKey)
            let language = RecordingRules.initialLanguage(recordingCapability?.languages ?? [], remembered: remembered) ?? "ja-JP"
            recording = RecordingSession(channelId: channelId, language: language, backups: recordingBackups, makeTranscriber: make)
        }
        recordingRaised = true
    }

    /// 「録音を開始」: the language is remembered for the next time.
    func startRecording(_ session: RecordingSession) {
        UserDefaults.standard.set(session.language, forKey: Self.recordingLanguageKey)
        Task {
            await session.start()
            refreshRecordingPermissions()  // asked just now
        }
    }

    /// 「投稿」 and 「もう一度」: the screen closes once the post (and the minutes, when asked for) went through.
    func postRecording(_ session: RecordingSession) async {
        let done = await session.post(api: api, posted: { [weak self] message in self?.engine?.postedFromHere(message) },
                                      minutesStarted: { [weak self] run in self?.aiHub?.followMinutes(run) })
        if done {
            guard recording === session else { return }
            finishRecording()
            notice = tr("録音を投稿しました")
        } else if case .minutesFailed = session.postState {
            await session.loadMinutesTarget(api)  // the toggle follows what changed (a bot removed, the AI off)
        }
    }

    /// The screen closes for good: posted, or thrown away (`discarding`: the recognizer stops, the copy goes).
    func finishRecording(discarding: Bool = false) {
        if discarding { recording?.discard() }
        recording = nil
        recordingRaised = false
        recordingOnScreen = false
    }

    /// The workspace goes (closeSession): the microphone stops; the copy stays for the review the next time.
    func closeRecording() {
        recording?.stop()
        recording = nil
        recordingRaised = false
        recordingOnScreen = false
    }
}
