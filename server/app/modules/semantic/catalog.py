"""The embedding models this server knows (docs/SEMANTIC_SEARCH.md §1 D3, §4.1): each one's files
at a pinned Hugging Face revision with their SHA-256 and size, and how the model wants its input.
SEMANTIC_MODEL names one of them; its id is also what message_embeddings.model records."""

from dataclasses import dataclass


@dataclass(frozen=True)
class ModelFile:
    # The file's name in the model's folder (SEMANTIC_MODEL_DIR/<slug>/<name>).
    name: str
    # A fixed revision (a commit), so the bytes never change under the same URL.
    url: str
    sha256: str
    size: int


@dataclass(frozen=True)
class ModelSpec:
    id: str
    onnx: ModelFile
    tokenizer: ModelFile
    dim: int
    # The model's documented prefixes for a search query and for a stored text.
    query_prefix: str
    passage_prefix: str
    pad_token: str
    # Longer texts are cut to this many tokens (the start of a long message decides its vector).
    max_tokens: int
    # BERT-style graphs take token_type_ids (all zeros) as a third input.
    token_type_ids: bool

    @property
    def slug(self) -> str:
        return self.id.replace("/", "--")

    @property
    def files(self) -> tuple[ModelFile, ...]:
        return (self.onnx, self.tokenizer)


_HF = "https://huggingface.co"

# The chosen model (D3, evaluated 2026-12-03): Japanese-first, 256 dimensions, Apache-2.0. The
# official repository has no ONNX file; onnx-community's fp32 export gives the same vectors as the
# official PyTorch model through sentence-transformers (cosine 1.0000 on the evaluation's 82
# texts), so its model.onnx is pinned with the official tokenizer.
RURI_V3_30M = ModelSpec(
    id="cl-nagoya/ruri-v3-30m",
    onnx=ModelFile(
        name="model.onnx",
        url=f"{_HF}/onnx-community/ruri-v3-30m-ONNX/resolve/"
        "1b41a27f31213fc55a9c4653c067770e39406408/onnx/model.onnx",
        sha256="5ffd75c4d39c2d783efc46f45c1b5c9b0e19699e2b2b60396ae45dbd7d8ef869",
        size=147_020_821,
    ),
    tokenizer=ModelFile(
        name="tokenizer.json",
        url=f"{_HF}/cl-nagoya/ruri-v3-30m/resolve/"
        "24899e5de370b56d179604a007c0d727bf144504/tokenizer.json",
        sha256="0a94ac9a0a02c067bdef25b72ae9f4ee33f48f552e55988d444f6d25eeb1d062",
        size=6_724_873,
    ),
    dim=256,
    query_prefix="検索クエリ: ",
    passage_prefix="検索文書: ",
    pad_token="<pad>",
    max_tokens=512,
    token_type_ids=False,
)

# The other candidate (multilingual, 384 dimensions, MIT), from the official repository's own
# ONNX export. Kept so that SEMANTIC_MODEL can name it.
MULTILINGUAL_E5_SMALL = ModelSpec(
    id="intfloat/multilingual-e5-small",
    onnx=ModelFile(
        name="model.onnx",
        url=f"{_HF}/intfloat/multilingual-e5-small/resolve/"
        "614241f622f53c4eeff9890bdc4f31cfecc418b3/onnx/model.onnx",
        sha256="ca456c06b3a9505ddfd9131408916dd79290368331e7d76bb621f1cba6bc8665",
        size=470_268_510,
    ),
    tokenizer=ModelFile(
        name="tokenizer.json",
        url=f"{_HF}/intfloat/multilingual-e5-small/resolve/"
        "614241f622f53c4eeff9890bdc4f31cfecc418b3/onnx/tokenizer.json",
        sha256="0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39",
        size=17_082_730,
    ),
    dim=384,
    query_prefix="query: ",
    passage_prefix="passage: ",
    pad_token="<pad>",
    max_tokens=512,
    token_type_ids=True,
)

MODELS: dict[str, ModelSpec] = {m.id: m for m in (RURI_V3_30M, MULTILINGUAL_E5_SMALL)}
