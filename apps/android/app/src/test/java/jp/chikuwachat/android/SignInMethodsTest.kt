package jp.chikuwachat.android

import jp.chikuwachat.android.api.ApiClient
import jp.chikuwachat.android.api.ApiException
import jp.chikuwachat.android.api.AuthMethodsOut
import jp.chikuwachat.android.api.Codec
import jp.chikuwachat.android.api.IdentityOut
import jp.chikuwachat.android.api.InvitePreviewOut
import jp.chikuwachat.android.api.InviteSecret
import jp.chikuwachat.android.api.PasswordMethodOut
import jp.chikuwachat.android.api.ProviderMethod
import jp.chikuwachat.android.api.SignInMethodsOut
import jp.chikuwachat.android.api.TicketInfoOut
import jp.chikuwachat.android.app.GoogleButtonText
import jp.chikuwachat.android.app.InviteClaim
import jp.chikuwachat.android.app.PendingSsoStore
import jp.chikuwachat.android.app.SignInChange
import jp.chikuwachat.android.app.SignInMethods
import jp.chikuwachat.android.app.Sso
import jp.chikuwachat.android.app.SsoUse
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.Interceptor
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Request
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import okio.Buffer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import java.io.IOException
import java.time.Instant

/**
 * M217 (docs/SIGN_IN.md §9, §14.7): the Android side of the new sign-in methods — the claim ticket of an invite, the
 * re-authentication, the last usable method, the invite's kinds, and the new fields with an older server's fallbacks.
 */
class SignInMethodsTest {
    // --- fixtures ------------------------------------------------------------------------------

    private fun identity(id: String, provider: String = "google", kind: String = "personal", usable: Boolean = true, email: String? = "$id@example.com", private: Boolean = false) =
        IdentityOut(id = id, provider = provider, kind = kind, email = email, isPrivateEmail = private, createdAt = "2026-12-0${id.length}T00:00:00Z", usable = usable)

    private fun methods(password: Boolean, vararg identities: IdentityOut, until: String? = null) =
        SignInMethodsOut(PasswordMethodOut(isSet = password), identities.toList(), until)

    private val now: Instant = Instant.parse("2026-12-03T05:00:00Z")

    private fun stubbed(handler: (Request) -> Pair<Int, String>): OkHttpClient =
        OkHttpClient.Builder().addInterceptor(Interceptor { chain ->
            val (status, body) = handler(chain.request())
            Response.Builder().request(chain.request()).protocol(Protocol.HTTP_1_1).code(status).message("stub")
                .body(body.toResponseBody("application/json".toMediaType())).build()
        }).build()

    private fun bodyOf(request: Request): JsonObject? = request.body?.let { body ->
        val buffer = Buffer().also { body.writeTo(it) }
        buffer.readUtf8().takeIf { it.isNotEmpty() }?.let { Json.parseToJsonElement(it).jsonObject }
    }

    private val tokens = """{"access_token":"access-1","refresh_token":"refresh-1","token_type":"bearer","expires_in":900,"session_id":"s",
        "device":{"id":"d","platform":"android","enabled":true,"created_at":"","updated_at":""},
        "user":{"id":"u","username":"taro","display_name":"Taro","role":"member","created_at":"","updated_at":"","must_change_password":false,"has_password":false}}"""

    // --- the claim's start and its pending flow ------------------------------------------------

    @Test fun aClaimStartsWithPurposeClaimAndALoginStaysAsItWas() {
        val login = "https://chat.example.ac.jp/api/v1/auth/sso/google/start?platform=android&challenge=abc"
        assertEquals(login, Sso.startUrl("https://chat.example.ac.jp/", "abc"))
        assertEquals(login, Sso.startUrl("https://chat.example.ac.jp", "abc", SsoUse.LOGIN))
        for (use in listOf(SsoUse.INVITE, SsoUse.LINK, SsoUse.REAUTH)) {
            assertEquals("$login&purpose=claim", Sso.startUrl("https://chat.example.ac.jp", "abc", use))
        }
    }

    @Test fun thePendingFlowKeepsItsUseAndTheInviteToken() = runBlocking {
        var text: String? = null
        val store = PendingSsoStore({ text }, { text = it }, { 1_000L })
        store.save("https://a.example", "v", SsoUse.INVITE, "invite-token-1234567890")
        assertTrue(text!!.contains("\"use\":\"invite\""))
        val taken = store.take()!!
        assertEquals(SsoUse.INVITE, taken.use)
        assertEquals("invite-token-1234567890", taken.inviteToken)
        store.save("https://a.example", "v2", SsoUse.REAUTH)
        assertEquals(SsoUse.REAUTH, store.take()?.use)
    }

    @Test fun aFlowSavedByAnOlderVersionIsALogin() = runBlocking {
        // M48's stored shape: no use, no invite token.
        var text: String? = """{"serverUrl":"https://a.example","verifier":"v","startedAt":1000}"""
        val store = PendingSsoStore({ text }, { text = it }, { 2_000L })
        val taken = store.take()!!
        assertEquals(SsoUse.LOGIN, taken.use)
        assertNull(taken.inviteToken)
    }

    // --- the invite's claim ticket -------------------------------------------------------------

    private fun claim(at: Long = 0L) = InviteClaim(
        "https://a.example", "invite-token", "ticket", "verifier",
        TicketInfoOut(provider = "google", kind = "personal", email = "taro@gmail.com", name = "山田 太郎"), at,
    )

    @Test fun aClaimIsUsedWhileTheServerStillKeepsIt() {
        val claim = claim(at = 1_000_000L)
        assertTrue(claim.fresh(1_000_000L))
        assertTrue(claim.fresh(1_000_000L + InviteClaim.USABLE_MS - 1))
        assertFalse(claim.fresh(1_000_000L + InviteClaim.USABLE_MS))
        assertTrue(InviteClaim.USABLE_MS < 10 * 60 * 1000L) // inside the server's 10 minutes
        assertFalse(claim.fresh(999_999L)) // the clock went back: not trusted
        assertEquals("Google（taro@gmail.com）", claim.label)
        val secret = claim.secret as InviteSecret.Claim
        assertEquals("ticket", secret.ticket)
        assertEquals("verifier", secret.verifier)
        assertFalse(claim.toString().contains("ticket")) // never logged
    }

    @Test fun aFailureThatSpentTheTicketDropsTheClaim() {
        // Kept: the request never reached the handler that spends it.
        assertTrue(InviteClaim.keepsTicket(ApiException.Network(IOException("offline"))))
        assertTrue(InviteClaim.keepsTicket(ApiException.Api(429, "rate_limited", "")))
        assertTrue(InviteClaim.keepsTicket(ApiException.Api(422, "validation_error", "")))
        // Spent on first use even when what follows fails (SIGN_IN.md §5.5): Google again.
        for (code in listOf("invalid_ticket", "username_taken", "identity_in_use", "email_taken", "domain_not_allowed", "account_disabled", "invite_kind_mismatch")) {
            assertFalse(code, InviteClaim.keepsTicket(ApiException.Api(if (code == "invalid_ticket") 401 else 409, code, "")))
        }
        assertFalse(InviteClaim.keepsTicket(ApiException.Api(500, "internal_error", "")))
        assertFalse(InviteClaim.keepsTicket(IllegalStateException()))
    }

    @Test fun joiningWithAClaimSendsTheTicketAndNoPassword() = runBlocking {
        val bodies = LinkedHashMap<String, JsonObject?>()
        val client = ApiClient("http://server", stubbed { request ->
            bodies[request.url.encodedPath] = bodyOf(request)
            assertNull(request.header("Authorization"))
            200 to tokens
        })
        client.acceptInvite("tok", "taro", "山田 太郎", InviteSecret.Claim("ticket-1", "verifier-1"), "android", "Pixel 9", "1.0")
        val accept = bodies.getValue("/api/v1/invites/tok/accept")!!
        assertFalse(accept.containsKey("password"))
        assertEquals("ticket-1", accept["sso"]!!.jsonObject["ticket"]!!.jsonPrimitive.content)
        assertEquals("verifier-1", accept["sso"]!!.jsonObject["verifier"]!!.jsonPrimitive.content)
        assertEquals("android", accept["device"]!!.jsonObject["platform"]!!.jsonPrimitive.content) // the claim's platform
        assertEquals("taro", accept["username"]!!.jsonPrimitive.content)
        assertEquals("refresh-1", client.refreshToken)

        // A password join is as it was: no sso.
        client.acceptInvite("tok", "taro", "Taro", "secret-pw", "android", null, null)
        val password = bodies.getValue("/api/v1/invites/tok/accept")!!
        assertEquals("secret-pw", password["password"]!!.jsonPrimitive.content)
        assertFalse(password.containsKey("sso"))
    }

    @Test fun aRecoveryLinkSetsAPasswordOrLinksAClaim() = runBlocking {
        val bodies = ArrayList<Pair<String, JsonObject?>>()
        val client = ApiClient("http://server", stubbed { request -> bodies.add(request.url.encodedPath to bodyOf(request)); 200 to tokens })
        val first = client.recoverWithInvite("tok", InviteSecret.Password("new-password"), "android", null, null)
        client.recoverWithInvite("tok", InviteSecret.Claim("t", "v"), "android", null, null)
        assertEquals("taro", first.user.username) // the account comes from the answer
        assertEquals(listOf("/api/v1/invites/tok/recover", "/api/v1/invites/tok/recover"), bodies.map { it.first })
        assertEquals(setOf("password", "device"), bodies[0].second!!.keys)
        assertEquals(setOf("sso", "device"), bodies[1].second!!.keys)
        assertFalse(bodies.any { it.second!!.containsKey("username") }) // a recovery names no new account
    }

    @Test fun ticketInfoNeedsNoSessionAndReadsWhomTheClaimProves() = runBlocking {
        val client = ApiClient("http://server", stubbed { request ->
            assertEquals("/api/v1/auth/sso/ticket-info", request.url.encodedPath)
            assertNull(request.header("Authorization"))
            assertEquals(setOf("ticket", "verifier"), bodyOf(request)!!.keys)
            200 to """{"provider":"google","kind":"personal","email":"taro@gmail.com","is_private_email":false,"name":"山田 太郎"}"""
        })
        val info = client.ssoTicketInfo("t", "v")
        assertEquals("taro@gmail.com", info.email)
        assertEquals("山田 太郎", info.name)
        // Apple's 「メールを非公開」.
        val apple = Codec.snake.decodeFromString(TicketInfoOut.serializer(), """{"provider":"apple","kind":"personal","email":"x@privaterelay.appleid.com","is_private_email":true,"name":null}""")
        assertEquals("Apple（非公開のアドレス）", SignInMethods.accountLabel(apple.provider, apple.email, apple.isPrivateEmail))
        assertEquals("Google（アドレスなし）", SignInMethods.accountLabel("google", null, false))
    }

    // --- the invite's kinds and an older server ------------------------------------------------

    private val previewBase = """"invited_by":"Root","role":"member","channels":[],"expires_at":"2026-12-10T00:00:00Z","password_min_length":8"""

    @Test fun anInviteFromAnOlderServerIsAJoinWithThePasswordOnly() {
        val old = Codec.snake.decodeFromString(InvitePreviewOut.serializer(), "{$previewBase}")
        assertEquals("join", old.kind)
        assertFalse(old.isRecovery)
        assertNull(old.account)
        assertTrue(old.methods.password)
        assertFalse(old.methods.google)
        assertFalse(old.methods.apple)
    }

    @Test fun aJoinAndARecoveryLinkFromM214() {
        val join = Codec.snake.decodeFromString(
            InvitePreviewOut.serializer(),
            """{$previewBase,"kind":"join","account":null,"methods":{"password":true,"google":true,"apple":false}}""",
        )
        assertFalse(join.isRecovery)
        assertTrue(join.methods.google)
        val recover = Codec.snake.decodeFromString(
            InvitePreviewOut.serializer(),
            """{$previewBase,"kind":"recover","account":{"username":"taro","display_name":"山田 太郎"},"methods":{"password":true,"google":true,"apple":true}}""",
        )
        assertTrue(recover.isRecovery)
        assertEquals("taro", recover.account?.username)
        assertEquals("山田 太郎", recover.account?.displayName)
        // A kind this app does not know is not a recovery (the join form; the server refuses a mismatch with 409).
        assertFalse(Codec.snake.decodeFromString(InvitePreviewOut.serializer(), """{$previewBase,"kind":"other"}""").isRecovery)
    }

    // --- GET /auth/methods: personal Google and its button ----------------------------------------

    @Test fun personalGoogleIsReadWithAnOlderServersFallback() {
        val old = Codec.snake.decodeFromString(AuthMethodsOut.serializer(), """{"password":true,"google":{"enabled":true,"domains":["example.ac.jp"],"label":null}}""")
        assertEquals("off", old.google.personal)
        assertFalse(old.google.acceptsPersonal)
        val m214 = Codec.snake.decodeFromString(
            AuthMethodsOut.serializer(),
            """{"password":true,"google":{"enabled":true,"domains":[],"label":null,"personal":"invite"},"apple":{"enabled":true}}""",
        )
        assertTrue(m214.google.acceptsPersonal)
        assertFalse(ProviderMethod(enabled = false, personal = "invite").acceptsPersonal) // Google off
        assertFalse(ProviderMethod(enabled = true, personal = "everyone").acceptsPersonal) // a value this app does not know
    }

    @Test fun theLoginButtonOfAServerThatTakesPersonalAccounts() {
        // Personal accounts too: 「Google でログイン」 with Google's mark, and the organisation's note when it has domains.
        assertEquals(GoogleButtonText("Google でログイン", null, organization = false), Sso.buttonText(emptyList(), null, personal = true))
        assertEquals(
            GoogleButtonText("Google でログイン", "組織のアカウント、または連携した Google アカウント", organization = false),
            Sso.buttonText(listOf("example.ac.jp"), "例示大学", personal = true),
        )
        // The organisation's only (as before M214): its name and the building.
        val org = Sso.buttonText(listOf("example.ac.jp"), "例示大学")
        assertEquals("例示大学 のアカウントでログイン", org.title)
        assertTrue(org.organization)
        assertFalse(GoogleButtonText.GOOGLE.organization)
    }

    @Test fun theInvitesGoogleButton() {
        val google = GoogleButtonText("Google で続ける", null, organization = false)
        assertEquals(google, Sso.inviteButtonText(ProviderMethod(enabled = true, personal = "invite")))
        assertEquals(google, Sso.inviteButtonText(ProviderMethod(enabled = true, domains = listOf("example.ac.jp"), personal = "invite")))
        assertEquals(google, Sso.inviteButtonText(null)) // GET /auth/methods failed: the invite still says Google is on
        val org = Sso.inviteButtonText(ProviderMethod(enabled = true, domains = listOf("example.ac.jp", "lab.example.jp"), label = null))
        assertEquals("example.ac.jp など のアカウントで参加", org.title)
        assertEquals("組織の Google Workspace アカウント", org.subtitle)
        assertTrue(org.organization)
        assertEquals("例示大学 のアカウントで参加", Sso.inviteButtonText(ProviderMethod(enabled = true, domains = listOf("example.ac.jp"), label = "例示大学")).title)
    }

    // --- 「ログイン方法」: parsing --------------------------------------------------------------------

    @Test fun theSignInMethodsListIsParsed() {
        val text = """{"password":{"set":true,"totp":true},"identities":[
            {"id":"i1","provider":"google","kind":"organization","email":"taro@example.ac.jp","created_at":"2026-12-01T00:00:00Z","last_login_at":"2026-12-02T00:00:00Z","usable":true},
            {"id":"i2","provider":"apple","kind":"personal","email":"x7y@privaterelay.appleid.com","is_private_email":true,"subject":"001234.ab","created_at":"2026-12-02T00:00:00Z","last_login_at":null,"usable":false}],
            "reauth_until":"2026-12-03T05:10:00Z"}"""
        val parsed = Codec.snake.decodeFromString(SignInMethodsOut.serializer(), text)
        assertTrue(parsed.password.isSet)
        assertTrue(parsed.password.totp)
        assertEquals(listOf("i1", "i2"), parsed.identities.map { it.id })
        assertTrue(parsed.identities[1].isPrivateEmail)
        assertFalse(parsed.identities[1].usable)
        assertNull(parsed.identities[1].lastLoginAt)
        assertEquals("2026-12-03T05:10:00Z", parsed.reauthUntil)
        // A list without the window (none on this session) and an identity with only the required fields.
        val bare = Codec.snake.decodeFromString(SignInMethodsOut.serializer(), """{"password":{"set":false,"totp":false},"identities":[{"id":"i","provider":"google"}]}""")
        assertNull(bare.reauthUntil)
        assertTrue(bare.identities.single().usable)
    }

    @Test fun theListAndItsChangesGoToTheirEndpoints() = runBlocking {
        val seen = ArrayList<Triple<String, String, JsonObject?>>()
        val client = ApiClient("http://server", stubbed { request ->
            seen.add(Triple(request.method, request.url.encodedPath, bodyOf(request)))
            when (request.url.encodedPath) {
                "/api/v1/auth/reauth" -> 200 to """{"reauth_until":"2026-12-03T05:10:00Z"}"""
                "/api/v1/users/me/sign-in-methods", "/api/v1/users/me/identities" -> 200 to """{"password":{"set":false,"totp":false},"identities":[]}"""
                else -> 204 to ""
            }
        })
        client.accessToken = "a"
        client.signInMethods()
        client.linkIdentity("t", "v")
        client.unlinkIdentity("i-1")
        client.setPassword("new-password-1")
        client.removePassword("old", null)
        client.removePassword("old", "123456")
        assertEquals("2026-12-03T05:10:00Z", client.reauthWithPassword("pw", null).reauthUntil)
        client.reauthWithPassword("pw", "654321")
        client.reauthWithClaim("t2", "v2")
        assertEquals(
            listOf(
                "GET /api/v1/users/me/sign-in-methods", "POST /api/v1/users/me/identities", "DELETE /api/v1/users/me/identities/i-1",
                "PUT /api/v1/users/me/password", "DELETE /api/v1/users/me/password", "DELETE /api/v1/users/me/password",
                "POST /api/v1/auth/reauth", "POST /api/v1/auth/reauth", "POST /api/v1/auth/reauth",
            ),
            seen.map { "${it.first} ${it.second}" },
        )
        assertEquals(setOf("ticket", "verifier"), seen[1].third!!.keys)
        assertEquals(setOf("new_password"), seen[3].third!!.keys) // no current_password: there is none
        assertEquals(setOf("current_password"), seen[4].third!!.keys)
        assertEquals("123456", seen[5].third!!["totp_code"]!!.jsonPrimitive.content)
        assertEquals(setOf("password"), seen[6].third!!.keys)
        assertEquals(setOf("password", "totp_code"), seen[7].third!!.keys)
        assertEquals(setOf("sso"), seen[8].third!!.keys)
    }

    @Test fun reauthRequiredKeepsTheSessionAndNamesTheMethods() = runBlocking {
        var signedOut = false
        val client = ApiClient("http://server", stubbed {
            403 to """{"error":{"code":"reauth_required","message":"Confirm who you are first","details":{"methods":["password","google","apple"]}}}"""
        })
        client.accessToken = "a"
        client.onSignedOut = { signedOut = true }
        try {
            client.unlinkIdentity("i")
            fail("expected reauth_required")
        } catch (e: ApiException.Api) {
            assertEquals(403, e.status)
            assertEquals(listOf("password", "google", "apple"), SignInMethods.reauthMethodsFrom(e.details))
            val choices = SignInMethods.reauthAfter(e, null)!!
            assertTrue(choices.password && choices.google && choices.apple)
        }
        assertFalse(signedOut) // a Bearer endpoint's refusal never ends the session
    }

    // --- the re-authentication -----------------------------------------------------------------

    @Test fun aChangeWaitsForTheWindow() {
        val list = methods(true, identity("g1"))
        val reauth = SignInMethods.Step.Reauth(SignInMethods.ReauthChoices(password = true, google = true, apple = false))
        // No window on this session, or it is over: prove it first.
        assertEquals(reauth, SignInMethods.next(SignInChange.LinkGoogle, list, now))
        assertEquals(reauth, SignInMethods.next(SignInChange.Unlink(identity("g1")), list.copy(reauthUntil = "2026-12-03T04:59:59Z"), now))
        assertEquals(reauth, SignInMethods.next(SignInChange.LinkGoogle, list.copy(reauthUntil = "2026-12-03T05:00:00Z"), now))
        assertEquals(reauth, SignInMethods.next(SignInChange.LinkGoogle, list.copy(reauthUntil = "not a time"), now))
        // Inside it (the server's offset spelling too): at once.
        assertEquals(SignInMethods.Step.Go, SignInMethods.next(SignInChange.SetPassword("x"), list.copy(reauthUntil = "2026-12-03T05:09:00Z"), now))
        assertEquals(SignInMethods.Step.Go, SignInMethods.next(SignInChange.LinkGoogle, list.copy(reauthUntil = "2026-12-03T05:09:00.123456+00:00"), now))
        // Removing the password is proved by the password itself.
        assertEquals(SignInMethods.Step.Go, SignInMethods.next(SignInChange.RemovePassword, list, now))
    }

    @Test fun theWaysToProveItOnAndroid() {
        // Unusable accounts cannot prove anything; Apple only on iOS.
        assertEquals(listOf("password", "google"), SignInMethods.reauthMethodsOf(methods(true, identity("g1"), identity("a1", provider = "apple", usable = false))))
        assertEquals(listOf("google", "apple"), SignInMethods.reauthMethodsOf(methods(false, identity("g1"), identity("a1", provider = "apple"))))
        val appleOnly = SignInMethods.choices(SignInMethods.reauthMethodsOf(methods(false, identity("a1", provider = "apple"))))
        assertTrue(appleOnly.appleOnly)
        assertTrue(appleOnly.none)
        val google = SignInMethods.choices(listOf("google", "apple"))
        assertFalse(google.appleOnly)
        assertFalse(google.none)
        assertTrue(SignInMethods.choices(emptyList()).none)
        assertFalse(SignInMethods.choices(emptyList()).appleOnly)
    }

    @Test fun onlyReauthRequiredAsksForTheReauthentication() {
        val list = methods(true)
        assertNull(SignInMethods.reauthAfter(ApiException.Api(409, "last_sign_in_method", ""), list))
        assertNull(SignInMethods.reauthAfter(ApiException.Api(422, "invalid_ticket", ""), list))
        assertNull(SignInMethods.reauthAfter(ApiException.Network(IOException()), list))
        // Without details (an unexpected shape): the list decides.
        assertEquals(SignInMethods.ReauthChoices(password = true, google = false, apple = false), SignInMethods.reauthAfter(ApiException.Api(403, "reauth_required", ""), list))
        assertEquals(listOf<String>(), SignInMethods.reauthMethodsFrom(Json.parseToJsonElement("""{"methods":[1,null]}""")))
        assertNull(SignInMethods.reauthMethodsFrom(Json.parseToJsonElement("""{"other":[]}""")))
        assertNull(SignInMethods.reauthMethodsFrom(null))
    }

    // --- the last usable method ----------------------------------------------------------------

    @Test fun theLastUsableMethodCannotBeTakenAway() {
        val onlyGoogle = methods(false, identity("g1"))
        assertEquals(1, SignInMethods.usableCount(onlyGoogle))
        assertFalse(SignInMethods.canUnlink(onlyGoogle, "g1"))
        val two = methods(false, identity("g1"), identity("g2", kind = "organization"))
        assertTrue(SignInMethods.canUnlink(two, "g1"))
        assertTrue(SignInMethods.canUnlink(two, "g2"))
        val withPassword = methods(true, identity("g1"))
        assertTrue(SignInMethods.canUnlink(withPassword, "g1"))
        assertTrue(SignInMethods.canRemovePassword(withPassword))
        assertFalse(SignInMethods.canRemovePassword(methods(true)))
        assertFalse(SignInMethods.canRemovePassword(methods(false, identity("g1")))) // there is none to remove
    }

    @Test fun unusableAccountsDoNotCount() {
        // An organisation's account whose domain is no longer allowed, a personal Google account with personal accounts off.
        val stale = methods(true, identity("g1", kind = "organization", usable = false), identity("g2", usable = false))
        assertEquals(1, SignInMethods.usableCount(stale))
        assertFalse(SignInMethods.canRemovePassword(stale))
        assertTrue(SignInMethods.canUnlink(stale, "g1")) // the password stays
        // Nothing usable but an unusable account: the server refuses even that one (none would be left).
        val none = methods(false, identity("g1", usable = false))
        assertEquals(0, SignInMethods.usableCount(none))
        assertFalse(SignInMethods.canUnlink(none, "g1"))
        // Apple counts like any usable account (Android only shows and unlinks it).
        val apple = methods(false, identity("g1"), identity("a1", provider = "apple"))
        assertTrue(SignInMethods.canUnlink(apple, "a1"))
        assertTrue(SignInMethods.hasApple(apple))
        assertFalse(SignInMethods.hasApple(methods(true, identity("g1"))))
        assertFalse(SignInMethods.hasApple(null))
    }

    // --- the screen's notes and buttons --------------------------------------------------------

    @Test fun theOrganisationOnlyNote() {
        assertTrue(SignInMethods.organizationOnly(methods(false, identity("g1", kind = "organization"))))
        assertTrue(SignInMethods.organizationOnly(methods(false, identity("g1", kind = "organization"), identity("g2", usable = false))))
        assertFalse(SignInMethods.organizationOnly(methods(true, identity("g1", kind = "organization"))))
        assertFalse(SignInMethods.organizationOnly(methods(false, identity("g1", kind = "organization"), identity("g2"))))
        assertFalse(SignInMethods.organizationOnly(methods(false, identity("g1", kind = "organization"), identity("a1", provider = "apple"))))
        assertFalse(SignInMethods.organizationOnly(methods(false)))
    }

    @Test fun linkingGoogleNeedsAnAccountTheServerTakes() {
        assertTrue(SignInMethods.canLinkGoogle(ProviderMethod(enabled = true, personal = "invite")))
        assertTrue(SignInMethods.canLinkGoogle(ProviderMethod(enabled = true, domains = listOf("example.ac.jp"))))
        assertFalse(SignInMethods.canLinkGoogle(ProviderMethod(enabled = true, domains = listOf(" "))))
        assertFalse(SignInMethods.canLinkGoogle(ProviderMethod(enabled = false, domains = listOf("example.ac.jp"), personal = "invite")))
        assertFalse(SignInMethods.canLinkGoogle(null))
    }

    @Test fun rowsAreGoogleFirstThenAppleOldestFirst() {
        val rows = SignInMethods.ordered(listOf(identity("a", provider = "apple"), identity("gg"), identity("g")))
        assertEquals(listOf("g", "gg", "a"), rows.map { it.id })
        assertEquals("組織", SignInMethods.kindLabel(identity("g", kind = "organization")))
        assertEquals("個人", SignInMethods.kindLabel(identity("g")))
        assertNull(SignInMethods.kindLabel(identity("a", provider = "apple")))
        assertEquals("非公開のアドレス", SignInMethods.addressOf("x@privaterelay.appleid.com", true))
    }
}
