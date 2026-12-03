package jp.chikuwachat.android.editor

import jp.chikuwachat.android.sync.CanvasSaver
import java.util.concurrent.atomic.AtomicInteger

/** What one editing session needs from the app around it (ui/MobileEditor.kt builds it from the controller). */
interface EditorSessionEnv {
    val title: String
    val theme: EditorTheme
    /** "ja" / "en" / "zh-Hans", or null for the device's. */
    val locale: String?
    val readOnly: Boolean
    /** Where `![alt](attachment:<id>)` images load from, `{id}` standing for the id (the WebView's own origin). */
    val attachmentUrl: String
    fun people(): List<BridgePerson>
    fun emoji(): List<BridgeEmoji>
    /** The pages whose title holds `query`; null: the whole tree (the editor then filters by itself). */
    fun pages(query: String?): List<BridgePage>
    /** The image button: pick, upload, then [EditorSession.insertImage]. */
    fun pickImage()
    /** `https://…`, `page:<id>` or `attachment:<id>`. */
    fun openLink(url: String)
    fun log(level: String, message: String, detail: String?)
    /** `ready` carried another bridge version than this app knows: the editor is not used. */
    fun unsupported(version: Int)
    /** M153c: `focusTitle` (↑ on the body's first line): the page's title field takes the focus. */
    fun focusTitle() {}
    /** M153c: the caret's line as the editor last told it (kept across a rotation). */
    fun caretMoved(line: Int) {}
    /** M153c: where to open when no line was given (the line kept from before a rotation), read at `load`. */
    fun restoredCaretLine(): Int? = null
    /** M153c: `focus` went out: the app brings the keyboard up (Android's WebView raises none for a script's focus). */
    fun showKeyboard() {}
    /** M153c: the format row's state (`selection`: marks on, the caret's block, undo / redo). */
    fun selectionChanged(selection: WebMessage.Selection) {}
}

/**
 * M153a (docs/WIKI.md §30.3 / §30.5): one page edited in the bundled editor, between the bridge and the page's
 * [CanvasSaver] (the same save loop, pause, merge, conflict and offline handling as the Markdown editor). The editor's
 * `changed` goes to [CanvasSaver.edit]; a body the loop changed (a merge, someone else's version, a box ticked in the
 * reading view) goes back as `replace` ([saverChanged]); `requestBody` fetches what is typed but not yet written
 * (leaving, the background, the switch to Markdown) and carries the caret's line across.
 *
 * M153c (§30.7): the loop takes a merged body and the session hands it over at once, the keyboard up or not — others'
 * edits show between keystrokes, as on Desktop (M153a kept them back while the editor had the focus, `editorQuiet`).
 * The session leaves the loop's `canReplace` alone (as iOS, M153b): what keeps a merge from taking typing away is the
 * editor's, three rules together —
 *  - it holds a `replace` while an IME composition is open or an edit waits to be written (300 ms), and drops it when
 *    that edit is written first;
 *  - the body's generation (bridge version 2): `load` / `replace` carry [CanvasSaver.textLineage] as `gen`, the editor's
 *    `changed` / `bodyRequested` name the one they were written on (`baseGen`), and the loop saves a text written
 *    before a dropped `replace` on that body's version — the server merges again (review v0.1.49 #1);
 *  - the editor's count of texts (M153b): `changed.seq` / `bodyRequested.seq`, and `replace.seq` = the last one the
 *    session took. A `replace` computed before the session read the editor's latest text (that `changed` was on its
 *    way) would otherwise go in and take that text off the page; the editor drops it as an edit drops a held one.
 *
 * Runs on the main thread, like the loop.
 */
class EditorSession(
    private val saver: CanvasSaver,
    private val send: (NativeMessage) -> Unit,
    private val env: EditorSessionEnv,
    /** The body line to open on (from the Markdown editor), carried back by `bodyRequested` / `caret`. */
    initialCaretLine: Int? = null,
    /** Bring the keyboard up once the body is loaded (the first `load` only, not after a page read again). */
    autoFocus: Boolean = true,
) {
    private var focusOnLoad = autoFocus
    private var ended = false

    /** The line the caret was last known on (for the Markdown editor after a switch). */
    var caretLine: Int? = initialCaretLine
        private set

    /** `load` went out (after `ready`); `replace` and `requestBody` make sense from here. */
    var loaded = false
        private set

    /** The body the editor last showed or wrote: what differs from it in the loop is a merge to put on screen. */
    private var wire: String = saver.text

    /**
     * M153b: the last `changed.seq` / `bodyRequested.seq` taken since `load` (0 after it), sent back as `replace.seq`.
     * Only a text taken counts: an answer to a request given up is not, so the editor keeps its text against the next
     * `replace` until the session read it.
     */
    var takenSeq = 0
        private set

    /** The directory as `providePeople` last sent it: `needPeople` sends it again only when it changed. */
    private var peopleSent: List<BridgePerson>? = null

    /** A `requestBody` waiting for its `bodyRequested`: whether to save at once, and who wants the caret's line. */
    private class BodyWaiter(val flush: Boolean, val then: ((caretLine: Int) -> Unit)?)
    /** By the request's id: an answer to another id (asked before a reload, given up) is not theirs. */
    private val bodyWaiters = LinkedHashMap<Int, BodyWaiter>()

    /** `ready` of a bundle this app does not know came: the screen falls back to Markdown. */
    var unsupported = false
        private set

    fun onWeb(message: WebMessage) {
        when (message) {
            is WebMessage.Ready -> {
                if (message.version != EDITOR_BRIDGE_VERSION) {
                    unsupported = true
                    env.unsupported(message.version)
                    return
                }
                load()
            }
            is WebMessage.Changed -> take(message.body, message.baseGen, message.seq)
            is WebMessage.BodyRequested -> {
                val id = message.id
                val waiting = if (id == null) {
                    bodyWaiters.values.toList().also { bodyWaiters.clear() } // version 1: no id, it answers them all
                } else {
                    val waiter = bodyWaiters.remove(id)
                    if (waiter == null) {
                        // Asked before a reload, or given up: its body may be older than what the loop holds now.
                        env.log("warn", "bodyRequested $id answers no request waiting here: ignored", null)
                        return
                    }
                    listOf(waiter)
                }
                take(message.body, message.baseGen, message.seq)
                caretLine = message.caretLine
                env.caretMoved(message.caretLine)
                answer(waiting, message.caretLine)
            }
            is WebMessage.BodyUnavailable -> {
                // A page without an editor (read again, nothing loaded): no body — never an empty one. What the loop
                // holds stands; the session editing now loads its body again (EditorHostLifecycle.delivered).
                env.log("warn", "requestBody answered by a page without an editor", null)
                val id = message.id
                if (id == null) giveUp() else bodyWaiters.remove(id)?.let { answer(listOf(it), caretLine ?: 0) }
            }
            is WebMessage.Caret -> {
                // The editor let go (a blur, the page hiding) after writing its last edit: saved now, not after the pause.
                caretLine = message.line
                env.caretMoved(message.line)
                if (!ended && loaded) saver.flush()
            }
            is WebMessage.Height -> Unit // the WebView fills the screen and scrolls by itself
            is WebMessage.NeedPeople -> {
                // The directory may have changed since `load` (a member added): `@` gets it again, only then.
                val people = env.people()
                if (people != peopleSent) {
                    peopleSent = people
                    send(NativeMessage.ProvidePeople(people))
                }
            }
            is WebMessage.NeedPages -> send(NativeMessage.ProvidePages(message.query, env.pages(message.query)))
            WebMessage.PickImage -> env.pickImage()
            is WebMessage.OpenLink -> env.openLink(message.url)
            WebMessage.FocusTitle -> env.focusTitle()
            is WebMessage.Selection -> env.selectionChanged(message)
            is WebMessage.Log -> env.log(message.level, message.message, message.detail)
        }
    }

    /**
     * The editor is up: the directory first (chips take their names when the body is read), then the body — the loop's
     * text with its generation and the caret's line (also for a page read again after its render process ended).
     */
    fun load() {
        if (caretLine == null) caretLine = env.restoredCaretLine()
        send(NativeMessage.SetTheme(env.theme))
        send(NativeMessage.SetViewport(0))
        val people = env.people()
        peopleSent = people
        send(NativeMessage.ProvidePeople(people))
        send(NativeMessage.ProvideEmoji(env.emoji()))
        send(NativeMessage.ProvidePages(null, env.pages(null)))
        wire = saver.text
        takenSeq = 0 // the new editor counts from 0
        send(
            NativeMessage.Load(
                body = saver.text, title = env.title, theme = env.theme, readOnly = env.readOnly, caretLine = caretLine,
                locale = env.locale, attachmentUrl = env.attachmentUrl, gen = saver.textLineage,
            ),
        )
        loaded = true
        if (focusOnLoad && !env.readOnly) focus()
        focusOnLoad = false
    }

    /**
     * The page's render process ended and a new page is read (MobileEditorHost): what was asked of the old one will not
     * be answered (the loop keeps what it has), and nothing goes to the new one until its `ready`, when the body is
     * loaded again ([load]).
     */
    fun pageLost() {
        loaded = false
        giveUp()
    }

    /** The editor's page joins the loop. */
    fun start() {
        ended = false
    }

    /**
     * The editor is gone (and its last body is in): a merge the loop kept back is read now when nothing is left to save.
     * The loop's `canReplace` is not this session's (another editor may have set its own).
     */
    fun end() {
        if (ended) return
        ended = true
        saver.replaceable()
    }

    /**
     * [baseGen]: the generation the editor wrote [body] on (null: a version 1 bundle; the loop's current one). [seq]: the
     * editor's count for it (null: a bundle without it).
     */
    private fun take(body: String, baseGen: Int?, seq: Int?) {
        if (seq != null && seq > takenSeq) takenSeq = seq
        // Nothing new since the editor last wrote or was handed this body: the loop's text (perhaps a merge not yet
        // on screen) stands.
        if (body == wire) return
        wire = body
        saver.edit(body, basedOn = baseGen)
    }

    /**
     * The loop's text changed (a merge, someone else's version, a tick): the editor takes it unless it wrote it, with
     * its generation (the editor's next `changed` says whether it took it) and the editor's last text it was computed
     * after ([takenSeq]).
     */
    fun saverChanged() {
        if (!loaded) return
        val text = saver.text
        if (text == wire) return
        wire = text
        send(NativeMessage.Replace(text, gen = saver.textLineage, seq = takenSeq))
    }

    /**
     * The body as the editor holds it now: what is typed but not yet written (the 300 ms) goes to the loop and, with
     * [flush], out to the server at once. [then] gets the caret's line (the Markdown editor opens there).
     */
    fun requestBody(flush: Boolean = true, then: ((caretLine: Int) -> Unit)? = null) {
        if (!loaded) {
            then?.invoke(caretLine ?: 0)
            return
        }
        val id = requestIds.incrementAndGet()
        bodyWaiters[id] = BodyWaiter(flush, then)
        send(NativeMessage.RequestBody(id))
    }

    /** A `requestBody` is still unanswered (the WebView must stay for it). */
    val awaitingBody: Boolean get() = bodyWaiters.isNotEmpty()

    /** Whether the `requestBody` numbered [id] is this session's and still unanswered. */
    fun waitsFor(id: Int): Boolean = bodyWaiters.containsKey(id)

    /**
     * The editor will not answer (its WebView is gone, or the answer took too long): what is known stands. The loop
     * holds the editor's last `changed` (at most the last 300 ms of typing are missing) and saves it now; whoever waits
     * for the caret gets the last known line. Nothing the loop holds is dropped.
     */
    fun giveUp() {
        if (bodyWaiters.isEmpty()) return
        val waiting = bodyWaiters.values.toList()
        bodyWaiters.clear()
        answer(waiting, caretLine ?: 0)
    }

    private fun answer(waiting: List<BodyWaiter>, line: Int) {
        if (waiting.any { it.flush }) saver.flush()
        waiting.forEach { it.then?.invoke(line) }
    }

    fun setTheme(theme: EditorTheme) {
        if (loaded) send(NativeMessage.SetTheme(theme))
    }

    fun command(name: EditorCommand) {
        if (loaded) send(NativeMessage.Command(name))
    }

    /** The answer to `pickImage`: the uploaded picture at the caret. */
    fun insertImage(attachmentId: String, url: String?) {
        if (loaded) send(NativeMessage.InsertImage(attachmentId, url))
    }

    /** The keyboard up in the editor (after a switch from Markdown, a rotation, the title's Enter). */
    fun focus() {
        if (!loaded) return
        send(NativeMessage.Focus)
        env.showKeyboard()
    }

    fun blur() {
        if (loaded) send(NativeMessage.Blur)
    }

    companion object {
        /** `requestBody` ids, unique in the process: sessions sharing a WebView never take each other's answers. */
        private val requestIds = AtomicInteger()
    }
}
