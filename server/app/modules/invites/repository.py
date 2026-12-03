import uuid
from datetime import datetime

from sqlalchemy import select, update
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
