"""WebSocket frames (SYNC_PROTOCOL.md §5)."""

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

CLOSE_RECONNECT = 4000
CLOSE_AUTH_FAILED = 4001
CLOSE_SESSION_REVOKED = 4003


class AuthFrame(BaseModel):
    type: Literal["auth"]
    token: str = Field(min_length=1, max_length=4096, repr=False)


class PingFrame(BaseModel):
    type: Literal["ping"]
    active: bool = False


class TypingFrame(BaseModel):
    """Volatile: relayed to the other members of the channel (M11b), never stored."""

    type: Literal["typing"]
    channel_id: UUID
    parent_id: UUID | None = None


class CanvasCaret(BaseModel):
    """Where an editor's caret is (CANVAS.md §25): a line of the stored body (0-based) and a
    column in UTF-16 units. Volatile like the frame that carries it."""

    line: int = Field(ge=0, le=100_000)
    column: int = Field(ge=0, le=100_000)


class CanvasPresenceFrame(BaseModel):
    """Volatile (M72, CANVAS.md §18.2): I am editing this canvas (or stopped); relayed to the other
    members of its conversation, never stored. `section`: the heading the caret is under; `caret`
    (§25): where the caret is, for the others' editors to draw it."""

    type: Literal["canvas_presence"]
    canvas_id: UUID
    editing: bool
    section: str | None = Field(default=None, max_length=120)
    caret: CanvasCaret | None = None


# M157 (docs/WIKI.md §33): on a Docs page — viewing it, editing it (its editor is open), or left.
WikiPresenceState = Literal["viewing", "editing", "left"]


class WikiPresenceFrame(BaseModel):
    """Volatile (M157): I am on this page (viewing, editing) or left it; relayed to the others
    who can read it now, never stored. Sent again every 20 s while it stays so. M228 (WIKI.md
    §34.19): `caret` while `editing` — where my caret is in the stored body (a line and a UTF-16
    column, as a canvas's, CANVAS.md §25); a caret that only moved goes to the connections on the
    page only, at most every 0.2 s. Ignored with the other states."""

    type: Literal["wiki_presence"]
    page_id: UUID
    state: WikiPresenceState
    caret: CanvasCaret | None = None


ClientFrame = Annotated[
    AuthFrame | PingFrame | TypingFrame | CanvasPresenceFrame | WikiPresenceFrame,
    Field(discriminator="type"),
]

PresenceStatus = Literal["online", "away", "offline"]


class HelloFrame(BaseModel):
    type: Literal["hello"] = "hello"
    session_id: UUID
    server_time: datetime
    heartbeat_interval_sec: int


class PongFrame(BaseModel):
    type: Literal["pong"] = "pong"
    server_time: datetime


class ErrorFrame(BaseModel):
    type: Literal["error"] = "error"
    code: str
    message: str


class EventFrame(BaseModel):
    type: Literal["event"] = "event"
    id: int
    event: str
    ts: datetime
    channel_id: UUID | None
    seq: int | None
    data: dict[str, Any]


class TypingOut(BaseModel):
    type: Literal["typing"] = "typing"
    channel_id: UUID
    parent_id: UUID | None
    user_id: UUID


class CanvasPresenceOut(BaseModel):
    """Someone is editing a canvas (or stopped). Clients drop it after 45 s without a refresh."""

    type: Literal["canvas_presence"] = "canvas_presence"
    canvas_id: UUID
    channel_id: UUID
    user_id: UUID
    editing: bool
    section: str | None
    caret: CanvasCaret | None = None


class WikiPresenceOut(BaseModel):
    """Someone is on a page (or left). Clients drop it after 45 s without a refresh. Also sent
    to a connection that just came to a page: one for each other person there now. M228:
    `caret` where an editor's caret is (null when not editing, or not said; absent from servers
    before M228)."""

    type: Literal["wiki_presence"] = "wiki_presence"
    page_id: UUID
    user_id: UUID
    state: WikiPresenceState
    caret: CanvasCaret | None = None


class PresenceOut(BaseModel):
    type: Literal["presence"] = "presence"
    user_id: UUID
    status: PresenceStatus


ServerFrame = Annotated[
    HelloFrame
    | PongFrame
    | ErrorFrame
    | EventFrame
    | TypingOut
    | PresenceOut
    | CanvasPresenceOut
    | WikiPresenceOut,
    Field(discriminator="type"),
]
