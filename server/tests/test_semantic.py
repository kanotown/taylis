"""Semantic search (M204, docs/SEMANTIC_SEARCH.md §4) without a database: the in-memory vector
index and its channel mask, int8 storage, the model runs' token budget, the model download's
checks (a fake transport, nothing leaves the machine) and that a server with it off never imports
the model's runtime."""

import hashlib
import subprocess
import sys
import uuid
from pathlib import Path

import httpx
import numpy as np
import pytest

from app.modules.semantic import fetch
from app.modules.semantic.catalog import MODELS, RURI_V3_30M, ModelFile, ModelSpec
from app.modules.semantic.embedder import TOKEN_BUDGET, mean_pool, runs
from app.modules.semantic.index import InMemoryVectorIndex, quantize
from tests.semantic_helpers import FakeEmbedder

SERVER_DIR = Path(__file__).resolve().parents[1]


def _unit(*values: float) -> np.ndarray:
    v = np.asarray(values, dtype=np.float32)
    return v / np.linalg.norm(v)


def test_index_masks_by_channel_before_ranking() -> None:
    index = InMemoryVectorIndex(dim=3, capacity=1)
    mine, other = uuid.uuid4(), uuid.uuid4()
    near_other, near_mine, far_mine = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    index.upsert(
        [
            (near_other, other, quantize(_unit(1, 0, 0))),
            (near_mine, mine, quantize(_unit(1, 0.3, 0))),
            (far_mine, mine, quantize(_unit(0, 0, 1))),
        ]
    )
    assert len(index) == 3 and near_mine in index
    query = _unit(1, 0, 0)

    # The nearest vector belongs to a channel the caller may not read: never compared.
    found = index.search(query, [mine], 10)
    assert [m for m, _ in found] == [near_mine, far_mine]
    assert found[0][1] == pytest.approx(float(_unit(1, 0.3, 0) @ query), abs=0.02)
    assert found[1][1] == pytest.approx(0.0, abs=0.02)
    assert [m for m, _ in index.search(query, [mine, other], 1)] == [near_other]
    assert index.search(query, [uuid.uuid4()], 10) == []
    assert index.search(query, [], 10) == []
    assert index.search(query, [mine], 0) == []

    # Replaced in place (a new vector or channel), removed (the last row fills the hole).
    index.upsert([(far_mine, mine, quantize(_unit(1, 0, 0.1)))])
    assert len(index) == 3
    assert [m for m, _ in index.search(query, [mine], 1)] == [far_mine]
    index.remove([near_other, uuid.uuid4()])
    assert len(index) == 2 and near_other not in index
    assert {m for m, _ in index.search(query, [mine, other], 10)} == {near_mine, far_mine}
    index.upsert([(near_mine, other, quantize(_unit(1, 0.3, 0)))])
    assert [m for m, _ in index.search(query, [mine], 10)] == [far_mine]
    with pytest.raises(ValueError):
        index.upsert([(uuid.uuid4(), mine, np.zeros(4, dtype=np.int8))])


def test_index_grows_and_ranks_many_rows() -> None:
    rng = np.random.default_rng(7)
    vectors = rng.standard_normal((3000, 16)).astype(np.float32)
    vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
    ids = [uuid.uuid4() for _ in range(3000)]
    channels = [uuid.uuid4() for _ in range(3)]
    index = InMemoryVectorIndex(dim=16, capacity=2)
    index.upsert((ids[i], channels[i % 3], quantize(vectors[i])) for i in range(3000))
    assert len(index) == 3000
    query = vectors[42]
    found = index.search(query, [channels[0]], 5)
    # Row 42 is in channel 0 (42 % 3 == 0) and is its own nearest.
    assert found[0][0] == ids[42] and found[0][1] == pytest.approx(1.0, abs=0.02)
    exact = vectors[0::3] @ query
    expected = [ids[0::3][i] for i in np.argsort(-exact)[:5]]
    assert [m for m, _ in found] == expected
    assert [s for _, s in found] == sorted((s for _, s in found), reverse=True)


def test_quantized_vectors_keep_the_cosine() -> None:
    rng = np.random.default_rng(1)
    a, b = rng.standard_normal((2, 256)).astype(np.float32)
    a, b = a / np.linalg.norm(a), b / np.linalg.norm(b)
    qa = quantize(a)
    assert qa.dtype == np.int8 and qa.shape == (256,) and int(np.abs(qa).max()) <= 127
    assert float(qa.astype(np.float32) @ b) / 127 == pytest.approx(float(a @ b), abs=0.01)
    assert quantize(np.stack([a, b])).shape == (2, 256)


def test_model_runs_stay_within_the_token_budget() -> None:
    lengths = [10, 512, 30, 512, 20, 600, 128]
    groups = runs(lengths, budget=1024)
    assert sorted(i for g in groups for i in g) == list(range(len(lengths)))
    for group in groups:
        longest = max(lengths[i] for i in group)
        assert len(group) == 1 or len(group) * longest <= 1024
    # 32 short messages make one run; the default budget is 8 texts of 512 tokens.
    assert runs([20] * 32) == [list(range(32))]
    assert TOKEN_BUDGET // 512 == 8
    assert runs([]) == []


def test_mean_pooling_ignores_padding_and_scales_to_one() -> None:
    hidden = np.array([[[1, 0], [3, 0], [100, 100]]], dtype=np.float32)
    mask = np.array([[1, 1, 0]], dtype=np.int64)
    pooled = mean_pool(hidden, mask)
    assert pooled.shape == (1, 2)
    assert pooled[0] == pytest.approx([1.0, 0.0])


def test_catalogue_pins_each_model() -> None:
    assert RURI_V3_30M.id == "cl-nagoya/ruri-v3-30m" and RURI_V3_30M.dim == 256
    assert RURI_V3_30M.query_prefix == "検索クエリ: " and RURI_V3_30M.passage_prefix == "検索文書: "
    for spec in MODELS.values():
        for file in spec.files:
            # A commit, never a branch: the bytes behind the URL cannot change.
            assert file.url.startswith("https://huggingface.co/")
            assert "/resolve/main/" not in file.url
            assert len(file.sha256) == 64 and file.size > 0
    assert MODELS["intfloat/multilingual-e5-small"].query_prefix == "query: "


def _spec(model: bytes, tokenizer: bytes) -> ModelSpec:
    def pinned(name: str, body: bytes) -> ModelFile:
        return ModelFile(
            name=name,
            url=f"https://huggingface.co/test/model/resolve/{'0' * 40}/{name}",
            sha256=hashlib.sha256(body).hexdigest(),
            size=len(body),
        )

    return ModelSpec(
        id="test/model",
        onnx=pinned("model.onnx", model),
        tokenizer=pinned("tokenizer.json", tokenizer),
        dim=4,
        query_prefix="q: ",
        passage_prefix="p: ",
        pad_token="<pad>",
        max_tokens=16,
        token_type_ids=False,
    )


def test_fetch_downloads_once_and_checks_the_sha(tmp_path: Path) -> None:
    model, tokenizer = b"onnx bytes " * 1000, b'{"tokenizer": true}'
    served = {"model.onnx": model, "tokenizer.json": tokenizer}
    requests: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.path)
        return httpx.Response(200, content=served[request.url.path.rsplit("/", 1)[1]])

    spec = _spec(model, tokenizer)
    client = httpx.Client(transport=httpx.MockTransport(handler))
    assert fetch.missing(spec, tmp_path) == list(spec.files)
    assert fetch.ensure_model(spec, tmp_path, client=client) == ["model.onnx", "tokenizer.json"]
    folder = tmp_path / "test--model"
    assert (folder / "model.onnx").read_bytes() == model
    assert sorted(p.name for p in folder.iterdir()) == ["model.onnx", "tokenizer.json"]
    assert fetch.missing(spec, tmp_path) == []

    # Once there, nothing is downloaded again.
    requests.clear()
    assert fetch.ensure_model(spec, tmp_path, client=client) == []
    assert requests == []

    # A damaged file (same size, other bytes) is downloaded again.
    (folder / "tokenizer.json").write_bytes(b"x" * len(tokenizer))
    assert fetch.ensure_model(spec, tmp_path, client=client) == ["tokenizer.json"]
    assert (folder / "tokenizer.json").read_bytes() == tokenizer


@pytest.mark.parametrize(
    ("serve", "status", "message"),
    [
        (b"tampered bytes!", 200, "SHA-256"),  # the pinned size, other bytes
        (b"short", 200, "expected"),
        (b"far too long for the pinned file", 200, "larger"),
        (b"", 404, "HTTP 404"),
    ],
)
def test_fetch_refuses_what_is_not_the_pinned_file(
    tmp_path: Path, serve: bytes, status: int, message: str
) -> None:
    spec = _spec(b"original bytes!", b"{}")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("tokenizer.json"):
            return httpx.Response(200, content=b"{}")
        return httpx.Response(status, content=serve)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(fetch.FetchError, match=message):
        fetch.ensure_model(spec, tmp_path, client=client)
    # Nothing half-written is left where the model is looked for.
    assert not (tmp_path / "test--model" / "model.onnx").exists()
    assert not (tmp_path / "test--model" / "model.onnx.part").exists()


def test_fetch_reports_network_errors(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route to host", request=request)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(fetch.FetchError, match="ConnectError"):
        fetch.ensure_model(_spec(b"m", b"t"), tmp_path, client=client)


def test_fake_embedder_is_deterministic_and_unit_length() -> None:
    fake = FakeEmbedder()
    a = fake.embed_passages(["GPU の予約", "GPU の予約"])
    assert a.shape == (2, fake.dim) and np.allclose(a[0], a[1])
    assert float(np.linalg.norm(a[0])) == pytest.approx(1.0)
    assert float(fake.embed_query("GPU") @ a[0]) > float(fake.embed_query("天気") @ a[0])


def test_a_server_with_semantic_search_off_never_imports_the_model_runtime() -> None:
    """D2: building the app (and its routes) loads neither onnxruntime, tokenizers nor numpy."""
    script = (
        "import sys\n"
        "from app.core.settings import build_settings\n"
        "from app.main import create_app\n"
        "app = create_app(build_settings(environment='test', secret_key='x' * 40))\n"
        "app.openapi()\n"
        "assert app.state.semantic.enabled is False\n"
        "print(sorted(m for m in ('onnxruntime', 'tokenizers', 'numpy') if m in sys.modules))\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=SERVER_DIR,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().splitlines()[-1] == "[]"
