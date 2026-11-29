"""The OAuth protocol endpoints of the MCP server (M195-2, docs/MCP.md §11.2). Outside /api/v1 and
the OpenAPI document: AI clients reach them by discovery, not by the app's API.

* /.well-known/oauth-protected-resource (and …/mcp, RFC 9728 §3.1 for the /mcp resource): the
  resource (this server's /mcp) and its authorization server (this server).
* /.well-known/oauth-authorization-server (RFC 8414): the endpoints and what they support.
* GET /oauth/authorize: checks the request and sends the browser to the consent page.
* POST /oauth/token: the code (with PKCE) or a refresh token for tokens (form-encoded).
* POST /oauth/register: Dynamic Client Registration (RFC 7591, JSON).
* POST /oauth/revoke: token revocation (RFC 7009).

Answers are OAuth's own shapes ({"error", "error_description"}), not the app's error JSON.
"""

import html
import json
import logging
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from app.core.db import Db
from app.core.settings import Settings
from app.core.time import utcnow
from app.modules.mcp import oauth
from app.modules.messages.router import public_base_url
from app.modules.workspace import service as workspace

log = logging.getLogger("app.mcp.oauth")
router = APIRouter(tags=["mcp"], include_in_schema=False)

_NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}
# Discovery documents change only with the server's settings: clients may keep them a while.
_DISCOVERY = {"Cache-Control": "public, max-age=300"}
MAX_REGISTRATION_BYTES = 16 * 1024
MAX_FORM_BYTES = 16 * 1024
# The web client's consent page (apps/desktop src/ui/routes.ts): /connect/<request id>.
CONSENT_PATH = "/connect"


def _client_ip(request: Request) -> str:
    return (request.client.host[:45] if request.client else None) or "unknown"


def _oauth_error(exc: oauth.OAuthError) -> JSONResponse:
    headers = dict(_NO_STORE)
    if exc.status == 401:
        headers["WWW-Authenticate"] = 'Bearer error="invalid_client"'
    return JSONResponse(exc.body(), status_code=exc.status, headers=headers)


def _slow_down(request: Request, limiter_name: str) -> JSONResponse | None:
    limiter = request.app.state.limiters[limiter_name]
    ip = _client_ip(request)
    if limiter.try_acquire(ip):
        return None
    retry = limiter.retry_after_seconds(ip)
    return JSONResponse(
        {"error": "slow_down", "error_description": "Too many requests; try again later"},
        status_code=429,
        headers={**_NO_STORE, "Retry-After": str(retry)},
    )


# --- discovery ---------------------------------------------------------------------------------


@router.get("/.well-known/oauth-protected-resource")
@router.get("/.well-known/oauth-protected-resource/mcp")
async def protected_resource(request: Request) -> JSONResponse:
    """RFC 9728: the MCP endpoint is protected by this server's own authorization server. The
    scopes are the two a connection can have (the consent page lets the person narrow them)."""
    settings: Settings = request.app.state.settings
    base = public_base_url(request)
    return JSONResponse(
        {
            "resource": oauth.resource_for(base),
            "authorization_servers": [oauth.issuer(base)],
            "scopes_supported": list(oauth.SCOPES),
            "bearer_methods_supported": ["header"],
            "resource_name": f"Taylis ({settings.workspace_display_name})",
        },
        headers=_DISCOVERY,
    )


@router.get("/.well-known/oauth-authorization-server")
async def authorization_server(request: Request) -> JSONResponse:
    """RFC 8414. Public clients only (token_endpoint_auth_methods_supported: none) with PKCE S256;
    a Client ID Metadata Document or Dynamic Client Registration; `iss` in every answer of the
    authorization endpoint (RFC 9207). claude.ai picks CIMD when it sees both
    client_id_metadata_document_supported and `none`."""
    base = oauth.issuer(public_base_url(request))
    return JSONResponse(
        {
            "issuer": base,
            "authorization_endpoint": f"{base}/oauth/authorize",
            "token_endpoint": f"{base}/oauth/token",
            "registration_endpoint": f"{base}/oauth/register",
            "revocation_endpoint": f"{base}/oauth/revoke",
            "scopes_supported": list(oauth.SCOPES),
            "response_types_supported": ["code"],
            "response_modes_supported": ["query"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "token_endpoint_auth_methods_supported": ["none"],
            "revocation_endpoint_auth_methods_supported": ["none"],
            "code_challenge_methods_supported": ["S256"],
            "client_id_metadata_document_supported": True,
            "authorization_response_iss_parameter_supported": True,
        },
        headers=_DISCOVERY,
    )


# --- the authorization endpoint ----------------------------------------------------------------

_PAGE = """<!doctype html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>Taylis</title>
<style>
body {{ font-family: system-ui, sans-serif; margin: 0; display: grid; place-items: center;
       min-height: 100vh; background: #f6f7fb; color: #1f2333; }}
main {{ max-width: 30rem; padding: 2rem; }}
h1 {{ font-size: 1.15rem; margin: 0 0 .75rem; }}
p {{ margin: .4rem 0; line-height: 1.6; }}
.en {{ color: #5b6172; }}
</style>
</head>
<body>
<main>
<h1>AI アプリと接続できません</h1>
<p>{ja}</p>
<p class="en" lang="en">{en}</p>
</main>
</body>
</html>
"""
_PAGE_HEADERS = {
    **_NO_STORE,
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; "
    "frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
}


def _page(status: int, ja: str, en: str) -> HTMLResponse:
    return HTMLResponse(
        _PAGE.format(ja=html.escape(ja), en=html.escape(en)),
        status_code=status,
        headers=_PAGE_HEADERS,
    )


_PARAMS = (
    "client_id",
    "redirect_uri",
    "response_type",
    "code_challenge",
    "code_challenge_method",
    "state",
    "scope",
    "resource",
)


@router.get("/oauth/authorize")
async def authorize(request: Request, db: Db) -> Response:
    """The browser comes here from the AI app. A request that checks out is kept and the browser
    goes on to the consent page (/connect/<id>), where the person signs in if needed."""
    limiter = request.app.state.limiters["mcp_oauth_authorize"]
    if not limiter.try_acquire(_client_ip(request)):
        return _page(
            429,
            "試行が多すぎます。少し待ってからやり直してください。",
            "Too many attempts. Wait a moment and try again.",
        )
    query = request.query_params
    if any(len(query.getlist(name)) > 1 for name in _PARAMS):
        return _page(
            400,
            "接続を始められません。AI アプリの設定を確かめて、もう一度やり直してください。",
            "A parameter was sent more than once.",
        )
    params = oauth.AuthorizeParams(**{name: query.get(name) for name in _PARAMS})
    try:
        request_id = await oauth.start_authorization(
            db,
            params,
            base_url=public_base_url(request),
            settings=request.app.state.settings,
            fetcher=request.app.state.cimd_fetcher,
            now=utcnow(),
        )
    except oauth.AuthorizePageError as exc:
        return _page(exc.status, exc.message_ja, exc.message_en)
    except oauth.AuthorizeRedirectError as exc:
        return RedirectResponse(exc.redirect_to, status_code=302, headers=_NO_STORE)
    return RedirectResponse(f"{CONSENT_PATH}/{request_id}", status_code=302, headers=_NO_STORE)


# --- the token, registration and revocation endpoints ------------------------------------------


async def _form(request: Request) -> dict[str, str]:
    """RFC 6749 §3.2: application/x-www-form-urlencoded, each parameter at most once."""
    content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if content_type != "application/x-www-form-urlencoded":
        raise oauth.OAuthError(
            "invalid_request", "Send the request as application/x-www-form-urlencoded"
        )
    body = await request.body()
    if len(body) > MAX_FORM_BYTES:
        raise oauth.OAuthError("invalid_request", "The request is too large")
    form = await request.form()
    values: dict[str, str] = {}
    for key in form:
        items = form.getlist(key)
        if len(items) > 1:
            raise oauth.OAuthError("invalid_request", f"{key} was sent more than once")
        if isinstance(items[0], str):
            values[key] = items[0]
    return values


@router.post("/oauth/token")
async def token(request: Request, db: Db) -> JSONResponse:
    if (slow := _slow_down(request, "mcp_oauth_token")) is not None:
        return slow
    settings: Settings = request.app.state.settings
    try:
        form = await _form(request)
        grant_type = form.get("grant_type")
        if grant_type == "authorization_code":
            body = await oauth.exchange_code(db, form, settings=settings, now=utcnow())
        elif grant_type == "refresh_token":
            body = await oauth.refresh(db, form, settings=settings, now=utcnow())
        else:
            raise oauth.OAuthError(
                "unsupported_grant_type", "Use authorization_code or refresh_token"
            )
    except oauth.OAuthError as exc:
        log.info("oauth token refused", extra={"error": exc.error, "reason": exc.description})
        return _oauth_error(exc)
    return JSONResponse(body, headers=_NO_STORE)


@router.post("/oauth/register")
async def register(request: Request, db: Db) -> JSONResponse:
    """Open to anyone (an AI app registers before anyone signs in), so slowed per address and
    cleaned up: a registration nobody connects with goes after 30 days."""
    if (slow := _slow_down(request, "mcp_oauth_register")) is not None:
        return slow
    enabled, _ = await workspace.mcp_switches(db)
    if not enabled:
        return _oauth_error(
            oauth.OAuthError("access_denied", "MCP is turned off on this server", status=403)
        )
    raw = await request.body()
    try:
        if len(raw) > MAX_REGISTRATION_BYTES:
            raise oauth.OAuthError("invalid_client_metadata", "The registration is too large")
        try:
            body: Any = json.loads(raw)
        except (ValueError, UnicodeDecodeError) as exc:
            raise oauth.OAuthError("invalid_client_metadata", "Send the client as JSON") from exc
        answer = await oauth.register_client(db, body, request.app.state.settings, utcnow())
    except oauth.OAuthError as exc:
        log.info("oauth registration refused", extra={"error": exc.error})
        return _oauth_error(exc)
    return JSONResponse(answer, status_code=201, headers=_NO_STORE)


@router.post("/oauth/revoke")
async def revoke(request: Request, db: Db) -> Response:
    if (slow := _slow_down(request, "mcp_oauth_token")) is not None:
        return slow
    try:
        form = await _form(request)
        await oauth.revoke_token(db, form, utcnow())
    except oauth.OAuthError as exc:
        return _oauth_error(exc)
    return Response(status_code=200, headers=_NO_STORE)
