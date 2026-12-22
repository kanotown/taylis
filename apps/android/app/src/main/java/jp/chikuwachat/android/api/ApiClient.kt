package jp.chikuwachat.android.api

import jp.chikuwachat.android.sync.ActivityApi
import jp.chikuwachat.android.sync.CalendarApi
import jp.chikuwachat.android.sync.CalendarFeedApi
import jp.chikuwachat.android.ui.CalendarRecurrence
import jp.chikuwachat.android.ui.OccurrenceScope
import jp.chikuwachat.android.sync.TaskApi
import jp.chikuwachat.android.sync.AiApi
import jp.chikuwachat.android.sync.AiTaskApi
import jp.chikuwachat.android.sync.CanvasApi
import jp.chikuwachat.android.sync.MyCanvasesApi
import jp.chikuwachat.android.sync.WikiApi
import jp.chikuwachat.android.sync.ChannelApi
import jp.chikuwachat.android.sync.ChannelLinksApi
import jp.chikuwachat.android.sync.ReservationsApi
import jp.chikuwachat.android.sync.AttendanceApi
import jp.chikuwachat.android.sync.ActionsApi
import jp.chikuwachat.android.sync.DraftApi
import jp.chikuwachat.android.sync.SendOptions
import jp.chikuwachat.android.sync.SyncApi
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MultipartBody
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody
import okhttp3.RequestBody.Companion.toRequestBody
import java.io.IOException
import java.net.URLEncoder
import java.net.URLEncoder as Enc

/** Structured API errors (ARCHITECTURE.md §9). */
sealed class ApiException(message: String) : Exception(message) {
    /** `details`: the error envelope's extra facts (M46: a canvas conflict carries the current canvas), when it has any. */
    class Api(val status: Int, val code: String, val detail: String, val details: JsonElement? = null) : ApiException("$detail ($code)") {
        val isAuth: Boolean get() = status == 401
        /** Temporary failures worth retrying; the idempotency key prevents duplicates. */
        val isRetryable: Boolean get() = status == 429 || status >= 500
    }

    class Network(cause: Throwable) : ApiException(cause.message ?: "network error")
}

fun Throwable.isRetryable(): Boolean = this is ApiException.Network || (this is ApiException.Api && isRetryable)

/** M214 (docs/SIGN_IN.md §5.6): how an invite is accepted or a recovery link used, exactly one of the two. */
sealed interface InviteSecret {
    class Password(val password: String) : InviteSecret {
        override fun toString(): String = "Password(…)"
    }

    /** A claim ticket of Google and the verifier behind its challenge. */
    class Claim(val ticket: String, val verifier: String) : InviteSecret {
        override fun toString(): String = "Claim(…)"
    }
}

/**
 * 2026-11-16 (a hostile-server review): how much of an answer the app holds in memory. Whole-body reads (bytes(), string())
 * took whatever a server sent, and an answer of hundreds of MB (or a Content-Length claiming it) ran the app out of memory.
 */
data class ResponseLimits(
    /** A JSON answer (the largest: a bootstrap, a page of history, a canvas or a page). */
    val json: Long = 32L * 1024 * 1024,
    /** Bytes [ApiClient.fetchBytes] reads unless the caller says otherwise (a picture to show, a thumbnail, a document's preview). */
    val bytes: Long = 50L * 1024 * 1024,
    /** A workspace icon, an avatar or a custom emoji. */
    val small: Long = 2L * 1024 * 1024,
) {
    companion object {
        /** The code of the error for an answer over its limit (no retry: the same answer would come again). */
        const val TOO_LARGE = "response_too_large"

        fun tooLarge(limit: Long): ApiException.Api = ApiException.Api(0, TOO_LARGE, "The answer is larger than $limit bytes")

        /**
         * All of [body] when it is (and says it is) at most [limit] bytes, else [tooLarge]: at most [limit] + 1 bytes are
         * ever read.
         */
        fun read(body: okhttp3.ResponseBody, limit: Long): ByteArray {
            if (body.contentLength() > limit) throw tooLarge(limit)
            val source = body.source()
            if (source.request(limit + 1)) throw tooLarge(limit)
            return source.buffer.readByteArray()
        }

        /** [read] as text in the answer's charset (UTF-8 when it names none). */
        fun readString(body: okhttp3.ResponseBody, limit: Long): String =
            String(read(body, limit), body.contentType()?.charset(Charsets.UTF_8) ?: Charsets.UTF_8)
    }
}

/**
 * Refused for good (4xx other than 429 and 401): sending the same request again cannot succeed. A 401 is temporary
 * (§7.2, M28c): the reconnect renews the token, or signs the workspace out; the desktop keeps the send queued and iOS
 * treats it the same, so an unsent message or read mark waits rather than being dropped or marked failed.
 */
fun Throwable.isRefusal(): Boolean = this is ApiException.Api && status in 400..499 && status != 429 && status != 401

/** Thin HTTP client: bearer auth, single-flight refresh on token_expired, structured errors. */
class ApiClient(
    val baseUrl: String,
    private val http: OkHttpClient = OkHttpClient(),
    /**
     * Wall-clock ms (a token keeps expiring while the device sleeps, unlike a monotonic clock) and a wait;
     * injectable for tests (access token expiry, refresh retries).
     */
    private val clock: () -> Long = { System.currentTimeMillis() },
    private val sleep: suspend (Long) -> Unit = { delay(it) },
    /** 2026-11-16: how much of an answer is read into memory (tests make them small). */
    val limits: ResponseLimits = ResponseLimits(),
) : SyncApi, DraftApi, ChannelLinksApi, ReservationsApi, AttendanceApi, ActionsApi, ActivityApi, CanvasApi, MyCanvasesApi, ChannelApi, CalendarApi, CalendarFeedApi, TaskApi, AiApi, AiTaskApi, WikiApi,
    jp.chikuwachat.android.sync.WikiDbApi, jp.chikuwachat.android.sync.WikiTemplatesApi, jp.chikuwachat.android.sync.DriveApi,
    jp.chikuwachat.android.sync.DriveWriteApi, jp.chikuwachat.android.sync.LendingApi, jp.chikuwachat.android.sync.AlbumApi,
    jp.chikuwachat.android.sync.MessagePreviewApi,
    jp.chikuwachat.android.sync.DrivePostApi, jp.chikuwachat.android.sync.WikiCommentsApi {
    @Volatile private var sessionVersion = 0
    @Volatile var accessToken: String? = null
    @Volatile var refreshToken: String? = null
    /** When the access token stops being accepted, on [clock]; 0 = unknown (a token set by hand). */
    @Volatile private var accessExpiresAt = 0L
    var onTokens: ((TokenResponse) -> Unit)? = null
    var onSignedOut: (() -> Unit)? = null
    private val refreshMutex = Mutex()

    val wsUrl: String
        get() = baseUrl.trimEnd('/').replaceFirst("http", "ws") + "/api/v1/ws"

    // --- auth -------------------------------------------------------------------------------

    /** `totpCode` (M12i) is the authenticator or recovery code once the server answered 401 totp_required. */
    suspend fun login(username: String, password: String, platform: String, deviceName: String?, appVersion: String?, totpCode: String? = null): TokenResponse {
        val body = buildJsonObject {
            put("username", username)
            put("password", password)
            put("device", device(platform, deviceName, appVersion))
            if (!totpCode.isNullOrEmpty()) put("totp_code", totpCode)
        }
        val tokens: TokenResponse = request("POST", "/api/v1/auth/login", body, auth = false)
        apply(tokens)
        return tokens
    }

    /** The `device` of a sign-in (DeviceCreate): the same for a password login, an invite and a Google sign-in. */
    private fun device(platform: String, deviceName: String?, appVersion: String?): JsonObject = buildJsonObject {
        put("platform", platform)
        put("device_name", deviceName?.let { JsonPrimitive(it) } ?: JsonNull)
        put("app_version", appVersion?.let { JsonPrimitive(it) } ?: JsonNull)
    }

    /** M48 (docs/SSO.md §3): GET /auth/methods, no sign-in. 404 on a server before M48. */
    suspend fun authMethods(): AuthMethodsOut = request("GET", "/api/v1/auth/methods", auth = false)

    /**
     * M48: the one-time ticket the browser brought back and the verifier this app made when it opened the start URL →
     * the same tokens as a login. 401 invalid_ticket (unknown, used, expired, wrong verifier) or account_disabled.
     */
    suspend fun ssoExchange(ticket: String, verifier: String, platform: String, deviceName: String?, appVersion: String?): TokenResponse {
        val body = buildJsonObject {
            put("ticket", ticket)
            put("verifier", verifier)
            put("device", device(platform, deviceName, appVersion))
        }
        val tokens: TokenResponse = request("POST", "/api/v1/auth/sso/exchange", body, auth = false)
        apply(tokens)
        return tokens
    }

    /** SYNC_PROTOCOL.md §7.2: an access token that is still good for `marginMs` needs no refresh (and no rotation). */
    fun hasFreshAccessToken(marginMs: Long = 60_000): Boolean = accessToken != null && accessExpiresAt - clock() > marginMs

    /**
     * A request that finds no access token (a restored session, a workspace in the background) gets one first. When
     * several start together only the first refreshes; the others use its token (every rotation risks the token).
     */
    private suspend fun ensureAccessToken() = refreshMutex.withLock { if (accessToken == null && refreshToken != null) rotate() }

    /**
     * Rotates the refresh token. When the answer is lost (network error, 429 / 5xx) the server may already
     * have rotated it; the old token is accepted again for 30 s (SECURITY.md §2.3), so the retry comes
     * quickly and inside that window instead of after the reconnect backoff (which would look like reuse).
     */
    suspend fun refresh(): TokenResponse = refreshMutex.withLock { rotate() }

    private suspend fun rotate(): TokenResponse {
        val version = sessionVersion
        val token = refreshToken ?: throw ApiException.Api(401, "missing_token", "No refresh token")
        val started = clock()
        var wait = REFRESH_RETRY_FIRST_MS
        while (true) {
            try {
                val tokens: TokenResponse = request("POST", "/api/v1/auth/refresh", buildJsonObject { put("refresh_token", token) }, auth = false)
                if (version != sessionVersion) throw ApiException.Api(401, "session_changed", "Session changed")
                apply(tokens)
                return tokens
            } catch (e: ApiException) {
                if (e.isRetryable() && version == sessionVersion && clock() - started + wait <= REFRESH_GRACE_MS) {
                    sleep(wait)
                    wait *= 2
                    continue
                }
                if (e is ApiException.Api && e.isAuth && version == sessionVersion) signOut()
                throw e
            }
        }
    }

    /**
     * SYNC_PROTOCOL.md §11: revokes the session on the server (an expired access token is refreshed and the
     * call sent again), then forgets the tokens either way. False when the server could not be told.
     */
    suspend fun logout(): Boolean {
        val revoked = try {
            requestRaw("POST", "/api/v1/auth/logout", null, auth = true, retry401 = true)
            true
        } catch (e: CancellationException) {
            throw e
        } catch (e: ApiException.Api) {
            e.isAuth // refused as signed out: the session is gone already
        } catch (e: ApiException) {
            false
        }
        signOut()
        return revoked
    }

    fun signOut() {
        sessionVersion++
        accessToken = null
        refreshToken = null
        onSignedOut?.invoke()
    }

    private fun apply(tokens: TokenResponse) {
        accessToken = tokens.accessToken
        accessExpiresAt = clock() + tokens.expiresIn * 1000L
        refreshToken = tokens.refreshToken
        onTokens?.invoke(tokens)
    }

    // --- endpoints --------------------------------------------------------------------------

    override suspend fun me(): UserMe = request("GET", "/api/v1/users/me")

    suspend fun changePassword(current: String, new: String) {
        requestRaw("PUT", "/api/v1/users/me/password", buildJsonObject { put("current_password", current); put("new_password", new) }, auth = true, retry401 = true)
    }

    /** M40: my signed-in sessions, this one marked `current`. */
    suspend fun sessions(): List<SessionOut> = request("GET", "/api/v1/auth/sessions")

    /** 「テスト通知を送る」 (PUSH_NOTIFICATIONS.md §15): a push to every device of mine, with what happened on each. */
    suspend fun sendTestNotification(): TestNotificationOut = request("POST", "/api/v1/users/me/test-notification")

    /** M40: signs another of my sessions out (its refresh token stops working; 204). */
    suspend fun revokeSession(id: String) {
        requestRaw("DELETE", "/api/v1/auth/sessions/$id", null, auth = true, retry401 = true)
    }

    suspend fun users(): List<UserPublic> = request("GET", "/api/v1/users")

    /** M77: `activity_include` makes its `activity` badge count the canvas items too (CANVAS.md §20.3). */
    override suspend fun bootstrap(): BootstrapOut = request("GET", "/api/v1/sync/bootstrap?" + ActivityInclude.query("activity_include"))

    suspend fun channels(includePublic: Boolean): List<ChannelOut> =
        request("GET", "/api/v1/channels" + if (includePublic) "?include=public" else "")

    override suspend fun publicChannels(): List<ChannelOut> = channels(includePublic = true).filter { it.membership == null }

    /** One channel: mine (with `last_message`, M49), or any public one (a link into a channel not in the browse list, M27 preview). */
    override suspend fun channel(id: String): ChannelOut = request("GET", "/api/v1/channels/$id")

    suspend fun createChannel(name: String, type: String): ChannelOut =
        request("POST", "/api/v1/channels", buildJsonObject { put("name", name); put("type", type) })

    suspend fun joinChannel(id: String): ChannelOut = request("POST", "/api/v1/channels/$id/join", buildJsonObject {})

    /** M24: my times, made on the first call (201) and returned afterwards (200); 403 for guests. */
    suspend fun ensureTimes(): ChannelOut = request("POST", "/api/v1/times", buildJsonObject {})

    /** M11h: leaving answers 204, so nothing is decoded. */
    suspend fun leaveChannel(id: String) {
        requestRaw("POST", "/api/v1/channels/$id/leave", buildJsonObject {}, auth = true, retry401 = true)
    }

    suspend fun archiveChannel(id: String): ChannelOut = request("POST", "/api/v1/channels/$id/archive", buildJsonObject {})
    /** M13d: owner or administrator; the channel becomes writable again. */
    suspend fun unarchiveChannel(id: String): ChannelOut = request("POST", "/api/v1/channels/$id/unarchive", buildJsonObject {})

    /**
     * `postingPolicy` (M15a) and `type` (M15b: "public" / "private") are for owners and admins; `guestJoinable` (M244)
     * for administrators and managers (channels.manage; 409 guest_joinable_invalid on a private channel; a times may since M249).
     */
    suspend fun updateChannel(
        channelId: String, topic: String? = null, name: String? = null, purpose: String? = null,
        postingPolicy: String? = null, type: String? = null, guestJoinable: Boolean? = null,
    ): ChannelOut =
        request("PATCH", "/api/v1/channels/$channelId", buildJsonObject {
            topic?.let { put("topic", it) }
            name?.let { put("name", it) }
            purpose?.let { put("purpose", it) }
            postingPolicy?.let { put("posting_policy", it) }
            type?.let { put("type", it) }
            guestJoinable?.let { put("guest_joinable", it) }
        })

    /** M35: `level` null follows the overall setting; `muted` null leaves the mute-until-unmuted as it is. */
    suspend fun setNotificationPreference(channelId: String, level: String?, mutedUntil: String?, muted: Boolean? = null): NotificationPreferenceOut =
        request("PUT", "/api/v1/channels/$channelId/notification-preference", buildJsonObject {
            put("level", level)
            put("muted_until", mutedUntil)
            muted?.let { put("muted", it) }
        })

    suspend fun updateMe(displayName: String? = null, email: String? = null): UserMe =
        request("PATCH", "/api/v1/users/me", buildJsonObject {
            displayName?.let { put("display_name", it) }
            email?.let { put("email", it) }
        })

    /** M11d: profile card fields; JsonNull clears a field, omitted fields keep their value. */
    suspend fun updateProfile(fields: JsonObject): UserMe = request("PATCH", "/api/v1/users/me", fields)

    /**
     * docs/PRESENCE.md §11.4: the status menu's choice (auto / away / dnd / invisible; dnd with `duration` and `tz`),
     * built by [jp.chikuwachat.android.ui.PresenceRules.body]. A server before it answers 404.
     */
    suspend fun setMyPresence(body: JsonObject): UserMe = request("PUT", "/api/v1/users/me/presence", body)

    /** M96: a new username (409 username_taken / username_reserved, 429 username_change_limited). */
    suspend fun updateUsername(username: String): UserMe =
        request("PATCH", "/api/v1/users/me", buildJsonObject { put("username", username) })

    /**
     * M23: my research topic and reading on the lab roster (404 roster_entry_not_found while I am not on it). Both are
     * always sent, null as JSON null: an omitted field keeps its value on the server, and a data class body would lose
     * its nulls to `explicitNulls = false`.
     */
    suspend fun updateMyRosterLine(researchTopic: String?, reading: String?): LabProfileOut =
        request("PATCH", "/api/v1/lab/roster/me", buildJsonObject {
            put("research_topic", researchTopic)
            put("reading", reading)
        })

    suspend fun members(channelId: String): List<MemberOut> = request("GET", "/api/v1/channels/$channelId/members")

    suspend fun addMember(channelId: String, userId: String): MemberOut =
        request("POST", "/api/v1/channels/$channelId/members", buildJsonObject { put("user_id", userId) })

    /**
     * M88 (MEMBERSHIP.md §1): several people in one action, so the channel gets one 「A が B、C を追加しました」 (at most 50;
     * those already in are answered as they are). 405 from a server before M88 (AppController.addMembers falls back).
     */
    suspend fun addMembers(channelId: String, userIds: List<String>): List<MemberOut> =
        request("POST", "/api/v1/channels/$channelId/members/batch", buildJsonObject { put("user_ids", buildJsonArray { userIds.forEach { add(JsonPrimitive(it)) } }) })

    /** L4 (M31): make a member an owner ("owner") or a member again ("member"); owners and admins. */
    suspend fun updateMemberRole(channelId: String, userId: String, role: String): MemberOut =
        request("PATCH", "/api/v1/channels/$channelId/members/$userId", buildJsonObject { put("role", role) })

    suspend fun createDm(userIds: List<String>): ChannelOut =
        request("POST", "/api/v1/dms", buildJsonObject { put("user_ids", buildJsonArray { userIds.forEach { add(JsonPrimitive(it)) } }) })

    /** Register (or clear, with null) this session's push token (PUSH_NOTIFICATIONS.md §3). */
    suspend fun updateDevice(pushProvider: String, pushToken: String?): DeviceOut =
        request("PUT", "/api/v1/devices/current", buildJsonObject {
            put("push_provider", pushProvider)
            put("push_token", pushToken?.let { JsonPrimitive(it) } ?: JsonNull)
        })

    /** The same on a server that pushes through the open relay (docs/PUSH_RELAY.md §4): the handle, never the token. */
    suspend fun updateDeviceRelay(handle: String, tag: String): DeviceOut =
        request("PUT", "/api/v1/devices/current", buildJsonObject {
            put("push_provider", "fcm")
            put("push_relay_handle", handle)
            put("push_relay_tag", tag)
        })

    /** This session's device row gets this build's version (once per session start); the push token stays. */
    suspend fun updateAppVersion(version: String): DeviceOut =
        request("PUT", "/api/v1/devices/current", buildJsonObject { put("app_version", version) })

    override suspend fun history(channelId: String, beforeSeq: Int?, limit: Int): HistoryOut {
        val query = "limit=$limit" + (beforeSeq?.let { "&before_seq=$it" } ?: "")
        return request("GET", "/api/v1/channels/$channelId/messages?$query")
    }

    override suspend fun delta(channelId: String, sinceSeq: Int, limit: Int): DeltaOut =
        request("GET", "/api/v1/channels/$channelId/sync?since_seq=$sinceSeq&limit=$limit")

    /**
     * M186 (docs/CHANNEL_FILES.md §7.6): `attachmentIds` (sent only when not null) are the message's files after the edit:
     * the ones it keeps and my new uploads after them.
     */
    suspend fun editMessage(messageId: String, body: String, attachmentIds: List<String>? = null): MessageOut =
        request("PATCH", "/api/v1/messages/$messageId", buildJsonObject {
            put("body", body)
            if (attachmentIds != null) put("attachment_ids", buildJsonArray { attachmentIds.forEach { add(JsonPrimitive(it)) } })
        })

    /**
     * Returns the tombstone (deleted = true) so the caller can apply it locally. CF1 (docs/CHANNEL_FILES.md §7.3):
     * `driveFiles` `auto` / `keep` says what becomes of its files in the channel's drive (null: the server's `auto`).
     */
    suspend fun deleteMessage(messageId: String, driveFiles: String? = null): MessageOut =
        request("DELETE", "/api/v1/messages/$messageId" + (driveFiles?.let { "?drive_files=$it" } ?: ""))

    /** CF1 (§7.3): what deleting the message would do to each of its files in the drive (the confirmation's checkbox). */
    suspend fun messageDriveFiles(messageId: String): DriveMessageFilesOut = request("GET", "/api/v1/messages/$messageId/drive-files")

    /** CF1 (§6.5): a file (a group) back from the drive's trash, under a free name when its own is taken. */
    suspend fun restoreDriveItem(itemId: String): DriveItemOut =
        request("POST", "/api/v1/drive/items/$itemId/restore", buildJsonObject { put("on_conflict", "rename") })

    /** CF1 (§9): the channel's own choice (owners and admins); null follows the workspace. */
    suspend fun setChannelFilesToDrive(channelId: String, value: Boolean?): ChannelOut =
        request("PATCH", "/api/v1/channels/$channelId", buildJsonObject { put("files_to_drive", value?.let { JsonPrimitive(it) } ?: JsonNull) })
    suspend fun message(messageId: String): MessageOut = request("GET", "/api/v1/messages/$messageId")

    suspend fun addReaction(messageId: String, emoji: String): MessageOut =
        request("PUT", "/api/v1/messages/$messageId/reactions/" + URLEncoder.encode(emoji, "UTF-8"), buildJsonObject {})

    suspend fun removeReaction(messageId: String, emoji: String): MessageOut =
        request("DELETE", "/api/v1/messages/$messageId/reactions/" + URLEncoder.encode(emoji, "UTF-8"))

    override suspend fun markRead(channelId: String, lastReadSeq: Int): ReadStateOut =
        request("PUT", "/api/v1/channels/$channelId/read", buildJsonObject { put("last_read_seq", lastReadSeq) })

    /** 「ここから未読にする」: the exact position, may move backwards (SYNC_PROTOCOL.md §10 mode=set). */
    override suspend fun setReadPosition(channelId: String, lastReadSeq: Int): ReadStateOut =
        request("PUT", "/api/v1/channels/$channelId/read", buildJsonObject { put("last_read_seq", lastReadSeq); put("mode", "set") })

    override suspend fun postMessage(
        channelId: String, clientMsgId: String, body: String, parentId: String?, attachmentIds: List<String>, options: SendOptions,
    ): Pair<MessageOut, Boolean> {
        val (text, status) = requestRaw(
            "POST", "/api/v1/channels/$channelId/messages",
            buildJsonObject {
                put("client_msg_id", clientMsgId)
                put("body", body)
                put("parent_id", parentId?.let { JsonPrimitive(it) } ?: JsonNull)
                put("attachment_ids", buildJsonArray { attachmentIds.forEach { add(JsonPrimitive(it)) } })
                if (options.alsoInChannel) put("also_in_channel", true) // M15c
                options.priority?.let { put("priority", it) } // M15e
                if (options.ackRequested) put("ack_requested", true)
            },
            auth = true, retry401 = true,
        )
        return Codec.snake.decodeFromString(MessageOut.serializer(), text) to (status == 201)
    }

    /**
     * GET /search/messages (M16b): words and / or structured filters across what I can read (my conversations and,
     * unless I am a guest, the public channels I have not joined, archived ones too; SECURITY.md). `has` repeats; typed before: / after: / on: dates are read in the caller's
     * zone (DATA_MODEL.md 検索), so the offset goes along.
     */
    suspend fun searchMessages(query: SearchRequest, limit: Int = 20, offset: Int = 0): SearchOut {
        val tzOffset = java.util.TimeZone.getDefault().getOffset(System.currentTimeMillis()) / 60_000
        val params = buildList {
            add("q=" + Enc.encode(query.q, "UTF-8"))
            query.channelId?.let { add("channel_id=" + Enc.encode(it, "UTF-8")) }
            query.fromUserId?.let { add("from_user_id=" + Enc.encode(it, "UTF-8")) }
            query.after?.let { add("after=" + Enc.encode(it, "UTF-8")) }
            query.before?.let { add("before=" + Enc.encode(it, "UTF-8")) }
            query.has.forEach { add("has=" + Enc.encode(it, "UTF-8")) }
            if (query.isThread) add("is_thread=true")
            if (query.isTimes) add("is_times=true") // L8 (TIMES_FEED.md §6)
            if (query.excludeArchived) add("exclude_archived=true")
            add("sort=" + Enc.encode(query.sort, "UTF-8"))
            add("tz_offset_minutes=$tzOffset")
            add("limit=$limit")
            add("offset=$offset")
        }.joinToString("&")
        return request("GET", "/api/v1/search/messages?$params")
    }

    /**
     * POST /attachments (multipart): the server sniffs the type and keeps it pending until a send binds it.
     * `file` may stream from disk (it is written again if the upload is retried after a token refresh).
     */
    suspend fun uploadAttachment(file: RequestBody, filename: String): AttachmentOut =
        Codec.snake.decodeFromString(AttachmentOut.serializer(), upload("/api/v1/attachments", filename, file))

    /** M14a: my profile picture (any common image; the server stores a 256px PNG). */
    suspend fun uploadAvatar(file: RequestBody): UserMe =
        Codec.snake.decodeFromString(UserMe.serializer(), upload("/api/v1/users/me/avatar", "avatar", file))

    private suspend fun upload(path: String, filename: String, file: RequestBody, retry401: Boolean = true): String {
        if (accessToken == null && refreshToken != null) ensureAccessToken()
        val part = MultipartBody.Builder().setType(MultipartBody.FORM).addFormDataPart("file", filename, file).build()
        val request = Request.Builder().url(baseUrl.trimEnd('/') + path).post(part).header("Accept", "application/json")
        accessToken?.let { request.header("Authorization", "Bearer $it") }
        val (status, text) = execute(request.build())
        if (status == 401 && retry401) { refresh(); return upload(path, filename, file, retry401 = false) }
        if (status !in 200..299) throw decodeError(status, text)
        return text
    }

    suspend fun deleteAvatar(): UserMe = request("DELETE", "/api/v1/users/me/avatar")

    /**
     * Authenticated GET returning raw bytes (thumbnails and downloads), at most [limit] bytes (2026-11-16: more, or a
     * Content-Length saying more, is [ResponseLimits.TOO_LARGE]).
     */
    suspend fun fetchBytes(path: String, limit: Long = limits.bytes): ByteArray {
        if (accessToken == null && refreshToken != null) ensureAccessToken()
        val request = Request.Builder().url(baseUrl.trimEnd('/') + path)
        accessToken?.let { request.header("Authorization", "Bearer $it") }
        return withContext(Dispatchers.IO) {
            try {
                http.newCall(request.build()).execute().use { response ->
                    if (response.code == 401) null else if (response.code !in 200..299) throw ApiException.Api(response.code, "http_${response.code}", "Download failed") else ResponseLimits.read(response.body, limit)
                }
            } catch (e: IOException) {
                throw ApiException.Network(e)
            }
        } ?: run { refresh(); fetchBytes(path, limit) }
    }

    /**
     * M82: stream a download into `target` (a video for the in-app player: it never sits in memory as a whole). Written
     * to a sibling `.part` first and moved into place only once complete, so a cut-off download is never taken for the file.
     * 2026-11-16: at most [maxBytes] (the attachment's own size): a longer answer, or a Content-Length saying so, is
     * [ResponseLimits.TOO_LARGE] and nothing is kept.
     */
    suspend fun downloadTo(path: String, target: java.io.File, maxBytes: Long) {
        if (accessToken == null && refreshToken != null) ensureAccessToken()
        val request = Request.Builder().url(baseUrl.trimEnd('/') + path)
        accessToken?.let { request.header("Authorization", "Bearer $it") }
        val done = withContext(Dispatchers.IO) {
            val part = java.io.File(target.parentFile, target.name + ".part")
            try {
                http.newCall(request.build()).execute().use { response ->
                    if (response.code == 401) return@use false
                    if (response.code !in 200..299) throw ApiException.Api(response.code, "http_${response.code}", "Download failed")
                    if (response.body.contentLength() > maxBytes) throw ResponseLimits.tooLarge(maxBytes)
                    target.parentFile?.mkdirs()
                    try {
                        part.outputStream().use { out -> copyAtMost(response.body.byteStream(), out, maxBytes) }
                    } catch (e: ApiException) {
                        part.delete()
                        throw e
                    }
                    if (!part.renameTo(target)) { target.delete(); if (!part.renameTo(target)) throw IOException("could not save the download") }
                    true
                }
            } catch (e: IOException) {
                part.delete()
                throw ApiException.Network(e)
            }
        }
        if (!done) { refresh(); downloadTo(path, target, maxBytes) }
    }

    /** [input] into [out]; past [maxBytes] it stops with [ResponseLimits.tooLarge]. */
    private fun copyAtMost(input: java.io.InputStream, out: java.io.OutputStream, maxBytes: Long) {
        val buffer = ByteArray(64 * 1024)
        var total = 0L
        while (true) {
            val read = input.read(buffer)
            if (read < 0) return
            total += read
            if (total > maxBytes) throw ResponseLimits.tooLarge(maxBytes)
            out.write(buffer, 0, read)
        }
    }

    private suspend fun execute(request: Request): Pair<Int, String> = withContext(Dispatchers.IO) {
        try {
            http.newCall(request).execute().use { response -> response.code to ResponseLimits.readString(response.body, limits.json) }
        } catch (e: IOException) {
            throw ApiException.Network(e)
        }
    }

    private fun decodeError(status: Int, text: String): ApiException.Api {
        val envelope = runCatching { Codec.plain.decodeFromString(ErrorEnvelope.serializer(), text) }.getOrNull()
        return ApiException.Api(status, envelope?.error?.code ?: "http_$status", envelope?.error?.message ?: "Request failed", envelope?.error?.details)
    }

    suspend fun messageContext(messageId: String): List<MessageOut> = request("GET", "/api/v1/messages/$messageId/context")
    /** M14c: the bodies earlier edits replaced, oldest first (author only; 403 for others). */
    suspend fun messageRevisions(messageId: String): List<MessageRevisionOut> = request("GET", "/api/v1/messages/$messageId/revisions")

    override suspend fun replies(messageId: String): List<MessageOut> = request("GET", "/api/v1/messages/$messageId/replies")

    // --- link previews (M11g) -------------------------------------------------------------------

    suspend fun linkPreview(url: String): LinkPreviewOut = request("GET", "/api/v1/link-previews?url=" + Enc.encode(url, "UTF-8"))

    // --- message link cards (M185, docs/LINK_PREVIEWS.md §3, §4) ---------------------------------

    /** The linked messages as I may see them (1–20 ids; 429 rate_limited past 120 a minute). */
    override suspend fun messagePreviews(ids: List<String>): MessagePreviewsOut =
        request("POST", "/api/v1/messages/previews", buildJsonObject { put("ids", buildJsonArray { ids.forEach { add(JsonPrimitive(it)) } }) })

    /** Removes (`hidden`) or brings back a link's card under my message, for everyone; the message as it is now. */
    suspend fun setPreviewHidden(messageId: String, url: String, hidden: Boolean): MessageOut =
        request("PUT", "/api/v1/messages/$messageId/previews/hidden", buildJsonObject { put("url", url); put("hidden", hidden) })

    // --- reminders (M12e) -----------------------------------------------------------------------

    suspend fun createReminder(messageId: String, remindAt: String, note: String?): ReminderOut =
        request("POST", "/api/v1/messages/$messageId/reminders", buildJsonObject {
            put("remind_at", remindAt)
            if (note == null) put("note", JsonNull) else put("note", note)
        })
    // M233 (docs/WIKI.md §34.24): page reminders too (a server before M233 ignores the parameter; the server sends page
    // rows only to a client that asks, so an older app never sees one).
    override suspend fun listReminders(): List<ReminderOut> = request("GET", "/api/v1/reminders?include=page")
    /** Cancels a pending reminder or marks a fired one done. */
    suspend fun closeReminder(id: String) { requestRaw("DELETE", "/api/v1/reminders/$id", null, auth = true, retry401 = true) }

    // --- scheduled messages (M12d) --------------------------------------------------------------

    /** The composer's options go with it (Functional review v0.1.84 #1); an older server ignores them. */
    suspend fun scheduleMessage(
        channelId: String, clientMsgId: String, body: String, parentId: String?, attachmentIds: List<String>, sendAt: String,
        options: jp.chikuwachat.android.sync.SendOptions = jp.chikuwachat.android.sync.SendOptions(),
    ): ScheduledOut =
        request("POST", "/api/v1/channels/$channelId/scheduled", buildJsonObject {
            put("client_msg_id", clientMsgId)
            put("body", body)
            if (parentId == null) put("parent_id", JsonNull) else put("parent_id", parentId)
            put("attachment_ids", buildJsonArray { attachmentIds.forEach { add(JsonPrimitive(it)) } })
            put("send_at", sendAt)
            put("also_in_channel", options.alsoInChannel)
            if (options.priority == null) put("priority", JsonNull) else put("priority", options.priority)
            put("ack_requested", options.ackRequested)
        })
    override suspend fun listScheduled(): List<ScheduledOut> = request("GET", "/api/v1/scheduled")
    // --- drafts (M15d) -----------------------------------------------------------------------------

    override suspend fun saveDraft(channelId: String, parentId: String?, body: String): DraftOut =
        request("PUT", "/api/v1/drafts", buildJsonObject {
            put("channel_id", channelId)
            put("parent_id", parentId?.let { JsonPrimitive(it) } ?: JsonNull)
            put("body", body)
        })

    override suspend fun deleteDraft(channelId: String, parentId: String?) {
        val query = "channel_id=" + java.net.URLEncoder.encode(channelId, "UTF-8") +
            (parentId?.let { "&parent_id=" + java.net.URLEncoder.encode(it, "UTF-8") } ?: "")
        requestRaw("DELETE", "/api/v1/drafts?$query", null, auth = true, retry401 = true)
    }

    suspend fun cancelScheduled(id: String) { requestRaw("DELETE", "/api/v1/scheduled/$id", null, auth = true, retry401 = true) }
    suspend fun sendScheduledNow(id: String): MessageOut = request("POST", "/api/v1/scheduled/$id/send-now", buildJsonObject {})

    // --- moderation (M104, MODERATION.md) --------------------------------------------------------

    suspend fun blockUser(userId: String): BlockStateOut = request("PUT", "/api/v1/users/$userId/block")
    suspend fun unblockUser(userId: String): BlockStateOut = request("DELETE", "/api/v1/users/$userId/block")

    /** `reason`: spam / harassment / inappropriate / child_safety / other; `note` optional. */
    suspend fun reportMessage(messageId: String, reason: String, note: String?): ReportAck =
        request("POST", "/api/v1/messages/$messageId/report", buildJsonObject {
            put("reason", reason)
            if (!note.isNullOrEmpty()) put("note", note)
        })

    /** M119 (MODERATION.md §3.1): a report without a message; `body` from Reports.body (with its `client_report_id`). */
    suspend fun submitReport(body: JsonObject): GeneralReportAck = request("POST", "/api/v1/reports", body)

    /** My password, or my username for an account without one (Google sign-in). Every session ends on success. */
    suspend fun deleteAccount(password: String?, confirmUsername: String?) {
        requestRaw("POST", "/api/v1/users/me/delete-account", buildJsonObject {
            if (password != null) put("password", password)
            if (confirmUsername != null) put("confirm_username", confirmUsername)
        }, auth = true, retry401 = true)
    }

    // --- favorites and read-all (M12a) ----------------------------------------------------------

    suspend fun favoriteChannel(channelId: String): FavoriteStateOut = request("PUT", "/api/v1/channels/$channelId/favorite")
    suspend fun unfavoriteChannel(channelId: String): FavoriteStateOut = request("DELETE", "/api/v1/channels/$channelId/favorite")
    /** M118: a DM or group DM at the top of the DM list (201 new, 200 already: it keeps its place); DELETE always 200. */
    suspend fun pinDm(channelId: String): DmPinStateOut = request("PUT", "/api/v1/channels/$channelId/dm-pin")
    suspend fun unpinDm(channelId: String): DmPinStateOut = request("DELETE", "/api/v1/channels/$channelId/dm-pin")
    /** M141 「会話を閉じる」 / opened again (SYNC_PROTOCOL.md §7.9). */
    suspend fun closeDm(channelId: String): DmCloseStateOut = request("PUT", "/api/v1/channels/$channelId/close")
    suspend fun reopenDm(channelId: String): DmCloseStateOut = request("DELETE", "/api/v1/channels/$channelId/close")
    override suspend fun readAll(scope: String?): List<ChannelReadStateOut> =
        request("POST", "/api/v1/channels/read-all", buildJsonObject { scope?.let { put("scope", it) } })

    // --- calls (M117, docs/CALLS.md §4) ---------------------------------------------------------

    /** A new meeting room posted as a message; a retry with the same `clientMsgId` gets the same call back. */
    suspend fun startCall(channelId: String, clientMsgId: String): CallOut =
        request("POST", "/api/v1/channels/$channelId/calls", buildJsonObject { put("client_msg_id", clientMsgId) })

    // --- pins and bookmarks (M11c) --------------------------------------------------------------

    suspend fun listPins(channelId: String): List<MessageOut> = request("GET", "/api/v1/channels/$channelId/pins")
    suspend fun pinMessage(messageId: String): MessageOut = request("PUT", "/api/v1/messages/$messageId/pin")
    suspend fun unpinMessage(messageId: String): MessageOut = request("DELETE", "/api/v1/messages/$messageId/pin")
    /** M11i: attached files in my channels (optionally one channel), newest first. */
    suspend fun listFiles(channelId: String? = null, query: String? = null, cursor: String? = null, limit: Int = 50): FileListOut =
        request(
            "GET",
            "/api/v1/files?limit=$limit" +
                (channelId?.let { "&channel_id=$it" } ?: "") +
                (query?.takeIf { it.isNotBlank() }?.let { "&q=" + Enc.encode(it, "UTF-8") } ?: "") +
                (cursor?.let { "&cursor=" + Enc.encode(it, "UTF-8") } ?: ""),
        )

    /** M11h: messages that mention me or everyone in my channels. */
    suspend fun listMentions(cursor: String? = null, limit: Int = 50): MentionListOut =
        request("GET", "/api/v1/mentions?limit=$limit" + (cursor?.let { "&cursor=" + Enc.encode(it, "UTF-8") } ?: ""))

    // --- activity (M39, MOBILE_UI.md §7.2) -----------------------------------------------------
    // M77 (CANVAS.md §20.5): all three calls and bootstrap name the canvas items (`include=canvas_mention`), so the
    // list and the badge count the same items. A server before M76 ignores the parameter.

    /** GET /activity: `filter` all / mentions / reactions / threads; `cursor` is the previous page's next_cursor. */
    suspend fun listActivity(filter: String = "all", cursor: String? = null, limit: Int = 50): ActivityListOut =
        request("GET", "/api/v1/activity?filter=$filter&limit=$limit&" + ActivityInclude.query("include") + (cursor?.let { "&cursor=" + Enc.encode(it, "UTF-8") } ?: ""))

    override suspend fun activitySummary(): ActivitySummaryOut = request("GET", "/api/v1/activity/summary?" + ActivityInclude.query("include"))

    /** PUT /activity/read: everything up to `readAt` is read (the server only moves it forward, never past now). */
    override suspend fun markActivityRead(readAt: String): ActivitySummaryOut =
        request("PUT", "/api/v1/activity/read?" + ActivityInclude.query("include"), buildJsonObject { put("read_at", readAt) })

    /** PUT /activity/items/read (2026-10-07, MOBILE_UI.md §6.4): I opened these items (1–100 ids); the answer is the new badge. */
    override suspend fun markActivityItemsRead(itemIds: List<String>): ActivitySummaryOut =
        request("PUT", "/api/v1/activity/items/read?" + ActivityInclude.query("include"), buildJsonObject {
            put("item_ids", kotlinx.serialization.json.JsonArray(itemIds.map { kotlinx.serialization.json.JsonPrimitive(it) }))
        })

    /**
     * GET /times/feed (L8, TIMES_FEED.md §3): the timeline rows of my unmuted times, newest first; `cursor` is the
     * previous page's opaque next_cursor (null at the end).
     */
    suspend fun timesFeed(cursor: String? = null, limit: Int = 50): TimesFeedOut =
        request("GET", "/api/v1/times/feed?limit=$limit" + (cursor?.let { "&cursor=" + Enc.encode(it, "UTF-8") } ?: ""))

    suspend fun listBookmarks(cursor: String? = null, limit: Int = 50): BookmarkListOut =
        request("GET", "/api/v1/bookmarks?limit=$limit" + (cursor?.let { "&cursor=" + Enc.encode(it, "UTF-8") } ?: ""))
    suspend fun bookmarkMessage(messageId: String): BookmarkStateOut = request("PUT", "/api/v1/messages/$messageId/bookmark")
    suspend fun unbookmarkMessage(messageId: String): BookmarkStateOut = request("DELETE", "/api/v1/messages/$messageId/bookmark")

    // --- threads (THREADS.md §3) --------------------------------------------------------------

    /** GET /threads: the threads I follow, newest reply first; `cursor` is the previous page's next_cursor. */
    override suspend fun threads(filter: String, cursor: String?, limit: Int): ThreadListOut {
        val params = "filter=$filter&limit=$limit" + (cursor?.let { "&cursor=" + Enc.encode(it, "UTF-8") } ?: "")
        return request("GET", "/api/v1/threads?$params")
    }

    override suspend fun threadState(messageId: String): ThreadState = request("GET", "/api/v1/messages/$messageId/thread")

    override suspend fun markThreadRead(messageId: String, lastReadSeq: Int): ThreadState =
        request("PUT", "/api/v1/messages/$messageId/thread/read", buildJsonObject { put("last_read_seq", lastReadSeq) })

    override suspend fun setThreadFollow(messageId: String, following: Boolean): ThreadState =
        request("PUT", "/api/v1/messages/$messageId/thread/follow", buildJsonObject { put("following", following) })

    /** POST /threads/read-all (THREADS.md §3.2): every followed thread read to its newest reply; no body. */
    override suspend fun readAllThreads(): ThreadsReadAllOut = request("POST", "/api/v1/threads/read-all")

    // --- two-factor authentication (M12i) ----------------------------------------------------

    suspend fun totpStatus(): TotpStatusOut = request("GET", "/api/v1/auth/totp")

    /** Needs my password; the secret and QR come back once. A wrong password is 422 invalid_password. */
    suspend fun totpSetup(password: String): TotpSetupOut = request("POST", "/api/v1/auth/totp/setup", buildJsonObject { put("password", password) })

    /** Confirms the setup with an app code; returns the recovery codes once. */
    suspend fun totpEnable(code: String): TotpEnabledOut = request("POST", "/api/v1/auth/totp/enable", buildJsonObject { put("code", code) })

    suspend fun totpDisable(password: String) {
        requestRaw("POST", "/api/v1/auth/totp/disable", buildJsonObject { put("password", password) }, auth = true, retry401 = true)
    }

    // --- sidebar sections (M14f): every call returns my whole list ------------------------------

    /**
     * M26: with its icon, and the conversations to put in it at once (they leave the section they were in). Those
     * fields go only when set: a server before M26 refuses fields it does not know.
     */
    suspend fun createSidebarSection(name: String, emoji: String? = null, channelIds: List<String> = emptyList()): List<SidebarSectionOut> =
        request("POST", "/api/v1/sidebar/sections", buildJsonObject {
            put("name", name)
            emoji?.let { put("emoji", it) }
            if (channelIds.isNotEmpty()) put("channel_ids", buildJsonArray { channelIds.forEach { add(JsonPrimitive(it)) } })
        })

    suspend fun updateSidebarSection(
        id: String, name: String? = null, position: Int? = null, collapsed: Boolean? = null,
        sort: String? = null, manualOrder: List<String>? = null,
    ): List<SidebarSectionOut> =
        request("PATCH", "/api/v1/sidebar/sections/$id", buildJsonObject {
            name?.let { put("name", it) }
            position?.let { put("position", it) }
            collapsed?.let { put("collapsed", it) }
            sort?.let { put("sort", it) }
            manualOrder?.let { ids -> put("manual_order", buildJsonArray { ids.forEach { add(JsonPrimitive(it)) } }) }
        })

    /** DATA_MODEL.md 「並べ替え」: a default section's sort or hand-made order; all three come back. */
    suspend fun updateSidebarDefault(key: String, sort: String? = null, manualOrder: List<String>? = null): List<jp.chikuwachat.android.api.SidebarDefaultOut> =
        request("PATCH", "/api/v1/sidebar/defaults/$key", buildJsonObject {
            sort?.let { put("sort", it) }
            manualOrder?.let { ids -> put("manual_order", buildJsonArray { ids.forEach { add(JsonPrimitive(it)) } }) }
        })

    /** M26: the name and the icon together; a null `emoji` takes the icon off. */
    suspend fun editSidebarSection(id: String, name: String, emoji: String?): List<SidebarSectionOut> =
        request("PATCH", "/api/v1/sidebar/sections/$id", buildJsonObject { put("name", name); put("emoji", emoji?.let { JsonPrimitive(it) } ?: JsonNull) })

    suspend fun deleteSidebarSection(id: String): List<SidebarSectionOut> = request("DELETE", "/api/v1/sidebar/sections/$id")

    suspend fun placeInSidebarSection(sectionId: String, channelId: String): List<SidebarSectionOut> =
        request("PUT", "/api/v1/sidebar/sections/$sectionId/channels/$channelId", buildJsonObject {})

    suspend fun removeFromSidebarSection(channelId: String): List<SidebarSectionOut> = request("DELETE", "/api/v1/sidebar/channels/$channelId")

    // --- channel links (M15f) ----------------------------------------------------------------

    override suspend fun channelLinks(channelId: String): List<ChannelLinkOut> = request("GET", "/api/v1/channels/$channelId/links")

    suspend fun addChannelLink(channelId: String, title: String, url: String): List<ChannelLinkOut> =
        request("POST", "/api/v1/channels/$channelId/links", buildJsonObject { put("title", title); put("url", url) })

    suspend fun updateChannelLink(channelId: String, linkId: String, title: String? = null, url: String? = null, position: Int? = null): List<ChannelLinkOut> =
        request("PATCH", "/api/v1/channels/$channelId/links/$linkId", buildJsonObject {
            title?.let { put("title", it) }
            url?.let { put("url", it) }
            position?.let { put("position", it) }
        })

    suspend fun deleteChannelLink(channelId: String, linkId: String): List<ChannelLinkOut> = request("DELETE", "/api/v1/channels/$channelId/links/$linkId")

    // --- reservation pools (M99, M112, docs/RESERVATIONS.md §3) ---------------------------------------------

    /** The pools I see, with today's and the coming bookings, the queue, the holders and (operators) the to-do. */
    override suspend fun reservationPools(): List<PoolOut> = request("GET", "/api/v1/reservation-pools")

    // --- 備品 (M172, docs/LENDING.md §5) ---------------------------------------------------------------------

    override suspend fun lendingSettings(): LendingSettingsOut = request("GET", "/api/v1/lending/settings")

    /** M173: the tile's numbers; 409 lending_disabled (off) and 403 guest_restricted are null, a 404 (before M173) is thrown. */
    override suspend fun lendingSummary(): LendingSummaryOut? = try {
        request<LendingSummaryOut>("GET", "/api/v1/lending/summary")
    } catch (e: ApiException.Api) {
        if (e.code == "lending_disabled" || e.code == "guest_restricted") null else throw e
    }

    override suspend fun lendingLoans(scope: String): List<LendingLoanOut> = request("GET", "/api/v1/lending/loans?scope=$scope")

    /** Every item but the retired ones, by name (not paged: 2,000 at most); the app filters them itself. */
    suspend fun lendingItems(): List<LendingItemOut> = request("GET", "/api/v1/lending/items")

    /** One item with its last 5 loans and how many wait for it (404 lending_item_not_found). */
    suspend fun lendingItem(itemId: String): LendingItemOut = request("GET", "/api/v1/lending/items/$itemId")

    suspend fun lendingCategories(): List<LendingCategoryOut> = request("GET", "/api/v1/lending/categories")

    suspend fun lendingLoan(loanId: String): LendingLoanOut = request("GET", "/api/v1/lending/loans/$loanId")

    suspend fun lendingApprovers(): LendingApproversOut = request("GET", "/api/v1/lending/approvers")

    /**
     * 「借りる」 (§5.3, §7.2): 201, or 200 with the same loan for a retry with the same [clientRequestId] — a retry after a
     * network failure sends the same one. 409 lending_item_unavailable (details: status, borrower_id, due_on), 400
     * lending_due_invalid / lending_permission_required / lending_approver_invalid.
     */
    suspend fun borrowLending(itemId: String, clientRequestId: String, dueOn: String, purpose: String, permissionConfirmed: Boolean, approverId: String?): LendingLoanOut =
        request("POST", "/api/v1/lending/items/$itemId/borrow", borrowLendingBody(clientRequestId, dueOn, purpose, permissionConfirmed, approverId))

    /** 「返す」: `condition` ok / issue (a note is required with issue, 422). Already returned: 200 with the loan as it is. */
    suspend fun returnLending(loanId: String, condition: String, note: String?): LendingLoanOut =
        request("POST", "/api/v1/lending/loans/$loanId/return", buildJsonObject {
            put("condition", condition)
            put("note", note?.let { JsonPrimitive(it) } ?: JsonNull)
        })

    /** 「延長」: 400 lending_due_invalid (reason not_later / too_long), 409 lending_extend_limit / lending_permission_denied. */
    suspend fun extendLending(loanId: String, dueOn: String): LendingLoanOut =
        request("POST", "/api/v1/lending/loans/$loanId/extend", buildJsonObject { put("due_on", dueOn) })

    /** The teacher's 「許可していない」 (denied) / 「確認した」 (confirmed); 403 lending_not_approver, 409 lending_loan_closed. */
    suspend fun decideLending(loanId: String, decision: String, note: String?): LendingLoanOut =
        request("POST", "/api/v1/lending/loans/$loanId/permission", buildJsonObject {
            put("decision", decision)
            put("note", note?.let { JsonPrimitive(it) } ?: JsonNull)
        })

    /** 「返却されたら知らせる」 on (PUT) or off (DELETE); both idempotent (204). */
    suspend fun watchLending(itemId: String, on: Boolean) {
        requestRaw(if (on) "PUT" else "DELETE", "/api/v1/lending/items/$itemId/watch", null, auth = true, retry401 = true)
    }

    // --- 在室状況 (M140, docs/PRESENCE.md §3) ------------------------------------------------------------

    override suspend fun attendance(): AttendanceBoardOut = request("GET", "/api/v1/attendance")

    // --- 操作ボタン (M143, docs/ACTIONS.md §7.1) ---------------------------------------------------------

    override suspend fun actions(): ActionListOut = request("GET", "/api/v1/actions")

    /**
     * One press (§4): 409 actions_disabled / action_disabled / action_invoke_id_reused, 404 action_not_found, 403
     * action_not_allowed, 429 rate_limited. Never retried here (a 401 renews the token once, as every call).
     */
    override suspend fun invokeAction(actionId: String, clientInvokeId: String): ActionInvokeOut =
        request("POST", "/api/v1/actions/$actionId/invoke", buildJsonObject { put("client_invoke_id", clientInvokeId) })

    /** M143 §12.3: the state of what the buttons operate; `refresh` skips the server's cache (429 rate_limited). */
    override suspend fun actionStatuses(refresh: Boolean): ActionStatusListOut =
        request("GET", "/api/v1/actions/status" + if (refresh) "?refresh=true" else "")

    /** My state (a workspace state or one of mine) and note (null = none); 422 attendance_state_invalid. */
    suspend fun setMyAttendance(stateId: String, note: String?): AttendanceEntryOut =
        request("PUT", "/api/v1/attendance/me", setMyAttendanceBody(stateId, note))

    /**
     * M240 (docs/PRESENCE.md §12.3): my usual room, one of the workspace states' places or null (422
     * attendance_place_invalid). The server tells my other devices with attendance.config_updated.
     */
    suspend fun setAttendanceHomePlace(place: String?): AttendanceHomePlaceOut =
        request("PUT", "/api/v1/attendance/me/home-place", buildJsonObject { put("place", place?.let { JsonPrimitive(it) } ?: JsonNull) })

    /** One of my own states (403 attendance_personal_not_allowed, 409 attendance_label_taken / attendance_state_limit). */
    suspend fun createMyAttendanceState(label: String, icon: String?, emoji: String?, color: String, kind: String): AttendanceStateOut =
        request("POST", "/api/v1/attendance/my-states", attendanceStateBody(label, icon, emoji, color, kind))

    suspend fun updateMyAttendanceState(id: String, label: String, icon: String?, emoji: String?, color: String, kind: String): AttendanceStateOut =
        request("PATCH", "/api/v1/attendance/my-states/$id", attendanceStateBody(label, icon, emoji, color, kind))

    /** Archives it (204); whoever has it keeps it. */
    suspend fun deleteMyAttendanceState(id: String) { requestRaw("DELETE", "/api/v1/attendance/my-states/$id", null, auth = true, retry401 = true) }

    /** `icon: null` / `emoji: null` remove the icon / emoji on a PATCH. */
    private fun attendanceStateBody(label: String, icon: String?, emoji: String?, color: String, kind: String) = buildJsonObject {
        put("label", label)
        put("icon", icon?.let { JsonPrimitive(it) } ?: JsonNull)
        put("emoji", emoji?.let { JsonPrimitive(it) } ?: JsonNull)
        put("color", color)
        put("kind", kind)
    }

    /** A booking: on the hour, 1 h to the pool's max_hours, up to 14 days ahead (409 reservation_slot_full …). */
    suspend fun bookReservation(poolId: String, startAt: String, hours: Int): PoolOut =
        request("POST", "/api/v1/reservation-pools/$poolId/bookings", buildJsonObject { put("start_at", startAt); put("hours", hours) })

    /** 「延長」: a booking grows by `hours` if they have a seat. */
    suspend fun extendReservation(reservationId: String, hours: Int = 1): PoolOut =
        request("POST", "/api/v1/reservations/$reservationId/extend", buildJsonObject { put("hours", hours) })

    /** 「今すぐ (順番待ち)」: join the walk-in queue (pressing again changes nothing). */
    suspend fun reserve(poolId: String): PoolOut = request("POST", "/api/v1/reservation-pools/$poolId/reserve", buildJsonObject {})

    /** cancel (取り消す) / return (返却する) / assign (割り当てた) / remove (外した). */
    suspend fun reservationAction(reservationId: String, action: String): PoolOut =
        request("POST", "/api/v1/reservations/$reservationId/$action", buildJsonObject {})

    /** 「入れ替えた」 (operators): `removeId` out, `assignId` in. */
    suspend fun swapReservations(poolId: String, removeId: String, assignId: String): PoolOut =
        request("POST", "/api/v1/reservation-pools/$poolId/swap", buildJsonObject { put("remove_id", removeId); put("assign_id", assignId) })

    // --- workflows (M95, WORKFLOWS.md §4; phones only run them) ------------------------------------------

    /** The workflows this channel offers whose target I can read (the menu and `/`), by name; stopped ones too. */
    suspend fun channelWorkflows(channelId: String): List<WorkflowOut> = request("GET", "/api/v1/channels/$channelId/workflows")

    /** One workflow (the 「⚡ name」 label); 404 workflow_not_found when it is gone or its target is not mine to read. */
    suspend fun workflow(id: String): WorkflowOut = request("GET", "/api/v1/workflows/$id")

    /** `body`: WorkflowSession.body (`client_msg_id` and the values). 201 new, 200 the same message for a retry. */
    suspend fun submitWorkflow(id: String, body: JsonObject): MessageOut = request("POST", "/api/v1/workflows/$id/submit", body)

    // --- recurring posts (L6, M59/M60, RECURRING.md §3) ----------------------------------------------

    /** Any reader of the channel; 404 on a server before M59. */
    suspend fun recurringPosts(channelId: String): List<RecurringPostOut> = request("GET", "/api/v1/channels/$channelId/recurring-posts")

    /** `body`: ui/Recurring.createBody (owners and admins who are members; 403 recurring_manage_restricted otherwise). */
    suspend fun createRecurringPost(channelId: String, body: JsonObject): RecurringPostOut = request("POST", "/api/v1/channels/$channelId/recurring-posts", body)

    /** `body`: ui/Recurring.updateBody, or just `enabled` (止める / 再開). */
    suspend fun updateRecurringPost(id: String, body: JsonObject): RecurringPostOut = request("PATCH", "/api/v1/recurring-posts/$id", body)

    /** 204; the posts made so far (and their collections) stay. */
    suspend fun deleteRecurringPost(id: String) { requestRaw("DELETE", "/api/v1/recurring-posts/$id", null, auth = true, retry401 = true) }

    /** 今すぐ投稿 (the next scheduled time stays). */
    suspend fun runRecurringPost(id: String): RecurringRunOut = request("POST", "/api/v1/recurring-posts/$id/run", buildJsonObject {})

    // --- canvases (CANVAS.md §4.5, M46) ---------------------------------------------------------

    /** The conversation's canvases without bodies, most recently updated first (`trashed`: its trash instead). */
    override suspend fun listCanvases(channelId: String, trashed: Boolean): List<CanvasMeta> =
        request("GET", "/api/v1/channels/$channelId/canvases" + if (trashed) "?trashed=true" else "")

    /** M78 (CANVAS.md §21): the canvases of all my conversations, most recently updated first, a page at a time. */
    override suspend fun myCanvases(cursor: String?, limit: Int): CanvasPage =
        request("GET", "/api/v1/canvases?limit=$limit" + (cursor?.let { "&cursor=" + URLEncoder.encode(it, "UTF-8") } ?: ""))

    /** A new canvas (a retry with the same client_save_id returns the first one). The server fills a template in `tz`. */
    override suspend fun createCanvas(channelId: String, clientSaveId: String, templateKey: String?, title: String?, asTab: Boolean, tz: String?): CanvasOut =
        request("POST", "/api/v1/channels/$channelId/canvases", buildJsonObject {
            put("client_save_id", clientSaveId)
            put("as_tab", asTab)
            put("share_to_channel", false) // M42: posting it to the conversation is its own action
            tz?.let { put("tz", it) }
            templateKey?.let { put("template_key", it) }
            title?.let { put("title", it) }
        })

    /** Metadata and body; null when `knownVersion` is still the current one (If-None-Match → 304). */
    override suspend fun getCanvas(canvasId: String, knownVersion: Long?): CanvasOut? {
        val headers = if (knownVersion == null) emptyMap() else mapOf("If-None-Match" to "\"v$knownVersion\"")
        val (text, status) = requestRaw("GET", "/api/v1/canvases/$canvasId", null, auth = true, retry401 = true, headers = headers)
        if (status == 304) return null
        return try {
            Codec.snake.decodeFromString(CanvasOut.serializer(), text)
        } catch (e: Exception) {
            throw ApiException.Api(0, "decode_error", "Unexpected response: ${e.message}")
        }
    }

    /** §4.4: the whole body written on `baseRevId`; 409 canvas_conflict / canvas_base_expired carry the head in `details`. */
    override suspend fun saveCanvas(canvasId: String, baseRevId: String, body: String, clientSaveId: String, onConflict: String): CanvasSaveOut =
        request("PUT", "/api/v1/canvases/$canvasId/content", buildJsonObject {
            put("base_rev_id", baseRevId)
            put("body", body)
            put("client_save_id", clientSaveId)
            put("on_conflict", onConflict)
        })

    /** Title, who edits (`editPolicy` "members" | "owners"), the conversation's tab. */
    override suspend fun updateCanvas(canvasId: String, title: String?, editPolicy: String?, isChannelTab: Boolean?): CanvasOut =
        request("PATCH", "/api/v1/canvases/$canvasId", buildJsonObject {
            title?.let { put("title", it) }
            editPolicy?.let { put("edit_policy", it) }
            isChannelTab?.let { put("is_channel_tab", it) }
        })

    /** To the trash (204). */
    override suspend fun deleteCanvas(canvasId: String) {
        requestRaw("DELETE", "/api/v1/canvases/$canvasId", null, auth = true, retry401 = true)
    }

    override suspend fun restoreCanvas(canvasId: String): CanvasOut = request("POST", "/api/v1/canvases/$canvasId/restore", buildJsonObject {})

    override suspend fun canvasTemplates(): List<CanvasTemplateOut> = request("GET", "/api/v1/canvas-templates")

    /** The history, newest first (no side versions, no bodies). */
    suspend fun canvasRevisions(canvasId: String, cursor: String? = null): CanvasRevisionPage =
        request("GET", "/api/v1/canvases/$canvasId/revisions" + (cursor?.let { "?cursor=" + URLEncoder.encode(it, "UTF-8") } ?: ""))

    suspend fun canvasRevision(canvasId: String, revisionId: String): CanvasRevisionOut = request("GET", "/api/v1/canvases/$canvasId/revisions/$revisionId")

    /**
     * M58 (§4.9): that version's body as a new version. `clientSaveId` is one per restore: a retry after a lost answer
     * returns the same canvas, never a second version.
     */
    suspend fun restoreCanvasRevision(canvasId: String, revisionId: String, clientSaveId: String): CanvasOut =
        request("POST", "/api/v1/canvases/$canvasId/revisions/$revisionId/restore", buildJsonObject { put("client_save_id", clientSaveId) })

    /** M58: a version's name (「提出版」); null takes it off (sent as `"label": null`). */
    suspend fun labelCanvasRevision(canvasId: String, revisionId: String, label: String?): CanvasRevisionMeta =
        request("PATCH", "/api/v1/canvases/$canvasId/revisions/$revisionId", buildJsonObject { put("label", label?.let { JsonPrimitive(it) } ?: JsonNull) })

    /** M58: a version's body erased (§4.7: owners and administrators, in a DM its creator; the server audits it). */
    suspend fun eraseCanvasRevision(canvasId: String, revisionId: String): CanvasRevisionMeta =
        request("DELETE", "/api/v1/canvases/$canvasId/revisions/$revisionId")

    /** M58 (§4.13): the canvas's link posted to its conversation (nothing new while that message exists). */
    suspend fun shareCanvas(canvasId: String): CanvasOut = request("POST", "/api/v1/canvases/$canvasId/share", buildJsonObject {})

    /** M58 (§4.8): canvases of my conversations whose title or body matches. */
    suspend fun searchCanvases(query: CanvasSearchRequest, limit: Int = 20, offset: Int = 0): CanvasSearchOut {
        val tzOffset = java.util.TimeZone.getDefault().getOffset(System.currentTimeMillis()) / 60_000
        val params = buildList {
            add("q=" + Enc.encode(query.q, "UTF-8"))
            query.channelId?.let { add("channel_id=" + Enc.encode(it, "UTF-8")) }
            query.fromUserId?.let { add("from_user_id=" + Enc.encode(it, "UTF-8")) }
            query.after?.let { add("after=" + Enc.encode(it, "UTF-8")) }
            query.before?.let { add("before=" + Enc.encode(it, "UTF-8")) }
            add("sort=" + Enc.encode(query.sort, "UTF-8"))
            add("tz_offset_minutes=$tzOffset")
            add("limit=$limit")
            add("offset=$offset")
        }.joinToString("&")
        return request("GET", "/api/v1/search/canvases?$params")
    }

    // --- 「ドキュメント」 (docs/WIKI.md §14.2, M122) -------------------------------------------------------

    override suspend fun wikiTree(etag: String?): Pair<WikiTreeOut?, String?> {
        val tag = arrayOfNulls<String>(1)
        val headers = if (etag == null) emptyMap() else mapOf("If-None-Match" to etag)
        val (text, status) = requestRaw("GET", "/api/v1/wiki/tree", null, auth = true, retry401 = true, headers = headers, etagOut = tag)
        if (status == 304) return null to etag
        return decodeOrThrow(WikiTreeOut.serializer(), text) to tag[0]
    }

    override suspend fun wikiChanges(since: Long): WikiChangesOut = request("GET", "/api/v1/wiki/changes?since=$since")

    override suspend fun wikiPage(pageId: String, etag: String?): PageOut? {
        val headers = if (etag == null) emptyMap() else mapOf("If-None-Match" to etag)
        val (text, status) = requestRaw("GET", "/api/v1/wiki/pages/$pageId", null, auth = true, retry401 = true, headers = headers)
        if (status == 304) return null
        return decodeOrThrow(PageOut.serializer(), text)
    }

    /** CANVAS.md §4.4 on a page: 409 page_conflict / page_base_expired carry the head (PageContent) in `details`. */
    override suspend fun saveWikiPage(pageId: String, baseRevId: String, body: String, clientSaveId: String, onConflict: String): PageSaveOut =
        request("PUT", "/api/v1/wiki/pages/$pageId/content", buildJsonObject {
            put("base_rev_id", baseRevId)
            put("body", body)
            put("client_save_id", clientSaveId)
            put("on_conflict", onConflict)
        })

    /** A new page (201; a retry with the same key answers the first one, 200). `access` matters for a top-level page only. */
    override suspend fun createWikiPage(
        parentId: String?, title: String?, access: String, tz: String?, clientSaveId: String,
        template: jp.chikuwachat.android.sync.PageTemplateChoice?,
    ): PageOut = request("POST", "/api/v1/wiki/pages", jp.chikuwachat.android.sync.WikiRequests.createPage(parentId, title, access, tz, clientSaveId, template))

    // --- templates and duplicating (docs/WIKI.md §24, M146) ----------------------------------------------

    override suspend fun wikiTemplates(): jp.chikuwachat.android.api.WikiTemplatesOut = request("GET", "/api/v1/wiki/templates")

    override suspend fun applyWikiTemplate(pageId: String, template: jp.chikuwachat.android.sync.PageTemplateChoice, tz: String?, clientSaveId: String): PageOut =
        request("POST", "/api/v1/wiki/pages/$pageId/apply-template", jp.chikuwachat.android.sync.WikiRequests.applyTemplate(template, tz, clientSaveId))

    override suspend fun duplicateWikiPage(pageId: String, topLevel: Boolean, clientSaveId: String): jp.chikuwachat.android.api.PageDuplicateOut =
        request("POST", "/api/v1/wiki/pages/$pageId/duplicate", jp.chikuwachat.android.sync.WikiRequests.duplicate(topLevel, clientSaveId))

    override suspend fun renameWikiPage(pageId: String, title: String): PageOut =
        request("PATCH", "/api/v1/wiki/pages/$pageId", buildJsonObject { put("title", title) })

    override suspend fun resolveWikiPages(ids: List<String>): List<PageRef> =
        request("POST", "/api/v1/wiki/pages/resolve", buildJsonObject { put("ids", buildJsonArray { ids.forEach { add(JsonPrimitive(it)) } }) })

    override suspend fun wikiBacklinks(pageId: String): List<PageItem> = request("GET", "/api/v1/wiki/pages/$pageId/backlinks")

    // --- M157 (docs/WIKI.md §33.2): the lock and my favorites ------------------------------------------

    override suspend fun setWikiPageLocked(pageId: String, locked: Boolean): PageOut =
        request("PATCH", "/api/v1/wiki/pages/$pageId", buildJsonObject { put("locked", locked) })

    override suspend fun wikiFavorites(): jp.chikuwachat.android.api.FavoritesOut = request("GET", "/api/v1/wiki/favorites")

    override suspend fun favoriteWikiPage(pageId: String, beforeId: String?, afterId: String?): jp.chikuwachat.android.api.FavoritesOut =
        request("PUT", "/api/v1/wiki/pages/$pageId/favorite", buildJsonObject {
            if (beforeId != null) put("before_id", beforeId)
            if (afterId != null) put("after_id", afterId)
        })

    override suspend fun unfavoriteWikiPage(pageId: String): jp.chikuwachat.android.api.FavoritesOut =
        request("DELETE", "/api/v1/wiki/pages/$pageId/favorite")

    /** M224 (docs/WIKI.md §34.3-6): the pages I opened lately, newest first (`limit` 1…100). */
    override suspend fun wikiRecent(limit: Int): RecentPagesOut = request("GET", "/api/v1/wiki/recent?limit=${limit.coerceIn(1, 100)}")

    /** M228 (docs/WIKI.md §34.3-9): 「フォロー」 (201 now, 200 already). */
    override suspend fun followWikiPage(pageId: String): jp.chikuwachat.android.api.FollowOut =
        request("PUT", "/api/v1/wiki/pages/$pageId/follow")

    /** M228: 「フォローをやめる」. */
    override suspend fun unfollowWikiPage(pageId: String): jp.chikuwachat.android.api.FollowOut =
        request("DELETE", "/api/v1/wiki/pages/$pageId/follow")

    // --- M225 (docs/WIKI.md §34.3-7): history, trash, move, sharing (read), icon, page info --------------------------

    /** The versions, newest first (no side versions, no bodies); everyone who reads the page. */
    suspend fun wikiRevisions(pageId: String, cursor: String? = null): jp.chikuwachat.android.api.PageRevisionPage =
        request("GET", "/api/v1/wiki/pages/$pageId/revisions" + (cursor?.let { "?cursor=" + URLEncoder.encode(it, "UTF-8") } ?: ""))

    suspend fun wikiRevision(pageId: String, revisionId: String): jp.chikuwachat.android.api.PageRevisionOut =
        request("GET", "/api/v1/wiki/pages/$pageId/revisions/$revisionId")

    /** That version's body as a new version (edit; 409 wiki_page_locked on a locked page). One key per restore. */
    suspend fun restoreWikiRevision(pageId: String, revisionId: String, clientSaveId: String): PageOut =
        request("POST", "/api/v1/wiki/pages/$pageId/revisions/$revisionId/restore", buildJsonObject { put("client_save_id", clientSaveId) })

    /** A version's name; null takes it off (edit). */
    suspend fun labelWikiRevision(pageId: String, revisionId: String, label: String?): jp.chikuwachat.android.api.PageRevisionMeta =
        request("PATCH", "/api/v1/wiki/pages/$pageId/revisions/$revisionId", buildJsonObject { put("label", label?.let { JsonPrimitive(it) } ?: JsonNull) })

    /** A version's body erased (full; audited). */
    suspend fun eraseWikiRevision(pageId: String, revisionId: String): jp.chikuwachat.android.api.PageRevisionMeta =
        request("DELETE", "/api/v1/wiki/pages/$pageId/revisions/$revisionId")

    /** The trash: the roots of what went there together that I may bring back. */
    suspend fun wikiTrash(): List<PageItem> = request("GET", "/api/v1/wiki/trash")

    /** To the trash with everything below it (full; a row: edit). 204. */
    suspend fun trashWikiPage(pageId: String) {
        requestRaw("DELETE", "/api/v1/wiki/pages/$pageId", null, auth = true, retry401 = true)
    }

    suspend fun restoreWikiPage(pageId: String): PageOut = request("POST", "/api/v1/wiki/pages/$pageId/restore", buildJsonObject {})

    /** An administrator deletes a page in the trash for good (audited). 204. */
    suspend fun purgeWikiPage(pageId: String) {
        requestRaw("DELETE", "/api/v1/admin/wiki/pages/$pageId", null, auth = true, retry401 = true)
    }

    /** POST …/move ([jp.chikuwachat.android.sync.WikiManage.moveBody]): with `dry_run` only says whose access would change. */
    suspend fun moveWikiPage(pageId: String, body: JsonObject): jp.chikuwachat.android.api.WikiMoveOut =
        request("POST", "/api/v1/wiki/pages/$pageId/move", body)

    /** Who has access (anyone who reads the page sees it; changing it stays on a computer). */
    suspend fun wikiAccess(pageId: String): jp.chikuwachat.android.api.WikiAccessOut = request("GET", "/api/v1/wiki/pages/$pageId/access")

    /** The page's icon: an emoji or `:custom:`, null takes it off (edit; 409 wiki_page_locked). */
    suspend fun setWikiPageIcon(pageId: String, icon: String?): PageOut =
        request("PATCH", "/api/v1/wiki/pages/$pageId", buildJsonObject { put("icon", icon?.let { JsonPrimitive(it) } ?: JsonNull) })

    /** M224: 「ページの情報」's counts and dates. */
    suspend fun wikiPageInfo(pageId: String): jp.chikuwachat.android.api.PageInfoOut = request("GET", "/api/v1/wiki/pages/$pageId/info")

    /** M224: 「ページの記録」, the newest first, 50 at a time. */
    suspend fun wikiPageActivity(pageId: String, cursor: String? = null): jp.chikuwachat.android.api.PageActivityPage =
        request("GET", "/api/v1/wiki/pages/$pageId/activity" + (cursor?.let { "?cursor=" + URLEncoder.encode(it, "UTF-8") } ?: ""))

    /** M225: the database as the server has it, untyped (a view saved from the phone keeps every key it does not know). */
    suspend fun wikiDatabaseRaw(databaseId: String): JsonObject = request("GET", "/api/v1/wiki/databases/$databaseId")

    /** M225: 「ビューを保存」 (edit; 409 wiki_page_locked on a locked database). */
    suspend fun putDatabaseView(databaseId: String, viewId: String, view: JsonObject): DatabaseOut =
        request("PUT", "/api/v1/wiki/databases/$databaseId/views/$viewId", view)

    // --- M227 (docs/WIKI.md §34.11): page comments (the M226 API; anyone who reads the page) ----------------------------

    override suspend fun wikiComments(pageId: String): jp.chikuwachat.android.api.CommentsOut =
        request("GET", "/api/v1/wiki/pages/$pageId/comments")

    override suspend fun createWikiComment(
        pageId: String, threadId: String?, body: String, anchor: jp.chikuwachat.android.api.CommentAnchorIn?, clientId: String,
    ): jp.chikuwachat.android.api.CommentThreadOut =
        request("POST", "/api/v1/wiki/pages/$pageId/comments", jp.chikuwachat.android.sync.WikiComments.createBody(threadId, body, anchor, clientId))

    override suspend fun editWikiComment(commentId: String, body: String): jp.chikuwachat.android.api.CommentThreadOut =
        request("PATCH", "/api/v1/wiki/comments/$commentId", buildJsonObject { put("body", body) })

    override suspend fun deleteWikiComment(commentId: String) {
        requestRaw("DELETE", "/api/v1/wiki/comments/$commentId", null, auth = true, retry401 = true)
    }

    override suspend fun resolveWikiThread(threadId: String, resolved: Boolean): jp.chikuwachat.android.api.CommentThreadOut =
        request("POST", "/api/v1/wiki/comments/$threadId/" + (if (resolved) "resolve" else "reopen"), buildJsonObject {})

    override suspend fun readWikiComments(pageId: String, readAt: String): jp.chikuwachat.android.api.CommentsReadOut =
        request("PUT", "/api/v1/wiki/pages/$pageId/comments/read", buildJsonObject { put("read_at", readAt) })

    override suspend fun searchPages(q: String, limit: Int, offset: Int): PageSearchOut {
        val tzOffset = java.util.TimeZone.getDefault().getOffset(System.currentTimeMillis()) / 60_000
        return request("GET", "/api/v1/search/pages?q=" + Enc.encode(q, "UTF-8") + "&tz_offset_minutes=$tzOffset&limit=$limit&offset=$offset")
    }

    // --- databases (docs/WIKI.md §18.2, M124) ---------------------------------------------------------

    override suspend fun wikiDatabase(databaseId: String, view: String?): DatabaseOut =
        request("GET", "/api/v1/wiki/databases/$databaseId" + (view?.let { "?view=" + Enc.encode(it, "UTF-8") } ?: ""))

    override suspend fun queryRows(
        databaseId: String, viewId: String?, range: jp.chikuwachat.android.sync.DbRange?, cursor: String?, limit: Int,
        options: jp.chikuwachat.android.sync.DbQueryOptions,
    ): DbRowQueryOut = request("POST", "/api/v1/wiki/databases/$databaseId/query", jp.chikuwachat.android.sync.WikiDbViews.queryBody(viewId, range, cursor, limit, options))

    /** A new row (201; a retry with the same key answers the first one, 200). */
    override suspend fun createRow(
        databaseId: String, title: String, props: JsonObject, clientSaveId: String,
        template: jp.chikuwachat.android.sync.RowTemplateChoice, tz: String?,
    ): DbRowWithRefs = request("POST", "/api/v1/wiki/databases/$databaseId/rows", jp.chikuwachat.android.sync.WikiRequests.createRow(title, props, clientSaveId, template, tz))

    override suspend fun wikiRow(rowId: String): DbRowDetail = request("GET", "/api/v1/wiki/rows/$rowId")

    /** Cells replaced (the last write wins per cell); the same `client_op_id` again changes nothing. */
    override suspend fun setRowProps(rowId: String, set: JsonObject, clientOpId: String): DbRowWithRefs =
        request("PATCH", "/api/v1/wiki/rows/$rowId/props", buildJsonObject {
            put("set", set)
            put("client_op_id", clientOpId)
        })

    /** M148: a board card to another group (edit); the same `client_op_id` again changes no cell. */
    override suspend fun moveRow(rowId: String, set: JsonObject, clientOpId: String): DbRowWithRefs =
        request("POST", "/api/v1/wiki/rows/$rowId/move", jp.chikuwachat.android.sync.WikiDbViews.moveBody(set, clientOpId))

    override suspend fun relationCandidates(databaseId: String, propId: String, q: String): List<DbRowRef> =
        request("GET", "/api/v1/wiki/databases/$databaseId/properties/$propId/candidates?q=" + Enc.encode(q, "UTF-8") + "&limit=30")

    private fun <T> decodeOrThrow(serializer: kotlinx.serialization.KSerializer<T>, text: String): T = try {
        Codec.snake.decodeFromString(serializer, text)
    } catch (e: Exception) {
        throw ApiException.Api(0, "decode_error", "Unexpected response: ${e.message}")
    }

    /** An attachment's metadata (a canvas image knows only its id). */
    suspend fun attachment(attachmentId: String): AttachmentOut = request("GET", "/api/v1/attachments/$attachmentId")

    // --- the calendar (CALENDAR.md §4, M52) -----------------------------------------------------

    override suspend fun calendarEvents(from: String, to: String, channelId: String?): List<CalendarEventOut> =
        request("GET", "/api/v1/calendar/events?from=" + Enc.encode(from, "UTF-8") + "&to=" + Enc.encode(to, "UTF-8") + (channelId?.let { "&channel_id=$it" } ?: ""))

    override suspend fun calendarUpcoming(channelId: String?, days: Int, tz: String): List<CalendarEventOut> =
        request("GET", "/api/v1/calendar/upcoming?days=$days&tz=" + Enc.encode(tz, "UTF-8") + (channelId?.let { "&channel_id=$it" } ?: ""))

    override suspend fun calendarEvent(eventId: String): CalendarEventOut = request("GET", "/api/v1/calendar/events/$eventId")

    override suspend fun createCalendarEvent(body: CalendarEventCreate): CalendarEventOut =
        request("POST", "/api/v1/calendar/events", Codec.snake.encodeToJsonElement(CalendarEventCreate.serializer(), body))

    override suspend fun updateCalendarEvent(eventId: String, patch: CalendarEventUpdate): CalendarEventOut =
        request("PATCH", "/api/v1/calendar/events/$eventId", patch.toJson())

    override suspend fun deleteCalendarEvent(eventId: String) {
        requestRaw("DELETE", "/api/v1/calendar/events/$eventId", null, auth = true, retry401 = true)
    }

    override suspend fun setCalendarAlarm(eventId: String, minutesBefore: Int, tz: String): CalendarEventOut =
        request("PUT", "/api/v1/calendar/events/$eventId/alarm", buildJsonObject { put("minutes_before", minutesBefore); put("tz", tz) })

    override suspend fun clearCalendarAlarm(eventId: String) {
        requestRaw("DELETE", "/api/v1/calendar/events/$eventId/alarm", null, auth = true, retry401 = true)
    }

    // --- recurring events and iCal feeds (CALENDAR.md §10, M69) -----------------------------------

    override suspend fun updateCalendarOccurrence(seriesId: String, occurrenceStart: String, body: JsonObject): CalendarEventOut =
        request("PATCH", CalendarRecurrence.occurrencePath(seriesId, occurrenceStart), body)

    override suspend fun deleteCalendarOccurrence(seriesId: String, occurrenceStart: String, scope: OccurrenceScope) {
        requestRaw("DELETE", CalendarRecurrence.occurrencePath(seriesId, occurrenceStart, scope), null, auth = true, retry401 = true)
    }

    override suspend fun calendarFeeds(): List<CalendarFeedOut> = request("GET", "/api/v1/calendar/ical-feeds")

    override suspend fun createCalendarFeed(scope: String): CalendarFeedCreated =
        request("POST", "/api/v1/calendar/ical-feeds", buildJsonObject { put("scope", scope) })

    override suspend fun deleteCalendarFeed(feedId: String) {
        requestRaw("DELETE", "/api/v1/calendar/ical-feeds/$feedId", null, auth = true, retry401 = true)
    }

    // --- tasks (TASKS.md §3, M56) ---------------------------------------------------------------

    override suspend fun listTasks(channelId: String, includeDone: String): List<TaskOut> =
        request("GET", "/api/v1/tasks?channel_id=$channelId&include_done=" + Enc.encode(includeDone, "UTF-8"))

    override suspend fun myTasks(): List<TaskOut> = request("GET", "/api/v1/tasks/mine")

    override suspend fun requestedTasks(): List<TaskOut> = request("GET", "/api/v1/tasks/requested")

    override suspend fun dueTasks(from: String, to: String): List<TaskOut> =
        request("GET", "/api/v1/tasks/due?from=" + Enc.encode(from, "UTF-8") + "&to=" + Enc.encode(to, "UTF-8"))

    override suspend fun getTask(taskId: String): TaskOut = request("GET", "/api/v1/tasks/$taskId")

    override suspend fun createTask(body: TaskCreate): TaskOut =
        request("POST", "/api/v1/tasks", Codec.snake.encodeToJsonElement(TaskCreate.serializer(), body))

    override suspend fun updateTask(taskId: String, patch: TaskUpdate): TaskOut = request("PATCH", "/api/v1/tasks/$taskId", patch.toJson())

    override suspend fun moveTask(taskId: String, status: String, neighbors: TaskNeighbors): TaskOut =
        request("POST", "/api/v1/tasks/$taskId/move", taskMoveJson(status, neighbors))

    override suspend fun deleteTask(taskId: String) {
        requestRaw("DELETE", "/api/v1/tasks/$taskId", null, auth = true, retry401 = true)
    }

    // --- M84: columns and checklist items (TASKS.md §11.3) ---

    override suspend fun moveTaskToColumn(taskId: String, columnId: String, neighbors: TaskNeighbors): TaskOut =
        request("POST", "/api/v1/tasks/$taskId/move", taskColumnMoveJson(columnId, neighbors))

    override suspend fun updateSubtask(taskId: String, subtaskId: String, done: Boolean): TaskOut =
        request("PATCH", "/api/v1/tasks/$taskId/subtasks/$subtaskId", buildJsonObject { put("done", JsonPrimitive(done)) })

    /** A server before M81 answers 404 / 422 (the route read as /tasks/{task_id}): the hub reads that as no columns. */
    override suspend fun listTaskColumns(channelId: String): List<TaskColumnOut> =
        request("GET", "/api/v1/tasks/columns?channel_id=" + Enc.encode(channelId, "UTF-8"))

    override suspend fun createTaskColumn(channelId: String, name: String, status: String, afterId: String?): TaskColumnOut =
        request("POST", "/api/v1/tasks/columns", taskColumnCreateJson(channelId, name, status, afterId))

    override suspend fun updateTaskColumn(columnId: String, name: String?, move: Boolean, afterId: String?): TaskColumnOut =
        request("PATCH", "/api/v1/tasks/columns/$columnId", taskColumnUpdateJson(name, move, afterId))

    override suspend fun deleteTaskColumn(columnId: String) {
        requestRaw("DELETE", "/api/v1/tasks/columns/$columnId", null, auth = true, retry401 = true)
    }

    /** M86: a server before M85 answers 422 (the route read as /tasks/{task_id}) or 404: the hub reads that as unsupported. */
    override suspend fun deadlineTasks(): List<TaskOut> = request("GET", "/api/v1/tasks/deadlines")

    // --- AI (docs/AI.md §5, M66) -----------------------------------------------------------------

    override suspend fun aiStatus(): AiStatusOut = request("GET", "/api/v1/ai/status")

    override suspend fun createSummary(body: AiSummaryIn): AiRunOut =
        request("POST", "/api/v1/ai/summaries", Codec.snake.encodeToJsonElement(AiSummaryIn.serializer(), body))

    override suspend fun aiRun(runId: String): AiRunOut = request("GET", "/api/v1/ai/runs/$runId")

    override suspend fun summaryTarget(channelId: String): AiSummaryTargetOut =
        request("GET", "/api/v1/ai/summaries/target?channel_id=$channelId")

    // M70 「AI に聞く」 (docs/AI.md §13.5)
    override suspend fun createAsk(body: AiAskIn): AiRunOut =
        request("POST", "/api/v1/ai/ask", Codec.snake.encodeToJsonElement(AiAskIn.serializer(), body))

    override suspend fun askTarget(q: String, channelId: String?): AiAskTargetOut =
        request("GET", "/api/v1/ai/ask/target?q=" + Enc.encode(q, "UTF-8").replace("+", "%20") + (channelId?.let { "&channel_id=" + Enc.encode(it, "UTF-8") } ?: ""))

    override suspend fun aiRuns(kind: String): List<AiRunOut> = request("GET", "/api/v1/ai/runs?kind=" + Enc.encode(kind, "UTF-8"))

    // M241 (docs/AI.md §15.14): a channel's scheduled tasks for its members (making and editing them is the desktop's)

    override suspend fun channelAiTasks(channelId: String): List<AiTaskOut> = request("GET", "/api/v1/channels/$channelId/ai-tasks")

    override suspend fun setAiTaskEnabled(taskId: String, enabled: Boolean): AiTaskOut =
        request("PATCH", "/api/v1/ai-tasks/$taskId", buildJsonObject { put("enabled", enabled) })

    override suspend fun deleteAiTask(taskId: String) {
        requestRaw("DELETE", "/api/v1/ai-tasks/$taskId", null, auth = true, retry401 = true)
    }

    override suspend fun previewAiTask(taskId: String): AiTaskRunOut = request("POST", "/api/v1/ai-tasks/$taskId/preview", buildJsonObject {})

    override suspend fun aiTaskRun(runId: String): AiTaskRunOut = request("GET", "/api/v1/ai-task-runs/$runId")

    // --- acknowledgements (M15e) ----------------------------------------------------------------

    suspend fun acknowledge(messageId: String, present: Boolean): MessageOut =
        if (present) request("PUT", "/api/v1/messages/$messageId/ack", buildJsonObject {})
        else request("DELETE", "/api/v1/messages/$messageId/ack")

    /** L4 (M31): who has not acknowledged yet (any member may look). */
    suspend fun ackPending(messageId: String): AckPendingOut = request("GET", "/api/v1/messages/$messageId/ack/pending")

    /** L4 (M31): the author or an admin reminds them (once an hour per message). */
    suspend fun remindAck(messageId: String): AckRemindOut = request("POST", "/api/v1/messages/$messageId/ack/remind", buildJsonObject {})

    // --- polls (M14b) ------------------------------------------------------------------------

    suspend fun vote(messageId: String, option: Int, present: Boolean): MessageOut =
        if (present) request("PUT", "/api/v1/messages/$messageId/poll/votes/$option", buildJsonObject {})
        else request("DELETE", "/api/v1/messages/$messageId/poll/votes/$option")

    suspend fun closePoll(messageId: String): MessageOut = request("POST", "/api/v1/messages/$messageId/poll/close", buildJsonObject {})

    /**
     * A message that carries a poll; posted directly (not through the offline queue). `anonymous` (M27) is sent only when
     * set: a server before M27 refuses unknown poll fields (422), and a named poll must still go through there.
     */
    suspend fun postPoll(channelId: String, parentId: String?, question: String, options: List<String>, multiple: Boolean, anonymous: Boolean = false): MessageOut =
        request("POST", "/api/v1/channels/$channelId/messages", buildJsonObject {
            put("client_msg_id", java.util.UUID.randomUUID().toString())
            put("body", "")
            put("parent_id", parentId?.let { JsonPrimitive(it) } ?: JsonNull)
            put("poll", buildJsonObject {
                put("question", question)
                put("options", buildJsonArray { options.forEach { add(JsonPrimitive(it)) } })
                put("multiple", multiple)
                if (anonymous) put("anonymous", true)
            })
        })

    // --- scheduling polls (M53, SCHEDULING.md §3) ----------------------------------------------

    /**
     * A scheduling poll (日程調整): the candidates as UTC instants or dates, and the zone the server writes their labels in
     * (the device's). The server makes the options and always takes several answers; `anonymous` goes only when set.
     */
    suspend fun postSchedulePoll(channelId: String, parentId: String?, question: String, slots: List<ScheduleSlotIn>, tz: String, anonymous: Boolean = false): MessageOut =
        request("POST", "/api/v1/channels/$channelId/messages", buildJsonObject {
            put("client_msg_id", java.util.UUID.randomUUID().toString())
            put("body", "")
            put("parent_id", parentId?.let { JsonPrimitive(it) } ?: JsonNull)
            put("poll", buildJsonObject {
                put("kind", "schedule")
                put("question", question)
                put("slots", buildJsonArray { slots.forEach { add(Codec.snake.encodeToJsonElement(ScheduleSlotIn.serializer(), it)) } })
                put("tz", tz)
                if (anonymous) put("anonymous", true)
            })
        })

    /**
     * PUT /messages/{id}/poll/answers: my ○ △ × for every candidate at once (those left out become unanswered).
     * `comment`: [CommentChange.Keep] leaves it out (mine stays), [CommentChange.Set] sends it (blank or null removes it).
     */
    suspend fun answerPoll(messageId: String, answers: List<PollAnswerIn>, comment: CommentChange = CommentChange.Keep): MessageOut =
        request("PUT", "/api/v1/messages/$messageId/poll/answers", buildJsonObject {
            put("answers", buildJsonArray { answers.forEach { add(buildJsonObject { put("index", it.index); put("answer", it.answer) }) } })
            if (comment is CommentChange.Set) put("comment", comment.text?.let { JsonPrimitive(it) } ?: JsonNull)
        })

    /** POST /messages/{id}/poll/decide: the author, the channel's owners and administrators; `createEvent` false makes none. */
    suspend fun decidePoll(messageId: String, index: Int, createEvent: Boolean = true): MessageOut =
        request("POST", "/api/v1/messages/$messageId/poll/decide", buildJsonObject { put("index", index); put("create_event", createEvent) })

    /** DELETE /messages/{id}/poll/decide: answering reopens (the event stays). */
    suspend fun undecidePoll(messageId: String): MessageOut = request("DELETE", "/api/v1/messages/$messageId/poll/decide")

    // --- the drive (M166, docs/DRIVE.md §5, §26: read only on the phone) ------------------------------------

    override suspend fun driveLocations(): DriveLocationListOut = request("GET", "/api/v1/drive/locations")

    /** POST /drive/locations/resolve: マイドライブ (`channelId` null) or a channel's drive, made when missing (idempotent). */
    override suspend fun resolveDriveLocation(channelId: String?): DriveLocationOut =
        request("POST", "/api/v1/drive/locations/resolve", buildJsonObject {
            if (channelId == null) put("kind", "me") else { put("kind", "channel"); put("channel_id", channelId) }
        })

    override suspend fun driveChildren(folderId: String, sort: String, order: String, cursor: String?, limit: Int): DriveChildrenOut {
        val query = "sort=$sort&order=$order&limit=$limit" + (cursor?.let { "&cursor=" + Enc.encode(it, "UTF-8") } ?: "")
        return request("GET", "/api/v1/drive/folders/$folderId/children?$query")
    }

    override suspend fun driveItem(itemId: String): DriveItemDetailOut = request("GET", "/api/v1/drive/items/$itemId")

    override suspend fun searchDrive(q: String, locationId: String?, cursor: String?, limit: Int, origin: String): DriveSearchOut {
        val query = "q=" + Enc.encode(q, "UTF-8") + "&limit=$limit" + (locationId?.let { "&location_id=$it" } ?: "") +
            (cursor?.let { "&cursor=" + Enc.encode(it, "UTF-8") } ?: "") +
            // CF1 (docs/CHANNEL_FILES.md §12.6): 「投稿のファイルを含む」 off is `uploads`; the default `all` is not sent (older servers).
            (if (origin != "all") "&origin=$origin" else "") +
            "&content=true" // §29: names and the text inside PDF, Office and text files
        return request("GET", "/api/v1/search/drive?$query")
    }

    /** §21.2: a URL for the file without the bearer token (Range; the video player and the streamed downloads). */
    override suspend fun driveDownloadTicket(itemId: String): DriveDownloadTicketOut =
        request("POST", "/api/v1/drive/items/$itemId/download-ticket", buildJsonObject {})

    /** §22: a folder's ZIP, streamed once from the returned URL. */
    override suspend fun driveZip(itemIds: List<String>): DriveZipOut =
        request("POST", "/api/v1/drive/zip", buildJsonObject { put("item_ids", buildJsonArray { itemIds.forEach { add(JsonPrimitive(it)) } }) })

    // --- photo albums (AL1 / AL4, docs/ALBUMS.md §5, §18.4) -------------------------------------------------

    override suspend fun albums(locationId: String?, cursor: String?, limit: Int): AlbumListOut {
        val query = "limit=$limit" + (locationId?.let { "&location_id=$it" } ?: "") + (cursor?.let { "&cursor=" + Enc.encode(it, "UTF-8") } ?: "")
        return request("GET", "/api/v1/drive/albums?$query")
    }

    override suspend fun album(folderId: String, sort: String?, order: String?, cursor: String?, limit: Int): AlbumDetailOut {
        val query = "limit=$limit" + (sort?.let { "&sort=$it" } ?: "") + (order?.let { "&order=$it" } ?: "") +
            (cursor?.let { "&cursor=" + Enc.encode(it, "UTF-8") } ?: "")
        return request("GET", "/api/v1/drive/albums/$folderId?$query")
    }

    override suspend fun createAlbum(parentId: String?, locationId: String?, name: String, description: String?, clientOpId: String): AlbumCreatedOut =
        request("POST", "/api/v1/drive/albums", buildJsonObject {
            if (parentId != null) put("parent_id", parentId) else put("location_id", locationId)
            put("name", name)
            if (!description.isNullOrBlank()) put("description", description)
            put("client_op_id", clientOpId)
        })

    override suspend fun putAlbum(folderId: String, fields: Map<String, String?>): AlbumOut =
        request("PUT", "/api/v1/drive/folders/$folderId/album", buildJsonObject {
            fields.forEach { (key, value) -> put(key, value?.let { JsonPrimitive(it) } ?: JsonNull) }
        })

    override suspend fun deleteAlbum(folderId: String) {
        requestRaw("DELETE", "/api/v1/drive/folders/$folderId/album", null, auth = true, retry401 = true)
    }

    override suspend fun addToAlbum(folderId: String, attachmentIds: List<String>, itemIds: List<String>, mode: String, clientOpId: String): AlbumAddOut =
        request("POST", "/api/v1/drive/albums/$folderId/add", buildJsonObject {
            if (attachmentIds.isNotEmpty()) put("attachment_ids", buildJsonArray { attachmentIds.forEach { add(JsonPrimitive(it)) } })
            if (itemIds.isNotEmpty()) put("item_ids", buildJsonArray { itemIds.forEach { add(JsonPrimitive(it)) } })
            put("mode", mode)
            put("client_op_id", clientOpId)
        })

    // --- drive uploads, folders and previews from the phone (2026-10-24, DRIVE.md §6, §27.3) -------------------

    override suspend fun createDriveUpload(clientUploadId: String, parentId: String, name: String, sizeBytes: Long, contentModifiedMs: Long?, onConflict: String): DriveUploadOut =
        request("POST", "/api/v1/drive/uploads", buildJsonObject {
            put("client_upload_id", clientUploadId)
            put("parent_id", parentId)
            put("name", name)
            put("size_bytes", sizeBytes)
            if (contentModifiedMs != null) put("content_modified_ms", contentModifiedMs)
            put("on_conflict", onConflict)
        })

    override suspend fun driveUpload(uploadId: String): DriveUploadOut = request("GET", "/api/v1/drive/uploads/$uploadId")

    override suspend fun patchDriveUpload(uploadId: String, onConflict: String): DriveUploadOut =
        request("PATCH", "/api/v1/drive/uploads/$uploadId", buildJsonObject { put("on_conflict", onConflict) })

    override suspend fun putDrivePart(
        uploadId: String, number: Int, bytes: jp.chikuwachat.android.sync.UploadBytes, start: Long, end: Long, sha256Hex: String, sent: (Long) -> Unit,
    ): DriveUploadPartOut {
        val body = object : RequestBody() {
            override fun contentType() = "application/octet-stream".toMediaType()
            override fun contentLength(): Long = end - start
            override fun writeTo(sink: okio.BufferedSink) {
                bytes.open(start, end).use { input ->
                    val buffer = ByteArray(64 * 1024)
                    var total = 0L
                    while (true) {
                        val read = input.read(buffer)
                        if (read < 0) break
                        sink.write(buffer, 0, read)
                        total += read
                        sent(total)
                    }
                }
            }
        }
        val (text, _) = requestRaw("PUT", "/api/v1/drive/uploads/$uploadId/parts/$number", null, auth = true, retry401 = true,
            headers = mapOf("X-Content-SHA256" to sha256Hex), rawBody = body)
        return Codec.snake.decodeFromString(DriveUploadPartOut.serializer(), text)
    }

    override suspend fun completeDriveUpload(uploadId: String): DriveUploadCompleteOut =
        request("POST", "/api/v1/drive/uploads/$uploadId/complete", buildJsonObject {})

    override suspend fun abortDriveUpload(uploadId: String) {
        requestRaw("DELETE", "/api/v1/drive/uploads/$uploadId", null, auth = true, retry401 = true)
    }

    override suspend fun createDriveFolder(parentId: String, name: String, clientOpId: String): DriveItemOut =
        request("POST", "/api/v1/drive/folders", buildJsonObject {
            put("parent_id", parentId)
            put("name", name)
            put("client_op_id", clientOpId)
        })

    /** CF5 (docs/CHANNEL_FILES.md §26): POST /drive/channel-posts — the channel's 「投稿のファイル › 2026-10」, made when missing. */
    override suspend fun driveChannelPosts(channelId: String): DriveChannelPostsOut =
        request("POST", "/api/v1/drive/channel-posts", buildJsonObject { put("channel_id", channelId) })

    /** CF5: POST /drive/folders {parent_id, path} — the folder there of that name, or a new one (mkdir -p). */
    override suspend fun ensureDriveFolderPath(parentId: String, path: String, clientOpId: String): DriveItemOut =
        request("POST", "/api/v1/drive/folders", buildJsonObject {
            put("parent_id", parentId)
            put("path", path)
            put("client_op_id", clientOpId)
        })

    override suspend fun requestDrivePreview(itemId: String): DrivePreviewOut =
        request("POST", "/api/v1/drive/items/$itemId/preview", buildJsonObject {})

    /**
     * M166 (DRIVE.md §26): a GET whose body is handed to [read] as a stream (never whole in memory: the 300 MB file)
     * with its Content-Length (−1 unknown). `path` is relative to the server (a ticket's URL needs no token: `auth`
     * false). A failure is the structured error; cancelling the coroutine cancels the call, so [read] stops with an
     * IOException, passed on as the cancellation.
     */
    suspend fun <T> streamGet(path: String, auth: Boolean, read: (body: java.io.InputStream, length: Long) -> T): T {
        if (auth && accessToken == null && refreshToken != null) ensureAccessToken()
        val builder = Request.Builder().url(baseUrl.trimEnd('/') + path)
        if (auth) accessToken?.let { builder.header("Authorization", "Bearer $it") }
        val outcome: Pair<T?, ApiException.Api?> = withContext(Dispatchers.IO) {
            val call = http.newCall(builder.build())
            val job = coroutineContext[kotlinx.coroutines.Job]
            val watch = job?.invokeOnCompletion { if (job.isCancelled) call.cancel() }
            try {
                call.execute().use { response ->
                    if (response.code !in 200..299) null to decodeError(response.code, ResponseLimits.readString(response.body, limits.json))
                    else read(response.body.byteStream(), response.body.contentLength()) to null
                }
            } catch (e: IOException) {
                if (job?.isCancelled == true) throw CancellationException("download cancelled")
                throw ApiException.Network(e)
            } finally {
                watch?.dispose()
            }
        }
        val error = outcome.second
        if (error != null) {
            if (auth && error.status == 401 && error.code == "token_expired") { refresh(); return streamGet(path, auth, read) }
            throw error
        }
        @Suppress("UNCHECKED_CAST")
        return outcome.first as T
    }

    // --- workspaces (M16c) -------------------------------------------------------------------

    /** GET /server, no sign-in: which workspace this URL is (WORKSPACES.md §3.1). */
    suspend fun serverInfo(): ServerInfoOut = request("GET", "/api/v1/server", auth = false)

    /** GET /server/icon (M93, no sign-in, WORKSPACES.md §3.4): the workspace icon's PNG of `version` (no Authorization header). */
    suspend fun serverIcon(version: String): ByteArray {
        val request = Request.Builder().url(baseUrl.trimEnd('/') + serverIconPath(version)).build()
        return withContext(Dispatchers.IO) {
            try {
                http.newCall(request).execute().use { response ->
                    if (response.code !in 200..299) throw ApiException.Api(response.code, "http_${response.code}", "Download failed")
                    ResponseLimits.read(response.body, limits.small) // 2026-11-16: an icon is small
                }
            } catch (e: IOException) {
                throw ApiException.Network(e)
            }
        }
    }

    /** GET /sync/summary: the switcher's marks for a workspace that is not open (WORKSPACES.md §3.2). */
    suspend fun syncSummary(): UnreadSummaryOut = request("GET", "/api/v1/sync/summary")

    // --- invite links (M12h) ------------------------------------------------------------------

    /** No login: what the link offers. 404 = unknown, 410 = expired / used up / revoked. */
    suspend fun invitePreview(token: String): InvitePreviewOut = request("GET", "/api/v1/invites/$token", auth = false)

    /** Creates the account and logs it in (the response is the same as a login). */
    suspend fun acceptInvite(token: String, username: String, displayName: String, password: String, platform: String, deviceName: String?, appVersion: String?): TokenResponse =
        acceptInvite(token, username, displayName, InviteSecret.Password(password), platform, deviceName, appVersion)

    /**
     * M214 (docs/SIGN_IN.md §5.6): the account made with a password, or with the Google account a claim ticket proves
     * (exactly one). The claim's `device.platform` is the one its sign-in started with (this app's: "android").
     */
    suspend fun acceptInvite(token: String, username: String, displayName: String, secret: InviteSecret, platform: String, deviceName: String?, appVersion: String?): TokenResponse {
        val body = buildJsonObject {
            put("username", username)
            put("display_name", displayName)
            putSecret(secret)
            put("device", device(platform, deviceName, appVersion))
        }
        val tokens: TokenResponse = request("POST", "/api/v1/invites/$token/accept", body, auth = false)
        apply(tokens)
        return tokens
    }

    /**
     * M214: a recovery link (`kind` "recover") sets the account's new password, or links the Google account a claim ticket
     * proves, and signs it in. 409 invite_kind_mismatch on a join link.
     */
    suspend fun recoverWithInvite(token: String, secret: InviteSecret, platform: String, deviceName: String?, appVersion: String?): TokenResponse {
        val body = buildJsonObject {
            putSecret(secret)
            put("device", device(platform, deviceName, appVersion))
        }
        val tokens: TokenResponse = request("POST", "/api/v1/invites/$token/recover", body, auth = false)
        apply(tokens)
        return tokens
    }

    private fun kotlinx.serialization.json.JsonObjectBuilder.putSecret(secret: InviteSecret) {
        when (secret) {
            is InviteSecret.Password -> put("password", secret.password)
            is InviteSecret.Claim -> put("sso", claimBody(secret.ticket, secret.verifier))
        }
    }

    private fun claimBody(ticket: String, verifier: String): JsonObject = buildJsonObject {
        put("ticket", ticket)
        put("verifier", verifier)
    }

    // --- sign-in methods (M214, docs/SIGN_IN.md §5.5, §5.7) ----------------------------------------

    /** No login: which account an unspent claim ticket proves (the ticket stays usable). 401 invalid_ticket. */
    suspend fun ssoTicketInfo(ticket: String, verifier: String): TicketInfoOut =
        request("POST", "/api/v1/auth/sso/ticket-info", claimBody(ticket, verifier), auth = false)

    /** 「ログイン方法」: my password and linked accounts, and until when this session may change them. 404 before M214. */
    suspend fun signInMethods(): SignInMethodsOut = request("GET", "/api/v1/users/me/sign-in-methods")

    /** Links the Google account a claim ticket proves (201, the new list). 403 reauth_required; errors are 4xx, never 401. */
    suspend fun linkIdentity(ticket: String, verifier: String): SignInMethodsOut =
        request("POST", "/api/v1/users/me/identities", claimBody(ticket, verifier))

    /** 204. 403 reauth_required, 409 last_sign_in_method, 404 identity_not_found. */
    suspend fun unlinkIdentity(id: String) {
        requestRaw("DELETE", "/api/v1/users/me/identities/" + Enc.encode(id, "UTF-8"), null, auth = true, retry401 = true)
    }

    /** An account without a password sets one (inside the re-authentication window; 403 reauth_required). */
    suspend fun setPassword(new: String) {
        requestRaw("PUT", "/api/v1/users/me/password", buildJsonObject { put("new_password", new) }, auth = true, retry401 = true)
    }

    /** Removes my password (its two-factor authentication goes with it). 409 last_sign_in_method, 422 totp_required. */
    suspend fun removePassword(current: String, totpCode: String?) {
        requestRaw("DELETE", "/api/v1/users/me/password", buildJsonObject {
            put("current_password", current)
            if (!totpCode.isNullOrEmpty()) put("totp_code", totpCode)
        }, auth = true, retry401 = true)
    }

    /** Proves who I am again with the password (and code): 422 invalid_password / totp_required / invalid_totp. */
    suspend fun reauthWithPassword(password: String, totpCode: String?): ReauthOut =
        request("POST", "/api/v1/auth/reauth", buildJsonObject {
            put("password", password)
            if (!totpCode.isNullOrEmpty()) put("totp_code", totpCode)
        })

    /** Proves who I am again with a claim of one of my linked accounts: 422 invalid_ticket / identity_not_linked. */
    suspend fun reauthWithClaim(ticket: String, verifier: String): ReauthOut =
        request("POST", "/api/v1/auth/reauth", buildJsonObject { put("sso", claimBody(ticket, verifier)) })

    // --- transport --------------------------------------------------------------------------

    private suspend inline fun <reified T> request(method: String, path: String, body: JsonElement? = null, auth: Boolean = true): T {
        val (text, _) = requestRaw(method, path, body, auth, retry401 = true)
        return try {
            Codec.snake.decodeFromString(text)
        } catch (e: Exception) {
            throw ApiException.Api(0, "decode_error", "Unexpected response: ${e.message}")
        }
    }

    private suspend fun requestRaw(
        method: String, path: String, body: JsonElement?, auth: Boolean, retry401: Boolean, headers: Map<String, String> = emptyMap(),
        /** M122: the answer's ETag lands here (GET /wiki/tree). */
        etagOut: Array<String?>? = null,
        /** A body that is not JSON (a drive part's bytes); written again when the request is repeated after a refresh. */
        rawBody: RequestBody? = null,
    ): Pair<String, Int> {
        if (auth && accessToken == null && refreshToken != null) ensureAccessToken()
        val builder = Request.Builder().url(baseUrl.trimEnd('/') + path).header("Accept", "application/json")
        headers.forEach { (name, value) -> builder.header(name, value) }
        val requestBody = rawBody ?: body?.let { Codec.plain.encodeToString(JsonElement.serializer(), it).toRequestBody("application/json".toMediaType()) }
        builder.method(method, requestBody ?: if (method == "GET") null else "".toRequestBody(null))
        if (auth) accessToken?.let { builder.header("Authorization", "Bearer $it") }

        val (status, text) = withContext(Dispatchers.IO) {
            try {
                http.newCall(builder.build()).execute().use { response ->
                    if (etagOut != null) etagOut[0] = response.header("ETag")
                    response.code to ResponseLimits.readString(response.body, limits.json) // 2026-11-16: bounded
                }
            } catch (e: IOException) {
                throw ApiException.Network(e)
            }
        }
        // 304: an If-None-Match that still matches (M46 canvases); only the caller that sent one sees it.
        if (status in 200..299 || status == 304) return text to status

        val envelope = runCatching { Codec.plain.decodeFromString(ErrorEnvelope.serializer(), text) }.getOrNull()
        val error = ApiException.Api(status, envelope?.error?.code ?: "http_$status", envelope?.error?.message ?: "Request failed", envelope?.error?.details)
        if (auth && status == 401 && error.code == "token_expired" && retry401) {
            refresh()
            return requestRaw(method, path, body, auth, retry401 = false, headers = headers, etagOut = etagOut, rawBody = rawBody)
        }
        if (auth && status == 401 && error.code != "token_expired") signOut()
        throw error
    }

    companion object {
        /** M93: the workspace icon of `version`; the version in the query keeps a new icon from being cached away. */
        fun serverIconPath(version: String): String = "/api/v1/server/icon?v=" + java.net.URLEncoder.encode(version, "UTF-8")

        /** POST /lending/items/{id}/borrow's body (§5.3); the approver only when one is named. */
        fun borrowLendingBody(clientRequestId: String, dueOn: String, purpose: String, permissionConfirmed: Boolean, approverId: String?): JsonObject = buildJsonObject {
            put("client_request_id", clientRequestId)
            put("due_on", dueOn)
            put("purpose", purpose)
            put("permission_confirmed", permissionConfirmed)
            if (approverId != null) put("approver_id", approverId)
        }

        /** PUT /attendance/me's body: the state and the note (null = none). The app's buttons and the home-screen widget. */
        fun setMyAttendanceBody(stateId: String, note: String?): kotlinx.serialization.json.JsonObject = buildJsonObject {
            put("state_id", stateId)
            put("note", note?.let { JsonPrimitive(it) } ?: JsonNull)
        }

        /** Refresh retries stay this far inside the server's 30 s grace for the previous token. */
        const val REFRESH_GRACE_MS = 25_000L
        const val REFRESH_RETRY_FIRST_MS = 1_000L
    }
}
