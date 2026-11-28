package jp.chikuwachat.android

import jp.chikuwachat.android.platform.LoadRetries
import jp.chikuwachat.android.platform.ThumbnailCache
import java.util.concurrent.atomic.AtomicInteger
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** M193 (docs/EMOJI.md §10): failed pictures are asked again without hammering; thumbnails come from memory once read. */
class PictureLoadsTest {
    private var now = 1_000_000L

    private fun retries() = LoadRetries<String>(clock = { now })

    @Test fun aFailedPictureWaitsLongerEachTimeThenLeavesItToARedraw() {
        val r = retries()
        assertEquals(5_000L, r.failed("e1", "retry-e1"))
        assertEquals(15_000L, r.failed("e1", "retry-e1"))
        assertEquals(45_000L, r.failed("e1", "retry-e1"))
        assertEquals(135_000L, r.failed("e1", "retry-e1"))
        // After four tries by itself it waits for a redraw, at most every five minutes.
        assertNull(r.failed("e1", "retry-e1"))
        assertTrue(r.waiting("e1"))
        now += 5 * 60_000L - 1
        assertTrue(r.waiting("e1"))
        now += 1
        assertFalse(r.waiting("e1"))
        assertNull(r.failed("e1", "retry-e1"))
    }

    @Test fun aRedrawDoesNotAskDuringTheWait() {
        val r = retries()
        assertFalse(r.waiting("e1"))
        r.failed("e1", "retry-e1")
        assertTrue(r.waiting("e1"))
        assertFalse(r.waiting("e2"))
        now += 4_999
        assertTrue(r.waiting("e1"))
        now += 1
        assertFalse(r.waiting("e1"))
    }

    @Test fun aSuccessForgetsTheFailures() {
        val r = retries()
        r.failed("e1", "retry-e1")
        r.failed("e1", "retry-e1")
        r.succeeded("e1")
        assertFalse(r.waiting("e1"))
        assertEquals(5_000L, r.failed("e1", "retry-e1"))
    }

    @Test fun aReconnectAsksEveryFailedOneAgainAndStartsOver() {
        val r = retries()
        r.failed("e1", "retry-e1")
        repeat(6) { r.failed("e2", "retry-e2") } // past its tries by itself
        assertEquals(setOf("retry-e1", "retry-e2"), r.takeAll().toSet())
        assertFalse(r.waiting("e1"))
        assertFalse(r.waiting("e2"))
        assertTrue(r.takeAll().isEmpty())
        assertEquals(5_000L, r.failed("e2", "retry-e2"))
    }

    @Test fun clearingForgetsEverything() {
        val r = retries()
        r.failed("e1", "retry-e1")
        r.clear()
        assertFalse(r.waiting("e1"))
        assertTrue(r.takeAll().isEmpty())
    }

    // --- thumbnails -----------------------------------------------------------------------------

    private fun thumbs(maxBytes: Long = 100, concurrency: Int = 4) = ThumbnailCache<String>(maxBytes, { it.length.toLong() }, concurrency)

    @Test fun aThumbnailReadOnceComesFromMemory() = runBlocking {
        val cache = thumbs()
        val fetches = AtomicInteger()
        assertNull(cache.peek("a|1"))
        assertEquals("pic-1", cache.load("a|1") { fetches.incrementAndGet(); "pic-1" })
        assertEquals("pic-1", cache.peek("a|1"))
        assertEquals("pic-1", cache.load("a|1") { fetches.incrementAndGet(); "other" })
        assertEquals(1, fetches.get())
    }

    @Test fun aFailureIsNotKept() = runBlocking {
        val cache = thumbs()
        assertNull(cache.load("a|1") { null })
        assertNull(cache.peek("a|1"))
        assertEquals("pic-1", cache.load("a|1") { "pic-1" })
    }

    @Test fun theLeastRecentlyUsedGoFirstPastTheBytes() = runBlocking {
        val cache = thumbs(maxBytes = 30)
        cache.load("a|1") { "x".repeat(10) }
        cache.load("a|2") { "y".repeat(10) }
        cache.load("a|3") { "z".repeat(10) }
        cache.peek("a|1") // used: a|2 is now the oldest
        cache.load("a|4") { "w".repeat(10) }
        assertNull(cache.peek("a|2"))
        assertEquals("x".repeat(10), cache.peek("a|1"))
        assertEquals("z".repeat(10), cache.peek("a|3"))
        assertEquals("w".repeat(10), cache.peek("a|4"))
    }

    @Test fun workspacesNeverShareAThumbnail() = runBlocking {
        val cache = thumbs()
        cache.load("https://a.example|/api/v1/attachments/1/thumbnail") { "a" }
        assertNull(cache.peek("https://b.example|/api/v1/attachments/1/thumbnail"))
        assertEquals("b", cache.load("https://b.example|/api/v1/attachments/1/thumbnail") { "b" })
    }

    @Test fun clearingEmptiesItAndADownloadUnderWayDoesNotComeBack() = runBlocking {
        val cache = thumbs()
        cache.load("a|1") { "pic-1" }
        val gate = CompletableDeferred<Unit>()
        val started = CompletableDeferred<Unit>()
        val late = async(Dispatchers.Default) { cache.load("a|2") { started.complete(Unit); gate.await(); "pic-2" } }
        started.await()
        cache.clear()
        gate.complete(Unit)
        assertEquals("pic-2", late.await()) // its caller still gets it
        assertNull(cache.peek("a|1"))
        assertNull(cache.peek("a|2"))
    }

    @Test fun atMostAFewDownloadsAtATime() = runBlocking {
        val cache = thumbs(maxBytes = 10_000, concurrency = 2)
        val running = AtomicInteger()
        val most = AtomicInteger()
        withTimeout(10_000) {
            (1..8).map { i ->
                async(Dispatchers.Default) {
                    cache.load("a|$i") {
                        most.accumulateAndGet(running.incrementAndGet(), ::maxOf)
                        delay(20)
                        running.decrementAndGet()
                        "pic-$i"
                    }
                }
            }.awaitAll()
        }
        assertEquals(2, most.get())
    }

    @Test fun aRowScrolledPastBeforeItsTurnAsksNothing() = runBlocking {
        val cache = thumbs(concurrency = 1)
        val gate = CompletableDeferred<Unit>()
        val started = CompletableDeferred<Unit>()
        val first = launch(Dispatchers.Default) { cache.load("a|1") { started.complete(Unit); gate.await(); "pic-1" } }
        started.await()
        val asked = AtomicInteger()
        val second = launch(Dispatchers.Default) { cache.load("a|2") { asked.incrementAndGet(); "pic-2" } }
        delay(50)
        second.cancelAndJoin()
        gate.complete(Unit)
        first.join()
        assertEquals(0, asked.get())
        assertNull(cache.peek("a|2"))
    }

    @Test fun aDownloadThatStartedLandsEvenWhenItsRowLeft() = runBlocking {
        val cache = thumbs()
        val gate = CompletableDeferred<Unit>()
        val started = CompletableDeferred<Unit>()
        val row = launch(Dispatchers.Default) { cache.load("a|1") { started.complete(Unit); gate.await(); "pic-1" } }
        started.await()
        row.cancel()
        gate.complete(Unit)
        row.join()
        assertEquals("pic-1", cache.peek("a|1"))
    }
}
