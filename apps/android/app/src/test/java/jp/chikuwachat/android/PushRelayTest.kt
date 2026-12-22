package jp.chikuwachat.android

import jp.chikuwachat.android.api.ApiClient
import jp.chikuwachat.android.api.Codec
import jp.chikuwachat.android.api.PushRelayInfo
import jp.chikuwachat.android.api.ServerInfoOut
import jp.chikuwachat.android.app.Workspace
import jp.chikuwachat.android.app.Workspaces
import jp.chikuwachat.android.platform.PushMessage
import jp.chikuwachat.android.platform.PushRelay
import jp.chikuwachat.android.platform.PushRelayCalls
import jp.chikuwachat.android.platform.PushRelayClient
import jp.chikuwachat.android.platform.PushRelayHandle
import kotlinx.coroutines.runBlocking
import okhttp3.Interceptor
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import okio.Buffer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.IOException

/**
 * docs/PUSH_RELAY.md §4: a server that pushes through the open relay gets a handle, never the FCM token; signing out ends
 * the handle at the relay; the push names only the workspace.
 */
class PushRelayTest {
    private class Calls : PushRelayCalls {
        val refs = ArrayList<String>()
        val revoked = ArrayList<String>()
        var online = true
        override suspend fun makeHandle(serverKey: String, token: String, ref: String, lang: String): Pair<String, String>? {
            if (!online) return null
            refs.add(ref)
            return "trh1.h${refs.size}" to "tag"
        }
        override suspend fun revoke(handle: String): Boolean {
            if (online) revoked.add(handle)
            return online
        }
    }

    private val url = "https://push.example.com"
    private val info = PushRelayInfo(url, "key")
    private var clock = 1_000_000_000L

    private fun relay(calls: Calls, store: MemoryStore = MemoryStore(), base: String = url) = PushRelay(store, base, calls) { clock }

    @Test fun whatAServerGets() = runBlocking {
        val calls = Calls()
        val relay = relay(calls)
        assertEquals(PushRelay.Registration.Token, relay.registration("a", null, "tok", "ja"))
        // A server that names another relay would collect tokens: nothing for it, nothing asked.
        assertEquals(PushRelay.Registration.Nothing, relay.registration("a", PushRelayInfo("https://evil.example.com", "key"), "tok", "ja"))
        assertTrue(calls.refs.isEmpty())
        calls.online = false
        assertEquals(PushRelay.Registration.Later, relay.registration("a", info, "tok", "ja"))
        // A build without a relay, or with one that is not https.
        assertEquals(PushRelay.Registration.Nothing, relay(calls, base = "").registration("a", info, "tok", "ja"))
        assertNull(PushRelay.relayUrl("http://push.example.com"))
        assertEquals(BuildConfig.PUSH_RELAY_URL, PushRelay.relayUrl(BuildConfig.PUSH_RELAY_URL))
    }

    @Test fun aHandleIsKeptForAWeekAndMadeAnewWhenSomethingChanged() = runBlocking {
        val calls = Calls()
        val store = MemoryStore()
        // A new object each time: what is kept survives a restart.
        suspend fun ask(token: String = "tok", key: String = "key", lang: String = "ja"): PushRelayHandle =
            (relay(calls, store).registration("a", PushRelayInfo("$url/", key), token, lang) as PushRelay.Registration.Handle).value
        val first = ask()
        clock += 6L * 24 * 3600 * 1000
        assertEquals(first, ask())
        clock += 2L * 24 * 3600 * 1000
        ask()
        assertEquals(2, calls.refs.size)
        ask(token = "tok2")
        ask(token = "tok2", key = "key2")
        ask(token = "tok2", key = "key2", lang = "en")
        assertEquals(5, calls.refs.size)
        assertEquals(setOf(first.ref), calls.refs.toSet()) // the workspace keeps its name
        assertTrue(Regex("^[A-Za-z0-9_-]{22}$").matches(first.ref))
        assertNotEquals(PushRelay.newRef(), PushRelay.newRef())
    }

    @Test fun aSignOutReachesTheRelayEvenLater() = runBlocking {
        val calls = Calls()
        val store = MemoryStore()
        val first = relay(calls, store)
        first.registration("a", info, "tok", "ja")
        calls.online = false
        assertTrue(first.end("a"))
        assertNull(first.ref("a"))
        first.flush()
        assertTrue(calls.revoked.isEmpty())
        calls.online = true
        val restarted = relay(calls, store)
        restarted.flush()
        restarted.flush()
        assertEquals(listOf("trh1.h1"), calls.revoked)
        assertFalse(restarted.end("a")) // nothing left
        assertTrue(store.values.isEmpty())
    }

    private fun server(seen: MutableList<String>, status: () -> Int, body: String) = OkHttpClient.Builder().addInterceptor(Interceptor { chain ->
        val sent = Buffer().also { chain.request().body?.writeTo(it) }.readUtf8()
        seen.add("${chain.request().method} ${chain.request().url} $sent")
        if (status() < 0) throw IOException("down")
        Response.Builder().request(chain.request()).protocol(Protocol.HTTP_1_1).code(status()).message("stub")
            .body(body.toResponseBody("application/json".toMediaType())).build()
    }).build()

    @Test fun theRelayClient() = runBlocking {
        val seen = ArrayList<String>()
        var status = 200
        val client = PushRelayClient(url, server(seen, { status }, """{"handle":"trh1.x","tag":"t","expires_at":"2027-01-01T00:00:00Z"}"""))
        assertEquals("trh1.x" to "t", client.makeHandle("k", "tok", "r", "ja"))
        assertEquals(
            listOf("""POST $url/api/v1/push-relay/public/handles {"server_key":"k","provider":"fcm","token":"tok","ref":"r","lang":"ja"}"""), seen,
        )
        for ((answer, done) in listOf(200 to true, 404 to true, 422 to true, 429 to false, 503 to false, -1 to false)) {
            status = answer
            assertEquals("$answer", done, client.revoke("trh1.x"))
        }
        status = 503
        assertNull(client.makeHandle("k", "tok", "r", "ja"))
    }

    @Test fun theServerGetsTheHandleAndNeverTheToken() = runBlocking {
        val seen = ArrayList<String>()
        val device = """{"id":"d","platform":"android","enabled":true,"push_provider":"fcm","push_registered":true,"created_at":"","updated_at":""}"""
        ApiClient("http://server", server(seen, { 200 }, device)).apply { accessToken = "a" }.updateDeviceRelay("trh1.x", "t")
        assertEquals(listOf("""PUT http://server/api/v1/devices/current {"push_provider":"fcm","push_relay_handle":"trh1.x","push_relay_tag":"t"}"""), seen)
    }

    @Test fun theServersAnswer() {
        fun decode(relay: String) = Codec.snake.decodeFromString(ServerInfoOut.serializer(), """{"product":"chikuwachat","workspace_id":"w","name":"Lab"$relay}""")
        assertNull(decode("").pushRelay)
        assertNull(decode(""","push_relay":null""").pushRelay)
        assertEquals(info, decode(""","push_relay":{"url":"$url","server_key":"key"}""").pushRelay)
    }

    @Test fun thePushFindsItsWorkspaceOrNone() {
        val push = PushMessage.parse(
            mapOf("kind" to "relay", "relay_kind" to "message", "ref" to "rb", "title" to "Taylis", "body" to "新しいメッセージがあります", "badge" to "4", "collapse_key" to "rb"),
        )!!
        assertTrue(push.isRelay && push.shown)
        assertEquals(PushMessage.RELAY_KEY, push.notificationKey)
        assertEquals("message", push.relayKind)
        assertEquals(4, push.badge)
        val a = Workspace(serverUrl = "https://a", name = "A", username = "u", pushRef = "ra")
        val b = Workspace(serverUrl = "https://b", name = "B", username = "u", pushRef = "rb")
        assertEquals(b, Workspaces.routeRelay(listOf(a, b), push.ref))
        assertNull(Workspaces.routeRelay(listOf(a, b), "other"))
        assertNull(Workspaces.routeRelay(listOf(a.copy(pushRef = null), b), null))
        assertNull(Workspaces.routeRelay(listOf(a, b.copy(signedOut = true)), "rb"))
        // Signing in again as the same person keeps the name; another person's sign-in does not.
        fun again(name: String) = Workspaces.signedIn(listOf(b), b.serverUrl, name, "id", null, "s").single().pushRef
        assertEquals("rb", again("u"))
        assertNull(again("v"))
    }
}
