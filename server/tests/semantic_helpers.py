"""A model-free embedder for the semantic search tests (docs/SEMANTIC_SEARCH.md §4.9): the suite
never downloads or loads a model."""

import zlib
from collections.abc import Sequence

import numpy as np
import numpy.typing as npt
from fastapi import FastAPI

from app.modules.semantic.index import InMemoryVectorIndex
from app.modules.semantic.runtime import SemanticRuntime


class FakeEmbedder:
    """Deterministic: the text's characters (spaces aside) counted into `dim` buckets by their
    CRC-32, scaled to length 1. Texts sharing characters are near. Remembers what it embedded."""

    model = "fake-embedder"
    dim = 64

    def __init__(self) -> None:
        self.passages: list[list[str]] = []
        self.queries: list[str] = []

    def vector(self, text: str) -> npt.NDArray[np.float32]:
        out = np.zeros(self.dim, dtype=np.float32)
        for ch in text:
            if not ch.isspace():
                out[zlib.crc32(ch.encode()) % self.dim] += 1.0
        norm = float(np.linalg.norm(out))
        result: npt.NDArray[np.float32] = out / norm if norm else out
        return result

    def embed_passages(self, texts: Sequence[str]) -> npt.NDArray[np.float32]:
        self.passages.append(list(texts))
        return np.stack([self.vector(t) for t in texts]).astype(np.float32)

    def embed_query(self, text: str) -> npt.NDArray[np.float32]:
        self.queries.append(text)
        return self.vector(text)


def ready_runtime(app: FastAPI, embedder: FakeEmbedder | None = None) -> SemanticRuntime:
    """Semantic search on and ready with the fake embedder and an empty in-memory index, as
    `app.state.semantic` (the loop is not running: tests call indexer.step themselves)."""
    fake = embedder or FakeEmbedder()
    runtime = SemanticRuntime(
        enabled=True,
        model_id=fake.model,
        model_dir="",
        threads=1,
        embedder=fake,
        index=InMemoryVectorIndex(fake.dim),
    )
    app.state.semantic = runtime
    return runtime
