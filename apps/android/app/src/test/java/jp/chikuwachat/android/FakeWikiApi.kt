package jp.chikuwachat.android

import jp.chikuwachat.android.api.ApiException
import jp.chikuwachat.android.api.CanvasConflict
import jp.chikuwachat.android.api.Codec
import jp.chikuwachat.android.api.PageConflictDetails
import jp.chikuwachat.android.api.PageCrumb
import jp.chikuwachat.android.api.PageItem
import jp.chikuwachat.android.api.PageOut
import jp.chikuwachat.android.api.PageRef
import jp.chikuwachat.android.api.PageSaveOut
import jp.chikuwachat.android.api.PageSearchOut
import jp.chikuwachat.android.api.WikiChangesOut
import jp.chikuwachat.android.api.WikiTreeOut
import jp.chikuwachat.android.sync.WikiApi

/** A page as the tests write it. */
fun page(
    id: String, parent: String? = null, position: String = "a", title: String = id, level: String = "edit", private: Boolean = false,
    version: Long = 1, kind: String = "page", icon: String? = null,
) = PageItem(
    id = id, parentId = parent, position = position, kind = kind, title = title, icon = icon, version = version, headRevId = "r$version",
    metaSeq = 1, createdBy = "u1", updatedBy = "u1", createdAt = "2026-10-07T00:00:00Z", updatedAt = "2026-10-07T00:00:00Z",
    myLevel = level, private = private,
)

/**
 * M122: 「ドキュメント」 on a pretend server — the tree with its ETag, a change feed the test fills, and pages with the save
 * protocol of CANVAS.md §4.4 reduced to "the base is the head, or 409 page_conflict" (the merge is the server's own tests').
 */
class FakeWikiApi : WikiApi {
    var tree = WikiTreeOut(emptyList(), 0)
    var treeEtag = "\"t1\""
    /** What GET /wiki/changes answers next (by `since`), else nothing changed. */
    val changes = HashMap<Long, WikiChangesOut>()
    val calls = ArrayList<String>()
    val failures = ArrayDeque<Throwable>()

    // One page with a body.
    var pageId = "p1"
    var body = ""
    var version = 1L
    var head = "r1"
    var level = "edit"
    var crumbs = listOf(PageCrumb(null, null, null, false))
    val saves = ArrayList<List<String>>()
    var conflictNext = false

    val refs = HashMap<String, PageRef>()

    private fun fail() { failures.removeFirstOrNull()?.let { throw it } }

    fun pageOut(): PageOut = PageOut(
        id = pageId, parentId = null, position = "a", title = "マニュアル", version = version, headRevId = head, myLevel = level,
        createdBy = "u1", updatedBy = "u2", createdAt = "2026-10-07T00:00:00Z", updatedAt = "2026-10-07T00:00:00Z", body = body,
        breadcrumbs = crumbs, children = emptyList(), following = following,
    )

    override suspend fun wikiTree(etag: String?): Pair<WikiTreeOut?, String?> {
        calls.add("tree " + (etag ?: "-"))
        fail()
        return if (etag == treeEtag) null to etag else tree to treeEtag
    }

    override suspend fun wikiChanges(since: Long): WikiChangesOut {
        calls.add("changes $since")
        fail()
        return changes.remove(since) ?: WikiChangesOut(cursor = since)
    }

    override suspend fun wikiPage(pageId: String, etag: String?): PageOut? {
        calls.add("page $pageId " + (etag ?: "-"))
        fail()
        if (pageId != this.pageId) throw ApiException.Api(404, "page_not_found", "Page not found")
        // M228: the server's ETag says whether I follow the page too.
        return if (etag == "\"v$version-$level${if (following) "-f" else ""}\"") null else pageOut()
    }

    override suspend fun saveWikiPage(pageId: String, baseRevId: String, body: String, clientSaveId: String, onConflict: String): PageSaveOut {
        saves.add(listOf(baseRevId, body, clientSaveId, onConflict))
        fail()
        if (level == "view") throw ApiException.Api(403, "page_edit_restricted", "View only")
        if (conflictNext && onConflict == "fail") {
            conflictNext = false
            val details = Codec.snake.encodeToJsonElement(
                PageConflictDetails.serializer(),
                PageConflictDetails(pageOut().copy(breadcrumbs = null, children = null), listOf(CanvasConflict("a", body, this.body, 1, 1))),
            )
            throw ApiException.Api(409, "page_conflict", "Conflict", details)
        }
        version += 1
        head = "r$version"
        this.body = body
        return PageSaveOut(pageOut().copy(breadcrumbs = null, children = null), head, merged = false)
    }

    override suspend fun createWikiPage(parentId: String?, title: String?, access: String, tz: String?, clientSaveId: String, template: jp.chikuwachat.android.sync.PageTemplateChoice?): PageOut {
        calls.add("create ${parentId ?: "-"} ${title ?: "-"} $access")
        fail()
        return PageOut(id = "new", parentId = parentId, title = title ?: "無題", myLevel = "full", headRevId = "r1", version = 1)
    }

    override suspend fun renameWikiPage(pageId: String, title: String): PageOut = pageOut().copy(title = title)

    override suspend fun resolveWikiPages(ids: List<String>): List<PageRef> {
        calls.add("resolve " + ids.joinToString(","))
        fail()
        return ids.mapNotNull { refs[it] }
    }

    override suspend fun wikiBacklinks(pageId: String): List<PageItem> = emptyList()

    // M157: the lock and the favorites (kept out of `calls`, which the tree's tests compare whole).
    var locked = false
    val favorites = ArrayList<PageItem>()
    val favoriteCalls = ArrayList<String>()

    override suspend fun setWikiPageLocked(pageId: String, locked: Boolean): PageOut {
        favoriteCalls.add("lock $pageId $locked")
        if (level != "full") throw ApiException.Api(403, "page_manage_restricted", "Full access only")
        this.locked = locked
        return pageOut().copy(locked = locked, lockedBy = if (locked) "u1" else null, lockedAt = if (locked) "2026-12-03T00:00:00Z" else null)
    }

    override suspend fun wikiFavorites(): jp.chikuwachat.android.api.FavoritesOut {
        favoriteCalls.add("favorites")
        return jp.chikuwachat.android.api.FavoritesOut(favorites.toList())
    }

    override suspend fun favoriteWikiPage(pageId: String, beforeId: String?, afterId: String?): jp.chikuwachat.android.api.FavoritesOut {
        favoriteCalls.add("favorite $pageId ${beforeId ?: "-"} ${afterId ?: "-"}")
        val item = favorites.firstOrNull { it.id == pageId } ?: page(pageId)
        favorites.removeAll { it.id == pageId }
        val at = when {
            beforeId != null -> favorites.indexOfFirst { it.id == beforeId }
            afterId != null -> favorites.indexOfFirst { it.id == afterId } + 1
            else -> favorites.size
        }
        favorites.add(at.coerceIn(0, favorites.size), item)
        return jp.chikuwachat.android.api.FavoritesOut(favorites.toList())
    }

    override suspend fun unfavoriteWikiPage(pageId: String): jp.chikuwachat.android.api.FavoritesOut {
        favoriteCalls.add("unfavorite $pageId")
        favorites.removeAll { it.id == pageId }
        return jp.chikuwachat.android.api.FavoritesOut(favorites.toList())
    }

    override suspend fun searchPages(q: String, limit: Int, offset: Int): PageSearchOut = PageSearchOut()

    // M224: the recent pages (newest first, as GET /wiki/recent answers), kept out of `calls` like the favorites.
    val recent = ArrayList<jp.chikuwachat.android.api.RecentPage>()
    val recentCalls = ArrayList<Int>()
    val recentFailures = ArrayDeque<Throwable>()

    override suspend fun wikiRecent(limit: Int): jp.chikuwachat.android.api.RecentPagesOut {
        recentCalls.add(limit)
        recentFailures.removeFirstOrNull()?.let { throw it }
        return jp.chikuwachat.android.api.RecentPagesOut(recent.take(limit))
    }

    // M228: whether I follow the page (in GET's answer and its ETag), kept out of `calls` like the favorites.
    var following = false
    var followReason: String? = null
    val followCalls = ArrayList<String>()
    val followFailures = ArrayDeque<Throwable>()

    override suspend fun followWikiPage(pageId: String): jp.chikuwachat.android.api.FollowOut {
        followCalls.add("PUT $pageId")
        followFailures.removeFirstOrNull()?.let { throw it }
        if (pageId != this.pageId) throw ApiException.Api(404, "page_not_found", "Page not found")
        following = true
        if (followReason == null) followReason = "manual"
        return jp.chikuwachat.android.api.FollowOut(pageId, true, followReason)
    }

    override suspend fun unfollowWikiPage(pageId: String): jp.chikuwachat.android.api.FollowOut {
        followCalls.add("DELETE $pageId")
        followFailures.removeFirstOrNull()?.let { throw it }
        if (pageId != this.pageId) throw ApiException.Api(404, "page_not_found", "Page not found")
        following = false
        followReason = null
        return jp.chikuwachat.android.api.FollowOut(pageId, false, null)
    }
}
