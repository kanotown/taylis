"""M195-2 (docs/MCP.md §11): OAuth for the MCP endpoint — discovery, the code flow with PKCE, the
consent API, resource and scope binding, refresh rotation and reuse detection, revocation, Dynamic
Client Registration and Client ID Metadata Documents (fetched safely)."""

import base64
import hashlib
import json
import secrets
import uuid
from collections.abc import Callable
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.ratelimit import RateLimiter
from app.core.time import utcnow
from app.modules.audit.models import AuditLog
from app.modules.mcp import cimd
from app.modules.mcp.models import McpOAuthClient, McpOAuthRequest, McpOAuthToken, McpToken
from app.modules.users.models import User
from tests.helpers import make_user

API = "/api/v1"
BASE = "http://testserver"
RESOURCE = f"{BASE}/mcp"
CLAUDE = "https://claude.ai/api/mcp/auth_callback"
CLAUDE_CODE_CIMD = "https://claude.ai/oauth/claude-code-client-metadata"
CLAUDE_CODE_DOC = {
    "client_id": CLAUDE_CODE_CIMD,
    "client_name": "Claude Code",
    "client_uri": "https://claude.ai",
    "redirect_uris": ["http://localhost/callback", "http://127.0.0.1/callback"],
    "grant_types": ["authorization_code", "refresh_token"],
    "response_types": ["code"],
    "token_endpoint_auth_method": "none",
}


# --- helpers -------------------------------------------------------------------------------------


def _pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(32)
    digest = hashlib.sha256(verifier.encode()).digest()
    return verifier, base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


async def _switch(client: AsyncClient, **values: bool) -> None:
    response = await client.patch(f"{API}/admin/workspace-settings", json=values)
    assert response.status_code == 200, response.text


async def _setup(
    client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None], **switches: bool
) -> tuple[User, User]:
    root = await make_user(db, "root", role="admin")
    alice = await make_user(db, "alice", password="password-1")
    as_user(root)
    await _switch(client, mcp_enabled=True, **switches)
    as_user(alice)
    return root, alice


async def _register(client: AsyncClient, **extra: Any) -> dict[str, Any]:
    body = {"client_name": "Claude", "redirect_uris": [CLAUDE], **extra}
    response = await client.post("/oauth/register", json=body)
    assert response.status_code == 201, response.text
    data: dict[str, Any] = response.json()
    return data


def _query(url: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


async def _authorize(
    client: AsyncClient,
    client_id: str,
    challenge: str,
    *,
    redirect_uri: str = CLAUDE,
    **extra: str,
) -> Response:
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": "xyz",
        "scope": "mcp:read mcp:write",
        "resource": RESOURCE,
        **extra,
    }
    return await client.get("/oauth/authorize", params={k: v for k, v in params.items() if v})


def _request_id(response: Response) -> str:
    assert response.status_code == 302, response.text
    location = response.headers["location"]
    assert location.startswith("/connect/"), location
    return location.removeprefix("/connect/")


async def _approve(client: AsyncClient, request_id: str, scope: str = "read_write") -> str:
    response = await client.post(
        f"{API}/mcp/oauth/requests/{request_id}/approve", json={"scope": scope}
    )
    assert response.status_code == 200, response.text
    redirect: str = response.json()["redirect_to"]
    return redirect


async def _token(client: AsyncClient, **form: str) -> Response:
    return await client.post("/oauth/token", data=form)


async def _connect(
    client: AsyncClient,
    *,
    client_id: str | None = None,
    scope: str = "read_write",
    redirect_uri: str = CLAUDE,
) -> dict[str, Any]:
    """DCR (unless a client is given) → authorize → approve as the signed-in person → token."""
    if client_id is None:
        client_id = (await _register(client))["client_id"]
    verifier, challenge = _pkce()
    request_id = _request_id(
        await _authorize(client, client_id, challenge, redirect_uri=redirect_uri)
    )
    code = _query(await _approve(client, request_id, scope))["code"]
    response = await _token(
        client,
        grant_type="authorization_code",
        code=code,
        redirect_uri=redirect_uri,
        client_id=client_id,
        code_verifier=verifier,
        resource=RESOURCE,
    )
    assert response.status_code == 200, response.text
    tokens: dict[str, Any] = response.json()
    tokens["client_id"] = client_id
    return tokens


async def _rpc(
    client: AsyncClient, token: str | None, method: str, params: dict[str, Any] | None = None
) -> Response:
    headers = {"MCP-Protocol-Version": "2025-06-18", "Accept": "application/json"}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    body: dict[str, Any] = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        body["params"] = params
    return await client.post("/mcp", json=body, headers=headers)


async def _tool(client: AsyncClient, token: str, name: str, **args: Any) -> dict[str, Any]:
    response = await _rpc(client, token, "tools/call", {"name": name, "arguments": args})
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    assert result["isError"] is False, result
    data: dict[str, Any] = json.loads(result["content"][0]["text"])
    return data


async def _refresh(client: AsyncClient, tokens: dict[str, Any], refresh: str) -> Response:
    return await _token(
        client, grant_type="refresh_token", refresh_token=refresh, client_id=tokens["client_id"]
    )


def _challenge_params(header: str) -> dict[str, str]:
    assert header.startswith("Bearer ")
    out: dict[str, str] = {}
    for part in header.removeprefix("Bearer ").split(", "):
        key, _, value = part.partition("=")
        out[key] = value.strip('"')
    return out


class FakeFetcher:
    def __init__(self, docs: dict[str, Any], max_age: int | None = None) -> None:
        self.docs = docs
        self.max_age = max_age
        self.calls: list[str] = []

    async def __call__(self, url: str) -> cimd.CimdResponse:
        self.calls.append(url)
        doc = self.docs.get(url)
        if doc is None:
            raise cimd.CimdError("http_404")
        body = doc if isinstance(doc, bytes) else json.dumps(doc).encode()
        return cimd.CimdResponse(body, self.max_age)


# --- discovery -----------------------------------------------------------------------------------


async def test_discovery_documents_and_the_401_challenge(
    client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    await _setup(client, db, as_user)
    for path in (
        "/.well-known/oauth-protected-resource",
        "/.well-known/oauth-protected-resource/mcp",
    ):
        prm = await client.get(path)
        assert prm.status_code == 200
        assert prm.json() == {
            "resource": RESOURCE,
            "authorization_servers": [BASE],
            "scopes_supported": ["mcp:read", "mcp:write"],
            "bearer_methods_supported": ["header"],
            "resource_name": prm.json()["resource_name"],
        }
    meta = (await client.get("/.well-known/oauth-authorization-server")).json()
    assert meta["issuer"] == BASE
    assert meta["authorization_endpoint"] == f"{BASE}/oauth/authorize"
    assert meta["token_endpoint"] == f"{BASE}/oauth/token"
    assert meta["registration_endpoint"] == f"{BASE}/oauth/register"
    assert meta["revocation_endpoint"] == f"{BASE}/oauth/revoke"
    assert meta["code_challenge_methods_supported"] == ["S256"]
    assert meta["token_endpoint_auth_methods_supported"] == ["none"]
    assert meta["client_id_metadata_document_supported"] is True
    assert meta["authorization_response_iss_parameter_supported"] is True
    assert meta["grant_types_supported"] == ["authorization_code", "refresh_token"]
    assert "offline_access" not in meta["scopes_supported"]

    # No token: 401 pointing at the metadata, with the scopes and without an error attribute.
    bare = await _rpc(client, None, "ping")
    assert bare.status_code == 401
    challenge = _challenge_params(bare.headers["www-authenticate"])
    assert challenge == {
        "resource_metadata": f"{BASE}/.well-known/oauth-protected-resource/mcp",
        "scope": "mcp:read mcp:write",
    }
    wrong = await _rpc(client, "tla_" + "x" * 43, "ping")
    assert wrong.status_code == 401 and wrong.json()["error"]["code"] == "invalid_token"
    assert _challenge_params(wrong.headers["www-authenticate"])["error"] == "invalid_token"
    # A personal token still works as before.
    made = await client.post(f"{API}/mcp/tokens", json={"name": "CLI", "scope": "read"})
    assert (await _rpc(client, made.json()["token"], "ping")).status_code == 200
    assert (await client.get(f"{API}/mcp")).json()["oauth"] is True


# --- the code flow -------------------------------------------------------------------------------


async def test_full_code_flow_with_a_registered_client(
    client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    _root, alice = await _setup(client, db, as_user)
    registered = await _register(client, token_endpoint_auth_method="client_secret_post")
    assert registered["token_endpoint_auth_method"] == "none"  # every client is public
    assert registered["client_id"].startswith("tlc_") and "client_secret" not in registered
    verifier, challenge = _pkce()
    authorized = await _authorize(client, registered["client_id"], challenge)
    request_id = _request_id(authorized)
    assert authorized.headers["cache-control"] == "no-store"

    seen = await client.get(f"{API}/mcp/oauth/requests/{request_id}")
    assert seen.status_code == 200, seen.text
    view = seen.json()
    assert view["state"] == "ready" and view["scope"] == "read_write"
    assert view["allow_private"] is False
    assert view["client"] == {
        "name": "Claude",
        "kind": "dcr",
        "metadata_host": None,
        "redirect_host": "claude.ai",
        "loopback": False,
    }

    back = await _approve(client, request_id)
    assert back.startswith(CLAUDE + "?")
    answer = _query(back)
    assert answer["state"] == "xyz" and answer["iss"] == BASE
    code = answer["code"]
    # Answered once only.
    again = await client.post(f"{API}/mcp/oauth/requests/{request_id}/approve", json={})
    assert again.status_code == 409 and again.json()["error"]["code"] == "oauth_request_answered"

    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": CLAUDE,
        "client_id": registered["client_id"],
        "resource": RESOURCE,
    }
    bad = await _token(client, **form, code_verifier=secrets.token_urlsafe(32))
    assert bad.status_code == 400 and bad.json()["error"] == "invalid_grant"
    good = await _token(client, **form, code_verifier=verifier)
    assert good.status_code == 200, good.text
    assert good.headers["cache-control"] == "no-store"
    tokens = good.json()
    assert tokens["token_type"] == "Bearer" and tokens["expires_in"] == 3600
    assert tokens["scope"] == "mcp:read mcp:write"
    assert tokens["access_token"].startswith("tla_")
    assert tokens["refresh_token"].startswith("tlr_")

    # The access token works on /mcp, reading and writing, as alice.
    listed = (await _rpc(client, tokens["access_token"], "tools/list")).json()["result"]
    assert "post_message" in {t["name"] for t in listed["tools"]}
    as_user(alice)
    general = await client.post(f"{API}/channels", json={"name": "general"})
    channels = await _tool(client, tokens["access_token"], "list_channels")
    assert [c["label"] for c in channels["conversations"]] == ["#general"]
    posted = await _tool(
        client, tokens["access_token"], "post_message", channel="general", text="AI から"
    )
    assert posted["posted"] is True and posted["message"]["author"]["username"] == "alice"
    assert general.status_code == 201

    # Only hashes are stored; the connection shows in the settings with the client's name.
    grant = (await db.execute(select(McpToken).where(McpToken.kind == "oauth"))).scalar_one()
    assert grant.token_hash is None and grant.scope == "read_write" and grant.resource == RESOURCE
    pair = (await db.execute(select(McpOAuthToken))).scalar_one()
    assert pair.access_hash == hashlib.sha256(tokens["access_token"].encode()).digest()
    stored = json.dumps([str(v) for v in pair.__dict__.values()])
    assert tokens["access_token"] not in stored and tokens["refresh_token"] not in stored
    request_row = await db.get(McpOAuthRequest, uuid.UUID(request_id))
    assert request_row is not None and request_row.code_hash != code.encode()
    listed_tokens = (await client.get(f"{API}/mcp/tokens")).json()
    assert listed_tokens == [
        {
            "id": str(grant.id),
            "kind": "oauth",
            "name": "Claude",
            "scope": "read_write",
            "created_at": listed_tokens[0]["created_at"],
            "expires_at": listed_tokens[0]["expires_at"],
            "last_used_at": listed_tokens[0]["last_used_at"],
            "expired": False,
            "client_host": "claude.ai",
        }
    ]
    assert listed_tokens[0]["last_used_at"] is not None
    audits = (
        (await db.execute(select(AuditLog).where(AuditLog.action == "mcp.token_created")))
        .scalars()
        .all()
    )
    assert [a.details["kind"] for a in audits] == ["oauth"]
    assert tokens["access_token"] not in json.dumps([a.details for a in audits])

    # A code used twice: refused, and what the first use made is revoked.
    reused = await _token(client, **form, code_verifier=verifier)
    assert reused.status_code == 400 and reused.json()["error"] == "invalid_grant"
    after = await _rpc(client, tokens["access_token"], "ping")
    assert after.status_code == 401 and after.json()["error"]["code"] == "token_revoked"


async def test_the_code_is_bound_to_client_redirect_resource_and_time(
    client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    await _setup(client, db, as_user)
    first = await _register(client)
    other = await _register(client, client_name="Other")
    verifier, challenge = _pkce()
    code = _query(
        await _approve(client, _request_id(await _authorize(client, first["client_id"], challenge)))
    )["code"]
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": CLAUDE,
        "client_id": first["client_id"],
        "code_verifier": verifier,
    }
    checks = [
        ({"client_id": other["client_id"]}, 400, "invalid_grant"),
        ({"client_id": "tlc_unknown"}, 401, "invalid_client"),
        ({"redirect_uri": "https://claude.ai/other"}, 400, "invalid_grant"),
        ({"code_verifier": ""}, 400, "invalid_grant"),
        ({"resource": "https://elsewhere.example/mcp"}, 400, "invalid_target"),
        ({"grant_type": "password"}, 400, "unsupported_grant_type"),
    ]
    for change, status, error in checks:
        response = await _token(client, **{**form, **change})
        assert (response.status_code, response.json()["error"]) == (status, error), change
    # Sent as JSON: refused (the token endpoint takes a form).
    as_json = await client.post("/oauth/token", json=form)
    assert as_json.status_code == 400 and as_json.json()["error"] == "invalid_request"
    # Expired.
    await db.execute(
        update(McpOAuthRequest).values(code_expires_at=utcnow() - timedelta(seconds=1))
    )
    await db.commit()
    late = await _token(client, **form)
    assert late.status_code == 400 and late.json()["error"] == "invalid_grant"
    # The resource may be left out (bound to /mcp anyway) or given in any canonical spelling.
    verifier, challenge = _pkce()
    code = _query(
        await _approve(
            client,
            _request_id(await _authorize(client, first["client_id"], challenge, resource="")),
        )
    )["code"]
    ok = await _token(
        client,
        **{**form, "code": code, "code_verifier": verifier, "resource": "HTTP://TestServer/mcp/"},
    )
    assert ok.status_code == 200, ok.text


async def test_authorize_refusals(
    client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    root, _alice = await _setup(client, db, as_user)
    registered = await _register(client)
    _verifier, challenge = _pkce()

    # The client or its redirect URI not trusted: a page, never a redirect.
    unknown = await _authorize(client, "tlc_nobody", challenge)
    assert unknown.status_code == 400 and "text/html" in unknown.headers["content-type"]
    assert "frame-ancestors 'none'" in unknown.headers["content-security-policy"]
    elsewhere = await _authorize(
        client, registered["client_id"], challenge, redirect_uri="https://evil.example/cb"
    )
    assert elsewhere.status_code == 400 and "location" not in elsewhere.headers
    twice = await client.get(
        f"/oauth/authorize?client_id={registered['client_id']}&client_id=x&redirect_uri={CLAUDE}"
    )
    assert twice.status_code == 400

    # The rest: back at the redirect URI with the error, the state and the issuer.
    cases = [
        ({"code_challenge_method": "plain"}, "invalid_request"),
        ({"code_challenge": ""}, "invalid_request"),
        ({"response_type": "token"}, "unsupported_response_type"),
        ({"scope": "admin"}, "invalid_scope"),
        ({"resource": "https://elsewhere.example/mcp"}, "invalid_target"),
    ]
    for change, error in cases:
        params: dict[str, str] = {"response_type": "code", "code_challenge_method": "S256"}
        params.update(change)
        response = await _authorize(client, registered["client_id"], challenge, **params)
        assert response.status_code == 302, (change, response.text)
        answer = _query(response.headers["location"])
        assert response.headers["location"].startswith(CLAUDE)
        assert (answer["error"], answer["state"], answer["iss"]) == (error, "xyz", BASE), change

    # offline_access is accepted (and ignored); mcp:read alone asks for reading only.
    read_only = await _authorize(
        client, registered["client_id"], challenge, scope="mcp:read offline_access"
    )
    seen = await client.get(f"{API}/mcp/oauth/requests/{_request_id(read_only)}")
    assert seen.json()["scope"] == "read"

    # MCP off: a page.
    as_user(root)
    await _switch(client, mcp_enabled=False)
    off = await _authorize(client, registered["client_id"], challenge)
    assert off.status_code == 403 and "MCP" in off.text


async def test_scope_downgrade_and_step_up_challenge(
    client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    await _setup(client, db, as_user)
    tokens = await _connect(client, scope="read")
    assert tokens["scope"] == "mcp:read"
    listed = (await _rpc(client, tokens["access_token"], "tools/list")).json()["result"]["tools"]
    assert {t["name"] for t in listed}.isdisjoint({"post_message", "add_reaction"})
    refused = await _rpc(
        client,
        tokens["access_token"],
        "tools/call",
        {"name": "post_message", "arguments": {"channel": "general", "text": "x"}},
    )
    assert refused.status_code == 403
    assert refused.json()["error"]["code"] == "insufficient_scope"
    assert "connect again" in refused.json()["error"]["message"]
    challenge = _challenge_params(refused.headers["www-authenticate"])
    assert challenge["error"] == "insufficient_scope"
    assert challenge["scope"] == "mcp:read mcp:write"
    assert challenge["resource_metadata"].endswith("/.well-known/oauth-protected-resource/mcp")
    # A refresh may not ask for more than was allowed.
    more = await _token(
        client,
        grant_type="refresh_token",
        refresh_token=tokens["refresh_token"],
        client_id=tokens["client_id"],
        scope="mcp:read mcp:write",
    )
    assert more.status_code == 400 and more.json()["error"] == "invalid_scope"


async def test_tokens_are_bound_to_this_resource(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    await _setup(client, db, as_user)
    tokens = await _connect(client)
    assert (await _rpc(client, tokens["access_token"], "ping")).status_code == 200
    # The same server reached under another name is another resource (RFC 8707).
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://other.host") as other:
        refused = await _rpc(other, tokens["access_token"], "ping")
    assert refused.status_code == 401 and refused.json()["error"]["code"] == "invalid_token"


# --- refresh -------------------------------------------------------------------------------------


async def test_refresh_rotation_and_reuse_detection(
    client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    await _setup(client, db, as_user)
    first = await _connect(client)
    grant = (await db.execute(select(McpToken))).scalar_one()

    second = (await _refresh(client, first, first["refresh_token"])).json()
    assert second["refresh_token"] != first["refresh_token"]
    assert second["access_token"] != first["access_token"]
    assert second["scope"] == "mcp:read mcp:write"
    assert (await _rpc(client, second["access_token"], "ping")).status_code == 200

    # The first refresh token again within 30 seconds: its answer was lost, answered again
    # (and the answer it replaces is spent).
    retried = await _refresh(client, first, first["refresh_token"])
    assert retried.status_code == 200, retried.text
    third = retried.json()
    assert (await _rpc(client, third["access_token"], "ping")).status_code == 200

    # Later, a spent refresh token is a stolen one: the whole connection ends.
    await db.execute(
        update(McpOAuthToken)
        .where(McpOAuthToken.refresh_used_at.is_not(None))
        .values(refresh_used_at=McpOAuthToken.refresh_used_at - timedelta(minutes=5))
    )
    await db.commit()
    stolen = await _refresh(client, first, second["refresh_token"])
    assert stolen.status_code == 400 and stolen.json()["error"] == "invalid_grant"
    revoked = await db.get(McpToken, grant.id, populate_existing=True)
    assert revoked is not None and revoked.revoke_reason == "refresh_reuse"
    for access in (first["access_token"], third["access_token"]):
        response = await _rpc(client, access, "ping")
        assert response.status_code == 401 and response.json()["error"]["code"] == "token_revoked"
    latest = await _refresh(client, first, third["refresh_token"])
    assert latest.status_code == 400 and latest.json()["error"] == "invalid_grant"
    # Another client cannot use a refresh token either.
    other = await _connect(client)
    intruder = await _token(
        client,
        grant_type="refresh_token",
        refresh_token=other["refresh_token"],
        client_id=first["client_id"],
    )
    assert intruder.status_code == 400 and intruder.json()["error"] == "invalid_grant"


async def test_expired_access_token_and_connection(
    client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    await _setup(client, db, as_user)
    tokens = await _connect(client)
    await db.execute(
        update(McpOAuthToken).values(access_expires_at=utcnow() - timedelta(seconds=1))
    )
    await db.commit()
    expired = await _rpc(client, tokens["access_token"], "ping")
    assert expired.status_code == 401 and expired.json()["error"]["code"] == "token_expired"
    assert _challenge_params(expired.headers["www-authenticate"])["error"] == "invalid_token"
    renewed = (await _refresh(client, tokens, tokens["refresh_token"])).json()
    assert (await _rpc(client, renewed["access_token"], "ping")).status_code == 200
    await db.execute(update(McpToken).values(expires_at=utcnow() - timedelta(seconds=1)))
    await db.commit()
    gone = await _refresh(client, tokens, renewed["refresh_token"])
    assert gone.status_code == 400 and gone.json()["error"] == "invalid_grant"


# --- revocation ----------------------------------------------------------------------------------


async def test_revoked_by_password_change_settings_and_the_client(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    await _setup(client, db, as_user)
    by_password = await _connect(client)
    by_settings = await _connect(client)
    by_client = await _connect(client)

    # 「接続を解除」 in the settings.
    rows = (await client.get(f"{API}/mcp/tokens")).json()
    assert len(rows) == 3 and {r["kind"] for r in rows} == {"oauth"}
    target = rows[1]["id"]  # newest first: by_settings
    assert (await client.delete(f"{API}/mcp/tokens/{target}")).status_code == 204
    gone = await _rpc(client, by_settings["access_token"], "ping")
    assert gone.status_code == 401 and gone.json()["error"]["code"] == "token_revoked"
    refused = await _refresh(client, by_settings, by_settings["refresh_token"])
    assert refused.json()["error"] == "invalid_grant"

    # The app revokes (RFC 7009): an unknown token is answered the same.
    revoked = await client.post(
        "/oauth/revoke",
        data={"token": by_client["refresh_token"], "client_id": by_client["client_id"]},
    )
    assert revoked.status_code == 200
    assert (await _rpc(client, by_client["access_token"], "ping")).status_code == 401
    unknown = await client.post(
        "/oauth/revoke", data={"token": "tlr_nothing", "client_id": by_client["client_id"]}
    )
    assert unknown.status_code == 200

    # A password change ends the rest, as it ends the other sessions.
    app.dependency_overrides.clear()
    login = await client.post(
        f"{API}/auth/login",
        json={"username": "alice", "password": "password-1", "device": {"platform": "desktop"}},
    )
    changed = await client.put(
        f"{API}/users/me/password",
        json={"current_password": "password-1", "new_password": "password-2"},
        headers={"Authorization": f"Bearer {login.json()['access_token']}"},
    )
    assert changed.status_code == 204, changed.text
    after = await _rpc(client, by_password["access_token"], "ping")
    assert after.status_code == 401 and after.json()["error"]["code"] == "token_revoked"
    assert (await _refresh(client, by_password, by_password["refresh_token"])).status_code == 400
    reasons = {
        row.revoke_reason
        for row in (await db.execute(select(McpToken).execution_options(populate_existing=True)))
        .scalars()
        .all()
    }
    assert reasons == {"user", "client", "password_changed"}


# --- the consent API -----------------------------------------------------------------------------


async def test_consent_refusals_mcp_off_guests_limits_and_deny(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    root, alice = await _setup(client, db, as_user)
    guest = await make_user(db, "gus", role="guest")
    registered = await _register(client)
    _verifier, challenge = _pkce()

    async def pending() -> str:
        return _request_id(await _authorize(client, registered["client_id"], challenge))

    missing = await client.get(f"{API}/mcp/oauth/requests/{uuid.uuid4()}")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "oauth_request_not_found"

    # A guest sees why and can only say no.
    request_id = await pending()
    as_user(guest)
    assert (await client.get(f"{API}/mcp/oauth/requests/{request_id}")).json()[
        "state"
    ] == "not_allowed"
    refused = await client.post(f"{API}/mcp/oauth/requests/{request_id}/approve", json={})
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "mcp_not_allowed"
    denied = await client.post(f"{API}/mcp/oauth/requests/{request_id}/deny")
    assert denied.status_code == 200
    answer = _query(denied.json()["redirect_to"])
    assert (answer["error"], answer["state"], answer["iss"]) == ("access_denied", "xyz", BASE)

    # Expired: shown as such, approving refused.
    as_user(alice)
    request_id = await pending()
    await db.execute(
        update(McpOAuthRequest)
        .where(McpOAuthRequest.id == uuid.UUID(request_id))
        .values(expires_at=utcnow() - timedelta(seconds=1))
    )
    await db.commit()
    assert (await client.get(f"{API}/mcp/oauth/requests/{request_id}")).json()["state"] == "expired"
    late = await client.post(f"{API}/mcp/oauth/requests/{request_id}/approve", json={})
    assert late.status_code == 410 and late.json()["error"]["code"] == "oauth_request_expired"

    # MCP turned off while the page is open.
    request_id = await pending()
    as_user(root)
    await _switch(client, mcp_enabled=False)
    as_user(alice)
    assert (await client.get(f"{API}/mcp/oauth/requests/{request_id}")).json()[
        "state"
    ] == "mcp_disabled"
    off = await client.post(f"{API}/mcp/oauth/requests/{request_id}/approve", json={})
    assert off.status_code == 403 and off.json()["error"]["code"] == "mcp_disabled"
    assert (
        await client.post("/oauth/register", json={"redirect_uris": [CLAUDE]})
    ).status_code == 403
    as_user(root)
    await _switch(client, mcp_enabled=True)
    as_user(alice)

    # Past the connections a person may have.
    app.state.settings = app.state.settings.model_copy(
        update={"mcp_max_oauth_connections_per_user": 1}
    )
    await _connect(client, client_id=registered["client_id"])
    request_id = await pending()
    full = await client.post(f"{API}/mcp/oauth/requests/{request_id}/approve", json={})
    assert full.status_code == 409 and full.json()["error"]["code"] == "mcp_connection_limit"


# --- clients -------------------------------------------------------------------------------------


async def test_dynamic_registration_rules_and_rate_limit(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    await _setup(client, db, as_user)
    allowed = [
        [CLAUDE],
        ["https://claude.com/api/mcp/auth_callback"],
        ["http://localhost:53123/callback", "http://127.0.0.1/callback"],
        ["http://[::1]:8080/cb"],
    ]
    for uris in allowed:
        response = await client.post("/oauth/register", json={"redirect_uris": uris})
        assert response.status_code == 201, (uris, response.text)
    refused: list[object] = [
        ["https://evil.example/cb"],
        ["http://claude.ai/api/mcp/auth_callback"],
        ["http://example.com/cb"],
        ["https://claude.ai/cb#frag"],
        ["https://user:pw@claude.ai/cb"],
        ["myapp://callback"],
        [],
        "https://claude.ai/cb",
    ]
    for bad in refused:
        response = await client.post("/oauth/register", json={"redirect_uris": bad})
        assert response.status_code == 400, bad
        assert response.json()["error"] == "invalid_redirect_uri", bad
    not_json = await client.post(
        "/oauth/register", content=b"{", headers={"content-type": "application/json"}
    )
    assert not_json.status_code == 400 and not_json.json()["error"] == "invalid_client_metadata"
    no_code = await client.post(
        "/oauth/register", json={"redirect_uris": [CLAUDE], "grant_types": ["client_credentials"]}
    )
    assert no_code.json()["error"] == "invalid_client_metadata"
    # The name defaults to the host; control characters go.
    named = await client.post(
        "/oauth/register", json={"redirect_uris": [CLAUDE], "client_name": "Evil\nName"}
    )
    assert named.json()["client_name"] == "Evil Name"
    unnamed = await client.post("/oauth/register", json={"redirect_uris": [CLAUDE]})
    assert unnamed.json()["client_name"] == "claude.ai"

    # Any https host when an administrator allows it.
    app.state.settings = app.state.settings.model_copy(update={"mcp_oauth_redirect_hosts": "*"})
    anywhere = await client.post(
        "/oauth/register", json={"redirect_uris": ["https://x.example/cb"]}
    )
    assert anywhere.status_code == 201
    no_loopback = await client.post(
        "/oauth/register", json={"redirect_uris": ["http://127.0.0.1/cb"]}
    )
    assert no_loopback.status_code == 400

    app.state.limiters["mcp_oauth_register"] = RateLimiter(2 / 60, burst=2)
    statuses = [
        (await client.post("/oauth/register", json={"redirect_uris": [CLAUDE]})).status_code
        for _ in range(3)
    ]
    assert statuses == [201, 201, 429]
    app.state.limiters["mcp_oauth_token"] = RateLimiter(1, burst=1)
    tries = [(await _token(client, grant_type="refresh_token")).status_code for _ in range(2)]
    assert tries == [401, 429]  # no client_id: invalid_client, then slowed down


async def test_client_id_metadata_documents(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    await _setup(client, db, as_user)
    bad_docs: dict[str, Any] = {
        "https://a.example/mismatch.json": {**CLAUDE_CODE_DOC},
        "https://a.example/noname.json": {
            "client_id": "https://a.example/noname.json",
            "redirect_uris": [CLAUDE],
        },
        "https://a.example/secret.json": {
            "client_id": "https://a.example/secret.json",
            "client_name": "X",
            "redirect_uris": [CLAUDE],
            "client_secret": "s",
        },
        "https://a.example/jwt.json": {
            "client_id": "https://a.example/jwt.json",
            "client_name": "X",
            "redirect_uris": [CLAUDE],
            "token_endpoint_auth_method": "private_key_jwt",
        },
        "https://a.example/garbage.json": b"<html>",
    }
    fetcher = FakeFetcher({CLAUDE_CODE_CIMD: CLAUDE_CODE_DOC, **bad_docs})
    app.state.cimd_fetcher = fetcher
    verifier, challenge = _pkce()

    # Claude Code: its document, a loopback redirect on any port.
    loopback = "http://localhost:53123/callback"
    authorized = await _authorize(client, CLAUDE_CODE_CIMD, challenge, redirect_uri=loopback)
    request_id = _request_id(authorized)
    view = (await client.get(f"{API}/mcp/oauth/requests/{request_id}")).json()
    assert view["client"] == {
        "name": "Claude Code",
        "kind": "cimd",
        "metadata_host": "claude.ai",
        "redirect_host": "localhost",
        "loopback": True,
    }
    code = _query(await _approve(client, request_id))["code"]
    tokens = await _token(
        client,
        grant_type="authorization_code",
        code=code,
        redirect_uri=loopback,
        client_id=CLAUDE_CODE_CIMD,
        code_verifier=verifier,
        resource=RESOURCE,
    )
    assert tokens.status_code == 200, tokens.text
    assert (await _rpc(client, tokens.json()["access_token"], "ping")).status_code == 200
    listed = (await client.get(f"{API}/mcp/tokens")).json()
    assert (listed[0]["name"], listed[0]["client_host"]) == ("Claude Code", "claude.ai")

    # Kept (one fetch) until the cache time runs out; a redirect not in the document is refused.
    again = await _authorize(
        client, CLAUDE_CODE_CIMD, challenge, redirect_uri="http://127.0.0.1:9/callback"
    )
    assert again.status_code == 302
    assert fetcher.calls == [CLAUDE_CODE_CIMD]
    wrong_path = await _authorize(
        client, CLAUDE_CODE_CIMD, challenge, redirect_uri="http://localhost:53123/other"
    )
    assert wrong_path.status_code == 400
    # https://claude.ai/... is allowed by the host policy but not in this document.
    assert (await _authorize(client, CLAUDE_CODE_CIMD, challenge)).status_code == 400
    await db.execute(
        update(McpOAuthClient).values(metadata_expires_at=utcnow() - timedelta(seconds=1))
    )
    await db.commit()
    await _authorize(client, CLAUDE_CODE_CIMD, challenge, redirect_uri=loopback)
    assert fetcher.calls == [CLAUDE_CODE_CIMD, CLAUDE_CODE_CIMD]

    # Bad documents, bad addresses and failed fetches: a page, nothing kept.
    for url in [*bad_docs, "https://a.example/missing.json"]:
        response = await _authorize(client, url, challenge)
        assert response.status_code == 400, url
    for url in (
        "https://a.example/",
        "https://a.example/x.json#f",
        "https://a.example/x.json?q=1",
        "https://a.example/a/../x.json",
        "https://u:p@a.example/x.json",
    ):
        assert (await _authorize(client, url, challenge)).status_code == 400, url
    kept = (await db.execute(select(McpOAuthClient.client_id))).scalars().all()
    assert sorted(kept) == [CLAUDE_CODE_CIMD]


async def test_metadata_fetch_refuses_private_addresses_and_large_answers() -> None:
    fetch = cimd.build_cimd_fetcher(timeout_seconds=2)
    for url in (
        "https://127.0.0.1/client.json",
        "https://10.0.0.8/client.json",
        "https://169.254.169.254/latest",
        "https://[::1]/client.json",
        "https://localhost/client.json",
        "https://printer.local/client.json",
    ):
        with pytest.raises(cimd.CimdError) as refused:
            await fetch(url)
        assert refused.value.code == "url_not_allowed", url
    with pytest.raises(cimd.CimdError) as plain:
        await fetch("http://93.184.216.34/client.json")
    assert plain.value.code == "not_https"

    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/big.json":
            return httpx.Response(200, content=b"x" * (cimd.MAX_BYTES + 1))
        if request.url.path == "/moved.json":
            return httpx.Response(302, headers={"location": "https://127.0.0.1/x"})
        return httpx.Response(200, content=b"{}", headers={"cache-control": "public, max-age=600"})

    mocked = cimd.build_cimd_fetcher(timeout_seconds=2, transport=httpx.MockTransport(answer))
    with pytest.raises(cimd.CimdError) as big:
        await mocked("https://93.184.216.34/big.json")
    assert big.value.code == "too_large"
    with pytest.raises(cimd.CimdError) as moved:
        await mocked("https://93.184.216.34/moved.json")
    assert moved.value.code == "http_302"  # redirects are not followed
    fine = await mocked("https://93.184.216.34/client.json")
    assert (fine.body, fine.max_age) == (b"{}", 600)
    assert cimd.max_age("no-store") == 0 and cimd.max_age(None) is None
