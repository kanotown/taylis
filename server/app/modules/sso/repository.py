import uuid
from collections.abc import Sequence
from datetime import datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.sso.models import SsoRequest, SsoTicket, UserIdentity
from app.modules.users.models import User


async def get_request(db: AsyncSession, state: str) -> SsoRequest | None:
    stmt = (
        select(SsoRequest)
        .where(SsoRequest.state == state)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return (await db.execute(stmt)).scalar_one_or_none()


async def get_ticket(db: AsyncSession, ticket_hash: bytes) -> SsoTicket | None:
    stmt = (
        select(SsoTicket)
        .where(SsoTicket.ticket_hash == ticket_hash)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return (await db.execute(stmt)).scalar_one_or_none()


async def peek_ticket(db: AsyncSession, ticket_hash: bytes) -> SsoTicket | None:
    """Read without locking or spending (POST /auth/sso/ticket-info)."""
    return (
        await db.execute(select(SsoTicket).where(SsoTicket.ticket_hash == ticket_hash))
    ).scalar_one_or_none()


async def get_identity(db: AsyncSession, provider: str, subject: str) -> UserIdentity | None:
    stmt = (
        select(UserIdentity)
        .where(UserIdentity.provider == provider, UserIdentity.subject == subject)
        .with_for_update()
    )
    return (await db.execute(stmt)).scalar_one_or_none()


async def get_identity_by_id(
    db: AsyncSession, identity_id: uuid.UUID, *, for_update: bool = False
) -> UserIdentity | None:
    stmt = select(UserIdentity).where(UserIdentity.id == identity_id)
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    return (await db.execute(stmt)).scalar_one_or_none()


async def identities_of(db: AsyncSession, user_id: uuid.UUID) -> list[UserIdentity]:
    stmt = (
        select(UserIdentity)
        .where(UserIdentity.user_id == user_id)
        .order_by(UserIdentity.created_at, UserIdentity.id)
    )
    return list((await db.execute(stmt)).scalars().all())


async def identities_by_user(
    db: AsyncSession, user_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, list[UserIdentity]]:
    """The external accounts of many people (the administrators' list, the rollover)."""
    found: dict[uuid.UUID, list[UserIdentity]] = {}
    if not user_ids:
        return found
    stmt = (
        select(UserIdentity)
        .where(UserIdentity.user_id.in_(list(user_ids)))
        .order_by(UserIdentity.created_at, UserIdentity.id)
    )
    for row in (await db.execute(stmt)).scalars().all():
        found.setdefault(row.user_id, []).append(row)
    return found


async def count_identities(db: AsyncSession, user_id: uuid.UUID) -> int:
    stmt = select(func.count()).select_from(UserIdentity).where(UserIdentity.user_id == user_id)
    return int((await db.execute(stmt)).scalar_one())


async def get_user_by_email(db: AsyncSession, email: str) -> User | None:
    """`users.email` is CITEXT: the match ignores case."""
    stmt = select(User).where(User.email == email).with_for_update()
    return (await db.execute(stmt)).scalar_one_or_none()


async def username_taken(db: AsyncSession, username: str) -> bool:
    stmt = select(User.id).where(User.username == username)
    return (await db.execute(stmt)).scalar_one_or_none() is not None


async def purge_expired(db: AsyncSession, now: datetime) -> int:
    """Requests and tickets an hour past their expiry (the hourly sweep); the caller commits."""
    cutoff = now - timedelta(hours=1)
    requests = await db.execute(delete(SsoRequest).where(SsoRequest.expires_at < cutoff))
    tickets = await db.execute(delete(SsoTicket).where(SsoTicket.expires_at < cutoff))
    return int(getattr(requests, "rowcount", 0) or 0) + int(getattr(tickets, "rowcount", 0) or 0)


async def forget_user_in_tx(db: AsyncSession, user_id: uuid.UUID) -> None:
    """An anonymized account (admin): its external accounts and open tickets go too."""
    await db.execute(delete(UserIdentity).where(UserIdentity.user_id == user_id))
    await db.execute(delete(SsoTicket).where(SsoTicket.user_id == user_id))
