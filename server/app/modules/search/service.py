"""GET /search/messages and (M42) /search/canvases: full-text search limited to what the caller
can read (SECURITY.md §3): messages in their own conversations and, for non-guests, in every public
channel (archived too) they have not joined; canvases in their own conversations only."""

import asyncio
import bisect
import logging
import uuid
from collections.abc import Awaitable, Callable, Collection
from dataclasses import dataclass, field, replace

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.doctext import blocks as doc_blocks
from app.core.errors import AppError, bad_request
from app.modules.canvases.models import Canvas
from app.modules.canvases.schemas import to_meta as to_canvas_meta
from app.modules.channels import service as channels
from app.modules.channels.schemas import ChannelOut
from app.modules.drive import service as drive
from app.modules.drive.schemas import DriveSearchHitOut, DriveSearchOut, DriveSnippetPart
from app.modules.messages import service as messages
from app.modules.messages.models import Message
from app.modules.search import repository as repo
from app.modules.search.query import max_dt, min_dt, parse_query
from app.modules.search.schemas import (
    CanvasSearchHit,
    CanvasSearchOut,
    CanvasSearchQuery,
    PageSearchHit,
    PageSearchOut,
    PageSearchQuery,
    SearchFilters,
    SearchHit,
    SearchOut,
    SearchQuery,
)
from app.modules.search.snippet import fold_keyword, make_snippet, window_snippet
from app.modules.users import repository as users_repo
from app.modules.users.models import User
from app.modules.wiki import access as wiki_access
from app.modules.wiki import service as wiki
from app.modules.wiki.models import WikiPage

log = logging.getLogger("app.search")


async def _gated[T](
    run: Callable[[], Awaitable[T]], *, timeout_ms: int | None, gate: asyncio.Semaphore | None
) -> T:
    """At most `gate`'s count of searches at once, each cancelled after `timeout_ms` (M19): a slow
    search returns a temporary error instead of holding a database connection while posts and
    syncs wait. Message and canvas searches share the gate."""
    if gate is None:
        return await run()
    try:
        await asyncio.wait_for(gate.acquire(), timeout=(timeout_ms or 5000) / 1000)
    except TimeoutError as exc:
        raise AppError(503, "search_busy", "Search is busy, try again in a moment") from exc
    try:
        return await run()
    finally:
        gate.release()


async def search(
    db: AsyncSession,
    actor: User,
    params: SearchQuery,
    *,
    timeout_ms: int | None = None,
    gate: asyncio.Semaphore | None = None,
) -> SearchOut:
    return await _gated(
        lambda: _search(db, actor, params, timeout_ms), timeout_ms=timeout_ms, gate=gate
    )


async def _limit_time(db: AsyncSession, timeout_ms: int | None) -> None:
    """For the rest of this transaction: PostgreSQL cancels a statement running longer than
    `timeout_ms`, and reads messages through the indexes. PGroonga scores only what its index
    finds: on a small table the planner preferred reading it whole, and every hit scored 0."""
    await db.execute(text("SET LOCAL enable_seqscan = off"))
    if timeout_ms:
        await db.execute(text(f"SET LOCAL statement_timeout = {int(timeout_ms)}"))


def _cancelled(exc: DBAPIError) -> bool:
    """The statement ran past statement_timeout (SQLSTATE 57014, query_canceled)."""
    for error in (exc.orig, getattr(exc.orig, "__cause__", None)):
        if getattr(error, "sqlstate", None) == "57014" or getattr(error, "pgcode", None) == "57014":
            return True
    return False


async def _search(
    db: AsyncSession, actor: User, params: SearchQuery, timeout_ms: int | None
) -> SearchOut:
    return await _in_time(db, lambda: _search_in_time(db, actor, params, timeout_ms), timeout_ms)


async def _in_time[T](
    db: AsyncSession, run: Callable[[], Awaitable[T]], timeout_ms: int | None
) -> T:
    try:
        return await run()
    except DBAPIError as exc:
        if not _cancelled(exc):
            raise
        await db.rollback()
        log.warning("search cancelled after %s ms", timeout_ms)
        raise AppError(
            503, "search_timeout", "The search took too long, try fewer or more specific words"
        ) from exc


@dataclass
class Resolved:
    """What a message search covers once its query is understood (SECURITY.md §3): the words,
    the filters said back, the scope, and the channels in reach. Shared by the search and by
    「AI に聞く」 (docs/AI.md §13), so both read exactly the same messages."""

    text: str
    filters: SearchFilters
    scope: repo.Scope
    # Every conversation in reach: the caller's own, and the public channels they have not
    # joined (non-guests, while the preview is on), by id. is:times keeps only the times.
    channels: dict[uuid.UUID, ChannelOut]
    # The public channels in reach that the caller is not a member of.
    others: list[ChannelOut]
    # The one conversation the search was narrowed to (channel_id or in:#), else None.
    narrowed_to: uuid.UUID | None
    # Whether anything besides the words says what to look for.
    has_conditions: bool


async def resolve(db: AsyncSession, actor: User, params: SearchQuery) -> Resolved:
    """The scope of a message search for `actor` (403 not_a_member for a `channel_id` they may
    not search). Modifiers that name nothing they can see are listed in `filters.unresolved`."""
    mine = await channels.list_channels(db, actor, include_public=False)
    parsed = parse_query(params.q, tz_offset_minutes=params.tz_offset_minutes)
    is_times = parsed.is_times or params.is_times
    # My conversations plus every public channel I have not joined, archived ones too (what the
    # preview lets me read, M27; Slack-imported archives have no members at all). Not for guests
    # (M13e), nor while the preview is off (M88).
    unjoined = await channels.list_public_searchable_not_member(db, actor)
    others = unjoined
    if is_times:
        # L8 is:times (TIMES_FEED.md §6): only the times, mine and the public ones.
        mine = [c for c in mine if c.times_owner_id is not None]
        others = [c for c in unjoined if c.times_owner_id is not None]
    pool = [*mine, *others]
    narrowed_to: uuid.UUID | None = None
    if params.channel_id is not None:
        if not any(c.id == params.channel_id for c in unjoined):
            await channels.require_member(db, actor.id, params.channel_id)
        # A channel outside is:times' range (not a times) finds nothing.
        channel_ids = (
            [params.channel_id]
            if any(c.id == params.channel_id for c in pool) or not is_times
            else []
        )
        narrowed_to = params.channel_id
    else:
        channel_ids = [uuid.UUID(str(c.id)) for c in pool]

    filters = SearchFilters(
        text=parsed.text,
        after=max_dt(params.after, parsed.after),
        before=min_dt(params.before, parsed.before),
        has=list(dict.fromkeys([*parsed.has, *params.has])),
        is_thread=parsed.is_thread or params.is_thread,
        is_times=is_times,
        exclude_archived=params.exclude_archived,
        unresolved=list(parsed.unresolved),
    )
    from_user_id = params.from_user_id
    for username in parsed.from_users:
        user = await users_repo.get_by_username(db, username)
        if user is None:
            filters.unresolved.append(f"from:@{username}")
        else:
            filters.from_username = user.username
            from_user_id = uuid.UUID(str(user.id))
    for name in parsed.in_channels:
        match = next((c for c in pool if (c.name or "").lower() == name.lower()), None)
        if match is None:
            filters.unresolved.append(f"in:#{name}")
        else:
            filters.in_channel = match.name
            channel_ids = [uuid.UUID(str(match.id))]
            narrowed_to = channel_ids[0]
    if params.exclude_archived:
        # Narrowing to an archived channel then finds nothing (like a non-times under is:times).
        archived = {c.id for c in pool if c.archived}
        channel_ids = [c for c in channel_ids if c not in archived]
    structured = bool(
        params.channel_id
        or params.from_user_id
        or params.after
        or params.before
        or params.has
        or params.is_thread
        or params.is_times
    )
    scope = repo.Scope(
        channel_ids=channel_ids,
        from_user_id=from_user_id,
        after=filters.after,
        before=filters.before,
        has=filters.has,
        is_thread=filters.is_thread,
    )
    return Resolved(
        text=parsed.text,
        filters=filters,
        scope=scope,
        channels={uuid.UUID(str(c.id)): c for c in pool},
        others=others,
        narrowed_to=narrowed_to,
        has_conditions=parsed.has_modifiers or structured,
    )


async def _search_in_time(
    db: AsyncSession, actor: User, params: SearchQuery, timeout_ms: int | None
) -> SearchOut:
    await _limit_time(db, timeout_ms)
    resolved = await resolve(db, actor, params)
    filters, scope, others = resolved.filters, resolved.scope, resolved.others
    if not resolved.text and not resolved.has_conditions and not filters.unresolved:
        raise bad_request("empty_query", "Enter words to search or a modifier such as from:@name")

    empty = SearchOut(
        hits=[],
        keywords=[],
        filters=filters,
        limit=params.limit,
        offset=params.offset,
        has_more=False,
    )
    if filters.unresolved:
        return empty  # a modifier named nothing the caller can see: no guessing

    if resolved.text:
        try:
            rows, keywords, total = await _run(db, resolved.text, scope, params, escaped=False)
        except DBAPIError as exc:
            if _cancelled(exc):
                raise
            # Groonga rejected the syntax (unbalanced quotes / parentheses): search it literally.
            log.info("search query fell back to escaped form: %s", exc.orig)
            await db.rollback()
            await _limit_time(db, timeout_ms)  # the rollback ended the transaction, and its limit
            rows, keywords, total = await _run(db, resolved.text, scope, params, escaped=True)
    else:
        # Modifiers only (e.g. from:@alice on:2026-09-26): newest first, no ranking.
        rows = [
            (m, 0.0)
            for m in await repo.list_filtered(
                db, scope=scope, limit=params.limit + 1, offset=params.offset
            )
        ]
        keywords = []
        total = await repo.count(db, query=None, scope=scope, escaped=False)
    has_more = len(rows) > params.limit
    rows = rows[: params.limit]
    outs = await messages.messages_out(db, [m for m, _ in rows], actor.id)
    hits = [SearchHit(message=out, score=score) for out, (_, score) in zip(outs, rows, strict=True)]
    hit_channels = {m.channel_id for m, _ in rows}
    return SearchOut(
        channels=[c for c in others if c.id in hit_channels],
        hits=hits,
        keywords=keywords,
        filters=filters,
        limit=params.limit,
        offset=params.offset,
        has_more=has_more,
        total=min(total, repo.TOTAL_CAP),
        total_capped=total > repo.TOTAL_CAP,
    )


# --- top hits for 「AI に聞く」 (docs/AI.md §13) ------------------------------------------------


@dataclass
class TopHits:
    """The best matches of a resolved search: most relevant first (ties: newest first)."""

    messages: list[Message]
    # What PGroonga matched on (for the excerpts).
    keywords: list[str]
    # Matches in the conversations left out (`leave_out`), counted to TOTAL_CAP.
    left_out: int = 0


async def _unlimit_time(db: AsyncSession) -> None:
    """Undoes _limit_time for the rest of the transaction (the caller goes on writing)."""
    await db.execute(text("SET LOCAL enable_seqscan TO DEFAULT"))
    await db.execute(text("SET LOCAL statement_timeout TO DEFAULT"))


async def top_hits(
    db: AsyncSession,
    resolved: Resolved,
    *,
    words: str,
    limit: int,
    leave_out: Collection[uuid.UUID] = (),
    timeout_ms: int | None = None,
    gate: asyncio.Semaphore | None = None,
) -> TopHits:
    """The `limit` best matches of `words` (Groonga query syntax) within `resolved`, with the
    search's own rules, indexes, time limit and gate. Without words, the newest messages the
    modifiers select. The conversations in `leave_out` are not searched; how many of their
    messages would have matched is counted instead. Unresolved modifiers find nothing, as in the
    search. Afterwards the transaction runs without the search's limits again."""
    if resolved.filters.unresolved or (not words and not resolved.has_conditions):
        return TopHits(messages=[], keywords=[])
    excluded = set(leave_out)
    inside = replace(
        resolved.scope, channel_ids=[c for c in resolved.scope.channel_ids if c not in excluded]
    )
    outside = replace(
        resolved.scope, channel_ids=[c for c in resolved.scope.channel_ids if c in excluded]
    )

    async def find(escaped: bool) -> TopHits:
        if not words:
            found = await repo.list_filtered(db, scope=inside, limit=limit, offset=0)
            left = await repo.count(db, query=None, scope=outside, escaped=False)
            return TopHits(messages=found, keywords=[], left_out=left)
        rows = await repo.search_messages(
            db, query=words, scope=inside, sort="relevance", limit=limit, offset=0, escaped=escaped
        )
        keywords = await repo.extract_keywords(db, words, escaped=escaped)
        left = await repo.count(db, query=words, scope=outside, escaped=escaped)
        return TopHits(messages=[m for m, _ in rows], keywords=keywords, left_out=left)

    async def in_time() -> TopHits:
        await _limit_time(db, timeout_ms)
        try:
            return await find(False)
        except DBAPIError as exc:
            if _cancelled(exc):
                raise
            log.info("AI search query fell back to escaped form: %s", exc.orig)
            await db.rollback()
            await _limit_time(db, timeout_ms)
            return await find(True)

    found = await _gated(
        lambda: _in_time(db, in_time, timeout_ms), timeout_ms=timeout_ms, gate=gate
    )
    await _unlimit_time(db)
    return found


@dataclass
class TopDocs:
    """The best wiki pages and drive files for 「AI に聞く」 (docs/AI.md §17.1), most relevant
    first, as the asker can read them now."""

    pages: list[WikiPage] = field(default_factory=list)
    # Those of `pages` the whole workspace may view (the others count as private).
    open_pages: set[uuid.UUID] = field(default_factory=set)
    # The files with their paths (the location's name, then the folders above each).
    files: list[DriveSearchHitOut] = field(default_factory=list)
    # The asker's readable locations every member but a guest can read too.
    open_locations: set[uuid.UUID] = field(default_factory=set)
    # Each file's text around the first keyword (files with a text read only).
    windows: dict[uuid.UUID, repo.TextWindow] = field(default_factory=dict)
    keywords: list[str] = field(default_factory=list)
    # Private pages and files that matched but were left out (`private=False`), to TOTAL_CAP.
    left_out: int = 0


async def top_docs(
    db: AsyncSession,
    actor: User,
    *,
    words: str,
    pages: int,
    files: int,
    private: bool,
    text_before: int,
    text_width: int,
    timeout_ms: int | None = None,
    gate: asyncio.Semaphore | None = None,
) -> TopDocs:
    """The `pages` best pages (title, body, properties: GET /search/pages' query and access) and
    the `files` best drive files (name and text: GET /search/drive?content=true's query, in the
    drives the actor reads) for `words` (Groonga query syntax, quoted words joined with OR: never
    rejected, so there is no escaped retry and no rollback, and `actor` stays loaded). Without
    `private`, only what the whole workspace (guests aside) can read is searched; the rest is
    counted. The search's gate and time limit; afterwards the transaction runs without them."""
    if not words:
        return TopDocs()

    async def find() -> TopDocs:
        await _limit_time(db, timeout_ms)
        scope = repo.PageScope(actor=actor, everyone=None if private else True)
        found_pages = [
            page
            for page, _ in await repo.search_pages(
                db, query=words, scope=scope, sort="relevance", limit=pages, offset=0, escaped=False
            )
        ]
        left = 0
        if not private:
            left += await repo.count_pages(
                db, query=words, scope=replace(scope, everyone=False), escaped=False
            )
        readable = await drive.readable_location_ids(db, actor)
        open_locations = await drive.open_location_ids(db, readable)
        inside = readable if private else [loc for loc in readable if loc in open_locations]
        rows = await repo.search_drive(
            db,
            query=words,
            location_ids=inside,
            kind="file",
            limit=files,
            offset=0,
            content=True,
            escaped=False,
        )
        if not private:
            left += await repo.count_drive(
                db,
                query=words,
                location_ids=[loc for loc in readable if loc not in open_locations],
                kind="file",
                content=True,
                escaped=False,
            )
        keywords = await repo.extract_keywords(db, words, escaped=False)
        windows = await repo.drive_text_windows(
            db,
            [row.item.id for row in rows],
            [fold_keyword(k) for k in keywords if k.strip()],
            before=text_before,
            width=text_width,
        )
        return TopDocs(
            pages=found_pages,
            open_pages=await wiki_access.open_to_everyone(db, [p.id for p in found_pages]),
            files=await drive.search_hits(db, actor, [row.item for row in rows]),
            open_locations=open_locations,
            windows=windows,
            keywords=keywords,
            left_out=left,
        )

    found = await _gated(lambda: _in_time(db, find, timeout_ms), timeout_ms=timeout_ms, gate=gate)
    await _unlimit_time(db)
    return found


# --- canvases (M42, CANVAS.md §4.8) ---------------------------------------------------------------


async def search_canvases(
    db: AsyncSession,
    actor: User,
    params: CanvasSearchQuery,
    *,
    timeout_ms: int | None = None,
    gate: asyncio.Semaphore | None = None,
) -> CanvasSearchOut:
    """GET /search/canvases: the live canvases of the conversations the caller belongs to (a
    canvas is read by members only, guests included, CANVAS.md §4.7: public channels the caller
    has not joined are not searched, unlike messages)."""

    async def run() -> CanvasSearchOut:
        return await _in_time(
            db, lambda: _search_canvases_in_time(db, actor, params, timeout_ms), timeout_ms
        )

    return await _gated(run, timeout_ms=timeout_ms, gate=gate)


async def _search_canvases_in_time(
    db: AsyncSession, actor: User, params: CanvasSearchQuery, timeout_ms: int | None
) -> CanvasSearchOut:
    await _limit_time(db, timeout_ms)
    mine = await channels.list_channels(db, actor, include_public=False)
    if params.channel_id is not None:
        await channels.require_member(db, actor.id, params.channel_id)
        channel_ids = [params.channel_id]
    else:
        channel_ids = [uuid.UUID(str(c.id)) for c in mine]

    parsed = parse_query(params.q, tz_offset_minutes=params.tz_offset_minutes)
    filters = SearchFilters(
        text=parsed.text,
        after=max_dt(params.after, parsed.after),
        before=min_dt(params.before, parsed.before),
        unresolved=list(parsed.unresolved),
    )
    # has: / is: are about messages: said back as not understood rather than ignored.
    filters.unresolved.extend(f"has:{flag}" for flag in parsed.has)
    if parsed.is_thread:
        filters.unresolved.append("is:thread")
    if parsed.is_times:
        filters.unresolved.append("is:times")
    from_user_id = params.from_user_id
    for username in parsed.from_users:
        user = await users_repo.get_by_username(db, username)
        if user is None:
            filters.unresolved.append(f"from:@{username}")
        else:
            filters.from_username = user.username
            from_user_id = uuid.UUID(str(user.id))
    for name in parsed.in_channels:
        match = next((c for c in mine if (c.name or "").lower() == name.lower()), None)
        if match is None:
            filters.unresolved.append(f"in:#{name}")
        else:
            filters.in_channel = match.name
            channel_ids = [uuid.UUID(str(match.id))]
    structured = bool(params.channel_id or params.from_user_id or params.after or params.before)
    if not parsed.text and not parsed.has_modifiers and not structured and not filters.unresolved:
        raise bad_request("empty_query", "Enter words to search or a modifier such as from:@name")

    empty = CanvasSearchOut(
        hits=[],
        keywords=[],
        filters=filters,
        limit=params.limit,
        offset=params.offset,
        has_more=False,
    )
    if filters.unresolved:
        return empty

    scope = repo.CanvasScope(
        channel_ids=channel_ids,
        from_user_id=from_user_id,
        after=filters.after,
        before=filters.before,
    )
    keywords: list[str] = []
    if parsed.text:

        async def ranked(escaped: bool) -> tuple[list[tuple[Canvas, float]], list[str], int]:
            rows = await repo.search_canvases(
                db,
                query=parsed.text,
                scope=scope,
                sort=params.sort,
                limit=params.limit + 1,
                offset=params.offset,
                escaped=escaped,
            )
            words = await repo.extract_keywords(db, parsed.text, escaped=escaped)
            total = await repo.count_canvases(db, query=parsed.text, scope=scope, escaped=escaped)
            return rows, words, total

        try:
            rows, keywords, total = await ranked(False)
        except DBAPIError as exc:
            if _cancelled(exc):
                raise
            log.info("canvas search query fell back to escaped form: %s", exc.orig)
            await db.rollback()
            await _limit_time(db, timeout_ms)
            rows, keywords, total = await ranked(True)
    else:
        rows = [
            (c, 0.0)
            for c in await repo.list_canvases(
                db, scope=scope, limit=params.limit + 1, offset=params.offset
            )
        ]
        total = await repo.count_canvases(db, query=None, scope=scope, escaped=False)
    has_more = len(rows) > params.limit
    rows = rows[: params.limit]
    # The excerpts after the LIMIT: only for the page returned (CANVAS.md §7).
    hits = [
        CanvasSearchHit(
            canvas=to_canvas_meta(canvas),
            snippet=make_snippet(doc_blocks.reading_text(canvas.body), keywords),
            score=score,
        )
        for canvas, score in rows
    ]
    return CanvasSearchOut(
        hits=hits,
        keywords=keywords,
        filters=filters,
        limit=params.limit,
        offset=params.offset,
        has_more=has_more,
        total=min(total, repo.TOTAL_CAP),
        total_capped=total > repo.TOTAL_CAP,
    )


# --- wiki pages (M120, docs/WIKI.md §8.1) ---------------------------------------------------------


async def search_pages(
    db: AsyncSession,
    actor: User,
    params: PageSearchQuery,
    *,
    timeout_ms: int | None = None,
    gate: asyncio.Semaphore | None = None,
) -> PageSearchOut:
    """GET /search/pages: live pages the caller can read (the effective access, in the query
    itself) whose title, body or properties match."""

    async def run() -> PageSearchOut:
        return await _in_time(
            db, lambda: _search_pages_in_time(db, actor, params, timeout_ms), timeout_ms
        )

    return await _gated(run, timeout_ms=timeout_ms, gate=gate)


async def _search_pages_in_time(
    db: AsyncSession, actor: User, params: PageSearchQuery, timeout_ms: int | None
) -> PageSearchOut:
    await _limit_time(db, timeout_ms)
    parsed = parse_query(params.q, tz_offset_minutes=params.tz_offset_minutes)
    filters = SearchFilters(
        text=parsed.text,
        after=max_dt(params.after, parsed.after),
        before=min_dt(params.before, parsed.before),
        unresolved=list(parsed.unresolved),
    )
    filters.unresolved.extend(f"has:{flag}" for flag in parsed.has)
    if parsed.is_thread:
        filters.unresolved.append("is:thread")
    if parsed.is_times:
        filters.unresolved.append("is:times")
    from_user_id = params.from_user_id
    for username in parsed.from_users:
        user = await users_repo.get_by_username(db, username)
        if user is None:
            filters.unresolved.append(f"from:@{username}")
        else:
            filters.from_username = user.username
            from_user_id = uuid.UUID(str(user.id))
    in_page = params.in_page
    if in_page is not None and not await wiki.can_read(db, actor, in_page):
        # A page the caller cannot read narrows to nothing, said back like an unknown name.
        filters.unresolved.append("in_page")
    for title in parsed.in_channels:
        found = await wiki.find_by_title(db, actor, title)
        if found is None:
            filters.unresolved.append(f"in:{title}")
        else:
            filters.in_page = found.title
            in_page = found.id
    structured = bool(params.in_page or params.from_user_id or params.after or params.before)
    if not parsed.text and not parsed.has_modifiers and not structured and not filters.unresolved:
        raise bad_request("empty_query", "Enter words to search or a modifier such as from:@name")
    empty = PageSearchOut(
        hits=[],
        keywords=[],
        filters=filters,
        limit=params.limit,
        offset=params.offset,
        has_more=False,
    )
    if filters.unresolved:
        return empty
    scope = repo.PageScope(
        actor=actor,
        in_page=in_page,
        from_user_id=from_user_id,
        after=filters.after,
        before=filters.before,
        kind=params.kind,
    )
    keywords: list[str] = []
    if parsed.text:

        async def ranked(escaped: bool) -> tuple[list[tuple[WikiPage, float]], list[str], int]:
            rows = await repo.search_pages(
                db,
                query=parsed.text,
                scope=scope,
                sort=params.sort,
                limit=params.limit + 1,
                offset=params.offset,
                escaped=escaped,
            )
            words = await repo.extract_keywords(db, parsed.text, escaped=escaped)
            total = await repo.count_pages(db, query=parsed.text, scope=scope, escaped=escaped)
            return rows, words, total

        try:
            rows, keywords, total = await ranked(False)
        except DBAPIError as exc:
            if _cancelled(exc):
                raise
            log.info("page search query fell back to escaped form: %s", exc.orig)
            await db.rollback()
            await _limit_time(db, timeout_ms)
            rows, keywords, total = await ranked(True)
    else:
        rows = [
            (p, 0.0)
            for p in await repo.list_pages(
                db, scope=scope, limit=params.limit + 1, offset=params.offset
            )
        ]
        total = await repo.count_pages(db, query=None, scope=scope, escaped=False)
    has_more = len(rows) > params.limit
    rows = rows[: params.limit]
    items = await wiki.items_for(db, actor, [p for p, _ in rows])
    hits = [
        PageSearchHit(
            page=items[page.id],
            snippet=make_snippet(doc_blocks.reading_text(page.body), keywords),
            score=score,
        )
        for page, score in rows
        if page.id in items
    ]
    return PageSearchOut(
        hits=hits,
        keywords=keywords,
        filters=filters,
        limit=params.limit,
        offset=params.offset,
        has_more=has_more,
        total=min(total, repo.TOTAL_CAP),
        total_capped=total > repo.TOTAL_CAP,
    )


async def _run(
    db: AsyncSession, query: str, scope: repo.Scope, params: SearchQuery, *, escaped: bool
) -> tuple[list[tuple[Message, float]], list[str], int]:
    rows = await repo.search_messages(
        db,
        query=query,
        scope=scope,
        sort=params.sort,
        limit=params.limit + 1,
        offset=params.offset,
        escaped=escaped,
    )
    keywords = await repo.extract_keywords(db, query, escaped=escaped)
    total = await repo.count(db, query=query, scope=scope, escaped=escaped)
    return [(m, s) for m, s in rows], keywords, total


# --- drive file names (phase D2, docs/DRIVE.md §12) -----------------------------------------------

DRIVE_MAX_OFFSET = 10_000


def _drive_offset(cursor: str | None) -> int:
    if cursor is None:
        return 0
    try:
        value = int(cursor)
    except ValueError as exc:
        raise bad_request("invalid_cursor", "Malformed cursor") from exc
    if not 0 <= value <= DRIVE_MAX_OFFSET:
        raise bad_request("invalid_cursor", "Malformed cursor")
    return value


# §29: about this many characters of a file's text before and after the first word found (few
# before: a result's two lines show the word even in a narrow column or on a phone).
DRIVE_SNIPPET_BEFORE = 30
DRIVE_SNIPPET_AFTER = 90


async def search_drive(
    db: AsyncSession,
    actor: User,
    *,
    q: str,
    location_id: uuid.UUID | None,
    kind: str | None,
    cursor: str | None,
    limit: int,
    content: bool = False,
    origin: repo.DriveOrigin = "all",
    timeout_ms: int | None = None,
    gate: asyncio.Semaphore | None = None,
) -> DriveSearchOut:
    """GET /search/drive: file and folder names in the locations the caller can read now (the
    drive's own rule, drive.service.readable_location_ids), never the trash. `location_id` narrows
    to one of them (another one, or one I cannot read, finds nothing). §29 `content`: the text
    inside the files too, with a marked snippet and the page it is on."""
    offset = _drive_offset(cursor)
    words = q.strip()
    if not words:
        return DriveSearchOut(items=[], next_cursor=None)

    async def found() -> DriveSearchOut:
        await _limit_time(db, timeout_ms)
        readable = await drive.readable_location_ids(db, actor)
        if location_id is not None:
            readable = [loc for loc in readable if loc == location_id]
        rows = await repo.search_drive(
            db,
            query=words,
            location_ids=readable,
            kind=kind,
            limit=limit + 1,
            offset=offset,
            content=content,
            origin=origin,
            reader=repo.PostReader(
                user_id=actor.id,
                public=not actor.is_guest and await channels.preview_allowed(db),
            )
            if origin != "all"
            else None,
        )
        more = len(rows) > limit
        rows = rows[:limit]
        hits = await drive.search_hits(db, actor, [row.item for row in rows])
        keywords: list[str] = []
        if content:
            keywords = await repo.extract_keywords(db, words, escaped=True)
            await _add_snippets(db, rows, hits, keywords)
        return DriveSearchOut(
            items=hits,
            next_cursor=str(offset + limit)
            if more and offset + limit <= DRIVE_MAX_OFFSET
            else None,
            keywords=keywords,
        )

    async def run() -> DriveSearchOut:
        return await _in_time(db, found, timeout_ms)

    return await _gated(run, timeout_ms=timeout_ms, gate=gate)


async def _add_snippets(
    db: AsyncSession,
    rows: list[repo.DriveHit],
    hits: list[DriveSearchHitOut],
    keywords: list[str],
) -> None:
    """What matched, and for a match inside a file the text around the first word found (cut
    in the database, marked here) and its page."""
    by_id = {row.item.id: row for row in rows}
    folded = [fold_keyword(k) for k in keywords if k.strip()]
    longest = max((len(k) for k in folded), default=0)
    windows = await repo.drive_text_windows(
        db,
        [row.item.id for row in rows if row.by_text],
        folded,
        before=DRIVE_SNIPPET_BEFORE,
        width=DRIVE_SNIPPET_BEFORE + longest + DRIVE_SNIPPET_AFTER,
    )
    for hit in hits:
        row = by_id.get(hit.item.id)
        if row is None:
            continue
        hit.match = "both" if row.by_name and row.by_text else "content" if row.by_text else "name"
        window = windows.get(hit.item.id)
        if window is None:
            continue
        hit.snippet = [
            DriveSnippetPart(text=part, hit=marked)
            for part, marked in window_snippet(
                window.text,
                cut_before=window.start > 0,
                cut_after=window.start + len(window.text) < window.length,
                keywords=keywords,
            )
        ]
        if window.page_starts:
            at = window.found if window.found is not None else 0
            hit.page = max(1, bisect.bisect_right(window.page_starts, at))
            hit.page_kind = (
                "slide"
                if window.page_unit == "slide"
                else "sheet"
                if window.page_unit == "sheet"
                else "page"
            )
