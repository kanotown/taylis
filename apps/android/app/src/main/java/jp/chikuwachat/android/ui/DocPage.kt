package jp.chikuwachat.android.ui

import android.os.SystemClock
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.ime
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.KeyboardArrowRight
import androidx.compose.material.icons.outlined.Add
import androidx.compose.material.icons.outlined.ContentCopy
import androidx.compose.material.icons.outlined.Description
import androidx.compose.material.icons.outlined.Edit
import androidx.compose.material.icons.outlined.FileCopy
import androidx.compose.material.icons.outlined.Link
import androidx.compose.material.icons.outlined.Lock
import androidx.compose.material.icons.outlined.LockOpen
import androidx.compose.material.icons.outlined.MoreVert
import androidx.compose.material.icons.outlined.NotificationsNone
import androidx.compose.material.icons.outlined.NotificationsOff
import androidx.compose.material.icons.outlined.Star
import androidx.compose.material.icons.outlined.StarOutline
import androidx.compose.material.icons.outlined.Refresh
import androidx.compose.material.icons.automirrored.outlined.DriveFileMove
import androidx.compose.material.icons.outlined.Delete
import androidx.compose.material.icons.outlined.EmojiEmotions
import androidx.compose.material.icons.outlined.Group
import androidx.compose.material.icons.outlined.HideImage
import androidx.compose.material.icons.outlined.History
import androidx.compose.material.icons.outlined.Info
import androidx.compose.material.icons.outlined.Search
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.VerticalDivider
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import jp.chikuwachat.android.L10n
import jp.chikuwachat.android.R
import jp.chikuwachat.android.api.PageCrumb
import jp.chikuwachat.android.api.PageItem
import jp.chikuwachat.android.api.PageOut
import jp.chikuwachat.android.app.AppController
import jp.chikuwachat.android.sync.CanvasSaveStatus
import jp.chikuwachat.android.sync.CanvasSaver
import jp.chikuwachat.android.sync.WikiHub
import jp.chikuwachat.android.sync.WikiLevels
import jp.chikuwachat.android.sync.WikiLinks
import jp.chikuwachat.android.sync.WikiLook
import jp.chikuwachat.android.sync.WikiManage
import jp.chikuwachat.android.sync.WikiPresenceState
import jp.chikuwachat.android.sync.WikiPageSource
import jp.chikuwachat.android.sync.WikiTree
import jp.chikuwachat.android.sync.DuplicateOutcome
import jp.chikuwachat.android.sync.PageTemplateChoice
import jp.chikuwachat.android.sync.TemplateBanner
import jp.chikuwachat.android.sync.WikiTemplates
import kotlinx.coroutines.launch

/*
 * M122 (docs/WIKI.md §7.4, §9.2): one page of 「ドキュメント」 on the phone — its breadcrumbs (an ancestor I cannot read is
 * 「…」), icon and title, the body drawn like a canvas (`page:` links with the pages' current titles, files, boxes that
 * tick), its subpages and the pages linking to it. Reading is the default; 「編集」 (edit / full only) is the canvas's
 * Markdown editor, its sections editable from their headings, saved by the canvas's loop on the /wiki endpoints
 * (autosave, merge, the conflict choices, offline copies). A view-only reader sees no edit controls and cannot tick.
 * M225 (§34.3-7, §34.6 U7): ⋯ also has the history (restore with edit, not locked), 「ページ内を検索」, 「ページの情報」,
 * 「共有」 (who has access — changed on a computer), 「移動先…」 and 「ゴミ箱に移す」 (full access, not locked), and the icon
 * (edit, not locked).
 */

/** As a canvas: from this width the editor and the preview (and the reading view and the outline) sit side by side. */
private val DOC_WIDE = 840.dp

/** From this width the bar is a single row. */
private val DOC_ONE_ROW = 600.dp

/** M153c: a keyboard that went this shortly before the screen was rebuilt (a rotation takes it down) comes back. */
private const val KEYBOARD_GONE_WITHIN_MS = 3_000L

/** What a reader may do on a page, from the level the server gave (the tree's when it knows the page, else the page's). */
data class PageRights(val edit: Boolean, val createChild: Boolean) {
    companion object {
        fun of(level: String?): PageRights = PageRights(WikiLevels.canEdit(level), WikiLevels.canCreateChild(level))
    }
}

object DocPageText {
    /** The breadcrumbs as shown: readable ancestors by title, the others 「…」 (never their titles). */
    fun crumbs(crumbs: List<PageCrumb>): List<Pair<String?, String>> =
        crumbs.map { crumb -> if (crumb.readable && crumb.id != null) crumb.id to ((crumb.icon?.let { "$it " } ?: "") + crumb.title.orEmpty().ifBlank { L10n.str(R.string.docs_untitled) }) else null to "…" }

    /**
     * The level the screen goes by: the tree's (the feed keeps it current, sharing changes come there) when it has the
     * page, else the page's own answer.
     */
    fun level(tree: PageItem?, page: PageOut?): String? = tree?.myLevel ?: page?.myLevel

    /** M157: the page's look and lock from the open page or the tree's row, whichever the server changed last (metaSeq). */
    fun look(page: PageOut?, tree: PageItem?): PageItem? {
        val fromPage = page?.item ?: return tree
        return if (tree != null && tree.metaSeq > fromPage.metaSeq) tree else fromPage
    }

    /** The subpages: the tree's when it knows them (current, ordered), else the page's answer (ordered the same way). */
    fun children(pages: Map<String, PageItem>, page: PageOut?, pageId: String): List<PageItem> {
        val fromTree = pages.values.filter { it.parentId == pageId && it.kind != "row" }
        if (fromTree.isNotEmpty() || pages.containsKey(pageId)) return fromTree.sortedWith(WikiTree.order)
        return page?.children.orEmpty().sortedWith(WikiTree.order)
    }

    /**
     * M238 (MOBILE_UI.md §33.9): the reader's block keys — a block's own source lines (and how many blocks with the same
     * lines come before it), so a block keeps its key when others are written, removed or ticked above it. The reader
     * was keyed by index: a block added above the one being read (someone else's edit, live) moved the text under the
     * reader by that block.
     */
    fun blockKeys(text: String, spans: List<BlockSpan>): List<String> {
        val lines = text.replace("\r\n", "\n").replace('\r', '\n').split("\n")
        val seen = HashMap<String, Int>()
        return spans.map { span ->
            val source = lines.subList(span.start.coerceIn(0, lines.size), span.end.coerceIn(span.start.coerceIn(0, lines.size), lines.size)).joinToString("\n")
            val base = "b:${source.length}:${source.hashCode()}"
            val n = seen.merge(base, 1, Int::plus)!! - 1
            if (n == 0) base else "$base#$n"
        }
    }

    /** M238: the reader list's keys in its order (the title, the blocks, the subpages and the backlinks; not what follows). */
    fun readerKeys(blockKeys: List<String>, children: Boolean, backlinks: Boolean): List<String> =
        listOf(TITLE_KEY) + blockKeys + listOfNotNull(CHILDREN_KEY.takeIf { children }, BACKLINKS_KEY.takeIf { backlinks })

    const val TITLE_KEY = "title"
    const val CHILDREN_KEY = "children"
    const val BACKLINKS_KEY = "backlinks"
}

/** Holds the page's save loop while it is on screen; letting go saves what is typed. */
@Composable
fun DocPagePane(
    controller: AppController,
    pageId: String,
    onOpenPage: (String) -> Unit,
    onOpenCrumb: (String) -> Unit,
    /** M225: the page went to the trash from here — the screen closes (null: it stays, saying the page is gone). */
    onClose: (() -> Unit)? = null,
) {
    val hub = controller.wiki ?: return CanvasEmpty(stringResource(R.string.common_loading), null, loading = true)
    var held by remember(pageId) { mutableStateOf<Pair<CanvasSaver, WikiPageSource>?>(null) }
    DisposableEffect(hub, pageId) {
        val (saver, source, release) = hub.hold(pageId)
        held = if (saver != null && source != null) saver to source else null
        hub.visited(pageId) // M224: first in 「最近」 at once (the server writes the visit as it reads the page)
        onDispose { release() }
    }
    val (saver, source) = held ?: return CanvasEmpty(stringResource(R.string.common_loading), null, loading = true)
    DocPageView(controller, hub, pageId, saver, source, onOpenPage, onOpenCrumb, onClose)
}

@Composable
private fun DocPageView(
    controller: AppController, hub: WikiHub, pageId: String, saver: CanvasSaver, source: WikiPageSource,
    onOpenPage: (String) -> Unit, onOpenCrumb: (String) -> Unit, onClose: (() -> Unit)?,
) {
    val revision by saver.revision.collectAsState()
    val page by source.page.collectAsState()
    val wikiVersion by hub.version.collectAsState()
    val store = controller.store
    val version by store.version.collectAsState()
    val treeItem = remember(wikiVersion, pageId) { hub.pages[pageId] }
    val level = DocPageText.level(treeItem, page)
    val rights = PageRights.of(level)
    // M157 (WIKI.md §33): the page's cover, look and lock — the open page's or the tree's, whichever is newer (both follow
    // wiki.page.updated and the feed). A locked page never opens the editor and nothing in it changes here.
    val look = remember(page, treeItem) { DocPageText.look(page, treeItem) }
    val locked = look?.locked == true
    val canChange = WikiLook.canChange(level, locked)
    val status = saver.status
    var mode by rememberSaveable(pageId) { mutableStateOf(CanvasMode.VIEW) }
    var section by remember(pageId) { mutableStateOf<CanvasSections.Key?>(null) }
    var conflictOpen by remember(pageId) { mutableStateOf(true) }
    var renaming by remember(pageId) { mutableStateOf(false) }
    var creatingChild by remember(pageId) { mutableStateOf(false) }
    // M146: 「テンプレートから始める」, 「複製」's question about the top level, the banner's 「このテンプレートでページを作成」.
    var applyingTemplate by remember(pageId) { mutableStateOf(false) }
    var askTopLevel by remember(pageId) { mutableStateOf(false) }
    var usingTemplate by remember(pageId) { mutableStateOf(false) }
    // M153a / M153c (WIKI.md §30.5 / §30.7): the bundled 見たまま editor, on by default per device (MobileEditor.kt
    // WysiwygEditing); its WebView is warmed when the screen opens, so 「編集」 only loads the body. The page's
    // 「見たまま / Markdown」 switch keeps the caret's line (like Desktop's) and, M153c, the keyboard when it was up; a
    // WebView that failed leaves the Markdown editor.
    val wysiwygEnabled = controller.wysiwygEditing && rights.edit
    val host = if (wysiwygEnabled) rememberMobileEditorHost(controller, pageId) else null
    var wysiwyg by rememberSaveable(pageId) { mutableStateOf(!WysiwygEditing.prefersMarkdown(controller.prefs)) }
    var caretLine by remember(pageId) { mutableStateOf<Int?>(null) }
    val markdownCaret = remember(pageId) { EditorCaretLink() }
    val hostFailed = host?.failed
    LaunchedEffect(hostFailed) { if (hostFailed != null) controller.notice = L10n.str(R.string.docs_wysiwyg_failed) }
    val ime = WindowInsets.ime
    val density = LocalDensity.current
    val imeUp by remember(ime, density) { derivedStateOf { ime.getBottom(density) > 0 } }
    // M153c: the editor the switch opens brings the keyboard back when it was up.
    var keyboardOnSwitch by remember(pageId) { mutableStateOf(false) }
    // M153c: the 見たまま editor on screen (and the keyboard with it) as the screen's state was saved: a screen rebuilt
    // from it (a rotation) opens the editor on the caret's last line (EditorCarets) and with the keyboard as it was.
    var wysiwygShown by rememberSaveable(pageId) { mutableStateOf(false) }
    var wysiwygKeyboard by rememberSaveable(pageId) { mutableStateOf(false) }
    var keyboardGoneAt by rememberSaveable(pageId) { mutableLongStateOf(0L) }
    val restoring = remember(pageId) { wysiwygShown }
    var keyboardOnRestore by remember(pageId) {
        mutableStateOf(wysiwygShown && (wysiwygKeyboard || SystemClock.uptimeMillis() - keyboardGoneAt < KEYBOARD_GONE_WITHIN_MS))
    }
    fun changeMode(next: CanvasMode) {
        mode = next
        keyboardOnSwitch = false
        keyboardOnRestore = false
    }
    fun switchEditor(toWysiwyg: Boolean) {
        if (toWysiwyg == wysiwyg) return
        WysiwygEditing.writeChoice(controller.prefs, markdown = !toWysiwyg)
        keyboardOnSwitch = imeUp
        keyboardOnRestore = false
        if (toWysiwyg) {
            caretLine = markdownCaret.current()
            wysiwyg = true
            return
        }
        val session = host?.current
        if (session == null) {
            wysiwyg = false
            return
        }
        // The body as the editor holds it, and the caret's line, before the Markdown editor opens there.
        session.requestBody(flush = false) { line ->
            caretLine = line
            markdownCaret.initialLine = line
            wysiwyg = false
        }
    }
    LaunchedEffect(status) { if (status == CanvasSaveStatus.CONFLICT || status == CanvasSaveStatus.EXPIRED) conflictOpen = true }
    val loadError = saver.loadError?.takeIf { status != CanvasSaveStatus.GONE }
    val gone = status == CanvasSaveStatus.GONE
    val usable = status != CanvasSaveStatus.LOADING && !gone && loadError == null
    // M157 (§33.4): a lock that comes while editing takes the page back to reading (what was typed is saved first; a
    // save the lock refused stays here with 「本文をコピー」).
    val editing = canChange && mode == CanvasMode.EDIT && usable
    LaunchedEffect(locked) {
        if (locked && mode == CanvasMode.EDIT) changeMode(CanvasMode.VIEW)
        if (locked) section = null
    }
    // M153a: the bundled editor takes the page while editing in 見たまま (any width: it needs no preview beside it).
    val editorHost = if (editing && wysiwygEnabled && wysiwyg) host?.takeIf { it.failed == null } else null
    val keyboardWasUp = remember(pageId) { booleanArrayOf(false) }
    LaunchedEffect(editorHost != null, imeUp) {
        wysiwygShown = editorHost != null
        val up = editorHost != null && imeUp
        wysiwygKeyboard = up
        // A rotation may take the keyboard down before the screen's state is saved: when it went is kept too.
        if (keyboardWasUp[0] && !up) keyboardGoneAt = SystemClock.uptimeMillis()
        keyboardWasUp[0] = up
    }
    // M153c: landscape with the keyboard up: the bar gives its rows to the editor (they come back with the keyboard gone).
    val tight = editorHost != null && imeUp && editorCompactHeight()
    // WIKI.md §4.1: view may not even tick (no canvas-style 「チェックだけは誰でも」).
    val onToggle: ((Int, Boolean) -> Unit)? = if (canChange && usable) { line, done ->
        CanvasText.toggleTaskLine(saver.text, line, done)?.let { next ->
            saver.edit(next, external = true)
            saver.flush() // a tick is saved at once
        }
    } else null
    val text = remember(revision) { saver.text }
    val headings = remember(text) { CanvasText.outline(text) }
    // M227: the reader's blocks with their lines (its comment units), shared with the reader.
    val readerSpans = remember(text) { parseBlockSpans(text, canvas = true) }
    // The titles of the pages this body links to that the tree does not have (asked once a session).
    LaunchedEffect(text, wikiVersion) { hub.resolve(WikiLinks.pageIds(text, controller.serverBase)) }
    val title = page?.title ?: treeItem?.title ?: ""
    val icon = page?.icon ?: treeItem?.icon
    // M124: a database shows its rows under its description; a row its properties above its body.
    val kind = treeItem?.kind ?: page?.kind ?: "page"
    val dbSession = if (kind == "database") rememberDatabaseSession(controller, hub, pageId) else null
    val dbVersion = dbSession?.version?.collectAsState()?.value ?: 0
    val rowSession = if (kind == "row") rememberRowSession(controller, hub, pageId) else null
    // M157: a locked row keeps its cells (the database's own lock leaves rows editable, §33.4).
    SideEffect { rowSession?.locked = locked }
    // M157 (§33.3): this screen is on the page — editing while an editor (the page's or a section's) is open.
    PagePresenceEffect(
        controller, pageId,
        when {
            !usable -> null
            editing || section != null -> WikiPresenceState.EDITING
            else -> WikiPresenceState.VIEWING
        },
    )
    val favorite = remember(wikiVersion, pageId) { hub.isFavorite(pageId) }
    val canLock = WikiLook.canLock(level) && usable
    var selectedRow by rememberSaveable(pageId) { mutableStateOf<String?>(null) }
    var addingRow by remember(pageId) { mutableStateOf(false) }
    var refreshing by remember(pageId) { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    // M225 (WIKI.md §34.3-7): the history, page info, sharing (read), 「移動先」, the trash's question, the icon, find.
    var historyOpen by remember(pageId) { mutableStateOf(false) }
    var infoOpen by remember(pageId) { mutableStateOf(false) }
    var sharingOpen by remember(pageId) { mutableStateOf(false) }
    var movingOpen by remember(pageId) { mutableStateOf(false) }
    var trashAsking by remember(pageId) { mutableStateOf(false) }
    var trashBusy by remember(pageId) { mutableStateOf(false) }
    var pickingIcon by remember(pageId) { mutableStateOf(false) }
    val find = remember(pageId) { PageFindState() }
    // M227 (WIKI.md §34.3-8, §34.11): the page's comments — 💬 in the bar, the sheet, a block's long press and its 💬.
    val comments = rememberPageComments(hub, pageId, enabled = usable)
    val commentsVersion = comments?.version?.collectAsState()?.value ?: 0
    var commentsOpen by rememberSaveable(pageId) { mutableStateOf(false) }
    var commentDraft by remember(pageId) { mutableStateOf<CommentDraft?>(null) }
    var commentFocus by remember(pageId) { mutableStateOf<String?>(null) }
    var activeThread by remember(pageId) { mutableStateOf<String?>(null) }
    val commentRequest = controller.commentRequest
    LaunchedEffect(commentRequest, comments != null) {
        val request = commentRequest ?: return@LaunchedEffect
        if (comments == null || !request.pageId.equals(pageId, ignoreCase = true)) return@LaunchedEffect
        controller.commentRequest = null
        commentFocus = request.threadId.lowercase()
        commentsOpen = true
    }
    fun openComments(threadId: String?) {
        commentFocus = threadId
        commentsOpen = true
    }
    val pageItem = treeItem ?: page?.item
    val isTemplate = page?.isTemplate ?: treeItem?.isTemplate ?: false
    fun lock(next: Boolean) {
        scope.launch {
            if (next) saver.flush() // what is typed goes out before the lock
            controller.setWikiPageLocked(pageId, next)
        }
    }
    val onRefresh: (() -> Unit)? = if (dbSession != null || rowSession != null) ({
        refreshing = true
        scope.launch {
            try {
                saver.online()
                dbSession?.refresh()
                rowSession?.refresh()
            } finally {
                refreshing = false
            }
        }
    }) else null
    val listState = rememberLazyListState()
    // M156: the outline's and `[[toc]]`'s way to a heading (opening the toggles it is in).
    val navigator = rememberBodyNavigator(listState, text, headings)
    var backlinks by remember(pageId) { mutableStateOf<List<PageItem>?>(null) }
    LaunchedEffect(pageId, page?.version, controller.engineStatus) { controller.wikiBacklinks(pageId)?.let { backlinks = it } }
    val children = remember(wikiVersion, page, pageId) { DocPageText.children(hub.pages, page, pageId) }
    // M238 (MOBILE_UI.md §33.9): the reader keyed by its blocks, and its place kept with the page while it is on its stack
    // (back from a page, a conversation or a folder opened from it; PageStates) and across a rotation.
    val blockKeys = remember(text, readerSpans) { DocPageText.blockKeys(text, readerSpans) }
    val hasBacklinks = !backlinks.isNullOrEmpty()
    val readerKeys = remember(blockKeys, children.isNotEmpty(), hasBacklinks) { DocPageText.readerKeys(blockKeys, children.isNotEmpty(), hasBacklinks) }
    KeepListPlace(listState, readerKeys, pageId)
    val crumbs = remember(page?.breadcrumbs) { DocPageText.crumbs(page?.breadcrumbs.orEmpty()) }
    // M227: the reader's comment units — a long press offers 「コメント」, an open thread's 💬 sits at its unit.
    val commentUnits = remember(readerSpans) { CommentBlocks.units(readerSpans) }
    val commentHost = if (comments != null && comments.supported && usable) {
        val threads = comments.data?.threads.orEmpty()
        val badges = remember(commentUnits, threads) { CommentBlocks.badges(commentUnits, threads) }
        CommentUnitHost(
            badges, activeThread, store.users, store.groups,
            onNew = { unit, quote ->
                commentDraft = CommentDraft(CommentBlocks.anchor(unit, quote))
                openComments(null)
            },
            onOpen = { id ->
                activeThread = id
                openComments(id)
            },
        )
    } else null
    // 「本文の位置へ」: the sheet closes and the page scrolls to the thread's block, its unit tinted.
    val jumpToThread: (String) -> Unit = { id ->
        val line = comments?.thread(id)?.anchor?.lineStart
        commentsOpen = false
        activeThread = id
        val index = line?.let { CommentBlocks.blockAt(readerSpans, it) } ?: -1
        if (index >= 0) scope.launch { listState.animateScrollToItem(1 + index) }
    }

    BoxWithConstraints(Modifier.fillMaxSize()) {
        val wide = maxWidth >= DOC_WIDE
        val oneRow = maxWidth >= DOC_ONE_ROW
        Column(Modifier.fillMaxSize()) {
            // The bar: where it is (breadcrumbs), the save state, 閲覧 | 編集, the outline, ⋮.
            if (!tight) Row(Modifier.fillMaxWidth().padding(start = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                Breadcrumbs(crumbs, Modifier.weight(1f), onOpenCrumb)
                // M157: 🔒, who else is here, ☆.
                if (locked) LockMark()
                if (oneRow) {
                    PagePeopleBar(controller, pageId)
                    if (rights.edit || status != CanvasSaveStatus.SAVED) SaveState(saver, onOpenConflict = { conflictOpen = true })
                    if (!wide && !editing && headings.size >= 3) OutlineMenu(headings) { entry -> navigator.jump(entry.line) }
                    if (canChange && !gone && loadError == null) ModeSwitch(mode, ::changeMode)
                    if (editing && wysiwygEnabled && host != null && host.failed == null) EditorChoiceSwitch(wysiwyg, ::switchEditor)
                }
                // M227: 💬 with the open threads' number and the unread dot.
                if (usable && comments != null && comments.supported) {
                    CommentsButton(comments.openCount, comments.unread) { openComments(null) }
                }
                if (usable) FavoriteButton(controller, pageId, favorite)
                PageMenu(
                    controller, pageId, title, rights.copy(edit = canChange), gone, saver,
                    favorite = favorite.takeIf { usable }, onFavorite = { on -> scope.launch { controller.setWikiFavorite(pageId, on) } },
                    lock = if (canLock) locked else null, database = kind == "database", onLock = ::lock,
                    onRename = { renaming = true }, onNewChild = { creatingChild = true }, onReload = { saver.online() },
                    onDuplicate = if (kind != "database" && !gone && loadError == null) ({
                        scope.launch {
                            when (val outcome = controller.duplicateWikiPage(pageId, kind, topLevel = false)) {
                                is DuplicateOutcome.Made -> onOpenPage(outcome.out.page.id)
                                DuplicateOutcome.NeedsTopLevel -> askTopLevel = true
                                null -> Unit
                            }
                        }
                    }) else null,
                    extras = PageMenuExtras(
                        onHistory = if (!gone && loadError == null) ({ historyOpen = true }) else null,
                        onFind = if (usable && !editing) ({ find.open = true }) else null,
                        onInfo = if (usable) ({ infoOpen = true }) else null,
                        onShare = if (usable && kind != "row") ({ sharingOpen = true }) else null,
                        onMove = if (usable && pageItem != null && WikiManage.canMove(level, locked, kind, isTemplate)) ({ movingOpen = true }) else null,
                        icon = if (usable && WikiManage.canChangeIcon(level, locked)) icon.orEmpty() else null,
                        onIcon = { pickingIcon = true },
                        onRemoveIcon = { scope.launch { controller.setWikiPageIcon(pageId, null) } },
                        trashRow = kind == "row",
                        onTrash = if (usable && WikiManage.canTrash(level, locked, kind)) ({ trashAsking = true }) else null,
                        following = page?.following?.takeIf { usable },
                        onFollow = { on -> scope.launch { controller.setWikiFollowing(pageId, on) } },
                    ),
                )
            }
            if (!oneRow && !tight) {
                Row(Modifier.fillMaxWidth().padding(horizontal = 12.dp).padding(bottom = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                    if (rights.edit || status != CanvasSaveStatus.SAVED) SaveState(saver, onOpenConflict = { conflictOpen = true })
                    PagePeopleBar(controller, pageId)
                    Spacer(Modifier.weight(1f))
                    if (!editing && headings.size >= 3) OutlineMenu(headings) { entry -> navigator.jump(entry.line) }
                    if (canChange && !gone && loadError == null) ModeSwitch(mode, ::changeMode)
                    if (editing && wysiwygEnabled && host != null && host.failed == null) EditorChoiceSwitch(wysiwyg, ::switchEditor)
                }
            }
            // M225: 「ページ内を検索」 under the bar while reading.
            if (find.open && !editing) PageFindBar(find)
            if (!tight) HorizontalDivider()
            val offlineSince = remember(revision) { saver.cachedAt?.takeIf { saver.unreachable } }
            if (offlineSince != null && loadError == null) OfflineCopyNotice(offlineSince) { saver.online() }
            if (loadError == null) PageNotice(controller, rights, saver, status, level)
            if (loadError == null && !gone && locked && look != null) {
                LockBanner(controller, look, database = kind == "database", canUnlock = canLock) { lock(false) }
            }
            val banner = WikiTemplates.banner(page)
            if (loadError == null && banner != null) {
                val databaseId = page?.parentId
                TemplateBannerLine(
                    banner,
                    onUse = when {
                        banner == TemplateBanner.PAGE && WikiLevels.canCreateTopLevel(store.me?.role) -> ({ usingTemplate = true })
                        banner == TemplateBanner.ROW && databaseId != null && rights.edit -> ({
                            scope.launch { controller.createRowFromTemplate(databaseId, pageId)?.let { onOpenPage(it.id) } }
                        })
                        else -> null
                    },
                )
            }
            when {
                loadError != null -> CanvasEmpty(stringResource(R.string.common_couldnt_load_2), controller.describe(loadError)) {
                    Button(onClick = { saver.load() }) { Icon(Icons.Outlined.Refresh, null); Text(stringResource(R.string.common_reload)) }
                }
                status == CanvasSaveStatus.LOADING -> CanvasEmpty(stringResource(R.string.common_loading), null, loading = true)
                gone && text.isEmpty() -> CanvasEmpty(stringResource(R.string.docs_page_gone), null)
                editorHost != null -> MobileEditor(
                    controller, editorHost, saver, pageId, title, icon, readOnly = false, caretLine = caretLine,
                    bringKeyboard = keyboardOnSwitch || keyboardOnRestore, restoring = restoring, onOpenPage = onOpenPage,
                    onCaret = { caretLine = it }, modifier = Modifier.fillMaxSize(),
                    // M227: the format row's 「コメント」 — the caret's block, in the body the editor just handed over.
                    onComment = if (comments != null && comments.supported) ({ line ->
                        CommentBlocks.draftAt(saver.text, line, store.users, store.groups)?.let { draft ->
                            commentDraft = draft
                            openComments(null)
                        }
                    }) else null,
                )
                editing && wide -> Row(Modifier.fillMaxSize()) {
                    // The editor and the preview scroll together (the side last touched drives), as for a canvas.
                    val sync = remember(pageId) { CanvasScrollLink() }
                    val previewState = rememberLazyListState()
                    val spans = remember(text) { parseBlockSpans(text, canvas = true) }
                    CanvasScrollSyncEffect(sync, previewState, spans)
                    CanvasEditorField(controller, saver, null, Modifier.weight(1f).fillMaxHeight(), autoFocus = keyboardOnSwitch, scroll = sync, presence = false, caret = markdownCaret)
                    VerticalDivider()
                    PageReader(
                        controller, saver, version, icon, title, page, rights, onToggle, null, previewState,
                        Modifier.weight(1f).fillMaxHeight().drivesScroll(sync, ScrollDriver.PREVIEW), preview = true,
                        children = emptyList(), backlinks = null, onOpenPage = onOpenPage, onStartWriting = {}, spans = spans,
                        navigator = rememberBodyNavigator(previewState, text, headings), look = look,
                    )
                }
                editing -> CanvasEditorField(controller, saver, null, Modifier.fillMaxSize(), autoFocus = keyboardOnSwitch, presence = false, caret = markdownCaret)
                else -> Row(Modifier.fillMaxSize()) {
                    // M124: on a tablet a database's rows and the open row sit side by side.
                    val sideBySide = wide && dbSession != null
                    val openRow: (String) -> Unit = if (sideBySide) ({ id -> selectedRow = id }) else onOpenPage
                    PageReader(
                        controller, saver, version, icon, title, page, rights.copy(edit = canChange), onToggle,
                        onEditSection = if (canChange && usable) ({ line -> section = CanvasSections.keyAt(saver.text, line) }) else null,
                        listState = listState, modifier = Modifier.weight(1f).fillMaxHeight(), preview = false,
                        children = children, backlinks = backlinks, onOpenPage = onOpenPage, onStartWriting = { changeMode(CanvasMode.EDIT) },
                        kind = kind, look = look,
                        onStartFromTemplate = if (WikiTemplates.canStartFromTemplate(canChange && usable, kind, text) && page?.isTemplate != true) ({ applyingTemplate = true }) else null,
                        header = rowSession?.let { session -> { RowPropertiesSection(controller, session, version, onOpenPage) } },
                        extra = dbSession?.let { session ->
                            { databaseItems(controller, session, dbVersion, version, selectedRow.takeIf { sideBySide }, openRow) { addingRow = true } }
                        },
                        onRefresh = onRefresh, refreshing = refreshing, navigator = navigator,
                        find = find.takeIf { it.open }, spans = readerSpans, commentHost = commentHost, blockKeys = blockKeys,
                    )
                    if (addingRow && dbSession != null) {
                        NewRowDialog(
                            controller, dbSession, onDismiss = { addingRow = false },
                            onCreated = { row ->
                                addingRow = false
                                openRow(row.id)
                            },
                            onOpenTemplate = { id ->
                                addingRow = false
                                openRow(id)
                            },
                        )
                    }
                    if (sideBySide) {
                        VerticalDivider()
                        Box(Modifier.weight(1f).fillMaxHeight()) {
                            val open = selectedRow
                            if (open != null) key(open) { DocPagePane(controller, open, onOpenPage, onOpenCrumb, onClose = { selectedRow = null }) }
                            else CanvasEmpty(stringResource(R.string.docs_db_select_row), null)
                        }
                    } else if (wide && headings.size >= 3) {
                        VerticalDivider()
                        OutlineColumn(headings, Modifier.width(220.dp).fillMaxHeight()) { entry -> navigator.jump(entry.line) }
                    }
                }
            }
        }
    }

    section?.let { key ->
        SectionSheet(controller, saver, key, onDismiss = {
            section = null
            saver.flush()
        }, presence = false)
    }
    if (renaming) RenamePageDialog(controller, pageId, title) { renaming = false }
    if (creatingChild) {
        NewPageDialog(controller, NewPageTarget(pageId, title, "workspace"), onDismiss = { creatingChild = false }) { created ->
            creatingChild = false
            onOpenPage(created.id)
        }
    }
    if (applyingTemplate) ApplyTemplateDialog(controller, pageId) { applyingTemplate = false }
    if (usingTemplate) {
        NewPageDialog(
            controller, NewPageTarget(null, null, "workspace"), onDismiss = { usingTemplate = false },
            onCreated = { created ->
                usingTemplate = false
                onOpenPage(created.id)
            },
            fixedTemplate = PageTemplateChoice.Page(pageId),
        )
    }
    if (askTopLevel) TopLevelDuplicateDialog(controller, pageId, kind, onDismiss = { askTopLevel = false }, onOpenPage = onOpenPage)
    // M225 (WIKI.md §34.3-7): find closes when the page is edited (it marks the reader only).
    LaunchedEffect(editing, section != null) { if (editing || section != null) find.close() }
    if (historyOpen) {
        val head = page?.headRevId ?: treeItem?.headRevId ?: ""
        val shownTitle = title
        val history = remember(pageId, head, shownTitle) {
            object : HistorySource {
                override val id = pageId
                override val title = shownTitle
                override val headRevId = head
                override suspend fun list(cursor: String?) = controller.wikiRevisions(pageId, cursor)
                override suspend fun get(revisionId: String) = controller.wikiRevision(pageId, revisionId)
                override suspend fun restore(revisionId: String) = controller.restoreWikiRevision(pageId, revisionId)?.headRevId
                override suspend fun label(revisionId: String, label: String?) = controller.labelWikiRevision(pageId, revisionId, label)
                override suspend fun erase(revisionId: String) = controller.eraseWikiRevision(pageId, revisionId)
            }
        }
        val historyRights = HistoryRights(
            label = WikiManage.canLabelVersion(level),
            restore = WikiManage.canRestoreVersion(level, locked),
            erase = WikiManage.canEraseVersion(level),
            note = if (locked && WikiLevels.canEdit(level)) stringResource(R.string.docs_history_locked_note) else null,
        )
        HistoryDialog(controller, history, historyRights) { historyOpen = false }
    }
    if (commentsOpen && comments != null) {
        CommentsSheet(
            controller, comments, level, commentDraft, commentFocus,
            onDraftDone = { commentDraft = null },
            onDismiss = {
                commentsOpen = false
                commentDraft = null
                commentFocus = null
            },
            // A new thread's lines are of the version on screen: what is typed goes out first, then its head.
            beforeSend = {
                saver.flush()
                saver.settled()
                saver.baseRevision
            },
            onJump = if (editing) null else jumpToThread,
        )
    }
    if (infoOpen) PageInfoDialog(controller, pageId, title, saver.text) { infoOpen = false }
    if (sharingOpen) ShareViewDialog(controller, pageId, title) { sharingOpen = false }
    if (movingOpen && pageItem != null) MoveFlow(controller, pageItem) { movingOpen = false }
    if (trashAsking) {
        TrashConfirmDialog(
            title, row = kind == "row", busy = trashBusy, onDismiss = { trashAsking = false },
            onConfirm = {
                trashBusy = true
                scope.launch {
                    val done = controller.trashWikiPage(pageId, title, kind, databaseId = page?.parentId.takeIf { kind == "row" })
                    trashBusy = false
                    trashAsking = false
                    if (done) onClose?.invoke()
                }
            },
        )
    }
    if (pickingIcon) {
        EmojiPickerSheet(
            frequent = FrequentEmoji.read(controller.prefs), store = store,
            onNeedImage = { controller.loadEmojiImage(it) }, onNeedPackTab = { controller.loadPackTab(it) },
            onDismiss = { pickingIcon = false },
            onPick = { picked ->
                pickingIcon = false
                scope.launch { controller.setWikiPageIcon(pageId, picked) }
            },
        )
    }
    val conflict = saver.conflict
    if (conflictOpen && status == CanvasSaveStatus.CONFLICT && conflict != null) {
        ConflictDialog(controller, saver, tickOnly = false, conflict.details.conflicts, conflict.details.timedOut) { conflictOpen = false }
    }
    val expired = saver.expired
    if (conflictOpen && status == CanvasSaveStatus.EXPIRED && expired != null) {
        ExpiredDialog(controller, saver, expired, canOverwrite = rights.edit) { conflictOpen = false }
    }
}

/** 「ドキュメント › 研究室マニュアル › … › 計算機」: a readable ancestor opens on a tap; one I cannot read is 「…」. */
@Composable
private fun Breadcrumbs(crumbs: List<Pair<String?, String>>, modifier: Modifier, onOpen: (String) -> Unit) {
    Row(
        modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 8.dp)
            .semantics { contentDescription = L10n.str(R.string.docs_breadcrumbs) },
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(stringResource(R.string.docs_title), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
        crumbs.forEach { (id, label) ->
            Icon(Icons.AutoMirrored.Outlined.KeyboardArrowRight, null, tint = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.size(16.dp))
            if (id != null) {
                Text(
                    label, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.primary, maxLines = 1,
                    modifier = Modifier.clickable { onOpen(id) }.heightIn(min = 36.dp).padding(horizontal = 2.dp, vertical = 9.dp),
                )
            } else {
                Text(
                    label, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.semantics { contentDescription = L10n.str(R.string.docs_hidden_ancestor) }.padding(horizontal = 2.dp),
                )
            }
        }
    }
}

/** M153a: 「見たまま | Markdown」 while editing with the bundled editor on for this device (Desktop's switch). */
@Composable
private fun EditorChoiceSwitch(wysiwyg: Boolean, onChange: (Boolean) -> Unit) {
    SingleChoiceSegmentedButtonRow(
        Modifier.height(36.dp).padding(start = 6.dp).semantics { contentDescription = L10n.str(R.string.docs_editor_mode) },
    ) {
        listOf(true to stringResource(R.string.docs_editor_wysiwyg), false to stringResource(R.string.docs_editor_markdown)).forEachIndexed { index, (value, label) ->
            SegmentedButton(
                selected = wysiwyg == value,
                onClick = { onChange(value) },
                shape = SegmentedButtonDefaults.itemShape(index, 2),
                icon = {},
            ) { Text(label, style = MaterialTheme.typography.labelMedium, maxLines = 1, softWrap = false) }
        }
    }
}

/** A line under the bar: view only (with the level), or what happened (in the trash, could not save; 本文をコピー). */
@Composable
private fun PageNotice(controller: AppController, rights: PageRights, saver: CanvasSaver, status: CanvasSaveStatus, level: String?) {
    val (text, warn) = when {
        status == CanvasSaveStatus.GONE -> stringResource(R.string.docs_page_gone) to true
        status == CanvasSaveStatus.BLOCKED -> stringResource(R.string.canvas_pane_couldnt_save, saver.error?.let { controller.describe(it) } ?: "") to true
        status == CanvasSaveStatus.LOADING -> return
        !rights.edit && level != null -> stringResource(R.string.docs_view_only) to false
        else -> return
    }
    Row(
        Modifier.fillMaxWidth()
            .background(if (warn) MaterialTheme.colorScheme.errorContainer else MaterialTheme.colorScheme.surfaceVariant)
            .padding(horizontal = 12.dp, vertical = 6.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            text, style = MaterialTheme.typography.bodySmall, modifier = Modifier.weight(1f),
            color = if (warn) MaterialTheme.colorScheme.onErrorContainer else MaterialTheme.colorScheme.onSurfaceVariant,
        )
        if (warn && saver.text.isNotEmpty()) TextButton(onClick = { controller.copyCanvasText(saver.text) }) {
            Icon(Icons.Outlined.ContentCopy, null, modifier = Modifier.size(14.dp))
            Text(stringResource(R.string.canvas_pane_copy_text), style = MaterialTheme.typography.labelMedium)
        }
    }
}

/**
 * The page drawn: icon and title, 「最終更新」, the blocks, then (reading, not the editor's preview) the subpages and the
 * pages linking here. The items are title, blocks, end — the scroll sync of the two columns counts on it.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun PageReader(
    controller: AppController, saver: CanvasSaver, version: Int, icon: String?, title: String, page: PageOut?, rights: PageRights,
    onToggle: ((Int, Boolean) -> Unit)?, onEditSection: ((Int) -> Unit)?, listState: LazyListState, modifier: Modifier,
    preview: Boolean, children: List<PageItem>, backlinks: List<PageItem>?, onOpenPage: (String) -> Unit, onStartWriting: () -> Unit,
    spans: List<BlockSpan>? = null,
    /** M124: page, database or row. */
    kind: String = "page",
    /** M146: 「テンプレートから始める」 on an editor's empty page. */
    onStartFromTemplate: (() -> Unit)? = null,
    /** M124: under the title (a row's properties). */
    header: (@Composable () -> Unit)? = null,
    /** M124: after the body (a database's rows). */
    extra: (LazyListScope.() -> Unit)? = null,
    onRefresh: (() -> Unit)? = null,
    refreshing: Boolean = false,
    /** M156: this list's way to a heading (`[[toc]]`); null: none. */
    navigator: BodyNavigator? = null,
    /** M157: the page's cover, font, small text and full width (null: none known yet). */
    look: PageItem? = null,
    /** M225: 「ページ内を検索」 while its bar is open (null: no marks). */
    find: PageFindState? = null,
    /** M227: the comment units' long press and 💬 (null: none — the editor's preview, no comments on this server). */
    commentHost: CommentUnitHost? = null,
    /** M238: the blocks' keys ([DocPageText.blockKeys], one per block of [spans]); null: by index (the editor's preview). */
    blockKeys: List<String>? = null,
) {
    val revision by saver.revision.collectAsState()
    val text = remember(revision) { saver.text }
    val blocks = remember(text, spans) { spans?.map { it.block } ?: parseBlocks(text, canvas = true) }
    // A block's lines are known only with [spans] (the reader's own, M227): the units need them.
    val blockComments = commentHost?.takeIf { spans != null && spans.size == blocks.size }
    val store = controller.store
    val drawn = bodyInline(
        store.users, internalBase = controller.serverBase,
        onOpenMessage = { id -> controller.scope.launch { controller.openPermalink(id) } },
        onOpenCanvas = { id -> controller.scope.launch { controller.openCanvasLink(id) } },
        onOpenEvent = { id -> controller.scope.launch { controller.openEventLink(id) } },
        onOpenPlace = { place -> controller.openPlaceLink(place) },  // MOBILE_UI.md §37
        customEmoji = store.customEmoji, emojiImages = store.emojiImages, emojiAnimations = store.emojiAnimations,
        onNeedEmojiImage = { controller.loadEmojiImage(it) }, groups = store.groups, version = version,
    )
    // M225: the matches of 「ページ内を検索」 in the text as drawn (each piece on its own), marked over the drawing.
    val query = find?.query.orEmpty()
    val units = remember(blocks) { PageFind.units(blocks) }
    val counts = remember(units, query, version, find != null) {
        if (find == null || query.isBlank()) emptyList() else units.map { PageFind.matches(drawn.build(it.tokens).text, query).size }
    }
    val (allMark, nowMark) = findStyles()
    val inline = if (find != null && query.isNotBlank()) findInline(drawn, units, counts, query, find.current, allMark, nowMark) else drawn
    if (find != null) {
        val total = counts.sum()
        SideEffect {
            if (find.total != total) find.total = total
            val kept = PageFind.keep(find.current, total)
            if (kept != find.current) find.current = kept
        }
        val nav = navigator
        LaunchedEffect(find.jumps) {
            val place = PageFind.locate(counts, find.current) ?: return@LaunchedEffect
            val unit = units[place.unit]
            if (unit.toggles.isNotEmpty()) nav?.open(unit.toggles)
            listState.animateScrollToItem(1 + unit.topIndex)
        }
    }
    // M157: a full-width page's text takes a tablet's width (a phone's column is its screen either way).
    val column = if (look?.fullWidth == true) Modifier.fillMaxWidth().widthIn(max = FULL_WIDTH_TEXT) else Modifier.canvasColumn()
    val list = @Composable { listModifier: Modifier -> LazyColumn(
        listModifier.semantics { contentDescription = if (preview) L10n.str(R.string.docs_page_preview) else L10n.str(R.string.docs_page_content) },
        state = listState, contentPadding = PaddingValues(horizontal = 16.dp, vertical = 12.dp), horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        item(key = DocPageText.TITLE_KEY) { Column(Modifier.fillMaxWidth(), horizontalAlignment = Alignment.CenterHorizontally) {
            // M157: the cover, edge to edge over the list's padding (it scrolls with the page).
            val cover = look?.coverAttachmentId?.takeIf { !preview }
            if (cover != null) PageCover(controller, cover, look.coverOffset, Modifier.bleed(LIST_SIDE, LIST_TOP).padding(bottom = 16.dp))
            Column(column) {
                if (preview) Text(stringResource(R.string.common_preview), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(bottom = 6.dp))
                else {
                    PageTitleText(controller, version, icon, title, MaterialTheme.typography.headlineSmall, Modifier.semantics { heading() }, maxLines = 3, fontWeight = FontWeight.Bold, kind = kind)
                    if (page != null) {
                        val who = store.users[page.updatedBy]?.displayName ?: stringResource(R.string.common_member)
                        Text(
                            stringResource(R.string.docs_last_updated, who, YouSettings.lastUsedLabel(page.updatedAt)),
                            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = 2.dp),
                        )
                    }
                    Spacer(Modifier.height(12.dp))
                    header?.invoke()
                }
                if (text.isBlank() && kind != "database") {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(stringResource(R.string.common_nothing_written_yet), style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        if (rights.edit && !preview) TextButton(onClick = onStartWriting) { Text(stringResource(R.string.canvas_pane_start_writing)) }
                    }
                    if (onStartFromTemplate != null && !preview) {
                        OutlinedButton(onClick = onStartFromTemplate, modifier = Modifier.padding(top = 4.dp)) {
                            Icon(Icons.Outlined.Description, null, Modifier.size(18.dp))
                            Spacer(Modifier.width(6.dp))
                            Text(stringResource(R.string.docs_tpl_start_from))
                        }
                    }
                }
            }
        } }
        val keyOf = blockKeys?.takeIf { it.size == blocks.size }?.let { keys -> { index: Int, _: BodyBlock -> keys[index] } }
        itemsIndexed(blocks, key = keyOf) { index, block ->
            Box(column.padding(vertical = 1.dp)) {
                val blockSpan = spans?.getOrNull(index)
                CanvasBlockView(
                    block, inline, controller, onToggle, onEditSection,
                    comments = if (blockComments != null && blockSpan != null) BlockComments(blockSpan, blockComments) else null,
                )
            }
        }
        if (!preview && children.isNotEmpty()) {
            item(key = DocPageText.CHILDREN_KEY) {
                PageList(controller, version, stringResource(R.string.docs_subpages), children, onOpenPage)
            }
        }
        if (!preview && !backlinks.isNullOrEmpty()) {
            item(key = DocPageText.BACKLINKS_KEY) {
                PageList(controller, version, stringResource(R.string.docs_backlinks), backlinks, onOpenPage)
            }
        }
        if (!preview) extra?.invoke(this)
        item(key = "end") { Spacer(Modifier.height(48.dp)) }
    } }
    // M157: the page's font and small text for everything the reader draws (code keeps its own font).
    val typography = MaterialTheme.typography
    val pageType = remember(typography, look?.font, look?.smallText) { pageTypography(typography, look?.font ?: "default", look?.smallText == true) }
    MaterialTheme(typography = pageType) {
        CompositionLocalProvider(LocalBodyNavigator provides navigator) {
            if (onRefresh != null && !preview) {
                PullToRefreshBox(isRefreshing = refreshing, onRefresh = onRefresh, modifier = modifier) { list(Modifier.fillMaxSize()) }
            } else list(modifier)
        }
    }
}

/** The reader list's padding (the cover reaches past it). */
private val LIST_SIDE = 16.dp
private val LIST_TOP = 12.dp

/** M157: on a tablet a full-width page's text uses this much (a phone's column is the screen anyway). */
private val FULL_WIDTH_TEXT = 1200.dp

/** サブページ / このページへのリンク: a heading and the pages, each opening on a tap. */
@Composable
private fun PageList(controller: AppController, version: Int, heading: String, pages: List<PageItem>, onOpen: (String) -> Unit) {
    Column(Modifier.canvasColumn().padding(top = 20.dp)) {
        HorizontalDivider()
        Text(
            heading, style = MaterialTheme.typography.labelLarge, fontWeight = FontWeight.SemiBold, color = MaterialTheme.colorScheme.onSurfaceVariant,
            modifier = Modifier.padding(top = 10.dp, bottom = 4.dp).semantics { heading() },
        )
        pages.forEach { item ->
            Row(
                Modifier.fillMaxWidth().clickable(onClickLabel = stringResource(R.string.docs_open_page)) { onOpen(item.id) }.heightIn(min = 40.dp).padding(vertical = 6.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                PageTitleText(controller, version, item.icon, item.title, MaterialTheme.typography.bodyMedium, Modifier.weight(1f), kind = item.kind)
            }
        }
    }
}

/** The banner over a template (M146): what it is, and 「このテンプレートでページ / 行を作成」 when I may. */
@Composable
private fun TemplateBannerLine(banner: TemplateBanner, onUse: (() -> Unit)?) {
    Column(
        Modifier.fillMaxWidth().background(MaterialTheme.colorScheme.secondaryContainer).padding(horizontal = 12.dp, vertical = 6.dp),
    ) {
        Text(
            stringResource(if (banner == TemplateBanner.ROW) R.string.docs_tpl_row_banner else R.string.docs_tpl_banner),
            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSecondaryContainer,
        )
        if (onUse != null) {
            TextButton(onClick = onUse, contentPadding = PaddingValues(horizontal = 4.dp)) {
                Text(stringResource(if (banner == TemplateBanner.ROW) R.string.docs_tpl_use_row else R.string.docs_tpl_use), style = MaterialTheme.typography.labelMedium)
            }
        }
    }
}

/** 「複製」 could not go beside the original (403 page_edit_restricted): put the copy at the top level instead? */
@Composable
private fun TopLevelDuplicateDialog(controller: AppController, pageId: String, kind: String, onDismiss: () -> Unit, onOpenPage: (String) -> Unit) {
    var busy by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    AlertDialog(
        onDismissRequest = { if (!busy) onDismiss() },
        title = { Text(stringResource(R.string.docs_tpl_top_level_title)) },
        text = { Text(stringResource(R.string.docs_tpl_top_level_note)) },
        confirmButton = {
            TextButton(enabled = !busy, onClick = {
                busy = true
                scope.launch {
                    val outcome = controller.duplicateWikiPage(pageId, kind, topLevel = true)
                    busy = false
                    onDismiss()
                    if (outcome is DuplicateOutcome.Made) onOpenPage(outcome.out.page.id)
                }
            }) { Text(stringResource(R.string.docs_tpl_top_level_confirm)) }
        },
        dismissButton = { TextButton(enabled = !busy, onClick = onDismiss) { Text(stringResource(R.string.common_cancel)) } },
    )
}

/** M225: the ⋯ items beyond the text; null (or an icon of null) leaves one out. */
private class PageMenuExtras(
    val onHistory: (() -> Unit)?,
    val onFind: (() -> Unit)?,
    val onInfo: (() -> Unit)?,
    val onShare: (() -> Unit)?,
    val onMove: (() -> Unit)?,
    /** The page's icon ("" none) when I may change it; null: not offered. */
    val icon: String?,
    val onIcon: () -> Unit,
    val onRemoveIcon: () -> Unit,
    val trashRow: Boolean,
    val onTrash: (() -> Unit)?,
    /** M228 (WIKI.md §34.3-9): whether I follow the page (null: not offered — not loaded yet, gone). */
    val following: Boolean? = null,
    val onFollow: (Boolean) -> Unit = {},
)

/**
 * ⋮: 子ページを作る (edit), 題名を変更 (edit), M225's アイコン (edit), 複製, お気に入り, M228's フォロー, ページ内を検索, 履歴…,
 * ページの情報, 共有, 移動先… (full), ロック (full), リンクをコピー, 本文をコピー, 再読み込み, ゴミ箱に移す (full; a row: edit).
 */
@Composable
private fun PageMenu(
    controller: AppController, pageId: String, title: String, rights: PageRights, gone: Boolean, saver: CanvasSaver,
    /** M157: in my favorites (null: not offered). */
    favorite: Boolean?, onFavorite: (Boolean) -> Unit,
    /** M157: locked now (null: I may not lock or unlock it — full access only). */
    lock: Boolean?, database: Boolean, onLock: (Boolean) -> Unit,
    onRename: () -> Unit, onNewChild: () -> Unit, onReload: () -> Unit,
    /** M146: 「複製」 (null: not offered — a database, a page in the trash). */
    onDuplicate: (() -> Unit)? = null,
    extras: PageMenuExtras,
) {
    var open by remember { mutableStateOf(false) }
    Box {
        IconButton(onClick = { open = true }) { Icon(Icons.Outlined.MoreVert, contentDescription = stringResource(R.string.docs_page_actions)) }
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            if (rights.createChild && !gone) DropdownMenuItem(text = { Text(stringResource(R.string.docs_new_subpage)) }, leadingIcon = { Icon(Icons.Outlined.Add, null) }, onClick = { open = false; onNewChild() })
            if (rights.edit && !gone) DropdownMenuItem(text = { Text(stringResource(R.string.docs_rename)) }, leadingIcon = { Icon(Icons.Outlined.Edit, null) }, onClick = { open = false; onRename() })
            extras.icon?.let { icon ->
                DropdownMenuItem(
                    text = { Text(stringResource(if (icon.isBlank()) R.string.docs_icon_add else R.string.docs_icon_change)) },
                    leadingIcon = { Icon(Icons.Outlined.EmojiEmotions, null) }, onClick = { open = false; extras.onIcon() },
                )
                if (icon.isNotBlank()) DropdownMenuItem(
                    text = { Text(stringResource(R.string.docs_icon_remove)) },
                    leadingIcon = { Icon(Icons.Outlined.HideImage, null) }, onClick = { open = false; extras.onRemoveIcon() },
                )
            }
            if (onDuplicate != null) DropdownMenuItem(text = { Text(stringResource(R.string.docs_tpl_duplicate)) }, leadingIcon = { Icon(Icons.Outlined.FileCopy, null) }, onClick = { open = false; onDuplicate() })
            extras.onFind?.let { find -> DropdownMenuItem(text = { Text(stringResource(R.string.docs_find_in_page)) }, leadingIcon = { Icon(Icons.Outlined.Search, null) }, onClick = { open = false; find() }) }
            extras.onHistory?.let { history -> DropdownMenuItem(text = { Text(stringResource(R.string.docs_history_menu)) }, leadingIcon = { Icon(Icons.Outlined.History, null) }, onClick = { open = false; history() }) }
            extras.onInfo?.let { info -> DropdownMenuItem(text = { Text(stringResource(R.string.docs_info_menu)) }, leadingIcon = { Icon(Icons.Outlined.Info, null) }, onClick = { open = false; info() }) }
            extras.onShare?.let { share -> DropdownMenuItem(text = { Text(stringResource(R.string.docs_share_menu)) }, leadingIcon = { Icon(Icons.Outlined.Group, null) }, onClick = { open = false; share() }) }
            extras.onMove?.let { move -> DropdownMenuItem(text = { Text(stringResource(R.string.docs_move_to_menu)) }, leadingIcon = { Icon(Icons.AutoMirrored.Outlined.DriveFileMove, null) }, onClick = { open = false; move() }) }
            if (favorite != null && !gone) DropdownMenuItem(
                text = { Text(stringResource(if (favorite) R.string.docs_favorite_remove else R.string.docs_favorite_add)) },
                leadingIcon = { Icon(if (favorite) Icons.Outlined.StarOutline else Icons.Outlined.Star, null) },
                onClick = { open = false; onFavorite(!favorite) },
            )
            // M228: 「フォロー」 / 「フォローをやめる」 (any page I can read: rows and databases too).
            extras.following?.takeIf { !gone }?.let { following ->
                DropdownMenuItem(
                    text = { Text(stringResource(if (following) R.string.docs_unfollow else R.string.docs_follow)) },
                    leadingIcon = { Icon(if (following) Icons.Outlined.NotificationsOff else Icons.Outlined.NotificationsNone, null) },
                    onClick = { open = false; extras.onFollow(!following) },
                )
            }
            if (lock != null && !gone) DropdownMenuItem(
                text = { Text(stringResource(if (lock) R.string.docs_lock_unlock else if (database) R.string.docs_lock_lock_database else R.string.docs_lock_lock)) },
                leadingIcon = { Icon(if (lock) Icons.Outlined.LockOpen else Icons.Outlined.Lock, null) },
                onClick = { open = false; onLock(!lock) },
            )
            DropdownMenuItem(text = { Text(stringResource(R.string.docs_copy_link)) }, leadingIcon = { Icon(Icons.Outlined.Link, null) }, onClick = { open = false; controller.copyPageLink(pageId) })
            DropdownMenuItem(text = { Text(stringResource(R.string.canvas_pane_copy_text_2)) }, leadingIcon = { Icon(Icons.Outlined.ContentCopy, null) }, onClick = { open = false; controller.copyCanvasText(saver.text) })
            DropdownMenuItem(text = { Text(stringResource(R.string.common_reload)) }, leadingIcon = { Icon(Icons.Outlined.Refresh, null) }, onClick = { open = false; onReload() })
            extras.onTrash?.let { trash ->
                HorizontalDivider()
                DropdownMenuItem(
                    text = { Text(stringResource(if (extras.trashRow) R.string.docs_trash_row else R.string.docs_trash_move), color = MaterialTheme.colorScheme.error) },
                    leadingIcon = { Icon(Icons.Outlined.Delete, null, tint = MaterialTheme.colorScheme.error) }, onClick = { open = false; trash() },
                )
            }
        }
    }
}

@Composable
private fun RenamePageDialog(controller: AppController, pageId: String, current: String, onDismiss: () -> Unit) {
    var title by rememberSaveable(pageId) { mutableStateOf(current) }
    var busy by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(R.string.docs_rename)) },
        text = { OutlinedTextField(title, { title = it.take(200) }, singleLine = true, label = { Text(stringResource(R.string.docs_title_label)) }) },
        confirmButton = {
            TextButton(enabled = !busy, onClick = {
                val trimmed = title.trim()
                if (trimmed == current) { onDismiss(); return@TextButton }
                busy = true
                scope.launch {
                    val ok = controller.renameWikiPage(pageId, trimmed)
                    busy = false
                    if (ok) onDismiss()
                }
            }) { Text(stringResource(R.string.common_change)) }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.common_cancel)) } },
    )
}

/** The app bar's title over a page: its icon and current title (the tree's, else 「ドキュメント」 until it is known). */
@Composable
fun DocPageBarTitle(controller: AppController, pageId: String) {
    val hub = controller.wiki
    val wikiVersion = hub?.version?.collectAsState()?.value ?: 0
    val version by controller.store.version.collectAsState()
    val item = remember(wikiVersion, pageId) { hub?.pages?.get(pageId) }
    val held = remember(wikiVersion, pageId) { hub?.current(pageId) }
    val open = remember(wikiVersion, pageId) { hub?.openPage(pageId) }
    val title = item?.title ?: open?.title ?: held?.canvas?.title
    if (title == null) Text(stringResource(R.string.docs_title), maxLines = 1, overflow = TextOverflow.Ellipsis)
    else PageTitleText(controller, version, item?.icon ?: open?.icon, title, MaterialTheme.typography.titleLarge, kind = item?.kind ?: open?.kind ?: "page")
}
