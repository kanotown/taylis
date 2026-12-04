"""``/api/v1/ws``: auth, hello, heartbeat, events, typing relay (SYNC_PROTOCOL.md §5)."""

import asyncio
import json
import logging
import time
import uuid
from typing import Any
from urllib.parse import urlparse

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import TypeAdapter, ValidationError

from app.core.errors import AppError
from app.core.settings import Settings
from app.core.time import utcnow
from app.modules.analytics.activity import ActivityTracker
from app.modules.auth import service as auth
from app.modules.canvases import repository as canvas_repo
from app.modules.channels import repository as channel_repo
from app.modules.channels import service as channels
from app.modules.wiki import events as wiki_events
from app.realtime.hub import CLOSE_KEY, Connection, RealtimeHub
from app.realtime.protocol import (
    CLOSE_AUTH_FAILED,
    CLOSE_RECONNECT,
    AuthFrame,
    CanvasCaret,
    CanvasPresenceFrame,
    CanvasPresenceOut,
    ClientFrame,
    ErrorFrame,
    HelloFrame,
    PingFrame,
    PongFrame,
    TypingFrame,
    TypingOut,
    WikiPresenceFrame,
    WikiPresenceOut,
)

log = logging.getLogger("app.realtime")
router = APIRouter(tags=["realtime"])
_client_frame: TypeAdapter[
    AuthFrame | PingFrame | TypingFrame | CanvasPresenceFrame | WikiPresenceFrame
] = TypeAdapter(ClientFrame)
# M72 (CANVAS.md §18.2): the canvases one connection said it edits, remembered for its close.
MAX_PRESENCE_CANVASES = 20
# CANVAS.md §25: a caret that only moved is relayed at most this often per connection and canvas
# (clients send at most every 300 ms; this only stops a client that sends faster).
CARET_MIN_INTERVAL_SECONDS = 0.2


async def _relay_typing(
    websocket: WebSocket, hub: RealtimeHub, user_id: uuid.UUID, frame: TypingFrame
) -> None:
    """Volatile typing indicator (M11b): to the channel's other members, only from a member."""
    async with websocket.app.state.db.session_factory() as db:
        members = (await channel_repo.member_ids_for_channels(db, [frame.channel_id])).get(
            frame.channel_id, []
        )
    if user_id not in members:
        return
    out = TypingOut(channel_id=frame.channel_id, parent_id=frame.parent_id, user_id=user_id)
    hub.send_to_users((m for m in members if m != user_id), out.model_dump(mode="json"))


async def _relay_canvas_presence(
    websocket: WebSocket,
    hub: RealtimeHub,
    user_id: uuid.UUID,
    canvas_id: uuid.UUID,
    editing: bool,
    section: str | None,
    caret: CanvasCaret | None = None,
) -> bool:
    """Volatile 「編集中」 (M72, CANVAS.md §18.2): to the other members of the canvas's
    conversation, only from a member and for a canvas not in the trash. True when relayed."""
    async with websocket.app.state.db.session_factory() as db:
        canvas = await canvas_repo.get(db, canvas_id)
        if canvas is None or canvas.is_deleted:
            return False
        channel_id = canvas.channel_id
        members = (await channel_repo.member_ids_for_channels(db, [channel_id])).get(channel_id, [])
    if user_id not in members:
        return False
    out = CanvasPresenceOut(
        canvas_id=canvas_id,
        channel_id=channel_id,
        user_id=user_id,
        editing=editing,
        section=section,
        caret=caret if editing else None,
    )
    hub.send_to_users((m for m in members if m != user_id), out.model_dump(mode="json"))
    return True


def _caret(value: tuple[int, int] | None) -> CanvasCaret | None:
    return CanvasCaret(line=value[0], column=value[1]) if value is not None else None


async def _relay_wiki_presence(
    websocket: WebSocket,
    hub: RealtimeHub,
    conn: Connection,
    user_id: uuid.UUID,
    page_id: uuid.UUID,
    state: str,
    *,
    arriving: bool = False,
    caret: tuple[int, int] | None = None,
    caret_only: bool = False,
) -> bool:
    """Volatile (M157, docs/WIKI.md §33): someone is on a page or left it, to the others connected
    now who can read the page (resolved now from the effective access; a guest's connection only
    about people it may see). Only from someone who can read it (a `left` goes regardless: it only
    ends what was shown). `arriving`: this connection just came to the page, so it is told who
    else is there now. M228 (§34.19): an editor's `caret` goes with it; `caret_only` (only the
    caret moved) sends it to the readers' connections on the page only. True when relayed."""
    if state != "editing":
        caret = None
    async with websocket.app.state.db.session_factory() as db:
        among = hub.connected_user_ids()
        if caret_only:
            among = list({*(c.user_id for c in hub.connections_on_page(page_id)), user_id})
        readers = set(await wiki_events.readers(db, page_id, among))
    if state != "left" and user_id not in readers:
        return False
    hub.pages.note(page_id, conn.id, user_id, state, caret=caret)
    out = WikiPresenceOut(
        page_id=page_id,
        user_id=user_id,
        state=state,  # type: ignore[arg-type]
        caret=_caret(caret),
    ).model_dump(mode="json")
    if caret_only:
        hub.send_on_page(page_id, readers - {user_id}, out, user_id)
    else:
        hub.send_about(readers - {user_id}, out, user_id)
    if arriving:
        for other, other_state, other_caret in hub.pages.others(page_id, user_id):
            if other in readers and (conn.visible is None or other in conn.visible):
                snapshot = WikiPresenceOut(
                    page_id=page_id,
                    user_id=other,
                    state=other_state,  # type: ignore[arg-type]
                    caret=_caret(other_caret),
                )
                conn.offer(snapshot.model_dump(mode="json"))
    return True


async def _send(websocket: WebSocket, frame: dict[str, Any]) -> None:
    await websocket.send_text(json.dumps(frame, ensure_ascii=False, default=str))


async def _fail(websocket: WebSocket, code: str, message: str, close_code: int) -> None:
    try:
        await _send(websocket, ErrorFrame(code=code, message=message).model_dump(mode="json"))
        await websocket.close(code=close_code)
    except Exception:  # the peer may already be gone
        log.debug("could not deliver websocket error %s", code)


async def _authenticate(websocket: WebSocket, settings: Settings) -> auth.AuthContext | None:
    try:
        raw = await asyncio.wait_for(
            websocket.receive_text(), timeout=settings.ws_auth_timeout_seconds
        )
        frame = _client_frame.validate_json(raw)
    except (TimeoutError, ValidationError, WebSocketDisconnect, RuntimeError):
        await _fail(websocket, "auth_required", "Send an auth frame first", CLOSE_AUTH_FAILED)
        return None
    if not isinstance(frame, AuthFrame):
        await _fail(websocket, "auth_required", "Send an auth frame first", CLOSE_AUTH_FAILED)
        return None
    async with websocket.app.state.db.session_factory() as db:
        try:
            context = await auth.authenticate(db, frame.token, settings)
        except AppError as exc:
            await _fail(websocket, exc.code, exc.message, CLOSE_AUTH_FAILED)
            return None
    if context.user.must_change_password:
        await _fail(
            websocket, "password_change_required", "Password change required", CLOSE_AUTH_FAILED
        )
        return None
    return context


async def _sender(websocket: WebSocket, conn: Connection) -> None:
    while True:
        frame = await conn.queue.get()
        if CLOSE_KEY in frame:
            await websocket.close(code=int(frame[CLOSE_KEY]))
            return
        await _send(websocket, frame)


def _origin_allowed(origin: str, websocket: WebSocket, settings: Settings) -> bool:
    """Browsers always send Origin (M12j): accept our own host or a configured client origin."""
    if origin in settings.cors_origins:
        return True
    host = websocket.headers.get("host", "")
    return bool(host) and urlparse(origin).netloc.lower() == host.lower()


@router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    settings: Settings = websocket.app.state.settings
    hub: RealtimeHub = websocket.app.state.hub
    ip = websocket.client.host[:45] if websocket.client else "unknown"
    limiter = websocket.app.state.limiters["ws_connect"]  # SECURITY.md §5: attempts per IP
    if not limiter.try_acquire(ip):
        log.warning("websocket attempts throttled", extra={"ip": ip})
        await websocket.close(code=1008)  # before accept: the handshake answers 403
        return
    origin = websocket.headers.get("origin")
    if origin is not None and not _origin_allowed(origin, websocket, settings):
        log.warning("websocket origin rejected", extra={"origin": origin})
        await websocket.close(code=1008)  # before accept: the handshake answers 403
        return
    await websocket.accept()

    context = await _authenticate(websocket, settings)
    if context is None:
        return
    # M116 (docs/ANALYTICS.md §2): connecting is using the app.
    activity: ActivityTracker = websocket.app.state.activity
    activity.touch(context.user.id)

    visible: frozenset[uuid.UUID] | None = None
    if context.user.is_guest:  # M13e: presence only of the people the guest shares a channel with
        async with websocket.app.state.db.session_factory() as db:
            visible = frozenset(await channels.shared_member_ids(db, context.user.id))
    # At most ws_max_connections_per_user sockets per user (SECURITY.md §5): the oldest yields.
    existing = hub.connections_of(context.user.id)
    for old in existing[: max(0, len(existing) - settings.ws_max_connections_per_user + 1)]:
        old.request_close(CLOSE_RECONNECT)
    conn = hub.new_connection(
        context.user.id,
        context.session.id,
        visible=visible,
        presence_hidden=context.user.presence_hidden,
        presence_away=context.user.presence_manual == "away",
        # Review v0.1.49 #5: a change made on another device since this snapshot wins.
        presence_version=context.user.updated_at,
    )
    await _send(
        websocket,
        HelloFrame(
            session_id=context.session.id,
            server_time=utcnow(),
            heartbeat_interval_sec=settings.ws_heartbeat_interval_seconds,
        ).model_dump(mode="json"),
    )
    sender = asyncio.create_task(_sender(websocket, conn))
    deadline = time.monotonic() + settings.ws_max_lifetime_seconds
    last_typing = 0.0
    # canvas id → (editing, section, when relayed, caret): repeats are throttled, changes go at
    # once, a caret that only moved at most every CARET_MIN_INTERVAL_SECONDS (§25).
    canvas_presence: dict[uuid.UUID, tuple[bool, str | None, float, tuple[int, int] | None]] = {}
    # M157: page id → (state, when relayed, caret): repeats throttled as typing, changes at
    # once; M228: a caret that only moved at most every CARET_MIN_INTERVAL_SECONDS, to the
    # connections on the page only.
    wiki_presence: dict[uuid.UUID, tuple[str, float, tuple[int, int] | None]] = {}
    closing = False  # we asked for the close: let the queued frames flush first
    try:
        while not sender.done():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                conn.request_close(CLOSE_RECONNECT)
                closing = True
                break
            try:
                timeout = min(settings.ws_idle_timeout_seconds, remaining)
                raw = await asyncio.wait_for(websocket.receive_text(), timeout=timeout)
            except TimeoutError:
                # No ping within the idle window (or the lifetime is over): ask for a reconnect.
                conn.request_close(CLOSE_RECONNECT)
                closing = True
                break
            except (WebSocketDisconnect, RuntimeError):
                break  # the peer went away: nothing to flush, drop the registration at once
            try:
                frame = _client_frame.validate_json(raw)
            except ValidationError:
                conn.offer(ErrorFrame(code="invalid_frame", message="Unknown frame").model_dump())
                continue
            if isinstance(frame, PingFrame):
                hub.mark_active(conn, frame.active)
                if frame.active:  # M116: an app in use, not one left open in the background
                    activity.touch(context.user.id)
                conn.offer(PongFrame(server_time=utcnow()).model_dump(mode="json"))
            elif isinstance(frame, TypingFrame):
                now = time.monotonic()
                if now - last_typing >= settings.typing_min_interval_seconds:
                    last_typing = now
                    await _relay_typing(websocket, hub, context.user.id, frame)
            elif isinstance(frame, CanvasPresenceFrame):
                now = time.monotonic()
                section = " ".join((frame.section or "").split()) or None
                caret = (frame.caret.line, frame.caret.column) if frame.caret else None
                last = canvas_presence.get(frame.canvas_id)
                if last is None:
                    skip = not frame.editing  # a stop for nothing started on this connection
                elif last[:2] != (frame.editing, section):
                    skip = False
                elif last[3] != caret:
                    skip = now - last[2] < CARET_MIN_INTERVAL_SECONDS
                else:
                    skip = now - last[2] < settings.typing_min_interval_seconds
                if not skip:
                    if last is None and len(canvas_presence) >= MAX_PRESENCE_CANVASES:
                        oldest = min(canvas_presence, key=lambda c: canvas_presence[c][2])
                        del canvas_presence[oldest]
                    if await _relay_canvas_presence(
                        websocket,
                        hub,
                        context.user.id,
                        frame.canvas_id,
                        frame.editing,
                        section,
                        frame.caret,
                    ):
                        canvas_presence[frame.canvas_id] = (frame.editing, section, now, caret)
            elif isinstance(frame, WikiPresenceFrame):
                now = time.monotonic()
                seen = wiki_presence.get(frame.page_id)
                wiki_caret = (
                    (frame.caret.line, frame.caret.column)
                    if frame.caret is not None and frame.state == "editing"
                    else None
                )
                caret_only = False
                if seen is None:
                    skip = frame.state == "left"  # a leave of nothing said on this connection
                elif seen[0] != frame.state:
                    skip = False
                elif seen[2] != wiki_caret:
                    skip = now - seen[1] < CARET_MIN_INTERVAL_SECONDS
                    caret_only = True
                else:
                    skip = now - seen[1] < settings.typing_min_interval_seconds
                if not skip:
                    if seen is None and len(wiki_presence) >= MAX_PRESENCE_CANVASES:
                        oldest = min(wiki_presence, key=lambda p: wiki_presence[p][1])
                        del wiki_presence[oldest]
                        await _relay_wiki_presence(
                            websocket, hub, conn, context.user.id, oldest, "left"
                        )
                    if await _relay_wiki_presence(
                        websocket,
                        hub,
                        conn,
                        context.user.id,
                        frame.page_id,
                        frame.state,
                        arriving=seen is None or seen[0] == "left",
                        caret=wiki_caret,
                        caret_only=caret_only,
                    ):
                        if frame.state == "left":
                            wiki_presence.pop(frame.page_id, None)
                        else:
                            wiki_presence[frame.page_id] = (frame.state, now, wiki_caret)
            else:
                error = ErrorFrame(code="already_authenticated", message="Already authenticated")
                conn.offer(error.model_dump())
        if closing and not sender.done():
            try:
                await asyncio.wait_for(sender, timeout=2.0)
            except (TimeoutError, Exception):
                pass
    finally:
        hub.remove(conn)
        if not sender.done():
            sender.cancel()
        # A window closed or lost while editing: its 「編集中」 ends now, not 45 s later (§18.2).
        for canvas_id, (editing, _, _, _) in canvas_presence.items():
            if not editing:
                continue
            try:
                await _relay_canvas_presence(
                    websocket, hub, context.user.id, canvas_id, False, None
                )
            except Exception:  # best effort: the receivers drop it after 45 s anyway
                log.debug("could not end the canvas presence of %s", canvas_id)
        # M157: a window closed or lost on a page: gone from it now.
        for page_id in wiki_presence:
            try:
                await _relay_wiki_presence(websocket, hub, conn, context.user.id, page_id, "left")
            except Exception:  # best effort, as above
                log.debug("could not end the page presence of %s", page_id)
