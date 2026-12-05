"""Google sign-in endpoints (M48, docs/SSO.md §3). None needs a login: the state cookie, the
ticket and the app's verifier stand in for it.

M214 (docs/SIGN_IN.md §5): Sign in with Apple's nonce and verification, claim tickets'
`ticket-info`, the re-authentication, and 「ログイン方法」 (the person's and the administrator's).
"""

import html
import json
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse

from app import i18n
from app.core.db import Db
from app.core.errors import not_found, rate_limited
from app.core.ratelimit import RateLimiter
from app.modules.auth import web_session
from app.modules.auth.deps import CurrentSession, CurrentUser, UsersManager
from app.modules.auth.schemas import TokenResponse
from app.modules.sso import claims as claim_tickets
from app.modules.sso import config as sign_in
from app.modules.sso import methods, service
from app.modules.sso.apple import AppleIdTokens
from app.modules.sso.oidc import OIDCProvider
from app.modules.sso.schemas import (
    CHALLENGE_PATTERN,
    AppleMethod,
    AppleNonceOut,
    AppleNonceRequest,
    AppleVerifyRequest,
    AuthMethodsOut,
    PasswordRemove,
    ProviderMethod,
    ReauthOut,
    ReauthRequest,
    SignInMethodsOut,
    SsoClaim,
    SsoExchange,
    SsoPlatform,
    SsoPurpose,
    TicketInfoOut,
    TicketOut,
)
from app.modules.users import service as users

router = APIRouter(tags=["auth"])


def _client_ip(request: Request) -> str | None:
    return request.client.host[:45] if request.client else None


def _throttle(request: Request) -> None:
    limiter: RateLimiter = request.app.state.limiters["sso"]
    key = _client_ip(request) or "unknown"
    if not limiter.try_acquire(key):
        raise rate_limited(limiter.retry_after_seconds(key))


def _limit(request: Request, name: str, key: str) -> None:
    limiter: RateLimiter = request.app.state.limiters[name]
    if not limiter.try_acquire(key):
        raise rate_limited(limiter.retry_after_seconds(key))


def _google(request: Request) -> OIDCProvider:
    provider: OIDCProvider | None = request.app.state.sso_google
    if provider is None:
        raise not_found("sso_disabled", "Google sign-in is not enabled on this server")
    return provider


def _config(request: Request) -> sign_in.SignInConfig:
    return sign_in.from_state(request.app.state)


def _apple(request: Request) -> sign_in.SignInConfig:
    config = _config(request)
    if not config.apple:
        raise not_found("apple_sign_in_disabled", "Sign in with Apple is not enabled here")
    return config


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"


@router.get("/auth/methods", response_model=AuthMethodsOut)
async def auth_methods(request: Request) -> AuthMethodsOut:
    """Which sign-in buttons the login screen shows, and whose accounts the Google button takes.
    M214: `google.personal` (personal Google accounts that were linked) and `apple` (iOS only)."""
    config = _config(request)
    apple = AppleMethod(enabled=config.apple)
    if not config.google:
        return AuthMethodsOut(google=ProviderMethod(enabled=False), apple=apple)
    return AuthMethodsOut(
        google=ProviderMethod(
            enabled=True,
            domains=config.domains,
            label=request.app.state.settings.sso_label,
            personal=config.personal(),
        ),
        apple=apple,
    )


@router.get(
    "/auth/sso/google/start",
    status_code=302,
    response_class=RedirectResponse,
    responses={302: {"description": "To Google's sign-in page"}},
)
async def sso_google_start(
    request: Request,
    db: Db,
    platform: SsoPlatform,
    challenge: Annotated[str, Query(pattern=CHALLENGE_PATTERN)],
    purpose: SsoPurpose = "login",
    apple_shown: Annotated[str | None, Query(max_length=8)] = None,
) -> RedirectResponse:
    """Opened in a browser by the app: `challenge` = base64url(SHA-256(verifier)) of a secret the
    app keeps until it uses the ticket. 404 sso_disabled when Google sign-in is off.

    M214: `purpose=claim` only proves which Google account signed in (for an invite, a recovery
    link, the settings or a re-authentication; SIGN_IN.md §5.2). `apple_shown=1`: the iOS app
    shows Sign in with Apple on the same screen (§8)."""
    provider = _google(request)
    _throttle(request)
    settings = request.app.state.settings
    url, state = await service.start(
        db,
        provider,
        settings,
        platform,
        challenge,
        purpose=purpose,
        apple_shown=apple_shown in ("1", "true"),
        personal=_config(request).personal_google,
    )
    response = RedirectResponse(url, status_code=302)
    _no_store(response)
    response.set_cookie(
        service.COOKIE,
        state,
        max_age=int(service.REQUEST_TTL.total_seconds()),
        path=service.COOKIE_PATH,
        httponly=True,
        secure=service.cookie_secure(settings),
        samesite="lax",  # sent on Google's top-level redirect back to the callback
    )
    return response


@router.get(
    "/auth/sso/google/callback",
    status_code=302,
    response_class=RedirectResponse,
    responses={
        302: {"description": "Back to the app with a ticket or sso_error"},
        200: {
            "description": "Desktop: a page that opens the app (chikuwachat://sso?…) and says the "
            "tab may be closed",
            "content": {"text/html": {}},
        },
    },
)
async def sso_google_callback(
    request: Request,
    db: Db,
    code: Annotated[str | None, Query(max_length=4096)] = None,
    state: Annotated[str | None, Query(max_length=256)] = None,
    error: Annotated[str | None, Query(max_length=256)] = None,
) -> Response:
    """Google's redirect. Web: `<PUBLIC_BASE_URL>/#sso_ticket=…` (or `#sso_error=`); the apps:
    `chikuwachat://sso?ticket=…` (or `?sso_error=`). The ticket is a login or a claim ticket, as
    the start asked."""
    provider = _google(request)
    _throttle(request)
    done = await service.complete(
        db,
        provider,
        request.app.state.settings,
        state=state,
        code=code,
        error=error,
        cookie=request.cookies.get(service.COOKIE),
        ip=_client_ip(request),
        config=_config(request),
    )
    # The desktop app is opened from the user's own browser: after a bare 302 to the custom scheme
    # the tab is left blank and looks like it is still loading. Answer with a short page that opens
    # the app and says the tab can be closed (iOS / Android close their browser view themselves).
    response: Response = (
        _desktop_return_page(done.location)
        if done.platform == "desktop" and done.location.startswith(service.NATIVE_RETURN)
        else RedirectResponse(done.location, status_code=302)
    )
    _no_store(response)
    response.headers["Referrer-Policy"] = "no-referrer"
    response.delete_cookie(
        service.COOKIE,
        path=service.COOKIE_PATH,
        httponly=True,
        secure=service.cookie_secure(request.app.state.settings),
        samesite="lax",
    )
    return response


@router.post("/auth/sso/exchange", response_model=TokenResponse)
async def sso_exchange(
    body: SsoExchange, request: Request, response: Response, db: Db
) -> TokenResponse:
    """The login ticket and the app's verifier → the same tokens as POST /auth/login (web: the
    refresh token moves into the cookie). 401 invalid_ticket; a ticket is spent by its first use.
    404 sso_disabled when neither Google nor Apple sign-in is on."""
    if not _config(request).external:
        raise not_found("sso_disabled", "Google sign-in is not enabled on this server")
    _throttle(request)
    _no_store(response)
    tokens = await service.exchange(
        db,
        body,
        request.app.state.settings,
        _client_ip(request),
        locale=i18n.from_accept_language(request.headers.get("accept-language")),
    )
    if web_session.is_web(body.device.platform):
        web_session.issue(response, request, tokens)
    return tokens


@router.post("/auth/sso/ticket-info", response_model=TicketInfoOut)
async def sso_ticket_info(
    body: SsoClaim, request: Request, response: Response, db: Db
) -> TicketInfoOut:
    """Which account an unspent claim ticket proves (the ticket stays usable): the invite screen's
    「Google（taro@gmail.com）で参加します」 and the display name's first value. 401
    invalid_ticket."""
    if not _config(request).external:
        raise not_found("sso_disabled", "Google sign-in is not enabled on this server")
    _throttle(request)
    _no_store(response)
    claim = await claim_tickets.peek(db, body.ticket, body.verifier)
    return TicketInfoOut(
        provider=claim.provider,  # type: ignore[arg-type]
        kind=claim.kind,  # type: ignore[arg-type]
        email=claim.email,
        is_private_email=claim.is_private_email,
        name=claim.name,
    )


@router.post("/auth/sso/apple/nonce", response_model=AppleNonceOut)
async def apple_nonce(
    body: AppleNonceRequest, request: Request, response: Response, db: Db
) -> AppleNonceOut:
    """M214 (docs/SIGN_IN.md §5.3): a nonce for Sign in with Apple (10 minutes, once). The app
    checks `iss` is the server it is connected to and hands Apple
    hex(SHA-256("taylis-apple-v1|" + iss + "|" + nonce)). 404 apple_sign_in_disabled."""
    _apple(request)
    _throttle(request)
    _no_store(response)
    return await service.apple_nonce(db, request.app.state.settings, body)


@router.post("/auth/sso/apple/verify", response_model=TicketOut)
async def apple_verify(
    body: AppleVerifyRequest, request: Request, response: Response, db: Db
) -> TicketOut:
    """Apple's ID token for the nonce → a login ticket (POST /auth/sso/exchange) or a claim
    ticket, as the nonce request asked. 401 apple_token_invalid (signature, issuer, audience,
    expiry, nonce), invalid_ticket (unknown, used or expired request), identity_not_linked (login:
    this Apple account is not linked here), account_disabled."""
    config = _apple(request)
    _throttle(request)
    _no_store(response)
    tokens: AppleIdTokens = request.app.state.sso_apple
    ticket = await service.apple_verify(
        db, tokens, request.app.state.settings, config, body, _client_ip(request)
    )
    return TicketOut(ticket=ticket)


@router.post("/auth/reauth", response_model=ReauthOut, name="auth:reauth")
async def reauth(
    body: ReauthRequest,
    user: CurrentUser,
    context: CurrentSession,
    request: Request,
    response: Response,
    db: Db,
) -> ReauthOut:
    """Prove who I am again on this session (the password and code, or a claim ticket of one of
    my external accounts): linking and unlinking sign-in methods are open for 10 minutes. 422
    invalid_password / totp_required / invalid_totp / invalid_ticket / identity_not_linked."""
    if body.password is not None:
        _limit(request, "login_account", user.username.lower())  # the login's guesses
    _no_store(response)
    return await methods.reauth(db, context, body, _config(request))


@router.get("/users/me/sign-in-methods", response_model=SignInMethodsOut)
async def my_sign_in_methods(
    user: CurrentUser, context: CurrentSession, request: Request, db: Db
) -> SignInMethodsOut:
    """My password and external accounts (「ログイン方法」), and until when this session may change
    them without proving who I am again."""
    return await methods.overview(db, user, _config(request), session=context.session)


@router.post("/users/me/identities", response_model=SignInMethodsOut, status_code=201)
async def link_identity(
    body: SsoClaim, user: CurrentUser, context: CurrentSession, request: Request, db: Db
) -> SignInMethodsOut:
    """Link the Google / Apple account a claim ticket proves. 403 reauth_required (with
    `details.methods`), 422 invalid_ticket, 409 identity_in_use / too_many_identities, 403
    domain_not_allowed (personal Google accounts are off here)."""
    _limit(request, "sign_in_methods", str(user.id))
    return await methods.link(db, context, body, _config(request))


@router.delete("/users/me/identities/{identity_id}", status_code=204)
async def unlink_identity(
    identity_id: UUID, user: CurrentUser, context: CurrentSession, request: Request, db: Db
) -> None:
    """Unlink one of my external accounts (Apple's grant itself is not revoked: SIGN_IN.md §6.3).
    An unlinked Google account is not linked again by its address at a later sign-in (that answers
    sso_error identity_not_linked) until I link it here again (SIGN_IN.md §5.4). 403
    reauth_required, 409 last_sign_in_method, 404 identity_not_found."""
    _limit(request, "sign_in_methods", str(user.id))
    await methods.unlink(db, context, identity_id, _config(request))


@router.delete("/users/me/password", status_code=204)
async def remove_password(
    body: PasswordRemove, user: CurrentUser, context: CurrentSession, request: Request, db: Db
) -> None:
    """Remove my password (two-factor authentication goes with it), proved by the password (and
    code). 409 last_sign_in_method / password_not_set, 422 invalid_password / totp_required /
    invalid_totp."""
    _limit(request, "login_account", user.username.lower())
    _limit(request, "sign_in_methods", str(user.id))
    await methods.remove_password(db, context, body, _config(request))


@router.get(
    "/admin/users/{user_id}/sign-in-methods", response_model=SignInMethodsOut, tags=["admin"]
)
async def admin_sign_in_methods(
    user_id: UUID, _: UsersManager, request: Request, db: Db
) -> SignInMethodsOut:
    """Someone's sign-in methods (administrators: their addresses are personal)."""
    person = await users.require_user(db, user_id)
    return await methods.overview(db, person, _config(request))


@router.delete("/admin/users/{user_id}/identities/{identity_id}", status_code=204, tags=["admin"])
async def admin_remove_identity(
    user_id: UUID, identity_id: UUID, actor: UsersManager, db: Db
) -> None:
    """Remove someone's external account, even the last one (the screen warns and suggests a
    recovery link). The person gets a DM; audited as admin.identity_removed. A removed Google
    account is not linked again by its address at its next sign-in (SIGN_IN.md §5.4): the person
    links it again from 「ログイン方法」 or a recovery link."""
    await methods.admin_remove(db, actor, user_id, identity_id)


def _desktop_return_page(location: str) -> HTMLResponse:
    """The page a desktop sign-in ends on: opens Taylis through the custom scheme (meta refresh and
    script, a button if both are blocked) and says the tab may be closed. The ticket is in the page
    only as the app link; the response is no-store with no referrer, like the redirect."""
    href = html.escape(location, quote=True)
    body = f"""<!doctype html>
<html lang="ja"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<meta http-equiv="refresh" content="0;url={href}">
<title>Taylis に戻ります</title>
<style>
body{{font-family:-apple-system,BlinkMacSystemFont,"Hiragino Sans","Noto Sans JP",
sans-serif;margin:0;display:flex;min-height:100vh;align-items:center;
justify-content:center;background:#f6f6f8;color:#1f1f24}}
margin:0;display:flex;min-height:100vh;align-items:center;justify-content:center;
background:#f6f6f8;color:#1f1f24}}
main{{text-align:center;padding:32px;max-width:420px}}
h1{{font-size:20px;margin:0 0 12px}}p{{color:#5c5c66;line-height:1.6;margin:0 0 20px}}
a{{display:inline-block;background:#5b5bd6;color:#fff;text-decoration:none;
padding:10px 18px;border-radius:10px}}
padding:10px 18px;border-radius:10px}}
@media (prefers-color-scheme:dark){{body{{background:#17171c;color:#ececf1}}p{{color:#a4a4b0}}}}
</style></head>
<body><main>
<h1>ログインしました</h1>
<p>Taylis に戻ります。このタブは閉じてかまいません。<br>
アプリが開かないときは、下のボタンを押してください。</p>
<a href="{href}">Taylis を開く</a>
</main>
<script>location.replace({json.dumps(location)});</script>
</body></html>"""
    return HTMLResponse(body, status_code=200)
