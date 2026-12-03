"""「最近」, 「ページの情報」 and 「ページの記録」 of the Docs (M224, docs/WIKI.md §34.3-6, §7.2).

- GET /wiki/recent: the pages I opened lately (visits.py), only the live ones I can read now.
- GET /wiki/pages/{id}/info: dates and counts for whoever can read the page: its versions, the
  pages linking here that I can read, its authors (as 「版の履歴」 shows them) and how many opened
  it in the last 30 days — never who.
- GET /wiki/pages/{id}/activity: what happened to the page, the newest first, from its versions
  (a run of one person's versions is one entry) and the audit log (title, icon, place, trash,
  lock, a database's properties and views; a change of access only for people with full access).
  A former parent I cannot read now is 「…」 (no id, no title), as in the breadcrumbs.

Every path checks access first: a page I cannot read is 404 page_not_found (access.require_level).
"""

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import bad_request
from app.core.time import utcnow
from app.modules.audit.models import AuditLog
from app.modules.users.models import User
from app.modules.wiki import access, visits
from app.modules.wiki import repository as repo
from app.modules.wiki import service as pages
from app.modules.wiki.models import WikiLink, WikiPage, WikiPageRevision, WikiPageVisit
from app.modules.wiki.schemas import (
    ActivityKind,
    Crumb,
    PageActivityItem,
    PageActivityPage,
    PageEditorOut,
    PageInfoOut,
    PageViewsOut,
    RecentPage,
    RecentPagesOut,
)

DEFAULT_RECENT = 20
MAX_RECENT = 100
MAX_ACTIVITY = 100
# One person's versions no further apart than this are one 「編集」 entry.
RUN_GAP = timedelta(minutes=30)
# Rows read at once from each source (an answer stops where either ran out unread).
REVISION_BATCH = 500

# Audit actions on a page (target_type wiki_page) and the entry each one is.
AUDIT_KINDS: dict[str, ActivityKind] = {
    "wiki.rename": "renamed",
    "wiki.icon": "icon_changed",
    "wiki.move": "moved",
    "wiki.trash": "trashed",
    "wiki.restore": "restored",
    "wiki.lock": "locked",
    "wiki.unlock": "unlocked",
    "wiki.revision_erased": "revision_erased",
    "wiki.access_changed": "access_changed",
    "wiki.access_takeover": "access_changed",
    "wiki.schema_changed": "schema_changed",
    "wiki.view_saved": "view_changed",
    "wiki.view_deleted": "view_changed",
}
# Shown only to people with full access (who may change it: WIKI.md §7.2).
FULL_ONLY = frozenset({"wiki.access_changed", "wiki.access_takeover"})
# Version kinds and their entries; runs of one person's are joined. create is the page's own
# entry (from the page, always last), side versions are not in the history.
REVISION_KINDS: dict[str, ActivityKind] = {
    "save": "edited",
    "merge": "edited",
    "props": "edited",
    "erased": "edited",
    "import": "imported",
    "restore": "version_restored",
}
RUNS = frozenset({"edited", "imported"})


# --- 最近 ----------------------------------------------------------------------------------------


async def recent(db: AsyncSession, actor: User, limit: int = DEFAULT_RECENT) -> RecentPagesOut:
    """My visits, the newest first: the live pages I can read now (rows and templates too)."""
    stmt = (
        repo.visible_pages(actor)
        .add_columns(WikiPageVisit.visited_at)
        .join(
            WikiPageVisit,
            (WikiPageVisit.page_id == WikiPage.id) & (WikiPageVisit.user_id == actor.id),
        )
        .where(WikiPage.deleted_at.is_(None))
        .order_by(WikiPageVisit.visited_at.desc(), WikiPage.id)
        .limit(limit)
    )
    rows = (await db.execute(stmt)).all()
    hidden = await pages._hidden_parents(db, actor, [row[0] for row in rows])
    items = pages._items(((p, int(r), bool(pv)) for p, r, pv, _ in rows), hidden)
    return RecentPagesOut(
        pages=[
            RecentPage(**item.model_dump(), visited_at=row[3])
            for item, row in zip(items, rows, strict=True)
        ]
    )


# --- ページの情報 --------------------------------------------------------------------------------


async def page_info(db: AsyncSession, actor: User, page_id: uuid.UUID) -> PageInfoOut:
    page, _ = await access.require_level(db, actor, page_id, "view")
    R = WikiPageRevision
    authors = (
        await db.execute(
            select(R.author_id, func.count(), func.max(R.created_at))
            .where(R.page_id == page.id, R.kind != "side")
            .group_by(R.author_id)
            .order_by(func.max(R.created_at).desc(), R.author_id)
        )
    ).all()
    backlinks = await db.scalar(
        select(func.count())
        .select_from(WikiLink)
        .join(WikiPage, WikiPage.id == WikiLink.src_page_id)
        .where(
            WikiLink.dst_page_id == page.id,
            WikiPage.deleted_at.is_(None),
            WikiPage.is_template.is_(False),
            access.readable_clause(actor, WikiPage.id),
        )
    )
    children = await db.scalar(
        select(func.count())
        .select_from(WikiPage)
        .where(
            WikiPage.parent_id == page.id,
            WikiPage.deleted_at.is_(None),
            WikiPage.kind != "row",
            WikiPage.is_template.is_(False),
            access.readable_clause(actor, WikiPage.id),
        )
    )
    viewers, views = await visits.counts(db, page.id, utcnow())
    return PageInfoOut(
        page_id=page.id,
        created_at=page.created_at,
        created_by=page.created_by,
        updated_at=page.updated_at,
        updated_by=page.updated_by,
        versions=sum(int(count) for _, count, _ in authors),
        backlinks=int(backlinks or 0),
        children=int(children or 0),
        editors=[
            PageEditorOut(user_id=author, versions=int(count), last_edited_at=last)
            for author, count, last in authors
        ],
        views=PageViewsOut(days=visits.VIEW_DAYS, viewers=viewers, views=views),
    )


# --- ページの記録 --------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Raw:
    """One row of either source, in the order of the answer: (at, source, id) descending."""

    at: datetime
    source: str  # "r" a version, "a" an audit row ("r" first at the same instant)
    id: Any  # the version's uuid / the audit row's number
    actor_id: uuid.UUID | None
    kind: str  # the version's kind / the audit action
    details: dict[str, Any]

    def key(self) -> tuple[datetime, str]:
        return (self.at, self.source)

    def cursor(self) -> str:
        return f"{self.at.isoformat()}|{self.source}|{self.id}"


def _newer(a: _Raw, b: _Raw) -> bool:
    if a.key() != b.key():
        return a.key() > b.key()
    return bool(a.id > b.id)


def _parse_cursor(cursor: str | None) -> tuple[datetime, str, Any] | None:
    if cursor is None:
        return None
    try:
        raw_at, source, raw_id = cursor.split("|", 2)
        at = datetime.fromisoformat(raw_at)
        if source == "r":
            return at, source, uuid.UUID(raw_id)
        if source == "a":
            return at, source, int(raw_id)
    except ValueError:
        pass
    raise bad_request("invalid_cursor", "Malformed cursor")


async def _audit_rows(
    db: AsyncSession, page_id: uuid.UUID, before: tuple[datetime, str, Any] | None, limit: int
) -> list[_Raw]:
    A = AuditLog
    stmt = select(A.id, A.at, A.actor_id, A.action, A.details).where(
        A.target_type == "wiki_page",
        A.target_id == str(page_id),
        A.action.in_(list(AUDIT_KINDS)),
    )
    if before is not None:
        at, source, last = before
        # At the same instant the versions come first: after an audit row, its older audit rows.
        tie = A.id < last if source == "a" else A.id.is_not(None)
        stmt = stmt.where(or_(A.at < at, and_(A.at == at, tie)))
    stmt = stmt.order_by(A.at.desc(), A.id.desc()).limit(limit)
    return [
        _Raw(at=at, source="a", id=rid, actor_id=actor, kind=action, details=details or {})
        for rid, at, actor, action, details in (await db.execute(stmt)).all()
    ]


async def _revision_rows(
    db: AsyncSession, page_id: uuid.UUID, before: tuple[datetime, str, Any] | None, limit: int
) -> list[_Raw]:
    R = WikiPageRevision
    stmt = select(R.id, R.created_at, R.author_id, R.kind).where(
        R.page_id == page_id, R.kind.in_(list(REVISION_KINDS))
    )
    if before is not None:
        at, source, last = before
        # After an audit row, no version of the same instant is left (they came first).
        if source == "r":
            stmt = stmt.where(or_(R.created_at < at, and_(R.created_at == at, R.id < last)))
        else:
            stmt = stmt.where(R.created_at < at)
    stmt = stmt.order_by(R.created_at.desc(), R.id.desc()).limit(limit)
    return [
        _Raw(at=at, source="r", id=rid, actor_id=author, kind=kind, details={})
        for rid, at, author, kind in (await db.execute(stmt)).all()
    ]


def _parent_id(value: Any) -> uuid.UUID | None:
    if not value:
        return None
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


async def _places(db: AsyncSession, actor: User, ids: set[uuid.UUID]) -> dict[uuid.UUID, Crumb]:
    """Former and new parents as I may see them now (one I cannot read: 「…」)."""
    if not ids:
        return {}
    rows = {
        p.id: p for p in (await db.execute(select(WikiPage).where(WikiPage.id.in_(ids)))).scalars()
    }
    levels = await access.levels_of(db, actor, ids)
    out: dict[uuid.UUID, Crumb] = {}
    for pid in ids:
        row = rows.get(pid)
        if row is not None and row.deleted_at is None and levels.get(pid, 0) >= 1:
            out[pid] = Crumb(id=row.id, title=row.title, icon=row.icon, readable=True)
        else:
            out[pid] = Crumb(id=None, title=None, icon=None, readable=False)
    return out


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def _audit_item(raw: _Raw, places: dict[uuid.UUID, Crumb]) -> PageActivityItem:
    kind = AUDIT_KINDS[raw.kind]
    item = PageActivityItem(kind=kind, at=raw.at, actor_id=raw.actor_id)
    details = raw.details
    if kind == "renamed":
        item.title_before, item.title_after = _text(details.get("from")), _text(details.get("to"))
    elif kind == "icon_changed":
        item.icon_before, item.icon_after = _text(details.get("from")), _text(details.get("to"))
    elif kind == "moved":
        before, after = _parent_id(details.get("from")), _parent_id(details.get("to"))
        item.from_parent = places.get(before) if before else None
        item.to_parent = places.get(after) if after else None
    elif kind == "trashed":
        pages_moved = details.get("pages")
        item.count = pages_moved if isinstance(pages_moved, int) and pages_moved > 0 else 1
    return item


async def activity(
    db: AsyncSession,
    actor: User,
    page_id: uuid.UUID,
    *,
    cursor: str | None = None,
    limit: int = 50,
) -> PageActivityPage:
    """「ページの記録」: `limit` entries, the newest first (the page's own 「作成」 last)."""
    page, rank = await access.require_level(db, actor, page_id, "view")
    before = _parse_cursor(cursor)
    audit_batch = min(limit * 4, 400)
    audits = await _audit_rows(db, page.id, before, audit_batch)
    revisions = await _revision_rows(db, page.id, before, REVISION_BATCH)
    audits_done = len(audits) < audit_batch
    revisions_done = len(revisions) < REVISION_BATCH
    full = rank >= access.LEVELS["full"]
    moved_ids: set[uuid.UUID] = set()
    for row in audits:
        if row.kind == "wiki.move":
            for side in ("from", "to"):
                pid = _parent_id(row.details.get(side))
                if pid is not None:
                    moved_ids.add(pid)
    places = await _places(db, actor, moved_ids)

    items: list[PageActivityItem] = []
    last: _Raw | None = None
    more = False
    run: tuple[ActivityKind, uuid.UUID | None] | None = None
    ai = ri = 0
    while True:
        a = audits[ai] if ai < len(audits) else None
        r = revisions[ri] if ri < len(revisions) else None
        # Past what one source read, the other's rows may be out of order: stop there.
        if (a is None and not audits_done) or (r is None and not revisions_done):
            more = True
            break
        if a is None and r is None:
            break
        take_revision = a is None or (r is not None and _newer(r, a))
        raw = r if take_revision else a
        assert raw is not None
        if take_revision:
            kind = REVISION_KINDS[raw.kind]
            current = items[-1] if items else None
            if (
                kind in RUNS
                and run == (kind, raw.actor_id)
                and current is not None
                and current.since is not None
                and current.since - raw.at <= RUN_GAP
            ):
                current.count += 1
                current.since = raw.at
            else:
                if len(items) >= limit:
                    more = True
                    break
                item = PageActivityItem(kind=kind, at=raw.at, actor_id=raw.actor_id)
                if kind in RUNS:
                    item.since = raw.at
                    run = (kind, raw.actor_id)
                else:
                    run = None
                items.append(item)
            ri += 1
        else:
            if raw.kind in FULL_ONLY and not full:
                ai += 1  # not mine to see; it does not break a run of versions either
                last = raw
                continue
            if len(items) >= limit:
                more = True
                break
            items.append(_audit_item(raw, places))
            run = None
            ai += 1
        last = raw
    if not more:
        items.append(PageActivityItem(kind="created", at=page.created_at, actor_id=page.created_by))
    return PageActivityPage(
        items=items, next_cursor=last.cursor() if more and last is not None else None
    )
