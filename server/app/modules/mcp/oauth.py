"""OAuth for the MCP endpoint (M195-2, docs/MCP.md §11): this server is its own authorization
server.

An AI app (claude.ai's custom connector, Claude Code) gets a token for a person by the authorization
code flow with PKCE (S256 only), bound to this server's MCP URL (RFC 8707) and to a scope (mcp:read,
mcp:write = the personal tokens' read / read_write):

1. The client is a Client ID Metadata Document (its client_id is an https URL, fetched safely,
   cimd.py) or registered at /oauth/register (RFC 7591). Both are public clients.
2. /oauth/authorize checks the client and its redirect URI, keeps the request (`mcp_oauth_requests`)
   and sends the browser to the web client's consent page (/connect/<id>), where the person signs
   in as usual and approves (read and write, or read only) or denies (the consent API below).
3. Approval makes a one-time code (2 minutes, SHA-256 only) bound to the client, the redirect URI,
   the PKCE challenge, the resource, the scope and the person.
4. /oauth/token exchanges it for an access token (`tla_`, 1 hour) and a refresh token (`tlr_`,
   90 days, rotated at each use, a reuse revokes the connection). Both are kept as SHA-256 only
   (`mcp_oauth_tokens`); the connection is a `mcp_tokens` row of kind 'oauth', listed in the
   settings and revoked by the same events as the personal tokens.
"""

import base64
import hashlib
import hmac
import json
import logging
import re
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlencode, urlsplit, urlunsplit

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, conflict, forbidden, not_found
from app.core.security import hash_token
from app.core.settings import Settings
from app.modules.audit import service as audit
from app.modules.mcp import cimd
from app.modules.mcp.models import McpOAuthClient, McpOAuthRequest, McpOAuthToken, McpToken
from app.modules.mcp.schemas import McpOAuthClientOut, McpOAuthRequestOut
from app.modules.mcp.tokens import ACCESS_PREFIX, REFRESH_PREFIX, client_host, may_use
from app.modules.users.models import User
from app.modules.workspace import service as workspace

log = logging.getLogger("app.mcp.oauth")

CLIENT_PREFIX = "tlc_"
SCOPE_READ = "mcp:read"
SCOPE_WRITE = "mcp:write"
SCOPES = (SCOPE_READ, SCOPE_WRITE)
# Clients add it to get a refresh token; every connection gets one, so it is accepted and ignored.
IGNORED_SCOPES = {"offline_access"}

REQUEST_TTL = timedelta(minutes=10)  # to answer on the consent page
CODE_TTL = timedelta(minutes=2)
# A retried refresh (the answer was lost) within this is answered again instead of being taken
# for a stolen token, as the sessions do (SECURITY.md §2.3).
REFRESH_GRACE = timedelta(seconds=30)
REQUEST_KEEP = timedelta(days=1)
UNUSED_CLIENT_KEEP = timedelta(days=30)
MAX_UNUSED_CLIENTS = 500
CIMD_MIN_CACHE = 5 * 60
CIMD_MAX_CACHE = 24 * 60 * 60
CIMD_DEFAULT_CACHE = 60 * 60
MAX_URI_LENGTH = 512
MAX_REDIRECT_URIS = 10
MAX_STATE_LENGTH = 1024
NAME_MAX = 80

_CHALLENGE = re.compile(r"^[A-Za-z0-9_-]{43}$")
_VERIFIER = re.compile(r"^[A-Za-z0-9._~-]{43,128}$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_LOOPBACK_HOSTS = ("localhost", "127.0.0.1", "::1")


class OAuthError(Exception):
    """An OAuth error answer (RFC 6749 §5.2, RFC 7591 §3.2.2, RFC 7009 §2.2.1)."""

    def __init__(self, error: str, description: str, status: int = 400) -> None:
        super().__init__(description)
        self.error = error
        self.description = description
        self.status = status

    def body(self) -> dict[str, str]:
        return {"error": self.error, "error_description": self.description}


class AuthorizePageError(Exception):
    """/oauth/authorize cannot send the browser back (the client or its redirect URI is not
    trusted, or MCP is off): the server shows a page instead (RFC 6749 §4.1.2.1)."""

    def __init__(self, status: int, message_ja: str, message_en: str) -> None:
        super().__init__(message_en)
        self.status = status
        self.message_ja = message_ja
        self.message_en = message_en


class AuthorizeRedirectError(Exception):
    """/oauth/authorize refused a request it can answer at the client's redirect URI."""

    def __init__(self, redirect_to: str) -> None:
        super().__init__(redirect_to)
        self.redirect_to = redirect_to


# --- addresses ---------------------------------------------------------------------------------


def canonical_url(value: str) -> str | None:
    """RFC 8707 / the MCP spec's canonical form: lower-case scheme and host, no default port, no
    trailing slash, no fragment. None when it is not an absolute http(s) URL."""
    try:
        parts = urlsplit(value.strip())
        port = parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if scheme not in ("http", "https") or not host or parts.fragment or parts.username:
        return None
    netloc = f"[{host}]" if ":" in host else host
    if port is not None and port != (443 if scheme == "https" else 80):
        netloc += f":{port}"
    return urlunsplit((scheme, netloc, parts.path.rstrip("/"), parts.query, ""))


def issuer(base_url: str) -> str:
    """This authorization server's issuer: the server's public address (PUBLIC_BASE_URL, else the
    one the request came to), the same string in every document and every answer."""
    return base_url.rstrip("/")


def resource_for(base_url: str) -> str:
    """The MCP endpoint, the only resource tokens are issued for."""
    return canonical_url(f"{issuer(base_url)}/mcp") or f"{issuer(base_url)}/mcp"


def _host(uri: str) -> str:
    try:
        return (urlsplit(uri).hostname or "").lower()
    except ValueError:
        return ""


def is_loopback(uri: str) -> bool:
    try:
        parts = urlsplit(uri)
    except ValueError:
        return False
    return parts.scheme == "http" and (parts.hostname or "").lower() in _LOOPBACK_HOSTS


def redirect_allowed(uri: str, allowed_hosts: list[str]) -> bool:
    """MCP_OAUTH_REDIRECT_HOSTS: an https URL on a listed host (`*`: any), or with `loopback` an
    http URL on localhost / 127.0.0.1 / [::1] (any port). Never a fragment or credentials."""
    try:
        parts = urlsplit(uri)
        parts.port  # noqa: B018 - raises on a bad port
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    if not host or parts.fragment or parts.username or parts.password:
        return False
    if len(uri) > MAX_URI_LENGTH:
        return False
    if parts.scheme == "http":
        return host in _LOOPBACK_HOSTS and "loopback" in allowed_hosts
    if parts.scheme == "https":
        return "*" in allowed_hosts or host in allowed_hosts
    return False


def _without_port(uri: str) -> str:
    parts = urlsplit(uri)
    host = (parts.hostname or "").lower()
    netloc = f"[{host}]" if ":" in host else host
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, ""))


def redirect_registered(requested: str, registered: list[str]) -> bool:
    """Exact match (RFC 9700 §4.1.3); a loopback URI matches whatever its port (RFC 8252 §7.3,
    and for `localhost` too, as Claude Code declares it)."""
    if requested in registered:
        return True
    if not is_loopback(requested):
        return False
    wanted = _without_port(requested)
    return any(is_loopback(uri) and _without_port(uri) == wanted for uri in registered)


def with_params(uri: str, params: dict[str, str | None]) -> str:
    """The redirect URI with the answer's parameters added to its query (RFC 6749 §4.1.2)."""
    parts = urlsplit(uri)
    extra = urlencode({k: v for k, v in params.items() if v is not None})
    query = f"{parts.query}&{extra}" if parts.query else extra
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, ""))


# --- scopes ------------------------------------------------------------------------------------


def parse_scope(value: str | None) -> str:
    """The requested scope as the tokens' read / read_write. Nothing asked: both (the person may
    still allow read only). mcp:write includes reading (the spec's scope hierarchy)."""
    asked = {s for s in (value or "").split() if s not in IGNORED_SCOPES}
    unknown = asked - set(SCOPES)
    if unknown:
        raise OAuthError("invalid_scope", f"Unknown scope: {' '.join(sorted(unknown))}")
    if not asked or SCOPE_WRITE in asked:
        return "read_write"
    return "read"


def scope_string(scope: str) -> str:
    return f"{SCOPE_READ} {SCOPE_WRITE}" if scope == "read_write" else SCOPE_READ


# --- clients -----------------------------------------------------------------------------------


def _clean_name(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = " ".join(_CONTROL.sub(" ", value).split())
    return cleaned[:NAME_MAX] or None


def is_metadata_url(client_id: str) -> bool:
    return client_id.startswith("https://")


def _check_metadata_url(client_id: str) -> None:
    """The draft's §3: https, a path, no fragment, credentials, dot segments or query."""
    parts = urlsplit(client_id)
    segments = parts.path.split("/")
    if (
        len(client_id) > MAX_URI_LENGTH
        or parts.scheme != "https"
        or not parts.hostname
        or parts.path in ("", "/")
        or parts.fragment
        or parts.query
        or parts.username
        or parts.password
        or "." in segments
        or ".." in segments
    ):
        raise OAuthError("invalid_client", "The client_id is not a valid metadata document URL")


def parse_metadata(client_id: str, body: bytes) -> tuple[str, list[str]]:
    """The client's name and redirect URIs from its document (the MCP spec's required fields).
    It must name itself by the URL it was fetched from, be a public client and use the code."""
    try:
        doc = json.loads(body)
    except (ValueError, UnicodeDecodeError) as exc:
        raise OAuthError("invalid_client", "The client metadata document is not JSON") from exc
    if not isinstance(doc, dict) or doc.get("client_id") != client_id:
        raise OAuthError("invalid_client", "The client metadata document names another client_id")
    name = _clean_name(doc.get("client_name"))
    uris = doc.get("redirect_uris")
    if (
        name is None
        or not isinstance(uris, list)
        or not 1 <= len(uris) <= 20
        or not all(isinstance(u, str) and canonical_url(u) is not None for u in uris)
    ):
        raise OAuthError(
            "invalid_client", "The client metadata document needs client_name and redirect_uris"
        )
    if "client_secret" in doc or "client_secret_expires_at" in doc:
        raise OAuthError("invalid_client", "A client metadata document must not carry a secret")
    if doc.get("token_endpoint_auth_method", "none") != "none":
        raise OAuthError("invalid_client", "Only public clients (token_endpoint_auth_method none)")
    grants = doc.get("grant_types")
    if grants is not None and (not isinstance(grants, list) or "authorization_code" not in grants):
        raise OAuthError("invalid_client", "The client does not use the authorization code")
    responses = doc.get("response_types")
    if responses is not None and (not isinstance(responses, list) or "code" not in responses):
        raise OAuthError("invalid_client", "The client does not use response type code")
    return name, [str(u) for u in uris]


async def find_client(db: AsyncSession, client_id: str | None) -> McpOAuthClient:
    """A known client (the token and revocation endpoints: no fetch there)."""
    row = None
    if client_id and len(client_id) <= MAX_URI_LENGTH:
        row = (
            await db.execute(select(McpOAuthClient).where(McpOAuthClient.client_id == client_id))
        ).scalar_one_or_none()
    if row is None:
        raise OAuthError("invalid_client", "Unknown client", status=401)
    return row


async def resolve_client(
    db: AsyncSession, client_id: str, fetcher: cimd.CimdFetcher, now: datetime
) -> McpOAuthClient:
    """/oauth/authorize: a registered client, or a metadata document (kept until its cache time
    runs out, then fetched again; a fetch that fails is not kept)."""
    if not is_metadata_url(client_id):
        return await find_client(db, client_id)
    _check_metadata_url(client_id)
    row = (
        await db.execute(select(McpOAuthClient).where(McpOAuthClient.client_id == client_id))
    ).scalar_one_or_none()
    if row is not None and row.metadata_expires_at is not None and row.metadata_expires_at > now:
        return row
    try:
        fetched = await fetcher(client_id)
    except cimd.CimdError as exc:
        log.warning("client metadata fetch failed", extra={"code": exc.code})
        raise OAuthError(
            "invalid_client", f"The client metadata document could not be read ({exc.code})"
        ) from exc
    name, uris = parse_metadata(client_id, fetched.body)
    keep = CIMD_DEFAULT_CACHE if fetched.max_age is None else fetched.max_age
    expires = now + timedelta(seconds=min(max(keep, CIMD_MIN_CACHE), CIMD_MAX_CACHE))
    stmt = (
        pg_insert(McpOAuthClient)
        .values(
            id=uuid.uuid4(),
            client_id=client_id,
            kind="cimd",
            name=name,
            redirect_uris=uris,
            created_at=now,
            metadata_expires_at=expires,
        )
        .on_conflict_do_update(
            index_elements=[McpOAuthClient.client_id],
            set_={"name": name, "redirect_uris": uris, "metadata_expires_at": expires},
        )
        .returning(McpOAuthClient.id)
    )
    client_pk = (await db.execute(stmt)).scalar_one()
    await db.commit()
    client = await db.get(McpOAuthClient, client_pk, populate_existing=True)
    assert client is not None
    return client


async def register_client(
    db: AsyncSession, body: object, settings: Settings, now: datetime
) -> dict[str, Any]:
    """POST /oauth/register (RFC 7591): a public client with its name and redirect URIs. Every
    client is public: a requested secret-based authentication method is answered with `none`."""
    if not isinstance(body, dict):
        raise OAuthError("invalid_client_metadata", "The registration must be a JSON object")
    uris = body.get("redirect_uris")
    if (
        not isinstance(uris, list)
        or not 1 <= len(uris) <= MAX_REDIRECT_URIS
        or not all(isinstance(u, str) for u in uris)
    ):
        raise OAuthError("invalid_redirect_uri", "redirect_uris must list 1 to 10 URIs")
    hosts = settings.mcp_oauth_redirect_host_list
    refused = [u for u in uris if not redirect_allowed(u, hosts)]
    if refused:
        raise OAuthError(
            "invalid_redirect_uri",
            "Redirect URIs must be https on an allowed host, or http on localhost / 127.0.0.1",
        )
    grants = body.get("grant_types", ["authorization_code", "refresh_token"])
    if not isinstance(grants, list) or "authorization_code" not in grants:
        raise OAuthError("invalid_client_metadata", "grant_types must include authorization_code")
    responses = body.get("response_types", ["code"])
    if not isinstance(responses, list) or "code" not in responses:
        raise OAuthError("invalid_client_metadata", "response_types must include code")
    name = _clean_name(body.get("client_name")) or _host(uris[0]) or "MCP client"
    # Registrations nobody connected with go after 30 days; too many waiting refuse new ones.
    await db.execute(
        delete(McpOAuthClient).where(
            McpOAuthClient.kind == "dcr",
            McpOAuthClient.last_used_at.is_(None),
            McpOAuthClient.created_at < now - UNUSED_CLIENT_KEEP,
        )
    )
    waiting = await db.scalar(
        select(func.count())
        .select_from(McpOAuthClient)
        .where(McpOAuthClient.kind == "dcr", McpOAuthClient.last_used_at.is_(None))
    )
    if (waiting or 0) >= MAX_UNUSED_CLIENTS:
        await db.commit()
        raise OAuthError(
            "temporarily_unavailable", "Too many registrations waiting; try again later", 503
        )
    client_id = CLIENT_PREFIX + secrets.token_urlsafe(18)
    row = McpOAuthClient(
        client_id=client_id, kind="dcr", name=name, redirect_uris=list(uris), created_at=now
    )
    db.add(row)
    await db.commit()
    log.info(
        "oauth client registered",
        extra={"client": client_id, "hosts": sorted({_host(u) for u in uris})},
    )
    return {
        "client_id": client_id,
        "client_id_issued_at": int(now.timestamp()),
        "client_name": name,
        "redirect_uris": list(uris),
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",
    }


def client_out(client: McpOAuthClient, redirect_uri: str) -> McpOAuthClientOut:
    return McpOAuthClientOut(
        name=client.name,
        kind=client.kind,  # type: ignore[arg-type]
        metadata_host=_host(client.client_id) if client.kind == "cimd" else None,
        redirect_host=_host(redirect_uri),
        loopback=is_loopback(redirect_uri),
    )


# --- the authorization request -----------------------------------------------------------------


@dataclass(frozen=True)
class AuthorizeParams:
    client_id: str | None
    redirect_uri: str | None
    response_type: str | None
    code_challenge: str | None
    code_challenge_method: str | None
    state: str | None
    scope: str | None
    resource: str | None


_UNTRUSTED = (
    "接続を始められません。AI アプリの設定を確かめて、もう一度やり直してください。",
    "The connection cannot start. Check the AI app's settings and try again.",
)


async def start_authorization(
    db: AsyncSession,
    params: AuthorizeParams,
    *,
    base_url: str,
    settings: Settings,
    fetcher: cimd.CimdFetcher,
    now: datetime,
) -> uuid.UUID:
    """GET /oauth/authorize. The client and its redirect URI first (refused on a page: never
    redirect to an address not proven to be the client's), then the rest (refused at the
    redirect URI). Returns the request the consent page answers."""
    enabled, _ = await workspace.mcp_switches(db)
    if not enabled:
        raise AuthorizePageError(
            403,
            "このサーバでは AI とつなぐ機能（MCP）がオフになっています。"
            "管理者がオンにすると使えます。",
            "Connecting AI (MCP) is turned off on this server. It works once an admin turns it on.",
        )
    if not params.client_id or not params.redirect_uri:
        raise AuthorizePageError(400, *_UNTRUSTED)
    try:
        client = await resolve_client(db, params.client_id, fetcher, now)
    except OAuthError as exc:
        log.warning("authorize: client refused", extra={"reason": exc.description})
        raise AuthorizePageError(400, *_UNTRUSTED) from exc
    redirect_uri = params.redirect_uri
    if not redirect_registered(redirect_uri, client.redirect_uris) or not redirect_allowed(
        redirect_uri, settings.mcp_oauth_redirect_host_list
    ):
        log.warning(
            "authorize: redirect URI refused",
            extra={"client": client.client_id[:200], "host": _host(redirect_uri)},
        )
        raise AuthorizePageError(
            400,
            "この AI アプリの戻り先はこのサーバで許可されていません。管理者に連絡してください。",
            "This AI app's return address is not allowed on this server. Contact an admin.",
        )
    iss = issuer(base_url)
    long_state = params.state is not None and len(params.state) > MAX_STATE_LENGTH

    def refuse(error: str, description: str) -> AuthorizeRedirectError:
        return AuthorizeRedirectError(
            with_params(
                redirect_uri,
                {
                    "error": error,
                    "error_description": description,
                    "state": None if long_state else params.state,
                    "iss": iss,
                },
            )
        )

    if params.response_type != "code":
        raise refuse("unsupported_response_type", "Only response_type=code is supported")
    if params.code_challenge_method != "S256" or not _CHALLENGE.match(params.code_challenge or ""):
        raise refuse("invalid_request", "PKCE with code_challenge_method=S256 is required")
    if long_state:
        raise refuse("invalid_request", "state is too long")
    try:
        scope = parse_scope(params.scope)
    except OAuthError as exc:
        raise refuse(exc.error, exc.description) from exc
    resource = resource_for(base_url)
    if params.resource is not None and canonical_url(params.resource) != resource:
        raise refuse("invalid_target", f"Tokens are issued for {resource} only")
    await db.execute(delete(McpOAuthRequest).where(McpOAuthRequest.created_at < now - REQUEST_KEEP))
    row = McpOAuthRequest(
        client_pk=client.id,
        redirect_uri=redirect_uri,
        state=params.state,
        code_challenge=params.code_challenge,
        resource=resource,
        scope=scope,
        created_at=now,
        expires_at=now + REQUEST_TTL,
    )
    db.add(row)
    await db.commit()
    return row.id


# --- the consent page's API (/api/v1/mcp/oauth/requests/…) -------------------------------------


async def _request(
    db: AsyncSession, request_id: uuid.UUID, *, lock: bool = False
) -> tuple[McpOAuthRequest, McpOAuthClient]:
    stmt = (
        select(McpOAuthRequest, McpOAuthClient)
        .join(McpOAuthClient, McpOAuthClient.id == McpOAuthRequest.client_pk)
        .where(McpOAuthRequest.id == request_id)
    )
    if lock:
        stmt = stmt.with_for_update(of=McpOAuthRequest)
    found = (await db.execute(stmt)).one_or_none()
    if found is None:
        raise not_found("oauth_request_not_found", "This connection request was not found")
    return found[0], found[1]


def _answered() -> AppError:
    return conflict("oauth_request_answered", "This connection request was already answered")


async def describe_request(
    db: AsyncSession, user: User, request_id: uuid.UUID, now: datetime
) -> McpOAuthRequestOut:
    row, client = await _request(db, request_id)
    if row.decided_at is not None:
        raise _answered()
    enabled, allow_private = await workspace.mcp_switches(db)
    state = (
        "mcp_disabled"
        if not enabled
        else "not_allowed"
        if not may_use(user)
        else "expired"
        if row.expires_at <= now
        else "ready"
    )
    return McpOAuthRequestOut(
        id=row.id,
        client=client_out(client, row.redirect_uri),
        scope=row.scope,  # type: ignore[arg-type]
        expires_at=row.expires_at,
        state=state,  # type: ignore[arg-type]
        allow_private=allow_private,
    )


async def approve(
    db: AsyncSession,
    user: User,
    request_id: uuid.UUID,
    scope: str,
    *,
    base_url: str,
    max_connections: int,
    now: datetime,
) -> str:
    """The person allows the app (all it asked for, or reading only): a one-time code, sent
    back at the redirect URI. 410 expired, 409 answered, 403 MCP off / guest, 409 past the
    connections one may have."""
    row, _client = await _request(db, request_id, lock=True)
    if row.decided_at is not None:
        raise _answered()
    if row.expires_at <= now:
        raise AppError(
            410, "oauth_request_expired", "This connection request has expired; start again"
        )
    enabled, _ = await workspace.mcp_switches(db)
    if not enabled:
        raise forbidden("mcp_disabled", "MCP is turned off on this server")
    if not may_use(user):
        raise forbidden("mcp_not_allowed", "Guests and bots cannot use MCP")
    live = await db.scalar(
        select(func.count())
        .select_from(McpToken)
        .where(
            McpToken.user_id == user.id,
            McpToken.kind == "oauth",
            McpToken.revoked_at.is_(None),
            McpToken.expires_at > now,
        )
    )
    if (live or 0) >= max_connections:
        raise conflict(
            "mcp_connection_limit",
            f"You can have up to {max_connections} AI app connections. Disconnect one first.",
            details={"max_connections": max_connections},
        )
    code = secrets.token_urlsafe(32)
    row.decided_at = now
    row.decision = "approved"
    row.user_id = user.id
    row.granted_scope = "read" if scope == "read" or row.scope == "read" else "read_write"
    row.code_hash = hash_token(code)
    row.code_expires_at = now + CODE_TTL
    redirect = with_params(
        row.redirect_uri, {"code": code, "state": row.state, "iss": issuer(base_url)}
    )
    await db.commit()
    return redirect


async def deny(
    db: AsyncSession, user: User, request_id: uuid.UUID, *, base_url: str, now: datetime
) -> str:
    """The person says no (also when too late, MCP is off or they may not): the app hears
    access_denied."""
    row, _client = await _request(db, request_id, lock=True)
    if row.decided_at is not None:
        raise _answered()
    row.decided_at = now
    row.decision = "denied"
    row.user_id = user.id
    redirect = with_params(
        row.redirect_uri,
        {
            "error": "access_denied",
            "error_description": "The person did not allow the connection",
            "state": row.state,
            "iss": issuer(base_url),
        },
    )
    await db.commit()
    return redirect


# --- the token endpoint ------------------------------------------------------------------------


def _pkce_ok(verifier: str | None, challenge: str) -> bool:
    if not verifier or not _VERIFIER.match(verifier):
        return False
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    computed = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return hmac.compare_digest(computed, challenge)


def _token_body(access: str, refresh: str, scope: str, lifetime: timedelta) -> dict[str, Any]:
    return {
        "access_token": access,
        "token_type": "Bearer",
        "expires_in": int(lifetime.total_seconds()),
        "refresh_token": refresh,
        "scope": scope_string(scope),
    }


async def _issue(
    db: AsyncSession, grant: McpToken, settings: Settings, now: datetime
) -> dict[str, Any]:
    """A new access and refresh token for the connection; it lives on (sliding) until its
    maximum age."""
    cap = grant.created_at + timedelta(days=settings.mcp_oauth_connection_max_days)
    grant.expires_at = min(now + timedelta(days=settings.mcp_oauth_refresh_token_days), cap)
    access_expires = min(
        now + timedelta(minutes=settings.mcp_oauth_access_token_minutes), grant.expires_at
    )
    access = ACCESS_PREFIX + secrets.token_urlsafe(32)
    refresh = REFRESH_PREFIX + secrets.token_urlsafe(32)
    db.add(
        McpOAuthToken(
            token_id=grant.id,
            access_hash=hash_token(access),
            access_expires_at=access_expires,
            refresh_hash=hash_token(refresh),
            created_at=now,
        )
    )
    return _token_body(access, refresh, grant.scope, access_expires - now)


async def _revoke_grant(db: AsyncSession, grant: McpToken, reason: str, now: datetime) -> None:
    if grant.revoked_at is not None:
        return
    grant.revoked_at = now
    grant.revoke_reason = reason
    await audit.record_in_tx(
        db,
        actor_id=grant.user_id,
        action="mcp.token_revoked",
        target_type="mcp_token",
        target_id=grant.id,
        details={"name": grant.name, "kind": "oauth", "reason": reason},
    )


def _person_ok(user: User | None) -> bool:
    return user is not None and may_use(user) and not user.must_change_password


async def exchange_code(
    db: AsyncSession,
    form: dict[str, str],
    *,
    settings: Settings,
    now: datetime,
) -> dict[str, Any]:
    """grant_type=authorization_code: one use only (a second use revokes what the first made),
    the same client and redirect URI, the PKCE verifier, the resource if given."""
    client = await find_client(db, form.get("client_id"))
    code = form.get("code") or ""
    row = None
    if code and len(code) <= 128:
        row = (
            await db.execute(
                select(McpOAuthRequest)
                .where(McpOAuthRequest.code_hash == hash_token(code))
                .with_for_update()
            )
        ).scalar_one_or_none()
    if row is None or row.client_pk != client.id:
        raise OAuthError("invalid_grant", "Invalid authorization code")
    if row.code_used_at is not None:
        if row.token_id is not None:
            grant = await db.get(McpToken, row.token_id, with_for_update=True)
            if grant is not None:
                await _revoke_grant(db, grant, "code_reuse", now)
                await db.commit()
        log.warning("authorization code used twice", extra={"client": client.client_id[:200]})
        raise OAuthError("invalid_grant", "The authorization code was already used")
    if row.code_expires_at is None or row.code_expires_at <= now:
        raise OAuthError("invalid_grant", "The authorization code has expired")
    if form.get("redirect_uri") != row.redirect_uri:
        raise OAuthError("invalid_grant", "redirect_uri does not match the authorization request")
    if not _pkce_ok(form.get("code_verifier"), row.code_challenge):
        raise OAuthError("invalid_grant", "The PKCE code_verifier does not match")
    given = form.get("resource")
    if given is not None and canonical_url(given) != row.resource:
        raise OAuthError("invalid_target", f"The code was issued for {row.resource}")
    row.code_used_at = now
    user = await db.get(User, row.user_id) if row.user_id else None
    if not _person_ok(user) or row.granted_scope is None:
        await db.commit()
        raise OAuthError("invalid_grant", "The person can no longer use MCP")
    assert user is not None
    grant = McpToken(
        user_id=user.id,
        kind="oauth",
        name=client.name[:NAME_MAX],
        scope=row.granted_scope,
        token_hash=None,
        created_at=now,
        expires_at=now,
        client_pk=client.id,
        resource=row.resource,
    )
    db.add(grant)
    await db.flush()
    row.token_id = grant.id
    client.last_used_at = now
    body = await _issue(db, grant, settings, now)
    await audit.record_in_tx(
        db,
        actor_id=user.id,
        action="mcp.token_created",
        target_type="mcp_token",
        target_id=grant.id,
        details={
            "name": grant.name,
            "kind": "oauth",
            "scope": grant.scope,
            "client": client_host(client),
            "expires_at": grant.expires_at.isoformat(),
        },
    )
    await db.commit()
    return body


async def refresh(
    db: AsyncSession,
    form: dict[str, str],
    *,
    settings: Settings,
    now: datetime,
) -> dict[str, Any]:
    """grant_type=refresh_token: rotation (the old refresh token is spent, a new pair comes
    back). A spent one presented again revokes the connection, except a retry of the last
    refresh within REFRESH_GRACE (its answer was lost), which is answered with a new pair."""
    client = await find_client(db, form.get("client_id"))
    value = form.get("refresh_token") or ""
    pair = None
    if value.startswith(REFRESH_PREFIX) and len(value) <= 128:
        pair = (
            await db.execute(
                select(McpOAuthToken).where(McpOAuthToken.refresh_hash == hash_token(value))
            )
        ).scalar_one_or_none()
    if pair is None:
        raise OAuthError("invalid_grant", "Invalid refresh token")
    grant = await db.get(McpToken, pair.token_id, with_for_update=True, populate_existing=True)
    if grant is None or grant.client_pk != client.id:
        raise OAuthError("invalid_grant", "Invalid refresh token")
    if grant.revoked_at is not None:
        raise OAuthError("invalid_grant", "This connection was revoked")
    if grant.expires_at <= now:
        raise OAuthError("invalid_grant", "This connection has expired")
    await db.refresh(pair)  # after the lock: a refresh running at the same time has finished
    if pair.refresh_used_at is not None:
        newest = (
            await db.execute(
                select(McpOAuthToken)
                .where(McpOAuthToken.token_id == grant.id)
                .order_by(McpOAuthToken.created_at.desc(), McpOAuthToken.id.desc())
                .limit(1)
            )
        ).scalar_one()
        retry = (
            newest.refresh_used_at is None
            and newest.created_at == pair.refresh_used_at
            and now - pair.refresh_used_at <= REFRESH_GRACE
        )
        if not retry:
            await _revoke_grant(db, grant, "refresh_reuse", now)
            await db.commit()
            log.warning("refresh token reused", extra={"token_id": str(grant.id)})
            raise OAuthError("invalid_grant", "This refresh token was already used")
        pair = newest  # the answer the client did not get: spent in its turn
    given = form.get("resource")
    if given is not None and canonical_url(given) != grant.resource:
        raise OAuthError("invalid_target", f"The connection is for {grant.resource}")
    asked = form.get("scope")
    if asked is not None:
        parse_scope(asked)  # unknown scopes: invalid_scope
        if SCOPE_WRITE in asked.split() and grant.scope != "read_write":
            raise OAuthError("invalid_scope", "The connection was not allowed to write")
    user = await db.get(User, grant.user_id)
    if not _person_ok(user):
        raise OAuthError("invalid_grant", "The person can no longer use MCP")
    pair.refresh_used_at = now
    # Spent pairs older than any refresh token can be are no longer needed to detect a reuse.
    await db.execute(
        delete(McpOAuthToken).where(
            McpOAuthToken.token_id == grant.id,
            McpOAuthToken.refresh_used_at.is_not(None),
            McpOAuthToken.created_at < now - timedelta(days=settings.mcp_oauth_refresh_token_days),
        )
    )
    body = await _issue(db, grant, settings, now)
    await db.commit()
    return body


async def revoke_token(db: AsyncSession, form: dict[str, str], now: datetime) -> None:
    """POST /oauth/revoke (RFC 7009): an access or refresh token of the client ends its whole
    connection. An unknown token, or one of another client, is answered the same (nothing
    happens); a personal token is not revoked here."""
    client = await find_client(db, form.get("client_id"))
    value = form.get("token") or ""
    if len(value) > 128:
        return
    digest = hash_token(value)
    column = (
        McpOAuthToken.access_hash
        if value.startswith(ACCESS_PREFIX)
        else McpOAuthToken.refresh_hash
        if value.startswith(REFRESH_PREFIX)
        else None
    )
    if column is None:
        return
    pair = (await db.execute(select(McpOAuthToken).where(column == digest))).scalar_one_or_none()
    if pair is None:
        return
    grant = await db.get(McpToken, pair.token_id, with_for_update=True)
    if grant is None or grant.client_pk != client.id:
        return
    await _revoke_grant(db, grant, "client", now)
    await db.commit()
