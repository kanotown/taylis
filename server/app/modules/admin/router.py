from uuid import UUID

from fastapi import APIRouter, Request

from app.core.db import Db
from app.core.roles import has_capability
from app.modules.admin import service
from app.modules.admin.schemas import (
    AdminUserCreate,
    AdminUserCreated,
    AdminUserOut,
    AdminUserUpdate,
    TemporaryPasswordOut,
    to_admin_out,
)
from app.modules.auth.deps import ProfileEditor, UsersManager, UsersViewer
from app.modules.sso import config as sign_in
from app.modules.sso import methods as sign_in_methods
from app.modules.sso import repository as sso_repo
from app.modules.totp import service as totp

router = APIRouter(prefix="/admin", tags=["admin"])


@router.post("/users", response_model=AdminUserCreated, status_code=201)
async def create_user(actor: UsersManager, body: AdminUserCreate, db: Db) -> AdminUserCreated:
    user, temporary = await service.create_user(db, body, actor=actor)
    return AdminUserCreated(user=to_admin_out(user), temporary_password=temporary)


@router.get("/users", response_model=list[AdminUserOut])
async def list_users(actor: UsersViewer, request: Request, db: Db) -> list[AdminUserOut]:
    users = await service.list_users(db)
    private = has_capability(actor, "users.view_private")
    with_totp = await totp.enabled_user_ids(db, [u.id for u in users]) if private else set()
    rows = [to_admin_out(u, totp_enabled=u.id in with_totp, private=private) for u in users]
    if has_capability(actor, "users.manage"):
        # M214 (docs/SIGN_IN.md §5.8): who signs in how, and who cannot at all.
        config = sign_in.from_state(request.app.state)
        identities = await sso_repo.identities_by_user(db, [u.id for u in users])
        for user, row in zip(users, rows, strict=True):
            found, can = sign_in_methods.summary(user, identities.get(user.id, []), config)
            row.sign_in_methods = found  # type: ignore[assignment]
            row.can_sign_in = can
    return rows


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
