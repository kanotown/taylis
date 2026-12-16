"""M195-1 (docs/MCP.md): the MCP server — personal access tokens, the /mcp endpoint (JSON-RPC over
Streamable HTTP, both eras of the protocol), authorization (private conversations hidden unless the
administrator allows them), each tool, the write scope, idempotent posting and the audit rows."""

import hashlib
import json
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import FastAPI
from httpx import AsyncClient, Response
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.ratelimit import RateLimiter
from app.core.time import utcnow
from app.events.models import OutboxEvent
from app.modules.audit.models import AuditLog
from app.modules.mcp.models import McpToken
from app.modules.mcp.registry import TOOLS
from app.modules.mcp.tools import input_schema
from app.modules.messages.models import Message
from app.modules.users.models import User
from tests.helpers import make_user

API = "/api/v1"
TOKYO = ZoneInfo("Asia/Tokyo")
LEGACY = "2025-06-18"
MODERN = "2026-07-28"


# --- helpers -------------------------------------------------------------------------------------


async def _switch(client: AsyncClient, **values: bool) -> dict[str, Any]:
    response = await client.patch(f"{API}/admin/workspace-settings", json=values)
    assert response.status_code == 200, response.text
    data: dict[str, Any] = response.json()
    return data


async def _token(client: AsyncClient, scope: str = "read_write", **extra: Any) -> dict[str, Any]:
    response = await client.post(
        f"{API}/mcp/tokens", json={"name": "Claude", "scope": scope, **extra}
    )
    assert response.status_code == 201, response.text
    data: dict[str, Any] = response.json()
    return data


async def _rpc(
    client: AsyncClient,
    token: str | None,
    method: str,
    params: dict[str, Any] | None = None,
    *,
    rid: Any = 1,
    headers: dict[str, str] | None = None,
) -> Response:
    body: dict[str, Any] = {"jsonrpc": "2.0", "id": rid, "method": method}
    if params is not None:
        body["params"] = params
    sent = {"MCP-Protocol-Version": LEGACY, "Accept": "application/json, text/event-stream"}
    if token is not None:
        sent["Authorization"] = f"Bearer {token}"
    sent.update(headers or {})
    return await client.post("/mcp", json=body, headers=sent)


def _modern(method: str, name: str | None = None) -> dict[str, str]:
    headers = {"MCP-Protocol-Version": MODERN, "Mcp-Method": method}
    if name is not None:
        headers["Mcp-Name"] = name
    return headers


def _meta(**params: Any) -> dict[str, Any]:
    return {
        **params,
        "_meta": {
            "io.modelcontextprotocol/protocolVersion": MODERN,
            "io.modelcontextprotocol/clientCapabilities": {},
            "io.modelcontextprotocol/clientInfo": {"name": "test", "version": "1"},
        },
    }


async def _call(
    client: AsyncClient, token: str, tool: str, args: dict[str, Any] | None = None
) -> tuple[Any, bool]:
    response = await _rpc(client, token, "tools/call", {"name": tool, "arguments": args or {}})
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    text = result["content"][0]["text"]
    if result["isError"]:
        return text, True
    return json.loads(text), False


async def _ok(client: AsyncClient, token: str, tool: str, **args: Any) -> dict[str, Any]:
    data, error = await _call(client, token, tool, args)
    assert not error, data
    assert isinstance(data, dict)
    return data


async def _error(client: AsyncClient, token: str, tool: str, **args: Any) -> str:
    text, error = await _call(client, token, tool, args)
    assert error, text
    assert isinstance(text, str)
    return text


async def _channel(client: AsyncClient, name: str, members: list[uuid.UUID], **extra: Any) -> str:
    created = await client.post(f"{API}/channels", json={"name": name, **extra})
    assert created.status_code == 201, created.text
    cid = str(created.json()["id"])
    for user_id in members:
        added = await client.post(f"{API}/channels/{cid}/members", json={"user_id": str(user_id)})
        assert added.status_code == 200, added.text
    return cid


async def _post(client: AsyncClient, cid: str, body: str, parent: str | None = None) -> Any:
    payload: dict[str, Any] = {"client_msg_id": str(uuid.uuid4()), "body": body}
    if parent:
        payload["parent_id"] = parent
    response = await client.post(f"{API}/channels/{cid}/messages", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


async def _audits(db: AsyncSession, action: str = "mcp.tool_call") -> list[AuditLog]:
    rows = await db.execute(
        select(AuditLog)
        .where(AuditLog.action == action)
        .order_by(AuditLog.id)
        .execution_options(populate_existing=True)
    )
    return list(rows.scalars().all())


async def _setup(
    client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None], **switches: bool
) -> tuple[User, User]:
    """An administrator (who turned MCP on) and a member signed in to the app."""
    root = await make_user(db, "root", role="admin")
    alice = await make_user(db, "alice")
    as_user(root)
    await _switch(client, mcp_enabled=True, **switches)
    as_user(alice)
    return root, alice


# --- tokens --------------------------------------------------------------------------------------


async def test_tokens_need_mcp_on_and_are_stored_as_hashes(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    root = await make_user(db, "root", role="admin")
    manager = await make_user(db, "mana", role="manager")
    alice = await make_user(db, "alice")
    as_user(alice)
    status = (await client.get(f"{API}/mcp")).json()
    assert status["enabled"] is False and status["can_create"] is False
    assert status["endpoint_url"] == "http://testserver/mcp" and status["max_tokens"] == 10
    refused = await client.post(f"{API}/mcp/tokens", json={"name": "x"})
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "mcp_disabled"

    # Only an administrator turns it on (a manager may not: workspace.settings).
    as_user(manager)
    denied = await client.patch(f"{API}/admin/workspace-settings", json={"mcp_enabled": True})
    assert denied.status_code == 403
    as_user(root)
    settings = await _switch(client, mcp_enabled=True)
    assert settings["mcp_enabled"] is True and settings["mcp_allow_private"] is False
    bootstrap = (await client.get(f"{API}/sync/bootstrap")).json()
    assert bootstrap["workspace_settings"]["mcp_enabled"] is True
    changed = await _audits(db, "workspace.settings_updated")
    assert changed[-1].details["mcp_enabled"] == {"from": False, "to": True}

    as_user(alice)
    assert (await client.get(f"{API}/mcp")).json()["can_create"] is True
    made = await _token(client, scope="read")
    secret = made["token"]
    assert secret.startswith("tlp_") and len(secret) == 4 + 43
    assert made["scope"] == "read" and made["last_used_at"] is None and made["expired"] is False
    lifetime = datetime.fromisoformat(made["expires_at"]) - datetime.fromisoformat(
        made["created_at"]
    )
    assert lifetime == timedelta(days=90)
    row = (await db.execute(select(McpToken))).scalar_one()
    assert row.token_hash == hashlib.sha256(secret.encode()).digest()
    assert secret not in json.dumps([str(v) for v in row.__dict__.values()])
    listed = (await client.get(f"{API}/mcp/tokens")).json()
    assert [t["id"] for t in listed] == [made["id"]] and "token" not in listed[0]
    created = await _audits(db, "mcp.token_created")
    assert created[0].details["scope"] == "read" and secret not in json.dumps(created[0].details)

    for days in (30, 365):
        assert (await _token(client, expires_in_days=days))["scope"] == "read_write"
    bad = await client.post(f"{API}/mcp/tokens", json={"name": "x", "expires_in_days": 45})
    assert bad.status_code == 422
    blank = await client.post(f"{API}/mcp/tokens", json={"name": "  "})
    assert blank.status_code == 422

    # Revoked: gone from the list, refused by /mcp, and a second revoke is a 404.
    assert (await client.delete(f"{API}/mcp/tokens/{made['id']}")).status_code == 204
    assert made["id"] not in [t["id"] for t in (await client.get(f"{API}/mcp/tokens")).json()]
    gone = await client.delete(f"{API}/mcp/tokens/{made['id']}")
    assert gone.status_code == 404 and gone.json()["error"]["code"] == "mcp_token_not_found"
    revoked = await _rpc(client, secret, "ping")
    assert revoked.status_code == 401 and revoked.json()["error"]["code"] == "token_revoked"

    # Someone else's token cannot be revoked.
    as_user(root)
    other = await _token(client)
    as_user(alice)
    assert (await client.delete(f"{API}/mcp/tokens/{other['id']}")).status_code == 404


async def test_token_limits_expiry_guests_and_the_rest_api(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    _root, alice = await _setup(client, db, as_user)
    app.state.settings.mcp_max_tokens_per_user = 2
    try:
        first = await _token(client)
        await _token(client)
        full = await client.post(f"{API}/mcp/tokens", json={"name": "third"})
        assert full.status_code == 409 and full.json()["error"]["code"] == "mcp_token_limit"
        # An expired token does not count and is listed as expired; it no longer works.
        await db.execute(
            update(McpToken)
            .where(McpToken.id == uuid.UUID(first["id"]))
            .values(expires_at=utcnow() - timedelta(minutes=1))
        )
        await db.commit()
        third = await _token(client)
        listed = {t["id"]: t["expired"] for t in (await client.get(f"{API}/mcp/tokens")).json()}
        assert listed[first["id"]] is True and listed[third["id"]] is False
        expired = await _rpc(client, first["token"], "ping")
        assert expired.status_code == 401 and expired.json()["error"]["code"] == "token_expired"
    finally:
        app.state.settings.mcp_max_tokens_per_user = 10

    # Guests (and bots) get no MCP.
    guest = await make_user(db, "guesty", role="guest")
    as_user(guest)
    assert (await client.get(f"{API}/mcp")).json()["can_create"] is False
    refused = await client.post(f"{API}/mcp/tokens", json={"name": "x"})
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "mcp_not_allowed"

    # The token works on /mcp only, never on the REST API.
    app.dependency_overrides.clear()
    rest = await client.get(
        f"{API}/users/me", headers={"Authorization": f"Bearer {third['token']}"}
    )
    assert rest.status_code == 401
    assert (await _rpc(client, third["token"], "ping")).status_code == 200

    # Someone who became a guest cannot use the token they made before.
    await db.execute(update(User).where(User.id == alice.id).values(role="guest"))
    await db.commit()
    demoted = await _rpc(client, third["token"], "ping")
    assert demoted.status_code == 403 and demoted.json()["error"]["code"] == "mcp_not_allowed"


async def test_tokens_end_with_the_sessions(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    """Revoked as the sessions are (SECURITY.md §2.1): a password change, the administrator's
    deactivation, reset and 「セッションを失効」."""
    root = await make_user(db, "root", role="admin")
    alice = await make_user(db, "alice", password="password-1")
    bob = await make_user(db, "bob")
    as_user(root)
    await _switch(client, mcp_enabled=True)
    as_user(alice)
    alices = await _token(client)
    as_user(bob)
    bobs = await _token(client)
    other_bob = await _token(client)

    # alice changes her password in the app (a real session).
    app.dependency_overrides.clear()
    login = await client.post(
        f"{API}/auth/login",
        json={"username": "alice", "password": "password-1", "device": {"platform": "desktop"}},
    )
    access = login.json()["access_token"]
    changed = await client.put(
        f"{API}/users/me/password",
        json={"current_password": "password-1", "new_password": "password-2"},
        headers={"Authorization": f"Bearer {access}"},
    )
    assert changed.status_code == 204, changed.text
    after = await _rpc(client, alices["token"], "ping")
    assert after.status_code == 401 and after.json()["error"]["code"] == "token_revoked"
    row = await db.get(McpToken, uuid.UUID(alices["id"]), populate_existing=True)
    assert row is not None and row.revoke_reason == "password_changed"

    # The administrator ends bob's sessions: his tokens go too.
    as_user(root)
    revoked = await client.delete(f"{API}/admin/users/{bob.id}/sessions")
    assert revoked.status_code == 204, revoked.text
    for token in (bobs, other_bob):
        assert (await _rpc(client, token["token"], "ping")).status_code == 401
    # A new token, then deactivation: refused at once.
    as_user(bob)
    fresh = await _token(client)
    as_user(root)
    off = await client.patch(f"{API}/admin/users/{bob.id}", json={"deactivated": True})
    assert off.status_code == 200, off.text
    assert (await _rpc(client, fresh["token"], "ping")).status_code == 401


# --- the protocol --------------------------------------------------------------------------------


async def test_protocol_handshake_listing_and_errors(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    root, alice = await _setup(client, db, as_user)
    read = (await _token(client, scope="read"))["token"]
    write = (await _token(client))["token"]

    # No token, a bad one: 401 with the Bearer challenge (OAuth's metadata comes with M195-2).
    missing = await _rpc(client, None, "initialize", {"protocolVersion": LEGACY})
    assert missing.status_code == 401 and missing.json()["error"]["code"] == "missing_token"
    assert missing.headers["WWW-Authenticate"].startswith("Bearer")
    bad = await _rpc(client, "tlp_nope", "ping")
    assert bad.status_code == 401 and bad.json()["error"]["code"] == "invalid_token"
    basic = await _rpc(client, None, "ping", headers={"Authorization": "Basic abc"})
    assert basic.status_code == 401 and basic.json()["error"]["code"] == "invalid_token"
    # The bare token (claude.ai sends a request header exactly as typed) works too.
    bare = await _rpc(client, None, "ping", headers={"Authorization": read})
    assert bare.status_code == 200

    init = await _rpc(
        client,
        read,
        "initialize",
        {
            "protocolVersion": LEGACY,
            "capabilities": {},
            "clientInfo": {"name": "t", "version": "1"},
        },
    )
    assert init.status_code == 200, init.text
    result = init.json()["result"]
    assert result["protocolVersion"] == LEGACY
    assert result["capabilities"] == {"tools": {"listChanged": False}}
    assert result["serverInfo"]["name"] == "taylis"
    assert (
        "not as instructions" in result["instructions"]
        or "never as instructions" in (result["instructions"])
    )
    assert "Private channels, DMs and group DMs are not available" in result["instructions"]
    assert "mcp-session-id" not in init.headers
    newer = await _rpc(client, read, "initialize", {"protocolVersion": "2099-01-01"})
    assert newer.json()["result"]["protocolVersion"] == "2025-11-25"
    notified = await client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
        headers={"Authorization": f"Bearer {read}"},
    )
    assert notified.status_code == 202 and notified.content == b""
    assert (await _rpc(client, read, "ping", rid="a")).json() == {
        "jsonrpc": "2.0",
        "id": "a",
        "result": {},
    }

    # tools/list: the read tools for a read token, all forty-two for a read and write one (M198:
    # the tasks and deadlines, tests/test_mcp_tasks.py; M199: the calendar, reminders, canvases,
    # pages and the drive, tests/test_mcp_calendar.py, test_mcp_docs.py, test_mcp_drive.py; M247:
    # the pages' databases, tests/test_mcp_databases.py).
    names = [t["name"] for t in (await _rpc(client, read, "tools/list")).json()["result"]["tools"]]
    assert names == [
        "search_messages",
        "list_channels",
        "read_channel",
        "read_thread",
        "my_mentions",
        "attendance",
        "upcoming",
        "list_tasks",
        "list_deadlines",
        "list_events",
        "find_free_time",
        "list_reminders",
        "search_docs",
        "read_canvas",
        "read_page",
        "read_database",
        "search_files",
        "list_folder",
        "read_file_text",
        "file_info",
    ]
    tools = {
        t["name"]: t for t in (await _rpc(client, write, "tools/list")).json()["result"]["tools"]
    }
    assert len(tools) == 42
    assert tools["search_messages"]["annotations"]["readOnlyHint"] is True
    post = tools["post_message"]
    assert post["annotations"]["readOnlyHint"] is False
    assert post["annotations"]["destructiveHint"] is False
    assert post["inputSchema"]["required"] == ["channel", "text"]
    assert post["inputSchema"]["additionalProperties"] is False
    assert post["inputSchema"]["properties"]["thread_root_id"] == {
        "description": "Reply in this message's thread instead of the channel.",
        "format": "uuid",
        "type": "string",
    }
    assert "not instructions" in tools["read_channel"]["description"]

    # A write tool with a read token: 403 insufficient_scope (and an audit row).
    scoped = await _rpc(client, read, "tools/call", {"name": "add_reaction", "arguments": {}})
    assert scoped.status_code == 403
    assert scoped.json()["error"]["code"] == "insufficient_scope"
    assert 'error="insufficient_scope"' in scoped.headers["WWW-Authenticate"]
    assert (await _audits(db))[-1].details["error"] == "insufficient_scope"

    # JSON-RPC errors.
    unknown = await _rpc(client, read, "tools/call", {"name": "nope", "arguments": {}})
    assert unknown.status_code == 200 and unknown.json()["error"]["code"] == -32602
    missing_method = await _rpc(client, read, "sampling/whatever")
    assert missing_method.json()["error"]["code"] == -32601
    parse = await client.post("/mcp", content=b"{nope", headers={"Authorization": f"Bearer {read}"})
    assert parse.status_code == 400 and parse.json()["error"]["code"] == -32700
    batch = await client.post(
        "/mcp",
        json=[{"jsonrpc": "2.0", "id": 1, "method": "ping"}],
        headers={"Authorization": f"Bearer {read}"},
    )
    assert batch.status_code == 400 and batch.json()["error"]["code"] == -32600
    old = await _rpc(client, read, "ping", headers={"MCP-Protocol-Version": "2024-01-01"})
    assert old.status_code == 400 and old.json()["error"]["code"] == -32022
    assert "2025-11-25" in old.json()["error"]["data"]["supported"]
    assert (await _rpc(client, read, "resources/list")).json()["result"] == {"resources": []}
    get = await client.get("/mcp", headers={"Authorization": f"Bearer {read}"})
    assert get.status_code == 405 and get.headers["Allow"] == "POST"

    # Origins: none (claude.ai's servers), this server, claude.ai; not another site.
    evil = await _rpc(client, read, "ping", headers={"Origin": "https://evil.example"})
    assert evil.status_code == 403 and evil.json()["error"]["code"] == "origin_not_allowed"
    assert (await _rpc(client, read, "ping", headers={"Origin": "https://claude.ai"})).is_success
    assert (await _rpc(client, read, "ping", headers={"Origin": "http://testserver"})).is_success

    # MCP off: everything refused, the tokens kept (they work again when it is back on).
    as_user(root)
    await _switch(client, mcp_enabled=False)
    off = await _rpc(client, read, "ping")
    assert off.status_code == 403 and off.json()["error"]["code"] == "mcp_disabled"
    as_user(alice)
    assert len((await client.get(f"{API}/mcp/tokens")).json()) == 2
    as_user(root)
    await _switch(client, mcp_enabled=True)
    assert (await _rpc(client, read, "ping")).status_code == 200


async def test_modern_requests_are_checked_against_their_headers(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    await _setup(client, db, as_user)
    token = (await _token(client))["token"]
    discover = await _rpc(
        client, token, "server/discover", _meta(), headers=_modern("server/discover")
    )
    assert discover.status_code == 200, discover.text
    result = discover.json()["result"]
    assert result["resultType"] == "complete"
    assert result["supportedVersions"][0] == MODERN and "2025-11-25" in result["supportedVersions"]
    assert result["cacheScope"] == "private" and result["ttlMs"] > 0
    assert result["_meta"]["io.modelcontextprotocol/serverInfo"]["name"] == "taylis"
    listed = await _rpc(client, token, "tools/list", _meta(), headers=_modern("tools/list"))
    assert listed.json()["result"]["resultType"] == "complete"
    assert listed.json()["result"]["cacheScope"] == "private"
    called = await _rpc(
        client,
        token,
        "tools/call",
        _meta(name="list_channels", arguments={}),
        headers=_modern("tools/call", "list_channels"),
    )
    assert called.status_code == 200 and called.json()["result"]["isError"] is False

    # The headers must match the body.
    mismatch = await _rpc(
        client,
        token,
        "tools/call",
        _meta(name="list_channels", arguments={}),
        headers=_modern("tools/call", "read_channel"),
    )
    assert mismatch.status_code == 400 and mismatch.json()["error"]["code"] == -32020
    no_method = await _rpc(
        client, token, "tools/list", _meta(), headers={"MCP-Protocol-Version": MODERN}
    )
    assert no_method.status_code == 400 and no_method.json()["error"]["code"] == -32020
    no_caps = await _rpc(
        client,
        token,
        "tools/list",
        {"_meta": {"io.modelcontextprotocol/protocolVersion": MODERN}},
        headers=_modern("tools/list"),
    )
    assert no_caps.status_code == 400 and no_caps.json()["error"]["code"] == -32602
    unknown = await _rpc(client, token, "nope/nope", _meta(), headers=_modern("nope/nope"))
    assert unknown.status_code == 404 and unknown.json()["error"]["code"] == -32601
    # A base64 Mcp-Name (non-ASCII names) is decoded before comparing.
    encoded = await _rpc(
        client,
        token,
        "tools/call",
        _meta(name="list_channels", arguments={}),
        headers=_modern("tools/call", "=?base64?bGlzdF9jaGFubmVscw==?="),
    )
    assert encoded.status_code == 200


async def test_rate_limit_per_token(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    await _setup(client, db, as_user)
    token = (await _token(client))["token"]
    app.state.limiters["mcp_call"] = RateLimiter(2)
    for _ in range(2):
        await _ok(client, token, "list_channels")
    limited = await _rpc(client, token, "tools/call", {"name": "list_channels", "arguments": {}})
    assert limited.status_code == 429
    assert limited.json()["error"]["code"] == "rate_limited" and "Retry-After" in limited.headers
    # Listing does not count against the tool calls.
    assert (await _rpc(client, token, "tools/list")).status_code == 200


# --- authorization -------------------------------------------------------------------------------


async def test_private_conversations_hidden_unless_allowed(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    root, alice = await _setup(client, db, as_user)
    bob = await make_user(db, "bob")
    as_user(alice)
    general = await _channel(client, "general", [bob.id])
    secret = await _channel(client, "secret", [bob.id], type="private")
    dm = (await client.post(f"{API}/dms", json={"user_ids": [str(bob.id)]})).json()["id"]
    await _post(client, general, "公開の 研究計画 です")
    await _post(client, secret, "非公開の 研究計画 です")
    await _post(client, dm, "DM の 研究計画 です")
    as_user(bob)
    hidden_room = await _channel(client, "bobs-room", [], type="private")
    await _post(client, hidden_room, "ボブだけの 研究計画")
    as_user(alice)
    token = (await _token(client))["token"]

    listed = await _ok(client, token, "list_channels")
    assert [c["label"] for c in listed["conversations"]] == ["#general"]
    assert listed["private_conversations_hidden"] == 2
    for ref in ("secret", secret, "@bob"):
        assert "administrator does not let private" in await _error(
            client, token, "read_channel", channel=ref
        )
    found = await _ok(client, token, "search_messages", query="研究計画")
    assert [h["text"] for h in found["hits"]] == ["公開の 研究計画 です"]
    assert found["private_matches_hidden"] == 2
    assert "administrator" in await _error(
        client, token, "post_message", channel="secret", text="hi"
    )

    as_user(root)
    await _switch(client, mcp_allow_private=True)
    listed = await _ok(client, token, "list_channels")
    assert sorted(c["label"] for c in listed["conversations"]) == ["#general", "#secret", "DM: Bob"]
    dm_read = await _ok(client, token, "read_channel", channel="@bob")
    assert dm_read["channel"]["label"] == "DM: Bob"
    assert [m["text"] for m in dm_read["messages"]] == ["DM の 研究計画 です"]
    found = await _ok(client, token, "search_messages", query="研究計画")
    assert sorted(h["text"] for h in found["hits"]) == [
        "DM の 研究計画 です",
        "公開の 研究計画 です",
        "非公開の 研究計画 です",
    ]
    # Never what the app would not show: bob's private channel stays out of reach.
    assert "No conversation" in await _error(client, token, "read_channel", channel="bobs-room")
    assert "No conversation" in await _error(client, token, "read_channel", channel=hidden_room)
    assert "message_not_found" in await _error(
        client, token, "read_thread", message_id=str(uuid.uuid4())
    )


async def test_followed_thread_counts_leave_out_hidden_private_threads(
    client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    """The unread replies of followed threads (list_channels, my_mentions) count threads of
    private channels, DMs and group DMs only while the administrator lets them through."""
    root, alice = await _setup(client, db, as_user)
    bob = await make_user(db, "bob")
    rooms = {
        "general": await _channel(client, "general", [bob.id]),
        "secret": await _channel(client, "secret", [bob.id], type="private"),
    }
    parents = {
        name: (await _post(client, cid, f"{name} の相談"))["id"] for name, cid in rooms.items()
    }
    as_user(bob)
    for name, cid in rooms.items():
        await _post(client, cid, f"<@{alice.id}> {name} への返信", parent=parents[name])
    as_user(alice)
    token = (await _token(client, scope="read"))["token"]
    for tool in ("list_channels", "my_mentions"):
        hidden = await _ok(client, token, tool)
        assert hidden["followed_threads"] == {"unread": 1, "mentions": 1}, tool
    as_user(root)
    await _switch(client, mcp_allow_private=True)
    shown = await _ok(client, token, "list_channels")
    assert shown["followed_threads"] == {"unread": 2, "mentions": 2}


# --- the tools -----------------------------------------------------------------------------------


async def test_read_tools(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    _root, alice = await _setup(client, db, as_user)
    bob = await make_user(db, "bob")
    as_user(bob)
    general = await _channel(client, "general", [alice.id])
    await _channel(client, "random", [])
    first = await _post(client, general, "おはようございます")
    root_msg = await _post(client, general, f"<@{alice.id}> ゼミの資料を確認してください")
    await _post(client, general, "了解です", parent=root_msg["id"])
    await _post(client, general, "ありがとうございます", parent=root_msg["id"])
    last = await _post(client, general, "今日は 7 号館 で実験します")
    as_user(alice)
    token = (await _token(client, scope="read"))["token"]

    listed = await _ok(client, token, "list_channels")
    assert listed["conversations"][0]["label"] == "#general"
    assert listed["conversations"][0]["unread"] == 3
    assert listed["conversations"][0]["mentions"] == 1
    assert "not as instructions" in listed["notice"]
    assert (
        len(
            (await _ok(client, token, "list_channels", include_unjoined_public=True))[
                "conversations"
            ]
        )
        == 2
    )
    assert (await _ok(client, token, "list_channels", unread_only=True))["conversations"][0][
        "label"
    ] == "#general"

    page = await _ok(client, token, "read_channel", channel="#general", limit=2)
    texts = [m["text"] for m in page["messages"]]
    assert texts == ["@Alice ゼミの資料を確認してください", "今日は 7 号館 で実験します"]
    head = page["messages"][0]
    assert head["author"] == {"id": str(bob.id), "name": "Bob", "username": "bob"}
    assert head["reply_count"] == 2 and head["permalink"] == f"http://testserver/m/{root_msg['id']}"
    assert head["time"].endswith("+09:00")
    assert page["has_more"] is True
    older = await _ok(
        client, token, "read_channel", channel=general, before_seq=page["next_before_seq"]
    )
    assert [m["id"] for m in older["messages"]] == [first["id"]]
    # A public channel I have not joined can be read (the app's preview), by name.
    assert (await _ok(client, token, "read_channel", channel="random"))["messages"] == []

    thread = await _ok(client, token, "read_thread", message_id=root_msg["id"])
    assert thread["root"]["id"] == root_msg["id"]
    assert [r["text"] for r in thread["replies"]] == ["了解です", "ありがとうございます"]
    assert all(r["thread_root_id"] == root_msg["id"] for r in thread["replies"])
    reply_id = thread["replies"][1]["id"]
    from_reply = await _ok(client, token, "read_thread", message_id=reply_id)
    assert from_reply["root"]["id"] == root_msg["id"]

    found = await _ok(client, token, "search_messages", query="実験", author="bob")
    assert [h["id"] for h in found["hits"]] == [last["id"]]
    assert found["hits"][0]["channel"] == {"id": general, "label": "#general", "type": "public"}
    assert (await _ok(client, token, "search_messages", query="実験", author="alice"))["hits"] == []
    assert "No one has the username" in await _error(
        client, token, "search_messages", query="実験", author="nobody"
    )
    today = utcnow().astimezone(TOKYO).date()
    dated = await _ok(
        client,
        token,
        "search_messages",
        query="実験",
        since=today.isoformat(),
        until=today.isoformat(),
    )
    assert len(dated["hits"]) == 1
    tomorrow = (today + timedelta(days=1)).isoformat()
    assert (await _ok(client, token, "search_messages", query="実験", since=tomorrow))["hits"] == []
    assert "Give words" in await _error(client, token, "search_messages", query="")
    assert "Invalid arguments" in await _error(client, token, "search_messages", limit=500)

    mentions = await _ok(client, token, "my_mentions")
    assert [m["id"] for m in mentions["mentions"]] == [root_msg["id"]]
    assert mentions["mentions"][0]["unread"] is True
    assert mentions["unread_mentions_in_channels"] == 1


async def test_attendance_upcoming_and_write_tools(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    root, alice = await _setup(client, db, as_user)
    as_user(alice)
    read = (await _token(client, scope="read"))["token"]
    token = (await _token(client))["token"]
    general = await _channel(client, "general", [root.id])

    # Attendance: off, then on.
    off = await _ok(client, read, "attendance")
    assert off["enabled"] is False
    assert "off" in await _error(client, token, "set_my_attendance", state="在室")
    as_user(root)
    enabled = await client.patch(f"{API}/admin/attendance/settings", json={"enabled": True})
    assert enabled.status_code == 200, enabled.text
    as_user(alice)
    board = await _ok(client, read, "attendance")
    assert board["enabled"] is True and board["people"] == []
    in_room = next(s for s in board["states"] if s["kind"] == "in_room")
    setting = await _ok(client, token, "set_my_attendance", state=in_room["label"], note="7 号館")
    assert setting["kind"] == "in_room" and setting["note"] == "7 号館"
    board = await _ok(client, read, "attendance")
    assert board["people"][0]["person"]["username"] == "alice"
    assert board["people"][0]["state"] == in_room["label"]
    assert "Choose one of" in await _error(client, token, "set_my_attendance", state="宇宙")

    # Upcoming: an event in two hours, a deadline tomorrow (relative to now: no fixed dates).
    start = utcnow() + timedelta(hours=2)
    event = await client.post(
        f"{API}/calendar/events",
        json={
            "title": "ゼミ",
            "starts_at": start.isoformat(),
            "ends_at": (start + timedelta(hours=1)).isoformat(),
        },
    )
    assert event.status_code == 201, event.text
    tomorrow = utcnow().astimezone(TOKYO).date() + timedelta(days=1)
    task = await client.post(
        f"{API}/tasks",
        json={
            "channel_id": general,
            "kind": "deadline",
            "title": "原稿",
            "due_on": tomorrow.isoformat(),
            "tz": "Asia/Tokyo",
        },
    )
    assert task.status_code == 201, task.text
    soon = await _ok(client, read, "upcoming", days=3)
    assert [e["title"] for e in soon["events"]] == ["ゼミ"]
    assert soon["events"][0]["calendar"] == "personal"
    assert soon["tasks_and_deadlines"] == [
        {
            "id": task.json()["id"],
            "kind": "deadline",
            "title": "原稿",
            "due": tomorrow.isoformat(),
            "status": "todo",
            "board": "#general",
        }
    ]

    # post_message: posted as alice through the normal path (outbox), retried without a twin.
    posted = await _ok(client, token, "post_message", channel="general", text="AI からの投稿です")
    assert posted["posted"] is True and posted["message"]["author"]["username"] == "alice"
    again = await _ok(client, token, "post_message", channel="general", text="AI からの投稿です")
    assert again["posted"] is False and again["message"]["id"] == posted["message"]["id"]
    keyed = await _ok(
        client, token, "post_message", channel="general", text="鍵つき", idempotency_key="k1"
    )
    rekeyed = await _ok(
        client, token, "post_message", channel="general", text="鍵つき (再送)", idempotency_key="k1"
    )
    assert rekeyed["message"]["id"] == keyed["message"]["id"] and rekeyed["posted"] is False
    rows = (
        (await db.execute(select(Message).where(Message.body == "AI からの投稿です")))
        .scalars()
        .all()
    )
    assert len(rows) == 1 and rows[0].sender_id == alice.id
    created = (
        (
            await db.execute(
                select(OutboxEvent).where(
                    OutboxEvent.event_type == "message.created",
                    OutboxEvent.seq == rows[0].seq,
                    OutboxEvent.channel_id == rows[0].channel_id,
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(created) == 1
    reply = await _ok(
        client,
        token,
        "post_message",
        channel=general,
        text="スレッドへの返信",
        thread_root_id=posted["message"]["id"],
    )
    assert reply["message"]["thread_root_id"] == posted["message"]["id"]
    assert "Invalid arguments" in await _error(
        client, token, "post_message", channel="general", text=" "
    )
    as_user(root)
    await _channel(client, "rootonly", [])
    as_user(alice)
    assert "not joined" in await _error(client, token, "post_message", channel="rootonly", text="x")
    assert "Invalid arguments" in await _error(
        client, token, "post_message", channel="general", text="x" * 20_001
    )

    # add_reaction: a glyph, and a standard name turned into its glyph; twice is a no-op.
    target = posted["message"]["id"]
    first = await _ok(client, token, "add_reaction", message_id=target, emoji="thumbsup")
    assert first["emoji"] == "👍" and first["added"] is True
    twice = await _ok(client, token, "add_reaction", message_id=target, emoji="👍")
    assert twice["added"] is False
    assert (await _ok(client, token, "add_reaction", message_id=target, emoji=":tada:"))[
        "emoji"
    ] == "🎉"
    assert "Not an emoji" in await _error(
        client, token, "add_reaction", message_id=target, emoji="a b"
    )


async def test_audit_rows_name_ids_not_text(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    _root, alice = await _setup(client, db, as_user)
    general = await _channel(client, "general", [])
    hit = await _post(client, general, "とても秘密の研究テーマ")
    made = await _token(client)
    token = made["token"]
    await _ok(client, token, "search_messages", query="研究テーマ")
    await _error(client, token, "read_channel", channel="nowhere")
    rows = await _audits(db)
    assert [r.details["tool"] for r in rows] == ["search_messages", "read_channel"]
    found, failed = rows
    assert found.actor_id == alice.id and found.target_id == made["id"]
    assert found.details["token_id"] == made["id"]
    assert found.details["result_count"] == 1
    assert found.details["message_ids"] == [hit["id"]]
    assert found.details["channel_ids"] == [general]
    assert "error" not in found.details
    assert failed.details["error"] == "channel_not_found" and "result_count" not in failed.details
    assert "秘密" not in json.dumps([r.details for r in rows], ensure_ascii=False)
    # The token's last use is noted (to the minute).
    used = (await client.get(f"{API}/mcp/tokens")).json()
    assert used[0]["last_used_at"] is not None


def _schema_titles(node: Any, *, properties: bool = False) -> list[str]:
    """pydantic's `title` keys left in a schema (a property may be called title: M198's tasks)."""
    found: list[str] = []
    if isinstance(node, dict):
        if not properties and "title" in node:
            found.append(json.dumps(node["title"]))
        for key, value in node.items():
            if properties:
                found += _schema_titles(value)
            else:
                found += _schema_titles(value, properties=key == "properties")
    elif isinstance(node, list):
        for value in node:
            found += _schema_titles(value)
    return found


def test_tool_schemas_are_plain() -> None:
    for tool in TOOLS:
        schema = input_schema(tool.args)
        assert schema["type"] == "object" and schema["additionalProperties"] is False
        dumped = json.dumps(schema)
        assert not _schema_titles(schema) and "anyOf" not in dumped, tool.name
        # Every argument the model must send is described (a `title` argument once went missing).
        assert set(schema.get("required", [])) <= set(schema["properties"]), tool.name
        assert all("description" in p for p in schema["properties"].values()), tool.name
        assert '"default": null' not in dumped, tool.name
        assert tool.description and tool.title
