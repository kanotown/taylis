"""M226 (docs/WIKI.md §34.11): the anchors of a page's comment threads in the database.

`after_body_change` runs in the transaction of every new head of a page (wiki/service._set_body:
a save, a merge, a restored version, a template applied; the Notion import and sync overwriting a
page) and moves the anchors of its open threads (app/core/doctext/anchors.py), off the event loop.
The body itself is never touched. When a thread's lines or state changed, readers of the page get
wiki.comments.changed (thread_id null).
"""

import uuid
from collections.abc import Iterable
from functools import partial
from typing import Any

from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.doctext import anchors as doc_anchors
from app.core.doctext import body as doc
from app.core.doctext import save as doc_save
from app.modules.groups import service as groups
from app.modules.users import service as users
from app.modules.wiki import events
from app.modules.wiki.comment_schemas import CommentAnchorOut
from app.modules.wiki.models import WikiComment, WikiPage


def to_anchor(data: dict[str, Any]) -> doc_anchors.Anchor:
    return doc_anchors.Anchor(
        line_start=int(data.get("line_start", 0)),
        line_end=int(data.get("line_end", 0)),
        quote=str(data.get("quote", "")),
        prefix=str(data.get("prefix", "")),
        suffix=str(data.get("suffix", "")),
        state="orphaned" if data.get("state") == "orphaned" else "ok",
        by="lines" if data.get("by") == "lines" else "text",
    )


def to_json(anchor: doc_anchors.Anchor, rev_id: uuid.UUID) -> dict[str, Any]:
    return {
        "line_start": anchor.line_start,
        "line_end": anchor.line_end,
        "quote": anchor.quote,
        "prefix": anchor.prefix,
        "suffix": anchor.suffix,
        "state": anchor.state,
        "by": anchor.by,
        "rev_id": str(rev_id),
    }


def to_out(data: dict[str, Any], head_rev_id: uuid.UUID | None) -> CommentAnchorOut:
    """The API's anchor: an open thread's lines are always of the head (`head_rev_id`), a
    resolved one's of the version stored with it."""
    anchor = to_anchor(data)
    stored = data.get("rev_id")
    rev_id = head_rev_id if head_rev_id is not None else uuid.UUID(str(stored))
    return CommentAnchorOut(
        line_start=anchor.line_start,
        line_end=anchor.line_end,
        quote=anchor.quote,
        prefix=anchor.prefix,
        suffix=anchor.suffix,
        state=anchor.state,
        rev_id=rev_id,
    )


async def mention_names(db: AsyncSession, bodies: Iterable[str]) -> dict[str, str]:
    """Display names (people) and names (groups) of the mentions in the bodies, by id: what a
    reader sees of them (doc_anchors.visible_line)."""
    user_ids: set[uuid.UUID] = set()
    group_ids: set[uuid.UUID] = set()
    for text in bodies:
        if "<@" not in text:
            continue
        found_users, found_groups = doc.mention_tokens(text)
        user_ids |= found_users
        group_ids |= found_groups
    names = {
        str(uid): u.display_name for uid, u in (await users.get_users(db, sorted(user_ids))).items()
    }
    if group_ids:
        names.update(
            {
                str(gid): name
                for gid, name in (await groups.names_for(db, sorted(group_ids))).items()
            }
        )
    return names


def live_thread(root: Any = WikiComment) -> Any:
    """The thread of `root` still has a live comment (a thread whose comments were all deleted is
    gone)."""
    other = aliased(WikiComment)
    return exists().where(other.thread_id == root.id, other.deleted_at.is_(None))


async def open_count(db: AsyncSession, page_id: uuid.UUID) -> int:
    count = await db.scalar(
        select(func.count())
        .select_from(WikiComment)
        .where(
            WikiComment.page_id == page_id,
            WikiComment.id == WikiComment.thread_id,
            WikiComment.resolved_at.is_(None),
            live_thread(),
        )
    )
    return int(count or 0)


async def emit_changed(db: AsyncSession, page_id: uuid.UUID, thread_id: uuid.UUID | None) -> None:
    await events.emit_comments_changed(db, page_id, thread_id, await open_count(db, page_id))


async def after_body_change(db: AsyncSession, page: WikiPage, before: str) -> None:
    """In the transaction of a new head (`page.body`, `page.head_rev_id` already the new ones):
    the open threads' anchors moved from `before` to it. Only the anchors that moved or changed
    state are written (an open thread's lines are always of the head)."""
    if before == page.body:
        return
    rows = list(
        (
            await db.execute(
                select(WikiComment)
                .where(
                    WikiComment.page_id == page.id,
                    WikiComment.id == WikiComment.thread_id,
                    WikiComment.resolved_at.is_(None),
                    WikiComment.anchor.is_not(None),
                    live_thread(),
                )
                .order_by(WikiComment.id)
            )
        )
        .scalars()
        .all()
    )
    if not rows:
        return
    old = [to_anchor(row.anchor or {}) for row in rows]
    names = await mention_names(db, [page.body])
    moved = await doc_save.run_off_loop(
        partial(doc_anchors.reanchor, old, before, page.body, names=names)
    )
    changed = False
    for row, was, now in zip(rows, old, moved, strict=True):
        if now != was:
            row.anchor = to_json(now, page.head_rev_id)
            changed = True
    if changed:
        await db.flush()
        await emit_changed(db, page.id, None)
