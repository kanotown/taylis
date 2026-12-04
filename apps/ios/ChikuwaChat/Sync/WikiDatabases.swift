import Foundation
import Observation

/// M124 (docs/WIKI.md §5, §18.2): the database calls the phone makes (ApiClient and the test fakes).
@MainActor
protocol WikiDbApi: AnyObject {
    func wikiDatabase(id: String) async throws -> WikiDatabase
    /// M225 (WIKI.md §34.12.4): with `view` a page-only view (M222) the answer's `views` ends with it (an embed's
    /// `#view=<id>`); a database view or nil answers as `wikiDatabase(id:)`.
    func wikiDatabase(id: String, view: String?) async throws -> WikiDatabase
    /// M225 「ビューを保存」: the database's JSON as sent (its views with every key), and the view PUT back.
    func wikiDatabaseJSON(id: String) async throws -> JSONValue
    func putWikiView(databaseId: String, viewId: String, body: JSONValue) async throws -> WikiDatabase
    func queryRows(databaseId: String, _ query: DbQuery) async throws -> DbQueryOut
    func createRow(databaseId: String, _ create: DbRowCreate) async throws -> DbRowWithRefs
    func wikiRow(id: String) async throws -> DbRowDetail
    func setRowCells(rowId: String, set: [String: JSONValue], clientOpId: String) async throws -> DbRowWithRefs
    func relationCandidates(databaseId: String, propId: String, q: String) async throws -> [DbRowRef]
    /// M148: a board card's 「◯◯へ移動」 (POST /wiki/rows/{id}/move).
    func moveRow(rowId: String, _ move: DbRowMove) async throws -> DbRowWithRefs
}

extension ApiClient: WikiDbApi {
    func wikiDatabase(id: String) async throws -> WikiDatabase { try await requestJSON("GET", "/api/v1/wiki/databases/\(id)") }

    func wikiDatabase(id: String, view: String?) async throws -> WikiDatabase {
        guard let view else { return try await wikiDatabase(id: id) }
        return try await requestJSON("GET", Self.pathWithQuery("/api/v1/wiki/databases/\(id)", [URLQueryItem(name: "view", value: view)]))
    }

    func queryRows(databaseId: String, _ query: DbQuery) async throws -> DbQueryOut {
        try await requestJSON("POST", "/api/v1/wiki/databases/\(databaseId)/query", body: query.json)
    }

    func createRow(databaseId: String, _ create: DbRowCreate) async throws -> DbRowWithRefs {
        try await requestJSON("POST", "/api/v1/wiki/databases/\(databaseId)/rows", body: create.json)
    }

    func wikiRow(id: String) async throws -> DbRowDetail { try await requestJSON("GET", "/api/v1/wiki/rows/\(id)") }

    func setRowCells(rowId: String, set: [String: JSONValue], clientOpId: String) async throws -> DbRowWithRefs {
        try await requestJSON("PATCH", "/api/v1/wiki/rows/\(rowId)/props", body: .object(["set": .object(set), "client_op_id": .string(clientOpId)]))
    }

    func relationCandidates(databaseId: String, propId: String, q: String) async throws -> [DbRowRef] {
        try await requestJSON("GET", Self.pathWithQuery("/api/v1/wiki/databases/\(databaseId)/properties/\(propId)/candidates",
                                                         [URLQueryItem(name: "q", value: q), URLQueryItem(name: "limit", value: "30")]))
    }

    func moveRow(rowId: String, _ move: DbRowMove) async throws -> DbRowWithRefs {
        try await requestJSON("POST", "/api/v1/wiki/rows/\(rowId)/move", body: move.json)
    }
}

/// A cell write (PATCH /wiki/rows/{id}/props, §5.3): one `client_op_id` for the edit, sent again with the same id after a
/// failure on the way (the server applies it once) — up to `delays.count` more times; a refusal (403, 422) is not retried.
/// The last writer wins per cell.
@MainActor
enum DbCellWriter {
    static var delays: [TimeInterval] = [0.5, 1.5, 4]

    static func write(api: WikiDbApi, rowId: String, set: [String: JSONValue], opId: String = UUID().uuidString.lowercased(),
                      delays: [TimeInterval]? = nil) async throws -> DbRowWithRefs {
        try await retrying(delays) { try await api.setRowCells(rowId: rowId, set: set, clientOpId: opId) }
    }

    /// M148: a board card's move (POST …/move with the column's value), retried with the same `client_op_id`.
    static func move(api: WikiDbApi, rowId: String, set: [String: JSONValue], opId: String = UUID().uuidString.lowercased(),
                     delays: [TimeInterval]? = nil) async throws -> DbRowWithRefs {
        try await retrying(delays) { try await api.moveRow(rowId: rowId, DbRowMove(set: set, clientOpId: opId)) }
    }

    private static func retrying(_ delays: [TimeInterval]?, _ send: () async throws -> DbRowWithRefs) async throws -> DbRowWithRefs {
        let waits = delays ?? Self.delays
        var attempt = 0
        while true {
            do {
                return try await send()
            } catch {
                guard CanvasSaver.retryable(error), attempt < waits.count else { throw error }
                let wait = waits[attempt]
                attempt += 1
                if wait > 0 { try? await Task.sleep(nanoseconds: UInt64(wait * 1_000_000_000)) }
            }
        }
    }
}

/// The last database page opened, kept to read offline (§10: its rows as the last view showed them).
struct WikiDbKept: Codable, Equatable {
    static let key = "wiki:db:last"

    var databaseId: String
    var viewId: String?
    var month: String?
    var database: WikiDatabase
    var rows: [DbRow]
    var refs: [DbRowRef]
    var total: Int
    var savedAt: Date
    /// M148: the grouped answer's groups and the group of each row (nil: not grouped).
    var groups: [DbRowGroup]?
    var rowGroups: [String]?

    @MainActor static func load(_ store: Store) -> WikiDbKept? {
        guard let raw = store.wikiValue(key) else { return nil }
        return try? JSON.plainDecoder.decode(WikiDbKept.self, from: Data(raw.utf8))
    }

    @MainActor func save(_ store: Store) {
        store.setWikiValue(Self.key, (try? JSON.plainEncoder.encode(self)).flatMap { String(data: $0, encoding: .utf8) })
    }
}

/// An open database page (§5.5): its schema and views, the rows of the chosen view (cards, or a calendar's month as an
/// agenda), new rows, cell writes, and reading again after `wiki.rows.changed` (debounced) or a reconnect.
@MainActor
@Observable
final class WikiDatabaseModel {
    let databaseId: String
    private(set) var database: WikiDatabase?
    private(set) var viewId: String?
    private(set) var rows: [DbRow] = []
    private(set) var refs: [String: DbRowRef] = [:]
    private(set) var total = 0
    private(set) var nextCursor: String?
    private(set) var loading = false
    private(set) var failure: String?
    /// The rows on screen are the kept copy (the server could not be reached).
    private(set) var offlineSince: Date?
    /// The calendar's month: its first day ("2026-10-01").
    private(set) var month: String
    /// M148: the groups of a grouped answer (nil: the view has none) and the group of each of `rows` (a row with several
    /// values comes once per group, so `rows` may hold one id more than once).
    private(set) var groups: [DbRowGroup]?
    private(set) var rowGroups: [String] = []
    /// Board cards being moved (their ⋯ is off until the server answers).
    private(set) var moving: Set<String> = []
    /// M225 (WIKI.md §34.3-7): the filter and sort changed here, not saved (nil: the saved view's), and the search in
    /// the view; both go when another view is chosen.
    private(set) var draft: DbQueryDraft?
    private(set) var search = ""
    /// M221 / M225: the view's calculations over every row that matches (nil: none).
    private(set) var aggregates: [String: DbAggregate]?

    @ObservationIgnored private let api: WikiDbApi?
    @ObservationIgnored private let store: Store
    @ObservationIgnored private let zone: TimeZone
    @ObservationIgnored private let reloadDelay: TimeInterval
    @ObservationIgnored private var reloadTask: Task<Void, Never>?
    @ObservationIgnored private var generation = 0

    init(databaseId: String, api: WikiDbApi?, store: Store, zone: TimeZone = .current, today: Date = Date(), reloadDelay: TimeInterval = 0.3) {
        self.databaseId = databaseId
        self.api = api
        self.store = store
        self.zone = zone
        self.reloadDelay = reloadDelay
        month = String(WikiDb.iso(today, zone: zone).prefix(7)) + "-01"
        if let kept = WikiDbKept.load(store), kept.databaseId == databaseId {
            database = kept.database
            viewId = kept.viewId
            if let month = kept.month { self.month = month }
            rows = kept.rows
            refs = Dictionary(kept.refs.map { ($0.id, $0) }, uniquingKeysWith: { _, b in b })
            total = kept.total
            groups = kept.groups
            rowGroups = kept.rowGroups ?? []
        }
    }

    var view: DbView? { database?.view(viewId) ?? database?.views.first }
    var rights: DbRights { DbRights.of(database?.myLevel) }
    var datePropOfView: DbProperty? {
        guard let view, view.isCalendar else { return nil }
        return view.datePropId.flatMap { database?.property($0) }
    }

    /// M231 (WIKI.md §34.3-12): a timeline's start date and its other end (nil: not a timeline, or its date is gone).
    var timelineProps: (start: DbProperty, end: DbProperty?)? {
        guard let view, view.isTimeline, let database, let start = view.datePropId.flatMap({ database.property($0) }),
              WikiDb.dateTypes.contains(start.type) else { return nil }
        let end = view.endPropId.flatMap { database.property($0) }.flatMap { WikiDb.dateTypes.contains($0.type) && $0.id != start.id ? $0 : nil }
        return (start, end)
    }

    /// M148: the property the view groups by (nil: not grouped).
    var groupProp: DbProperty? { database.flatMap { WikiDb.groupProperty($0, view: view) } }

    /// The sections of a grouped view (nil: show the rows as one list).
    var sections: [WikiDb.GroupSection]? {
        guard groupProp != nil, let groups else { return nil }
        return WikiDb.sections(groups: groups, rows: rows, rowGroups: rowGroups)
    }

    /// A board's cards move between columns (§25.4): a board grouped by a select, a person or a checkbox, edit access
    /// (M144), online.
    var canMoveCards: Bool {
        view?.isBoard == true && groupProp != nil && rights.editCells && offlineSince == nil
    }

    /// The schema (always) and the rows of the view.
    func load() async {
        guard let api else { return }
        loading = true
        defer { loading = false }
        do {
            let next = try await api.wikiDatabase(id: databaseId)
            database = next
            if viewId == nil || next.view(viewId) == nil { viewId = next.views.first?.id }
            try await queryFirstPage()
            failure = nil
        } catch {
            if CanvasSaver.retryable(error), let kept = WikiDbKept.load(store), kept.databaseId == databaseId {
                offlineSince = kept.savedAt
                if database == nil { database = kept.database }
                return
            }
            if CanvasSaver.retryable(error), database != nil {
                offlineSince = offlineSince ?? Date()
                return
            }
            failure = ErrorMessages.text(for: error)
        }
    }

    func query(cursor: String?) -> DbQuery {
        var q = DbQuery(viewId: view?.id, cursor: cursor, limit: 100)
        if let prop = datePropOfView {
            let bounds = WikiDb.monthBounds(month)
            q.range = (prop.id, bounds.start, bounds.end)
            q.limit = 1000
        } else if let timeline = timelineProps {
            // M231: every dated row (the agenda goes by date) and those without a date, 1,000 at a time.
            q.range = (timeline.start.id, WikiDb.timelineSpanAll.start, WikiDb.timelineSpanAll.end)
            q.rangeEndPropId = timeline.end?.id
            q.rangeUndated = true
            q.limit = 1000
        } else if groupProp != nil {
            // M148 (§25.4): the view's groups, 1,000 rows at a time (as the desktop), dates on this device's days.
            q.grouped = true
            q.tz = zone.identifier
            q.limit = 1000
        }
        q.covers = view?.showsCovers ?? false
        // M225: the filter and sort changed here (what is filled in), the search; with them today is this device's.
        if let draft {
            let ready = draft.ready
            q.filter = ready.filter
            q.sort = ready.sort
        }
        q.q = DbQueryRules.search(search)
        if draft != nil || q.q != nil { q.tz = zone.identifier }
        return q
    }

    /// M225: the number of conditions changed here (the button's count; 0 while the view's apply).
    var draftSize: Int { draft?.filter.size ?? 0 }

    /// M225: the filter and sort as the sheet left them; the saved view's again is no draft. The rows are read again.
    func apply(_ next: DbQueryDraft?) async {
        let saved = DbQueryDraft.of(view)
        let changed = next.flatMap { $0 == saved || $0.ready == saved.ready ? nil : $0 }
        guard changed != draft else { return }
        draft = changed
        nextCursor = nil
        await reloadRows()
    }

    /// M225 「ビューを保存」 (as Android's, §34.15): offered to editors of an unlocked database while a draft differs from the
    /// saved view, online.
    var canSaveView: Bool {
        draft != nil && view != nil && rights.editCells && database?.locked != true && offlineSince == nil
    }

    /// M225: the draft's filter and sort into the saved view — the view as the server has it now with only those two
    /// replaced (DbQueryRules.savedView); the database the server answers, no draft left, the rows read again.
    func saveView() async throws {
        guard let api, let draft, let viewId = view?.id else { return }
        let raw = try await api.wikiDatabaseJSON(id: databaseId)
        guard let body = DbQueryRules.savedView(raw, viewId: viewId, draft: draft) else {
            throw ApiError.api(status: 404, code: "wiki_view_not_found", message: "")
        }
        let saved = try await api.putWikiView(databaseId: databaseId, viewId: viewId, body: body)
        database = saved
        self.draft = nil
        nextCursor = nil
        await reloadRows()
    }

    /// M225: the search in the view (sent once typing stops: the screen waits 250 ms).
    func setSearch(_ text: String) async {
        let next = String(text.prefix(DbQueryRules.maxSearch))
        guard DbQueryRules.search(next) != DbQueryRules.search(search) else {
            search = next
            return
        }
        search = next
        nextCursor = nil
        await reloadRows()
    }

    /// M225: the rows a relation condition may name (`…/candidates`: the related database's rows I can read).
    func relationCandidates(_ prop: DbProperty, q: String) async -> [DbRowRef] {
        guard let api else { return [] }
        return (try? await api.relationCandidates(databaseId: databaseId, propId: prop.id, q: q)) ?? []
    }

    private func queryFirstPage() async throws {
        guard let api else { return }
        generation += 1
        let mine = generation
        let out = try await api.queryRows(databaseId: databaseId, query(cursor: nil))
        guard mine == generation else { return }
        rows = out.rows
        groups = out.groups
        rowGroups = out.rowGroups ?? []
        refs = Dictionary(out.refs.map { ($0.id, $0) }, uniquingKeysWith: { _, b in b })
        total = out.total
        nextCursor = out.nextCursor
        aggregates = out.aggregates
        offlineSince = nil
        if let database, out.schemaVersion > database.schemaVersion {
            self.database = try await api.wikiDatabase(id: databaseId)
        }
        keep()
    }

    private func keep() {
        // M225: the rows of a filter or search not saved are not what the view shows offline.
        guard let database, draft == nil, DbQueryRules.search(search) == nil else { return }
        WikiDbKept(databaseId: databaseId, viewId: viewId, month: month, database: database, rows: rows, refs: Array(refs.values),
                   total: total, savedAt: Date(), groups: groups, rowGroups: rowGroups).save(store)
    }

    /// The next page of the view (cards: 100 at a time).
    func loadMore() async {
        guard let api, let cursor = nextCursor, !loading else { return }
        loading = true
        defer { loading = false }
        let mine = generation
        do {
            let out = try await api.queryRows(databaseId: databaseId, query(cursor: cursor))
            guard mine == generation else { return }
            if let more = out.rowGroups, groups != nil {
                // Grouped: the next rows in group order (a row may come again in another group).
                rows += out.rows
                rowGroups += more
                if let next = out.groups { groups = next }
            } else {
                let known = Set(rows.map(\.id))
                rows += out.rows.filter { !known.contains($0.id) }
            }
            for ref in out.refs { refs[ref.id] = ref }
            total = out.total
            nextCursor = out.nextCursor
            if out.aggregates != nil { aggregates = out.aggregates }
        } catch {
            failure = ErrorMessages.text(for: error)
        }
    }

    func select(view id: String) async {
        guard id != viewId else { return }
        viewId = id
        rows = []
        groups = nil
        rowGroups = []
        nextCursor = nil
        aggregates = nil
        // M225: what was changed on the spot belongs to the view it was changed on (as the desktop's 🔍).
        draft = nil
        search = ""
        await reloadRows()
    }

    func shiftMonth(_ n: Int) async {
        month = WikiDb.addMonths(month, n)
        await reloadRows()
    }

    func reloadRows() async {
        loading = true
        defer { loading = false }
        do {
            try await queryFirstPage()
            failure = nil
        } catch {
            if CanvasSaver.retryable(error) { offlineSince = offlineSince ?? Date() } else { failure = ErrorMessages.text(for: error) }
        }
    }

    /// wiki.rows.changed / a reconnect: read again after a short pause (several events fold into one read); the schema
    /// too when it moved.
    func changed(schemaVersion: Int? = nil) {
        reloadTask?.cancel()
        let delay = reloadDelay
        reloadTask = Task { [weak self] in
            if delay > 0 { try? await Task.sleep(nanoseconds: UInt64(delay * 1_000_000_000)) }
            guard let self, !Task.isCancelled else { return }
            if let schemaVersion, let known = self.database?.schemaVersion, schemaVersion > known {
                await self.load()
            } else {
                await self.reloadRows()
            }
        }
    }

    /// Resolves once a scheduled read has finished (tests).
    func settled() async { await reloadTask?.value }

    func stop() {
        reloadTask?.cancel()
        reloadTask = nil
    }

    /// A new row: its title (and, on a calendar, the day shown) — `clientSaveId` is the sheet's, kept across retries.
    /// M146: `start` names a row template or blank; left as standard the server uses the default template.
    func createRow(title: String, props: [String: JSONValue] = [:], start: DbRowStart = .standard, clientSaveId: String) async throws -> DbRow {
        guard let api else { throw ApiError.network(URLError(.notConnectedToInternet)) }
        let out = try await api.createRow(databaseId: databaseId, DbRowCreate(title: title, props: props, start: start, clientSaveId: clientSaveId))
        for ref in out.refs { refs[ref.id] = ref }
        if !rows.contains(where: { $0.id == out.row.id }) {
            rows.append(out.row)
            total += 1
        }
        changed()
        return out.row
    }

    /// M148 (§25.2, §25.4): a board card's 「◯◯へ移動」 from the column `from` to `to` — the card moves at once, the
    /// value is written with one `client_op_id` (the same on every retry), then the view is read again (the server's
    /// order and counts). A refusal reads it again and throws (the screen shows the error).
    func move(_ row: DbRow, from: String, to: String, opId: String = UUID().uuidString.lowercased(), delays: [TimeInterval]? = nil) async throws {
        guard let api, let prop = groupProp, canMoveCards, from != to else { return }
        let value = WikiDb.boardValue(prop, row, from: from, to: to)
        let moved = WikiDb.applying(row, propId: prop.id, value: value, type: prop.type)
        moving.insert(row.id)
        defer { moving.remove(row.id) }
        // At once: the card leaves `from` for `to` (a person already in `to` keeps one card there).
        let alreadyThere = zip(rows, rowGroups).contains { $0.id == row.id && $1 == to }
        var nextRows: [DbRow] = []
        var nextGroups: [String] = []
        for (index, current) in rows.enumerated() {
            let key = index < rowGroups.count ? rowGroups[index] : WikiDb.noneGroup
            guard current.id == row.id else {
                nextRows.append(current)
                nextGroups.append(key)
                continue
            }
            if key == from && alreadyThere { continue }
            nextRows.append(moved)
            nextGroups.append(key == from ? to : key)
        }
        rows = nextRows
        rowGroups = nextGroups
        if var counted = groups {
            for index in counted.indices {
                if counted[index].key == from { counted[index].count = max(0, counted[index].count - 1) }
                if counted[index].key == to && !alreadyThere { counted[index].count += 1 }
            }
            groups = counted
        }
        do {
            let out = try await DbCellWriter.move(api: api, rowId: row.id, set: [prop.id: value], opId: opId, delays: delays)
            for ref in out.refs { refs[ref.id] = ref }
            changed()
        } catch {
            await reloadRows()
            throw error
        }
    }

    /// The props a new row starts with on a calendar: the shown day on the view's date property (today in this month,
    /// else the month's first day).
    func newRowProps(today: Date = Date()) -> [String: JSONValue] {
        // M231: a timeline's new row starts today (as the desktop's 「新規」 lane).
        if let timeline = timelineProps, timeline.start.type == "date" {
            return [timeline.start.id: DbDateValue(start: WikiDb.iso(today, zone: zone)).json]
        }
        guard let prop = datePropOfView, prop.type == "date" else { return [:] }
        let todayIso = WikiDb.iso(today, zone: zone)
        let day = todayIso.hasPrefix(String(month.prefix(7))) ? todayIso : month
        return [prop.id: DbDateValue(start: day).json]
    }
}

/// A row page's properties (§5.5: the form over the body): its cells with the database's schema, the rows linking here,
/// cell writes, and reading again on `wiki.page.updated` (change "props").
@MainActor
@Observable
final class WikiRowModel {
    let rowId: String
    private(set) var detail: DbRowDetail?
    private(set) var failure: String?
    private(set) var offline = false
    /// Cells being written (a spinner next to them).
    private(set) var writing: Set<String> = []

    @ObservationIgnored private let api: WikiDbApi?
    @ObservationIgnored private let store: Store

    init(rowId: String, api: WikiDbApi?, store: Store) {
        self.rowId = rowId
        self.api = api
        self.store = store
        // Offline: the row as the last database page opened showed it.
        if let kept = WikiDbKept.load(store), let row = kept.rows.first(where: { $0.id == rowId }) {
            detail = DbRowDetail(row: row, database: kept.database, databaseTitle: "", refs: kept.refs, referencedBy: [])
            offline = true
        }
    }

    var refs: [String: DbRowRef] { Dictionary((detail?.refs ?? []).map { ($0.id, $0) }, uniquingKeysWith: { _, b in b }) }
    var rights: DbRights { offline ? DbRights(editCells: false) : DbRights.of(detail?.database.myLevel) }

    func load() async {
        guard let api else { return }
        do {
            detail = try await api.wikiRow(id: rowId)
            failure = nil
            offline = false
        } catch {
            if CanvasSaver.retryable(error), detail != nil {
                offline = true
            } else if detail == nil || !CanvasSaver.retryable(error) {
                failure = ErrorMessages.text(for: error)
            }
        }
    }

    /// One cell: shown at once, written with one op id (retried with it), then the server's row; a refusal reads the
    /// row again and throws (the screen shows the error).
    func set(_ propId: String, _ value: JSONValue) async throws {
        guard let api, var current = detail else { return }
        let type = current.database.property(propId)?.type
        current.row = WikiDb.applying(current.row, propId: propId, value: value, type: type)
        detail = current
        writing.insert(propId)
        defer { writing.remove(propId) }
        do {
            let out = try await DbCellWriter.write(api: api, rowId: rowId, set: [propId: value])
            guard var next = detail else { return }
            next.row = out.row
            var known = refs
            for ref in out.refs { known[ref.id] = ref }
            next.refs = Array(known.values)
            detail = next
        } catch {
            await load()
            throw error
        }
    }

    /// The rows a relation cell may link to (`…/candidates`: the related database's rows I can read).
    func candidates(_ prop: DbProperty, q: String) async -> [DbRowRef] {
        guard let api, let databaseId = detail?.row.databaseId else { return [] }
        return (try? await api.relationCandidates(databaseId: databaseId, propId: prop.id, q: q)) ?? []
    }

    /// A row the picker found: its title for the chip until the server's answer names it.
    func remember(_ ref: DbRowRef) {
        guard var next = detail, !next.refs.contains(where: { $0.id == ref.id }) else { return }
        next.refs.append(ref)
        detail = next
    }
}
