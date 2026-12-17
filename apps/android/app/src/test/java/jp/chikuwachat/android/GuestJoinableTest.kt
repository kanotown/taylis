package jp.chikuwachat.android

import jp.chikuwachat.android.api.ApiClient
import jp.chikuwachat.android.api.ChannelOut
import jp.chikuwachat.android.api.Codec
import jp.chikuwachat.android.api.MembershipOut
import jp.chikuwachat.android.api.UserMe
import jp.chikuwachat.android.api.UserPublic
import jp.chikuwachat.android.sync.ChannelState
import jp.chikuwachat.android.sync.EngineOptions
import jp.chikuwachat.android.sync.Store
import jp.chikuwachat.android.sync.SyncEngine
import jp.chikuwachat.android.ui.GuestJoinable
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.yield
import okhttp3.Interceptor
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** M244 (docs/SECURITY.md §3.1, MOBILE_UI.md 「参加できるチャンネル」): channels open to guests, as on the desktop. */
class GuestJoinableTest {
    private fun channel(
        id: String = "c1", type: String = "public", guestJoinable: Boolean = false, timesOwnerId: String? = null,
        archived: Boolean = false, member: Boolean = true,
    ) = ChannelOut(
        id = id, type = type, name = id, archived = archived, lastSeq = 0, createdAt = "", updatedAt = "",
        membership = if (member) MembershipOut("member", "") else null, timesOwnerId = timesOwnerId, guestJoinable = guestJoinable,
    )

    private fun state(channel: ChannelOut, member: Boolean = true) = ChannelState(channel, isMember = member)

    private fun me(role: String, capabilities: List<String>? = null) =
        UserMe("u", "u", "U", role, null, "", "", null, false, capabilities = capabilities)

    private val admin = me("admin", listOf("users.manage", "channels.manage", "channels.manage_any"))
    private val manager = me("manager", listOf("invites.manage", "channels.manage"))
    private val member = me("member", emptyList())

    @Test fun capabilitiesComeFromTheServerAndAnOlderOneLeavesOnlyAdministrators() {
        assertTrue(admin.can("channels.manage"))
        assertTrue(manager.can("channels.manage"))
        assertFalse(manager.can("users.manage"))
        assertFalse(member.can("channels.manage"))
        // A server before M142 sends no capabilities: an administrator may do everything there, anyone else nothing.
        assertTrue(me("admin").can("channels.manage"))
        assertFalse(me("manager").can("channels.manage"))
        assertFalse(me("member").can("channels.manage"))
        // As the server sends them (and without the key).
        val json = """{"id":"u","username":"m","display_name":"M","role":"manager","created_at":"","updated_at":"","must_change_password":false"""
        assertEquals(listOf("channels.manage"), Codec.snake.decodeFromString(UserMe.serializer(), "$json,\"capabilities\":[\"channels.manage\"]}").capabilities)
        assertTrue(Codec.snake.decodeFromString(UserMe.serializer(), "$json,\"capabilities\":[\"channels.manage\"]}").can("channels.manage"))
        assertNull(Codec.snake.decodeFromString(UserMe.serializer(), "$json}").capabilities)
    }

    @Test fun whoMaySwitchIt() {
        val open = channel()
        // Administrators and managers (channels.manage), whether or not they own the channel.
        assertTrue(GuestJoinable.canSet(open, admin::can))
        assertTrue(GuestJoinable.canSet(open, manager::can))
        // An owner who is a plain member may not (403 manager_required); nor a member.
        assertFalse(GuestJoinable.canSet(open.copy(membership = MembershipOut("owner", "")), member::can))
        assertFalse(GuestJoinable.canSet(open, member::can))
        // Only a public channel (409 guest_joinable_invalid), a times too since M249, and not archived.
        assertFalse(GuestJoinable.canSet(channel(type = "private"), admin::can))
        assertTrue(GuestJoinable.canSet(channel(timesOwnerId = "u2"), admin::can))
        assertFalse(GuestJoinable.canSet(channel(archived = true), admin::can))
        assertFalse(GuestJoinable.canSet(channel(type = "dm"), admin::can))
        assertFalse(GuestJoinable.canSet(channel(type = "group_dm"), admin::can))
    }

    @Test fun channelInfoShowsTheSwitchOrOneLine() {
        val closed = channel()
        val open = channel(guestJoinable = true)
        assertEquals(GuestJoinable.Info.SWITCH, GuestJoinable.info(state(closed), manager::can))
        assertEquals(GuestJoinable.Info.SWITCH, GuestJoinable.info(state(open), admin::can))
        // The other members read 「ゲストも参加できるチャンネルです」 only when it is open.
        assertEquals(GuestJoinable.Info.LINE, GuestJoinable.info(state(open), member::can))
        assertEquals(GuestJoinable.Info.NONE, GuestJoinable.info(state(closed), member::can))
        // Archived: nobody switches it, the line stays (as on the desktop).
        assertEquals(GuestJoinable.Info.LINE, GuestJoinable.info(state(open.copy(archived = true)), admin::can))
        // Not a member (a preview), a DM: nothing.
        assertEquals(GuestJoinable.Info.NONE, GuestJoinable.info(state(open.copy(membership = null), member = false), admin::can))
        assertEquals(GuestJoinable.Info.NONE, GuestJoinable.info(state(channel(type = "dm")), admin::can))
    }

    @Test fun aGuestsBrowserOpensOnlyTheirOwnChannelsAndShowsNoBadge() {
        val open = channel(guestJoinable = true, member = false)
        // A guest: a row they are not in opens nothing (no preview), only their own do; 「参加」 joins.
        assertFalse(GuestJoinable.rowOpens(open, mine = false, guest = true))
        assertTrue(GuestJoinable.rowOpens(open, mine = true, guest = true))
        // Anyone else: a public channel opens to be read first; a private one only when mine.
        assertTrue(GuestJoinable.rowOpens(open, mine = false, guest = false))
        assertFalse(GuestJoinable.rowOpens(channel(type = "private", member = false), mine = false, guest = false))
        // 「ゲストも参加可」 for everyone but guests, on the open ones only.
        assertTrue(GuestJoinable.badge(open, guest = false))
        assertFalse(GuestJoinable.badge(open, guest = true))
        assertFalse(GuestJoinable.badge(channel(), guest = false))
    }

    @Test fun theBrowsersLastLine() {
        val mineRow = channel("mine")
        val openRow = channel("open", guestJoinable = true, member = false)
        val mine = { c: ChannelOut -> c.membership != null }
        // A guest with nothing to join is told where channels come from, below their own channels or alone.
        assertEquals(GuestJoinable.Empty.NOTHING_TO_JOIN, GuestJoinable.emptyLine(listOf(mineRow), "", guest = true, mine = mine))
        assertEquals(GuestJoinable.Empty.NOTHING_TO_JOIN, GuestJoinable.emptyLine(emptyList(), "  ", guest = true, mine = mine))
        assertNull(GuestJoinable.emptyLine(listOf(mineRow, openRow), "", guest = true, mine = mine))
        // A filter that matches nothing says so, for a guest too.
        assertEquals(GuestJoinable.Empty.NOTHING_FOUND, GuestJoinable.emptyLine(emptyList(), "zzz", guest = true, mine = mine))
        assertNull(GuestJoinable.emptyLine(listOf(mineRow), "mi", guest = true, mine = mine))
        // Everyone else: only an empty list has a line.
        assertEquals(GuestJoinable.Empty.NOTHING_FOUND, GuestJoinable.emptyLine(emptyList(), "", guest = false, mine = mine))
        assertNull(GuestJoinable.emptyLine(listOf(mineRow), "", guest = false, mine = mine))
    }

    @Test fun decodesWithAndWithoutTheKeyAndTheStoreTakesEachAnswer() {
        val json = """{"id":"c1","type":"public","name":"general","archived":false,"last_seq":3,"created_at":"","updated_at":""}"""
        assertFalse(Codec.snake.decodeFromString(ChannelOut.serializer(), json).guestJoinable) // a server before M244
        val opened = Codec.snake.decodeFromString(ChannelOut.serializer(), json.dropLast(1) + ",\"guest_joinable\":true}")
        assertTrue(opened.guestJoinable)
        // A channel persisted before M244 reads as closed; one persisted after keeps it.
        val persisted = Codec.plain.encodeToString(ChannelState.serializer(), ChannelState(opened, isMember = true))
        assertTrue(Codec.plain.decodeFromString(ChannelState.serializer(), persisted).channel.guestJoinable)
        val before = persisted.replace(",\"guestJoinable\":true", "")
        assertFalse(before, before.contains("guestJoinable"))
        assertFalse(Codec.plain.decodeFromString(ChannelState.serializer(), before).channel.guestJoinable)
        // The PATCH's answer and channel.updated replace it (closed again: false is taken, not kept from before).
        val store = Store()
        store.upsertChannel(opened, isMember = true)
        assertTrue(store.channel("c1")!!.channel.guestJoinable)
        store.upsertChannel(opened.copy(guestJoinable = false, membership = null))
        assertFalse(store.channel("c1")!!.channel.guestJoinable)
        assertTrue(store.channel("c1")!!.isMember)
    }

    @Test fun theSwitchSendsGuestJoinable() = runBlocking {
        val sent = ArrayList<Pair<String, String>>()
        val answer = """{"id":"c1","type":"public","name":"general","archived":false,"last_seq":3,"created_at":"","updated_at":"","guest_joinable":true}"""
        val client = ApiClient("http://server", OkHttpClient.Builder().addInterceptor(Interceptor { chain ->
            val request = chain.request()
            val buffer = okio.Buffer(); request.body?.writeTo(buffer); sent.add("${request.method} ${request.url.encodedPath}" to buffer.readUtf8())
            Response.Builder().request(request).protocol(Protocol.HTTP_1_1).code(200).message("stub")
                .body(answer.toResponseBody("application/json".toMediaType())).build()
        }).build())
        client.accessToken = "a"
        assertTrue(client.updateChannel("c1", guestJoinable = true).guestJoinable)
        client.updateChannel("c1", guestJoinable = false)
        client.updateChannel("c1", topic = "t")
        assertEquals("PATCH /api/v1/channels/c1", sent[0].first)
        assertEquals("""{"guest_joinable":true}""", sent[0].second)
        assertEquals("""{"guest_joinable":false}""", sent[1].second)
        assertEquals("""{"topic":"t"}""", sent[2].second) // the other edits leave it alone
    }

    private class World(role: String) {
        val server = FakeServer()
        val alice: UserPublic = server.addUser("alice")
        val bob: UserPublic = server.addUser("bob", role)
        val home = server.createChannel("general", alice.id).also { server.join(it.id, bob.id) }
        val open = server.createChannel("open", alice.id).also { created ->
            server.channels.getValue(created.id).let { it.channel = it.channel.copy(guestJoinable = true) }
        }
        val closed = server.createChannel("closed", alice.id)
        val store = Store(MemoryPersistence())
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Unconfined)
        val engine = SyncEngine(server.api(bob.id), server.connector(bob.id), "ws://fake", store, { "token" }, scope, EngineOptions(pageSize = 3, sleep = {}, random = { 0.5 }))

        suspend fun settle() = repeat(10) { engine.idle(); yield() }

        fun close() {
            engine.stop()
            scope.cancel()
        }
    }

    @Test fun aGuestsStoreKeepsOutTheChannelsOpenToGuests() = runBlocking {
        // The server lists them to a guest (for the browser), but a guest reads one only once in: none is kept as
        // browsable, so ✏️ and the recent conversations never offer one to open (no preview).
        val w = World(role = "guest")
        assertEquals(listOf(w.open.id), w.server.api(w.bob.id).publicChannels().map { it.id })
        w.engine.start(); w.settle()
        assertEquals(true, w.store.channel(w.home.id)?.isMember)
        assertNull(w.store.channel(w.open.id))
        assertNull(w.store.channel(w.closed.id))
        // Even one that got into the list somehow goes with the next load.
        w.store.upsertChannel(w.server.channels.getValue(w.open.id).channel.copy(membership = null), isMember = false)
        w.engine.loadBrowsableChannels()
        assertNull(w.store.channel(w.open.id))
        w.close()
    }

    @Test fun aMembersStoreHasThemBrowsableAndMarked() = runBlocking {
        val w = World(role = "member")
        w.engine.start(); w.settle()
        assertEquals(false, w.store.channel(w.open.id)?.isMember)
        assertTrue(w.store.channel(w.open.id)!!.channel.guestJoinable)
        assertFalse(w.store.channel(w.closed.id)!!.channel.guestJoinable)
        w.close()
    }
}
