from uuid import UUID

from fastapi import APIRouter, Query, Request

from app.core.db import Db
from app.core.errors import rate_limited
from app.modules.auth.deps import CurrentUser
from app.modules.search.schemas import MAX_QUERY_LENGTH
from app.modules.semantic import service
from app.modules.semantic.runtime import SemanticRuntime
from app.modules.semantic.schemas import MAX_SEMANTIC_LIMIT, SemanticSearchOut, SemanticStatusOut

router = APIRouter(prefix="/search/semantic", tags=["search"])


def _runtime(request: Request) -> SemanticRuntime:
    runtime: SemanticRuntime = request.app.state.semantic
    return runtime


@router.get("/status", response_model=SemanticStatusOut)
async def semantic_status(request: Request, user: CurrentUser) -> SemanticStatusOut:
    """M204 (docs/SEMANTIC_SEARCH.md §2): whether this server has semantic search on and ready.
    The counts only for those who manage AI. Older servers: 404."""
    return service.status(_runtime(request), user)


@router.get("", response_model=SemanticSearchOut)
async def semantic_search(
    request: Request,
    user: CurrentUser,
    db: Db,
    q: str = Query(min_length=1, max_length=MAX_QUERY_LENGTH),
    channel_id: UUID | None = None,
    limit: int = Query(default=20, ge=1, le=MAX_SEMANTIC_LIMIT),
) -> SemanticSearchOut:
    """M204 (docs/SEMANTIC_SEARCH.md §2): the messages nearest in meaning to `q` (the words of a
    message search query; its modifiers narrow as they do there), nearest first, among those the
    caller can read now. 409 semantic_search_disabled when the server has it off, 503
    semantic_search_not_ready while it is loading. Counts toward the search rate limit."""
    limiter = request.app.state.limiters["search"]
    if not limiter.try_acquire(str(user.id)):
        raise rate_limited(limiter.retry_after_seconds(str(user.id)))
    return await service.search(
        db, user, _runtime(request), q=q, channel_id=channel_id, limit=limit
    )
