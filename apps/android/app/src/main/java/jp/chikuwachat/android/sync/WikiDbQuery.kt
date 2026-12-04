package jp.chikuwachat.android.sync

import jp.chikuwachat.android.api.DbAggregate
import jp.chikuwachat.android.api.DbFilterCondition
import jp.chikuwachat.android.api.DbProperty
import jp.chikuwachat.android.api.DbSortKey
import jp.chikuwachat.android.api.DbView
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.put
import java.text.NumberFormat
import java.time.ZoneId
import java.util.Currency
import java.util.Locale

/*
 * M225 (docs/WIKI.md §34.3-7, §34.9): a database's filter, sort and search on the phone, on the spot — the pure rules
 * (WikiDbQueryTest). The shape is M221's (`filter`: flat conditions plus one level of `groups`, relative dates;
 * `sort`; `q`), the server computes everything (§34.2) and the phone only builds the request:
 *
 * - A view starts from what it saved ([DbDraft.of]); a change is a draft of this device, sent with each query
 *   (`filter` / `sort` only when it differs from the view, so an unchanged view asks with `view_id` alone) and never
 *   saved by itself. 「ビューを保存」 (an editor of a database that is not locked, §22.2 / §33.4) writes the draft's filter
 *   and sort into the view as the server has it (every other setting kept as it is: [viewForSave]); 「元に戻す」 drops it.
 * - 🔍 is `q` (200 characters, never saved); another view drops the draft and the search (as the desktop's tabs).
 * - A condition whose value is not filled in yet is not sent (the server would refuse it); a group with none either.
 * - The answer's `aggregates` (the view's saved calculations) show under a table's count, read only ([aggregateText]).
 */

/** A condition being edited (`value` as the server takes it: text, a number, an id, true / false, a day or a relative date). */
data class DbCond(val propId: String, val op: String, val value: JsonElement? = null)

/** A group of conditions (one level deep); a new one matches any of its conditions. */
data class DbCondGroup(val combinator: String = "or", val conditions: List<DbCond> = emptyList())

/** The filter and sort on screen: the view's own until something is changed here. */
data class DbDraft(
    val combinator: String = "and",
    val conditions: List<DbCond> = emptyList(),
    val groups: List<DbCondGroup> = emptyList(),
    val sort: List<DbSortKey> = emptyList(),
) {
    companion object {
        /** The view's saved filter and sort. */
        fun of(view: DbView?): DbDraft {
            val filter = view?.filter
            return DbDraft(
                combinator = filter?.combinator ?: "and",
                conditions = filter?.conditions.orEmpty().map(::cond),
                groups = filter?.groups.orEmpty().map { g -> DbCondGroup(g.combinator, g.conditions.map(::cond)) },
                sort = view?.sort.orEmpty(),
            )
        }

        private fun cond(c: DbFilterCondition) = DbCond(c.propId, c.op, c.value?.takeIf { it !is JsonNull })
    }
}

object WikiDbQuery {
    /** At most 20 conditions in a filter, its groups' included; 10 groups; 5 sorts; `q` 200 characters. */
    const val MAX_CONDITIONS = 20
    const val MAX_GROUPS = 10
    const val MAX_SORTS = 5
    const val MAX_Q = 200

    /** The relative dates a date condition takes (the server's names), in the menu's order. */
    val RELATIVE = listOf(
        "today", "tomorrow", "yesterday", "this_week", "last_week", "next_week", "this_month", "last_month", "next_month",
        "this_year", "last_year", "next_year", "past_days", "next_days",
    )

    fun takesDays(kind: String): Boolean = kind == "past_days" || kind == "next_days"

    private val TEXT_OPS = listOf("contains", "not_contains", "equals", "not_equals", "starts_with", "is_empty", "is_not_empty")
    private val OPS: Map<String, List<String>> = mapOf(
        "text" to TEXT_OPS,
        "number" to listOf("equals", "not_equals", "gt", "gte", "lt", "lte", "is_empty", "is_not_empty"),
        "select" to listOf("equals", "not_equals", "is_empty", "is_not_empty"),
        "multi_select" to listOf("contains", "not_contains", "is_empty", "is_not_empty"),
        "date" to listOf("equals", "before", "after", "on_or_before", "on_or_after", "between", "is_empty", "is_not_empty"),
        "person" to listOf("contains", "not_contains", "is_empty", "is_not_empty"),
        "checkbox" to listOf("equals"),
        "relation" to listOf("contains", "not_contains", "is_empty", "is_not_empty"),
        // M229.
        "files" to listOf("is_empty", "is_not_empty"),
    )

    /** The family of operators a type has (the server's `_family`). */
    fun family(type: String): String = when (type) {
        "title", "text", "url" -> "text"
        "date", "created_time", "updated_time" -> "date"
        "person", "created_by", "updated_by" -> "person"
        // M229: a unique ID filters as a number.
        "unique_id" -> "number"
        else -> type
    }

    /** M229 (WIKI.md §34.16.1): a property's family — a rollup's by what it reads as (a date, its texts, else a number). */
    fun family(prop: DbProperty): String =
        if (prop.type != "rollup") family(prop.type)
        else when (prop.rollup?.result ?: "number") {
            "date" -> "date"
            "list" -> "text"
            else -> "number"
        }

    fun ops(type: String): List<String> = OPS[family(type)].orEmpty()

    /** The operators of a property (M229: a rollup's by what it reads as, a status's also 「グループが」「グループが次以外」). */
    fun ops(prop: DbProperty): List<String> {
        val base = OPS[family(prop)].orEmpty()
        return if (WikiDbTypes.isStatus(prop)) base + listOf("group_is", "group_is_not") else base
    }

    /** The properties a filter can take (those the server knows operators for), in the schema's order. */
    fun filterable(props: List<DbProperty>): List<DbProperty> = props.filter { ops(it).isNotEmpty() }

    /**
     * The properties a sort can take: everything but a relation, a multi-select (the desktop's list) and files (M229: the
     * server refuses them).
     */
    fun sortable(props: List<DbProperty>): List<DbProperty> =
        props.filter { it.type != "relation" && it.type != "multi_select" && it.type != "files" }

    fun needsValue(op: String): Boolean = op != "is_empty" && op != "is_not_empty"

    fun relative(kind: String, n: Int? = null): JsonObject = buildJsonObject {
        put("relative", kind)
        if (takesDays(kind)) put("n", n ?: 7)
    }

    fun isRelative(value: JsonElement?): Boolean = (value as? JsonObject)?.get("relative") is JsonPrimitive

    fun relativeKind(value: JsonElement?): String? = ((value as? JsonObject)?.get("relative") as? JsonPrimitive)?.takeIf { it.isString }?.content

    fun relativeDays(value: JsonElement?): Int? = ((value as? JsonObject)?.get("n") as? JsonPrimitive)?.intOrNull

    /** A new condition on a property: its first operator with a first value (a date is 「今日」, a person 「自分」). */
    fun newCondition(prop: DbProperty): DbCond {
        val op = ops(prop).first()
        if (!needsValue(op)) return DbCond(prop.id, op, null)
        val value: JsonElement? = when (family(prop)) {
            "checkbox" -> JsonPrimitive(true)
            "date" -> relative("today")
            "select", "multi_select" -> prop.options.firstOrNull()?.id?.let(::JsonPrimitive)
            "person" -> JsonPrimitive("me")
            else -> null
        }
        return DbCond(prop.id, op, value)
    }

    /** The condition with another operator: the value's kind follows (a period is today … today, an empty test has none). */
    fun withOp(cond: DbCond, prop: DbProperty?, op: String): DbCond {
        if (!needsValue(op)) return cond.copy(op = op, value = null)
        // M229: to or from a status's 「グループが」 the value changes kind (a group, or an option).
        if (op in WikiDbTypes.GROUP_OPS) return cond.copy(op = op, value = cond.value?.takeIf { cond.op in WikiDbTypes.GROUP_OPS } ?: JsonPrimitive("todo"))
        if (cond.op in WikiDbTypes.GROUP_OPS && prop != null) return cond.copy(op = op, value = newCondition(prop).value)
        val date = prop != null && family(prop) == "date"
        if (date && op == "between") {
            val now = cond.value?.takeIf { cond.op != "between" && dateReady(it) } ?: relative("today")
            return cond.copy(op = op, value = buildJsonObject { put("start", now); put("end", now) })
        }
        if (date && cond.op == "between") {
            val start = (cond.value as? JsonObject)?.get("start")?.takeIf { dateReady(it) } ?: relative("today")
            return cond.copy(op = op, value = start)
        }
        if (!needsValue(cond.op) && prop != null) return cond.copy(op = op, value = newCondition(prop).value)
        return cond.copy(op = op)
    }

    /** A date value filled in: a day "YYYY-MM-DD", or a relative date (with its number of days, 1–365). */
    fun dateReady(value: JsonElement?): Boolean {
        if (isRelative(value)) {
            val kind = relativeKind(value) ?: return false
            if (kind !in RELATIVE) return false
            if (!takesDays(kind)) return true
            val n = relativeDays(value) ?: return false
            return n in 1..365
        }
        val day = (value as? JsonPrimitive)?.takeIf { it.isString }?.content ?: return false
        return day.isNotEmpty()
    }

    /** Whether a condition can be sent: an empty test always; otherwise its value is filled in (the server refuses the rest). */
    fun ready(cond: DbCond): Boolean {
        if (!needsValue(cond.op)) return true
        val value = cond.value ?: return false
        if (value is JsonNull) return false
        if (value is JsonPrimitive && value.isString && value.content.isEmpty()) return false
        if (isRelative(value)) return dateReady(value)
        if (cond.op == "between") {
            val range = value as? JsonObject ?: return false
            return dateReady(range["start"]) && dateReady(range["end"])
        }
        return true
    }

    /** How many conditions the filter has, its groups' included (the bar's count; 20 at most). */
    fun size(draft: DbDraft): Int = draft.conditions.size + draft.groups.sumOf { it.conditions.size }

    fun canAddCondition(draft: DbDraft): Boolean = size(draft) < MAX_CONDITIONS

    fun canAddGroup(draft: DbDraft): Boolean = size(draft) < MAX_CONDITIONS && draft.groups.size < MAX_GROUPS

    private fun condJson(c: DbCond): JsonObject = buildJsonObject {
        put("prop_id", c.propId)
        put("op", c.op)
        if (needsValue(c.op)) put("value", c.value ?: JsonNull)
    }

    /**
     * The filter as POST …/query (and a view) takes it: only the conditions that are ready, and the groups with one at
     * least (`groups` left out when there are none, as before M221). null: nothing to filter by.
     */
    fun filterJson(draft: DbDraft): JsonObject? {
        val conditions = draft.conditions.filter(::ready)
        val groups = draft.groups.map { g -> g.copy(conditions = g.conditions.filter(::ready)) }.filter { it.conditions.isNotEmpty() }
        if (conditions.isEmpty() && groups.isEmpty()) return null
        return buildJsonObject {
            put("combinator", draft.combinator)
            put("conditions", JsonArray(conditions.map(::condJson)))
            if (groups.isNotEmpty()) {
                put("groups", JsonArray(groups.map { g -> buildJsonObject { put("combinator", g.combinator); put("conditions", JsonArray(g.conditions.map(::condJson))) } }))
            }
        }
    }

    fun sortJson(sort: List<DbSortKey>): JsonArray = buildJsonArray {
        sort.take(MAX_SORTS).forEach { key -> add(buildJsonObject { put("prop_id", key.propId); put("direction", key.direction) }) }
    }

    /** Whether the filter (as it would be sent) or the sort differs from what the view saved. */
    fun filterDiffers(draft: DbDraft, view: DbView?): Boolean = filterJson(draft) != filterJson(DbDraft.of(view))

    fun sortDiffers(draft: DbDraft, view: DbView?): Boolean = draft.sort != view?.sort.orEmpty()

    fun differs(draft: DbDraft?, view: DbView?): Boolean = draft != null && (filterDiffers(draft, view) || sortDiffers(draft, view))

    /** The search as sent: trimmed, at most 200 characters; null when empty. */
    fun searchText(q: String): String? = q.trim().take(MAX_Q).ifEmpty { null }

    /** "No filter" for a view that saved one (a `filter` left out would be the view's). */
    val NO_FILTER: JsonObject = buildJsonObject {
        put("combinator", "and")
        put("conditions", JsonArray(emptyList()))
    }

    /**
     * A query's options with the draft and the search: `filter` / `sort` only when they differ from the view's (an
     * unchanged view asks with `view_id` alone, as before M225), `q` when something is typed.
     */
    fun withDraft(base: DbQueryOptions, draft: DbDraft?, view: DbView?, q: String): DbQueryOptions {
        val filter = if (draft != null && filterDiffers(draft, view)) filterJson(draft) ?: NO_FILTER else null
        val sort = if (draft != null && sortDiffers(draft, view)) sortJson(draft.sort) else null
        return base.copy(filter = filter, sort = sort, q = searchText(q))
    }

    /**
     * PUT …/views/{id}'s body from the view as the server has it now (GET /wiki/databases/{id}'s `views` entry, read just
     * before): its id left out (the path names it), the draft's filter and sort in, every other key as it was — the
     * phone does not know them all (columns' widths, calculations, a gallery's settings …) and must not drop them.
     */
    fun viewForSave(saved: JsonObject, draft: DbDraft): JsonObject = JsonObject(
        saved.filterKeys { it != "id" } + mapOf("filter" to (filterJson(draft) ?: JsonNull), "sort" to sortJson(draft.sort)),
    )

    // --- calculations (M221: the answer's `aggregates`, the view's saved `calcs`) --------------------------------------

    /** The calculations to show under a table: the view's, in the schema's order, for properties still there. */
    fun shownAggregates(props: List<DbProperty>, aggregates: Map<String, DbAggregate>?): List<Pair<DbProperty, DbAggregate>> {
        val by = aggregates ?: return emptyList()
        return props.mapNotNull { prop -> by[prop.id]?.let { prop to it } }
    }

    private fun numberOf(value: JsonElement?): Double? = (value as? JsonPrimitive)?.takeIf { !it.isString }?.doubleOrNull

    /**
     * A calculation's value as shown (the desktop's `aggregateText`): a percentage, a number in the property's format, a
     * date, a number of days, or a count; 「—」 when there is nothing to compute.
     */
    fun aggregateText(prop: DbProperty, aggregate: DbAggregate, locale: Locale, zone: ZoneId, datePattern: String, days: (Int) -> String): String {
        val value = aggregate.value?.takeIf { it !is JsonNull } ?: return "—"
        return when (aggregate.fn) {
            "percent_empty", "percent_not_empty", "percent_checked" -> numberOf(value)?.let {
                NumberFormat.getPercentInstance(locale).apply { maximumFractionDigits = 1 }.format(it)
            } ?: "—"
            "sum", "average", "median", "min", "max", "range" -> numberOf(value)?.let {
                // M229: a rollup's numbers in its own format (a sum of yen, a percentage).
                val format = if (prop.type == "rollup") (if (prop.rollup?.result == "percent") "percent" else prop.rollup?.numberFormat) else prop.numberFormat
                calcNumber(it, aggregate.fn, format, locale)
            } ?: "—"
            "earliest", "latest" -> (value as? JsonPrimitive)?.takeIf { it.isString }?.content?.let { text ->
                WikiDb.formatDate(DbDateValue(text, null, text.length > 10), zone, locale, datePattern)
            } ?: "—"
            "date_range" -> numberOf(value)?.let { days(it.toInt()) } ?: "—"
            else -> numberOf(value)?.let { NumberFormat.getIntegerInstance(locale).format(it.toLong()) }
                ?: (value as? JsonPrimitive)?.booleanOrNull?.toString() ?: "—"
        }
    }

    private fun calcNumber(value: Double, fn: String, format: String?, locale: Locale): String {
        val fraction = fn == "average" || fn == "median"
        return when (format) {
            "percent" -> NumberFormat.getNumberInstance(locale).apply { maximumFractionDigits = 2 }.format(value * 100) + "%"
            "yen" -> NumberFormat.getCurrencyInstance(locale).apply {
                currency = Currency.getInstance("JPY")
                maximumFractionDigits = if (fraction) 2 else 0
            }.format(value)
            else -> NumberFormat.getNumberInstance(locale).apply {
                isGroupingUsed = false
                maximumFractionDigits = if (format == "integer") (if (fraction) 2 else 0) else 4
            }.format(value)
        }
    }
}
