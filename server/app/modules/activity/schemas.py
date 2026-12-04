from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.modules.messages.schemas import MessageOut

ActivityKind = Literal[
    "mention",
    "reaction",
    "thread_reply",
    "canvas_mention",
    "reservation",
    "page_mention",
    "page_shared",
    "lending",
    "page_comment",
    "page_update",
]
ActivityFilter = Literal["all", "mentions", "reactions", "threads"]
# M76 (CANVAS.md §20): canvas_mention items only go to clients that name the kind in `include`
# (clients before them cannot read an item without `message`). Unknown `include` values are
# ignored, so a newer client may name kinds an older server does not have.
# M112 (RESERVATIONS.md §5): reservation items likewise only with `include=reservation`.
# M120 (docs/WIKI.md §9.3): page_mention / page_shared likewise, by name each.
# M226 (docs/WIKI.md §34.11): page_comment likewise (`include=page_comment`).
# M228 (docs/WIKI.md §34.19): page_update likewise (`include=page_update`), under all only.
# M169 (LENDING.md §8.3): lending items likewise only with `include=lending`.


class ActivityCanvas(BaseModel):
    """A canvas_mention item's canvas (M76): it opens the canvas in its conversation."""

    # The item itself (one per canvas while unread; a later mention moves it).
    item_id: UUID
    canvas_id: UUID
    channel_id: UUID
    # The canvas's title now.
    title: str
    # The line around the mention as one plain line (mentions as names), at most 200 characters.
    excerpt: str
    # The version that added the (latest) mention.
    rev_id: UUID


class ActivityPage(BaseModel):
    """A page_mention / page_shared / page_comment (M226) / page_update (M228) item's page (M120):
    it opens the page (page_comment: at its thread; page_update: the page, or the changes from
    `from_rev_id` to `rev_id`). Listed only while I can read the page."""

    item_id: UUID
    page_id: UUID
    # The page's title and icon now.
    title: str
    icon: str | None
    # page_mention: the line around the mention (as for a canvas); page_comment: the comment as
    # one plain line ("" once it was deleted); else "".
    excerpt: str
    # page_mention: the version that added the (latest) mention; page_update (M228): the newest
    # version of the saves the item gathers.
    rev_id: UUID | None
    # page_shared: the level I was given.
    level: Literal["view", "edit", "full"] | None
    # page_comment (M226): the thread to open and the (latest) comment.
    thread_id: UUID | None = None
    comment_id: UUID | None = None
    # page_update (M228): the version before the first of the saves (compare it with `rev_id`),
    # and the lines they added and removed (summed over the saves). The item's `actor_ids` are
    # who saved, the newest first.
    from_rev_id: UUID | None = None
    lines_added: int | None = None
    lines_removed: int | None = None


class ActivityReservation(BaseModel):
    """A reservation item's notice (M112, docs/RESERVATIONS.md §5): it opens the reservations
    page. An operator's to-do is `done` once one of them handled it (or it is no longer
    needed)."""

    item_id: UUID
    pool_id: UUID
    pool_name: str
    reservation_id: UUID | None
    # The notice as one line of plain text (Japanese, written by the server).
    text: str
    # A to-do sent to the pool's operators (the others are news about my own reservation).
    operator: bool
    done: bool
    done_at: datetime | None
    # Who handled it (null: it went away by itself).
    done_by: UUID | None


class ActivityLending(BaseModel):
    """A lending item's notice (M169, docs/LENDING.md §8.2): it opens the equipment page at the
    loan (or the item; the keepers' morning summary opens the overdue list). The teacher's
    to-do (`role: approver`) is `done` once they decided, or 14 days after the return."""

    item_id: UUID
    # The equipment item and the loan (both null for the keepers' summary; loan_id null for an
    # item back from repair).
    lending_item_id: UUID | None
    loan_id: UUID | None
    # The item's name now (null for the summary).
    item_name: str | None
    # Why I got it: borrower (my own loan), approver (I am the teacher named), keeper (I keep
    # the equipment, or I am an administrator and nobody does), watcher (I asked to be told).
    role: Literal["borrower", "approver", "keeper", "watcher"]
    # The notice as one line of plain text (written by the server in my language).
    text: str
    done: bool
    done_at: datetime | None
    done_by: UUID | None


class ActivityItem(BaseModel):
    # The item's id (2026-10-07): the message's for mention / thread_reply / reaction, else the
    # canvas / page / reservation / lending item's `item_id`. PUT /activity/items/read takes it.
    id: UUID
    kind: ActivityKind
    # When it happened: the message's time, a reaction's (the newest on that message), or the
    # canvas save's.
    at: datetime
    # The message mentioning me, my message reacted to, or the reply; null for canvas_mention.
    message: MessageOut | None = None
    # canvas_mention only (M76): the canvas and the excerpt.
    canvas: ActivityCanvas | None = None
    # reservation only (M112): the notice.
    reservation: ActivityReservation | None = None
    # page_mention / page_shared (M120) / page_comment (M226) / page_update (M228) only.
    page: ActivityPage | None = None
    # lending only (M169): the notice.
    lending: ActivityLending | None = None
    # Who did it: the sender, or everyone who reacted (not me), or (page_update) everyone who
    # saved the page, the newest first.
    actor_ids: list[UUID]
    # A reaction item's emoji (the distinct ones on my message by others).
    emojis: list[str] = []
    # Read (MOBILE_UI.md §6.4): `at` is not after read_at, or I opened the item since it
    # happened (PUT /activity/items/read, 2026-10-07), or the item's message is read in its
    # conversation (mention / thread_reply: the channel's read position for a timeline row, the
    # thread's for a reply; 2026-10-06), or a reservation (lending) to-do is done. The unread dot
    # and the badge follow it. Null from a server before 2026-10-06: compare `at` with read_at.
    read: bool | None = None


class ActivityListOut(BaseModel):
    items: list[ActivityItem]
    # The oldest item's time: the next page's `cursor`; null at the end.
    next_cursor: datetime | None
    read_at: datetime


class ActivitySummaryOut(BaseModel):
    read_at: datetime
    # Unread items (at most 99), and whether one of them is a mention (the badge turns red):
    # after read_at, and for a mention or a thread reply its message not yet read in its
    # conversation (2026-10-06, MOBILE_UI.md §6.4; `read` on GET /activity's items).
    unread_count: int
    mention_unread: bool


class ActivityReadIn(BaseModel):
    read_at: datetime


class ActivityReadData(BaseModel):
    read_at: datetime


class ActivityItemsReadIn(BaseModel):
    # Items' `id`s from GET /activity (ids that are not my items are ignored).
    item_ids: list[UUID] = Field(min_length=1, max_length=100)


class ActivityItemsReadData(BaseModel):
    """To me (2026-10-07): I opened these activity items on one of my devices; each is read
    while its `at` is not after `read_at` (a reaction item with a newer reaction is unread
    again). Clients drop their dots and fetch the summary again."""

    item_ids: list[UUID]
    read_at: datetime


class ActivityUpdatedData(BaseModel):
    """To me: activity items I may hold changed in place (Review v0.1.22: a canvas version's body
    was erased, and the excerpts taken from it with it). A client showing or keeping the list
    reads it again (or drops the excerpt of these items); the badge does not change."""

    item_ids: list[UUID]


class ReactionAddedData(BaseModel):
    """To the message's author: someone reacted to it (the activity badge; a push if they asked for
    one)."""

    channel_id: UUID
    message_id: UUID
    user_id: UUID
    emoji: str
    at: datetime
