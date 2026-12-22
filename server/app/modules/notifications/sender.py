"""PushSender: leases pending push_deliveries and hands them to the providers (§2, §6, §7)."""

import asyncio
import logging
import uuid
from datetime import datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import Database
from app.core.time import utcnow
from app.modules.auth.models import Device
from app.modules.notifications import repository as repo
from app.modules.notifications.models import PushDelivery
from app.modules.notifications.providers import PushProvider, PushResult

log = logging.getLogger("app.push")

BACKOFF_SECONDS = [30, 120, 600]  # after attempt 1, 2, 3; then failed (§6)


class PushSender:
    def __init__(
        self,
        db: Database,
        providers: dict[str, PushProvider],
        *,
        poll_interval: float = 1.0,
        batch_size: int = 50,
        concurrency: int = 10,
        lease_seconds: int = 60,
        merge_seconds: float = 10.0,
    ) -> None:
        self.db = db
        self.providers = providers
        self.poll_interval = poll_interval
        self.batch_size = batch_size
        self.concurrency = concurrency
        self.lease = timedelta(seconds=lease_seconds)
        self._wake = asyncio.Event()
        self.sent_total = 0
        # docs/PUSH_RELAY.md §4.4: the open relay's fixed texts say nothing new when repeated.
        self.merge = timedelta(seconds=merge_seconds)
        self._merge_locks: dict[uuid.UUID, asyncio.Lock] = {}
        self._merged_at: dict[uuid.UUID, datetime] = {}

    def wake(self) -> None:
        self._wake.set()

    async def process_batch(self, now: datetime | None = None) -> int:
        now = now or utcnow()
        async with self.db.session_factory() as session:
            ids = await repo.lease_pending(session, now, limit=self.batch_size, lease=self.lease)
            await session.commit()
        if not ids:
            return 0
        semaphore = asyncio.Semaphore(self.concurrency)

        async def deliver(delivery_id: int) -> None:
            async with semaphore:
                await self.deliver(delivery_id, now)

        await asyncio.gather(*(deliver(i) for i in ids))
        return len(ids)

    async def deliver(self, delivery_id: int, now: datetime | None = None) -> None:
        now = now or utcnow()
        async with self.db.session_factory() as session:
            row = await repo.get_delivery_with_device(session, delivery_id)
            if row is None:
                return
            delivery, device = row
            if delivery.expires_at <= now:
                delivery.status, delivery.last_error = "skipped", "expired"
            elif not device.enabled or not device.push_registered:
                delivery.status, delivery.last_error = "skipped", "device_disabled"
            elif not await self._session_alive(session, device.id, now):
                # Sessions run out quietly (the hourly sweep disables the device later): a phone
                # that can no longer show the message gets no content (SECURITY.md §2.6).
                delivery.status, delivery.last_error = "skipped", "session_expired"
            elif await self._already_read(session, device.user_id, delivery):
                delivery.status, delivery.last_error = "skipped", "already_read"
            elif await self._message_deleted(session, delivery):
                # 2026-10-09: deleted while the push waited (a retry's backoff): its text never
                # goes out, and the app's counts already leave it out (SYNC_PROTOCOL.md §10.6).
                delivery.status, delivery.last_error = "skipped", "message_deleted"
            elif await self._page_unreadable(session, device.user_id, delivery):
                # Review v0.1.105-main (P2): a push about a Docs page (a mention, a share, a
                # comment, a page's reminder) holds the page's title and a piece of it from when
                # it was planned; someone who can no longer read the page (unshared, the page in
                # the trash) gets none of it, on a retry neither (PUSH_NOTIFICATIONS.md §6).
                delivery.status, delivery.last_error = "skipped", "page_unreadable"
            else:
                provider = self.providers.get(device.push_provider)
                if provider is None:
                    delivery.status, delivery.last_error = (
                        "failed",
                        f"no provider for {device.push_provider}",
                    )
                elif bool(getattr(provider, "takes_handles", False)) != (
                    device.push_relay_tag is not None
                ):
                    # Registered before the server's way of pushing changed: the app registers
                    # again on its next start.
                    delivery.status, delivery.last_error = "skipped", "push_route_changed"
                else:
                    try:
                        if device.push_relay_tag is not None:
                            result = await self._send_merged(session, provider, delivery, device)
                        else:
                            result = await provider.send(device, delivery.payload)
                    except Exception as exc:  # the lease makes a crash here a retry, not a loss
                        log.exception(
                            "push provider %s raised for delivery %s",
                            device.push_provider,
                            delivery.id,
                        )
                        result = None
                        delivery.last_error = repr(exc)[:500]
                    if result is not None:
                        self.apply(delivery, device, result, now)
            await session.commit()

    async def _send_merged(
        self,
        session: AsyncSession,
        provider: PushProvider,
        delivery: PushDelivery,
        device: Device,
    ) -> PushResult | None:
        """One push per phone and `merge` seconds through the open relay. A push planned before
        the last one went out is covered by it (its badge was the newest); a later one waits for
        its turn, and takes those that gather meanwhile along. None: nothing sent now."""
        lock = self._merge_locks.setdefault(device.id, asyncio.Lock())
        async with lock:
            now = utcnow()
            last = self._merged_at.get(device.id)
            if last is not None and delivery.created_at <= last:
                delivery.status, delivery.last_error = "skipped", "merged"
                return None
            if last is not None and now < last + self.merge:
                delivery.attempts -= 1  # waiting is not a failure
                delivery.next_attempt_at, delivery.last_error = last + self.merge, "merging"
                return None
            badge = await repo.newest_pending_badge(session, device.id)
            payload = delivery.payload if badge is None else {**delivery.payload, "badge": badge}
            result = await provider.send(device, payload)
            if result.outcome == "sent":
                self._merged_at[device.id] = now
                self._forget_merged(now)
            return result

    def _forget_merged(self, now: datetime) -> None:
        """Only pushes still pending ask about the last one, and those expire in minutes."""
        if len(self._merged_at) <= 1000:
            return
        old = [d for d, at in self._merged_at.items() if at < now - timedelta(hours=1)]
        for device_id in old:
            self._merged_at.pop(device_id, None)
            lock = self._merge_locks.get(device_id)
            if lock is not None and not lock.locked():
                del self._merge_locks[device_id]

    @staticmethod
    async def _session_alive(session: AsyncSession, device_id: uuid.UUID, now: datetime) -> bool:
        from app.modules.auth import service as auth

        return await auth.has_live_session(session, device_id, now)

    @staticmethod
    async def _already_read(session: AsyncSession, user_id: uuid.UUID, delivery: object) -> bool:
        """Read on another device since planning (PUSH_NOTIFICATIONS.md §6: 送信直前の再判定).
        A thread reply is read by its thread's position (THREADS.md), not the channel's."""
        from app.modules.notifications.models import PushDelivery
        from app.modules.reads import service as reads
        from app.modules.threads import service as threads

        assert isinstance(delivery, PushDelivery)
        if delivery.channel_id is None or delivery.message_seq is None:
            return False
        parent_id = delivery.payload.get("parent_id")
        if parent_id:
            return await threads.is_read(
                session, user_id, uuid.UUID(str(parent_id)), delivery.message_seq
            )
        return await reads.is_read(session, user_id, delivery.channel_id, delivery.message_seq)

    @staticmethod
    async def _message_deleted(session: AsyncSession, delivery: object) -> bool:
        """The message the push is about was deleted since planning (PUSH_NOTIFICATIONS.md §7)."""
        from app.modules.messages import repository as messages
        from app.modules.notifications.models import PushDelivery

        assert isinstance(delivery, PushDelivery)
        if delivery.message_id is None:
            return False
        message = await messages.get_message(session, delivery.message_id)
        return message is not None and message.deleted_at is not None

    @staticmethod
    async def _page_unreadable(session: AsyncSession, user_id: uuid.UUID, delivery: object) -> bool:
        """The push names a Docs page (`page_id`) its recipient cannot read now (WIKI.md §10:
        the same check as the relay's for wiki.mentioned and the other events for one person)."""
        from app.modules.notifications.models import PushDelivery
        from app.modules.wiki import events as wiki_events

        assert isinstance(delivery, PushDelivery)
        raw = delivery.payload.get("page_id")
        if not raw:
            return False
        try:
            page_id = uuid.UUID(str(raw))
        except ValueError:
            return True  # never sent with a page we cannot check
        return not await wiki_events.readers(session, page_id, [user_id])

    def apply(self, delivery: object, device: object, result: object, now: datetime) -> None:
        from app.modules.auth.models import Device
        from app.modules.notifications.models import PushDelivery
        from app.modules.notifications.providers import PushResult

        assert (
            isinstance(delivery, PushDelivery)
            and isinstance(device, Device)
            and isinstance(result, PushResult)
        )
        if result.outcome == "sent":
            delivery.status, delivery.sent_at, delivery.last_error = "sent", now, None
            self.sent_total += 1
        elif result.outcome == "invalid_token":
            device.push_token = None
            device.push_token_invalid_reason = result.detail or "invalid_token"
            delivery.status, delivery.last_error = "failed", result.detail or "invalid_token"
        elif result.outcome == "retry":
            index = delivery.attempts - 1  # attempts was bumped by the lease
            if index >= len(BACKOFF_SECONDS):
                delivery.status, delivery.last_error = "failed", f"gave up: {result.detail}"
            else:
                delay = result.retry_after or BACKOFF_SECONDS[index]
                next_at = now + timedelta(seconds=delay)
                if next_at >= delivery.expires_at:
                    delivery.status, delivery.last_error = (
                        "failed",
                        f"expired before retry: {result.detail}",
                    )
                else:
                    delivery.next_attempt_at, delivery.last_error = next_at, result.detail
        else:
            delivery.status, delivery.last_error = "failed", result.detail

    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            self._wake.clear()
            try:
                while await self.process_batch() > 0:
                    pass
            except Exception:
                log.exception("push sender batch failed")
            waiters = [asyncio.create_task(self._wake.wait()), asyncio.create_task(stop.wait())]
            try:
                await asyncio.wait(
                    waiters, timeout=self.poll_interval, return_when=asyncio.FIRST_COMPLETED
                )
            finally:
                for waiter in waiters:
                    waiter.cancel()
