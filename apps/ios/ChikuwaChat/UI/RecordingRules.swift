import Foundation

/// M209 (docs/RECORDING.md): the pure rules of 「録音して文字起こし」 — where the entry shows, the languages offered, how
/// the recognizer's pieces are joined, the default title and the file's name, the message's body and the file's
/// contents, and the texts. No audio, no views: the session (Sync/Recording.swift) and the screens share them.
enum RecordingRules {
    // MARK: where the entry shows (R2)

    /// An OS permission as the entry needs it.
    enum Permission: Equatable {
        case undetermined, granted, denied
    }

    /// Which on-device recognizer this device has (R1): iOS 26's SpeechAnalyzer, or SFSpeechRecognizer on the device.
    enum Engine: Equatable {
        case analyzer, legacy
    }

    /// What this device can do, read once (the languages) and again on each return to the app (the permissions).
    struct Capability: Equatable {
        /// nil: no on-device recognition for any of the languages offered (the entry is hidden).
        var engine: Engine?
        /// The languages it can transcribe on this device, in the order offered (BCP 47, e.g. "ja-JP").
        var languages: [String]
        /// A microphone to record from (an iPad without one, a simulator: none).
        var hasMicrophone: Bool
        var microphone: Permission
        /// Asked only for the SFSpeechRecognizer path (`legacy`); SpeechAnalyzer needs the microphone only.
        var speech: Permission
        /// The languages asked about (read again when the UI language changes).
        var candidates: [String] = []

        init(engine: Engine?, languages: [String], hasMicrophone: Bool = true, microphone: Permission = .undetermined,
             speech: Permission = .undetermined) {
            self.engine = engine
            self.languages = languages
            self.hasMicrophone = hasMicrophone
            self.microphone = microphone
            self.speech = speech
        }
    }

    /// The ＋ menu's row.
    enum Entry: Equatable {
        case hidden
        case available
        /// A permission was refused: the row says where to allow it (it opens the Settings).
        case needsPermission(String)
    }

    /// R2: 「録音して文字起こし」 shows in a conversation's own composer (not a thread's: the minutes go into the post's
    /// thread) where I may post, on a device that records and recognizes one of the languages on the device. A refused
    /// permission keeps the row, saying how to allow it. Not known yet (`capability` nil): hidden.
    static func entry(_ capability: Capability?, channel: ChannelState?, parentId: String?, isAdmin: Bool) -> Entry {
        guard parentId == nil, let channel, channel.isMember, !channel.channel.archived, channel.canPostTopLevel(isAdmin: isAdmin) else {
            return .hidden
        }
        guard let capability, capability.engine != nil, !capability.languages.isEmpty, capability.hasMicrophone else { return .hidden }
        if capability.microphone == .denied { return .needsPermission(microphoneDeniedText) }
        if capability.engine == .legacy && capability.speech == .denied { return .needsPermission(speechDeniedText) }
        return .available
    }

    static var microphoneDeniedText: String { tr("マイクが許可されていません。設定の Taylis で「マイク」をオンにしてください") }
    static var speechDeniedText: String { tr("音声認識が許可されていません。設定の Taylis で「音声認識」をオンにしてください") }

    // MARK: languages

    /// The languages offered, the UI language first, then Japanese (the lab's): "ja-JP", "en-US", "zh-CN".
    static func candidateLanguages(ui: AppLanguage) -> [String] {
        switch ui {
        case .ja: return ["ja-JP"]
        case .en: return ["en-US", "ja-JP"]
        case .zhHans: return ["zh-CN", "ja-JP"]
        }
    }

    /// The language to start with: the last one chosen when this device still has it, else the first offered.
    static func initialLanguage(_ languages: [String], remembered: String?) -> String? {
        if let remembered, languages.contains(remembered) { return remembered }
        return languages.first
    }

    // MARK: the transcript

    private static let sentenceEnds: Set<Character> = ["。", "．", "！", "？", ".", "!", "?", "…"]  // i18n-ignore (data)

    /// The recognizer's finished pieces (and the one still being heard) as one text: a piece that ends a sentence ends
    /// its line; otherwise the next one goes on the same line — with a space between two Latin words, nothing between
    /// Japanese or Chinese text. Empty pieces are dropped.
    static func join(_ pieces: [String]) -> String {
        var out = ""
        for raw in pieces {
            let piece = raw.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !piece.isEmpty else { continue }
            if let last = out.last, let first = piece.first {
                if sentenceEnds.contains(last) {
                    out += "\n"
                } else if isLatin(last) && isLatin(first) {
                    out += " "
                }
            }
            out += piece
        }
        return out
    }

    /// An ASCII letter, digit or the punctuation inside a Latin sentence (a space goes between two such pieces).
    private static func isLatin(_ c: Character) -> Bool {
        guard c.unicodeScalars.count == 1, let scalar = c.unicodeScalars.first, scalar.isASCII else { return false }
        return c.isLetter || c.isNumber || ",;:'\")".contains(c)
    }

    // MARK: title, file, body (R5)

    /// 「12月3日」 in the UI's date style (the day separators' words): "12/3" in English.
    static func dayLabel(_ date: Date, calendar: Calendar = .current) -> String {
        let parts = calendar.dateComponents([.month, .day], from: date)
        return tr("\(parts.month ?? 0)月\(parts.day ?? 0)日")
    }

    /// 「14:00」, 24-hour and zero-padded whatever the region (as the threads' 「最終返信」).
    static func timeLabel(_ date: Date, calendar: Calendar = .current) -> String {
        let parts = calendar.dateComponents([.hour, .minute], from: date)
        return String(format: "%02d:%02d", parts.hour ?? 0, parts.minute ?? 0)
    }

    /// 「42分」, 「1時間5分」, 「2時間」, 「1分未満」 (rounded to the minute).
    static func durationLabel(_ seconds: TimeInterval) -> String {
        let minutes = Int((max(0, seconds) / 60).rounded())
        if seconds < 30 { return tr("1分未満") }
        if minutes < 60 { return tr("\(max(1, minutes))分") }
        let hours = minutes / 60, rest = minutes % 60
        return rest == 0 ? tr("\(hours)時間") : tr("\(hours)時間\(rest)分")
    }

    /// R5: the default title, 「録音 12月3日 14:00（42分）」.
    static func title(start: Date, duration: TimeInterval, calendar: Calendar = .current) -> String {
        tr("録音 \(dayLabel(start, calendar: calendar)) \(timeLabel(start, calendar: calendar))（\(durationLabel(duration))）")
    }

    /// R5: the transcript's file, 「録音 2026-12-03 1400.md」 (the start, local time).
    static func fileName(start: Date, calendar: Calendar = .current) -> String {
        let p = calendar.dateComponents([.year, .month, .day, .hour, .minute], from: start)
        let stamp = String(format: "%04d-%02d-%02d %02d%02d", p.year ?? 0, p.month ?? 0, p.day ?? 0, p.hour ?? 0, p.minute ?? 0)
        return tr("録音 \(stamp).md")
    }

    /// The elapsed time on the recording screen: 「4:05」, 「42:05」, 「1:02:03」.
    static func elapsedLabel(_ seconds: TimeInterval) -> String {
        let total = Int(max(0, seconds))
        let h = total / 3600, m = total / 60 % 60, s = total % 60
        return h > 0 ? String(format: "%d:%02d:%02d", h, m, s) : String(format: "%d:%02d", m, s)
    }

    /// Lines of the transcript in the message, and their length.
    static let excerptLines = 3
    static let excerptLineLength = 120
    static let maxTitle = 200

    /// R5: the message's body — the title, then the transcript's first few lines (each cut at `excerptLineLength`),
    /// and 「…」 when there is more (the whole text is the attached file). Never near the 20,000-character limit.
    static func body(title: String, transcript: String) -> String {
        let lines = transcript.components(separatedBy: .newlines)
            .map { $0.trimmingCharacters(in: .whitespaces) }
            .filter { !$0.isEmpty }
        let excerpt = lines.prefix(excerptLines).map { $0.count > excerptLineLength ? String($0.prefix(excerptLineLength)) + "…" : $0 }
        let head = cleanTitle(title)
        guard !excerpt.isEmpty else { return head }
        return head + "\n\n" + excerpt.joined(separator: "\n") + (lines.count > excerptLines ? "\n…" : "")
    }

    /// The title as posted: one line, trimmed, at most `maxTitle` characters.
    static func cleanTitle(_ title: String) -> String {
        let line = title.components(separatedBy: .newlines).joined(separator: " ").trimmingCharacters(in: .whitespaces)
        return String(line.prefix(maxTitle))
    }

    /// R5: the attached file — the title as its heading, then the whole transcript.
    static func markdown(title: String, transcript: String) -> String {
        "# \(cleanTitle(title))\n\n\(transcript.trimmingCharacters(in: .whitespacesAndNewlines))\n"
    }

    // MARK: AI minutes (R6)

    /// The line under 「AI で要約をスレッドに付ける」: where the transcript goes (nil: nothing to say).
    static func minutesTargetLine(_ target: AiSummaryTargetOut) -> String? {
        guard target.available, let provider = target.provider, !provider.isEmpty else { return nil }
        let label = AiRules.providerLabel(provider)
        if let name = target.agentName, !name.isEmpty { return tr("文字起こしは \(name)（\(label)）に送られます") }
        return tr("文字起こしは \(label) に送られます")
    }

    /// The toggle shows only where the server said the minutes can be asked for (an older server's 404: never).
    static func offersMinutes(_ target: AiSummaryTargetOut?) -> Bool { target?.available == true }

    /// A refused POST /ai/minutes in words: the AI texts (ai_no_bot_in_channel …), then the shared table.
    static func minutesErrorText(_ error: Error) -> String { AiRules.errorText(error) }

    /// A minutes run that failed on the server (ai.run_updated).
    static func minutesFailureText(_ reason: String?) -> String {
        guard let reason = reason?.trimmingCharacters(in: .whitespacesAndNewlines), !reason.isEmpty else { return tr("AI の要約を付けられませんでした") }
        return tr("AI の要約を付けられませんでした：\(reason)")
    }
}

/// Why recording could not start or go on (in the UI language).
enum RecordingFailure: Error, Equatable {
    case microphoneDenied
    case speechDenied
    case unsupported
    case noMicrophone
    case model
    case audio
    case recognizer

    var text: String {
        switch self {
        case .microphoneDenied: return RecordingRules.microphoneDeniedText
        case .speechDenied: return RecordingRules.speechDeniedText
        case .unsupported: return tr("この端末では、この言語の音声を端末の中で文字にできません")
        case .noMicrophone: return tr("マイクが見つかりません")
        case .model: return tr("音声認識のデータをダウンロードできませんでした。ネットワークを確かめて、もう一度お試しください")
        case .audio: return tr("マイクを使い始められませんでした。ほかのアプリが使っていないか確かめてください")
        case .recognizer: return tr("音声認識が止まりました。ここまでの文字は残っています")
        }
    }

    /// A refused permission: the screen offers 「設定を開く」.
    var opensSettings: Bool { self == .microphoneDenied || self == .speechDenied }
}
