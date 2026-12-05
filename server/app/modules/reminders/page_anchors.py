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
wiki.reminder.updated while they can read the page. No imports of the wiki's services (they call
this).

Review v0.1.105-main (P1): the event carries the page's title and the line of the date, so it is
checked twice against the owner's access to the page, as wiki.mentioned and the other events for
one person that name a page: here, when it is written (an owner who no longer reads the page gets
no event about the edit at all; their list leaves the reminder out and the worker cancels it when
due), and by the relay when it is sent (wiki/events.py: a row that names the page's text goes to
an owner who can read it then). A row without the page (`page_out(row, None)`: no title, no line,
no date value) still goes out, so a cancelled reminder leaves the owner's devices.
"""

import hashlib
import uuid
from collections import Counter

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.doctext import blocks as doc_blocks
from app.core.doctext import dates
from app.core.time import utcnow
from app.events.outbox import write_outbox
from app.modules.messages.mentions import inline_plain
from app.modules.reminders.events import PAGE_REMINDER_UPDATED, ReminderUpdatedData
from app.modules.reminders.models import Reminder
from app.modules.reminders.schemas import ReminderOut
from app.modules.wiki import events as wiki_events
from app.modules.wiki.models import WikiPage

PREVIEW_LENGTH = 200


def page_preview(body: str, mention: str) -> str:
    """The line of the page that shows the date mention as a chip, as a reader reads it ("" when
    none does): the dates as their readings, emphasis, code and links without their marks (review
    v0.1.105-main: `**` stayed in the preview)."""
    line = dates.line_of(body, mention)
    if line is None:
        return ""
    text = inline_plain(doc_blocks.reading_text(line)).strip()
    return " ".join(text.split())[:PREVIEW_LENGTH]


def page_out(row: Reminder, page: WikiPage | None) -> ReminderOut:
    """A page's reminder as its owner sees it; `page` None once they cannot read it (no title, no
    text, and no date value: the date may have moved by an edit they could not read)."""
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
        mention=row.mention if readable else None,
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
    readers: set[uuid.UUID] | None = None
    for row in rows:
        if follow(row, old, new):
            row.updated_at = now
            if readers is None:
                owners = {r.user_id for r in rows}
                readers = set(await wiki_events.readers(db, page.id, owners))
            if row.user_id in readers:
                await emit_page(db, row, page)
    await db.flush()


async def lock_owner_page(db: AsyncSession, user_id: uuid.UUID, page_id: uuid.UUID) -> None:
    """Review v0.1.105-main (P2): one person's reminders on one page are made one at a time (a
    transaction-scoped advisory lock), so the second of two requests at once (two devices, a
    retry) finds the first's row and answers with it instead of making another. The first row has
    nothing to lock yet, hence no FOR UPDATE."""
    digest = hashlib.sha256(b"page_reminder:" + user_id.bytes + page_id.bytes).digest()
    key = int.from_bytes(digest[:8], "big") - (1 << 63)
    await db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": key})


async def open_on_page(db: AsyncSession, user_id: uuid.UUID, page_id: uuid.UUID) -> list[Reminder]:
    stmt = select(Reminder).where(
        Reminder.user_id == user_id,
        Reminder.page_id == page_id,
        Reminder.status.in_(("pending", "fired")),
    )
    return list((await db.execute(stmt)).scalars().all())
