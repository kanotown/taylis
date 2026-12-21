import SwiftUI

/// M156 (WIKI.md §32): which toggles of a body on screen are open, by their opener's line — held by the reading screen,
/// so the outline and a `[[toc]]` block can open the toggles around a heading before scrolling to it. A toggle with no
/// such state around it (the history) keeps its own.
@MainActor
@Observable
final class CanvasToggles {
    var open: Set<Int> = []

    /// Scrolls the reader to the heading on `line` (its anchor), opening the toggles around it first; when one had to be
    /// opened, after a moment (the heading is drawn once its toggle is open).
    func jump(to line: Int, body: String, proxy: ScrollViewProxy) {
        let around = CanvasText.togglesAround(body, line: line)
        let closed = around.filter { !open.contains($0) }
        open.formUnion(around)
        guard !closed.isEmpty else {
            withAnimation { proxy.scrollTo(CanvasBodyView.anchor(line), anchor: .top) }
            return
        }
        Task { @MainActor in
            try? await Task.sleep(nanoseconds: 120_000_000)
            withAnimation { proxy.scrollTo(CanvasBodyView.anchor(line), anchor: .top) }
        }
    }
}

private struct CanvasTogglesKey: EnvironmentKey {
    static let defaultValue: CanvasToggles? = nil
}

/// M225 (WIKI.md §34.3-7): 「ページ内を検索」 on the body on screen — the words marked wherever the reader draws them as
/// text, and the top-level block of the current match (its line) tinted; each top-level block carries
/// `CanvasBodyView.findAnchor(line)` while it is on, for the reader to scroll to.
struct CanvasFind: Equatable {
    let query: String
    let current: Int?
}

private struct CanvasFindKey: EnvironmentKey {
    static let defaultValue: CanvasFind? = nil
}

private struct CanvasJumpKey: EnvironmentKey {
    static let defaultValue: ((Int) -> Void)? = nil
}

extension EnvironmentValues {
    /// M156: the open toggles of the body on screen (nil: each toggle keeps its own state).
    var canvasToggles: CanvasToggles? {
        get { self[CanvasTogglesKey.self] }
        set { self[CanvasTogglesKey.self] = newValue }
    }

    /// M156: scrolls the reading screen to a heading (its line), opening the toggles around it; nil where nothing scrolls
    /// (a `[[toc]]` block's entries are then plain text).
    var canvasJump: ((Int) -> Void)? {
        get { self[CanvasJumpKey.self] }
        set { self[CanvasJumpKey.self] = newValue }
    }

    /// M225: the reader's 「ページ内を検索」 (nil: off).
    var canvasFind: CanvasFind? {
        get { self[CanvasFindKey.self] }
        set { self[CanvasFindKey.self] = newValue }
    }
}

/// M225: a top-level block while 「ページ内を検索」 is on — its anchor, and a thin outline when the current match is in it
/// (over the block: a callout's own tint does not hide it).
private struct CanvasFindMark: ViewModifier {
    let line: Int
    let find: CanvasFind?

    func body(content: Content) -> some View {
        if let find {
            content
                .overlay {
                    if find.current == line {
                        RoundedRectangle(cornerRadius: 8).stroke(Color.accentColor.opacity(0.7), lineWidth: 1.5).padding(-5)
                            .allowsHitTesting(false)
                    }
                }
                .id(CanvasBodyView.findAnchor(line))
        } else {
            content
        }
    }
}

/// M45: a canvas rendered (CANVAS.md §4.2): the message renderer's blocks plus tasks with boxes that tick (§4.4
/// 「チェックの切り替え」), the canvas's images (the authenticated loader) and rules. Headings carry ids for the outline and,
/// for those who may edit, 「このセクションを編集」 (§5).
struct CanvasBodyView: View {
    let body_: String
    @Bindable var controller: AppController
    /// nil: the boxes only show (read only).
    var onToggleTask: ((Int, Bool) -> Void)?
    /// nil: no section editing.
    var onEditSection: ((Int) -> Void)?
    /// M73 (CANVAS.md §18.3): 「タスクにする」 on an open checklist item's long press (its line); nil: not offered.
    var onMakeTask: ((Int) -> Void)?
    /// M122: a page link tapped in this body (a wiki page pushes it on its own stack); nil: over everything.
    var onOpenPage: ((String) -> Void)?
    /// M122: a page's file link, shown. M223: as its file block opens it (PageFileTarget: a photo, a video, a document's
    /// pages, else the file in Quick Look).
    @State private var openedFile: PageFileTarget?
    /// M157 (WIKI.md §33): the page's font and small text (a canvas: the default).
    var look = CanvasLook()

    init(body: String, controller: AppController, onToggleTask: ((Int, Bool) -> Void)?, onEditSection: ((Int) -> Void)? = nil,
         onMakeTask: ((Int) -> Void)? = nil, onOpenPage: ((String) -> Void)? = nil, look: CanvasLook = CanvasLook()) {
        self.body_ = body
        self.controller = controller
        self.onToggleTask = onToggleTask
        self.onEditSection = onEditSection
        self.onMakeTask = onMakeTask
        self.onOpenPage = onOpenPage
        self.look = look
    }

    static func anchor(_ line: Int) -> String { "canvas-h-\(line)" }

    /// M225: a top-level block's anchor while 「ページ内を検索」 is on.
    static func findAnchor(_ line: Int) -> String { "canvas-find-\(line)" }

    /// M149: where the outline scrolls for a heading on `line` — the callout or toggle around it (a closed toggle does
    /// not draw it), else the heading itself.
    static func anchorLine(_ body: String, line: Int) -> Int {
        guard let entry = BodyTokenizer.parseLinedBlocks(body, canvas: true).last(where: { $0.line <= line }) else { return line }
        switch entry.block {
        case .callout, .toggle: return entry.line
        default: return line
        }
    }

    var body: some View {
        let entries = BodyTokenizer.parseLinedBlocks(body_, canvas: true).map { BodyLinedBlock(block: $0.block, line: $0.line) }
        CanvasBlocksView(entries: entries, controller: controller, onToggleTask: onToggleTask, onEditSection: onEditSection, onMakeTask: onMakeTask,
                         onOpenPage: onOpenPage, outline: entries.contains(where: Self.holdsToc) ? CanvasText.outline(body_) : [])
        .modifier(CanvasLookStyle(look: look))
        .environment(\.openURL, OpenURLAction { url in
            if url.scheme == CanvasLink.scheme, let id = url.host {
                controller.canvasLink = CanvasLinkTarget(id: id)
                return .handled
            }
            if url.scheme == Permalink.scheme, let id = url.host {
                Task { await controller.openPermalink(id) }
                return .handled
            }
            if url.scheme == EventLink.scheme, let id = url.host {
                Task { await controller.openEventLink(id) }
                return .handled
            }
            if url.scheme == PlaceLink.scheme, let key = url.host {  // MOBILE_UI.md §37: a place
                if let web = controller.openPlaceLink(key) { return .systemAction(web) }
                return .handled
            }
            // M122: a wiki page (`page:` or `/p/`): the screen that shows this body may open it itself (a page's own
            // links stay on its stack), else over everything.
            if url.scheme == PageLink.scheme, let id = url.host {
                if let onOpenPage { onOpenPage(id) } else { controller.pageLink = PageLinkTarget(id: id) }
                return .handled
            }
            if url.scheme == FileLink.scheme, let id = url.host {
                Task { if let target = await PageFileTarget.open(id, controller: controller) { openedFile = target } }
                return .handled
            }
            return .systemAction
        })
        .pageFileViewer($openedFile, controller: controller)
        // M122: the titles of the pages this body links to that are not known here yet.
        .task(id: body_) {
            guard body_.contains("](page:"), let wiki = controller.wiki else { return }
            await wiki.resolveLinks(in: body_)
        }
    }

    /// M156: whether a `[[toc]]` is among these blocks (inside callouts and toggles too).
    static func holdsToc(_ entry: BodyLinedBlock) -> Bool {
        switch entry.block {
        case .toc: return true
        case .callout(_, _, let inner), .toggle(_, _, let inner): return inner.contains(where: holdsToc)
        default: return false
        }
    }
}

/// M157 (WIKI.md §33): a page's look as its reader draws it — the font (default | serif | mono) and the small text.
/// The same for everyone (the page's setting); a canvas has the default.
struct CanvasLook: Equatable {
    var font: String = "default"
    var small = false

    /// The text's design: serif (New York, with Japanese in the system's Mincho) or monospaced. Code keeps its own.
    var design: Font.Design {
        switch font {
        case "serif": .serif
        case "mono": .monospaced
        default: .default
        }
    }

    /// The text size the small text draws with: two steps below the reader's own (the body 17 → 15 pt at the default
    /// size, about the desktop's 15 → 13.5 px), headings with it; never below the smallest.
    static func smaller(_ size: DynamicTypeSize) -> DynamicTypeSize {
        let all = DynamicTypeSize.allCases
        guard let index = all.firstIndex(of: size) else { return size }
        return all[max(all.startIndex, index - 2)]
    }
}

/// M157: the page's font and small text on what it wraps (the reader's body, the title).
struct CanvasLookStyle: ViewModifier {
    let look: CanvasLook
    @Environment(\.dynamicTypeSize) private var size

    func body(content: Content) -> some View {
        content
            .fontDesign(look.design)
            .environment(\.dynamicTypeSize, look.small ? CanvasLook.smaller(size) : size)
    }
}

/// The blocks of a body, or of a container's inside (M149): the same renderer all the way down, with the lines of the
/// whole body (a task in a callout ticks its own line). Inside a container a heading has no section editing (its
/// section would run past the container's close).
struct CanvasBlocksView: View {
    let entries: [BodyLinedBlock]
    @Bindable var controller: AppController
    var onToggleTask: ((Int, Bool) -> Void)?
    var onEditSection: ((Int) -> Void)?
    var onMakeTask: ((Int) -> Void)?
    var onOpenPage: ((String) -> Void)?
    /// M156: the whole body's headings, for a `[[toc]]` block (empty when the body has none).
    var outline: [CanvasText.OutlineEntry] = []
    /// M225: the blocks of a callout or a toggle (the anchors of 「ページ内を検索」 are the top-level blocks').
    var nested = false
    @Environment(\.canvasJump) private var jump
    @Environment(\.canvasFind) private var find
    /// M227 (WIKI.md §34.17): a page's comments, block by block (the long press, the 💬 beside a block); nil elsewhere.
    @Environment(\.canvasComments) private var comments

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            ForEach(Array(entries.enumerated()), id: \.offset) { _, entry in
                if comments != nil, case .paragraph(let rows) = entry.block, !CommentBlocks.paragraphRuns(rows, start: entry.line).isEmpty {
                    commentedParagraph(rows, line: entry.line)
                        .modifier(CanvasFindMark(line: entry.line, find: nested ? nil : find))
                } else {
                    block(entry.block, line: entry.line)
                        .modifier(CanvasCommentMark(line: entry.line, comments: comments))
                        .modifier(CanvasFindMark(line: entry.line, find: nested ? nil : find))
                }
            }
        }
    }

    /// M227: a paragraph of a page whose comments are on — drawn as MessageBodyView draws it (its runs between blank lines
    /// a gap apart, the gaps at its ends), each run with its own long press and 💬 (a run is a block to comment on).
    private func commentedParagraph(_ rows: [[BodyToken]], line: Int) -> some View {
        let layout = BodyTokenizer.paragraphLayout(rows)
        return VStack(alignment: .leading, spacing: MessageBodyView.paragraphGap) {
            ForEach(CommentBlocks.paragraphRuns(rows, start: line), id: \.start) { run in
                message([.paragraph(run.rows)])
                    .modifier(CanvasCommentMark(line: run.start, comments: comments))
            }
        }
        .padding(.top, layout.gapBefore ? MessageBodyView.paragraphGap - MessageBodyView.blockSpacing : 0)
        .padding(.bottom, layout.gapAfter ? MessageBodyView.paragraphGap - MessageBodyView.blockSpacing : 0)
    }

    private func inner(_ blocks: [BodyLinedBlock]) -> CanvasBlocksView {
        CanvasBlocksView(entries: blocks, controller: controller, onToggleTask: onToggleTask, onEditSection: nil, onMakeTask: onMakeTask,
                         onOpenPage: onOpenPage, outline: outline, nested: true)
    }

    /// M149: a callout's tint, faint enough for the text in light and dark mode (the system colours follow the
    /// appearance). M156: Notion's nine colours.
    static func tint(_ tone: CalloutTone) -> Color {
        switch tone {
        case .gray: Color.secondary.opacity(0.12)
        case .brown: Color.brown.opacity(0.16)
        case .orange: Color.orange.opacity(0.15)
        case .yellow: Color.yellow.opacity(0.18)
        case .green: Color.green.opacity(0.14)
        case .blue: Color.blue.opacity(0.12)
        case .purple: Color.purple.opacity(0.13)
        case .pink: Color.pink.opacity(0.13)
        case .red: Color.red.opacity(0.13)
        }
    }

    @ViewBuilder
    private func block(_ block: BodyBlock, line: Int) -> some View {
        switch block {
        case .callout(let icon, let tone, let blocks):
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                if let icon {
                    CustomEmoji.text(Emoji.replaceShortcodes(icon), custom: controller.store.customEmoji, images: controller.store.emojiImages,
                                     onNeed: { controller.loadEmojiImage($0) })
                        .font(.title3)
                        .fixedSize()
                        .accessibilityHidden(true)
                }
                inner(blocks).frame(maxWidth: .infinity, alignment: .leading)
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 10)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(Self.tint(tone), in: RoundedRectangle(cornerRadius: 10))
            .accessibilityElement(children: .contain)
            .accessibilityLabel(Text("コールアウト"))
            .id(CanvasBodyView.anchor(line))
        case .toggle(let title, let heading, let blocks):
            // M156: a toggle heading's title is drawn as a heading of its level.
            CanvasToggle(line: line, label: title.map(BodyTokenizer.inlineText).joined(), heading: heading != nil,
                         title: { message([heading.map { .heading($0, title) } ?? .paragraph([title])]) },
                         content: { inner(blocks) })
                .padding(.top, heading != nil ? 6 : 0)
                .id(CanvasBodyView.anchor(line))
        case .embed(_, let pageId, let viewId, _):
            // The label is never shown (§22.5): the title is the database's own, or nothing I may not read.
            CanvasEmbedView(pageId: pageId, viewId: viewId, controller: controller, onOpenPage: onOpenPage)
        case .task(let items):
            VStack(alignment: .leading, spacing: 2) {
                ForEach(items, id: \.line) { item in taskRow(item) }
            }
        case .image(let alt, let attachmentId, _, let width, let align):
            CanvasImageView(attachmentId: attachmentId, alt: alt, width: width, align: align ?? .left, controller: controller)
        case .rule:
            Divider().padding(.vertical, 6)
        case .bookmark(let url, _, let embed):
            if let provider = embed.flatMap(EmbedProviders.provider) {
                // M223: an allowed provider's player — on the phone a card that opens it in the in-app browser.
                CanvasEmbedCard(url: url, provider: provider, controller: controller)
            } else {
                CanvasBookmarkView(url: url, controller: controller) { message([.paragraph([[.link(url)]])]) }
            }
        case .file(let name, let attachmentId, _):
            // M223: a file of the page, drawn by its type.
            CanvasFileView(name: name, attachmentId: attachmentId, controller: controller)
                .id(attachmentId)
        case .toc:
            CanvasTocView(outline: outline, jump: jump)
        case .codeBlock(let code, let lang):
            CanvasCodeBlock(code: code, lang: lang, controller: controller)
        case .heading:
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                message([block])
                if let onEditSection {
                    Button { onEditSection(line) } label: {
                        Image(systemName: "square.and.pencil").font(.subheadline).foregroundStyle(.secondary)
                            .frame(width: 32, height: 32).contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("このセクションを編集")
                }
            }
            .padding(.top, 6)
            .id(CanvasBodyView.anchor(line))
        default:
            message([block])
        }
    }

    private func taskRow(_ item: BodyTaskItem) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 6) {
            Button { onToggleTask?(item.line, !item.done) } label: {
                Image(systemName: item.done ? "checkmark.square.fill" : "square")
                    .font(.title3)
                    .foregroundStyle(item.done ? Color.accentColor : Color.secondary)
                    .frame(minWidth: 32, minHeight: 32)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .disabled(onToggleTask == nil)
            .accessibilityLabel(item.done ? "完了を取り消す" : "完了にする")
            .accessibilityValue(item.done ? "完了" : "未完了")
            message([.paragraph([item.tokens])])
                .strikethrough(item.done)
                .foregroundStyle(item.done ? .secondary : .primary)
        }
        .padding(.leading, CGFloat(item.level) * 24)
        .modifier(MakeTaskMenu(action: item.done ? nil : onMakeTask.map { make in { make(item.line) } }))
    }

    private func message(_ blocks: [BodyBlock]) -> some View {
        let store = controller.store
        let wiki = controller.wiki
        return MessageBodyView(text: "", users: store.users, groups: store.groups, internalBase: controller.api?.baseUrl,
                               customEmoji: store.customEmoji, emojiImages: store.emojiImages,
                               onNeedEmojiImage: { controller.loadEmojiImage($0) }, preparsed: blocks,
                               pageLabel: { id in wiki?.linkState(id) }, placeLinks: true, find: find?.query)
    }
}

/// M156: a code block of a canvas or page in the reader — the language over it (when written) and 「コピー」, the code
/// as the message renderer draws it.
private struct CanvasCodeBlock: View {
    let code: String
    let lang: String?
    @Bindable var controller: AppController

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 8) {
                if let lang { Text(verbatim: lang).font(.caption2.monospaced()).foregroundStyle(.secondary) }
                Spacer(minLength: 0)
                Button { controller.copyToClipboard(code) } label: {
                    Label("コピー", systemImage: "doc.on.doc").font(.caption)
                }
                .buttonStyle(.borderless)
                .accessibilityLabel(Text("コードをコピー"))
            }
            Text(MessageBodyView.untabbed(code)).font(MessageBodyView.codeBlockFont)
                .lineSpacing(3)
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 8)
        .background(MessageBodyView.codeBackground, in: RoundedRectangle(cornerRadius: 8))
        .overlay(RoundedRectangle(cornerRadius: 8).stroke(Color.secondary.opacity(0.2), lineWidth: 0.5))
    }
}

/// M156: `[[toc]]` — the page's headings (the reader's outline), indented by level; a tap scrolls to the heading,
/// opening the toggles around it. Without headings, a line that says how to get one.
struct CanvasTocView: View {
    let outline: [CanvasText.OutlineEntry]
    let jump: ((Int) -> Void)?

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if outline.isEmpty {
                Text("見出しを足すと、ここに目次が出ます").font(.subheadline).foregroundStyle(.secondary)
                    .padding(.vertical, 4)
            }
            let top = outline.map(\.level).min() ?? 1
            ForEach(outline) { entry in
                Group {
                    if let jump {
                        Button { jump(entry.line) } label: { row(entry) }
                            .buttonStyle(.plain)
                    } else {
                        row(entry)
                    }
                }
                .padding(.leading, CGFloat(entry.level - top) * 16)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .contain)
        .accessibilityLabel(Text("目次"))
    }

    private func row(_ entry: CanvasText.OutlineEntry) -> some View {
        Text(verbatim: entry.text.isEmpty ? " " : entry.text)
            .font(.subheadline)
            .foregroundStyle(.secondary)
            .underline(color: Color.secondary.opacity(0.35))
            .multilineTextAlignment(.leading)
            .frame(maxWidth: .infinity, minHeight: 32, alignment: .leading)
            .contentShape(Rectangle())
    }
}

/// M156: a bookmark (a URL alone in its paragraph): a link to another site is its Open Graph card (the timeline's
/// LinkPreviewCard, asked for once it shows), the link itself while there is none; a message of this server is its card
/// (M185); another link of this server (a page, a canvas, an event, a file…) is drawn as in the text (`plain`).
struct CanvasBookmarkView<Plain: View>: View {
    let url: String
    @Bindable var controller: AppController
    @ViewBuilder let plain: () -> Plain

    var body: some View {
        let base = controller.api?.baseUrl
        if let id = Permalink.messageId(base: base, url: url) {
            MessageLinkCard(controller: controller, messageId: id)
                .frame(maxWidth: MessageLinkCard.maxWidth, alignment: .leading)
                .onAppear { controller.requestMessagePreview(id) }
        } else if Self.isOwn(url, base: base) || LinkPreviewCard.destination(url) == nil {
            plain()
        } else {
            Group {
                switch controller.linkPreviewSlot(url) {
                case .card(let preview): LinkPreviewCard(preview: preview, url: url)
                case .placeholder: LinkPreviewCard(preview: nil, url: url)
                case .none: plain()
                }
            }
            .frame(maxWidth: MessageLinkCard.maxWidth, alignment: .leading)
            .task(id: url) { await controller.loadLinkPreview(url) }
        }
    }

    /// A link to one of this server's own things: drawn as the text draws it (its chip), never sent for a preview.
    static func isOwn(_ url: String, base: URL?) -> Bool {
        PageLink.pageId(base: base, url: url) != nil || CanvasLink.canvasId(base: base, url: url) != nil
            || EventLink.eventId(base: base, url: url) != nil || DriveLink.itemId(base: base, url: url) != nil
            || EquipmentLink.itemId(base: base, url: url) != nil || PlaceLink.key(base: base, url: url) != nil
    }
}

/// M73: the long press of an open checklist item offers 「タスクにする」; nothing is attached without one (a done item,
/// a read-only body), so the row scrolls and ticks as before.
private struct MakeTaskMenu: ViewModifier {
    let action: (() -> Void)?

    func body(content: Content) -> some View {
        if let action {
            content
                .contentShape(.contextMenuPreview, Rectangle())
                .contextMenu { Button("タスクにする", systemImage: "checklist", action: action) }
        } else {
            content
        }
    }
}

/// M149: a toggle — a chevron and its title, closed at first; a tap opens and closes it. The state is this screen's
/// (never written into the body) and may reset when the screen is built again. M156: kept in the screen's
/// CanvasToggles when it has one (the outline and `[[toc]]` open it); a toggle heading is a heading for VoiceOver.
private struct CanvasToggle<Title: View, Content: View>: View {
    /// The opener's line (the key of its state).
    let line: Int
    /// What VoiceOver reads for the title.
    let label: String
    var heading = false
    @ViewBuilder let title: () -> Title
    @ViewBuilder let content: () -> Content
    @State private var ownOpen = false
    @Environment(\.canvasToggles) private var toggles

    private var open: Bool { toggles.map { $0.open.contains(line) } ?? ownOpen }

    private func flip() {
        if let toggles {
            if toggles.open.contains(line) { toggles.open.remove(line) } else { toggles.open.insert(line) }
        } else {
            ownOpen.toggle()
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Button {
                withAnimation(.snappy(duration: 0.2)) { flip() }
            } label: {
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    Image(systemName: "chevron.right")
                        .font(.footnote.weight(.semibold))
                        .foregroundStyle(.secondary)
                        .rotationEffect(.degrees(open ? 90 : 0))
                        .frame(width: 20)
                    title()
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityLabel(label.trimmingCharacters(in: .whitespaces).isEmpty ? tr("トグル") : label)
            .accessibilityValue(open ? tr("展開中") : tr("折りたたみ中"))
            .accessibilityAddTraits(heading ? .isHeader : [])
            if open {
                content().padding(.leading, 26)
            }
        }
    }
}

/// M149 (WIKI.md §22.5 / §26): a database embedded in a body — on the phone its title, the view's name and its first rows
/// as small cards, and 「開く」 (its page; a row opens the row's page). The label written in the body is never shown: a
/// database I may not read (a 4xx other than 401 / 429, or a page the tree says I cannot see) is 「アクセスできないページ」
/// with no name at all; a network failure keeps what was shown, else 「データベースを読み込めませんでした」 and 「開く」.
struct CanvasEmbedView: View {
    let pageId: String
    let viewId: String?
    @Bindable var controller: AppController
    var onOpenPage: ((String) -> Void)?
    @State private var phase: Phase

    static let rowLimit = 5
    /// The loading placeholder is about this high, so the body moves little when the rows come.
    static let minHeight: CGFloat = 132

    init(pageId: String, viewId: String?, controller: AppController, onOpenPage: ((String) -> Void)? = nil, phase: Phase = .loading) {
        self.pageId = pageId
        self.viewId = viewId
        self.controller = controller
        self.onOpenPage = onOpenPage
        _phase = State(initialValue: phase)
    }

    struct RowLine: Equatable, Identifiable {
        let id: String
        let title: String
        let detail: String?
    }

    enum Phase: Equatable {
        case loading
        case shown(viewName: String, rows: [RowLine])
        case unreadable
        case offline
    }

    /// The phase after a failed load: refused for good is unreadable, anything else keeps the rows shown (or is offline).
    static func failed(_ error: Error, was phase: Phase) -> Phase {
        if let api = error as? ApiError, api.isRefused { return .unreadable }
        if case .shown = phase { return phase }
        return .offline
    }

    var body: some View {
        Group {
            if case .unreadable? = controller.wiki?.linkState(pageId) {
                hidden
            } else {
                switch phase {
                case .loading:
                    RoundedRectangle(cornerRadius: 10).fill(Color.secondary.opacity(0.08))
                        .overlay(ProgressView())
                        .frame(maxWidth: .infinity, minHeight: Self.minHeight)
                        .accessibilityLabel(Text("読み込み中"))
                case .shown(let viewName, let rows):
                    card(viewName: viewName, rows: rows)
                case .unreadable:
                    hidden
                case .offline:
                    header(viewName: nil, note: tr("データベースを読み込めませんでした"))
                        .padding(10)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(Color.secondary.opacity(0.35), lineWidth: 1))
                }
            }
        }
        .task(id: pageId + "#" + (viewId ?? "")) { await load() }
    }

    /// 「アクセスできないページ」 and nothing else (not the label, not a name).
    private var hidden: some View {
        Label("アクセスできないページ", systemImage: "lock")
            .font(.subheadline).foregroundStyle(.secondary)
            .padding(.horizontal, 12).padding(.vertical, 12)
            .frame(maxWidth: .infinity, alignment: .leading)
            .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(Color.secondary.opacity(0.35), lineWidth: 1))
    }

    /// The database's own title with its emoji, when the tree knows it (never the body's label).
    private var title: String? {
        guard case .page(let title, let icon)? = controller.wiki?.linkState(pageId) else { return nil }
        let mark = icon.flatMap { $0.isEmpty || $0.hasPrefix(":") ? nil : $0 }
        return (mark.map { $0 + " " } ?? "") + title
    }

    private func open(_ id: String) {
        if let onOpenPage { onOpenPage(id) } else { controller.pageLink = PageLinkTarget(id: id) }
    }

    private func header(viewName: String?, note: String? = nil) -> some View {
        HStack(alignment: .center, spacing: 8) {
            Image(systemName: "tablecells").foregroundStyle(.secondary).accessibilityLabel(Text("データベース"))
            VStack(alignment: .leading, spacing: 1) {
                if let title { Text(verbatim: title).font(.subheadline.bold()).lineLimit(1).accessibilityAddTraits(.isHeader) }
                if let viewName, !viewName.isEmpty { Text(verbatim: viewName).font(.caption).foregroundStyle(.secondary).lineLimit(1) }
                if let note { Text(verbatim: note).font(.caption).foregroundStyle(.secondary) }
            }
            Spacer(minLength: 8)
            Button("開く") { open(pageId) }
                .buttonStyle(.bordered)
                .controlSize(.small)
        }
    }

    private func card(viewName: String, rows: [RowLine]) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            header(viewName: viewName)
            if rows.isEmpty {
                Text("行がありません").font(.footnote).foregroundStyle(.secondary).padding(.vertical, 4)
            }
            ForEach(rows) { row in
                Button { open(row.id) } label: {
                    HStack(spacing: 8) {
                        Text(verbatim: row.title).font(.subheadline.weight(.medium)).lineLimit(1)
                            .frame(maxWidth: .infinity, alignment: .leading)
                        if let detail = row.detail {
                            Text(verbatim: detail).font(.caption).foregroundStyle(.secondary).lineLimit(1).frame(maxWidth: 140, alignment: .trailing)
                        }
                    }
                    .padding(.horizontal, 10).padding(.vertical, 8)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(Color.secondary.opacity(0.10), in: RoundedRectangle(cornerRadius: 6))
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
            }
        }
        .padding(10)
        .frame(maxWidth: .infinity, alignment: .topLeading)
        .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(Color.secondary.opacity(0.35), lineWidth: 1))
        .accessibilityElement(children: .contain)
    }

    private func names(_ id: String) -> String {
        let store = controller.store
        return store.users[id]?.displayName ?? (store.me?.id == id ? store.me?.displayName : nil) ?? tr("メンバー")
    }

    /// The tree's title, the schema (for the view and its card property), then the view's first rows.
    private func load() async {
        await controller.wiki?.resolve([pageId])
        guard let api = controller.api else {
            if phase == .loading { phase = .offline }
            return
        }
        do {
            phase = try await Self.fetch(api: api, pageId: pageId, viewId: viewId, names: names, locale: UILanguage.shared.locale)
        } catch is CancellationError {
            return
        } catch {
            phase = Self.failed(error, was: phase)
        }
    }

    /// The embed's view and its first rows. M225 (WIKI.md §34.12.4): the database is read with `?view=` when the embed
    /// names one, so a page-only view (M222: a linked view with its own filter and sort, never in the database's own
    /// `views`) is there to show and to query; a view not there (deleted) falls back to the first one.
    @MainActor
    static func fetch(api: WikiDbApi, pageId: String, viewId: String?, names: WikiDb.Names, locale: Locale) async throws -> Phase {
        let database = try await api.wikiDatabase(id: pageId, view: viewId)
        let view = database.view(viewId) ?? database.views.first
        let out = try await api.queryRows(databaseId: pageId, DbQuery(viewId: view?.id, limit: rowLimit))
        let properties = WikiDb.cardProperties(database, view: view)
        let refs = Dictionary(out.refs.map { ($0.id, $0) }, uniquingKeysWith: { _, b in b })
        let rows = out.rows.prefix(rowLimit).map { row in
            let icon = row.icon.flatMap { $0.isEmpty || $0.hasPrefix(":") ? nil : $0 }
            let detail = WikiDb.card(row, properties: properties, refs: refs, names: names, locale: locale).first?.text
            return RowLine(id: row.id, title: (icon.map { $0 + " " } ?? "") + row.displayTitle, detail: detail)
        }
        return .shown(viewName: view?.displayName ?? "", rows: rows)
    }
}

/// An image of the canvas (`![alt](attachment:<uuid>)`): its thumbnail, else the file itself (images only, §4.10), with
/// authentication; 「表示できない画像」 when neither loads (another canvas's file, or one I may not see). M156: `width`
/// (10–100 % of the text column, as the image line's `#w=`) and `align`; the alt text is its caption under it.
struct CanvasImageView: View {
    let attachmentId: String
    let alt: String
    var width: Int? = nil
    var align: BodyImageAlign = .left
    @Bindable var controller: AppController
    @State private var loader = AttachmentImageLoader()
    @State private var attempt = 0

    var body: some View {
        let caption = alt.trimmingCharacters(in: .whitespaces)
        CanvasFigureLayout(fraction: width.map { CGFloat($0) / 100 }, align: align) {
            picture
            if !caption.isEmpty && !loader.failed { // 「表示できない画像：…」 says the alt already
                Text(verbatim: caption)
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                    .multilineTextAlignment(align == .center ? .center : align == .right ? .trailing : .leading)
                    .frame(maxWidth: .infinity, alignment: align == .center ? .center : align == .right ? .trailing : .leading)
                    .accessibilityHidden(true) // the image's label says it
            }
        }
    }

    @ViewBuilder
    private var picture: some View {
        Group {
            if let image = loader.image, image.size.width > 0, image.size.height > 0 {
                FittedPicture(aspect: image.size.width / image.size.height, maxHeight: width == nil ? 320 : nil) {
                    Image(uiImage: image).resizable()
                }
                .clipShape(RoundedRectangle(cornerRadius: 10))
                    .accessibilityLabel(alt.isEmpty ? tr("画像") : alt)
            } else if loader.failed {
                Button { attempt += 1 } label: {
                    Label(alt.isEmpty ? "表示できない画像" : "表示できない画像：\(alt)", systemImage: "photo")
                        .font(.footnote).foregroundStyle(.secondary)
                        .padding(.horizontal, 12).padding(.vertical, 8)
                        .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(style: StrokeStyle(lineWidth: 1, dash: [4])).foregroundStyle(.secondary))
                }
                .buttonStyle(.plain)
            } else {
                ZStack {
                    Color.secondary.opacity(0.12)
                    ProgressView()
                }
                .frame(width: width == nil ? 200 : nil, height: 140)
                .clipShape(RoundedRectangle(cornerRadius: 10))
            }
        }
        .task(id: "\(attachmentId):\(attempt)") {
            await loader.load {
                guard let api = controller.api else { throw URLError(.notConnectedToInternet) }
                do {
                    return try await api.fetchData("/api/v1/attachments/\(attachmentId)/thumbnail", maxBytes: ApiClient.maxImageBytes)
                } catch ApiError.api(_, let code, _) where code == "thumbnail_not_found" {
                    // A small image the server made no thumbnail of: the file itself (an image is checked by UIImage).
                    return try await api.fetchData("/api/v1/attachments/\(attachmentId)/content?inline=1", maxBytes: ApiClient.maxImageBytes)
                }
            }
        }
    }
}

/// M156: a picture as wide as it is offered (narrower when `maxHeight` would be passed), its height from its aspect
/// (width / height) — not left to `scaledToFit` under a height it is not offered.
struct FittedPicture: Layout {
    let aspect: CGFloat
    var maxHeight: CGFloat?

    func size(width: CGFloat?) -> CGSize {
        var w = width.flatMap { $0.isFinite ? $0 : nil } ?? 320
        if let maxHeight, w / aspect > maxHeight { w = maxHeight * aspect }
        return CGSize(width: w, height: w / aspect)
    }

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize { size(width: proposal.width) }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        for subview in subviews { subview.place(at: bounds.origin, proposal: ProposedViewSize(bounds.size)) }
    }
}

/// M156: an image and its caption in the text column — the image `fraction` of the column wide (nil: as wide as it
/// fits, as before), placed left, in the centre or right; the caption under it, wrapping at the image's width (at
/// least `minCaption`, so a small image's caption is still readable).
struct CanvasFigureLayout: Layout {
    let fraction: CGFloat?
    let align: BodyImageAlign
    static let spacing: CGFloat = 4
    static let minCaption: CGFloat = 160

    /// What the picture and the caption take in a column `width` wide.
    private func sizes(_ subviews: Subviews, width: CGFloat?) -> (picture: CGSize, caption: CGSize?) {
        guard let picture = subviews.first else { return (.zero, nil) }
        let offered = fraction.flatMap { f in width.map { $0 * f } } ?? width
        let size = picture.sizeThatFits(ProposedViewSize(width: offered, height: nil))
        guard subviews.count > 1 else { return (size, nil) }
        let captionWidth = width.map { min($0, max(size.width, Self.minCaption)) } ?? max(size.width, Self.minCaption)
        return (size, subviews[1].sizeThatFits(ProposedViewSize(width: captionWidth, height: nil)))
    }

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let width = proposal.width.flatMap { $0.isFinite ? $0 : nil }
        let (picture, caption) = sizes(subviews, width: width)
        let height = picture.height + (caption.map { Self.spacing + $0.height } ?? 0)
        return CGSize(width: width ?? max(picture.width, caption?.width ?? 0), height: height)
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        let (picture, caption) = sizes(subviews, width: bounds.width)
        func x(_ width: CGFloat) -> CGFloat {
            switch align {
            case .left: bounds.minX
            case .center: bounds.minX + (bounds.width - width) / 2
            case .right: bounds.maxX - width
            }
        }
        subviews.first?.place(at: CGPoint(x: x(picture.width), y: bounds.minY), proposal: ProposedViewSize(picture))
        if let caption, subviews.count > 1 {
            subviews[1].place(at: CGPoint(x: x(caption.width), y: bounds.minY + picture.height + Self.spacing), proposal: ProposedViewSize(caption))
        }
    }
}
