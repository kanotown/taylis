"""M195-1 (docs/MCP.md §4): the app's settings 「Claude などの AI とつなぐ（MCP）」 — the
server's MCP status, and my tokens. Signed in as usual (the tokens themselves never authenticate
these endpoints)."""

from uuid import UUID

from fastapi import APIRouter, Request, Response

from app.core.db import Db
from app.modules.auth.deps import CurrentUser
from app.modules.mcp import tokens
from app.modules.mcp.schemas import McpStatusOut, McpTokenCreate, McpTokenCreated, McpTokenOut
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
    )


@router.get("/tokens", response_model=list[McpTokenOut])
async def list_tokens(user: CurrentUser, db: Db) -> list[McpTokenOut]:
    """My tokens that are not revoked (expired ones too), newest first; also while MCP is off."""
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
    """It stops working at once (404 mcp_token_not_found when not mine or already revoked)."""
    await tokens.revoke_token(db, user, token_id)
    return Response(status_code=204)
