package jp.chikuwachat.android

import jp.chikuwachat.android.app.MoveGate
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.yield
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * M238 (Android, docs/MOBILE_UI.md §33.8 jump 1): a move that waits for the server (a reveal, a permalink, a link) lands
 * only while it is still the newest thing asked for. The flows below are the shape of AppController.revealMessage and its
 * callers in MainScreen: a ticket, the answer, then the landing only while the ticket is current.
 */
class MoveGateTest {
    /** What landed on the screen, in order (a reveal's message, a screen's move). */
    private val landed = mutableListOf<String>()

    /** A reveal: its ticket taken at the tap, the answer awaited, then shown and landed — unless stale by then. */
    private suspend fun reveal(gate: MoveGate, id: String, answer: CompletableDeferred<Unit>, ticket: Int = gate.begin()): Boolean {
        answer.await()
        if (!gate.current(ticket)) return false
        landed += id
        return true
    }

    @Test
    fun `the newest ticket is current until anything else moves`() {
        val gate = MoveGate()
        val first = gate.begin()
        assertTrue(gate.current(first))
        val second = gate.begin()
        assertFalse(gate.current(first))
        assertTrue(gate.current(second))
        gate.moved()
        assertFalse(gate.current(second))
    }

    @Test
    fun `a reveal answered after the reader moved elsewhere lands nowhere`() = runBlocking {
        val gate = MoveGate()
        val answer = CompletableDeferred<Unit>()
        var shown: Boolean? = null
        val job = launch(start = CoroutineStart.UNDISPATCHED) { shown = reveal(gate, "hit", answer) }
        gate.moved() // the reader taps another tab while the hit's context loads (MainScreen's tabs changed)
        answer.complete(Unit)
        job.join()
        assertEquals(false, shown)
        assertEquals(emptyList<String>(), landed)
    }

    @Test
    fun `of two taps the later one lands whichever answer comes first`() = runBlocking {
        for (slowFirst in listOf(true, false)) {
            landed.clear()
            val gate = MoveGate()
            val a = CompletableDeferred<Unit>()
            val b = CompletableDeferred<Unit>()
            val first = launch(start = CoroutineStart.UNDISPATCHED) { reveal(gate, "first", a) }
            val second = launch(start = CoroutineStart.UNDISPATCHED) { reveal(gate, "second", b) }
            if (slowFirst) { b.complete(Unit); yield(); a.complete(Unit) } else { a.complete(Unit); yield(); b.complete(Unit) }
            first.join()
            second.join()
            assertEquals("slowFirst=$slowFirst", listOf("second"), landed)
        }
    }

    @Test
    fun `a notification's fallback lands only while its ticket is current`() = runBlocking {
        // MainScreen's pendingChannelId: the reveal of the reply failed (offline): the conversation still opens — but not
        // after the reader went somewhere else meanwhile.
        val gate = MoveGate()
        val ticket = gate.begin()
        val failed = CompletableDeferred<Unit>()
        val job = launch(start = CoroutineStart.UNDISPATCHED) {
            failed.await()
            if (gate.current(ticket)) landed += "conversation"
        }
        gate.moved()
        failed.complete(Unit)
        job.join()
        assertEquals(emptyList<String>(), landed)
    }

    @Test
    fun `a reveal's own landing is not stale for its caller`() = runBlocking {
        // revealMessage shows the message without moving: the caller then lands the conversation with the same ticket.
        val gate = MoveGate()
        val ticket = gate.begin()
        val answer = CompletableDeferred<Unit>().apply { complete(Unit) }
        assertTrue(reveal(gate, "hit", answer, ticket))
        assertTrue(gate.current(ticket))
    }
}
