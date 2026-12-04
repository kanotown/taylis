package jp.chikuwachat.android.sync

import android.util.Log
import jp.chikuwachat.android.api.DatabaseOut
import jp.chikuwachat.android.api.DbProperty
import jp.chikuwachat.android.api.DbRow
import jp.chikuwachat.android.api.DbRowDetail
import jp.chikuwachat.android.api.DbRowGroup
import jp.chikuwachat.android.api.DbRowQueryOut
import jp.chikuwachat.android.api.DbRowRef
import jp.chikuwachat.android.api.DbRowWithRefs
import jp.chikuwachat.android.api.DbView
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.put
import java.text.NumberFormat
import java.time.LocalDate
import java.time.LocalTime
import java.time.OffsetDateTime
import java.time.YearMonth
import java.time.ZoneId
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter
import java.util.Currency
import java.util.Locale
import java.util.UUID

/*
 * M124 (docs/WIKI.md §5.5, §5.7, §5.8, §18.2): wiki databases on the phone. The server sorts and filters (a saved view's
 * rules); the phone shows the result: a table view as a list of cards (the title and a few properties from the view's
 * visible columns), a calendar view as an agenda of a month (each day with the rows on it; a range on every day it
 * covers). A row opens as its page with the properties above the body, each cell saved on its own with
 * PATCH /wiki/rows/{id}/props {set, client_op_id} (a retry with the same id changes nothing again; the last writer
 * wins per cell). Nothing here edits a schema or a view (§5.5: phones only read them).
 */

/** The database endpoints (WIKI.md §18.2), apart from [WikiApi] (ApiClient has both). */
interface WikiDbApi {
    /**
     * The schema and the database's views; M225 (WIKI.md §34.12.4): with `view` (an embed's `#view=`), a page-only view
     * of that id comes last in `views` too (M222: it is never among the database's own views).
     */
    suspend fun wikiDatabase(databaseId: String, view: String? = null): DatabaseOut
    /** A view's rows (its sort and filter); `range`: a calendar's days; M148: `options` asks for groups and pictures. */
    suspend fun queryRows(
        databaseId: String, viewId: String?, range: DbRange?, cursor: String?, limit: Int, options: DbQueryOptions = DbQueryOptions(),
    ): DbRowQueryOut
    /** M146: `template` Default sends nothing (the database's default template, if any); `tz` for 「今日」. */
    suspend fun createRow(
        databaseId: String, title: String, props: JsonObject, clientSaveId: String,
        template: RowTemplateChoice = RowTemplateChoice.Default, tz: String? = null,
    ): DbRowWithRefs
    suspend fun wikiRow(rowId: String): DbRowDetail
    suspend fun setRowProps(rowId: String, set: JsonObject, clientOpId: String): DbRowWithRefs
    /** M148: a board card to another group (POST /wiki/rows/{id}/move {set, client_op_id}; edit). */
    suspend fun moveRow(rowId: String, set: JsonObject, clientOpId: String): DbRowWithRefs
    /** Rows a relation cell may link to: only rows of the related database I can read. */
    suspend fun relationCandidates(databaseId: String, propId: String, q: String): List<DbRowRef>
}

/**
 * The calendar's window: rows whose date on `propId` touches [start, end]. M231 (WIKI.md §34.3-12), a timeline's: the
 * rows end on `endPropId` (null: the start date's own end), and `undated` brings the rows without a start date too.
 * Both are sent only when set (a server before M231 refuses keys it does not know).
 */
data class DbRange(val propId: String, val start: LocalDate, val end: LocalDate, val endPropId: String? = null, val undated: Boolean = false)

/** M231: a row on the timeline's agenda with its whole span. */
data class TimelineItem(val rowId: String, val first: LocalDate, val last: LocalDate)

/** M231: a week (its Monday) or a month (its first day) of the timeline's agenda, with the rows that start in it. */
data class TimelinePart(val key: LocalDate, val items: List<TimelineItem>) {
    /** Every row of it ended before `today` (the agenda folds these away at first). */
    fun isPast(today: LocalDate): Boolean = items.all { it.last < today }
}

/** M231: the timeline's agenda — its parts, and the rows without a start date (「日付なし」). */
data class TimelineAgenda(val parts: List<TimelinePart>, val undated: List<String>)

/** A date cell: "YYYY-MM-DD", or with `time` ISO 8601 with its offset; `end` makes it a range. */
@Serializable
data class DbDateValue(val start: String, val end: String? = null, val time: Boolean = false)

/** What a cell needs to be read as text: people's names, linked rows' titles, the words for the hidden and untitled. */
data class DbCellContext(
    val names: (String) -> String,
    val refs: Map<String, DbRowRef>,
    val hidden: String,
    val untitled: String,
    val zone: ZoneId,
    val locale: Locale,
    /** A date as shown ("2026/10/07"), a date with time ("2026/10/07 9:30"). */
    val datePattern: String = "y/MM/dd",
    /** M146: a row template's 「今日」 ({"start": "@today"}) and 「自分」 ("@me") as shown. */
    val todayWord: String = WikiTemplates.TODAY,
    val meWord: String = WikiTemplates.ME,
    /** M229: a number of days (a rollup's date range): 「3 日」. */
    val days: (Int) -> String = { "$it 日" },
)

/** A card of the table: the row's icon and title, then the chosen properties that have a value (name, text). */
data class DbCard(val rowId: String, val icon: String?, val title: String, val lines: List<Pair<String, String>>)

/** One row on a day of the agenda; `first` / `last`: the whole span (a range shows on each day it covers). */
data class AgendaEntry(val rowId: String, val first: LocalDate, val last: LocalDate) {
    val multiDay: Boolean get() = first != last
}

data class AgendaDay(val day: LocalDate, val entries: List<AgendaEntry>)

object WikiDb {
    const val TITLE = "title"
    /** Types a person sets on a row (title too, through the page's title). M229: files too (on the row's page). */
    val EDITABLE = setOf("title", "text", "number", "select", "multi_select", "date", "person", "checkbox", "url", "relation", "files")
    /** Computed by the server from the row: shown, never edited. */
    val COMPUTED = setOf("created_time", "updated_time", "created_by", "updated_by")

    fun isDateish(type: String): Boolean = type == "date" || type == "created_time" || type == "updated_time"

    // --- levels (WIKI.md §4.1, §18.1: rows follow the database; adding and editing rows is edit) -------------------

    fun canEditRows(level: String?): Boolean = WikiLevels.canEdit(level)

    fun canEditCell(level: String?, prop: DbProperty): Boolean = canEditRows(level) && prop.type in EDITABLE

    // --- names ---------------------------------------------------------------------------------------------------

    fun propName(prop: DbProperty, titleWord: String): String = prop.name.ifBlank { if (prop.type == "title") titleWord else prop.id }

    /** M148: a view without a name is called by its type ([WikiDbViews.name]). */
    fun viewName(view: DbView, words: DbViewWords): String = WikiDbViews.name(view, words)

    /** The view shown: the chosen one while it exists, else the first. */
    fun viewOf(database: DatabaseOut?, viewId: String?): DbView? =
        database?.views?.let { views -> views.firstOrNull { it.id == viewId } ?: views.firstOrNull() }

    // --- reading a cell -----------------------------------------------------------------------------------------

    /** A cell's value as the server has it (computed ones from the row; a relation: the readable row ids). */
    fun cellValue(prop: DbProperty, row: DbRow): JsonElement? = when (prop.type) {
        "title" -> row.title.takeIf { it.isNotEmpty() }?.let(::JsonPrimitive)
        "created_time" -> dateJson(DbDateValue(row.createdAt, null, true))
        "updated_time" -> dateJson(DbDateValue(row.updatedAt, null, true))
        "created_by" -> JsonArray(listOf(JsonPrimitive(row.createdBy)))
        "updated_by" -> JsonArray(listOf(JsonPrimitive(row.updatedBy)))
        "relation" -> JsonArray(row.relations[prop.id].orEmpty().map(::JsonPrimitive))
        else -> row.props[prop.id]?.takeIf { it !is JsonNull }
    }

    fun dateJson(value: DbDateValue): JsonObject = buildJsonObject {
        put("start", value.start)
        put("end", value.end?.let(::JsonPrimitive) ?: JsonNull)
        put("time", value.time)
    }

    fun asDate(value: JsonElement?): DbDateValue? {
        val obj = value as? JsonObject ?: return null
        val start = (obj["start"] as? JsonPrimitive)?.takeIf { it.isString }?.content ?: return null
        val end = (obj["end"] as? JsonPrimitive)?.takeIf { it.isString }?.content
        val time = (obj["time"] as? JsonPrimitive)?.booleanOrNull ?: (start.length > 10)
        return DbDateValue(start, end, time)
    }

    fun strings(value: JsonElement?): List<String> =
        (value as? JsonArray)?.mapNotNull { (it as? JsonPrimitive)?.takeIf { p -> p.isString }?.content }.orEmpty()

    fun string(value: JsonElement?): String? = (value as? JsonPrimitive)?.takeIf { it.isString }?.content

    fun number(value: JsonElement?): Double? = (value as? JsonPrimitive)?.takeIf { !it.isString }?.doubleOrNull

    fun checked(value: JsonElement?): Boolean = (value as? JsonPrimitive)?.booleanOrNull == true

    fun formatNumber(value: Double, format: String?, locale: Locale): String = when (format) {
        "percent" -> NumberFormat.getNumberInstance(locale).apply { maximumFractionDigits = 2 }.format(value * 100) + "%"
        "yen" -> NumberFormat.getCurrencyInstance(locale).apply { currency = Currency.getInstance("JPY"); maximumFractionDigits = 0 }.format(value)
        "integer" -> NumberFormat.getIntegerInstance(locale).apply { isGroupingUsed = false }.format(Math.round(value))
        else -> NumberFormat.getNumberInstance(locale).apply { isGroupingUsed = false; maximumFractionDigits = 10 }.format(value)
    }

    /** A date as shown: the day as written; a time in this device's zone; a range with " → ". */
    fun formatDate(value: DbDateValue, zone: ZoneId, locale: Locale, pattern: String = "y/MM/dd"): String {
        val day = DateTimeFormatter.ofPattern(pattern, locale)
        val one = { text: String ->
            if (!value.time || text.length <= 10) LocalDate.parse(text.take(10)).format(day)
            else {
                val at = OffsetDateTime.parse(text).atZoneSameInstant(zone)
                at.toLocalDate().format(day) + " " + at.toLocalTime().format(DateTimeFormatter.ofPattern("H:mm", locale))
            }
        }
        return runCatching { if (value.end != null) one(value.start) + " → " + one(value.end) else one(value.start) }.getOrDefault(value.start)
    }

    /** Linked rows as titles; a hidden link is one 「アクセスできないページ」 at the end (never its id or how many). */
    fun relationTitles(prop: DbProperty, row: DbRow, refs: Map<String, DbRowRef>, hidden: String, untitled: String): List<String> {
        val titles = row.relations[prop.id].orEmpty().map { id -> refs[id]?.title?.ifBlank { null } ?: untitled }
        return if (prop.id in row.hiddenRelations) titles + hidden else titles
    }

    /** A cell as plain text (cards, the agenda, a read-only form field). */
    fun cellText(prop: DbProperty, row: DbRow, ctx: DbCellContext): String {
        if (prop.type == "relation") return relationTitles(prop, row, ctx.refs, ctx.hidden, ctx.untitled).joinToString(", ")
        // M229: the server's values for me (a rollup with 🔒 when some links are not counted), a files cell's names.
        when (prop.type) {
            "rollup" -> {
                val rolled = WikiDbTypes.rollupOf(prop, row) ?: return ""
                val text = WikiDbTypes.rollupText(prop, rolled, ctx.locale, ctx.zone, ctx.datePattern, ctx.days)
                return if (rolled.partial && text.isNotEmpty()) "$text 🔒" else text
            }
            "files" -> return WikiDbTypes.filesOf(prop, row).joinToString(", ") { it.filename }
            "unique_id" -> return WikiDbTypes.uniqueIdText(prop, row.props[prop.id])
        }
        val value = cellValue(prop, row) ?: return ""
        return when (prop.type) {
            "title", "text", "url" -> string(value).orEmpty()
            "number" -> number(value)?.let { formatNumber(it, prop.numberFormat, ctx.locale) }.orEmpty()
            "checkbox" -> if (checked(value)) "✓" else ""
            "select" -> string(value)?.let { id -> prop.options.firstOrNull { it.id == id }?.name }.orEmpty()
            "multi_select" -> strings(value).mapNotNull { id -> prop.options.firstOrNull { it.id == id }?.name }.joinToString(", ")
            "date", "created_time", "updated_time" ->
                if (prop.type == "date" && WikiTemplates.isToday(value)) ctx.todayWord
                else asDate(value)?.let { formatDate(it, ctx.zone, ctx.locale, ctx.datePattern) }.orEmpty()
            "person", "created_by", "updated_by" -> strings(value).joinToString(", ") { if (it == WikiTemplates.ME) ctx.meWord else ctx.names(it) }
            else -> ""
        }
    }

    // --- cards ---------------------------------------------------------------------------------------------------

    /** The view's columns as shown: its own order (hidden ones left out), then the rest of the schema in order. */
    fun visibleColumns(database: DatabaseOut, view: DbView?): List<DbProperty> {
        val byId = database.properties.associateBy { it.id }
        val listed = view?.columns.orEmpty()
        val named = listed.map { it.propId }.toSet()
        val shown = listed.filter { !it.hidden }.mapNotNull { byId[it.propId] }
        return shown + database.properties.filter { it.id !in named }
    }

    /** The properties a card shows under the title: the first few visible columns (not the title). */
    fun cardProps(database: DatabaseOut, view: DbView?, max: Int = 3): List<DbProperty> =
        visibleColumns(database, view).filter { it.type != "title" }.take(max)

    fun card(row: DbRow, props: List<DbProperty>, ctx: DbCellContext, titleWord: String): DbCard = DbCard(
        row.id, row.icon, row.title.ifBlank { ctx.untitled },
        props.mapNotNull { prop -> cellText(prop, row, ctx).takeIf { it.isNotBlank() }?.let { propName(prop, titleWord) to it } },
    )

    // --- the calendar's agenda -----------------------------------------------------------------------------------

    /** The date property a calendar view places rows by: its own, else the first date (or date-like) property. */
    fun datePropOf(database: DatabaseOut, view: DbView?): DbProperty? {
        view?.datePropId?.let { id -> database.properties.firstOrNull { it.id == id && isDateish(it.type) }?.let { return it } }
        return database.properties.firstOrNull { it.type == "date" } ?: database.properties.firstOrNull { isDateish(it.type) }
    }

    /** The calendar day of a stored date or time: a date as written; a time on this device's day. */
    fun dayOf(text: String, zone: ZoneId): LocalDate =
        if (text.length <= 10) LocalDate.parse(text) else OffsetDateTime.parse(text).atZoneSameInstant(zone).toLocalDate()

    /** [first day, last day] of a row on a date property (null: no date, or one that does not read). */
    fun spanOf(prop: DbProperty, row: DbRow, zone: ZoneId): Pair<LocalDate, LocalDate>? {
        val value = asDate(cellValue(prop, row)) ?: return null
        return runCatching {
            val first = dayOf(value.start, zone)
            val last = value.end?.let { dayOf(it, zone) } ?: first
            first to if (last < first) first else last
        }.getOrNull()
    }

    /** The days asked of the server for a month: one more on each side (a time's day may differ by zone). */
    fun monthRange(prop: DbProperty, month: YearMonth): DbRange = DbRange(prop.id, month.atDay(1).minusDays(1), month.atEndOfMonth().plusDays(1))

    /** Each day of [from, to] with rows; a row is on every day it covers (in the order given: the server's sort). */
    fun agenda(rows: List<DbRow>, prop: DbProperty, from: LocalDate, to: LocalDate, zone: ZoneId): List<AgendaDay> {
        val days = sortedMapOf<LocalDate, MutableList<AgendaEntry>>()
        rows.forEach { row ->
            val (first, last) = spanOf(prop, row, zone) ?: return@forEach
            var day = if (first < from) from else first
            val end = if (last > to) to else last
            while (day <= end) {
                days.getOrPut(day) { ArrayList() }.add(AgendaEntry(row.id, first, last))
                day = day.plusDays(1)
            }
        }
        return days.map { (day, entries) -> AgendaDay(day, entries) }
    }

    // --- the timeline (M231, WIKI.md §34.3-12) -----------------------------------------------------------------------

    /** What a phone's timeline asks for: every dated row (its agenda goes by date, not by a window of days). */
    val TIMELINE_FROM: LocalDate = LocalDate.of(1900, 1, 1)
    val TIMELINE_TO: LocalDate = LocalDate.of(2999, 12, 31)

    /** A timeline's start date and its other end (null: not a timeline, or its start date is gone or not a date). */
    fun timelineProps(database: DatabaseOut, view: DbView?): Pair<DbProperty, DbProperty?>? {
        if (view?.type != WikiDbViews.TIMELINE) return null
        val start = database.properties.firstOrNull { it.id == view.datePropId && isDateish(it.type) } ?: return null
        val end = database.properties.firstOrNull { it.id == view.endPropId && isDateish(it.type) && it.id != start.id }
        return start to end
    }

    /** The timeline's query window: every dated row (to `end`'s end, if any) and the rows without a date. */
    fun timelineRange(start: DbProperty, end: DbProperty?): DbRange = DbRange(start.id, TIMELINE_FROM, TIMELINE_TO, end?.id, undated = true)

    /**
     * [first day, last day] of a row on a timeline: its start date and that date's end, or up to another date's end
     * (its start when it has none). An end that is empty or before the start leaves the start's own span (the server's
     * `row_span`). null: no start date.
     */
    fun timelineSpan(start: DbProperty, end: DbProperty?, row: DbRow, zone: ZoneId): Pair<LocalDate, LocalDate>? {
        val own = spanOf(start, row, zone) ?: return null
        val other = end?.let { spanOf(it, row, zone) } ?: return own
        return if (other.second < own.first) own else own.first to other.second
    }

    /**
     * The timeline as a phone shows it: the dated rows by the week (`byWeek`, from Monday) or month they start in, by
     * start and then in the server's order, each row once; and the rows without a start date (「日付なし」), in order.
     */
    fun timelineAgenda(rows: List<DbRow>, start: DbProperty, end: DbProperty?, byWeek: Boolean, zone: ZoneId): TimelineAgenda {
        val seen = HashSet<String>()
        val dated = ArrayList<TimelineItem>()
        val undated = ArrayList<String>()
        rows.forEach { row ->
            if (!seen.add(row.id)) return@forEach
            val span = timelineSpan(start, end, row, zone)
            if (span == null) undated += row.id else dated += TimelineItem(row.id, span.first, span.second)
        }
        val parts = ArrayList<TimelinePart>()
        dated.sortedBy { it.first }.forEach { item ->  // a stable sort: the server's order within a day
            val key = if (byWeek) item.first.minusDays((item.first.dayOfWeek.value - 1).toLong()) else item.first.withDayOfMonth(1)
            val last = parts.lastOrNull()
            if (last != null && last.key == key) parts[parts.size - 1] = last.copy(items = last.items + item)
            else parts += TimelinePart(key, listOf(item))
        }
        return TimelineAgenda(parts, undated)
    }

    /** The agenda goes by week for a day or week scale, by month otherwise (the view's `zoom`; a month when left out). */
    fun timelineByWeek(view: DbView?): Boolean = view?.zoom == "day" || view?.zoom == "week"

    /** 「12/1 → 12/5」 (「12/1」 for one day) under a row of the timeline, with the year when it is not this one's. */
    fun timelineRangeLabel(first: LocalDate, last: LocalDate, today: LocalDate): String {
        fun short(day: LocalDate) = if (day.year == today.year) "${day.monthValue}/${day.dayOfMonth}" else "${day.year}/${day.monthValue}/${day.dayOfMonth}"
        return if (first == last) short(first) else "${short(first)} → ${short(last)}"
    }

    // --- values sent (WIKI.md §18.2: the shape per type; null clears) ------------------------------------------------

    fun encodeText(text: String): JsonElement = text.trim().ifEmpty { null }?.let(::JsonPrimitive) ?: JsonNull

    /** null: not a number (the field says so). "1,200" and "¥1,200" read as 1200, "50%" as 0.5 (a percent is stored as a fraction). */
    fun parseNumber(text: String): Double? {
        val cleaned = text.trim().replace(",", "").replace("，", "").replace("¥", "").replace("￥", "").trim()
        val percent = cleaned.endsWith("%") || cleaned.endsWith("％")
        val number = cleaned.trimEnd('%', '％').trim().toDoubleOrNull()?.takeIf { it.isFinite() && kotlin.math.abs(it) <= 1e15 } ?: return null
        return if (percent) number / 100 else number
    }

    fun encodeNumber(value: Double?): JsonElement = value?.let(::JsonPrimitive) ?: JsonNull

    private val URL = Regex("""^https?://[^\s/$.?#][^\s]*$""", RegexOption.IGNORE_CASE)

    fun isUrl(text: String): Boolean = URL.matches(text.trim())

    /** null: not an http(s) URL; blank clears. */
    fun encodeUrl(text: String): JsonElement? = when {
        text.isBlank() -> JsonNull
        isUrl(text) -> JsonPrimitive(text.trim())
        else -> null
    }

    fun encodeSelect(optionId: String?): JsonElement = optionId?.let(::JsonPrimitive) ?: JsonNull

    /** Multi-select option ids or people: none clears the cell. */
    fun encodeIds(ids: List<String>): JsonElement = if (ids.isEmpty()) JsonNull else JsonArray(ids.distinct().map(::JsonPrimitive))

    /** A relation is always a list (the server keeps the links I cannot read, whatever is sent). */
    fun encodeRelation(ids: List<String>): JsonElement = JsonArray(ids.distinct().map(::JsonPrimitive))

    fun encodeCheckbox(on: Boolean): JsonElement = JsonPrimitive(on)

    private val OFFSET_TIME = DateTimeFormatter.ofPattern("yyyy-MM-dd'T'HH:mm:ssxxx")

    /**
     * A date cell: a day ("2026-10-07"), a day range, or with a time ISO 8601 at this device's offset on that day
     * ("2026-10-07T09:30:00+09:00"); a range's end without its own time takes the start's.
     */
    fun encodeDate(start: LocalDate, end: LocalDate?, startTime: LocalTime?, endTime: LocalTime?, zone: ZoneId): JsonElement {
        if (startTime == null) {
            val last = end?.takeIf { it > start }
            return dateJson(DbDateValue(start.toString(), last?.toString(), false))
        }
        val from = ZonedDateTime.of(start, startTime, zone)
        val to = end?.let { ZonedDateTime.of(it, endTime ?: startTime, zone) }?.takeIf { it.isAfter(from) }
        return dateJson(DbDateValue(from.format(OFFSET_TIME), to?.format(OFFSET_TIME), true))
    }

    /** A date cell for the editor: the days and times in this device's zone. */
    data class DateParts(val start: LocalDate, val end: LocalDate?, val startTime: LocalTime?, val endTime: LocalTime?)

    fun dateParts(value: DbDateValue?, zone: ZoneId, today: LocalDate): DateParts {
        if (value == null) return DateParts(today, null, null, null)
        return runCatching {
            if (!value.time) DateParts(LocalDate.parse(value.start.take(10)), value.end?.let { LocalDate.parse(it.take(10)) }, null, null)
            else {
                val from = OffsetDateTime.parse(value.start).atZoneSameInstant(zone)
                val to = value.end?.let { OffsetDateTime.parse(it).atZoneSameInstant(zone) }
                DateParts(from.toLocalDate(), to?.toLocalDate(), from.toLocalTime().withSecond(0).withNano(0), to?.toLocalTime()?.withSecond(0)?.withNano(0))
            }
        }.getOrDefault(DateParts(today, null, null, null))
    }

    /** A cell's new value on the row as kept here (before the server answers): relations, the title, or props. */
    fun applyLocal(row: DbRow, propId: String, value: JsonElement, type: String?): DbRow = when {
        propId == TITLE -> row.copy(title = string(value).orEmpty())
        type == "relation" -> row.copy(relations = row.relations + (propId to strings(value)))
        type == "files" -> WikiDbTypes.applyFiles(row, propId, value)
        value is JsonNull -> row.copy(props = row.props - propId)
        else -> row.copy(props = row.props + (propId to value))
    }
}

/** The last opened database as kept for reading offline (Room's meta "wiki:db"). */
@Serializable
data class WikiDbSnapshot(
    val databaseId: String,
    val viewId: String? = null,
    /** "2026-10" for a calendar view's month. */
    val month: String? = null,
    val database: DatabaseOut,
    val rows: List<DbRow> = emptyList(),
    val refs: List<DbRowRef> = emptyList(),
    val total: Int = 0,
    val fetchedAt: Long = 0,
    /** M148: the groups of a grouped view and the group of each kept row. */
    val groups: List<DbRowGroup>? = null,
    val rowGroups: List<String>? = null,
)

/** Timing and ids for the sessions (tests replace them). */
class WikiDbOptions(
    val newId: () -> String = { UUID.randomUUID().toString() },
    val retryWait: suspend (Int) -> Unit = { delay(1_000L * it) },
    val zone: () -> ZoneId = { ZoneId.systemDefault() },
    val today: () -> LocalDate = { LocalDate.now() },
    val now: () -> Long = { System.currentTimeMillis() },
)

/**
 * An open database: its schema and views, the rows of the chosen view (a table 100 at a time; a calendar the month on
 * screen), kept for reading offline when it is the last one opened. [reload] reads both again (pull to refresh,
 * wiki.rows.changed, reconnecting); answers to an older read are dropped.
 */
class DatabaseSession(
    val databaseId: String,
    private val api: WikiDbApi,
    private val store: Store?,
    private val scope: CoroutineScope,
    private val options: WikiDbOptions = WikiDbOptions(),
) {
    var database: DatabaseOut? = null
        private set
    var viewId: String? = null
        private set
    var month: YearMonth = YearMonth.from(options.today())
        private set
    var rows: List<DbRow> = emptyList()
        private set
    var refs: Map<String, DbRowRef> = emptyMap()
        private set
    var total = 0
        private set
    var nextCursor: String? = null
        private set
    var loading = false
        private set
    var loadError: Throwable? = null
        private set
    /** Shown from the copy kept on this device (the server could not be read): when it was read. */
    var offlineSince: Long? = null
        private set
    /** M148: a grouped view's groups (all, hidden ones too, with their counts) and the group of each of [rows]. */
    var groups: List<DbRowGroup>? = null
        private set
    var rowGroups: List<String>? = null
        private set
    /** M148: folded sections ([WikiDbViews.sectionId]); this device only, never saved. */
    var collapsed: Set<String> = emptySet()
        private set
    /** M148: board cards being moved (their ⋮ waits). */
    var moving: Set<String> = emptySet()
        private set
    /**
     * M225 (WIKI.md §34.3-7): the filter and sort changed on this device (null: the view's own), and the search. Neither
     * is saved by itself (「ビューを保存」 is [saveView]); another view drops both.
     */
    var draft: DbDraft? = null
        private set
    var search: String = ""
        private set
    /** M221: the view's calculations over every matching row (shown under a table; null: none). */
    var aggregates: Map<String, jp.chikuwachat.android.api.DbAggregate>? = null
        private set
    private var generation = 0
    private var job: Job? = null
    private val _version = MutableStateFlow(0)
    val version: StateFlow<Int> = _version

    val view: DbView? get() = WikiDb.viewOf(database, viewId)

    /** M148: the rows in their groups (null: the view is not grouped). */
    val sections: List<DbSection>? get() = WikiDbViews.sections(rows, rowGroups, groups)

    private fun emit() {
        _version.value = _version.value + 1
    }

    init {
        store?.wikiDb()?.takeIf { it.databaseId == databaseId }?.let { kept ->
            database = kept.database
            viewId = kept.viewId
            kept.month?.let { runCatching { YearMonth.parse(it) }.getOrNull() }?.let { month = it }
            rows = kept.rows
            refs = kept.refs.associateBy { it.id }
            total = kept.total
            offlineSince = kept.fetchedAt
            groups = kept.groups
            rowGroups = kept.rowGroups?.takeIf { it.size == kept.rows.size }
        }
    }

    /** Reads the schema and the view's first page again; a read on its way is replaced. */
    fun reload() {
        job?.cancel()
        job = scope.launch { refresh() }
    }

    /** Reads the schema and the view's first page again: true when the server's answer is what is shown now. */
    suspend fun refresh(): Boolean {
        val mine = ++generation
        loading = true
        emit()
        try {
            val db = api.wikiDatabase(databaseId)
            if (mine != generation) return false
            database = db
            val view = WikiDb.viewOf(db, viewId)
            val answer = query(db, view, null)
            if (mine != generation) return false
            rows = answer.rows
            refs = answer.refs.associateBy { it.id }
            total = answer.total
            nextCursor = answer.nextCursor
            groups = answer.groups
            rowGroups = answer.rowGroups
            aggregates = answer.aggregates
            loadError = null
            offlineSince = null
            // What is kept for reading offline is the view as saved (a draft or a search is this moment's).
            if (draft == null && search.isBlank()) keep()
            return true
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            if (mine != generation) return false
            Log.w("WikiDb", "could not read the database", e)
            loadError = e
            return false
        } finally {
            if (mine == generation) {
                loading = false
                emit()
            }
        }
    }

    private suspend fun query(db: DatabaseOut, view: DbView?, cursor: String?): DbRowQueryOut {
        if (view?.type == "calendar") {
            val prop = WikiDb.datePropOf(db, view) ?: return DbRowQueryOut()
            // M225: the zone too (a relative date's 「今日」 and a time's day are this device's).
            val extra = WikiDbQuery.withDraft(DbQueryOptions(tz = options.zone().id), draft, view, search)
            return api.queryRows(databaseId, view.id, WikiDb.monthRange(prop, month), null, 1000, extra)
        }
        // M231: a timeline's every dated row and those without a date, 1,000 at a time (no groups: its agenda goes by
        // date). Without its date property, the view's rows as they are (the screen asks for a date on a computer).
        WikiDb.timelineProps(db, view)?.let { (start, end) ->
            val extra = WikiDbQuery.withDraft(WikiDbViews.queryOptions(view, options.zone()), draft, view, search)
            return api.queryRows(databaseId, view?.id, WikiDb.timelineRange(start, end), cursor, WikiDbViews.GROUPED_PAGE, extra)
        }
        val size = if (view?.groupBy != null) WikiDbViews.GROUPED_PAGE else PAGE
        val extra = WikiDbQuery.withDraft(WikiDbViews.queryOptions(view, options.zone()), draft, view, search)
        return api.queryRows(databaseId, view?.id, null, cursor, size, extra)
    }

    /** M225: the readable rows a relation condition may name (the related database's, by title). */
    suspend fun relationCandidates(propId: String, q: String): List<DbRowRef> = api.relationCandidates(databaseId, propId, q)

    /** M225: the filter and sort on screen (the draft, else the view's). */
    val shownDraft: DbDraft get() = draft ?: DbDraft.of(view)

    /** M225: the draft differs from what the view saved (「ビューを保存」 / 「元に戻す」 show). */
    val changed: Boolean get() = WikiDbQuery.differs(draft, view)

    /** M225: a change to the filter or sort on screen: the rows are asked again with it (not saved). */
    fun setDraft(next: DbDraft) {
        if (next == shownDraft) return
        draft = next
        emit()
        reload()
    }

    /** M225: 「元に戻す」 — back to the view as saved. */
    fun resetDraft() {
        if (draft == null) return
        draft = null
        emit()
        reload()
    }

    /** M225: 🔍 — the rows asked again 250 ms after the typing stops (as the desktop's). */
    fun setSearch(q: String, delayMs: Long = 250) {
        val text = q.take(WikiDbQuery.MAX_Q)
        if (text == search) return
        val before = WikiDbQuery.searchText(search)
        search = text
        emit()
        if (WikiDbQuery.searchText(text) == before) return
        job?.cancel()
        job = scope.launch {
            delay(delayMs)
            refresh()
        }
    }

    /**
     * M225: 「ビューを保存」 — the draft's filter and sort written into the view (an editor's, not a locked database:
     * the server says 403 / 409 otherwise). `save` is the request (AppController reads the view as the server has it and
     * PUTs it); its answer becomes the schema and the draft goes.
     */
    suspend fun saveView(save: suspend (viewId: String, draft: DbDraft) -> DatabaseOut) {
        val view = view ?: return
        val current = draft ?: return
        val saved = save(view.id, current)
        database = saved
        if (draft == current) draft = null
        emit()
        refresh()
    }

    /** The table's next 100 rows (a grouped view's next 1,000). */
    suspend fun loadMore() {
        val db = database ?: return
        val cursor = nextCursor ?: return
        val mine = generation
        try {
            val answer = query(db, view, cursor)
            if (mine != generation) return
            val before = rowGroups
            val more = answer.rowGroups
            if (before != null && more != null && more.size == answer.rows.size) {
                // A row with several values is once in each of its groups: the same row in another group is not a repeat.
                val known = rows.indices.map { rows[it].id to before[it] }.toSet()
                val fresh = answer.rows.indices.filter { (answer.rows[it].id to more[it]) !in known }
                rows = rows + fresh.map { answer.rows[it] }
                rowGroups = before + fresh.map { more[it] }
                answer.groups?.let { groups = it }
            } else {
                val known = rows.map { it.id }.toSet()
                rows = rows + answer.rows.filter { it.id !in known }
            }
            refs = refs + answer.refs.associateBy { it.id }
            total = answer.total
            nextCursor = answer.nextCursor
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            loadError = e
        }
        emit()
    }

    fun selectView(id: String) {
        if (id == view?.id) return
        viewId = id
        rows = emptyList()
        groups = null
        rowGroups = null
        aggregates = null
        nextCursor = null
        // M225: another view starts from what it saved, without a search (the desktop's tabs).
        draft = null
        search = ""
        emit()
        reload()
    }

    fun moveMonth(by: Long) {
        month = month.plusMonths(by)
        rows = emptyList()
        emit()
        reload()
    }

    fun showMonth(value: YearMonth) {
        if (value == month) return
        month = value
        reload()
    }

    private fun keep() {
        val db = database ?: return
        store?.saveWikiDb(
            WikiDbSnapshot(
                databaseId, viewId, month.toString(), db, rows.take(KEEP_ROWS), refs.values.toList(), total, options.now(),
                groups, rowGroups?.take(KEEP_ROWS),
            ),
        )
    }

    /**
     * A new row (edit): the title, and on a calendar the date of the day shown (today when in this month, else its
     * first). A failure on the network is sent again with the same key (one row, not two).
     */
    suspend fun createRow(title: String, template: RowTemplateChoice = RowTemplateChoice.Default): DbRow {
        val db = database ?: throw IllegalStateException("not loaded")
        val view = view
        val props = buildJsonObject {
            if (view?.type == "calendar") {
                val prop = WikiDb.datePropOf(db, view)
                if (prop?.type == "date") {
                    val today = options.today()
                    val day = if (YearMonth.from(today) == month) today else month.atDay(1)
                    put(prop.id, WikiDb.encodeDate(day, null, null, null, options.zone()))
                }
            }
            // M231: a timeline's new row starts today (as the desktop's 「新規」 lane).
            WikiDb.timelineProps(db, view)?.first?.takeIf { it.type == "date" }?.let { start ->
                put(start.id, WikiDb.encodeDate(options.today(), null, null, null, options.zone()))
            }
        }
        val made = CanvasRequests.sameKey(options.newId(), wait = options.retryWait) { key -> api.createRow(databaseId, title, props, key, template, options.zone().id) }
        refs = refs + made.refs.associateBy { it.id }
        if (rowGroups != null) {
            // M148: a grouped view: the server knows the new row's group (read again, not guessed here).
            reload()
        } else if (rows.none { it.id == made.row.id }) {
            rows = rows + made.row
            total += 1
        }
        emit()
        return made.row
    }

    /** M148: folds or unfolds a section of the view shown. */
    fun toggleSection(key: String) {
        val id = WikiDbViews.sectionId(view?.id, key)
        collapsed = if (id in collapsed) collapsed - id else collapsed + id
        emit()
    }

    fun isCollapsed(key: String): Boolean = WikiDbViews.sectionId(view?.id, key) in collapsed

    /**
     * M148: a board card from group `from` to `to` (§25.2's values; the server keeps its place). It moves at once; a
     * failure on the network is sent again with the same client_op_id (the cells change once). A refusal reads the view
     * again (the server's answer, other cards' moves made meanwhile included) and is thrown; when that read fails too,
     * only this card goes back (another card's move that succeeded meanwhile stays). The view is read again afterwards
     * (the server's order and counts).
     */
    suspend fun moveRow(rowId: String, from: String, to: String) {
        val db = database ?: return
        val view = view
        if (!WikiDbViews.canMove(db, view) || from == to || rowId in moving) return
        val prop = WikiDbViews.groupProp(db, view) ?: return
        val index = rows.indices.firstOrNull { rows[it].id == rowId && rowGroups?.getOrNull(it) == from } ?: return
        val set = WikiDbViews.moveSet(prop, rows[index], from, to) ?: return
        val original = rows[index]
        // At once: the row's new cell everywhere it is shown, this card in its new group (once), the counts.
        val keys = rowGroups.orEmpty().toMutableList()
        val moved = WikiDb.applyLocal(rows[index], prop.id, set.getValue(prop.id), prop.type)
        val already = rows.indices.any { rows[it].id == rowId && keys[it] == to }
        val nextRows = rows.map { if (it.id == rowId) moved else it }.toMutableList()
        if (already) {
            nextRows.removeAt(index)
            keys.removeAt(index)
        } else keys[index] = to
        rows = nextRows
        rowGroups = keys
        groups = groups?.map { g ->
            when {
                g.key == from -> g.copy(count = (g.count - 1).coerceAtLeast(0))
                g.key == to && !already -> g.copy(count = g.count + 1)
                else -> g
            }
        }
        generation++ // a read on its way would put the card back
        moving = moving + rowId
        emit()
        try {
            val answer = CanvasRequests.sameKey(options.newId(), wait = options.retryWait) { key -> api.moveRow(rowId, set, key) }
            refs = refs + answer.refs.associateBy { it.id }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            // Not a snapshot put back: another card may have moved (and been read again) while this one waited.
            if (!refresh()) putBack(rowId, original, moved, from, to, already)
            throw e
        } finally {
            moving = moving - rowId
            emit()
        }
        refresh()
    }

    /**
     * A refused move whose read again failed: this card only goes back to `from` (its old cell, the counts), and only
     * while the view still shows this move (a read since then has the server's answer already).
     */
    private fun putBack(rowId: String, original: DbRow, moved: DbRow, from: String, to: String, already: Boolean) {
        val keys = rowGroups ?: return
        if (keys.size != rows.size) return
        val shown = rows.indices.filter { rows[it].id == rowId }
        if (shown.isEmpty() || shown.any { rows[it] != moved } || shown.any { keys[it] == from }) return
        val at = shown.firstOrNull { keys[it] == to } ?: return
        val nextRows = rows.map { if (it.id == rowId) original else it }.toMutableList()
        val nextKeys = keys.toMutableList()
        if (already) {
            // Its card in `from` was taken out: back after the last card of `from` (or where it was, at the end).
            val after = nextKeys.indexOfLast { it == from }
            val place = if (after >= 0) after + 1 else nextKeys.size
            nextRows.add(place, original)
            nextKeys.add(place, from)
        } else nextKeys[at] = from
        rows = nextRows
        rowGroups = nextKeys
        groups = groups?.map { g ->
            when {
                g.key == from -> g.copy(count = g.count + 1)
                g.key == to && !already -> g.copy(count = (g.count - 1).coerceAtLeast(0))
                else -> g
            }
        }
    }

    fun stop() {
        job?.cancel()
    }

    companion object {
        const val PAGE = 100
        /** Rows kept for offline reading (one database). */
        const val KEEP_ROWS = 500
    }
}

/**
 * An open row's properties: GET /wiki/rows/{id} (the cells with the database's schema, linked rows' titles and the
 * one-way back references), and each change saved on its own. A change shows at once; the server's answer replaces
 * the row (the last writer wins per cell); a failure puts the cell back and is reported.
 */
class RowSession(
    val rowId: String,
    private val api: WikiDbApi,
    private val scope: CoroutineScope,
    private val options: WikiDbOptions = WikiDbOptions(),
    private val onError: (Throwable) -> Unit = {},
) {
    var detail: DbRowDetail? = null
        private set
    var loadError: Throwable? = null
        private set
    var loading = false
        private set
    /** Cells being saved (their fields show it). */
    var saving: Set<String> = emptySet()
        private set
    private var generation = 0
    private val _version = MutableStateFlow(0)
    val version: StateFlow<Int> = _version

    val level: String? get() = detail?.database?.myLevel
    /** M157 (WIKI.md §33.4): the row's own page is locked (its cells and title stay; the database's lock does not count). */
    var locked = false
        set(value) {
            if (field == value) return
            field = value
            emit()
        }
    val editable: Boolean get() = WikiDb.canEditRows(level) && !locked

    private fun emit() {
        _version.value = _version.value + 1
    }

    fun reload() {
        scope.launch { refresh() }
    }

    suspend fun refresh() {
        val mine = ++generation
        loading = true
        emit()
        try {
            val got = api.wikiRow(rowId)
            if (mine != generation || saving.isNotEmpty()) return
            detail = got
            loadError = null
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            if (mine == generation) loadError = e
        } finally {
            if (mine == generation) loading = false
            emit()
        }
    }

    /** Sets one cell (`propId` "title" for the title) to `value` (JsonNull clears it). */
    fun set(propId: String, value: JsonElement) {
        scope.launch { save(propId, value) }
    }

    suspend fun save(propId: String, value: JsonElement): Boolean {
        val known = detail ?: return false
        if (locked) return false
        val prop = known.database.properties.firstOrNull { it.id == propId }
        if (propId != WikiDb.TITLE && (prop == null || !WikiDb.canEditCell(known.database.myLevel, prop))) return false
        val before = known.row
        detail = known.copy(row = WikiDb.applyLocal(before, propId, value, prop?.type))
        generation++ // a read on its way would show the cell from before
        saving = saving + propId
        emit()
        val set = JsonObject(mapOf(propId to value))
        return try {
            val answer = CanvasRequests.sameKey(options.newId(), wait = options.retryWait) { key -> api.setRowProps(rowId, set, key) }
            detail = detail?.let { d -> d.copy(row = answer.row, refs = (d.refs.associateBy { it.id } + answer.refs.associateBy { it.id }).values.toList()) }
            true
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            // Back to the value from before for this cell only (others may have been saved meanwhile).
            detail = detail?.let { d ->
                val restored = if (propId == WikiDb.TITLE) d.row.copy(title = before.title)
                else if (prop?.type == "relation") d.row.copy(relations = d.row.relations + (propId to before.relations[propId].orEmpty()))
                else before.props[propId]?.let { d.row.copy(props = d.row.props + (propId to it)) } ?: d.row.copy(props = d.row.props - propId)
                d.copy(row = restored)
            }
            onError(e)
            false
        } finally {
            saving = saving - propId
            emit()
        }
    }

    /** Readable rows a relation cell may take (the related database's, by title). */
    suspend fun candidates(propId: String, q: String): List<DbRowRef> {
        val databaseId = detail?.row?.databaseId ?: return emptyList()
        return api.relationCandidates(databaseId, propId, q)
    }
}

/** A relation's chips: readable rows by title (they open), then one 「アクセスできないページ」 with no id when there are hidden links. */
sealed interface RelationChip {
    data class Row(val id: String, val title: String, val icon: String?) : RelationChip
    data object Hidden : RelationChip
}

object RelationChips {
    fun of(prop: DbProperty, row: DbRow, refs: Map<String, DbRowRef>, untitled: String): List<RelationChip> {
        val readable = row.relations[prop.id].orEmpty().map { id ->
            val ref = refs[id]
            RelationChip.Row(id, ref?.title?.ifBlank { null } ?: untitled, ref?.icon)
        }
        return if (prop.id in row.hiddenRelations) readable + RelationChip.Hidden else readable
    }
}
