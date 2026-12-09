"""The administrators' rows of people (GET /admin/users, M242's preview and merge)."""

from collections.abc import Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.roles import has_capability
from app.modules.admin.schemas import AdminUserOut, to_admin_out
from app.modules.invites import repository as invites_repo
from app.modules.sso import methods as sign_in_methods
from app.modules.sso import repository as sso_repo
from app.modules.sso.config import SignInConfig
from app.modules.totp import service as totp
from app.modules.users.models import User


async def admin_rows(
    db: AsyncSession, actor: User, users: Sequence[User], config: SignInConfig
) -> list[AdminUserOut]:
    """What the actor may see of each person: the private fields with users.view_private, and
    with users.manage (administrators) how they sign in (M214, docs/SIGN_IN.md §5.8) and whether
    they joined with an invite link (M242, §16.6). A few queries for the whole list."""
    ids = [u.id for u in users]
    private = has_capability(actor, "users.view_private")
    with_totp = await totp.enabled_user_ids(db, ids) if private else set()
    rows = [to_admin_out(u, totp_enabled=u.id in with_totp, private=private) for u in users]
    if has_capability(actor, "users.manage"):
        identities = await sso_repo.identities_by_user(db, ids)
        invited = await invites_repo.joined_by_invite(db, ids)
        for user, row in zip(users, rows, strict=True):
            found, can = sign_in_methods.summary(user, identities.get(user.id, []), config)
            row.sign_in_methods = found  # type: ignore[assignment]
            row.can_sign_in = can
            row.joined_by_invite = user.id in invited
    return rows
