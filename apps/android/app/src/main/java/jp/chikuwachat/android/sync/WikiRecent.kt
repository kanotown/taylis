package jp.chikuwachat.android.sync

import jp.chikuwachat.android.api.PageItem
import jp.chikuwachat.android.api.RecentPage
import java.time.Instant
import java.time.OffsetDateTime

/*
 * M224 (docs/WIKI.md §34.3-6): 「最近」 — the pages I opened lately, as pure functions (WikiRecentTest). The server keeps
 * my visits (it writes one when GET /wiki/pages/{id} reads a page, at most once every 10 minutes) and answers GET
 * /wiki/recent with the live pages I can read now, the newest first, rows and templates too (Android opens both by id,
 * like a favorite). A page opened here goes first at once; my visits of this session are kept so that a page opened
 * again within the server's 10 minutes does not fall back behind the others when the list is read again.
 */
object WikiRecent {
    /** What GET /wiki/recent asks for: the Docs list's 「もっと見る」 shows up to this many. */
    const val LIMIT = 20

    /** The Docs list's 「最近」 before 「もっと見る」, and the jump screen's 「最近のページ」. */
    const val SHOWN = 5

    /** `visited_at` as an instant (an unreadable one: the oldest). */
    fun instant(iso: String): Instant =
        runCatching { OffsetDateTime.parse(iso).toInstant() }.recoverCatching { Instant.parse(iso) }.getOrDefault(Instant.EPOCH)

    /**
     * The server's list with my visits on this device since: each page at the later of the two times, the newest first
     * (ties keep the server's order), at most `limit`. A page the server left out (in the trash, no longer shared with
     * me) stays out: the server says what I can read.
     */
    fun merge(server: List<RecentPage>, visits: Map<String, Instant>, limit: Int = LIMIT): List<RecentPage> =
        server.distinctBy { it.id }
            .mapIndexed { index, page ->
                val theirs = instant(page.visitedAt)
                val mine = visits[page.id]?.takeIf { it.isAfter(theirs) }
                Ranked(if (mine != null) page.copy(visitedAt = mine.toString()) else page, mine ?: theirs, index)
            }
            .sortedWith(compareByDescending<Ranked> { it.at }.thenBy { it.index })
            .map { it.page }
            .take(limit)

    private class Ranked(val page: RecentPage, val at: Instant, val index: Int)

    /** A page opened here: first in the list (once), opened `at`. */
    fun visit(list: List<RecentPage>, item: PageItem, at: Instant, limit: Int = LIMIT): List<RecentPage> =
        (listOf(RecentPage.of(item, at.toString())) + list.filter { it.id != item.id }).take(limit)

    /** Pages the change feed removed (trash, purged, unshared) leave the list at once. */
    fun withoutRemoved(list: List<RecentPage>?, removed: Collection<String>): List<RecentPage>? {
        if (list == null || removed.isEmpty()) return list
        val gone = removed.toSet()
        return list.filter { it.id !in gone }
    }

    /** What a list shows: the tree's row when it has the page (its title and icon follow the feed), else the answer's. */
    fun shown(list: List<RecentPage>, pages: Map<String, PageItem>, limit: Int = LIMIT): List<PageItem> =
        list.take(limit).map { pages[it.id] ?: it.item }
}
