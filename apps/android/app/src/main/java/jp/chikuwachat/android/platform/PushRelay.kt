package jp.chikuwachat.android.platform

import jp.chikuwachat.android.api.PushRelayInfo
import jp.chikuwachat.android.app.Workspaces
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.withContext
import kotlinx.serialization.Serializable
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.builtins.MapSerializer
import kotlinx.serialization.builtins.serializer
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.security.SecureRandom
import java.util.Base64

// docs/PUSH_RELAY.md §4: a server without the app's FCM key pushes through the open relay. The app has the relay make a
// handle for that one server and registers it there instead of its FCM token, which such a server never gets.

/** The handle made for one signed-in account (its server's key), as kept on this device. */
@Serializable
data class PushRelayHandle(
    val handle: String,
    val tag: String,
    /** This app's own random name for the workspace: the push brings it back. */
    val ref: String,
    val serverKey: String,
    val token: String,
    val lang: String,
    val madeAt: Long,
) {
    /** Made anew every week (the relay's last 90 days) and whenever what it was made of changed. */
    fun serves(serverKey: String, token: String, lang: String, now: Long): Boolean =
        this.serverKey == serverKey && this.token == token && this.lang == lang && madeAt <= now && now - madeAt < RENEW_AFTER_MS

    companion object {
        const val RENEW_AFTER_MS = 7L * 24 * 3600 * 1000
    }
}

/** The relay's two calls for the app. */
interface PushRelayCalls {
    /** The handle and its tag; null when the relay could not make one now. */
    suspend fun makeHandle(serverKey: String, token: String, ref: String, lang: String): Pair<String, String>?

    /** Whether nothing is left to do: ended, or a handle the relay does not take back (never a reason to ask forever). */
    suspend fun revoke(handle: String): Boolean
}

class PushRelayClient(private val base: String, private val http: OkHttpClient) : PushRelayCalls {
    override suspend fun makeHandle(serverKey: String, token: String, ref: String, lang: String): Pair<String, String>? {
        val (status, text) = post("handles", mapOf("server_key" to serverKey, "provider" to "fcm", "token" to token, "ref" to ref, "lang" to lang)) ?: return null
        if (status != 200) return null
        val answer = runCatching { Json.parseToJsonElement(text).jsonObject }.getOrNull() ?: return null
        fun field(name: String) = runCatching { answer[name]?.jsonPrimitive?.contentOrNull }.getOrNull()?.takeIf { it.isNotEmpty() }
        return (field("handle") ?: return null) to (field("tag") ?: return null)
    }

    override suspend fun revoke(handle: String): Boolean {
        val (status, _) = post("revoke", mapOf("handle" to handle)) ?: return false
        return status == 200 || (status in 400..499 && status != 408 && status != 429)
    }

    private suspend fun post(path: String, body: Map<String, String>): Pair<Int, String>? = withContext(Dispatchers.IO) {
        val json = JsonObject(body.mapValues { JsonPrimitive(it.value) }).toString()
        try {
            val request = Request.Builder().url("${base.trimEnd('/')}/api/v1/push-relay/public/$path")
                .post(json.toRequestBody("application/json".toMediaType())).build()
            http.newCall(request).execute().use { it.code to it.peekBody(MAX_ANSWER).string() }
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            null
        }
    }

    private companion object {
        const val MAX_ANSWER = 64L * 1024
    }
}

/** The handles of this device's accounts, and the ones to end at the relay once it can be reached. */
class PushRelay(
    private val store: KeyValueStore,
    /** BuildConfig.PUSH_RELAY_URL: https only; empty or anything else = this build uses no relay. */
    base: String,
    private val calls: PushRelayCalls,
    private val now: () -> Long = System::currentTimeMillis,
) {
    /** What to register with a server (PUSH_NOTIFICATIONS.md §3). */
    sealed interface Registration {
        /** It pushes itself: the FCM token. */
        data object Token : Registration
        data class Handle(val value: PushRelayHandle) : Registration
        /** It names a relay this app was not built with: it gets nothing (§4.2). */
        data object Nothing : Registration
        /** The relay could not be asked: again at the next session start. */
        data object Later : Registration
    }

    private val base = relayUrl(base)
    private val lock = Any()
    private var handles: Map<String, PushRelayHandle> = read(HANDLES_KEY, HANDLES) ?: emptyMap()
    private var ending: List<String> = read(ENDING_KEY, ENDING) ?: emptyList()
    private val flushing = Mutex()

    fun ref(account: String): String? = synchronized(lock) { handles[account]?.ref }

    suspend fun registration(account: String, info: PushRelayInfo?, token: String, lang: String): Registration {
        if (info == null) return Registration.Token
        if (base == null || !Workspaces.sameServer(info.url, base)) return Registration.Nothing
        val known = synchronized(lock) { handles[account] }
        if (known != null && known.serves(info.serverKey, token, lang, now())) return Registration.Handle(known)
        val ref = known?.ref ?: newRef()
        val madeAt = now()
        val (handle, tag) = calls.makeHandle(info.serverKey, token, ref, lang) ?: return Registration.Later
        val made = PushRelayHandle(handle, tag, ref, info.serverKey, token, lang, madeAt)
        synchronized(lock) { saveHandles(handles + (account to made)) }
        return Registration.Handle(made)
    }

    /**
     * The account left this device (§4.5): its server may go on sending, so the relay is to be told. Kept until [flush]
     * reaches it. Whether there was a handle to end.
     */
    fun end(account: String): Boolean = synchronized(lock) {
        val handle = handles[account] ?: return false
        saveHandles(handles - account)
        ending = (ending + handle.handle).distinct()
        store.putString(ENDING_KEY, Json.encodeToString(ENDING, ending))
        true
    }

    /** Ends what is still to be ended (after a sign-out, and at every session start). */
    suspend fun flush() {
        if (base == null || !flushing.tryLock()) return
        try {
            while (true) {
                val handle = synchronized(lock) { ending.firstOrNull() } ?: return
                if (!calls.revoke(handle)) return
                synchronized(lock) {
                    ending = ending - handle
                    store.putString(ENDING_KEY, if (ending.isEmpty()) null else Json.encodeToString(ENDING, ending))
                }
            }
        } finally {
            flushing.unlock()
        }
    }

    private fun saveHandles(next: Map<String, PushRelayHandle>) {
        handles = next
        store.putString(HANDLES_KEY, if (next.isEmpty()) null else Json.encodeToString(HANDLES, next))
    }

    private fun <T> read(key: String, serializer: kotlinx.serialization.KSerializer<T>): T? =
        store.getString(key)?.let { runCatching { Json.decodeFromString(serializer, it) }.getOrNull() }

    companion object {
        const val HANDLES_KEY = "chikuwa.pushRelay.handles"
        const val ENDING_KEY = "chikuwa.pushRelay.ending"
        private val HANDLES = MapSerializer(String.serializer(), PushRelayHandle.serializer())
        private val ENDING = ListSerializer(String.serializer())

        fun relayUrl(value: String): String? = Workspaces.normalizeServerUrl(value)?.takeIf { it.startsWith("https://") }

        /** 128 random bits, base64url: a push with a name this app did not make is no workspace's. */
        fun newRef(): String =
            Base64.getUrlEncoder().withoutPadding().encodeToString(ByteArray(16).also { SecureRandom().nextBytes(it) })
    }
}
