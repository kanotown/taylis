package jp.chikuwachat.android.api

import kotlinx.serialization.Serializable

/*
 * M122 (docs/WIKI.md §14.2, SYNC_PROTOCOL.md §17): 「ドキュメント」 — the workspace's tree of pages. The server (M120) gives
 * each person the pages they can read with their own level; bodies are saved like canvases (CANVAS.md §4.4) on the
 * /wiki endpoints. The shapes are openapi.json's PageItem / PageOut / TreeOut / ChangesOut / PageSaveOut /
 * PageConflictDetails / PageRef / PageSearchOut. Plain @Serializable data only (R8: no reflection).
 */

/** A page as I see it (the tree, the change feed, search, children, backlinks), without its body. */
@Serializable
data class PageItem(
    val id: String,
    /** Null: top level, or (for me) a page whose parent I cannot read — it shows at the top level (WIKI.md §4.6). */
    val parentId: String? = null,
    /** The order among siblings: compared as bytes, ties by id. */
    val position: String = "",
    /** page | database | row (rows never come in the tree). */
    val kind: String = "page",
    val title: String = "",
    /** One emoji or a :custom: emoji name; null for none. */
    val icon: String? = null,
    val version: Long = 0,
    val headRevId: String = "",
    val metaSeq: Long = 0,
    val inheritAccess: Boolean = true,
    val taskTotal: Int = 0,
    val taskDone: Int = 0,
    val createdBy: String = "",
    val updatedBy: String = "",
    val createdAt: String = "",
    val updatedAt: String = "",
    val deletedAt: String? = null,
    /** view | edit | full (absent from wiki.page.updated's PageMeta). */
    val myLevel: String = "view",
    /** Only I can see it: the tree's 「プライベート」 when it is top-level for me. */
    val private: Boolean = false,
    /** M145/M146: a template (a top-level page, or a database's row template); never in the tree. */
    val isTemplate: Boolean = false,
    /** M157 (WIKI.md §33.1): the cover (an image of the page; null: none) and where it is cut (0 top … 100 bottom). */
    val coverAttachmentId: String? = null,
    val coverOffset: Int = 50,
    /** M157: the page's look (everyone sees the same): full width, small text, font default | serif | mono. */
    val fullWidth: Boolean = false,
    val smallText: Boolean = false,
    val font: String = "default",
    /** M157 (§33.4): locked against changes by mistake (not a permission), by whom and when. */
    val locked: Boolean = false,
    val lockedBy: String? = null,
    val lockedAt: String? = null,
)

/** An ancestor in the breadcrumbs (root first). One I cannot read has no id, title or icon (「…」). */
@Serializable
data class PageCrumb(val id: String? = null, val title: String? = null, val icon: String? = null, val readable: Boolean = false)

/** GET /wiki/pages/{id} (and a create's answer): the page, its body, its breadcrumbs and its readable children. */
@Serializable
data class PageOut(
    val id: String,
    val parentId: String? = null,
    val position: String = "",
    val kind: String = "page",
    val title: String = "",
    val icon: String? = null,
    val version: Long = 0,
    val headRevId: String = "",
    val metaSeq: Long = 0,
    val inheritAccess: Boolean = true,
    val taskTotal: Int = 0,
    val taskDone: Int = 0,
    val createdBy: String = "",
    val updatedBy: String = "",
    val createdAt: String = "",
    val updatedAt: String = "",
    val deletedAt: String? = null,
    val myLevel: String = "view",
    val private: Boolean = false,
    /** M146: a template page (its banner) or a row template. */
    val isTemplate: Boolean = false,
    val body: String = "",
    /** Absent from a save's answer and a conflict's head (PageContent). */
    val breadcrumbs: List<PageCrumb>? = null,
    val children: List<PageItem>? = null,
    /** M157 (WIKI.md §33.1): as [PageItem]'s. */
    val coverAttachmentId: String? = null,
    val coverOffset: Int = 50,
    val fullWidth: Boolean = false,
    val smallText: Boolean = false,
    val font: String = "default",
    val locked: Boolean = false,
    val lockedBy: String? = null,
    val lockedAt: String? = null,
    /**
     * M228 (WIKI.md §34.3-9): I follow the page (its saves by others become a page_update activity item). Only GET
     * /wiki/pages/{id} says it (absent from an older server, a save's answer and a conflict's head: false here, and
     * [jp.chikuwachat.android.sync.WikiPageSource] keeps what it knew).
     */
    val following: Boolean = false,
) {
    val item: PageItem
        get() = PageItem(
            id, parentId, position, kind, title, icon, version, headRevId, metaSeq, inheritAccess, taskTotal, taskDone,
            createdBy, updatedBy, createdAt, updatedAt, deletedAt, myLevel, private, isTemplate,
            coverAttachmentId = coverAttachmentId, coverOffset = coverOffset, fullWidth = fullWidth, smallText = smallText,
            font = font, locked = locked, lockedBy = lockedBy, lockedAt = lockedAt,
        )

    /** M157: the page with the look and lock of `meta` (a wiki.page.updated or the tree's newer row): all of them, never a stale lock. */
    fun withLook(meta: PageItem): PageOut = copy(
        coverAttachmentId = meta.coverAttachmentId, coverOffset = meta.coverOffset, fullWidth = meta.fullWidth,
        smallText = meta.smallText, font = meta.font, locked = meta.locked, lockedBy = meta.lockedBy, lockedAt = meta.lockedAt,
    )
}

/** M157 (WIKI.md §33.2): GET /wiki/favorites and the answers of PUT / DELETE …/favorite — my favorites, in my order. */
@Serializable
data class FavoritesOut(val pages: List<PageItem> = emptyList())

/**
 * M228 (WIKI.md §34.3-9): PUT / DELETE /wiki/pages/{id}/follow — whether I follow the page now, and why (`reason` auto: I
 * made it or commented on it; manual: 「フォロー」; null when I do not). Lenient, like the others.
 */
@Serializable
data class FollowOut(val pageId: String, val following: Boolean = false, val reason: String? = null)

/**
 * M224 (WIKI.md §34.3-6): a page I opened lately (GET /wiki/recent) — [PageItem]'s fields as I see the page now, and
 * when I last opened it (the server writes a visit at most once every 10 minutes). Rows and templates come too.
 */
@Serializable
data class RecentPage(
    val id: String,
    val parentId: String? = null,
    val position: String = "",
    val kind: String = "page",
    val title: String = "",
    val icon: String? = null,
    val version: Long = 0,
    val headRevId: String = "",
    val metaSeq: Long = 0,
    val inheritAccess: Boolean = true,
    val taskTotal: Int = 0,
    val taskDone: Int = 0,
    val createdBy: String = "",
    val updatedBy: String = "",
    val createdAt: String = "",
    val updatedAt: String = "",
    val deletedAt: String? = null,
    val myLevel: String = "view",
    val private: Boolean = false,
    val isTemplate: Boolean = false,
    val coverAttachmentId: String? = null,
    val coverOffset: Int = 50,
    val fullWidth: Boolean = false,
    val smallText: Boolean = false,
    val font: String = "default",
    val locked: Boolean = false,
    val lockedBy: String? = null,
    val lockedAt: String? = null,
    /** ISO 8601, when I last opened it. */
    val visitedAt: String = "",
) {
    val item: PageItem
        get() = PageItem(
            id, parentId, position, kind, title, icon, version, headRevId, metaSeq, inheritAccess, taskTotal, taskDone,
            createdBy, updatedBy, createdAt, updatedAt, deletedAt, myLevel, private, isTemplate,
            coverAttachmentId = coverAttachmentId, coverOffset = coverOffset, fullWidth = fullWidth, smallText = smallText,
            font = font, locked = locked, lockedBy = lockedBy, lockedAt = lockedAt,
        )

    companion object {
        /** A page as this device knows it, opened at `visitedAt` (the local list's optimistic entry). */
        fun of(item: PageItem, visitedAt: String): RecentPage = RecentPage(
            item.id, item.parentId, item.position, item.kind, item.title, item.icon, item.version, item.headRevId, item.metaSeq,
            item.inheritAccess, item.taskTotal, item.taskDone, item.createdBy, item.updatedBy, item.createdAt, item.updatedAt,
            item.deletedAt, item.myLevel, item.private, item.isTemplate, item.coverAttachmentId, item.coverOffset, item.fullWidth,
            item.smallText, item.font, item.locked, item.lockedBy, item.lockedAt, visitedAt,
        )
    }
}

/** M224: GET /wiki/recent — the pages I opened lately, the newest first (only the live ones I can read now). */
@Serializable
data class RecentPagesOut(val pages: List<RecentPage> = emptyList())

/** GET /wiki/tree: every page I can read and where the change feed goes on from. */
@Serializable
data class WikiTreeOut(val pages: List<PageItem> = emptyList(), val cursor: Long = 0)

/** GET /wiki/changes?since=: pages that changed (readable), ids to drop, the next `since`; `reset`: read the tree again. */
@Serializable
data class WikiChangesOut(
    val pages: List<PageItem> = emptyList(),
    val removed: List<String> = emptyList(),
    val cursor: Long = 0,
    val reset: Boolean = false,
)

/** PUT /wiki/pages/{id}/content: the page now (PageContent) and the version holding exactly what was sent. */
@Serializable
data class PageSaveOut(val page: PageOut, val submittedRevId: String, val merged: Boolean = false)

/** 409 page_conflict / page_base_expired: `details` (the same as a canvas's, with the page as `head`). */
@Serializable
data class PageConflictDetails(val head: PageOut, val conflicts: List<CanvasConflict> = emptyList(), val timedOut: Boolean = false)

/** POST /wiki/pages/resolve: only the pages I can read come back. */
@Serializable
data class PageRef(val id: String, val title: String = "", val icon: String? = null, val kind: String = "page")

/** In GET /sync/bootstrap: the change feed's position (absent: the server has no 「ドキュメント」). */
@Serializable
data class WikiBootstrap(val changeSeq: Long = 0)

/** GET /search/pages's hit. */
@Serializable
data class PageSearchHit(val page: PageItem, val snippet: String = "", val score: Double = 0.0)

@Serializable
data class PageSearchOut(
    val hits: List<PageSearchHit> = emptyList(),
    val keywords: List<String> = emptyList(),
    val filters: SearchFilters? = null,
    val limit: Int = 0,
    val offset: Int = 0,
    val hasMore: Boolean = false,
    val total: Int = 0,
    val totalCapped: Boolean = false,
)

/**
 * A page_mention / page_shared activity item's page (asked for with `include=page_mention` / `page_shared`). M227: a
 * page_comment item's too (`include=page_comment`), with the thread it opens and the comment its excerpt is from.
 * M228: a page_update item's (`include=page_update`): someone else saved a page I follow — `revId` the newest version,
 * `fromRevId` the one before the first save (null: the page's first), the lines the saves added and removed; no excerpt.
 */
@Serializable
data class ActivityPage(
    val itemId: String,
    val pageId: String,
    val title: String = "",
    val icon: String? = null,
    val excerpt: String = "",
    val revId: String? = null,
    val level: String? = null,
    val threadId: String? = null,
    val commentId: String? = null,
    val fromRevId: String? = null,
    val linesAdded: Int? = null,
    val linesRemoved: Int? = null,
)

/** wiki.mentioned / wiki.shared (to me): who did it and where. Lenient, like CanvasMentioned. */
@Serializable
data class WikiNotice(val pageId: String, val title: String = "", val byUserId: String? = null, val level: String? = null, val revId: String? = null)

/** M146 (WIKI.md §24.3): GET /wiki/templates — the template pages I can read (newest first) and the built-in ones. */
@Serializable
data class WikiTemplatesOut(val pages: List<PageItem> = emptyList(), val builtins: List<CanvasTemplateOut> = emptyList())

/** M146: POST /wiki/pages/{id}/duplicate — the copy, and for a row its cells. */
@Serializable
data class PageDuplicateOut(val page: PageOut, val row: DbRowWithRefs? = null)

// --- M225 (docs/WIKI.md §34.3-7): the phone's history, trash, move, sharing (read only) and page info ---------------

/** GET /wiki/pages/{id}/revisions: a version of a page (as the canvas's, with `page_id`). `props`: a row's cells, `import`: Notion. */
@Serializable
data class PageRevisionMeta(
    val id: String,
    val pageId: String = "",
    val version: Long? = null,
    /** create | save | merge | side | restore | erased | props | import. */
    val kind: String,
    val parentRevId: String? = null,
    val authorId: String,
    val title: String = "",
    val label: String? = null,
    val linesAdded: Int = 0,
    val linesRemoved: Int = 0,
    val createdAt: String,
) {
    /** The history screen is the canvas's ([jp.chikuwachat.android.ui.HistoryDialog]): the same fields under its names. */
    fun toCanvas(): CanvasRevisionMeta = CanvasRevisionMeta(
        id = id, canvasId = pageId, version = version, kind = kind, parentRevId = parentRevId, authorId = authorId, title = title,
        label = label, linesAdded = linesAdded, linesRemoved = linesRemoved, createdAt = createdAt,
    )
}

@Serializable
data class PageRevisionPage(val items: List<PageRevisionMeta> = emptyList(), val nextCursor: String? = null) {
    fun toCanvas(): CanvasRevisionPage = CanvasRevisionPage(items.map { it.toCanvas() }, nextCursor)
}

/** GET /wiki/pages/{id}/revisions/{rev}: a version with its body. */
@Serializable
data class PageRevisionOut(
    val id: String,
    val pageId: String = "",
    val version: Long? = null,
    val kind: String,
    val authorId: String,
    val title: String = "",
    val label: String? = null,
    val createdAt: String,
    val body: String = "",
) {
    fun toCanvas(): CanvasRevisionOut = CanvasRevisionOut(id, pageId, version, kind, authorId, title, label, createdAt, body)
}

/** A principal whose level on a moved page would change (POST /wiki/pages/{id}/move). */
@Serializable
data class WikiAccessChange(
    /** workspace | group | user. */
    val principalType: String,
    val principalId: String? = null,
    /** view | edit | full; null: none. */
    val before: String? = null,
    val after: String? = null,
)

/** POST /wiki/pages/{id}/move's answer: who would gain or lose access (a dry run), or the page after the move. */
@Serializable
data class WikiMoveOut(
    val dryRun: Boolean = false,
    val page: PageItem? = null,
    val changes: List<WikiAccessChange> = emptyList(),
    /** Nobody could manage the page there: only a move that keeps its access (keep_access) is possible. */
    val managerLost: Boolean = false,
)

/** An own entry of GET /wiki/pages/{id}/access. */
@Serializable
data class WikiGrant(val principalType: String, val principalId: String? = null, val level: String = "view")

/** An effective entry of GET /wiki/pages/{id}/access, with where it comes from. */
@Serializable
data class WikiEffectiveGrant(
    val principalType: String,
    val principalId: String? = null,
    val level: String = "view",
    /** The page whose own entry gives it (this one or an ancestor); null: an ancestor I cannot read. */
    val sourcePageId: String? = null,
    val inherited: Boolean = false,
    /** The ancestor's title when I can read it (「〇〇から」). */
    val sourceTitle: String? = null,
)

@Serializable
data class WikiAccessOut(
    val pageId: String,
    val inheritAccess: Boolean = true,
    val own: List<WikiGrant> = emptyList(),
    val effective: List<WikiEffectiveGrant> = emptyList(),
    val myLevel: String = "view",
)

/** M224 (WIKI.md §34.10): an author of a page's versions (GET /wiki/pages/{id}/info). */
@Serializable
data class PageEditorOut(val userId: String, val versions: Int = 0, val lastEditedAt: String = "")

/** M224: how many people opened the page in the last `days` days and how often (never who). */
@Serializable
data class PageViewsOut(val days: Int = 30, val viewers: Int = 0, val views: Int = 0)

/** M224: GET /wiki/pages/{id}/info — counts and dates for whoever can read the page. */
@Serializable
data class PageInfoOut(
    val pageId: String,
    val createdAt: String = "",
    val createdBy: String = "",
    val updatedAt: String = "",
    val updatedBy: String = "",
    val versions: Int = 0,
    val backlinks: Int = 0,
    val children: Int = 0,
    val editors: List<PageEditorOut> = emptyList(),
    val views: PageViewsOut = PageViewsOut(),
)

/**
 * M224: one entry of 「ページの記録」 (GET /wiki/pages/{id}/activity). `kind`: created | edited | imported | version_restored |
 * revision_erased | renamed | icon_changed | moved | trashed | restored | locked | unlocked | access_changed |
 * schema_changed | view_changed (an unknown one shows its actor only).
 */
@Serializable
data class PageActivityItem(
    val kind: String,
    val at: String = "",
    val actorId: String? = null,
    val count: Int = 1,
    val since: String? = null,
    val titleBefore: String? = null,
    val titleAfter: String? = null,
    val iconBefore: String? = null,
    val iconAfter: String? = null,
    /** null: the top level; a page I cannot read now has no id or title (「…」). */
    val fromParent: PageCrumb? = null,
    val toParent: PageCrumb? = null,
)

@Serializable
data class PageActivityPage(val items: List<PageActivityItem> = emptyList(), val nextCursor: String? = null)

// --- M227 (docs/WIKI.md §34.11, §34.3-8): page comments on the phone (the M226 API as it is) ---------------------------

/**
 * Where a thread points (kept outside the body; the server moves it on every new head). `state`: ok (the lines hold the
 * quote) or orphaned (the words are gone: 「元の文は変わりました」, no mark). `revId`: the version the lines are of.
 */
@Serializable
data class CommentAnchorOut(
    val lineStart: Int,
    val lineEnd: Int,
    val quote: String = "",
    val prefix: String = "",
    val suffix: String = "",
    val state: String = "ok",
    val revId: String? = null,
)

/** One comment; `body` is written as a message is (`<@id>` mentions) and "" once deleted. */
@Serializable
data class CommentOut(
    val id: String,
    val threadId: String,
    val authorId: String,
    val body: String = "",
    val createdAt: String = "",
    val editedAt: String? = null,
    /** Deleted while its thread still has live comments (「このコメントは削除されました」). */
    val deleted: Boolean = false,
)

/** A thread: its id is its first comment's; `anchor` null is a comment on the whole page. Comments oldest first. */
@Serializable
data class CommentThreadOut(
    val id: String,
    val pageId: String = "",
    val anchor: CommentAnchorOut? = null,
    val resolvedAt: String? = null,
    val resolvedBy: String? = null,
    val createdAt: String = "",
    /** The newest comment's time. */
    val lastAt: String = "",
    /** Live comments by others after my read position. */
    val unreadCount: Int = 0,
    val comments: List<CommentOut> = emptyList(),
)

/**
 * GET /wiki/pages/{id}/comments: the open threads (ranges by their first line, then the whole page's) then the resolved
 * ones (the latest 100). `readAt`: how far I have read (null: never); `unreadCount`: the bar's dot.
 */
@Serializable
data class CommentsOut(
    val pageId: String = "",
    val headRevId: String? = null,
    val threads: List<CommentThreadOut> = emptyList(),
    val openCount: Int = 0,
    val resolvedCount: Int = 0,
    val readAt: String? = null,
    val unreadCount: Int = 0,
)

/**
 * A new thread's place: lines of the body as shown (0-based, inclusive) and the words as a reader sees them (a phone
 * sends a block's lines and the first 60 characters of its text, docs/WIKI.md §34.11). `revId`: the version the lines
 * are of (null: the head).
 */
@Serializable
data class CommentAnchorIn(
    val lineStart: Int,
    val lineEnd: Int,
    val quote: String,
    val prefix: String = "",
    val suffix: String = "",
    val revId: String? = null,
)

/** PUT /wiki/pages/{id}/comments/read's answer: the position kept (never back, never past now). */
@Serializable
data class CommentsReadOut(val readAt: String = "")

/**
 * wiki.commented (to me, while I can read the page): a comment mentions me (`reason` mention), answers a thread I wrote
 * in (thread) or (M228) is new on a page I follow (follow; any other value reads the same). The activity item
 * page_comment and a push come with it. Lenient, like WikiNotice.
 */
@Serializable
data class WikiCommented(
    val pageId: String,
    val threadId: String,
    val commentId: String? = null,
    val title: String = "",
    val byUserId: String? = null,
    val reason: String = "mention",
)
