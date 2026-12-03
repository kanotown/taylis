"""A small reader of the Notion API for the Docs sync (M212, docs/NOTION_SYNC.md).

Only what the sync reads: the bot user (the workspace's name), search (the pages and data sources
shared with the integration), pages, databases and their data sources, block children, the rows of
a data source, a property's items past the first 25, the people of the workspace, the files
the pages hold (signed links that last an hour), and (M220, for the run's report only) the number
of a database's views and of a page's open comments.

Notion-Version is pinned to NOTION_VERSION (2026-03-11, NOTION_SYNC.md §4.1): databases are
containers of data sources (2025-09-03: rows are queried at /v1/data_sources/{id}/query and a row's
parent is a `data_source_id`), and `in_trash` replaced `archived` everywhere (2026-03-11). The
newer 2026-12-01 (two days old when this was written) answers search and queries with only the
title property unless every property is asked for; nothing here needs what it adds.

Requests are spaced to Notion's average of 3 a second (one client per run, one run at a time). A
429 waits the Retry-After it gives and tries again; a 5xx, a time-out or a lost connection is
tried again after a short wait. 401 (the token is wrong or was revoked) ends the run; 403 and 404
are the caller's to read (an object not shared with the integration, or gone). The token is only
ever in the Authorization header: never in a log line, an error or an exception's text. Notion's
error answers are read for their `code` alone. The files are fetched without the token (their
links are signed), from https links only.
"""

import asyncio
import logging
import re
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import httpx

from app.modules.link_previews.fetcher import UrlNotAllowed, check_url_shape

log = logging.getLogger("app.importer.notion")

NOTION_API = "https://api.notion.com/v1"
NOTION_VERSION = "2026-03-11"
USER_AGENT = "Taylis-NotionSync/1.0"
REQUESTS_PER_SECOND = 3.0
PAGE_SIZE = 100
# Tries of one request (429 and temporary failures), and the longest Retry-After honoured.
ATTEMPTS = 5
MAX_RETRY_AFTER = 120.0
BACKOFF = (1.0, 2.0, 4.0, 8.0)
TIMEOUT = httpx.Timeout(30.0, connect=10.0)
FILE_TIMEOUT = httpx.Timeout(60.0, connect=10.0)
_ID = re.compile(
    r"^[0-9a-fA-F]{8}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{12}$"
)


class NotionError(Exception):
    """A request Notion refused or could not answer. `code` is Notion's (object_not_found,
    restricted_resource, validation_error, …) or ours (timeout, network); never its message."""

    def __init__(self, status: int, code: str) -> None:
        super().__init__(f"Notion answered {status} {code}")
        self.status = status
        self.code = code


class NotionUnauthorized(NotionError):
    """401: the token is not valid (wrong, revoked, or the integration was removed)."""


class NotionForbidden(NotionError):
    """403: the integration lacks a capability (e.g. user information) for this request."""


class NotionNotFound(NotionError):
    """404: not shared with the integration, or deleted for good."""


class NotionUnavailable(NotionError):
    """Notion did not answer after the tries (5xx, time-outs, 429 for too long)."""


class FileTooLarge(Exception):
    def __init__(self, size: int) -> None:
        super().__init__(f"larger than the limit ({size} bytes so far)")
        self.size = size


class FileNotFetched(Exception):
    """A file's link could not be read (refused link, an error answer, a time-out)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def compact_id(value: str) -> str:
    """A Notion id as the zip export writes it: 32 lower-case hex digits, no hyphens (N3)."""
    return value.replace("-", "").lower()


def _checked_id(value: str) -> str:
    if not _ID.match(value):
        raise NotionError(400, "invalid_id")
    return value


class Pacer:
    """At most `rate` requests a second on average; a 429 holds every request back."""

    def __init__(
        self,
        rate: float,
        *,
        sleep: Callable[[float], Awaitable[None]],
        clock: Callable[[], float],
    ) -> None:
        self._interval = 1.0 / rate if rate > 0 else 0.0
        self._sleep = sleep
        self._clock = clock
        self._next = 0.0
        self._lock = asyncio.Lock()

    async def wait(self) -> None:
        async with self._lock:
            now = self._clock()
            if self._next > now:
                await self._sleep(self._next - now)
                now = max(now, self._next)
            self._next = now + self._interval

    def hold(self, seconds: float) -> None:
        self._next = max(self._next, self._clock() + seconds)


def _retry_after(response: httpx.Response) -> float:
    raw = response.headers.get("retry-after", "")
    try:
        seconds = float(raw)
    except ValueError:
        seconds = 1.0
    return min(max(seconds, 0.0), MAX_RETRY_AFTER)


def _error_code(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return f"http_{response.status_code}"
    code = body.get("code") if isinstance(body, dict) else None
    if isinstance(code, str) and re.fullmatch(r"[a-z_]{1,40}", code):
        return code
    return f"http_{response.status_code}"


class NotionClient:
    """One run's reader. Use as an async context manager."""

    def __init__(
        self,
        token: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
        rate: float = REQUESTS_PER_SECOND,
    ) -> None:
        self._token = token
        self._transport = transport
        self._sleep = sleep
        self.pacer = Pacer(rate, sleep=sleep, clock=clock)
        self.requests = 0
        self.waited_for_rate_limit = 0.0
        self._api: httpx.AsyncClient | None = None
        self._files: httpx.AsyncClient | None = None

    def __repr__(self) -> str:  # never the token
        return f"NotionClient(requests={self.requests})"

    async def __aenter__(self) -> "NotionClient":
        self._api = httpx.AsyncClient(
            base_url=NOTION_API,
            timeout=TIMEOUT,
            transport=self._transport,
            follow_redirects=False,
            headers={
                "Authorization": f"Bearer {self._token}",
                "Notion-Version": NOTION_VERSION,
                "Accept": "application/json",
                "User-Agent": USER_AGENT,
            },
        )
        # The files' links are signed: no token goes with them.
        self._files = httpx.AsyncClient(
            timeout=FILE_TIMEOUT,
            transport=self._transport,
            follow_redirects=False,
            headers={"User-Agent": USER_AGENT},
        )
        return self

    async def __aexit__(self, *exc: object) -> None:
        for client in (self._api, self._files):
            if client is not None:
                await client.aclose()
        self._api = self._files = None

    # ---- one request -----------------------------------------------------------------------

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        assert self._api is not None, "use NotionClient as an async context manager"
        failures = 0
        for attempt in range(ATTEMPTS):
            await self.pacer.wait()
            self.requests += 1
            try:
                response = await self._api.request(method, path, params=params, json=body)
            except httpx.TimeoutException:
                failure: NotionError = NotionUnavailable(0, "timeout")
            except httpx.HTTPError:
                failure = NotionUnavailable(0, "network")
            else:
                status = response.status_code
                if 200 <= status < 300:
                    try:
                        data = response.json()
                    except ValueError as exc:
                        raise NotionUnavailable(status, "invalid_json") from exc
                    if not isinstance(data, dict):
                        raise NotionUnavailable(status, "invalid_json")
                    return data
                code = _error_code(response)
                log.info("notion %s %s: %s %s", method, path, status, code)
                if status == 429:
                    wait = _retry_after(response)
                    self.waited_for_rate_limit += wait
                    self.pacer.hold(wait)
                    if attempt + 1 < ATTEMPTS:
                        continue
                    raise NotionUnavailable(status, code)
                if status == 401:
                    raise NotionUnauthorized(status, code)
                if status == 403:
                    raise NotionForbidden(status, code)
                if status == 404:
                    raise NotionNotFound(status, code)
                if status in (409, 500, 502, 503, 504):
                    failure = NotionUnavailable(status, code)
                else:
                    raise NotionError(status, code)
            failures += 1
            if attempt + 1 >= ATTEMPTS:
                raise failure
            await self._sleep(BACKOFF[min(failures, len(BACKOFF)) - 1])
        raise NotionUnavailable(0, "attempts")  # pragma: no cover - the loop returns or raises

    async def _all(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        query: dict[str, str] | None = None,
    ) -> list[dict[str, Any]]:
        """Every result of a paginated listing (start_cursor / next_cursor)."""
        out: list[dict[str, Any]] = []
        cursor: str | None = None
        while True:
            if method == "GET":
                params: dict[str, Any] = {**(query or {}), "page_size": PAGE_SIZE}
                if cursor:
                    params["start_cursor"] = cursor
                data = await self.request("GET", path, params=params)
            else:
                payload = {**(body or {}), "page_size": PAGE_SIZE}
                if cursor:
                    payload["start_cursor"] = cursor
                data = await self.request(method, path, body=payload)
            results = data.get("results")
            if isinstance(results, list):
                out.extend(r for r in results if isinstance(r, dict))
            cursor = data.get("next_cursor") if data.get("has_more") else None
            if not cursor or not isinstance(cursor, str):
                return out

    # ---- what the sync reads ---------------------------------------------------------------

    async def me(self) -> dict[str, Any]:
        return await self.request("GET", "/users/me")

    async def search(self) -> list[dict[str, Any]]:
        """Every page and data source the integration can read (Notion's search, by last edit)."""
        return await self._all(
            "POST",
            "/search",
            body={"sort": {"timestamp": "last_edited_time", "direction": "descending"}},
        )

    async def page(self, page_id: str) -> dict[str, Any]:
        return await self.request("GET", f"/pages/{_checked_id(page_id)}")

    async def database(self, database_id: str) -> dict[str, Any]:
        return await self.request("GET", f"/databases/{_checked_id(database_id)}")

    async def data_source(self, data_source_id: str) -> dict[str, Any]:
        return await self.request("GET", f"/data_sources/{_checked_id(data_source_id)}")

    async def block(self, block_id: str) -> dict[str, Any]:
        return await self.request("GET", f"/blocks/{_checked_id(block_id)}")

    async def children(self, block_id: str) -> list[dict[str, Any]]:
        return await self._all("GET", f"/blocks/{_checked_id(block_id)}/children")

    async def query(self, data_source_id: str) -> list[dict[str, Any]]:
        """Every row of a data source (the rows in Notion's trash are not among them)."""
        return await self._all("POST", f"/data_sources/{_checked_id(data_source_id)}/query")

    async def property_items(self, page_id: str, property_id: str) -> list[dict[str, Any]]:
        """A property's items when the page gave only the first 25 (relations, people)."""
        if not re.fullmatch(r"[A-Za-z0-9%_.~!*'()\-]{1,100}", property_id):
            raise NotionError(400, "invalid_id")
        return await self._all("GET", f"/pages/{_checked_id(page_id)}/properties/{property_id}")

    async def views(
        self, database_id: str | None = None, *, data_source_id: str | None = None
    ) -> list[dict[str, Any]]:
        """M220: a database's views, as references (`{object: "view", id}`; GET /views/{id} has
        what they show). M222: by its data source, the linked views of it on other pages come
        too (their `parent` is the linked database the page holds). Needs Notion-Version
        2025-09-03 or later and Read content."""
        if data_source_id is not None:
            query = {"data_source_id": _checked_id(data_source_id)}
        else:
            query = {"database_id": _checked_id(database_id or "")}
        return await self._all("GET", "/views", query=query)

    async def view(self, view_id: str) -> dict[str, Any]:
        """M222: a view: its `type`, `name`, `parent` (the database holding it), `data_source_id`,
        `filter`, `sorts` and `configuration` (columns, groups, the calendar's date …)."""
        return await self.request("GET", f"/views/{_checked_id(view_id)}")

    async def comments(self, block_id: str) -> list[dict[str, Any]]:
        """M220: the open (unresolved) comments of a page or block. 403 when the integration
        lacks the Read comments capability (off by default)."""
        return await self._all("GET", "/comments", query={"block_id": _checked_id(block_id)})

    async def users(self) -> list[dict[str, Any]]:
        """The workspace's people (their email when the integration may read it)."""
        return await self._all("GET", "/users")

    async def download(self, url: str, dest: Path, max_bytes: int) -> int:
        """A file of a page into `dest` (FileTooLarge past `max_bytes`, FileNotFetched)."""
        assert self._files is not None, "use NotionClient as an async context manager"
        try:
            check_url_shape(url)
        except UrlNotAllowed as exc:
            raise FileNotFetched("link_not_allowed") from exc
        if not url.lower().startswith("https://"):
            raise FileNotFetched("link_not_allowed")
        size = 0
        try:
            async with self._files.stream("GET", url) as response:
                if response.status_code != 200:
                    raise FileNotFetched(f"http_{response.status_code}")
                declared = response.headers.get("content-length", "")
                if declared.isdigit() and int(declared) > max_bytes:
                    raise FileTooLarge(int(declared))
                with dest.open("wb") as out:
                    async for chunk in response.aiter_bytes(1024 * 1024):
                        size += len(chunk)
                        if size > max_bytes:
                            raise FileTooLarge(size)
                        out.write(chunk)
        except httpx.TimeoutException as exc:
            raise FileNotFetched("timeout") from exc
        except httpx.HTTPError as exc:
            raise FileNotFetched("network") from exc
        return size
