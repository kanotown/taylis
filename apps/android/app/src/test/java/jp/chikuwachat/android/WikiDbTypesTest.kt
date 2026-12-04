package jp.chikuwachat.android

import jp.chikuwachat.android.api.Codec
import jp.chikuwachat.android.api.DatabaseOut
import jp.chikuwachat.android.api.DbAggregate
import jp.chikuwachat.android.api.DbGroupBy
import jp.chikuwachat.android.api.DbOption
import jp.chikuwachat.android.api.DbProperty
import jp.chikuwachat.android.api.DbRollup
import jp.chikuwachat.android.api.DbRow
import jp.chikuwachat.android.api.DbRowDetail
import jp.chikuwachat.android.api.DbRowGroup
import jp.chikuwachat.android.api.DbRowQueryOut
import jp.chikuwachat.android.api.DbUniqueId
import jp.chikuwachat.android.api.DbView
import jp.chikuwachat.android.sync.DatabaseSession
import jp.chikuwachat.android.sync.DbCellContext
import jp.chikuwachat.android.sync.DbCond
import jp.chikuwachat.android.sync.DbCondGroup
import jp.chikuwachat.android.sync.DbDraft
import jp.chikuwachat.android.sync.DbFileRef
import jp.chikuwachat.android.sync.DbGroupWords
import jp.chikuwachat.android.sync.DbQueryOptions
import jp.chikuwachat.android.sync.RowSession
import jp.chikuwachat.android.sync.WikiDb
import jp.chikuwachat.android.sync.WikiDbOptions
import jp.chikuwachat.android.sync.WikiDbQuery
import jp.chikuwachat.android.sync.WikiDbSnapshot
import jp.chikuwachat.android.sync.WikiDbTypes
import jp.chikuwachat.android.sync.WikiDbViews
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.LocalDate
import java.time.ZoneId
import java.util.Locale

private val ZONE = ZoneId.of("Asia/Tokyo")

private val TITLE_PROP = DbProperty("title", "", "title")
private val STAGE = DbProperty(
    "st", "段階", "select", status = true,
    options = listOf(
        DbOption("o1", "未定", "gray", "todo"), DbOption("o2", "実験中", "blue", "doing"),
        DbOption("o3", "執筆中", "purple", "doing"), DbOption("o4", "公開", "green", "done"),
    ),
)
private val PLAIN = DbProperty("pl", "種類", "select", options = listOf(DbOption("p1", "装置")))
private val EQ = DbProperty("eq", "ID", "unique_id", uniqueId = DbUniqueId("EQ", 13))
private val BARE = DbProperty("n", "番号", "unique_id", uniqueId = DbUniqueId("", 4))
private val FILES = DbProperty("fl", "資料", "files")
private fun rollup(id: String, fn: String, result: String, format: String? = null) =
    DbProperty(id, id, "rollup", rollup = DbRollup("rel", "pp", fn, result, "number", format))
private val TOTAL = rollup("sum", "sum", "number", "yen")
private val AVERAGE = rollup("avg", "average", "number")
private val SHARE = rollup("pct", "percent_checked", "percent")
private val LATEST = rollup("late", "latest", "date")
private val SPAN = rollup("span", "date_range", "days")
private val TITLES = rollup("titles", "show_original", "list")

private val PDF = buildJsonObject {
    put("id", "f1"); put("filename", "manual.pdf"); put("content_type", "application/pdf"); put("size_bytes", 2048)
    put("width", JsonNull); put("height", JsonNull); put("has_thumbnail", false)
}
private val PHOTO = buildJsonObject {
    put("id", "f2"); put("filename", "front.jpg"); put("content_type", "image/jpeg"); put("size_bytes", 90000)
    put("width", 800); put("height", 600); put("has_thumbnail", true)
}
private fun rolled(value: JsonElement?, partial: Boolean = false) = buildJsonObject { put("value", value ?: JsonNull); put("partial", partial) }
private fun ids(vararg id: String) = JsonArray(id.map(::JsonPrimitive))

private fun row(id: String, props: Map<String, JsonElement> = emptyMap(), computed: Map<String, JsonElement> = emptyMap()) =
    DbRow(id = id, databaseId = "db1", title = id, props = props, computed = computed)

private val CTX = DbCellContext(
    names = { "?" }, refs = emptyMap(), hidden = "アクセスできないページ", untitled = "無題", zone = ZONE, locale = Locale.JAPAN,
    days = { "$it 日" },
)

/**
 * M229 (docs/WIKI.md §34.16.3, §34.21): the new property types on the phone — the API's shapes (statuses with their
 * groups, unique IDs, files cells, rollups) read and kept offline, how their cells read, a status's groups (the board's
 * columns, a card's move), the filter's operators and JSON, and a files cell's changes.
 */
class WikiDbTypesTest {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Unconfined)
    private var ids = 0
    private fun options() = WikiDbOptions(newId = { "op${++ids}" }, retryWait = {}, zone = { ZONE }, today = { LocalDate.of(2026, 12, 4) }, now = { 7_000L })

    @Test
    fun eachTypesSchemaAndRowShapeReads() {
        val db = Codec.snake.decodeFromString(
            DatabaseOut.serializer(),
            """
            {"page_id":"db1","schema_version":7,"my_level":"edit","views":[
              {"id":"v1","type":"board","group_by":{"prop_id":"st","hidden":[],"hide_empty":false,"status_group":true}},
              {"id":"v2","type":"gallery","cover":"files","cover_prop_id":"fl"}],
             "properties":[
              {"id":"st","name":"段階","type":"select","status":true,"options":[{"id":"o1","name":"未定","color":"gray","group":"todo"}]},
              {"id":"pl","name":"種類","type":"select","status":false,"options":[{"id":"p1","name":"装置","color":"blue","group":null}]},
              {"id":"eq","name":"","type":"unique_id","unique_id":{"prefix":"EQ","next":13}},
              {"id":"fl","name":"資料","type":"files"},
              {"id":"sum","name":"合計","type":"rollup","rollup":{"relation_prop_id":"rel","target_prop_id":"pp","fn":"sum","result":"number",
                 "target_type":"number","number_format":"yen"}}]}
            """.trimIndent(),
        )
        assertTrue(WikiDbTypes.isStatus(db.properties[0]))
        assertEquals("status", WikiDbTypes.kind(db.properties[0]))
        assertEquals("todo", db.properties[0].options[0].group)
        assertFalse(WikiDbTypes.isStatus(db.properties[1]))
        assertNull(db.properties[1].options[0].group)
        assertEquals(DbUniqueId("EQ", 13), db.properties[2].uniqueId)
        assertEquals(DbRollup("rel", "pp", "sum", "number", "number", "yen"), db.properties[4].rollup)
        assertTrue(db.views[0].groupBy!!.statusGroup)
        // A gallery whose picture is a files property still asks for its pictures (the server reads `cover_prop_id`).
        assertTrue(WikiDbViews.queryOptions(db.views[1], ZONE).covers)

        val row = Codec.snake.decodeFromString(
            DbRow.serializer(),
            """
            {"id":"r1","props":{"eq":12,"fl":["f2","gone"]},"computed":{
              "fl":[{"id":"f2","filename":"front.jpg","content_type":"image/jpeg","size_bytes":90000,"width":800,"height":600,"has_thumbnail":true}],
              "sum":{"value":1200,"partial":false},"titles":{"value":["論文 A"],"partial":true},"late":{"value":null,"partial":false}}}
            """.trimIndent(),
        )
        assertEquals(listOf(DbFileRef("f2", "front.jpg", "image/jpeg", 90000, 800, 600, true)), WikiDbTypes.filesOf(FILES, row))
        assertEquals(JsonPrimitive(1200), WikiDbTypes.rollupOf(TOTAL, row)!!.value)
        assertTrue(WikiDbTypes.rollupOf(TITLES, row)!!.partial)
        assertNull(WikiDbTypes.rollupOf(LATEST, row)!!.value)
        assertNull(WikiDbTypes.rollupOf(AVERAGE, row))
        // The offline copy keeps them as they came.
        val kept = WikiDbSnapshot("db1", database = db, rows = listOf(row))
        val back = Codec.snake.decodeFromString(WikiDbSnapshot.serializer(), Codec.snake.encodeToString(WikiDbSnapshot.serializer(), kept))
        assertEquals(kept, back)
        // A row of an older server has none.
        assertTrue(Codec.snake.decodeFromString(DbRow.serializer(), """{"id":"r2"}""").computed.isEmpty())
    }

    @Test
    fun aUniqueIdReadsWithItsPrefix() {
        assertEquals("EQ-12", WikiDbTypes.uniqueIdText(EQ, JsonPrimitive(12)))
        assertEquals("3", WikiDbTypes.uniqueIdText(BARE, JsonPrimitive(3)))
        assertEquals("", WikiDbTypes.uniqueIdText(EQ, null))
        assertEquals("", WikiDbTypes.uniqueIdText(EQ, JsonPrimitive("12")))
        assertEquals("EQ-12", WikiDb.cellText(EQ, row("r1", mapOf("eq" to JsonPrimitive(12))), CTX))
        assertFalse(WikiDb.canEditCell("edit", EQ))
    }

    @Test
    fun aRollupReadsByItsResult() {
        val r = row(
            "r1",
            computed = mapOf(
                "sum" to rolled(JsonPrimitive(1200)), "avg" to rolled(JsonPrimitive(2.123456)), "pct" to rolled(JsonPrimitive(0.25)),
                "late" to rolled(JsonPrimitive("2026-12-04")), "span" to rolled(JsonPrimitive(3)),
                "titles" to rolled(buildJsonArray { add(JsonPrimitive("論文 A")); add(JsonPrimitive("論文 B")) }, partial = true),
            ),
        )
        assertEquals("￥1,200", WikiDb.cellText(TOTAL, r, CTX).replace('¥', '￥'))
        assertEquals("2.1235", WikiDb.cellText(AVERAGE, r, CTX))
        assertEquals("25%", WikiDb.cellText(SHARE, r, CTX))
        assertEquals("2026/12/04", WikiDb.cellText(LATEST, r, CTX))
        assertEquals("3 日", WikiDb.cellText(SPAN, r, CTX))
        // The related values joined; 🔒 when some links were not counted (how many is never said).
        assertEquals("論文 A, 論文 B 🔒", WikiDb.cellText(TITLES, r, CTX))
        assertEquals(listOf("論文 A", "論文 B"), WikiDbTypes.rollupList(WikiDbTypes.rollupOf(TITLES, r)!!, Locale.JAPAN))
        // A time in the zone; nothing computed, or none at all, is empty.
        val timed = row("r2", computed = mapOf("late" to rolled(JsonPrimitive("2026-12-04T00:30:00+00:00")), "sum" to rolled(null, partial = true)))
        assertEquals("2026/12/04 9:30", WikiDb.cellText(LATEST, timed, CTX))
        assertEquals("", WikiDb.cellText(TOTAL, timed, CTX))
        assertEquals("", WikiDb.cellText(AVERAGE, timed, CTX))
        assertTrue(WikiDbTypes.rollupIsNumeric(TOTAL))
        assertFalse(WikiDbTypes.rollupIsNumeric(LATEST))
        assertFalse(WikiDbTypes.rollupIsNumeric(TITLES))
        assertFalse(WikiDb.canEditCell("full", TOTAL))
    }

    @Test
    fun aFilesCellReadsItsNamesAndIsEdited() {
        val r = row("r1", mapOf("fl" to ids("f1", "gone", "f2")), mapOf("fl" to JsonArray(listOf(PDF, PHOTO))))
        assertEquals("manual.pdf, front.jpg", WikiDb.cellText(FILES, r, CTX))
        assertTrue(WikiDb.canEditCell("edit", FILES))
        assertFalse(WikiDb.canEditCell("view", FILES))
        val files = WikiDbTypes.filesOf(FILES, r)
        assertNull(files[0].thumbnailPath)
        assertEquals("/api/v1/attachments/f2/thumbnail", files[1].thumbnailPath)
        // A file gone since is dropped from what is written back.
        assertEquals(listOf("f1", "f2"), WikiDbTypes.fileIds(FILES, r))
        assertEquals(ids("f1", "f2", "u1"), WikiDbTypes.filesValue(listOf("f1", "f2"), added = listOf("u1", "f2")))
        assertEquals(ids("f2"), WikiDbTypes.filesValue(listOf("f1", "f2"), removed = "f1"))
        assertEquals(JsonNull, WikiDbTypes.filesValue(listOf("f1"), removed = "f1"))
        assertEquals(listOf("f2"), WikiDbTypes.fileIds(FILES, row("r2", computed = mapOf("fl" to JsonArray(listOf(PHOTO))))))
        // A file taken off goes at once.
        val next = WikiDb.applyLocal(r, "fl", ids("f2"), "files")
        assertEquals(listOf("f2"), WikiDbTypes.filesOf(FILES, next).map { it.id })
        assertEquals(ids("f2"), next.props["fl"])
        val cleared = WikiDb.applyLocal(r, "fl", JsonNull, "files")
        assertTrue(WikiDbTypes.filesOf(FILES, cleared).isEmpty())
        assertNull(cleared.props["fl"])
        // An empty cell leaves no line on a card.
        assertTrue(WikiDb.card(row("r3"), listOf(FILES, EQ, TOTAL), CTX, "名前").lines.isEmpty())
    }

    @Test
    fun theRowPageWritesAFilesCell() = runBlocking {
        val api = FakeWikiDbApi()
        val db = DatabaseOut(pageId = "db1", schemaVersion = 3, properties = listOf(TITLE_PROP, FILES), views = listOf(DbView("v1")), myLevel = "edit")
        api.db = db
        api.detail = DbRowDetail(row("r1", mapOf("fl" to ids("f1", "f2")), mapOf("fl" to JsonArray(listOf(PDF, PHOTO)))), db)
        val session = RowSession("r1", api, scope, options())
        session.refresh()
        val current = session.detail!!.row
        assertTrue(session.save("fl", WikiDbTypes.filesValue(WikiDbTypes.fileIds(FILES, current), removed = "f1")))
        assertEquals("""{"fl":["f2"]}""", api.ops.last().first.toString())
        assertEquals(listOf("f2"), WikiDbTypes.filesOf(FILES, session.detail!!.row).map { it.id })
        assertTrue(session.save("fl", WikiDbTypes.filesValue(listOf("f2"), added = listOf("u9"))))
        assertEquals("""{"fl":["f2","u9"]}""", api.ops.last().first.toString())
    }

    @Test
    fun aStatusesGroupsNameTheBoardsColumnsAndACardTakesTheGroupsOption() {
        val words = DbGroupWords("なし", "オン", "オフ", { "$it の週" }, "y年M月", statusGroup = { mapOf("todo" to "未着手", "doing" to "進行中", "done" to "完了").getValue(it) })
        assertEquals("未着手", WikiDbViews.groupLabel(STAGE, "todo", null, CTX, words))
        assertEquals("完了", WikiDbViews.groupLabel(STAGE, "done", null, CTX, words))
        assertEquals("なし", WikiDbViews.groupLabel(STAGE, "", null, CTX, words))
        assertEquals("実験中", WikiDbViews.groupLabel(STAGE, "o2", null, CTX, words))
        assertEquals("なし", WikiDbViews.groupLabel(PLAIN, "done", null, CTX, words))
        assertEquals("green", WikiDbViews.groupColor(STAGE, "done"))
        assertEquals("blue", WikiDbViews.groupColor(STAGE, "o2"))
        assertEquals("done", WikiDbViews.groupMark(STAGE, "done"))
        assertEquals("doing", WikiDbViews.groupMark(STAGE, "o3"))
        assertNull(WikiDbViews.groupMark(PLAIN, "p1"))
        // The options under their groups; an option without one (an older client) is under 未着手.
        assertEquals(listOf("todo", "doing", "done"), WikiDbTypes.sections(STAGE).map { it.first })
        assertEquals(listOf("o2", "o3"), WikiDbTypes.sections(STAGE)[1].second.map { it.id })
        val older = DbProperty("s", "", "select", status = true, options = listOf(DbOption("a", "A"), DbOption("b", "B", group = "done")))
        assertEquals(listOf("todo", "done"), WikiDbTypes.sections(older).map { it.first })
        // A card in 執筆中 keeps it in 進行中, takes 公開 in 完了, and 「なし」 clears it.
        val card = row("r1", mapOf("st" to JsonPrimitive("o3")))
        assertEquals("""{"st":"o3"}""", WikiDbViews.moveSet(STAGE, card, "todo", "doing").toString())
        assertEquals("""{"st":"o4"}""", WikiDbViews.moveSet(STAGE, card, "doing", "done").toString())
        assertEquals("""{"st":"o1"}""", WikiDbViews.moveSet(STAGE, card, "doing", "todo").toString())
        assertEquals("""{"st":null}""", WikiDbViews.moveSet(STAGE, card, "doing", "").toString())
        // A group without options: its key (the server picks or refuses); a board by the options as before.
        val empty = DbProperty("st", "", "select", status = true, options = listOf(DbOption("o1", "未定", group = "todo")))
        assertEquals("""{"st":"done"}""", WikiDbViews.moveSet(empty, card, "todo", "done").toString())
        assertEquals("""{"st":"o2"}""", WikiDbViews.moveSet(STAGE, card, "o3", "o2").toString())
    }

    @Test
    fun aBoardByTheGroupsMovesItsCards() = runBlocking {
        val board = DbView("b", type = "board", groupBy = DbGroupBy("st", statusGroup = true))
        val db = DatabaseOut(pageId = "db1", schemaVersion = 3, properties = listOf(TITLE_PROP, STAGE), views = listOf(board), myLevel = "edit")
        val r1 = row("r1", mapOf("st" to JsonPrimitive("o1")))
        val r2 = row("r2", mapOf("st" to JsonPrimitive("o3")))
        val api = FakeWikiDbApi().apply {
            this.db = db
            answer = {
                DbRowQueryOut(
                    listOf(r1, r2), emptyList(), 2, null, 3,
                    groups = listOf(DbRowGroup("todo", 1), DbRowGroup("doing", 1), DbRowGroup("done", 0), DbRowGroup("", 0)),
                    rowGroups = listOf("todo", "doing"),
                )
            }
        }
        val session = DatabaseSession("db1", api, null, scope, options())
        session.refresh()
        assertEquals(listOf("todo", "doing", "done", ""), session.sections!!.map { it.key })
        assertTrue(WikiDbViews.canMove(db, board))
        assertEquals(DbQueryOptions(true, false, "Asia/Tokyo"), api.queryOptions.first())
        session.moveRow("r1", "todo", "done")
        assertEquals("""{"st":"o4"}""", api.moves.single().second.toString())
    }

    @Test
    fun theOperatorsOfTheNewTypes() {
        val number = listOf("equals", "not_equals", "gt", "gte", "lt", "lte", "is_empty", "is_not_empty")
        assertEquals(number, WikiDbQuery.ops(EQ))
        assertEquals(number, WikiDbQuery.ops(TOTAL))
        assertEquals(number, WikiDbQuery.ops(SHARE))
        assertEquals(number, WikiDbQuery.ops(SPAN))
        assertEquals(WikiDbQuery.ops("date"), WikiDbQuery.ops(LATEST))
        assertEquals(WikiDbQuery.ops("text"), WikiDbQuery.ops(TITLES))
        assertEquals(listOf("is_empty", "is_not_empty"), WikiDbQuery.ops(FILES))
        assertEquals(listOf("equals", "not_equals", "is_empty", "is_not_empty", "group_is", "group_is_not"), WikiDbQuery.ops(STAGE))
        assertEquals(listOf("equals", "not_equals", "is_empty", "is_not_empty"), WikiDbQuery.ops(PLAIN))
        val props = listOf(TITLE_PROP, STAGE, EQ, FILES, TOTAL, LATEST, TITLES)
        assertEquals(props.map { it.id }, WikiDbQuery.filterable(props).map { it.id })
        // Files are not sorted (the server's 400).
        assertEquals(listOf("title", "st", "eq", "sum", "late", "titles"), WikiDbQuery.sortable(props).map { it.id })
    }

    @Test
    fun newConditionsAndTheGroupOperatorsValues() {
        assertEquals(DbCond("eq", "equals", null), WikiDbQuery.newCondition(EQ))
        assertEquals(DbCond("late", "equals", WikiDbQuery.relative("today")), WikiDbQuery.newCondition(LATEST))
        assertEquals(DbCond("fl", "is_empty", null), WikiDbQuery.newCondition(FILES))
        val start = WikiDbQuery.newCondition(STAGE)
        assertEquals(DbCond("st", "equals", JsonPrimitive("o1")), start)
        // To 「グループが」: a group; between the two group operators the group stays; back: the first option.
        val group = WikiDbQuery.withOp(start, STAGE, "group_is")
        assertEquals(JsonPrimitive("todo"), group.value)
        assertEquals(JsonPrimitive("done"), WikiDbQuery.withOp(DbCond("st", "group_is", JsonPrimitive("done")), STAGE, "group_is_not").value)
        assertEquals(JsonPrimitive("o1"), WikiDbQuery.withOp(group, STAGE, "not_equals").value)
        assertNull(WikiDbQuery.withOp(group, STAGE, "is_empty").value)
        assertEquals(JsonPrimitive("todo"), WikiDbQuery.withOp(DbCond("st", "is_empty"), STAGE, "group_is").value)
        // A date rollup moves to 「期間」 like a date.
        val between = WikiDbQuery.withOp(WikiDbQuery.newCondition(LATEST), LATEST, "between")
        assertEquals(buildJsonObject { put("start", WikiDbQuery.relative("today")); put("end", WikiDbQuery.relative("today")) }, between.value)
    }

    @Test
    fun theFilterIsSentInM221sShape() {
        val draft = DbDraft(
            conditions = listOf(
                DbCond("st", "group_is_not", JsonPrimitive("done")), DbCond("eq", "gte", JsonPrimitive(10)), DbCond("fl", "is_not_empty"),
            ),
            groups = listOf(DbCondGroup("or", listOf(DbCond("sum", "gt", JsonPrimitive(1000)), DbCond("titles", "contains", JsonPrimitive(""))))),
        )
        assertEquals(
            """{"combinator":"and","conditions":[{"prop_id":"st","op":"group_is_not","value":"done"},{"prop_id":"eq","op":"gte","value":10},""" +
                """{"prop_id":"fl","op":"is_not_empty"}],"groups":[{"combinator":"or","conditions":[{"prop_id":"sum","op":"gt","value":1000}]}]}""",
            WikiDbQuery.filterJson(draft).toString(),
        )
        // A saved view's 「グループが」 reads back as it was.
        val view = Codec.snake.decodeFromString(
            DbView.serializer(), """{"id":"v","filter":{"combinator":"and","conditions":[{"prop_id":"st","op":"group_is","value":"doing"}]}}""",
        )
        assertEquals(DbCond("st", "group_is", JsonPrimitive("doing")), DbDraft.of(view).conditions.single())
    }

    @Test
    fun aRollupsCalculationTakesItsFormat() {
        val days = { n: Int -> "$n 日" }
        assertEquals("￥3,600", WikiDbQuery.aggregateText(TOTAL, DbAggregate("sum", JsonPrimitive(3600)), Locale.JAPAN, ZONE, "y/MM/dd", days).replace('¥', '￥'))
        assertEquals("50%", WikiDbQuery.aggregateText(SHARE, DbAggregate("average", JsonPrimitive(0.5)), Locale.JAPAN, ZONE, "y/MM/dd", days))
        assertEquals("12", WikiDbQuery.aggregateText(EQ, DbAggregate("count_all", JsonPrimitive(12)), Locale.JAPAN, ZONE, "y/MM/dd", days))
    }

    @Test
    fun theRowObjectKeepsItsComputedValuesWhenACellChanges() {
        val r = row("r1", computed = mapOf("sum" to rolled(JsonPrimitive(5))))
        val next = WikiDb.applyLocal(r, "x", JsonPrimitive("a"), "text")
        assertEquals(r.computed, next.computed)
        assertEquals(JsonObject(mapOf("value" to JsonPrimitive(5), "partial" to JsonPrimitive(false))), next.computed["sum"])
    }
}
