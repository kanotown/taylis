"""フォローと「更新」 (M228, docs/WIKI.md §34.3-9, §34.19): who follows a page, what they are told.

A follow is the person's own (wiki_follows). U8 (2026-12-03): making a page (a page, a row, a
copy, a template) and commenting on one follow it (`reason` auto); an edit alone never does.
「フォロー」 in ⋯ follows (manual); 「フォローをやめる」 (⋯, or the activity item) deletes the
row, so a later comment follows again (as Notion). Bots follow nothing.

Someone else's new head of a page I follow (a save, a merge, a version restored, a template applied:
wiki.service._set_body) is an activity item `page_update` of mine — never a push (U8). One item per
page while unread and on the same day in my zone (my quiet-hours zone, else Asia/Tokyo): the next
save moves it (time, newest version) and adds its lines and its person; once I read it (or the day
changed) the next save starts another. Only while I can read the page: the readers are resolved in
the save's transaction, and the list (activity/repository._page_notices) and the event's delivery
(wiki.events._PERSONAL) check again. wiki.edited goes only when the item is new or gains a person,
not on every autosave.
"""

import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import utcnow
from app.events.outbox import write_outbox
from app.modules.activity.models import item_read
from app.modules.users import service as users
from app.modules.users.dnd import valid_zone
from app.modules.users.models import User
from app.modules.wiki import access, events
from app.modules.wiki.models import WikiFollow, WikiNotice, WikiPage, WikiPageRevision
from app.modules.wiki.schemas import FollowOut, WikiEditedData, WikiFollowUpdatedData

DEFAULT_ZONE = "Asia/Tokyo"
# An item names at most this many people (the newest first): 「A ほか N 人が編集」.
MAX_ACTORS = 20
# A page's update items are told to at most this many followers per save.
MAX_FOLLOWERS = 200
# Update items older than this go (the hourly housekeeping).
KEEP_DAYS = 90


async def reason_of(db: AsyncSession, user_id: uuid.UUID, page_id: uuid.UUID) -> str | None:
    """Why I follow the page (auto | manual), or None."""
    return await db.scalar(
        select(WikiFollow.reason).where(
            WikiFollow.user_id == user_id, WikiFollow.page_id == page_id
        )
    )


async def is_following(db: AsyncSession, user_id: uuid.UUID, page_id: uuid.UUID) -> bool:
    return await reason_of(db, user_id, page_id) is not None


async def _emit(db: AsyncSession, user_id: uuid.UUID, page_id: uuid.UUID, following: bool) -> None:
    await write_outbox(
        db,
        event_type=events.WIKI_FOLLOW_UPDATED,
        audience_type="user",
        audience_id=user_id,
        payload=WikiFollowUpdatedData(page_id=page_id, following=following).model_dump(mode="json"),
    )


async def _insert(db: AsyncSession, user_id: uuid.UUID, page_id: uuid.UUID, reason: str) -> bool:
    """True when the row is new."""
    stmt = (
        insert(WikiFollow)
        .values(user_id=user_id, page_id=page_id, reason=reason, created_at=utcnow())
        .on_conflict_do_nothing(index_elements=[WikiFollow.user_id, WikiFollow.page_id])
        .returning(WikiFollow.page_id)
    )
    return (await db.execute(stmt)).first() is not None


async def auto_follow(db: AsyncSession, person: User, page_id: uuid.UUID) -> None:
    """U8: the person made the page or commented on it (in that transaction). Not a bot."""
    if person.role == "bot":
        return
    if await _insert(db, person.id, page_id, "auto"):
        await _emit(db, person.id, page_id, True)


async def follow(db: AsyncSession, actor: User, page_id: uuid.UUID) -> tuple[FollowOut, bool]:
    """(the state, whether the follow is new). 「フォロー」 on a page I can read (404 otherwise);
    following already changes nothing (its reason stays)."""
    await access.require_level(db, actor, page_id, "view")
    created = await _insert(db, actor.id, page_id, "manual")
    if created:
        await _emit(db, actor.id, page_id, True)
    reason = await reason_of(db, actor.id, page_id)
    await db.commit()
    return FollowOut(page_id=page_id, following=True, reason=reason), created  # type: ignore[arg-type]


async def unfollow(db: AsyncSession, actor: User, page_id: uuid.UUID) -> FollowOut:
    """「フォローをやめる」 on a page I can read (404 otherwise; nothing to do is fine). The items
    already there stay (they are read like any other)."""
    await access.require_level(db, actor, page_id, "view")
    result = await db.execute(
        delete(WikiFollow)
        .where(WikiFollow.user_id == actor.id, WikiFollow.page_id == page_id)
        .returning(WikiFollow.page_id)
    )
    if result.first() is not None:
        await _emit(db, actor.id, page_id, False)
    await db.commit()
    return FollowOut(page_id=page_id, following=False, reason=None)


async def forget_user_in_tx(db: AsyncSession, user_id: uuid.UUID) -> None:
    """An anonymised person follows nothing any more."""
    await db.execute(delete(WikiFollow).where(WikiFollow.user_id == user_id))


def _zone(person: User) -> ZoneInfo:
    name = person.quiet_hours_tz
    return ZoneInfo(name if name and valid_zone(name) else DEFAULT_ZONE)


def same_day(first: datetime, now: datetime, zone: ZoneInfo) -> bool:
    return first.astimezone(zone).date() == now.astimezone(zone).date()


async def followers(db: AsyncSession, page_id: uuid.UUID, but: uuid.UUID) -> list[uuid.UUID]:
    rows = await db.execute(
        select(WikiFollow.user_id)
        .where(WikiFollow.page_id == page_id, WikiFollow.user_id != but)
        .order_by(WikiFollow.user_id)
        .limit(MAX_FOLLOWERS)
    )
    return list(rows.scalars().all())


async def notify_update(
    db: AsyncSession,
    page: WikiPage,
    actor: User,
    revision: WikiPageRevision,
    previous_head: uuid.UUID | None,
) -> None:
    """A new head of the page by `actor` (in its transaction; `previous_head` the one it
    replaced): the update items of its other followers who can read it now (module docstring)."""
    wanted = await followers(db, page.id, actor.id)
    if not wanted:
        return
    allowed = await events.readers(db, page.id, wanted)
    if not allowed:
        return
    people = {uid: p for uid, p in (await users.get_users(db, allowed)).items() if p.role != "bot"}
    if not people:
        return
    # Each follower's newest unread update item of this page (read: before their read position,
    # or opened since it last moved).
    rows = await db.execute(
        select(WikiNotice)
        .join(User, User.id == WikiNotice.user_id)
        .where(
            WikiNotice.page_id == page.id,
            WikiNotice.kind == "update",
            WikiNotice.user_id.in_(list(people)),
            WikiNotice.at > User.activity_read_at,
            ~item_read(WikiNotice.user_id, WikiNotice.id, WikiNotice.at),
        )
        .order_by(WikiNotice.at.desc())
    )
    unread: dict[uuid.UUID, WikiNotice] = {}
    for found in rows.scalars().all():
        unread.setdefault(found.user_id, found)
    now = utcnow()
    added, removed = revision.lines_added or 0, revision.lines_removed or 0
    for user_id in sorted(people):
        person = people[user_id]
        current = unread.get(user_id)
        notice: WikiNotice
        if current is not None and same_day(current.created_at, now, _zone(person)):
            notice = current
            previous = list(notice.actor_ids or [])
            new_person = actor.id not in previous
            notice.actor_ids = [actor.id, *[a for a in previous if a != actor.id]][:MAX_ACTORS]
            notice.actor_id = actor.id
            notice.rev_id = revision.id
            notice.lines_added = (notice.lines_added or 0) + added
            notice.lines_removed = (notice.lines_removed or 0) + removed
            notice.at = now
            if not new_person:
                continue
        else:
            notice = WikiNotice(
                user_id=user_id,
                page_id=page.id,
                kind="update",
                rev_id=revision.id,
                from_rev_id=previous_head,
                actor_id=actor.id,
                actor_ids=[actor.id],
                lines_added=added,
                lines_removed=removed,
                excerpt="",
                at=now,
                created_at=now,
            )
            db.add(notice)
        await db.flush()
        await events.emit_personal(
            db,
            user_id,
            WikiEditedData(
                page_id=page.id, item_id=notice.id, title=page.title, by_user_id=actor.id
            ),
        )
    await db.flush()


async def prune(db: AsyncSession, *, now: datetime) -> int:
    """Update items past KEEP_DAYS (read or not: the page's history keeps what happened)."""
    result = await db.execute(
        delete(WikiNotice)
        .where(WikiNotice.kind == "update", WikiNotice.at < now - timedelta(days=KEEP_DAYS))
        .returning(WikiNotice.id)
    )
    return len(result.all())
