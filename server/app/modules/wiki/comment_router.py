"""Page comments (M226, docs/WIKI.md §34.11). A page someone cannot read is 404 page_not_found on
the page's paths, a comment of one 404 wiki_comment_not_found, whether or not it exists."""

from uuid import UUID

from fastapi import APIRouter, Query, Request, Response

from app.core.db import Db
from app.core.errors import rate_limited
from app.modules.auth.deps import CurrentUser
from app.modules.users.models import User
from app.modules.wiki import comments
from app.modules.wiki.comment_schemas import (
    CommentCreate,
    CommentsOut,
    CommentsReadIn,
    CommentsReadOut,
    CommentThreadOut,
    CommentUpdate,
)

router = APIRouter(tags=["wiki"])


def _limit_writes(request: Request, user: User) -> None:
    """The saves' budget (120 per user per minute, CANVAS.md §4.3)."""
    limiter = request.app.state.limiters["canvas_save"]
    key = str(user.id)
    if not limiter.try_acquire(key):
        raise rate_limited(limiter.retry_after_seconds(key))


@router.get("/wiki/pages/{page_id}/comments", response_model=CommentsOut)
async def list_page_comments(
    page_id: UUID,
    user: CurrentUser,
    db: Db,
    resolved: bool | None = Query(
        default=None, description="true: resolved threads only; false: open only; omitted: both"
    ),
) -> CommentsOut:
    """The page's comment threads (view): the open ones, then the latest 100 resolved, with my
    read position and unread counts."""
    return await comments.list_comments(db, user, page_id, resolved=resolved)


@router.post(
    "/wiki/pages/{page_id}/comments",
    response_model=CommentThreadOut,
    status_code=201,
    responses={200: {"model": CommentThreadOut, "description": "A retry: the comment made before"}},
)
async def create_page_comment(
    page_id: UUID,
    body: CommentCreate,
    user: CurrentUser,
    db: Db,
    request: Request,
    response: Response,
) -> CommentThreadOut:
    """A new thread (on a range: `anchor`; on the whole page: none) or a reply (`thread_id`), by
    anyone who can read the page. Answers the thread. 409 wiki_comment_resolved for a reply to a
    resolved thread, wiki_comment_limit past 200 open threads (500 comments in one)."""
    _limit_writes(request, user)
    written = await comments.create(db, user, page_id, body)
    response.status_code = 201 if written.created else 200
    return written.thread


@router.patch("/wiki/comments/{comment_id}", response_model=CommentThreadOut)
async def edit_page_comment(
    comment_id: UUID, body: CommentUpdate, user: CurrentUser, db: Db, request: Request
) -> CommentThreadOut:
    """Its author changes its text (403 wiki_comment_edit_restricted for anyone else)."""
    _limit_writes(request, user)
    return await comments.edit(db, user, comment_id, body)


@router.delete("/wiki/comments/{comment_id}", status_code=204)
async def delete_page_comment(comment_id: UUID, user: CurrentUser, db: Db) -> Response:
    """Its author, or someone with full access to the page (audited). A thread whose comments are
    all deleted is gone. Deleting a deleted comment is 204 again."""
    await comments.delete(db, user, comment_id)
    return Response(status_code=204)


@router.post("/wiki/comments/{thread_id}/resolve", response_model=CommentThreadOut)
async def resolve_comment_thread(thread_id: UUID, user: CurrentUser, db: Db) -> CommentThreadOut:
    """Someone who can edit the page, or who started the thread (403
    wiki_comment_resolve_restricted). Resolving a resolved thread changes nothing."""
    return await comments.resolve(db, user, thread_id)


@router.post("/wiki/comments/{thread_id}/reopen", response_model=CommentThreadOut)
async def reopen_comment_thread(thread_id: UUID, user: CurrentUser, db: Db) -> CommentThreadOut:
    """As resolve; its anchor is moved to the head again (orphaned when its words are gone)."""
    return await comments.reopen(db, user, thread_id)


@router.put("/wiki/pages/{page_id}/comments/read", response_model=CommentsReadOut)
async def read_page_comments(
    page_id: UUID, body: CommentsReadIn, user: CurrentUser, db: Db
) -> CommentsReadOut:
    """I read the page's comments up to `read_at` (forward only, never past now): the unread dot
    of every device."""
    return await comments.mark_read(db, user, page_id, body.read_at)
