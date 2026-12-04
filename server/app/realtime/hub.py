"""RealtimeHub: connection registry, fan-out and presence (process-local, ARCHITECTURE.md §7)."""

import asyncio
import logging
import time
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.events.envelope import Envelope
from app.realtime.page_presence import PagePresence
from app.realtime.protocol import (
    CLOSE_RECONNECT,
    CLOSE_SESSION_REVOKED,
    PresenceOut,
    PresenceStatus,
)

log = logging.getLogger("app.realtime")

CLOSE_KEY = "__close__"


@dataclass(eq=False)
class Connection:
    user_id: uuid.UUID
    session_id: uuid.UUID
    queue: asyncio.Queue[dict[str, Any]]
    # M13e: for a guest, the people it may see (presence is filtered); None = everyone.
    visible: frozenset[uuid.UUID] | None = None
    connected_at: float = field(default_factory=time.monotonic)
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    # When this device last said the reader was using it (connecting counts); None once it said it
    # went to the background. Activity ends with the connection (PUSH_NOTIFICATIONS.md §4.1).
    last_active: float | None = field(default_factory=time.monotonic)

    def offer(self, frame: dict[str, Any]) -> None:
        """Queue a frame; a full queue means the client cannot keep up, so it must resync."""
        try:
            self.queue.put_nowait(frame)
        except asyncio.QueueFull:
            log.warning("connection %s overflowed; closing for resync", self.id)
            self.request_close(CLOSE_RECONNECT)

    def request_close(self, code: int) -> None:
        """Close after the frames already queued (e.g. session.revoked) have been sent."""
        marker = {CLOSE_KEY: code}
        try:
            self.queue.put_nowait(marker)
        except asyncio.QueueFull:
            while not self.queue.empty():
                self.queue.get_nowait()
            self.queue.put_nowait(marker)


class RealtimeHub:
    def __init__(self, *, queue_size: int = 1000, away_seconds: float = 300.0) -> None:
        self.queue_size = queue_size
        # Presence (SYNC_PROTOCOL.md §5.2): online while activity is younger than this, else away.
        self.away_seconds = away_seconds
        self._by_user: dict[uuid.UUID, set[Connection]] = {}
        self._by_session: dict[uuid.UUID, set[Connection]] = {}
        # Last presence announced per user; users not listed are (announced as) offline.
        self._announced: dict[uuid.UUID, PresenceStatus] = {}
        # L4 (M31): users who hide their presence; they are always offline to everyone.
        self._hidden: set[uuid.UUID] = set()
        # PRESENCE.md §11: users who chose 離席中; away while connected, however active.
        self._away: set[uuid.UUID] = set()
        # Review v0.1.49 #5: the version (users.updated_at) of the row the flags above came from. A
        # connection that authenticated before another device's change must not undo it.
        self._flags_version: dict[uuid.UUID, datetime] = {}
        # M157 (docs/WIKI.md §33): who is on which Docs page (for a newcomer's snapshot).
        self.pages = PagePresence()

    def new_connection(
        self,
        user_id: uuid.UUID,
        session_id: uuid.UUID,
        *,
        visible: frozenset[uuid.UUID] | None = None,
        presence_hidden: bool = False,
        presence_away: bool = False,
        presence_version: datetime | None = None,
    ) -> Connection:
        """`presence_hidden` / `presence_away` are the user's flags as read when the socket
        authenticated, `presence_version` that row's updated_at: they replace the hub's flags only
        when no newer change has reached the hub meanwhile (None: only when none is known)."""
        conn = Connection(
            user_id=user_id,
            session_id=session_id,
            queue=asyncio.Queue(self.queue_size),
            visible=visible,
        )
        self._apply_flags(
            user_id, hidden=presence_hidden, away=presence_away, version=presence_version
        )
        self._by_user.setdefault(user_id, set()).add(conn)
        self._by_session.setdefault(session_id, set()).add(conn)
        # Connecting counts as activity (last_active starts now): apps connect in the foreground.
        self._announce(user_id)
        return conn

    def remove(self, conn: Connection) -> None:
        for index, key in ((self._by_user, conn.user_id), (self._by_session, conn.session_id)):
            conns = index.get(key)
            if conns is not None:
                conns.discard(conn)
                if not conns:
                    del index[key]
        self._announce(conn.user_id)

    def connection_count(self) -> int:
        return sum(len(c) for c in self._by_user.values())

    def connected_user_ids(self) -> list[uuid.UUID]:
        """Everyone with a connection now (M157: a page's presence goes to those of them who can
        read it)."""
        return list(self._by_user)

    def connections_on_page(self, page_id: uuid.UUID) -> list[Connection]:
        """M228: the open connections that are on the page now."""
        on_page = self.pages.connections(page_id)
        return [c for conns in self._by_user.values() for c in conns if c.id in on_page]

    def connections_of(self, user_id: uuid.UUID) -> list[Connection]:
        """Oldest first."""
        return sorted(self._by_user.get(user_id, ()), key=lambda c: c.connected_at)

    def mark_active(self, conn: Connection, active: bool) -> None:
        """A ping's `active`: true renews this device's activity; false (the app went to the
        background, the window lost focus) ends it at once, so pushes need not wait for the window
        to lapse."""
        conn.last_active = time.monotonic() if active else None
        self._announce(conn.user_id)

    def is_active(self, user_id: uuid.UUID, within_seconds: float) -> bool:
        """A connected device of this user was used within the window (closed ones do not count)."""
        now = time.monotonic()
        return any(
            c.last_active is not None and now - c.last_active <= within_seconds
            for c in self._by_user.get(user_id, ())
        )

    # --- presence (volatile, process-local) ----------------------------------------------

    def presence_status(self, user_id: uuid.UUID) -> PresenceStatus:
        if user_id not in self._by_user or user_id in self._hidden:
            return "offline"
        if user_id in self._away:
            return "away"
        return "online" if self.is_active(user_id, self.away_seconds) else "away"

    def presence_snapshot(self) -> list[tuple[uuid.UUID, PresenceStatus]]:
        """Everyone connected right now (for bootstrap); absent and hidden users are offline."""
        return [
            (user_id, self.presence_status(user_id))
            for user_id in self._by_user
            if user_id not in self._hidden
        ]

    def reconnect(self, user_id: uuid.UUID) -> None:
        """Ask this user's devices to connect again (L7: a new guest's visible set is computed when
        a connection opens)."""
        for conn in self._by_user.get(user_id, ()):
            conn.request_close(CLOSE_RECONNECT)

    def set_presence_flags(
        self, user_id: uuid.UUID, *, hidden: bool, away: bool, version: datetime
    ) -> None:
        """The status menu and the settings' 在席を隠す (PRESENCE.md §11.4): both flags at once and
        one announcement, so invisible → 離席中 never shows a passing online. `hidden` (L4 在席を
        隠す / オフライン表示): offline to everyone from now on. `away` (離席中): away while
        connected, however active (activity still counts for pushes, is_active). Neither: as the
        activity says again. `version` is the committed row's updated_at; an older one than the
        hub already has (a slower request, a socket's snapshot) changes nothing."""
        self._apply_flags(user_id, hidden=hidden, away=away, version=version)
        self._announce(user_id)

    def _apply_flags(
        self, user_id: uuid.UUID, *, hidden: bool, away: bool, version: datetime | None
    ) -> None:
        known = self._flags_version.get(user_id)
        if known is not None and (version is None or version < known):
            return  # the hub already has a newer state of this user's flags
        if version is not None:
            self._flags_version[user_id] = version
        self._set_flags(user_id, hidden=hidden, away=away)

    def _set_flags(self, user_id: uuid.UUID, *, hidden: bool, away: bool) -> None:
        for flag, users in ((hidden, self._hidden), (away, self._away)):
            if flag:
                users.add(user_id)
            else:
                users.discard(user_id)

    def sweep_presence(self) -> None:
        """Periodic: announce users whose activity window lapsed (online → away)."""
        for user_id in list(self._by_user):
            self._announce(user_id)

    def _announce(self, user_id: uuid.UUID) -> None:
        status = self.presence_status(user_id)
        if status == self._announced.get(user_id, "offline"):
            return
        if status == "offline":
            self._announced.pop(user_id, None)
        else:
            self._announced[user_id] = status
        frame = PresenceOut(user_id=user_id, status=status).model_dump(mode="json")
        for conns in self._by_user.values():
            for conn in conns:
                if conn.visible is None or user_id in conn.visible:
                    conn.offer(frame)

    def broadcast(self, frame: dict[str, Any]) -> None:
        for conns in self._by_user.values():
            for conn in conns:
                conn.offer(frame)

    def send_to_users(self, user_ids: Iterable[uuid.UUID], frame: dict[str, Any]) -> None:
        for user_id in user_ids:
            for conn in self._by_user.get(user_id, ()):
                conn.offer(frame)

    def send_about(
        self, user_ids: Iterable[uuid.UUID], frame: dict[str, Any], about: uuid.UUID
    ) -> None:
        """A frame that shows `about` (M157: on a page) to these users, but not to a guest's
        connection that may not see that person (M13e, as the presence)."""
        for user_id in user_ids:
            for conn in self._by_user.get(user_id, ()):
                if conn.visible is None or about in conn.visible:
                    conn.offer(frame)

    def send_on_page(
        self,
        page_id: uuid.UUID,
        user_ids: Iterable[uuid.UUID],
        frame: dict[str, Any],
        about: uuid.UUID,
    ) -> None:
        """M228: a frame for the connections of these users that are on the page now (a moved
        caret), as `send_about` otherwise."""
        on_page = self.pages.connections(page_id)
        if not on_page:
            return
        for user_id in user_ids:
            for conn in self._by_user.get(user_id, ()):
                if conn.id in on_page and (conn.visible is None or about in conn.visible):
                    conn.offer(frame)

    def _targets(self, envelope: Envelope) -> set[Connection]:
        audience = envelope.audience
        if audience.kind == "all":
            return {c for conns in self._by_user.values() for c in conns}
        index = self._by_users_or_sessions(audience.kind)
        return {c for key in audience.ids for c in index.get(key, ())}

    def _by_users_or_sessions(self, kind: str) -> dict[uuid.UUID, set[Connection]]:
        return self._by_session if kind == "sessions" else self._by_user

    async def on_event(self, envelope: Envelope) -> None:
        """EventBus subscriber: fan out to every connection in the audience."""
        frame = envelope.frame()
        for conn in self._targets(envelope):
            conn.offer(frame)
            if envelope.event == "session.revoked":
                conn.request_close(CLOSE_SESSION_REVOKED)
