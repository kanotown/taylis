"""M248 (docs/AI.md §15.15): a scheduled task's posted papers also as rows of a database of the
Docs (docs/WIKI.md §5).

The task names a database (`ai_tasks.database_id`); the papers of each posted run become rows
there, made by the task's maker (`owner_id`, else `created_by`) through the database services, so
the database's rules hold (edit access, the row limit, events, versions). The cells are found by
the properties' names (and types): 題名 (the title), URL, 著者, 掲載先, 掲載, 要点, 研究室との関係,
見つけた times, 投稿, 領域, テーマ (and English names); a database without one of them simply
gets nothing there. 領域 and テーマ hold what the model chose from their options (docs/AI.md
§15.5); a new option is never made from the model's words. The channel's 「#name」 is added to
見つけた times when it is not an option yet (as typing it in a cell would).

A paper already in the database (the same URL, else the same title) gets no second row: the
channel is added to its 見つけた times. J-STAGE's papers are never written (its terms, §15.8).

The rows are kept on the run before the post (`database_rows`) and written after it
(`database_state` pending → done / failed). Every write has an idempotency key from the run, so
the loop may write a pending run again (a crash in between) without doubling anything. A problem
here never fails the post: the run says why (`database_error`).

M250 (docs/AI.md §15.16): a task that does not post (`post_to_channel` false) has only this. Its
run writes the rows while it still holds the run (`write_run`); the papers that went in are then
remembered and the run ends (tasks._store). Nothing went in: the run fails, so the papers may be
picked again.
"""

import logging
import re
import uuid
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import Database
from app.core.errors import AppError, bad_request, forbidden, not_found
from app.core.settings import get_settings
from app.core.time import utcnow
from app.modules.ai import digest
from app.modules.ai import task_repository as task_repo
from app.modules.ai.models import AiTask
from app.modules.ai.papers import JSTAGE, Candidate
from app.modules.channels.models import Channel
from app.modules.users.models import User
from app.modules.wiki import access as wiki_access
from app.modules.wiki import databases
from app.modules.wiki import dbschema as ds
from app.modules.wiki.db_schemas import (
    DatabaseOut,
    OptionIn,
    PropertyOut,
    RowCreate,
    RowPropsUpdate,
    SchemaChange,
    UpdateProperty,
)
from app.modules.wiki.models import WikiPage

log = logging.getLogger(__name__)

NAMESPACE = uuid.UUID("5d0f6a8e-4b27-4c1e-9a3d-2b48f0c7e248")
EDIT = 2  # wiki access rank of edit
# A pending run left this long after its post (the process went down before writing) is written by
# the loop.
STALE_AFTER = timedelta(minutes=2)
# The cells by meaning: the names a property may have (compared by digest.name_key: NFKC, case
# folded, without spaces) and the types it may be. The first property that fits is used.
FIELDS: dict[str, tuple[tuple[str, ...], frozenset[str]]] = {
    "url": (("URL", "リンク", "Link", "DOI"), frozenset({"url"})),
    "authors": (("著者", "Authors", "Author"), frozenset({"text"})),
    "venue": (("掲載先", "雑誌", "Venue", "Journal"), frozenset({"text"})),
    "published": (("掲載", "掲載日", "出版日", "Published", "Date"), frozenset({"text", "date"})),
    "summary": (("要点", "要約", "Summary"), frozenset({"text"})),
    "relation": (("研究室との関係", "関係", "Relevance"), frozenset({"text"})),
    "channel": (
        ("見つけた times", "times", "チャンネル", "Found in", "Channel"),
        frozenset({"multi_select", "select"}),
    ),
    "post": (("投稿", "Post", "Message"), frozenset({"url"})),
    "area": (("領域", "分野", "Area"), frozenset({"select", "multi_select"})),
    "themes": (("テーマ", "Themes", "Theme", "Topics"), frozenset({"multi_select", "select"})),
}
OPTION_COLORS = ("blue", "green", "orange", "purple", "pink", "yellow", "brown", "red", "gray")
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
GONE = "データベースが見つかりません（削除されたか、しごとを作った人が読めなくなりました）"
NOT_EDITABLE = "しごとを作った人がこのデータベースを編集できません"
NO_WRITER = "しごとを作った人がいないか、無効になっています"


class _Problem(Exception):
    """Why nothing can be written (the run's database_error)."""


# --- the task's setting -----------------------------------------------------------------------


def writer_of(task: AiTask) -> uuid.UUID | None:
    """Who makes the rows: the member who made the task, else the administrator who did."""
    return task.owner_id or task.created_by


async def check_target(db: AsyncSession, writer: User, database_id: uuid.UUID) -> WikiPage:
    """A database the task's maker can edit (when it is set or changed): 404
    ai_task_database_not_found (none they can read), 400 ai_task_not_a_database, 403
    ai_task_database_edit_restricted."""
    page = await db.get(WikiPage, database_id)
    rank = await wiki_access.level_of(db, writer, database_id) if page is not None else 0
    if page is None or page.deleted_at is not None or rank < 1:
        raise not_found("ai_task_database_not_found", "No database with this id that you can read")
    if page.kind != "database":
        raise bad_request("ai_task_not_a_database", "This page is not a database")
    if rank < EDIT:
        raise forbidden(
            "ai_task_database_edit_restricted",
            "The task's maker needs edit access to the database",
        )
    return page


async def problem(
    db: AsyncSession, writer_id: uuid.UUID | None, database_id: uuid.UUID | None
) -> str | None:
    """M250: why the task's rows could not be written now (None: they can), before a run of a task
    that only adds to its database spends anything."""
    if database_id is None:
        return GONE
    writer = await db.get(User, writer_id) if writer_id else None
    if writer is None or not writer.is_active:
        return NO_WRITER
    page = await db.get(WikiPage, database_id)
    rank = await wiki_access.level_of(db, writer, database_id) if page is not None else 0
    if page is None or page.deleted_at is not None or page.kind != "database" or rank < 1:
        return GONE
    if rank < EDIT:
        return NOT_EDITABLE
    return None


async def title_for(db: AsyncSession, reader: User | None, database_id: uuid.UUID) -> str | None:
    """The database's title for whoever reads the task (None when they cannot read it; the admin
    API's reader None sees it)."""
    page = await db.get(WikiPage, database_id)
    if page is None or page.deleted_at is not None:
        return None
    if reader is not None and await wiki_access.level_of(db, reader, database_id) < 1:
        return None
    return page.title or "無題"


# --- the cells ---------------------------------------------------------------------------------


def mapping(info: DatabaseOut) -> dict[str, PropertyOut]:
    """The database's properties by meaning (FIELDS), each property used once."""
    used: set[str] = set()
    found: dict[str, PropertyOut] = {}
    for meaning, (names, types) in FIELDS.items():
        keys = {digest.name_key(n) for n in names}
        for prop in info.properties:
            if prop.id in used or prop.type not in types:
                continue
            if digest.name_key(prop.name) in keys:
                found[meaning] = prop
                used.add(prop.id)
                break
    return found


async def categories(
    db: AsyncSession, writer_id: uuid.UUID | None, database_id: uuid.UUID
) -> digest.Categories | None:
    """The options the model classifies the picks with (None: no database it can use, or one
    without 領域 / テーマ options)."""
    writer = await db.get(User, writer_id) if writer_id else None
    if writer is None or not writer.is_active:
        return None
    try:
        info = await databases.get_database(db, writer, database_id)
    except AppError:
        return None
    fields = mapping(info)
    found = digest.Categories(
        areas=tuple(o.name for o in fields["area"].options) if "area" in fields else (),
        themes=tuple(o.name for o in fields["themes"].options) if "themes" in fields else (),
    )
    return found or None


def rows_for(
    answer: digest.Answer, candidates: list[Candidate], language: str
) -> list[dict[str, Any]]:
    """What to write of each posted paper (J-STAGE's: nothing, docs/AI.md §15.8)."""
    rows: list[dict[str, Any]] = []
    for pick in answer.picks:
        c = candidates[pick.index]
        if c.source == JSTAGE:
            continue
        keys = c.keys()
        rows.append(
            {
                "key": keys[0] if keys else "title:" + digest.name_key(c.title)[:120],
                "title": c.title,
                "url": c.url,
                "authors": digest._authors(c.authors, language),
                "venue": c.venue,
                "published": c.published,
                "summary": pick.summary,
                "relation": pick.relation,
                "area": pick.area,
                "themes": list(pick.themes),
            }
        )
    for extra in answer.extras:
        rows.append(
            {
                "key": "url:" + extra.url[:290],
                "title": extra.title,
                "url": extra.url,
                "authors": "",
                "venue": None,
                "published": None,
                "summary": extra.summary,
                "relation": extra.relation,
                "area": extra.area,
                "themes": list(extra.themes),
            }
        )
    return rows


def _option_id(prop: PropertyOut, name: str | None) -> str | None:
    if not name:
        return None
    wanted = digest.name_key(name)
    return next((o.id for o in prop.options if digest.name_key(o.name) == wanted), None)


def _choice(prop: PropertyOut, ids: list[str]) -> str | list[str] | None:
    ids = [i for i in dict.fromkeys(ids) if i]
    if not ids:
        return None
    return ids[0] if prop.type == "select" else ids


def _text(value: object) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    return value.strip()[: ds.MAX_TEXT]


def _cells(
    fields: dict[str, PropertyOut],
    row: dict[str, Any],
    channel_option: str | None,
    post: str | None,
) -> dict[str, Any]:
    cells: dict[str, Any] = {}

    def put(meaning: str, value: Any) -> None:
        prop = fields.get(meaning)
        if prop is not None and value not in (None, "", []):
            cells[prop.id] = value

    url = row.get("url")
    put("url", url if isinstance(url, str) and ds.is_url(url) else None)
    put("authors", _text(row.get("authors")))
    put("venue", _text(row.get("venue")))
    published = _text(row.get("published"))
    if "published" in fields and published:
        if fields["published"].type == "date":
            day = _DAY.match(published) is not None
            put("published", {"start": published, "end": None, "time": False} if day else None)
        else:
            put("published", published)
    put("summary", _text(row.get("summary")))
    put("relation", _text(row.get("relation")))
    if "channel" in fields and channel_option:
        put("channel", _choice(fields["channel"], [channel_option]))
    put("post", post)
    if "area" in fields:
        put("area", _choice(fields["area"], [_option_id(fields["area"], row.get("area")) or ""]))
    if "themes" in fields:
        themes = [_option_id(fields["themes"], t) or "" for t in row.get("themes") or []]
        put("themes", _choice(fields["themes"], themes))
    return cells


async def _existing(
    db: AsyncSession, database_id: uuid.UUID, url_prop: PropertyOut | None, row: dict[str, Any]
) -> WikiPage | None:
    """The row of this paper already there: the same URL, else the same title."""
    live = select(WikiPage).where(
        WikiPage.parent_id == database_id,
        WikiPage.kind == "row",
        WikiPage.deleted_at.is_(None),
        WikiPage.is_template.is_(False),
    )
    url = row.get("url")
    if url_prop is not None and isinstance(url, str) and url:
        hit = (
            await db.execute(live.where(WikiPage.props[url_prop.id].astext == url).limit(1))
        ).scalar_one_or_none()
        if hit is not None:
            return hit
    title = " ".join(str(row.get("title") or "").split())[:200]
    if not title:
        return None
    return (
        await db.execute(live.where(func.lower(WikiPage.title) == title.lower()).limit(1))
    ).scalar_one_or_none()


async def _channel_option(
    db: AsyncSession, writer: User, info: DatabaseOut, label: str
) -> tuple[DatabaseOut, str | None]:
    """The 見つけた times option of the channel, added when it is not there (not on a locked
    database, nor when the property is full)."""
    prop = mapping(info).get("channel")
    if prop is None:
        return info, None
    found = _option_id(prop, label)
    if found is not None or info.locked or len(prop.options) >= ds.MAX_OPTIONS:
        return info, found
    kept = [OptionIn(id=o.id, name=o.name, color=o.color, group=o.group) for o in prop.options]
    color = OPTION_COLORS[len(prop.options) % len(OPTION_COLORS)]
    change = SchemaChange(
        base_schema_version=info.schema_version,
        ops=[
            UpdateProperty(
                op="update",
                id=prop.id,
                options=[*kept, OptionIn(name=label, color=color)],  # type: ignore[arg-type]
            )
        ],
    )
    info = await databases.change_schema(db, writer, info.page_id, change)
    prop = mapping(info).get("channel")
    return info, _option_id(prop, label) if prop is not None else None


@dataclass(frozen=True)
class _Job:
    """What one posted run writes, read once (each step then has its own session: a refusal in
    one row leaves the others and the run untouched)."""

    run_id: uuid.UUID
    database_id: uuid.UUID | None
    writer_id: uuid.UUID | None
    channel_id: uuid.UUID
    tz: str
    message_id: uuid.UUID | None
    rows: list[dict[str, Any]]


async def _prepare(database: Database, job: _Job) -> tuple[dict[str, PropertyOut], str | None]:
    """The database's cells by meaning and the channel's 見つけた times option (added when
    missing), checked as the writer."""
    if job.database_id is None:
        raise _Problem(GONE)
    async with database.session_factory() as db:
        writer = await db.get(User, job.writer_id) if job.writer_id else None
        if writer is None or not writer.is_active:
            raise _Problem(NO_WRITER)
        try:
            info = await databases.get_database(db, writer, job.database_id)
        except AppError as exc:
            raise _Problem(GONE) from exc
        if await wiki_access.level_of(db, writer, job.database_id) < EDIT:
            raise _Problem(NOT_EDITABLE)
        channel = await db.get(Channel, job.channel_id)
        option: str | None = None
        if channel is not None:
            try:
                info, option = await _channel_option(db, writer, info, f"#{channel.name}")
            except AppError as exc:  # the properties changed meanwhile: without the channel
                log.warning("AI task run %s: no channel option (%s)", job.run_id, exc.code)
                await db.rollback()
        await db.commit()
        return mapping(info), option


async def _write_row(
    database: Database,
    job: _Job,
    fields: dict[str, PropertyOut],
    option: str | None,
    post: str | None,
    row: dict[str, Any],
) -> bool:
    """One paper: a new row (True), or the channel added to the row already there (False)."""
    assert job.database_id is not None and job.writer_id is not None
    key = str(row.get("key") or row.get("title"))
    async with database.session_factory() as db:
        writer = await db.get(User, job.writer_id)
        assert writer is not None
        existing = await _existing(db, job.database_id, fields.get("url"), row)
        if existing is not None:
            prop = fields.get("channel")
            if prop is not None and option is not None:
                current = (existing.props or {}).get(prop.id)
                have = current if isinstance(current, list) else [current] if current else []
                if option not in have and not (prop.type == "select" and have):
                    await databases.update_props(
                        db,
                        writer,
                        existing.id,
                        RowPropsUpdate(
                            set={prop.id: _choice(prop, [*have, option])},
                            client_op_id=uuid.uuid5(NAMESPACE, f"{job.run_id}|merge|{existing.id}"),
                        ),
                    )
            await db.commit()
            return False
        relation = _text(row.get("relation"))
        body = None if "relation" in fields or not relation else f"研究室との関係：{relation}"
        await databases.create_row(
            db,
            writer,
            job.database_id,
            RowCreate(
                title=" ".join(str(row.get("title") or "").split())[:200] or "無題",
                props=_cells(fields, row, option, post),
                body=body,
                tz=job.tz,
                client_save_id=uuid.uuid5(NAMESPACE, f"{job.run_id}|row|{key}"),
            ),
        )
        return True


@dataclass
class Written:
    """What one run's rows came to: rows made, existing rows the channel was added to, the keys of
    the papers that went in (either way), and the rows' problems (error codes)."""

    made: int = 0
    merged: int = 0
    keys: set[str] = field(default_factory=set)
    problems: list[str] = field(default_factory=list)


async def _write(database: Database, job: _Job) -> Written:
    """The run's rows into the task's database."""
    fields, option = await _prepare(database, job)
    base = get_settings().public_base_url.strip().rstrip("/")
    post = f"{base}/m/{job.message_id}" if base and job.message_id else None
    out = Written()
    for row in job.rows:
        try:
            if await _write_row(database, job, fields, option, post, row):
                out.made += 1
            else:
                out.merged += 1
            out.keys.add(str(row.get("key") or row.get("title")))
        except AppError as exc:
            out.problems.append(exc.code)
            log.warning("AI task run %s: a database row failed (%s)", job.run_id, exc.code)
    return out


def _rows_error(written: Written) -> str | None:
    if not written.problems:
        return None
    return f"{len(written.problems)} 件を足せませんでした（{written.problems[0]}）"


async def _job(database: Database, run_id: uuid.UUID, *, pending: bool = True) -> _Job | None:
    """The run's rows to write: a posted run's while pending (M248); `pending` False: a run that
    only adds to the database, still under way (M250)."""
    async with database.session_factory() as db:
        run = await task_repo.get_task_run(db, run_id)
        if run is None or (pending and run.database_state != "pending"):
            return None
        task = await task_repo.get_task(db, run.task_id)
        if task is None:
            return _Job(run_id, None, None, uuid.UUID(int=0), "UTC", None, [])
        return _Job(
            run_id=run.id,
            database_id=task.database_id,
            writer_id=writer_of(task),
            channel_id=task.channel_id,
            tz=task.tz,
            message_id=run.message_id,
            rows=list(run.database_rows or []),
        )


async def fill(database: Database, run_id: uuid.UUID) -> None:
    """Write a posted run's rows (database_state pending) and say how it went. Never raises."""
    try:
        job = await _job(database, run_id)
        if job is None:
            return
        state, error = "done", None
        made = merged = 0
        try:
            written = await _write(database, job)
            made, merged, error = written.made, written.merged, _rows_error(written)
        except _Problem as exc:
            state, error = "failed", str(exc)
        except AppError as exc:
            state, error = "failed", f"データベースに足せませんでした（{exc.code}）"
        async with database.session_factory() as db:
            run = await task_repo.get_task_run(db, run_id, for_update=True)
            if run is not None and run.database_state == "pending":
                run.database_state = state
                run.database_added = made
                run.database_merged = merged
                run.database_error = error
                run.database_rows = None
            await db.commit()
    except Exception:
        log.exception("AI task run %s: writing its database rows crashed", run_id)
        await _give_up(database, run_id)


@dataclass
class Outcome:
    """M250: how a run that only adds to its database wrote its rows. `error`: why nothing could be
    written at all (`written` empty then), else how many rows failed (or None)."""

    written: Written
    error: str | None
    failed: bool


async def write_run(database: Database, run_id: uuid.UUID) -> Outcome:
    """M250 (docs/AI.md §15.16): the rows of a run of a task that only adds to its database, written
    while the run is still under way. A database problem is told, not raised; anything else (the
    database server, a bug) is raised, and the run is tried again (the writes are keyed by the
    run: nothing doubles)."""
    job = await _job(database, run_id, pending=False)
    if job is None:
        return Outcome(Written(), None, False)
    try:
        written = await _write(database, job)
    except _Problem as exc:
        return Outcome(Written(), str(exc), True)
    except AppError as exc:
        return Outcome(Written(), f"データベースに足せませんでした（{exc.code}）", True)
    if job.rows and not written.keys:
        return Outcome(written, f"データベースに足せませんでした（{written.problems[0]}）", True)
    return Outcome(written, _rows_error(written), False)


async def _give_up(database: Database, run_id: uuid.UUID) -> None:
    """After a crash: failed (the loop would otherwise try the same thing every few seconds)."""
    try:
        async with database.session_factory() as db:
            run = await task_repo.get_task_run(db, run_id, for_update=True)
            if run is not None and run.database_state == "pending":
                run.database_state = "failed"
                run.database_error = "データベースに足すときに予期しないエラーが起きました"
                run.database_rows = None
                await db.commit()
    except Exception:
        log.exception("AI task run %s: could not mark its database rows failed", run_id)


async def fill_stale(database: Database, *, limit: int = 5) -> int:
    """The loop: posted runs whose rows are still pending a while after the post (the process
    went down in between), written now."""
    async with database.session_factory() as db:
        ids = await task_repo.pending_database_runs(db, utcnow() - STALE_AFTER, limit)
        await db.commit()
    for run_id in ids:
        await fill(database, run_id)
    return len(ids)
