"""Events of the wiki (docs/WIKI.md §10, SYNC_PROTOCOL.md §17) and the outbox audience `page`.

wiki.changed goes to everyone with only the change feed's number (what changed differs per
person). wiki.page.updated has the audience `page`: the relay resolves it when it sends, from the
effective access at that moment, so someone who can no longer read the page never gets it.
wiki.mentioned and wiki.shared go to one person each and are checked the same way when sent
(M226 wiki.commented and M228 wiki.edited too). Review v0.1.105-main (P1): so is M233's
wiki.reminder.updated when it names the page's text (its title, the line of the date), which an
edit by someone else may have changed; one without them (the reminder cancelled once its owner
could no longer read the page) still goes, so their devices drop it.
"""

import uuid
from collections.abc import Iterable

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.events.envelope import Audience
from app.events.models import OutboxEvent
from app.events.outbox import AudienceResolver, write_outbox
from app.modules.reminders.events import PAGE_REMINDER_UPDATED
from app.modules.wiki.comment_schemas import WikiCommentedData, WikiCommentsChangedData
from app.modules.wiki.db_schemas import WikiRowsChangedData
from app.modules.wiki.models import WikiPage
from app.modules.wiki.schemas import (
    PageChange,
    WikiChangedData,
    WikiEditedData,
    WikiFavoritesUpdatedData,
    WikiFollowUpdatedData,
    WikiMentionedData,
    WikiPageUpdatedData,
    WikiSharedData,
    to_meta,
)

WIKI_CHANGED = "wiki.changed"
WIKI_PAGE_UPDATED = "wiki.page.updated"
WIKI_MENTIONED = "wiki.mentioned"
WIKI_SHARED = "wiki.shared"
WIKI_ROWS_CHANGED = "wiki.rows.changed"
# M157 (WIKI.md §33): my 「お気に入り」 changed (to me only).
WIKI_FAVORITES_UPDATED = "wiki.favorites.updated"
# M226 (WIKI.md §34.11): a page's comments changed (its readers); a comment for me (one reader).
WIKI_COMMENTS_CHANGED = "wiki.comments.changed"
WIKI_COMMENTED = "wiki.commented"
# M228 (WIKI.md §34.3-9): I follow a page now or no longer (to me); a page I follow was saved by
# someone else (to one follower: an activity item page_update, never a push).
WIKI_FOLLOW_UPDATED = "wiki.follow.updated"
WIKI_EDITED = "wiki.edited"
# Events for one person that name a page: delivered only while they can still read it.
_PERSONAL = (WIKI_MENTIONED, WIKI_SHARED, WIKI_COMMENTED, WIKI_EDITED)

__all__ = [
    "WIKI_CHANGED",
    "WIKI_COMMENTED",
    "WIKI_COMMENTS_CHANGED",
    "WIKI_EDITED",
    "WIKI_FAVORITES_UPDATED",
    "WIKI_FOLLOW_UPDATED",
    "WIKI_MENTIONED",
    "WIKI_PAGE_UPDATED",
    "WIKI_ROWS_CHANGED",
    "WIKI_SHARED",
    "WikiChangedData",
    "WikiCommentedData",
    "WikiCommentsChangedData",
    "WikiEditedData",
    "WikiFavoritesUpdatedData",
    "WikiFollowUpdatedData",
    "WikiMentionedData",
    "WikiPageUpdatedData",
    "WikiRowsChangedData",
    "WikiSharedData",
]

# The active people who can read a live page now (the SQL of access.principal_clause, for every
# user at once): named users (guests and bots too), and for admins and members the workspace and
# their groups.
_READERS = """
SELECT u.id FROM users u
WHERE u.deactivated_at IS NULL {only}
  AND EXISTS (SELECT 1 FROM wiki_pages p WHERE p.id = :page AND p.deleted_at IS NULL)
  AND EXISTS (
    SELECT 1 FROM wiki_effective_grants e
    WHERE e.page_id = :page AND (
      (e.principal_type = 'user' AND e.principal_id = u.id)
      OR (u.role NOT IN ('guest', 'bot') AND (
            e.principal_type = 'workspace'
            OR (e.principal_type = 'group' AND e.principal_id IN (
                  SELECT m.group_id FROM user_group_members m WHERE m.user_id = u.id))))))
ORDER BY u.id
"""


async def readers(
    db: AsyncSession, page_id: uuid.UUID, among: Iterable[uuid.UUID] | None = None
) -> list[uuid.UUID]:
    """Who can read the page now (of `among`, when given)."""
    params: dict[str, object] = {"page": page_id}
    only = ""
    if among is not None:
        ids = list(dict.fromkeys(among))
        if not ids:
            return []
        only = "AND u.id = ANY(CAST(:ids AS uuid[]))"
        params["ids"] = ids
    rows = await db.execute(text(_READERS.format(only=only)), params)
    return [row[0] for row in rows.all()]


async def emit_changed(db: AsyncSession, seq: int) -> None:
    await write_outbox(
        db,
        event_type=WIKI_CHANGED,
        audience_type="all",
        payload=WikiChangedData(seq=seq).model_dump(mode="json"),
    )


async def emit_page_updated(db: AsyncSession, page: WikiPage, change: PageChange) -> None:
    await write_outbox(
        db,
        event_type=WIKI_PAGE_UPDATED,
        audience_type="page",
        audience_id=page.id,
        payload=WikiPageUpdatedData(
            page=to_meta(page).model_copy(update={"parent_id": None}), change=change
        ).model_dump(mode="json"),
    )


async def emit_rows_changed(db: AsyncSession, database_ids: Iterable[uuid.UUID]) -> None:
    """wiki.rows.changed to whoever can read each database when it is sent (M123): its rows,
    values, schema or views changed."""
    ids = sorted(set(database_ids))
    if not ids:
        return
    rows = await db.execute(
        text(
            "SELECT page_id, schema_version, nextval('wiki_rows_seq') FROM wiki_databases "
            "WHERE page_id = ANY(CAST(:ids AS uuid[])) ORDER BY page_id"
        ),
        {"ids": ids},
    )
    for page_id, version, seq in rows.all():
        await write_outbox(
            db,
            event_type=WIKI_ROWS_CHANGED,
            audience_type="page",
            audience_id=page_id,
            payload=WikiRowsChangedData(
                database_id=page_id, seq=int(seq), schema_version=int(version)
            ).model_dump(mode="json"),
        )


async def emit_personal(
    db: AsyncSession,
    user_id: uuid.UUID,
    data: WikiMentionedData | WikiSharedData | WikiCommentedData | WikiEditedData,
) -> None:
    if isinstance(data, WikiMentionedData):
        event_type = WIKI_MENTIONED
    elif isinstance(data, WikiCommentedData):
        event_type = WIKI_COMMENTED
    elif isinstance(data, WikiEditedData):
        event_type = WIKI_EDITED
    else:
        event_type = WIKI_SHARED
    await write_outbox(
        db,
        event_type=event_type,
        audience_type="user",
        audience_id=user_id,
        payload=data.model_dump(mode="json"),
    )


async def emit_comments_changed(
    db: AsyncSession, page_id: uuid.UUID, thread_id: uuid.UUID | None, open_count: int
) -> None:
    """M226: wiki.comments.changed to whoever can read the page when it is sent."""
    await write_outbox(
        db,
        event_type=WIKI_COMMENTS_CHANGED,
        audience_type="page",
        audience_id=page_id,
        payload=WikiCommentsChangedData(
            page_id=page_id, thread_id=thread_id, open_count=open_count
        ).model_dump(mode="json"),
    )


def _names_page_text(reminder: dict[str, object]) -> bool:
    """A page reminder's payload (ReminderOut) carries something of the page: its title, the line
    of the date or the date's value (reminders/page_anchors.page_out with the page)."""
    return (
        reminder.get("page_title") is not None
        or bool(reminder.get("preview"))
        or reminder.get("mention") is not None
    )


async def resolve_page_audience(db: AsyncSession, event: OutboxEvent) -> Audience | None:
    """The audience of a wiki event, or None when it is not one (the caller resolves it)."""
    if event.audience_type == "page" and event.audience_id is not None:
        return Audience(kind="users", ids=tuple(await readers(db, event.audience_id)))
    if (
        event.event_type == PAGE_REMINDER_UPDATED
        and event.audience_type == "user"
        and event.audience_id is not None
    ):
        reminder = event.payload.get("reminder") or {}
        page_id = reminder.get("page_id")
        if page_id and _names_page_text(reminder):
            allowed = await readers(db, uuid.UUID(str(page_id)), [event.audience_id])
            return Audience(kind="users", ids=tuple(allowed))
        return Audience(kind="users", ids=(event.audience_id,))
    if (
        event.event_type in _PERSONAL
        and event.audience_type == "user"
        and event.audience_id is not None
    ):
        page_id = uuid.UUID(str(event.payload["page_id"]))
        allowed = await readers(db, page_id, [event.audience_id])
        return Audience(kind="users", ids=tuple(allowed))
    return None


def audience_resolver(fallback: AudienceResolver) -> AudienceResolver:
    """The relay's resolver: wiki events here, everything else as before (channels)."""

    async def resolve(db: AsyncSession, event: OutboxEvent) -> Audience:
        audience = await resolve_page_audience(db, event)
        if audience is not None:
            return audience
        return await fallback(db, event)

    return resolve
