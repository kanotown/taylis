import SwiftUI

/// M124 (docs/WIKI.md §5.5, §9.2): databases on the phone — a database page shows its rows as cards (the title and the
/// first properties of the view) or, for a calendar view, as an agenda by day; a row page shows its properties as a form
/// over the body. The schema and the views are set on the desktop (read only here).

extension DbOption {
    /// The option's chip colour (the server's names).
    var tint: Color {
        switch color {
        case "brown": .brown
        case "orange": .orange
        case "yellow": .yellow
        case "green": .green
        case "blue": .blue
        case "purple": .purple
        case "pink": .pink
        case "red": .red
        default: .gray
        }
    }
}

/// Words of the database screens (pure, for the tests).
enum WikiDbText {
    /// M146: the new row's alert, by what it starts from (a title left empty takes the template's).
    static func newRowMessage(_ start: DbRowStart, database: WikiDatabase?) -> String {
        let opens = tr("作ると行のページが開きます。")
        switch start {
        case .template(let id):
            let name = database?.templates.first { $0.id == id }?.displayTitle ?? tr("テンプレート")
            return tr("「\(name)」から行を作ります。名前を空欄にするとテンプレートの名前になります。") + opens
        case .standard:
            if let fallback = database?.defaultTemplate {
                return tr("既定のテンプレート「\(fallback.displayTitle)」から行を作ります。名前を空欄にするとテンプレートの名前になります。") + opens
            }
            return tr("名前を付けて行を作ります。") + opens
        case .blank:
            return tr("名前を付けて行を作ります。") + opens
        }
    }
}

struct DbOptionChip: View {
    let option: DbOption

    var body: some View {
        // M229: a status's option shows its group's mark (an empty ring, a half, a full one: 未着手・進行中・完了).
        HStack(spacing: 3) {
            if let group = option.group { DbStatusMark(group: group) }
            Text(verbatim: option.name).lineLimit(1)
        }
        .font(.caption)
        .padding(.horizontal, 7)
        .padding(.vertical, 2)
        .background(option.tint.opacity(0.22), in: Capsule())
        .accessibilityElement(children: .combine)
        .accessibilityValue(option.group.map { Text(verbatim: WikiDb.statusGroupName($0)) } ?? Text(verbatim: ""))
    }
}

/// 「アクセスできないページ」: links to rows I cannot read (no ids, titles or count, §5.7).
struct DbHiddenRowsChip: View {
    var body: some View {
        Label("アクセスできないページ", systemImage: "lock")
            .font(.caption)
            .foregroundStyle(.secondary)
            .padding(.horizontal, 7)
            .padding(.vertical, 2)
            .background(Color.secondary.opacity(0.12), in: Capsule())
            .accessibilityHint("あなたが読めない行へのリンクがあります（変更しても残ります）")
    }
}

// MARK: the database page

/// A database page: the view switcher, its rows (cards, or a calendar's month as an agenda), pull to refresh, ＋ for a
/// new row (its title, then the row page). `wiki.rows.changed` and a reconnect read it again (debounced).
struct WikiDatabaseScreen: View {
    @Bindable var controller: AppController
    let hub: WikiHub
    let databaseId: String
    let onOpenPage: (String) -> Void
    @State private var model: WikiDatabaseModel?
    @State private var newRow = false
    @State private var newTitle = ""
    @State private var newKey = UUID().uuidString.lowercased()
    @State private var newStart: DbRowStart = .standard
    @State private var creating = false
    /// M148: the closed groups ("view id|group key"), this device only.
    @State private var collapsed: Set<String> = []
    /// M225 (WIKI.md §34.3-7): ⋯ 「共有」 / 「ページの情報」 / 「移動先…」 / 「ゴミ箱に移す」, and the filter and sort sheet.
    @State private var manageSheet: WikiManageSheet?
    @State private var trashing: WikiPageItem?
    @State private var querying = false
    @State private var searchText = ""
    /// M231: the timeline's earlier weeks / months are shown (folded away at first; "view id" when shown).
    @State private var timelinePast: String?
    @Environment(\.dismiss) private var dismiss

    private var item: WikiPageItem? { hub.item(databaseId) }

    var body: some View {
        Group {
            if let model {
                content(model)
            } else {
                ProgressView("読み込み中…").frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
        .navigationTitle(item?.displayTitle ?? tr("データベース"))
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItemGroup(placement: .primaryAction) {
                if let model, model.rights.addRows, model.offlineSince == nil {
                    let templates = model.database?.templates ?? []
                    if templates.isEmpty {
                        Button { startRow(.standard) } label: {
                            Image(systemName: "plus")
                        }
                        .disabled(creating)
                        .accessibilityLabel("新しい行")
                        .accessibilityIdentifier("wiki-db-new-row")
                    } else {
                        // M146 (§24.3): the row templates — 「新規」 from the default (the server picks it), one of
                        // them, or blank; and opening a template to change it.
                        Menu {
                            let fallback = model.database?.defaultTemplate
                            Button(fallback.map { tr("新規（\($0.displayTitle)）") } ?? tr("新規"), systemImage: "plus") { startRow(.standard) }
                            Section("テンプレートから") {
                                ForEach(templates) { template in
                                    Button {
                                        startRow(.template(template.id))
                                    } label: {
                                        Label(template.displayTitle, systemImage: template.id == fallback?.id ? "star.fill" : "doc.on.doc")
                                    }
                                }
                            }
                            Button("白紙の行", systemImage: "doc") { startRow(.blank) }
                            Menu("テンプレートを開く", systemImage: "pencil") {
                                ForEach(templates) { template in
                                    Button(template.displayTitle) { onOpenPage(template.id) }
                                }
                            }
                        } label: {
                            Image(systemName: "plus")
                        }
                        .disabled(creating)
                        .accessibilityLabel("新しい行")
                        .accessibilityIdentifier("wiki-db-new-row")
                    }
                }
                Menu {
                    // M157 (WIKI.md §33): ☆ and, with full access, the lock (properties and views; rows stay editable).
                    let on = hub.isFavorite(databaseId)
                    Button(on ? "お気に入りから外す" : "お気に入りに追加", systemImage: on ? "star.slash" : "star") {
                        Task { await run { try await hub.setFavorite(databaseId, !on) } }
                    }
                    // M228 (WIKI.md §34.3-9): someone else's saves of the database page become an activity item of mine.
                    let following = hub.isFollowing(databaseId)
                    Button(following ? "フォローをやめる" : "フォロー", systemImage: following ? "bell.slash" : "bell") {
                        Task { await controller.setPageFollow(databaseId, !following) }
                    }
                    if hub.level(of: databaseId) == .full, let item {
                        if item.locked {
                            Button("ロックを解除", systemImage: "lock.open") { Task { await run { try await hub.setLocked(databaseId, false) } } }
                        } else {
                            Button("データベースをロック", systemImage: "lock") { Task { await run { try await hub.setLocked(databaseId, true) } } }
                        }
                    }
                    Button("リンクをコピー", systemImage: "link") { controller.copyPageLink(databaseId) }
                    // M225 (WIKI.md §34.3-7): who has access, its information, moving and the trash.
                    if let item {
                        Button("ページの情報", systemImage: "info.circle") { manageSheet = .info(item, body: "") }
                        Button("共有", systemImage: "person.2") { manageSheet = .share(item) }
                        if WikiManage.canMove(item, level: hub.level(of: databaseId)) {
                            Button("移動先…", systemImage: "arrow.turn.down.right") { manageSheet = .moveTo(item) }
                        }
                        if WikiManage.canTrash(item, level: hub.level(of: databaseId)) {
                            Divider()
                            Button("ゴミ箱に移す", systemImage: "trash", role: .destructive) { trashing = item }
                        }
                    }
                } label: {
                    Image(systemName: "ellipsis.circle")
                }
                .accessibilityLabel("データベースの操作")
                .task { if hub.favorites == nil { await hub.loadFavorites() } }
            }
        }
        .alert("新しい行", isPresented: $newRow) {
            TextField("名前", text: $newTitle)
            Button("キャンセル", role: .cancel) {}
            Button("作成") { Task { await create() } }
        } message: {
            Text(WikiDbText.newRowMessage(newStart, database: model?.database))
        }
        .onAppear {
            if model == nil {
                let next = WikiDatabaseModel(databaseId: databaseId, api: controller.api, store: controller.store)
                model = next
                Task { await next.load() }
            }
        }
        .onDisappear { model?.stop() }
        .onChange(of: hub.rowsSignal[databaseId.lowercased()]) { _, _ in
            model?.changed(schemaVersion: hub.rowsSchema[databaseId.lowercased()])
        }
        .onChange(of: hub.reconnects) { _, _ in model?.changed() }
        .wikiManage(controller: controller, hub: hub, sheet: $manageSheet, trashing: $trashing, onOpenPage: onOpenPage) { _ in dismiss() }
        // M225: the search goes once typing stops for 250 ms (as the desktop's 🔍); another view starts without it.
        .task(id: searchText) {
            if !searchText.isEmpty { try? await Task.sleep(nanoseconds: 250_000_000) }
            guard !Task.isCancelled, let model else { return }
            await model.setSearch(searchText)
        }
        .onChange(of: model?.viewId) { _, _ in if model?.search.isEmpty == true { searchText = "" } }
        .sheet(isPresented: $querying) {
            if let model, let database = model.database {
                WikiDbQuerySheet(controller: controller, model: model, database: database)
            }
        }
    }

    /// A call whose failure is said in the app's alert.
    private func run(_ call: () async throws -> Void) async {
        do { try await call() } catch { controller.error = controller.describe(error) }
    }

    /// The title alert for a new row started from `start` (one key per row).
    private func startRow(_ start: DbRowStart) {
        newStart = start
        newTitle = ""
        newKey = UUID().uuidString.lowercased()
        newRow = true
    }

    private func create() async {
        guard let model else { return }
        creating = true
        defer { creating = false }
        do {
            let title = WikiText.title(newTitle) ?? ""
            let row = try await model.createRow(title: title, props: model.newRowProps(), start: newStart, clientSaveId: newKey)
            onOpenPage(row.id)
        } catch {
            controller.error = controller.describe(error)
        }
    }

    @ViewBuilder
    private func content(_ model: WikiDatabaseModel) -> some View {
        if let database = model.database {
            let view = model.view
            List {
                if let since = model.offlineSince {
                    Label(CanvasOffline.notice(savedAt: since), systemImage: "wifi.slash")
                        .font(.footnote)
                        .foregroundStyle(.orange)
                        .listRowSeparator(.hidden)
                }
                if !model.rights.editCells {
                    Text("閲覧のみです。").font(.footnote).foregroundStyle(.secondary).listRowSeparator(.hidden)
                }
                // M157 (WIKI.md §33.4): a locked database keeps its properties and views; its rows stay editable.
                if item?.locked == true || database.locked {
                    Label("このデータベースはロックされています。プロパティとビューは変えられませんが、行は追加・編集できます", systemImage: "lock.fill")
                        .font(.footnote).foregroundStyle(.secondary).listRowSeparator(.hidden)
                }
                if database.views.count > 1 {
                    viewSwitcher(model, database: database)
                        .listRowInsets(EdgeInsets(top: 4, leading: 12, bottom: 4, trailing: 12))
                        .listRowSeparator(.hidden)
                }
                // M225 (WIKI.md §34.3-7): the search in the view and the filter and sort on the spot (an editor may save
                // them into the view).
                if model.offlineSince == nil {
                    WikiDbQueryBar(model: model, searchText: $searchText, onEdit: { querying = true },
                                   onError: { controller.error = controller.describe($0) })
                        .listRowInsets(EdgeInsets(top: 4, leading: 12, bottom: 4, trailing: 12))
                        .listRowSeparator(.hidden)
                }
                if view?.isCalendar == true {
                    agenda(model, database: database)
                } else if view?.isTimeline == true {
                    timeline(model)
                } else {
                    if view?.isBoard == true && model.groupProp == nil {
                        Text("このボードには列にするプロパティがありません。パソコンでビューを設定してください。")
                            .font(.footnote).foregroundStyle(.secondary).listRowSeparator(.hidden)
                    }
                    if let prop = model.groupProp, let sections = model.sections {
                        grouped(model, database: database, view: view, prop: prop, sections: sections)
                    } else if view?.isGallery == true {
                        gallery(model, rows: model.rows, properties: WikiDb.cardProperties(database, view: view))
                        footer(model)
                    } else {
                        cards(model, database: database, view: view)
                    }
                }
            }
            .listStyle(.plain)
            .refreshable { await model.load() }
        } else if let failure = model.failure {
            ContentUnavailableView {
                Label("データベースを読み込めませんでした", systemImage: "exclamationmark.triangle")
            } description: {
                Text(failure)
            } actions: {
                Button("再読み込み") { Task { await model.load() } }.buttonStyle(.bordered)
            }
        } else if model.offlineSince != nil {
            ContentUnavailableView("オフラインです", systemImage: "wifi.slash", description: Text("このデータベースはこの端末に保存されていません。"))
        } else {
            ProgressView("読み込み中…").frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }

    /// The saved views as chips (a table's cards, a calendar's agenda).
    private func viewSwitcher(_ model: WikiDatabaseModel, database: WikiDatabase) -> some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                ForEach(database.views) { view in
                    let selected = view.id == model.view?.id
                    Button {
                        Task { await model.select(view: view.id) }
                    } label: {
                        Label(view.displayName, systemImage: view.symbol)
                            .font(.subheadline)
                            .padding(.horizontal, 10)
                            .padding(.vertical, 6)
                            .background(selected ? Color.accentColor.opacity(0.18) : Color.secondary.opacity(0.1), in: Capsule())
                    }
                    .buttonStyle(.plain)
                    .accessibilityAddTraits(selected ? .isSelected : [])
                }
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityLabel("ビュー")
    }

    private func names(_ id: String) -> String {
        let store = controller.store
        return store.users[id]?.displayName ?? (store.me?.id == id ? store.me?.displayName : nil) ?? tr("メンバー")
    }

    @ViewBuilder
    private func cards(_ model: WikiDatabaseModel, database: WikiDatabase, view: DbView?) -> some View {
        let properties = WikiDb.cardProperties(database, view: view)
        if model.rows.isEmpty && !model.loading {
            Text(model.rights.addRows ? "行はまだありません。＋で追加できます。" : "行はまだありません。")
                .font(.subheadline)
                .foregroundStyle(.secondary)
                .listRowSeparator(.hidden)
        }
        ForEach(model.rows) { row in
            Button { onOpenPage(row.id) } label: {
                WikiDbCard(controller: controller, row: row,
                           fields: WikiDb.card(row, properties: properties, refs: model.refs, names: names, locale: UILanguage.shared.locale))
            }
            .buttonStyle(.plain)
            .onAppear {
                if row.id == model.rows.last?.id, model.nextCursor != nil { Task { await model.loadMore() } }
            }
        }
        footer(model)
    }

    /// 「さらに読み込む」 and the count under the rows.
    @ViewBuilder
    private func footer(_ model: WikiDatabaseModel) -> some View {
        if model.nextCursor != nil {
            Button("さらに読み込む") { Task { await model.loadMore() } }
                .frame(maxWidth: .infinity)
                .listRowSeparator(.hidden)
        }
        if model.total > 0 {
            Text("\(model.total) 行").font(.caption).foregroundStyle(.secondary).frame(maxWidth: .infinity).listRowSeparator(.hidden)
        }
        // M225: a table's calculations (set on a computer, read only here), over every row that matches — not under a
        // board, list, gallery or calendar (as the desktop and Android).
        if let database = model.database, model.view?.type == "table" {
            WikiDbAggregatesView(lines: DbQueryRules.aggregateLines(database, model.aggregates, locale: UILanguage.shared.locale))
                .listRowSeparator(.hidden)
        }
    }

    // MARK: groups, boards and galleries (M148, §25.4)

    private func collapseKey(_ model: WikiDatabaseModel, _ key: String) -> String { (model.view?.id ?? "") + "|" + key }

    /// A grouped view: a section per shown group, its header the group's name and count. A board's sections are its
    /// columns (cards with ⋯ 「◯◯へ移動」); a table's or list's (cards) and a gallery's (the grid) close with a tap
    /// on the header (this device only, not saved).
    @ViewBuilder
    private func grouped(_ model: WikiDatabaseModel, database: WikiDatabase, view: DbView?, prop: DbProperty,
                         sections: [WikiDb.GroupSection]) -> some View {
        let properties = WikiDb.cardProperties(database, view: view)
        let board = view?.isBoard == true
        let unit = view?.groupBy?.dateUnit
        if sections.allSatisfy({ $0.rows.isEmpty }) && model.rows.isEmpty && !model.loading {
            Text(model.rights.addRows ? "行はまだありません。＋で追加できます。" : "行はまだありません。")
                .font(.subheadline)
                .foregroundStyle(.secondary)
                .listRowSeparator(.hidden)
        }
        ForEach(sections) { section in
            let key = collapseKey(model, section.key)
            let closed = !board && collapsed.contains(key)
            Section {
                if !closed {
                    if view?.isGallery == true {
                        gallery(model, rows: section.rows, properties: properties)
                    } else {
                        ForEach(section.rows) { row in
                            if board {
                                boardCard(model, row: row, section: section, sections: sections, prop: prop, unit: unit, properties: properties)
                            } else {
                                Button { onOpenPage(row.id) } label: {
                                    WikiDbCard(controller: controller, row: row,
                                               fields: WikiDb.card(row, properties: properties, refs: model.refs, names: names,
                                                                   locale: UILanguage.shared.locale))
                                }
                                .buttonStyle(.plain)
                            }
                        }
                        if section.rows.isEmpty {
                            Text("カードはありません").font(.footnote).foregroundStyle(.tertiary).listRowSeparator(.hidden)
                        }
                    }
                }
            } header: {
                WikiDbGroupHeader(controller: controller, prop: prop, key: section.key, unit: unit, count: section.count,
                                  collapsible: !board, closed: closed, names: names) {
                    if collapsed.contains(key) { collapsed.remove(key) } else { collapsed.insert(key) }
                }
            }
        }
        footer(model)
    }

    /// A board's card: opens the row; its ⋯ (and a long press) moves it to another column — edit access only.
    @ViewBuilder
    private func boardCard(_ model: WikiDatabaseModel, row: DbRow, section: WikiDb.GroupSection, sections: [WikiDb.GroupSection],
                           prop: DbProperty, unit: String?, properties: [DbProperty]) -> some View {
        let targets = WikiDb.moveTargets(sections, from: section.key)
        let canMove = model.canMoveCards && !targets.isEmpty
        HStack(alignment: .top, spacing: 4) {
            Button { onOpenPage(row.id) } label: {
                WikiDbCard(controller: controller, row: row,
                           fields: WikiDb.card(row, properties: properties, refs: model.refs, names: names,
                                               locale: UILanguage.shared.locale),
                           chevron: !canMove)
            }
            .buttonStyle(.plain)
            if canMove {
                Menu {
                    moveItems(model, row: row, from: section.key, targets: targets, prop: prop, unit: unit)
                } label: {
                    Image(systemName: "ellipsis")
                        .frame(width: 36, height: 36)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.borderless)
                .disabled(model.moving.contains(row.id))
                .accessibilityLabel(Text("「\(row.displayTitle)」の操作"))
                .accessibilityIdentifier("wiki-db-card-menu")
            }
        }
        .contextMenu {
            if canMove { moveItems(model, row: row, from: section.key, targets: targets, prop: prop, unit: unit) }
        }
    }

    @ViewBuilder
    private func moveItems(_ model: WikiDatabaseModel, row: DbRow, from: String, targets: [WikiDb.GroupSection], prop: DbProperty,
                           unit: String?) -> some View {
        ForEach(targets) { target in
            let name = WikiDb.groupName(prop, key: target.key, unit: unit, names: names, locale: UILanguage.shared.locale)
            Button(tr("「\(name)」へ移動"), systemImage: "arrow.right") {
                Task {
                    do { try await model.move(row, from: from, to: target.key) } catch { controller.error = controller.describe(error) }
                }
            }
        }
    }

    /// A gallery: two columns of cards, each with the row's picture (its thumbnail, authenticated) over its title.
    @ViewBuilder
    private func gallery(_ model: WikiDatabaseModel, rows: [DbRow], properties: [DbProperty]) -> some View {
        if rows.isEmpty && model.groups == nil && !model.loading {
            Text(model.rights.addRows ? "行はまだありません。＋で追加できます。" : "行はまだありません。")
                .font(.subheadline)
                .foregroundStyle(.secondary)
                .listRowSeparator(.hidden)
        } else if !rows.isEmpty {
            let covers = model.view?.showsCovers ?? false
            LazyVGrid(columns: [GridItem(.flexible(), spacing: 10, alignment: .top), GridItem(.flexible(), spacing: 10, alignment: .top)],
                      spacing: 10) {
                ForEach(rows) { row in
                    Button { onOpenPage(row.id) } label: {
                        WikiDbGalleryCard(controller: controller, row: row, covers: covers,
                                          fields: Array(WikiDb.card(row, properties: properties, refs: model.refs, names: names,
                                                                    locale: UILanguage.shared.locale).prefix(2)))
                    }
                    .buttonStyle(.plain)
                }
            }
            .listRowInsets(EdgeInsets(top: 6, leading: 12, bottom: 6, trailing: 12))
            .listRowSeparator(.hidden)
        }
    }

    /// M231 (WIKI.md §34.3-12): a timeline on the phone — its rows by the week or month they start in (the view's scale)
    /// with their dates, the weeks / months that ended before today folded under 「以前の行」, the rows without a date
    /// last. A tap opens the row (its dates are changed there); the bars and their dragging are the desktop's.
    @ViewBuilder
    private func timeline(_ model: WikiDatabaseModel) -> some View {
        if let props = model.timelineProps, let view = model.view {
            let today = WikiDb.iso(Date(), zone: .current)
            let agenda = WikiDb.timelineAgenda(rows: model.rows, start: props.start, end: props.end, byWeek: view.timelineByWeek, zone: .current)
            let byId = Dictionary(model.rows.map { ($0.id, $0) }, uniquingKeysWith: { a, _ in a })
            let past = agenda.parts.prefix { $0.isPast(today: today) }
            let showPast = timelinePast == view.id
            if agenda.parts.isEmpty && agenda.undated.isEmpty && !model.loading {
                Text("このタイムラインに行はありません").font(.subheadline).foregroundStyle(.secondary).listRowSeparator(.hidden)
            }
            if !past.isEmpty {
                Button {
                    timelinePast = showPast ? nil : view.id
                } label: {
                    Label(showPast ? tr("以前の行を隠す") : tr("以前の行を表示（\(past.reduce(0) { $0 + $1.items.count })）"),
                          systemImage: showPast ? "chevron.up" : "chevron.down")
                        .font(.subheadline)
                }
                .buttonStyle(.borderless)
                .listRowSeparator(.hidden)
            }
            ForEach(agenda.parts.dropFirst(showPast ? 0 : past.count)) { part in
                Section {
                    ForEach(part.items) { item in
                        if let row = byId[item.rowId] {
                            timelineLine(row, range: WikiDb.timelineRangeLabel(item, today: today))
                        }
                    }
                } header: {
                    Text(verbatim: WikiDb.timelineHeading(part.key, byWeek: view.timelineByWeek, locale: UILanguage.shared.locale))
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(part.items.contains { $0.first <= today && $0.last >= today } ? Color.accentColor : Color.secondary)
                }
            }
            if !agenda.undated.isEmpty {
                Section {
                    ForEach(agenda.undated, id: \.self) { id in
                        if let row = byId[id] { timelineLine(row, range: nil) }
                    }
                } header: {
                    Text("日付なし").font(.subheadline.weight(.semibold)).foregroundStyle(.secondary)
                }
            }
            footer(model)
        } else {
            Text("このタイムラインの日付のプロパティがありません。パソコンでビューを設定してください。")
                .font(.subheadline).foregroundStyle(.secondary).listRowSeparator(.hidden)
        }
    }

    private func timelineLine(_ row: DbRow, range: String?) -> some View {
        Button { onOpenPage(row.id) } label: {
            HStack(spacing: 8) {
                if let icon = row.icon, !icon.isEmpty { WikiIconView(icon: icon, controller: controller, size: 15) }
                Text(verbatim: row.displayTitle).lineLimit(1)
                Spacer(minLength: 4)
                if let range {
                    Text(verbatim: range).font(.caption).foregroundStyle(.secondary).monospacedDigit()
                }
            }
            .frame(minHeight: 40)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("timeline-row-\(row.id)")
    }

    @ViewBuilder
    private func agenda(_ model: WikiDatabaseModel, database: WikiDatabase) -> some View {
        HStack {
            Button { Task { await model.shiftMonth(-1) } } label: { Image(systemName: "chevron.left").frame(width: 44, height: 36) }
                .accessibilityLabel("前の月")
            Spacer()
            Text(verbatim: WikiDb.monthHeading(model.month, locale: UILanguage.shared.locale)).font(.headline)
            Spacer()
            Button { Task { await model.shiftMonth(1) } } label: { Image(systemName: "chevron.right").frame(width: 44, height: 36) }
                .accessibilityLabel("次の月")
        }
        .buttonStyle(.borderless)
        .listRowSeparator(.hidden)
        if let prop = model.datePropOfView {
            let bounds = WikiDb.monthBounds(model.month)
            let days = WikiDb.agenda(rows: model.rows, prop: prop, from: bounds.start, to: bounds.end, zone: .current)
            let byId = Dictionary(model.rows.map { ($0.id, $0) }, uniquingKeysWith: { a, _ in a })
            if days.isEmpty && !model.loading {
                Text("この月の行はありません").font(.subheadline).foregroundStyle(.secondary).listRowSeparator(.hidden)
            }
            ForEach(days) { day in
                Section {
                    ForEach(day.entries) { entry in
                        if let row = byId[entry.rowId] {
                            Button { onOpenPage(row.id) } label: {
                                HStack(spacing: 8) {
                                    if let icon = row.icon, !icon.isEmpty { WikiIconView(icon: icon, controller: controller, size: 15) }
                                    Text(verbatim: row.displayTitle).lineLimit(1)
                                    Spacer(minLength: 4)
                                    if entry.multiDay {
                                        Text(verbatim: WikiDb.rangeLabel(entry)).font(.caption).foregroundStyle(.secondary).monospacedDigit()
                                    } else if let value = DbDateValue(WikiDb.value(prop, row)), value.time,
                                              let time = WikiDb.timeLabel(value.start, locale: UILanguage.shared.locale) {
                                        Text(verbatim: time).font(.caption).foregroundStyle(.secondary).monospacedDigit()
                                    }
                                }
                                .frame(minHeight: 40)
                                .contentShape(Rectangle())
                            }
                            .buttonStyle(.plain)
                        }
                    }
                } header: {
                    Text(verbatim: WikiDb.dayHeading(day.day, locale: UILanguage.shared.locale))
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(day.day == WikiDb.iso(Date(), zone: .current) ? Color.accentColor : Color.secondary)
                }
            }
        } else {
            Text("このカレンダーの日付のプロパティがありません。パソコンでビューを設定してください。")
                .font(.subheadline).foregroundStyle(.secondary).listRowSeparator(.hidden)
        }
    }
}

/// A row as a card: its icon and title, then up to three properties of the view (§5.5).
struct WikiDbCard: View {
    @Bindable var controller: AppController
    let row: DbRow
    let fields: [WikiDb.CardField]
    /// A board card with a ⋯ next to it has no chevron.
    var chevron = true

    var body: some View {
        VStack(alignment: .leading, spacing: 5) {
            HStack(spacing: 8) {
                if let icon = row.icon, !icon.isEmpty { WikiIconView(icon: icon, controller: controller, size: 16) }
                Text(verbatim: row.displayTitle).font(.body.weight(.semibold)).lineLimit(2)
                Spacer(minLength: 0)
                if chevron { Image(systemName: "chevron.right").font(.caption).foregroundStyle(.tertiary) }
            }
            ForEach(fields) { field in
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(verbatim: field.prop.displayName)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                        .frame(width: 88, alignment: .leading)
                    if !field.options.isEmpty {
                        HStack(spacing: 4) { ForEach(field.options) { DbOptionChip(option: $0) } }
                    } else if let symbol = field.symbol {
                        HStack(alignment: .firstTextBaseline, spacing: 3) {
                            Image(systemName: symbol).font(.caption).foregroundStyle(.secondary).accessibilityHidden(true)
                            Text(verbatim: field.text).lineLimit(2)
                        }
                        .font(.subheadline)
                    } else {
                        Text(verbatim: field.text).font(.subheadline).lineLimit(2)
                    }
                }
            }
        }
        .padding(.vertical, 6)
        .contentShape(Rectangle())
        .accessibilityElement(children: .combine)
    }
}

/// A group's header (M148): its label — the option's chip, the person with their face, オン / オフ, a day / week / month,
/// 「なし」 — and its count; a tap closes or opens the section when it may close (not a board's column).
struct WikiDbGroupHeader: View {
    @Bindable var controller: AppController
    let prop: DbProperty
    let key: String
    let unit: String?
    let count: Int
    let collapsible: Bool
    let closed: Bool
    let names: WikiDb.Names
    let onToggle: () -> Void

    private var name: String { WikiDb.groupName(prop, key: key, unit: unit, names: names, locale: UILanguage.shared.locale) }

    var body: some View {
        if collapsible {
            Button(action: onToggle) { label }
                .buttonStyle(.plain)
                .accessibilityLabel(Text(verbatim: name + tr("、") + tr("\(count) 件")))
                .accessibilityValue(closed ? tr("閉じています") : tr("開いています"))
                .accessibilityHint(closed ? tr("開く") : tr("閉じる"))
        } else {
            label
                .accessibilityElement(children: .ignore)
                .accessibilityLabel(Text(verbatim: name + tr("、") + tr("\(count) 件")))
                .accessibilityAddTraits(.isHeader)
        }
    }

    private var label: some View {
        HStack(spacing: 8) {
            if collapsible {
                Image(systemName: closed ? "chevron.right" : "chevron.down")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(.secondary)
                    .frame(width: 14)
            }
            if let option = WikiDb.groupOption(prop, key: key) {
                DbOptionChip(option: option)
            } else if key != WikiDb.noneGroup, ["person", "created_by", "updated_by"].contains(prop.type) {
                AvatarView(id: key, name: name, size: 20)
                Text(verbatim: name).font(.subheadline.weight(.semibold)).foregroundStyle(.primary).lineLimit(1)
            } else if prop.type == "checkbox" {
                Image(systemName: key == "true" ? "checkmark.square.fill" : "square").foregroundStyle(.secondary)
                Text(verbatim: name).font(.subheadline.weight(.semibold)).foregroundStyle(.primary)
            } else {
                Text(verbatim: name).font(.subheadline.weight(.semibold))
                    .foregroundStyle(key == WikiDb.noneGroup ? Color.secondary : Color.primary).lineLimit(1)
            }
            Text(verbatim: "\(count)").font(.caption).foregroundStyle(.secondary).monospacedDigit()
            Spacer(minLength: 0)
        }
        .frame(minHeight: 30)
        .contentShape(Rectangle())
        .textCase(nil)
    }
}

/// A gallery card (M148): the row's picture (or a plain box), its icon and title, up to two properties.
struct WikiDbGalleryCard: View {
    @Bindable var controller: AppController
    let row: DbRow
    let covers: Bool
    let fields: [WikiDb.CardField]

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if covers {
                Color.secondary.opacity(0.1)
                    .aspectRatio(4 / 3, contentMode: .fit)
                    .overlay {
                        if let cover = row.cover {
                            DbCoverImage(cover: cover, controller: controller)
                        } else if let icon = row.icon, !icon.isEmpty {
                            WikiIconView(icon: icon, controller: controller, size: 28)
                        } else {
                            Image(systemName: "doc.text").font(.title2).foregroundStyle(.tertiary)
                        }
                    }
                    .clipped()
            }
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 6) {
                    if let icon = row.icon, !icon.isEmpty { WikiIconView(icon: icon, controller: controller, size: 14) }
                    Text(verbatim: row.displayTitle).font(.subheadline.weight(.semibold)).lineLimit(2).multilineTextAlignment(.leading)
                    Spacer(minLength: 0)
                }
                ForEach(fields) { field in
                    if !field.options.isEmpty {
                        HStack(spacing: 4) { ForEach(field.options.prefix(2)) { DbOptionChip(option: $0) } }
                    } else {
                        Text(verbatim: field.text).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                    }
                }
            }
            .padding(8)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 10))
        .clipShape(RoundedRectangle(cornerRadius: 10))
        .contentShape(RoundedRectangle(cornerRadius: 10))
        .accessibilityElement(children: .combine)
    }
}

/// A gallery card's picture: the attachment's thumbnail (authenticated, as other images), else the file itself.
struct DbCoverImage: View {
    let cover: DbRowCover
    @Bindable var controller: AppController
    @State private var loader = AttachmentImageLoader()

    var body: some View {
        Group {
            if let image = loader.image, image.size.height > 0 {
                // M157: a page cover is cut at its saved height (a body image in the middle, offset 50).
                CoverCrop(aspect: image.size.width / image.size.height, offset: cover.offset) {
                    Image(uiImage: image).resizable()
                }
            } else if loader.failed {
                Image(systemName: "photo").font(.title2).foregroundStyle(.tertiary)
            } else {
                ProgressView()
            }
        }
        .accessibilityHidden(true)
        .task(id: cover.attachmentId) {
            await loader.load {
                guard let api = controller.api else { throw URLError(.notConnectedToInternet) }
                do {
                    return try await api.fetchData(cover.path, maxBytes: ApiClient.maxImageBytes)
                } catch ApiError.api(_, let code, _) where code == "thumbnail_not_found" && cover.thumbnail {
                    return try await api.fetchData(DbRowCover(attachmentId: cover.attachmentId, thumbnail: false).path, maxBytes: ApiClient.maxImageBytes)
                }
            }
        }
    }
}

// MARK: a row's properties

/// A cell being edited (one sheet at a time).
private struct DbEditTarget: Identifiable {
    let prop: DbProperty
    var id: String { prop.id }
}

/// The row page's form (§5.5): each property with its value, a tap opens its editor (read only for viewers and for
/// the computed ones); the rows linking here (`referenced_by`). `wiki.page.updated` (props) reads it again.
struct WikiRowPropertiesView: View {
    @Bindable var controller: AppController
    let hub: WikiHub
    let rowId: String
    let refresh: Int
    let onOpenPage: (String) -> Void
    @State private var model: WikiRowModel?
    @State private var editing: DbEditTarget?
    /// M229: a files cell's file tapped (opened as the page's file blocks are).
    @State private var openedFile: PageFileTarget?

    var body: some View {
        Group {
            if let model, let detail = model.detail {
                form(model, detail: detail)
            } else if let failure = model?.failure {
                Text(failure).font(.footnote).foregroundStyle(.secondary)
            } else {
                ProgressView().frame(maxWidth: .infinity)
            }
        }
        .onAppear {
            if model == nil {
                let next = WikiRowModel(rowId: rowId, api: controller.api, store: controller.store)
                model = next
                Task { await next.load() }
            }
        }
        .onChange(of: refresh) { _, _ in Task { await model?.load() } }
        .onChange(of: hub.propsSignal[rowId.lowercased()]) { _, _ in Task { await model?.load() } }
        .onChange(of: hub.reconnects) { _, _ in Task { await model?.load() } }
        .sheet(item: $editing) { target in
            if let model {
                if target.prop.type == "files" {
                    WikiFilesEditor(controller: controller, model: model, prop: target.prop)
                } else {
                    WikiCellEditor(controller: controller, model: model, prop: target.prop, isTemplate: hub.item(rowId)?.isTemplate == true)
                }
            }
        }
        .pageFileViewer($openedFile, controller: controller)
    }

    private func open(_ file: DbFileRef) {
        Task { if let target = await PageFileTarget.open(file.id, controller: controller) { openedFile = target } }
    }

    private func names(_ id: String) -> String {
        let store = controller.store
        return store.users[id]?.displayName ?? (store.me?.id == id ? store.me?.displayName : nil) ?? tr("メンバー")
    }

    private func form(_ model: WikiRowModel, detail: DbRowDetail) -> some View {
        let rights = model.rights
        let refs = model.refs
        let props = detail.database.properties.filter { $0.type != "title" }
        return VStack(alignment: .leading, spacing: 0) {
            if props.isEmpty {
                Text("プロパティはまだありません").font(.footnote).foregroundStyle(.secondary)
            }
            ForEach(props) { prop in
                propertyRow(model, prop: prop, row: detail.row, refs: refs, rights: rights)
                Divider()
            }
            ForEach(Array(detail.referencedBy.enumerated()), id: \.offset) { _, group in
                VStack(alignment: .leading, spacing: 4) {
                    Text("\(group.databaseTitle.isEmpty ? tr("無題") : group.databaseTitle) の \(group.propName.isEmpty ? tr("リレーション") : group.propName)")
                        .font(.caption).foregroundStyle(.secondary)
                    WrapChips(refs: group.rows, hidden: false, controller: controller, onOpen: onOpenPage)
                }
                .padding(.vertical, 8)
                Divider()
            }
        }
    }

    @ViewBuilder
    private func propertyRow(_ model: WikiRowModel, prop: DbProperty, row: DbRow, refs: [String: DbRowRef], rights: DbRights) -> some View {
        // M157 (WIKI.md §33.4): a locked row keeps its values (the server refuses them); its database's lock does not.
        let editable = rights.editCells && DbRights.isEditable(prop) && hub.item(rowId)?.locked != true
        let name = Label(prop.displayName, systemImage: Self.symbol(prop.kind))
            .font(.subheadline)
            .foregroundStyle(.secondary)
            .lineLimit(1)
            .frame(width: 120, alignment: .leading)
        if prop.type == "checkbox" {
            HStack(spacing: 10) {
                name
                Toggle(isOn: Binding(get: { WikiDb.isChecked(prop, row) }, set: { on in write(model, prop, WikiDb.encodeCheckbox(on)) })) {
                    Text(verbatim: prop.displayName)
                }
                .labelsHidden()
                .fixedSize()
                .disabled(!editable)
                Spacer(minLength: 0)
            }
            .padding(.vertical, 6)
        } else {
            // The whole line opens the editor (chips of linked rows inside open those rows).
            Button { if editable { editing = DbEditTarget(prop: prop) } } label: {
                HStack(alignment: .firstTextBaseline, spacing: 10) {
                    name
                    valueView(prop, row: row, refs: refs)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    if model.writing.contains(prop.id) { ProgressView().controlSize(.mini) }
                }
                .frame(minHeight: 30)
                .padding(.vertical, 6)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .disabled(!editable && prop.type != "url" && prop.type != "relation" && prop.type != "files")
            .accessibilityLabel(Text(verbatim: prop.displayName + tr("、") + WikiDb.text(prop, row, refs: refs, names: names)))
            .accessibilityHint(editable ? tr("値を編集") : "")
        }
    }

    @ViewBuilder
    private func valueView(_ prop: DbProperty, row: DbRow, refs: [String: DbRowRef]) -> some View {
        let text = WikiDb.text(prop, row, refs: refs, names: names, locale: UILanguage.shared.locale)
        switch prop.type {
        case "select", "multi_select":
            let options = WikiDb.options(prop, row)
            if options.isEmpty { empty } else { HStack(spacing: 4) { ForEach(options) { DbOptionChip(option: $0) } } }
        case "relation":
            let ids = WikiDb.strings(WikiDb.value(prop, row))
            if ids.isEmpty && !row.hiddenRelations.contains(prop.id) {
                empty
            } else {
                WrapChips(refs: ids.map { refs[$0] ?? DbRowRef(id: $0, databaseId: "", title: "", icon: nil) },
                          hidden: row.hiddenRelations.contains(prop.id), controller: controller, onOpen: onOpenPage)
            }
        case "url":
            if let url = URL(string: text), !text.isEmpty, ["http", "https"].contains(url.scheme?.lowercased() ?? "") {
                Link(destination: url) { Text(verbatim: text).lineLimit(1) }
            } else if text.isEmpty { empty } else { Text(verbatim: text) }
        // M229 (WIKI.md §34.16.3)
        case "unique_id":
            if text.isEmpty { empty } else { DbUniqueIdText(text: text) }
        case "files":
            let files = WikiDb.filesOf(prop, row)
            if files.isEmpty { empty } else { DbFileChips(files: files, controller: controller, onOpen: open) }
        case "rollup":
            if let rolled = WikiDb.rollupOf(prop, row) { DbRollupValueView(prop: prop, rolled: rolled) } else { empty }
        default:
            if text.isEmpty { empty } else { Text(verbatim: text).font(.subheadline).fixedSize(horizontal: false, vertical: true) }
        }
    }

    private var empty: some View { Text("空").font(.subheadline).foregroundStyle(.tertiary) }

    private func write(_ model: WikiRowModel, _ prop: DbProperty, _ value: JSONValue) {
        Task {
            do { try await model.set(prop.id, value) } catch { controller.error = controller.describe(error) }
        }
    }

    static func symbol(_ type: String) -> String {
        switch type {
        case "text": "text.alignleft"
        case "number": "number"
        case "select": "chevron.down.circle"
        case "multi_select": "list.bullet"
        case "date": "calendar"
        case "person", "created_by", "updated_by": "person"
        case "checkbox": "checkmark.square"
        case "url": "link"
        case "relation": "arrow.up.right"
        case "created_time", "updated_time": "clock"
        // M229 (the desktop's Σ, fingerprint, clip and dotted ring)
        case "rollup": "sum"
        case "unique_id": "touchid"
        case "files": "paperclip"
        case "status": "circle.dashed"
        default: "textformat"
        }
    }
}

/// Linked rows as chips (a tap opens the row), and the one 「アクセスできないページ」 when some are not mine to read.
struct WrapChips: View {
    let refs: [DbRowRef]
    let hidden: Bool
    @Bindable var controller: AppController
    let onOpen: (String) -> Void

    var body: some View {
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 4) { chips }
            VStack(alignment: .leading, spacing: 4) { chips }
        }
    }

    @ViewBuilder
    private var chips: some View {
        ForEach(refs) { ref in
            Button { onOpen(ref.id) } label: {
                HStack(spacing: 3) {
                    WikiIconView(icon: ref.icon, controller: controller, size: 12, kind: "row")
                    Text(verbatim: ref.displayTitle).lineLimit(1)
                }
                .font(.caption)
                .padding(.horizontal, 7)
                .padding(.vertical, 3)
                .background(Color.accentColor.opacity(0.12), in: Capsule())
            }
            .buttonStyle(.plain)
        }
        if hidden { DbHiddenRowsChip() }
    }
}

// MARK: the editors (one per type)

/// The editor of one cell, in a sheet: text, number, select / multi-select, date (with an end and a time), person,
/// URL, relation (the candidates of the related database I can read). Saving writes the cell (one op id, retried).
struct WikiCellEditor: View {
    @Bindable var controller: AppController
    let model: WikiRowModel
    let prop: DbProperty
    /// M146: a row template's date may be 「今日」 and its people 「自分」 (put in when a row is made from it).
    var isTemplate = false
    @Environment(\.dismiss) private var dismiss
    @State private var text = ""
    @State private var invalid = false
    @State private var chosen: [String] = []
    @State private var start = Date()
    @State private var end = Date()
    @State private var hasEnd = false
    @State private var timed = false
    @State private var query = ""
    @State private var found: [DbRowRef]?
    @State private var started = false

    private var row: DbRow? { model.detail?.row }

    var body: some View {
        NavigationStack {
            Form { editor }
                .navigationTitle(Text(verbatim: prop.displayName))
                .navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) { Button("キャンセル") { dismiss() } }
                    if prop.type != "select" {
                        ToolbarItem(placement: .confirmationAction) { Button("保存") { save() }.accessibilityIdentifier("wiki-cell-save") }
                    }
                }
        }
        .presentationDetents(prop.type == "text" || prop.type == "url" || prop.type == "number" ? [.medium, .large] : [.large])
        .presentationBackground(Color(.systemGroupedBackground))  // solid, not iOS 26's glass (MOBILE_POLISH.md C4)
        .onAppear(perform: prepare)
    }

    private func prepare() {
        guard !started, let row else { return }
        started = true
        let value = WikiDb.value(prop, row)
        switch prop.type {
        case "number": text = WikiDb.numberInput(value, format: prop.numberFormat)
        case "multi_select", "person", "relation": chosen = WikiDb.strings(value)
        case "select": chosen = [value?.stringValue].compactMap { $0 }
        case "date":
            let date = DbDateValue(value)
            start = WikiDb.pickerDate(date?.start) ?? Calendar.current.startOfDay(for: Date()).addingTimeInterval(9 * 3600)
            end = WikiDb.pickerDate(date?.end) ?? start
            hasEnd = date?.end != nil
            timed = date?.time ?? false
        default: text = value?.stringValue ?? ""
        }
    }

    @ViewBuilder
    private var editor: some View {
        switch prop.type {
        case "text":
            TextField("値", text: $text, axis: .vertical).lineLimit(3...10)
        case "url":
            TextField("https://", text: $text).keyboardType(.URL).textInputAutocapitalization(.never).autocorrectionDisabled()
        case "number":
            Section {
                TextField("数", text: $text).keyboardType(.numbersAndPunctuation)
            } footer: {
                if invalid { Text("数を入力してください").foregroundStyle(.red) }
                else if prop.numberFormat == "percent" { Text("パーセントの値を入力します（50 は 50 パーセント）") }
            }
        case "select": selectEditor
        case "multi_select": multiEditor
        case "date": dateEditor
        case "person": personEditor
        case "relation": relationEditor
        default:
            Text("この値は自動で決まります").foregroundStyle(.secondary)
        }
    }

    @ViewBuilder
    private var selectEditor: some View {
        Section {
            Button { write(WikiDb.encodeSelect(nil)) } label: {
                HStack { Text("なし").foregroundStyle(.secondary); Spacer(); if chosen.isEmpty { Image(systemName: "checkmark") } }
            }
            if !prop.isStatus { optionButtons(prop.options) }
        } footer: {
            if prop.options.isEmpty { Text("選択肢がありません（パソコンでフルアクセスの人が作れます）") }
        }
        // M229: a status's options under their groups (未着手・進行中・完了).
        if prop.isStatus {
            ForEach(WikiDb.statusSections(prop), id: \.group) { section in
                Section {
                    optionButtons(section.options)
                } header: {
                    Label { Text(verbatim: WikiDb.statusGroupName(section.group)) } icon: { DbStatusMark(group: section.group) }
                }
            }
        }
    }

    private func optionButtons(_ options: [DbOption]) -> some View {
        ForEach(options) { option in
            Button { write(WikiDb.encodeSelect(option.id)) } label: {
                HStack { DbOptionChip(option: option); Spacer(); if chosen.contains(option.id) { Image(systemName: "checkmark") } }
            }
            .foregroundStyle(.primary)
        }
    }

    private var multiEditor: some View {
        Section {
            ForEach(prop.options) { option in
                Button { toggle(option.id) } label: {
                    HStack { DbOptionChip(option: option); Spacer(); if chosen.contains(option.id) { Image(systemName: "checkmark") } }
                }
                .foregroundStyle(.primary)
            }
        } footer: {
            if prop.options.isEmpty { Text("選択肢がありません（パソコンでフルアクセスの人が作れます）") }
        }
    }

    @ViewBuilder
    private var dateEditor: some View {
        Section {
            DatePicker(hasEnd ? "開始日" : "日付", selection: $start, displayedComponents: timed ? [.date, .hourAndMinute] : [.date])
            if hasEnd {
                DatePicker("終了日", selection: $end, in: start..., displayedComponents: timed ? [.date, .hourAndMinute] : [.date])
            }
            Toggle("終了日", isOn: $hasEnd)
            Toggle("時刻を含める", isOn: $timed)
        }
        Section {
            Button("今日") { start = Calendar.current.startOfDay(for: Date()).addingTimeInterval(9 * 3600) }
            if isTemplate {
                Button("今日（行を作る日）") { write(WikiDb.todayValue) }
            }
            Button("消す", role: .destructive) { write(.null) }
        } footer: {
            if isTemplate, let row, WikiDb.isToday(WikiDb.value(prop, row)) {
                Text("今は「今日（行を作る日）」です。")
            }
        }
    }

    private var people: [UserPublic] {
        let store = controller.store
        let needle = WikiText.fold(query.trimmingCharacters(in: .whitespaces))
        return store.users.values
            .filter { $0.role != "bot" && $0.deactivatedAt == nil }
            .filter { needle.isEmpty || WikiText.fold($0.displayName).contains(needle) || WikiText.fold($0.username).contains(needle) }
            .sorted { $0.displayName.localizedStandardCompare($1.displayName) == .orderedAscending }
    }

    @ViewBuilder
    private var personEditor: some View {
        Section {
            TextField("人を探す", text: $query).autocorrectionDisabled().textInputAutocapitalization(.never)
        }
        if isTemplate {
            Section {
                Button { toggle(WikiDb.meToken) } label: {
                    HStack { Text("自分（行を作る人）"); Spacer(); if chosen.contains(WikiDb.meToken) { Image(systemName: "checkmark") } }
                }
                .foregroundStyle(.primary)
            }
        }
        Section {
            ForEach(people.prefix(80)) { user in
                Button { toggle(user.id) } label: {
                    HStack(spacing: 10) {
                        AvatarView(id: user.id, name: user.displayName, size: 26)
                        Text(verbatim: user.displayName)
                        Spacer()
                        if chosen.contains(user.id) { Image(systemName: "checkmark") }
                    }
                }
                .foregroundStyle(.primary)
            }
            // A chosen person no longer listed (deactivated): still shown, so they can be removed.
            ForEach(chosen.filter { id in id != WikiDb.meToken && !people.contains { $0.id == id } }, id: \.self) { id in
                Button { toggle(id) } label: {
                    HStack { Text(verbatim: controller.store.users[id]?.displayName ?? tr("メンバー")); Spacer(); Image(systemName: "checkmark") }
                }
                .foregroundStyle(.primary)
            }
        }
    }

    @ViewBuilder
    private var relationEditor: some View {
        let refs = model.refs
        if prop.relation?.databaseId == nil {
            Text("相手のデータベースを読めません").foregroundStyle(.secondary)
        } else {
            Section {
                ForEach(chosen, id: \.self) { id in
                    HStack {
                        Text(verbatim: refs[id]?.displayTitle ?? tr("無題"))
                        Spacer()
                        Button { toggle(id) } label: { Image(systemName: "xmark.circle.fill").foregroundStyle(.secondary) }
                            .buttonStyle(.borderless)
                            .accessibilityLabel("外す")
                    }
                }
                if let row, row.hiddenRelations.contains(prop.id) { DbHiddenRowsChip() }
                if chosen.isEmpty && !(row?.hiddenRelations.contains(prop.id) ?? false) {
                    Text("つながっている行はありません").foregroundStyle(.secondary)
                }
            } header: {
                Text(verbatim: prop.relation?.databaseTitle ?? "")
            }
            Section {
                TextField("行を探す", text: $query).autocorrectionDisabled().textInputAutocapitalization(.never)
                if let found {
                    if found.isEmpty { Text("読める行が見つかりません").foregroundStyle(.secondary) }
                    ForEach(found) { ref in
                        Button {
                            model.remember(ref)
                            toggle(ref.id)
                        } label: {
                            HStack(spacing: 8) {
                                WikiIconView(icon: ref.icon, controller: controller, size: 14, kind: "row")
                                Text(verbatim: ref.displayTitle)
                                Spacer()
                                if chosen.contains(ref.id) { Image(systemName: "checkmark") }
                            }
                        }
                        .foregroundStyle(.primary)
                    }
                } else {
                    ProgressView()
                }
            }
            .task(id: query) {
                try? await Task.sleep(nanoseconds: 200_000_000)
                guard !Task.isCancelled else { return }
                found = await model.candidates(prop, q: query)
            }
        }
    }

    private func toggle(_ id: String) {
        if let index = chosen.firstIndex(of: id) { chosen.remove(at: index) } else { chosen.append(id) }
    }

    private func save() {
        switch prop.type {
        case "text", "url", "title": write(WikiDb.encodeText(text, type: prop.type))
        case "number":
            guard let value = WikiDb.encodeNumber(text, format: prop.numberFormat) else {
                invalid = true
                return
            }
            write(value)
        case "multi_select", "person": write(WikiDb.encodeIds(chosen))
        case "relation": write(WikiDb.encodeRelation(chosen))
        case "date": write(WikiDb.encodeDate(start: start, end: hasEnd ? end : nil, time: timed))
        default: dismiss()
        }
    }

    private func write(_ value: JSONValue) {
        let model = model
        let controller = controller
        let id = prop.id
        dismiss()
        Task {
            do { try await model.set(id, value) } catch { controller.error = controller.describe(error) }
        }
    }
}
