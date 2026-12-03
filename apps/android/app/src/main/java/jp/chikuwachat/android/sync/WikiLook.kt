package jp.chikuwachat.android.sync

import jp.chikuwachat.android.api.PageItem

/*
 * M157 (docs/WIKI.md §33): a page's look, lock, favorites and presence on Android — the pure parts, so the JVM tests read
 * them. Presence is a port of the desktop's src/sync/wikiPresence.ts: the volatile `wiki_presence` frames.
 *
 * Sending: each screen that shows a page holds it as `viewing` or `editing` (its editor is open); the page's state is the
 * strongest of its holders. A change goes out at once, the same state again every 20 s (the server forgets after 45 s),
 * `left` when the last holder lets go — only after something went out. A new connection sends every held page again.
 * Receiving: a person shows until 45 s pass without a refresh (or `left` arrives); the server tells a connection that
 * comes to a page who is there already (one frame per person).
 */

const val WIKI_PRESENCE_REFRESH_MS = 20_000L
const val WIKI_PRESENCE_TTL_MS = 45_000L

/** How often the engine looks for refreshes that are due (a refresh goes out 20–25 s after the last frame). */
const val WIKI_PRESENCE_CHECK_MS = 5_000L

/** What a screen says it does on a page. */
enum class WikiPresenceState(val key: String) { VIEWING("viewing"), EDITING("editing") }

/** A frame this device sends: `state` null is `left`. */
data class WikiPresenceOut(val pageId: String, val state: WikiPresenceState?) {
    val stateKey: String get() = state?.key ?: "left"
}

/** What this device says per page: its holders (screens) and what last went out. */
class WikiPresenceSender {
    private val holders = LinkedHashMap<String, LinkedHashMap<String, WikiPresenceState>>()
    private data class Sent(val state: WikiPresenceState, val at: Long)
    private val sent = HashMap<String, Sent>()

    /** A screen shows the page (`state`) or let go (null). Returns the frame to send now, or null. */
    fun hold(pageId: String, holder: String, state: WikiPresenceState?, now: Long): WikiPresenceOut? {
        val held = holders[pageId] ?: LinkedHashMap()
        if (state != null) held[holder] = state else held.remove(holder)
        if (held.isNotEmpty()) holders[pageId] = held else holders.remove(pageId)
        return next(pageId, now)
    }

    /** The page's state now: editing when any screen edits it, viewing when one shows it, null when none. */
    fun stateOf(pageId: String): WikiPresenceState? {
        val held = holders[pageId] ?: return null
        if (held.isEmpty()) return null
        return if (WikiPresenceState.EDITING in held.values) WikiPresenceState.EDITING else WikiPresenceState.VIEWING
    }

    /** The frame for this page now (a change, a refresh that is due, or a leave), or null. */
    fun next(pageId: String, now: Long): WikiPresenceOut? {
        val state = stateOf(pageId)
        val last = sent[pageId]
        if (state == null) {
            if (last == null) return null
            sent.remove(pageId)
            return WikiPresenceOut(pageId, null)
        }
        if (last != null && last.state == state && now - last.at < WIKI_PRESENCE_REFRESH_MS) return null
        sent[pageId] = Sent(state, now)
        return WikiPresenceOut(pageId, state)
    }

    /** The refreshes due now (the engine's timer). */
    fun due(now: Long): List<WikiPresenceOut> = holders.keys.toList().mapNotNull { next(it, now) }

    /** A new connection: the server knows nothing of before, so every held page goes out again at once. */
    fun reset() = sent.clear()

    /** The app went to the background: `left` for every page something went out for (the holders stay for later). */
    fun leaveAll(): List<WikiPresenceOut> {
        val frames = sent.keys.map { WikiPresenceOut(it, null) }
        sent.clear()
        return frames
    }

    val holding: Boolean get() = holders.isNotEmpty()
}

/** Someone on a page, as the frames said. */
data class PagePerson(val userId: String, val state: WikiPresenceState)

/** Who is on which page (kept by the Store; expired entries are skipped when read). */
class PagePeople {
    private class Entry(val state: WikiPresenceState, val until: Long)

    private val byPage = HashMap<String, LinkedHashMap<String, Entry>>()

    /** A frame from someone else (`state` null: `left`). Returns whether what shows changed. */
    fun note(pageId: String, userId: String, state: WikiPresenceState?, now: Long): Boolean {
        val people = byPage[pageId] ?: LinkedHashMap()
        people.entries.removeAll { it.value.until <= now }
        val changed: Boolean
        if (state == null) changed = people.remove(userId) != null
        else {
            changed = people[userId]?.state != state
            people[userId] = Entry(state, now + WIKI_PRESENCE_TTL_MS)
        }
        if (people.isNotEmpty()) byPage[pageId] = people else byPage.remove(pageId)
        return changed
    }

    /** The people on the page now: editors first, then in the order they came. */
    fun of(pageId: String, now: Long): List<PagePerson> {
        val live = byPage[pageId]?.filter { it.value.until > now }?.map { PagePerson(it.key, it.value.state) } ?: return emptyList()
        return live.filter { it.state == WikiPresenceState.EDITING } + live.filter { it.state != WikiPresenceState.EDITING }
    }

    fun clear() = byPage.clear()

    companion object {
        /** A frame's `state`: viewing / editing, null for `left`; anything else is not a frame to act on. */
        fun parseState(raw: String?): Result<WikiPresenceState?> = when (raw) {
            "viewing" -> Result.success(WikiPresenceState.VIEWING)
            "editing" -> Result.success(WikiPresenceState.EDITING)
            "left" -> Result.success(null)
            else -> Result.failure(IllegalArgumentException("state $raw"))
        }
    }
}

/** M157 (WIKI.md §33.2 / §33.4): what a page's lock and favorites allow, and the favorites list's moves. */
object WikiLook {
    /** Locking and unlocking are for full access (an edit level gets 403 page_manage_restricted). */
    fun canLock(level: String?): Boolean = level == "full"

    /** The page may be changed here: edit access and not locked (the server says 409 wiki_page_locked otherwise). */
    fun canChange(level: String?, locked: Boolean): Boolean = WikiLevels.canEdit(level) && !locked

    /** The favorites with the pages the feed says are gone taken out at once (the list is read again after). */
    fun withoutRemoved(favorites: List<PageItem>?, removed: Collection<String>): List<PageItem>? =
        favorites?.let { list -> if (removed.isEmpty()) list else list.filter { it.id !in removed } }

    /**
     * Moving a favorite one place up (`up`) or down: the neighbour to put it before (up) or after (down), as the PUT's
     * `before_id` / `after_id`; null at the end of the list.
     */
    fun moveTarget(favorites: List<PageItem>, pageId: String, up: Boolean): Pair<String?, String?>? {
        val at = favorites.indexOfFirst { it.id == pageId }
        if (at < 0) return null
        return if (up) favorites.getOrNull(at - 1)?.let { it.id to null } else favorites.getOrNull(at + 1)?.let { null to it.id }
    }

    /** The page's font as drawn: serif, mono, or the app's (anything else, an unknown value too). */
    fun font(value: String?): String = when (value) {
        "serif", "mono" -> value
        else -> "default"
    }

    /** The cover's vertical focus, 0 (top) … 100 (bottom), as an alignment bias −1 … 1 (CSS `object-position: 50% y%`). */
    fun coverBias(offset: Int): Float = offset.coerceIn(0, 100) / 50f - 1f
}
