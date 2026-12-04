import PhotosUI
import SwiftUI
import UIKit
import WebKit

/// M153a (docs/WIKI.md §30.4): a Docs page's body in the bundled 見たまま editor (the WebView) with the app's own
/// formatting row under it, above the keyboard. The WebView is resized above the keyboard by SwiftUI's keyboard safe
/// area (the editor is told `keyboardHeight: 0`), so the caret is always in the visible part and the row stands right
/// on the keyboard. Pictures come from the photo library through the app's upload; links open in the app.
///
/// M153b (§30.6): the row's undo / redo, picture and keyboard buttons stay put and only the formatting scrolls, its
/// buttons lit as the editor reports (`selection`); ＋ (the `/` menu), 「変換」 and `[[` as in Notion. In landscape the
/// row is lower and carries the switch to Markdown (the screen hides its segmented control there).
struct MobileEditorView: View {
    @Bindable var controller: AppController
    let saver: CanvasSaver
    let session: MobileEditorSession
    /// The body line to put the caret on (from the Markdown editor); nil: the start.
    var caretLine: Int? = nil
    /// M153b: the keyboard comes back with the body (the switch from the Markdown editor, whose keyboard was up).
    var focusOnAppear = false
    /// M153b: a compact height (landscape): the lower row with the Markdown switch in it.
    var compact = false
    var onSwitchToMarkdown: (() -> Void)? = nil
    /// M227 (docs/WIKI.md §34.17): 「このブロックにコメント」 on the caret's block (nil: not offered).
    var onComment: (() -> Void)? = nil
    let onOpenPage: (String) -> Void
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.scenePhase) private var scenePhase
    @State private var showPhotoPicker = false
    @State private var photoItems: [PhotosPickerItem] = []
    @State private var uploading = 0
    @State private var openedFile: PageFileTarget?

    private var theme: EditorTheme { colorScheme == .dark ? .dark : .light }

    var body: some View {
        VStack(spacing: 0) {
            MobileEditorWebView(session: session)
            if uploading > 0 {
                HStack(spacing: 6) {
                    ProgressView().controlSize(.small)
                    Text("画像をアップロード中…（\(uploading)）").font(.caption).foregroundStyle(.secondary)
                    Spacer(minLength: 0)
                }
                .padding(.horizontal, 12)
                .padding(.vertical, 4)
                .accessibilityElement(children: .combine)
            }
            Divider()
            MobileEditorToolbar(session: session, compact: compact, onSwitchToMarkdown: onSwitchToMarkdown, onComment: onComment) { showPhotoPicker = true }
        }
        .onAppear {
            session.onOpenPage = onOpenPage
            session.attach(saver: saver, caretLine: caretLine, theme: theme)
            if focusOnAppear { session.focusAfterLoad() }
        }
        .onDisappear {
            let session = session
            Task { await session.detach() }
        }
        .onChange(of: colorScheme) { _, next in session.setTheme(next == .dark ? .dark : .light) }
        // The app is leaving the front: the body as the editor holds it goes into the saver now (didEnterBackground
        // then flushes every page). Asked at .inactive, while the web process still answers.
        .onChange(of: scenePhase) { _, phase in
            if phase == .inactive { Task { await session.commit() } }
        }
        .onChange(of: session.imageRequested) { _, wanted in
            guard wanted else { return }
            session.imageRequested = false
            showPhotoPicker = true
        }
        .onChange(of: session.openedLink) { _, link in
            guard let link else { return }
            session.openedLink = nil
            open(link)
        }
        // The picker is presented from the editor itself (a PhotosPicker inside a Menu never opens, M58).
        .photosPicker(isPresented: $showPhotoPicker, selection: $photoItems, maxSelectionCount: 10, matching: .images)
        .onChange(of: photoItems) { _, items in
            guard !items.isEmpty else { return }
            photoItems = []
            guard roomFor(items.count) else { return }
            uploading += items.count
            Task {
                for item in items {
                    // Library photos are mostly HEIC: re-encoded as JPEG as the composer does (the server keeps a thumbnail).
                    guard let data = try? await item.loadTransferable(type: Data.self), let photo = ImageUpload.prepare(data) else {
                        uploading -= 1
                        controller.error = tr("写真を読み込めませんでした")
                        continue
                    }
                    await upload(photo.data, filename: UploadNames.next(kind: "photo", ext: photo.ext), contentType: photo.mime)
                }
            }
        }
        .pageFileViewer($openedFile, controller: controller)
        .background {
            // ⌘S on a hardware keyboard: the body into the saver and saved now (the Markdown editor saves on the pause).
            Button("") { Task { await session.commit(); await saver.flush() } }
                .keyboardShortcut("s", modifiers: .command)
                .opacity(0)
                .accessibilityHidden(true)
        }
    }

    /// The server takes at most 100 attachments per page: past that nothing is sent (the Markdown editor's rule).
    private func roomFor(_ count: Int) -> Bool {
        guard CanvasText.attachmentRefs(saver.text).count + count <= CanvasText.maxImages else {
            controller.error = ErrorMessages.byCode["too_many_canvas_images"] ?? ErrorMessages.unknown
            return false
        }
        return true
    }

    /// One picture to the server (pending), then its block at the caret; the save that carries it binds it (§4.10).
    private func upload(_ data: Data, filename: String, contentType: String) async {
        defer { uploading -= 1 }
        guard let uploaded = await controller.uploadAttachment(data: data, filename: filename, contentType: contentType) else { return }
        session.insertImage(uploaded.id)
    }

    /// `attachment:<id>` (a file chip, a picture, M223's file card): opened as the reader opens that file block (a photo,
    /// a video, a document's pages, else Quick Look); `https://…` (a link, M223's embed placeholder: the URL as written):
    /// the in-app browser. Pages went to `onOpenPage`.
    private func open(_ link: String) {
        if let id = FileLink.attachmentId(link) {
            Task { if let target = await PageFileTarget.open(id, controller: controller) { openedFile = target } }
            return
        }
        guard let url = URL(string: link), let scheme = url.scheme?.lowercased(), scheme == "https" || scheme == "http" else { return }
        InAppBrowser.open(url)
    }
}

/// The WebView the session owns, in SwiftUI (made once at the warm-up; the same instance whatever the view's identity).
struct MobileEditorWebView: UIViewRepresentable {
    let session: MobileEditorSession

    func makeUIView(context: Context) -> UIView {
        guard let controller = session.transport as? MobileEditorController else { return UIView() }
        return controller.webView
    }

    func updateUIView(_ view: UIView, context: Context) {}
}

/// The formatting row above the keyboard: the editor's own actions (`command`), undo / redo, and the keyboard away. A
/// SwiftUI row rather than WebKit's bar: WebKit's own one (‹ › 完了) is hidden (NoAccessoryWebView), and this one stays
/// when the keyboard is down, follows the app's look and reads its labels in the app's language.
///
/// M153b: undo / redo at the start and the picture and the keyboard at the end stay where they are (on a 402 pt phone
/// the prototype's one scrolling row left 「画像」 and 「キーボードを閉じる」 off screen); the formatting between them
/// scrolls, starting with ＋ (the `/` menu) and 「変換」. A button is lit while what it does is on where the caret is,
/// and undo / redo are dimmed when there is nothing to undo / redo (`selection`).
struct MobileEditorToolbar: View {
    let session: MobileEditorSession
    /// Landscape: a lower row, with the switch to Markdown at its end.
    var compact = false
    var onSwitchToMarkdown: (() -> Void)? = nil
    /// M227: 「このブロックにコメント」 (the caret's block), at the end of the formatting.
    var onComment: (() -> Void)? = nil
    let onPickImage: () -> Void

    private var side: CGFloat { compact ? 34 : 38 }
    private var height: CGFloat { compact ? 36 : 44 }

    var body: some View {
        let state = session.selection
        HStack(spacing: 0) {
            tool("arrow.uturn.backward", tr("操作を取り消す"), .undo, enabled: state?.canUndo ?? true)
            tool("arrow.uturn.forward", tr("やり直す"), .redo, enabled: state?.canRedo ?? true)
            Divider().frame(height: height - 16)
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 2) {
                    tool("plus", tr("ブロックを挿入"), .slash)
                    tool("arrow.triangle.2.circlepath", tr("ブロックを変換"), .turnInto, enabled: state.map { $0.block != nil } ?? true)
                    Menu {
                        heading(.h1, tr("見出し 1"), state)
                        heading(.h2, tr("見出し 2"), state)
                        heading(.h3, tr("見出し 3"), state)
                    } label: {
                        icon("textformat.size", on: [EditorCommand.h1, .h2, .h3].contains { state?.isActive($0) == true })
                    }
                    .accessibilityLabel("見出し")
                    .accessibilityIdentifier("editor-tool-heading")
                    tool("bold", tr("太字"), .bold, on: state)
                    tool("italic", tr("斜体"), .italic, on: state)
                    tool("strikethrough", tr("取り消し線"), .strike, on: state)
                    tool("chevron.left.forwardslash.chevron.right", tr("コード"), .code, on: state)
                    tool("list.bullet", tr("箇条書き"), .bullet, on: state)
                    tool("list.number", tr("番号付きリスト"), .ordered, on: state)
                    tool("checklist", tr("チェックリスト"), .task, on: state)
                    tool("text.quote", tr("引用"), .quote, on: state)
                    tool("curlybraces", tr("コードブロック"), .codeBlock, on: state)
                    tool("at", tr("メンション"), .mention)
                    tool("doc.text", tr("ページへのリンク"), .pageLink)
                    tool("link", tr("リンク"), .link, on: state)
                    tool("tablecells", tr("表"), .table)
                    tool("minus", tr("区切り線"), .divider)
                    tool("increase.indent", tr("インデント"), .indent)
                    tool("decrease.indent", tr("インデント解除"), .outdent)
                    if let onComment {
                        Button(action: onComment) { icon("text.bubble") }
                            .accessibilityLabel("このブロックにコメント")
                            .accessibilityIdentifier("editor-tool-comment")
                    }
                }
                .padding(.horizontal, 4)
            }
            Divider().frame(height: height - 16)
            Button { onPickImage() } label: { icon("photo") }
                .accessibilityLabel("画像")
                .accessibilityIdentifier("editor-tool-image")
            if compact, let onSwitchToMarkdown {
                Menu {
                    Button("Markdown で編集", systemImage: "number") { onSwitchToMarkdown() }
                } label: { icon("ellipsis.circle") }
                .accessibilityLabel("編集の形")
                .accessibilityIdentifier("editor-tool-mode")
            }
            Button { KeyboardBehavior.dismiss(); session.blur() } label: { icon("keyboard.chevron.compact.down") }
                .accessibilityLabel("キーボードを閉じる")
                .accessibilityIdentifier("editor-tool-dismiss")
        }
        .padding(.horizontal, 2)
        .frame(height: height)
        .background(.bar)
        .accessibilityElement(children: .contain)
        .accessibilityLabel("書式")
        .accessibilityIdentifier("mobile-editor-toolbar")
    }

    private func tool(_ name: String, _ label: String, _ command: EditorCommand, on state: EditorSelection? = nil, enabled: Bool = true) -> some View {
        let lit = state?.isActive(command) == true
        return Button { session.command(command) } label: { icon(name, on: lit) }
            .disabled(!enabled)
            .accessibilityLabel(label)
            .accessibilityAddTraits(lit ? .isSelected : [])
            .accessibilityIdentifier("editor-tool-\(command.rawValue)")
    }

    private func heading(_ command: EditorCommand, _ label: String, _ state: EditorSelection?) -> some View {
        Button { session.command(command) } label: {
            if state?.isActive(command) == true { Label(label, systemImage: "checkmark") } else { Text(label) }
        }
    }

    private func icon(_ name: String, on: Bool = false) -> some View {
        // The button's own colour (the tint; dimmed when disabled); a lit one gets a tinted square behind it.
        Image(systemName: name)
            .font(.body)
            .fontWeight(on ? .semibold : .regular)
            .frame(width: side, height: side)
            .background(on ? Color.accentColor.opacity(0.16) : .clear, in: RoundedRectangle(cornerRadius: 7))
            .contentShape(Rectangle())
    }
}
