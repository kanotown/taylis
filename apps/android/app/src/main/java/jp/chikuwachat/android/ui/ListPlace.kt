package jp.chikuwachat.android.ui

import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.Saver
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.snapshotFlow
import androidx.compose.runtime.snapshots.Snapshot

/**
 * M238 (Android, docs/MOBILE_UI.md §33.9): where a list was left — the key of the first item on screen and how far it
 * was scrolled past the list's start edge (a reversed timeline's start is its bottom). [atEnd]: at the list's far end
 * (a thread's newest reply), for the memory of threads ([ListPlaces.Memory]).
 */
data class ListPlace(val key: String, val offset: Int, val atEnd: Boolean = false)

/** M238 (Android): the rules of [ListPlace], pure (ListPlaceTest). */
object ListPlaces {
    /**
     * The index a list given back its saved state (a rotation, a page back on its tab's stack, [PageStates]) is put at:
     * where the item it was left at is now. A list saves its position as an index, so rows that came in meanwhile (a
     * timeline's new rows, a thread's or a page's blocks edited above) moved what it showed. Null: nothing to do (no
     * place, the item is where it was, or it is gone — the list stays at its saved index then).
     */
    fun restoreIndex(place: ListPlace?, keys: List<String>, savedIndex: Int): Int? {
        if (place == null) return null
        val at = keys.indexOf(place.key)
        return at.takeIf { it >= 0 && it != savedIndex }
    }

    /** The place of a list showing `keys` from `index` (scrolled `offset` past it); null while it shows nothing. */
    fun of(keys: List<String>, index: Int, offset: Int, atEnd: Boolean = false): ListPlace? =
        keys.getOrNull(index)?.let { ListPlace(it, offset, atEnd) }

    fun encode(place: ListPlace?): String = place?.let { "${it.offset}\n${if (it.atEnd) 1 else 0}\n${it.key}" } ?: ""

    fun decode(raw: String): ListPlace? {
        val parts = raw.split("\n", limit = 3)
        if (parts.size != 3) return null
        val offset = parts[0].toIntOrNull() ?: return null
        return ListPlace(parts[2], offset, parts[1] == "1")
    }

    /**
     * The places of the threads left in this session (desktop M238's `thread:<parent>`, MOBILE_UI.md §33.2): a thread
     * opened again starts where it was left, unless it was left at its newest reply (it then lands as before: the first
     * new reply, else the newest). Most recently used first, at most [cap].
     */
    class Memory(private val cap: Int = CAP) {
        private val places = LinkedHashMap<String, ListPlace>(16, 0.75f, true)

        fun save(id: String, place: ListPlace?) {
            if (place == null) {
                places.remove(id)
                return
            }
            places[id] = place
            while (places.size > cap) places.remove(places.keys.first())
        }

        /** Where `id` was left, when it was not at its end. */
        fun reopen(id: String): ListPlace? = places[id]?.takeIf { !it.atEnd }

        val size: Int get() = places.size

        companion object {
            const val CAP = 100
        }
    }
}

/** The index the list was given back (its saved position), read once without observing it (no recomposition per scroll). */
private fun LazyListState.savedIndex(): Int = Snapshot.withoutReadObservation { firstVisibleItemIndex }

/** What [KeepListPlace] keeps: the place now (saved with the screen) and the one it was given back, until it is used. */
private class KeptPlace(var now: ListPlace?, var given: ListPlace?)

private val KeptPlaceSaver = Saver<KeptPlace, String>(
    save = { ListPlaces.encode(it.now) },
    restore = { raw -> ListPlaces.decode(raw).let { KeptPlace(it, it) } },
)

/**
 * M238 (Android): keeps `listState`'s place by its items' `keys` with the screen's saved state, and when the screen
 * comes back (a rotation, the page back on top of its stack, [PageStates]) puts the item it was left at back where it
 * was ([ListPlaces.restoreIndex]) before the first frame. `inputs` start it over, as rememberSaveable's do (another
 * conversation, a new reveal).
 */
@Composable
fun KeepListPlace(listState: LazyListState, keys: List<String>, vararg inputs: Any?) {
    val kept = rememberSaveable(*inputs, saver = KeptPlaceSaver) { KeptPlace(null, null) }
    val given = kept.given
    if (given != null && keys.isNotEmpty()) {
        kept.given = null
        ListPlaces.restoreIndex(given, keys, listState.savedIndex())?.let { listState.requestScrollToItem(it, given.offset) }
    }
    val currentKeys by rememberUpdatedState(keys)
    LaunchedEffect(listState, kept) {
        snapshotFlow { Triple(listState.firstVisibleItemIndex, listState.firstVisibleItemScrollOffset, currentKeys) }
            .collect { (index, offset, all) -> ListPlaces.of(all, index, offset)?.let { kept.now = it } }
    }
}
