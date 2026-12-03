import SwiftUI

/// M225 (docs/WIKI.md §34.3-7, §34.6 U7): the phone's 「移動先…」, 「共有」 (who has access, read only), 「ゴミ箱に移す」,
/// the Docs trash and 「ページの情報」 — the desktop's dialogs (DocsDialogs.tsx, DocsPageInfo.tsx) as sheets. A move that
/// changes who can see the page is confirmed first (the server's dry run); changing the sharing stays the computer's.

/// A sheet of the page's ⋯ (or a tree row's long press).
enum WikiManageSheet: Identifiable {
    case moveTo(WikiPageItem)
    case share(WikiPageItem)
    case info(WikiPageItem, body: String)

    var id: String {
        switch self {
        case .moveTo(let item): "move:" + item.id
        case .share(let item): "share:" + item.id
        case .info(let item, _): "info:" + item.id
        }
    }
}

extension View {
    /// The sheets of ⋯ 「移動先…」 / 「共有」 / 「ページの情報」 and the confirmation of 「ゴミ箱に移す」; `onTrashed` after
    /// the page went (the page's own screen goes back).
    func wikiManage(controller: AppController, hub: WikiHub, sheet: Binding<WikiManageSheet?>, trashing: Binding<WikiPageItem?>,
                    onOpenPage: @escaping (String) -> Void = { _ in }, onTrashed: @escaping (WikiPageItem) -> Void = { _ in }) -> some View {
        modifier(WikiManageModifier(controller: controller, hub: hub, sheet: sheet, trashing: trashing, onOpenPage: onOpenPage, onTrashed: onTrashed))
    }
}

private struct WikiManageModifier: ViewModifier {
    @Bindable var controller: AppController
    let hub: WikiHub
    @Binding var sheet: WikiManageSheet?
    @Binding var trashing: WikiPageItem?
    let onOpenPage: (String) -> Void
    let onTrashed: (WikiPageItem) -> Void

    func body(content: Content) -> some View {
        content
            .sheet(item: $sheet) { sheet in
                switch sheet {
                case .moveTo(let item): WikiMoveToSheet(controller: controller, hub: hub, item: item)
                case .share(let item): WikiShareSheet(controller: controller, hub: hub, item: item)
                case .info(let item, let body): WikiPageInfoSheet(controller: controller, hub: hub, item: item, body: body, onOpenPage: onOpenPage)
                }
            }
            .confirmationDialog(trashing?.kind == "row" ? tr("行をゴミ箱に移しますか？") : tr("ゴミ箱に移しますか？"),
                                isPresented: Binding(get: { trashing != nil }, set: { if !$0 { trashing = nil } }), titleVisibility: .visible,
                                presenting: trashing) { item in
                Button("ゴミ箱に移す", role: .destructive) { Task { await trash(item) } }
                Button("キャンセル", role: .cancel) {}
            } message: { item in
                Text(item.kind == "row" ? tr("「\(item.displayTitle)」をゴミ箱に移します。30 日間は元に戻せます。")
                     : tr("「\(item.displayTitle)」と、その下のページがすべてゴミ箱に移ります。30 日間は元に戻せます。"))
            }
    }

    private func trash(_ item: WikiPageItem) async {
        do {
            try await hub.trash(item.id)
            controller.notice = item.kind == "row" ? tr("行をゴミ箱に入れました") : tr("「\(item.displayTitle)」をゴミ箱に移しました（下のページも一緒です）")
            onTrashed(item)
        } catch {
            controller.error = controller.describe(error)
        }
    }
}

// MARK: who (everyone, a group, a person)

/// The name and picture of a principal (the move's changes, the sharing's entries).
struct WikiPrincipalLabel: View {
    @Bindable var controller: AppController
    let principal: WikiPrincipal

    static func name(_ principal: WikiPrincipal, store: Store) -> String {
        switch principal.type {
        case "workspace": return tr("ワークスペースの全員")
        case "group": return principal.id.flatMap { store.groups[$0]?.name } ?? tr("グループ")
        default:
            guard let id = principal.id else { return tr("メンバー") }
            return store.users[id]?.displayName ?? (store.me?.id == id ? store.me?.displayName : nil) ?? tr("メンバー")
        }
    }

    static func isGuest(_ principal: WikiPrincipal, store: Store) -> Bool {
        principal.type == "user" && principal.id.flatMap { store.users[$0]?.role } == "guest"
    }

    var body: some View {
        let store = controller.store
        HStack(spacing: 8) {
            if principal.type == "user", let id = principal.id {
                AvatarView(id: id, name: Self.name(principal, store: store), size: 26)
            } else {
                Image(systemName: principal.type == "workspace" ? "person.2.fill" : "person.3.fill")
                    .font(.caption)
                    .foregroundStyle(Color.accentColor)
                    .frame(width: 26, height: 26)
                    .background(Color.accentColor.opacity(0.14), in: RoundedRectangle(cornerRadius: 6))
                    .accessibilityHidden(true)
            }
            Text(verbatim: Self.name(principal, store: store)).lineLimit(1)
            if Self.isGuest(principal, store: store) { CanvasBadge(text: tr("ゲスト"), tint: .orange) }
        }
    }
}

// MARK: 移動先…

/// What a pick asks for before moving: the server's dry run said someone's access changes.
private struct WikiMoveConfirmation: Hashable, Identifiable {
    let id = UUID()
    let target: WikiMoveTarget
    let destination: String
    let dry: WikiMoveOut

    static func == (a: Self, b: Self) -> Bool { a.id == b.id }
    func hash(into hasher: inout Hasher) { hasher.combine(id) }
}

/// 「移動先…」 (the desktop's MoveToDialog): a search over the pages this one may go under (pages I can edit, with the
/// titles above them) and 「最上位」. A pick asks the server first: a move that changes nobody's access goes at once, one
/// that does shows who gains and who loses it, and how to move (WIKI.md §4.5).
struct WikiMoveToSheet: View {
    @Bindable var controller: AppController
    let hub: WikiHub
    let item: WikiPageItem
    @Environment(\.dismiss) private var dismiss
    @State private var query = ""
    @State private var asking: String?
    @State private var failure: String?
    @State private var confirmation: WikiMoveConfirmation?

    private static let topKey = "top"

    var body: some View {
        let tree = hub.tree ?? WikiTree(pages: [], cursor: 0)
        let top = WikiManage.offersTopLevel(tree, pageId: item.id, isGuest: controller.isGuest, query: query)
        let choices = WikiManage.moveChoices(tree, pageId: item.id, query: query)
        NavigationStack {
            List {
                Section {
                    if let failure { Text(failure).font(.footnote).foregroundStyle(.red) }
                    if top {
                        choiceRow(key: Self.topKey, title: tr("最上位"), detail: tr("共有かプライベートかは、共有の設定で決まります")) {
                            Image(systemName: "arrow.up.to.line").foregroundStyle(.secondary)
                        } action: {
                            await pick(WikiManage.endOf(tree, pageId: item.id, parentId: nil), key: Self.topKey, destination: tr("最上位"))
                        }
                    }
                    ForEach(choices) { choice in
                        choiceRow(key: choice.page.id, title: choice.page.displayTitle,
                                  detail: choice.path.isEmpty ? nil : choice.path.joined(separator: " / ")) {
                            WikiIconView(icon: choice.page.icon, controller: controller, kind: choice.page.kind)
                        } action: {
                            await pick(WikiManage.endOf(tree, pageId: item.id, parentId: choice.page.id), key: choice.page.id,
                                       destination: choice.page.displayTitle)
                        }
                    }
                    if choices.isEmpty && !top {
                        Text("移動できるページが見つかりません").font(.subheadline).foregroundStyle(.secondary)
                    }
                } header: {
                    Text("「\(item.displayTitle)」の移動先")
                }
            }
            .searchable(text: $query, placement: .navigationBarDrawer(displayMode: .always), prompt: "移動先のページを検索")
            .navigationTitle("移動先")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("キャンセル") { dismiss() } } }
            .navigationDestination(item: $confirmation) { confirmation in
                WikiMoveConfirmView(controller: controller, hub: hub, item: item, target: confirmation.target,
                                    destination: confirmation.destination, dry: confirmation.dry) { dismiss() }
            }
        }
        .presentationDetents([.large])
        .presentationBackground(Color(.systemGroupedBackground))  // solid, not iOS 26's glass (MOBILE_POLISH.md C4)
    }

    private func choiceRow<Icon: View>(key: String, title: String, detail: String?, @ViewBuilder icon: () -> Icon,
                                       action: @escaping () async -> Void) -> some View {
        Button { Task { await action() } } label: {
            HStack(spacing: 10) {
                icon().frame(width: 22)
                VStack(alignment: .leading, spacing: 2) {
                    Text(verbatim: title).foregroundStyle(.primary).lineLimit(1)
                    if let detail { Text(verbatim: detail).font(.caption).foregroundStyle(.secondary).lineLimit(1) }
                }
                Spacer(minLength: 0)
                if asking == key { ProgressView() }
            }
            .frame(minHeight: 40)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .disabled(asking != nil)
    }

    /// The server's dry run first: nobody's access changes → moved now; else the confirmation.
    private func pick(_ target: WikiMoveTarget, key: String, destination: String) async {
        asking = key
        failure = nil
        defer { asking = nil }
        do {
            let dry = try await hub.moveDryRun(item.id, to: target)
            if WikiManage.needsConfirmation(dry) {
                confirmation = WikiMoveConfirmation(target: target, destination: destination, dry: dry)
                return
            }
            _ = try await hub.move(item.id, to: target, keepAccess: false)
            controller.notice = tr("ページを移動しました")
            dismiss()
        } catch {
            failure = controller.describe(error) // said here: the app's alert is under this sheet
        }
    }
}

/// Who would see the page and who would not after the move, and how to move it: taking the new parent's sharing (the
/// usual), or keeping today's (its effective entries become its own; it stops taking its parent's). When nobody with
/// full access would be left, only the second.
struct WikiMoveConfirmView: View {
    @Bindable var controller: AppController
    let hub: WikiHub
    let item: WikiPageItem
    let target: WikiMoveTarget
    let destination: String
    let dry: WikiMoveOut
    let onMoved: () -> Void
    @State private var keep: Bool
    @State private var busy = false
    @State private var failure: String?

    init(controller: AppController, hub: WikiHub, item: WikiPageItem, target: WikiMoveTarget, destination: String, dry: WikiMoveOut,
         onMoved: @escaping () -> Void) {
        self.controller = controller
        self.hub = hub
        self.item = item
        self.target = target
        self.destination = destination
        self.dry = dry
        self.onMoved = onMoved
        _keep = State(initialValue: dry.managerLost)
    }

    var body: some View {
        let effects = WikiManage.effects(dry.changes)
        List {
            Section {
                Text("移動先：\(destination)。移動先の共有を受け継ぐと、見られる人が変わります。").font(.subheadline)
                if let failure { Text(failure).font(.footnote).foregroundStyle(.red) }
            }
            if !effects.gains.isEmpty {
                Section("見られるようになる人") { ForEach(effects.gains) { change($0) } }
            }
            if !effects.losses.isEmpty {
                Section("見られなくなる人") { ForEach(effects.losses) { change($0) } }
            }
            if dry.managerLost {
                Section {
                    Label("移動先の共有に合わせると、フルアクセスの人が誰もいなくなります。今の共有のまま移動してください。",
                          systemImage: "exclamationmark.triangle.fill")
                        .font(.subheadline)
                        .foregroundStyle(.orange)
                }
            }
            Section("移動のしかた") {
                option(keep: false, title: tr("移動先の共有に合わせる"), note: tr("親ページから受け継ぎます（ふつうはこちら）"))
                    .disabled(dry.managerLost)
                option(keep: true, title: tr("今の共有のまま移動する"), note: tr("見られる人は変わりません。親からの受け継ぎは止まります"))
            }
        }
        .navigationTitle("「\(item.displayTitle)」を移動")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .confirmationAction) {
                Button("移動") { Task { await move() } }.disabled(busy || (dry.managerLost && !keep))
            }
        }
    }

    private func change(_ change: WikiAccessChange) -> some View {
        let gain = WikiManage.levelRank(change.after) > WikiManage.levelRank(change.before)
        return HStack(spacing: 6) {
            WikiPrincipalLabel(controller: controller, principal: change.principal)
            Spacer(minLength: 4)
            Text(verbatim: WikiManage.levelName(change.before)).font(.caption).foregroundStyle(.secondary)
            Image(systemName: "arrow.right").font(.caption2).foregroundStyle(.secondary).accessibilityHidden(true)
            Text(verbatim: WikiManage.levelName(change.after)).font(.caption.weight(.semibold)).foregroundStyle(gain ? .green : .red)
        }
        .accessibilityElement(children: .combine)
    }

    private func option(keep value: Bool, title: String, note: String) -> some View {
        Button { keep = value } label: {
            HStack(alignment: .top, spacing: 10) {
                Image(systemName: keep == value ? "largecircle.fill.circle" : "circle")
                    .foregroundStyle(keep == value ? Color.accentColor : Color.secondary)
                VStack(alignment: .leading, spacing: 2) {
                    Text(verbatim: title).foregroundStyle(.primary)
                    Text(verbatim: note).font(.caption).foregroundStyle(.secondary)
                }
                Spacer(minLength: 0)
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(keep == value ? [.isSelected] : [])
    }

    private func move() async {
        busy = true
        failure = nil
        defer { busy = false }
        do {
            _ = try await hub.move(item.id, to: target, keepAccess: keep)
            controller.notice = tr("ページを移動しました")
            onMoved()
        } catch {
            failure = controller.describe(error)
        }
    }
}

// MARK: 共有 (read only)

/// ⋯ 「共有」: who can read the page and how — its own entries and the inherited ones with the page they come from
/// (「上位のページから」 for one I cannot read), whether it takes its parent's sharing. Read only on the phone (§34.6 U7):
/// changes are made on a computer.
struct WikiShareSheet: View {
    @Bindable var controller: AppController
    let hub: WikiHub
    let item: WikiPageItem
    @Environment(\.dismiss) private var dismiss
    @State private var access: WikiAccessOut?
    @State private var failure: String?

    var body: some View {
        let store = controller.store
        NavigationStack {
            List {
                if let access {
                    if let line = WikiManage.inheritLine(access) {
                        Section {
                            Label(line, systemImage: access.inheritAccess ? "arrow.down.right" : "link.badge.plus")
                                .font(.subheadline)
                        }
                    }
                    Section {
                        ForEach(WikiManage.sortedEntries(access.effective, name: { WikiPrincipalLabel.name($0, store: store) })) { entry in
                            HStack(spacing: 6) {
                                VStack(alignment: .leading, spacing: 2) {
                                    WikiPrincipalLabel(controller: controller, principal: entry.principal)
                                    if let source = WikiManage.sourceLine(entry) {
                                        Text(verbatim: source).font(.caption2).foregroundStyle(.secondary).lineLimit(1).padding(.leading, 34)
                                    }
                                }
                                Spacer(minLength: 4)
                                Text(verbatim: WikiManage.levelName(entry.level)).font(.subheadline).foregroundStyle(.secondary)
                            }
                            .accessibilityElement(children: .combine)
                        }
                    } header: {
                        Text("見られる人")
                    } footer: {
                        VStack(alignment: .leading, spacing: 6) {
                            Text("共有の設定（相手の追加・権限の変更・受け継ぎ）はパソコンのドキュメントで変えられます。")
                            Text("ゲストは、名前を挙げて共有したページだけを見られます（全員・グループの共有はゲストに効きません）。")
                        }
                    }
                    Section {
                        Button("リンクをコピー", systemImage: "link") { controller.copyPageLink(item.id) }
                    }
                } else if let failure {
                    Section {
                        Text(failure).foregroundStyle(.secondary)
                        Button("再読み込み") { Task { await load() } }
                    }
                } else {
                    Section { ProgressView().frame(maxWidth: .infinity) }
                }
            }
            .navigationTitle("「\(item.displayTitle)」の共有")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button("閉じる") { dismiss() } } }
            .task { await load() }
        }
        .presentationDetents([.medium, .large])
        .presentationBackground(Color(.systemGroupedBackground))  // solid, not iOS 26's glass (MOBILE_POLISH.md C4)
    }

    private func load() async {
        do {
            access = try await hub.access(item.id)
            failure = nil
        } catch {
            failure = controller.describe(error)
        }
    }
}

// MARK: ゴミ箱

/// The Docs trash (the desktop's DocsTrashDialog): the pages that went there as the root of what went together, where I
/// have full access (a database's rows with edit). 「戻す」 brings each back with what went with it and opens it; an
/// administrator may also delete one for good (confirmed; audited).
struct WikiTrashSheet: View {
    @Bindable var controller: AppController
    let hub: WikiHub
    let onOpen: (String) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var rows: [WikiPageItem]?
    @State private var failure: String?
    @State private var busy: Set<String> = []
    @State private var purging: WikiPageItem?

    var body: some View {
        NavigationStack {
            List {
                if let failure {
                    Section { Text(failure).font(.footnote).foregroundStyle(.red) }
                }
                if let rows {
                    if rows.isEmpty {
                        Text("ゴミ箱は空です。").foregroundStyle(.secondary)
                    }
                    ForEach(rows) { page in
                        HStack(spacing: 10) {
                            WikiIconView(icon: page.icon, controller: controller, kind: page.kind).frame(width: 24)
                            VStack(alignment: .leading, spacing: 2) {
                                Text(verbatim: page.displayTitle).lineLimit(1)
                                Text(tr("削除：") + (DMList.timeLabel(page.deletedAt) ?? "")).font(.caption).foregroundStyle(.secondary)
                            }
                            Spacer(minLength: 4)
                            if busy.contains(page.id) {
                                ProgressView()
                            } else {
                                Button("戻す") { Task { await restore(page) } }.buttonStyle(.bordered)
                            }
                        }
                        .swipeActions(edge: .trailing) {
                            if WikiManage.canPurge(isAdmin: controller.isAdmin) {
                                Button("完全に削除", systemImage: "trash", role: .destructive) { purging = page }
                            }
                        }
                        .contextMenu {
                            Button("戻す", systemImage: "arrow.uturn.backward") { Task { await restore(page) } }
                            if WikiManage.canPurge(isAdmin: controller.isAdmin) {
                                Button("完全に削除", systemImage: "trash", role: .destructive) { purging = page }
                            }
                        }
                    }
                } else if failure == nil {
                    ProgressView().frame(maxWidth: .infinity)
                }
            }
            .refreshable { await load() }
            .navigationTitle("ドキュメントのゴミ箱")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("閉じる") { dismiss() } } }
            .safeAreaInset(edge: .bottom) {
                Text("自分がフルアクセスを持つページです。戻すと、下のページも一緒に戻ります。30 日で完全に削除されます。")
                    .font(.footnote).foregroundStyle(.secondary).padding(8)
            }
            .confirmationDialog("完全に削除しますか？", isPresented: Binding(get: { purging != nil }, set: { if !$0 { purging = nil } }),
                                titleVisibility: .visible, presenting: purging) { page in
                Button("完全に削除", role: .destructive) { Task { await purge(page) } }
                Button("キャンセル", role: .cancel) {}
            } message: { page in
                Text("「\(page.displayTitle)」と下のページ・履歴・画像を完全に削除します。元に戻せません。この操作は監査ログに残ります。")
            }
            .task { await load() }
        }
        .presentationDetents([.medium, .large])
        .presentationBackground(Color(.systemGroupedBackground))  // solid, not iOS 26's glass (MOBILE_POLISH.md C4)
    }

    private func load() async {
        do {
            rows = try await hub.trashed()
            failure = nil
        } catch {
            failure = controller.describe(error)
        }
    }

    private func restore(_ page: WikiPageItem) async {
        busy.insert(page.id)
        defer { busy.remove(page.id) }
        do {
            let restored = try await hub.restore(page.id)
            controller.notice = tr("「\(page.displayTitle)」を戻しました")
            dismiss()
            onOpen(restored.id)
        } catch {
            failure = controller.describe(error)
        }
    }

    private func purge(_ page: WikiPageItem) async {
        busy.insert(page.id)
        defer { busy.remove(page.id) }
        do {
            try await hub.purge(page.id)
            controller.notice = tr("完全に削除しました")
            await load()
        } catch {
            failure = controller.describe(error)
        }
    }
}

// MARK: ページの情報

/// ⋯ 「ページの情報」 (M224, the desktop's DocsPageInfo): the characters and words of the text on screen (counted here),
/// then GET …/info — versions, links here, child pages, how many opened it in the last 30 days and how often (never
/// who), created and last updated, who wrote its versions — and 「ページの記録」 (GET …/activity, 50 at a time).
struct WikiPageInfoSheet: View {
    @Bindable var controller: AppController
    let hub: WikiHub
    let item: WikiPageItem
    let body_: String
    let onOpenPage: (String) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var info: WikiPageInfo?
    @State private var failed = false
    @State private var items: [WikiActivityItem]?
    @State private var cursor: String?
    @State private var loadingMore = false

    init(controller: AppController, hub: WikiHub, item: WikiPageItem, body: String, onOpenPage: @escaping (String) -> Void) {
        self.controller = controller
        self.hub = hub
        self.item = item
        self.body_ = body
        self.onOpenPage = onOpenPage
    }

    private func name(_ id: String?) -> String {
        let store = controller.store
        guard let id else { return tr("メンバー") }
        return store.users[id]?.displayName ?? (store.me?.id == id ? store.me?.displayName : nil) ?? tr("メンバー")
    }

    var body: some View {
        let store = controller.store
        let counts = WikiPageText.counts(WikiPageText.pieces(body_, user: { store.users[$0]?.displayName }, group: { store.groups[$0]?.name }))
        NavigationStack {
            List {
                Section {
                    LazyVGrid(columns: [GridItem(.flexible(), spacing: 8), GridItem(.flexible(), spacing: 8)], spacing: 8) {
                        stat(tr("文字数"), counts.chars.formatted())
                        stat(tr("単語数"), counts.words.formatted())
                        stat(tr("版"), info.map { $0.versions.formatted() } ?? "—")
                        stat(tr("このページへのリンク"), info.map { $0.backlinks.formatted() } ?? "—")
                        stat(tr("子ページ"), info.map { $0.children.formatted() } ?? "—")
                        stat(tr("閲覧（直近 \(info?.views.days ?? 30) 日）"),
                             info.map { tr("\($0.views.viewers.formatted()) 人・\($0.views.views.formatted()) 回") } ?? "—")
                    }
                    .listRowInsets(EdgeInsets(top: 8, leading: 12, bottom: 8, trailing: 12))
                } footer: {
                    Text("見えている本文を数えます（空白と記号を除く） · 人数と回数だけで、誰が読んだかは表示しません")
                }
                if failed {
                    Section { Text("読み込めませんでした").foregroundStyle(.secondary) }
                }
                if let info {
                    Section {
                        line(tr("作成"), "\(name(info.createdBy)) · \(DMList.timeLabel(info.createdAt) ?? "")")
                        line(tr("最終更新"), "\(name(info.updatedBy)) · \(DMList.timeLabel(info.updatedAt) ?? "")")
                    }
                    if !info.editors.isEmpty {
                        Section("編集した人") {
                            ForEach(info.editors) { editor in
                                HStack(spacing: 8) {
                                    AvatarView(id: editor.userId, name: name(editor.userId), size: 24)
                                    Text(verbatim: name(editor.userId)).lineLimit(1)
                                    Spacer(minLength: 4)
                                    Text("\(editor.versions) 版 · \(DMList.timeLabel(editor.lastEditedAt) ?? "")")
                                        .font(.caption).foregroundStyle(.secondary)
                                }
                            }
                        }
                    }
                }
                Section("ページの記録") {
                    if let items {
                        ForEach(Array(items.enumerated()), id: \.offset) { _, entry in activityRow(entry) }
                        if cursor != nil {
                            Button("さらに表示") { Task { await more() } }.disabled(loadingMore)
                        }
                    } else {
                        ProgressView().frame(maxWidth: .infinity)
                    }
                }
            }
            .navigationTitle("ページの情報")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button("閉じる") { dismiss() } } }
            .task { await load() }
        }
        .presentationDetents([.medium, .large])
        .presentationBackground(Color(.systemGroupedBackground))  // solid, not iOS 26's glass (MOBILE_POLISH.md C4)
    }

    private func stat(_ label: String, _ value: String) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(verbatim: label).font(.caption2).foregroundStyle(.secondary).lineLimit(1)
            Text(verbatim: value).font(.headline.monospacedDigit()).lineLimit(1).minimumScaleFactor(0.7)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, 10)
        .padding(.vertical, 6)
        .overlay(RoundedRectangle(cornerRadius: 8).stroke(Color(.separator)))
        .accessibilityElement(children: .combine)
    }

    private func line(_ label: String, _ value: String) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 12) {
            Text(verbatim: label).foregroundStyle(.secondary).frame(width: 72, alignment: .leading)
            Text(verbatim: value).lineLimit(1)
            Spacer(minLength: 0)
        }
        .font(.subheadline)
        .accessibilityElement(children: .combine)
    }

    private func activityRow(_ entry: WikiActivityItem) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Circle().fill(Color.secondary.opacity(0.5)).frame(width: 6, height: 6).accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 2) {
                Text(verbatim: WikiPageText.activity(entry, name: name)).font(.subheadline).fixedSize(horizontal: false, vertical: true)
                if entry.kind == "icon_changed" {
                    HStack(spacing: 4) {
                        WikiIconView(icon: entry.iconBefore, controller: controller, size: 13)
                        Image(systemName: "arrow.right").font(.caption2).foregroundStyle(.secondary)
                        WikiIconView(icon: entry.iconAfter, controller: controller, size: 13)
                    }
                    .accessibilityHidden(true)
                }
            }
            Spacer(minLength: 4)
            Text(verbatim: DMList.timeLabel(entry.at) ?? "").font(.caption).foregroundStyle(.secondary)
        }
    }

    private func load() async {
        let found = try? await hub.info(item.id)
        let page = try? await hub.activity(item.id)
        info = found
        failed = found == nil
        items = page?.items ?? []
        cursor = page?.nextCursor
    }

    private func more() async {
        guard let cursor else { return }
        loadingMore = true
        defer { loadingMore = false }
        do {
            let page = try await hub.activity(item.id, cursor: cursor)
            items = (items ?? []) + page.items
            self.cursor = page.nextCursor
        } catch {
            controller.error = controller.describe(error)
        }
    }
}

// MARK: アイコン

/// A page's icon in the create and rename sheets: the emoji picker (standard and custom emoji: `:name:`), 「外す」.
struct WikiIconPickerRow: View {
    @Bindable var controller: AppController
    @Binding var icon: String
    @State private var picking = false

    var body: some View {
        let store = controller.store
        HStack(spacing: 10) {
            Text("アイコン")
            Spacer(minLength: 4)
            if let shown = WikiText.icon(icon) {
                WikiIconView(icon: shown, controller: controller, size: 22)
                Button("外す") { icon = "" }.buttonStyle(.borderless).foregroundStyle(.secondary)
            }
            Button(icon.isEmpty ? "選ぶ" : "変更") { picking = true }
                .buttonStyle(.borderless)
                .accessibilityIdentifier("wiki-icon-pick")
        }
        .sheet(isPresented: $picking) {
            EmojiPickerView(custom: Array(store.customEmoji.values), images: store.emojiImages, animations: store.emojiAnimations,
                            onNeedImage: { controller.loadEmojiImage($0) }, packs: store.sortedEmojiPacks,
                            packTabs: store.packTabImages, onNeedPackTab: { controller.loadPackTab($0) }, onPick: { icon = $0 })
                .presentationDetents([.medium, .large])
                .presentationBackground(Color(.systemBackground))
        }
    }
}
