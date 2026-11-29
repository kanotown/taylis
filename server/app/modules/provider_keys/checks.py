"""確かめる (M197, docs/AI.md §16.4): one cheap authenticated request per service, to tell an
administrator whether the key works. Only the status code is read: the answer's body and the
client's exception text may carry the key (the request URL holds NCBI's `api_key`; OpenAI's 401
text shows a masked key), so the outcome is a short fixed code.

- anthropic: GET https://api.anthropic.com/v1/models?limit=1 (x-api-key): lists models, free.
- openai: GET https://api.openai.com/v1/models (Bearer): lists models, free.
- openalex: GET https://api.openalex.org/rate-limit (Bearer): the key's budget, free (not counted).
- ncbi: GET https://eutils.ncbi.nlm.nih.gov/entrez/eutils/einfo.fcgi?db=pubmed&api_key=…: free.

Not confirmed (2026-11-29, docs/AI.md §16.4): whether OpenAlex refuses an unknown key (its
documents do not say; if not, "ok" only means the request with the key was answered) and what
E-utilities answers to a wrong key (its documents could not be read), so NCBI's 400 counts as an
invalid key too.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import httpx

from app.modules.provider_keys.models import ANTHROPIC, NCBI, OPENAI, OPENALEX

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
