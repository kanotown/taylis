"""Text → unit vector (docs/SEMANTIC_SEARCH.md §1 D1, §4.3). `Embedder` is the boundary: the
server's is `OnnxEmbedder` (onnxruntime + tokenizers on the CPU, no PyTorch); the tests use a
deterministic fake (tests/semantic_helpers.py) and never touch a model file.

The methods block (the model runs on the calling thread): the app calls them through
asyncio.to_thread so that the event loop never waits for the model."""

import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Protocol

import numpy as np
import numpy.typing as npt

from app.modules.semantic.catalog import ModelSpec

Vectors = npt.NDArray[np.float32]

# Padded tokens per run of the model: 8 messages of 512 tokens, or 32 of 128. The attention's
# memory grows with the batch times the square of its longest text; 32 texts of 512 tokens took the
# process from 0.8 GB to 1.8 GB (2026-12-03, docs/SEMANTIC_SEARCH.md §1 D3).
TOKEN_BUDGET = 4096


class Embedder(Protocol):
    @property
    def model(self) -> str:
        """The model's id (SEMANTIC_MODEL), as message_embeddings.model records it."""
        ...

    @property
    def dim(self) -> int: ...

    def embed_passages(self, texts: Sequence[str]) -> Vectors:
        """Stored texts (messages) → unit vectors, one row each."""
        ...

    def embed_query(self, text: str) -> Vectors:
        """A search query → one unit vector."""
        ...


def runs(lengths: Sequence[int], budget: int = TOKEN_BUDGET) -> list[list[int]]:
    """The texts' positions grouped into runs of the model, shortest first, each within `budget`
    padded tokens (a text longer than the budget runs alone)."""
    order = sorted(range(len(lengths)), key=lambda i: lengths[i])
    groups: list[list[int]] = []
    current: list[int] = []
    for i in order:
        # Sorted, so this text is the longest of the run so far.
        if current and (len(current) + 1) * lengths[i] > budget:
            groups.append(current)
            current = []
        current.append(i)
    if current:
        groups.append(current)
    return groups


def mean_pool(hidden: npt.NDArray[np.float32], mask: npt.NDArray[np.int64]) -> Vectors:
    """The mean of the token vectors under the mask, scaled to length 1 (both models' pooling)."""
    weights = mask[..., None].astype(np.float32)
    summed = (hidden * weights).sum(axis=1)
    pooled = summed / np.clip(weights.sum(axis=1), 1e-9, None)
    norms = np.linalg.norm(pooled, axis=1, keepdims=True)
    result: Vectors = (pooled / np.clip(norms, 1e-12, None)).astype(np.float32)
    return result


class OnnxEmbedder:
    """One ONNX session and its tokenizer. Runs of the model are serialized (one at a time), so
    the process never uses more than `threads` CPU threads for embeddings, however many searches
    and indexing rounds ask at once."""

    def __init__(self, spec: ModelSpec, directory: Path, *, threads: int) -> None:
        # Imported here: a server with semantic search off never loads them (D2).
        import onnxruntime as ort
        from tokenizers import Tokenizer

        self._spec = spec
        tokenizer = Tokenizer.from_file(str(directory / spec.tokenizer.name))
        tokenizer.no_padding()
        tokenizer.enable_truncation(max_length=spec.max_tokens)
        pad = tokenizer.token_to_id(spec.pad_token)
        if pad is None:
            raise ValueError(f"{spec.id}: the tokenizer has no {spec.pad_token}")
        self._tokenizer = tokenizer
        self._pad = pad

        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        # Idle threads sleep instead of spinning: the server has other work (and neighbours).
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        options.log_severity_level = 3
        self._session: Any = ort.InferenceSession(
            str(directory / spec.onnx.name), options, providers=["CPUExecutionProvider"]
        )
        self._output = self._session.get_outputs()[0].name
        self._lock = threading.Lock()

    @property
    def model(self) -> str:
        return self._spec.id

    @property
    def dim(self) -> int:
        return self._spec.dim

    def embed_passages(self, texts: Sequence[str]) -> Vectors:
        return self._embed([self._spec.passage_prefix + t for t in texts])

    def embed_query(self, text: str) -> Vectors:
        vector: Vectors = self._embed([self._spec.query_prefix + text])[0]
        return vector

    def _embed(self, texts: Sequence[str]) -> Vectors:
        out = np.zeros((len(texts), self._spec.dim), dtype=np.float32)
        if not texts:
            return out
        # One text at a time: encode_batch would tokenize on every core of the machine.
        ids = [self._tokenizer.encode(t).ids for t in texts]
        for group in runs([len(i) for i in ids]):
            out[group] = self._run([ids[i] for i in group])
        return out

    def _run(self, batch: list[list[int]]) -> Vectors:
        width = max(len(row) for row in batch)
        input_ids = np.full((len(batch), width), self._pad, dtype=np.int64)
        mask = np.zeros((len(batch), width), dtype=np.int64)
        for i, row in enumerate(batch):
            input_ids[i, : len(row)] = row
            mask[i, : len(row)] = 1
        feed = {"input_ids": input_ids, "attention_mask": mask}
        if self._spec.token_type_ids:
            feed["token_type_ids"] = np.zeros_like(input_ids)
        with self._lock:
            (hidden,) = self._session.run([self._output], feed)
        return mean_pool(np.asarray(hidden, dtype=np.float32), mask)
