"""GET /search/semantic and its status (docs/SEMANTIC_SEARCH.md §2, §4.7): the messages nearest
in meaning to a query, among those the caller can read now. The scope is the message search's own
(`search.service.resolve`: their conversations and, but for guests, the public channels they have
not joined, archived too; the query's modifiers); the vector index compares the query only with
the messages of those channels, and each candidate is checked again in the database."""

import asyncio
import uuid
from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, conflict
from app.core.roles import has_capability
from app.modules.messages import service as messages
from app.modules.search import repository as search_repo
from app.modules.search import service as message_search
from app.modules.search.schemas import SearchQuery
from app.modules.semantic.runtime import SemanticRuntime
from app.modules.semantic.schemas import SemanticHit, SemanticSearchOut, SemanticStatusOut
from app.modules.users.models import User

if TYPE_CHECKING:
    from app.modules.semantic.embedder import Embedder
    from app.modules.semantic.index import VectorIndex

# Candidates asked of the index per hit wanted: some fall out in the database check (deleted
# since, or outside the modifiers' sender, dates and flags, which the index does not know).
OVERFETCH = 3
OVERFETCH_EXTRA = 20
# With such modifiers most nearest messages may be outside them: ask for many more.
FILTERED_CANDIDATES = 1000


def status(runtime: SemanticRuntime, user: User) -> SemanticStatusOut:
    if not runtime.enabled:
        return SemanticStatusOut(enabled=False, ready=False)
    admin = has_capability(user, "ai.manage")
    return SemanticStatusOut(
        enabled=True,
        ready=runtime.ready,
        model=runtime.model_id,
        indexed=runtime.counts.indexed if admin else None,
        total=runtime.counts.total if admin else None,
    )


def require_ready(runtime: SemanticRuntime) -> "tuple[Embedder, VectorIndex]":
    """409 semantic_search_disabled on a server with it off; 503 semantic_search_not_ready
    while the model or the vectors are loading (or the model could not be downloaded)."""
    if not runtime.enabled:
        raise conflict("semantic_search_disabled", "Semantic search is off on this server")
    if runtime.embedder is None or runtime.index is None:
        raise AppError(
            503, "semantic_search_not_ready", "Semantic search is getting ready, try again later"
        )
    return runtime.embedder, runtime.index


async def search(
    db: AsyncSession,
    actor: User,
    runtime: SemanticRuntime,
    *,
    q: str,
    channel_id: uuid.UUID | None,
    limit: int,
) -> SemanticSearchOut:
    embedder, index = require_ready(runtime)
    if not q.strip():
        raise AppError(422, "validation_error", "Enter words to search")
    resolved = await message_search.resolve(db, actor, SearchQuery(q=q, channel_id=channel_id))
    words = resolved.text.strip()
    scope = resolved.scope
    if resolved.filters.unresolved or not words or not scope.channel_ids:
        # A modifier that names nothing the caller can see finds nothing (as in the message
        # search); modifiers alone have no meaning to compare.
        return SemanticSearchOut(items=[])

    query = await asyncio.to_thread(embedder.embed_query, words)
    # The index knows only the channels; the sender, dates and flags are checked below.
    narrowed = any((scope.from_user_id, scope.after, scope.before, scope.has, scope.is_thread))
    want = FILTERED_CANDIDATES if narrowed else limit * OVERFETCH + OVERFETCH_EXTRA
    found = await asyncio.to_thread(index.search, query, scope.channel_ids, want)
    scores = dict(found)
    readable = await search_repo.in_scope(db, list(scores), scope)
    readable.sort(key=lambda m: (-scores[m.id], m.id))
    readable = readable[:limit]
    outs = await messages.messages_out(db, readable, actor.id)
    hit_channels = {m.channel_id for m in readable}
    return SemanticSearchOut(
        items=[
            SemanticHit(message=out, score=round(scores[m.id], 4))
            for out, m in zip(outs, readable, strict=True)
        ],
        channels=[c for c in resolved.others if c.id in hit_channels],
    )
