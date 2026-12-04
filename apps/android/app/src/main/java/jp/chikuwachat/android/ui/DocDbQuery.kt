package jp.chikuwachat.android.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.Sort
import androidx.compose.material.icons.outlined.Add
import androidx.compose.material.icons.outlined.ArrowDropDown
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material.icons.outlined.FilterList
import androidx.compose.material.icons.outlined.Search
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.AssistChip
import androidx.compose.material3.DatePicker
import androidx.compose.material3.DatePickerDialog
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberDatePickerState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import jp.chikuwachat.android.L10n
import jp.chikuwachat.android.R
import jp.chikuwachat.android.api.DatabaseOut
import jp.chikuwachat.android.api.DbProperty
import jp.chikuwachat.android.api.DbRowRef
import jp.chikuwachat.android.api.DbSortKey
import jp.chikuwachat.android.app.AppController
import jp.chikuwachat.android.sync.DatabaseSession
import jp.chikuwachat.android.sync.DbCond
import jp.chikuwachat.android.sync.DbCondGroup
import jp.chikuwachat.android.sync.DbDraft
import jp.chikuwachat.android.sync.WikiDb
import jp.chikuwachat.android.sync.WikiDbQuery
import jp.chikuwachat.android.sync.WikiDbTypes
import jp.chikuwachat.android.sync.WikiDbViews
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.ZoneOffset
import java.time.format.DateTimeFormatter

/*
 * M225 (docs/WIKI.md §34.3-7, §34.9): a database's filter, sort and search on the spot on the phone, in M221's shape
 * (flat conditions and one level of groups, relative dates; up to 5 sorts; 🔍 `q`). Under the view chips: 🔍 (a field:
 * the rows are asked again 250 ms after the typing stops), 「絞り込み n」 and 「並べ替え n」 (full-screen sheets editing the
 * draft; every change asks again), and while the draft differs from the view: 「元に戻す」 and, for an editor of a
 * database that is not locked, 「ビューを保存」. A table view shows its saved calculations under the count (read only;
 * they are chosen on a computer). Nothing here is saved by itself.
 */

/** An operator's word. */
fun dbOpWord(op: String): String = L10n.str(
    when (op) {
        "contains" -> R.string.docs_db_op_contains
        "not_contains" -> R.string.docs_db_op_not_contains
        "equals" -> R.string.docs_db_op_equals
        "not_equals" -> R.string.docs_db_op_not_equals
        "starts_with" -> R.string.docs_db_op_starts_with
        "is_empty" -> R.string.docs_db_op_is_empty
        "is_not_empty" -> R.string.docs_db_op_is_not_empty
        "gt" -> R.string.docs_db_op_gt
        "gte" -> R.string.docs_db_op_gte
        "lt" -> R.string.docs_db_op_lt
        "lte" -> R.string.docs_db_op_lte
        "before" -> R.string.docs_db_op_before
        "after" -> R.string.docs_db_op_after
        "on_or_before" -> R.string.docs_db_op_on_or_before
        "on_or_after" -> R.string.docs_db_op_on_or_after
        "group_is" -> R.string.docs_db_op_group_is
        "group_is_not" -> R.string.docs_db_op_group_is_not
        else -> R.string.docs_db_op_between
    },
)

/** A relative date's word (「過去 7 日」 with its number). */
fun dbRelativeWord(kind: String, n: Int? = null): String = when (kind) {
    "past_days" -> n?.let { L10n.str(R.string.docs_db_rel_past_n, it) } ?: L10n.str(R.string.docs_db_rel_past_days)
    "next_days" -> n?.let { L10n.str(R.string.docs_db_rel_next_n, it) } ?: L10n.str(R.string.docs_db_rel_next_days)
    else -> L10n.str(
        when (kind) {
            "today" -> R.string.docs_db_rel_today
            "tomorrow" -> R.string.docs_db_rel_tomorrow
            "yesterday" -> R.string.docs_db_rel_yesterday
            "this_week" -> R.string.docs_db_rel_this_week
            "last_week" -> R.string.docs_db_rel_last_week
            "next_week" -> R.string.docs_db_rel_next_week
            "this_month" -> R.string.docs_db_rel_this_month
            "last_month" -> R.string.docs_db_rel_last_month
            "next_month" -> R.string.docs_db_rel_next_month
            "this_year" -> R.string.docs_db_rel_this_year
            "last_year" -> R.string.docs_db_rel_last_year
            else -> R.string.docs_db_rel_next_year
        },
    )
}

/** A calculation's short name (「合計」). */
fun dbCalcShort(fn: String): String = L10n.str(
    when (fn) {
        "count_all" -> R.string.docs_db_calc_short_count_all
        "count_values" -> R.string.docs_db_calc_short_count_values
        "count_empty" -> R.string.docs_db_calc_short_count_empty
        "count_not_empty" -> R.string.docs_db_calc_short_count_not_empty
        "count_unique" -> R.string.docs_db_calc_short_count_unique
        "percent_empty" -> R.string.docs_db_calc_short_percent_empty
        "percent_not_empty" -> R.string.docs_db_calc_short_percent_not_empty
        "sum" -> R.string.docs_db_calc_short_sum
        "average" -> R.string.docs_db_calc_short_average
        "median" -> R.string.docs_db_calc_short_median
        "min" -> R.string.docs_db_calc_short_min
        "max" -> R.string.docs_db_calc_short_max
        "range" -> R.string.docs_db_calc_short_range
        "earliest" -> R.string.docs_db_calc_short_earliest
        "latest" -> R.string.docs_db_calc_short_latest
        "date_range" -> R.string.docs_db_calc_short_date_range
        "checked" -> R.string.docs_db_calc_short_checked
        "unchecked" -> R.string.docs_db_calc_short_unchecked
        else -> R.string.docs_db_calc_short_percent_checked
    },
)

/** 🔍, 絞り込み, 並べ替え and (a draft) 元に戻す / ビューを保存, under the view chips. */
@Composable
fun DbQueryBar(controller: AppController, session: DatabaseSession, database: DatabaseOut) {
    // The session's fields are not Compose state: its version is (the same arguments would skip this otherwise).
    val sessionVersion by session.version.collectAsState()
    val draft = remember(sessionVersion) { session.shownDraft }
    var searching by rememberSaveable(session.databaseId, session.view?.id) { mutableStateOf(session.search.isNotEmpty()) }
    var filtering by remember { mutableStateOf(false) }
    var sorting by remember { mutableStateOf(false) }
    var saving by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    val canSave = session.changed && WikiDb.canEditRows(database.myLevel) && !database.locked
    Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
        IconButton(onClick = { searching = !searching; if (!searching) session.setSearch("", delayMs = 0) }) {
            Icon(Icons.Outlined.Search, contentDescription = stringResource(R.string.docs_db_search), tint = if (session.search.isNotBlank()) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant)
        }
        val filters = WikiDbQuery.size(draft)
        FilterChip(
            selected = filters > 0, onClick = { filtering = true },
            leadingIcon = { Icon(Icons.Outlined.FilterList, null, Modifier.size(16.dp)) },
            label = { Text(if (filters > 0) stringResource(R.string.docs_db_filter_count, filters) else stringResource(R.string.docs_db_filter)) },
        )
        FilterChip(
            selected = draft.sort.isNotEmpty(), onClick = { sorting = true },
            leadingIcon = { Icon(Icons.AutoMirrored.Outlined.Sort, null, Modifier.size(16.dp)) },
            label = { Text(if (draft.sort.isNotEmpty()) stringResource(R.string.docs_db_sort_count, draft.sort.size) else stringResource(R.string.docs_db_sort)) },
        )
    }
    if (searching) DbSearchField(session) { searching = false }
    // A draft: what it is, 「元に戻す」 and (an editor) 「ビューを保存」 on a line of their own (never scrolled out of sight).
    if (session.changed) {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Text(
                stringResource(R.string.docs_db_not_saved), style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.weight(1f),
            )
            TextButton(onClick = { session.resetDraft() }) { Text(stringResource(R.string.docs_db_reset)) }
            if (canSave) TextButton(enabled = !saving, onClick = {
                saving = true
                scope.launch {
                    try {
                        session.saveView { viewId, d -> controller.saveDatabaseView(session.databaseId, viewId, d) }
                    } catch (e: CancellationException) {
                        throw e
                    } catch (e: Exception) {
                        controller.report(e)
                    } finally {
                        saving = false
                    }
                }
            }) { Text(stringResource(R.string.docs_db_save_view), fontWeight = FontWeight.SemiBold) }
        }
    }
    if (filtering) DbFilterSheet(controller, session) { filtering = false }
    if (sorting) DbSortSheet(session) { sorting = false }
}

@Composable
private fun DbSearchField(session: DatabaseSession, onClose: () -> Unit) {
    var text by rememberSaveable(session.view?.id) { mutableStateOf(session.search) }
    val focus = remember { FocusRequester() }
    // Opened by 🔍: ready to type (an opened field that is already searching keeps the keyboard down).
    LaunchedEffect(Unit) { if (text.isEmpty()) runCatching { focus.requestFocus() } }
    OutlinedTextField(
        text,
        { next ->
            text = next.take(WikiDbQuery.MAX_Q)
            session.setSearch(text)
        },
        singleLine = true,
        placeholder = { Text(stringResource(R.string.docs_db_search_placeholder)) },
        leadingIcon = { Icon(Icons.Outlined.Search, null) },
        trailingIcon = {
            IconButton(onClick = {
                text = ""
                session.setSearch("", delayMs = 0)
                onClose()
            }) { Icon(Icons.Outlined.Close, contentDescription = stringResource(R.string.docs_db_clear_search)) }
        },
        modifier = Modifier.fillMaxWidth().padding(vertical = 4.dp).focusRequester(focus),
    )
}

/** A table's saved calculations under the count (read only): 「得点：合計 112.8」. */
@Composable
fun DbAggregatesLine(controller: AppController, session: DatabaseSession, database: DatabaseOut) {
    // The session's fields are not Compose state: its version is (the same arguments would skip this otherwise).
    val sessionVersion by session.version.collectAsState()
    val shown = remember(sessionVersion, database) {
        if (WikiDbViews.kind(session.view) != WikiDbViews.TABLE) emptyList() else WikiDbQuery.shownAggregates(database.properties, session.aggregates)
    }
    if (shown.isEmpty()) return
    val zone = ZoneId.systemDefault()
    val pattern = stringResource(R.string.docs_db_date_pattern)
    FlowRow(Modifier.fillMaxWidth().padding(bottom = 4.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        shown.forEach { (prop, aggregate) ->
            val value = WikiDbQuery.aggregateText(prop, aggregate, L10n.locale, zone, pattern) { days -> L10n.plural(R.plurals.docs_db_calc_days, days, days) }
            Text(
                stringResource(R.string.docs_db_calc_line, DbUi.propName(prop), dbCalcShort(aggregate.fn), value),
                style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
}

// --- the filter --------------------------------------------------------------------------------------------------

@Composable
private fun DbFilterSheet(controller: AppController, session: DatabaseSession, onDismiss: () -> Unit) {
    val sessionVersion by session.version.collectAsState()
    val database = session.database ?: return
    val draft = remember(sessionVersion) { session.shownDraft }
    val props = remember(database) { WikiDbQuery.filterable(database.properties) }
    val byId = remember(database) { database.properties.associateBy { it.id } }
    fun set(next: DbDraft) = session.setDraft(next)
    val canAdd = WikiDbQuery.canAddCondition(draft)
    DocSheet(stringResource(R.string.docs_db_filter), WikiDb.viewName(session.view ?: return, DbUi.viewWords()), onDismiss) {
        LazyColumn(Modifier.fillMaxSize(), contentPadding = androidx.compose.foundation.layout.PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            if (draft.conditions.size + draft.groups.size >= 2) item(key = "combinator") {
                CombinatorSwitch(draft.combinator) { set(draft.copy(combinator = it)) }
            }
            if (draft.conditions.isEmpty() && draft.groups.isEmpty()) item(key = "none") {
                Text(stringResource(R.string.docs_db_no_filter), color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            draft.conditions.forEachIndexed { index, cond ->
                item(key = "c$index-${cond.propId}-${cond.op}") {
                    ConditionEditor(controller, session, cond, byId[cond.propId], props,
                        onChange = { next -> set(draft.copy(conditions = draft.conditions.toMutableList().also { it[index] = next })) },
                        onRemove = { set(draft.copy(conditions = draft.conditions.filterIndexed { i, _ -> i != index })) },
                    )
                }
            }
            draft.groups.forEachIndexed { gi, group ->
                item(key = "g$gi") {
                    fun setGroup(next: DbCondGroup) = set(draft.copy(groups = draft.groups.toMutableList().also { it[gi] = next }))
                    Column(
                        Modifier.fillMaxWidth().border(BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant), RoundedCornerShape(8.dp)).padding(10.dp),
                        verticalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(stringResource(R.string.docs_db_filter_group), style = MaterialTheme.typography.labelLarge, modifier = Modifier.weight(1f))
                            IconButton(onClick = { set(draft.copy(groups = draft.groups.filterIndexed { i, _ -> i != gi })) }) {
                                Icon(Icons.Outlined.Close, contentDescription = stringResource(R.string.docs_db_remove_filter_group))
                            }
                        }
                        if (group.conditions.size >= 2) CombinatorSwitch(group.combinator) { setGroup(group.copy(combinator = it)) }
                        group.conditions.forEachIndexed { ci, cond ->
                            key(ci, cond.propId, cond.op) {
                                ConditionEditor(controller, session, cond, byId[cond.propId], props,
                                    onChange = { next -> setGroup(group.copy(conditions = group.conditions.toMutableList().also { it[ci] = next })) },
                                    onRemove = { setGroup(group.copy(conditions = group.conditions.filterIndexed { i, _ -> i != ci })) },
                                )
                            }
                        }
                        if (canAdd) AddConditionButton(props) { prop -> setGroup(group.copy(conditions = group.conditions + WikiDbQuery.newCondition(prop))) }
                    }
                }
            }
            item(key = "add") {
                Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    if (canAdd) {
                        AddConditionButton(props) { prop -> set(draft.copy(conditions = draft.conditions + WikiDbQuery.newCondition(prop))) }
                        if (WikiDbQuery.canAddGroup(draft) && props.isNotEmpty()) {
                            OutlinedButton(onClick = { set(draft.copy(groups = draft.groups + DbCondGroup("or", listOf(WikiDbQuery.newCondition(props.first()))))) }) {
                                Icon(Icons.Outlined.Add, null, Modifier.size(16.dp))
                                Spacer(Modifier.width(4.dp))
                                Text(stringResource(R.string.docs_db_add_filter_group))
                            }
                        }
                    } else Text(stringResource(R.string.docs_db_filter_limit, WikiDbQuery.MAX_CONDITIONS), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
                    Text(stringResource(R.string.docs_db_not_saved), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = 8.dp))
                }
            }
        }
    }
}

@Composable
private fun CombinatorSwitch(value: String, onChange: (String) -> Unit) {
    SingleChoiceSegmentedButtonRow(Modifier.fillMaxWidth()) {
        listOf("and" to stringResource(R.string.docs_db_match_all), "or" to stringResource(R.string.docs_db_match_any)).forEachIndexed { index, (key, label) ->
            SegmentedButton(selected = value == key, onClick = { onChange(key) }, shape = SegmentedButtonDefaults.itemShape(index, 2), icon = {}) {
                Text(label, style = MaterialTheme.typography.labelMedium, maxLines = 1)
            }
        }
    }
}

@Composable
private fun AddConditionButton(props: List<DbProperty>, onAdd: (DbProperty) -> Unit) {
    var open by remember { mutableStateOf(false) }
    Box {
        TextButton(onClick = { open = true }, enabled = props.isNotEmpty()) {
            Icon(Icons.Outlined.Add, null, Modifier.size(16.dp))
            Spacer(Modifier.width(4.dp))
            Text(stringResource(R.string.docs_db_add_filter))
        }
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            props.forEach { prop -> DropdownMenuItem(text = { Text(DbUi.propName(prop)) }, onClick = { open = false; onAdd(prop) }) }
        }
    }
}

/** A button that opens a menu of choices (the property, the operator, an option…). */
@Composable
private fun <T> MenuButton(label: String, choices: List<T>, word: (T) -> String, modifier: Modifier = Modifier, onPick: (T) -> Unit) {
    var open by remember { mutableStateOf(false) }
    Box(modifier) {
        AssistChip(
            onClick = { open = true },
            label = { Text(label, maxLines = 1, overflow = TextOverflow.Ellipsis) },
            trailingIcon = { Icon(Icons.Outlined.ArrowDropDown, null, Modifier.size(18.dp)) },
        )
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            choices.forEach { choice -> DropdownMenuItem(text = { Text(word(choice)) }, onClick = { open = false; onPick(choice) }) }
        }
    }
}

/** One condition: the property, the operator, the value (of the property's kind) and ×. */
@Composable
private fun ConditionEditor(
    controller: AppController, session: DatabaseSession, cond: DbCond, prop: DbProperty?, props: List<DbProperty>,
    onChange: (DbCond) -> Unit, onRemove: () -> Unit,
) {
    Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            FlowRow(Modifier.weight(1f), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                MenuButton(prop?.let { DbUi.propName(it) } ?: cond.propId, props, { DbUi.propName(it) }) { picked ->
                    if (picked.id != cond.propId) onChange(WikiDbQuery.newCondition(picked))
                }
                if (prop != null) MenuButton(dbOpWord(cond.op), WikiDbQuery.ops(prop), ::dbOpWord) { op -> onChange(WikiDbQuery.withOp(cond, prop, op)) }
            }
            IconButton(onClick = onRemove) { Icon(Icons.Outlined.Close, contentDescription = stringResource(R.string.docs_db_remove_condition)) }
        }
        if (prop != null && WikiDbQuery.needsValue(cond.op)) ValueEditor(controller, session, cond, prop, onChange)
    }
}

@Composable
private fun ValueEditor(controller: AppController, session: DatabaseSession, cond: DbCond, prop: DbProperty, onChange: (DbCond) -> Unit) {
    // M229: a status's 「グループが」 takes one of its three groups.
    if (cond.op in WikiDbTypes.GROUP_OPS) {
        MenuButton(dbStatusGroupWord(WikiDb.string(cond.value) ?: "todo"), WikiDbTypes.STATUS_GROUPS, ::dbStatusGroupWord) { group ->
            onChange(cond.copy(value = JsonPrimitive(group)))
        }
        return
    }
    when (WikiDbQuery.family(prop)) {
        "text" -> LazyTextField(WikiDb.string(cond.value).orEmpty(), KeyboardType.Text) { text -> onChange(cond.copy(value = JsonPrimitive(text))) }
        "number" -> LazyTextField(WikiDb.number(cond.value)?.let { WikiDb.formatNumber(it, null, L10n.locale) }.orEmpty(), KeyboardType.Decimal) { text ->
            onChange(cond.copy(value = WikiDb.parseNumber(text)?.let(::JsonPrimitive)))
        }
        "select", "multi_select" -> {
            val chosen = prop.options.firstOrNull { it.id == WikiDb.string(cond.value) }
            MenuButton(chosen?.name?.ifBlank { null } ?: stringResource(R.string.docs_db_choose), prop.options, { it.name.ifBlank { it.id } }) { option ->
                onChange(cond.copy(value = JsonPrimitive(option.id)))
            }
        }
        "person" -> {
            val users = controller.store.users.values.filter { it.deactivatedAt == null && it.botKind == null }.sortedBy { it.displayName }
            val current = WikiDb.string(cond.value)
            val label = when (current) {
                null -> stringResource(R.string.docs_db_choose)
                "me" -> stringResource(R.string.docs_db_me)
                else -> controller.store.users[current]?.displayName ?: stringResource(R.string.common_member)
            }
            MenuButton(label, listOf("me") + users.map { it.id }, { id -> if (id == "me") L10n.str(R.string.docs_db_me) else controller.store.users[id]?.displayName ?: id }) { id ->
                onChange(cond.copy(value = JsonPrimitive(id)))
            }
        }
        "checkbox" -> {
            val on = (cond.value as? JsonPrimitive)?.booleanOrNull != false
            SingleChoiceSegmentedButtonRow {
                listOf(true to stringResource(R.string.docs_db_checked), false to stringResource(R.string.docs_db_unchecked)).forEachIndexed { index, (value, label) ->
                    SegmentedButton(selected = on == value, onClick = { onChange(cond.copy(value = JsonPrimitive(value))) }, shape = SegmentedButtonDefaults.itemShape(index, 2), icon = {}) { Text(label) }
                }
            }
        }
        "relation" -> RelationValue(session, cond, prop, onChange)
        "date" -> if (cond.op == "between") {
            val range = cond.value as? JsonObject
            Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                DateValue(stringResource(R.string.docs_db_range_start), range?.get("start")) { start ->
                    onChange(cond.copy(value = buildJsonObject { put("start", start); put("end", range?.get("end") ?: start) }))
                }
                DateValue(stringResource(R.string.docs_db_range_end), range?.get("end")) { end ->
                    onChange(cond.copy(value = buildJsonObject { put("start", range?.get("start") ?: end); put("end", end) }))
                }
            }
        } else DateValue(null, cond.value) { onChange(cond.copy(value = it)) }
    }
}

/** A text or number field that hands its value over once the typing stops (each change asks the server again). */
@Composable
private fun LazyTextField(initial: String, type: KeyboardType, onCommit: (String) -> Unit) {
    var text by remember { mutableStateOf(initial) }
    var touched by remember { mutableStateOf(false) }
    LaunchedEffect(text) {
        if (!touched) return@LaunchedEffect
        delay(400)
        onCommit(text)
    }
    OutlinedTextField(
        text, { text = it.take(200); touched = true }, singleLine = true,
        label = { Text(stringResource(R.string.docs_db_filter_value)) },
        keyboardOptions = KeyboardOptions(keyboardType = type),
        modifier = Modifier.fillMaxWidth(),
    )
}

private fun dayMillis(day: LocalDate): Long = day.atStartOfDay(ZoneOffset.UTC).toInstant().toEpochMilli()

private fun millisDay(millis: Long): LocalDate = Instant.ofEpochMilli(millis).atZone(ZoneOffset.UTC).toLocalDate()

/** A date condition's value: 「日付を指定」 (a day picked) or a relative date (with its number of days). */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun DateValue(label: String?, value: JsonElement?, onChange: (JsonElement) -> Unit) {
    val kind = WikiDbQuery.relativeKind(value)
    val day = WikiDb.string(value)?.let { runCatching { LocalDate.parse(it.take(10)) }.getOrNull() }
    var picking by remember { mutableStateOf(false) }
    val exact = stringResource(R.string.docs_db_rel_exact)
    val shown = when {
        kind != null -> dbRelativeWord(kind)
        else -> exact
    }
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            if (label != null) Text(label, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
            MenuButton(shown, listOf("exact") + WikiDbQuery.RELATIVE, { if (it == "exact") exact else dbRelativeWord(it) }) { choice ->
                if (choice == "exact") {
                    if (day == null) onChange(JsonPrimitive(LocalDate.now().toString()))
                    picking = true
                } else onChange(WikiDbQuery.relative(choice, WikiDbQuery.relativeDays(value)))
            }
            if (kind == null) {
                TextButton(onClick = { picking = true }) {
                    Text(day?.format(DateTimeFormatter.ofPattern(stringResource(R.string.docs_db_date_pattern), L10n.locale)) ?: stringResource(R.string.docs_db_choose))
                }
            }
        }
        if (kind != null && WikiDbQuery.takesDays(kind)) {
            var n by remember(value) { mutableStateOf((WikiDbQuery.relativeDays(value) ?: 7).toString()) }
            LaunchedEffect(n) {
                val parsed = n.toIntOrNull()?.takeIf { it in 1..365 } ?: return@LaunchedEffect
                if (parsed == WikiDbQuery.relativeDays(value)) return@LaunchedEffect
                delay(400)
                onChange(WikiDbQuery.relative(kind, parsed))
            }
            OutlinedTextField(
                n, { n = it.filter(Char::isDigit).take(3) }, singleLine = true,
                label = { Text(stringResource(R.string.docs_db_rel_days)) },
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                isError = n.toIntOrNull()?.let { it !in 1..365 } ?: true,
                modifier = Modifier.width(140.dp),
            )
        }
    }
    if (picking) {
        val state = rememberDatePickerState(initialSelectedDateMillis = dayMillis(day ?: LocalDate.now()))
        DatePickerDialog(
            onDismissRequest = { picking = false },
            confirmButton = {
                TextButton(onClick = {
                    state.selectedDateMillis?.let { onChange(JsonPrimitive(millisDay(it).toString())) }
                    picking = false
                }) { Text(stringResource(R.string.docs_db_done)) }
            },
            dismissButton = { TextButton(onClick = { picking = false }) { Text(stringResource(R.string.common_cancel)) } },
        ) { DatePicker(state) }
    }
}

/** A relation condition's row: its title (a row I cannot read: 「アクセスできないページ」), chosen from the readable rows. */
@Composable
private fun RelationValue(session: DatabaseSession, cond: DbCond, prop: DbProperty, onChange: (DbCond) -> Unit) {
    val id = WikiDb.string(cond.value)
    var picking by remember { mutableStateOf(false) }
    var known by remember { mutableStateOf<Map<String, DbRowRef>>(emptyMap()) }
    val label = when {
        id == null -> stringResource(R.string.docs_db_find_row)
        id.startsWith("restricted:") -> stringResource(R.string.docs_db_hidden_rows)
        else -> (known[id] ?: session.refs[id])?.title?.ifBlank { null } ?: stringResource(R.string.docs_untitled)
    }
    AssistChip(onClick = { picking = true }, label = { Text(label, maxLines = 1, overflow = TextOverflow.Ellipsis) }, trailingIcon = { Icon(Icons.Outlined.ArrowDropDown, null, Modifier.size(18.dp)) })
    if (picking) {
        var q by remember { mutableStateOf("") }
        var found by remember { mutableStateOf<List<DbRowRef>?>(null) }
        LaunchedEffect(q) {
            delay(250)
            found = runCatching { session.relationCandidates(prop.id, q) }.getOrNull().orEmpty()
        }
        AlertDialog(
            onDismissRequest = { picking = false },
            title = { Text(DbUi.propName(prop)) },
            text = {
                Column {
                    OutlinedTextField(q, { q = it }, singleLine = true, modifier = Modifier.fillMaxWidth(), placeholder = { Text(stringResource(R.string.docs_db_find_row)) })
                    Column(Modifier.verticalScroll(rememberScrollState()).padding(top = 6.dp)) {
                        val list = found
                        if (list != null && list.isEmpty()) Text(stringResource(R.string.docs_db_no_rows_found), color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(8.dp))
                        list.orEmpty().forEach { ref ->
                            Text(
                                (ref.icon?.let { "$it " } ?: "") + ref.title.ifBlank { stringResource(R.string.docs_untitled) },
                                maxLines = 1, overflow = TextOverflow.Ellipsis,
                                modifier = Modifier.fillMaxWidth().clickable {
                                    known = known + (ref.id to ref)
                                    onChange(cond.copy(value = JsonPrimitive(ref.id)))
                                    picking = false
                                }.heightIn(min = 44.dp).padding(vertical = 12.dp),
                            )
                        }
                    }
                }
            },
            confirmButton = {},
            dismissButton = { TextButton(onClick = { picking = false }) { Text(stringResource(R.string.common_cancel)) } },
        )
    }
}

// --- the sort ----------------------------------------------------------------------------------------------------

@Composable
private fun DbSortSheet(session: DatabaseSession, onDismiss: () -> Unit) {
    val sessionVersion by session.version.collectAsState()
    val database = session.database ?: return
    val draft = remember(sessionVersion) { session.shownDraft }
    val props = remember(database) { WikiDbQuery.sortable(database.properties) }
    val byId = remember(database) { database.properties.associateBy { it.id } }
    fun setSort(next: List<DbSortKey>) = session.setDraft(draft.copy(sort = next))
    DocSheet(stringResource(R.string.docs_db_sort), WikiDb.viewName(session.view ?: return, DbUi.viewWords()), onDismiss) {
        Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            if (draft.sort.isEmpty()) Text(stringResource(R.string.docs_db_no_sort), color = MaterialTheme.colorScheme.onSurfaceVariant)
            draft.sort.forEachIndexed { index, key ->
                Row(verticalAlignment = Alignment.CenterVertically) {
                    FlowRow(Modifier.weight(1f), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        val taken = draft.sort.map { it.propId }.toSet()
                        MenuButton(byId[key.propId]?.let { DbUi.propName(it) } ?: key.propId, props.filter { it.id == key.propId || it.id !in taken }, { DbUi.propName(it) }) { prop ->
                            setSort(draft.sort.toMutableList().also { it[index] = key.copy(propId = prop.id) })
                        }
                        SingleChoiceSegmentedButtonRow {
                            listOf("asc" to stringResource(R.string.docs_db_asc), "desc" to stringResource(R.string.docs_db_desc)).forEachIndexed { i, (direction, label) ->
                                SegmentedButton(
                                    selected = key.direction == direction, shape = SegmentedButtonDefaults.itemShape(i, 2), icon = {},
                                    onClick = { setSort(draft.sort.toMutableList().also { it[index] = key.copy(direction = direction) }) },
                                ) { Text(label, style = MaterialTheme.typography.labelMedium) }
                            }
                        }
                    }
                    IconButton(onClick = { setSort(draft.sort.filterIndexed { i, _ -> i != index }) }) {
                        Icon(Icons.Outlined.Close, contentDescription = stringResource(R.string.docs_db_remove_sort))
                    }
                }
            }
            val free = props.filter { prop -> draft.sort.none { it.propId == prop.id } }
            if (draft.sort.size < WikiDbQuery.MAX_SORTS && free.isNotEmpty()) {
                TextButton(onClick = { setSort(draft.sort + DbSortKey(free.first().id, "asc")) }) {
                    Icon(Icons.Outlined.Add, null, Modifier.size(16.dp))
                    Spacer(Modifier.width(4.dp))
                    Text(stringResource(R.string.docs_db_add_sort))
                }
            }
            Text(stringResource(R.string.docs_db_not_saved), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}
