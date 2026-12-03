package jp.chikuwachat.android

import jp.chikuwachat.android.editor.EDITOR_BRIDGE_VERSION
import jp.chikuwachat.android.editor.EditorSession
import jp.chikuwachat.android.editor.EditorSessionEnv
import jp.chikuwachat.android.editor.EditorTheme
import jp.chikuwachat.android.editor.NativeMessage
import jp.chikuwachat.android.editor.WebMessage
import jp.chikuwachat.android.sync.CanvasCancel
import jp.chikuwachat.android.sync.CanvasSaveStatus
import jp.chikuwachat.android.sync.CanvasSaver
import jp.chikuwachat.android.sync.CanvasSaverOptions
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Review v0.1.49 #1 (docs/WIKI.md §30.5) and M153c (§30.7): a merge that lands while more typing is still inside the
 * WebView. The real CanvasSaver and EditorSession on FakeCanvasServer, with a stand-in for the editor's side of the
 * bridge that keeps BridgeSink's rules (apps/desktop/src/mobileEditor/bridgeEnv.tsx, PageEditor.tsx): an edit is
 * written as `changed` 300 ms after the last keystroke; a `replace` is held while a composition is open or an edit waits
 * to be written, and dropped when that edit is written; `requestBody` writes at once and answers in the same task; a
 * blur writes at once and then sends `caret`; bridge version 2's `baseGen` is the `gen` of the last `load` / `replace`
 * it took (a dropped one does not move it), `bodyRequested` carries the request's `id`; and M153b's count of texts
 * handed (`changed.seq` / `bodyRequested.seq`): a `replace` whose `seq` is lower is dropped.
 *
 * M153c: the session hands every merge over at once, the keyboard up or not (the loop's `canReplace` stays true, as on
 * iOS); messages may take a while each way (the main thread, evaluateJavascript). The in-flight race — a merge computed
 * before the editor's latest `changed` reached the app — runs with the bundle honouring `seq` and ignoring it.
 *
 * Base `a\nb\nc`; I save `A\nb\nc`; before its answer `AA` is typed but not yet written; someone else saves
 * `a\nb\nREMOTE`; the answer is the merge `A\nb\nREMOTE`. Whatever the editor then does, the server must end with
 * `AA\nb\nREMOTE`, and the save after the merge must go on the version the editor's body was written on.
 */
class EditorMergeRaceTest {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Unconfined)

    private object Env : EditorSessionEnv {
        override val title = "p"
        override val theme = EditorTheme.LIGHT
        override val locale: String? = null
        override val readOnly = false
        override val attachmentUrl = "https://appassets.androidplatform.net/attachment/{id}"
        override fun people() = emptyList<jp.chikuwachat.android.editor.BridgePerson>()
        override fun emoji() = emptyList<jp.chikuwachat.android.editor.BridgeEmoji>()
        override fun pages(query: String?) = emptyList<jp.chikuwachat.android.editor.BridgePage>()
        override fun pickImage() = Unit
        override fun openLink(url: String) = Unit
        override fun log(level: String, message: String, detail: String?) = Unit
        override fun unsupported(version: Int) = Unit
    }

    /** The editor in the WebView, as far as the bridge sees it. */
    private class WebEditor(private val timers: ManualTimers) {
        /** To the app's main thread. */
        lateinit var deliver: (WebMessage) -> Unit
        /** How long a message takes to reach the main thread (0: at once). */
        var toNativeMs = 0L
        /** The bundle checks `replace.seq` (M153b; false: one that ignores it, as before). */
        var honoursSeq = true
        /** What is on screen (the document). */
        var doc = ""
            private set(value) {
                field = value
                history.add(value)
            }
        /** Every document shown, in order. */
        val history = ArrayList<String>()
        /** BridgeSink.text: what was last written / loaded / replaced. */
        private var written = ""
        private var base = ""
        /** BridgeSink.handed: the text the app holds as far as the editor knows. */
        private var handed = ""
        /** BridgeSink.seq: texts handed since `load`. */
        var count = 0
            private set
        /** A `replace` held back (BridgeSink.pending), with its `gen` and `seq`. */
        var held: String? = null
            private set
        private var heldGen: Int? = null
        private var heldSeq: Int? = null
        val dropped = ArrayList<String>()
        /** `replace`s dropped for their `seq` (computed before the app read the latest text). */
        val staleDropped = ArrayList<String>()
        var composing = false
        private var writeTimer: CanvasCancel? = null
        val writePending: Boolean get() = writeTimer != null
        /** The `gen` of the last `load` / `replace` taken (BridgeSink's baseGen): a dropped `replace` does not move it. */
        var gen: Int? = null
            private set
        /** Every `replace` that reached the page. */
        val replaces = ArrayList<NativeMessage.Replace>()

        private fun post(message: WebMessage) {
            if (toNativeMs == 0L) deliver(message) else timers.schedule(toNativeMs) { deliver(message) }
        }

        fun ready() = post(WebMessage.Ready(EDITOR_BRIDGE_VERSION))

        fun receive(message: NativeMessage) {
            when (message) {
                is NativeMessage.Load -> {
                    doc = message.body
                    written = message.body
                    base = message.body
                    handed = message.body
                    count = 0
                    held = null
                    gen = message.gen
                }
                is NativeMessage.Replace -> {
                    replaces.add(message)
                    replace(message.body, message.gen, message.seq)
                }
                is NativeMessage.RequestBody -> {
                    // Written now, without a `changed` (sink.quiet), and answered in the same task.
                    writeTimer?.cancel()
                    writeTimer = null
                    edit(doc, quiet = true)
                    post(WebMessage.BodyRequested(written, written != base, 0, baseGen = gen, id = message.id, seq = handOver()))
                }
                NativeMessage.Blur -> blur()
                else -> Unit
            }
        }

        /** A keystroke (or the IME's update of its composition): written 300 ms after the last one. */
        fun type(next: String) {
            doc = next
            writeTimer?.cancel()
            writeTimer = timers.schedule(300) {
                writeTimer = null
                edit(doc, quiet = false)
            }
        }

        /** compositionend: a held `replace` goes in after 50 ms if nothing waits to be written then (and it is not stale). */
        fun endComposition() {
            composing = false
            if (held == null) return
            timers.schedule(50) {
                val body = held ?: return@schedule
                if (!canReplace()) return@schedule
                if (stale(heldSeq)) {
                    staleDropped.add(body)
                    held = null
                } else {
                    apply(body, heldGen)
                }
            }
        }

        /** The editor loses the focus: the composition ends, the pending edit is written, then `caret`. */
        fun blur() {
            composing = false
            if (writeTimer != null) {
                writeTimer?.cancel()
                writeTimer = null
                edit(doc, quiet = false)
            }
            post(WebMessage.Caret(0))
        }

        private fun canReplace() = !composing && writeTimer == null

        private fun stale(seq: Int?) = honoursSeq && seq != null && seq < count

        private fun handOver(): Int {
            if (written != handed) {
                handed = written
                count += 1
            }
            return count
        }

        private fun edit(text: String, quiet: Boolean) {
            if (text == written) return
            written = text
            held?.let { dropped.add(it) }
            held = null
            if (!quiet) post(WebMessage.Changed(text, text != base, baseGen = gen, seq = handOver()))
        }

        private fun replace(body: String, replaceGen: Int?, seq: Int?) {
            if (body == written) {
                // Already the editor's body: it is on that generation now.
                base = body
                handed = body
                held = null
                gen = replaceGen
                return
            }
            if (stale(seq)) {
                staleDropped.add(body)
                held = null
                return
            }
            if (!canReplace()) {
                held = body
                heldGen = replaceGen
                heldSeq = seq
                return
            }
            apply(body, replaceGen)
        }

        private fun apply(body: String, replaceGen: Int?) {
            held = null
            base = body
            written = body
            handed = body
            doc = body
            gen = replaceGen
        }
    }

    private class Harness {
        val server = FakeCanvasServer("a\nb\nc")
        val timers = ManualTimers()
        val web = WebEditor(timers)
        /** How long a message takes from the app to the page (evaluateJavascript; 0: at once). */
        var toWebMs = 0L
        lateinit var saver: CanvasSaver
        lateinit var session: EditorSession
        var lastRevision = -1

        /** What the screen's `LaunchedEffect(revision)` does: the loop's new text goes to the editor. */
        fun pump() {
            if (saver.revision.value == lastRevision) return
            lastRevision = saver.revision.value
            session.saverChanged()
        }

        fun advance(ms: Long) {
            var left = ms
            while (left > 0) {
                val step = minOf(left, 10L)
                timers.advance(step)
                pump()
                left -= step
            }
        }
    }

    private fun harness(): Harness {
        val h = Harness()
        var ids = 0
        h.saver = CanvasSaver(h.server.canvasId, h.server.channelId, h.server.api, scope, CanvasSaverOptions(newId = { "k${++ids}" }, timers = h.timers)).also { it.load() }
        h.session = EditorSession(
            h.saver,
            { message -> if (h.toWebMs == 0L) h.web.receive(message) else h.timers.schedule(h.toWebMs) { h.web.receive(message) } },
            Env, autoFocus = false,
        )
        h.web.deliver = { message ->
            h.session.onWeb(message)
            h.pump()
        }
        h.session.start()
        h.web.ready()
        h.pump()
        return h
    }

    /**
     * I type `A`; it is written and its save goes out, held on the wire. `AA` is typed (not written yet), someone
     * else saves `a\nb\nREMOTE`, and the answer lands: the merge goes out as `replace` while the page still holds a
     * write, and the page holds it back and drops it at that write; the body's generation keeps that safe.
     * [beforeTyping] runs while the save waits (before `AA`), [beforeAnswer] just before the answer lands.
     */
    private fun Harness.firstSaveLandsWhileTyping(beforeTyping: Harness.() -> Unit = {}, beforeAnswer: Harness.() -> Unit = {}) {
        assertEquals("gen 1: the first read put the body in", 1, web.gen)
        web.type("A\nb\nc")
        advance(300) // written: `changed`
        val gate = CompletableDeferred<Unit>()
        server.gate = gate
        advance(2_000) // the pause: the save goes out and waits on the wire
        assertTrue(saver.busy)
        beforeTyping()
        web.type("AA\nb\nc") // inside the WebView only
        assertTrue(web.writePending)
        server.gate = null
        server.otherSaves("a\nb\nREMOTE")
        beforeAnswer()
        gate.complete(Unit)
        pump()
        assertTrue("the server merged both", server.body.endsWith("\nb\nREMOTE"))
    }

    private fun Harness.assertNothingLost() {
        advance(5_000)
        assertEquals("the other person's line survives", "AA\nb\nREMOTE", server.body)
        val afterMerge = server.saves.drop(1)
        assertTrue(afterMerge.isNotEmpty())
        // The save carrying `AA` went on the side version holding exactly `A\nb\nc` (what the editor typed on), not on
        // the merged head (which would have been a deliberate deletion of REMOTE).
        assertEquals("r3", afterMerge.first().baseRevId) // r2: REMOTE, r3: my `A\nb\nc` beside it, r4: the merge
        assertNotEquals(CanvasSaveStatus.CONFLICT, saver.status)
    }

    /** The merge went out as `replace` (gen 2, after the editor's first text) and the page held it back. */
    private fun Harness.assertTheMergeWentOutAndWasHeld() {
        assertEquals(listOf(NativeMessage.Replace("A\nb\nREMOTE", gen = 2, seq = 1)), web.replaces)
        assertEquals("A\nb\nREMOTE", web.held)
    }

    /** After `AA` was typed the page never showed a body without it (a `replace` never took the keystroke away). */
    private fun Harness.assertThePageKeptTheKeystroke() {
        val typed = web.history.indexOf("AA\nb\nc")
        assertTrue(typed >= 0)
        val after = web.history.drop(typed)
        assertTrue("the page showed $after", after.all { it.startsWith("AA") })
    }

    /**
     * The reviewer's case: typing on (the keyboard up), the answer lands inside the 300 ms write-out. M153c: the merge
     * comes in after the next write and save, the keyboard still up — no blur (M153a showed it once the keyboard went).
     */
    @Test fun typingWhenTheMergeLandsLosesNothingAndTheMergeComesInBetweenKeystrokes() {
        val h = harness()
        h.firstSaveLandsWhileTyping()
        h.assertTheMergeWentOutAndWasHeld()
        h.advance(300) // `AA` is written (on gen 1): the held `replace` is dropped
        assertEquals(listOf("A\nb\nREMOTE"), h.web.dropped)
        h.assertNothingLost()
        assertEquals("in while typing, no blur", "AA\nb\nREMOTE", h.web.doc)
        assertEquals("AA\nb\nREMOTE", h.saver.text)
        h.assertThePageKeptTheKeystroke()
        // Taken (its gen): the next edit is saved on the head, beside someone else's next one.
        assertEquals(h.saver.textLineage, h.web.gen)
        h.web.type("AAA\nb\nREMOTE")
        h.server.otherSaves("AA\nb\nREMOTE2")
        h.advance(5_000)
        assertEquals("AAA\nb\nREMOTE2", h.server.body)
        assertEquals("AAA\nb\nREMOTE2", h.web.doc)
    }

    /**
     * M153b / M153c, the in-flight race: the merge is computed while the `changed` holding `AA` is on its way to the
     * main thread (written by the page, not yet read by the app). Nothing waits in the page any more, so without `seq`
     * it goes in: `AA` is gone from the page, and the next keystroke is written on that body — `AA` is lost. With `seq`
     * (the merge says it was computed after the editor's first text, the page has handed two) it is dropped; the merge
     * comes again after `AA` is saved.
     */
    @Test fun aMergeComputedBeforeTheLatestTextArrivedIsDroppedBySeq() {
        for (honoursSeq in listOf(true, false)) {
            val h = harness()
            h.web.honoursSeq = honoursSeq
            h.web.toNativeMs = 5
            h.toWebMs = 2
            h.web.type("A\nb\nc")
            h.advance(310) // written and taken (seq 1)
            val gate = CompletableDeferred<Unit>()
            h.server.gate = gate
            h.advance(2_000) // the save waits on the wire
            h.web.type("AA\nb\nc")
            h.advance(300) // written: `changed` (seq 2) leaves the page now, 5 ms from the main thread
            assertFalse(h.web.writePending)
            h.server.gate = null
            h.server.otherSaves("a\nb\nREMOTE")
            gate.complete(Unit) // the answer lands while the `changed` is on its way
            h.pump()
            assertEquals("the loop took the merge", "A\nb\nREMOTE", h.saver.text)
            h.advance(4) // the `replace` (seq 1) reaches the page before the `changed` reaches the app
            assertEquals(listOf(NativeMessage.Replace("A\nb\nREMOTE", gen = 2, seq = 1)), h.web.replaces)
            h.advance(6)
            // The next keystroke at once, on whatever the page shows: `X` at the end of the first line.
            h.web.type(h.web.doc.replaceFirst("\n", "X\n"))
            h.advance(5_000)
            if (honoursSeq) {
                assertEquals(listOf("A\nb\nREMOTE"), h.web.staleDropped)
                assertEquals("seq: kept", "AAX\nb\nREMOTE", h.server.body)
                assertEquals("AAX\nb\nREMOTE", h.web.doc)
                h.assertThePageKeptTheKeystroke()
            } else {
                assertTrue("the crossing put the merge in", h.web.history.contains("A\nb\nREMOTE"))
                assertEquals("without seq: the second A is lost", "AX\nb\nREMOTE", h.server.body)
            }
        }
    }

    /**
     * The same race with the switch to Markdown: `requestBody` goes out, the merge lands before its answer is read. The
     * page answers with `AA` (a text the app did not have: seq 2) and then gets the merge computed after seq 1 — dropped.
     * Leaving then asks again: the same `AA`, nothing lost. Without `seq` the page puts the merge in after answering and
     * the leaving answer brings the merged body on its generation: `AA` is gone.
     */
    @Test fun aMergeThatCrossesTheSwitchToMarkdownIsDroppedBySeq() {
        for (honoursSeq in listOf(true, false)) {
            val h = harness()
            h.web.honoursSeq = honoursSeq
            h.web.toNativeMs = 5
            h.toWebMs = 2
            h.web.type("A\nb\nc")
            h.advance(310)
            val gate = CompletableDeferred<Unit>()
            h.server.gate = gate
            h.advance(2_000)
            h.web.type("AA\nb\nc") // not written yet
            var line: Int? = null
            h.session.requestBody(flush = false) { line = it } // 「Markdown」
            h.advance(2) // answered with `AA` (seq 2), 5 ms from the main thread
            h.server.gate = null
            h.server.otherSaves("a\nb\nREMOTE")
            gate.complete(Unit)
            h.pump() // the merge goes out (seq 1)
            h.advance(10)
            assertEquals(0, line)
            h.session.requestBody(flush = true) // the editor is left
            h.advance(10)
            h.session.end()
            h.advance(5_000)
            if (honoursSeq) {
                assertEquals("AA\nb\nREMOTE", h.server.body)
                h.assertThePageKeptTheKeystroke()
            } else {
                assertEquals("without seq: `AA` is lost", "A\nb\nREMOTE", h.server.body)
            }
        }
    }

    /** An IME composition open when the answer lands; converted, then typed on. */
    @Test fun aCompositionWhenTheMergeLandsLosesNothing() {
        val h = harness()
        h.firstSaveLandsWhileTyping(beforeAnswer = { web.composing = true })
        h.assertTheMergeWentOutAndWasHeld()
        h.advance(100)
        h.web.endComposition()
        h.advance(300)
        h.web.type("AA\nb\nc") // the next keystroke after the conversion
        h.assertNothingLost()
        assertEquals("AA\nb\nREMOTE", h.web.doc)
        h.assertThePageKeptTheKeystroke()
    }

    /** The composition ends with nothing else to write: the page lets the held merge in (gen 2) and writes on it. */
    @Test fun aMergeLetInAfterACompositionIsWrittenOn() {
        val h = harness()
        h.web.type("A\nb\nc")
        h.advance(300)
        val gate = CompletableDeferred<Unit>()
        h.server.gate = gate
        h.advance(2_000)
        h.web.composing = true // 「。」 being composed, nothing waiting to be written
        h.server.gate = null
        h.server.otherSaves("a\nb\nREMOTE")
        gate.complete(Unit)
        h.pump()
        h.assertTheMergeWentOutAndWasHeld()
        h.web.endComposition()
        h.advance(60)
        assertEquals("A\nb\nREMOTE", h.web.doc)
        assertEquals(2, h.web.gen)
        h.web.type("A\nb\nREMOTE。")
        h.advance(5_000)
        assertEquals("A\nb\nREMOTE。", h.server.body)
        assertEquals("written on the merged head", "r4", h.server.saves.last().baseRevId)
    }

    /** The app goes to the background (`requestBody` with flush) right when the answer lands, in either order. */
    @Test fun anImmediateRequestBodyLosesNothing() {
        for (before in listOf(true, false)) {
            val h = harness()
            if (before) {
                h.firstSaveLandsWhileTyping(beforeAnswer = { session.requestBody(flush = true) })
            } else {
                h.firstSaveLandsWhileTyping()
                h.session.requestBody(flush = true)
            }
            assertFalse(h.session.awaitingBody)
            h.assertNothingLost()
            assertEquals("before=$before", "AA\nb\nREMOTE", h.web.doc)
        }
    }

    /**
     * Someone else's version read while idle goes in as `replace` (gen 2); the page, still writing, drops it: its text
     * (on gen 1) is merged with that version, not saved over it.
     */
    @Test fun anEditOnTheBodyBeforeSomeoneElsesVersionIsMergedWithIt() {
        val h = harness()
        h.server.otherSaves("a\nb\nREMOTE")
        h.saver.remoteVersion(h.server.version) // read after 500 ms
        h.advance(300)
        h.web.type("A\nb\nc") // written at 600 ms, after the read
        h.advance(200)
        assertEquals(0, h.server.saves.size)
        h.advance(100)
        assertEquals(listOf(NativeMessage.Replace("a\nb\nREMOTE", gen = 2, seq = 0)), h.web.replaces)
        assertEquals(listOf("a\nb\nREMOTE"), h.web.dropped) // the write at 300 ms dropped it
        h.advance(5_000)
        assertEquals("A\nb\nREMOTE", h.server.body)
        assertEquals("written on the version before REMOTE", "r1", h.server.saves.first().baseRevId)
        assertEquals("A\nb\nREMOTE", h.web.doc)
    }

    /**
     * A save that went out before the page's text stepped back to an earlier body (here: a tick in the reading view on
     * the merged body, sent at once, while the page drops both `replace`s and writes on gen 1) does not move the base:
     * its answer is that tick's generation's base, and the page's text is merged on its own (gen 1's) version.
     */
    @Test fun aSaveSentBeforeAStepBackDoesNotMoveTheBase() {
        val h = harness()
        h.firstSaveLandsWhileTyping()
        h.assertTheMergeWentOutAndWasHeld()
        h.saver.edit("A\nB\nREMOTE", external = true) // a tick: gen 3, on the merged head r4
        h.pump()
        assertEquals(NativeMessage.Replace("A\nB\nREMOTE", gen = 3, seq = 1), h.web.replaces.last())
        val gate = CompletableDeferred<Unit>()
        h.server.gate = gate
        h.saver.flush() // on the wire, on r4
        assertTrue(h.saver.busy)
        h.advance(300) // the page writes `AA` on gen 1, dropping both
        assertEquals(listOf("A\nB\nREMOTE"), h.web.dropped)
        h.server.gate = null
        gate.complete(Unit)
        h.pump()
        h.advance(5_000)
        assertEquals("the tick, the other person's line and mine", "AA\nB\nREMOTE", h.server.body)
        assertEquals("r3", h.server.saves.last().baseRevId)
    }

    /** A text that names no generation (a bundle of bridge version 1) is taken as before: on the loop's base. */
    @Test fun aChangedWithoutBaseGenIsWrittenOnTheCurrentBody() {
        val h = harness()
        h.web.type("A\nb\nc")
        h.advance(300)
        val gate = CompletableDeferred<Unit>()
        h.server.gate = gate
        h.advance(2_000)
        h.server.gate = null
        h.server.otherSaves("a\nb\nREMOTE")
        gate.complete(Unit)
        h.pump()
        assertEquals(listOf(NativeMessage.Replace("A\nb\nREMOTE", gen = 2, seq = 1)), h.web.replaces)
        h.session.onWeb(WebMessage.Changed("A\nb\nREMOTE!", dirty = true))
        h.advance(5_000)
        assertEquals("A\nb\nREMOTE!", h.server.body)
        assertEquals("r4", h.server.saves.last().baseRevId)
    }

    /**
     * The keyboard is put away (the back gesture) while `AA` waits to be written: the screen blurs the editor, which
     * writes `AA` and sends `caret` (saved at once). Before the fix of review v0.1.49 #1 the merge's `replace` dropped
     * at that write saved `AA\nb\nc` on the merged head; the generation keeps it on its own version.
     */
    @Test fun theKeyboardClosingWhileAWriteWaitsLosesNothing() {
        for (blurFirst in listOf(true, false)) {
            val h = harness()
            if (blurFirst) {
                h.firstSaveLandsWhileTyping(beforeAnswer = { session.blur() })
            } else {
                h.firstSaveLandsWhileTyping(beforeTyping = { advance(1_100) })
                h.session.blur()
            }
            h.assertNothingLost()
            assertEquals("blurFirst=$blurFirst", "AA\nb\nREMOTE", h.web.doc)
            h.assertThePageKeptTheKeystroke()
        }
    }

    /** `replace.seq` is the last text the session took, from 0 again after every `load`. */
    @Test fun theSeqSentBackIsTheLastTextTakenSinceLoad() {
        val h = harness()
        assertEquals(0, h.session.takenSeq)
        h.web.type("A\nb\nc")
        h.advance(300)
        h.web.type("AB\nb\nc")
        h.advance(300)
        assertEquals(2, h.session.takenSeq)
        h.saver.edit("AB\nB\nc", external = true) // a tick
        h.pump()
        assertEquals(NativeMessage.Replace("AB\nB\nc", gen = 2, seq = 2), h.web.replaces.last())
        assertEquals("AB\nB\nc", h.web.doc) // nothing newer in the page: in
        h.web.ready() // the page read again
        assertEquals(0, h.session.takenSeq)
        assertEquals(0, h.web.count)
    }
}
