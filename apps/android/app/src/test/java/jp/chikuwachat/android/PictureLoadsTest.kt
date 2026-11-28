package jp.chikuwachat.android

import jp.chikuwachat.android.platform.LoadRetries
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** M193 (docs/EMOJI.md §10): failed pictures are asked again without hammering. */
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
}
