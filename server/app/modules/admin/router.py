from uuid import UUID

from fastapi import APIRouter, Request

from app.core.db import Db
from app.core.roles import has_capability
from app.modules.admin import merge, service
from app.modules.admin.schemas import (
    AccountMergePreviewOut,
    AccountMergeRequest,
    AdminUserCreate,
    AdminUserCreated,
    AdminUserOut,
    AdminUserUpdate,
    DesktopPlacesReset,
    DesktopPlacesResetOut,
    MergeChannelOut,
    TemporaryPasswordOut,
    to_admin_out,
)
from app.modules.admin.views import admin_rows
from app.modules.auth.deps import ProfileEditor, UsersManager, UsersViewer, WorkspaceAdmin
from app.modules.channels.models import Channel
from app.modules.sso import config as sign_in
from app.modules.sso import methods as sign_in_methods

router = APIRouter(prefix="/admin", tags=["admin"])


@router.post("/users", response_model=AdminUserCreated, status_code=201)
async def create_user(actor: UsersManager, body: AdminUserCreate, db: Db) -> AdminUserCreated:
    user, temporary = await service.create_user(db, body, actor=actor)
    return AdminUserCreated(user=to_admin_out(user), temporary_password=temporary)


@router.get("/users", response_model=list[AdminUserOut])
async def list_users(actor: UsersViewer, request: Request, db: Db) -> list[AdminUserOut]:
    users = await service.list_users(db)
    # M214 (docs/SIGN_IN.md §5.8), M242 (§16.6): for administrators also who signs in how, who
    # cannot at all, and who joined with an invite link.
    return await admin_rows(db, actor, users, sign_in.from_state(request.app.state))


@router.patch("/users/{user_id}", response_model=AdminUserOut)
async def update_user(
    user_id: UUID, actor: ProfileEditor, body: AdminUserUpdate, db: Db
) -> AdminUserOut:
    """`role` / `deactivated` / `username`: administrators. `display_name` / `title` (M142):
    managers too, for members and guests (docs/ROLES.md §5)."""
    user = await service.update_user(db, actor, user_id, body)
    return to_admin_out(user, private=has_capability(actor, "users.view_private"))


@router.post("/users/{user_id}/reset-password", response_model=TemporaryPasswordOut)
async def reset_password(user_id: UUID, actor: UsersManager, db: Db) -> TemporaryPasswordOut:
    return TemporaryPasswordOut(temporary_password=await service.reset_password(db, actor, user_id))


@router.delete("/users/{user_id}/sessions", status_code=204)
async def revoke_sessions(user_id: UUID, actor: UsersManager, db: Db) -> None:
    await service.revoke_sessions(db, actor, user_id)


@router.post("/users/{user_id}/anonymize", response_model=AdminUserOut)
async def anonymize_user(
    user_id: UUID, actor: UsersManager, db: Db, request: Request
) -> AdminUserOut:
    """Erase the identity and end all sessions; messages stay under a generic name (M10)."""
    return to_admin_out(await service.anonymize_user(db, actor, user_id, request.app.state.blobs))


# --- M242 (docs/SIGN_IN.md §16): merging a new account into an old one ----------------------------


def _channels_out(channels: list[Channel]) -> list[MergeChannelOut]:
    return [MergeChannelOut(id=channel.id, name=channel.name or "") for channel in channels]


@router.get("/users/{source_id}/merge-preview", response_model=AccountMergePreviewOut)
async def merge_preview(
    source_id: UUID, target_id: UUID, actor: UsersManager, request: Request, db: Db
) -> AccountMergePreviewOut:
    """What merging the new account `source_id` (joined with an invite link) into the old account
    `target_id` would do; nothing is written. 404 user_not_found; 409 cannot_modify_self /
    merge_invalid_pair / merge_source_not_invited / merge_target_in_use / too_many_identities,
    as the merge would answer."""
    found = await merge.preview(db, actor, source_id, target_id)
    plan = found.plan
    config = sign_in.from_state(request.app.state)
    source, target = await admin_rows(db, actor, [plan.source, plan.target], config)
    kinds, _ = sign_in_methods.summary(plan.source, plan.identities, config)  # what moves
    return AccountMergePreviewOut(
        source=source,
        target=target,
        role_after=plan.source.role,  # type: ignore[arg-type]
        sign_in_methods=kinds,  # type: ignore[arg-type]
        password_moves=plan.password_moves,
        channels_joined=_channels_out([channel for channel, _ in plan.joined]),
        channels_left=_channels_out(plan.left),
        dms_moved=len(plan.dms_moved),
        dms_kept=len(plan.dms_kept),
        messages=found.messages,
        reactions=found.reactions,
    )


@router.post("/users/{source_id}/merge", response_model=AdminUserOut)
async def merge_users(
    source_id: UUID, body: AccountMergeRequest, actor: UsersManager, request: Request, db: Db
) -> AdminUserOut:
    """Merge the new account `source_id` into the old account `body.target_id` (§16.5): sign-in
    methods, role, channels, DMs, posts and reactions move to it, then the new account is
    anonymized. The same 404 / 409 as the preview. Returns the old account as it is now."""
    target = await merge.merge(db, actor, source_id, body.target_id, request.app.state.blobs)
    (row,) = await admin_rows(db, actor, [target], sign_in.from_state(request.app.state))
    return row


@router.post("/desktop-places/reset", response_model=DesktopPlacesResetOut)
async def reset_desktop_places(
    actor: WorkspaceAdmin, body: DesktopPlacesReset, db: Db
) -> DesktopPlacesResetOut:
    """2026-12-20 (docs/MOBILE_UI.md §35.7) 「全員の配置を既定に戻す」: every account's own
    placements of the desktop's places go (the rail's visibility, the order and the phones' tiles
    stay). `dry_run` only counts (the confirmation)."""
    count = await service.reset_desktop_places(db, actor, dry_run=body.dry_run)
    return DesktopPlacesResetOut(count=count)
