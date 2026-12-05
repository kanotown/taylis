"""Google sign-in (M48, docs/SSO.md): start → Google → callback → one-time ticket → tokens.

The browser is bound to the sign-in by the state cookie (login CSRF), Google's code by PKCE, the ID
token by the nonce, and the ticket to the app that started the sign-in by the app's own PKCE-like
verifier: a ticket read by another app (a custom URL scheme is not exclusive) cannot be exchanged.
States and tickets are single use: they are marked used and committed before any check can fail.

M214 (docs/SIGN_IN.md): an account is the organisation's (an allowed Workspace domain) or personal
(any other Google account, Apple). Personal accounts sign in only by the `sub` an invite, a
recovery link or the settings linked: never by address, never made by themselves. Sign in with
Apple (iOS) checks Apple's ID token against a nonce bound to this server's URL. A `claim` sign-in
links nothing here: it leaves a claim ticket that only proves the external account, and the API
that spends it (claims.py) does the linking.
"""

import base64
import hashlib
import hmac
import logging
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import NamedTuple
from urllib.parse import quote

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, unauthorized
from app.core.security import hash_token
from app.core.settings import Settings
from app.core.time import utcnow
from app.modules.admin import service as admin
from app.modules.admin.schemas import AdminUserCreate
from app.modules.audit import service as audit
from app.modules.auth import service as auth
from app.modules.auth.schemas import TokenResponse
from app.modules.groups import service as groups
from app.modules.groups.schemas import RESERVED_NAMES
from app.modules.sso import repository as repo
from app.modules.sso.apple import AppleIdTokens, nonce_for_apple
from app.modules.sso.config import SignInConfig
from app.modules.sso.models import SsoRequest, SsoTicket, UserIdentity
from app.modules.sso.oidc import OIDCClaims, OIDCError, OIDCProvider
from app.modules.sso.schemas import (
    AppleNonceOut,
    AppleNonceRequest,
    AppleVerifyRequest,
    SsoErrorCode,
    SsoExchange,
    SsoPlatform,
    SsoPurpose,
)
from app.modules.users import service as users
from app.modules.users.models import User

log = logging.getLogger("app.sso")

REQUEST_TTL = timedelta(minutes=10)
TICKET_TTL = timedelta(minutes=2)
# M214: a claim ticket waits while the invitee fills in the invite form (SIGN_IN.md §4).
CLAIM_TTL = timedelta(minutes=10)
NAME_MAX = 80
COOKIE = "chikuwa_sso"
COOKIE_PATH = "/api/v1/auth/sso"
NATIVE_RETURN = "chikuwachat://sso"
TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_-]{20,128}$")  # states and tickets (token_urlsafe)
_USERNAME_INVALID = re.compile(r"[^a-z0-9._-]+")


class SsoFailure(Exception):
    def __init__(self, code: SsoErrorCode) -> None:
        super().__init__(code)
        self.code: SsoErrorCode = code


def s256(value: str) -> str:
    """base64url(SHA-256(value)) without padding (RFC 7636 S256)."""
    digest = hashlib.sha256(value.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def callback_uri(settings: Settings) -> str:
    return f"{settings.public_base_url.rstrip('/')}/api/v1/auth/sso/google/callback"


def return_url(
    settings: Settings, platform: str, *, ticket: str | None = None, error: str | None = None
) -> str:
    """Where the browser goes back to (§3 step 6). The web page gets a fragment, which stays out of
    access logs and referrers; the apps get their custom scheme."""
    value = ticket if ticket is not None else error
    if platform == "web":
        key = "sso_ticket" if ticket is not None else "sso_error"
        return f"{settings.public_base_url.rstrip('/')}/#{key}={value}"
    key = "ticket" if ticket is not None else "sso_error"
    # `iss` (RFC 9207 style, 2026-11-16): which server issued the answer. The apps refuse a ticket
    # whose issuer is not the server they started the sign-in with, so a hostile server that
    # redirects its start to another server's cannot have that server's ticket sent to it.
    return f"{NATIVE_RETURN}?{key}={value}&iss={quote(issuer(settings), safe='')}"


def issuer(settings: Settings) -> str:
    """This server's public base URL as the apps compare it: no trailing slash."""
    return settings.public_base_url.rstrip("/")


class Completion(NamedTuple):
    """Where the callback sends the browser, and for which client (the router answers a desktop
    sign-in with a page instead of a bare redirect to the custom scheme)."""

    location: str
    platform: str


def cookie_secure(settings: Settings) -> bool:
    return settings.public_base_url.startswith("https://")


# --- start ---------------------------------------------------------------------------------


async def start(
    db: AsyncSession,
    provider: OIDCProvider,
    settings: Settings,
    platform: SsoPlatform,
    challenge: str,
    *,
    purpose: SsoPurpose = "login",
    apple_shown: bool = False,
    personal: bool = False,
) -> tuple[str, str]:
    """A new sign-in; returns Google's authorization URL and the state for the cookie.

    `apple_shown` (M214): the iOS app shows Sign in with Apple on the same screen (§8). `personal`:
    the server takes personal accounts, so Google's account chooser is not narrowed to a domain."""
    now = utcnow()
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    code_verifier = secrets.token_urlsafe(64)  # 86 characters, within RFC 7636's 43-128
    db.add(
        SsoRequest(
            state=state,
            nonce=nonce,
            code_verifier=code_verifier,
            challenge=challenge,
            platform=platform,
            provider="google",
            purpose=purpose,
            apple_shown=apple_shown,
            created_at=now,
            expires_at=now + REQUEST_TTL,
        )
    )
    await db.commit()
    domains = settings.sso_allowed_domains
    url = provider.authorize_url(
        state=state,
        nonce=nonce,
        code_challenge=s256(code_verifier),
        redirect_uri=callback_uri(settings),
        hd=domains[0] if len(domains) == 1 and not personal else None,
    )
    return url, state


# --- callback ------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Pending:
    nonce: str
    code_verifier: str
    challenge: str
    platform: str
    expires_at: datetime
    purpose: str = "login"
    apple_shown: bool = False


@dataclass(frozen=True)
class Account:
    """The external account a sign-in proved (Google's verified claims, or Apple's)."""

    provider: str
    subject: str
    email: str | None
    kind: str  # organization | personal
    hosted_domain: str | None
    is_private_email: bool
    name: str | None


async def complete(
    db: AsyncSession,
    provider: OIDCProvider,
    settings: Settings,
    *,
    state: str | None,
    code: str | None,
    error: str | None,
    cookie: str | None,
    ip: str | None,
    config: SignInConfig | None = None,
) -> Completion:
    """Google's return: the URL to send the browser to, with a ticket or an error code."""
    config = config or organisation_only(settings)
    row = await repo.get_request(db, state) if state and TOKEN_PATTERN.match(state) else None
    if row is None or row.provider != "google" or row.code_verifier is None:
        # Unknown state: nothing says which app started it, so the web page gets the error.
        log.info("sso sign-in refused", extra={"reason": "expired", "ip": ip})
        return Completion(return_url(settings, "web", error="expired"), "web")
    now = utcnow()
    pending = _Pending(
        row.nonce,
        row.code_verifier,
        row.challenge,
        row.platform,
        row.expires_at,
        row.purpose,
        row.apple_shown,
    )
    first_use = row.used_at is None
    if first_use:
        row.used_at = now
    await db.commit()  # used, whatever happens next
    try:
        if error:
            raise SsoFailure("cancelled" if error == "access_denied" else "provider_error")
        if not first_use or pending.expires_at <= now:
            raise SsoFailure("expired")
        # Login CSRF: the callback must come back to the browser that started (§1).
        if not cookie or not hmac.compare_digest(cookie.encode(), (state or "").encode()):
            raise SsoFailure("expired")
        if not code:
            raise SsoFailure("provider_error")
        try:
            claims = await provider.authenticate(
                code=code,
                code_verifier=pending.code_verifier,
                redirect_uri=callback_uri(settings),
            )
        except OIDCError as exc:
            log.warning("sso provider error: %s", exc, extra={"ip": ip})
            raise SsoFailure("provider_error") from exc
        account = _google_account(provider.name, claims, pending, config)
        if pending.purpose == "claim":
            # M214: who signed in, nothing more: no user is looked up, made or linked here.
            ticket = await _issue_claim(db, account, pending.challenge, pending.platform, now)
        else:
            ticket = await _issue_ticket(db, account, claims, pending, settings, now)
    except SsoFailure as failure:
        await db.rollback()
        log.info("sso sign-in refused", extra={"reason": failure.code, "ip": ip})
        return Completion(
            return_url(settings, pending.platform, error=failure.code), pending.platform
        )
    return Completion(return_url(settings, pending.platform, ticket=ticket), pending.platform)


def organisation_only(settings: Settings) -> SignInConfig:
    """M48's behaviour: organisation accounts only (a caller without the M214 configuration)."""
    return SignInConfig(
        google=True,
        domains=settings.sso_allowed_domains,
        personal_google=False,
        apple=False,
        apple_audiences=[],
    )


def _google_account(
    provider: str, claims: OIDCClaims, pending: _Pending, config: SignInConfig
) -> Account:
    """The checks every Google sign-in passes, and the kind of account (SIGN_IN.md §2)."""
    if not claims.nonce or not hmac.compare_digest(claims.nonce.encode(), pending.nonce.encode()):
        raise SsoFailure("provider_error")  # a replayed or substituted ID token
    if not claims.email or not claims.email_verified:
        raise SsoFailure("email_not_verified")
    # `hd` is set only for Workspace accounts; a consumer account at a Workspace domain's address
    # (possible for addresses the Workspace does not manage) has none: personal, never the
    # organisation's (and refused while the server takes no personal accounts).
    hosted = (claims.hosted_domain or "").lower()
    email_domain = claims.email.rsplit("@", 1)[-1].lower()
    if hosted and hosted in config.domains and email_domain == hosted:
        kind = "organization"
    elif config.personal_google:
        kind = "personal"
    else:
        raise SsoFailure("domain_not_allowed")
    return Account(
        provider=provider,
        subject=claims.subject,
        email=claims.email,
        kind=kind,
        hosted_domain=hosted or None,
        is_private_email=False,
        name=clean_name(claims.name),
    )


def clean_name(name: str | None) -> str | None:
    """A provider's (or the app's) name as a display name's first value: one line, 80 at most."""
    cleaned = " ".join((name or "").split())[:NAME_MAX]
    return cleaned or None


async def _issue_claim(
    db: AsyncSession, account: Account, challenge: str, platform: str, now: datetime
) -> str:
    """A claim ticket (10 minutes, once, bound to the app's verifier and platform), committed."""
    ticket = secrets.token_urlsafe(32)
    db.add(
        SsoTicket(
            ticket_hash=hash_token(ticket),
            user_id=None,
            challenge=challenge,
            platform=platform,
            provider=account.provider,
            purpose="claim",
            subject=account.subject,
            email=account.email,
            kind=account.kind,
            hosted_domain=account.hosted_domain,
            is_private_email=account.is_private_email,
            name=account.name,
            created_at=now,
            expires_at=now + CLAIM_TTL,
        )
    )
    await db.commit()
    return ticket


async def _store_login_ticket(
    db: AsyncSession, user: User, account: Account, challenge: str, platform: str, now: datetime
) -> str:
    """A login ticket for `user` (2 minutes, once), committed with the caller's changes."""
    ticket = secrets.token_urlsafe(32)
    db.add(
        SsoTicket(
            ticket_hash=hash_token(ticket),
            user_id=user.id,
            challenge=challenge,
            platform=platform,
            provider=account.provider,
            purpose="login",
            kind=account.kind,
            created_at=now,
            expires_at=now + TICKET_TTL,
        )
    )
    await db.commit()
    return ticket


async def _issue_ticket(
    db: AsyncSession,
    account: Account,
    claims: OIDCClaims,
    pending: _Pending,
    settings: Settings,
    now: datetime,
) -> str:
    """Find (or link, or make) the user and store a ticket for them, committed. A concurrent first
    sign-in of the same person (or of two people deriving one username) is retried once."""
    for attempt in range(2):
        try:
            user = await _resolve_user(db, account, claims, pending, settings, now)
            return await _store_login_ticket(
                db, user, account, pending.challenge, pending.platform, now
            )
        except (IntegrityError, AppError) as exc:
            await db.rollback()
            if isinstance(exc, AppError) and exc.status != 409:
                raise
            if attempt == 1:
                log.warning("sso account could not be created: %s", type(exc).__name__)
                raise SsoFailure("provider_error") from exc
    raise AssertionError("unreachable")


async def _linked_user(
    db: AsyncSession, identity: UserIdentity, account: Account, now: datetime
) -> User:
    """The person an external account is linked to (SIGN_IN.md §5.4 1), the link's record brought
    up to date. Raises account_disabled for a deactivated person or a bot."""
    user = await users.get_user(db, identity.user_id, for_update=True)
    if user is None or not user.is_active or user.role == "bot":
        raise SsoFailure("account_disabled")
    identity.last_login_at = now
    if account.provider == "google":
        # The same `sub` may have gained or lost its Workspace (SIGN_IN.md §5.4).
        identity.kind = account.kind
        identity.hosted_domain = account.hosted_domain
    return user


async def _resolve_user(
    db: AsyncSession,
    account: Account,
    claims: OIDCClaims,
    pending: _Pending,
    settings: Settings,
    now: datetime,
) -> User:
    """§4 (SIGN_IN.md §5.4): the linked account; for an organisation's account the account with
    that address (unless the person or an administrator unlinked this account from it: review
    v0.1.105-main, identity_not_linked), else a new one (option B); a personal account only when
    linked."""
    assert claims.email is not None
    if account.kind == "personal" and pending.platform == "ios" and not pending.apple_shown:
        # App Store guideline 4.8 (SIGN_IN.md §8): an iOS app that does not offer Sign in with
        # Apple never lets a personal social account in.
        raise SsoFailure("app_update_required")
    identity = await repo.get_identity(db, account.provider, account.subject)
    if identity is not None:
        return await _linked_user(db, identity, account, now)
    if account.kind == "personal":
        # Never by address, never made by itself: an invite or the settings link it (§1).
        raise SsoFailure("identity_not_linked")
    provider = account.provider
    user = await repo.get_user_by_email(db, claims.email)
    if user is not None:
        if not user.is_active or user.role == "bot":
            raise SsoFailure("account_disabled")
        if await repo.link_excluded(db, user.id, provider, account.subject, claims.email):
            # Review v0.1.105-main: the person or an administrator unlinked this account; it
            # stays unlinked until it is linked explicitly (「ログイン方法」, a recovery link).
            raise SsoFailure("identity_not_linked")
        await _link(db, user, account, now)
        if user.must_change_password:
            # The administrator's temporary password was never the person's own: Google replaces
            # it, rather than the app asking them to change a password they were never told.
            user.password_hash = None
            user.must_change_password = False
            user.updated_at = now
        await audit.record_in_tx(
            db,
            actor_id=user.id,
            action="auth.sso_linked",
            target_type="user",
            target_id=user.id,
            details={"provider": provider, "email": claims.email},
        )
        return user
    if not settings.sso_auto_provision:
        raise SsoFailure("not_registered")
    username = await _free_username(db, claims.email)
    user = await admin.create_user_in_tx(
        db,
        AdminUserCreate(
            username=username,
            display_name=(claims.name or "").strip()[:80] or username,
            email=claims.email.lower(),
            role="member",
        ),
        password_hash=None,
        must_change_password=False,
        actor_id=None,
        details={"via": "sso", "provider": provider},
        # M90: the administrator's default channels; SSO_DEFAULT_CHANNELS only while those were
        # never set (deprecated).
        legacy_default_channels=settings.sso_default_channel_names,
    )
    await _link(db, user, account, now)
    return user


async def _link(db: AsyncSession, user: User, account: Account, now: datetime) -> None:
    db.add(
        UserIdentity(
            user_id=user.id,
            provider=account.provider,
            subject=account.subject,
            email=account.email,
            kind=account.kind,
            hosted_domain=account.hosted_domain,
            is_private_email=account.is_private_email,
            linked_via="sso",
            created_at=now,
            last_login_at=now,
        )
    )
    await db.flush()


def username_base(email: str) -> str:
    """The part before @, in the characters a username allows (USERNAME_PATTERN), 3-32 long."""
    local = email.split("@", 1)[0].lower()
    base = _USERNAME_INVALID.sub("-", local).strip("-")
    if len(base) < 3:
        base = f"{base}-user" if base else "user"
    return base[:32]


async def _free_username(db: AsyncSession, email: str) -> str:
    base = username_base(email)
    for n in range(1, 1000):
        suffix = "" if n == 1 else f"-{n}"
        candidate = base[: 32 - len(suffix)] + suffix
        if candidate in RESERVED_NAMES:  # @here, @channel …
            continue
        if not await repo.username_taken(db, candidate) and not await groups.name_in_use(
            db, candidate
        ):
            return candidate
    raise SsoFailure("provider_error")


# --- exchange ------------------------------------------------------------------------------


def _invalid_ticket() -> AppError:
    return unauthorized("invalid_ticket", "Invalid or expired sign-in ticket")


async def exchange(
    db: AsyncSession,
    data: SsoExchange,
    settings: Settings,
    ip: str | None,
    *,
    locale: str | None = None,
) -> TokenResponse:
    """The login ticket and the verifier of the app that started the sign-in → a session (§3).
    A claim ticket is refused like any wrong ticket (SIGN_IN.md §5.5)."""
    if not TOKEN_PATTERN.match(data.ticket):
        raise _invalid_ticket()
    row = await repo.get_ticket(db, hash_token(data.ticket))
    if row is None:
        raise _invalid_ticket()
    now = utcnow()
    first_use = row.used_at is None
    if first_use:
        row.used_at = now
    user_id = row.user_id
    challenge, platform, expires_at = row.challenge, row.platform, row.expires_at
    purpose, provider, kind = row.purpose, row.provider, row.kind
    await db.commit()  # one attempt per ticket, successful or not
    if (
        not first_use
        or purpose != "login"
        or user_id is None
        or expires_at <= now
        or not hmac.compare_digest(challenge.encode(), s256(data.verifier).encode())
        or platform != data.device.platform
    ):
        log.info("sso ticket refused", extra={"ip": ip})
        raise _invalid_ticket()
    user = await users.get_user(db, user_id, for_update=True)
    if user is None or not user.is_active or user.role == "bot":
        raise unauthorized("account_disabled", "Account disabled")
    # No second factor here: Google's (Apple's) own 2-step verification covers these (§4).
    await audit.record_in_tx(
        db,
        actor_id=user.id,
        action="auth.sso_login",
        target_type="user",
        target_id=user.id,
        details={"platform": platform, "provider": provider, "kind": kind},
    )
    return await auth.open_session(
        db, user, data.device, settings, ip, now, locale=locale, auth_method=provider
    )


# --- Sign in with Apple (M214, docs/SIGN_IN.md §5.3) ----------------------------------------


async def apple_nonce(
    db: AsyncSession, settings: Settings, data: AppleNonceRequest
) -> AppleNonceOut:
    """A request (10 minutes, once) whose nonce the app hands Apple bound to this server's URL.
    No cookie: nothing passes through a browser."""
    now = utcnow()
    request_id = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    db.add(
        SsoRequest(
            state=request_id,
            nonce=nonce,
            code_verifier=None,
            challenge=data.challenge,
            platform=data.platform,
            provider="apple",
            purpose=data.purpose,
            apple_shown=True,
            created_at=now,
            expires_at=now + REQUEST_TTL,
        )
    )
    await db.commit()
    return AppleNonceOut(
        request_id=request_id,
        nonce=nonce,
        iss=issuer(settings),
        expires_in=int(REQUEST_TTL.total_seconds()),
    )


def _apple_token_invalid() -> AppError:
    return unauthorized("apple_token_invalid", "The Apple sign-in could not be verified")


async def apple_verify(
    db: AsyncSession,
    tokens: AppleIdTokens,
    settings: Settings,
    config: SignInConfig,
    data: AppleVerifyRequest,
    ip: str | None,
) -> str:
    """Apple's ID token for a nonce request → a login or claim ticket (as the request asked).
    The request is spent (committed) before the token is checked, like the Google callback."""
    valid_id = TOKEN_PATTERN.match(data.request_id) is not None
    row = await repo.get_request(db, data.request_id) if valid_id else None
    if row is None or row.provider != "apple":
        raise _invalid_ticket()
    now = utcnow()
    first_use = row.used_at is None
    if first_use:
        row.used_at = now
    nonce, challenge, platform = row.nonce, row.challenge, row.platform
    purpose, expires_at = row.purpose, row.expires_at
    await db.commit()
    if not first_use or expires_at <= now:
        raise _invalid_ticket()
    try:
        claims = await tokens.verify(data.identity_token, audiences=config.apple_audiences)
    except OIDCError as exc:
        log.info("apple sign-in refused: %s", exc, extra={"ip": ip})
        raise _apple_token_invalid() from exc
    expected = nonce_for_apple(issuer(settings), nonce)
    if not claims.nonce or not hmac.compare_digest(claims.nonce.encode(), expected.encode()):
        # Another server's nonce (a hostile server relaying it), or a replayed token (§5.3).
        log.info("apple sign-in refused: nonce", extra={"ip": ip})
        raise _apple_token_invalid()
    account = Account(
        provider="apple",
        subject=claims.subject,
        email=claims.email,
        kind="personal",
        hosted_domain=None,
        is_private_email=claims.is_private_email,
        name=clean_name(data.full_name),
    )
    if purpose == "claim":
        return await _issue_claim(db, account, challenge, platform, now)
    identity = await repo.get_identity(db, "apple", claims.subject)
    if identity is None:
        await db.rollback()
        raise unauthorized(
            "identity_not_linked", "This Apple account is not linked to an account here"
        )
    try:
        user = await _linked_user(db, identity, account, now)
    except SsoFailure as failure:
        await db.rollback()
        raise unauthorized("account_disabled", "Account disabled") from failure
    return await _store_login_ticket(db, user, account, challenge, platform, now)


async def purge_expired(db: AsyncSession, now: datetime) -> int:
    """The hourly sweep (app.main); the caller commits."""
    return await repo.purge_expired(db, now)
