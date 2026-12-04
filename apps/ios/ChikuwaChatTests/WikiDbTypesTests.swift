import XCTest
@testable import ChikuwaChat

/// M229 (docs/WIKI.md §34.16.3, §34.21): the new property types on the phone — the API's shapes of each (statuses with
/// their groups, unique IDs, files cells, rollups) decoded and kept offline, how their cells read (「EQ-12」, a rollup by
/// what it reads as, 🔒), a status's groups (the board's columns, a card's move), the filter's operators and JSON
/// (「グループが」, a unique ID as a number, a rollup by its result, files only empty / not empty, no sort on files), and
/// a files cell's changes.

private let tokyo = TimeZone(identifier: "Asia/Tokyo")!
private let ja = Locale(identifier: "ja_JP")
private let names: WikiDb.Names = { _ in "?" }

private let titleProp = DbProperty(id: "title", name: "", type: "title")
private let stage = DbProperty(id: "st", name: "段階", type: "select", options: [
    DbOption(id: "o1", name: "未定", color: "gray", group: "todo"),
    DbOption(id: "o2", name: "実験中", color: "blue", group: "doing"),
    DbOption(id: "o3", name: "執筆中", color: "purple", group: "doing"),
    DbOption(id: "o4", name: "公開", color: "green", group: "done"),
], status: true)
private let plainSelect = DbProperty(id: "pl", name: "種類", type: "select", options: [DbOption(id: "p1", name: "装置")])
private let equipmentId = DbProperty(id: "eq", name: "", type: "unique_id", uniqueId: DbUniqueIdInfo(prefix: "EQ", next: 13))
private let bareId = DbProperty(id: "n", name: "番号", type: "unique_id", uniqueId: DbUniqueIdInfo(prefix: "", next: 4))
private let attachments = DbProperty(id: "fl", name: "資料", type: "files")
private let rel = DbProperty(id: "rel", name: "論文", type: "relation", relation: DbRelationInfo(databaseId: "db2", databaseTitle: "論文リスト"))
private func rollup(_ id: String, fn: String, result: String, format: String? = nil) -> DbProperty {
    DbProperty(id: id, name: id, type: "rollup",
               rollup: DbRollupInfo(relationPropId: "rel", targetPropId: "pp", fn: fn, result: result, targetType: "number", numberFormat: format))
}
private let total = rollup("sum", fn: "sum", result: "number", format: "yen")
private let average = rollup("avg", fn: "average", result: "number")
private let share = rollup("pct", fn: "percent_checked", result: "percent")
private let latest = rollup("late", fn: "latest", result: "date")
private let span = rollup("span", fn: "date_range", result: "days")
private let titles = rollup("titles", fn: "show_original", result: "list")

private let pdf = DbFileRef(id: "f1", filename: "manual.pdf", contentType: "application/pdf", sizeBytes: 2048)
private let photo = DbFileRef(id: "f2", filename: "front.jpg", contentType: "image/jpeg", sizeBytes: 90000, width: 800, height: 600, hasThumbnail: true)

private func dbRow(_ id: String, props: [String: JSONValue] = [:], computed: [String: DbComputed] = [:]) -> DbRow {
    DbRow(id: id, databaseId: "db1", title: id, props: props, computed: computed)
}

final class WikiDbTypesDecodingTests: XCTestCase {
    func testEachTypesSchemaShapeDecodes() throws {
        let json = ##"""
        {"page_id":"db1","schema_version":7,"my_level":"edit","row_count":2,"views":[
          {"id":"v1","name":"","type":"board","group_by":{"prop_id":"st","date_unit":null,"hidden":[],"hide_empty":false,"status_group":true}},
          {"id":"v2","type":"gallery","cover":"files","cover_prop_id":"fl"}],
         "properties":[
          {"id":"title","name":"","type":"title","options":[]},
          {"id":"st","name":"段階","type":"select","status":true,"options":[
             {"id":"o1","name":"未定","color":"gray","group":"todo"},{"id":"o4","name":"公開","color":"green","group":"done"}]},
          {"id":"pl","name":"種類","type":"select","status":false,"options":[{"id":"p1","name":"装置","color":"blue","group":null}]},
          {"id":"eq","name":"","type":"unique_id","unique_id":{"prefix":"EQ","next":13}},
          {"id":"fl","name":"資料","type":"files"},
          {"id":"sum","name":"合計","type":"rollup","rollup":{"relation_prop_id":"rel","target_prop_id":"pp","fn":"sum","result":"number",
             "target_type":"number","number_format":"yen"}},
          {"id":"hid","name":"読めない","type":"rollup","rollup":{"relation_prop_id":"rel2","target_prop_id":"x","fn":"count_all",
             "result":"number","target_type":null,"number_format":null}},
          {"id":"odd","name":"新しい型","type":"formula","rollup":"???","unique_id":5}
         ]}
        """##
        let db = try JSON.snakeDecoder.decode(WikiDatabase.self, from: Data(json.utf8))
        let st = try XCTUnwrap(db.property("st"))
        XCTAssertTrue(st.isStatus)
        XCTAssertEqual(st.kind, "status")
        XCTAssertEqual(st.options.map(\.group), ["todo", "done"])
        XCTAssertEqual(db.property("pl")?.isStatus, false)
        XCTAssertNil(db.property("pl")?.options.first?.group)
        XCTAssertEqual(db.property("eq")?.uniqueId, DbUniqueIdInfo(prefix: "EQ", next: 13))
        XCTAssertEqual(db.property("eq")?.displayName, "ID")
        XCTAssertEqual(db.property("fl")?.type, "files")
        XCTAssertEqual(db.property("sum")?.rollup, DbRollupInfo(relationPropId: "rel", targetPropId: "pp", fn: "sum", result: "number",
                                                               targetType: "number", numberFormat: "yen"))
        XCTAssertNil(db.property("hid")?.rollup?.targetType)
        // A shape this version cannot read leaves the property as it was (an unknown type, read only).
        XCTAssertNil(db.property("odd")?.rollup)
        XCTAssertNil(db.property("odd")?.uniqueId)
        XCTAssertEqual(db.views.first?.groupBy?.statusGroup, true)
        XCTAssertEqual(db.views.last?.cover, "files")
        // A gallery whose picture is a files property still asks for its pictures (the server reads `cover_prop_id`).
        XCTAssertTrue(db.views.last?.showsCovers == true)
        // The offline copy keeps all of it.
        let kept = try JSON.plainDecoder.decode(WikiDatabase.self, from: JSON.plainEncoder.encode(db))
        XCTAssertEqual(kept, db)
    }

    func testARowsComputedFilesAndRollupsDecode() throws {
        let json = ##"""
        {"id":"r1","database_id":"db1","title":"顕微鏡","props":{"eq":12,"fl":["f2","gone"],"st":"o4"},
         "computed":{
           "fl":[{"id":"f2","filename":"front.jpg","content_type":"image/jpeg","size_bytes":90000,"width":800,"height":600,"has_thumbnail":true}],
           "sum":{"value":1200,"partial":false},
           "titles":{"value":["論文 A","論文 B"],"partial":true},
           "late":{"value":null,"partial":false},
           "odd":"???"}}
        """##
        let row = try JSON.snakeDecoder.decode(DbRow.self, from: Data(json.utf8))
        XCTAssertEqual(WikiDb.filesOf(attachments, row), [photo])
        XCTAssertEqual(WikiDb.rollupOf(total, row), DbRollupValue(value: .number(1200)))
        XCTAssertEqual(WikiDb.rollupOf(titles, row)?.partial, true)
        XCTAssertNil(WikiDb.rollupOf(latest, row)?.value)
        XCTAssertEqual(row.computed["odd"], .other)
        // A rollup is never in `props`; a missing one is empty (a related database I cannot read).
        XCTAssertNil(WikiDb.rollupOf(average, row))
        let kept = try JSON.plainDecoder.decode(DbRow.self, from: JSON.plainEncoder.encode(row))
        XCTAssertEqual(kept.computed["fl"], row.computed["fl"])
        XCTAssertEqual(kept.computed["titles"], row.computed["titles"])
        // A row of an older server has none.
        XCTAssertTrue(try JSON.snakeDecoder.decode(DbRow.self, from: Data(#"{"id":"r2"}"#.utf8)).computed.isEmpty)
    }
}

final class WikiDbTypesTextTests: XCTestCase {
    func testAUniqueIdReadsWithItsPrefix() {
        XCTAssertEqual(WikiDb.uniqueIdText(equipmentId, .number(12)), "EQ-12")
        XCTAssertEqual(WikiDb.uniqueIdText(bareId, .number(3)), "3")
        XCTAssertEqual(WikiDb.uniqueIdText(equipmentId, nil), "")
        XCTAssertEqual(WikiDb.uniqueIdText(equipmentId, .string("12")), "")
        let row = dbRow("r1", props: ["eq": .number(12)])
        XCTAssertEqual(WikiDb.text(equipmentId, row, refs: [:], names: names), "EQ-12")
        XCTAssertFalse(DbRights.isEditable(equipmentId))
    }

    func testARollupReadsByItsResult() {
        let row = dbRow("r1", computed: [
            "sum": .rollup(DbRollupValue(value: .number(1200))),
            "avg": .rollup(DbRollupValue(value: .number(2.123456))),
            "pct": .rollup(DbRollupValue(value: .number(0.25))),
            "late": .rollup(DbRollupValue(value: .string("2026-12-04"))),
            "span": .rollup(DbRollupValue(value: .number(3))),
            "titles": .rollup(DbRollupValue(value: .array([.string("論文 A"), .string("論文 B")]), partial: true)),
        ])
        func text(_ prop: DbProperty) -> String { WikiDb.text(prop, row, refs: [:], names: names, zone: tokyo, locale: ja) }
        XCTAssertEqual(text(total), "¥1,200")
        XCTAssertEqual(text(average), "2.1235")
        XCTAssertEqual(text(share), "25%")
        XCTAssertEqual(text(latest), "2026/12/04")
        XCTAssertEqual(text(span), WikiDb.daysText(3))
        XCTAssertEqual(WikiDb.daysText(3), "3 日")
        // The related values joined; 🔒 when some links were not counted (how many is never said).
        XCTAssertEqual(text(titles), "論文 A, 論文 B 🔒")
        XCTAssertEqual(WikiDb.rollupList(WikiDb.rollupOf(titles, row)!), ["論文 A", "論文 B"])
        // A timed date shows in the zone; nothing computed or none at all is empty.
        let timed = dbRow("r2", computed: ["late": .rollup(DbRollupValue(value: .string("2026-12-04T00:30:00+00:00"))),
                                           "sum": .rollup(DbRollupValue(value: nil, partial: true))])
        XCTAssertEqual(WikiDb.text(latest, timed, refs: [:], names: names, zone: tokyo, locale: ja), "2026/12/04 9:30")
        XCTAssertEqual(WikiDb.text(total, timed, refs: [:], names: names), "")
        XCTAssertEqual(WikiDb.text(average, timed, refs: [:], names: names), "")
        XCTAssertTrue(WikiDb.rollupIsNumeric(total))
        XCTAssertFalse(WikiDb.rollupIsNumeric(latest))
        XCTAssertFalse(WikiDb.rollupIsNumeric(titles))
        XCTAssertFalse(DbRights.isEditable(total))
    }

    func testAFilesCellReadsItsNamesAndCardsMarkIt() {
        let row = dbRow("r1", props: ["fl": .array([.string("f1"), .string("f2")])], computed: ["fl": .files([pdf, photo])])
        XCTAssertEqual(WikiDb.text(attachments, row, refs: [:], names: names), "manual.pdf, front.jpg")
        let fields = WikiDb.card(row, properties: [attachments], refs: [:], names: names)
        XCTAssertEqual(fields.first?.symbol, "paperclip")
        XCTAssertTrue(DbRights.isEditable(attachments))
        XCTAssertNil(pdf.thumbnailPath)
        XCTAssertEqual(photo.thumbnailPath, "/api/v1/attachments/f2/thumbnail")
        // An empty cell leaves no line on a card.
        XCTAssertTrue(WikiDb.card(dbRow("r2"), properties: [attachments, equipmentId, total], refs: [:], names: names).isEmpty)
    }

    func testTheDaysAndTheGroupsInEachLanguage() {
        let language = UILanguage.shared
        let before = language.choice
        defer { language.set(before) }
        language.set(.en)
        XCTAssertEqual(WikiDb.daysText(1), "1 day")
        XCTAssertEqual(WikiDb.daysText(3), "3 days")
        XCTAssertEqual(WikiDb.statusGroupName("todo"), "To-do")
        XCTAssertEqual(WikiDb.statusGroupName("done"), "Complete")
        XCTAssertEqual(DbQueryRules.opLabel("group_is_not"), "Group is not")
        language.set(.zhHans)
        XCTAssertEqual(WikiDb.daysText(3), "3 天")
        XCTAssertEqual(WikiDb.statusGroupName("done"), "已完成")
        language.set(.ja)
        XCTAssertEqual(WikiDb.daysText(3), "3 日")
        XCTAssertEqual(WikiDb.statusGroupName("doing"), "進行中")
    }

    func testTheNewTypesNames() {
        XCTAssertEqual(WikiDb.typeName("rollup"), "ロールアップ")
        XCTAssertEqual(WikiDb.typeName("files"), "ファイル")
        XCTAssertEqual(WikiDb.typeName("status"), "ステータス")
        XCTAssertEqual(DbProperty(id: "x", name: "", type: "select", status: true).displayName, "ステータス")
        XCTAssertEqual(WikiRowPropertiesView.symbol("rollup"), "sum")
        XCTAssertEqual(WikiRowPropertiesView.symbol(stage.kind), "circle.dashed")
    }
}

final class WikiDbStatusTests: XCTestCase {
    func testAStatusesGroupsNameAndChipTheBoardsColumns() {
        XCTAssertEqual(WikiDb.statusGroups, ["todo", "doing", "done"])
        XCTAssertEqual(WikiDb.groupName(stage, key: "todo", unit: nil, names: names), "未着手")
        XCTAssertEqual(WikiDb.groupName(stage, key: "doing", unit: nil, names: names), "進行中")
        XCTAssertEqual(WikiDb.groupName(stage, key: "done", unit: nil, names: names), "完了")
        XCTAssertEqual(WikiDb.groupName(stage, key: "", unit: nil, names: names), "なし")
        // The options' own columns (a board by the options) as before.
        XCTAssertEqual(WikiDb.groupName(stage, key: "o2", unit: nil, names: names), "実験中")
        let chip = WikiDb.groupOption(stage, key: "done")
        XCTAssertEqual(chip?.color, "green")
        XCTAssertEqual(chip?.group, "done")
        XCTAssertEqual(WikiDb.groupOption(stage, key: "o3")?.name, "執筆中")
        // A plain select has no groups: an unknown key is 「なし」 as before.
        XCTAssertEqual(WikiDb.groupName(plainSelect, key: "done", unit: nil, names: names), "なし")
        XCTAssertNil(WikiDb.groupOption(plainSelect, key: "done"))
    }

    func testTheOptionsUnderTheirGroupsAndTheGroupOfAnOption() {
        XCTAssertEqual(WikiDb.statusSections(stage).map(\.group), ["todo", "doing", "done"])
        XCTAssertEqual(WikiDb.statusSections(stage)[1].options.map(\.id), ["o2", "o3"])
        XCTAssertEqual(WikiDb.statusGroupOf(stage, "o3"), "doing")
        XCTAssertNil(WikiDb.statusGroupOf(stage, "gone"))
        XCTAssertEqual(WikiDb.groupFirstOption(stage, "doing"), "o2")
        // An option without a group (an older client) is filed under 未着手; an empty group is left out.
        let older = DbProperty(id: "s", name: "", type: "select", options: [DbOption(id: "a", name: "A"), DbOption(id: "b", name: "B", group: "done")],
                               status: true)
        XCTAssertEqual(WikiDb.statusSections(older).map(\.group), ["todo", "done"])
    }

    func testACardMovedToAGroupKeepsItsOptionInItOrTakesTheFirst() {
        let inDoing = dbRow("r1", props: ["st": .string("o3")])
        // Already in the group: its option stays.
        XCTAssertEqual(WikiDb.boardValue(stage, inDoing, from: "todo", to: "doing"), .string("o3"))
        XCTAssertEqual(WikiDb.boardValue(stage, inDoing, from: "doing", to: "done"), .string("o4"))
        XCTAssertEqual(WikiDb.boardValue(stage, inDoing, from: "doing", to: "todo"), .string("o1"))
        XCTAssertEqual(WikiDb.boardValue(stage, inDoing, from: "doing", to: ""), .null)
        // A group without options: its key (the server picks or refuses).
        let empty = DbProperty(id: "st", name: "", type: "select", options: [DbOption(id: "o1", name: "未定", group: "todo")], status: true)
        XCTAssertEqual(WikiDb.boardValue(empty, inDoing, from: "todo", to: "done"), .string("done"))
        // A board by the options moves to the option as before.
        XCTAssertEqual(WikiDb.boardValue(stage, inDoing, from: "o3", to: "o2"), .string("o2"))
    }

    @MainActor
    func testABoardByTheGroupsShowsThreeColumnsAndAMoveWritesTheGroupsOption() async throws {
        let api = FakeWikiDbApi()
        let board = DbView(id: "b", type: "board", groupBy: DbGroupBy(propId: "st", statusGroup: true))
        api.database = WikiDatabase(pageId: "db1", schemaVersion: 3, properties: [titleProp, stage], views: [board])
        api.rows = [dbRow("r1", props: ["st": .string("o1")]), dbRow("r2", props: ["st": .string("o3")])]
        api.groupOrder = ["todo", "doing", "done", ""]
        api.grouping = { row in
            guard let option = row.props["st"]?.stringValue else { return [""] }
            return [WikiDb.statusGroupOf(stage, option) ?? ""]
        }
        let model = WikiDatabaseModel(databaseId: "db1", api: api, store: Store(), reloadDelay: 0)
        await model.load()
        XCTAssertEqual(model.groupProp?.id, "st")
        XCTAssertEqual(model.sections?.map(\.key), ["todo", "doing", "done", ""])
        XCTAssertEqual(model.sections?.map { WikiDb.groupName(stage, key: $0.key, unit: nil, names: names) }, ["未着手", "進行中", "完了", "なし"])
        XCTAssertTrue(model.canMoveCards)
        let card = try XCTUnwrap(model.rows.first { $0.id == "r1" })
        try await model.move(card, from: "todo", to: "done", delays: [])
        XCTAssertEqual(api.moves.last?.move.set, ["st": .string("o4")])
        await model.settled()
        XCTAssertEqual(model.sections?.first { $0.key == "done" }?.rows.map(\.id), ["r1"])
    }
}

final class WikiDbTypesQueryTests: XCTestCase {
    func testTheOperatorsOfTheNewTypes() {
        let number = ["equals", "not_equals", "gt", "gte", "lt", "lte", "is_empty", "is_not_empty"]
        XCTAssertEqual(DbQueryRules.ops(equipmentId), number)
        XCTAssertEqual(DbQueryRules.ops(total), number)
        XCTAssertEqual(DbQueryRules.ops(share), number)
        XCTAssertEqual(DbQueryRules.ops(span), number)
        XCTAssertEqual(DbQueryRules.ops(latest), DbQueryRules.ops("date"))
        XCTAssertEqual(DbQueryRules.ops(titles), DbQueryRules.ops("text"))
        XCTAssertEqual(DbQueryRules.ops(attachments), ["is_empty", "is_not_empty"])
        XCTAssertEqual(DbQueryRules.ops(stage), ["equals", "not_equals", "is_empty", "is_not_empty", "group_is", "group_is_not"])
        XCTAssertEqual(DbQueryRules.ops(plainSelect), ["equals", "not_equals", "is_empty", "is_not_empty"])
        XCTAssertEqual(DbQueryRules.opLabel("group_is"), "グループが")
        XCTAssertEqual(DbQueryRules.opLabel("group_is_not"), "グループが次以外")
        let database = WikiDatabase(pageId: "db1", properties: [titleProp, stage, equipmentId, attachments, rel, total, latest, titles], views: [])
        XCTAssertEqual(DbQueryRules.filterable(database).map(\.id), ["title", "st", "eq", "fl", "rel", "sum", "late", "titles"])
        // Files and relations are not sorted (the server's 400).
        XCTAssertEqual(DbQueryRules.sortable(database).map(\.id), ["title", "st", "eq", "sum", "late", "titles"])
    }

    func testNewConditionsAndTheGroupOperatorsValues() {
        XCTAssertEqual(DbQueryRules.newCondition(equipmentId), DbFilterCondition(propId: "eq", op: "equals", value: .number(0)))
        XCTAssertEqual(DbQueryRules.newCondition(total), DbFilterCondition(propId: "sum", op: "equals", value: .number(0)))
        XCTAssertEqual(DbQueryRules.newCondition(latest), DbFilterCondition(propId: "late", op: "equals", value: DbQueryRules.today))
        XCTAssertEqual(DbQueryRules.newCondition(titles), DbFilterCondition(propId: "titles", op: "contains", value: .string("")))
        XCTAssertEqual(DbQueryRules.newCondition(attachments), DbFilterCondition(propId: "fl", op: "is_empty", value: nil))
        let start = DbQueryRules.newCondition(stage)
        XCTAssertEqual(start, DbFilterCondition(propId: "st", op: "equals", value: .string("o1")))
        // To 「グループが」: a group; back to an option's operator: the first option.
        let group = DbQueryRules.withOp(stage, start, op: "group_is")
        XCTAssertEqual(group.value, .string("todo"))
        XCTAssertEqual(DbQueryRules.withOp(stage, DbFilterCondition(propId: "st", op: "group_is", value: .string("done")), op: "group_is_not").value,
                       .string("done"))
        XCTAssertEqual(DbQueryRules.withOp(stage, group, op: "not_equals").value, .string("o1"))
        XCTAssertNil(DbQueryRules.withOp(stage, group, op: "is_empty").value)
        XCTAssertEqual(DbQueryRules.withOp(stage, DbFilterCondition(propId: "st", op: "is_empty"), op: "group_is").value, .string("todo"))
        // A date rollup moves to 「期間」 like a date.
        let between = DbQueryRules.withOp(latest, DbQueryRules.newCondition(latest), op: "between")
        XCTAssertEqual(between.value, .object(["start": DbQueryRules.today, "end": DbQueryRules.today]))
    }

    func testTheQuerySendsM221sShapes() {
        let filter = DbFilter(combinator: "and", conditions: [
            DbFilterCondition(propId: "st", op: "group_is_not", value: .string("done")),
            DbFilterCondition(propId: "eq", op: "gte", value: .number(10)),
            DbFilterCondition(propId: "fl", op: "is_not_empty"),
        ], groups: [DbFilterSubGroup(combinator: "or", conditions: [
            DbFilterCondition(propId: "sum", op: "gt", value: .number(1000)),
            DbFilterCondition(propId: "late", op: "on_or_after", value: .object(["relative": .string("past_days"), "n": .number(7)])),
            DbFilterCondition(propId: "titles", op: "contains", value: .string("")),
        ])])
        var query = DbQuery(viewId: "v1")
        query.filter = DbQueryRules.ready(filter)
        query.sort = [DbSortKey(propId: "eq", direction: "desc")]
        let expected: JSONValue = .object([
            "limit": .number(100), "view_id": .string("v1"),
            "filter": .object([
                "combinator": .string("and"),
                "conditions": .array([
                    .object(["prop_id": .string("st"), "op": .string("group_is_not"), "value": .string("done")]),
                    .object(["prop_id": .string("eq"), "op": .string("gte"), "value": .number(10)]),
                    .object(["prop_id": .string("fl"), "op": .string("is_not_empty")]),
                ]),
                "groups": .array([.object(["combinator": .string("or"), "conditions": .array([
                    .object(["prop_id": .string("sum"), "op": .string("gt"), "value": .number(1000)]),
                    .object(["prop_id": .string("late"), "op": .string("on_or_after"),
                             "value": .object(["relative": .string("past_days"), "n": .number(7)])]),
                ])])]),
            ]),
            "sort": .array([.object(["prop_id": .string("eq"), "direction": .string("desc")])]),
        ])
        XCTAssertEqual(query.json, expected)
        // A saved view's 「グループが」 reads back as it was.
        let saved = try? JSON.snakeDecoder.decode(DbFilter.self, from: Data(##"{"combinator":"and","conditions":[{"prop_id":"st","op":"group_is","value":"doing"}]}"##.utf8))
        XCTAssertEqual(saved?.conditions.first, DbFilterCondition(propId: "st", op: "group_is", value: .string("doing")))
    }

    func testARollupsCalculationTakesItsFormat() {
        XCTAssertEqual(DbQueryRules.aggregateText(total, DbAggregate(fn: "sum", value: .number(3600)), locale: ja), "¥3,600")
        XCTAssertEqual(DbQueryRules.aggregateText(share, DbAggregate(fn: "average", value: .number(0.5)), locale: ja), "50%")
        XCTAssertEqual(DbQueryRules.aggregateText(equipmentId, DbAggregate(fn: "count_all", value: .number(12)), locale: ja), "12")
        XCTAssertEqual(DbQueryRules.aggregateText(latest, DbAggregate(fn: "date_range", value: .number(5)), locale: ja), "5 日")
    }
}

final class WikiDbFilesCellTests: XCTestCase {
    func testAddingAndRemovingFilesWritesTheIds() {
        let row = dbRow("r1", props: ["fl": .array([.string("f1"), .string("gone"), .string("f2")])], computed: ["fl": .files([pdf, photo])])
        // A file gone since is dropped from what is written back.
        XCTAssertEqual(WikiDb.fileIds(attachments, row), ["f1", "f2"])
        XCTAssertEqual(WikiDb.filesValue(["f1", "f2"], adding: ["u1", "f2"]), .array([.string("f1"), .string("f2"), .string("u1")]))
        XCTAssertEqual(WikiDb.filesValue(["f1", "f2"], removing: "f1"), .array([.string("f2")]))
        XCTAssertEqual(WikiDb.filesValue(["f1"], removing: "f1"), .null)
        // A cell the server sent without its ids: the files it shows.
        XCTAssertEqual(WikiDb.fileIds(attachments, dbRow("r2", computed: ["fl": .files([photo])])), ["f2"])
    }

    func testAFileTakenOffGoesAtOnce() {
        let row = dbRow("r1", props: ["fl": .array([.string("f1"), .string("f2")])], computed: ["fl": .files([pdf, photo])])
        let next = WikiDb.applying(row, propId: "fl", value: .array([.string("f2")]), type: "files")
        XCTAssertEqual(WikiDb.filesOf(attachments, next), [photo])
        XCTAssertEqual(next.props["fl"], .array([.string("f2")]))
        let cleared = WikiDb.applying(row, propId: "fl", value: .null, type: "files")
        XCTAssertTrue(WikiDb.filesOf(attachments, cleared).isEmpty)
        XCTAssertNil(cleared.props["fl"])
    }

    @MainActor
    func testTheRowPageWritesAFilesCell() async throws {
        let api = FakeWikiDbApi()
        api.database = WikiDatabase(pageId: "db1", schemaVersion: 3, properties: [titleProp, attachments], views: [DbView(id: "v1")])
        api.rows = [dbRow("r1", props: ["fl": .array([.string("f1"), .string("f2")])], computed: ["fl": .files([pdf, photo])])]
        let model = WikiRowModel(rowId: "r1", api: api, store: Store())
        await model.load()
        let row = try XCTUnwrap(model.detail?.row)
        try await model.set("fl", WikiDb.filesValue(WikiDb.fileIds(attachments, row), removing: "f1"))
        XCTAssertEqual(api.writes.last?.set, ["fl": .array([.string("f2")])])
        XCTAssertEqual(model.detail.map { WikiDb.filesOf(attachments, $0.row) }, [photo])
        try await model.set("fl", WikiDb.filesValue(["f2"], adding: ["u9"]))
        XCTAssertEqual(api.writes.last?.set, ["fl": .array([.string("f2"), .string("u9")])])
    }
}
