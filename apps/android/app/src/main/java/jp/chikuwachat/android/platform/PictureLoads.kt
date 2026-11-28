package jp.chikuwachat.android.platform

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
