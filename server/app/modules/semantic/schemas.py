from pydantic import BaseModel, Field

from app.modules.channels.schemas import ChannelOut
from app.modules.search.schemas import SearchHit

MAX_SEMANTIC_LIMIT = 50


class SemanticStatusOut(BaseModel):
    """docs/SEMANTIC_SEARCH.md §2. Clients show semantic results only when enabled and ready."""

    enabled: bool
    # The model is loaded and the stored vectors are in memory: searches are answered (the
    # backlog may still be going on: `indexed` < `total`).
    ready: bool
    # SEMANTIC_MODEL while enabled, else null.
    model: str | None = None
    # For those who manage AI (管理 → AI), else null: messages of people looked at by the current
    # model (a vector, or too short to have one) and live messages of people, counted about once
    # a minute.
    indexed: int | None = None
    total: int | None = None


class SemanticHit(SearchHit):
    """A message search hit (`message` as the message search returns it); `score` is the cosine
    similarity to the query, -1 to 1. It orders the hits and is no verdict of relevance: with the
    default model unrelated chat still scores about 0.75-0.83 (docs/SEMANTIC_SEARCH.md §4.1)."""


class SemanticSearchOut(BaseModel):
    # Nearest first; only messages the caller can read now, within the query's modifiers.
    items: list[SemanticHit]
    # The channels of hits the caller is not a member of (public ones, archived too), as in
    # SearchOut.channels, so clients can name them.
    channels: list[ChannelOut] = Field(default_factory=list)
