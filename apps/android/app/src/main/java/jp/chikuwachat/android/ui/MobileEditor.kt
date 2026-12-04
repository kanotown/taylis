package jp.chikuwachat.android.ui

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Color
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.util.Log
import android.util.LruCache
import android.view.View
import android.view.ViewGroup
import android.view.inputmethod.InputMethodManager
import android.webkit.ConsoleMessage
import android.webkit.JavascriptInterface
import android.webkit.RenderProcessGoneDetail
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.ime
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.FormatIndentDecrease
import androidx.compose.material.icons.automirrored.outlined.FormatIndentIncrease
import androidx.compose.material.icons.automirrored.outlined.Redo
import androidx.compose.material.icons.automirrored.outlined.Undo
import androidx.compose.material.icons.outlined.Add
import androidx.compose.material.icons.outlined.AddComment
import androidx.compose.material.icons.outlined.AddPhotoAlternate
import androidx.compose.material.icons.outlined.AlternateEmail
import androidx.compose.material.icons.outlined.Code
import androidx.compose.material.icons.outlined.Description
import androidx.compose.material.icons.outlined.FormatBold
import androidx.compose.material.icons.outlined.FormatItalic
import androidx.compose.material.icons.outlined.FormatStrikethrough
import androidx.compose.material.icons.outlined.KeyboardHide
import androidx.compose.material.icons.outlined.Link
import androidx.compose.material.icons.outlined.TextFields
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.IconButtonDefaults
import androidx.compose.material3.IconToggleButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.VerticalDivider
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.Color as ComposeColor
import androidx.compose.ui.input.key.Key
import androidx.compose.ui.input.key.KeyEventType
import androidx.compose.ui.input.key.key
import androidx.compose.ui.input.key.onPreviewKeyEvent
import androidx.compose.ui.input.key.type
import androidx.compose.ui.platform.LocalWindowInfo
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalSoftwareKeyboardController
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.input.TextFieldValue
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.webkit.WebViewAssetLoader
import jp.chikuwachat.android.BuildConfig
import jp.chikuwachat.android.L10n
import jp.chikuwachat.android.R
import jp.chikuwachat.android.app.AppController
import jp.chikuwachat.android.editor.BridgeEmoji
import jp.chikuwachat.android.editor.BridgePage
import jp.chikuwachat.android.editor.BridgePerson
import jp.chikuwachat.android.editor.EditorBridge
import jp.chikuwachat.android.editor.EditorCommand
import jp.chikuwachat.android.editor.EditorHostLifecycle
import jp.chikuwachat.android.editor.EditorSession
import jp.chikuwachat.android.editor.EditorSessionEnv
import jp.chikuwachat.android.editor.EditorTheme
import jp.chikuwachat.android.editor.NativeMessage
import jp.chikuwachat.android.editor.WebMessage
import jp.chikuwachat.android.platform.KeyValueStore
import jp.chikuwachat.android.sync.CanvasCancel
import jp.chikuwachat.android.sync.CanvasSaver
import jp.chikuwachat.android.sync.CanvasTimers
import jp.chikuwachat.android.sync.WikiLinks
import jp.chikuwachat.android.sync.WikiTree
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeoutOrNull
import java.io.ByteArrayInputStream

/*
 * M153a (docs/WIKI.md §30.3 / §30.5): the 見たまま page editor on Android — the same TipTap editor as Desktop, bundled
 * into assets/editor by the Gradle build (copyMobileEditor) and shown in a WebView only while a page is edited. The
 * WebView loads nothing from the network: WebViewAssetLoader serves the bundle at
 * https://appassets.androidplatform.net/editor/, the pictures of the page are fetched by the app with its session
 * and handed over as /attachment/<id> (cached), every other navigation is refused, and the page's CSP lets it talk
 * to no one. The bridge (editor/EditorBridge.kt, editor/EditorSession.kt) carries the body, the directory, the
 * pictures and the links; the page's CanvasSaver saves as for the Markdown editor.
 *
 * Per device (WysiwygEditing, on by default since M153c), and per page the 「見たまま / Markdown」 switch (DocPage.kt).
 * M153a kept the editor's own formatting row and added a thin app row under it (§30.5); M153c (§30.7) has one row, the
 * app's, over the keyboard as on iOS (the editor's row hidden, its state from the bridge's `selection`): ＋ (the `/`
 * menu), 「変換」, the marks, @, a page link, a picture, indent, undo / redo and close the keyboard — and a title
 * field above the body (↑ on the first line reaches it). Landscape with the keyboard up keeps the row and the body only.
 */

private const val TAG = "MobileEditor"
private const val ASSET_HOST = "appassets.androidplatform.net"
private const val EDITOR_URL = "https://$ASSET_HOST/editor/index.html"
private const val ATTACHMENT_URL = "https://$ASSET_HOST/attachment/{id}"
private const val EMOJI_URL = "https://$ASSET_HOST/emoji/"
/** M153c: after the page ran `focus`, how long until the keyboard is asked for (the focused field reaches the WebView). */
private const val KEYBOARD_AFTER_FOCUS_MS = 120L
/**
 * M153c: the editor's own formatting row hidden (the app's row is the format row, with `selection` for its state, as on
 * iOS), the room the page keeps under the body for it given back, and the page's background left to the app's (the
 * WebView is transparent): the body sits on the same background as the title above it and the reading view. Added to
 * the page at `ready` (the bundle stays as built; the page's CSP allows inline styles).
 */
private const val PAGE_STYLE_JS = "(function(){if(document.getElementById('taylis-native-row'))return;" +
    "var s=document.createElement('style');s.id='taylis-native-row';" +
    "s.textContent='.pe-toolbar-bottom{display:none!important}" +
    "body{padding-bottom:calc(var(--keyboard-height,0px) + 1.5rem)!important}" +
    "html,body,#root{background:transparent!important}';" +
    "document.head.appendChild(s)})()"
/** M153c: the body scrolled this far (px) and the title gives its room to the body; back at the top it returns. */
private const val TITLE_HIDE_AFTER_PX = 48
/** M153c: below this height (dp: a phone in landscape) the keyboard leaves the editor its own row only. */
private const val COMPACT_HEIGHT_DP = 480
/** The longest title the page's field takes (the server's limit, as 「題名を変更」). */
private const val TITLE_MAX = 200
/** The longest a picture's fetch holds one of the WebView's request threads (2026-11-16): then the editor's box. */
private const val EDITOR_IMAGE_WAIT_MS = 15_000L
/** How often one page screen reads the editor's page again after its render process ended, before giving up. */
private const val MAX_RELOADS = 3
private val UUID = Regex("^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", RegexOption.IGNORE_CASE)

/**
 * 「ドキュメントの見たまま編集」, kept on this device. M153c: on by default — "on" or "off" once set, nothing (never set)
 * reads as on. The M153a prototype (off by default) stored on as "on" and off as nothing: one who turned it on and off
 * again then reads as never set (on); an off chosen from M153c on stays "off".
 */
object WysiwygEditing {
    private const val KEY = "docs_wysiwyg"
    /** The page's last 「見たまま / Markdown」 choice while the setting is on ("markdown" to open in Markdown). */
    private const val CHOICE_KEY = "docs_wysiwyg_choice"

    fun read(store: KeyValueStore): Boolean = store.getString(KEY) != "off"

    fun write(store: KeyValueStore, on: Boolean) = store.putString(KEY, if (on) "on" else "off")

    fun prefersMarkdown(store: KeyValueStore): Boolean = store.getString(CHOICE_KEY) == "markdown"

    fun writeChoice(store: KeyValueStore, markdown: Boolean) = store.putString(CHOICE_KEY, if (markdown) "markdown" else null)
}

/**
 * M153c (WIKI.md §30.7): the pictures the editor was served (`/attachment/<id>`, `/emoji/<id>`: type and bytes), for
 * every page screen of the workspace on screen — reopening a page or moving to the next one fetches nothing again (M153a
 * kept them per screen). An eighth of the memory budget's half, 8 to 32 MB. Keyed by the server too and emptied with the
 * other picture caches when the workspace on screen changes or signs out (WorkspaceImageCaches).
 */
internal object EditorImages {
    private val maxBytes = (Runtime.getRuntime().maxMemory() / 16).coerceIn(8L shl 20, 32L shl 20).toInt()
    private val cache = object : LruCache<String, Pair<String, ByteArray>>(maxBytes) {
        override fun sizeOf(key: String, value: Pair<String, ByteArray>): Int = value.second.size + 64
    }

    fun get(key: String): Pair<String, ByteArray>? = cache.get(key)

    fun put(key: String, value: Pair<String, ByteArray>) {
        cache.put(key, value)
    }

    fun clear() = cache.evictAll()
}

/**
 * M153c (WIKI.md §30.7): the caret's last line per page while a page screen is rebuilt (a rotation recreates the
 * activity and with it the editor's WebView): the leaving editor's last answer writes it, a little after the screen's
 * own state was saved, and the new editor reads it when it loads. Kept for the process only, a few pages.
 */
internal object EditorCarets {
    private const val KEPT = 16
    private val lines = object : LinkedHashMap<String, Int>(KEPT, 0.75f, true) {
        override fun removeEldestEntry(eldest: MutableMap.MutableEntry<String, Int>): Boolean = size > KEPT
    }

    fun put(pageId: String, line: Int) = synchronized(lines) { lines[pageId] = line }

    fun get(pageId: String): Int? = synchronized(lines) { lines[pageId] }
}

/**
 * One warmed WebView with the bundle loaded, made when the page screen opens (so 「編集」 only sends `load`), and the
 * bridge over it. Destroyed when the page screen goes ([release]). Should its render process end, a new WebView reads
 * the page again and the session loads its body into it ([pageGone]).
 */
class MobileEditorHost(private val context: Context, private val controller: AppController) {
    private val main = Handler(Looper.getMainLooper())

    /** The lifecycle's timers, on the main looper (where the sessions and the save loop run). */
    private val timers = CanvasTimers { delayMs, action ->
        val runnable = Runnable(action)
        main.postDelayed(runnable, delayMs)
        CanvasCancel { main.removeCallbacks(runnable) }
    }
    // The handler resolves what follows its prefix against the assets root, so "/" maps /editor/index.html to
    // assets/editor/index.html; [intercept] lets only /editor/ reach it.
    private val assets = WebViewAssetLoader.Builder().addPathHandler("/", WebViewAssetLoader.AssetsPathHandler(context)).build()
    private val startedAt = SystemClock.uptimeMillis()

    /** The bundle's bridge version once `ready` came (null until then). */
    var readyVersion: Int? by mutableStateOf(null)
        private set
    /** The editor cannot be used (the render process died, a bundle of another version): the screen shows Markdown. */
    var failed: String? by mutableStateOf(null)
        private set
    /**
     * M153c: the body is scrolled down (past [TITLE_HIDE_AFTER_PX], until back at the top): the title above it gives
     * the body its room, as a title scrolls away with a Notion page.
     */
    var bodyScrolled: Boolean by mutableStateOf(false)
        private set
    /** Measurements for the log: when the page became ready, when the first body was painted. */
    var readyAfterMs: Long? = null
        private set
    /** Which session the WebView talks to; closing (the last body still flows) and destroyed (nothing flows). */
    private val lifecycle = EditorHostLifecycle(timers, destroyWebView = ::destroyNow, warn = { Log.w(TAG, it) })
    private var loadSentAt = 0L
    private var firstHeightAt: Long? = null
    /** Pages read again after their render process ended (at most [MAX_RELOADS]; then the screen shows Markdown). */
    private var reloads = 0

    init {
        if (BuildConfig.DEBUG) WebView.setWebContentsDebuggingEnabled(true)
    }

    private val bridge = EditorBridge(
        port = { js -> if (lifecycle.canSend) webView.evaluateJavascript(js, null) },
        main = { runnable -> main.post(runnable) },
        listener = ::onWeb,
        refused = { Log.w(TAG, "message refused: ${it.message} (${it.raw.take(120)})") },
    )

    /** The WebView showing the editor (a new one after its render process ended: the screen shows that one). */
    var webView: WebView by mutableStateOf(makeWebView(context))
        private set

    init {
        loadPage(webView)
    }

    /**
     * M153c: the page is read in a WebView not yet on screen (warmed), which is 0 × 0: laid out at the window's size
     * first, the page starts with a real viewport (the WebView takes its own size when it is shown). See also the layout
     * params in [makeWebView].
     */
    private fun loadPage(view: WebView) {
        val metrics = context.resources.displayMetrics
        view.measure(
            View.MeasureSpec.makeMeasureSpec(metrics.widthPixels, View.MeasureSpec.EXACTLY),
            View.MeasureSpec.makeMeasureSpec(metrics.heightPixels, View.MeasureSpec.EXACTLY),
        )
        view.layout(0, 0, metrics.widthPixels, metrics.heightPixels)
        view.loadUrl(EDITOR_URL)
    }

    // MissingOnRenderProcessGone: lint does not see the override in the anonymous client below (it is there).
    @SuppressLint("SetJavaScriptEnabled", "MissingOnRenderProcessGone")
    private fun makeWebView(context: Context): WebView = WebView(context).apply {
        // M153c: Compose's AndroidView gives a view without layout params WRAP_CONTENT ones, and a WebView whose height
        // is WRAP_CONTENT lays its page out with a zero height: the CSS viewport units were 0 (`100vh` = 0 on the emulator,
        // Chrome 158 WebView) and the editor's `max-h-[70vh]` lists — the turn-into list — drew empty. It fills its box.
        layoutParams = ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
        settings.javaScriptEnabled = true
        settings.domStorageEnabled = false
        settings.allowFileAccess = false
        settings.allowContentAccess = false
        settings.setSupportZoom(false)
        settings.builtInZoomControls = false
        settings.displayZoomControls = false
        settings.mediaPlaybackRequiresUserGesture = true
        settings.setGeolocationEnabled(false)
        overScrollMode = View.OVER_SCROLL_NEVER
        isVerticalScrollBarEnabled = true
        setBackgroundColor(Color.TRANSPARENT)
        val hideAfter = TITLE_HIDE_AFTER_PX * resources.displayMetrics.density
        setOnScrollChangeListener { _, _, y, _, _ ->
            if (y > hideAfter) bodyScrolled = true else if (y <= 0) bodyScrolled = false
        }
        webViewClient = object : WebViewClient() {
            override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? = intercept(request)

            /** Only the bundle's own documents load; a link is handed to the app by the editor (`openLink`). */
            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                val url = request.url
                val ours = url.host == ASSET_HOST && url.path?.startsWith("/editor/") == true
                if (!ours) Log.w(TAG, "navigation refused: $url")
                return !ours
            }

            override fun onRenderProcessGone(view: WebView, detail: RenderProcessGoneDetail): Boolean {
                Log.e(TAG, "render process gone (crash=${detail.didCrash()})")
                (view.parent as? ViewGroup)?.removeView(view)
                view.destroy() // a WebView whose renderer is gone cannot be used again
                if (view === webView) pageGone()
                return true
            }
        }
        webChromeClient = object : WebChromeClient() {
            override fun onConsoleMessage(message: ConsoleMessage): Boolean {
                Log.d(TAG, "console ${message.messageLevel()}: ${message.message()} (${message.sourceId()}:${message.lineNumber()})")
                return true
            }
        }
        addJavascriptInterface(TaylisBridge(bridge), "TaylisBridge")
    }

    /**
     * The render process ended (memory, a crash) and its WebView is destroyed (review v0.1.49 #2): a new WebView reads
     * the page again, and on its `ready` the session sends the people, the emoji and its body (the loop's text, its
     * generation, the caret's line) again; nothing is asked of the page meanwhile, and a `requestBody` the old page
     * did not answer leaves what the loop has. Only when no new page can be read (the screen is closing, the WebView
     * cannot be made, or it ended [MAX_RELOADS] times) does the screen go back to Markdown with the notice.
     */
    private fun pageGone() {
        if (lifecycle.destroyed) return
        val fresh = if (lifecycle.closing || reloads >= MAX_RELOADS) null else {
            runCatching { makeWebView(context) }.onFailure { Log.e(TAG, "no WebView to read the page again", it) }.getOrNull()
        }
        if (fresh == null) {
            failed = "render process gone"
            lifecycle.webViewGone()
            return
        }
        reloads += 1
        readyVersion = null
        bodyScrolled = false
        webView = fresh
        lifecycle.pageLost()
        loadPage(fresh)
        Log.w(TAG, "the page is read again ($reloads); the body goes in again on its ready")
    }

    /** `TaylisBridge.post` from the page: called on the WebView's JavaScript thread. */
    private class TaylisBridge(private val bridge: EditorBridge) {
        @JavascriptInterface
        fun post(json: String) = bridge.post(json)
    }

    private fun onWeb(message: WebMessage) {
        if (lifecycle.destroyed) return
        when (message) {
            is WebMessage.Ready -> {
                readyAfterMs = SystemClock.uptimeMillis() - startedAt
                Log.i(TAG, "ready (bridge ${message.version}) after $readyAfterMs ms")
                readyVersion = message.version
                // M153c: the app's row is the format row (as on iOS): the editor's own row goes, before `load`.
                if (lifecycle.canSend) webView.evaluateJavascript(PAGE_STYLE_JS, null)
            }
            is WebMessage.Height -> if (firstHeightAt == null && loadSentAt > 0) {
                firstHeightAt = SystemClock.uptimeMillis()
                Log.i(TAG, "first paint ${firstHeightAt!! - loadSentAt} ms after load (${message.px.toInt()} px)")
            }
            is WebMessage.Log -> Log.println(
                when (message.level) { "error" -> Log.ERROR; "warn" -> Log.WARN; "info" -> Log.INFO; else -> Log.DEBUG },
                TAG, message.message + (message.detail?.let { "\n$it" } ?: ""),
            )
            else -> Unit
        }
        val target = lifecycle.route(message) ?: return
        target.onWeb(message)
        if (message is WebMessage.Ready) {
            loadSentAt = SystemClock.uptimeMillis()
            firstHeightAt = null
        }
        lifecycle.delivered(target, message)
        if (target.unsupported) failed = "bridge version ${(message as? WebMessage.Ready)?.version}"
    }

    /** The page's editing session; a `ready` that came already is replayed so `load` goes out now. */
    fun attach(next: EditorSession) {
        val ready = readyVersion
        if (lifecycle.attach(next, ready) && ready != null) {
            loadSentAt = SystemClock.uptimeMillis()
            firstHeightAt = null
        }
    }

    /** Leaving the editor: the body as held now is asked for; the session stays for the answer (EditorHostLifecycle). */
    fun detach(current: EditorSession) = lifecycle.detach(current)

    /**
     * The page screen goes: the last body is asked for and still comes in (the WebView stays until it has, at most
     * EditorHostLifecycle.LEAVE_GRACE_MS), then the WebView is destroyed and [onClosed] runs.
     */
    fun release(onClosed: () -> Unit = {}) = lifecycle.release(onClosed)

    private fun destroyNow() {
        (webView.parent as? ViewGroup)?.removeView(webView)
        webView.destroy()
    }

    fun send(message: NativeMessage) {
        if (BuildConfig.DEBUG && message is NativeMessage.Load) Log.d(TAG, "load ${message.body.length} chars, caretLine=${message.caretLine}")
        bridge.send(message)
    }

    /** The keyboard went away: the WebView lets go of the focus (the editor was told to blur, writing what it held). */
    fun letGoOfFocus() {
        if (!lifecycle.destroyed && webView.hasFocus()) webView.clearFocus()
    }

    /**
     * M153c: the keyboard for the editor, after `focus` (a switch from Markdown, a rotation, the title's Enter).
     * Android's WebView raises no keyboard for a script's focus: the WebView takes the focus and the keyboard is asked
     * for once the page has run its `focus` (scripts run in order: the empty one's answer comes after) and the focused
     * field has reached the WebView's input connection.
     */
    fun showKeyboard() {
        if (lifecycle.destroyed) return
        val view = webView
        view.requestFocus()
        view.evaluateJavascript("0") {
            main.postDelayed({
                if (lifecycle.destroyed || view !== webView) return@postDelayed
                if (!view.hasFocus()) view.requestFocus()
                context.getSystemService(InputMethodManager::class.java)?.showSoftInput(view, 0)
            }, KEYBOARD_AFTER_FOCUS_MS)
        }
    }

    /** The session editing now (DocPage asks it for the body and the caret before switching to Markdown). */
    val current: EditorSession? get() = lifecycle.current

    /**
     * The bundle's files, and the page's pictures (`/attachment/<id>`, `/emoji/<id>`) fetched by the app with its
     * session, cached here. Anything else is refused (the CSP refuses it too). Runs on the WebView's I/O threads.
     */
    private fun intercept(request: WebResourceRequest): WebResourceResponse {
        val url = request.url
        if (url.host != ASSET_HOST) return refuse()
        val path = url.path ?: return refuse()
        if (path.startsWith("/editor/")) return assets.shouldInterceptRequest(url) ?: refuse()
        val attachmentId = WikiLinks.attachmentOf("attachment:" + path.removePrefix("/attachment/")).takeIf { path.startsWith("/attachment/") }
        if (attachmentId != null) return image("editor:a:$attachmentId") { controller.editorImage(attachmentId) }
        val emojiId = path.removePrefix("/emoji/").takeIf { path.startsWith("/emoji/") && UUID.matches(it) }?.lowercase()
        if (emojiId != null) return image("editor:e:$emojiId") { controller.editorEmojiImage(emojiId) }
        return refuse()
    }

    /**
     * 2026-11-16 (a hostile-server review): only a PNG, JPEG, GIF or WebP by its own bytes is served (never the server's
     * type: an SVG or HTML on the editor's origin could run script there), with nosniff and a CSP that allows nothing; the
     * fetch on the WebView's thread waits at most [EDITOR_IMAGE_WAIT_MS]. M153c: kept for every page screen ([EditorImages]).
     */
    private fun image(path: String, fetch: suspend () -> Pair<String, ByteArray>?): WebResourceResponse {
        val key = WorkspaceImageCaches.key(controller, path)
        val cached = EditorImages.get(key)
            ?: runCatching { runBlocking { withTimeoutOrNull(EDITOR_IMAGE_WAIT_MS) { fetch() } } }.getOrNull()?.also { EditorImages.put(key, it) }
            ?: return refuse()
        val type = EditorImageType.of(cached.second) ?: return refuse()
        return WebResourceResponse(type, null, 200, "OK", EditorImageType.HEADERS, ByteArrayInputStream(cached.second))
    }

    private fun refuse(): WebResourceResponse = WebResourceResponse("text/plain", "utf-8", 404, "Not Found", emptyMap(), ByteArrayInputStream(ByteArray(0)))
}

/** The host for one page screen (made at once: the WebView warms up before 「編集」); null when WebView is unavailable. */
@Composable
internal fun rememberMobileEditorHost(controller: AppController, pageId: String): MobileEditorHost? {
    val context = LocalContext.current
    val host = remember(pageId) {
        runCatching { MobileEditorHost(context, controller) }.onFailure { Log.e(TAG, "no WebView", it) }.getOrNull()
    }
    DisposableEffect(host) {
        onDispose {
            if (host == null) return@onDispose
            // The editor's last body may still be on its way (EditorHostLifecycle): the page's save loop is held until
            // it is in (letting go flushes it), so the screen's own release does not drop the loop before.
            val hub = controller.wiki
            val keep = if (hub?.current(pageId) != null) hub.hold(pageId).third else null
            host.release { keep?.invoke() }
        }
    }
    return host
}

/** M153c: a phone in landscape (a window lower than [COMPACT_HEIGHT_DP]): with the keyboard up, the editor keeps the height. */
@Composable
internal fun editorCompactHeight(): Boolean =
    with(LocalDensity.current) { LocalWindowInfo.current.containerSize.height.toDp().value } < COMPACT_HEIGHT_DP

/**
 * The editor for one page: the title (M153c), the WebView (the formatting row at its bottom), and the app's row under
 * it. `caretLine`: where to open (from the Markdown editor); [onCaret] gets the caret's line when the editor is left.
 * [bringKeyboard]: the keyboard comes up once the body is in (a switch from Markdown, a rotation, that had it up).
 * [restoring]: the screen is rebuilt (a rotation): with no line given, the editor opens on the one the last editor left.
 */
@Composable
internal fun MobileEditor(
    controller: AppController, host: MobileEditorHost, saver: CanvasSaver, pageId: String, title: String, icon: String?,
    readOnly: Boolean, caretLine: Int?, bringKeyboard: Boolean, restoring: Boolean,
    onOpenPage: (String) -> Unit, onCaret: (Int) -> Unit, modifier: Modifier = Modifier,
    /**
     * M227 (docs/WIKI.md §34.11): the format row's 「コメント」 — the body as the editor holds it goes to the loop (and out),
     * then this gets the line the caret's block starts on (the bridge's `requestBody` answer). Null: no button.
     */
    onComment: ((caretLine: Int) -> Unit)? = null,
) {
    val store = controller.store
    val dark = controller.appearance.isDark(isSystemInDarkTheme())
    val theme = if (dark) EditorTheme.DARK else EditorTheme.LIGHT
    val uriHandler = LocalUriHandler.current
    val currentContext by rememberUpdatedState(LocalContext.current)
    val keyboard = LocalSoftwareKeyboardController.current
    val hub = controller.wiki
    // The session outlives recompositions: it reads the latest title, rights, theme and callbacks through these.
    val currentTitle by rememberUpdatedState(title)
    val currentReadOnly by rememberUpdatedState(readOnly)
    val currentTheme by rememberUpdatedState(theme)
    val currentOpenPage by rememberUpdatedState(onOpenPage)
    val currentRestoring by rememberUpdatedState(restoring)
    // The picker's launcher is remembered below the session; the env reaches it through this holder.
    val pickImage = remember { mutableStateOf<(() -> Unit)?>(null) }
    val titleFocus = remember { FocusRequester() }
    // M153c: the editor's `selection` (the format row's state), null until the first.
    val formatState = remember(host, saver) { mutableStateOf<WebMessage.Selection?>(null) }
    val session = remember(host, saver) {
        val env = object : EditorSessionEnv {
            override val title: String get() = currentTitle
            override val theme: EditorTheme get() = currentTheme
            override val locale: String? get() = controller.language
            override val readOnly: Boolean get() = currentReadOnly
            override val attachmentUrl: String get() = ATTACHMENT_URL
            override fun people(): List<BridgePerson> {
                val ai = controller.aiBotIdsRead
                val users = store.users.values.filter { it.deactivatedAt == null }.map { BridgePerson(it.id, it.username, it.displayName, ai = if (ai?.contains(it.id) == true) true else null) }
                val groups = store.groups.values.map { BridgePerson(it.id, it.name, it.name, kind = "group", members = it.memberIds.size, description = it.description) }
                return users + groups
            }
            override fun emoji(): List<BridgeEmoji> = store.customEmoji.values.map { emoji ->
                if (emoji.isText) BridgeEmoji(emoji.name, label = emoji.label, kind = "text", color = emoji.color)
                else BridgeEmoji(emoji.name, url = EMOJI_URL + emoji.id, label = emoji.label, kind = "image", width = emoji.width, height = emoji.height)
            }
            override fun pages(query: String?): List<BridgePage> {
                val all = hub?.pages?.values.orEmpty().filter { it.kind != "row" }.sortedWith(WikiTree.order)
                val q = query?.trim()?.lowercase().orEmpty()
                val found = if (q.isEmpty()) all else all.filter { it.title.lowercase().contains(q) }
                return (if (query == null) found else found.take(20)).map { BridgePage(it.id, it.title, it.icon, it.kind) }
            }
            override fun pickImage() {
                pickImage.value?.invoke()
            }
            override fun openLink(url: String) {
                WikiLinks.idOf(url)?.let { currentOpenPage(it); return }
                WikiLinks.attachmentOf(url)?.let { controller.openAttachmentById(it); return }
                // M223 (WIKI.md §34.3-5): an allowed provider's URL (the editor's embed placeholder sends the URL as
                // written) opens in Custom Tabs, as the reading view's card does; any other link as before.
                if (EmbedProviders.match(url) != null && openInAppBrowser(currentContext, url)) return
                if (url.startsWith("https://") || url.startsWith("http://")) runCatching { uriHandler.openUri(url) }.onFailure { Log.w(TAG, "could not open $url", it) }
                else Log.w(TAG, "link refused: $url")
            }
            override fun log(level: String, message: String, detail: String?) = Unit // the host logs them
            override fun unsupported(version: Int) {
                Log.e(TAG, "the bundled editor speaks bridge version $version, this app ${jp.chikuwachat.android.editor.EDITOR_BRIDGE_VERSION}")
                controller.error = L10n.str(R.string.docs_wysiwyg_unsupported)
            }
            // M153c: ↑ on the body's first line goes to the title (Desktop's M154).
            override fun focusTitle() {
                if (!currentReadOnly) runCatching { titleFocus.requestFocus() }
            }
            override fun caretMoved(line: Int) = EditorCarets.put(pageId, line)
            override fun restoredCaretLine(): Int? = if (currentRestoring) EditorCarets.get(pageId) else null
            override fun showKeyboard() = host.showKeyboard()
            override fun selectionChanged(selection: WebMessage.Selection) {
                formatState.value = selection
            }
        }
        // `focus` after `load` only when the keyboard is to come back (a switch, a rotation): Android's WebView raises
        // it for a tap only (the host asks the IME itself), and the bundle keeps the caret `load` placed (M153b).
        EditorSession(saver, host::send, env, initialCaretLine = caretLine, autoFocus = bringKeyboard && !readOnly)
    }
    val photoPicker = rememberLauncherForActivityResult(ActivityResultContracts.PickVisualMedia()) { uri ->
        if (uri == null) return@rememberLauncherForActivityResult
        controller.scope.launch {
            val uploaded = controller.uploadCanvasImage(uri) ?: return@launch
            session.insertImage(uploaded.id, null)
        }
    }
    pickImage.value = { photoPicker.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly)) }

    DisposableEffect(host, session) {
        host.attach(session)
        onDispose {
            onCaret(session.caretLine ?: 0)
            host.detach(session)
        }
    }
    // The loop's text changed (a merge, someone else's version, a tick in the reading view): the editor takes it.
    val revision by saver.revision.collectAsState()
    LaunchedEffect(revision) { session.saverChanged() }
    LaunchedEffect(theme) { session.setTheme(theme) }
    // The keyboard went away (the back gesture keeps the WebView focused, so no `caret` would come): the editor blurs
    // (writing what it holds, then `caret`, which saves it) and the WebView lets go of the focus.
    val ime = WindowInsets.ime
    val density = LocalDensity.current
    val imeShown by remember(ime, density) { derivedStateOf { ime.getBottom(density) > 0 } }
    val keyboardWasUp = remember { booleanArrayOf(false) }
    LaunchedEffect(imeShown) {
        if (imeShown) {
            keyboardWasUp[0] = true
            return@LaunchedEffect
        }
        if (keyboardWasUp[0]) {
            keyboardWasUp[0] = false
            session.blur()
            host.letGoOfFocus()
        }
    }
    // The app goes to the background: what is typed but not yet written goes to the loop (which flushes then).
    LaunchedEffect(controller.appForeground) { if (!controller.appForeground) session.requestBody(flush = true) }
    // M153c: landscape with the keyboard up leaves a strip of the screen: the editor keeps it, with the format row only.
    val tight = editorCompactHeight() && imeShown
    // The phone's top bar too (Gboard leaves about 44 dp under it on a Pixel 9 in landscape).
    LaunchedEffect(tight) { controller.editorWantsRoom = tight }
    DisposableEffect(Unit) { onDispose { controller.editorWantsRoom = false } }

    // adjustResize with edge-to-edge: the pane pads itself for the keyboard (MainScreen consumes the scaffold's insets),
    // so the WebView ends above it and the format row sits right over the keyboard.
    Column(modifier.imePadding()) {
        if (!tight && !host.bodyScrolled) {
            PageTitleField(
                controller, title, icon, readOnly, titleFocus,
                onRename = { next -> controller.scope.launch { controller.renameWikiPage(pageId, next) } },
                onEnter = { session.focus() },
            )
        }
        // A new WebView after the render process ended (MobileEditorHost.pageGone) takes the old one's place.
        val webView = host.webView
        key(webView) {
            AndroidView(
                factory = {
                    (webView.parent as? ViewGroup)?.removeView(webView)
                    webView
                },
                modifier = Modifier.weight(1f).fillMaxWidth().semantics { contentDescription = L10n.str(R.string.docs_wysiwyg_body) },
            )
        }
        if (!readOnly) {
            HorizontalDivider()
            EditorKeyboardRow(
                formatState.value,
                onCommand = { session.command(it) },
                onImage = { pickImage.value?.invoke() },
                onDone = {
                    session.blur()
                    keyboard?.hide()
                },
                onComment = onComment?.let { comment -> { session.requestBody(flush = true) { line -> comment(line) } } },
            )
        }
    }
}

/**
 * M153c: the page's title over the body, edited in place as in Notion (Desktop's title field): Enter or ↓ goes to the
 * body; ↑ on the body's first line comes back here (`focusTitle`). The new title is saved when the field is left (the
 * page's rename, as 「題名を変更」; an empty one goes back to the old).
 */
@Composable
private fun PageTitleField(
    controller: AppController, title: String, icon: String?, readOnly: Boolean, focus: FocusRequester,
    onRename: (String) -> Unit, onEnter: () -> Unit,
) {
    var value by remember { mutableStateOf(TextFieldValue(title)) }
    var focused by remember { mutableStateOf(false) }
    // Renamed elsewhere (another device, the ⋮ menu): shown unless being typed here.
    LaunchedEffect(title) { if (!focused) value = TextFieldValue(title) }
    fun commit() {
        val next = value.text.trim()
        if (next.isEmpty()) value = TextFieldValue(title) else if (next != title) onRename(next)
    }
    val version by controller.store.version.collectAsState()
    val style = MaterialTheme.typography.headlineSmall.copy(fontWeight = FontWeight.Bold, color = MaterialTheme.colorScheme.onSurface)
    Row(Modifier.fillMaxWidth().padding(start = 16.dp, end = 16.dp, top = 10.dp, bottom = 2.dp), verticalAlignment = Alignment.CenterVertically) {
        icon?.takeIf { it.isNotBlank() }?.let { own ->
            EmojiLineText(own, controller, version, style, MaterialTheme.colorScheme.onSurface, Modifier.padding(end = 8.dp), 1, null)
        }
        BasicTextField(
            value = value,
            onValueChange = { next -> value = next.copy(text = next.text.replace("\n", " ").take(TITLE_MAX)) },
            readOnly = readOnly,
            singleLine = true,
            textStyle = style,
            cursorBrush = SolidColor(MaterialTheme.colorScheme.primary),
            keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.Sentences, imeAction = ImeAction.Next),
            keyboardActions = KeyboardActions(onNext = {
                commit()
                onEnter()
            }),
            modifier = Modifier.weight(1f).focusRequester(focus)
                .onFocusChanged { state ->
                    if (focused && !state.isFocused) commit()
                    focused = state.isFocused
                }
                .onPreviewKeyEvent { event ->
                    // A hardware keyboard's ↓ goes to the body, like Enter.
                    if (event.type == KeyEventType.KeyDown && event.key == Key.DirectionDown) {
                        commit()
                        onEnter()
                        true
                    } else false
                }
                .semantics { contentDescription = L10n.str(R.string.docs_title_label) },
            decorationBox = { inner ->
                Box {
                    if (value.text.isEmpty()) Text(stringResource(R.string.docs_untitled), style = style.copy(color = MaterialTheme.colorScheme.onSurfaceVariant))
                    inner()
                }
            },
        )
    }
}

/**
 * The format row over the keyboard (M153c: the app's, as on iOS — the editor's own row is hidden, HIDE_WEB_ROW_JS — and
 * Notion's on a phone): ＋ (the editor's `/` block menu at the caret), 「変換」 (the editor's turn-into list for the
 * caret's block), bold / italic / strike / code / link lit when on, `@` (people), a page link (`[[`), a picture,
 * outdent / indent — scrolling when narrow — then undo / redo (dimmed when there is nothing to undo or redo) and
 * 「キーボードを閉じる」, kept at the end. [selection]: the editor's last `selection` (null: none yet, everything on).
 * Taps on these never take the focus from the WebView (Compose buttons take none in touch mode), so Gboard stays up.
 */
@Composable
private fun EditorKeyboardRow(
    selection: WebMessage.Selection?, onCommand: (EditorCommand) -> Unit, onImage: () -> Unit, onDone: () -> Unit,
    /** M227: 「コメント」 on the caret's block (null: none). */
    onComment: (() -> Unit)? = null,
) {
    @Composable
    fun Mark(command: EditorCommand, icon: ImageVector, label: String) {
        val on = selection?.isOn(command) == true
        IconToggleButton(
            checked = on,
            onCheckedChange = { onCommand(command) },
            colors = IconButtonDefaults.iconToggleButtonColors(checkedContentColor = MaterialTheme.colorScheme.primary),
            modifier = Modifier.background(if (on) MaterialTheme.colorScheme.primary.copy(alpha = 0.12f) else ComposeColor.Transparent, CircleShape),
        ) { Icon(icon, contentDescription = label) }
    }
    Row(Modifier.fillMaxWidth().height(44.dp), verticalAlignment = Alignment.CenterVertically) {
        Row(Modifier.weight(1f).horizontalScroll(rememberScrollState()).padding(start = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = { onCommand(EditorCommand.SLASH) }) { Icon(Icons.Outlined.Add, contentDescription = stringResource(R.string.docs_wysiwyg_insert_block)) }
            IconButton(onClick = { onCommand(EditorCommand.TURN_INTO) }, enabled = selection == null || selection.block != null) {
                Icon(Icons.Outlined.TextFields, contentDescription = stringResource(R.string.docs_wysiwyg_turn_into))
            }
            Mark(EditorCommand.BOLD, Icons.Outlined.FormatBold, stringResource(R.string.common_bold))
            Mark(EditorCommand.ITALIC, Icons.Outlined.FormatItalic, stringResource(R.string.composer_format_italic))
            Mark(EditorCommand.STRIKE, Icons.Outlined.FormatStrikethrough, stringResource(R.string.composer_format_strikethrough))
            Mark(EditorCommand.CODE, Icons.Outlined.Code, stringResource(R.string.composer_format_code))
            Mark(EditorCommand.LINK, Icons.Outlined.Link, stringResource(R.string.common_link))
            IconButton(onClick = { onCommand(EditorCommand.MENTION) }) { Icon(Icons.Outlined.AlternateEmail, contentDescription = stringResource(R.string.common_mention)) }
            IconButton(onClick = { onCommand(EditorCommand.PAGE_LINK) }) { Icon(Icons.Outlined.Description, contentDescription = stringResource(R.string.docs_wysiwyg_page_link)) }
            IconButton(onClick = onImage) { Icon(Icons.Outlined.AddPhotoAlternate, contentDescription = stringResource(R.string.common_image)) }
            IconButton(onClick = { onCommand(EditorCommand.OUTDENT) }) { Icon(Icons.AutoMirrored.Outlined.FormatIndentDecrease, contentDescription = stringResource(R.string.docs_wysiwyg_outdent)) }
            IconButton(onClick = { onCommand(EditorCommand.INDENT) }) { Icon(Icons.AutoMirrored.Outlined.FormatIndentIncrease, contentDescription = stringResource(R.string.docs_wysiwyg_indent)) }
            if (onComment != null) IconButton(onClick = onComment) { Icon(Icons.Outlined.AddComment, contentDescription = stringResource(R.string.docs_comments_add)) }
        }
        VerticalDivider(Modifier.height(24.dp))
        IconButton(onClick = { onCommand(EditorCommand.UNDO) }, enabled = selection?.canUndo ?: true) {
            Icon(Icons.AutoMirrored.Outlined.Undo, contentDescription = stringResource(R.string.docs_wysiwyg_undo))
        }
        IconButton(onClick = { onCommand(EditorCommand.REDO) }, enabled = selection?.canRedo ?: true) {
            Icon(Icons.AutoMirrored.Outlined.Redo, contentDescription = stringResource(R.string.docs_wysiwyg_redo))
        }
        IconButton(onClick = onDone) { Icon(Icons.Outlined.KeyboardHide, contentDescription = stringResource(R.string.docs_wysiwyg_done)) }
    }
}

/**
 * The type of a picture served to the WebView, from its first bytes (a thumbnail's type is not in its metadata). Only these
 * four raster types are ever served (2026-11-16): anything else, an SVG among them, is refused whatever the server says.
 */
internal object EditorImageType {
    /** The most of a picture the editor is given (2026-11-16). */
    const val MAX_BYTES = 20L * 1024 * 1024

    /** Every picture's headers: kept privately for an hour, never sniffed as another type, no script or loads of its own. */
    val HEADERS: Map<String, String> = mapOf(
        "Cache-Control" to "private, max-age=3600",
        "X-Content-Type-Options" to "nosniff",
        "Content-Security-Policy" to "default-src 'none'; sandbox",
    )

    fun of(bytes: ByteArray): String? = when {
        bytes.size >= 8 && bytes[0] == 0x89.toByte() && bytes[1] == 'P'.code.toByte() && bytes[2] == 'N'.code.toByte() && bytes[3] == 'G'.code.toByte() -> "image/png"
        bytes.size >= 3 && bytes[0] == 0xFF.toByte() && bytes[1] == 0xD8.toByte() && bytes[2] == 0xFF.toByte() -> "image/jpeg"
        bytes.size >= 6 && bytes[0] == 'G'.code.toByte() && bytes[1] == 'I'.code.toByte() && bytes[2] == 'F'.code.toByte() && bytes[3] == '8'.code.toByte() -> "image/gif"
        bytes.size >= 12 && bytes[0] == 'R'.code.toByte() && bytes[1] == 'I'.code.toByte() && bytes[2] == 'F'.code.toByte() && bytes[3] == 'F'.code.toByte() &&
            bytes[8] == 'W'.code.toByte() && bytes[9] == 'E'.code.toByte() && bytes[10] == 'B'.code.toByte() && bytes[11] == 'P'.code.toByte() -> "image/webp"
        else -> null
    }
}
