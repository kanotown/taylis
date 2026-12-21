import SwiftUI

// M227 (docs/WIKI.md §34.11, §34.17): a Docs page's comments on the phone — 💬 in the page's bar (the open threads'
// number, a dot while a comment is unread) opens a sheet with the open and the resolved threads, replies, 解決 / 再開,
// the author's 編集 / 削除 and a comment on the whole page. A new thread starts on a block: a long press in the reader
// (「このブロックにコメント」), or the 見たまま editor's row (the caret's block). Each block with open threads has a small
// 💬 beside it that opens them. The words and rules are the desktop's (ui/PageComments.tsx).

/// What I may do with a page's threads (the server decides; this only hides what it would refuse).
struct CommentRights: Equatable {
    var me: String?
    /// Edit access to the page: resolves and reopens any thread.
    var edit: Bool
    /// Full access: deletes anyone's comment.
    var manage: Bool

    static func of(level: WikiLevel?, me: String?) -> CommentRights {
        CommentRights(me: me, edit: (level ?? .view) >= .edit, manage: level == .full)
    }
}

/// The pure rules of the comments' screens (the desktop's PageComments.tsx).
enum CommentRules {
    /// 解決 / 再開: edit access, or whoever started the thread.
    static func canResolve(_ thread: CommentThread, rights: CommentRights) -> Bool {
        rights.edit || (rights.me != nil && thread.starterId == rights.me)
    }

    /// 編集: the author only.
    static func canEdit(_ comment: WikiComment, rights: CommentRights) -> Bool {
        !comment.deleted && rights.me != nil && comment.authorId == rights.me
    }

    /// 削除: the author, or full access.
    static func canDelete(_ comment: WikiComment, rights: CommentRights) -> Bool {
        !comment.deleted && (canEdit(comment, rights: rights) || rights.manage)
    }

    /// The card's dot: someone else's comment after my read position as it was when the comments opened (`seenFrom`;
    /// nil: never read). Kept while the sheet is open, as the read position moves at once.
    static func unread(_ thread: CommentThread, me: String?, seenFrom: String?) -> Bool {
        let seen = seenFrom.flatMap(parseIsoDate)
        return thread.comments.contains { comment in
            guard !comment.deleted, comment.authorId != me else { return false }
            guard let seen else { return true }
            return (parseIsoDate(comment.createdAt) ?? .distantPast) > seen
        }
    }

    /// 💬's words for VoiceOver: 「コメント（未解決 3 件）」, and whether some are unread.
    static func buttonLabel(open: Int, unread: Bool) -> String {
        let label = tr("コメント（未解決 \(open) 件）")
        return unread ? label + " · " + tr("未読のコメントがあります") : label
    }

    /// A comment as sent: mentions typed as @name stored as `<@id>`, smart punctuation out of code.
    @MainActor static func encode(_ text: String, store: Store) -> String {
        Mentions.encode(BodyTokenizer.straightenCode(text.trimmingCharacters(in: .whitespacesAndNewlines)), users: store.users.values,
                        groups: Array(store.groups.values))
    }
}

// MARK: the reader's marks and long press

/// M227: what the reader of a page does about comments, block by block (nil: nothing — a canvas, an editor).
struct CanvasComments {
    /// The open threads by the first line of the block that shows their 💬 (CommentBlocks.marks).
    var marks: [Int: [String]] = [:]
    /// 「このブロックにコメント」 on a block (its first line); nil: not offered.
    var comment: ((Int) -> Void)?
    /// A block's 💬 tapped: its first thread.
    var open: (String) -> Void
}

private struct CanvasCommentsKey: EnvironmentKey {
    static let defaultValue: CanvasComments? = nil
}

extension EnvironmentValues {
    var canvasComments: CanvasComments? {
        get { self[CanvasCommentsKey.self] }
        set { self[CanvasCommentsKey.self] = newValue }
    }
}

extension CanvasBodyView {
    /// M227: a block's 💬 (what the comments sheet scrolls the reader back to).
    static func commentAnchor(_ line: Int) -> String { "canvas-comment-\(line)" }
}

/// M227: a block of a page's reader — the long press offers 「このブロックにコメント」 and, with open threads on it, a small
/// 💬 beside it opens them.
struct CanvasCommentMark: ViewModifier {
    let line: Int
    let comments: CanvasComments?

    func body(content: Content) -> some View {
        if let comments {
            let threads = comments.marks[line] ?? []
            content
                .frame(maxWidth: .infinity, alignment: .leading)
                .overlay(alignment: .topTrailing) {
                    if let first = threads.first {
                        Button { comments.open(first) } label: {
                            HStack(spacing: 1) {
                                Image(systemName: "bubble.left.fill").font(.system(size: 11))
                                if threads.count > 1 { Text(verbatim: "\(threads.count)").font(.system(size: 9, weight: .bold)).monospacedDigit() }
                            }
                            .foregroundStyle(Color.accentColor)
                            .frame(minWidth: 26, minHeight: 26)
                            .contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)
                        .offset(x: 19, y: -4)
                        .accessibilityLabel(threads.count > 1 ? tr("コメント \(threads.count) 件") : tr("コメント"))
                        .accessibilityIdentifier("wiki-comment-mark")
                        .id(CanvasBodyView.commentAnchor(line))
                    }
                }
                .modifier(CommentMenu(action: comments.comment.map { comment in { comment(line) } }))
        } else {
            content
        }
    }
}

/// The long press's 「このブロックにコメント」 (and VoiceOver's action of the same name).
private struct CommentMenu: ViewModifier {
    let action: (() -> Void)?

    func body(content: Content) -> some View {
        if let action {
            content
                .contentShape(.contextMenuPreview, RoundedRectangle(cornerRadius: 8))
                .contextMenu { Button("このブロックにコメント", systemImage: "text.bubble", action: action) }
                .accessibilityAction(named: Text("このブロックにコメント"), action)
        } else {
            content
        }
    }
}

// MARK: the bar's 💬

/// 💬 in the page's bar: the open threads' number, a dot while some comment is unread.
struct PageCommentsButton: View {
    let open: Int
    let unread: Bool
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            HStack(spacing: 2) {
                Image(systemName: "bubble.left")
                if open > 0 { Text(verbatim: "\(open)").font(.subheadline.monospacedDigit()) }
            }
            .overlay(alignment: .topTrailing) {
                if unread {
                    Circle().fill(Color.accentColor).frame(width: 7, height: 7).offset(x: 4, y: -2)
                }
            }
        }
        .accessibilityLabel(CommentRules.buttonLabel(open: open, unread: unread))
        .accessibilityIdentifier("wiki-comments-button")
    }
}

// MARK: the sheet

/// A new thread on a block, waiting to be written (its lines and words, on the version they are of).
struct CommentDraft: Identifiable, Equatable {
    let id = UUID()
    let anchor: CommentAnchorIn
}

struct PageCommentsSheet: View {
    @Bindable var controller: AppController
    let hub: WikiCommentsHub
    let pageId: String
    let rights: CommentRights
    @Binding var draft: CommentDraft?
    /// The thread asked for (a 💬, a push, an activity row): its tab, in view and outlined.
    var focus: String?
    /// 「本文の位置へ」: the reader shows the thread's block (nil while editing: no marks there).
    var onJump: ((CommentThread) -> Void)?
    /// A page link in a comment.
    var onOpenPage: ((String) -> Void)?

    private enum Tab: Hashable { case open, resolved }
    @State private var tab: Tab = .open
    @State private var seenFrom: String?
    @State private var seenTaken = false
    @State private var active: String?
    @State private var deleting: WikiComment?
    @Environment(\.dismiss) private var dismiss

    private var data: CommentsOut? { hub.comments(pageId) }

    var body: some View {
        NavigationStack {
            ScrollViewReader { proxy in
                ScrollView {
                    VStack(alignment: .leading, spacing: 12) {
                        Picker("コメント", selection: $tab) {
                            Text("未解決 \(data?.openCount ?? 0)").tag(Tab.open)
                            Text("解決済み \(data?.resolvedCount ?? 0)").tag(Tab.resolved)
                        }
                        .pickerStyle(.segmented)
                        .accessibilityIdentifier("wiki-comments-tabs")
                        if let draft { newThread(draft) }
                        content
                    }
                    .padding(16)
                }
                .scrollDismissesKeyboard(.interactively)
                .onChange(of: active, initial: true) { _, id in
                    guard let id else { return }
                    Task { @MainActor in
                        try? await Task.sleep(nanoseconds: 250_000_000)
                        withAnimation { proxy.scrollTo(id, anchor: .top) }
                    }
                }
            }
            .safeAreaInset(edge: .bottom, spacing: 0) {
                if tab == .open, draft == nil, data != nil {
                    VStack(spacing: 0) {
                        Divider()
                        CommentComposer(controller: controller, placeholder: tr("ページ全体にコメント…（@ でメンション）")) { body, clientId in
                            await send { try await hub.create(pageId: pageId, body: body, anchor: nil, clientId: clientId) }
                        }
                        .padding(.horizontal, 12)
                        .padding(.vertical, 8)
                        .accessibilityIdentifier("wiki-comments-page-composer")
                    }
                    .background(.bar)
                }
            }
            .navigationTitle("コメント")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("閉じる") { dismiss() } }
            }
            .overlay(alignment: .bottom) { ErrorToast(controller: controller) }
        }
        .task {
            if data == nil { await hub.load(pageId) }
        }
        .onAppear {
            active = focus
            if let focus, let thread = data?.threads.first(where: { $0.id == focus }) { tab = thread.resolved ? .resolved : .open }
            if draft != nil { tab = .open }
        }
        // What was unread as the comments opened stays marked while they are open; the read position moves at once
        // (opening them, and every new comment while they are open).
        .onChange(of: data, initial: true) { _, out in
            guard let out else { return }
            if !seenTaken {
                seenTaken = true
                seenFrom = out.readAt
                if let focus, let thread = out.threads.first(where: { $0.id == focus }) { tab = thread.resolved ? .resolved : .open }
            }
            if out.unreadCount > 0 { Task { await hub.markRead(pageId) } }
        }
        .onChange(of: draft) { _, next in if next != nil { tab = .open } }
        .onChange(of: focus) { _, next in
            guard let next else { return }
            active = next
            if let thread = data?.threads.first(where: { $0.id == next }) { tab = thread.resolved ? .resolved : .open }
        }
        .confirmationDialog("このコメントを削除しますか？", isPresented: Binding(get: { deleting != nil }, set: { if !$0 { deleting = nil } }),
                            titleVisibility: .visible, presenting: deleting) { comment in
            Button("削除", role: .destructive) {
                Task { _ = await send { try await hub.delete(pageId: pageId, commentId: comment.id) } }
            }
        }
        .environment(\.openURL, OpenURLAction { url in open(url) })
    }

    @ViewBuilder
    private var content: some View {
        if let data {
            let shown = tab == .open ? data.open : data.resolved
            if shown.isEmpty && draft == nil {
                VStack(spacing: 6) {
                    Text(tab == .open ? "未解決のコメントはありません" : "解決済みのコメントはありません")
                        .font(.subheadline).foregroundStyle(.secondary)
                    if tab == .open {
                        Text("ブロックを長押しして「このブロックにコメント」を選ぶと、そのブロックにコメントできます")
                            .font(.caption).foregroundStyle(.secondary).multilineTextAlignment(.center)
                    }
                }
                .frame(maxWidth: .infinity)
                .padding(.vertical, 28)
                .accessibilityIdentifier("wiki-comments-empty")
            }
            ForEach(shown) { thread in
                CommentThreadCard(controller: controller, hub: hub, pageId: pageId, thread: thread, rights: rights,
                                  unread: CommentRules.unread(thread, me: rights.me, seenFrom: seenFrom), active: active == thread.id,
                                  onJump: onJump.map { jump in { jump(thread) } }, onDelete: { deleting = $0 }, onSelect: { active = thread.id })
                    .id(thread.id)
            }
        } else if let failure = hub.failures[pageId] {
            VStack(spacing: 10) {
                Text(failure == .offline ? "オフラインのため、コメントを読めません" : "コメントを読めませんでした")
                    .font(.subheadline).foregroundStyle(.secondary)
                Button("再試行") { Task { await hub.load(pageId) } }
            }
            .frame(maxWidth: .infinity)
            .padding(.vertical, 28)
        } else {
            ProgressView().frame(maxWidth: .infinity).padding(.vertical, 28)
        }
    }

    /// The new thread on a block: its words and the box (the keyboard up).
    private func newThread(_ draft: CommentDraft) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            CommentQuote(quote: draft.anchor.quote.isEmpty ? tr("このブロック") : draft.anchor.quote, orphaned: false)
            CommentComposer(controller: controller, placeholder: tr("コメントを入力…（@ でメンション）"), autoFocus: true,
                            onCancel: { self.draft = nil }) { body, clientId in
                let ok = await send {
                    let thread = try await hub.create(pageId: pageId, body: body, anchor: draft.anchor, clientId: clientId)
                    active = thread.id
                }
                if ok { self.draft = nil }
                return ok
            }
        }
        .padding(12)
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(Color.accentColor.opacity(0.6), lineWidth: 1))
        .accessibilityIdentifier("wiki-comment-draft")
    }

    /// A write: true when the server took it, else its error shown.
    private func send(_ run: () async throws -> Void) async -> Bool {
        do {
            try await run()
            return true
        } catch {
            controller.error = controller.describe(error)
            return false
        }
    }

    /// A link in a comment: a page here, this server's other links as a message's, the rest by the system.
    private func open(_ url: URL) -> OpenURLAction.Result {
        if url.scheme == PageLink.scheme, let id = url.host {
            dismiss()
            if let onOpenPage { onOpenPage(id) } else { controller.pageLink = PageLinkTarget(id: id) }
            return .handled
        }
        if url.scheme == CanvasLink.scheme, let id = url.host {
            controller.canvasLink = CanvasLinkTarget(id: id)
            return .handled
        }
        if url.scheme == Permalink.scheme, let id = url.host {
            dismiss()
            Task { await controller.openPermalink(id) }
            return .handled
        }
        if url.scheme == EventLink.scheme, let id = url.host {
            Task { await controller.openEventLink(id) }
            return .handled
        }
        if url.scheme == PlaceLink.scheme, let key = url.host {  // MOBILE_UI.md §37: a place
            if let web = controller.openPlaceLink(key) { return .systemAction(web) }
            dismiss()
            return .handled
        }
        return TopicText.open(url, controller: controller)
    }
}

/// The words a thread is about (an even tint, not a bar), or 「元の文は変わりました」 with them struck through.
struct CommentQuote: View {
    let quote: String
    let orphaned: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            if orphaned { Text("元の文は変わりました").font(.caption2).foregroundStyle(.secondary) }
            Text(verbatim: quote)
                .font(.footnote)
                .strikethrough(orphaned, color: .secondary)
                .foregroundStyle(orphaned ? .secondary : .primary)
                .lineLimit(3)
                .multilineTextAlignment(.leading)
                .padding(.horizontal, 8)
                .padding(.vertical, 5)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(orphaned ? Color.secondary.opacity(0.10) : Color.yellow.opacity(0.20), in: RoundedRectangle(cornerRadius: 6))
        }
        .accessibilityElement(children: .combine)
    }
}

/// One thread: its quote (or 「ページ全体」), the unread dot, 解決 / 再開, its comments, and 返信 (or who resolved it).
struct CommentThreadCard: View {
    @Bindable var controller: AppController
    let hub: WikiCommentsHub
    let pageId: String
    let thread: CommentThread
    let rights: CommentRights
    let unread: Bool
    let active: Bool
    var onJump: (() -> Void)?
    let onDelete: (WikiComment) -> Void
    let onSelect: () -> Void
    @State private var replying = false
    @State private var editing: String?
    @State private var working = false

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .top, spacing: 8) {
                header.frame(maxWidth: .infinity, alignment: .leading)
                if unread {
                    Circle().fill(Color.accentColor).frame(width: 8, height: 8).padding(.top, 6)
                        .accessibilityLabel("未読のコメント")
                }
                if CommentRules.canResolve(thread, rights: rights) {
                    Button { Task { await resolve(!thread.resolved) } } label: {
                        if thread.resolved {
                            // 「再開」 is also the recorder's "Resume": the thread's has its own key ("Reopen").
                            Label(tr(LocalizedStringResource("comments.reopen", defaultValue: "再開")), systemImage: "arrow.uturn.backward")  // i18n-ignore: keyed (comments.reopen)
                                .font(.caption.weight(.medium))
                        } else {
                            Label("解決", systemImage: "checkmark").font(.caption.weight(.medium))
                        }
                    }
                    .buttonStyle(.bordered)
                    .controlSize(.mini)
                    .disabled(working)
                    .accessibilityIdentifier(thread.resolved ? "wiki-comment-reopen" : "wiki-comment-resolve")
                }
            }
            ForEach(thread.comments) { comment in row(comment) }
            footer
        }
        .padding(12)
        .background(Color(.secondarySystemGroupedBackground).opacity(0.001))
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(active ? Color.accentColor.opacity(0.7) : Color.secondary.opacity(0.25), lineWidth: active ? 1.5 : 0.5))
        .contentShape(RoundedRectangle(cornerRadius: 12))
        .onTapGesture { onSelect() }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("wiki-comment-thread")
    }

    @ViewBuilder
    private var header: some View {
        if let anchor = thread.anchor {
            if let onJump, thread.marked {
                Button(action: onJump) { CommentQuote(quote: anchor.quote, orphaned: false) }
                    .buttonStyle(.plain)
                    .accessibilityHint("本文の位置へ")
            } else {
                CommentQuote(quote: anchor.quote, orphaned: anchor.orphaned)
            }
        } else {
            Text("ページ全体").font(.caption.weight(.medium)).foregroundStyle(.secondary)
        }
    }

    @ViewBuilder
    private func row(_ comment: WikiComment) -> some View {
        if comment.deleted {
            Text("このコメントは削除されました").font(.footnote).italic().foregroundStyle(.secondary)
        } else {
            let store = controller.store
            let name = store.users[comment.authorId]?.displayName ?? (store.me?.id == comment.authorId ? store.me?.displayName : nil) ?? tr("メンバー")
            HStack(alignment: .top, spacing: 8) {
                AvatarView(id: comment.authorId, name: name, size: 24)
                VStack(alignment: .leading, spacing: 2) {
                    HStack(alignment: .firstTextBaseline, spacing: 6) {
                        Text(verbatim: name).font(.footnote.weight(.semibold)).lineLimit(1)
                        Text(verbatim: DMList.timeLabel(comment.createdAt) ?? "").font(.caption).foregroundStyle(.secondary)
                        if comment.editedAt != nil { Text("（編集済み）").font(.caption).foregroundStyle(.secondary) }
                        Spacer(minLength: 0)
                        if editing != comment.id, CommentRules.canDelete(comment, rights: rights) { menu(comment) }
                    }
                    if editing == comment.id {
                        CommentComposer(controller: controller, placeholder: tr("コメントを入力…（@ でメンション）"),
                                        initial: Mentions.decode(comment.body, users: store.users, groups: store.groups),
                                        submitLabel: tr("保存"), autoFocus: true, onCancel: { editing = nil }) { body, _ in
                            let ok = await run { try await hub.edit(pageId: pageId, commentId: comment.id, body: body) }
                            if ok { editing = nil }
                            return ok
                        }
                    } else {
                        MessageBodyView(text: comment.body, users: store.users, groups: store.groups, internalBase: controller.api?.baseUrl,
                                        customEmoji: store.customEmoji, emojiImages: store.emojiImages,
                                        onNeedEmojiImage: { controller.loadEmojiImage($0) },
                                        pageLabel: { [wiki = controller.wiki] id in wiki?.linkState(id) }, placeLinks: true)
                            .font(.subheadline)
                    }
                }
            }
            .accessibilityElement(children: .contain)
        }
    }

    private func menu(_ comment: WikiComment) -> some View {
        Menu {
            if CommentRules.canEdit(comment, rights: rights) {
                Button("編集", systemImage: "pencil") { editing = comment.id }
            }
            Button("削除", systemImage: "trash", role: .destructive) { onDelete(comment) }
        } label: {
            Image(systemName: "ellipsis").font(.footnote).foregroundStyle(.secondary).frame(width: 28, height: 22).contentShape(Rectangle())
        }
        .accessibilityLabel("コメントの操作")
    }

    @ViewBuilder
    private var footer: some View {
        if let resolvedAt = thread.resolvedAt {
            let who = thread.resolvedBy.flatMap { controller.store.users[$0]?.displayName } ?? tr("メンバー")
            Text("\(who) が解決 · \(DMList.timeLabel(resolvedAt) ?? "")").font(.caption).foregroundStyle(.secondary)
        } else if replying || active {
            CommentComposer(controller: controller, placeholder: tr("返信…"), autoFocus: replying,
                            onCancel: replying ? { replying = false } : nil) { body, clientId in
                let ok = await run { try await hub.reply(pageId: pageId, threadId: thread.id, body: body, clientId: clientId) }
                if ok { replying = false }
                return ok
            }
            .accessibilityIdentifier("wiki-comment-reply-box")
        } else {
            Button { replying = true } label: {
                Label("返信…", systemImage: "arrowshape.turn.up.left").font(.footnote)
            }
            .buttonStyle(.plain)
            .foregroundStyle(.secondary)
            .accessibilityIdentifier("wiki-comment-reply")
        }
    }

    private func resolve(_ resolved: Bool) async {
        working = true
        defer { working = false }
        _ = await run { try await hub.setResolved(pageId: pageId, threadId: thread.id, resolved) }
    }

    private func run(_ work: () async throws -> Void) async -> Bool {
        do {
            try await work()
            return true
        } catch {
            controller.error = controller.describe(error)
            return false
        }
    }
}

/// The box a comment is written in: `@` offers people and groups and `:` emoji (the composer's chips, no conversation:
/// everyone, me last), sent with its send button. The client id is kept until the server took the comment (a retry
/// is answered with the first one, never a second comment).
struct CommentComposer: View {
    @Bindable var controller: AppController
    let placeholder: String
    var initial = ""
    /// The send button's name for VoiceOver (nil: 「送信」).
    var submitLabel: String? = nil
    var autoFocus = false
    var onCancel: (() -> Void)?
    /// The comment as stored (mentions as `<@id>`) and its client id: true once the server took it.
    let onSend: (String, String) async -> Bool
    @State private var text = ""
    @State private var started = false
    @State private var sending = false
    @State private var clientId = UUID().uuidString.lowercased()
    @FocusState private var focused: Bool

    private var trimmed: String { text.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var ready: Bool { !trimmed.isEmpty && text.count <= 4000 && !sending }

    private var mentionCandidates: [Mentions.Candidate] {
        guard let query = Mentions.query(text) else { return [] }
        let store = controller.store
        return Mentions.candidates(query, users: store.users.values, groups: Array(store.groups.values),
                                   aiBotIds: controller.aiHub?.knownBotUserIds, context: Mentions.documentContext(store: store, channelId: nil))
    }

    private var emojiCandidates: [EmojiEntry] {
        mentionCandidates.isEmpty ? ComposerCompletions.emoji(text, controller: controller) : []
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            CompletionChips(emoji: emojiCandidates, mentions: mentionCandidates, controller: controller,
                            onEmoji: { entry in
                                EmojiUsage.note(entry.glyph)
                                text = Emoji.complete(text, glyph: entry.glyph)
                                focused = true
                            },
                            onMention: { candidate in
                                text = Mentions.complete(text, username: candidate.username)
                                focused = true
                            })
            HStack(alignment: .bottom, spacing: 8) {
                TextField(placeholder, text: $text, axis: .vertical)
                    .lineLimit(1...6)
                    .focused($focused)
                    .disabled(sending)
                    .padding(.horizontal, 10)
                    .padding(.vertical, 7)
                    .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 10))
                    .accessibilityIdentifier("wiki-comment-field")
                Button { Task { await submit() } } label: {
                    Image(systemName: "arrow.up.circle.fill").font(.title2)
                }
                .disabled(!ready)
                .accessibilityLabel(Text(verbatim: submitLabel ?? tr("送信")))
                .accessibilityIdentifier("wiki-comment-send")
            }
            // Under the box, so its placeholder keeps the row's width.
            if let onCancel {
                Button("キャンセル", action: onCancel).font(.footnote).disabled(sending)
                    .frame(maxWidth: .infinity, alignment: .trailing)
            }
        }
        .onAppear {
            guard !started else { return }
            started = true
            text = initial
            if autoFocus {
                Task { @MainActor in
                    try? await Task.sleep(nanoseconds: 350_000_000) // after the sheet or the card has come up
                    focused = true
                }
            }
        }
    }

    private func submit() async {
        guard ready else { return }
        sending = true
        let ok = await onSend(CommentRules.encode(text, store: controller.store), clientId)
        sending = false
        if ok {
            text = ""
            clientId = UUID().uuidString.lowercased()
        }
    }
}
