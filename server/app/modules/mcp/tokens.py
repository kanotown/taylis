"""The MCP server's access tokens (M195-1, docs/MCP.md §4).

A personal access token is `tlp_` + 32 random bytes (base64url). Only its SHA-256 is stored; the
token is shown once. It authenticates the MCP endpoint only (never the REST API) and acts as its
person: everything a tool reads or writes goes through the same services, and the same
authorization, as the app.

`authenticate` turns the bearer value of a request into an `McpPrincipal`: a personal token, or
(M195-2, docs/MCP.md §11) an OAuth access token (`tla_`, issued by oauth.py for one connection, a
`mcp_tokens` row of kind 'oauth'). The endpoint and the tools see the principal only.
"""

import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from urllib.parse import urlsplit

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, conflict, forbidden, not_found, unauthorized
from app.core.roles import PERSON_ROLES
from app.core.security import hash_token
from app.core.time import utcnow
from app.modules.audit import service as audit
from app.modules.mcp.models import McpOAuthClient, McpOAuthToken, McpToken
from app.modules.mcp.schemas import McpTokenCreate, McpTokenCreated, McpTokenOut
from app.modules.users.models import User
from app.modules.workspace import service as workspace

TOKEN_PREFIX = "tlp_"
# M195-2: OAuth access and refresh tokens (oauth.py).
ACCESS_PREFIX = "tla_"
REFRESH_PREFIX = "tlr_"
# A bearer value longer than this is not one of ours (and is not hashed).
MAX_TOKEN_LENGTH = 128
# last_used_at moves at most once a minute (a burst of calls writes it once).
TOUCH_INTERVAL = timedelta(minutes=1)


@dataclass(frozen=True)
class McpPrincipal:
    """Who an MCP request acts as, and what it may do."""

    user: User
    token_id: uuid.UUID
    # 'personal' (a token made in the settings) or 'oauth' (a connection an AI app made).
    kind: str
    can_write: bool


def new_secret() -> str:
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def _out(row: McpToken, now: datetime, host: str | None = None) -> McpTokenOut:
    return McpTokenOut(
        id=row.id,
        kind=row.kind,  # type: ignore[arg-type]
        name=row.name,
        scope=row.scope,  # type: ignore[arg-type]
        created_at=row.created_at,
        expires_at=row.expires_at,
        last_used_at=row.last_used_at,
        expired=row.expires_at <= now,
        client_host=host,
    )


def client_host(client: McpOAuthClient | None) -> str | None:
    """Where an OAuth connection came from: its metadata document's host, else the host it sends
    the person back to."""
    if client is None:
        return None
    source = client.client_id if client.kind == "cimd" else next(iter(client.redirect_uris), "")
    try:
        return (urlsplit(source).hostname or "").lower() or None
    except ValueError:
        return None


def may_use(user: User) -> bool:
    """People only: guests (who see a narrower workspace) and bots get no MCP access."""
    return user.role in PERSON_ROLES and user.is_active


def _require_person(user: User) -> None:
    if not may_use(user):
        raise forbidden("mcp_not_allowed", "Guests and bots cannot use MCP")


async def create_token(
    db: AsyncSession, actor: User, data: McpTokenCreate, *, max_tokens: int
) -> McpTokenCreated:
    """POST /mcp/tokens. 403 mcp_disabled while MCP is off, mcp_not_allowed for a guest or a
    bot; 409 mcp_token_limit past `max_tokens` live ones. Audited (`mcp.token_created`, without
    the token)."""
    enabled, _ = await workspace.mcp_switches(db)
    if not enabled:
        raise forbidden("mcp_disabled", "MCP is turned off on this server")
    _require_person(actor)
    # One person's creates in turn, so two at once cannot both pass the count.
    await db.execute(select(User.id).where(User.id == actor.id).with_for_update())
    now = utcnow()
    live = await db.scalar(
        select(func.count())
        .select_from(McpToken)
        .where(
            McpToken.user_id == actor.id,
            McpToken.kind == "personal",
            McpToken.revoked_at.is_(None),
            McpToken.expires_at > now,
        )
    )
    if (live or 0) >= max_tokens:
        raise conflict(
            "mcp_token_limit",
            f"You can have up to {max_tokens} tokens. Revoke one you don't use.",
            details={"max_tokens": max_tokens},
        )
    secret = new_secret()
    row = McpToken(
        user_id=actor.id,
        kind="personal",
        name=data.name,
        scope=data.scope,
        token_hash=hash_token(secret),
        created_at=now,
        expires_at=now + timedelta(days=data.expires_in_days),
    )
    db.add(row)
    await db.flush()
    await audit.record_in_tx(
        db,
        actor_id=actor.id,
        action="mcp.token_created",
        target_type="mcp_token",
        target_id=row.id,
        details={"name": row.name, "scope": row.scope, "expires_at": row.expires_at.isoformat()},
    )
    await db.commit()
    return McpTokenCreated(**_out(row, now).model_dump(), token=secret)


async def list_tokens(db: AsyncSession, actor: User) -> list[McpTokenOut]:
    """GET /mcp/tokens: my tokens and (M195-2) my AI apps' OAuth connections not revoked (expired
    ones too, marked), newest first. Works while MCP is off, so they can still be reviewed and
    revoked."""
    rows = (
        await db.execute(
            select(McpToken, McpOAuthClient)
            .outerjoin(McpOAuthClient, McpOAuthClient.id == McpToken.client_pk)
            .where(McpToken.user_id == actor.id, McpToken.revoked_at.is_(None))
            .order_by(McpToken.created_at.desc(), McpToken.id.desc())
        )
    ).all()
    now = utcnow()
    return [_out(row, now, client_host(client)) for row, client in rows]


async def revoke_token(db: AsyncSession, actor: User, token_id: uuid.UUID) -> None:
    """DELETE /mcp/tokens/{id}: it stops working at once (an OAuth connection: its access and
    refresh tokens). 404 mcp_token_not_found for a token that is not mine or was already
    revoked."""
    row = (
        await db.execute(
            select(McpToken)
            .where(
                McpToken.id == token_id,
                McpToken.user_id == actor.id,
                McpToken.revoked_at.is_(None),
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if row is None:
        raise not_found("mcp_token_not_found", "Token not found")
    row.revoked_at = utcnow()
    row.revoke_reason = "user"
    await audit.record_in_tx(
        db,
        actor_id=actor.id,
        action="mcp.token_revoked",
        target_type="mcp_token",
        target_id=row.id,
        details={"name": row.name, "kind": row.kind, "reason": "user"},
    )
    await db.commit()


async def revoke_all_in_tx(db: AsyncSession, user_id: uuid.UUID, reason: str, now: datetime) -> int:
    """Every live token of a person, with the sessions (SECURITY.md §2.1, §2.3): a password
    change, an administrator's deactivation, reset or 「セッションを失効」, an anonymisation.
    The caller commits."""
    result = await db.execute(
        update(McpToken)
        .where(McpToken.user_id == user_id, McpToken.revoked_at.is_(None))
        .values(revoked_at=now, revoke_reason=reason)
        .returning(McpToken.id)
        .execution_options(synchronize_session=False)
    )
    return len(result.all())


async def _oauth_grant(db: AsyncSession, value: str, resource: str) -> McpToken:
    """The connection an OAuth access token belongs to. It must be live, and issued for this
    server's MCP URL (RFC 8707: a token for another resource is refused)."""
    pair = (
        await db.execute(
            select(McpOAuthToken).where(McpOAuthToken.access_hash == hash_token(value))
        )
    ).scalar_one_or_none()
    row = await db.get(McpToken, pair.token_id) if pair is not None else None
    if pair is None or row is None or row.kind != "oauth":
        raise unauthorized("invalid_token", "Invalid access token")
    if row.revoked_at is not None:
        raise unauthorized("token_revoked", "This connection was revoked")
    now = utcnow()
    if pair.access_expires_at <= now or row.expires_at <= now:
        raise unauthorized("token_expired", "The access token has expired")
    if row.resource != resource:
        raise unauthorized("invalid_token", "The access token was issued for another resource")
    return row


async def authenticate(db: AsyncSession, raw: str, *, resource: str) -> McpPrincipal:
    """The person a bearer value acts as: a personal token (`tlp_`) or an OAuth access token
    (`tla_`) issued for `resource` (this server's MCP URL). 401 invalid_token (unknown),
    token_revoked (revoked, or its person deactivated), token_expired; 403 mcp_not_allowed (a
    guest or a bot by now), password_change_required (an administrator reset the password: the
    tokens were revoked then, so only a token made in between could get here)."""
    value = raw.strip()
    if len(value) > MAX_TOKEN_LENGTH:
        raise unauthorized("invalid_token", "Invalid MCP token")
    if value.startswith(ACCESS_PREFIX):
        row = await _oauth_grant(db, value, resource)
    else:
        if not value.startswith(TOKEN_PREFIX):
            raise unauthorized("invalid_token", "Invalid MCP token")
        found = (
            await db.execute(select(McpToken).where(McpToken.token_hash == hash_token(value)))
        ).scalar_one_or_none()
        if found is None:
            raise unauthorized("invalid_token", "Invalid MCP token")
        if found.revoked_at is not None:
            raise unauthorized("token_revoked", "This MCP token was revoked")
        if found.expires_at <= utcnow():
            raise unauthorized("token_expired", "This MCP token has expired")
        row = found
    user = await db.get(User, row.user_id)
    if user is None or not user.is_active:
        raise unauthorized("token_revoked", "This MCP token was revoked")
    _require_person(user)
    if user.must_change_password:
        raise AppError(403, "password_change_required", "Password change required")
    return McpPrincipal(user=user, token_id=row.id, kind=row.kind, can_write=row.can_write)


async def touch(db: AsyncSession, token_id: uuid.UUID, now: datetime) -> None:
    """Note the use (at most once a minute); the caller commits."""
    await db.execute(
        update(McpToken)
        .where(
            McpToken.id == token_id,
            (McpToken.last_used_at.is_(None)) | (McpToken.last_used_at < now - TOUCH_INTERVAL),
        )
        .values(last_used_at=now)
        .execution_options(synchronize_session=False)
    )
