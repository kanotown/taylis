import SwiftUI

/// M225 (docs/WIKI.md §34.3-7): a database's filter, sort and search on the phone, on the spot (DbQueryRules) — the bar
/// over the rows (🔍 and 「絞り込み・並べ替え」) and the sheet that edits them. Nothing here is saved: the views are set
/// on a computer (§34.1 G); the server filters, searches and calculates.

/// The bar over the rows: the search in the view (sent once typing stops), the filter and sort button with the number
/// of conditions changed here, and while they apply 「元に戻す」 and, for editors of an unlocked database, 「ビューを保存」
/// (only the filter and sort go into the view, as on Android).
struct WikiDbQueryBar: View {
    let model: WikiDatabaseModel
    @Binding var searchText: String
    let onEdit: () -> Void
    /// A failed save is said by the screen.
    var onError: (Error) -> Void = { _ in }
    @State private var saving = false

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 8) {
                HStack(spacing: 6) {
                    Image(systemName: "magnifyingglass").foregroundStyle(.secondary).accessibilityHidden(true)
                    TextField("このビューを検索", text: $searchText)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .submitLabel(.search)
                        .accessibilityIdentifier("wiki-db-search")
                    if !searchText.isEmpty {
                        Button { searchText = "" } label: { Image(systemName: "xmark.circle.fill").foregroundStyle(.secondary) }
                            .buttonStyle(.borderless)
                            .accessibilityLabel("検索を消す")
                    }
                }
                .padding(.horizontal, 8)
                .padding(.vertical, 6)
                .background(Color(.tertiarySystemFill), in: RoundedRectangle(cornerRadius: 8))
                Button(action: onEdit) {
                    HStack(spacing: 3) {
                        Image(systemName: model.draft != nil ? "line.3.horizontal.decrease.circle.fill" : "line.3.horizontal.decrease.circle")
                        if model.draftSize > 0 { Text("\(model.draftSize)").font(.caption.monospacedDigit()) }
                    }
                    .font(.title3)
                    .frame(minWidth: 36, minHeight: 36)
                }
                .buttonStyle(.borderless)
                .accessibilityLabel("絞り込み・並べ替え")
                .accessibilityIdentifier("wiki-db-query")
            }
            if model.draft != nil {
                VStack(alignment: .leading, spacing: 4) {
                    Text("この画面だけの絞り込み・並べ替えです（保存されません）").font(.caption).foregroundStyle(.secondary)
                    HStack(spacing: 16) {
                        Button("元に戻す") { Task { await model.apply(nil) } }
                        if model.canSaveView {
                            Button("ビューを保存") { Task { await save() } }
                                .disabled(saving)
                                .accessibilityIdentifier("wiki-db-save-view")
                        }
                        Spacer(minLength: 0)
                    }
                    .font(.caption.weight(.semibold))
                    .buttonStyle(.borderless)
                }
            }
        }
    }
}

extension WikiDbQueryBar {
    private func save() async {
        saving = true
        defer { saving = false }
        do { try await model.saveView() } catch { onError(error) }
    }
}

/// The view's calculations under a table's rows (read only: chosen on a computer), one line each: 「点数：合計 112.8」.
struct WikiDbAggregatesView: View {
    let lines: [String]

    var body: some View {
        if !lines.isEmpty {
            VStack(alignment: .center, spacing: 2) {
                ForEach(Array(lines.enumerated()), id: \.offset) { _, line in
                    Text(verbatim: line).font(.caption.monospacedDigit()).foregroundStyle(.secondary).lineLimit(1)
                }
            }
            .frame(maxWidth: .infinity, alignment: .center)
            .accessibilityElement(children: .combine)
            .accessibilityLabel(Text("計算"))
        }
    }
}

// MARK: the sheet

/// What the sheet edits: the draft with ids, so rows can be added and removed while they are edited.
private struct EditedCondition: Identifiable {
    let id = UUID()
    var condition: DbFilterCondition
}

private struct EditedGroup: Identifiable {
    let id = UUID()
    var combinator: String
    var conditions: [EditedCondition]
}

private struct EditedSort: Identifiable {
    let id = UUID()
    var key: DbSortKey
}

/// 「絞り込み・並べ替え」: conditions (property, operator, value), groups of them inside (one level, each 「すべて /
/// どれか」), at most 20 in all; a date as a day or counted from today (「今日」「今週」「過去 n 日」…); up to 5 sorts.
/// 「適用」 reads the rows again with them; 「ビューの設定に戻す」 starts again from the saved view.
struct WikiDbQuerySheet: View {
    @Bindable var controller: AppController
    let model: WikiDatabaseModel
    let database: WikiDatabase
    @Environment(\.dismiss) private var dismiss
    @State private var combinator: String
    @State private var conditions: [EditedCondition]
    @State private var groups: [EditedGroup]
    @State private var sorts: [EditedSort]
    /// Titles of the rows chosen for a relation condition here.
    @State private var titles: [String: String] = [:]

    init(controller: AppController, model: WikiDatabaseModel, database: WikiDatabase) {
        self.controller = controller
        self.model = model
        self.database = database
        let start = model.draft ?? DbQueryDraft.of(model.view)
        _combinator = State(initialValue: start.filter.combinator)
        _conditions = State(initialValue: start.filter.conditions.map { EditedCondition(condition: $0) })
        _groups = State(initialValue: start.filter.groups.map { group in
            EditedGroup(combinator: group.combinator, conditions: group.conditions.map { EditedCondition(condition: $0) })
        })
        _sorts = State(initialValue: start.sort.map { EditedSort(key: $0) })
    }

    private var draft: DbQueryDraft {
        DbQueryDraft(filter: DbFilter(combinator: combinator, conditions: conditions.map(\.condition),
                                      groups: groups.map { DbFilterSubGroup(combinator: $0.combinator, conditions: $0.conditions.map(\.condition)) }),
                     sort: sorts.map(\.key))
    }

    private func load(_ start: DbQueryDraft) {
        combinator = start.filter.combinator
        conditions = start.filter.conditions.map { EditedCondition(condition: $0) }
        groups = start.filter.groups.map { group in
            EditedGroup(combinator: group.combinator, conditions: group.conditions.map { EditedCondition(condition: $0) })
        }
        sorts = start.sort.map { EditedSort(key: $0) }
    }

    var body: some View {
        let props = DbQueryRules.filterable(database)
        let filter = draft.filter
        let calendar = model.view?.isCalendar == true
        NavigationStack {
            Form {
                Section {
                    if conditions.count + groups.count > 1 { combinatorPicker($combinator) }
                    ForEach($conditions) { $entry in
                        conditionRow($entry.condition, props: props) { conditions.removeAll { $0.id == entry.id } }
                    }
                    if filter.size == 0 && groups.isEmpty {
                        Text("絞り込みはありません").foregroundStyle(.secondary)
                    }
                    addMenu(props: props, disabled: !DbQueryRules.canAdd(filter)) { conditions.append(EditedCondition(condition: $0)) }
                } header: {
                    Text("絞り込み")
                }
                ForEach($groups) { $group in
                    Section {
                        if group.conditions.count > 1 { combinatorPicker($group.combinator) }
                        ForEach($group.conditions) { $entry in
                            conditionRow($entry.condition, props: props) { $group.conditions.wrappedValue.removeAll { $0.id == entry.id } }
                        }
                        addMenu(props: props, disabled: !DbQueryRules.canAdd(filter)) {
                            $group.conditions.wrappedValue.append(EditedCondition(condition: $0))
                        }
                    } header: {
                        HStack {
                            Text("グループ")
                            Spacer()
                            Button(role: .destructive) { groups.removeAll { $0.id == group.id } } label: {
                                Image(systemName: "trash")
                            }
                            .accessibilityLabel("グループを削除")
                        }
                    }
                }
                Section {
                    Menu {
                        ForEach(props) { prop in
                            Button(prop.displayName) {
                                groups.append(EditedGroup(combinator: "or", conditions: [EditedCondition(condition: DbQueryRules.newCondition(prop))]))
                            }
                        }
                    } label: {
                        Label("グループを追加", systemImage: "plus.rectangle.on.rectangle")
                    }
                    .disabled(!DbQueryRules.canAddGroup(filter) || props.isEmpty)
                } footer: {
                    if !DbQueryRules.canAdd(filter) { Text("条件は全部で \(DbQueryRules.maxConditions) 個までです") }
                }
                if !calendar { sortSection() }
                Section {
                    Button("ビューの設定に戻す", systemImage: "arrow.uturn.backward") { load(DbQueryDraft.of(model.view)) }
                } footer: {
                    Text("ここでの絞り込みと並べ替えは、この画面で見るためのもので、ほかの人には影響しません。編集できる人は「ビューを保存」でビューに保存できます（ほかの設定はパソコンで）。")
                }
            }
            .navigationTitle("絞り込み・並べ替え")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("キャンセル") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("適用") {
                        let next = draft
                        dismiss()
                        Task { await model.apply(next) }
                    }
                    .accessibilityIdentifier("wiki-db-query-apply")
                }
            }
        }
        .presentationDetents([.large])
        .presentationBackground(Color(.systemGroupedBackground))  // solid, not iOS 26's glass (MOBILE_POLISH.md C4)
    }

    private func combinatorPicker(_ value: Binding<String>) -> some View {
        Picker("条件", selection: value) {
            Text("すべてに当てはまる").tag("and")
            Text("どれかに当てはまる").tag("or")
        }
    }

    private func addMenu(props: [DbProperty], disabled: Bool, add: @escaping (DbFilterCondition) -> Void) -> some View {
        Menu {
            ForEach(props) { prop in
                Button(prop.displayName) { add(DbQueryRules.newCondition(prop)) }
            }
        } label: {
            Label("絞り込みを追加", systemImage: "plus")
        }
        .disabled(disabled || props.isEmpty)
    }

    @ViewBuilder
    private func conditionRow(_ condition: Binding<DbFilterCondition>, props: [DbProperty], onDelete: @escaping () -> Void) -> some View {
        if let prop = database.property(condition.wrappedValue.propId) {
            VStack(alignment: .leading, spacing: 6) {
                HStack(spacing: 4) {
                    Picker("絞り込むプロパティ", selection: Binding(get: { condition.wrappedValue.propId }, set: { id in
                        if let next = database.property(id) { condition.wrappedValue = DbQueryRules.newCondition(next) }
                    })) {
                        ForEach(props) { Text(verbatim: $0.displayName).tag($0.id) }
                    }
                    .labelsHidden()
                    .pickerStyle(.menu)
                    Picker("条件の種類", selection: Binding(get: { condition.wrappedValue.op }, set: { op in
                        condition.wrappedValue = DbQueryRules.withOp(prop, condition.wrappedValue, op: op)
                    })) {
                        ForEach(DbQueryRules.ops(prop), id: \.self) { Text(verbatim: DbQueryRules.opLabel($0)).tag($0) }
                    }
                    .labelsHidden()
                    .pickerStyle(.menu)
                    Spacer(minLength: 0)
                    Button(action: onDelete) {
                        Image(systemName: "minus.circle.fill").foregroundStyle(.red)
                    }
                    .buttonStyle(.borderless)
                    .accessibilityLabel("条件を削除")
                }
                if DbQueryRules.needsValue(condition.wrappedValue.op) {
                    DbFilterValueEditor(controller: controller, model: model, prop: prop, condition: condition, titles: $titles)
                }
            }
            .padding(.vertical, 2)
        }
    }

    @ViewBuilder
    private func sortSection() -> some View {
        let sortable = DbQueryRules.sortable(database)
        Section {
            if sorts.isEmpty { Text("並べ替えはありません（ビューの順）").foregroundStyle(.secondary) }
            ForEach($sorts) { $entry in
                HStack(spacing: 6) {
                    Picker("並べ替えるプロパティ", selection: $entry.key.propId) {
                        ForEach(sortable) { Text(verbatim: $0.displayName).tag($0.id) }
                    }
                    .labelsHidden()
                    .pickerStyle(.menu)
                    Spacer(minLength: 0)
                    Picker("向き", selection: $entry.key.direction) {
                        Text("昇順").tag("asc")
                        Text("降順").tag("desc")
                    }
                    .labelsHidden()
                    .pickerStyle(.segmented)
                    .fixedSize()
                    Button { sorts.removeAll { $0.id == entry.id } } label: {
                        Image(systemName: "minus.circle.fill").foregroundStyle(.red)
                    }
                    .buttonStyle(.borderless)
                    .accessibilityLabel("並べ替えを削除")
                }
            }
            Menu {
                ForEach(sortable.filter { prop in !sorts.contains { $0.key.propId == prop.id } }) { prop in
                    Button(prop.displayName) { sorts.append(EditedSort(key: DbSortKey(propId: prop.id))) }
                }
            } label: {
                Label("並べ替えを追加", systemImage: "plus")
            }
            .disabled(sorts.count >= DbQueryRules.maxSorts || sortable.isEmpty)
        } header: {
            Text("並べ替え")
        }
    }
}

/// A condition's value, by its property's type: text, a number, on / off, an option, a person (「自分」 first), a row of
/// the related database, or a date (a day or counted from today; a period has two).
private struct DbFilterValueEditor: View {
    @Bindable var controller: AppController
    let model: WikiDatabaseModel
    let prop: DbProperty
    @Binding var condition: DbFilterCondition
    @Binding var titles: [String: String]

    var body: some View {
        // M229: a status's 「グループが」 takes one of its three groups; a rollup and a unique ID take their kind's value.
        if DbQueryRules.groupOps.contains(condition.op) {
            Picker("値", selection: Binding(get: { condition.value?.stringValue ?? "todo" }, set: { condition.value = .string($0) })) {
                ForEach(WikiDb.statusGroups, id: \.self) { Text(verbatim: WikiDb.statusGroupName($0)).tag($0) }
            }
        } else {
            valueEditor
        }
    }

    @ViewBuilder
    private var valueEditor: some View {
        switch DbQueryRules.family(prop) {
        case "number":
            DbNumberField(value: $condition.value)
        case "checkbox":
            Picker("値", selection: Binding(get: { condition.value == .bool(false) ? false : true }, set: { condition.value = .bool($0) })) {
                Text("オン").tag(true)
                Text("オフ").tag(false)
            }
            .pickerStyle(.segmented)
        case "select", "multi_select":
            Picker("値", selection: Binding(get: { condition.value?.stringValue ?? "" }, set: { condition.value = .string($0) })) {
                ForEach(prop.options) { Text(verbatim: $0.name).tag($0.id) }
            }
        case "person":
            Picker("値", selection: Binding(get: { condition.value?.stringValue ?? "me" }, set: { condition.value = .string($0) })) {
                Text("自分").tag("me")
                ForEach(people) { user in Text(verbatim: user.displayName).tag(user.id) }
            }
        case "relation":
            NavigationLink {
                DbRelationChoice(model: model, prop: prop) { ref in
                    titles[ref.id] = ref.displayTitle
                    condition.value = .string(ref.id)
                }
            } label: {
                HStack {
                    Text("値")
                    Spacer()
                    Text(verbatim: relationTitle).foregroundStyle(.secondary).lineLimit(1)
                }
            }
        case "date":
            if condition.op == "between" {
                DbDateChoiceEditor(label: tr("開始日"), value: Binding(get: { condition.value?["start"] }, set: { setEnd("start", $0) }))
                DbDateChoiceEditor(label: tr("終了日"), value: Binding(get: { condition.value?["end"] }, set: { setEnd("end", $0) }))
            } else {
                DbDateChoiceEditor(label: tr("値"), value: $condition.value)
            }
        default:
            TextField("値", text: Binding(get: { condition.value?.stringValue ?? "" }, set: { condition.value = .string($0) }))
        }
    }

    /// People who can be chosen (not bots), by name.
    private var people: [UserPublic] {
        controller.store.users.values.filter { $0.role != "bot" && $0.botKind == nil }
            .sorted { $0.displayName.localizedStandardCompare($1.displayName) == .orderedAscending }
    }

    private var relationTitle: String {
        guard let id = condition.value?.stringValue, !id.isEmpty else { return tr("選ぶ") }
        if DbQueryRules.isRestricted(condition.value) { return tr("アクセスできないページ") }
        return titles[id] ?? model.refs[id]?.displayTitle ?? tr("無題")
    }

    private func setEnd(_ key: String, _ value: JSONValue?) {
        var fields: [String: JSONValue] = [:]
        if case .object(let current)? = condition.value { fields = current }
        fields[key] = value ?? .null
        condition.value = .object(fields)
    }
}

/// A number typed in (the text kept while typing: 「1.」 stays as typed).
private struct DbNumberField: View {
    @Binding var value: JSONValue?
    @State private var text = ""

    var body: some View {
        TextField("値", text: $text)
            .keyboardType(.numbersAndPunctuation)
            .onAppear {
                if case .number(let n)? = value { text = n.rounded() == n ? String(Int(n)) : String(n) }
            }
            .onChange(of: text) { _, typed in
                let trimmed = typed.trimmingCharacters(in: .whitespaces)
                value = Double(trimmed).map { .number($0) } ?? .string("")
            }
    }
}

/// A date of a condition: 「日付を指定」 (a day) or one counted from today, its days for 「過去 n 日」「今後 n 日」.
private struct DbDateChoiceEditor: View {
    let label: String
    @Binding var value: JSONValue?

    private static let exact = "exact"

    var body: some View {
        let choice = DbQueryRules.dateChoice(value) ?? .relative("today", days: nil)
        Picker(selection: Binding(get: {
            if case .relative(let kind, _) = choice { return kind }
            return Self.exact
        }, set: { kind in
            if kind == Self.exact {
                value = DbQueryRules.json(.exact(WikiDb.iso(Date(), zone: .current)))
            } else {
                var days: Int? = nil
                if case .relative(_, let had) = choice { days = had }
                value = DbQueryRules.json(.relative(kind, days: DbQueryRules.takesDays(kind) ? (days ?? 7) : nil))
            }
        })) {
            Text("日付を指定").tag(Self.exact)
            ForEach(DbQueryRules.relativeDates, id: \.self) { Text(verbatim: DbQueryRules.relativeLabel($0)).tag($0) }
        } label: {
            Text(verbatim: label)
        }
        switch choice {
        case .exact(let day):
            HStack {
                Spacer(minLength: 0)
                DatePicker(selection: Binding(get: { WikiDb.dayDate(day, zone: .current) ?? Date() },
                                              set: { value = DbQueryRules.json(.exact(WikiDb.iso($0, zone: .current))) }),
                           displayedComponents: .date) {
                    Text(verbatim: label)
                }
                .labelsHidden()
            }
        case .relative(let kind, let days) where DbQueryRules.takesDays(kind):
            Stepper(value: Binding(get: { days ?? 7 }, set: { value = DbQueryRules.json(.relative(kind, days: min(365, max(1, $0)))) }),
                    in: 1...365) {
                Text("\(days ?? 7) 日")
            }
        default:
            EmptyView()
        }
    }
}

/// A row of the related database for a relation condition (`…/candidates`, searched as typed).
private struct DbRelationChoice: View {
    let model: WikiDatabaseModel
    let prop: DbProperty
    let onPick: (DbRowRef) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var query = ""
    @State private var found: [DbRowRef]?

    var body: some View {
        List {
            if let found {
                if found.isEmpty { Text("見つかりません").foregroundStyle(.secondary) }
                ForEach(found) { ref in
                    Button {
                        onPick(ref)
                        dismiss()
                    } label: {
                        Text(verbatim: ref.displayTitle).foregroundStyle(.primary)
                    }
                }
            } else {
                ProgressView().frame(maxWidth: .infinity)
            }
        }
        .searchable(text: $query, placement: .navigationBarDrawer(displayMode: .always))
        .navigationTitle(prop.displayName)
        .navigationBarTitleDisplayMode(.inline)
        .task(id: query) {
            if !query.isEmpty { try? await Task.sleep(nanoseconds: 250_000_000) }
            guard !Task.isCancelled else { return }
            found = await model.relationCandidates(prop, q: query)
        }
    }
}
