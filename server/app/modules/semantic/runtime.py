"""Semantic search in this process (docs/SEMANTIC_SEARCH.md §4): the settings, the model once
loaded, the in-memory index and the indexing loop's bookkeeping, as `app.state.semantic`.

Importing this module loads no model runtime: a server with SEMANTIC_SEARCH_ENABLED=false keeps
`enabled` false and never imports onnxruntime, tokenizers or numpy (D2)."""

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING

from app.core.settings import Settings
from app.modules.semantic.catalog import MODELS, ModelSpec

if TYPE_CHECKING:
    from app.modules.semantic.embedder import Embedder
    from app.modules.semantic.index import VectorIndex


@dataclass
class Progress:
    """What the indexing loop has done, for the next round (indexer.py)."""

    # Per channel, the last updated_seq whose changes were handled. None until the first round,
    # which takes the channels' current seqs: what came before is the backlog's.
    seen: dict[uuid.UUID, int] | None = None
    # The backlog, walked newest first: the (created_at, id) of the last message looked at.
    cursor: tuple[datetime, uuid.UUID] | None = None
    backlog_done: bool = False


@dataclass
class Counts:
    """Messages with a current row (a vector, or looked at and too short) and live messages of
    people, counted by the loop now and then (indexer.COUNT_INTERVAL) for the status."""

    indexed: int = 0
    total: int = 0
    at: float | None = None  # time.monotonic() of the last count


@dataclass
class SemanticRuntime:
    enabled: bool
    model_id: str
    model_dir: str
    threads: int
    # Set by the loader once the files are checked and the model and vectors loaded.
    embedder: "Embedder | None" = None
    index: "VectorIndex | None" = None
    # Why it is not ready (a missing download, an unknown model), for the logs and the status.
    error: str | None = None
    progress: Progress = field(default_factory=Progress)
    counts: Counts = field(default_factory=Counts)

    @classmethod
    def from_settings(cls, settings: Settings) -> "SemanticRuntime":
        return cls(
            enabled=settings.semantic_search_enabled,
            model_id=settings.semantic_model,
            model_dir=settings.semantic_model_dir,
            threads=settings.semantic_threads,
        )

    @property
    def spec(self) -> ModelSpec | None:
        return MODELS.get(self.model_id)

    @property
    def ready(self) -> bool:
        return self.enabled and self.embedder is not None and self.index is not None
