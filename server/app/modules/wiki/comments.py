"""M226 (docs/WIKI.md §34.3-8, §34.11): comments on a page — on a range of its text or on the whole
page, in threads, resolved and reopened.

Who may do what (the server only, §4.7):

- read and write comments: everyone who can read the page (§34.6 U1; a guest only on a page shared
  with them by name, §4.4). A page someone cannot read (or one in the trash) is 404 page_not_found
  on the page's paths and 404 wiki_comment_not_found on a comment's: the same as one that is not
  there. A locked page (M157) still takes comments (they are not the page's content).
- edit a comment: its author. Delete one: its author, or someone with full access to the page
  (audited when it is not their own).
- resolve / reopen a thread: someone who can edit the page, or whoever started the thread.

A thread's anchor is placed on the body the client showed (`rev_id`, moved to the head when older)
and kept outside the body (comment_anchors.py); the body never changes because of a comment.

A new comment tells (the activity item page_comment, wiki.commented, a push): the people it
mentions (`<@id>`, groups expanded) and those who wrote in the thread before, among those who can
read the page, never its author or a bot; at most 50. An edit tells only the people it newly
mentions. Every change goes to the page's readers as wiki.comments.changed.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from functools import partial

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.doctext import anchors as doc_anchors
from app.core.doctext import body as doc
from app.core.doctext import save as doc_save
from app.core.errors import AppError, bad_request, conflict, forbidden, not_found
from app.core.ids import uuid7
from app.core.time import utcnow
from app.events.outbox import write_outbox
from app.modules.activity.events import ACTIVITY_UPDATED, ActivityUpdatedData
from app.modules.audit import service as audit
from app.modules.groups import service as groups
from app.modules.messages.mentions import notification_text
from app.modules.users import service as users
from app.modules.users.models import User
from app.modules.wiki import access, comment_anchors, events, follows
from app.modules.wiki import repository as repo
from app.modules.wiki import service as pages
from app.modules.wiki.access import LEVELS
from app.modules.wiki.comment_anchors import live_thread
from app.modules.wiki.comment_schemas import (
    CommentCreate,
    CommentOut,
    CommentsOut,
    CommentsReadOut,
    CommentThreadOut,
    CommentUpdate,
    WikiCommentedData,
)
from app.modules.wiki.models import WikiComment, WikiCommentRead, WikiNotice, WikiPage

# §34.3-8: at most this many open threads on a page (what a new head moves).
MAX_OPEN_THREADS = 200
MAX_THREAD_COMMENTS = 500
# GET lists the open threads and this many resolved ones (the latest).
MAX_RESOLVED_LISTED = 100
MAX_NOTIFIED = 50


def comment_not_found() -> AppError:
    return not_found("wiki_comment_not_found", "Comment not found")


def _limit(what: str) -> AppError:
    return conflict("wiki_comment_limit", f"Too many {what}")


# --- loading ---------------------------------------------------------------------------------


async def _lock_page(db: AsyncSession, page_id: uuid.UUID) -> WikiPage:
    """The page's row in share mode: a save (FOR UPDATE) waits, so an anchor placed now is of the
    head that stays until this commits."""
    stmt = (
        select(WikiPage)
        .where(WikiPage.id == page_id)
        .with_for_update(read=True)
        .execution_options(populate_existing=True)
    )
    page = (await db.execute(stmt)).scalar_one_or_none()
    if page is None or page.is_deleted:
        raise access.page_not_found()
    return page


async def _comment(
    db: AsyncSession, actor: User, comment_id: uuid.UUID
) -> tuple[WikiComment, WikiPage, int]:
    """A comment of a live page the actor can read, else 404 wiki_comment_not_found."""
    comment = await db.get(WikiComment, comment_id)
    if comment is None:
        raise comment_not_found()
    page = await access.load_page(db, comment.page_id)
    if page is None or page.is_deleted:
        raise comment_not_found()
    rank = await access.level_of(db, actor, page.id)
    if rank < LEVELS["view"]:
        raise comment_not_found()
    return comment, page, rank


async def _thread_rows(db: AsyncSession, thread_ids: list[uuid.UUID]) -> list[WikiComment]:
    if not thread_ids:
        return []
    stmt = (
        select(WikiComment)
        .where(WikiComment.thread_id.in_(thread_ids))
        .order_by(WikiComment.created_at, WikiComment.id)
    )
    return list((await db.execute(stmt)).scalars().all())


async def _read_at(db: AsyncSession, user_id: uuid.UUID, page_id: uuid.UUID) -> datetime | None:
    return await db.scalar(
        select(WikiCommentRead.read_at).where(
            WikiCommentRead.user_id == user_id, WikiCommentRead.page_id == page_id
        )
    )


def _comment_out(row: WikiComment) -> CommentOut:
    return CommentOut(
        id=row.id,
        thread_id=row.thread_id,
        author_id=row.author_id,
        body="" if row.deleted_at is not None else row.body,
        created_at=row.created_at,
        edited_at=row.edited_at,
        deleted=row.deleted_at is not None,
    )


def _unread(rows: list[WikiComment], me: uuid.UUID, read_at: datetime | None) -> int:
    return sum(
        1
        for r in rows
        if r.deleted_at is None
        and r.author_id != me
        and (read_at is None or r.created_at > read_at)
    )


def _thread_out(
    root: WikiComment,
    rows: list[WikiComment],
    page: WikiPage,
    me: uuid.UUID,
    read_at: datetime | None,
) -> CommentThreadOut:
    anchor = None
    if root.anchor is not None:
        head = page.head_rev_id if root.resolved_at is None else None
        anchor = comment_anchors.to_out(root.anchor, head)
    return CommentThreadOut(
        id=root.id,
        page_id=root.page_id,
        anchor=anchor,
        resolved_at=root.resolved_at,
        resolved_by=root.resolved_by,
        created_at=root.created_at,
        last_at=max(r.created_at for r in rows),
        unread_count=_unread(rows, me, read_at),
        comments=[_comment_out(r) for r in rows],
    )


async def _one_thread(
    db: AsyncSession, actor: User, page: WikiPage, thread_id: uuid.UUID
) -> CommentThreadOut | None:
    rows = await _thread_rows(db, [thread_id])
    root = next((r for r in rows if r.id == thread_id), None)
    if root is None or all(r.deleted_at is not None for r in rows):
        return None
    return _thread_out(root, rows, page, actor.id, await _read_at(db, actor.id, page.id))


def _open_order(thread: CommentThreadOut) -> tuple[int, int, datetime]:
    if thread.anchor is None:
        return (1, 0, thread.created_at)
    return (0, thread.anchor.line_start, thread.created_at)


async def list_comments(
    db: AsyncSession, actor: User, page_id: uuid.UUID, *, resolved: bool | None = None
) -> CommentsOut:
    page, _ = await access.require_level(db, actor, page_id, "view")
    roots = (WikiComment.page_id == page.id, WikiComment.id == WikiComment.thread_id, live_thread())
    open_ids: list[uuid.UUID] = []
    resolved_ids: list[uuid.UUID] = []
    if resolved is not True:
        open_ids = list(
            (
                await db.execute(
                    select(WikiComment.id).where(*roots, WikiComment.resolved_at.is_(None))
                )
            )
            .scalars()
            .all()
        )
    if resolved is not False:
        resolved_ids = list(
            (
                await db.execute(
                    select(WikiComment.id)
                    .where(*roots, WikiComment.resolved_at.is_not(None))
                    .order_by(WikiComment.resolved_at.desc(), WikiComment.id.desc())
                    .limit(MAX_RESOLVED_LISTED)
                )
            )
            .scalars()
            .all()
        )
    rows = await _thread_rows(db, open_ids + resolved_ids)
    by_thread: dict[uuid.UUID, list[WikiComment]] = {}
    for row in rows:
        by_thread.setdefault(row.thread_id, []).append(row)
    read_at = await _read_at(db, actor.id, page.id)

    def threads(ids: list[uuid.UUID]) -> list[CommentThreadOut]:
        out: list[CommentThreadOut] = []
        for thread_id in ids:
            members = by_thread.get(thread_id, [])
            root = next((r for r in members if r.id == thread_id), None)
            if root is not None:
                out.append(_thread_out(root, members, page, actor.id, read_at))
        return out

    open_threads = sorted(threads(open_ids), key=_open_order)
    resolved_threads = threads(resolved_ids)
    open_count = (
        len(open_ids) if resolved is not True else await comment_anchors.open_count(db, page.id)
    )
    resolved_count = int(
        await db.scalar(
            select(func.count())
            .select_from(WikiComment)
            .where(*roots, WikiComment.resolved_at.is_not(None))
        )
        or 0
    )
    # The dot counts every live comment by others after my position (all threads).
    unread = await db.scalar(
        select(func.count())
        .select_from(WikiComment)
        .where(
            WikiComment.page_id == page.id,
            WikiComment.deleted_at.is_(None),
            WikiComment.author_id != actor.id,
            *([WikiComment.created_at > read_at] if read_at is not None else []),
        )
    )
    return CommentsOut(
        page_id=page.id,
        head_rev_id=page.head_rev_id,
        threads=open_threads + resolved_threads,
        open_count=open_count,
        resolved_count=resolved_count,
        read_at=read_at,
        unread_count=int(unread or 0),
    )


# --- writing ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Written:
    thread: CommentThreadOut
    created: bool


async def _place(db: AsyncSession, page: WikiPage, data: CommentCreate) -> dict[str, object] | None:
    """The new thread's anchor on the head (moved from the version the client showed)."""
    given = data.anchor
    if given is None:
        return None
    shown = page.body
    if given.rev_id is not None and given.rev_id != page.head_rev_id:
        revision = await repo.get_revision(db, given.rev_id)
        if revision is not None and revision.page_id == page.id and revision.kind != "erased":
            shown = revision.body
    names = await comment_anchors.mention_names(db, {shown, page.body})
    head = page.body

    def work() -> doc_anchors.Anchor:
        placed = doc_anchors.place(
            doc_anchors.split_lines(shown),
            line_start=given.line_start,
            line_end=given.line_end,
            quote=given.quote,
            prefix=given.prefix,
            suffix=given.suffix,
            names=names,
        )
        if shown != head:
            (placed,) = doc_anchors.reanchor([placed], shown, head, names=names)
        return placed

    return comment_anchors.to_json(await doc_save.run_off_loop(work), page.head_rev_id)


async def create(db: AsyncSession, actor: User, page_id: uuid.UUID, data: CommentCreate) -> Written:
    """A new thread or a reply (see the module's docstring)."""
    page, _ = await access.require_level(db, actor, page_id, "view")
    done = await db.scalar(
        select(WikiComment).where(
            WikiComment.author_id == actor.id, WikiComment.client_id == data.client_id
        )
    )
    if done is not None:
        if done.page_id != page.id:
            raise conflict("idempotency_conflict", "client_id was already used for another page")
        thread = await _one_thread(db, actor, page, done.thread_id)
        if thread is None:
            raise comment_not_found()
        await db.commit()
        return Written(thread, False)
    page = await _lock_page(db, page.id)
    root: WikiComment | None = None
    if data.thread_id is not None:
        if data.anchor is not None:
            raise bad_request("invalid_comment_anchor", "A reply has no anchor: its thread has one")
        root = await db.get(WikiComment, data.thread_id)
        if root is None or root.page_id != page.id or not root.is_thread:
            raise comment_not_found()
        members = await _thread_rows(db, [root.id])
        if all(r.deleted_at is not None for r in members):
            raise comment_not_found()
        if root.resolved_at is not None:
            raise conflict("wiki_comment_resolved", "Reopen the thread to reply")
        if len(members) >= MAX_THREAD_COMMENTS:
            raise _limit("comments in this thread")
    elif await comment_anchors.open_count(db, page.id) >= MAX_OPEN_THREADS:
        raise _limit("open comment threads on this page")
    new_id = uuid7()
    comment = WikiComment(
        id=new_id,
        page_id=page.id,
        thread_id=root.id if root is not None else new_id,
        author_id=actor.id,
        body=data.body,
        anchor=await _place(db, page, data) if root is None else None,
        client_id=data.client_id,
        created_at=utcnow(),
    )
    try:
        async with db.begin_nested():
            db.add(comment)
            await db.flush()
    except IntegrityError as exc:
        # The same client_id at the same moment (a retry racing the first try): the first one's.
        if "uq_wiki_comments_client" not in str(exc.orig):
            raise
        await db.rollback()
        return await create(db, actor, page_id, data)
    await follows.auto_follow(db, actor, page.id)  # M228 (U8): I commented on it
    await _notify(db, page, actor, comment, before="")
    await comment_anchors.emit_changed(db, page.id, comment.thread_id)
    thread = await _one_thread(db, actor, page, comment.thread_id)
    assert thread is not None
    await db.commit()
    return Written(thread, True)


async def edit(
    db: AsyncSession, actor: User, comment_id: uuid.UUID, data: CommentUpdate
) -> CommentThreadOut:
    comment, page, _ = await _comment(db, actor, comment_id)
    if comment.deleted_at is not None:
        raise comment_not_found()
    if comment.author_id != actor.id:
        raise forbidden("wiki_comment_edit_restricted", "Only its author can change a comment")
    if data.body != comment.body:
        before = comment.body
        comment.body = data.body
        comment.edited_at = utcnow()
        await db.flush()
        await _refresh_excerpts(db, comment)
        await _notify(db, page, actor, comment, before=before)
        await comment_anchors.emit_changed(db, page.id, comment.thread_id)
    thread = await _one_thread(db, actor, page, comment.thread_id)
    assert thread is not None
    await db.commit()
    return thread


async def delete(db: AsyncSession, actor: User, comment_id: uuid.UUID) -> None:
    comment, page, rank = await _comment(db, actor, comment_id)
    if comment.deleted_at is not None:
        return
    own = comment.author_id == actor.id
    if not own and rank < LEVELS["full"]:
        raise forbidden(
            "wiki_comment_delete_restricted",
            "Only its author or someone with full access can delete a comment",
        )
    comment.deleted_at = utcnow()
    comment.body = ""
    await db.flush()
    await _refresh_excerpts(db, comment)
    if not own:
        await audit.record_in_tx(
            db,
            actor_id=actor.id,
            action="wiki.comment_deleted",
            target_type="wiki_page",
            target_id=page.id,
            details={"comment_id": str(comment.id), "author_id": str(comment.author_id)},
        )
    await comment_anchors.emit_changed(db, page.id, comment.thread_id)
    await db.commit()


async def _thread_root(
    db: AsyncSession, actor: User, thread_id: uuid.UUID
) -> tuple[WikiComment, WikiPage, int]:
    root, page, rank = await _comment(db, actor, thread_id)
    if not root.is_thread or all(
        r.deleted_at is not None for r in await _thread_rows(db, [root.id])
    ):
        raise comment_not_found()
    if rank < LEVELS["edit"] and root.author_id != actor.id:
        raise forbidden(
            "wiki_comment_resolve_restricted",
            "Only people who can edit the page, or who started the thread, can do this",
        )
    return root, page, rank


async def resolve(db: AsyncSession, actor: User, thread_id: uuid.UUID) -> CommentThreadOut:
    root, page, _ = await _thread_root(db, actor, thread_id)
    if root.resolved_at is None:
        page = await _lock_page(db, page.id)
        root.resolved_at = utcnow()
        root.resolved_by = actor.id
        if root.anchor is not None:
            # The lines are of the head now: a reopening moves them from there.
            root.anchor = {**root.anchor, "rev_id": str(page.head_rev_id)}
        await db.flush()
        await comment_anchors.emit_changed(db, page.id, root.id)
    thread = await _one_thread(db, actor, page, root.id)
    assert thread is not None
    await db.commit()
    return thread


async def reopen(db: AsyncSession, actor: User, thread_id: uuid.UUID) -> CommentThreadOut:
    root, page, _ = await _thread_root(db, actor, thread_id)
    if root.resolved_at is not None:
        page = await _lock_page(db, page.id)
        if await comment_anchors.open_count(db, page.id) >= MAX_OPEN_THREADS:
            raise _limit("open comment threads on this page")
        if root.anchor is not None:
            root.anchor = await _anchor_to_head(db, page, root.anchor)
        root.resolved_at = None
        root.resolved_by = None
        await db.flush()
        await comment_anchors.emit_changed(db, page.id, root.id)
    thread = await _one_thread(db, actor, page, root.id)
    assert thread is not None
    await db.commit()
    return thread


async def _anchor_to_head(
    db: AsyncSession, page: WikiPage, stored: dict[str, object]
) -> dict[str, object]:
    """A resolved thread's anchor (of the version it was resolved on) moved to the head."""
    anchor = comment_anchors.to_anchor(dict(stored))
    names = await comment_anchors.mention_names(db, [page.body])
    rev_id = stored.get("rev_id")
    old = None
    if rev_id is not None and str(rev_id) != str(page.head_rev_id):
        revision = await repo.get_revision(db, uuid.UUID(str(rev_id)))
        if revision is not None and revision.page_id == page.id and revision.kind != "erased":
            old = revision.body
    if rev_id is not None and str(rev_id) == str(page.head_rev_id):
        moved = anchor
    elif old is not None:
        (moved,) = await doc_save.run_off_loop(
            partial(doc_anchors.reanchor, [anchor], old, page.body, names=names)
        )
    else:
        moved = await doc_save.run_off_loop(
            partial(doc_anchors.relocate, anchor, page.body, names=names)
        )
    return comment_anchors.to_json(moved, page.head_rev_id)


async def mark_read(
    db: AsyncSession, actor: User, page_id: uuid.UUID, read_at: datetime
) -> CommentsReadOut:
    """My read position on the page's comments: forward only, never past now."""
    page, _ = await access.require_level(db, actor, page_id, "view")
    target = min(read_at, utcnow())
    stmt = (
        insert(WikiCommentRead)
        .values(user_id=actor.id, page_id=page.id, read_at=target)
        .on_conflict_do_update(
            index_elements=[WikiCommentRead.user_id, WikiCommentRead.page_id],
            set_={"read_at": func.greatest(WikiCommentRead.read_at, target)},
        )
        .returning(WikiCommentRead.read_at)
    )
    stored = (await db.execute(stmt)).scalar_one()
    await db.commit()
    return CommentsReadOut(read_at=stored)


# --- telling people --------------------------------------------------------------------------


async def _excerpt(db: AsyncSession, body: str, named: bool) -> str:
    """The comment as one plain line (mentions as names; nobody named for a guest)."""
    names: dict[uuid.UUID, str] = {}
    if named:
        user_ids, group_ids = doc.mention_tokens(body)
        names = {
            uid: u.display_name for uid, u in (await users.get_users(db, sorted(user_ids))).items()
        }
        names.update(await groups.names_for(db, sorted(group_ids)))
    return notification_text(body, names, max_length=200)


async def _notify(
    db: AsyncSession, page: WikiPage, actor: User, comment: WikiComment, *, before: str
) -> None:
    """The people the comment mentions (newly, for an edit) and, for a new comment, those who
    wrote in its thread before and (M228, WIKI.md §34.3-8) those who follow the page: an activity
    item page_comment and wiki.commented each."""
    mentioned = await pages._mentioned_people(db, comment.body)
    if before:
        mentioned -= await pages._mentioned_people(db, before)
    participants: set[uuid.UUID] = set()
    if not before and comment.thread_id != comment.id:
        rows = await _thread_rows(db, [comment.thread_id])
        participants = {r.author_id for r in rows if r.deleted_at is None and r.id != comment.id}
    following: set[uuid.UUID] = set()
    if not before:
        following = set(await follows.followers(db, page.id, actor.id))
    wanted = (mentioned | participants | following) - {actor.id}
    if not wanted:
        return
    allowed = await events.readers(db, page.id, sorted(wanted))
    people = await users.get_users(db, allowed)
    now = utcnow()
    excerpts: dict[bool, str] = {}
    told = 0
    for user_id in sorted(people):
        person = people[user_id]
        if person.role == "bot":
            continue
        if told >= MAX_NOTIFIED:
            break
        told += 1
        named = not access.only_named(person)
        if named not in excerpts:
            excerpts[named] = await _excerpt(db, comment.body, named)
        await pages._record_notice(
            db,
            person=person,
            page=page,
            kind="comment",
            actor=actor,
            rev_id=None,
            excerpt=excerpts[named],
            at=now,
            thread_id=comment.thread_id,
            comment_id=comment.id,
        )
        await events.emit_personal(
            db,
            user_id,
            WikiCommentedData(
                page_id=page.id,
                thread_id=comment.thread_id,
                comment_id=comment.id,
                title=page.title,
                by_user_id=actor.id,
                reason=(
                    "mention"
                    if user_id in mentioned
                    else "thread"
                    if user_id in participants
                    else "follow"
                ),
            ),
        )


async def _refresh_excerpts(db: AsyncSession, comment: WikiComment) -> None:
    """The activity items that quote this comment follow it: its new text (read with the list),
    or none once deleted (their owners' devices drop the excerpt now: activity.updated, which the
    clients read as 「the excerpt is gone」, so an edit does not send it)."""
    rows = (
        await db.execute(
            select(WikiNotice.id, WikiNotice.user_id).where(WikiNotice.comment_id == comment.id)
        )
    ).all()
    if not rows:
        return
    people = await users.get_users(db, sorted({row[1] for row in rows}))
    excerpts: dict[bool, str] = {}
    per_user: dict[uuid.UUID, list[uuid.UUID]] = {}
    for item_id, user_id in rows:
        person = people.get(user_id)
        named = person is not None and not access.only_named(person)
        if comment.deleted_at is not None:
            text = ""
        else:
            if named not in excerpts:
                excerpts[named] = await _excerpt(db, comment.body, named)
            text = excerpts[named]
        await db.execute(
            update(WikiNotice)
            .where(WikiNotice.id == item_id)
            .values(excerpt=text[:200])
            .execution_options(synchronize_session=False)
        )
        per_user.setdefault(user_id, []).append(item_id)
    if comment.deleted_at is None:
        return
    for user_id, item_ids in per_user.items():
        await write_outbox(
            db,
            event_type=ACTIVITY_UPDATED,
            audience_type="user",
            audience_id=user_id,
            payload=ActivityUpdatedData(item_ids=sorted(item_ids)).model_dump(mode="json"),
        )
