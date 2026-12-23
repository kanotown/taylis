"""API keys of outside services (M197, docs/AI.md §16).

Two places may hold a service's key: the server's secret file (operations: `AI_API_KEY_FILE`,
`AI_OPENAI_API_KEY_FILE`, `PAPERS_OPENALEX_API_KEY_FILE`, `PAPERS_NCBI_API_KEY_FILE`) and the
`provider_keys` table (an administrator, in 管理 → AI → API キー; encrypted, crypto.py). A non-empty
file wins, so a server whose operators manage the keys stays locked. Every use goes through
`ProviderKeys.resolve` (one per process, a short cache that a change here clears at once).

The key never leaves: not in an answer (the hint is the last 4 characters), not in a log line, an
error message, an audit row or an exception text written by this module.
"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import cast

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import Database
from app.core.errors import bad_request, conflict
from app.core.time import utcnow
from app.modules.ai.events import emit_status_updated
from app.modules.audit import service as audit
from app.modules.provider_keys.checks import Checker, CheckResult
from app.modules.provider_keys.crypto import KeyBox
from app.modules.provider_keys.models import (
    ANTHROPIC,
    HINT_LENGTH,
    NOTION,
    OPENAI,
    PROVIDERS,
    ProviderKey,
)
from app.modules.provider_keys.schemas import (
    KeyProvider,
    KeySource,
    ProviderKeyOut,
    ProviderKeysOut,
)
from app.modules.users.models import User

log = logging.getLogger("app.provider_keys")

# How long a resolved key is reused before the file and the table are read again. A change made
# here clears it at once (one process: the Dockerfile runs one uvicorn worker, ARCHITECTURE §7);
# a file put on the server or a database restored is picked up within this time.
CACHE_SECONDS = 60.0

# A loose check of what is pasted (docs/AI.md §16.4): one line of printable ASCII without spaces,
# 8 to 512 characters, and the prefix of the providers whose keys have one (a Notion integration's
# token: `ntn_` since 2024-09, `secret_` before; docs/NOTION_SYNC.md N4).
MIN_KEY_LENGTH = 8
MAX_KEY_LENGTH = 512
PREFIXES: dict[str, tuple[str, ...]] = {
    ANTHROPIC: ("sk-ant-",),
    OPENAI: ("sk-",),
    NOTION: ("ntn_", "secret_"),
}

# M212: a service may want to know when its key changed or was checked (the Notion sync keeps the
# workspace's name a check found). Set by the composition root (main.py); called inside the
# caller's transaction with the administrator and the check's result, or None when the key was
# set or deleted.
KeyHook = Callable[[AsyncSession, User, CheckResult | None], Awaitable[None]]
_hooks: dict[str, KeyHook] = {}


def set_key_hook(provider: str, hook: KeyHook) -> None:
    _hooks[provider] = hook


async def _hook(db: AsyncSession, provider: str, actor: User, result: CheckResult | None) -> None:
    hook = _hooks.get(provider)
    if hook is not None:
        await hook(db, actor, result)


def read_key_file(path: str) -> str | None:
    """The key from a secret file, or None (no path, missing, unreadable, a directory — compose's
    stand-in for a missing file — or empty)."""
    if not path:
        return None
    try:
        key = Path(path).read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return None
    return key or None


def hint_of(key: str) -> str:
    return key[-HINT_LENGTH:]


@dataclass(frozen=True)
class Resolved:
    """A service's key in use and where it came from (file / admin / none / unreadable)."""

    source: str
    key: str | None = field(default=None, repr=False)


NONE = Resolved("none")
UNREADABLE = Resolved("unreadable")


class ProviderKeys:
    """The one resolver of the services' keys (docs/AI.md §16.3): the file, else the entered key,
    cached for CACHE_SECONDS per service. `database` None (tests, tools) reads the files only;
    `secret_key` None (no SECRET_KEY of the server's own) stores nothing and reads every stored key
    as unreadable."""

    def __init__(
        self,
        database: Database | None,
        *,
        files: Mapping[str, str],
        secret_key: str | None,
        cache_seconds: float = CACHE_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.database = database
        self.files = dict(files)
        self._box = KeyBox(secret_key) if secret_key else None
        self._cache_seconds = cache_seconds
        self._clock = clock
        self._cache: dict[str, tuple[float, Resolved]] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        # 確かめる of a file's key (it has no row): kept while the process runs.
        self.file_checks: dict[str, tuple[datetime, CheckResult]] = {}

    @classmethod
    def files_only(cls, files: Mapping[str, str]) -> "ProviderKeys":
        return cls(None, files=files, secret_key=None)

    def __repr__(self) -> str:  # never shows a key
        return f"ProviderKeys(files={sorted(self.files)}, can_store={self.can_store})"

    @property
    def can_store(self) -> bool:
        return self._box is not None and self.database is not None

    def seal(self, provider: str, key: str) -> tuple[bytes, bytes]:
        assert self._box is not None
        return self._box.seal(provider, key)

    def open(self, row: ProviderKey) -> str | None:
        """The stored key, or None when it does not decrypt here."""
        if self._box is None:
            return None
        return self._box.open(row.provider, row.nonce, row.ciphertext)

    def file_key(self, provider: str) -> str | None:
        return read_key_file(self.files.get(provider, ""))

    async def resolve(self, provider: str) -> str | None:
        """The key to use for `provider`, or None (then the service is used without a key, or
        not at all)."""
        return (await self.lookup(provider)).key

    async def lookup(self, provider: str) -> Resolved:
        cached = self._cache.get(provider)
        if cached is not None and self._clock() - cached[0] < self._cache_seconds:
            return cached[1]
        lock = self._locks.setdefault(provider, asyncio.Lock())
        async with lock:
            cached = self._cache.get(provider)
            if cached is not None and self._clock() - cached[0] < self._cache_seconds:
                return cached[1]
            resolved = await self._load(provider)
            self._cache[provider] = (self._clock(), resolved)
            return resolved

    async def _load(self, provider: str) -> Resolved:
        key = self.file_key(provider)
        if key is not None:
            return Resolved("file", key)
        if self.database is None:
            return NONE
        async with self.database.session_factory() as session:
            row = await session.get(ProviderKey, provider)
        return self._of_row(row)

    def _of_row(self, row: ProviderKey | None) -> Resolved:
        if row is None:
            return NONE
        key = self.open(row)
        return Resolved("admin", key) if key else UNREADABLE

    def invalidate(self, provider: str | None = None) -> None:
        if provider is None:
            self._cache.clear()
        else:
            self._cache.pop(provider, None)


async def reseal(db: AsyncSession, *, old_secret: str, new_secret: str) -> dict[str, str]:
    """After SECRET_KEY changed (infra/rotate-secrets.sh): every stored key that only the old secret
    opens is encrypted again under the new one. Per service: resealed, current (the new secret opens
    it already, so running this twice is harmless) or unreadable (neither does; left as it is). The
    caller commits."""
    old, new = KeyBox(old_secret), KeyBox(new_secret)
    results: dict[str, str] = {}
    rows = (await db.scalars(select(ProviderKey).with_for_update())).all()
    for row in rows:
        if new.open(row.provider, row.nonce, row.ciphertext) is not None:
            results[row.provider] = "current"
            continue
        key = old.open(row.provider, row.nonce, row.ciphertext)
        if key is None:
            results[row.provider] = "unreadable"
            continue
        row.nonce, row.ciphertext = new.seal(row.provider, key)
        results[row.provider] = "resealed"
    return results


# --- the admin API (docs/AI.md §16.4) -----------------------------------------------------------


def _invalid(reason: str, provider: str) -> Exception:
    # Never the key, nor any part of it.
    return bad_request(
        "provider_key_invalid",
        "This does not look like an API key of this service",
        details={"provider": provider, "reason": reason},
    )


def normalized(provider: str, raw: str) -> str:
    """The key without surrounding white space, or 400 provider_key_invalid (reason: length,
    characters, prefix)."""
    key = raw.strip()
    if not MIN_KEY_LENGTH <= len(key) <= MAX_KEY_LENGTH:
        raise _invalid("length", provider)
    if not all("!" <= c <= "~" for c in key):  # printable ASCII, no space inside
        raise _invalid("characters", provider)
    prefixes = PREFIXES.get(provider)
    if prefixes is not None and not key.startswith(prefixes):
        raise _invalid("prefix", provider)
    if provider == OPENAI and key.startswith(PREFIXES[ANTHROPIC]):  # Anthropic's in OpenAI's place
        raise _invalid("prefix", provider)
    return key


async def _row(db: AsyncSession, provider: str) -> ProviderKey | None:
    return await db.get(ProviderKey, provider, populate_existing=True)


def _status(keys: ProviderKeys, provider: str, row: ProviderKey | None) -> ProviderKeyOut:
    """What the admin screen shows, read fresh (not from the cache). The check result is the one
    of the key in use: a file's (kept in memory), else the stored key's."""
    file_key = keys.file_key(provider)
    source: KeySource
    checked_at: datetime | None = None
    check_ok: bool | None = None
    check_error: str | None = None
    if file_key is not None:
        source, hint = "file", hint_of(file_key)
        checked = keys.file_checks.get(provider)
        if checked is not None:
            checked_at, check_ok, check_error = checked[0], checked[1].ok, checked[1].error
    elif row is None:
        source, hint = "none", None
    else:
        source = "admin" if keys.open(row) else "unreadable"
        hint = row.key_hint
        checked_at, check_ok, check_error = (
            row.last_checked_at,
            row.last_check_ok,
            row.last_check_error,
        )
    return ProviderKeyOut(
        provider=cast(KeyProvider, provider),
        source=source,
        hint=hint,
        stored=row is not None,
        set_at=row.set_at if row else None,
        set_by=row.set_by if row else None,
        last_checked_at=checked_at,
        last_check_ok=check_ok,
        last_check_error=check_error,
    )


async def list_status(db: AsyncSession, keys: ProviderKeys) -> ProviderKeysOut:
    rows = {p: await _row(db, p) for p in PROVIDERS}
    return ProviderKeysOut(
        can_store=keys.can_store, providers=[_status(keys, p, rows[p]) for p in PROVIDERS]
    )


async def status_of(db: AsyncSession, keys: ProviderKeys, provider: str) -> ProviderKeyOut:
    return _status(keys, provider, await _row(db, provider))


async def _announce(db: AsyncSession, provider: str) -> None:
    """docs/AI.md §5: a model provider's key decides whether the AI can be used, so open apps
    are told to read GET /ai/status again (the paper services' keys do not change it)."""
    if provider in (ANTHROPIC, OPENAI):
        await emit_status_updated(db)


async def set_key(
    db: AsyncSession, keys: ProviderKeys, actor: User, provider: str, raw: str
) -> ProviderKeyOut:
    """PUT: encrypt and store (replacing an earlier one; its check result goes with it)."""
    if not keys.can_store:
        raise conflict(
            "provider_key_storage_unavailable",
            "The server has no SECRET_KEY of its own, so keys cannot be stored here",
        )
    if keys.file_key(provider) is not None:
        raise conflict(
            "provider_key_file_managed",
            "This key is set in a file on the server and cannot be changed here",
        )
    key = normalized(provider, raw)
    nonce, ciphertext = keys.seal(provider, key)
    values = {
        "ciphertext": ciphertext,
        "nonce": nonce,
        "key_hint": hint_of(key),
        "set_by": actor.id,
        "set_at": utcnow(),
        "last_checked_at": None,
        "last_check_ok": None,
        "last_check_error": None,
    }
    await db.execute(
        insert(ProviderKey)
        .values(provider=provider, **values)
        .on_conflict_do_update(index_elements=[ProviderKey.provider], set_=values)
    )
    await audit.record_in_tx(
        db,
        actor_id=actor.id,
        action="ai.key_set",
        target_type="provider_key",
        target_id=provider,
        details={"provider": provider, "hint": hint_of(key)},
    )
    await _announce(db, provider)
    await _hook(db, provider, actor, None)
    await db.commit()
    keys.invalidate(provider)
    log.info("provider key set", extra={"provider": provider, "user_id": str(actor.id)})
    return await status_of(db, keys, provider)


async def delete_key(
    db: AsyncSession, keys: ProviderKeys, actor: User, provider: str
) -> ProviderKeyOut:
    """DELETE: the entered key goes (a file's key, if any, stays in use). Idempotent."""
    gone = await db.execute(
        delete(ProviderKey).where(ProviderKey.provider == provider).returning(ProviderKey.provider)
    )
    if gone.first() is not None:
        await audit.record_in_tx(
            db,
            actor_id=actor.id,
            action="ai.key_deleted",
            target_type="provider_key",
            target_id=provider,
            details={"provider": provider},
        )
        await _announce(db, provider)
        await _hook(db, provider, actor, None)
        log.info("provider key deleted", extra={"provider": provider, "user_id": str(actor.id)})
    await db.commit()
    keys.invalidate(provider)
    return await status_of(db, keys, provider)


async def check_key(
    db: AsyncSession, keys: ProviderKeys, checker: Checker, actor: User, provider: str
) -> ProviderKeyOut:
    """POST …/check: one cheap request with the key in use (checks.py), its result kept."""
    file_key = keys.file_key(provider)
    nonce: bytes | None = None
    if file_key is not None:
        key, source = file_key, "file"
    else:
        row = await _row(db, provider)
        if row is None:
            raise conflict("provider_key_not_set", "No key is set for this service")
        opened = keys.open(row)
        if opened is None:
            raise conflict(
                "provider_key_unreadable", "The stored key cannot be read; enter it again"
            )
        key, source, nonce = opened, "admin", row.nonce
    await db.commit()  # no transaction stays open during the request
    result = await checker(provider, key)
    now = utcnow()
    if source == "file":
        keys.file_checks[provider] = (now, result)
    else:
        # Only onto the key that was checked (one replaced meanwhile keeps its blank result).
        await db.execute(
            update(ProviderKey)
            .where(ProviderKey.provider == provider, ProviderKey.nonce == nonce)
            .values(last_checked_at=now, last_check_ok=result.ok, last_check_error=result.error)
        )
    await audit.record_in_tx(
        db,
        actor_id=actor.id,
        action="ai.key_checked",
        target_type="provider_key",
        target_id=provider,
        details={"provider": provider, "source": source, "ok": result.ok, "error": result.error},
    )
    await _hook(db, provider, actor, result)
    await db.commit()
    log.info(
        "provider key checked",
        extra={"provider": provider, "source": source, "ok": result.ok, "error": result.error},
    )
    return await status_of(db, keys, provider)
