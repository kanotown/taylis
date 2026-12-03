from uuid import UUID

from fastapi import APIRouter, Request, Response

from app import i18n
from app.core.db import Db
from app.core.errors import rate_limited
from app.core.ratelimit import RateLimiter
from app.modules.auth import web_session
from app.modules.auth.deps import InviteManager, UsersManager
from app.modules.auth.schemas import TokenResponse
from app.modules.invites import service
from app.modules.invites.schemas import (
    InviteAccept,
    InviteCreate,
    InviteCreated,
    InviteOut,
    InvitePreviewOut,
    InviteRecover,
)
from app.modules.sso import config as sign_in
from app.modules.sso.schemas import RecoveryInviteCreate

router = APIRouter(tags=["invites"])


def _client_ip(request: Request) -> str | None:
    return request.client.host[:45] if request.client else None


def _throttle(request: Request) -> None:
    limiter: RateLimiter = request.app.state.limiters["invite"]
    key = _client_ip(request) or "unknown"
    if not limiter.try_acquire(key):
        raise rate_limited(limiter.retry_after_seconds(key))


def _locale(request: Request) -> str | None:
    return i18n.from_accept_language(request.headers.get("accept-language"))


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"


@router.post("/admin/invites", response_model=InviteCreated, status_code=201)
async def create_invite(actor: InviteManager, body: InviteCreate, db: Db) -> InviteCreated:
    """Issue an invite link (M12h). The token appears only in this response."""
    invite, token = await service.create(db, actor, body)
    return InviteCreated(invite=invite, token=token)


@router.get("/admin/invites", response_model=list[InviteOut])
async def list_invites(_: InviteManager, db: Db) -> list[InviteOut]:
    return await service.list_invites(db)


@router.delete("/admin/invites/{invite_id}", status_code=204)
async def revoke_invite(invite_id: UUID, actor: InviteManager, db: Db) -> None:
    await service.revoke(db, actor, invite_id)


@router.post(
    "/admin/users/{user_id}/recovery-invite",
    response_model=InviteCreated,
    status_code=201,
    tags=["admin"],
)
async def create_recovery_invite(
    user_id: UUID, actor: UsersManager, body: RecoveryInviteCreate, db: Db
) -> InviteCreated:
    """M214 (docs/SIGN_IN.md §5.6): a recovery link for someone who lost every way to sign in (a
    graduate's university account): one use, 72 hours by default (1-168). It is
    `<server>/invite/<token>` like an invite; the token appears only here. The person's earlier
    unused recovery links are revoked."""
    invite, token = await service.create_recovery(db, actor, user_id, body)
    return InviteCreated(invite=invite, token=token)


@router.get("/invites/{token}", response_model=InvitePreviewOut)
async def preview_invite(token: str, request: Request, db: Db) -> InvitePreviewOut:
    """No login: who invites, which channels, until when; M214 also `kind` (join / recover), the
    account a recovery link is for, and the `methods` one can join with here. 404 unknown, 410 no
    longer usable, 403 account_disabled (a recovery link of a deactivated account)."""
    _throttle(request)
    return await service.preview(
        db, token, request.app.state.settings, sign_in.from_state(request.app.state)
    )


@router.post("/invites/{token}/accept", response_model=TokenResponse, status_code=201)
async def accept_invite(
    token: str, body: InviteAccept, request: Request, response: Response, db: Db
) -> TokenResponse:
    """Create the account and log it in; the response is the same as POST /auth/login. M214:
    `password` or `sso` (a claim ticket of Google / Apple), exactly one. 409 username_taken /
    email_taken / identity_in_use / invite_kind_mismatch, 401 invalid_ticket."""
    _throttle(request)
    _no_store(response)
    tokens = await service.accept(
        db,
        token,
        body,
        request.app.state.settings,
        _client_ip(request),
        config=sign_in.from_state(request.app.state),
        locale=_locale(request),
    )
    if web_session.is_web(body.device.platform):
        web_session.issue(response, request, tokens)
    return tokens


@router.post("/invites/{token}/recover", response_model=TokenResponse)
async def recover_with_invite(
    token: str, body: InviteRecover, request: Request, response: Response, db: Db
) -> TokenResponse:
    """M214: a recovery link sets the account's password (`password`) or links the account of a
    claim ticket (`sso`), then signs in. 409 invite_kind_mismatch (a join link) / identity_in_use
    / too_many_identities, 403 account_disabled, 401 invalid_ticket."""
    _throttle(request)
    _no_store(response)
    tokens = await service.recover(
        db,
        token,
        body,
        request.app.state.settings,
        _client_ip(request),
        config=sign_in.from_state(request.app.state),
        locale=_locale(request),
    )
    if web_session.is_web(body.device.platform):
        web_session.issue(response, request, tokens)
    return tokens
