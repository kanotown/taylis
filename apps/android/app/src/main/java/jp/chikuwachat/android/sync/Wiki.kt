package jp.chikuwachat.android.sync

import android.util.Log
import jp.chikuwachat.android.api.ApiException
import jp.chikuwachat.android.api.CanvasConflictDetails
import jp.chikuwachat.android.api.CanvasOut
import jp.chikuwachat.android.api.CanvasSaveOut
import jp.chikuwachat.android.api.Codec
import jp.chikuwachat.android.api.FavoritesOut
import jp.chikuwachat.android.api.FollowOut
import jp.chikuwachat.android.api.PageConflictDetails
import jp.chikuwachat.android.api.PageItem
import jp.chikuwachat.android.api.PageOut
import jp.chikuwachat.android.api.PageRef
import jp.chikuwachat.android.api.PageSaveOut
import jp.chikuwachat.android.api.PageSearchOut
import jp.chikuwachat.android.api.RecentPage
import jp.chikuwachat.android.api.RecentPagesOut
import jp.chikuwachat.android.api.WikiBootstrap
import jp.chikuwachat.android.api.WikiChangesOut
import jp.chikuwachat.android.api.WikiTreeOut
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonElement
import java.time.Instant

/*
 * M122 (docs/WIKI.md §9.2, §10, §14; SYNC_PROTOCOL.md §17): 「ドキュメント」 on Android. The tree comes from GET /wiki/tree
 * (ETag) and then GET /wiki/changes?since= whenever wiki.changed moves the feed (300 ms folded), and is kept in Room's
 * meta table for reading offline. An open page is a canvas save loop ([CanvasSaver], CANVAS.md §4.4) over the /wiki
 * endpoints ([WikiPageSource]): the same autosave, merge, conflict choices and offline copies (Room's `canvases` table,
 * the pseudo conversation [WIKI_CHANNEL]); its unsaved edits are kept under "wikipage:<id>".
 */

/** The "conversation" of a page's save loop and offline copy (pages belong to none). */
const val WIKI_CHANNEL = "wiki"

/** Pages read on this device for offline reading (WIKI.md §10: phones keep the 20 most recently opened). */
const val WIKI_PAGE_CACHE_LIMIT = 20

/** The /wiki endpoints (WIKI.md §14.2), apart from SyncApi like CanvasApi. */
interface WikiApi {
    /** Every page I can read; null when `etag` still matches (304). The second value is the answer's ETag. */
    suspend fun wikiTree(etag: String?): Pair<WikiTreeOut?, String?>
    suspend fun wikiChanges(since: Long): WikiChangesOut
    /** The page with body, breadcrumbs and children; null when `etag` (`"v<version>-<level>"`) still matches. */
    suspend fun wikiPage(pageId: String, etag: String?): PageOut?
    suspend fun saveWikiPage(pageId: String, baseRevId: String, body: String, clientSaveId: String, onConflict: String): PageSaveOut
    /**
     * A new page: `parentId` null for a top-level one, whose access is "workspace" or "private" (§4.2); M146: from a
     * template (null or Blank: an empty page).
     */
    suspend fun createWikiPage(parentId: String?, title: String?, access: String, tz: String?, clientSaveId: String, template: PageTemplateChoice? = null): PageOut
    suspend fun renameWikiPage(pageId: String, title: String): PageOut
    suspend fun resolveWikiPages(ids: List<String>): List<PageRef>
    suspend fun wikiBacklinks(pageId: String): List<PageItem>
    suspend fun searchPages(q: String, limit: Int, offset: Int): PageSearchOut

    // M157 (WIKI.md §33.2): the page's look and lock, and my favorites.
    /** PATCH /wiki/pages/{id} with `locked` (full access; the other fields of the look stay on the computer). */
    suspend fun setWikiPageLocked(pageId: String, locked: Boolean): PageOut
    suspend fun wikiFavorites(): FavoritesOut
    /** PUT …/favorite: adds it (or, with a neighbour, moves it before / after that favorite); my whole list back. */
    suspend fun favoriteWikiPage(pageId: String, beforeId: String? = null, afterId: String? = null): FavoritesOut
    suspend fun unfavoriteWikiPage(pageId: String): FavoritesOut

    /** M224 (WIKI.md §34.3-6): GET /wiki/recent — the pages I opened lately, newest first. */
    suspend fun wikiRecent(limit: Int): RecentPagesOut

    /** M228 (WIKI.md §34.3-9): PUT …/follow (201 now, 200 already) — 「フォロー」; 404 page_not_found for a page I cannot read. */
    suspend fun followWikiPage(pageId: String): FollowOut
    /** M228: DELETE …/follow — 「フォローをやめる」 (nothing to do is fine). */
    suspend fun unfollowWikiPage(pageId: String): FollowOut
}

/** A page's copy for offline reading: what the server last gave, and when (CachedCanvas's counterpart). */
@Serializable
data class CachedPage(val page: PageOut, val fetchedAt: Long)

/** The page as the save loop sees it (a canvas of the pseudo conversation). */
fun PageOut.toCanvas(): CanvasOut = CanvasOut(
    id = id, channelId = WIKI_CHANNEL, title = title, version = version, headRevId = headRevId, taskTotal = taskTotal,
    taskDone = taskDone, createdBy = createdBy, updatedBy = updatedBy, createdAt = createdAt, updatedAt = updatedAt,
    deletedAt = deletedAt, body = body,
)

/**
 * One open page's endpoints for [CanvasSaver]: GET /wiki/pages/{id} (If-None-Match `"v<version>-<level>"`, M228: with
 * `-f` while I follow it) and PUT …/content. The page's own parts (level, breadcrumbs, children, icon, whether I follow
 * it) are kept in [page]; a save's answer and a conflict's head have no breadcrumbs, children or follow state, so the
 * last ones stay. 409 page_conflict / page_base_expired come back as the canvas codes with the head in the canvas shape,
 * so the saver's choices work unchanged.
 */
class WikiPageSource(val id: String, private val api: WikiApi, private val onPage: (PageOut) -> Unit = {}) : CanvasSaveApi {
    private val _page = MutableStateFlow<PageOut?>(null)
    /** The page as last known (with breadcrumbs and children from the last full read). */
    val page: StateFlow<PageOut?> = _page

    /** A copy kept on this device, shown before the server answers. */
    fun seed(copy: PageOut) {
        if (_page.value == null) {
            _page.value = copy
            onPage(copy)
        }
    }

    private fun take(next: PageOut) {
        val known = _page.value
        _page.value = if (next.breadcrumbs == null && known != null) {
            next.copy(breadcrumbs = known.breadcrumbs, children = known.children, following = known.following)
        } else next
        onPage(_page.value!!)
    }

    /** M228: the toggle's answer or wiki.follow.updated — what the next read's ETag says too (a 304 keeps it). */
    fun applyFollowing(following: Boolean) {
        val known = _page.value ?: return
        if (known.following != following) _page.value = known.copy(following = following)
    }

    /**
     * M157: a wiki.page.updated (or a PATCH's answer) — its title, icon, cover, look and lock at once (a lock or a look
     * changes no version, so no read follows). The body and its version stay the save loop's.
     */
    fun applyMeta(meta: PageItem) {
        val known = _page.value ?: return
        if (meta.id != id || meta.version < known.version) return
        _page.value = known.withLook(meta).copy(title = meta.title, icon = meta.icon, metaSeq = maxOf(known.metaSeq, meta.metaSeq))
    }

    override suspend fun getCanvas(canvasId: String, knownVersion: Long?): CanvasOut? {
        val known = _page.value
        val etag = if (knownVersion != null && known != null) etag(knownVersion, known.myLevel, known.following) else null
        val got = api.wikiPage(id, etag) ?: return null
        take(got)
        return got.toCanvas()
    }

    override suspend fun saveCanvas(canvasId: String, baseRevId: String, body: String, clientSaveId: String, onConflict: String): CanvasSaveOut {
        val answer = try {
            api.saveWikiPage(id, baseRevId, body, clientSaveId, onConflict)
        } catch (e: ApiException.Api) {
            throw translate(e)
        }
        take(answer.page)
        return CanvasSaveOut(answer.page.toCanvas(), answer.submittedRevId, answer.merged)
    }

    /** page_conflict / page_base_expired → canvas_conflict / canvas_base_expired with the canvas-shaped head. */
    private fun translate(e: ApiException.Api): ApiException.Api {
        val code = when (e.code) {
            "page_conflict" -> "canvas_conflict"
            "page_base_expired" -> "canvas_base_expired"
            else -> return e
        }
        val details = e.details?.let { runCatching { Codec.snake.decodeFromJsonElement(PageConflictDetails.serializer(), it) }.getOrNull() }
            ?: return ApiException.Api(e.status, code, e.detail, null)
        take(details.head)
        val mapped: JsonElement = Codec.snake.encodeToJsonElement(
            CanvasConflictDetails.serializer(), CanvasConflictDetails(details.head.toCanvas(), details.conflicts, details.timedOut),
        )
        return ApiException.Api(e.status, code, e.detail, mapped)
    }

    companion object {
        /**
         * The server's ETag for the page as I see it: `"v<version>-<level>"`, and M228 `-f` while I follow it (a follow
         * changed elsewhere then reads the page again instead of answering 304).
         */
        fun etag(version: Long, level: String, following: Boolean): String = "\"v$version-$level${if (following) "-f" else ""}\""
    }
}

/** What a `page:` link shows: the page's title and icon, 「表示できないページ」, or (not asked yet) the link's own text. */
sealed interface PageLabel {
    data class Known(val title: String, val icon: String?) : PageLabel
    data object Hidden : PageLabel
    data object Unknown : PageLabel
}

/**
 * 「ドキュメント」 on this device: the tree (kept current by the feed, kept in Room), the titles of linked pages outside it
 * (POST /wiki/pages/resolve, once a session), and the save loops of the pages on screen or with unsaved edits. Runs on
 * the engine's scope (the main thread); [version] moves with every change the screens show.
 */
class WikiHub(
    private val api: WikiApi?,
    private val store: Store,
    private val scope: CoroutineScope,
    private val options: CanvasSaverOptions = CanvasSaverOptions(),
    /** wiki.changed is folded for this long before GET /wiki/changes (SYNC_PROTOCOL.md §17). */
    private val changesDelayMs: Long = 300,
) {
    /** The server keeps 「ドキュメント」 (bootstrap has `wiki`); before the first bootstrap, whether a tree was kept here. */
    var supported = false
        private set
    var pages: Map<String, PageItem> = emptyMap()
        private set
    /** The feed's position the tree is at (null: no tree yet). */
    var cursor: Long? = null
        private set
    private var etag: String? = null
    /** The last read of the tree or the feed failed (the tree shown is the kept one, or none). */
    var loadError: Throwable? = null
        private set
    /** A read of the tree or the feed is on its way. */
    var syncing = false
        private set
    private val refs = HashMap<String, PageRef?>()
    private val asking = HashSet<String>()
    private val savers = HashMap<String, CanvasSaver>()
    private val sources = HashMap<String, WikiPageSource>()
    private val holds = HashMap<String, Int>()
    private var running: Job? = null
    private var again = false
    private var wantTree = false
    private var changesTimer: Job? = null
    private val _version = MutableStateFlow(0)
    val version: StateFlow<Int> = _version

    val available: Boolean get() = api != null && supported

    /** M124: the database endpoints (the same client). */
    val dbApi: WikiDbApi? get() = api as? WikiDbApi

    /** M149: the embedded databases read in this session (closed by [stop]: nothing of it shows for another account). */
    val embeds = EmbedCache()

    private val _rowsSignal = MutableStateFlow<Map<String, Long>>(emptyMap())
    /** M124: per database, how many wiki.rows.changed came (an open database reads again, folded). */
    val rowsSignal: StateFlow<Map<String, Long>> = _rowsSignal
    private val _propsSignal = MutableStateFlow<Map<String, Long>>(emptyMap())
    /** M124: per row, how many wiki.page.updated with change "props" came (an open row reads its cells again). */
    val propsSignal: StateFlow<Map<String, Long>> = _propsSignal
    private val _reconnects = MutableStateFlow(0)
    /** M124: moves on every reconnect (open databases and rows read again: events may have been missed). */
    val reconnects: StateFlow<Int> = _reconnects

    /** M227 (WIKI.md §34.11): the page comments' endpoints (the same client). */
    val commentsApi: WikiCommentsApi? get() = api as? WikiCommentsApi

    private val _commentsSignal = MutableStateFlow<Map<String, Long>>(emptyMap())
    /** M227: per page, how many wiki.comments.changed came (an open page reads its comments again, folded). */
    val commentsSignal: StateFlow<Map<String, Long>> = _commentsSignal

    /** wiki.comments.changed: a comment was written, edited, deleted, resolved or reopened, or the threads' lines moved. */
    fun commentsChanged(pageId: String) {
        val id = pageId.lowercase()
        _commentsSignal.value = _commentsSignal.value + (id to ((_commentsSignal.value[id] ?: 0) + 1))
    }

    /** wiki.rows.changed: rows, the schema or the views of a database changed. */
    fun rowsChanged(databaseId: String) {
        _rowsSignal.value = _rowsSignal.value + (databaseId to ((_rowsSignal.value[databaseId] ?: 0) + 1))
    }

    /** wiki.page.updated with change "props": a row's cells changed. */
    fun propsChanged(pageId: String) {
        _propsSignal.value = _propsSignal.value + (pageId to ((_propsSignal.value[pageId] ?: 0) + 1))
    }

    /** Whether there is a tree to show (from the server, or kept on this device). */
    val hasTree: Boolean get() = cursor != null

    private fun emit() {
        _version.value = _version.value + 1
    }

    /** At start: the tree kept on this device shows until the server answers. */
    fun restore() {
        val kept = store.wikiTree() ?: return
        pages = kept.pages.associateBy { it.id }
        cursor = kept.cursor
        etag = kept.etag
        supported = true
        emit()
    }

    /** Bootstrap's `wiki` (null: the server has no 「ドキュメント」): the tree is read, or caught up from the feed. */
    fun applyBootstrap(wiki: WikiBootstrap?) {
        if (api == null) return
        if (wiki == null) {
            if (supported || cursor != null) {
                supported = false
                pages = emptyMap()
                cursor = null
                etag = null
                recent = null
                store.saveWikiTree(null)
                emit()
            }
            return
        }
        supported = true
        val known = cursor
        when {
            known == null || wiki.changeSeq < known -> sync(tree = true)
            wiki.changeSeq > known || loadError != null -> sync(tree = false)
        }
        // M157: after (re)connecting the favorites are read again (wiki.favorites.updated may have been missed).
        reloadFavorites()
        // M224: and the recent pages, once something showed them (the Docs list and the jump screen read them when shown).
        if (recent != null) reloadRecent()
        emit()
    }

    /** wiki.changed: the feed moved; read it after a short pause (several changes fold into one read). */
    fun changed(seq: Long) {
        if (!available) return
        val known = cursor
        if (known != null && seq <= known) return
        changesTimer?.cancel()
        changesTimer = scope.launch {
            delay(changesDelayMs)
            changesTimer = null
            sync(tree = known == null)
        }
    }

    /** group.updated, my role changed, 再読み込み: who can read what may have changed — the tree again (ETag). */
    fun reloadTree() {
        if (available) sync(tree = true)
    }

    /** M225: after a move or a restore from here: the feed at once (the siblings' places, the subtree's access). */
    fun catchUp() {
        if (available) sync(tree = false)
    }

    /**
     * M225: a page this device moved to the trash leaves the tree at once with everything below it (the feed says the
     * same a moment later); the favorites and the recent pages lose it too.
     */
    fun removeLocal(pageId: String) {
        val gone = WikiTree.descendants(pages, pageId) + pageId
        if (pages.keys.none { it in gone } && favorites?.none { it.id in gone } != false && recent?.none { it.id in gone } != false) return
        pages = pages - gone
        gone.forEach { refs.remove(it) }
        favorites = WikiLook.withoutRemoved(favorites, gone)
        recent = WikiRecent.withoutRemoved(recent, gone)
        if (cursor != null) persist()
        emit()
    }

    /**
     * M225: a page whose meta this device changed (a move's answer): the tree's row takes all of it, its place too (the
     * feed's next read confirms the siblings').
     */
    fun noteMoved(item: PageItem) {
        if (item.kind == "row" || cursor == null) return
        pages = pages + (item.id to item)
        sources[item.id]?.applyMeta(item)
        persist()
        emit()
    }

    /** Reads the feed (or the tree), one read at a time; a request while one runs reads again after it. */
    private fun sync(tree: Boolean) {
        val api = api ?: return
        if (tree) wantTree = true
        if (running?.isActive == true) {
            again = true
            return
        }
        running = scope.launch {
            do {
                again = false
                val full = wantTree || cursor == null
                wantTree = false
                syncing = true
                emit()
                try {
                    if (full) readTree(api) else readChanges(api)
                    loadError = null
                } catch (e: CancellationException) {
                    throw e
                } catch (e: Exception) {
                    Log.w("WikiHub", "could not read the tree", e)
                    loadError = e
                } finally {
                    syncing = false
                    emit()
                }
            } while (again)
        }
    }

    private suspend fun readTree(api: WikiApi) {
        val (tree, tag) = api.wikiTree(etag.takeIf { cursor != null })
        if (tree == null) return // 304: what is here is current
        val before = pages
        pages = tree.pages.filter { it.kind != "row" }.associateBy { it.id }
        cursor = tree.cursor
        etag = tag
        before.keys.filter { it !in pages }.forEach(::vanished)
        persist()
    }

    private suspend fun readChanges(api: WikiApi) {
        val since = cursor ?: return readTree(api)
        val changes = api.wikiChanges(since)
        if (changes.reset) return readTree(api)
        pages = WikiTree.apply(pages, changes)
        cursor = changes.cursor
        changes.removed.forEach(::vanished)
        changes.pages.forEach { page -> refs.remove(page.id) }
        // M157: an open page takes a lock or look the feed brings (an event missed while away).
        changes.pages.forEach { page -> sources[page.id]?.applyMeta(page) }
        persist()
        // M157 (WIKI.md §33.3): a page gone from the feed leaves the favorites at once; what else changed (a share taken
        // away, a page back from the trash) the favorites' read says.
        favorites = WikiLook.withoutRemoved(favorites, changes.removed)
        if (changes.pages.isNotEmpty() || changes.removed.isNotEmpty()) reloadFavorites()
        // M224: the same for the recent pages (only once read: nothing asks for a list no screen showed).
        recent = WikiRecent.withoutRemoved(recent, changes.removed)
        if (recent != null && (changes.pages.isNotEmpty() || changes.removed.isNotEmpty())) reloadRecent()
    }

    /** A page left my tree (trash, purged, no longer mine to read): an open one reads again and finds out (404). */
    private fun vanished(pageId: String) {
        refs.remove(pageId)
        savers[pageId]?.remoteVersion(Long.MAX_VALUE)
    }

    private fun persist() {
        store.saveWikiTree(WikiTreeSnapshot(pages.values.toList(), cursor ?: 0, etag))
    }

    /**
     * wiki.page.updated: the tree's row takes the new title and icon; an open page reads again unless typing. M157: the
     * open page takes its cover, look and lock at once too.
     */
    fun pageUpdated(meta: PageItem) {
        pages = WikiTree.applyMeta(pages, meta)
        sources[meta.id]?.applyMeta(meta)
        savers[meta.id]?.remoteVersion(meta.version)
        emit()
    }

    // --- M157: favorites (WIKI.md §33.2 / §33.3) ------------------------------------------------------

    /** My favorites in my order (live pages I can read); null until read. */
    var favorites: List<PageItem>? = null
        private set
    private var favoritesRead: Job? = null
    private var favoritesAgain = false

    /** GET /wiki/favorites again (after connecting, wiki.changed and wiki.favorites.updated); one read at a time. */
    fun reloadFavorites() {
        val api = api ?: return
        if (!supported) return
        if (favoritesRead?.isActive == true) {
            favoritesAgain = true
            return
        }
        favoritesRead = scope.launch {
            do {
                favoritesAgain = false
                try {
                    favorites = api.wikiFavorites().pages
                    emit()
                } catch (e: CancellationException) {
                    throw e
                } catch (e: Exception) {
                    Log.w("WikiHub", "could not read the favorites", e)
                }
            } while (favoritesAgain)
        }
    }

    fun isFavorite(pageId: String): Boolean = favorites?.any { it.id == pageId } == true

    /** ☆: adds or removes the page; the list is the server's answer. Throws what the server said. */
    suspend fun setFavorite(pageId: String, on: Boolean) {
        val api = api ?: return
        favorites = (if (on) api.favoriteWikiPage(pageId) else api.unfavoriteWikiPage(pageId)).pages
        emit()
    }

    /** A favorite one place up or down (PUT with `before_id` / `after_id`). */
    suspend fun moveFavorite(pageId: String, up: Boolean) {
        val api = api ?: return
        val (before, after) = WikiLook.moveTarget(favorites.orEmpty(), pageId, up) ?: return
        favorites = api.favoriteWikiPage(pageId, before, after).pages
        emit()
    }

    // --- M228: follows (WIKI.md §34.3-9) ---------------------------------------------------------------

    /**
     * Whether I follow the page, as the open page knows it: its last read (200; a 304 keeps it), the toggle's answer and
     * wiki.follow.updated. False for a page not open here (nothing shows it).
     */
    fun isFollowing(pageId: String): Boolean = source(pageId)?.page?.value?.following == true

    /** 「フォロー」 / 「フォローをやめる」: the open page takes the server's answer at once. Throws what the server said. */
    suspend fun setFollowing(pageId: String, on: Boolean): FollowOut? {
        val api = api ?: return null
        val out = if (on) api.followWikiPage(pageId) else api.unfollowWikiPage(pageId)
        followUpdated(pageId, out.following)
        return out
    }

    /** wiki.follow.updated (another device of mine, or I made / commented on the page): the open page's toggle follows. */
    fun followUpdated(pageId: String, following: Boolean) {
        val source = source(pageId) ?: return
        source.applyFollowing(following)
        emit()
    }

    private fun source(pageId: String): WikiPageSource? =
        sources[pageId] ?: sources.entries.firstOrNull { it.key.equals(pageId, ignoreCase = true) }?.value

    // --- M224: the recent pages (WIKI.md §34.3-6) ---------------------------------------------------------

    /** The pages I opened lately, newest first (GET /wiki/recent with my visits here since, [WikiRecent.merge]); null until read. */
    var recent: List<RecentPage>? = null
        private set
    private var recentRead: Job? = null
    private var recentAgain = false
    /** When I opened each page on this device this session (the server writes a visit at most once every 10 minutes). */
    private val visits = HashMap<String, Instant>()
    /** A page opened that this device knew nothing of yet (a row outside the tree): it goes first once read. */
    private var visiting: String? = null

    /**
     * GET /wiki/recent again (the Docs list and the jump screen when they show, 再読み込み, and once read: after
     * connecting and the feed); one read at a time. A failure keeps the list as it is.
     */
    fun reloadRecent() {
        val api = api ?: return
        if (!supported) return
        if (recentRead?.isActive == true) {
            recentAgain = true
            return
        }
        recentRead = scope.launch {
            do {
                recentAgain = false
                try {
                    val got = api.wikiRecent(WikiRecent.LIMIT).pages
                    recent = WikiRecent.merge(got, visits)
                    emit()
                } catch (e: CancellationException) {
                    throw e
                } catch (e: Exception) {
                    Log.w("WikiHub", "could not read the recent pages", e)
                }
            } while (recentAgain)
        }
    }

    /**
     * A page shown (DocPagePane): first in [recent] at once — the server writes the visit when it reads the page, but
     * at most once every 10 minutes, so the time is kept here too.
     */
    fun visited(pageId: String) {
        val at = Instant.ofEpochMilli(options.now())
        visits[pageId] = at
        val item = recent?.firstOrNull { it.id == pageId }?.item ?: pages[pageId] ?: sources[pageId]?.page?.value?.item
        if (item == null) {
            visiting = pageId
            return
        }
        visiting = null
        val list = recent ?: return
        recent = WikiRecent.visit(list, item, at)
        emit()
    }

    /** M157: a lock's PATCH answered: the tree's row and the open page take it at once (the event follows). */
    fun noteMeta(page: PageOut) {
        noteItem(page.item)
        pages = WikiTree.applyMeta(pages, page.item)
        sources[page.id]?.applyMeta(page.item)
        emit()
    }

    // --- titles of linked pages --------------------------------------------------------------------

    fun label(pageId: String): PageLabel {
        pages[pageId]?.let { return PageLabel.Known(it.title, it.icon) }
        if (!refs.containsKey(pageId)) return PageLabel.Unknown
        val ref = refs[pageId] ?: return PageLabel.Hidden
        return PageLabel.Known(ref.title, ref.icon)
    }

    /** Links outside the tree (or not known yet) are asked about once a session (POST /wiki/pages/resolve, 200 at a time). */
    fun resolve(ids: Collection<String>) {
        val api = api ?: return
        if (!supported) return
        val need = ids.filter { it !in pages && !refs.containsKey(it) && asking.add(it) }
        if (need.isEmpty()) return
        need.chunked(200).forEach { chunk ->
            scope.launch {
                try {
                    val found = api.resolveWikiPages(chunk).associateBy { it.id }
                    chunk.forEach { id -> refs[id] = found[id] }
                    emit()
                } catch (e: CancellationException) {
                    throw e
                } catch (e: Exception) {
                    Log.w("WikiHub", "could not resolve page links", e)
                } finally {
                    asking.removeAll(chunk.toSet())
                }
            }
        }
    }

    /** A page this device made or read (create's answer, a link opened): into the tree when it belongs there. */
    fun noteItem(item: PageItem) {
        // M146: templates never show in the tree (the server leaves them out too).
        if (item.kind == "row" || item.isTemplate || cursor == null) return
        val known = pages[item.id]
        if (known != null && known.version > item.version) return
        // A page whose parent I cannot read comes with parent_id null; one I just made has its place already.
        pages = pages + (item.id to item)
        refs.remove(item.id)
        persist()
        emit()
    }

    // --- the save loops ---------------------------------------------------------------------------

    private suspend fun <T> onIo(work: () -> T): T = options.io?.let { withContext(it) { work() } } ?: work()

    private fun open(pageId: String): Pair<CanvasSaver, WikiPageSource>? {
        val api = api ?: return null
        val saver = savers[pageId]
        val source = sources[pageId]
        if (saver != null && source != null) return saver to source
        val made = WikiPageSource(pageId, api) { page ->
            // M224: a page opened before this device knew anything of it (a row): first in the recent pages now.
            if (visiting == page.id) {
                visiting = null
                recent?.let {
                    recent = WikiRecent.visit(it, page.item, visits[page.id] ?: Instant.ofEpochMilli(options.now()))
                    emit()
                }
            }
            if (pages.containsKey(page.id)) {
                val known = pages.getValue(page.id)
                if (page.version >= known.version) {
                    pages = pages + (page.id to page.item.copy(parentId = known.parentId, position = known.position.ifEmpty { page.position }))
                    emit()
                }
            } else if (openTitles[page.id] != page.title) {
                // M124: a page outside the tree (a row): the bar's title and icon come from here.
                openTitles[page.id] = page.title
                emit()
            }
        }
        val loop = CanvasSaver(
            pageId, WIKI_CHANNEL, made, scope, options, store.pendingPage(pageId),
            cached = {
                onIo { store.cachedPage(pageId) }?.let { copy ->
                    made.seed(copy.page)
                    CachedCanvas(copy.page.toCanvas(), copy.fetchedAt)
                }
            },
            remember = { got -> if (got == null) store.uncachePage(pageId) else made.page.value?.let { store.cachePage(it, options.now()) } },
        ) { state -> store.setPendingPage(pageId, state) }
        savers[pageId] = loop
        sources[pageId] = made
        loop.load()
        return loop to made
    }

    /** A screen shows the page; the returned function lets go (what is typed is saved, §4.4). */
    fun hold(pageId: String): Triple<CanvasSaver?, WikiPageSource?, () -> Unit> {
        val opened = open(pageId)
        holds[pageId] = (holds[pageId] ?: 0) + 1
        var released = false
        return Triple(opened?.first, opened?.second) release@{
            if (released) return@release
            released = true
            val left = (holds[pageId] ?: 1) - 1
            if (left > 0) holds[pageId] = left else holds.remove(pageId)
            val saver = opened?.first ?: return@release
            saver.flush()
            scope.launch {
                saver.settled()
                dropIfIdle(pageId)
            }
        }
    }

    fun current(pageId: String): CanvasSaver? = savers[pageId]

    /** M124: an open page as last read (a row is not in the tree: its title, icon and kind are here). */
    fun openPage(pageId: String): PageOut? = sources[pageId]?.page?.value

    private val openTitles = HashMap<String, String>()

    private fun dropIfIdle(pageId: String) {
        val saver = savers[pageId] ?: return
        if (holds.containsKey(pageId) || saver.unsaved) return
        saver.dispose()
        savers.remove(pageId)
        sources.remove(pageId)
    }

    /** After (re)connecting: failed saves go out, open pages are read again, edits kept from before a restart resume. */
    fun online() {
        if (api == null) return
        _reconnects.value = _reconnects.value + 1
        savers.values.toList().forEach { it.online() }
        store.pendingPages().forEach { (pageId, _) ->
            if (savers.containsKey(pageId)) return@forEach
            val saver = open(pageId)?.first ?: return@forEach
            scope.launch {
                saver.settled()
                dropIfIdle(pageId)
            }
        }
    }

    fun flushAll() {
        savers.values.toList().forEach { it.flush() }
    }

    suspend fun settleAll() {
        savers.values.toList().forEach { it.settled() }
    }

    fun stop() {
        changesTimer?.cancel()
        running?.cancel()
        favoritesRead?.cancel()
        favorites = null
        recentRead?.cancel()
        recent = null
        visits.clear()
        visiting = null
        savers.values.forEach { it.dispose() }
        savers.clear()
        sources.clear()
        holds.clear()
        embeds.close()
    }
}
