import uuid
from datetime import datetime

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.invites.models import Invite


async def get(db: AsyncSession, invite_id: uuid.UUID) -> Invite | None:
    return await db.get(Invite, invite_id)


async def get_by_token_hash(
    db: AsyncSession, token_hash: bytes, *, for_update: bool = False
) -> Invite | None:
    stmt = select(Invite).where(Invite.token_hash == token_hash)
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    return (await db.execute(stmt)).scalar_one_or_none()


async def list_all(db: AsyncSession) -> list[Invite]:
    stmt = select(Invite).order_by(Invite.created_at.desc())
    return list((await db.execute(stmt)).scalars().all())


async def revoke_recovery_in_tx(
    db: AsyncSession, user_id: uuid.UUID, now: datetime
) -> list[uuid.UUID]:
    """M214: the person's recovery links not yet revoked (a new one replaces them; an anonymized
    account keeps none). Returns their ids; the caller commits."""
    stmt = (
        update(Invite)
        .where(Invite.target_user_id == user_id, Invite.revoked_at.is_(None))
        .values(revoked_at=now)
        .returning(Invite.id)
        .execution_options(synchronize_session=False)
    )
    return list((await db.execute(stmt)).scalars().all())


async def joined_by_invite(db: AsyncSession, user_ids: list[uuid.UUID]) -> set[uuid.UUID]:
    """M242 (docs/SIGN_IN.md §16.6): which of these people were made by accepting a join link
    (not a recovery link, whose `used_by` names the account it recovered). One query."""
    if not user_ids:
        return set()
    used = func.unnest(Invite.used_by).label("user_id")
    stmt = select(used).where(Invite.target_user_id.is_(None)).distinct()
    wanted = set(user_ids)
    found: list[uuid.UUID] = list((await db.execute(stmt)).scalars().all())
    return {user_id for user_id in found if user_id in wanted}
