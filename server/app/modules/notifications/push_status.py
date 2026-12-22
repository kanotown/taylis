"""Administration → 設定: how this server reaches phones (docs/PUSH_RELAY.md §4.8)."""

from collections.abc import Mapping
from datetime import datetime

from sqlalchemy import and_, exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.settings import Settings
from app.core.time import utcnow
from app.modules.auth.models import Device, UserSession
from app.modules.notifications.models import PushDelivery
from app.modules.notifications.providers import PushProvider
from app.modules.notifications.relay_public_client import PublicRelayPushProvider, relay_origin
from app.modules.notifications.schemas import PushStatusOut


async def push_status(
    db: AsyncSession, providers: Mapping[str, PushProvider], settings: Settings
) -> PushStatusOut:
    open_relay = settings.push_relay_public
    relay = bool(settings.push_relay_url)
    ios = open_relay or relay or settings.push_apns_enabled
    android = open_relay or relay or settings.push_fcm_enabled
    ready, phones = await _phones(db, ios=ios, android=android, handles=open_relay)
    out = PushStatusOut(
        route="open_relay"
        if open_relay
        else "relay"
        if relay
        else "own"
        if ios or android
        else "off",
        ios=ios,
        android=android,
        relay_url=relay_origin(settings) if open_relay else settings.push_relay_url or None,
        phones_ready=ready,
        phones_waiting=phones - ready,
        last_sent_at=await _last_sent(db),
    )
    states = [p.state for p in providers.values() if isinstance(p, PublicRelayPushProvider)]
    # A test notification leaves no delivery behind.
    sent = [at for at in [out.last_sent_at, *(state.sent_at for state in states)] if at]
    out.last_sent_at = max(sent, default=None)
    # One relay for both platforms: an answer to either after the trouble began ends it.
    answered = max((s.answered_at for s in states if s.answered_at), default=None)
    failed = [s for s in states if s.problem and s.failed_at]
    newest = max(failed, key=lambda s: s.failed_at or utcnow(), default=None)
    if newest and newest.failed_at and (answered is None or newest.failed_at > answered):
        out.problem, out.problem_since = newest.problem, newest.problem_since
    return out


async def _phones(db: AsyncSession, *, ios: bool, android: bool, handles: bool) -> tuple[int, int]:
    """(phones a push can reach, phones signed in)."""
    platforms = [name for name, on in (("ios", ios), ("android", android)) if on]
    if not platforms:
        return 0, 0
    signed_in = exists().where(
        and_(
            UserSession.device_id == Device.id,
            UserSession.revoked_at.is_(None),
            UserSession.expires_at > utcnow(),
        )
    )
    can = and_(
        Device.push_token.is_not(None),
        Device.push_provider != "none",
        Device.push_relay_tag.is_not(None) if handles else Device.push_relay_tag.is_(None),
    )
    row = (
        await db.execute(
            select(func.count().filter(can), func.count()).where(
                Device.platform.in_(platforms), Device.enabled, signed_in
            )
        )
    ).one()
    return row[0], row[1]


async def _last_sent(db: AsyncSession) -> datetime | None:
    return await db.scalar(
        select(PushDelivery.sent_at)
        .where(PushDelivery.status == "sent")
        .order_by(PushDelivery.id.desc())
        .limit(1)
    )
