"""SQL of the AI bots' scheduled tasks (docs/AI.md §15): ai_tasks, ai_task_runs, ai_task_items."""

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.ids import uuid7
from app.modules.ai.models import AiRun, AiTask, AiTaskItem, AiTaskRun


async def get_task(
    db: AsyncSession, task_id: uuid.UUID, *, for_update: bool = False
) -> AiTask | None:
    stmt = select(AiTask).where(AiTask.id == task_id).execution_options(populate_existing=True)
    if for_update:
        stmt = stmt.with_for_update()
    return (await db.execute(stmt)).scalar_one_or_none()


PAPER_DIGEST = "paper_digest"
JOB = "job"


async def list_tasks(
    db: AsyncSession, agent_id: uuid.UUID, *, kind: str | None = PAPER_DIGEST
) -> list[AiTask]:
    """A bot's tasks of `kind` (M252: None = every kind, jobs too)."""
    stmt = select(AiTask).where(AiTask.agent_id == agent_id)
    if kind is not None:
        stmt = stmt.where(AiTask.kind == kind)
    stmt = stmt.order_by(AiTask.created_at, AiTask.id).execution_options(populate_existing=True)
    return list((await db.execute(stmt)).scalars().all())


async def count_tasks(db: AsyncSession, agent_id: uuid.UUID) -> int:
    """A bot's paper digests (at most 20; M252's jobs are counted per person instead)."""
    stmt = (
        select(func.count())
        .select_from(AiTask)
        .where(AiTask.agent_id == agent_id, AiTask.kind == PAPER_DIGEST)
    )
    return int((await db.execute(stmt)).scalar_one())


async def list_channel_tasks(
    db: AsyncSession, channel_id: uuid.UUID, *, kind: str = PAPER_DIGEST
) -> list[AiTask]:
    """M241: every task of `kind` posting to a channel (administrators' and members'), oldest
    first."""
    stmt = (
        select(AiTask)
        .where(AiTask.channel_id == channel_id, AiTask.kind == kind)
        .order_by(AiTask.created_at, AiTask.id)
        .execution_options(populate_existing=True)
    )
    return list((await db.execute(stmt)).scalars().all())


async def list_paper_tasks(db: AsyncSession) -> list[AiTask]:
    """M253 (docs/AI.md §15.17): every paper digest, oldest first (the reader's channels are
    picked by the caller)."""
    stmt = (
        select(AiTask)
        .where(AiTask.kind == PAPER_DIGEST)
        .order_by(AiTask.created_at, AiTask.id)
        .execution_options(populate_existing=True)
    )
    return list((await db.execute(stmt)).scalars().all())


async def count_owner_tasks(db: AsyncSession, owner_id: uuid.UUID) -> int:
    """M241: the paper digests a member made (at most 3 each)."""
    stmt = (
        select(func.count())
        .select_from(AiTask)
        .where(AiTask.owner_id == owner_id, AiTask.kind == PAPER_DIGEST)
    )
    return int((await db.execute(stmt)).scalar_one())


async def list_owner_jobs(db: AsyncSession, owner_id: uuid.UUID) -> list[AiTask]:
    """M252 (docs/AI.md §18): the jobs a person made, newest first."""
    stmt = (
        select(AiTask)
        .where(AiTask.owner_id == owner_id, AiTask.kind == JOB)
        .order_by(AiTask.created_at.desc(), AiTask.id.desc())
        .execution_options(populate_existing=True)
    )
    return list((await db.execute(stmt)).scalars().all())


async def count_active_jobs(
    db: AsyncSession, owner_id: uuid.UUID, *, but: uuid.UUID | None = None
) -> int:
    """M252: a person's jobs that are on (at most 10 each; a paused one and a once job that is
    done are not counted)."""
    stmt = (
        select(func.count())
        .select_from(AiTask)
        .where(AiTask.owner_id == owner_id, AiTask.kind == JOB, AiTask.enabled.is_(True))
    )
    if but is not None:
        stmt = stmt.where(AiTask.id != but)
    return int((await db.execute(stmt)).scalar_one())


async def run_kind(db: AsyncSession, run_id: uuid.UUID) -> str | None:
    """M252: the kind of the task a run belongs to (a job's run goes to jobs.execute)."""
    stmt = (
        select(AiTask.kind)
        .join(AiTaskRun, AiTaskRun.task_id == AiTask.id)
        .where(AiTaskRun.id == run_id)
    )
    return (await db.execute(stmt)).scalar_one_or_none()


async def count_requested_runs(db: AsyncSession, user_id: uuid.UUID, since: datetime) -> int:
    """M241: 今すぐ投稿 / 今すぐ試す a person asked for since `since` (10 a day for members)."""
    stmt = (
        select(func.count())
        .select_from(AiTaskRun)
        .where(
            AiTaskRun.requested_by == user_id,
            AiTaskRun.trigger.in_(("manual", "preview")),
            AiTaskRun.created_at >= since,
        )
    )
    return int((await db.execute(stmt)).scalar_one())


async def delete_tasks(db: AsyncSession, task_ids: list[uuid.UUID]) -> None:
    if task_ids:
        await db.execute(
            delete(AiTask)
            .where(AiTask.id.in_(task_ids))
            .execution_options(synchronize_session=False)
        )


async def due_tasks(db: AsyncSession, now: datetime, limit: int) -> list[AiTask]:
    """Enabled tasks whose slot has come, locked (another worker skips them)."""
    stmt = (
        select(AiTask)
        .where(AiTask.enabled.is_(True), AiTask.next_run_at <= now)
        .order_by(AiTask.next_run_at)
        .limit(limit)
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    )
    return list((await db.execute(stmt)).scalars().all())


async def insert_slot_run(
    db: AsyncSession, task_id: uuid.UUID, slot: datetime, now: datetime
) -> uuid.UUID | None:
    """The run of a schedule slot, unless that slot has one already (the unique index)."""
    stmt = (
        insert(AiTaskRun)
        .values(
            id=uuid7(),
            task_id=task_id,
            trigger="schedule",
            slot=slot,
            status="pending",
            created_at=now,
        )
        .on_conflict_do_nothing(
            index_elements=["task_id", "slot"], index_where=text("trigger = 'schedule'")
        )
        .returning(AiTaskRun.id)
    )
    return (await db.execute(stmt)).scalar_one_or_none()


async def get_task_run(
    db: AsyncSession, run_id: uuid.UUID, *, for_update: bool = False
) -> AiTaskRun | None:
    stmt = select(AiTaskRun).where(AiTaskRun.id == run_id).execution_options(populate_existing=True)
    if for_update:
        stmt = stmt.with_for_update()
    return (await db.execute(stmt)).scalar_one_or_none()


async def recent_task_runs(db: AsyncSession, task_id: uuid.UUID, limit: int) -> list[AiTaskRun]:
    stmt = (
        select(AiTaskRun)
        .where(AiTaskRun.task_id == task_id)
        .order_by(AiTaskRun.created_at.desc(), AiTaskRun.id.desc())
        .limit(limit)
        .execution_options(populate_existing=True)
    )
    return list((await db.execute(stmt)).scalars().all())


async def open_task_runs(
    db: AsyncSession, task_ids: list[uuid.UUID], *, for_update: bool = True
) -> list[AiTaskRun]:
    """The pending and running runs of these tasks (locked unless only read for a list)."""
    if not task_ids:
        return []
    stmt = (
        select(AiTaskRun)
        .where(AiTaskRun.task_id.in_(task_ids), AiTaskRun.status.in_(("pending", "running")))
        .order_by(AiTaskRun.created_at)
        .execution_options(populate_existing=True)
    )
    if for_update:
        stmt = stmt.with_for_update()
    return list((await db.execute(stmt)).scalars().all())


_CLAIM = text(
    """
    UPDATE ai_task_runs SET
        status = 'running',
        attempts = attempts + 1,
        locked_until = :lease,
        next_attempt_at = NULL,
        started_at = COALESCE(started_at, :now)
    WHERE id IN (
        SELECT id FROM ai_task_runs
        WHERE (status = 'pending' AND (next_attempt_at IS NULL OR next_attempt_at <= :now))
           OR (status = 'running' AND locked_until < :now)
        ORDER BY created_at
        LIMIT :limit
        FOR UPDATE SKIP LOCKED
    )
    RETURNING id, attempts
    """
)


async def claim_runs(
    db: AsyncSession, now: datetime, lease: datetime, limit: int
) -> list[tuple[uuid.UUID, int]]:
    """Open task runs (pending and due, or running with a lease that ran out: the process that
    held it died), marked running under a new lease, oldest first, each with its generation (the
    attempts this claim set: the claimer's results count only while it is still the same)."""
    rows = await db.execute(_CLAIM, {"now": now, "lease": lease, "limit": limit})
    return [(row[0], int(row[1])) for row in rows.all()]


async def posted_keys(db: AsyncSession, task_id: uuid.UUID) -> set[str]:
    """Every identity of every paper the task has posted."""
    stmt = select(AiTaskItem.keys).where(AiTaskItem.task_id == task_id)
    found: set[str] = set()
    for keys in (await db.execute(stmt)).scalars().all():
        found.update(str(k) for k in keys or [])
    return found


async def remember_items(db: AsyncSession, rows: list[dict[str, object]]) -> None:
    """The posted papers (a key already remembered stays as it is)."""
    if not rows:
        return
    stmt = insert(AiTaskItem).values(rows).on_conflict_do_nothing(index_elements=["task_id", "key"])
    await db.execute(stmt)


async def run_costs(db: AsyncSession, ai_run_ids: list[uuid.UUID]) -> dict[uuid.UUID, Decimal]:
    if not ai_run_ids:
        return {}
    stmt = select(AiRun.id, AiRun.cost_usd).where(AiRun.id.in_(ai_run_ids))
    return {row[0]: Decimal(row[1]) for row in (await db.execute(stmt)).all()}


async def close_orphan_digest_runs(db: AsyncSession, before: datetime, now: datetime) -> int:
    """paper_digest model runs left open with no open task run behind them (the task was deleted
    while it ran, the process died between two writes): failed, their reservation released."""
    result = await db.execute(
        text(
            """
            UPDATE ai_runs SET status = 'failed', reserved_usd = 0, finished_at = :now,
                locked_until = NULL, error = COALESCE(error, '処理が中断されました')
            WHERE kind IN ('paper_digest', 'job') AND status IN ('pending', 'running')
              AND created_at < :before
              AND NOT EXISTS (
                SELECT 1 FROM ai_task_runs t
                WHERE t.ai_run_id = ai_runs.id AND t.status IN ('pending', 'running')
              )
            """
        ),
        {"now": now, "before": before},
    )
    return int(result.rowcount or 0)  # type: ignore[attr-defined]


async def purge_finished(db: AsyncSession, before: datetime) -> int:
    """docs/AI.md §15.8: the text of a run (a preview's would-be post, a post's copy, the picks
    and any leftover candidates) a day after it ended; the counts, the status and the message
    stay."""
    result = await db.execute(
        update(AiTaskRun)
        .where(
            AiTaskRun.status.not_in(("pending", "running")),
            AiTaskRun.finished_at < before,
            AiTaskRun.body.is_not(None)
            | AiTaskRun.candidates.is_not(None)
            | AiTaskRun.picks.is_not(None)
            | AiTaskRun.database_rows.is_not(None)
            | AiTaskRun.actions.is_not(None),
        )
        # M252: a job's answer and what it made go too (its post and its things stay).
        .values(body=None, candidates=None, picks=None, database_rows=None, actions=None)
        .execution_options(synchronize_session=False)
    )
    return int(result.rowcount or 0)  # type: ignore[attr-defined]


async def pending_database_runs(db: AsyncSession, before: datetime, limit: int) -> list[uuid.UUID]:
    """M248 (docs/AI.md §15.15): posted runs whose database rows are still to be written, posted
    before `before` (the process went down between the post and the rows)."""
    stmt = (
        select(AiTaskRun.id)
        .where(AiTaskRun.database_state == "pending", AiTaskRun.finished_at < before)
        .order_by(AiTaskRun.finished_at)
        .limit(limit)
    )
    return list((await db.execute(stmt)).scalars().all())
