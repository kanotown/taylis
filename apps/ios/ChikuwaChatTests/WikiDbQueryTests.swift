import XCTest
@testable import ChikuwaChat

/// M225 (docs/WIKI.md §34.3-7, §34.9.1): a database's filter, sort and search on the phone, not saved — the operators
/// per type, new conditions and their values, what a query sends (M221's shape: conditions, groups, relative dates),
/// the saved view's filter read back, the open database's reads with them, and the view's calculations as text.

private let tokyo = TimeZone(identifier: "Asia/Tokyo")!
private let ja = Locale(identifier: "ja_JP")

private let titleProp = DbProperty(id: "title", name: "", type: "title")
private let status = DbProperty(id: "st", name: "段階", type: "select", options: [DbOption(id: "o1", name: "実験中"), DbOption(id: "o2", name: "執筆中")])
private let tags = DbProperty(id: "tg", name: "タグ", type: "multi_select", options: [DbOption(id: "t1", name: "GPU")])
private let due = DbProperty(id: "due", name: "期限", type: "date")
private let owner = DbProperty(id: "own", name: "担当", type: "person")
private let papers = DbProperty(id: "rel", name: "論文", type: "relation")
private let score = DbProperty(id: "sc", name: "点数", type: "number", numberFormat: "yen")
private let done = DbProperty(id: "ok", name: "済", type: "checkbox")
private let created = DbProperty(id: "ct", name: "", type: "created_time")
private let unknown = DbProperty(id: "zz", name: "式", type: "formula")

private func condition(_ prop: String, _ op: String, _ value: JSONValue?) -> DbFilterCondition {
    DbFilterCondition(propId: prop, op: op, value: value)
}

private func relative(_ kind: String, _ n: Int? = nil) -> JSONValue {
    var fields: [String: JSONValue] = ["relative": .string(kind)]
    if let n { fields["n"] = .number(Double(n)) }
    return .object(fields)
}

final class DbQueryRulesTests: XCTestCase {
    func testEachTypeHasTheServersOperators() {
        XCTAssertEqual(DbQueryRules.ops("title"), ["contains", "not_contains", "equals", "not_equals", "starts_with", "is_empty", "is_not_empty"])
        XCTAssertEqual(DbQueryRules.ops("url"), DbQueryRules.ops("text"))
        XCTAssertEqual(DbQueryRules.ops("number"), ["equals", "not_equals", "gt", "gte", "lt", "lte", "is_empty", "is_not_empty"])
        XCTAssertEqual(DbQueryRules.ops("created_time"), ["equals", "before", "after", "on_or_before", "on_or_after", "between", "is_empty", "is_not_empty"])
        XCTAssertEqual(DbQueryRules.ops("updated_by"), ["contains", "not_contains", "is_empty", "is_not_empty"])
        XCTAssertEqual(DbQueryRules.ops("checkbox"), ["equals"])
        XCTAssertEqual(DbQueryRules.ops("formula"), [])
        let database = WikiDatabase(pageId: "db", properties: [titleProp, status, papers, unknown], views: [])
        XCTAssertEqual(DbQueryRules.filterable(database).map(\.id), ["title", "st", "rel"])
        XCTAssertEqual(DbQueryRules.sortable(database).map(\.id), ["title", "st"])
        XCTAssertEqual(DbQueryRules.opLabel("on_or_after"), "以降")
        XCTAssertEqual(DbQueryRules.relativeLabel("past_days"), "過去 n 日")
    }

    func testANewConditionStartsWithAValueOfItsKind() {
        XCTAssertEqual(DbQueryRules.newCondition(titleProp), condition("title", "contains", .string("")))
        XCTAssertEqual(DbQueryRules.newCondition(status), condition("st", "equals", .string("o1")))
        XCTAssertEqual(DbQueryRules.newCondition(tags), condition("tg", "contains", .string("t1")))
        // A date is 「今日」, counted from today at every query (as Notion's).
        XCTAssertEqual(DbQueryRules.newCondition(due), condition("due", "equals", relative("today")))
        XCTAssertEqual(DbQueryRules.newCondition(owner), condition("own", "contains", .string("me")))
        XCTAssertEqual(DbQueryRules.newCondition(score), condition("sc", "equals", .number(0)))
        XCTAssertEqual(DbQueryRules.newCondition(done), condition("ok", "equals", .bool(true)))
    }

    func testChangingTheOperatorKeepsOrResetsTheValue() {
        let today = relative("today")
        let onDay = condition("due", "equals", .string("2026-12-04"))
        // 「期間」 takes two ends; leaving it takes one day again; within the same kind the value stays.
        XCTAssertEqual(DbQueryRules.withOp(due, onDay, op: "between").value, .object(["start": today, "end": today]))
        XCTAssertEqual(DbQueryRules.withOp(due, condition("due", "between", .object(["start": today, "end": today])), op: "after").value, today)
        XCTAssertEqual(DbQueryRules.withOp(due, onDay, op: "before").value, .string("2026-12-04"))
        // No value for 「空」; one comes back with the next operator.
        let empty = DbQueryRules.withOp(due, onDay, op: "is_empty")
        XCTAssertNil(empty.value)
        XCTAssertEqual(DbQueryRules.withOp(due, empty, op: "on_or_after").value, today)
        XCTAssertEqual(DbQueryRules.withOp(status, DbQueryRules.withOp(status, condition("st", "equals", .string("o2")), op: "is_empty"),
                                           op: "not_equals").value, .string("o1"))
        XCTAssertEqual(DbQueryRules.withOp(titleProp, condition("title", "contains", .string("bert")), op: "starts_with").value, .string("bert"))
    }

    func testOnlyConditionsFilledInAreSentAndEmptyGroupsGo() {
        let filter = DbFilter(combinator: "or", conditions: [
            condition("title", "contains", .string("")),             // not filled in
            condition("title", "contains", .string("bert")),
            condition("due", "is_empty", nil),
            condition("due", "on_or_after", relative("past_days", 7)),
            condition("due", "on_or_after", relative("past_days")),  // no days
            condition("due", "equals", relative("someday")),         // unknown
            condition("rel", "contains", .string("restricted:2")),   // a saved row I cannot read: sent back as it is
        ], groups: [
            DbFilterSubGroup(combinator: "and", conditions: [condition("st", "equals", .string(""))]),
            DbFilterSubGroup(combinator: "or", conditions: [
                condition("due", "between", .object(["start": relative("this_month"), "end": .string("2026-12-31")])),
                condition("due", "between", .object(["start": relative("today")])),
                condition("sc", "gt", .number(3)),
            ]),
        ])
        XCTAssertEqual(filter.size, 11)
        let ready = DbQueryRules.ready(filter)
        XCTAssertEqual(ready.combinator, "or")
        XCTAssertEqual(ready.conditions.count, 4)
        XCTAssertEqual(ready.conditions.map(\.op), ["contains", "is_empty", "on_or_after", "contains"])
        XCTAssertEqual(ready.groups.count, 1)
        XCTAssertEqual(ready.groups[0].combinator, "or")
        XCTAssertEqual(ready.groups[0].conditions.map(\.propId), ["due", "sc"])
        XCTAssertTrue(DbQueryRules.isRestricted(.string("restricted:2")))
        XCTAssertFalse(DbQueryRules.dateReady(relative("next_days", 400)))
        XCTAssertTrue(DbQueryRules.dateReady(relative("next_days", 365)))
    }

    func testTheLimitsAreTheServers() {
        var filter = DbFilter(conditions: Array(repeating: condition("title", "is_empty", nil), count: 19))
        XCTAssertTrue(DbQueryRules.canAdd(filter))
        filter.groups = [DbFilterSubGroup(conditions: [condition("title", "is_empty", nil)])]
        XCTAssertEqual(filter.size, 20)
        XCTAssertFalse(DbQueryRules.canAdd(filter))
        XCTAssertFalse(DbQueryRules.canAddGroup(filter))
        let groups = DbFilter(groups: Array(repeating: DbFilterSubGroup(conditions: [condition("title", "is_empty", nil)]), count: 10))
        XCTAssertTrue(DbQueryRules.canAdd(groups))
        XCTAssertFalse(DbQueryRules.canAddGroup(groups))
        XCTAssertNil(DbQueryRules.search("   "))
        XCTAssertEqual(DbQueryRules.search("  bert 再現 "), "bert 再現")
        XCTAssertEqual(DbQueryRules.search(String(repeating: "あ", count: 250))?.count, 200)
    }

    func testDatesAreADayOrCountedFromToday() {
        XCTAssertEqual(DbQueryRules.dateChoice(.string("2026-12-04")), .exact("2026-12-04"))
        XCTAssertEqual(DbQueryRules.dateChoice(.string("2026-12-04T09:00:00+09:00")), .exact("2026-12-04"))
        XCTAssertEqual(DbQueryRules.dateChoice(relative("this_week")), .relative("this_week", days: nil))
        XCTAssertEqual(DbQueryRules.dateChoice(relative("past_days", 30)), .relative("past_days", days: 30))
        XCTAssertNil(DbQueryRules.dateChoice(nil))
        XCTAssertEqual(DbQueryRules.json(.relative("next_days", days: nil)), relative("next_days", 7))
        XCTAssertEqual(DbQueryRules.json(.relative("today", days: 3)), relative("today"))
        XCTAssertEqual(DbQueryRules.json(.exact("2026-01-31")), .string("2026-01-31"))
    }

    func testAQuerySendsTheFilterTheSortAndTheSearchInTheServersShape() {
        var query = DbQuery(viewId: "v1", limit: 100)
        query.filter = DbFilter(combinator: "and", conditions: [condition("sc", "gte", .number(3))], groups: [
            DbFilterSubGroup(combinator: "or", conditions: [condition("due", "equals", relative("this_month")),
                                                           condition("due", "on_or_after", relative("past_days", 7))]),
        ])
        query.sort = [DbSortKey(propId: "sc", direction: "desc")]
        query.q = "bert"
        query.tz = "Asia/Tokyo"
        XCTAssertEqual(query.json, .object([
            "view_id": .string("v1"),
            "limit": .number(100),
            "tz": .string("Asia/Tokyo"),
            "q": .string("bert"),
            "sort": .array([.object(["prop_id": .string("sc"), "direction": .string("desc")])]),
            "filter": .object([
                "combinator": .string("and"),
                "conditions": .array([.object(["prop_id": .string("sc"), "op": .string("gte"), "value": .number(3)])]),
                "groups": .array([.object([
                    "combinator": .string("or"),
                    "conditions": .array([
                        .object(["prop_id": .string("due"), "op": .string("equals"), "value": relative("this_month")]),
                        .object(["prop_id": .string("due"), "op": .string("on_or_after"), "value": relative("past_days", 7)]),
                    ]),
                ])]),
            ]),
        ]))
        // A condition without a value has none.
        XCTAssertEqual(condition("due", "is_empty", nil).json, .object(["prop_id": .string("due"), "op": .string("is_empty")]))
    }

    func testTheSavedViewsFilterAndSortAreReadBack() throws {
        let json = ##"{"id":"v1","name":"今月","type":"table","columns":[],"sort":[{"prop_id":"due","direction":"desc"}],"filter":{"combinator":"and","conditions":[{"prop_id":"st","op":"equals","value":"o1"},{"prop_id":"rel","op":"contains","value":"restricted:1"}],"groups":[{"combinator":"or","conditions":[{"prop_id":"due","op":"equals","value":{"relative":"this_month"}},{"prop_id":"due","op":"on_or_after","value":{"relative":"past_days","n":7}}]}]},"calcs":{"sc":"sum"},"date_prop_id":null,"group_by":null,"cover":"body","card_size":"medium"}"##
        let view = try JSON.snakeDecoder.decode(DbView.self, from: Data(json.utf8))
        XCTAssertEqual(view.sort, [DbSortKey(propId: "due", direction: "desc")])
        XCTAssertEqual(view.filter?.conditions.map(\.propId), ["st", "rel"])
        XCTAssertEqual(view.filter?.groups.first?.conditions.last?.value, relative("past_days", 7))
        XCTAssertEqual(view.filter?.size, 4)
        // An older server's view (no groups) and one without a filter.
        let old = try JSON.snakeDecoder.decode(DbView.self, from: Data(##"{"id":"v2","filter":{"combinator":"or","conditions":[{"prop_id":"st","op":"is_empty","value":null}]}}"##.utf8))
        XCTAssertEqual(old.filter?.groups, [])
        XCTAssertNil(old.filter?.conditions.first?.value)
        XCTAssertNil(try JSON.snakeDecoder.decode(DbView.self, from: Data(#"{"id":"v3"}"#.utf8)).filter)
        // A filter this version cannot read leaves the view readable.
        let odd = try JSON.snakeDecoder.decode(DbView.self, from: Data(##"{"id":"v4","filter":"???","sort":3}"##.utf8))
        XCTAssertNil(odd.filter)
        XCTAssertEqual(odd.sort, [])
        // The draft starts from it.
        XCTAssertEqual(DbQueryDraft.of(view).sort, view.sort)
        XCTAssertEqual(DbQueryDraft.of(nil), DbQueryDraft(filter: DbFilter(), sort: []))
    }

    func testSavingAViewReplacesOnlyItsFilterAndSort() throws {
        let raw = try JSON.plainDecoder.decode(JSONValue.self, from: Data(##"{"page_id":"db1","views":[{"id":"v0","name":"他"},{"id":"v1","name":"今月","type":"table","columns":[{"prop_id":"sc","width":140,"hidden":false}],"sort":[{"prop_id":"due","direction":"desc"}],"filter":{"combinator":"and","conditions":[{"prop_id":"st","op":"equals","value":"o1"}],"groups":[]},"calcs":{"sc":"sum"},"date_prop_id":null,"group_by":null,"cover":"body","card_size":"medium","host_page_id":null,"future_setting":{"x":1}}]}"##.utf8))
        let draft = DbQueryDraft(filter: DbFilter(combinator: "or", conditions: [
            condition("st", "equals", .string("o2")),
            condition("title", "contains", .string("")),  // not filled in: not saved
        ], groups: [DbFilterSubGroup(combinator: "and", conditions: [condition("due", "on_or_after", relative("past_days", 7))])]),
                                 sort: [DbSortKey(propId: "sc", direction: "asc")])
        let body = try XCTUnwrap(DbQueryRules.savedView(raw, viewId: "v1", draft: draft))
        // Its id goes (ViewIn forbids it); every other key comes back as the server sent it.
        XCTAssertNil(body["id"])
        XCTAssertEqual(body["calcs"], .object(["sc": .string("sum")]))
        XCTAssertEqual(body["columns"], raw["views"]?.arrayValue?[1]["columns"])
        XCTAssertEqual(body["future_setting"], .object(["x": .number(1)]))
        XCTAssertEqual(body["name"], .string("今月"))
        XCTAssertEqual(body["host_page_id"], .null)
        // The filter and the sort are the draft's, as a query sends them.
        XCTAssertEqual(body["filter"], DbQueryRules.ready(draft.filter).json)
        XCTAssertEqual(body["filter"]?["conditions"]?.arrayValue?.count, 1)
        XCTAssertEqual(body["sort"], .array([.object(["prop_id": .string("sc"), "direction": .string("asc")])]))
        XCTAssertNil(DbQueryRules.savedView(raw, viewId: "gone", draft: draft))
        XCTAssertNil(DbQueryRules.savedView(.object([:]), viewId: "v1", draft: draft))
    }

    func testTheCalculationsReadAsTheDesktopShowsThem() throws {
        XCTAssertEqual(DbQueryRules.aggregateText(score, DbAggregate(fn: "sum", value: .number(1200)), locale: ja), "¥1,200")
        XCTAssertEqual(DbQueryRules.aggregateText(titleProp, DbAggregate(fn: "count_all", value: .number(17)), locale: ja), "17")
        XCTAssertEqual(DbQueryRules.aggregateText(titleProp, DbAggregate(fn: "percent_empty", value: .number(0.25)), locale: ja), "25%")
        XCTAssertEqual(DbQueryRules.aggregateText(due, DbAggregate(fn: "date_range", value: .number(12)), locale: ja), "12 日")
        XCTAssertEqual(DbQueryRules.aggregateText(due, DbAggregate(fn: "earliest", value: .string("2026-12-04")), locale: ja, zone: tokyo), "2026/12/04")
        XCTAssertEqual(DbQueryRules.aggregateText(score, DbAggregate(fn: "average", value: nil)), "—")
        XCTAssertEqual(DbQueryRules.calcLabel("sum"), "合計")
        let database = WikiDatabase(pageId: "db", properties: [titleProp, score, due], views: [])
        XCTAssertEqual(DbQueryRules.aggregateLines(database, ["sc": DbAggregate(fn: "sum", value: .number(5)),
                                                              "title": DbAggregate(fn: "count_all", value: .number(2))], locale: ja),
                       ["名前：件数 2", "点数：合計 ¥5"])
        XCTAssertEqual(DbQueryRules.aggregateLines(database, nil), [])
        let answer = try JSON.snakeDecoder.decode(DbQueryOut.self, from: Data(##"{"rows":[],"refs":[],"total":0,"next_cursor":null,"schema_version":1,"aggregates":{"sc":{"fn":"sum","value":112.8},"due":{"fn":"latest","value":null}},"groups":[{"key":"o1","count":1,"hidden":false,"aggregates":{"sc":{"fn":"sum","value":1}}},{"key":"o2","count":0,"hidden":true,"aggregates":null}]}"##.utf8))
        XCTAssertEqual(answer.aggregates?["sc"], DbAggregate(fn: "sum", value: .number(112.8)))
        XCTAssertNil(answer.aggregates?["due"]?.value)
        XCTAssertEqual(answer.groups?.first?.aggregates?["sc"]?.value, .number(1))
        XCTAssertNil(answer.groups?.last?.aggregates)
    }
}

// MARK: - the open database with them

@MainActor
final class WikiDbQueryModelTests: XCTestCase {
    private func api() -> FakeWikiDbApi {
        let api = FakeWikiDbApi()
        let saved = DbView(id: "v1", name: "実験中", type: "table", filter: DbFilter(conditions: [condition("st", "equals", .string("o1"))]),
                           sort: [DbSortKey(propId: "due", direction: "desc")])
        api.database = WikiDatabase(pageId: "db1", schemaVersion: 3, properties: [titleProp, status, due, score],
                                    views: [saved, DbView(id: "v2", type: "calendar", datePropId: "due")])
        return api
    }

    func testTheSavedViewAppliesUntilSomethingIsChangedHere() async {
        let api = api()
        let model = WikiDatabaseModel(databaseId: "db1", api: api, store: Store(), zone: tokyo, reloadDelay: 0)
        await model.load()
        // The saved view's: only its id (the server applies its filter and sort), as before.
        XCTAssertEqual(api.queries.last?.json, .object(["view_id": .string("v1"), "limit": .number(100)]))
        XCTAssertNil(model.draft)
        // A change here: the whole filter and sort go with the device's zone (today of a relative date).
        var draft = DbQueryDraft.of(model.view)
        draft.filter.conditions.append(condition("due", "on_or_after", relative("past_days", 7)))
        draft.filter.conditions.append(condition("title", "contains", .string("")))  // not filled in: not sent
        draft.sort = [DbSortKey(propId: "sc", direction: "asc")]
        await model.apply(draft)
        XCTAssertEqual(model.draftSize, 3)
        let sent = api.queries.last
        XCTAssertEqual(sent?.filter?.conditions.map(\.propId), ["st", "due"])
        XCTAssertEqual(sent?.sort, [DbSortKey(propId: "sc")])
        XCTAssertEqual(sent?.tz, "Asia/Tokyo")
        XCTAssertNil(sent?.q)
        // The saved view's again (only what is not filled in differs): no draft, the view's query.
        var same = DbQueryDraft.of(model.view)
        same.filter.conditions.append(condition("title", "contains", .string("")))
        await model.apply(same)
        XCTAssertNil(model.draft)
        XCTAssertNil(api.queries.last?.filter)
        XCTAssertNil(api.queries.last?.tz)
        // 「元に戻す」.
        await model.apply(draft)
        await model.apply(nil)
        XCTAssertNil(model.draft)
        XCTAssertEqual(api.queries.last?.json, .object(["view_id": .string("v1"), "limit": .number(100)]))
    }

    func testTheSearchGoesWithTheQueryAndAnotherViewStartsWithout() async {
        let api = api()
        let model = WikiDatabaseModel(databaseId: "db1", api: api, store: Store(), zone: tokyo, reloadDelay: 0)
        await model.load()
        let reads = api.queries.count
        await model.setSearch("  bert ")
        XCTAssertEqual(api.queries.last?.q, "bert")
        XCTAssertEqual(api.queries.last?.tz, "Asia/Tokyo")
        XCTAssertEqual(api.queries.count, reads + 1)
        // The same words again (spaces aside): not read again.
        await model.setSearch("bert")
        XCTAssertEqual(api.queries.count, reads + 1)
        var draft = DbQueryDraft.of(model.view)
        draft.sort = []
        await model.apply(draft)
        XCTAssertEqual(api.queries.last?.q, "bert")
        XCTAssertEqual(api.queries.last?.sort, [])
        // Another view: neither the search nor the filter goes with it.
        await model.select(view: "v2")
        XCTAssertNil(model.draft)
        XCTAssertEqual(model.search, "")
        XCTAssertNil(api.queries.last?.q)
        XCTAssertNil(api.queries.last?.filter)
        XCTAssertNotNil(api.queries.last?.range)
    }

    func testAnEditorSavesTheDraftIntoTheViewAndAReaderOrALockedDatabaseCannot() async throws {
        let api = api()
        let model = WikiDatabaseModel(databaseId: "db1", api: api, store: Store(), zone: tokyo, reloadDelay: 0)
        await model.load()
        XCTAssertFalse(model.canSaveView) // nothing changed here
        var draft = DbQueryDraft.of(model.view)
        draft.filter.conditions = [condition("st", "equals", .string("o2"))]
        draft.sort = []
        await model.apply(draft)
        XCTAssertTrue(model.canSaveView)
        try await model.saveView()
        XCTAssertEqual(api.savedViews.map(\.viewId), ["v1"])
        XCTAssertNil(api.savedViews.first?.body["id"])
        XCTAssertEqual(api.savedViews.first?.body["name"], .string("実験中"))
        // Saved: no draft any more, the view's own filter now, the view's query again.
        XCTAssertNil(model.draft)
        XCTAssertFalse(model.canSaveView)
        XCTAssertEqual(model.view?.filter?.conditions.first?.value, .string("o2"))
        XCTAssertEqual(model.view?.sort, [])
        XCTAssertEqual(api.queries.last?.json, .object(["view_id": .string("v1"), "limit": .number(100)]))
        // A reader, and a locked database: not offered.
        let reader = self.api()
        reader.database.myLevel = .view
        let readerModel = WikiDatabaseModel(databaseId: "db1", api: reader, store: Store(), zone: tokyo, reloadDelay: 0)
        await readerModel.load()
        await readerModel.apply(draft)
        XCTAssertNotNil(readerModel.draft)
        XCTAssertFalse(readerModel.canSaveView)
        let locked = self.api()
        locked.database.locked = true
        let lockedModel = WikiDatabaseModel(databaseId: "db1", api: locked, store: Store(), zone: tokyo, reloadDelay: 0)
        await lockedModel.load()
        await lockedModel.apply(draft)
        XCTAssertFalse(lockedModel.canSaveView)
    }

    func testTheCalculationsComeWithTheRowsAndAFilteredListIsNotKeptOffline() async {
        let api = api()
        api.aggregates = ["sc": DbAggregate(fn: "sum", value: .number(42))]
        let store = Store()
        let model = WikiDatabaseModel(databaseId: "db1", api: api, store: store, zone: tokyo, reloadDelay: 0)
        await model.load()
        XCTAssertEqual(model.aggregates?["sc"]?.value, .number(42))
        XCTAssertEqual(WikiDbKept.load(store)?.rows.count, api.rows.count)
        // Searched: the rows on screen are not the view's, so the kept copy stays the view's.
        api.rows = [api.rows[0]]
        await model.setSearch("r1")
        XCTAssertEqual(model.rows.count, 1)
        XCTAssertEqual(WikiDbKept.load(store)?.rows.count, 2)
        // A view without calculations: none shown.
        api.aggregates = nil
        await model.select(view: "v2")
        XCTAssertNil(model.aggregates)
    }
}

// MARK: - an embed of a page-only view (M222, WIKI.md §34.12.4)

@MainActor
final class WikiEmbedViewTests: XCTestCase {
    private func api() -> FakeWikiDbApi {
        let api = FakeWikiDbApi()
        api.database = WikiDatabase(pageId: "db1", schemaVersion: 3, properties: [titleProp, status],
                                    views: [DbView(id: "v1", name: "すべて"), DbView(id: "v2", name: "実験中")])
        api.pageViews = [DbView(id: "n0123456789abcdef0123", name: "このページの絞り込み", filter: DbFilter(conditions: [
            DbFilterCondition(propId: "st", op: "equals", value: .string("o1")),
        ]))]
        return api
    }

    func testAPageOnlyViewIsReadWithItsIdAndItsRowsAreQueriedWithIt() async throws {
        let api = api()
        let phase = try await CanvasEmbedView.fetch(api: api, pageId: "db1", viewId: "n0123456789abcdef0123", names: { _ in "?" }, locale: ja)
        XCTAssertEqual(api.databaseReads, ["n0123456789abcdef0123"])
        XCTAssertEqual(api.queries.last?.viewId, "n0123456789abcdef0123")
        XCTAssertEqual(api.queries.last?.limit, CanvasEmbedView.rowLimit)
        guard case .shown(let viewName, let rows) = phase else { return XCTFail("\(phase)") }
        XCTAssertEqual(viewName, "このページの絞り込み")
        XCTAssertEqual(rows.map(\.id), api.rows.map(\.id))
    }

    func testADatabaseViewNoViewAndAViewGoneStillShow() async throws {
        let api = api()
        _ = try await CanvasEmbedView.fetch(api: api, pageId: "db1", viewId: "v2", names: { _ in "?" }, locale: ja)
        XCTAssertEqual(api.queries.last?.viewId, "v2")
        // No `#view=`: the database's first view, read without `?view=` (as before M222).
        let first = try await CanvasEmbedView.fetch(api: api, pageId: "db1", viewId: nil, names: { _ in "?" }, locale: ja)
        XCTAssertEqual(api.databaseReads.last, .some(nil))
        XCTAssertEqual(api.queries.last?.viewId, "v1")
        guard case .shown(let name, _) = first else { return XCTFail("\(first)") }
        XCTAssertEqual(name, "すべて")
        // A page-only view deleted since (the server does not add it): the first view.
        _ = try await CanvasEmbedView.fetch(api: api, pageId: "db1", viewId: "ngone", names: { _ in "?" }, locale: ja)
        XCTAssertEqual(api.databaseReads.last, "ngone")
        XCTAssertEqual(api.queries.last?.viewId, "v1")
    }

    func testTheClientAsksForTheViewInTheQuery() async throws {
        var seen: [String] = []
        StubProtocol.handler = { request in
            seen.append(request.url!.path + (request.url!.query.map { "?" + $0 } ?? ""))
            return (200, Data(#"{"page_id":"db1","schema_version":1,"properties":[],"views":[],"my_level":"view","row_count":0}"#.utf8))
        }
        defer { StubProtocol.handler = nil }
        let configuration = URLSessionConfiguration.ephemeral
        configuration.protocolClasses = [StubProtocol.self]
        let client = ApiClient(baseUrl: URL(string: "http://server")!, session: URLSession(configuration: configuration))
        client.accessToken = "a"
        _ = try await client.wikiDatabase(id: "db1", view: "n0123456789abcdef0123")
        _ = try await client.wikiDatabase(id: "db1", view: nil)
        XCTAssertEqual(seen, ["/api/v1/wiki/databases/db1?view=n0123456789abcdef0123", "/api/v1/wiki/databases/db1"])
    }
}
