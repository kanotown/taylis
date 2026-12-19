"""The gate's key and what is signed with it (M255, docs/SITE_GATE.md §5).

The key is derived by HKDF-SHA256 from SECRET_KEY under a label and the settings' `key_id`, so it
is never stored, it is separate from every other use of SECRET_KEY, and a new key is a new id. It
is shown to the administrator as 43 base64url characters; both sides use those characters (UTF-8)
as the HMAC-SHA256 key. Every signature is over a prefix naming its use ("ticket.", "cookie.",
"feed."), so one kind can never stand for another.

- Ticket (this server → the gate, in the browser's address, about a minute):
  base64url(JSON {v, u, n, r, exp, s}) + "." + base64url(HMAC(key, "ticket." + payload)).
- Gate cookie (set by the gate itself, same form over "cookie.").
- Feed header (this server's feed fetcher → the gate): ``X-Taylis-Gate: <unix>.<sig>`` with
  sig = base64url(HMAC(key, "feed.<unix>.<host>")); the gate takes it for a few minutes.
- Share link (M256, the owner sends it to someone): ``<site>/<folder>/?taylis_link=<id>.<sig>``
  with id = the link row's id in hex and sig = base64url(HMAC(key, "link.<folder>.<id>")). The gate
  takes it while the id is among the folder's links in its configuration, and remembers the visit
  in a cookie of its own for that folder (same form over "visit.").
"""

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.sites.models import SiteGateSettings

KDF_INFO = b"taylis/site-gate/hmac-sha256/v1/"
TICKET_SECONDS = 60
FEED_HEADER = "X-Taylis-Gate"
CALLBACK_PATH = "/__taylis/callback"
LINK_PARAM = "taylis_link"
NONCE_PATTERN = r"^[A-Za-z0-9_-]{16,128}$"
RETURN_URL_MAX = 2000
_CONTROL = re.compile(r"[\x00-\x20\x7f\\]")


def new_key_id() -> str:
    return secrets.token_hex(16)


def secret_for(secret_key: str, key_id: str) -> str:
    """The gate's key for this key id (43 base64url characters)."""
    raw = HKDF(
        algorithm=hashes.SHA256(), length=32, salt=None, info=KDF_INFO + key_id.encode()
    ).derive(secret_key.encode("utf-8"))
    return _b64(raw)


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _sig(secret: str, message: str) -> str:
    return _b64(hmac.new(secret.encode("utf-8"), message.encode("utf-8"), hashlib.sha256).digest())


def sign(secret: str, use: str, payload: dict[str, Any]) -> str:
    body = _b64(json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
    return f"{body}.{_sig(secret, f'{use}.{body}')}"


def verify(secret: str, use: str, token: str) -> dict[str, Any] | None:
    """The payload of a token signed for this use with this key, or None (no expiry check)."""
    body, dot, sig = token.partition(".")
    if not dot or not hmac.compare_digest(sig, _sig(secret, f"{use}.{body}")):
        return None
    try:
        value = json.loads(_unb64(body))
    except (ValueError, UnicodeDecodeError):
        return None
    return value if isinstance(value, dict) else None


def ticket(
    secret: str,
    *,
    user_id: uuid.UUID,
    nonce: str,
    return_url: str,
    session_hours: int,
    now: float | None = None,
) -> str:
    issued = int(time.time() if now is None else now)
    return sign(
        secret,
        "ticket",
        {
            "v": 1,
            "u": str(user_id),
            "n": nonce,
            "r": return_url,
            "exp": issued + TICKET_SECONDS,
            "s": session_hours * 3600,
        },
    )


def feed_header(secret: str, host: str, now: float | None = None) -> str:
    stamp = int(time.time() if now is None else now)
    return f"{stamp}.{_sig(secret, f'feed.{stamp}.{host.lower()}')}"


def link_token(secret: str, folder: str, link_id: uuid.UUID) -> str:
    """A share link's proof: its id and the gate's signature over the folder and the id."""
    return f"{link_id.hex}.{_sig(secret, f'link.{folder}.{link_id.hex}')}"


def link_url(base_url: str, secret: str, folder: str, link_id: uuid.UUID) -> str:
    return f"{base_url}/{folder}/?{LINK_PARAM}={link_token(secret, folder, link_id)}"


def normalize_base_url(value: str) -> str:
    """The gate's address as stored: https (http only for localhost), a host, an optional path,
    no user, query or fragment, no trailing slash. ValueError when it is none of that."""
    text = value.strip()
    if not text or len(text) > 200 or _CONTROL.search(text):
        raise ValueError("Give the address the gate answers at, e.g. https://sites.example.org")
    parts = urlsplit(text)
    host = (parts.hostname or "").lower()
    local = host in {"localhost", "127.0.0.1"}
    if parts.scheme != "https" and not (parts.scheme == "http" and local):
        raise ValueError("The gate's address must start with https://")
    if not host or parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError("The gate's address is a host and an optional path, nothing else")
    netloc = host if parts.port is None else f"{host}:{parts.port}"
    return f"{parts.scheme}://{netloc}{parts.path.rstrip('/')}"


def is_under(base_url: str, url: str) -> bool:
    """Whether url is an address on the gate (its origin, at or below its path)."""
    if len(url) > RETURN_URL_MAX or _CONTROL.search(url):
        return False
    base = urlsplit(base_url)
    parts = urlsplit(url)
    try:
        port = parts.port
    except ValueError:
        return False
    if parts.username or parts.password or parts.scheme != base.scheme:
        return False
    if (parts.hostname or "").lower() != (base.hostname or "").lower() or port != base.port:
        return False
    return parts.path == base.path or parts.path.startswith(f"{base.path}/")


@dataclass(frozen=True)
class GateState:
    enabled: bool
    base_url: str | None
    secret: str | None

    @property
    def ready(self) -> bool:
        return self.enabled and self.base_url is not None and self.secret is not None


async def load_state(db: AsyncSession, secret_key: str) -> GateState:
    row = (await db.execute(select(SiteGateSettings))).scalar_one_or_none()
    if row is None:
        return GateState(False, None, None)
    secret = secret_for(secret_key, row.key_id) if row.key_id else None
    return GateState(row.enabled, row.base_url, secret)


class FeedSigner:
    """The feed fetcher's per-hop extra headers (docs/SITE_GATE.md §7): the gate's header on a
    request to the gate's host while the gate is on, nothing anywhere else. The settings are read
    at most every `ttl` seconds."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        secret_key: str,
        ttl: float = 60.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._factory = session_factory
        self._secret_key = secret_key
        self._ttl = ttl
        self._clock = clock
        self._state: GateState | None = None
        self._read_at = 0.0

    def forget(self) -> None:
        """The settings changed: the next request reads them again."""
        self._state = None

    async def _current(self) -> GateState:
        if self._state is None or self._clock() - self._read_at > self._ttl:
            async with self._factory() as db:
                self._state = await load_state(db, self._secret_key)
            self._read_at = self._clock()
        return self._state

    async def __call__(self, url: str) -> dict[str, str]:
        state = await self._current()
        if not state.ready or state.base_url is None or state.secret is None:
            return {}
        if not is_under(state.base_url, url):
            return {}
        host = urlsplit(state.base_url).hostname or ""
        return {FEED_HEADER: feed_header(state.secret, host)}


HopHeaders = Callable[[str], Awaitable[dict[str, str]]]
