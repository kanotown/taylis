"""Nearest messages by vector (docs/SEMANTIC_SEARCH.md §1 D6, §4.4). `VectorIndex` is the boundary
a pgvector implementation could replace once there are millions of vectors; the current one keeps
every vector in memory as int8 and compares the query with all of those the caller may read.

Vectors are stored as int8: a unit vector times 127, rounded (`quantize`). A query stays float;
its score against a stored vector is their dot product / 127, close to the cosine."""

import threading
import uuid
from collections.abc import Collection, Iterable
from typing import Protocol

import numpy as np
import numpy.typing as npt

Int8Vector = npt.NDArray[np.int8]
SCALE = 127
# Rows compared per step: their float copy stays small (16k x 256 x 4 bytes = 16 MB).
CHUNK_ROWS = 16_384


def quantize(vectors: npt.NDArray[np.float32]) -> npt.NDArray[np.int8]:
    """Unit vectors (one per row, or one) → int8 for storage."""
    scaled = np.rint(np.asarray(vectors, dtype=np.float32) * SCALE)
    result: npt.NDArray[np.int8] = np.clip(scaled, -SCALE, SCALE).astype(np.int8)
    return result


class VectorIndex(Protocol):
    @property
    def dim(self) -> int: ...

    def __len__(self) -> int: ...

    def __contains__(self, message_id: object) -> bool: ...

    def upsert(self, items: Iterable[tuple[uuid.UUID, uuid.UUID, Int8Vector]]) -> None:
        """(message id, channel id, int8 vector): added, or replaced when already there."""
        ...

    def remove(self, message_ids: Iterable[uuid.UUID]) -> None:
        """Those not there are ignored."""
        ...

    def search(
        self,
        query: npt.NDArray[np.float32],
        allowed_channel_ids: Collection[uuid.UUID],
        limit: int,
    ) -> list[tuple[uuid.UUID, float]]:
        """The `limit` nearest messages of the allowed channels (only those are ever compared),
        nearest first: (message id, score between -1 and 1)."""
        ...


class InMemoryVectorIndex:
    """Every vector in one numpy int8 matrix (100k messages x 256 dimensions = 26 MB), with the
    channel of each row as a small integer for the mask. A removed row is filled with the last
    one. Safe across threads: one lock for changes and searches."""

    def __init__(self, dim: int, capacity: int = 1024) -> None:
        self._dim = dim
        self._vectors: npt.NDArray[np.int8] = np.zeros((max(capacity, 1), dim), dtype=np.int8)
        self._channels: npt.NDArray[np.int32] = np.zeros(max(capacity, 1), dtype=np.int32)
        self._ids: list[uuid.UUID] = []
        self._rows: dict[uuid.UUID, int] = {}
        self._codes: dict[uuid.UUID, int] = {}
        self._lock = threading.Lock()

    @property
    def dim(self) -> int:
        return self._dim

    def __len__(self) -> int:
        return len(self._ids)

    def __contains__(self, message_id: object) -> bool:
        return message_id in self._rows

    def _grow(self, needed: int) -> None:
        capacity = len(self._channels)
        if needed <= capacity:
            return
        while capacity < needed:
            capacity *= 2
        vectors = np.zeros((capacity, self._dim), dtype=np.int8)
        vectors[: len(self._ids)] = self._vectors[: len(self._ids)]
        channels = np.zeros(capacity, dtype=np.int32)
        channels[: len(self._ids)] = self._channels[: len(self._ids)]
        self._vectors, self._channels = vectors, channels

    def upsert(self, items: Iterable[tuple[uuid.UUID, uuid.UUID, Int8Vector]]) -> None:
        with self._lock:
            for message_id, channel_id, vector in items:
                if vector.shape != (self._dim,):
                    raise ValueError(f"vector of shape {vector.shape}, expected ({self._dim},)")
                code = self._codes.setdefault(channel_id, len(self._codes))
                row = self._rows.get(message_id)
                if row is None:
                    row = len(self._ids)
                    self._grow(row + 1)
                    self._ids.append(message_id)
                    self._rows[message_id] = row
                self._vectors[row] = vector
                self._channels[row] = code

    def remove(self, message_ids: Iterable[uuid.UUID]) -> None:
        with self._lock:
            for message_id in message_ids:
                row = self._rows.pop(message_id, None)
                if row is None:
                    continue
                last = len(self._ids) - 1
                if row != last:
                    moved = self._ids[last]
                    self._vectors[row] = self._vectors[last]
                    self._channels[row] = self._channels[last]
                    self._ids[row] = moved
                    self._rows[moved] = row
                self._ids.pop()

    def search(
        self,
        query: npt.NDArray[np.float32],
        allowed_channel_ids: Collection[uuid.UUID],
        limit: int,
    ) -> list[tuple[uuid.UUID, float]]:
        q = np.asarray(query, dtype=np.float32).reshape(-1)
        if q.shape != (self._dim,):
            raise ValueError(f"query of shape {q.shape}, expected ({self._dim},)")
        if limit <= 0:
            return []
        with self._lock:
            codes = [self._codes[c] for c in allowed_channel_ids if c in self._codes]
            if not codes or not self._ids:
                return []
            count = len(self._ids)
            # The mask comes first: rows of other channels are never compared.
            rows = np.flatnonzero(np.isin(self._channels[:count], np.asarray(codes, np.int32)))
            if rows.size == 0:
                return []
            scores = np.empty(rows.size, dtype=np.float32)
            for start in range(0, rows.size, CHUNK_ROWS):
                part = rows[start : start + CHUNK_ROWS]
                scores[start : start + part.size] = self._vectors[part].astype(np.float32) @ q
            take = min(limit, rows.size)
            best = np.argpartition(-scores, take - 1)[:take]
            best = best[np.argsort(-scores[best], kind="stable")]
            # int8 rounding can take a score a hair past ±1.
            return [
                (self._ids[int(rows[i])], max(-1.0, min(1.0, float(scores[i]) / SCALE)))
                for i in best
            ]
