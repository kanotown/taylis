"""M233 (docs/WIKI.md §34.3-14, §34.24): reminders about the date mentions of a Docs page.

A page's reminder is kept outside the body (Markdown cannot say who set it): `reminders.page_id`
and the mention's value (`mention`, e.g. ``2026-12-04`` of ``<@date:2026-12-04>``). Every new head
of the page (wiki/service._set_body: saves, merges, restores, templates; the Notion import's and
sync's overwrites) runs `after_body_change` in the same transaction. The rule is lighter than the
comments' (M226): a value is the anchor, not a place.

- The new head still holds the value (anywhere, outside code): the reminder stays (and an
  orphaned one is ok again: an undo, a restored version).
- Else, when exactly one value went and exactly one new value came (someone changed the date):
  the reminder follows it — `remind_at` moves by the same amount (dates.shift: the instants when
  both have a time, else the days) and `mention` becomes the new value. A time already past
  fires at the worker's next round.
- Else (the date was deleted, or several changed at once): orphaned. The reminder still fires at
  its time (a lost reminder is worse than one too many); the owner sees 「本文から日付が消えました」
  and can cancel it.

Only pending reminders move (a fired one has done its work). A changed row goes to its owner as
wiki.reminder.updated. No imports of the wiki's services (they call this).
"""

import uuid
from collections import Counter

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.doctext import blocks as doc_blocks
from app.core.doctext import dates
from app.core.time import utcnow
from app.events.outbox import write_outbox
from app.modules.reminders.events import PAGE_REMINDER_UPDATED, ReminderUpdatedData
from app.modules.reminders.models import Reminder
from app.modules.reminders.schemas import ReminderOut
from app.modules.wiki.models import WikiPage

PREVIEW_LENGTH = 200


def page_preview(body: str, mention: str) -> str:
    """The line of the page that holds the date mention, as a reader reads it ("" without)."""
    line = dates.line_of(body, mention)
    if line is None:
        return ""
    text = doc_blocks.reading_text(line).strip()
    return " ".join(text.split())[:PREVIEW_LENGTH]


def page_out(row: Reminder, page: WikiPage | None) -> ReminderOut:
    """A page's reminder as its owner sees it; `page` None once they cannot read it (no title, no
    text)."""
    readable = page is not None and not page.is_deleted
    return ReminderOut(
        id=row.id,
        message_id=None,
        channel_id=None,
        note=row.note,
        preview=page_preview(page.body, row.mention or "") if readable and page else "",
        remind_at=row.remind_at,
        status=row.status,  # type: ignore[arg-type]
        fired_at=row.fired_at,
        created_at=row.created_at,
        kind="personal",
        page_id=row.page_id,
        page_title=(page.title if readable and page else None),
        mention=row.mention,
        mention_state=row.mention_state,  # type: ignore[arg-type]
    )


async def emit_page(db: AsyncSession, row: Reminder, page: WikiPage | None) -> None:
    await write_outbox(
        db,
        event_type=PAGE_REMINDER_UPDATED,
        audience_type="user",
        audience_id=row.user_id,
        channel_id=None,
        payload=ReminderUpdatedData(reminder=page_out(row, page)).model_dump(mode="json"),
    )


def follow(row: Reminder, before: Counter[str], after: Counter[str]) -> bool:
    """`row` moved from the values of the old head to the new one (module docstring). True when
    it changed."""
    mention = row.mention or ""
    if after[mention] > 0:
        if row.mention_state != "ok":
            row.mention_state = "ok"
            return True
        return False
    gone = [value for value in before if after[value] == 0]
    came = [value for value in after if before[value] == 0]
    if row.mention_state == "ok" and gone == [mention] and len(came) == 1:
        delta = dates.shift(mention, came[0])
        if delta is not None:
            row.remind_at = row.remind_at + delta
            row.mention = came[0]
            return True
    if row.mention_state != "orphaned":
        row.mention_state = "orphaned"
        return True
    return False


async def after_body_change(db: AsyncSession, page: WikiPage, before: str) -> None:
    """In the transaction of a new head (`page.body` already the new one): the page's pending
    reminders follow their dates."""
    if before == page.body or ("<@date:" not in before and "<@date:" not in page.body):
        return
    rows = list(
        (
            await db.execute(
                select(Reminder)
                .where(Reminder.page_id == page.id, Reminder.status == "pending")
                .order_by(Reminder.id)
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    if not rows:
        return
    old = Counter(dates.values_in(before))
    new = Counter(dates.values_in(page.body))
    now = utcnow()
    for row in rows:
        if follow(row, old, new):
            row.updated_at = now
            await emit_page(db, row, page)
    await db.flush()


async def open_on_page(db: AsyncSession, user_id: uuid.UUID, page_id: uuid.UUID) -> list[Reminder]:
    stmt = select(Reminder).where(
        Reminder.user_id == user_id,
        Reminder.page_id == page_id,
        Reminder.status.in_(("pending", "fired")),
    )
    return list((await db.execute(stmt)).scalars().all())
