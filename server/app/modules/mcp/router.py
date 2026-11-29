"""M195-1 (docs/MCP.md §4): the app's settings 「Claude などの AI とつなぐ（MCP）」 — the
server's MCP status, and my tokens (and, M195-2, my AI apps' OAuth connections). M195-2 (§11.5):
the consent page's API, answering an AI app's sign-in. Signed in as usual (MCP tokens never
authenticate these endpoints)."""

from uuid import UUID

from fastapi import APIRouter, Request, Response

from app.core.db import Db
from app.core.time import utcnow
from app.modules.auth.deps import CurrentUser
from app.modules.mcp import oauth, tokens
from app.modules.mcp.schemas import (
    McpOAuthApprove,
    McpOAuthRedirectOut,
    McpOAuthRequestOut,
    McpStatusOut,
    McpTokenCreate,
    McpTokenCreated,
    McpTokenOut,
)
from app.modules.messages.router import public_base_url
from app.modules.workspace import service as workspace

router = APIRouter(prefix="/mcp", tags=["mcp"])


@router.get("", response_model=McpStatusOut)
async def mcp_status(request: Request, user: CurrentUser, db: Db) -> McpStatusOut:
    """Whether MCP is on here (and private conversations with it), the endpoint to register in
    the AI client, and whether I may make tokens."""
    enabled, allow_private = await workspace.mcp_switches(db)
    return McpStatusOut(
        enabled=enabled,
        allow_private=allow_private,
        endpoint_url=f"{public_base_url(request)}/mcp",
        can_create=enabled and tokens.may_use(user),
        max_tokens=request.app.state.settings.mcp_max_tokens_per_user,
        oauth=True,
    )


@router.get("/tokens", response_model=list[McpTokenOut])
async def list_tokens(user: CurrentUser, db: Db) -> list[McpTokenOut]:
    """My tokens and AI app connections (kind oauth) that are not revoked (expired ones too),
    newest first; also while MCP is off."""
    return await tokens.list_tokens(db, user)


@router.post("/tokens", response_model=McpTokenCreated, status_code=201)
async def create_token(
    body: McpTokenCreate, user: CurrentUser, db: Db, request: Request
) -> McpTokenCreated:
    """A new token, returned this once (only its hash is kept). 403 mcp_disabled while MCP is
    off, mcp_not_allowed for guests; 409 mcp_token_limit past the live tokens one may hold."""
    return await tokens.create_token(
        db, user, body, max_tokens=request.app.state.settings.mcp_max_tokens_per_user
    )


@router.delete("/tokens/{token_id}", status_code=204)
async def revoke_token(token_id: UUID, user: CurrentUser, db: Db) -> Response:
    """It stops working at once (404 mcp_token_not_found when not mine or already revoked). For
    an AI app's connection: 「接続を解除」 (its access and refresh tokens end)."""
    await tokens.revoke_token(db, user, token_id)
    return Response(status_code=204)


@router.get("/oauth/requests/{request_id}", response_model=McpOAuthRequestOut)
async def oauth_request(request_id: UUID, user: CurrentUser, db: Db) -> McpOAuthRequestOut:
    """The consent page (/connect/<id>): which app asks, where the person goes back to, what it
    asks for, and whether it can be approved (`state`). 404 oauth_request_not_found, 409
    oauth_request_answered."""
    return await oauth.describe_request(db, user, request_id, utcnow())


@router.post("/oauth/requests/{request_id}/approve", response_model=McpOAuthRedirectOut)
async def approve_oauth_request(
    request_id: UUID, body: McpOAuthApprove, user: CurrentUser, db: Db, request: Request
) -> McpOAuthRedirectOut:
    """Allow the app (what it asked for, or reading only): the page then goes to `redirect_to`,
    the app's address with a one-time code. 403 mcp_disabled / mcp_not_allowed, 404, 409
    oauth_request_answered / mcp_connection_limit, 410 oauth_request_expired."""
    redirect_to = await oauth.approve(
        db,
        user,
        request_id,
        body.scope,
        base_url=public_base_url(request),
        max_connections=request.app.state.settings.mcp_max_oauth_connections_per_user,
        now=utcnow(),
    )
    return McpOAuthRedirectOut(redirect_to=redirect_to)


@router.post("/oauth/requests/{request_id}/deny", response_model=McpOAuthRedirectOut)
async def deny_oauth_request(
    request_id: UUID, user: CurrentUser, db: Db, request: Request
) -> McpOAuthRedirectOut:
    """Say no: the app hears access_denied at `redirect_to`. Also when the request has expired,
    MCP is off or the person may not use it (the way back to the app). 404, 409 answered."""
    redirect_to = await oauth.deny(
        db, user, request_id, base_url=public_base_url(request), now=utcnow()
    )
    return McpOAuthRedirectOut(redirect_to=redirect_to)
