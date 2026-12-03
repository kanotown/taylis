"""Who opened which page lately (M224, docs/WIKI.md §34.3-6): 「最近」 and the page info's counts.

GET /wiki/pages/{id} records a visit of the person who read it (the router, after the access
check; never the MCP tools or the AI, which read through the service). One statement: the
person's row (wiki_page_visits) is written at most once every VISIT_GAP, and only then the page's
count of the day (wiki_page_view_days, without anyone's id). An answer 304 (a device that kept the
page sends If-None-Match) is a visit as well; within the gap — the page opened again, or read
again after wiki.page.updated — nothing is written.

The rows name the person for their own 「最近」 only: the page info counts the people whose last
visit is within VIEW_DAYS and the day counts, never who (WIKI.md §34.3-6: 誰がいつ読んだかを見張る
道具にしない). The hourly housekeeping drops rows past KEEP; past a person's newest KEEP_PER_USER
pages, rows older than VIEW_DAYS go too (newer ones stay, or the counts would be short).
"""

import uuid
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.wiki.models import WikiPageViewDay, WikiPageVisit

VISIT_GAP = timedelta(minutes=10)
VIEW_DAYS = 30
KEEP = timedelta(days=90)
KEEP_PER_USER = 100

_RECORD = text(
    """
    WITH visit AS (
        INSERT INTO wiki_page_visits AS v (user_id, page_id, visited_at, visits)
        VALUES (CAST(:user_id AS uuid), CAST(:page_id AS uuid), CAST(:now AS timestamptz), 1)
        ON CONFLICT (user_id, page_id) DO UPDATE
            SET visited_at = excluded.visited_at, visits = v.visits + 1
            WHERE v.visited_at <= excluded.visited_at - CAST(:gap AS interval)
        RETURNING 1
    )
    INSERT INTO wiki_page_view_days AS d (page_id, day, views)
    SELECT CAST(:page_id AS uuid), CAST(:day AS date), 1 FROM visit
    ON CONFLICT (page_id, day) DO UPDATE SET views = d.views + 1
    """
)


def utc_day(at: datetime) -> date:
    """The day (UTC) a time falls on: the day counts' key."""
    return at.astimezone(UTC).date()


async def record(db: AsyncSession, user_id: uuid.UUID, page_id: uuid.UUID, now: datetime) -> None:
    """A visit of a page the person can read (the caller checked). Not committed."""
    await db.execute(
        _RECORD,
        {"user_id": user_id, "page_id": page_id, "now": now, "gap": VISIT_GAP, "day": utc_day(now)},
    )


async def counts(db: AsyncSession, page_id: uuid.UUID, now: datetime) -> tuple[int, int]:
    """(people whose last visit is within VIEW_DAYS, visits within the last VIEW_DAYS days)."""
    viewers = await db.scalar(
        select(func.count())
        .select_from(WikiPageVisit)
        .where(
            WikiPageVisit.page_id == page_id,
            WikiPageVisit.visited_at > now - timedelta(days=VIEW_DAYS),
        )
    )
    first_day = utc_day(now) - timedelta(days=VIEW_DAYS - 1)
    views = await db.scalar(
        select(func.coalesce(func.sum(WikiPageViewDay.views), 0)).where(
            WikiPageViewDay.page_id == page_id, WikiPageViewDay.day >= first_day
        )
    )
    return int(viewers or 0), int(views or 0)


_PRUNE_PER_USER = text(
    """
    DELETE FROM wiki_page_visits v
    USING (
        SELECT user_id, page_id,
               row_number() OVER (PARTITION BY user_id ORDER BY visited_at DESC, page_id) AS n
        FROM wiki_page_visits
    ) ranked
    WHERE v.user_id = ranked.user_id AND v.page_id = ranked.page_id
      AND ranked.n > CAST(:keep AS integer) AND v.visited_at < CAST(:older_than AS timestamptz)
    """
)


async def prune(db: AsyncSession, *, now: datetime) -> int:
    """Rows past KEEP, and a person's rows past their newest KEEP_PER_USER that are older than
    VIEW_DAYS; day counts past KEEP. Not committed."""
    gone = await db.execute(delete(WikiPageVisit).where(WikiPageVisit.visited_at < now - KEEP))
    over = await db.execute(
        _PRUNE_PER_USER,
        {"keep": KEEP_PER_USER, "older_than": now - timedelta(days=VIEW_DAYS)},
    )
    await db.execute(delete(WikiPageViewDay).where(WikiPageViewDay.day < utc_day(now - KEEP)))
    return int(getattr(gone, "rowcount", 0) or 0) + int(getattr(over, "rowcount", 0) or 0)


async def forget_user_in_tx(db: AsyncSession, user_id: uuid.UUID) -> None:
    """An anonymised person's visits go (their own 「最近」; the day counts have no names)."""
    await db.execute(delete(WikiPageVisit).where(WikiPageVisit.user_id == user_id))
