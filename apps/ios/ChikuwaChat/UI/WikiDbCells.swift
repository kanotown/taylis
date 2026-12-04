import PhotosUI
import SwiftUI
import UniformTypeIdentifiers

/// M229 (docs/WIKI.md §34.16.3, §34.21): the database cells of the new property types on the phone — a status's group mark,
/// a unique ID, a files cell's chips (a tap opens the file as the page's file blocks do) and its editor (photos and
/// files added, × takes one off), a rollup's value (numbers, a date, days, the related values as chips, 🔒 when some links
/// are not counted). The values are the server's (`RowOut.computed`); nothing here works them out.

/// A status group's mark (the desktop's): an empty dashed ring (未着手), a half (進行中), a full one (完了).
struct DbStatusMark: View {
    let group: String

    var body: some View {
        Image(systemName: Self.symbol(group))
            .font(.system(size: 9, weight: .semibold))
            .foregroundStyle(.secondary)
            .accessibilityHidden(true)
    }

    static func symbol(_ group: String) -> String {
        switch group {
        case "doing": "circle.lefthalf.filled"
        case "done": "circle.inset.filled"
        default: "circle.dashed"
        }
    }
}

/// A unique ID as the cell shows it (「EQ-12」): quiet, with tabular figures.
struct DbUniqueIdText: View {
    let text: String

    var body: some View {
        Text(verbatim: text).font(.subheadline.monospacedDigit()).foregroundStyle(.secondary)
    }
}

/// A rollup cell: its value (a list as chips), 🔒 when some links are not counted; empty when the server sent none.
struct DbRollupValueView: View {
    let prop: DbProperty
    let rolled: DbRollupValue

    var body: some View {
        HStack(spacing: 4) {
            if let list = WikiDb.rollupList(rolled) {
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 4) { chips(list) }
                    VStack(alignment: .leading, spacing: 4) { chips(list) }
                }
            } else {
                let text = WikiDb.rollupText(prop, rolled, locale: UILanguage.shared.locale)
                Text(verbatim: text.isEmpty ? "—" : text)
                    .font(WikiDb.rollupIsNumeric(prop) ? .subheadline.monospacedDigit() : .subheadline)
                    .foregroundStyle(text.isEmpty ? .tertiary : .primary)
            }
            if rolled.partial {
                Image(systemName: "lock")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .accessibilityLabel(Text("読めないページは数えていません"))
            }
        }
    }

    @ViewBuilder
    private func chips(_ list: [String]) -> some View {
        ForEach(Array(list.enumerated()), id: \.offset) { _, text in
            Text(verbatim: text)
                .font(.caption)
                .lineLimit(1)
                .padding(.horizontal, 7)
                .padding(.vertical, 2)
                .background(Color.secondary.opacity(0.12), in: Capsule())
        }
    }
}

/// A file of a files cell: a small picture (an image's thumbnail) or the type's symbol, and its name; a tap opens it.
struct DbFileChip: View {
    let file: DbFileRef
    @Bindable var controller: AppController
    let onOpen: () -> Void
    @State private var loader = AttachmentImageLoader()

    var body: some View {
        Button(action: onOpen) {
            HStack(spacing: 5) {
                thumbnail
                Text(verbatim: file.filename.isEmpty ? tr("ファイル") : file.filename).lineLimit(1)
            }
            .font(.caption)
            .padding(.leading, file.thumbnailPath == nil ? 7 : 3)
            .padding(.trailing, 7)
            .padding(.vertical, 3)
            .background(Color.secondary.opacity(0.12), in: Capsule())
        }
        .buttonStyle(.plain)
        .accessibilityLabel(Text(verbatim: file.filename))
        .accessibilityHint(Text("開く"))
    }

    @ViewBuilder
    private var thumbnail: some View {
        if let path = file.thumbnailPath {
            Group {
                if let image = loader.image {
                    Image(uiImage: image).resizable().scaledToFill()
                } else {
                    Image(systemName: "photo").font(.caption2).foregroundStyle(.secondary)
                }
            }
            .frame(width: 20, height: 20)
            .clipShape(Circle())
            .accessibilityHidden(true)
            .task(id: file.id) {
                await loader.load(keep: "db-file:" + file.id) {
                    guard let api = controller.api else { throw URLError(.notConnectedToInternet) }
                    return try await api.fetchData(path, maxBytes: ApiClient.maxImageBytes)
                }
            }
        } else {
            Image(systemName: DriveRules.icon(name: file.filename, contentType: file.contentType))
                .font(.caption2)
                .foregroundStyle(.secondary)
                .accessibilityHidden(true)
        }
    }
}

/// A files cell's chips (wrapping when they do not fit on a line).
struct DbFileChips: View {
    let files: [DbFileRef]
    @Bindable var controller: AppController
    let onOpen: (DbFileRef) -> Void

    var body: some View {
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 4) { chips }
            VStack(alignment: .leading, spacing: 4) { chips }
        }
    }

    @ViewBuilder
    private var chips: some View {
        ForEach(files) { file in DbFileChip(file: file, controller: controller) { onOpen(file) } }
    }
}

/// A files cell's editor on the row's page: its files (a tap opens one, × takes it off) and 「写真を追加」「ファイルを追加」 —
/// each pick is uploaded, then the cell names it after the others (the server binds my upload to the row's page; whoever
/// reads the row reads its files). Each change is written at once (one op id, retried as every cell).
struct WikiFilesEditor: View {
    @Bindable var controller: AppController
    let model: WikiRowModel
    let prop: DbProperty
    @Environment(\.dismiss) private var dismiss
    @State private var uploading = 0
    @State private var showFiles = false
    @State private var photoItems: [PhotosPickerItem] = []
    @State private var openedFile: PageFileTarget?

    private var row: DbRow? { model.detail?.row }
    private var files: [DbFileRef] { row.map { WikiDb.filesOf(prop, $0) } ?? [] }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    if files.isEmpty && uploading == 0 {
                        Text("ファイルはありません").foregroundStyle(.secondary)
                    }
                    ForEach(files) { file in
                        HStack(spacing: 10) {
                            DbFileChip(file: file, controller: controller) { open(file) }
                            Spacer(minLength: 4)
                            if file.sizeBytes > 0 {
                                Text(verbatim: formatSize(file.sizeBytes)).font(.caption).foregroundStyle(.secondary).monospacedDigit()
                            }
                            Button { remove(file) } label: {
                                Image(systemName: "xmark.circle.fill").foregroundStyle(.secondary)
                            }
                            .buttonStyle(.borderless)
                            .accessibilityLabel(Text("\(file.filename) を外す"))
                        }
                    }
                    if uploading > 0 {
                        HStack(spacing: 8) {
                            ProgressView()
                            Text("アップロード中…").foregroundStyle(.secondary)
                        }
                    }
                }
                Section {
                    PhotosPicker(selection: $photoItems, maxSelectionCount: 10, matching: .images) {
                        Label("写真を追加", systemImage: "photo.on.rectangle")
                    }
                    Button { showFiles = true } label: {
                        Label("ファイルを追加", systemImage: "doc.badge.plus")
                    }
                } footer: {
                    Text("行を読める人は、ここのファイルも読めます。")
                }
            }
            .navigationTitle(Text(verbatim: prop.displayName))
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) { Button("完了") { dismiss() } }
            }
        }
        .presentationDetents([.medium, .large])
        .presentationBackground(Color(.systemGroupedBackground))  // solid, not iOS 26's glass (MOBILE_POLISH.md C4)
        .fileImporter(isPresented: $showFiles, allowedContentTypes: [.item], allowsMultipleSelection: true) { result in
            guard case .success(let urls) = result else { return }
            Task { await add(urls: urls) }
        }
        .onChange(of: photoItems) { _, items in
            guard !items.isEmpty else { return }
            photoItems = []
            Task { await add(photos: items) }
        }
        .pageFileViewer($openedFile, controller: controller)
    }

    private func open(_ file: DbFileRef) {
        Task { if let target = await PageFileTarget.open(file.id, controller: controller) { openedFile = target } }
    }

    private func remove(_ file: DbFileRef) {
        guard let row else { return }
        write(WikiDb.filesValue(WikiDb.fileIds(prop, row), removing: file.id))
    }

    /// Picked files, streamed from disk (the server's size limit first), then named in the cell together.
    private func add(urls: [URL]) async {
        uploading += urls.count
        var added: [String] = []
        for url in urls {
            defer { uploading -= 1 }
            let accessed = url.startAccessingSecurityScopedResource()
            defer { if accessed { url.stopAccessingSecurityScopedResource() } }
            let size = (try? url.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? 0
            if let tooLarge = controller.attachmentTooLarge(size) {
                controller.error = tooLarge
                continue
            }
            let type = UTType(filenameExtension: url.pathExtension)?.preferredMIMEType ?? "application/octet-stream"
            if let uploaded = await controller.uploadAttachment(fileAt: url, filename: url.lastPathComponent, contentType: type) {
                added.append(uploaded.id)
            }
        }
        name(added)
    }

    /// Library photos, as JPEG / PNG the server keeps a thumbnail of (HEIC re-encoded, as the composer's).
    private func add(photos items: [PhotosPickerItem]) async {
        uploading += items.count
        var added: [String] = []
        for item in items {
            defer { uploading -= 1 }
            guard let data = try? await item.loadTransferable(type: Data.self), let photo = ImageUpload.prepare(data) else {
                controller.error = tr("写真を読み込めませんでした")
                continue
            }
            if let tooLarge = controller.attachmentTooLarge(photo.data.count) {
                controller.error = tooLarge
                continue
            }
            let name = UploadNames.next(kind: "photo", ext: photo.ext)
            if let uploaded = await controller.uploadAttachment(data: photo.data, filename: name, contentType: photo.mime) {
                added.append(uploaded.id)
            }
        }
        name(added)
    }

    /// The uploads after the cell's files (the row as it is now: another change made meanwhile stays).
    private func name(_ added: [String]) {
        guard !added.isEmpty, let row else { return }
        write(WikiDb.filesValue(WikiDb.fileIds(prop, row), adding: added))
    }

    private func write(_ value: JSONValue) {
        let model = model
        let controller = controller
        let id = prop.id
        Task {
            do { try await model.set(id, value) } catch { controller.error = controller.describe(error) }
        }
    }
}
