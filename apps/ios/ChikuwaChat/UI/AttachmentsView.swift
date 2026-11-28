import AVFoundation
import PhotosUI
import QuickLook
import SwiftUI
import UniformTypeIdentifiers

/// Photo library picks for upload: PNG / JPEG / GIF / WebP go as they are; anything else (HEIC on most iPhones) is
/// re-encoded as JPEG like the camera path, since the server makes thumbnails and avatars from those four only.
enum ImageUpload {
    /// The format of `data` by its magic bytes, when the server takes it as it is.
    static func kind(of data: Data) -> (ext: String, mime: String)? {
        let head = [UInt8](data.prefix(12))
        if head.starts(with: [0x89, 0x50, 0x4E, 0x47]) { return ("png", "image/png") }
        if head.starts(with: [0xFF, 0xD8, 0xFF]) { return ("jpg", "image/jpeg") }
        if head.starts(with: [0x47, 0x49, 0x46, 0x38]) { return ("gif", "image/gif") }
        if head.count == 12, head.starts(with: [0x52, 0x49, 0x46, 0x46]), Array(head[8..<12]) == [0x57, 0x45, 0x42, 0x50] { return ("webp", "image/webp") }
        return nil
    }

    /// nil when the bytes are no image at all.
    static func prepare(_ data: Data) -> (data: Data, ext: String, mime: String)? {
        if let kind = kind(of: data) { return (data, kind.ext, kind.mime) }
        guard let image = UIImage(data: data), let jpeg = image.normalizedUp().jpegData(compressionQuality: 0.85) else { return nil }
        return (jpeg, "jpg", "image/jpeg")
    }
}

/// A video picked from the photo library (testers, 2026-09-29: videos were not offered at all), copied out of the
/// picker's temporary file so it can be uploaded from disk.
struct PickedMovie: Transferable {
    let url: URL

    static var transferRepresentation: some TransferRepresentation {
        FileRepresentation(contentType: .movie) { SentTransferredFile($0.url) } importing: { received in
            // Its own folder, so the file keeps its name (IMG_1234.MOV) without clashing with another pick.
            let dir = FileManager.default.temporaryDirectory.appendingPathComponent("picked-videos/\(UUID().uuidString)", isDirectory: true)
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            // Without a name, a time one (UploadNames: 「video_20261117_090503.mov」).
            let name = received.file.lastPathComponent.isEmpty ? UploadNames.next(kind: "video", ext: "mov") : received.file.lastPathComponent
            let copy = dir.appendingPathComponent(name)
            try FileManager.default.copyItem(at: received.file, to: copy)
            return PickedMovie(url: copy)
        }
    }
}

enum VideoUpload {
    /// A copy of the video at 1280×720 H.264: a minute of an iPhone's 4K video is about 170 MB, past the server's
    /// limit; at 720p it is about 40 MB. nil when it cannot be exported.
    static func shrink(_ url: URL) async -> URL? {
        guard let session = AVAssetExportSession(asset: AVURLAsset(url: url), presetName: AVAssetExportPreset1280x720) else { return nil }
        let out = url.deletingPathExtension().appendingPathExtension("720p.mp4")
        try? FileManager.default.removeItem(at: out)
        if #available(iOS 18.0, *) {
            do { try await session.export(to: out, as: .mp4) } catch { return nil }
            return out
        }
        session.outputURL = out
        session.outputFileType = .mp4
        await session.export()
        return session.status == .completed ? out : nil
    }
}

func formatSize(_ bytes: Int64) -> String {
    if bytes >= 1_048_576 { return String(format: "%.1f MB", Double(bytes) / 1_048_576) }
    if bytes >= 1024 { return String(format: "%.0f KB", Double(bytes) / 1024) }
    return "\(bytes) B"
}

/// Images show their thumbnail, videos a tile that plays them; documents download with authentication before a local
/// system preview. `present` shows a downloaded file from the conversation (MessageSheet), not from the row.
/// CF3 (docs/CHANNEL_FILES.md §12.1): a posted file follows its drive item — the usual tile while it is in the
/// channel's drive, the tile with where it is now (or 「表示できないファイル」) once moved to another drive, 「削除されたファイル」
/// in the trash or purged (no name, no picture; 「戻す」 for who may write the channel's drive).
struct AttachmentsView: View {
    let attachments: [AttachmentOut]
    @Bindable var controller: AppController
    /// The message's conversation (whose drive 「戻す」 writes to).
    var channelId: String? = nil
    var present: ((URL) -> Void)? = nil

    /// Several photos sit side by side as square tiles (testers, 2026-09-29: they came one under another), two in a
    /// row for two or four, three otherwise; one photo keeps its own shape.
    static func photoColumns(_ count: Int) -> Int { count == 2 || count == 4 ? 2 : 3 }
    static let photoGridWidth: CGFloat = 280

    var body: some View {
        let plain = attachments.filter { ChannelFiles.look($0) == .plain }
        VStack(alignment: .leading, spacing: 6) {
            if !plain.isEmpty { AttachmentTiles(attachments: plain, controller: controller, present: present) }
            ForEach(attachments.filter { ChannelFiles.look($0) != .plain }) { attachment in
                switch ChannelFiles.look(attachment) {
                case .moved(let itemId):
                    MovedAttachmentView(attachment: attachment, itemId: itemId, controller: controller, present: present)
                case .deleted(let restoreId):
                    DeletedAttachmentRow(restoreId: restoreId, channelId: channelId, controller: controller)
                case .plain:
                    EmptyView()
                }
            }
        }
    }
}

/// A posted file moved to another drive (CF3, §12.1): asked once a minute (the `/d/` cards' answers, DriveHub); readable,
/// the usual tile and 「研究室ドライブ › 論文」 under it; not, 「表示できないファイル」 and why (never its name).
struct MovedAttachmentView: View {
    let attachment: AttachmentOut
    let itemId: String
    @Bindable var controller: AppController
    var present: ((URL) -> Void)? = nil

    var body: some View {
        Group {
            switch controller.drive?.linkState(itemId) {
            case .item(let detail)?:
                VStack(alignment: .leading, spacing: 4) {
                    AttachmentTiles(attachments: [attachment], controller: controller, present: present)
                    let place = DriveRules.whereLabel(detail.path, kind: detail.locationKind)
                    if !place.isEmpty {
                        Label(place, systemImage: "folder").font(.caption).foregroundStyle(.secondary).lineLimit(1)
                    }
                }
            case .unreadable?:
                PostedFileNotice(icon: "lock", title: tr("表示できないファイル"), detail: tr("このファイルは別の場所へ移されました。"))
            case .failed?:
                Button { Task { await controller.drive?.resolveLink(itemId, force: true) } } label: {
                    PostedFileNotice(icon: "exclamationmark.triangle", title: tr("ファイルを読み込めませんでした"), detail: tr("タップでもう一度試します。"))
                }
                .buttonStyle(.plain)
            case nil:
                PostedFileNotice(icon: "externaldrive", title: tr("ファイルを読み込み中…"), detail: nil)
            }
        }
        // Again when the message changes (moved back and forth: message.updated, change "attachments").
        .task(id: "\(itemId):\(attachment.drive?.state ?? "")") { await controller.drive?.resolveLink(itemId) }
    }
}

/// 「🗑 削除されたファイル」 (CF3, §12.1): one faint line, no name, no picture. In the trash, who may write the channel's
/// drive also reads 「ゴミ箱にあります」 and 「戻す」.
struct DeletedAttachmentRow: View {
    let restoreId: String?
    let channelId: String?
    @Bindable var controller: AppController
    @State private var restoring = false

    private var canRestore: Bool {
        guard restoreId != nil, let channelId else { return false }
        return controller.drive?.canWriteChannelDrive(channelId) ?? false
    }

    var body: some View {
        HStack(spacing: 8) {
            Image(systemName: "trash").foregroundStyle(.secondary).accessibilityHidden(true)
            Text("削除されたファイル").font(.subheadline).foregroundStyle(.secondary)
            if canRestore, let restoreId {
                Text("·").foregroundStyle(.tertiary).accessibilityHidden(true)
                Text("ゴミ箱にあります").font(.footnote).foregroundStyle(.secondary)
                if restoring {
                    ProgressView().controlSize(.small)
                } else {
                    Button("戻す") {
                        restoring = true
                        Task {
                            await controller.restorePostedFile(restoreId)
                            restoring = false
                        }
                    }
                    .font(.footnote.weight(.semibold))
                    .buttonStyle(.borderless)
                }
            }
            Spacer(minLength: 0)
        }
        .padding(.vertical, 6)
        .padding(.horizontal, 10)
        .frame(maxWidth: AttachmentsView.photoGridWidth, alignment: .leading)
        .overlay(RoundedRectangle(cornerRadius: 8).stroke(Color.secondary.opacity(0.25), lineWidth: 0.5))
        .accessibilityElement(children: .combine)
    }
}

/// A posted file's line in place of its tile: an icon, a title and why.
private struct PostedFileNotice: View {
    let icon: String
    let title: String
    let detail: String?

    var body: some View {
        HStack(spacing: 8) {
            Image(systemName: icon).foregroundStyle(.secondary).accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 1) {
                Text(title).font(.subheadline).foregroundStyle(.secondary)
                if let detail { Text(detail).font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true) }
            }
            Spacer(minLength: 0)
        }
        .padding(.vertical, 6)
        .padding(.horizontal, 10)
        .frame(maxWidth: AttachmentsView.photoGridWidth, alignment: .leading)
        .overlay(RoundedRectangle(cornerRadius: 8).stroke(Color.secondary.opacity(0.25), lineWidth: 0.5))
        .accessibilityElement(children: .combine)
    }
}

/// The usual tiles: photos (side by side when several), videos, documents with a preview, other files.
struct AttachmentTiles: View {
    let attachments: [AttachmentOut]
    @Bindable var controller: AppController
    var present: ((URL) -> Void)? = nil

    var body: some View {
        let photos = attachments.filter(\.isImage)
        VStack(alignment: .leading, spacing: 6) {
            if photos.count > 1 {
                let columns = AttachmentsView.photoColumns(photos.count)
                let side = (AttachmentsView.photoGridWidth - CGFloat(columns - 1) * 4) / CGFloat(columns)
                LazyVGrid(columns: Array(repeating: GridItem(.fixed(side), spacing: 4), count: columns), alignment: .leading, spacing: 4) {
                    ForEach(photos) { photo in ThumbnailView(attachment: photo, controller: controller, square: side, gallery: photos) }
                }
                .frame(width: AttachmentsView.photoGridWidth, alignment: .leading)
            }
            ForEach(attachments) { attachment in
                if attachment.isImage {
                    if photos.count == 1 { ThumbnailView(attachment: attachment, controller: controller) }
                } else if attachment.isVideo {
                    VideoTile(attachment: attachment, controller: controller)
                } else if DocumentFit.showsCard(attachment) {
                    // M108: a PDF / Office file with a preview (being made, or ready).
                    DocumentPreviewCard(attachment: attachment, controller: controller, present: present)
                } else {
                    HStack(spacing: 8) {
                        Image(systemName: attachment.isVideo ? "film" : "doc").foregroundStyle(.secondary)
                        VStack(alignment: .leading) {
                            Text(attachment.filename).font(.subheadline)
                            Text(formatSize(attachment.sizeBytes)).font(.caption).foregroundStyle(.secondary)
                        }
                        Spacer()
                        AttachmentFileButton(attachment: attachment, present: present) { await controller.downloadAttachment(attachment) }
                    }
                    .padding(8)
                    .background(Color.secondary.opacity(0.12), in: RoundedRectangle(cornerRadius: 8))
                }
            }
        }
        .padding(.top, 2)
    }

}

enum AttachmentFileCache {
    /// <directory>/<attachment id>/<file name>; nil when the server's id or name would not stay inside `directory`
    /// (2026-11-16: an id `..` wrote the file one folder up).
    static func destination(for attachment: AttachmentOut, in directory: URL) -> URL? {
        SafePaths.file(under: directory, [SafePaths.idComponent(attachment.id), SafePaths.nameComponent(attachment.filename)])
    }
}

enum AttachmentPreview {
    // Local Quick Look only; active web documents stay download/share-only, like the server's inline policy.
    static func allows(_ url: URL) -> Bool {
        ["pdf", "txt", "md", "csv", "tsv", "json", "log", "rtf", "rtfd", "doc", "docx", "xls", "xlsx", "ppt", "pptx",
         "pages", "numbers", "key", "png", "jpg", "jpeg", "heic", "gif", "webp", "tif", "tiff", "bmp",
         "mp4", "mov", "m4v", "mp3", "wav", "aac", "m4a", "aiff"].contains(url.pathExtension.lowercased())
    }

    static func canPreview(_ url: URL) -> Bool { allows(url) && QLPreviewController.canPreview(url as NSURL) }
}

@MainActor @Observable
final class AttachmentFileLoader {
    var url: URL?
    var loading = false
    var failed = false

    func load(download: () async -> URL?) async {
        guard !loading else { return }
        loading = true
        failed = false
        defer { loading = false }
        let downloaded = await download()
        guard !Task.isCancelled else { return }
        url = downloaded
        failed = downloaded == nil
    }
}

/// Shared by conversation attachments and the Files list; no duplicate downloads while one is running. 「開く」 downloads
/// and shows the file (its share button is in the preview). It was a task keyed on the taps, which ran again whenever
/// the row came back into the list: with the keyboard coming up the video opened again and again (testers,
/// 2026-09-29). `present` shows it from the conversation; without it (the Files list) it is shown from here.
struct AttachmentFileButton: View {
    let attachment: AttachmentOut
    var present: ((URL) -> Void)? = nil
    let download: () async -> URL?
    @State private var loader = AttachmentFileLoader()
    @State private var previewURL: URL?
    @State private var shareURL: URL?

    var body: some View {
        Group {
            if loader.loading {
                ProgressView().accessibilityLabel("\(attachment.filename) を読み込み中")
            } else {
                Button(action: tapped) {
                    Label(loader.failed ? "再試行" : "開く", systemImage: loader.failed ? "arrow.clockwise" : "doc.text.magnifyingglass")
                        .font(.footnote)
                }
                .accessibilityLabel("\(attachment.filename) を\(loader.failed ? tr("再試行") : tr("開く"))")
            }
        }
        .buttonStyle(.borderless)
        .sheet(item: $previewURL) { url in FilePreviewSheet(url: url, onDismiss: { previewURL = nil }) }
        .sheet(item: $shareURL) { url in ShareSheet(items: [url]) }
    }

    private func tapped() {
        if let url = loader.url { show(url); return }
        Task {
            await loader.load(download: download)
            if let url = loader.url { show(url) }
        }
    }

    private func show(_ url: URL) {
        if let present { present(url) } else if AttachmentPreview.canPreview(url) { previewURL = url } else { shareURL = url }
    }
}

/// A video in a message (testers, 2026-09-29): a dark tile with a play button, the name and the size; a tap downloads
/// it and plays it full screen (VideoViewer, M38; it was Quick Look's sheet), whose share button saves it to Photos.
/// M38: the tile has the video's shape (VideoFit): the size the server recorded, else its poster's, else the
/// downloaded file's once there is one; a landscape box until then.
/// M82 (M79's phone half, VideoTileModel): the server records the size, the length and a poster at upload, so the tile
/// has its final box from the first layout and shows the poster from /thumbnail; the clip is downloaded only when
/// opened. Reading the video on the device (its header, a frame) is the fallback without a poster.
struct VideoTile: View {
    let attachment: AttachmentOut
    @Bindable var controller: AppController
    @State private var loader = AttachmentFileLoader()
    @State private var playing: URL?
    @State private var poster: UIImage?
    @State private var posterFailed = false
    /// M193: asks for the poster again (the connection came back after it failed).
    @State private var posterAttempt = 0
    @State private var found: CGSize?

    private var model: VideoTileModel { VideoTileModel(attachment: attachment) }

    /// M193: the poster's key in `AttachmentThumbnails` (the server's poster is the attachment's /thumbnail).
    private var keepKey: String? { model.fetchesPoster ? AttachmentThumbnails.key(attachment.id, controller: controller) : nil }

    var body: some View {
        // Known from the first layout when the server recorded it or this device has seen it before (VideoSizes).
        let box = model.box(found: found, remembered: VideoSizes.size(attachment.id))
        Button(action: tapped) {
            ZStack {
                RoundedRectangle(cornerRadius: 10).fill(Color.black.opacity(0.85))
                // A poster kept from before shows at once in a row built again.
                if let poster = poster ?? keepKey.flatMap({ AttachmentThumbnails.shared.image($0) }) {
                    Image(uiImage: poster).resizable().scaledToFill().frame(width: box.width, height: box.height).clipped()
                        .overlay(Color.black.opacity(0.15))
                        .overlay(alignment: .bottom) {
                            // The caption stays legible over a light poster.
                            LinearGradient(colors: [.clear, .black.opacity(0.45)], startPoint: .top, endPoint: .bottom).frame(height: 36)
                        }
                        .accessibilityHidden(true)
                }
                if loader.loading {
                    ProgressView().tint(.white)
                } else {
                    Image(systemName: loader.failed ? "arrow.clockwise.circle.fill" : "play.circle.fill")
                        .font(.system(size: 44)).foregroundStyle(.white.opacity(0.9))
                }
                VStack {
                    Spacer()
                    HStack(spacing: 6) {
                        // M82: bottom left, the length with the size (「0:42 · 1.9 MB」); a narrow (portrait) tile cuts the
                        // name, not these.
                        Text(model.caption).lineLimit(1).fixedSize()
                        Text(attachment.filename).fileNameLine(attachment.filename)
                        Spacer(minLength: 0)
                    }
                    .font(.caption2).foregroundStyle(.white.opacity(0.85))
                    .padding(.horizontal, 10).padding(.bottom, 8)
                }
            }
            .frame(width: box.width, height: box.height)
            .clipShape(RoundedRectangle(cornerRadius: 10))
            .contentShape(RoundedRectangle(cornerRadius: 10))
        }
        .buttonStyle(.plain)
        .disabled(loader.loading)
        .accessibilityLabel("動画 \(attachment.filename)\(model.duration.map { " \($0)" } ?? "") を\(loader.failed ? tr("再試行") : tr("再生"))")
        .fullScreenCover(item: $playing) { url in VideoViewer(attachment: attachment, url: url, poster: poster) }
        // Again when the server fills in the poster later (message.updated, change "attachments": same id).
        .task(id: "\(attachment.id):\(attachment.hasPoster):\(posterAttempt)") { await findShape() }
        .onChange(of: controller.backOnline) { if posterFailed, poster == nil { posterAttempt += 1 } }
    }

    /// The server's poster, and only without one (or when it does not load) the video's shape and a frame from a copy
    /// already on this device (never downloaded for the tile).
    private func findShape() async {
        if found == nil, let known = VideoSizes.size(attachment.id) { found = known } // the same box: no change
        if model.fetchesPoster, poster == nil {
            let key = keepKey
            var image = key.flatMap { AttachmentThumbnails.shared.image($0) } // M193: kept from before, not fetched again
            if image == nil, let api = controller.api,
               let data = try? await api.fetchData("/api/v1/attachments/\(attachment.id)/thumbnail", maxBytes: ApiClient.maxImageBytes),
               let decoded = await ImageDecoding.downsampleOff(data, maxPixelSize: ImageDecoding.thumbnailPixels) {
                image = decoded
                if let key { AttachmentThumbnails.shared.keep(decoded, key) }
            }
            if let image {
                poster = image
                posterFailed = false
                if VideoFit.recorded(attachment) == nil, found == nil { remember(image.size) }
            } else if !Task.isCancelled {
                posterFailed = true
            }
        }
        guard model.readsVideoOnDevice(posterFailed: posterFailed) else { return }
        // Downloaded before (this launch or an earlier one): its header says, and a frame stands in for the poster.
        guard let file = AttachmentFileCache.destination(for: attachment, in: FileManager.default.temporaryDirectory.appendingPathComponent("attachments", isDirectory: true)),
              FileManager.default.fileExists(atPath: file.path) else { return }
        await readVideo(file)
    }

    /// The fallback: the shape from the file's header where the server did not record it, and a frame for the poster.
    private func readVideo(_ file: URL) async {
        if VideoFit.recorded(attachment) == nil, found == nil, let size = await VideoFit.naturalSize(of: file) { remember(size) }
        if poster == nil, let frame = await VideoFit.frame(of: file), !Task.isCancelled { poster = frame }
    }

    private func remember(_ size: CGSize) {
        VideoSizes.note(attachment.id, size)
        withAnimation(.easeOut(duration: 0.2)) { found = size }
    }

    private func tapped() {
        if let url = loader.url { playing = url; return }
        Task {
            await loader.load { await controller.downloadAttachment(attachment) }
            guard let url = loader.url else { return }
            if model.readsVideoOnDevice(posterFailed: posterFailed) { await readVideo(url) }
            playing = url
        }
    }
}

/// System document rendering and share actions, with a visible way back to the conversation.
struct FilePreviewSheet: UIViewControllerRepresentable {
    let url: URL
    let onDismiss: () -> Void

    func makeCoordinator() -> Coordinator { Coordinator(url: url) }
    func makeUIViewController(context: Context) -> UINavigationController {
        let preview = QLPreviewController()
        preview.dataSource = context.coordinator
        preview.delegate = context.coordinator
        preview.navigationItem.leftBarButtonItem = UIBarButtonItem(systemItem: .done, primaryAction: UIAction { _ in onDismiss() })
        return UINavigationController(rootViewController: preview)
    }
    func updateUIViewController(_ controller: UINavigationController, context: Context) {
        if context.coordinator.url != url {
            context.coordinator.url = url
            (controller.viewControllers.first as? QLPreviewController)?.reloadData()
        }
    }

    final class Coordinator: NSObject, QLPreviewControllerDataSource, QLPreviewControllerDelegate {
        var url: URL
        init(url: URL) { self.url = url }
        func numberOfPreviewItems(in controller: QLPreviewController) -> Int { 1 }
        func previewController(_ controller: QLPreviewController, previewItemAt index: Int) -> QLPreviewItem { url as NSURL }

        /// A link tapped in the previewed file (a server's): http(s) and mailto only (ExternalLink, 2026-11-16).
        func previewController(_ controller: QLPreviewController, shouldOpen url: URL, for item: QLPreviewItem) -> Bool {
            ExternalLink.isAllowed(url, mail: true)
        }
    }
}

/// M193 (2026-11-28 「大きいチャンネルで画像の読み込みが重い」): the conversation's photo thumbnails and video posters, decoded
/// and kept in memory while there is room (as `AlbumThumbnails` keeps the albums'). The list builds a row again whenever
/// it comes back on the screen, and each time its thumbnail was fetched again (through the shared 10 MB URLCache, which
/// seldom still had it) and decoded again. Keyed by the server and the attachment (and which picture of it); let go
/// when the workspace on screen changes or signs out.
@MainActor
final class AttachmentThumbnails {
    static let shared = AttachmentThumbnails()

    private let cache: NSCache<NSString, UIImage> = {
        let cache = NSCache<NSString, UIImage>()
        cache.totalCostLimit = 64 * 1024 * 1024
        return cache
    }()

    /// `kind`: which picture of the attachment ("thumbnail" for GET /attachments/{id}/thumbnail).
    static func key(_ attachmentId: String, kind: String = "thumbnail", server: String) -> String {
        SafePaths.serverKey(server) + "|" + attachmentId + "|" + kind
    }

    /// The key of an attachment's thumbnail on the workspace on screen; nil while none is open.
    static func key(_ attachmentId: String, controller: AppController) -> String? {
        controller.api.map { key(attachmentId, server: $0.baseUrl.absoluteString) }
    }

    func image(_ key: String) -> UIImage? { cache.object(forKey: key as NSString) }

    func keep(_ image: UIImage, _ key: String) {
        let pixels = image.size.width * image.scale * image.size.height * image.scale
        cache.setObject(image, forKey: key as NSString, cost: Int(pixels) * 4)
    }

    /// Another workspace comes on screen, or this one signs out: none of its pictures stay.
    func clear() { cache.removeAllObjects() }
}

@MainActor @Observable
final class AttachmentImageLoader {
    var image: UIImage?
    var failed = false
    private var request = UUID()

    /// `keep`: the picture's key in `AttachmentThumbnails`: taken from there when it is still kept (no request), and kept
    /// there once decoded. nil: always fetched (a page's picture, a composer's tile).
    func load(keep key: String? = nil, fetch: () async throws -> Data) async {
        let current = UUID()
        request = current
        if let key, let kept = AttachmentThumbnails.shared.image(key) {
            image = kept
            failed = false
            return
        }
        image = nil
        failed = false
        do {
            let data = try await fetch()
            try Task.checkCancellation()
            guard current == request else { return }
            // A thumbnail or a page's picture at most 2048 px, decoded off the main thread; a server's absurd canvas
            // is refused (ImageDecoding, 2026-11-16: UIImage(data:) decoded it at its own size when drawn).
            let decoded = await ImageDecoding.downsampleOff(data, maxPixelSize: ImageDecoding.thumbnailPixels)
            try Task.checkCancellation()
            guard current == request else { return }
            image = decoded
            failed = image == nil
            if let decoded, let key { AttachmentThumbnails.shared.keep(decoded, key) }
        } catch {
            guard !Task.isCancelled, current == request else { return }
            failed = true
        }
    }
}

/// A single photo in a message: the largest box of its shape within maxWidth × maxHeight (the row's width permitting).
enum ImageFit {
    static let maxWidth: CGFloat = 280
    static let maxHeight: CGFloat = 240

    /// Width / height as the server recorded it; nil when it did not (the photo then shapes its box once loaded).
    static func ratio(_ attachment: AttachmentOut) -> CGFloat? {
        guard let width = attachment.width, let height = attachment.height, width > 0, height > 0 else { return nil }
        return CGFloat(width) / CGFloat(height)
    }

    /// The box of a photo of this shape on a row at least `maxWidth` wide.
    static func box(_ ratio: CGFloat) -> CGSize {
        let width = min(maxWidth, maxHeight * ratio)
        return CGSize(width: width, height: width / ratio)
    }
}

extension View {
    /// In a photo's box (ImageFit.box), narrower on a row narrower than that, keeping its shape.
    func photoBox(_ ratio: CGFloat) -> some View {
        aspectRatio(ratio, contentMode: .fit).frame(maxWidth: ImageFit.box(ratio).width)
    }
}

struct ThumbnailView: View {
    let attachment: AttachmentOut
    @Bindable var controller: AppController
    /// A square tile of this side, the photo cropped to fill it (several photos in one message).
    var square: CGFloat? = nil
    /// The message's attachments: the viewer pages through its photos, opening on this one.
    var gallery: [AttachmentOut] = []
    @State private var loader = AttachmentImageLoader()
    @State private var attempt = 0
    @State private var viewing = false
    /// §22.10: a GIF's frames while it is on the screen (the still JPEG thumbnail otherwise, with the 「GIF」 badge).
    @State private var animated = AnimatedTile()
    @State private var onScreen = false
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.accessibilityPlayAnimatedImages) private var playAnimatedImages
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.displayScale) private var displayScale

    private var isGIF: Bool { AnimatedImageRules.isGIF(contentType: attachment.contentType, filename: attachment.filename) }

    /// M193: the thumbnail's key in `AttachmentThumbnails`.
    private var keepKey: String? { AttachmentThumbnails.key(attachment.id, controller: controller) }

    /// What the tile shows: a GIF's frame, else the thumbnail, else one kept from before (a row built again as it comes
    /// back on the screen draws it at once, not after its load task starts).
    private var shown: UIImage? {
        animated.frame ?? loader.image ?? keepKey.flatMap { AttachmentThumbnails.shared.image($0) }
    }

    private var moves: Bool {
        let savings = DeviceSavings.shared
        let conditions = AnimatedImageRules.Conditions(reduceMotion: reduceMotion, playAnimatedImages: playAnimatedImages,
                                                       lowPower: savings.lowPower, lowData: savings.lowData)
        return onScreen && scenePhase == .active && loader.image != nil && !viewing
            && AnimatedImageRules.tileAnimates(contentType: attachment.contentType, filename: attachment.filename,
                                               sizeBytes: attachment.sizeBytes, conditions: conditions)
    }

    /// The tile's box in pixels (the frames are decoded to fill it).
    private var fillPixels: CGSize {
        if let square { return CGSize(width: square * displayScale, height: square * displayScale) }
        let box = ImageFit.ratio(attachment).map(ImageFit.box) ?? CGSize(width: ImageFit.maxWidth, height: ImageFit.maxHeight)
        return CGSize(width: box.width * displayScale, height: box.height * displayScale)
    }

    var body: some View {
        tile
            .overlay(alignment: .bottomLeading) {
                if isGIF, loader.image != nil, animated.frame == nil, !animated.still { GIFBadge() }
            }
            .onAppear { onScreen = true }
            .onDisappear { onScreen = false }
            .task(id: moves) {
                guard moves, let api = controller.api else { return }
                let id = attachment.id
                await animated.run(key: "\(api.baseUrl.absoluteString)|\(id)", fill: fillPixels) {
                    try await api.fetchData("/api/v1/attachments/\(id)/content", maxBytes: ApiClient.maxImageBytes)
                }
            }
    }

    private var tile: some View {
        Group {
            if let image = shown, let square {
                Button { viewing = true } label: {
                    Image(uiImage: image).resizable().scaledToFill().frame(width: square, height: square).clipped()
                }
                .buttonStyle(.plain)
                .accessibilityLabel("写真 \(attachment.filename)")
            } else if let image = shown,
                      let ratio = ImageFit.ratio(attachment) ?? (image.size.height > 0 ? image.size.width / image.size.height : nil) {
                // The shape the server recorded, as the frame shown while loading had: the row keeps its height. Without
                // one, the photo's own: a box no wider than the photo, so all four corners are rounded (2026-10-06).
                Button { viewing = true } label: {
                    Color.clear.photoBox(ratio)
                        .overlay(Image(uiImage: image).resizable().scaledToFill())
                        .clipped()
                }
                .buttonStyle(.plain)
                .accessibilityLabel("写真 \(attachment.filename)")
            } else if loader.failed, let square {
                Button { attempt += 1 } label: {
                    Image(systemName: "arrow.clockwise").foregroundStyle(.secondary)
                        .frame(width: square, height: square).background(Color.secondary.opacity(0.12))
                }
                .buttonStyle(.plain)
                .accessibilityLabel("\(attachment.filename) を再読み込み")
                .onChange(of: controller.backOnline) { attempt += 1 } // M193: again once the connection is back
            } else if loader.failed {
                VStack(alignment: .leading, spacing: 8) {
                    Text(attachment.filename).fileNameLine(attachment.filename)
                    Label("画像を読み込めませんでした", systemImage: "exclamationmark.triangle")
                        .foregroundStyle(.secondary)
                    HStack {
                        Button("再試行") { attempt += 1 }
                        Spacer()
                        Button("元の画像を開く") { viewing = true }
                    }
                }
                .font(.footnote)
                .padding(12)
                .background(Color.secondary.opacity(0.12))
                .onChange(of: controller.backOnline) { attempt += 1 } // M193: again once the connection is back
            } else if square == nil, let ratio = ImageFit.ratio(attachment) {
                // Loading, in the photo's own shape: it was a 160 × 120 box and the row grew when the photo came,
                // which moved the conversation as it opened (testers, 2026-10-01).
                Color.secondary.opacity(0.12).photoBox(ratio).overlay(ProgressView())
            } else {
                ZStack {
                    Color.secondary.opacity(0.12)
                    ProgressView()
                }
                .frame(width: square ?? 160, height: square ?? 120)
            }
        }
        // Rounded before the frame: the frame stretches to its width on a wide row, and a photo narrower than that (a
        // tall one, a small one) kept square right-hand corners when the frame was what was rounded (2026-10-06).
        .clipShape(RoundedRectangle(cornerRadius: 10))
        .contentShape(RoundedRectangle(cornerRadius: 10))
        .frame(maxWidth: square ?? ImageFit.maxWidth, alignment: .leading)
        .task(id: "\(attachment.id):\(attempt)") {
            await loader.load(keep: keepKey) {
                guard let api = controller.api else { throw URLError(.notConnectedToInternet) }
                return try await api.fetchData("/api/v1/attachments/\(attachment.id)/thumbnail", maxBytes: ApiClient.maxImageBytes)
            }
        }
        .fullScreenCover(isPresented: $viewing) {
            let pages = ImageGallery.pages(for: attachment, in: gallery)
            ImageViewer(attachments: pages.items, start: pages.start, controller: controller)
        }
    }
}

extension URL: @retroactive Identifiable {
    public var id: String { absoluteString }
}

struct ShareSheet: UIViewControllerRepresentable {
    let items: [Any]
    func makeUIViewController(context: Context) -> UIActivityViewController { UIActivityViewController(activityItems: items, applicationActivities: nil) }
    func updateUIViewController(_ controller: UIActivityViewController, context: Context) {}
}

/// The composer's uploads (POST /attachments) of what its pickers give — library photos and videos, the camera's
/// picture, files — shared with the edit sheet (M186, docs/CHANNEL_FILES.md §7.6): the 10-file limit and the size
/// limit in the composer's words, library photos as JPEG where the server would keep no thumbnail, a video over the
/// limit at 720p. In the composer a failure says why (`controller.error`) and adds nothing; the edit sheet keeps it as
/// a failed tile (`fail`) to take off or try again.
@MainActor
struct AttachmentUploader {
    /// The most files a message carries (the server's limit for a send and an edit).
    static let limit = 10

    /// What an upload sends; a failed one keeps it for 再試行.
    enum Source {
        /// Bytes in memory (a library photo, the camera's picture).
        case data(Data, filename: String, contentType: String)
        /// A file on disk, streamed: a Files pick (security-scoped), or a copy the app made (`temporary`, removed once
        /// it is not needed: a library video and its 720p export).
        case file(URL, filename: String, contentType: String, temporary: Bool)

        var filename: String {
            switch self {
            case .data(_, let filename, _), .file(_, let filename, _, _): filename
            }
        }

        /// A failed temporary copy moved into a folder of its own, so the batch's clean-up leaves it for 再試行.
        func kept() -> Source {
            guard case .file(let url, let filename, let contentType, true) = self else { return self }
            let folder = FileManager.default.temporaryDirectory.appendingPathComponent("failed-uploads/\(UUID().uuidString)", isDirectory: true)
            let moved = folder.appendingPathComponent(url.lastPathComponent)
            do {
                try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
                try FileManager.default.moveItem(at: url, to: moved)
            } catch {
                return self
            }
            return .file(moved, filename: filename, contentType: contentType, temporary: true)
        }

        /// Removes a temporary copy kept for 再試行 (taken off, sent, or the editor gone).
        func discard() {
            guard case .file(let url, _, _, true) = self else { return }
            try? FileManager.default.removeItem(at: url.deletingLastPathComponent())
        }
    }

    /// M186: a file that did not go up — its name, why, and what 再試行 sends (nil: trying again cannot help, as for a
    /// file over the size limit).
    struct Failure: Identifiable {
        let id = UUID().uuidString
        let filename: String
        let reason: String
        let retry: Source?
    }

    let controller: AppController
    /// How many files are already there (waiting in the composer, or the edited message's kept, new and failed ones).
    let count: () -> Int
    /// An uploaded file, to go with the others.
    let add: (AttachmentOut) -> Void
    /// Uploads in progress: +1 as a batch starts, −1 once it is done (the spinner tile; send and save wait for it).
    let busy: (Int) -> Void
    /// CF5 (the composer only): a file over the attachment limit offered to a drive instead — the source, its name, its
    /// size and a library video's copy. true when it was offered (or why not was said).
    var offerDrive: ((DriveUploadSource, String, Int64, URL?) async -> Bool)? = nil
    /// M186 (the edit sheet): a file that does not go up stays as a failed tile with its reason — one over the size limit
    /// too (an edit offers no drive). nil (the composer): the banner says why and the file is dropped.
    var fail: ((Failure) -> Void)? = nil

    /// Runs `work` as one batch, counted in progress meanwhile.
    func batch(_ work: @escaping @MainActor (AttachmentUploader) async -> Void) {
        busy(1)
        Task { @MainActor in
            defer { busy(-1) }
            await work(self)
        }
    }

    private func failed(_ source: Source, _ reason: String, retryable: Bool) {
        guard let fail else { controller.error = reason; return }
        fail(Failure(filename: source.filename, reason: reason, retry: retryable ? source.kept() : nil))
    }

    /// POST /attachments: the file goes with the others, or the failure says why.
    private func send(_ source: Source) async {
        guard let api = controller.api else { return }
        do {
            switch source {
            case .data(let data, let filename, let contentType):
                add(try await api.uploadAttachment(data: data, filename: filename, contentType: contentType))
            case .file(let url, let filename, let contentType, _):
                let accessed = url.startAccessingSecurityScopedResource()
                defer { if accessed { url.stopAccessingSecurityScopedResource() } }
                add(try await api.uploadAttachment(fileAt: url, filename: filename, contentType: contentType))
            }
        } catch {
            failed(source, controller.describe(error), retryable: true)
        }
    }

    /// 再試行 (M186): a failed file's upload once more; its kept copy goes afterwards (failing again keeps a new one).
    func retry(_ failure: Failure) async {
        guard let source = failure.retry else { return }
        await send(source)
        source.discard()
    }

    func upload(data: Data, filename: String, contentType: String) async {
        guard count() < Self.limit else { controller.error = tr("添付は10件までです"); return }
        let source = Source.data(data, filename: filename, contentType: contentType)
        if let tooLarge = controller.attachmentTooLarge(data.count) { failed(source, tooLarge, retryable: false); return }
        await send(source)
    }

    /// A picked file: checked against the server's size limit first, then streamed from disk (never read whole). Over
    /// the limit, CF5 offers the drive where the conversation's files may go there (`offeringDrive`). `temporary`: a
    /// copy the caller removes afterwards.
    func upload(file url: URL, offeringDrive: Bool = true, temporary: Bool = false) async {
        let accessed = url.startAccessingSecurityScopedResource()
        defer { if accessed { url.stopAccessingSecurityScopedResource() } }
        let size = (try? url.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? 0
        let type = UTType(filenameExtension: url.pathExtension)?.preferredMIMEType ?? "application/octet-stream"
        let source = Source.file(url, filename: url.lastPathComponent, contentType: type, temporary: temporary)
        if let tooLarge = controller.attachmentTooLarge(size) {
            if offeringDrive, let offerDrive, await offerDrive(.file(url), url.lastPathComponent, Int64(size), nil) { return }
            failed(source, tooLarge, retryable: false)
            return
        }
        guard count() < Self.limit else { controller.error = tr("添付は10件までです"); return }
        await send(source)
    }

    /// A library video (testers, 2026-09-29): as it is when it fits the server's limit, else exported again at 720p; the
    /// copies go once uploaded.
    /// CF5: over the limit where the conversation's files may go to a drive, the question first (the drive, or this 720p
    /// copy); `offeringDrive` false once it was answered.
    func upload(video url: URL, offeringDrive: Bool = true) async {
        let size = (try? url.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? 0
        let tooLarge = controller.attachmentTooLarge(size) != nil
        if tooLarge, offeringDrive, let offerDrive,
           await offerDrive(.temporary(url, name: url.lastPathComponent), url.lastPathComponent, Int64(size), url) {
            return  // the copy stays for the answer
        }
        defer { try? FileManager.default.removeItem(at: url.deletingLastPathComponent()) } // PickedMovie's folder
        guard tooLarge, let smaller = await VideoUpload.shrink(url) else {
            await upload(file: url, offeringDrive: false, temporary: true)
            return
        }
        defer { try? FileManager.default.removeItem(at: smaller) }
        await upload(file: smaller, offeringDrive: false, temporary: true)
    }

    /// The photo library's picks, one after another.
    func upload(_ items: [PhotosPickerItem]) async {
        for item in items {
            if item.supportedContentTypes.contains(where: { $0.conforms(to: .movie) }) {
                guard let movie = try? await item.loadTransferable(type: PickedMovie.self) else {
                    controller.error = tr("動画を読み込めませんでした")
                    continue
                }
                await upload(video: movie.url)
                continue
            }
            // Library photos are mostly HEIC: re-encoded as JPEG like the camera's, or the server keeps no thumbnail.
            guard let data = try? await item.loadTransferable(type: Data.self), let photo = ImageUpload.prepare(data) else {
                controller.error = tr("写真を読み込めませんでした") // it was dropped without a word (audit 2026-09-29)
                continue
            }
            // Its name is lost on the way: a time name (UploadNames: 「photo_20261117_090503.jpg」), not 「photo.jpg」 for all.
            await upload(data: photo.data, filename: UploadNames.next(kind: "photo", ext: photo.ext), contentType: photo.mime)
        }
    }
}

extension View {
    /// The composer's pickers — the photo library (photos and videos, five at a time), the camera, Files — each pick
    /// uploaded by `uploader` as one batch. The edit sheet's 「ファイルを追加」 too (M186).
    func attachmentPickers(photos: Binding<Bool>, camera: Binding<Bool>, files: Binding<Bool>, uploader: AttachmentUploader?) -> some View {
        modifier(AttachmentPickers(showPhotoPicker: photos, showCamera: camera, showFileImporter: files, uploader: uploader))
    }
}

private struct AttachmentPickers: ViewModifier {
    @Binding var showPhotoPicker: Bool
    @Binding var showCamera: Bool
    @Binding var showFileImporter: Bool
    let uploader: AttachmentUploader?
    @State private var photoItems: [PhotosPickerItem] = []

    func body(content: Content) -> some View {
        content
            // Videos too (testers, 2026-09-29: they were not in the list at all).
            .photosPicker(isPresented: $showPhotoPicker, selection: $photoItems, maxSelectionCount: 5, matching: .any(of: [.images, .videos]))
            .onChange(of: photoItems) { _, items in
                guard !items.isEmpty else { return }
                photoItems = []
                uploader?.batch { await $0.upload(items) }
            }
            .fullScreenCover(isPresented: $showCamera) {
                CameraPicker { image in
                    guard let data = image.normalizedUp().jpegData(compressionQuality: 0.85) else { return }
                    let name = UploadNames.next(kind: "photo", ext: "jpg")
                    uploader?.batch { await $0.upload(data: data, filename: name, contentType: "image/jpeg") }
                }
                .ignoresSafeArea()
            }
            .fileImporter(isPresented: $showFileImporter, allowedContentTypes: [.item], allowsMultipleSelection: true) { result in
                guard case .success(let urls) = result else { return }
                uploader?.batch { uploader in for url in urls { await uploader.upload(file: url) } }
            }
    }
}

/// Uploads waiting in the composer, as Slack and Mattermost show them (testers, 2026-09-29): small square thumbnails
/// with a × to take one out; a tap previews it (a photo full screen, a video or document with Quick Look). They were
/// chips with the file name, and a tap took the file out. `uploading` adds a tile with a spinner meanwhile.
/// The edit sheet (M186) lists the message's files the same way, with its own words for the × (「… を外す」), a
/// 「削除されたファイル」 tile for a posted file that is gone (CF3), the name alone for one moved where I cannot read it,
/// and a tile for each upload that failed.
struct PendingAttachmentsView: View {
    let items: [AttachmentOut]
    var uploading = 0
    var controller: AppController? = nil
    /// What VoiceOver says for a file's × (the file's name, or 「削除されたファイル」).
    var removeLabel: (String) -> String = { tr("\($0) を取り消す") }
    /// M186 (the edit sheet): uploads that failed, after the files; × takes one off (`onDropFailure`).
    var failures: [AttachmentUploader.Failure] = []
    var onDropFailure: (AttachmentUploader.Failure) -> Void = { _ in }
    let onRemove: (AttachmentOut) -> Void

    /// How a tile shows its file.
    enum TileLook: Equatable {
        /// The thumbnail (a photo, a video's poster) or the name; a tap opens it.
        case file
        /// CF3 (docs/CHANNEL_FILES.md §12.1): in the drive's trash or purged — 「削除されたファイル」, no name, no picture,
        /// nothing to open.
        case gone
        /// M186 (§7.6): moved to a place in the drive I cannot read (or not known yet) — the name only, no thumbnail
        /// asked for, nothing to open.
        case hidden
    }

    /// `readable`: whether I can read the drive item a moved file is now (GET /drive/items/{id}, `DriveHub.linkState`).
    static func look(_ attachment: AttachmentOut, readable: (String) -> Bool) -> TileLook {
        switch ChannelFiles.look(attachment) {
        case .plain: .file
        case .deleted: .gone
        case .moved(let itemId): readable(itemId) ? .file : .hidden
        }
    }

    private func look(_ attachment: AttachmentOut) -> TileLook {
        Self.look(attachment) { itemId in
            if case .item? = controller?.drive?.linkState(itemId) { return true }
            return false
        }
    }

    /// The photos the viewer pages through (those it can show).
    private var gallery: [AttachmentOut] { items.filter { look($0) == .file } }

    var body: some View {
        if !items.isEmpty || uploading > 0 || !failures.isEmpty {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 10) {
                    ForEach(items) { item in
                        PendingTile(item: item, look: look(item), gallery: gallery, controller: controller, removeLabel: removeLabel) { onRemove(item) }
                    }
                    ForEach(failures) { failure in
                        FailedTile(failure: failure, removeLabel: removeLabel) { onDropFailure(failure) }
                    }
                    if uploading > 0 {
                        ProgressView()
                            .frame(width: PendingTile.side, height: PendingTile.side)
                            .background(Color.secondary.opacity(0.12), in: RoundedRectangle(cornerRadius: 10))
                            .accessibilityLabel("アップロード中")
                    }
                }
                .padding(.horizontal, 12)
                .padding(.top, 10) // room for the × over the corner
            }
            .padding(.top, 4)
        }
    }
}

/// A tile's × (in its top trailing corner).
private struct RemoveBadge: View {
    let label: String
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            Image(systemName: "xmark.circle.fill")
                .font(.system(size: 20))
                .symbolRenderingMode(.palette)
                .foregroundStyle(.white, Color.black.opacity(0.7))
        }
        .buttonStyle(.plain)
        .offset(x: 7, y: -7)
        .accessibilityLabel(label)
    }
}

/// M186: an upload that failed — a warning and the file's name; VoiceOver reads why. 再試行 is under the strip.
private struct FailedTile: View {
    let failure: AttachmentUploader.Failure
    let removeLabel: (String) -> String
    let onRemove: () -> Void

    var body: some View {
        VStack(spacing: 3) {
            Image(systemName: "exclamationmark.triangle.fill").font(.title3).foregroundStyle(.red)
            FileNameTwoLines(name: failure.filename).font(.system(size: 9)).multilineTextAlignment(.center).foregroundStyle(.secondary)
        }
        .padding(4)
        .frame(width: PendingTile.side, height: PendingTile.side)
        .background(Color.red.opacity(0.08), in: RoundedRectangle(cornerRadius: 10))
        .overlay(RoundedRectangle(cornerRadius: 10).stroke(Color.red.opacity(0.4), lineWidth: 0.5))
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(tr("\(failure.filename)：\(failure.reason)"))
        .overlay(alignment: .topTrailing) { RemoveBadge(label: removeLabel(failure.filename), action: onRemove) }
    }
}

private struct PendingTile: View {
    static let side: CGFloat = 64
    let item: AttachmentOut
    let look: PendingAttachmentsView.TileLook
    /// The waiting uploads: the viewer pages through their photos.
    let gallery: [AttachmentOut]
    let controller: AppController?
    let removeLabel: (String) -> String
    let onRemove: () -> Void
    @State private var thumbnail = AttachmentImageLoader()
    @State private var file = AttachmentFileLoader()
    @State private var viewing = false
    @State private var previewURL: URL?

    private var gone: Bool { look == .gone }
    /// A moved file's name, or 「表示できないファイル」 without one.
    private var hiddenName: String { item.filename.isEmpty ? tr("表示できないファイル") : item.filename }

    private var label: String {
        switch look {
        case .file: tr("\(item.isImage ? tr("写真") : item.isVideo ? tr("動画") : tr("ファイル")) \(item.filename) をプレビュー")
        case .gone: tr("削除されたファイル")
        case .hidden: hiddenName
        }
    }

    var body: some View {
        Button(action: open) { face }
            .buttonStyle(.plain)
            .disabled(look != .file)
            .accessibilityLabel(label)
            .overlay(alignment: .topTrailing) {
                RemoveBadge(label: removeLabel(gone ? tr("削除されたファイル") : look == .hidden ? hiddenName : item.filename), action: onRemove)
            }
            .task(id: "\(item.id):\(look == .file)") {
                // M82: a video's server poster too (the upload's answer says whether there is one).
                guard look == .file, item.isImage || item.showsServerPoster, let controller else { return }
                await thumbnail.load {
                    guard let api = controller.api else { throw URLError(.notConnectedToInternet) }
                    return try await api.fetchData("/api/v1/attachments/\(item.id)/thumbnail", maxBytes: ApiClient.maxImageBytes)
                }
            }
            .fullScreenCover(isPresented: $viewing) {
                if let controller {
                    let pages = ImageGallery.pages(for: item, in: gallery)
                    ImageViewer(attachments: pages.items, start: pages.start, controller: controller)
                }
            }
            .sheet(item: $previewURL) { url in FilePreviewSheet(url: url, onDismiss: { previewURL = nil }) }
    }

    @ViewBuilder
    private var face: some View {
        ZStack {
            Color.secondary.opacity(0.12)
            if gone {
                VStack(spacing: 3) {
                    Image(systemName: "trash").font(.title3)
                    Text("削除されたファイル").font(.system(size: 9)).multilineTextAlignment(.center).lineLimit(2)
                }
                .foregroundStyle(.secondary)
                .padding(4)
            } else if look == .hidden {
                VStack(spacing: 3) {
                    Image(systemName: "lock").font(.title3)
                    FileNameTwoLines(name: hiddenName).font(.system(size: 9)).multilineTextAlignment(.center)
                }
                .foregroundStyle(.secondary)
                .padding(4)
            } else if let image = thumbnail.image {
                Image(uiImage: image).resizable().scaledToFill()
                if item.isVideo {
                    Image(systemName: "play.circle.fill").font(.system(size: 22)).foregroundStyle(.white.opacity(0.9))
                }
            } else if (item.isImage || item.showsServerPoster) && !thumbnail.failed {
                ProgressView()
            } else {
                VStack(spacing: 3) {
                    Image(systemName: item.isVideo ? "film" : item.isImage ? "photo" : "doc").font(.title3)
                    FileNameTwoLines(name: item.filename).font(.system(size: 9)).multilineTextAlignment(.center)
                }
                .foregroundStyle(.secondary)
                .padding(4)
            }
            if file.loading { ProgressView() }
        }
        .frame(width: Self.side, height: Self.side)
        .clipShape(RoundedRectangle(cornerRadius: 10))
        .contentShape(RoundedRectangle(cornerRadius: 10))
    }

    private func open() {
        guard let controller else { return }
        if item.isImage { viewing = true; return }
        Task {
            await file.load { await controller.downloadAttachment(item) }
            if let url = file.url, AttachmentPreview.canPreview(url) { previewURL = url }
        }
    }
}
