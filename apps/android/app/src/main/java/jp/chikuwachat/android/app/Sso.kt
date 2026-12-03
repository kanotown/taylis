package jp.chikuwachat.android.app

import jp.chikuwachat.android.api.ApiClient
import jp.chikuwachat.android.api.ErrorTexts
import jp.chikuwachat.android.api.ProviderMethod
import kotlinx.coroutines.CancellationException
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import java.net.URI
import java.net.URLDecoder
import java.security.MessageDigest
import java.security.SecureRandom
import java.util.Base64
import jp.chikuwachat.android.R
import jp.chikuwachat.android.L10n

/**
 * M48: Google sign-in (docs/SSO.md §3, §6). The app opens the server's start URL in a Custom Tab with `challenge` =
 * base64url(SHA-256(verifier)); the server talks to Google and sends the browser back to `chikuwachat://sso?ticket=…`
 * (or `?sso_error=<code>`); the app exchanges the ticket with its verifier on the server it started on. A ticket alone
 * is useless to another app that registers the scheme.
 */
object Sso {
    const val SCHEME = "chikuwachat"
    const val HOST = "sso"
    const val PLATFORM = "android"
    /** A started sign-in is kept this long (the server's own request lives 10 minutes, its ticket 2). */
    const val PENDING_TTL_MS = 10 * 60 * 1000L
    private const val VERIFIER_BYTES = 32
    private val TICKET = Regex("^[A-Za-z0-9_-]{1,128}$")
    private val CODE = Regex("^[a-z_]{1,64}$")

    /** 32 random bytes, base64url without padding (43 characters, RFC 7636 §4.1). */
    fun newVerifier(random: SecureRandom = SecureRandom()): String =
        base64Url(ByteArray(VERIFIER_BYTES).also(random::nextBytes))

    /** S256: base64url(SHA-256(verifier)) without padding. */
    fun challenge(verifier: String): String =
        base64Url(MessageDigest.getInstance("SHA-256").digest(verifier.toByteArray(Charsets.US_ASCII)))

    fun base64Url(bytes: ByteArray): String = Base64.getUrlEncoder().withoutPadding().encodeToString(bytes)

    /**
     * M214 (docs/SIGN_IN.md §5.2): a sign-in for anything but [SsoUse.LOGIN] asks for a claim ticket (`purpose=claim`): it
     * only proves which Google account signed in; the invite, the link or the re-authentication uses it on its own API.
     * A login's URL stays the one every server knows (an older server would refuse an unknown `purpose`).
     */
    fun startUrl(serverUrl: String, challenge: String, use: SsoUse = SsoUse.LOGIN): String =
        serverUrl.trimEnd('/') + "/api/v1/auth/sso/google/start?platform=$PLATFORM&challenge=$challenge" +
            if (use == SsoUse.LOGIN) "" else "&purpose=claim"

    /** [issuer]: the answering server's `iss` (its PUBLIC_BASE_URL; docs/SSO.md §3 step 6), null when it sent none. */
    sealed interface Callback {
        val issuer: String?

        data class Ticket(val ticket: String, override val issuer: String? = null) : Callback
        data class Failure(val code: String, override val issuer: String? = null) : Callback
    }

    /**
     * `chikuwachat://sso?ticket=…` or `chikuwachat://sso?sso_error=<code>` (each with `&iss=<server>`); null for anything
     * else (another link of the scheme, or a return without either). A ticket that cannot be one is a failure
     * (`invalid_ticket`), not sent.
     */
    fun parseCallback(url: String?): Callback? {
        if (url == null) return null
        val uri = runCatching { URI(url.trim()) }.getOrNull() ?: return null
        if (!uri.scheme.equals(SCHEME, ignoreCase = true) || !uri.host.equals(HOST, ignoreCase = true)) return null
        val query = (uri.rawQuery ?: "").split('&').filter { it.isNotEmpty() }.associate { part ->
            val name = part.substringBefore('=')
            val value = part.substringAfter('=', "")
            decode(name) to decode(value)
        }
        val issuer = query["iss"]?.takeIf { it.isNotEmpty() }
        query["sso_error"]?.let { code -> return Callback.Failure(if (CODE.matches(code)) code else "provider_error", issuer) }
        val ticket = query["ticket"] ?: return null
        return if (TICKET.matches(ticket)) Callback.Ticket(ticket, issuer) else Callback.Failure("invalid_ticket", issuer)
    }

    /**
     * 2026-11-16 (docs/SSO.md §3 step 6, RFC 9207): whether an answer's `iss` is the server the sign-in started on. Both
     * are compared normalized (lower-case scheme and host, no default port, no trailing `/`); a missing or non-http(s)
     * issuer never matches. A hostile server could otherwise redirect its start to another server's and receive that
     * server's ticket, which the app would then exchange with the hostile one.
     */
    fun issuerMatches(issuer: String?, serverUrl: String): Boolean {
        val text = issuer?.trim() ?: return false
        if (!text.startsWith("https://", ignoreCase = true) && !text.startsWith("http://", ignoreCase = true)) return false
        val expected = Workspaces.normalizeServerUrl(serverUrl) ?: return false
        return Workspaces.normalizeServerUrl(text) == expected
    }

    /** What the browser's answer does to the pending sign-in: a ticket to exchange with its server, or a text to show. */
    sealed interface Answer {
        data class Exchange(val ticket: String) : Answer
        data class Refused(val text: String) : Answer
    }

    /** An answer whose issuer is not [pending]'s server is refused before anything else (no exchange, its error unread). */
    fun answer(callback: Callback, pending: PendingSso): Answer =
        if (!issuerMatches(callback.issuer, pending.serverUrl)) {
            Answer.Refused(L10n.str(R.string.sso_answer_from_another_server))
        } else {
            when (callback) {
                is Callback.Failure -> Answer.Refused(errorText(callback.code))
                is Callback.Ticket -> Answer.Exchange(callback.ticket)
            }
        }

    private fun decode(text: String): String = runCatching { URLDecoder.decode(text, "UTF-8") }.getOrDefault("")

    /** The Japanese text of a returned `sso_error` (apps/shared/errors.json). */
    fun errorText(code: String): String = ErrorTexts.code(code) ?: ErrorTexts.code("provider_error") ?: ErrorTexts.unknown

    /**
     * The login screen's Google button from GET /auth/methods, null when the server offers none. A server before M48
     * answers 404, and an unreachable one fails; both hide the button (the password form stays).
     */
    suspend fun googleButton(api: ApiClient): GoogleButtonText? = try {
        api.authMethods().google.takeIf { it.enabled }?.let { buttonText(it.domains, it.label, it.acceptsPersonal) }
    } catch (e: CancellationException) {
        throw e
    } catch (_: Exception) {
        null
    }

    /**
     * The Google button's words (App Store guideline 4.8, docs/SSO.md §6). A server restricted to Workspace domains
     * names the organisation (its label, else the first domain, 「など」 for several) over 「組織の Google Workspace
     * アカウント」, so the button reads as the organisation's login. Unrestricted, or a server before the field:
     * 「Google でログイン」. M214 (docs/SIGN_IN.md §9.1): a server that takes linked personal accounts too
     * ([personal]) says 「Google でログイン」 with Google's mark, and, when it also has organisation domains, 「組織の
     * アカウント、または連携した Google アカウント」 below.
     */
    fun buttonText(domains: List<String>, label: String?, personal: Boolean = false): GoogleButtonText {
        val allowed = domains.filter { it.isNotBlank() }
        if (personal) {
            val subtitle = if (allowed.isEmpty()) null else L10n.str(R.string.sign_in_organization_or_linked_google)
            return GoogleButtonText(L10n.str(R.string.sso_sign_in_with_google), subtitle, organization = false)
        }
        val first = allowed.firstOrNull() ?: return GoogleButtonText.GOOGLE
        return GoogleButtonText(L10n.str(R.string.sso_sign_in_with_your_account, organizationName(allowed, label) ?: first), L10n.str(R.string.sso_your_organizations_google_workspace))
    }

    /**
     * M217 (docs/SIGN_IN.md §9.2): the invite's Google button. 「Google で続ける」 with Google's mark; a server that takes
     * only its organisation's accounts says 「<組織> のアカウントで参加」 with the building. [google] null (GET
     * /auth/methods failed, the invite still says Google is on): 「Google で続ける」.
     */
    fun inviteButtonText(google: ProviderMethod?): GoogleButtonText {
        val allowed = google?.domains?.filter { it.isNotBlank() }.orEmpty()
        if (google == null || google.acceptsPersonal || allowed.isEmpty()) {
            return GoogleButtonText(L10n.str(R.string.sign_in_continue_with_google), null, organization = false)
        }
        return GoogleButtonText(
            L10n.str(R.string.sign_in_join_with_organization_account, organizationName(allowed, google.label) ?: allowed.first()),
            L10n.str(R.string.sso_your_organizations_google_workspace),
        )
    }

    /** The organisation's name for a button: the administrator's label, else the first domain (「など」 for several). */
    private fun organizationName(allowed: List<String>, label: String?): String? {
        val first = allowed.firstOrNull() ?: return null
        return label?.trim()?.takeIf { it.isNotEmpty() } ?: if (allowed.size > 1) L10n.str(R.string.sso_etc, first) else first
    }
}

/**
 * What the Google button says; `subtitle` is a smaller second line. [organization]: the button is the organisation's
 * own login (a neutral building mark), else Google's (its "G", docs/SSO.md §6: only with Google's own words).
 */
data class GoogleButtonText(val title: String, val subtitle: String?, val organization: Boolean = subtitle != null) {
    companion object {
        val GOOGLE get() = GoogleButtonText(L10n.str(R.string.sso_sign_in_with_google), null)
    }
}

/**
 * What a pending Google sign-in is for (M214, docs/SIGN_IN.md §5.5). [LOGIN] exchanges a login ticket; the others start
 * with `purpose=claim` and use the claim ticket on their own API.
 */
@Serializable
enum class SsoUse {
    @SerialName("login") LOGIN,
    /** An invite's 「Google で続ける」 (a join or a recovery link): the claim waits for the invite's form. */
    @SerialName("invite") INVITE,
    /** 「Google アカウントを連携」 in 「ログイン方法」. */
    @SerialName("link") LINK,
    /** Proving who I am again (POST /auth/reauth) before a sign-in method changes. */
    @SerialName("reauth") REAUTH,
}

/**
 * A sign-in waiting for the browser to come back: the server it started on and the verifier behind its challenge. M217:
 * what it is for ([use]; a flow saved by an older version is a login) and, for an invite, the link's token (encrypted
 * like the verifier), so that the invite's form comes back even when the process died while the browser was open.
 */
@Serializable
data class PendingSso(
    val serverUrl: String,
    val verifier: String,
    val startedAt: Long,
    val use: SsoUse = SsoUse.LOGIN,
    val inviteToken: String? = null,
)

/**
 * The one pending Google sign-in, kept outside memory because the process may die while the browser is open. The
 * verifier is a short-lived secret: the app stores it through the Keystore-encrypted store ([read] / [write]), takes
 * it out once (used or not), and a flow older than [Sso.PENDING_TTL_MS] counts as none and is deleted.
 */
class PendingSsoStore(
    private val read: suspend () -> String?,
    private val write: suspend (String?) -> Unit,
    private val clock: () -> Long = { System.currentTimeMillis() },
) {
    private val json = Json { ignoreUnknownKeys = true }

    /** Replaces any earlier flow: only the latest start URL's ticket can be exchanged. */
    suspend fun save(serverUrl: String, verifier: String, use: SsoUse = SsoUse.LOGIN, inviteToken: String? = null): PendingSso =
        PendingSso(serverUrl, verifier, clock(), use, inviteToken).also { write(json.encodeToString(PendingSso.serializer(), it)) }

    /** The pending flow, removed from storage; null when there is none or it expired. */
    suspend fun take(): PendingSso? {
        val text = read() ?: return null
        write(null)
        return decode(text)?.takeIf { fresh(it) }
    }

    /** Deletes an expired (or unreadable) flow; a fresh one stays. */
    suspend fun purgeExpired() {
        val text = read() ?: return
        if (decode(text)?.let { fresh(it) } != true) write(null)
    }

    private fun decode(text: String): PendingSso? =
        runCatching { json.decodeFromString(PendingSso.serializer(), text) }.getOrNull()

    private fun fresh(pending: PendingSso): Boolean {
        val age = clock() - pending.startedAt
        return age in 0..<Sso.PENDING_TTL_MS
    }
}
