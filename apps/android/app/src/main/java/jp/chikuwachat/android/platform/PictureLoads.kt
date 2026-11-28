package jp.chikuwachat.android.platform

import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.sync.Semaphore
import kotlinx.coroutines.sync.withPermit
import kotlinx.coroutines.withContext

/**
 * M193 (docs/EMOJI.md §10, user report 2026-11-28: on a poor connection custom emoji stayed blank until the app was
 * started again): the pictures that could not be loaded, by key. A failed one waits [firstWaitMs], then [factor] times
 * longer after each further failure, before it is asked again: by the caller itself once the wait is over for the first
 * [autoTries] failures ([failed] returns the wait), afterwards only when it is drawn again after [maxWaitMs]. A redraw in
 * between does not ask ([waiting]), so a picture on screen is not asked for on every change of the screen. A reconnect
 * or the app coming back asks all of them again at once ([takeAll]).
 */
class LoadRetries<T>(
    private val firstWaitMs: Long = 5_000,
    private val factor: Long = 3,
    private val autoTries: Int = 4,
    private val maxWaitMs: Long = 5 * 60_000,
    private val clock: () -> Long = System::currentTimeMillis,
) {
    private class Entry<T>(val retry: T, val failures: Int, val until: Long)

    private val entries = HashMap<String, Entry<T>>()

    /** Whether [key] failed lately: it is not asked again before its wait is over. */
    @Synchronized fun waiting(key: String): Boolean = entries[key]?.let { clock() < it.until } == true

    /** [key] failed ([retry] asks it again): the wait before the caller asks by itself, or null when it leaves it to a redraw. */
    @Synchronized fun failed(key: String, retry: T): Long? {
        val failures = (entries[key]?.failures ?: 0) + 1
        val auto = failures <= autoTries
        var wait = firstWaitMs
        repeat(failures - 1) { wait = minOf(wait * factor, maxWaitMs) }
        if (!auto) wait = maxWaitMs
        entries[key] = Entry(retry, failures, clock() + wait)
        return if (auto) wait else null
    }

    /** [key] came: its failures are forgotten. */
    @Synchronized fun succeeded(key: String) {
        entries.remove(key)
    }

    /** The connection is back: every failed one, to ask again now (each starts over from its first wait). */
    @Synchronized fun takeAll(): List<T> = entries.values.map { it.retry }.also { entries.clear() }

    @Synchronized fun clear() = entries.clear()
}

/**
 * M193 (docs/EMOJI.md §10, user report 2026-11-28: pictures got heavy in a large channel): the thumbnails and video
 * posters decoded this session, so a message that scrolls back into view shows its picture at once instead of
 * downloading and decoding it again. Kept by key (the server and the path: workspaces never mix), at most [maxBytes] of
 * decoded pixels, the least recently used first out; the caller empties it when the workspace on screen changes.
 *
 * At most [concurrency] downloads at a time (every row on screen asked at once, which on a poor network made all of them
 * time out): a row scrolled past before its turn leaves the queue without a request. A download that has started
 * finishes into the cache even when its row is gone (the request is not called back once sent), so scrolling back finds
 * it. A failure (null) is not kept: the next [load] asks again.
 */
class ThumbnailCache<T : Any>(maxBytes: Long, sizeOf: (T) -> Long, concurrency: Int = 4) {
    private val held = SizedLru(maxBytes, sizeOf)
    private val slots = Semaphore(concurrency)
    /** Bumped by [clear]: a download that started before does not put its picture in afterwards. */
    @Volatile private var generation = 0

    /** The picture when it is in memory (no work started). */
    fun peek(key: String): T? = held[key]

    /** The picture of [key]: from memory, else from [fetch] (null: it could not be had). */
    suspend fun load(key: String, fetch: suspend () -> T?): T? {
        held[key]?.let { return it }
        return slots.withPermit {
            // Another wish for the same picture may have brought it while this one waited.
            held[key] ?: withContext(NonCancellable) {
                val started = generation
                fetch()?.also { if (generation == started) held[key] = it }
            }
        }
    }

    fun clear() {
        generation++
        held.clear()
    }
}
