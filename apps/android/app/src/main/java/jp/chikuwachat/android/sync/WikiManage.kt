package jp.chikuwachat.android.sync

import jp.chikuwachat.android.api.PageItem
import jp.chikuwachat.android.api.WikiAccessChange
import jp.chikuwachat.android.api.WikiEffectiveGrant
import jp.chikuwachat.android.api.WikiMoveOut
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/*
 * M225 (docs/WIKI.md §34.3-7, §34.6 U7): what a phone may do to a page besides its text — the pure rules (WikiManageTest).
 *
 * - History: everyone who reads a page reads its versions; edit restores one (a new version, nothing lost) and names
 *   one; full erases a version's body. A locked page refuses the restore (§33.4: 409 wiki_page_locked) — names and
 *   erasing stay (they are not the page's content).
 * - Trash: full moves a page (and everything below it) to the trash, edit a database's row; never a locked one on its
 *   own (§33.4). The trash lists the roots I may bring back (the server's GET /wiki/trash); deleting one for good is an
 *   administrator's (DELETE /admin/wiki/pages/{id}, audited).
 * - Move: full on the page and edit on the new parent (§4.5); not a locked page, a row or a template. The choices are
 *   the desktop's 「移動先」 (sync/wikiTree.ts `moveTargets` / `endOf`); the server's dry run says whose access would
 *   change, and only then does the phone ask (gains, losses, and 「今の共有のまま移動する」 = keep_access).
 * - Sharing is only seen here (who has access, inherited or the page's own, at which level); it is changed on a computer.
 */

/** Where a moved page goes: under `parentId` (null: the top level), before or after a sibling. */
data class MoveTarget(val parentId: String?, val beforeId: String? = null, val afterId: String? = null)

/** A page 「移動先」 offers, with the titles above it here (root first: pages of the same name apart). */
data class MoveChoice(val page: PageItem, val path: List<String>)

/** After the dry run: move at once (nobody's access changes), or ask first. */
sealed interface MoveDecision {
    data object MoveNow : MoveDecision

    /** `managerLost`: only 「今の共有のまま移動する」 is possible (nobody with full access would be left). */
    data class Confirm(val gains: List<WikiAccessChange>, val losses: List<WikiAccessChange>, val managerLost: Boolean) : MoveDecision
}

object WikiManage {
    // --- rights --------------------------------------------------------------------------------------------------

    /** History: restore a version (edit, not locked). */
    fun canRestoreVersion(level: String?, locked: Boolean): Boolean = WikiLevels.canEdit(level) && !locked

    /** History: name a version (edit; a lock does not stop it, §33.4). */
    fun canLabelVersion(level: String?): Boolean = WikiLevels.canEdit(level)

    /** History: erase a version's body (full; audited). */
    fun canEraseVersion(level: String?): Boolean = level == "full"

    /** ⋯ 「ゴミ箱に移す」: a page with full access, a row with edit; never a locked one on its own (§33.4). */
    fun canTrash(level: String?, locked: Boolean, kind: String): Boolean =
        !locked && if (kind == "row") WikiLevels.canEdit(level) else level == "full"

    /** The trash's 「完全に削除」: administrators only (DELETE /admin/wiki/pages/{id}). */
    fun canPurge(role: String?): Boolean = role == "admin"

    /** ⋯ 「移動先…」: full access, not locked, not a row (it stays in its database) nor a template (it stays at the top). */
    fun canMove(level: String?, locked: Boolean, kind: String, isTemplate: Boolean): Boolean =
        level == "full" && !locked && kind != "row" && !isTemplate

    /** ⋯ 「アイコンを変える」: edit, not locked (an icon is the page's look, §33.4). */
    fun canChangeIcon(level: String?, locked: Boolean): Boolean = WikiLook.canChange(level, locked)

    // --- 「移動先」 ---------------------------------------------------------------------------------------------

    private fun parentOf(pages: Map<String, PageItem>, id: String): String? =
        pages[id]?.parentId?.takeIf { pages.containsKey(it) }

    /** The page and everything below it here (a page cannot go under itself: 409 wiki_move_cycle). */
    fun subtree(pages: Map<String, PageItem>, id: String): Set<String> = WikiTree.descendants(pages, id) + id

    /**
     * The pages 「移動先」 offers for `pageId`: pages (not databases or templates) I can edit, outside its own subtree, not
     * where it is now; those whose title (or a title above them) has every word of `q`. The title's own matches first
     * (one starting with the first word before one only containing it), then shallow ones, then by title.
     */
    fun targets(pages: Map<String, PageItem>, pageId: String, q: String, limit: Int = 50): List<MoveChoice> {
        val own = subtree(pages, pageId)
        val current = parentOf(pages, pageId)
        val words = fold(q).split(Regex("\\s+")).filter { it.isNotEmpty() }
        val found = ArrayList<Pair<MoveChoice, Int>>()
        for (page in pages.values) {
            if (page.kind != "page" || page.isTemplate || page.deletedAt != null || page.id in own || page.id == current) continue
            if (!WikiLevels.canEdit(page.myLevel)) continue
            val path = WikiTree.ancestors(pages, page.id).map { it.title }
            val title = fold(page.title)
            val all = title + " " + fold(path.joinToString(" "))
            if (!words.all { all.contains(it) }) continue
            val rank = when {
                words.isEmpty() -> 0
                words.all { title.contains(it) } -> if (title.startsWith(words[0])) 0 else 1
                else -> 2
            }
            found.add(MoveChoice(page, path) to rank)
        }
        return found.sortedWith(
            compareBy<Pair<MoveChoice, Int>> { it.second }
                .thenBy { it.first.path.size }
                .thenBy { it.first.page.title }
                .thenComparator { a, b -> WikiTree.order.compare(a.first.page, b.first.page) },
        ).take(limit).map { it.first }
    }

    /** Whether 「最上位」 is offered: not to a guest (§4.4), not for a page at the top level already, not while searching. */
    fun offersTopLevel(pages: Map<String, PageItem>, pageId: String, role: String?, q: String): Boolean =
        WikiLevels.canCreateTopLevel(role) && parentOf(pages, pageId) != null && q.isBlank()

    /**
     * The place at the end of a new parent's children here; the top level: first among the roots of its section
     * (共有 / プライベート, as the desktop's drop on a heading). The server makes the position from the neighbour.
     */
    fun endOf(pages: Map<String, PageItem>, pageId: String, parentId: String?): MoveTarget {
        if (parentId == null) {
            val private = pages[pageId]?.private == true
            val sections = WikiTree.sections(pages)
            val first = (if (private) sections.private else sections.shared).firstOrNull { it.id != pageId }
            return MoveTarget(null, beforeId = first?.id)
        }
        val last = WikiTree.children(pages, parentId).lastOrNull { it.id != pageId }
        return MoveTarget(parentId, afterId = last?.id)
    }

    /** POST /wiki/pages/{id}/move's body. */
    fun moveBody(target: MoveTarget, keepAccess: Boolean, dryRun: Boolean): JsonObject = buildJsonObject {
        put("parent_id", target.parentId?.let(::JsonPrimitive) ?: kotlinx.serialization.json.JsonNull)
        target.beforeId?.let { put("before_id", it) }
        target.afterId?.let { put("after_id", it) }
        put("keep_access", keepAccess)
        put("dry_run", dryRun)
    }

    /** Gains and losses of a move (WIKI.md §4.5): whose level goes up, whose down. */
    fun effects(changes: List<WikiAccessChange>): Pair<List<WikiAccessChange>, List<WikiAccessChange>> =
        changes.filter { WikiLevels.rank(it.after) > WikiLevels.rank(it.before) } to
            changes.filter { WikiLevels.rank(it.after) < WikiLevels.rank(it.before) }

    /** The dry run's answer: nobody's access changes → move now (as a drag on the desktop); else ask. */
    fun decide(dry: WikiMoveOut): MoveDecision {
        if (dry.changes.isEmpty() && !dry.managerLost) return MoveDecision.MoveNow
        val (gains, losses) = effects(dry.changes)
        return MoveDecision.Confirm(gains, losses, dry.managerLost)
    }

    // --- sharing (read only) ---------------------------------------------------------------------------------------

    fun principalKey(type: String, id: String?): String = "$type:${id.orEmpty()}"

    /** The list's order (the desktop's `sortedEntries`): everyone, groups, people; stronger levels first; then by name. */
    fun sortedEntries(entries: List<WikiEffectiveGrant>, nameOf: (WikiEffectiveGrant) -> String): List<WikiEffectiveGrant> {
        fun kind(e: WikiEffectiveGrant) = when (e.principalType) {
            "workspace" -> 0
            "group" -> 1
            else -> 2
        }
        return entries.sortedWith(compareBy<WikiEffectiveGrant>({ kind(it) }, { -WikiLevels.rank(it.level) }, { nameOf(it) }))
    }

    private fun fold(text: String): String = java.text.Normalizer.normalize(text.trim(), java.text.Normalizer.Form.NFKC).lowercase()
}
