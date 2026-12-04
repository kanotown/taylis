"""Activity (M39): the feed, its summary and the read position (MOBILE_UI.md §7.2).

M76 (CANVAS.md §20): canvas mentions are items too, for the clients that ask for them by name
(`include=canvas_mention`): the phones of M39-M76 fail on an item without a message."""

import uuid
from collections.abc import Collection
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import set_committed_value

from app.core.time import utcnow
from app.events.outbox import write_outbox
from app.modules.activity import repository as repo
from app.modules.activity.events import ACTIVITY_ITEMS_READ, ACTIVITY_READ
from app.modules.activity.schemas import (
    ActivityCanvas,
    ActivityFilter,
    ActivityItem,
    ActivityItemsReadData,
    ActivityLending,
    ActivityListOut,
    ActivityPage,
    ActivityReadData,
    ActivityReservation,
    ActivitySummaryOut,
)
from app.modules.lending import notices as lending_notices
from app.modules.messages.models import Message
from app.modules.messages.service import messages_out
from app.modules.reads import service as reads
from app.modules.reservations import repository as reservations_repo
from app.modules.threads import service as threads
from app.modules.users.models import User
from app.modules.wiki.models import WikiNotice

# M120 (docs/WIKI.md §9.3): the wiki's kinds by the name a client asks for them, and the notice
# kind each one is. M226 (§34.11): page_comment. M228 (§34.19): page_update.
PAGE_KINDS = {
    "page_mention": "mention",
    "page_shared": "shared",
    "page_comment": "comment",
    "page_update": "update",
}
_PAGE_ITEM_KINDS = {notice: name for name, notice in PAGE_KINDS.items()}
# M228: a page I follow saved by someone else is not addressed to me: under 「すべて」 only, and
# it counts in the badge as a reaction does (not red).
_NOT_MENTIONS = frozenset({"update"})


def _page_kinds(include: Collection[str], kind: str) -> list[str]:
    if kind not in ("all", "mentions"):
        return []
    return [
        notice
        for name, notice in PAGE_KINDS.items()
        if name in include and (kind == "all" or notice not in _NOT_MENTIONS)
    ]


def _page_actors(notice: WikiNotice) -> list[uuid.UUID]:
    """Who did it: an update item's people (the newest first), else its one actor."""
    if notice.actor_ids:
        return list(notice.actor_ids)
    return [notice.actor_id] if notice.actor_id else []


def _item_key(item: ActivityItem) -> tuple[datetime, str, str]:
    """Newest first; ties in a fixed order (kind, then the message or the canvas item)."""
    ref: object = ""
    if item.message:
        ref = item.message.id
    elif item.canvas:
        ref = item.canvas.item_id
    elif item.reservation:
        ref = item.reservation.item_id
    elif item.page:
        ref = item.page.item_id
    elif item.lending:
        ref = item.lending.item_id
    return item.at, item.kind, str(ref)


async def list_activity(
    db: AsyncSession,
    actor: User,
    *,
    kind: ActivityFilter,
    cursor: datetime | None,
    limit: int,
    include: Collection[str] = (),
) -> ActivityListOut:
    """Newest first, the kinds merged by time; `cursor` is the previous page's `next_cursor`.
    `include`: the kinds a client asks for by name (M76: canvas_mention, under all and
    mentions)."""
    items: list[ActivityItem] = []
    read_at = actor.activity_read_at
    if "canvas_mention" in include and kind in ("all", "mentions"):
        for row, canvas in await repo.canvas_mentions(db, actor.id, before=cursor, limit=limit):
            items.append(
                ActivityItem(
                    id=row.id,
                    kind="canvas_mention",
                    at=row.at,
                    canvas=ActivityCanvas(
                        item_id=row.id,
                        canvas_id=canvas.id,
                        channel_id=canvas.channel_id,
                        title=canvas.title,
                        excerpt=row.excerpt,
                        rev_id=row.rev_id,
                    ),
                    actor_ids=[row.actor_id],
                    read=row.at <= read_at,
                )
            )
    for page_notice, wiki_page in await repo.page_notices(
        db, actor, _page_kinds(include, kind), before=cursor, limit=limit
    ):
        items.append(
            ActivityItem(
                id=page_notice.id,
                kind=_PAGE_ITEM_KINDS[page_notice.kind],  # type: ignore[arg-type]
                at=page_notice.at,
                page=ActivityPage(
                    item_id=page_notice.id,
                    page_id=wiki_page.id,
                    title=wiki_page.title,
                    icon=wiki_page.icon,
                    excerpt=page_notice.excerpt,
                    rev_id=page_notice.rev_id,
                    level=page_notice.level,  # type: ignore[arg-type]
                    thread_id=page_notice.thread_id,
                    comment_id=page_notice.comment_id,
                    from_rev_id=page_notice.from_rev_id,
                    lines_added=page_notice.lines_added,
                    lines_removed=page_notice.lines_removed,
                ),
                actor_ids=_page_actors(page_notice),
                read=page_notice.at <= read_at,
            )
        )
    if "reservation" in include and kind == "all":
        for notice, pool_name in await reservations_repo.notices_for(
            db, actor.id, before=cursor, limit=limit
        ):
            items.append(
                ActivityItem(
                    id=notice.id,
                    kind="reservation",
                    at=notice.at,
                    reservation=ActivityReservation(
                        item_id=notice.id,
                        pool_id=notice.pool_id,
                        pool_name=pool_name,
                        reservation_id=notice.reservation_id,
                        text=notice.text,
                        operator=notice.operator,
                        done=notice.done_at is not None,
                        done_at=notice.done_at,
                        done_by=notice.done_by,
                    ),
                    actor_ids=[],
                    read=notice.at <= read_at or notice.done_at is not None,
                )
            )
    if "lending" in include and kind == "all":
        for lending_notice, item_name in await lending_notices.notices_for(
            db, actor, before=cursor, limit=limit
        ):
            items.append(
                ActivityItem(
                    id=lending_notice.id,
                    kind="lending",
                    at=lending_notice.at,
                    lending=ActivityLending(
                        item_id=lending_notice.id,
                        lending_item_id=lending_notice.item_id,
                        loan_id=lending_notice.loan_id,
                        item_name=item_name,
                        role=lending_notice.role,  # type: ignore[arg-type]
                        text=lending_notice.text,
                        done=lending_notice.done_at is not None,
                        done_at=lending_notice.done_at,
                        done_by=lending_notice.done_by,
                    ),
                    actor_ids=[],
                    read=lending_notice.at <= read_at or lending_notice.done_at is not None,
                )
            )
    # Mentions and replies already read in their conversation are read here too (2026-10-06).
    mention_rows: list[Message] = []
    reply_rows: list[Message] = []
    if kind in ("all", "mentions"):
        mention_rows = await repo.mentions(db, actor.id, before=cursor, limit=limit)
    if kind in ("all", "threads"):
        reply_rows = await repo.replies(db, actor.id, before=cursor, limit=limit)
    seen = await repo.read_ids(
        db, actor.id, [m.id for m in (*mention_rows, *reply_rows) if m.created_at > read_at]
    )
    if mention_rows:
        for message in await messages_out(db, mention_rows, actor.id):
            items.append(
                ActivityItem(
                    id=message.id,
                    kind="mention",
                    at=message.created_at,
                    message=message,
                    actor_ids=[message.sender_id],
                    read=message.created_at <= read_at or message.id in seen,
                )
            )
    if reply_rows:
        for message in await messages_out(db, reply_rows, actor.id):
            items.append(
                ActivityItem(
                    id=message.id,
                    kind="thread_reply",
                    at=message.created_at,
                    message=message,
                    actor_ids=[message.sender_id],
                    read=message.created_at <= read_at or message.id in seen,
                )
            )
    if kind in ("all", "reactions"):
        groups = await repo.reactions(db, actor.id, before=cursor, limit=limit)
        messages = await repo.messages_by_ids(db, [g[0] for g in groups])
        shaped = {m.id: m for m in await messages_out(db, messages, actor.id)}
        for message_id, at, actors, emojis in groups:
            if message_id in shaped:
                items.append(
                    ActivityItem(
                        id=message_id,
                        kind="reaction",
                        at=at,
                        message=shaped[message_id],
                        actor_ids=actors,
                        emojis=emojis,
                        read=at <= read_at,
                    )
                )
    items.sort(key=_item_key, reverse=True)
    page = items[:limit]
    # Items opened since they happened are read too (2026-10-07, MOBILE_UI.md §6.4).
    opened = await repo.opened(db, actor.id, [i.id for i in page if not i.read])
    for item in page:
        if not item.read and item.id in opened and item.at <= opened[item.id]:
            item.read = True
    full = len(items) >= limit
    return ActivityListOut(
        items=page,
        next_cursor=page[-1].at if page and full else None,
        read_at=read_at,
    )


async def summary(
    db: AsyncSession, actor: User, include: Collection[str] = ()
) -> ActivitySummaryOut:
    count, mention = await repo.unread(
        db,
        actor.id,
        actor.activity_read_at,
        canvas="canvas_mention" in include,
        reservation="reservation" in include,
        lending=await lending_notices.reader_scope(db, actor) if "lending" in include else None,
    )
    # M120: wiki notices are addressed to me, so they count as mentions (the red badge); M228:
    # but a page I follow saved by someone else is not (it counts, not red).
    kinds = _page_kinds(include, "all")
    pages = await repo.unread_page_notices(
        db, actor, [k for k in kinds if k not in _NOT_MENTIONS], actor.activity_read_at
    )
    updates = await repo.unread_page_notices(
        db, actor, [k for k in kinds if k in _NOT_MENTIONS], actor.activity_read_at
    )
    return ActivitySummaryOut(
        read_at=actor.activity_read_at,
        unread_count=min(count + pages + updates, repo.UNREAD_CAP),
        mention_unread=mention or pages > 0,
    )


async def mark_read(
    db: AsyncSession,
    actor: User,
    read_at: datetime,
    include: Collection[str] = (),
) -> ActivitySummaryOut:
    """Moves the read position forward only (max-merge, like read states), never past now; my other
    devices follow. The items opened one by one at or below it are forgotten (they are read by
    the position now)."""
    target = min(read_at, utcnow())
    # The forward-only rule is applied by the database against the stored value (REVIEW-v0.1.43
    # #10): two devices' requests that read the same old position must not let the older one,
    # committing last, move it back. The UPDATE re-checks its WHERE on the latest row version.
    stored = await repo.advance_read_at(db, actor.id, target)
    if stored is not None:
        await repo.purge_opened(db, actor.id, stored)
        await write_outbox(
            db,
            event_type=ACTIVITY_READ,
            audience_type="user",
            audience_id=actor.id,
            payload=ActivityReadData(read_at=stored).model_dump(mode="json"),
        )
        await db.commit()
    else:
        stored = await repo.read_at(db, actor.id)
    set_committed_value(actor, "activity_read_at", stored)
    return await summary(db, actor, include)


async def mark_items_read(
    db: AsyncSession,
    actor: User,
    item_ids: list[uuid.UUID],
    include: Collection[str] = (),
) -> ActivitySummaryOut:
    """2026-10-07 (MOBILE_UI.md §6.4): I opened these items: each is read until it happens again
    (a reaction item's newer reaction). Idempotent; ids that are not my items (or are read by the
    read position already) are not stored. My other devices follow through activity.items_read."""
    now = utcnow()
    wanted = list(dict.fromkeys(item_ids))
    ids = await repo.own_items(db, actor, wanted, actor.activity_read_at)
    if ids:
        await repo.open_items(db, actor.id, ids, now)
        await write_outbox(
            db,
            event_type=ACTIVITY_ITEMS_READ,
            audience_type="user",
            audience_id=actor.id,
            payload=ActivityItemsReadData(item_ids=ids, read_at=now).model_dump(mode="json"),
        )
    # 2026-10-12 (SYNC_PROTOCOL.md §10.7): a mention opened is seen, so its conversation is read
    # up to it (and its thread, for a reply), as in Slack: the channel's (thread's) mention badge
    # goes, later messages stay unread. Whether or not the item was still unread here.
    moved = await _read_opened_mentions(db, actor, wanted)
    if ids or moved:
        await db.commit()
    return await summary(db, actor, include)


async def _read_opened_mentions(db: AsyncSession, actor: User, ids: list[uuid.UUID]) -> bool:
    """Read positions moved forward to the opened mentions; my devices follow through
    read.updated / thread.updated. True when something was written."""
    mentions = await repo.opened_mentions(db, actor, ids)
    channel_upto: dict[uuid.UUID, int] = {}
    thread_upto: dict[uuid.UUID, int] = {}
    for message in mentions:
        channel_id, parent_id, seq = message.channel_id, message.parent_id, message.seq
        if parent_id is None or message.also_in_channel:
            channel_upto[channel_id] = max(channel_upto.get(channel_id, 0), seq)
        if parent_id is not None:
            thread_upto[parent_id] = max(thread_upto.get(parent_id, 0), seq)
    for channel_id, seq in channel_upto.items():
        await reads.advance_in_tx(db, actor.id, channel_id, seq, last_seq=seq)
    for parent_id, seq in thread_upto.items():
        parent = await db.get(Message, parent_id)
        if parent is not None and parent.deleted_at is None:
            await threads.mark_read_in_tx(db, parent, actor.id, seq)
    return bool(channel_upto or thread_upto)
