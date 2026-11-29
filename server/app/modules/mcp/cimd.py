"""Fetching a Client ID Metadata Document (M195-2, docs/MCP.md §11.3; draft-ietf-oauth-client-id-
metadata-document-00 §4, §6.5, §6.6).

An OAuth client whose client_id is an https URL describes itself in the JSON document at that URL.
The fetch is a request this server makes on a stranger's behalf, so it follows the link previews'
SSRF rules (SECURITY.md §14): https only, every address the host resolves to must be public (no
private, loopback, link-local or reserved ones, no `localhost` or `.local`), no redirects, 5 KB at
most, and a time limit over the whole fetch. Tests replace the fetcher (app.state.cimd_fetcher).
"""

import asyncio
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

from app.modules.link_previews.fetcher import PreviewError, validate_public_url

# §6.6: "The recommended maximum is 5 kilobytes."
MAX_BYTES = 5 * 1024
USER_AGENT = "Taylis (OAuth client metadata)"
_MAX_AGE = re.compile(r"(?:^|,)\s*(?:s-maxage|max-age)\s*=\s*\"?(\d+)\"?", re.IGNORECASE)
_NO_CACHE = re.compile(r"(?:^|,)\s*(?:no-store|no-cache)\b", re.IGNORECASE)


@dataclass(frozen=True)
class CimdResponse:
    body: bytes
    # Seconds the document may be kept (Cache-Control); None when the server did not say.
    max_age: int | None


CimdFetcher = Callable[[str], Awaitable[CimdResponse]]


class CimdError(Exception):
    """The document could not or must not be fetched (never cached)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def max_age(cache_control: str | None) -> int | None:
    if not cache_control:
        return None
    if _NO_CACHE.search(cache_control):
        return 0
    match = _MAX_AGE.search(cache_control)
    return int(match.group(1)) if match else None


def build_cimd_fetcher(
    *, timeout_seconds: float, transport: httpx.AsyncBaseTransport | None = None
) -> CimdFetcher:
    async def fetch(url: str) -> CimdResponse:
        try:
            async with asyncio.timeout(timeout_seconds):
                return await _fetch(url)
        except TimeoutError as exc:
            raise CimdError("timeout") from exc

    async def _fetch(url: str) -> CimdResponse:
        if urlsplit(url).scheme != "https":
            raise CimdError("not_https")
        try:
            await validate_public_url(url)
        except PreviewError as exc:
            raise CimdError(exc.code) from exc
        async with (
            httpx.AsyncClient(
                follow_redirects=False,
                timeout=httpx.Timeout(timeout_seconds),
                headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
                transport=transport,  # tests only
            ) as client,
            client.stream("GET", url) as response,
        ):
            if response.status_code != 200:
                raise CimdError(f"http_{response.status_code}")
            declared = response.headers.get("content-length", "")
            if declared.isdigit() and int(declared) > MAX_BYTES:
                raise CimdError("too_large")
            raw = bytearray()
            async for chunk in response.aiter_bytes():
                raw.extend(chunk)
                if len(raw) > MAX_BYTES:
                    raise CimdError("too_large")
            return CimdResponse(bytes(raw), max_age(response.headers.get("cache-control")))

    return fetch
