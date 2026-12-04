"""Settings, schedule, runs and the admin API of the Notion sync (M212, docs/NOTION_SYNC.md).

- The settings are one row (`notion_sync`); a missing row reads as the defaults (daily at 04:00
  in the lab's zone, Asia/Tokyo: the app has no workspace time zone; the top level; shared with the
  workspace to edit).
- A run is a row of `notion_sync_runs`. 「今すぐ同期」 writes one (`running`, no lease yet) and
  wakes the loop; the loop also writes one when the schedule's time has come and a token is set.
  One at a time (a unique index on the running row): the loop claims it under a short lease that a
  heartbeat renews while it works, so a run whose process died is closed as failed within minutes
  and the next one goes on from what the pages' remembered versions say.
- The work itself holds a PostgreSQL advisory lock for its whole length; 「Notion の内容で上書き」
  (N14) takes the same lock, so it never runs at the same time as a sync (409
  notion_sync_running), and a sync waits while an overwrite is under way.
- A finished run keeps its counts and items (the last 20 runs are kept), is written to the audit
  log (`wiki.notion_synced`), and a third failure in a row is sent to every administrator as a DM
  from the moderation bot (the admin notices' bot, moderation.notify_admins).
"""

import asyncio
import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, cast

import httpx
from sqlalchemy import delete, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import Database
from app.core.errors import AppError, bad_request, conflict, not_found
from app.core.settings import Settings
from app.core.time import utcnow
from app.modules.attachments.blobstore import BlobStore
from app.modules.audit import service as audit
from app.modules.importer.core import ImportFailed
from app.modules.importer.models import (
    DEFAULT_TIME,
    DEFAULT_TZ,
    ImportRef,
    NotionSync,
    NotionSyncRun,
)
from app.modules.importer.notion_api import (
    NotionClient,
    NotionError,
    NotionUnauthorized,
    NotionUnavailable,
)
from app.modules.importer.notion_import import Options
from app.modules.importer.notion_sync import NotionPageGone, SyncResult
from app.modules.importer.notion_sync import NotionSync as SyncJob
from app.modules.importer.notion_sync_schemas import (
    NotionSyncIn,
    NotionSyncItemOut,
    NotionSyncOut,
    NotionSyncRunOut,
    NotionSyncSchedule,
)
from app.modules.moderation import service as moderation
from app.modules.provider_keys import service as provider_keys
from app.modules.provider_keys.checks import CheckResult
from app.modules.provider_keys.models import NOTION
from app.modules.recurring.schedule import next_run_after
from app.modules.users.models import User
from app.modules.wiki import access
from app.modules.wiki.models import WikiPage

log = logging.getLogger("app.importer.notion")

# N11: a run reads Notion for at most this long; the rest comes with the next run.
CAP_SECONDS = 30 * 60
# The claim of a run, renewed by a heartbeat while it works.
LEASE = timedelta(minutes=5)
HEARTBEAT_SECONDS = 60.0
# A run stopped at the cap goes on this much later (when the schedule is on).
CONTINUE_AFTER = timedelta(minutes=10)
RUNS_KEPT = 20
FAILURES_NOTICE = 3
# pg_try_advisory_lock key of the sync's work and the overwrites (N14).
LOCK_KEY = 0x4E6F74696F6E5379  # "NotionSy"

ERROR_TEXT = {
    "notion_unauthorized": "Notion がトークンを受け付けませんでした（入れ直してください）",
    "notion_unavailable": "Notion に接続できませんでした",
    "notion_sync_not_configured": "Notion のトークンが設定されていません",
    "notion_sync_parent_unavailable": "置き場所のページがありません（ゴミ箱・権限を確かめて）",
    "notion_sync_no_admin": "同期を書き込む管理者がいません",
    "notion_sync_interrupted": "同期が途中で止まりました（サーバの再起動など）",
    "notion_sync_failed": "同期に失敗しました（サーバのログを確かめてください）",
}


@dataclass
class NotionSyncRuntime:
    """What a run works with besides the app's own (tests swap the transport and the clock)."""

    transport: httpx.AsyncBaseTransport | None = None
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    clock: Callable[[], float] = time.monotonic
    cap_seconds: float = CAP_SECONDS
    wake: asyncio.Event = field(default_factory=asyncio.Event)


class _Fail(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@asynccontextmanager
async def exclusive(database: Database) -> AsyncIterator[bool]:
    """The sync's lock (a session advisory lock on a connection of its own, given back when the
    connection goes, a crash included). Yields whether it was taken."""
    async with database.engine.connect() as conn:
        got = bool(await conn.scalar(text("SELECT pg_try_advisory_lock(:k)"), {"k": LOCK_KEY}))
        await conn.commit()
        try:
            yield got
        finally:
            if got:
                await conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": LOCK_KEY})
                await conn.commit()


# --- the schedule ---------------------------------------------------------------------------------


def next_slot(kind: str, at: str | None, tz: str, after: datetime) -> datetime | None:
    """The first time the schedule runs strictly after `after` (None: off)."""
    if kind == "off":
        return None
    if kind == "hourly":
        return after.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    return next_run_after(
        {"kind": "weekly", "weekdays": list(range(7)), "time": at or DEFAULT_TIME}, tz, after
    )


async def _settings_row(db: AsyncSession, *, lock: bool = False) -> NotionSync | None:
    stmt = select(NotionSync).where(NotionSync.singleton.is_(True))
    if lock:
        stmt = stmt.with_for_update()
    return (await db.execute(stmt.execution_options(populate_existing=True))).scalar_one_or_none()


async def _ensure_row(db: AsyncSession) -> NotionSync:
    """The settings row, locked (made with the defaults the first time)."""
    await db.execute(
        pg_insert(NotionSync)
        .values(
            singleton=True,
            next_run_at=next_slot("daily", DEFAULT_TIME, DEFAULT_TZ, utcnow()),
        )
        .on_conflict_do_nothing()
    )
    row = await _settings_row(db, lock=True)
    assert row is not None
    return row


# --- what the admin screen reads ----------------------------------------------------------------


# M220: the run's `dropped` report rides in `notion_sync_runs.items` (JSON, no column of its own):
# one entry of this kind after the items, never shown as an item. M227: the comments' summary
# the same way (before it).
DROPPED_ENTRY = "_dropped"
COMMENTS_ENTRY = "_comments"


def pack_items(
    items: list[dict[str, Any]],
    dropped: list[dict[str, Any]],
    comments: dict[str, int] | None = None,
) -> list[dict[str, Any]]:
    out = list(items)
    if comments is not None:
        out.append({"kind": COMMENTS_ENTRY, "comments": comments})
    if dropped:
        out.append({"kind": DROPPED_ENTRY, "dropped": dropped})
    return out


def unpack_items(raw: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(the items, the dropped report) of a run's JSON."""
    items: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []
    for entry in raw or []:
        if not isinstance(entry, dict):
            continue
        if entry.get("kind") == DROPPED_ENTRY:
            found = entry.get("dropped")
            dropped = [d for d in found if isinstance(d, dict)] if isinstance(found, list) else []
        elif entry.get("kind") != COMMENTS_ENTRY:
            items.append(entry)
    return items, dropped


def comments_of(raw: Any) -> dict[str, Any] | None:
    """M227: the comments' summary of a run's JSON (None: before M227, or none read)."""
    for entry in raw or []:
        if isinstance(entry, dict) and entry.get("kind") == COMMENTS_ENTRY:
            found = entry.get("comments")
            return found if isinstance(found, dict) else None
    return None


def run_out(run: NotionSyncRun) -> NotionSyncRunOut:
    items, dropped = unpack_items(run.items)
    return NotionSyncRunOut.model_validate(
        {
            "id": run.id,
            "trigger": run.trigger,
            "status": run.status,
            "started_at": run.started_at,
            "finished_at": run.finished_at,
            "added": run.added,
            "updated": run.updated,
            "skipped_edited": run.skipped_edited,
            "deleted_in_notion": run.deleted_in_notion,
            "failed": run.failed,
            "incomplete": run.incomplete,
            "items": items,
            "dropped": dropped,
            "comments": comments_of(run.items),
            "error": run.error,
        }
    )


async def _latest_run(db: AsyncSession) -> NotionSyncRun | None:
    return (
        await db.execute(select(NotionSyncRun).order_by(NotionSyncRun.created_at.desc()).limit(1))
    ).scalar_one_or_none()


async def _running(db: AsyncSession) -> NotionSyncRun | None:
    return (
        await db.execute(select(NotionSyncRun).where(NotionSyncRun.status == "running"))
    ).scalar_one_or_none()


async def status(db: AsyncSession, keys: provider_keys.ProviderKeys) -> NotionSyncOut:
    row = await _settings_row(db)
    token = await provider_keys.status_of(db, keys, NOTION)
    parent_title: str | None = None
    if row is not None and row.parent_page_id is not None:
        parent = await db.get(WikiPage, row.parent_page_id)
        parent_title = parent.title if parent is not None else None
    last = await _latest_run(db)
    running = await _running(db)
    kind = row.schedule_kind if row else "daily"
    return NotionSyncOut(
        configured=token.source in ("admin", "file"),
        can_store=keys.can_store,
        token=token,
        workspace_name=row.workspace_name if row else None,
        shared_count=row.shared_count if row else None,
        shared_more=row.shared_more if row else False,
        checked_at=row.checked_at if row else None,
        parent_page_id=row.parent_page_id if row else None,
        parent_title=parent_title,
        root_access=cast(Any, row.root_access if row else "workspace-edit"),
        schedule=NotionSyncSchedule(
            kind=cast(Any, kind),
            time=(row.schedule_time if row else DEFAULT_TIME) if kind == "daily" else None,
        ),
        next_run_at=row.next_run_at if row else None,
        running=running is not None,
        failures=row.failures if row else 0,
        last_run=run_out(last) if last is not None else None,
    )


async def list_runs(db: AsyncSession) -> list[NotionSyncRunOut]:
    runs = (
        await db.execute(
            select(NotionSyncRun).order_by(NotionSyncRun.created_at.desc()).limit(RUNS_KEPT)
        )
    ).scalars()
    return [run_out(r) for r in runs]


async def update_settings(
    db: AsyncSession, keys: provider_keys.ProviderKeys, actor: User, data: NotionSyncIn
) -> NotionSyncOut:
    row = await _ensure_row(db)
    sent = data.model_fields_set
    if "parent_page_id" in sent:
        if data.parent_page_id is None:
            row.parent_page_id = None
        else:
            page = await access.load_page(db, data.parent_page_id)
            rank = await access.level_of(db, actor, data.parent_page_id)
            if page is None or page.is_deleted or rank < access.LEVELS["view"]:
                raise access.page_not_found()
            if page.kind != "page" or rank < access.LEVELS["edit"]:
                raise bad_request(
                    "notion_sync_invalid_parent",
                    "The synced pages go under a page you can edit (not a database or a row)",
                )
            row.parent_page_id = page.id
    if data.root_access is not None:
        row.root_access = data.root_access
    if data.schedule is not None:
        row.schedule_kind = data.schedule.kind
        row.schedule_time = data.schedule.time if data.schedule.kind == "daily" else None
    row.actor_id = actor.id
    row.updated_at = utcnow()
    row.next_run_at = next_slot(row.schedule_kind, row.schedule_time, row.tz, utcnow())
    await audit.record_in_tx(
        db,
        actor_id=actor.id,
        action="wiki.notion_sync_updated",
        target_type="notion_sync",
        target_id=None,
        details={
            "parent_page_id": str(row.parent_page_id) if row.parent_page_id else None,
            "root_access": row.root_access,
            "schedule": row.schedule_kind,
            "time": row.schedule_time,
        },
    )
    await db.commit()
    return await status(db, keys)


async def remember_check(db: AsyncSession, actor: User, result: CheckResult | None) -> None:
    """The token's hook (provider_keys.set_key_hook): what a check found, forgotten when the
    token is replaced or deleted. Setting a token the first time makes the settings row (the
    schedule starts) with the administrator as the sync's author."""
    row = await _ensure_row(db)
    if row.actor_id is None:
        row.actor_id = actor.id
    if result is None:
        row.workspace_name = None
        row.shared_count = None
        row.shared_more = False
        row.checked_at = None
        row.failures = 0
    elif result.ok and result.info is not None:
        name = result.info.get("workspace_name")
        row.workspace_name = name if isinstance(name, str) else None
        count = result.info.get("shared_count")
        row.shared_count = count if isinstance(count, int) else None
        row.shared_more = result.info.get("shared_more") is True
        row.checked_at = utcnow()


# --- runs ---------------------------------------------------------------------------------------


async def _configured(db: AsyncSession, keys: provider_keys.ProviderKeys) -> bool:
    return (await provider_keys.status_of(db, keys, NOTION)).source in ("admin", "file")


async def request_run(
    database: Database,
    db: AsyncSession,
    keys: provider_keys.ProviderKeys,
    runtime: NotionSyncRuntime,
    actor: User,
) -> NotionSyncRunOut:
    """「今すぐ同期」: a run the loop starts within seconds."""
    if not await _configured(db, keys):
        raise conflict("notion_sync_not_configured", "No Notion token is set")
    notices = await _close_stale(db, utcnow())
    await db.commit()
    await _send_notices(database, notices)
    if await _running(db) is not None:
        raise conflict("notion_sync_running", "A Notion sync is already running")
    run = NotionSyncRun(trigger="manual", status="running", requested_by=actor.id, items=[])
    db.add(run)
    try:
        await db.commit()
    except IntegrityError as exc:  # another request wrote one at the same moment
        await db.rollback()
        raise conflict("notion_sync_running", "A Notion sync is already running") from exc
    runtime.wake.set()
    return run_out(run)


async def plan_due(db: AsyncSession, keys: provider_keys.ProviderKeys) -> bool:
    """The schedule (N11): a run when its time has come and a token is set (else the time
    moves on, nothing fails). Returns whether a run was written."""
    now = utcnow()
    row = await _settings_row(db, lock=True)
    if row is None:
        await db.commit()
        return False
    if row.next_run_at is None:
        if row.schedule_kind != "off":
            row.next_run_at = next_slot(row.schedule_kind, row.schedule_time, row.tz, now)
        await db.commit()
        return False
    if row.next_run_at > now:
        await db.commit()
        return False
    row.next_run_at = next_slot(row.schedule_kind, row.schedule_time, row.tz, now)
    planned = False
    if await _configured(db, keys) and await _running(db) is None:
        db.add(NotionSyncRun(trigger="schedule", status="running", items=[]))
        planned = True
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        return False
    return planned


Notice = tuple[uuid.UUID, str, uuid.UUID | None]  # (run, error, the sync's administrator)


async def _close_stale(db: AsyncSession, now: datetime) -> list[Notice]:
    """A running run whose lease ran out: its process died. Closed as failed. Returns the
    notices to send after the commit."""
    notices: list[Notice] = []
    stale = (
        await db.execute(
            select(NotionSyncRun).where(
                NotionSyncRun.status == "running",
                NotionSyncRun.locked_until.is_not(None),
                NotionSyncRun.locked_until < now,
            )
        )
    ).scalars()
    for run in stale:
        run.status = "failed"
        run.error = "notion_sync_interrupted"
        run.finished_at = now
        run.locked_until = None
        notices += await _count_failure(db, run)
    await db.flush()
    return notices


async def _claim(database: Database) -> tuple[uuid.UUID, int] | None:
    now = utcnow()
    async with database.session_factory() as db:
        run = (
            await db.execute(
                select(NotionSyncRun)
                .where(NotionSyncRun.status == "running", NotionSyncRun.locked_until.is_(None))
                .with_for_update(skip_locked=True)
            )
        ).scalar_one_or_none()
        claimed: tuple[uuid.UUID, int] | None = None
        if run is not None:
            run.locked_until = now + LEASE
            run.started_at = now
            run.attempts += 1
            claimed = (run.id, run.attempts)
        await db.commit()
    return claimed


async def _heartbeat(database: Database, run_id: uuid.UUID, generation: int) -> None:
    while True:
        await asyncio.sleep(HEARTBEAT_SECONDS)
        async with database.session_factory() as db:
            await db.execute(
                update(NotionSyncRun)
                .where(
                    NotionSyncRun.id == run_id,
                    NotionSyncRun.status == "running",
                    NotionSyncRun.attempts == generation,
                )
                .values(locked_until=utcnow() + LEASE)
            )
            await db.commit()


async def _actor(db: AsyncSession, candidates: list[uuid.UUID | None]) -> User | None:
    """The author of what the run writes: who asked for it, else who last set the sync up, else
    the first active administrator."""
    for uid in candidates:
        if uid is None:
            continue
        user = await db.get(User, uid)
        if user is not None and user.is_admin and user.is_active:
            return user
    return (
        await db.execute(
            select(User)
            .where(User.role == "admin", User.deactivated_at.is_(None))
            .order_by(User.username)
            .limit(1)
        )
    ).scalar_one_or_none()


def _options(row: NotionSync | None, *, parent: bool = True) -> Options:
    return Options(
        parent_id=row.parent_page_id if row is not None and parent else None,
        access=row.root_access if row is not None else "workspace-edit",
        timezone=row.tz if row is not None else DEFAULT_TZ,
    )


async def _sync(
    database: Database,
    keys: provider_keys.ProviderKeys,
    blobs: BlobStore,
    settings: Settings,
    runtime: NotionSyncRuntime,
    run_id: uuid.UUID,
) -> SyncResult:
    token = await keys.resolve(NOTION)
    if token is None:
        raise _Fail("notion_sync_not_configured")
    async with database.session_factory() as db:
        row = await _settings_row(db)
        run = await db.get(NotionSyncRun, run_id)
        actor = await _actor(db, [run.requested_by if run else None, row.actor_id if row else None])
        if actor is None:
            raise _Fail("notion_sync_no_admin")
        await db.commit()
        async with NotionClient(
            token, transport=runtime.transport, sleep=runtime.sleep, clock=runtime.clock
        ) as client:
            job = SyncJob(
                db,
                client=client,
                actor=actor,
                blobs=blobs,
                settings=settings,
                options=_options(row),
                clock=runtime.clock,
                deadline=runtime.clock() + runtime.cap_seconds,
            )
            try:
                return await job.run()
            except ImportFailed as exc:
                raise _Fail("notion_sync_parent_unavailable") from exc


async def _count_failure(db: AsyncSession, run: NotionSyncRun) -> list[Notice]:
    """One more failure in a row; at the third, the administrators are told (N12)."""
    row = await _ensure_row(db)
    row.failures += 1
    if row.failures != FAILURES_NOTICE:
        return []
    return [(run.id, run.error or "notion_sync_failed", row.actor_id or run.requested_by)]


async def _send_notices(database: Database, notices: list[Notice]) -> None:
    """A DM from the moderation bot (the admin notices' bot) to every administrator; after the
    commit of what caused it (it opens conversations and posts on its own)."""
    for run_id, error, actor_id in notices:
        async with database.session_factory() as db:
            if actor_id is None:
                admin = await _actor(db, [])
                actor_id = admin.id if admin is not None else None
            if actor_id is None:
                continue
            text_ = (
                f"⚠️ Notion からの同期が {FAILURES_NOTICE} 回続けて失敗しました。\n"
                f"理由: {ERROR_TEXT.get(error, error)}\n"
                "「管理」→「ドキュメント」→「Notion から同期」で確かめてください。"
            )
            key = f"notion-sync-failed/{run_id}"
            await moderation.notify_admins(
                db, actor_id=actor_id, key=key, text=text_, excluding=None
            )


async def _trim(db: AsyncSession) -> None:
    keep = (
        select(NotionSyncRun.id)
        .order_by(NotionSyncRun.created_at.desc())
        .limit(RUNS_KEPT)
        .scalar_subquery()
    )
    await db.execute(
        delete(NotionSyncRun).where(
            NotionSyncRun.status != "running", NotionSyncRun.id.not_in(keep)
        )
    )


async def _end(
    database: Database,
    run_id: uuid.UUID,
    generation: int,
    *,
    result: SyncResult | None = None,
    error: str | None = None,
) -> None:
    notices: list[Notice] = []
    async with database.session_factory() as db:
        run = await db.get(NotionSyncRun, run_id, with_for_update=True)
        if run is None or run.status != "running" or run.attempts != generation:
            await db.commit()
            return
        now = utcnow()
        run.finished_at = now
        run.locked_until = None
        if result is not None:
            run.status = "done"
            run.added = result.added
            run.updated = result.updated
            run.skipped_edited = result.skipped_edited
            run.deleted_in_notion = result.deleted_in_notion
            run.failed = result.failed
            run.incomplete = result.incomplete
            run.items = pack_items(result.items, result.dropped, result.comments)
            row = await _ensure_row(db)
            row.failures = 0
            if result.workspace_name:
                row.workspace_name = result.workspace_name
                row.shared_count = min(result.shared_count, 100)
                row.shared_more = result.shared_count > 100
            if result.incomplete and row.schedule_kind != "off":
                soon = now + CONTINUE_AFTER
                row.next_run_at = min(row.next_run_at or soon, soon)
        else:
            run.status = "failed"
            run.error = error or "notion_sync_failed"
            notices = await _count_failure(db, run)
        await audit.record_in_tx(
            db,
            actor_id=run.requested_by,
            action="wiki.notion_synced",
            target_type="notion_sync_run",
            target_id=run.id,
            details={
                "trigger": run.trigger,
                "status": run.status,
                "added": run.added,
                "updated": run.updated,
                "skipped_edited": run.skipped_edited,
                "deleted_in_notion": run.deleted_in_notion,
                "failed": run.failed,
                "incomplete": run.incomplete,
                "comments": comments_of(run.items),
                "error": run.error,
            },
        )
        await db.flush()
        await _trim(db)
        await db.commit()
    await _send_notices(database, notices)


async def execute(
    database: Database,
    keys: provider_keys.ProviderKeys,
    blobs: BlobStore,
    settings: Settings,
    runtime: NotionSyncRuntime,
    run_id: uuid.UUID,
    generation: int,
) -> bool:
    """Carries out a claimed run; False when it gave the run back (an overwrite holds the lock)."""
    async with exclusive(database) as got:
        if not got:  # an overwrite (N14) is under way: the run waits for the next round
            async with database.session_factory() as db:
                await db.execute(
                    update(NotionSyncRun)
                    .where(NotionSyncRun.id == run_id, NotionSyncRun.attempts == generation)
                    .values(locked_until=None)
                )
                await db.commit()
            return False
        beat = asyncio.create_task(_heartbeat(database, run_id, generation))
        try:
            result = await _sync(database, keys, blobs, settings, runtime, run_id)
        except _Fail as exc:
            await _end(database, run_id, generation, error=exc.code)
        except NotionUnauthorized:
            await _end(database, run_id, generation, error="notion_unauthorized")
        except NotionError as exc:
            log.warning("Notion sync run %s: Notion %s %s", run_id, exc.status, exc.code)
            await _end(database, run_id, generation, error="notion_unavailable")
        except Exception:
            log.exception("Notion sync run %s failed", run_id)
            await _end(database, run_id, generation, error="notion_sync_failed")
        else:
            await _end(database, run_id, generation, result=result)
            log.info(
                "Notion sync run %s: +%d ~%d edited %d gone %d failed %d (%d requests)%s",
                run_id,
                result.added,
                result.updated,
                result.skipped_edited,
                result.deleted_in_notion,
                result.failed,
                result.requests,
                "; dropped " + ", ".join(f"{d['kind']} {d['count']}" for d in result.dropped[:10])
                if result.dropped
                else "",
            )
            if result.comments is not None:
                log.info("Notion sync run %s: comments %s", run_id, result.comments)
        finally:
            beat.cancel()
    return True


async def process_due(
    database: Database,
    keys: provider_keys.ProviderKeys,
    blobs: BlobStore,
    settings: Settings,
    runtime: NotionSyncRuntime,
) -> int:
    """The loop's round: the schedule, then one waiting run. Returns how many it carried out."""
    async with database.session_factory() as db:
        notices = await _close_stale(db, utcnow())
        await db.commit()
    await _send_notices(database, notices)
    async with database.session_factory() as db:
        await plan_due(db, keys)
    claimed = await _claim(database)
    if claimed is None:
        return 0
    return int(await execute(database, keys, blobs, settings, runtime, *claimed))


# --- N14: 「Notion の内容で上書き」 ---------------------------------------------------------------


async def overwrite(
    database: Database,
    keys: provider_keys.ProviderKeys,
    blobs: BlobStore,
    settings: Settings,
    runtime: NotionSyncRuntime,
    actor: User,
    page_id: uuid.UUID,
) -> NotionSyncItemOut:
    """A page or row the sync left (edited in Taylis) read from Notion now and written as a new
    version of kind import; the Taylis edits stay in its history. Takes the sync's lock."""
    async with database.session_factory() as db:
        ref = (
            (
                await db.execute(
                    select(ImportRef).where(
                        ImportRef.source == "notion",
                        ImportRef.kind == "page",
                        ImportRef.target_id == page_id,
                    )
                )
            )
            .scalars()
            .first()
        )
        page = await db.get(WikiPage, page_id)
        if ref is None or ":" in ref.source_id or page is None:
            raise not_found("notion_ref_not_found", "This page did not come from Notion")
        if page.is_deleted:
            raise conflict("notion_overwrite_in_trash", "The page is in the trash")
        if not await _configured(db, keys):
            raise conflict("notion_sync_not_configured", "No Notion token is set")
        row = await _settings_row(db)
        nid = ref.source_id
        await db.commit()
    token = await keys.resolve(NOTION)
    if token is None:
        raise conflict("notion_sync_not_configured", "No Notion token is set")
    async with exclusive(database) as got:
        if not got:
            raise conflict("notion_sync_running", "A Notion sync is running; try again after it")
        async with database.session_factory() as db:
            me = await db.get(User, actor.id)
            assert me is not None
            async with NotionClient(
                token, transport=runtime.transport, sleep=runtime.sleep, clock=runtime.clock
            ) as client:
                job = SyncJob(
                    db,
                    client=client,
                    actor=me,
                    blobs=blobs,
                    settings=settings,
                    options=_options(row, parent=False),
                    clock=runtime.clock,
                    only=nid,
                )
                try:
                    result = await job.run()
                except NotionUnauthorized as exc:
                    raise conflict("notion_unauthorized", "Notion refused the token") from exc
                except NotionPageGone as exc:
                    raise conflict(
                        "notion_page_gone",
                        "The page is no longer in Notion (deleted, archived or not shared)",
                        details={"reason": exc.reason},
                    ) from exc
                except NotionUnavailable as exc:
                    raise AppError(
                        503, "notion_unavailable", "Notion could not be reached"
                    ) from exc
            item = next(
                (i for i in result.items if i["notion_id"] == nid and i["kind"] != "file"),
                {
                    "kind": page.kind,
                    "title": page.title,
                    "notion_id": nid,
                    "page_id": str(page_id),
                    "result": "updated",
                    "reason": None,
                },
            )
            if item["result"] == "updated":
                item = {**item, "reason": "overwritten"}
            await audit.record_in_tx(
                db,
                actor_id=actor.id,
                action="wiki.notion_overwritten",
                target_type="wiki_page",
                target_id=page_id,
                details={"notion_id": nid, "result": item["result"]},
            )
            await _mark_in_last_run(db, page_id, item)
            await db.commit()
    return NotionSyncItemOut.model_validate(item)


async def _mark_in_last_run(db: AsyncSession, page_id: uuid.UUID, item: dict[str, Any]) -> None:
    """The report of the last run that listed the page shows the overwrite."""
    runs = (
        await db.execute(
            select(NotionSyncRun)
            .where(NotionSyncRun.status != "running")
            .order_by(NotionSyncRun.created_at.desc())
            .limit(RUNS_KEPT)
            .with_for_update()
        )
    ).scalars()
    for run in runs:
        items = list(run.items or [])
        changed = False
        for n, entry in enumerate(items):
            if entry.get("page_id") == str(page_id) and entry.get("result") == "skipped_edited":
                items[n] = {**entry, "result": item["result"], "reason": item["reason"]}
                changed = True
        if changed:
            run.items = items
            if item["result"] == "updated":
                run.skipped_edited = max(run.skipped_edited - 1, 0)
                run.updated += 1
            return
