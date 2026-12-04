import AVFoundation
import SwiftUI

/// M223 (docs/WIKI.md §34.3-4, PREVIEWS.md §13): how a file of a page or canvas is drawn, by what the server says it is
/// (the desktop's `mediaKind`).
enum PageFileKind: Equatable {
    /// A picture with a thumbnail: the thumbnail, opening the photo viewer.
    case image
    /// A video with a picture: its poster with ▶, played full screen (AVKit, the message's VideoTile).
    case video
    /// `audio/*` (not MIDI, a score) or a video the server found no picture in (an audio-only mp4 / webm): the player row.
    case audio
    /// A PDF or Office file whose preview is being made or ready: the message's document card.
    case document
    /// Anything else: a card with the type's icon, the name and the size.
    case other

    static func of(_ attachment: AttachmentOut) -> PageFileKind {
        let type = attachment.contentType.lowercased()
        if type.hasPrefix("video/") { return expectsPicture(attachment) ? .video : .audio }
        if type.hasPrefix("audio/") && !type.contains("midi") { return .audio }
        if attachment.hasThumbnail { return .image }
        if DocumentFit.showsCard(attachment) { return .document }
        return .other
    }

    /// The desktop's `expectsPicture`: a video the server measured (a width, a poster), or one it knows nothing of (a
    /// server before M79), has a picture; a length without a width is sound only.
    static func expectsPicture(_ attachment: AttachmentOut) -> Bool {
        if (attachment.width ?? 0) > 0 || attachment.hasPoster { return true }
        return attachment.width == nil && attachment.durationMs == nil
    }

    /// The card's second line: the file's own name when the body's label is another (as `[資料](attachment:…)` names
    /// 「議事録_v3.pdf」), its length when known, and its size.
    static func detail(_ attachment: AttachmentOut, label: String) -> String {
        let own = attachment.filename.trimmingCharacters(in: .whitespaces)
        let name = own.isEmpty || own == label.trimmingCharacters(in: .whitespaces) ? nil : own
        return [name, VideoDuration.text(attachment.durationMs), formatSize(attachment.sizeBytes)].compactMap { $0 }.joined(separator: " · ")
    }
}

/// M223: the files of the pages and canvases read this session (GET /attachments/{id}), by server and id: a body drawn
/// again (an edit, the history, the page opened again) shows its files at once. Page files get no events, so a preview
/// being made is read again by its block (CanvasFileView). Let go when the workspace on screen changes or signs out.
@MainActor
final class PageAttachments {
    static let shared = PageAttachments()
    /// At most this many are kept (a few hundred bytes each); past it they all go and are read again as drawn.
    static let limit = 500
    private var known: [String: AttachmentOut] = [:]

    private static func key(_ id: String, server: URL) -> String { SafePaths.serverKey(server.absoluteString) + "|" + id }

    func cached(_ id: String, server: URL) -> AttachmentOut? { known[Self.key(id, server: server)] }

    func read(_ id: String, api: ApiClient) async throws -> AttachmentOut {
        let attachment = try await api.attachment(id: id)
        if known.count >= Self.limit { known.removeAll() }
        known[Self.key(id, server: api.baseUrl)] = attachment
        return attachment
    }

    func clear() { known.removeAll() }
}

/// M223 (WIKI.md §34.3-4, canvas_markdown.json `m223`): a file block — `[name](attachment:<id>)` alone on its line —
/// drawn by its type with the message's views: a photo's thumbnail (the photo viewer), a video's poster with ▶ (played
/// full screen), the sound's player row, a PDF / Office file's card with its first page (the PDF viewer), any other
/// file a card with its icon, name and size and 「開く」 (Quick Look or the share sheet). Before the file is known, its
/// label (written in the body) with 「ファイルを読み込み中…」; a file this reader may not see (403 / 404) is
/// 「表示できないファイル：<label>」, nothing of the file itself; a failed read can be tried again.
struct CanvasFileView: View {
    let name: String
    let attachmentId: String
    @Bindable var controller: AppController
    @State private var phase: Phase
    @State private var attempt = 0

    enum Phase: Equatable {
        case loading
        case shown(AttachmentOut)
        /// Refused (403 / 404): another page's file, or one gone.
        case unreadable
        /// The network or the server failed: a tap tries again.
        case failed
    }

    /// A preview being made is read again this often (the desktop's drive viewer asks every 4 s; a page is read
    /// longer), at most `pendingReads` times while the block is on screen.
    static var pendingPoll: Duration = .seconds(10)
    static let pendingReads = 60
    /// The cards (the file's, the sound's) are at most as wide as a link's.
    static let maxWidth: CGFloat = MessageLinkCard.maxWidth

    /// `phase`: where it starts (previews and snapshots); nil: the session's copy of the file, else loading.
    init(name: String, attachmentId: String, controller: AppController, phase: Phase? = nil) {
        self.name = name
        self.attachmentId = attachmentId
        self.controller = controller
        // Known from this session: drawn at once (the page drawn again keeps its height).
        let kept = controller.api.flatMap { PageAttachments.shared.cached(attachmentId, server: $0.baseUrl) }
        _phase = State(initialValue: phase ?? kept.map(Phase.shown) ?? .loading)
    }

    var body: some View {
        content
            .frame(maxWidth: .infinity, alignment: .leading)
            .task(id: "\(attachmentId):\(attempt)") { await load() }
            .onChange(of: controller.backOnline) { if phase == .failed { attempt += 1 } }
    }

    @ViewBuilder
    private var content: some View {
        switch phase {
        case .loading:
            PageFileNotice(icon: "doc", title: name, detail: tr("ファイルを読み込み中…"), busy: true)
        case .unreadable:
            PageFileNotice(icon: "lock", title: tr("表示できないファイル：\(name)"), detail: nil)
        case .failed:
            Button { attempt += 1 } label: {
                PageFileNotice(icon: "exclamationmark.triangle", title: name,
                               detail: tr("ファイルを読み込めませんでした") + " · " + tr("タップでもう一度試します。"))
            }
            .buttonStyle(.plain)
        case .shown(let attachment):
            switch PageFileKind.of(attachment) {
            case .image: ThumbnailView(attachment: attachment, controller: controller)
            case .video: VideoTile(attachment: attachment, controller: controller)
            case .audio: PageAudioRow(attachment: attachment, label: name, controller: controller)
            case .document: DocumentPreviewCard(attachment: attachment, controller: controller)
            case .other: PageFileCard(attachment: attachment, label: name, controller: controller)
            }
        }
    }

    /// The file's metadata (kept for the session), and again now and then while its preview is being made.
    private func load() async {
        guard let api = controller.api else {
            if phase == .loading { phase = .failed }
            return
        }
        var current = PageAttachments.shared.cached(attachmentId, server: api.baseUrl)
        if let current { phase = .shown(current) } else if phase == .failed { phase = .loading } // tried again
        var reads = 0
        while current == nil || (current?.preview?.isPending == true && reads < Self.pendingReads) {
            if current != nil {
                do { try await Task.sleep(for: Self.pendingPoll) } catch { return }
            }
            do {
                let read = try await PageAttachments.shared.read(attachmentId, api: api)
                current = read
                phase = .shown(read)
            } catch {
                guard !Task.isCancelled, !(error is CancellationError) else { return }
                if let api = error as? ApiError, api.isRefused {
                    phase = .unreadable
                } else if current == nil {
                    phase = .failed
                }
                return
            }
            reads += 1
        }
    }
}

/// A file block's line while its file is not shown: an icon, a title and why (muted, outlined).
private struct PageFileNotice: View {
    let icon: String
    let title: String
    let detail: String?
    var busy = false

    var body: some View {
        HStack(spacing: 10) {
            Group {
                if busy { ProgressView().controlSize(.small) } else { Image(systemName: icon).foregroundStyle(.secondary) }
            }
            .frame(width: 24)
            .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 1) {
                Text(verbatim: title).font(.subheadline).foregroundStyle(.secondary).fileNameLine(title)
                if let detail { Text(verbatim: detail).font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true) }
            }
            Spacer(minLength: 0)
        }
        .padding(.vertical, 8)
        .padding(.horizontal, 10)
        .frame(maxWidth: CanvasFileView.maxWidth, alignment: .leading)
        .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(Color.secondary.opacity(0.3), lineWidth: 1))
        .accessibilityElement(children: .combine)
    }
}

/// M223: a file that is no picture, video, sound or previewed document — its type's icon, the body's label (with the
/// file's own name under it when that differs, and its size), and 「開く」, which downloads it into Quick Look (or the
/// share sheet), as a message's file row does.
private struct PageFileCard: View {
    let attachment: AttachmentOut
    let label: String
    @Bindable var controller: AppController

    var body: some View {
        HStack(spacing: 10) {
            Image(systemName: DriveRules.icon(name: attachment.filename, contentType: attachment.contentType))
                .font(.title2)
                .foregroundStyle(.secondary)
                .frame(width: 32)
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 2) {
                Text(verbatim: label).font(.subheadline.weight(.medium)).fileNameLine(label)
                Text(verbatim: PageFileKind.detail(attachment, label: label)).font(.caption).foregroundStyle(.secondary)
                    .lineLimit(1).truncationMode(.middle)
            }
            Spacer(minLength: 4)
            AttachmentFileButton(attachment: attachment) { await controller.downloadAttachment(attachment) }
        }
        .padding(10)
        .frame(maxWidth: CanvasFileView.maxWidth, alignment: .leading)
        .background(Color.secondary.opacity(0.12), in: RoundedRectangle(cornerRadius: 10))
    }
}

/// M223 (WIKI.md §34.3-4: iOS plays with AVFoundation): a page's sound in the page — ▶ / ❚❚, the label, then a seek bar
/// and 「0:12 / 1:05」 once it is loaded (its size before), and 「開く」 (Quick Look / share, as a message's file row). The
/// bytes are read on the first ▶, as the video tile reads its clip; a format AVFoundation does not play (Ogg, WebM)
/// opens in Quick Look or the share sheet instead. One sound plays at a time; it stops when the page goes.
/// (A message's sound is still its file row: PREVIEWS.md §13.)
struct PageAudioRow: View {
    let attachment: AttachmentOut
    let label: String
    @Bindable var controller: AppController
    @State private var player = PageAudioPlayer()
    /// The downloaded file of a format that does not play here.
    @State private var unplayable: URL?
    /// Where the seek bar is held while it is dragged.
    @State private var scrub: Double?

    var body: some View {
        HStack(spacing: 10) {
            Button(action: toggle) {
                ZStack {
                    if player.state == .loading {
                        ProgressView()
                    } else {
                        Image(systemName: player.playing ? "pause.circle.fill" : player.state == .failed ? "arrow.clockwise.circle.fill" : "play.circle.fill")
                            .font(.system(size: 34))
                            .foregroundStyle(Color.accentColor)
                    }
                }
                .frame(width: 40, height: 40)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .disabled(player.state == .loading)
            .accessibilityLabel(player.playing ? tr("一時停止") : player.state == .failed ? tr("再試行") : tr("再生"))
            VStack(alignment: .leading, spacing: 2) {
                Text(verbatim: label).font(.subheadline.weight(.medium)).fileNameLine(label)
                if player.state == .ready, let duration = player.duration {
                    HStack(spacing: 8) {
                        Slider(value: Binding(get: { scrub ?? min(player.position, duration) }, set: { scrub = $0 }), in: 0...duration,
                               onEditingChanged: { editing in
                                   guard !editing, let scrub else { return }
                                   player.seek(to: scrub)
                                   self.scrub = nil
                               })
                        .controlSize(.small)
                        .accessibilityLabel(Text("再生位置"))
                        Text(verbatim: PageAudioPlayer.clock(scrub ?? player.position, of: duration))
                            .font(.caption.monospacedDigit())
                            .foregroundStyle(.secondary)
                            .fixedSize()
                    }
                } else {
                    Text(verbatim: player.state == .failed ? tr("音声を読み込めませんでした") : PageFileKind.detail(attachment, label: label))
                        .font(.caption).foregroundStyle(.secondary).lineLimit(1).truncationMode(.middle)
                }
            }
            Spacer(minLength: 4)
            AttachmentFileButton(attachment: attachment) { await controller.downloadAttachment(attachment) }
        }
        .padding(10)
        .frame(maxWidth: CanvasFileView.maxWidth, alignment: .leading)
        .background(Color.secondary.opacity(0.12), in: RoundedRectangle(cornerRadius: 10))
        .accessibilityElement(children: .contain)
        .accessibilityLabel(tr("音声 \(label)"))
        .onDisappear { player.pause() }
        .sheet(item: $unplayable) { url in
            if AttachmentPreview.canPreview(url) { FilePreviewSheet(url: url, onDismiss: { unplayable = nil }) } else { ShareSheet(items: [url]) }
        }
    }

    private func toggle() {
        Task {
            await player.toggle(load: { await controller.downloadAttachment(attachment) }, unplayable: { unplayable = $0 })
        }
    }
}

/// The sound of a PageAudioRow: AVPlayer over the downloaded file, its position for the seek bar.
@MainActor
@Observable
final class PageAudioPlayer {
    enum Phase: Equatable { case idle, loading, ready, failed }

    private(set) var state: Phase = .idle
    private(set) var playing = false
    private(set) var position: Double = 0
    private(set) var duration: Double?
    @ObservationIgnored private var player: AVPlayer?
    @ObservationIgnored private var observers: Observers?
    /// The sound playing now: another one starting pauses it.
    private static weak var current: PageAudioPlayer?

    /// ▶ / ❚❚: the first press downloads the file and starts it (or hands it to `unplayable` when this device cannot play
    /// that format); later ones pause and resume.
    func toggle(load: () async -> URL?, unplayable: (URL) -> Void) async {
        if player != nil {
            if playing { pause() } else { play() }
            return
        }
        guard state != .loading else { return }
        state = .loading
        guard let url = await load() else { state = .failed; return }
        let asset = AVURLAsset(url: url)
        guard (try? await asset.load(.isPlayable)) == true else {
            state = .idle
            unplayable(url)
            return
        }
        if let length = try? await asset.load(.duration).seconds, length.isFinite, length > 0 { duration = length }
        let item = AVPlayerItem(asset: asset)
        let player = AVPlayer(playerItem: item)
        self.player = player
        observers = Observers(player: player, item: item, tick: { [weak self] seconds in self?.position = seconds },
                                  end: { [weak self] in self?.finished() })
        state = .ready
        play()
    }

    func play() {
        guard let player else { return }
        if Self.current !== self { Self.current?.pause() }
        Self.current = self
        // Sound also with the ring switch off, as the video viewer plays.
        try? AVAudioSession.sharedInstance().setCategory(.playback)
        if let duration, position >= duration - 0.1 {
            player.seek(to: .zero)
            position = 0
        }
        player.play()
        playing = true
    }

    func pause() {
        player?.pause()
        playing = false
    }

    func seek(to seconds: Double) {
        player?.seek(to: CMTime(seconds: seconds, preferredTimescale: 600), toleranceBefore: .zero, toleranceAfter: .zero)
        position = seconds
    }

    private func finished() {
        playing = false
        if let duration { position = duration }
    }

    /// 「0:12 / 1:05」.
    nonisolated static func clock(_ position: Double, of duration: Double) -> String {
        func text(_ seconds: Double) -> String { VideoDuration.text(Int((max(0, seconds) * 1000).rounded())) ?? "0:00" }
        return text(position) + " / " + text(duration)
    }

    /// The player's time and end observers, removed with it.
    private final class Observers {
        let player: AVPlayer
        var time: Any?
        var end: NSObjectProtocol?

        init(player: AVPlayer, item: AVPlayerItem, tick: @escaping @MainActor (Double) -> Void, end: @escaping @MainActor () -> Void) {
            self.player = player
            time = player.addPeriodicTimeObserver(forInterval: CMTime(seconds: 0.25, preferredTimescale: 600), queue: .main) { time in
                let seconds = time.seconds
                MainActor.assumeIsolated { tick(seconds.isFinite ? seconds : 0) }
            }
            self.end = NotificationCenter.default.addObserver(forName: AVPlayerItem.didPlayToEndTimeNotification, object: item, queue: .main) { _ in
                MainActor.assumeIsolated { end() }
            }
        }

        deinit {
            if let time { player.removeTimeObserver(time) }
            if let end { NotificationCenter.default.removeObserver(end) }
        }
    }
}

/// M223: what a page's file opens in when it is tapped by its id (the reader's 📎 chip, the bundled editor's file card
/// and chip: `openLink("attachment:<id>")`), as its block opens it: a photo in the photo viewer, a video in the player,
/// a document whose preview is ready in the PDF viewer, anything else (a sound too) downloaded into Quick Look or the
/// share sheet.
enum PageFileTarget: Identifiable {
    case image(AttachmentOut)
    case video(AttachmentOut, URL)
    case document(AttachmentOut)
    case file(URL)

    var id: String {
        switch self {
        case .image(let attachment): "image:" + attachment.id
        case .video(let attachment, _): "video:" + attachment.id
        case .document(let attachment): "document:" + attachment.id
        case .file(let url): "file:" + url.absoluteString
        }
    }

    /// The file's metadata and, for a video or any other file, its bytes; nil when that fails (the error is said).
    @MainActor
    static func open(_ attachmentId: String, controller: AppController) async -> PageFileTarget? {
        guard let api = controller.api else { return nil }
        let attachment: AttachmentOut
        do {
            attachment = try await PageAttachments.shared.read(attachmentId, api: api)
        } catch {
            if !(error is CancellationError) { controller.error = controller.describe(error) }
            return nil
        }
        switch PageFileKind.of(attachment) {
        case .image:
            return .image(attachment)
        case .document where attachment.preview?.isReady == true:
            return .document(attachment)
        case .video:
            return await controller.downloadAttachment(attachment).map { .video(attachment, $0) }
        default:
            return await controller.downloadAttachment(attachment).map { .file($0) }
        }
    }
}

extension View {
    /// M223: shows a tapped page file (PageFileTarget) — the viewers full screen, Quick Look or the share sheet.
    func pageFileViewer(_ target: Binding<PageFileTarget?>, controller: AppController) -> some View {
        modifier(PageFileViewer(target: target, controller: controller))
    }
}

private struct PageFileViewer: ViewModifier {
    @Binding var target: PageFileTarget?
    @Bindable var controller: AppController

    private var viewer: Binding<PageFileTarget?> {
        Binding(get: { if case .file? = target { return nil } else { return target } }, set: { if $0 == nil { target = nil } })
    }

    private var file: Binding<URL?> {
        Binding(get: { if case .file(let url)? = target { return url } else { return nil } }, set: { if $0 == nil { target = nil } })
    }

    func body(content: Content) -> some View {
        content
            .fullScreenCover(item: viewer) { target in
                switch target {
                case .image(let attachment): ImageViewer(attachment: attachment, controller: controller)
                case .video(let attachment, let url): VideoViewer(attachment: attachment, url: url)
                case .document(let attachment): DocumentPDFViewer(attachment: attachment, controller: controller)
                case .file: EmptyView()
                }
            }
            .sheet(item: file) { url in
                if AttachmentPreview.canPreview(url) { FilePreviewSheet(url: url, onDismiss: { target = nil }) } else { ShareSheet(items: [url]) }
            }
    }
}
