package jp.chikuwachat.android.sync

import jp.chikuwachat.android.api.DbOption
import jp.chikuwachat.android.api.DbProperty
import jp.chikuwachat.android.api.DbRow
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.longOrNull
import java.text.NumberFormat
import java.time.ZoneId
import java.util.Locale

/*
 * M229 (docs/WIKI.md §34.16.3, §34.21): the new property types on the phone, the pure rules (WikiDbTypesTest) — a status
 * (a select whose options are in the groups 未着手・進行中・完了: their marks, a board by the groups, a card's move), a
 * unique ID (「EQ-12」, read only), a files cell (the row page's files: chips that open them, added and removed on the row's
 * page) and a rollup (the server's value for me, read only, as the desktop's `rollupText`; 🔒 when some links are not
 * counted). The values are the server's (`RowOut.computed`); nothing here works them out.
 */

/** A file of a files cell (`FileRef` in `RowOut.computed`): only files still there, in the cell's order. */
data class DbFileRef(
    val id: String,
    val filename: String = "",
    val contentType: String = "",
    val sizeBytes: Long = 0,
    val width: Int? = null,
    val height: Int? = null,
    val hasThumbnail: Boolean = false,
) {
    val isImage: Boolean get() = contentType.lowercase().startsWith("image/")

    /** A chip's small picture: the server's thumbnail of an image that has one (null: the file's icon). */
    val thumbnailPath: String? get() = if (isImage && hasThumbnail) "/api/v1/attachments/$id/thumbnail" else null
}

/** A rollup cell as the server worked it out for me: `value` a number, a date as stored or the related values' texts. */
data class DbRollupValue(val value: JsonElement?, val partial: Boolean = false)

object WikiDbTypes {
    /** A status's three groups, in order. */
    val STATUS_GROUPS = listOf("todo", "doing", "done")
    val GROUP_OPS = setOf("group_is", "group_is_not")

    fun isStatus(prop: DbProperty?): Boolean = prop?.type == "select" && prop.status

    fun isStatusGroup(key: String): Boolean = key in STATUS_GROUPS

    /** The type as the desktop's menu names it ("status" for a select with `status`). */
    fun kind(prop: DbProperty): String = if (isStatus(prop)) "status" else prop.type

    /** A group's chip colour (gray, blue, green: the desktop's). */
    fun groupColor(group: String): String = when (group) {
        "doing" -> "blue"
        "done" -> "green"
        else -> "gray"
    }

    /** The group of a status's option (null: not a status's, or gone). */
    fun groupOf(prop: DbProperty, optionId: String?): String? = prop.options.firstOrNull { it.id == optionId }?.group

    /** The first option of a status's group (what a card moved into the group takes). */
    fun firstOption(prop: DbProperty, group: String): String? = prop.options.firstOrNull { it.group == group }?.id

    /**
     * A status's options under their groups, in the groups' order (a group without options is left out; an option
     * without a group, from an older client, goes under 未着手 as the server files it).
     */
    fun sections(prop: DbProperty): List<Pair<String, List<DbOption>>> = STATUS_GROUPS.mapNotNull { group ->
        prop.options.filter { (it.group ?: "todo") == group }.takeIf { it.isNotEmpty() }?.let { group to it }
    }

    /** A board's key is a status's group (a board by the groups), not one of its options. */
    fun isGroupKey(prop: DbProperty?, key: String): Boolean =
        prop != null && isStatus(prop) && isStatusGroup(key) && prop.options.none { it.id == key }

    /**
     * The option a card gets when it moves to the group `to`: the one it has when that is in the group already, else
     * the group's first (the group's key when it has none: the server picks or refuses, §34.16.1).
     */
    fun moveOption(prop: DbProperty, current: String?, to: String): String =
        if (current != null && groupOf(prop, current) == to) current else firstOption(prop, to) ?: to

    // --- unique IDs --------------------------------------------------------------------------------------------------

    /** 「EQ-12」, 「12」 without a prefix ("" when the cell has no number). */
    fun uniqueIdText(prop: DbProperty, value: JsonElement?): String {
        val n = (value as? JsonPrimitive)?.takeIf { !it.isString }?.doubleOrNull?.takeIf { it.isFinite() } ?: return ""
        val digits = n.toLong().toString()
        val prefix = prop.uniqueId?.prefix.orEmpty()
        return if (prefix.isEmpty()) digits else "$prefix-$digits"
    }

    // --- files -------------------------------------------------------------------------------------------------------

    private fun str(obj: JsonObject, key: String): String? = (obj[key] as? JsonPrimitive)?.takeIf { it.isString }?.content

    private fun num(obj: JsonObject, key: String): Long? = (obj[key] as? JsonPrimitive)?.takeIf { !it.isString }?.longOrNull

    /** A files cell's files that are still there, in its order (none: an empty cell, or not a files cell). */
    fun filesOf(prop: DbProperty, row: DbRow): List<DbFileRef> {
        val list = row.computed[prop.id] as? JsonArray ?: return emptyList()
        return list.mapNotNull { item ->
            val obj = item as? JsonObject ?: return@mapNotNull null
            val id = str(obj, "id") ?: return@mapNotNull null
            DbFileRef(
                id = id, filename = str(obj, "filename").orEmpty(), contentType = str(obj, "content_type").orEmpty(),
                sizeBytes = num(obj, "size_bytes") ?: 0, width = num(obj, "width")?.toInt(), height = num(obj, "height")?.toInt(),
                hasThumbnail = (obj["has_thumbnail"] as? JsonPrimitive)?.booleanOrNull == true,
            )
        }
    }

    /** The ids a files cell names that are still there (what a change writes back: a file gone since is dropped). */
    fun fileIds(prop: DbProperty, row: DbRow): List<String> {
        val present = filesOf(prop, row).map { it.id }
        val named = WikiDb.strings(row.props[prop.id]).filter { it in present }
        // A cell the server answered without its ids (an older copy): the files it shows.
        return named.ifEmpty { present }
    }

    /** A files cell with `added` uploads after its files (one id once) or without `removed`; none clears it (null). */
    fun filesValue(current: List<String>, added: List<String> = emptyList(), removed: String? = null): JsonElement =
        WikiDb.encodeIds((current.filter { it != removed } + added).distinct())

    /** The row with a files cell changed here: the files taken off go at once (the server's answer names the new ones). */
    fun applyFiles(row: DbRow, propId: String, value: JsonElement): DbRow {
        val kept = WikiDb.strings(value).toSet()
        val computed = (row.computed[propId] as? JsonArray)?.let { list ->
            row.computed + (propId to JsonArray(list.filter { item -> ((item as? JsonObject)?.get("id") as? JsonPrimitive)?.content in kept }))
        } ?: row.computed
        val props = if (value is JsonNull) row.props - propId else row.props + (propId to value)
        return row.copy(props = props, computed = computed)
    }

    // --- rollups -----------------------------------------------------------------------------------------------------

    /** A rollup cell as the server worked it out for me (null: none — e.g. a related database I cannot read). */
    fun rollupOf(prop: DbProperty, row: DbRow): DbRollupValue? {
        val obj = row.computed[prop.id] as? JsonObject ?: return null
        val value = obj["value"]?.takeIf { it !is JsonNull }
        return DbRollupValue(value, (obj["partial"] as? JsonPrimitive)?.booleanOrNull == true)
    }

    /** A rollup's related values as texts (a list's chips; null: it is not a list). */
    fun rollupList(rolled: DbRollupValue, locale: Locale): List<String>? {
        val list = rolled.value as? JsonArray ?: return null
        return list.mapNotNull { item ->
            val p = item as? JsonPrimitive ?: return@mapNotNull null
            when {
                p.isString -> p.content
                p.booleanOrNull != null -> if (p.booleanOrNull == true) "✓" else ""
                else -> p.doubleOrNull?.let { WikiDb.formatNumber(it, null, locale) }
            }
        }
    }

    /**
     * A rollup's value as text (the desktop's `rollupText`): a count or a number in the read property's format, a
     * percentage, a date, days, or the values joined; "" when there is nothing. The 🔒 of `partial` is the caller's.
     */
    fun rollupText(prop: DbProperty, rolled: DbRollupValue, locale: Locale, zone: ZoneId, datePattern: String, days: (Int) -> String): String {
        val value = rolled.value ?: return ""
        rollupList(rolled, locale)?.let { return it.joinToString(", ") }
        val p = value as? JsonPrimitive ?: return ""
        val n = p.takeIf { !it.isString }?.doubleOrNull
        return when (prop.rollup?.result) {
            "percent" -> n?.let { NumberFormat.getPercentInstance(locale).apply { maximumFractionDigits = 1 }.format(it) }.orEmpty()
            "date" -> p.takeIf { it.isString }?.content?.takeIf { it.isNotEmpty() }?.let { text ->
                WikiDb.formatDate(DbDateValue(text, null, text.length > 10), zone, locale, datePattern)
            }.orEmpty()
            "days" -> n?.let { days(Math.round(it).toInt()) }.orEmpty()
            else -> when {
                n == null -> if (p.isString) p.content else ""
                prop.rollup?.numberFormat != null -> WikiDb.formatNumber(n, prop.rollup?.numberFormat, locale)
                else -> NumberFormat.getNumberInstance(locale).apply { isGroupingUsed = false; maximumFractionDigits = 4 }.format(n)
            }
        }
    }

    /** A rollup reads as a number (tabular figures) unless it is a date or a list. */
    fun rollupIsNumeric(prop: DbProperty): Boolean = (prop.rollup?.result ?: "number").let { it != "date" && it != "list" }
}
