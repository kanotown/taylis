package jp.chikuwachat.android

import jp.chikuwachat.android.api.Codec
import jp.chikuwachat.android.api.DatabaseOut
import jp.chikuwachat.android.api.DbAggregate
import jp.chikuwachat.android.api.DbFilterCondition
import jp.chikuwachat.android.api.DbFilterGroup
import jp.chikuwachat.android.api.DbFilterSubGroup
import jp.chikuwachat.android.api.DbOption
import jp.chikuwachat.android.api.DbProperty
import jp.chikuwachat.android.api.DbRowQueryOut
import jp.chikuwachat.android.api.DbSortKey
import jp.chikuwachat.android.api.DbView
import jp.chikuwachat.android.sync.DatabaseSession
import jp.chikuwachat.android.sync.DbCond
import jp.chikuwachat.android.sync.DbCondGroup
import jp.chikuwachat.android.sync.DbDraft
import jp.chikuwachat.android.sync.DbQueryOptions
import jp.chikuwachat.android.sync.WikiDbOptions
import jp.chikuwachat.android.sync.WikiDbQuery
import jp.chikuwachat.android.sync.WikiDbViews
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.LocalDate
import java.time.ZoneId
import java.util.Locale

private val TOKYO = ZoneId.of("Asia/Tokyo")
private val Q_TITLE = DbProperty("title", "", "title")
private val Q_STAGE = DbProperty("stage", "段階", "select", options = listOf(DbOption("o1", "未着手"), DbOption("o2", "進行中")))
private val Q_TAGS = DbProperty("tags", "タグ", "multi_select", options = listOf(DbOption("t1", "ML")))
private val Q_SCORE = DbProperty("score", "得点", "number")
private val Q_PRICE = DbProperty("price", "価格", "number", numberFormat = "yen")
private val Q_DUE = DbProperty("due", "締切", "date")
private val Q_MADE = DbProperty("made", "作成日時", "created_time")
private val Q_WHO = DbProperty("who", "担当", "person")
private val Q_DONE = DbProperty("done", "完了", "checkbox")
private val Q_PAPERS = DbProperty("papers", "論文", "relation")

/**
 * M225 (docs/WIKI.md §34.3-7, §34.9): a database's filter, sort and search on the phone — the draft from the view, new
 * conditions and operators, what is ready to send, the M221 JSON (flat conditions, one level of groups, relative
 * dates), what a query sends (nothing more than `view_id` while the view is unchanged), 「ビューを保存」's body (every
 * other key of the view kept), the calculations' words, and the session (re-asking, the search's pause, another view).
 */
class WikiDbQueryTest {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Unconfined)
    private var ids = 0
    private fun options() = WikiDbOptions(newId = { "op${++ids}" }, retryWait = {}, zone = { TOKYO }, today = { LocalDate.of(2026, 12, 4) }, now = { 7_000L })

    private val saved = DbView(
        "v1",
        filter = DbFilterGroup(
            "and",
            listOf(DbFilterCondition("score", "gte", JsonPrimitive(3))),
            listOf(DbFilterSubGroup("or", listOf(DbFilterCondition("due", "equals", WikiDbQuery.relative("this_month"))))),
        ),
        sort = listOf(DbSortKey("score", "desc")),
    )

    @Test
    fun theDraftStartsFromTheView() {
        val draft = DbDraft.of(saved)
        assertEquals("and", draft.combinator)
        assertEquals(DbCond("score", "gte", JsonPrimitive(3)), draft.conditions.single())
        assertEquals(DbCondGroup("or", listOf(DbCond("due", "equals", WikiDbQuery.relative("this_month")))), draft.groups.single())
        assertEquals(listOf(DbSortKey("score", "desc")), draft.sort)
        assertEquals(DbDraft(), DbDraft.of(null))
        // A saved view of M221 decodes its groups (before M225 Android skipped them).
        val view = Codec.snake.decodeFromString(
            DbView.serializer(),
            """{"id":"v1","filter":{"combinator":"and","conditions":[],"groups":[{"combinator":"or","conditions":[
               {"prop_id":"due","op":"on_or_after","value":{"relative":"past_days","n":7}}]}]},"calcs":{"score":"sum"}}""",
        )
        assertEquals(7, WikiDbQuery.relativeDays(DbDraft.of(view).groups.single().conditions.single().value))
        assertEquals(mapOf("score" to "sum"), view.calcs)
    }

    @Test
    fun newConditionsAndOperatorsTakeTheRightValue() {
        assertEquals(DbCond("due", "equals", WikiDbQuery.relative("today")), WikiDbQuery.newCondition(Q_DUE))
        assertEquals(DbCond("made", "equals", WikiDbQuery.relative("today")), WikiDbQuery.newCondition(Q_MADE))
        assertEquals(DbCond("done", "equals", JsonPrimitive(true)), WikiDbQuery.newCondition(Q_DONE))
        assertEquals(DbCond("stage", "equals", JsonPrimitive("o1")), WikiDbQuery.newCondition(Q_STAGE))
        assertEquals(DbCond("who", "contains", JsonPrimitive("me")), WikiDbQuery.newCondition(Q_WHO))
        assertEquals(DbCond("title", "contains", null), WikiDbQuery.newCondition(Q_TITLE))
        assertEquals(listOf("equals", "not_equals", "gt", "gte", "lt", "lte", "is_empty", "is_not_empty"), WikiDbQuery.ops("number"))
        assertEquals(listOf("contains", "not_contains", "is_empty", "is_not_empty"), WikiDbQuery.ops("created_by"))
        assertEquals(listOf("equals"), WikiDbQuery.ops("checkbox"))

        // A period runs from the value to the same value; back from a period takes its start; an empty test has none.
        val week = DbCond("due", "on_or_after", WikiDbQuery.relative("this_week"))
        val between = WikiDbQuery.withOp(week, Q_DUE, "between")
        assertEquals(buildJsonObject { put("start", WikiDbQuery.relative("this_week")); put("end", WikiDbQuery.relative("this_week")) }, between.value)
        assertEquals(DbCond("due", "before", WikiDbQuery.relative("this_week")), WikiDbQuery.withOp(between, Q_DUE, "before"))
        val empty = WikiDbQuery.withOp(week, Q_DUE, "is_empty")
        assertNull(empty.value)
        assertEquals(WikiDbQuery.relative("today"), WikiDbQuery.withOp(empty, Q_DUE, "equals").value)
        assertEquals(DbCond("title", "starts_with", JsonPrimitive("論")), WikiDbQuery.withOp(DbCond("title", "contains", JsonPrimitive("論")), Q_TITLE, "starts_with"))
    }

    @Test
    fun onlyConditionsWithTheirValueAreReady() {
        assertFalse(WikiDbQuery.ready(DbCond("title", "contains", null)))
        assertFalse(WikiDbQuery.ready(DbCond("title", "contains", JsonPrimitive(""))))
        assertTrue(WikiDbQuery.ready(DbCond("title", "is_empty")))
        assertTrue(WikiDbQuery.ready(DbCond("score", "gt", JsonPrimitive(0))))
        assertTrue(WikiDbQuery.ready(DbCond("due", "equals", JsonPrimitive("2026-12-04"))))
        assertTrue(WikiDbQuery.ready(DbCond("due", "equals", WikiDbQuery.relative("next_days", 30))))
        assertFalse(WikiDbQuery.ready(DbCond("due", "equals", buildJsonObject { put("relative", "past_days") })))
        assertFalse(WikiDbQuery.ready(DbCond("due", "equals", buildJsonObject { put("relative", "past_days"); put("n", 400) })))
        assertFalse(WikiDbQuery.ready(DbCond("due", "equals", buildJsonObject { put("relative", "someday") })))
        assertFalse(WikiDbQuery.ready(DbCond("due", "between", buildJsonObject { put("start", "2026-12-01") })))
        assertTrue(WikiDbQuery.ready(DbCond("due", "between", buildJsonObject { put("start", "2026-12-01"); put("end", WikiDbQuery.relative("today")) })))
        // A saved relation condition on a row I cannot read goes back as it came.
        assertTrue(WikiDbQuery.ready(DbCond("papers", "contains", JsonPrimitive("restricted:0"))))
    }

    @Test
    fun theFilterIsM221sShape() {
        val draft = DbDraft(
            combinator = "and",
            conditions = listOf(DbCond("score", "gte", JsonPrimitive(3)), DbCond("title", "contains", JsonPrimitive(""))),
            groups = listOf(
                DbCondGroup("or", listOf(DbCond("due", "equals", WikiDbQuery.relative("this_month")), DbCond("due", "on_or_after", WikiDbQuery.relative("past_days", 7)))),
                DbCondGroup("or", listOf(DbCond("note", "contains", null))), // nothing ready: left out
            ),
        )
        assertEquals(
            """{"combinator":"and","conditions":[{"prop_id":"score","op":"gte","value":3}],"groups":[{"combinator":"or","conditions":[""" +
                """{"prop_id":"due","op":"equals","value":{"relative":"this_month"}},{"prop_id":"due","op":"on_or_after","value":{"relative":"past_days","n":7}}]}]}""",
            WikiDbQuery.filterJson(draft).toString(),
        )
        // Without groups the key is left out (as before M221); an empty test has no value; nothing ready: no filter.
        assertEquals(
            """{"combinator":"or","conditions":[{"prop_id":"title","op":"is_empty"}]}""",
            WikiDbQuery.filterJson(DbDraft("or", listOf(DbCond("title", "is_empty")))).toString(),
        )
        assertNull(WikiDbQuery.filterJson(DbDraft(conditions = listOf(DbCond("title", "contains", null)))))
        assertEquals("""[{"prop_id":"score","direction":"desc"},{"prop_id":"title","direction":"asc"}]""", WikiDbQuery.sortJson(listOf(DbSortKey("score", "desc"), DbSortKey("title"))).toString())
    }

    @Test
    fun twentyConditionsInAllAndTenGroups() {
        val nineteen = DbDraft(conditions = List(9) { DbCond("score", "gt", JsonPrimitive(it)) }, groups = listOf(DbCondGroup("or", List(10) { DbCond("score", "lt", JsonPrimitive(it)) })))
        assertEquals(19, WikiDbQuery.size(nineteen))
        assertTrue(WikiDbQuery.canAddCondition(nineteen))
        val twenty = nineteen.copy(conditions = nineteen.conditions + DbCond("title", "is_empty"))
        assertFalse(WikiDbQuery.canAddCondition(twenty))
        assertFalse(WikiDbQuery.canAddGroup(twenty))
        val tenGroups = DbDraft(groups = List(10) { DbCondGroup("or", listOf(DbCond("title", "is_empty"))) })
        assertTrue(WikiDbQuery.canAddCondition(tenGroups))
        assertFalse(WikiDbQuery.canAddGroup(tenGroups))
    }

    @Test
    fun aQuerySendsTheDraftOnlyWhenItDiffers() {
        val base = DbQueryOptions(grouped = true, tz = "Asia/Tokyo")
        // The view as saved: nothing but the view (and no search).
        assertEquals(base, WikiDbQuery.withDraft(base, DbDraft.of(saved), saved, ""))
        assertEquals(base, WikiDbQuery.withDraft(base, null, saved, "  "))
        assertFalse(WikiDbQuery.differs(DbDraft.of(saved), saved))
        // A condition being written (no value yet) changes nothing sent.
        val writing = DbDraft.of(saved).let { it.copy(conditions = it.conditions + DbCond("title", "contains", null)) }
        assertFalse(WikiDbQuery.differs(writing, saved))
        // Every condition taken away: "no filter" (an absent filter would be the view's own); the sort as it was.
        val cleared = DbDraft.of(saved).copy(conditions = emptyList(), groups = emptyList())
        val sent = WikiDbQuery.withDraft(base, cleared, saved, "")
        assertEquals("""{"combinator":"and","conditions":[]}""", sent.filter.toString())
        assertNull(sent.sort)
        assertTrue(WikiDbQuery.differs(cleared, saved))
        // Another sort: only the sort; the search trimmed and at most 200 characters.
        val sorted = DbDraft.of(saved).copy(sort = listOf(DbSortKey("title")))
        val withSort = WikiDbQuery.withDraft(base, sorted, saved, "  bert 再現 ")
        assertNull(withSort.filter)
        assertEquals("""[{"prop_id":"title","direction":"asc"}]""", withSort.sort.toString())
        assertEquals("bert 再現", withSort.q)
        assertEquals(200, WikiDbQuery.withDraft(base, null, saved, "あ".repeat(300)).q!!.length)
        // And the body POST …/query sends.
        val body = WikiDbViews.queryBody("v1", null, null, 100, withSort)
        assertEquals("""[{"prop_id":"title","direction":"asc"}]""", body["sort"].toString())
        assertEquals(JsonPrimitive("bert 再現"), body["q"])
        assertFalse(body.containsKey("filter"))
    }

    @Test
    fun savingAViewKeepsEveryOtherKey() {
        val serverView = Codec.plain.parseToJsonElement(
            """{"id":"v1","name":"進行中","type":"table","columns":[{"prop_id":"score","width":120,"hidden":false}],"sort":[],
               "filter":null,"date_prop_id":null,"group_by":null,"cover":"page_cover","card_size":"large","calcs":{"score":"sum"},
               "host_page_id":null}""",
        ).jsonObject
        val draft = DbDraft(conditions = listOf(DbCond("score", "gte", JsonPrimitive(3))), sort = listOf(DbSortKey("score", "desc")))
        val body = WikiDbQuery.viewForSave(serverView, draft)
        assertFalse(body.containsKey("id"))
        assertEquals(serverView["calcs"], body["calcs"])
        assertEquals(serverView["columns"], body["columns"])
        assertEquals(JsonPrimitive("page_cover"), body["cover"])
        assertEquals(serverView["host_page_id"], body["host_page_id"])
        assertEquals("""{"combinator":"and","conditions":[{"prop_id":"score","op":"gte","value":3}]}""", body["filter"].toString())
        assertEquals("""[{"prop_id":"score","direction":"desc"}]""", body["sort"].toString())
        // No condition: the view's filter goes (null).
        assertEquals(JsonNull, WikiDbQuery.viewForSave(serverView, DbDraft())["filter"])
    }

    @Test
    fun calculationsReadAsTheDesktopWritesThem() {
        val days = { n: Int -> "$n 日" }
        fun text(prop: DbProperty, fn: String, value: kotlinx.serialization.json.JsonElement?) =
            WikiDbQuery.aggregateText(prop, DbAggregate(fn, value), Locale.JAPAN, TOKYO, "y/MM/dd", days)
        assertEquals("112.8", text(Q_SCORE, "sum", JsonPrimitive(112.8)))
        assertEquals("￥1,200", text(Q_PRICE, "sum", JsonPrimitive(1200)).replace('¥', '￥'))
        assertEquals("33.3%", text(Q_SCORE, "percent_empty", JsonPrimitive(1.0 / 3)))
        assertEquals("17", text(Q_SCORE, "count_all", JsonPrimitive(17)))
        assertEquals("2026/12/04", text(Q_DUE, "latest", JsonPrimitive("2026-12-04")))
        assertEquals("2026/12/04 9:00", text(Q_MADE, "earliest", JsonPrimitive("2026-12-04T00:00:00+00:00")))
        assertEquals("30 日", text(Q_DUE, "date_range", JsonPrimitive(30)))
        assertEquals("—", text(Q_SCORE, "average", JsonNull))
        assertEquals("—", text(Q_SCORE, "average", null))
        // Shown in the schema's order, only for properties still there.
        val shown = WikiDbQuery.shownAggregates(listOf(Q_TITLE, Q_SCORE, Q_DUE), mapOf("due" to DbAggregate("latest"), "score" to DbAggregate("sum"), "gone" to DbAggregate("sum")))
        assertEquals(listOf("score", "due"), shown.map { it.first.id })
        assertTrue(WikiDbQuery.shownAggregates(listOf(Q_SCORE), null).isEmpty())
    }

    // --- the session ------------------------------------------------------------------------------------------------

    private fun database(views: List<DbView> = listOf(saved, DbView("v2", type = "calendar", datePropId = "due"))) = DatabaseOut(
        pageId = "db1", schemaVersion = 1,
        properties = listOf(Q_TITLE, Q_STAGE, Q_TAGS, Q_SCORE, Q_DUE, Q_WHO, Q_DONE, Q_PAPERS),
        views = views, myLevel = "edit",
    )

    @Test
    fun theSessionAsksAgainWithTheDraftAndTheSearch() = runBlocking {
        val api = FakeWikiDbApi().apply { db = database(); answer = { DbRowQueryOut(aggregates = mapOf("score" to DbAggregate("sum", JsonPrimitive(9)))) } }
        val session = DatabaseSession("db1", api, null, scope, options())
        session.refresh()
        assertNull(api.queryOptions.last().filter)
        assertEquals(JsonPrimitive(9), session.aggregates!!["score"]!!.value)
        assertFalse(session.changed)

        // A condition added: the rows are asked again with the whole filter (groups and relative dates as they are).
        session.setDraft(session.shownDraft.copy(conditions = session.shownDraft.conditions + DbCond("done", "equals", JsonPrimitive(true))))
        assertTrue(session.changed)
        val filter = api.queryOptions.last().filter!!
        assertEquals(2, (filter["conditions"] as kotlinx.serialization.json.JsonArray).size)
        assertEquals(1, (filter["groups"] as kotlinx.serialization.json.JsonArray).size)

        // The search: after the pause, with the draft still there; a blank one asks without `q`.
        session.setSearch("論文", delayMs = 0)
        assertEquals("論文", api.queryOptions.last().q)
        assertTrue(api.queryOptions.last().filter != null)
        session.setSearch("", delayMs = 0)
        assertNull(api.queryOptions.last().q)

        // 「元に戻す」: the view as saved again.
        session.resetDraft()
        assertFalse(session.changed)
        assertNull(api.queryOptions.last().filter)

        // Another view drops a draft and the search; a calendar asks with the zone (relative dates are this device's).
        session.setDraft(DbDraft())
        session.setSearch("x", delayMs = 0)
        session.selectView("v2")
        assertNull(session.draft)
        assertEquals("", session.search)
        val last = api.queryOptions.last()
        assertEquals("Asia/Tokyo", last.tz)
        assertNull(last.filter)
        assertNull(last.q)
    }

    @Test
    fun savingTheViewWritesTheDraftAndDropsIt() = runBlocking {
        val api = FakeWikiDbApi().apply { db = database() }
        val session = DatabaseSession("db1", api, null, scope, options())
        session.refresh()
        val draft = DbDraft(sort = listOf(DbSortKey("title")))
        session.setDraft(draft)
        var sent: Pair<String, DbDraft>? = null
        val after = database(listOf(saved.copy(filter = null, sort = listOf(DbSortKey("title")))))
        api.db = after
        session.saveView { viewId, d ->
            sent = viewId to d
            after
        }
        assertEquals("v1" to draft, sent)
        assertNull(session.draft)
        assertFalse(session.changed)
        assertEquals(listOf(DbSortKey("title")), session.view!!.sort)
        // No draft: nothing to save.
        var asked = false
        session.saveView { _, _ -> asked = true; after }
        assertFalse(asked)
    }

    @Test
    fun aSavedViewWithGroupsStillOpensAsBefore() {
        // What a server of M221 sends for a view decodes whole (the groups are no longer skipped) — and an older one too.
        val out = Codec.snake.decodeFromString(
            DatabaseOut.serializer(),
            """{"page_id":"db1","schema_version":1,"properties":[],"views":[{"id":"v1","filter":{"combinator":"and","conditions":[
               {"prop_id":"score","op":"gte","value":3}]}}],"my_level":"view"}""",
        )
        assertTrue(out.views.single().filter!!.groups.isEmpty())
        assertEquals(emptyMap<String, String>(), out.views.single().calcs)
        val json: JsonObject = WikiDbQuery.filterJson(DbDraft.of(out.views.single()))!!
        assertFalse(json.containsKey("groups"))
    }
}
