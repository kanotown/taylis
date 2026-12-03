"""確かめる (M197, docs/AI.md §16.4): one cheap authenticated request per service, to tell an
administrator whether the key works. Only the status code is read: the answer's body and the
client's exception text may carry the key (the request URL holds NCBI's `api_key`; OpenAI's 401
text shows a masked key), so the outcome is a short fixed code.

- anthropic: GET https://api.anthropic.com/v1/models?limit=1 (x-api-key): lists models, free.
- openai: GET https://api.openai.com/v1/models (Bearer): lists models, free.
- openalex: GET https://api.openalex.org/rate-limit (Bearer): the key's budget, free (not counted).
- ncbi: GET https://eutils.ncbi.nlm.nih.gov/entrez/eutils/einfo.fcgi?db=pubmed&api_key=…: free.
- notion (M212, docs/NOTION_SYNC.md N4): GET https://api.notion.com/v1/users/me (Bearer, the pinned
  Notion-Version), then POST /v1/search with page_size 100. These two answers are read (they hold
  the workspace's name and the shared pages, never the token): the workspace's name and how many
  pages and databases the integration can read go back as the result's `info`.

Not confirmed (2026-11-29, docs/AI.md §16.4): whether OpenAlex refuses an unknown key (its
documents do not say; if not, "ok" only means the request with the key was answered) and what
E-utilities answers to a wrong key (its documents could not be read), so NCBI's 400 counts as an
invalid key too.
"""

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.modules.importer.notion_api import NOTION_API, NOTION_VERSION
from app.modules.provider_keys.models import ANTHROPIC, NCBI, NOTION, OPENAI, OPENALEX

log = logging.getLogger("app.provider_keys")

# Each step (connect 5 s, the answer's head 10 s), and the whole request at most 15 s.
CHECK_TIMEOUT = 10.0
CHECK_DEADLINE = 15.0
USER_AGENT = "Taylis-KeyCheck/1.0"


@dataclass(frozen=True)
class CheckResult:
    ok: bool
    # None when ok; else invalid_key / forbidden / rate_limited / server_error / timeout /
    # network / http_<status>.
    error: str | None = None
    # Notion only: {"workspace_name", "shared_count", "shared_more"} of a working token.
    info: dict[str, Any] | None = field(default=None, compare=False)


# (provider, key) -> result; tests swap it (nothing here may reach a real service in tests).
Checker = Callable[[str, str], Awaitable[CheckResult]]


def _request(provider: str, key: str) -> tuple[str, dict[str, str], dict[str, str]]:
    """(url, params, headers) of the provider's check."""
    if provider == ANTHROPIC:
        return (
            "https://api.anthropic.com/v1/models",
            {"limit": "1"},
            {"x-api-key": key, "anthropic-version": "2023-06-01"},
        )
    if provider == OPENAI:
        return "https://api.openai.com/v1/models", {}, {"Authorization": f"Bearer {key}"}
    if provider == OPENALEX:
        return "https://api.openalex.org/rate-limit", {}, {"Authorization": f"Bearer {key}"}
    if provider == NCBI:
        return (
            "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/einfo.fcgi",
            {"db": "pubmed", "retmode": "json", "tool": "taylis", "api_key": key},
            {},
        )
    if provider == NOTION:
        return (
            f"{NOTION_API}/users/me",
            {},
            {"Authorization": f"Bearer {key}", "Notion-Version": NOTION_VERSION},
        )
    raise ValueError(f"unknown provider {provider!r}")


def outcome(provider: str, status: int) -> CheckResult:
    """The result of an answer's HTTP status."""
    if 200 <= status < 300:
        return CheckResult(True)
    if status == 401 or (provider == NCBI and status == 400):  # NCBI: a wrong api_key may be a 400
        return CheckResult(False, "invalid_key")
    if status == 403:
        return CheckResult(False, "forbidden")
    if status == 429:
        return CheckResult(False, "rate_limited")
    if status >= 500:
        return CheckResult(False, "server_error")
    return CheckResult(False, f"http_{status}")


class HttpChecker:
    """The real checks over httpx (no redirects, a short deadline, the body is never read)."""

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport

    async def __call__(self, provider: str, key: str) -> CheckResult:
        url, params, headers = _request(provider, key)
        try:
            async with asyncio.timeout(CHECK_DEADLINE):
                async with httpx.AsyncClient(
                    timeout=httpx.Timeout(CHECK_TIMEOUT, connect=5.0),
                    headers={"User-Agent": USER_AGENT, "Accept": "application/json", **headers},
                    transport=self._transport,
                    follow_redirects=False,
                ) as client:
                    if provider == NOTION:
                        return await _notion(client, url)
                    async with client.stream("GET", url, params=params) as response:
                        return outcome(provider, response.status_code)
        except (TimeoutError, httpx.TimeoutException):
            return CheckResult(False, "timeout")
        except httpx.HTTPError:
            return CheckResult(False, "network")
        except Exception as exc:  # the text may hold the request (and the key): the type only
            log.warning(
                "key check failed", extra={"provider": provider, "error": type(exc).__name__}
            )
            return CheckResult(False, "network")


# The answers of the Notion check are small; anything larger is not what Notion sends.
_NOTION_ANSWER_BYTES = 2 * 1024 * 1024


async def _notion_json(response: httpx.Response) -> dict[str, Any]:
    """A successful Notion answer's JSON object ({} when it is not one, or too large)."""
    data = bytearray()
    async for chunk in response.aiter_bytes():
        data += chunk
        if len(data) > _NOTION_ANSWER_BYTES:
            return {}
    try:
        parsed = json.loads(bytes(data))
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


async def _notion(client: httpx.AsyncClient, url: str) -> CheckResult:
    """users/me (the bot user and its workspace's name), then one page of search (what the
    integration can read). Only successful answers are read."""
    async with client.stream("GET", url) as response:
        result = outcome(NOTION, response.status_code)
        if not result.ok:
            return result
        me = await _notion_json(response)
    bot = me.get("bot")
    name = bot.get("workspace_name") if isinstance(bot, dict) else None
    async with client.stream("POST", f"{NOTION_API}/search", json={"page_size": 100}) as response:
        found = outcome(NOTION, response.status_code)
        if not found.ok:
            return found
        listing = await _notion_json(response)
    results = listing.get("results")
    # Pages and databases (data sources); a database's rows are not counted, as in a sync's count.
    shared = [
        r
        for r in (results if isinstance(results, list) else [])
        if isinstance(r, dict)
        and not (
            r.get("object") == "page"
            and (r.get("parent") or {}).get("type") in ("data_source_id", "database_id")
        )
    ]
    return CheckResult(
        True,
        info={
            "workspace_name": name[:200] if isinstance(name, str) and name else None,
            "shared_count": len(shared),
            "shared_more": listing.get("has_more") is True,
        },
    )
