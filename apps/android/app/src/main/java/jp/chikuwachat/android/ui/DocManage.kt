package jp.chikuwachat.android.ui

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.isSystemInDarkTheme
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
import androidx.compose.foundation.layout.systemBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.ArrowForward
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material.icons.outlined.DeleteForever
import androidx.compose.material.icons.outlined.Groups
import androidx.compose.material.icons.outlined.Info
import androidx.compose.material.icons.outlined.Restore
import androidx.compose.material.icons.outlined.Search
import androidx.compose.material.icons.outlined.VerticalAlignTop
import androidx.compose.material.icons.outlined.Warning
import androidx.compose.material.icons.outlined.Workspaces
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.compose.ui.window.DialogWindowProvider
import androidx.core.view.WindowCompat
import jp.chikuwachat.android.L10n
import jp.chikuwachat.android.R
import jp.chikuwachat.android.api.GroupOut
import jp.chikuwachat.android.api.PageActivityItem
import jp.chikuwachat.android.api.PageCrumb
import jp.chikuwachat.android.api.PageInfoOut
import jp.chikuwachat.android.api.PageItem
import jp.chikuwachat.android.api.UserPublic
import jp.chikuwachat.android.api.WikiAccessChange
import jp.chikuwachat.android.api.WikiAccessOut
import jp.chikuwachat.android.api.WikiEffectiveGrant
import jp.chikuwachat.android.app.AppController
import jp.chikuwachat.android.sync.MoveDecision
import jp.chikuwachat.android.sync.MoveTarget
import jp.chikuwachat.android.sync.WikiManage
import kotlinx.coroutines.launch
import java.text.BreakIterator
import java.util.Locale

/*
 * M225 (docs/WIKI.md §34.3-7, §34.6 U7): a page's ⋯ beyond its text on the phone — 「移動先…」 (the desktop's dialog:
 * a search over the pages I can edit with where they are, 「最上位」; the server's dry run, and a confirmation only when
 * someone's access would change), 「共有」 (who has access, inherited or the page's own, at which level — changed on a
 * computer), 「ページの情報」 (M224's counts, dates, editors and record), and the Docs trash (戻す; an administrator's
 * 完全に削除). Each is a full-screen sheet or a dialog over the page.
 */

/** A full-screen sheet with × and a title (the history screen's frame), its content below a divider. */
@Composable
fun DocSheet(title: String, subtitle: String?, onDismiss: () -> Unit, content: @Composable () -> Unit) {
    Dialog(onDismissRequest = onDismiss, properties = DialogProperties(usePlatformDefaultWidth = false, decorFitsSystemWindows = false)) {
        val window = LocalView.current
        val lightBars = !isSystemInDarkTheme()
        SideEffect {
            (window.parent as? DialogWindowProvider)?.window?.let { w ->
                WindowCompat.getInsetsController(w, window).apply {
                    isAppearanceLightStatusBars = lightBars
                    isAppearanceLightNavigationBars = lightBars
                }
            }
        }
        Surface(Modifier.fillMaxSize()) {
            Column(Modifier.fillMaxSize().systemBarsPadding()) {
                Row(Modifier.fillMaxWidth().padding(horizontal = 4.dp, vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                    IconButton(onClick = onDismiss) { Icon(Icons.Outlined.Close, contentDescription = stringResource(R.string.common_close)) }
                    Column(Modifier.weight(1f)) {
                        Text(title, style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.semantics { heading() })
                        if (subtitle != null) Text(subtitle, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 2, overflow = TextOverflow.Ellipsis)
                    }
                }
                HorizontalDivider()
                Box(Modifier.fillMaxSize()) { content() }
            }
        }
    }
}

// --- page info (M224 on the phone) ----------------------------------------------------------------------------------

object PageInfoText {
    /**
     * The text of a body as a reader sees it (the desktop's `readingText`): mentions by name, no task markers, boxes,
     * container lines, `[[toc]]` or Markdown signs — the reader's pieces of text and the code, one per line.
     */
    fun readingText(body: String, users: Map<String, UserPublic>, groups: Map<String, GroupOut>): String {
        val named = Mentions.toNames(CanvasMarkers.strip(body), users, groups)
        val blocks = parseBlocks(named, canvas = true)
        val out = ArrayList<String>()
        fun walk(block: BodyBlock) {
            when (block) {
                is BodyBlock.CodeBlock -> out.add(block.text)
                is BodyBlock.Quote -> block.blocks.forEach(::walk)
                is BodyBlock.Callout -> block.blocks.forEach(::walk)
                is BodyBlock.Toggle -> {
                    if (block.title.isNotEmpty()) out.add(visibleText(block.title))
                    block.blocks.forEach(::walk)
                }
                else -> PageFind.units(listOf(block)).forEach { out.add(visibleText(it.tokens)) }
            }
        }
        blocks.forEach(::walk)
        return out.filter { it.isNotBlank() }.joinToString("\n")
    }

    /**
     * Characters (what shows as one, without spaces and line breaks) and words (the platform's word breaks: a Japanese
     * sentence by its dictionary on Android, English by spaces; a word has a letter or a digit).
     */
    fun counts(text: String, locale: Locale = Locale.JAPANESE): Pair<Int, Int> {
        var chars = 0
        val graphemes = BreakIterator.getCharacterInstance(locale).apply { setText(text) }
        var start = graphemes.first()
        var end = graphemes.next()
        while (end != BreakIterator.DONE) {
            if (text.substring(start, end).isNotBlank()) chars++
            start = end
            end = graphemes.next()
        }
        var words = 0
        val breaks = BreakIterator.getWordInstance(locale).apply { setText(text) }
        start = breaks.first()
        end = breaks.next()
        while (end != BreakIterator.DONE) {
            if (text.substring(start, end).any { it.isLetterOrDigit() }) words++
            start = end
            end = breaks.next()
        }
        return chars to words
    }

    /** Where a page was or went: 「最上位」, 「…」 (a page I cannot read now) or its title. */
    fun placeName(crumb: PageCrumb?): String = when {
        crumb == null -> L10n.str(R.string.docs_activity_top_level)
        !crumb.readable -> "…"
        else -> crumb.title.orEmpty().ifBlank { L10n.str(R.string.docs_untitled) }
    }

    /** One entry of 「ページの記録」 as a sentence (the desktop's `activityText`). */
    fun activityText(item: PageActivityItem, nameOf: (String?) -> String): String {
        val who = nameOf(item.actorId)
        return when (item.kind) {
            "created" -> L10n.str(R.string.docs_activity_created, who)
            "edited" -> if (item.count > 1) L10n.str(R.string.docs_activity_edited_many, who, item.count) else L10n.str(R.string.docs_activity_edited, who)
            "imported" -> L10n.str(R.string.docs_activity_imported, who)
            "version_restored" -> L10n.str(R.string.docs_activity_version_restored, who)
            "revision_erased" -> L10n.str(R.string.docs_activity_revision_erased, who)
            "renamed" -> L10n.str(
                R.string.docs_activity_renamed, who,
                item.titleBefore.orEmpty().ifBlank { L10n.str(R.string.docs_untitled) }, item.titleAfter.orEmpty().ifBlank { L10n.str(R.string.docs_untitled) },
            )
            "icon_changed" -> L10n.str(R.string.docs_activity_icon_changed, who)
            "moved" -> L10n.str(R.string.docs_activity_moved, who, placeName(item.fromParent), placeName(item.toParent))
            "trashed" -> if (item.count > 1) L10n.str(R.string.docs_activity_trashed_many, who, item.count) else L10n.str(R.string.docs_activity_trashed, who)
            "restored" -> L10n.str(R.string.docs_activity_restored, who)
            "locked" -> L10n.str(R.string.docs_activity_locked, who)
            "unlocked" -> L10n.str(R.string.docs_activity_unlocked, who)
            "access_changed" -> L10n.str(R.string.docs_activity_access_changed, who)
            "schema_changed" -> L10n.str(R.string.docs_activity_schema_changed, who)
            "view_changed" -> L10n.str(R.string.docs_activity_view_changed, who)
            else -> who
        }
    }
}

/** ⋯ 「ページの情報」: the counts of the text on screen, GET …/info's numbers and dates, the editors and 「ページの記録」. */
@Composable
fun PageInfoDialog(controller: AppController, pageId: String, title: String, body: String, onDismiss: () -> Unit) {
    val store = controller.store
    val version by store.version.collectAsState()
    val nameOf = { id: String? -> id?.let { store.users[it]?.displayName } ?: L10n.str(R.string.common_member) }
    val counts = remember(body, version) { PageInfoText.counts(PageInfoText.readingText(body, store.users, store.groups), L10n.locale) }
    var info by remember(pageId) { mutableStateOf<Result<PageInfoOut>?>(null) }
    var items by remember(pageId) { mutableStateOf<List<PageActivityItem>?>(null) }
    var cursor by remember(pageId) { mutableStateOf<String?>(null) }
    var loadingMore by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    LaunchedEffect(pageId) { info = controller.wikiPageInfo(pageId) }
    LaunchedEffect(pageId) {
        val page = controller.wikiPageActivity(pageId)
        items = page?.items.orEmpty()
        cursor = page?.nextCursor
    }
    val loaded = info?.getOrNull()
    DocSheet(stringResource(R.string.docs_info_menu), title.ifBlank { stringResource(R.string.docs_untitled) }, onDismiss) {
        LazyColumn(Modifier.fillMaxSize(), contentPadding = androidx.compose.foundation.layout.PaddingValues(16.dp)) {
            item(key = "stats") {
                FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    InfoStat(stringResource(R.string.docs_info_chars), Timeline.group3(counts.first))
                    InfoStat(stringResource(R.string.docs_info_words), Timeline.group3(counts.second))
                    InfoStat(stringResource(R.string.docs_info_versions), loaded?.let { Timeline.group3(it.versions) } ?: "—")
                    InfoStat(stringResource(R.string.docs_info_backlinks), loaded?.let { Timeline.group3(it.backlinks) } ?: "—")
                    InfoStat(stringResource(R.string.docs_info_children), loaded?.let { Timeline.group3(it.children) } ?: "—")
                    InfoStat(
                        stringResource(R.string.docs_info_views, loaded?.views?.days ?: 30),
                        loaded?.let { stringResource(R.string.docs_info_views_value, Timeline.group3(it.views.viewers), Timeline.group3(it.views.views)) } ?: "—",
                    )
                }
                Text(
                    stringResource(R.string.docs_info_counts_note) + " · " + stringResource(R.string.docs_info_views_note),
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = 6.dp),
                )
                if (info?.isFailure == true) Text(stringResource(R.string.docs_info_load_failed), color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = 8.dp))
            }
            if (loaded != null) {
                item(key = "dates") {
                    Column(Modifier.padding(top = 16.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                        InfoLine(stringResource(R.string.docs_info_created), stringResource(R.string.docs_info_by_when, nameOf(loaded.createdBy), YouSettings.lastUsedLabel(loaded.createdAt)))
                        InfoLine(stringResource(R.string.docs_info_updated), stringResource(R.string.docs_info_by_when, nameOf(loaded.updatedBy), YouSettings.lastUsedLabel(loaded.updatedAt)))
                    }
                }
                if (loaded.editors.isNotEmpty()) {
                    item(key = "editors-h") { InfoHeading(stringResource(R.string.docs_info_editors)) }
                    items(loaded.editors, key = { "ed:" + it.userId }) { editor ->
                        Row(Modifier.fillMaxWidth().padding(vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                            Avatar(editor.userId, nameOf(editor.userId), size = 24.dp)
                            Spacer(Modifier.width(8.dp))
                            Text(nameOf(editor.userId), style = MaterialTheme.typography.bodyMedium, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
                            Text(
                                pluralStringResource(R.plurals.docs_info_editor_versions, editor.versions, editor.versions, YouSettings.lastUsedLabel(editor.lastEditedAt)),
                                style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                        }
                    }
                }
            }
            item(key = "activity-h") { InfoHeading(stringResource(R.string.docs_info_activity)) }
            val shown = items
            if (shown == null) item(key = "activity-loading") { Text(stringResource(R.string.common_loading), color = MaterialTheme.colorScheme.onSurfaceVariant) }
            else items(shown.withIndex().toList(), key = { "act:" + it.index }) { (_, item) ->
                Row(Modifier.fillMaxWidth().padding(vertical = 4.dp), verticalAlignment = Alignment.Top) {
                    Box(Modifier.padding(top = 7.dp).size(6.dp).background(MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.5f), RoundedCornerShape(3.dp)))
                    Spacer(Modifier.width(8.dp))
                    Column(Modifier.weight(1f)) {
                        Text(PageInfoText.activityText(item, nameOf), style = MaterialTheme.typography.bodyMedium)
                        if (item.kind == "icon_changed") {
                            Text(
                                (item.iconBefore ?: "—") + "  →  " + (item.iconAfter ?: "—"),
                                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                        }
                    }
                    Text(YouSettings.lastUsedLabel(item.at), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(start = 8.dp))
                }
            }
            if (cursor != null) item(key = "activity-more") {
                OutlinedButton(enabled = !loadingMore, onClick = {
                    loadingMore = true
                    scope.launch {
                        val page = controller.wikiPageActivity(pageId, cursor)
                        loadingMore = false
                        if (page != null) {
                            items = items.orEmpty() + page.items
                            cursor = page.nextCursor
                        }
                    }
                }, modifier = Modifier.padding(top = 8.dp)) { Text(stringResource(R.string.docs_info_more)) }
            }
        }
    }
}

@Composable
private fun InfoStat(label: String, value: String) {
    Column(
        Modifier.widthIn(min = 96.dp).background(MaterialTheme.colorScheme.surfaceVariant.copy(alpha = 0.5f), RoundedCornerShape(8.dp)).padding(horizontal = 12.dp, vertical = 8.dp),
    ) {
        Text(label, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1)
        Text(value, style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold, maxLines = 1)
    }
}

@Composable
private fun InfoLine(label: String, value: String) {
    Row {
        Text(label, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.width(88.dp))
        Text(value, style = MaterialTheme.typography.bodyMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
    }
}

@Composable
private fun InfoHeading(text: String) {
    Text(
        text, style = MaterialTheme.typography.labelLarge, fontWeight = FontWeight.SemiBold, color = MaterialTheme.colorScheme.onSurfaceVariant,
        modifier = Modifier.padding(top = 20.dp, bottom = 4.dp).semantics { heading() },
    )
}

// --- sharing (read only) ----------------------------------------------------------------------------------------------

/** Whoever an entry is for: everyone, a group, a person. */
fun principalName(controller: AppController, type: String, id: String?): String = when (type) {
    "workspace" -> L10n.str(R.string.docs_everyone)
    "group" -> id?.let { controller.store.groups[it]?.name } ?: L10n.str(R.string.docs_unknown_group)
    else -> id?.let { controller.store.users[it]?.displayName } ?: L10n.str(R.string.common_member)
}

/** A level as a word, 「なし」 for none. */
fun levelWord(level: String?): String = if (level == null) L10n.str(R.string.docs_level_none) else DocsText.level(level)

@Composable
private fun PrincipalMark(controller: AppController, type: String, id: String?) {
    if (type == "user" && id != null) Avatar(id, principalName(controller, type, id), size = 28.dp)
    else Box(Modifier.size(28.dp).background(MaterialTheme.colorScheme.secondaryContainer, RoundedCornerShape(7.dp)), contentAlignment = Alignment.Center) {
        Icon(if (type == "workspace") Icons.Outlined.Workspaces else Icons.Outlined.Groups, null, tint = MaterialTheme.colorScheme.onSecondaryContainer, modifier = Modifier.size(16.dp))
    }
}

/**
 * ⋯ 「共有」 (U7): who has access, as the desktop's share dialog lists it (everyone, groups, people; stronger first) with
 * where an entry comes from (「〇〇から」, 「上位のページから」, or this page's own) and its level. Read only: the
 * sharing is changed on a computer.
 */
@Composable
fun ShareViewDialog(controller: AppController, pageId: String, title: String, onDismiss: () -> Unit) {
    val store = controller.store
    val version by store.version.collectAsState()
    var access by remember(pageId) { mutableStateOf<Result<WikiAccessOut>?>(null) }
    var tries by remember { mutableStateOf(0) }
    LaunchedEffect(pageId, tries) { access = controller.wikiAccess(pageId) }
    val loaded = access?.getOrNull()
    val entries = remember(loaded, version) {
        loaded?.let { a -> WikiManage.sortedEntries(a.effective) { principalName(controller, it.principalType, it.principalId) } }.orEmpty()
    }
    DocSheet(stringResource(R.string.docs_share_title, title.ifBlank { stringResource(R.string.docs_untitled) }), null, onDismiss) {
        when {
            access == null -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { CircularProgressIndicator(Modifier.size(24.dp), strokeWidth = 2.dp) }
            loaded == null -> CanvasEmpty(stringResource(R.string.docs_share_load_failed), access?.exceptionOrNull()?.let { controller.describe(it) }) {
                Button(onClick = { tries++ }) { Text(stringResource(R.string.common_reload)) }
            }
            else -> LazyColumn(Modifier.fillMaxSize(), contentPadding = androidx.compose.foundation.layout.PaddingValues(16.dp)) {
                item(key = "note") {
                    Row(
                        Modifier.fillMaxWidth().background(MaterialTheme.colorScheme.surfaceVariant, RoundedCornerShape(8.dp)).padding(12.dp),
                        verticalAlignment = Alignment.Top,
                    ) {
                        Icon(Icons.Outlined.Info, null, tint = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.size(18.dp))
                        Spacer(Modifier.width(8.dp))
                        Text(stringResource(R.string.docs_share_computer_note), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                    Text(
                        stringResource(R.string.docs_level, DocsText.level(loaded.myLevel)) + " · " +
                            stringResource(if (loaded.inheritAccess) R.string.docs_share_inheriting else R.string.docs_share_not_inheriting),
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = 12.dp),
                    )
                    InfoHeading(stringResource(R.string.docs_share_list))
                }
                items(entries, key = { WikiManage.principalKey(it.principalType, it.principalId) }) { entry -> ShareRow(controller, entry) }
                item(key = "guest") {
                    Text(stringResource(R.string.docs_share_guest_note), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = 12.dp))
                    TextButton(onClick = { controller.copyPageLink(pageId) }, modifier = Modifier.padding(top = 4.dp)) { Text(stringResource(R.string.docs_copy_link)) }
                }
            }
        }
    }
}

@Composable
private fun ShareRow(controller: AppController, entry: WikiEffectiveGrant) {
    val guest = entry.principalType == "user" && entry.principalId?.let { controller.store.users[it]?.role } == "guest"
    Row(Modifier.fillMaxWidth().heightIn(min = 48.dp).padding(vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
        PrincipalMark(controller, entry.principalType, entry.principalId)
        Spacer(Modifier.width(10.dp))
        Column(Modifier.weight(1f)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(principalName(controller, entry.principalType, entry.principalId), style = MaterialTheme.typography.bodyMedium, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f, fill = false))
                if (guest) {
                    Spacer(Modifier.width(6.dp))
                    Surface(shape = RoundedCornerShape(4.dp), color = MaterialTheme.colorScheme.tertiaryContainer) {
                        Text(stringResource(R.string.docs_share_guest), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onTertiaryContainer, modifier = Modifier.padding(horizontal = 6.dp, vertical = 1.dp))
                    }
                }
            }
            Text(
                when {
                    !entry.inherited -> stringResource(R.string.docs_share_own)
                    entry.sourceTitle != null -> stringResource(R.string.docs_share_from, entry.sourceTitle.ifBlank { stringResource(R.string.docs_untitled) })
                    else -> stringResource(R.string.docs_share_from_above)
                },
                style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis,
            )
        }
        Text(DocsText.level(entry.level), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

// --- move ---------------------------------------------------------------------------------------------------------

/**
 * ⋯ 「移動先…」 (U7): the search box over the pages I can move this one under and 「最上位」, then the server's dry run;
 * a move that changes nobody's access goes at once, else [MoveConfirmDialog] asks.
 */
@Composable
fun MoveFlow(controller: AppController, page: PageItem, onDismiss: () -> Unit) {
    var asking by remember(page.id) { mutableStateOf<Pair<MoveTarget, MoveDecision.Confirm>?>(null) }
    var busy by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    val pending = asking
    if (pending != null) {
        MoveConfirmDialog(controller, page, pending.first, pending.second, onDismiss = onDismiss)
        return
    }
    MoveToDialog(controller, page, busy, onDismiss) { target ->
        busy = true
        scope.launch {
            val dry = controller.moveWikiPageDryRun(page.id, target)
            if (dry == null) {
                busy = false
                return@launch
            }
            when (val decision = WikiManage.decide(dry)) {
                MoveDecision.MoveNow -> {
                    controller.moveWikiPage(page.id, target, keepAccess = false)
                    busy = false
                    onDismiss()
                }
                is MoveDecision.Confirm -> {
                    busy = false
                    asking = target to decision
                }
            }
        }
    }
}

@Composable
private fun MoveToDialog(controller: AppController, page: PageItem, busy: Boolean, onDismiss: () -> Unit, onPick: (MoveTarget) -> Unit) {
    val hub = controller.wiki
    val wikiVersion = hub?.version?.collectAsState()?.value ?: 0
    val store = controller.store
    val version by store.version.collectAsState()
    var q by rememberSaveable(page.id) { mutableStateOf("") }
    val pages = remember(wikiVersion) { hub?.pages.orEmpty() }
    val found = remember(pages, page.id, q) { WikiManage.targets(pages, page.id, q) }
    val top = WikiManage.offersTopLevel(pages, page.id, store.me?.role, q)
    DocSheet(stringResource(R.string.docs_move_to_title, page.title.ifBlank { stringResource(R.string.docs_untitled) }), null, onDismiss) {
        Column(Modifier.fillMaxSize()) {
            OutlinedTextField(
                q, { q = it.take(200) }, singleLine = true, enabled = !busy,
                leadingIcon = { Icon(Icons.Outlined.Search, null) },
                placeholder = { Text(stringResource(R.string.docs_move_to_search)) },
                keyboardOptions = KeyboardOptions.Default,
                modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp),
            )
            if (busy) Box(Modifier.fillMaxWidth().padding(8.dp), contentAlignment = Alignment.Center) { CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp) }
            LazyColumn(Modifier.fillMaxSize()) {
                if (top) item(key = "top") {
                    MoveRow(enabled = !busy, onClick = { onPick(WikiManage.endOf(pages, page.id, null)) }, icon = {
                        Icon(Icons.Outlined.VerticalAlignTop, null, tint = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.size(20.dp))
                    }) {
                        Text(stringResource(R.string.docs_move_to_top), style = MaterialTheme.typography.bodyLarge, fontWeight = FontWeight.Medium)
                        Text(stringResource(R.string.docs_move_to_top_hint), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                }
                if (found.isEmpty() && !top) item(key = "none") {
                    Text(stringResource(R.string.docs_move_to_empty), color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(16.dp))
                }
                items(found, key = { it.page.id }) { choice ->
                    MoveRow(enabled = !busy, onClick = { onPick(WikiManage.endOf(pages, page.id, choice.page.id)) }, icon = null) {
                        PageTitleText(controller, version, choice.page.icon, choice.page.title, MaterialTheme.typography.bodyLarge, kind = choice.page.kind)
                        if (choice.path.isNotEmpty()) {
                            Text(
                                choice.path.joinToString(" / ") { it.ifBlank { L10n.str(R.string.docs_untitled) } },
                                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis,
                            )
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun MoveRow(enabled: Boolean, onClick: () -> Unit, icon: (@Composable () -> Unit)?, content: @Composable () -> Unit) {
    Row(
        Modifier.fillMaxWidth().clickable(enabled = enabled, role = Role.Button, onClick = onClick).heightIn(min = 52.dp).padding(horizontal = 16.dp, vertical = 6.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (icon != null) {
            icon()
            Spacer(Modifier.width(12.dp))
        }
        Column(Modifier.weight(1f)) { content() }
    }
}

/** Who gains and who loses access, and how to move: take the new place's sharing (usual) or keep today's (keep_access). */
@Composable
fun MoveConfirmDialog(controller: AppController, page: PageItem, target: MoveTarget, decision: MoveDecision.Confirm, onDismiss: () -> Unit) {
    val hub = controller.wiki
    var keep by remember { mutableStateOf(decision.managerLost) }
    var busy by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    val destination = target.parentId?.let { id -> hub?.pages?.get(id)?.title?.ifBlank { null } ?: L10n.str(R.string.docs_untitled) }
        ?: stringResource(R.string.docs_move_to_top)
    AlertDialog(
        onDismissRequest = { if (!busy) onDismiss() },
        title = { Text(stringResource(R.string.docs_move_title, page.title.ifBlank { stringResource(R.string.docs_untitled) })) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(stringResource(R.string.docs_move_description, destination), style = MaterialTheme.typography.bodyMedium)
                if (decision.gains.isNotEmpty()) ChangeList(controller, stringResource(R.string.docs_move_gains), decision.gains)
                if (decision.losses.isNotEmpty()) ChangeList(controller, stringResource(R.string.docs_move_losses), decision.losses)
                if (decision.managerLost) {
                    Row(Modifier.background(MaterialTheme.colorScheme.errorContainer, RoundedCornerShape(8.dp)).padding(10.dp)) {
                        Icon(Icons.Outlined.Warning, null, tint = MaterialTheme.colorScheme.onErrorContainer, modifier = Modifier.size(18.dp))
                        Spacer(Modifier.width(8.dp))
                        Text(stringResource(R.string.docs_move_manager_lost), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onErrorContainer)
                    }
                }
                Text(stringResource(R.string.docs_move_how), style = MaterialTheme.typography.labelLarge, modifier = Modifier.padding(top = 4.dp))
                HowLine(!keep, enabled = !decision.managerLost && !busy, stringResource(R.string.docs_move_inherit), stringResource(R.string.docs_move_inherit_note)) { keep = false }
                HowLine(keep, enabled = !busy, stringResource(R.string.docs_move_keep), stringResource(R.string.docs_move_keep_note)) { keep = true }
            }
        },
        confirmButton = {
            TextButton(enabled = !busy, onClick = {
                busy = true
                scope.launch {
                    val ok = controller.moveWikiPage(page.id, target, keepAccess = keep)
                    busy = false
                    if (ok) onDismiss()
                }
            }) { if (busy) CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp) else Text(stringResource(R.string.docs_move_confirm)) }
        },
        dismissButton = { TextButton(enabled = !busy, onClick = onDismiss) { Text(stringResource(R.string.common_cancel)) } },
    )
}

@Composable
private fun ChangeList(controller: AppController, heading: String, changes: List<WikiAccessChange>) {
    Column {
        Text(heading, style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.onSurfaceVariant)
        changes.forEach { change ->
            Row(Modifier.fillMaxWidth().padding(vertical = 3.dp), verticalAlignment = Alignment.CenterVertically) {
                PrincipalMark(controller, change.principalType, change.principalId)
                Spacer(Modifier.width(8.dp))
                Text(principalName(controller, change.principalType, change.principalId), style = MaterialTheme.typography.bodyMedium, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
                Text(levelWord(change.before), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                Icon(Icons.AutoMirrored.Outlined.ArrowForward, null, tint = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.size(12.dp).padding(horizontal = 1.dp))
                Text(levelWord(change.after), style = MaterialTheme.typography.labelSmall, fontWeight = FontWeight.Medium)
            }
        }
    }
}

@Composable
private fun HowLine(selected: Boolean, enabled: Boolean, label: String, note: String, onSelect: () -> Unit) {
    Row(
        Modifier.fillMaxWidth().selectable(selected, enabled = enabled, role = Role.RadioButton, onClick = onSelect).padding(vertical = 4.dp),
        verticalAlignment = Alignment.Top,
    ) {
        RadioButton(selected = selected, onClick = null, enabled = enabled, modifier = Modifier.padding(end = 8.dp))
        Column {
            Text(label, style = MaterialTheme.typography.bodyMedium, fontWeight = FontWeight.Medium, color = if (enabled) MaterialTheme.colorScheme.onSurface else MaterialTheme.colorScheme.onSurfaceVariant)
            Text(note, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

// --- trash --------------------------------------------------------------------------------------------------------

/** ⋯ 「ゴミ箱に移す」's question: the page and everything below it, 30 days to restore (a row: just the row). */
@Composable
fun TrashConfirmDialog(title: String, row: Boolean, busy: Boolean, onDismiss: () -> Unit, onConfirm: () -> Unit) {
    AlertDialog(
        onDismissRequest = { if (!busy) onDismiss() },
        title = { Text(stringResource(R.string.docs_trash_confirm_title)) },
        text = { if (!row) Text(stringResource(R.string.docs_trash_confirm_text, title.ifBlank { stringResource(R.string.docs_untitled) })) },
        confirmButton = {
            TextButton(enabled = !busy, onClick = onConfirm) {
                Text(stringResource(if (row) R.string.docs_trash_row else R.string.docs_trash_move), color = MaterialTheme.colorScheme.error)
            }
        },
        dismissButton = { TextButton(enabled = !busy, onClick = onDismiss) { Text(stringResource(R.string.common_cancel)) } },
    )
}

/**
 * The Docs trash (the tree's 「ゴミ箱」): the pages I may bring back (newest first), each with 「戻す」; an administrator
 * also 「完全に削除」 (asked first). A restored page opens.
 */
@Composable
fun DocsTrashDialog(controller: AppController, onDismiss: () -> Unit, onOpen: (String) -> Unit) {
    val store = controller.store
    val version by store.version.collectAsState()
    var rows by remember { mutableStateOf<Result<List<PageItem>>?>(null) }
    var tries by remember { mutableStateOf(0) }
    var busy by remember { mutableStateOf<String?>(null) }
    var purging by remember { mutableStateOf<PageItem?>(null) }
    val scope = rememberCoroutineScope()
    LaunchedEffect(tries) { rows = controller.wikiTrash() }
    val purge = WikiManage.canPurge(store.me?.role)
    BackHandler(enabled = purging != null) { purging = null }
    DocSheet(stringResource(R.string.docs_trash_title), stringResource(R.string.docs_trash_description), onDismiss) {
        val list = rows?.getOrNull()
        when {
            rows == null -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { CircularProgressIndicator(Modifier.size(24.dp), strokeWidth = 2.dp) }
            list == null -> CanvasEmpty(stringResource(R.string.common_couldnt_load_2), rows?.exceptionOrNull()?.let { controller.describe(it) }) {
                Button(onClick = { tries++ }) { Text(stringResource(R.string.common_reload)) }
            }
            list.isEmpty() -> CanvasEmpty(stringResource(R.string.docs_trash_empty), null)
            else -> LazyColumn(Modifier.fillMaxSize()) {
                trashItems(controller, version, list, busy, purge,
                    onRestore = { page ->
                        busy = page.id
                        scope.launch {
                            val restored = controller.restoreWikiPage(page.id, page.title)
                            busy = null
                            if (restored != null) {
                                rows = Result.success(list.filter { it.id != page.id })
                                onDismiss()
                                onOpen(restored.id)
                            }
                        }
                    },
                    onPurge = { purging = it },
                )
            }
        }
    }
    purging?.let { page ->
        AlertDialog(
            onDismissRequest = { if (busy == null) purging = null },
            title = { Text(stringResource(R.string.docs_trash_purge_title)) },
            text = { Text(stringResource(R.string.docs_trash_purge_note, page.title.ifBlank { stringResource(R.string.docs_untitled) })) },
            confirmButton = {
                TextButton(enabled = busy == null, onClick = {
                    busy = page.id
                    scope.launch {
                        val done = controller.purgeWikiPage(page.id)
                        busy = null
                        purging = null
                        if (done) rows = Result.success(rows?.getOrNull().orEmpty().filter { it.id != page.id })
                    }
                }) { Text(stringResource(R.string.docs_trash_purge), color = MaterialTheme.colorScheme.error) }
            },
            dismissButton = { TextButton(enabled = busy == null, onClick = { purging = null }) { Text(stringResource(R.string.common_cancel)) } },
        )
    }
}

private fun LazyListScope.trashItems(
    controller: AppController, version: Int, list: List<PageItem>, busy: String?, purge: Boolean,
    onRestore: (PageItem) -> Unit, onPurge: (PageItem) -> Unit,
) {
    items(list, key = { it.id }) { page ->
        Row(Modifier.fillMaxWidth().heightIn(min = 56.dp).padding(start = 16.dp, end = 8.dp, top = 4.dp, bottom = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                PageTitleText(controller, version, page.icon, page.title, MaterialTheme.typography.bodyLarge, kind = page.kind)
                Text(
                    stringResource(R.string.docs_trash_deleted_at, YouSettings.lastUsedLabel(page.deletedAt)),
                    style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            if (busy == page.id) CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
            else {
                TextButton(enabled = busy == null, onClick = { onRestore(page) }) {
                    Icon(Icons.Outlined.Restore, null, modifier = Modifier.size(16.dp))
                    Spacer(Modifier.width(4.dp))
                    Text(stringResource(R.string.docs_trash_restore))
                }
                if (purge) IconButton(enabled = busy == null, onClick = { onPurge(page) }) {
                    Icon(Icons.Outlined.DeleteForever, contentDescription = stringResource(R.string.docs_trash_purge), tint = MaterialTheme.colorScheme.error)
                }
            }
        }
        HorizontalDivider()
    }
}
