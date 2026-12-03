package jp.chikuwachat.android.app

import jp.chikuwachat.android.L10n
import jp.chikuwachat.android.R
import jp.chikuwachat.android.api.ApiException
import jp.chikuwachat.android.api.IdentityOut
import jp.chikuwachat.android.api.InviteSecret
import jp.chikuwachat.android.api.ProviderMethod
import jp.chikuwachat.android.api.SignInMethodsOut
import jp.chikuwachat.android.api.TicketInfoOut
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import java.time.Instant
import java.time.OffsetDateTime

/**
 * M217 (docs/SIGN_IN.md §9.3, §14.7): the rules of 「ログイン方法」 on Android, apart from the screen. A usable method is
 * the password or a linked account this server signs in with now (`usable`); the last one cannot be taken away (the
 * server answers 409 last_sign_in_method, the screen greys the action out first). Changes need the 10-minute
 * re-authentication window; Android proves it with the password or Google (Apple is the iOS app's only, §7).
 */
object SignInMethods {
    const val PASSWORD = "password"
    const val GOOGLE = "google"
    const val APPLE = "apple"

    /** The usable methods, as the server counts them (methods.py usable_count): unusable accounts never count. */
    fun usableCount(methods: SignInMethodsOut, withoutIdentity: String? = null, withoutPassword: Boolean = false): Int =
        (if (methods.password.isSet && !withoutPassword) 1 else 0) +
            methods.identities.count { it.usable && it.id != withoutIdentity }

    /** Whether unlinking leaves a way to sign in (also an unusable account: the server refuses it when none is left). */
    fun canUnlink(methods: SignInMethodsOut, identityId: String): Boolean = usableCount(methods, withoutIdentity = identityId) > 0

    fun canRemovePassword(methods: SignInMethodsOut): Boolean = methods.password.isSet && usableCount(methods, withoutPassword = true) > 0

    /** Whether the session may change its methods now: `reauth_until` set and still ahead of [now]. */
    fun reauthOpen(reauthUntil: String?, now: Instant = Instant.now()): Boolean {
        val until = parse(reauthUntil) ?: return false
        return until.isAfter(now)
    }

    /** The ways this account can prove who it is, as `reauth_required`'s details.methods would say (methods.py). */
    fun reauthMethodsOf(methods: SignInMethodsOut): List<String> = buildList {
        if (methods.password.isSet) add(PASSWORD)
        for (provider in listOf(GOOGLE, APPLE)) {
            if (methods.identities.any { it.provider == provider && it.usable }) add(provider)
        }
    }

    /** `403 reauth_required`'s `details.methods`; null when the error has none (then [reauthMethodsOf] decides). */
    fun reauthMethodsFrom(details: JsonElement?): List<String>? {
        val list = (details as? JsonObject)?.get("methods") as? JsonArray ?: return null
        return list.mapNotNull { (it as? JsonPrimitive)?.takeIf { p -> p.isString }?.content }
    }

    /** What the re-authentication dialog offers on Android (password and Google; Apple is iOS only, §7). */
    data class ReauthChoices(val password: Boolean, val google: Boolean, val apple: Boolean) {
        /** Nothing this device can do: an account that proves itself with Apple only (the iPhone / iPad app can). */
        val appleOnly: Boolean get() = !password && !google && apple
        val none: Boolean get() = !password && !google
    }

    fun choices(methods: List<String>): ReauthChoices =
        ReauthChoices(password = PASSWORD in methods, google = GOOGLE in methods, apple = APPLE in methods)

    /**
     * A change of the methods ([SignInChange]) either goes now, or waits for the re-authentication: the window is closed
     * (or never opened on this session). Removing the password is proved by the password itself, never by the window.
     */
    sealed interface Step {
        data object Go : Step
        data class Reauth(val choices: ReauthChoices) : Step
    }

    fun next(change: SignInChange, methods: SignInMethodsOut, now: Instant = Instant.now()): Step = when {
        change is SignInChange.RemovePassword -> Step.Go
        reauthOpen(methods.reauthUntil, now) -> Step.Go
        else -> Step.Reauth(choices(reauthMethodsOf(methods)))
    }

    /** A failed change: `403 reauth_required` asks for the re-authentication (its own methods first), anything else is shown. */
    fun reauthAfter(error: Throwable, methods: SignInMethodsOut?): ReauthChoices? {
        val api = error as? ApiException.Api ?: return null
        if (api.status != 403 || api.code != "reauth_required") return null
        val named = reauthMethodsFrom(api.details) ?: methods?.let(::reauthMethodsOf) ?: emptyList()
        return choices(named)
    }

    /**
     * 「組織の Google だけの人」 (§9.3): every usable way in is an organisation's Google account (lost on graduation): the
     * screen suggests adding a personal Google account or a password.
     */
    fun organizationOnly(methods: SignInMethodsOut): Boolean {
        if (methods.password.isSet) return false
        val usable = methods.identities.filter { it.usable }
        return usable.isNotEmpty() && usable.all { it.provider == GOOGLE && it.kind == "organization" }
    }

    /**
     * 「Google アカウントを連携」: Google is on and takes some account one could add (personal ones, or an organisation's
     * domain). A server before M214 never gets here (its list is a 404).
     */
    fun canLinkGoogle(google: ProviderMethod?): Boolean =
        google != null && google.enabled && (google.acceptsPersonal || google.domains.any { it.isNotBlank() })

    fun hasApple(methods: SignInMethodsOut?): Boolean = methods?.identities?.any { it.provider == APPLE } == true

    /** Google first, then Apple; each oldest first (the order they were linked). */
    fun ordered(identities: List<IdentityOut>): List<IdentityOut> =
        identities.sortedWith(compareBy<IdentityOut> { if (it.provider == GOOGLE) 0 else if (it.provider == APPLE) 1 else 2 }.thenBy { it.createdAt ?: "" })

    /** 「Google」「Apple」 (Google's and Apple's own names; another provider by its code). */
    fun providerName(provider: String): String = when (provider) {
        GOOGLE -> "Google"
        APPLE -> "Apple"
        else -> provider
    }

    /** The address of a linked account: Apple's 「メールを非公開」 one reads 「非公開のアドレス」, none 「アドレスなし」. */
    fun addressOf(email: String?, isPrivate: Boolean): String = when {
        isPrivate -> L10n.str(R.string.sign_in_private_address)
        email.isNullOrBlank() -> L10n.str(R.string.sign_in_no_address)
        else -> email
    }

    /** 「Google（taro@gmail.com）」, as the invite and the notices say it. */
    fun accountLabel(provider: String, email: String?, isPrivate: Boolean): String =
        L10n.str(R.string.sign_in_provider_with_address, providerName(provider), addressOf(email, isPrivate))

    /** The kind of a Google account: 「組織」 / 「個人」 (Apple has no kinds). */
    fun kindLabel(identity: IdentityOut): String? = when {
        identity.provider != GOOGLE -> null
        identity.kind == "organization" -> L10n.str(R.string.sign_in_kind_organization)
        else -> L10n.str(R.string.sign_in_kind_personal)
    }

    private fun parse(iso: String?): Instant? = iso?.let { raw ->
        runCatching { OffsetDateTime.parse(raw).toInstant() }.getOrNull() ?: runCatching { Instant.parse(raw) }.getOrNull()
    }
}

/** A line 「ログイン方法」 shows after a change: a confirmation, or a failure (in the error colour). */
data class SignInNote(val text: String, val failure: Boolean = false)

/** A change in 「ログイン方法」 that may have to wait for the re-authentication (held in memory only). */
sealed interface SignInChange {
    data object LinkGoogle : SignInChange
    data class Unlink(val identity: IdentityOut) : SignInChange

    /** An account without a password sets one. */
    class SetPassword(val password: String) : SignInChange {
        override fun toString(): String = "SetPassword(…)"
    }

    /** Proved by the password itself (and the code): never waits for the window. */
    data object RemovePassword : SignInChange
}

/**
 * M217 (docs/SIGN_IN.md §9.2): the claim ticket of Google the invite's form waits on, with whom it proves
 * (`ticket-info`). In memory only: the ticket is good for 10 minutes and once ([fresh] leaves a minute for the request).
 */
data class InviteClaim(
    val serverUrl: String,
    val token: String,
    val ticket: String,
    val verifier: String,
    val info: TicketInfoOut,
    val receivedAt: Long,
) {
    val secret: InviteSecret get() = InviteSecret.Claim(ticket, verifier)

    fun fresh(now: Long): Boolean = now - receivedAt in 0..<USABLE_MS

    /** Whom the ticket proves: 「Google（taro@gmail.com）」. */
    val label: String get() = SignInMethods.accountLabel(info.provider, info.email, info.isPrivateEmail)

    override fun toString(): String = "InviteClaim($serverUrl, …)"

    companion object {
        /** The server keeps a claim ticket 10 minutes; one minute less here (the form's request still has to arrive). */
        const val USABLE_MS = 9 * 60 * 1000L

        /**
         * After a failed join or recovery with the claim: whether the same ticket may be sent again. The server spends
         * it on first use, even when what follows fails (§5.5); only a request that surely never reached the handler
         * keeps it (no connection, rate limited, a malformed form). Any other failure starts again from Google.
         */
        fun keepsTicket(error: Throwable): Boolean = when (error) {
            is ApiException.Network -> true
            is ApiException.Api -> error.status == 429 || error.code == "validation_error"
            else -> false
        }
    }
}
