from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, Field


class ReminderCreate(BaseModel):
    remind_at: AwareDatetime
    note: str | None = Field(default=None, max_length=200)


class PageReminderCreate(BaseModel):
    """M233 (docs/WIKI.md §34.24): a reminder about a date mention on a page. `mention` is the
    mention's value as the body has it (`2026-12-04`, `2026-12-04T15:00+09:00`); the page's head
    must hold `<@date:mention>`."""

    mention: str = Field(min_length=10, max_length=32)
    remind_at: AwareDatetime
    note: str | None = Field(default=None, max_length=200)


class ReminderOut(BaseModel):
    id: UUID
    # A message's reminder: its message and conversation. M233: null for a page's reminder.
    message_id: UUID | None
    channel_id: UUID | None
    note: str | None
    # The message text when the reminder was set (the message may change or vanish later).
    # M233, a page's reminder: the line of the page that holds the date (read live, the date as
    # `2026-12-04`); "" once the date went from the page (mention_state orphaned).
    preview: str
    remind_at: datetime
    status: Literal["pending", "fired", "done", "cancelled"]
    fired_at: datetime | None
    created_at: datetime
    # L4: "ack" when the message's author asked me to acknowledge it. L6: "collect" when a
    # recurring post's collection is past due and I have not replied in its thread.
    kind: Literal["personal", "ack", "collect"] = "personal"
    # M233 (docs/WIKI.md §34.24): a reminder about a date mention on a Docs page — the page, its
    # title now, the mention's value (`<@date:…>`) and whether the page's head still holds it
    # (orphaned: the date went; the reminder still fires at its time). Null for a message's.
    page_id: UUID | None = None
    page_title: str | None = None
    mention: str | None = None
    mention_state: Literal["ok", "orphaned"] | None = None


class AckRemindOut(BaseModel):
    """L4: how many members were reminded (those already reminded and still open are skipped)."""

    reminded: int


class ReminderUpdatedData(BaseModel):
    reminder: ReminderOut
