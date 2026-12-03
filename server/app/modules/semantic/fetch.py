"""The model's files (docs/SEMANTIC_SEARCH.md §1 D4, §4.2): downloaded once from Hugging Face at
the pinned revision, checked against their SHA-256 and size, kept in SEMANTIC_MODEL_DIR. A server
without the internet uses the same files put there by hand (the check is the same).

Blocking I/O: the app calls these through asyncio.to_thread, the CLI directly."""

import hashlib
import logging
import os
from pathlib import Path

import httpx

from app.modules.semantic.catalog import ModelFile, ModelSpec

log = logging.getLogger("app.semantic")

CHUNK = 1024 * 1024
USER_AGENT = "Taylis-Models/1.0"
TIMEOUT = httpx.Timeout(30.0, read=120.0)


class FetchError(Exception):
    """A file could not be downloaded, or what came was not the pinned file."""


def model_dir(base: str | Path, spec: ModelSpec) -> Path:
    return Path(base) / spec.slug


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def is_intact(path: Path, file: ModelFile) -> bool:
    """The file is there, of the pinned size and SHA-256."""
    try:
        if path.stat().st_size != file.size:
            return False
    except FileNotFoundError:
        return False
    return sha256_of(path) == file.sha256


def missing(spec: ModelSpec, base: str | Path) -> list[ModelFile]:
    """The model's files that are absent or not the pinned ones."""
    directory = model_dir(base, spec)
    return [f for f in spec.files if not is_intact(directory / f.name, f)]


def _download(client: httpx.Client, file: ModelFile, target: Path) -> None:
    """Streams the file to <name>.part, checking the size as it comes and the SHA-256 at the end,
    then renames it into place (a crash leaves only the .part, replaced next time)."""
    part = target.with_name(target.name + ".part")
    digest = hashlib.sha256()
    received = 0
    try:
        with client.stream("GET", file.url) as response:
            if response.status_code != 200:
                raise FetchError(f"{file.name}: HTTP {response.status_code} from {file.url}")
            with part.open("wb") as out:
                for chunk in response.iter_bytes(CHUNK):
                    received += len(chunk)
                    if received > file.size:
                        raise FetchError(f"{file.name}: larger than the pinned {file.size} bytes")
                    digest.update(chunk)
                    out.write(chunk)
        if received != file.size:
            raise FetchError(f"{file.name}: {received} bytes, expected {file.size}")
        if digest.hexdigest() != file.sha256:
            raise FetchError(f"{file.name}: SHA-256 {digest.hexdigest()} is not the pinned one")
        os.replace(part, target)
    except httpx.HTTPError as exc:
        raise FetchError(f"{file.name}: {type(exc).__name__}: {exc}") from exc
    finally:
        part.unlink(missing_ok=True)


def ensure_model(
    spec: ModelSpec, base: str | Path, *, client: httpx.Client | None = None
) -> list[str]:
    """Makes sure the model's files are in place and intact, downloading those that are not.
    Returns the names downloaded (empty when everything was already there)."""
    todo = missing(spec, base)
    if not todo:
        return []
    directory = model_dir(base, spec)
    directory.mkdir(parents=True, exist_ok=True)
    own = client is None
    http = client or httpx.Client(
        timeout=TIMEOUT, follow_redirects=True, headers={"User-Agent": USER_AGENT}
    )
    try:
        for file in todo:
            log.info(
                "semantic search: downloading %s of %s (%d bytes)", file.name, spec.id, file.size
            )
            _download(http, file, directory / file.name)
    finally:
        if own:
            http.close()
    return [f.name for f in todo]
