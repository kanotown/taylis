import Foundation

/// M225 (docs/WIKI.md §34.3-7, §34.9.1): a database view's filter, sort and search on the phone, on the spot — not
/// saved (changing a view stays the computer's, §34.1 G). The shape is M221's: conditions and one level of groups,
/// relative dates (「今日」「今週」「過去 n 日」…), at most 20 conditions in all; the server filters, searches and
/// calculates, the phone only sends what is filled in and shows the answer (with the view's calculations).

/// One condition (`FilterCondition`). `value` is the server's JSON: text, a number, an option id, a user id or "me", a row
/// id (or a saved view's "restricted:<n>", sent back as it is), true / false, "YYYY-MM-DD" or `{"relative": …}`, or
/// `{"start", "end"}` for `between`; none for is_empty / is_not_empty.
struct DbFilterCondition: Codable, Equatable {
    var propId: String
    var op: String
    var value: JSONValue?

    var json: JSONValue {
        var fields: [String: JSONValue] = ["prop_id": .string(propId), "op": .string(op)]
        if let value { fields["value"] = value }
        return .object(fields)
    }
}

/// A group of conditions inside the filter (Notion's 「フィルターグループ」, one level deep).
struct DbFilterSubGroup: Codable, Equatable {
    var combinator = "and"
    var conditions: [DbFilterCondition] = []

    init(combinator: String = "and", conditions: [DbFilterCondition] = []) {
        self.combinator = combinator
        self.conditions = conditions
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        combinator = (try? c.decodeIfPresent(String.self, forKey: .combinator)) ?? "and"
        conditions = (try? c.decodeIfPresent([DbFilterCondition].self, forKey: .conditions)) ?? []
    }

    var json: JSONValue { .object(["combinator": .string(combinator), "conditions": .array(conditions.map(\.json))]) }
}

/// A view's filter (`FilterGroup`): its conditions and its groups, all joined by `combinator` (and: every one; or: any).
struct DbFilter: Codable, Equatable {
    var combinator = "and"
    var conditions: [DbFilterCondition] = []
    var groups: [DbFilterSubGroup] = []

    init(combinator: String = "and", conditions: [DbFilterCondition] = [], groups: [DbFilterSubGroup] = []) {
        self.combinator = combinator
        self.conditions = conditions
        self.groups = groups
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        combinator = (try? c.decodeIfPresent(String.self, forKey: .combinator)) ?? "and"
        conditions = (try? c.decodeIfPresent([DbFilterCondition].self, forKey: .conditions)) ?? []
        groups = (try? c.decodeIfPresent([DbFilterSubGroup].self, forKey: .groups)) ?? []
    }

    /// The conditions, the groups' included (the toolbar's count and the limit of 20).
    var size: Int { conditions.count + groups.reduce(0) { $0 + $1.conditions.count } }

    var json: JSONValue {
        .object(["combinator": .string(combinator), "conditions": .array(conditions.map(\.json)), "groups": .array(groups.map(\.json))])
    }
}

/// One sort key (`SortKey`).
struct DbSortKey: Codable, Equatable {
    var propId: String
    var direction = "asc"

    init(propId: String, direction: String = "asc") {
        self.propId = propId
        self.direction = direction
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        propId = try c.decode(String.self, forKey: .propId)
        direction = (try? c.decodeIfPresent(String.self, forKey: .direction)) ?? "asc"
    }

    var json: JSONValue { .object(["prop_id": .string(propId), "direction": .string(direction)]) }
}

/// A column's calculation as the server answered it (`Aggregate`): a count, a share (0…1), a number, a date as stored,
/// a number of days; nil when there is nothing to compute.
struct DbAggregate: Codable, Equatable {
    var fn: String
    var value: JSONValue?
}

/// What the phone asks for besides the saved view: the filter and the sort changed here (nil in the model: the view's).
struct DbQueryDraft: Equatable {
    var filter: DbFilter
    var sort: [DbSortKey]

    /// The saved view's filter and sort, to change from (a saved relation condition on a row I cannot read keeps its
    /// "restricted:<n>").
    static func of(_ view: DbView?) -> DbQueryDraft {
        DbQueryDraft(filter: view?.filter ?? DbFilter(), sort: view?.sort ?? [])
    }

    /// What a query sends: the conditions filled in, the groups that still have one.
    var ready: DbQueryDraft { DbQueryDraft(filter: DbQueryRules.ready(filter), sort: sort) }
}

/// The rules of the filter and sort sheet (the desktop's `wikiDb.ts`: `opsFor`, `newCondition`, `readyFilter` …).
enum DbQueryRules {
    static let maxConditions = 20
    static let maxGroups = 10
    static let maxSorts = 5
    /// A search in the view, at most (the server's `q`).
    static let maxSearch = 200

    // MARK: operators

    /// The operator family of a property type (the server's). M229: a unique ID filters as a number.
    static func family(_ type: String) -> String {
        switch type {
        case "title", "text", "url": "text"
        case "date", "created_time", "updated_time": "date"
        case "person", "created_by", "updated_by": "person"
        case "unique_id": "number"
        default: type
        }
    }

    /// M229 (WIKI.md §34.16.1): a property's family — a rollup's by what it reads as (a date, its texts as one text, else
    /// a number), the others by their type.
    static func family(_ prop: DbProperty) -> String {
        guard prop.type == "rollup" else { return family(prop.type) }
        switch prop.rollup?.result ?? "number" {
        case "date": return "date"
        case "list": return "text"
        default: return "number"
        }
    }

    /// The status operators 「グループが」「グループが次以外」 (M229; their value is todo | doing | done).
    static let groupOps: Set<String> = ["group_is", "group_is_not"]

    /// The operators of a property, in the menu's order (M229: a rollup's by what it reads as, a status's also its groups').
    static func ops(_ prop: DbProperty) -> [String] {
        let base = familyOps(family(prop))
        return prop.isStatus ? base + ["group_is", "group_is_not"] : base
    }

    /// The operators a property type takes, in the menu's order (none for a type the phone does not know).
    static func ops(_ type: String) -> [String] { familyOps(family(type)) }

    private static func familyOps(_ family: String) -> [String] {
        switch family {
        case "text": ["contains", "not_contains", "equals", "not_equals", "starts_with", "is_empty", "is_not_empty"]
        case "number": ["equals", "not_equals", "gt", "gte", "lt", "lte", "is_empty", "is_not_empty"]
        case "select": ["equals", "not_equals", "is_empty", "is_not_empty"]
        case "multi_select": ["contains", "not_contains", "is_empty", "is_not_empty"]
        case "date": ["equals", "before", "after", "on_or_before", "on_or_after", "between", "is_empty", "is_not_empty"]
        case "person": ["contains", "not_contains", "is_empty", "is_not_empty"]
        case "checkbox": ["equals"]
        case "relation": ["contains", "not_contains", "is_empty", "is_not_empty"]
        case "files": ["is_empty", "is_not_empty"]
        default: []
        }
    }

    /// The properties a condition may be on (a type the phone does not know has no operators).
    static func filterable(_ database: WikiDatabase) -> [DbProperty] { database.properties.filter { !ops($0).isEmpty } }

    /// The properties a sort may be on (not a relation nor files, as the desktop and the server).
    static func sortable(_ database: WikiDatabase) -> [DbProperty] {
        database.properties.filter { $0.type != "relation" && $0.type != "files" && !ops($0).isEmpty }
    }

    static func needsValue(_ op: String) -> Bool { op != "is_empty" && op != "is_not_empty" }

    static func opLabel(_ op: String) -> String {
        switch op {
        case "contains": tr("含む")
        case "not_contains": tr("含まない")
        case "equals": tr("等しい")
        case "not_equals": tr("等しくない")
        case "starts_with": tr("で始まる")
        case "is_empty": tr("空")
        case "is_not_empty": tr("空でない")
        case "gt": tr("より大きい")
        case "gte": tr("以上")
        case "lt": tr("より小さい")
        case "lte": tr("以下")
        case "before": tr("より前")
        case "after": tr("より後")
        case "on_or_before": tr("以前")
        case "on_or_after": tr("以降")
        case "between": tr("期間")
        case "group_is": tr("グループが")
        case "group_is_not": tr("グループが次以外")
        default: op
        }
    }

    // MARK: dates (M221: a day, or a day counted from today at every query)

    /// The relative dates a date condition may take (the server's names), in the menu's order.
    static let relativeDates = ["today", "tomorrow", "yesterday", "this_week", "last_week", "next_week", "this_month", "last_month",
                                "next_month", "this_year", "last_year", "next_year", "past_days", "next_days"]

    static func takesDays(_ kind: String) -> Bool { kind == "past_days" || kind == "next_days" }

    static func relativeLabel(_ kind: String) -> String {
        switch kind {
        case "today": tr("今日")
        case "tomorrow": tr("明日")
        case "yesterday": tr("昨日")
        case "this_week": tr("今週")
        case "last_week": tr("先週")
        case "next_week": tr("来週")
        case "this_month": tr("今月")
        case "last_month": tr("先月")
        case "next_month": tr("来月")
        case "this_year": tr("今年")
        case "last_year": tr("去年")
        case "next_year": tr("来年")
        case "past_days": tr("過去 n 日")
        case "next_days": tr("今後 n 日")
        default: kind
        }
    }

    /// A date condition's value as the sheet edits it: a day ("YYYY-MM-DD"), or a relative one (with its days).
    enum DateChoice: Equatable {
        case exact(String)
        case relative(String, days: Int?)
    }

    static func dateChoice(_ value: JSONValue?) -> DateChoice? {
        if let text = value?.stringValue, !text.isEmpty { return .exact(String(text.prefix(10))) }
        guard let kind = value?["relative"]?.stringValue else { return nil }
        if case .number(let n)? = value?["n"] { return .relative(kind, days: Int(n)) }
        return .relative(kind, days: nil)
    }

    static func json(_ choice: DateChoice) -> JSONValue {
        switch choice {
        case .exact(let day): return .string(day)
        case .relative(let kind, let days):
            var fields: [String: JSONValue] = ["relative": .string(kind)]
            if takesDays(kind) { fields["n"] = .number(Double(days ?? 7)) }
            return .object(fields)
        }
    }

    /// 「今日」: a new date condition's value (as Notion's), and a period's two ends.
    static let today: JSONValue = .object(["relative": .string("today")])

    // MARK: conditions

    /// A new condition on a property: its first operator with a value of the right kind (a date 「今日」, a person
    /// 「自分」, a select its first option, a checkbox on).
    static func newCondition(_ prop: DbProperty) -> DbFilterCondition {
        let op = ops(prop).first ?? "equals"
        let value: JSONValue?
        guard needsValue(op) else { return DbFilterCondition(propId: prop.id, op: op, value: nil) }
        switch family(prop) {
        case "checkbox": value = .bool(true)
        case "number": value = .number(0)
        case "date": value = today
        case "select", "multi_select": value = .string(prop.options.first?.id ?? "")
        case "person": value = .string("me")
        default: value = .string("")
        }
        return DbFilterCondition(propId: prop.id, op: op, value: value)
    }

    /// The operator changed: a date moving to or from 「期間」 takes a value of its new kind (a period of today, or
    /// 「今日」); an operator without a value keeps none.
    static func withOp(_ prop: DbProperty, _ condition: DbFilterCondition, op: String) -> DbFilterCondition {
        var next = condition
        next.op = op
        guard needsValue(op) else {
            next.value = nil
            return next
        }
        // M229: to or from a status's 「グループが」 the value changes kind (a group, or an option).
        if groupOps.contains(op) != groupOps.contains(condition.op) || condition.value == nil {
            if groupOps.contains(op) {
                next.value = .string("todo")
                return next
            }
            if groupOps.contains(condition.op) {
                next.value = newCondition(prop).value
                return next
            }
        }
        if family(prop) == "date" {
            if (op == "between") != (condition.op == "between") || condition.value == nil {
                next.value = op == "between" ? .object(["start": today, "end": today]) : today
            }
        } else if condition.value == nil {
            next.value = newCondition(prop).value
        }
        return next
    }

    static func isRestricted(_ value: JSONValue?) -> Bool { value?.stringValue?.hasPrefix("restricted:") == true }

    /// A date value filled in: a day, or a relative date (its days 1…365 where it takes some).
    static func dateReady(_ value: JSONValue?) -> Bool {
        switch dateChoice(value) {
        case .exact?: return true
        case .relative(let kind, let days)?:
            guard relativeDates.contains(kind) else { return false }
            return !takesDays(kind) || (days.map { (1...365).contains($0) } ?? false)
        case nil: return false
        }
    }

    /// A condition the server would take: one without a value, or with its value filled in.
    static func isReady(_ condition: DbFilterCondition) -> Bool {
        guard needsValue(condition.op) else { return true }
        guard let value = condition.value else { return false }
        switch value {
        case .null: return false
        case .string(let text): return !text.isEmpty
        case .object:
            if value["relative"] != nil { return dateReady(value) }
            if condition.op == "between" { return dateReady(value["start"]) && dateReady(value["end"]) }
            return true
        default: return true
        }
    }

    /// The filter as a query sends it: the conditions filled in, and the groups that still have one.
    static func ready(_ filter: DbFilter) -> DbFilter {
        DbFilter(combinator: filter.combinator, conditions: filter.conditions.filter(isReady),
                 groups: filter.groups.map { DbFilterSubGroup(combinator: $0.combinator, conditions: $0.conditions.filter(isReady)) }
                    .filter { !$0.conditions.isEmpty })
    }

    /// Another condition (or a group with one) fits under the limit of 20.
    static func canAdd(_ filter: DbFilter) -> Bool { filter.size < maxConditions }
    static func canAddGroup(_ filter: DbFilter) -> Bool { canAdd(filter) && filter.groups.count < maxGroups }

    /// 「ビューを保存」 (M225, as Android's): the view `viewId` of the database's JSON as the server sent it, with only its
    /// `filter` and `sort` replaced by the draft's (what is filled in) and without its `id` (`ViewIn` forbids it) — every
    /// setting this app does not know (column widths, `calcs`, a gallery's …) goes back as it was. nil: no such view.
    static func savedView(_ database: JSONValue, viewId: String, draft: DbQueryDraft) -> JSONValue? {
        guard case .array(let views)? = database["views"],
              case .object(var fields)? = views.first(where: { $0["id"]?.stringValue == viewId }) else { return nil }
        let ready = draft.ready
        fields["id"] = nil
        fields["filter"] = ready.filter.json
        fields["sort"] = .array(ready.sort.map(\.json))
        return .object(fields)
    }

    /// The search as sent: trimmed, at most 200 characters; nil when empty.
    static func search(_ text: String) -> String? {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? nil : String(trimmed.prefix(maxSearch))
    }

    // MARK: the view's calculations (M221 `aggregates`)

    /// The calculation's short name (「合計」「件数」…), as under a column on the desktop.
    static func calcLabel(_ fn: String) -> String {
        switch fn {
        case "count_all": tr("件数")
        case "count_values": tr("値")
        case "count_empty", "percent_empty": tr("空")
        case "count_not_empty", "percent_not_empty": tr("空でない")
        case "count_unique": tr("一意")
        case "sum": tr("合計")
        case "average": tr("平均")
        case "median": tr("中央値")
        case "min": tr("最小")
        case "max": tr("最大")
        case "range", "date_range": tr("範囲")
        case "earliest": tr("最も早い")
        case "latest": tr("最も遅い")
        case "checked", "percent_checked": tr("オン")
        case "unchecked": tr("オフ")
        default: fn
        }
    }

    /// A calculation's value as text: a count, a percentage, a number in the property's format, a date, or the days of
    /// a date range; 「—」 when there is nothing to compute.
    static func aggregateText(_ prop: DbProperty, _ aggregate: DbAggregate, locale: Locale = .current, zone: TimeZone = .current) -> String {
        guard let value = aggregate.value, value != .null else { return "—" }
        func number() -> Double? { if case .number(let n) = value { n } else { nil } }
        switch aggregate.fn {
        case "percent_empty", "percent_not_empty", "percent_checked":
            guard let share = number() else { return "—" }
            return share.formatted(.percent.precision(.fractionLength(0...1)).locale(locale))
        case "sum", "average", "median", "min", "max", "range":
            guard let n = number() else { return "—" }
            // M229: a rollup's numbers in its own format (a sum of yen, a percentage).
            let format = prop.type == "rollup" ? (prop.rollup?.result == "percent" ? "percent" : prop.rollup?.numberFormat) : prop.numberFormat
            return WikiDb.formatNumber(n, format: format, locale: locale)
        case "earliest", "latest":
            guard let text = value.stringValue else { return "—" }
            return WikiDb.formatDate(DbDateValue(start: text, time: text.count > 10), zone: zone, locale: locale)
        case "date_range":
            guard let n = number() else { return "—" }
            return WikiDb.daysText(Int(n))
        default:
            guard let n = number() else { return "—" }
            return Int(n).formatted(.number.locale(locale))
        }
    }

    /// The view's calculations in the order of its properties: 「点数：合計 112.8」 (Android's words).
    static func aggregateLines(_ database: WikiDatabase, _ aggregates: [String: DbAggregate]?, locale: Locale = .current) -> [String] {
        guard let aggregates, !aggregates.isEmpty else { return [] }
        return database.properties.compactMap { prop in
            aggregates[prop.id].map { tr("\(prop.displayName)：\(calcLabel($0.fn)) \(aggregateText(prop, $0, locale: locale))") }
        }
    }
}
