import SwiftUI
import UIKit

// M209 (docs/RECORDING.md §5): the recording screen (R3), its review and post (R5, R6), and the 「録音中」 bar that leads
// back to it while the app shows something else.

/// Full screen over the conversation: before (the reminder, the language, 「録音を開始」), during (the red 「録音中」
/// bar, the time, the text as it is heard, 一時停止 / 再開 / 録音を終了), then the review.
struct RecordingScreen: View {
    @Bindable var controller: AppController
    @Bindable var session: RecordingSession
    @State private var confirmDiscard = false

    var body: some View {
        // The strip above the navigation bar, not over it: as a safeAreaInset of the NavigationStack it moved the content
        // down but left the bar at the top (iOS 26), so the strip covered the title and キャンセル (2026-12-07).
        VStack(spacing: 0) {
            if session.isCapturing { RecordingStatusStrip(session: session) }
            NavigationStack {
                content
                    .navigationTitle(session.phase == .review ? tr("録音を確かめる") : tr("録音して文字起こし"))
                    .navigationBarTitleDisplayMode(.inline)
                    .toolbar { toolbar }
            }
        }
        .interactiveDismissDisabled()
        .onAppear { controller.recordingOnScreen = true }
        .onDisappear { controller.recordingOnScreen = false }
        .confirmationDialog("録音を破棄しますか？", isPresented: $confirmDiscard, titleVisibility: .visible) {
            Button("破棄", role: .destructive) { controller.finishRecording(discarding: true) }
        } message: {
            Text("文字にした内容も消えます")
        }
    }

    @ViewBuilder private var content: some View {
        switch session.phase {
        case .ready:
            ready
        case .preparing(let fraction):
            VStack(spacing: 12) {
                if let fraction {
                    ProgressView(value: fraction).frame(maxWidth: 240)
                    Text("音声認識のデータをダウンロードしています…").font(.footnote).foregroundStyle(.secondary)
                    Text(verbatim: "\(Int((fraction * 100).rounded()))%").font(.footnote.monospacedDigit()).foregroundStyle(.secondary)
                } else {
                    ProgressView()
                    Text("準備しています…").font(.footnote).foregroundStyle(.secondary)
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        case .recording, .paused, .finishing:
            live
        case .review:
            RecordingReviewView(controller: controller, session: session)
        case .failed(let failure):
            failed(failure)
        }
    }

    @ToolbarContentBuilder private var toolbar: some ToolbarContent {
        ToolbarItem(placement: .cancellationAction) {
            if session.phase == .review {
                Button("破棄") { confirmDiscard = true }.disabled(session.postState == .posting || session.poster.message != nil)
            } else {
                Button("キャンセル") {
                    if session.hasText { confirmDiscard = true } else { controller.finishRecording(discarding: true) }
                }
                .disabled(session.phase == .finishing)
            }
        }
        if session.phase == .review, session.poster.message == nil {
            ToolbarItem(placement: .confirmationAction) {
                if session.postState == .posting {
                    ProgressView()
                } else if case .failed = session.postState {
                    Button("もう一度") { Task { await controller.postRecording(session) } }
                } else {
                    Button("投稿") { Task { await controller.postRecording(session) } }
                        .disabled(session.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                }
            }
        }
    }

    private var ready: some View {
        ScrollView {
            VStack(spacing: 20) {
                Image(systemName: "waveform.and.mic").font(.system(size: 52)).foregroundStyle(.red).padding(.top, 32)
                Text("参加している人に録音していることを伝えてください").font(.headline).multilineTextAlignment(.center)
                Text("話した内容をこの端末の中で文字にします。音声は保存も送信もしません。投稿するのは文字だけです。")
                    .font(.footnote).foregroundStyle(.secondary).multilineTextAlignment(.center)
                let languages = controller.recordingCapability?.languages ?? []
                if languages.count > 1 {
                    Picker("認識する言語", selection: $session.language) {
                        ForEach(languages, id: \.self) { Text(RecordingDevice.languageName($0)).tag($0) }
                    }
                    .pickerStyle(.segmented)
                }
                Button { controller.startRecording(session) } label: {
                    Label("録音を開始", systemImage: "record.circle").frame(maxWidth: .infinity)
                }
                .buttonStyle(.borderedProminent).tint(.red).controlSize(.large)
            }
            .padding(24)
            .frame(maxWidth: 520)
            .frame(maxWidth: .infinity)
        }
    }

    private var live: some View {
        VStack(spacing: 0) {
            Text("参加している人に録音していることを伝えてください").font(.footnote).foregroundStyle(.secondary)
                .multilineTextAlignment(.center).padding(.horizontal, 16).padding(.top, 10)
            TimelineView(.periodic(from: .now, by: 1)) { context in
                Text(RecordingRules.elapsedLabel(session.elapsed(at: context.date)))
                    .font(.system(size: 44, weight: .light, design: .rounded).monospacedDigit())
                    .accessibilityLabel(tr("経過時間 \(RecordingRules.elapsedLabel(session.elapsed(at: context.date)))"))
            }
            .padding(.vertical, 8)
            if case .paused(interrupted: true) = session.phase {
                notice(tr("電話などで録音が止まりました。「再開」で続けます"), color: .orange)
            }
            if let problem = session.problem { notice(problem.text, color: .red) }
            transcriptView
            controls
        }
    }

    private func notice(_ text: String, color: Color) -> some View {
        Text(text).font(.footnote).foregroundStyle(color).multilineTextAlignment(.center).padding(.horizontal, 16).padding(.bottom, 6)
    }

    /// What was heard: the finished text, then the part the recognizer is still revising (lighter). Follows the end.
    private var transcriptView: some View {
        ScrollViewReader { proxy in
            ScrollView {
                VStack(alignment: .leading, spacing: 0) {
                    let done = RecordingRules.join(session.pieces)
                    let all = session.transcript
                    if all.isEmpty {
                        Text("話した内容がここに文字で出ます").foregroundStyle(.tertiary)
                    } else {
                        (Text(done) + Text(String(all.dropFirst(done.count))).foregroundStyle(.secondary))
                            .textSelection(.enabled)
                    }
                    Color.clear.frame(height: 1).id("end")
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(16)
            }
            .background(Color(.secondarySystemBackground))
            .onChange(of: session.transcript) { proxy.scrollTo("end", anchor: .bottom) }
        }
    }

    @ViewBuilder private var controls: some View {
        HStack(spacing: 16) {
            switch session.phase {
            case .recording:
                Button { Task { await session.pause() } } label: {
                    Label("一時停止", systemImage: "pause.fill").frame(maxWidth: .infinity)
                }
                .buttonStyle(.bordered)
            case .paused:
                Button { session.resume() } label: {
                    Label("再開", systemImage: "record.circle").frame(maxWidth: .infinity)
                }
                .buttonStyle(.bordered).tint(.red)
            default:
                ProgressView()
                Text("文字起こしを仕上げています…").font(.footnote).foregroundStyle(.secondary)
            }
            if session.phase != .finishing {
                Button { Task { await session.finish() } } label: {
                    Label("録音を終了", systemImage: "stop.fill").frame(maxWidth: .infinity)
                }
                .buttonStyle(.borderedProminent).tint(.red)
            }
        }
        .controlSize(.large)
        .padding(16)
    }

    private func failed(_ failure: RecordingFailure) -> some View {
        VStack(spacing: 16) {
            Image(systemName: "mic.slash").font(.system(size: 44)).foregroundStyle(.secondary)
            Text(failure.text).multilineTextAlignment(.center)
            if failure.opensSettings {
                Button("設定を開く") {
                    if let url = URL(string: UIApplication.openSettingsURLString) { UIApplication.shared.open(url) }
                }
                .buttonStyle(.borderedProminent)
            } else {
                Button("もう一度") { controller.startRecording(session) }.buttonStyle(.borderedProminent)
            }
        }
        .padding(24)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}

/// The red strip at the very top while recording or paused (R3).
struct RecordingStatusStrip: View {
    let session: RecordingSession

    var body: some View {
        HStack(spacing: 8) {
            Image(systemName: session.isRecording ? "record.circle.fill" : "pause.circle.fill")
            Text(session.isRecording ? tr("録音中") : tr("一時停止中")).bold()
            Spacer()
            TimelineView(.periodic(from: .now, by: 1)) { context in
                Text(RecordingRules.elapsedLabel(session.elapsed(at: context.date))).monospacedDigit()
            }
        }
        .font(.subheadline)
        .foregroundStyle(.white)
        .padding(.horizontal, 16)
        .padding(.vertical, 8)
        .background(session.isRecording ? Color.red : Color.orange)
        .accessibilityElement(children: .combine)
    }
}

/// R5 / R6: the title, the text (both editable until the message has gone out), the AI minutes' toggle where the server
/// offers them, and what went wrong.
struct RecordingReviewView: View {
    @Bindable var controller: AppController
    @Bindable var session: RecordingSession

    var body: some View {
        Form {
            Section("題名") {
                TextField("題名", text: $session.title, axis: .vertical).lineLimit(1...3).disabled(session.locked)
            }
            Section {
                TextEditor(text: $session.text).frame(minHeight: 240).disabled(session.locked)
            } header: {
                Text("文字起こし")
            } footer: {
                Text(tr("全文は「\(session.fileName)」として添付され、本文には題名と最初の数行が入ります"))
            }
            if session.offersMinutes {
                Section {
                    Toggle("AI で要約をスレッドに付ける", isOn: $session.minutesWanted).disabled(session.postState == .posting)
                    if let target = session.minutesTarget, let line = RecordingRules.minutesTargetLine(target) {
                        Text(line).font(.footnote).foregroundStyle(.secondary)
                    }
                } footer: {
                    Text("投稿のあと、会話の AI のボットが要点・決まったこと・宿題をスレッドに返信します（全員に見えます）")
                }
            }
            switch session.postState {
            case .failed(let reason):
                Section { Label(reason, systemImage: "exclamationmark.triangle").foregroundStyle(.red) }
            case .minutesFailed(let reason):
                Section {
                    Label("投稿しました", systemImage: "checkmark.circle")
                    Text(tr("AI の要約は頼めませんでした：\(reason)")).foregroundStyle(.red)
                    if session.offersMinutes && session.minutesWanted {
                        Button("要約をもう一度頼む") { Task { await controller.postRecording(session) } }
                    }
                    Button("閉じる") {
                        session.closeWithoutMinutes()
                        controller.finishRecording()
                    }
                }
            default:
                EmptyView()
            }
        }
        .task {
            // R6: only where AI may be on (the hub's status not known yet, or available).
            guard controller.aiHub?.status.map(\.available) != false else { return }
            await session.loadMinutesTarget(controller.api)
        }
        .onChange(of: session.text) { session.saveBackup(force: false) }
        .onChange(of: session.title) { session.saveBackup(force: false) }
    }
}

/// MainView's top: the recording goes on while the app shows something else; a tap goes back to its screen.
struct RecordingBar: View {
    @Bindable var controller: AppController
    let open: (String) -> Void

    var body: some View {
        if let session = controller.recording, !controller.recordingOnScreen {
            Button {
                controller.recordingRaised = true
                open(session.channelId)
            } label: {
                HStack(spacing: 8) {
                    Image(systemName: session.isCapturing ? "record.circle.fill" : "doc.text")
                    Text(session.isRecording ? tr("録音中") : session.isCapturing ? tr("一時停止中") : tr("録音の文字起こしを確かめる")).bold()
                    if session.isCapturing {
                        TimelineView(.periodic(from: .now, by: 1)) { context in
                            Text(RecordingRules.elapsedLabel(session.elapsed(at: context.date))).monospacedDigit()
                        }
                    }
                    Spacer()
                    Text("戻る")
                    Image(systemName: "chevron.right")
                }
                .font(.subheadline)
                .foregroundStyle(.white)
                .padding(.horizontal, 16)
                .padding(.vertical, 8)
                .background(session.isCapturing && !session.isRecording ? Color.orange : Color.red)
            }
            .buttonStyle(.plain)
            .accessibilityHint("録音の画面に戻ります")
        }
    }
}
