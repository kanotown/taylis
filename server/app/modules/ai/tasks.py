"""Scheduled tasks of AI bots (定期のしごと, docs/AI.md §15, M196): for now the paper digest.

An administrator gives a bot a task: what the lab is interested in, where to look (arXiv,
OpenAlex, Crossref, PubMed, J-STAGE, journal feeds, watched journals), the channel, the schedule.

Flow:
1. The scheduled loop (the recurring posts' loop in main.py) plans: a task whose `next_run_at`
   has come gets one `ai_task_runs` row for that slot (a unique index on (task, slot)), and its
   `next_run_at` moves past now in the same transaction. A server that was down plans the
   oldest missed slot once, not one run per missed slot.
2. The task loop (its own loop: the sources and the model take a minute) claims one open run at a
   time under a lease, fetches the candidates (kept on the run, so a retry does not fetch again),
   reserves the estimated cost against the month's AI budget (refused over it), asks the bot's
   model to pick (JSON, checked: only listed numbers count), and posts one message as the bot
   through the ordinary message path, with a client_msg_id derived from the task and the slot.
   The posted papers are remembered with the message in the same transaction.
3. A preview (今すぐ試す) does all of it but posting: the would-be post goes back to the admin
   (its model call counts against the budget). 今すぐ投稿 is a real run now.
4. M250 (docs/AI.md §15.16): a task that does not post (`post_to_channel` false) writes the picks
   to its database instead (task_database.write_run), then remembers those that went in.

Only paper metadata and the task's own instructions go to the model's provider; no message of
the lab is ever sent (docs/AI.md §15.10).
"""

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import Database
from app.core.errors import AppError, bad_request, conflict, forbidden, not_found
from app.core.roles import has_capability
from app.core.settings import get_settings
from app.core.time import utcnow
from app.modules.ai import digest, papers, task_database
from app.modules.ai import repository as repo
from app.modules.ai import task_repository as task_repo
from app.modules.ai.llm import (
    OPENAI,
    OPENAI_REASONING_ROOM,
    WEB_SEARCH_MAX_USES,
    WEB_SEARCH_ROOM,
    AiRuntime,
    LlmError,
    LlmRequest,
    LlmResult,
    provider_of,
)
from app.modules.ai.models import AiAgent, AiRun, AiTask, AiTaskRun
from app.modules.ai.pricing import estimate_usd
from app.modules.ai.service import month_committed, record_usage
from app.modules.ai.task_schemas import (
    AiMemberTaskCreate,
    AiTaskCreate,
    AiTaskOut,
    AiTaskRunOut,
    AiTaskUpdate,
    AiVenueOut,
    check_searchable,
    to_task_out,
    to_task_run_out,
)
from app.modules.audit import service as audit
from app.modules.channels import service as channels
from app.modules.channels.models import Channel
from app.modules.messages import service as messages
from app.modules.messages.schemas import MAX_BODY_LENGTH, MessageCreate
from app.modules.recurring.schedule import next_run_after
from app.modules.users import service as users
from app.modules.users.models import User
from app.modules.workspace import service as workspace

log = logging.getLogger("app.ai.tasks")

MAX_TASKS_PER_AGENT = 20
# M241 (docs/AI.md §15.14): a member's own tasks, and their 今すぐ投稿 / 今すぐ試す a day.
MAX_TASKS_PER_MEMBER = 3
MEMBER_RUNS_PER_DAY = 10
RECENT_RUNS = 10
# A run's lease: the sources (well under two minutes) and the model (the SDK's worst case).
LEASE = timedelta(minutes=15)
MAX_ATTEMPTS = 3
# Seconds before the 2nd and the 3rd try after a temporary failure.
BACKOFF = (60, 300)
# The model is asked again once when its answer is not the JSON asked for.
MODEL_CALLS = 2
# The client_msg_id of a task's post: uuid5(namespace, "<task id>/<slot>") (or the run id).
_POST_NAMESPACE = uuid.UUID("4b1f6c2e-9d3a-4e7b-8c51-0a6f2d9e7b13")

GONE_AGENT = "このボットは無効になっています"
GONE_CHANNEL = "投稿先のチャンネルがありません"
ARCHIVED = "投稿先のチャンネルはアーカイブされています"
NOT_MEMBER = "ボットが投稿先のチャンネルから外されています"
PRIVATE_REVOKED = "このボットは非公開のチャンネルに投稿できなくなりました"
# docs/AI.md §16: shown in the admin screen, so it says where the key is entered.
NO_KEY = "AI の API キーが設定されていません（管理 →「AI」→「API キー」）"
OVER_BUDGET = "今月の AI の利用上限に達しました"
ALL_SOURCES_FAILED = "どの情報源からも取得できませんでした"
REFUSED = "安全のための判断で応答が止められました"
UNREADABLE = "AI の答えを読めませんでした"
STUCK = "処理が完了しませんでした"
# M241: a member's task whose maker is gone from the channel, or the administrator's switch is off.
OWNER_GONE = "作った人がこのチャンネルにいません"
OWNER_CANNOT_POST = "作った人はこのチャンネルに投稿できません"
MEMBER_TASKS_OFF = "管理者がメンバーの定期のしごとを止めています"


# --- schedule -----------------------------------------------------------------------------------


def _weekly(schedule: dict[str, Any]) -> dict[str, Any]:
    if schedule.get("kind") == "daily":
        return {"kind": "weekly", "weekdays": list(range(7)), "time": schedule["time"]}
    return schedule


def next_slot(schedule: dict[str, Any], tz: str, after: datetime) -> datetime:
    """The first time the schedule runs strictly after `after` (the recurring posts' rule)."""
    return next_run_after(_weekly(schedule), tz, after)


def period_of(schedule: dict[str, Any]) -> str:
    """daily | weekly: the post's heading (今日 / 今週)."""
    return "daily" if schedule.get("kind") == "daily" else "weekly"


# --- admin: tasks -------------------------------------------------------------------------------


async def _agent(db: AsyncSession, agent_id: uuid.UUID) -> AiAgent:
    agent = await repo.get_agent(db, agent_id)
    if agent is None:
        raise not_found("ai_agent_not_found", "AI agent not found")
    return agent


async def _task(db: AsyncSession, task_id: uuid.UUID, *, for_update: bool = False) -> AiTask:
    task = await task_repo.get_task(db, task_id, for_update=for_update)
    # M252: a job (docs/AI.md §18) is reached through /ai-jobs only.
    if (
        task is None
        or task.kind != "paper_digest"
        or await repo.get_agent(db, task.agent_id) is None
    ):
        raise not_found("ai_task_not_found", "Scheduled task not found")
    return task


async def _target_channel(db: AsyncSession, agent: AiAgent, channel_id: uuid.UUID) -> Channel:
    """The channel a task posts to: a channel (not a DM), not archived, private only for a bot
    allowed there. The bot joins it if it is not a member yet (an administrator is setting the
    task up, as when an administrator adds a bot to a channel, docs/AI.md §2.1)."""
    channel = await channels.find_channel(db, channel_id)
    if channel is None:
        raise not_found("channel_not_found", "Channel not found")
    if channel.is_dm:
        raise bad_request(
            "ai_task_channel_unsupported", "A scheduled task posts to a channel, not a DM"
        )
    channels.require_writable(channel)
    if channel.type != "public" and not agent.allow_private:
        raise bad_request("ai_private_not_allowed", "This AI bot may only join public channels")
    if await channels.membership_of(db, agent.bot_user_id, channel.id) is None:
        await channels.add_member_in_tx(db, channel, agent.bot_user_id)
    return channel


async def _outs(
    db: AsyncSession, tasks: list[AiTask], reader: User | None = None
) -> list[AiTaskOut]:
    """`reader`: the member reading through the channels' API (can_manage per task); None for the
    admin API (always true)."""
    open_runs = {
        run.task_id: run.id
        for run in await task_repo.open_task_runs(db, [t.id for t in tasks], for_update=False)
    }
    last_ai_runs: dict[uuid.UUID, uuid.UUID] = {}
    last_runs: dict[uuid.UUID, AiTaskRun] = {}
    titles: dict[uuid.UUID, str | None] = {}
    for task in tasks:
        if task.last_run_id is not None:
            last = await task_repo.get_task_run(db, task.last_run_id)
            if last is not None:
                last_runs[task.id] = last
                if last.ai_run_id is not None:
                    last_ai_runs[task.id] = last.ai_run_id
        if task.database_id is not None:
            titles[task.id] = await task_database.title_for(db, reader, task.database_id)
    costs = await task_repo.run_costs(db, list(last_ai_runs.values()))
    manage = {task.id: reader is None or await can_manage(db, reader, task) for task in tasks}
    return [
        to_task_out(
            task,
            last_cost=float(costs[last_ai_runs[task.id]]) if task.id in last_ai_runs else None,
            open_run_id=open_runs.get(task.id),
            can_manage=manage[task.id],
            database_title=titles.get(task.id),
            last_run=last_runs.get(task.id),
        )
        for task in tasks
    ]


async def list_tasks(db: AsyncSession, agent_id: uuid.UUID) -> list[AiTaskOut]:
    await _agent(db, agent_id)
    return await _outs(db, await task_repo.list_tasks(db, agent_id))


async def _out(db: AsyncSession, task: AiTask, reader: User | None = None) -> AiTaskOut:
    return (await _outs(db, [task], reader))[0]


def _sources_dict(data: Any) -> dict[str, Any]:
    return dict(data.model_dump(mode="json"))


def _check_delivery(
    post_to_channel: bool, database_id: uuid.UUID | None, sources: dict[str, Any]
) -> None:
    """M250: a task that does not post needs its database, and no J-STAGE (its papers are never
    written to a database, docs/AI.md §15.8: they would go nowhere)."""
    if post_to_channel:
        return
    if database_id is None:
        raise bad_request("ai_task_database_required", "A task that does not post needs a database")
    if sources.get("jstage"):
        raise bad_request(
            "ai_task_jstage_database_only",
            "J-STAGE cannot be used by a task that only adds to a database",
        )


async def create_task(
    db: AsyncSession, actor: User, agent_id: uuid.UUID, data: AiTaskCreate
) -> AiTaskOut:
    agent = await _agent(db, agent_id)
    return await _insert_task(db, actor, agent, data.channel_id, data, owner_id=None)


async def _insert_task(
    db: AsyncSession,
    actor: User,
    agent: AiAgent,
    channel_id: uuid.UUID,
    data: AiTaskCreate,
    *,
    owner_id: uuid.UUID | None,
) -> AiTaskOut:
    if await task_repo.count_tasks(db, agent.id) >= MAX_TASKS_PER_AGENT:
        raise conflict(
            "too_many_ai_tasks", f"A bot has at most {MAX_TASKS_PER_AGENT} scheduled tasks"
        )
    _check_delivery(data.post_to_channel, data.database_id, _sources_dict(data.sources))
    channel = await _target_channel(db, agent, channel_id)
    if data.database_id is not None:
        # M248: the maker (who makes the rows) needs edit access there.
        await task_database.check_target(db, actor, data.database_id)
    now = utcnow()
    schedule = data.schedule.model_dump(mode="json")
    task = AiTask(
        agent_id=agent.id,
        kind=data.kind,
        name=data.name,
        channel_id=channel.id,
        instructions=data.instructions,
        keywords=data.keywords,
        schedule=schedule,
        tz=data.tz,
        max_items=data.max_items,
        sources=_sources_dict(data.sources),
        arxiv_categories=data.arxiv_categories,
        venues=[v.model_dump(mode="json") for v in data.venues],
        feeds=[f.model_dump(mode="json") for f in data.feeds],
        language=data.language,
        post_when_empty=data.post_when_empty,
        enabled=data.enabled,
        next_run_at=next_slot(schedule, data.tz, now),
        created_by=actor.id,
        owner_id=owner_id,
        database_id=data.database_id,
        post_to_channel=data.post_to_channel,
        created_at=now,
        updated_at=now,
    )
    db.add(task)
    await db.flush()
    await audit.record_in_tx(
        db,
        actor_id=actor.id,
        action="ai.task_created",
        target_type="ai_task",
        target_id=task.id,
        details={
            "name": task.name,
            "agent_id": str(agent.id),
            "channel_id": str(channel.id),
            "owner_id": str(owner_id) if owner_id else None,
        },
    )
    out = await _out(db, task)
    await db.commit()
    return out


async def update_task(
    db: AsyncSession, actor: User, task_id: uuid.UUID, data: AiTaskUpdate
) -> AiTaskOut:
    task = await _task(db, task_id, for_update=True)
    agent = await _agent(db, task.agent_id)
    return await _apply_update(db, actor, task, agent, data)


async def _apply_update(
    db: AsyncSession,
    actor: User,
    task: AiTask,
    agent: AiAgent,
    data: AiTaskUpdate,
    reader: User | None = None,
) -> AiTaskOut:
    fields = data.model_fields_set
    now = utcnow()
    reschedule = False
    if data.channel_id is not None and data.channel_id != task.channel_id:
        task.channel_id = (await _target_channel(db, agent, data.channel_id)).id
    for name in ("name", "instructions", "keywords", "max_items", "arxiv_categories"):
        value = getattr(data, name)
        if value is not None:
            setattr(task, name, value)
    if data.language is not None:
        task.language = data.language
    if data.post_when_empty is not None:
        task.post_when_empty = data.post_when_empty
    if data.sources is not None:
        task.sources = _sources_dict(data.sources)
    if data.venues is not None:
        task.venues = [v.model_dump(mode="json") for v in data.venues]
    if data.feeds is not None:
        task.feeds = [f.model_dump(mode="json") for f in data.feeds]
    if "database_id" in fields and data.database_id != task.database_id:
        if data.database_id is not None:
            # M248: checked for the task's maker (who makes the rows), not whoever edits it.
            writer_id = task_database.writer_of(task)
            writer = await db.get(User, writer_id) if writer_id else None
            await task_database.check_target(db, writer or actor, data.database_id)
        task.database_id = data.database_id
    if data.post_to_channel is not None:
        task.post_to_channel = data.post_to_channel
    _check_delivery(task.post_to_channel, task.database_id, task.sources or {})
    if data.schedule is not None:
        task.schedule = data.schedule.model_dump(mode="json")
        reschedule = True
    if data.tz is not None and data.tz != task.tz:
        task.tz = data.tz
        reschedule = True
    if data.enabled is not None and data.enabled != task.enabled:
        task.enabled = data.enabled
        # Resuming starts from the next slot from now: nothing missed while paused is run.
        reschedule = reschedule or data.enabled
    try:
        check_searchable(
            task.instructions,
            list(task.keywords or []),
            list(task.arxiv_categories or []),
            list(task.venues or []),
            list(task.feeds or []),
        )
    except ValueError as exc:
        raise bad_request("validation_error", str(exc)) from exc
    if reschedule:
        task.next_run_at = next_slot(task.schedule, task.tz, now)
    task.updated_at = now
    await db.flush()
    await audit.record_in_tx(
        db,
        actor_id=actor.id,
        action="ai.task_updated",
        target_type="ai_task",
        target_id=task.id,
        details={"fields": sorted(fields)},
    )
    out = await _out(db, task, reader)
    await db.commit()
    return out


async def _close_open_runs(db: AsyncSession, task_ids: list[uuid.UUID], reason: str) -> None:
    """The open runs of tasks about to go: failed, and their model runs' reservations released."""
    now = utcnow()
    for run in await task_repo.open_task_runs(db, task_ids):
        if run.ai_run_id is not None:
            await _settle_ai_run(db, run.ai_run_id, error=reason, now=now)
        run.status = "failed"
        run.error = reason
        run.finished_at = now
        run.locked_until = None
        run.candidates = None
    await db.flush()


async def delete_tasks_in_tx(db: AsyncSession, agent_id: uuid.UUID) -> None:
    """A deleted bot's tasks go with it (called by service.delete_agent), its jobs too."""
    ids = [t.id for t in await task_repo.list_tasks(db, agent_id, kind=None)]
    await _close_open_runs(db, ids, "ボットが削除されました")
    await task_repo.delete_tasks(db, ids)


async def delete_task(db: AsyncSession, actor: User, task_id: uuid.UUID) -> None:
    """The task and its runs and remembered papers go; its posts stay."""
    await _delete(db, actor, await _task(db, task_id, for_update=True))


async def _delete(db: AsyncSession, actor: User, task: AiTask) -> None:
    await _close_open_runs(db, [task.id], "定期のしごとが削除されました")
    await audit.record_in_tx(
        db,
        actor_id=actor.id,
        action="ai.task_deleted",
        target_type="ai_task",
        target_id=task.id,
        details={"name": task.name},
    )
    await task_repo.delete_tasks(db, [task.id])
    await db.commit()


async def request_run(
    db: AsyncSession, actor: User, task_id: uuid.UUID, *, preview: bool
) -> AiTaskRunOut:
    """今すぐ試す (preview) or 今すぐ投稿 (manual): a run the task loop takes within seconds; the
    screen follows it with GET /admin/ai/task-runs/{id}. One open run per task at a time (409
    ai_task_busy); also while the task is paused."""
    task = await _task(db, task_id, for_update=True)
    return await _request(db, actor, task, preview=preview)


async def _request(db: AsyncSession, actor: User, task: AiTask, *, preview: bool) -> AiTaskRunOut:
    agent = await _agent(db, task.agent_id)
    if await task_repo.open_task_runs(db, [task.id]):
        raise conflict("ai_task_busy", "This task is already running")
    if not preview:
        channel = await channels.find_channel(db, task.channel_id)
        if channel is None:
            raise not_found("channel_not_found", "Channel not found")
        channels.require_writable(channel)
    if not agent.enabled:
        raise conflict("ai_unavailable", "This AI bot is turned off")
    now = utcnow()
    run = AiTaskRun(
        task_id=task.id,
        trigger="preview" if preview else "manual",
        slot=now,
        status="pending",
        requested_by=actor.id,
        created_at=now,
    )
    db.add(run)
    await db.flush()
    await audit.record_in_tx(
        db,
        actor_id=actor.id,
        action="ai.task_previewed" if preview else "ai.task_run",
        target_type="ai_task",
        target_id=task.id,
        details={"run_id": str(run.id)},
    )
    out = to_task_run_out(run)
    await db.commit()
    return out


async def list_runs(db: AsyncSession, task_id: uuid.UUID) -> list[AiTaskRunOut]:
    await _task(db, task_id)
    runs = await task_repo.recent_task_runs(db, task_id, RECENT_RUNS)
    costs = await task_repo.run_costs(db, [r.ai_run_id for r in runs if r.ai_run_id])
    return [
        to_task_run_out(r, cost=float(costs[r.ai_run_id]) if r.ai_run_id in costs else None)
        for r in runs
    ]


async def get_run(db: AsyncSession, run_id: uuid.UUID) -> AiTaskRunOut:
    run = await task_repo.get_task_run(db, run_id)
    if run is None:
        raise not_found("ai_task_run_not_found", "Task run not found")
    return await _run_out(db, run)


async def _run_out(db: AsyncSession, run: AiTaskRun) -> AiTaskRunOut:
    costs = await task_repo.run_costs(db, [run.ai_run_id] if run.ai_run_id else [])
    return to_task_run_out(
        run, cost=float(costs[run.ai_run_id]) if run.ai_run_id in costs else None
    )


async def lookup_venues(http: papers.PaperHttp, query: str) -> list[AiVenueOut]:
    """Journals / conferences matching a name (OpenAlex's sources), for the watch list."""
    try:
        found = await papers.lookup_venues(http, query)
    except papers.SourceError as exc:
        raise AppError(502, "ai_venue_lookup_failed", f"The journal lookup failed: {exc}") from exc
    return [AiVenueOut.model_validate(v) for v in found]


# --- members: a channel's tasks (M241, docs/AI.md §15.14) ---------------------------------------


def _ai_admin(actor: User) -> bool:
    return has_capability(actor, "ai.manage")


async def can_manage(db: AsyncSession, actor: User, task: AiTask) -> bool:
    """Its maker, the channel's owners and administrators; an administrator's task from the admin
    screen (no owner) only administrators."""
    if _ai_admin(actor):
        return True
    if task.owner_id is None:
        return False
    if actor.id == task.owner_id:
        return True
    membership = await channels.membership_of(db, actor.id, task.channel_id)
    return membership is not None and membership.role == "owner" and not actor.is_guest


async def _require_switch(db: AsyncSession, actor: User) -> None:
    if not _ai_admin(actor) and not await workspace.ai_member_tasks_enabled(db):
        raise forbidden(
            "ai_member_tasks_disabled", "An administrator has turned off members' scheduled tasks"
        )


async def _postable_channel(db: AsyncSession, actor: User, channel_id: uuid.UUID) -> Channel:
    """A channel a member may give a task: one they belong to (not as a guest or a bot), not a DM,
    not archived, and in an announcement channel only if they may post to it themselves."""
    channels.require_not_guest(actor)
    if actor.role == "bot":
        raise forbidden("forbidden", "Bots cannot make scheduled tasks")
    channel, membership = await channels.require_member(db, actor.id, channel_id)
    if channel.is_dm:
        raise bad_request(
            "ai_task_channel_unsupported", "A scheduled task posts to a channel, not a DM"
        )
    channels.require_writable(channel)
    if (
        channel.posting_policy == "owners"
        and membership.role != "owner"
        and not has_capability(actor, "channels.moderate")
    ):
        raise forbidden("posting_restricted", "Only owners and administrators can post here")
    return channel


def _check_web_search(actor: User, agent: AiAgent, wanted: bool) -> None:
    if wanted and not agent.web_search and not _ai_admin(actor):
        raise bad_request("ai_web_search_not_allowed", "This bot is not allowed to search the web")


async def _default_agent(db: AsyncSession) -> AiAgent:
    for agent in await repo.list_agents(db, enabled_only=True):
        if agent.is_default:
            return agent
    raise not_found("ai_agent_not_found", "AI agent not found")


async def _readable_task(
    db: AsyncSession, actor: User, task_id: uuid.UUID, *, for_update: bool = False
) -> AiTask:
    """A task through the channels' API: someone who cannot read its channel does not learn it
    exists (404 ai_task_not_found)."""
    task = await _task(db, task_id, for_update=for_update)
    if not _ai_admin(actor):
        try:
            await channels.require_readable(db, actor, task.channel_id)
        except AppError as exc:
            raise not_found("ai_task_not_found", "Scheduled task not found") from exc
    return task


async def _managed_task(
    db: AsyncSession, actor: User, task_id: uuid.UUID, *, for_update: bool = False
) -> AiTask:
    task = await _readable_task(db, actor, task_id, for_update=for_update)
    if not await can_manage(db, actor, task):
        raise forbidden(
            "ai_task_manage_restricted",
            "Only the member who made the task, the channel's owners and administrators can",
        )
    return task


async def list_channel_tasks(
    db: AsyncSession, actor: User, channel_id: uuid.UUID
) -> list[AiTaskOut]:
    """GET /channels/{id}/ai-tasks: every task posting there, for those who can read it."""
    await channels.require_readable(db, actor, channel_id)
    rows = []
    for task in await task_repo.list_channel_tasks(db, channel_id):
        if await repo.get_agent(db, task.agent_id) is not None:
            rows.append(task)
    return await _outs(db, rows, actor)


async def list_visible_tasks(db: AsyncSession, actor: User) -> list[AiTaskOut]:
    """M253 (docs/AI.md §15.17): GET /ai-tasks, the desktop's 「関連研究」: the paper digests of
    every channel the reader can read (as GET /channels/{id}/ai-tasks would show them, can_manage
    and the database's title for them), oldest first."""
    readable: dict[uuid.UUID, bool] = {}
    rows = []
    for task in await task_repo.list_paper_tasks(db):
        if task.channel_id not in readable:
            try:
                await channels.require_readable(db, actor, task.channel_id)
                readable[task.channel_id] = True
            except AppError:
                readable[task.channel_id] = False
        if readable[task.channel_id] and await repo.get_agent(db, task.agent_id) is not None:
            rows.append(task)
    return await _outs(db, rows, actor)


async def create_member_task(
    db: AsyncSession, actor: User, channel_id: uuid.UUID, data: AiMemberTaskCreate
) -> AiTaskOut:
    if data.channel_id is not None and data.channel_id != channel_id:
        raise bad_request("validation_error", "channel_id must be the channel of the path")
    await _require_switch(db, actor)
    channel = await _postable_channel(db, actor, channel_id)
    agent = await (_agent(db, data.agent_id) if data.agent_id else _default_agent(db))
    if not agent.enabled:
        raise conflict("ai_unavailable", "This AI bot is turned off")
    _check_web_search(actor, agent, data.sources.web_search)
    if (
        not _ai_admin(actor)
        and await task_repo.count_owner_tasks(db, actor.id) >= MAX_TASKS_PER_MEMBER
    ):
        raise conflict(
            "too_many_own_ai_tasks", f"At most {MAX_TASKS_PER_MEMBER} scheduled tasks per person"
        )
    base = AiTaskCreate.model_validate(
        {**data.model_dump(exclude={"agent_id", "channel_id"}), "channel_id": channel.id}
    )
    out = await _insert_task(db, actor, agent, channel.id, base, owner_id=actor.id)
    return out


async def update_member_task(
    db: AsyncSession, actor: User, task_id: uuid.UUID, data: AiTaskUpdate
) -> AiTaskOut:
    task = await _managed_task(db, actor, task_id, for_update=True)
    agent = await _agent(db, task.agent_id)
    pausing_only = data.model_fields_set == {"enabled"} and data.enabled is False
    if not pausing_only:
        await _require_switch(db, actor)
    if data.channel_id is not None and data.channel_id != task.channel_id and not _ai_admin(actor):
        await _postable_channel(db, actor, data.channel_id)
    if data.sources is not None:
        _check_web_search(actor, agent, data.sources.web_search)
    return await _apply_update(db, actor, task, agent, data, reader=actor)


async def delete_member_task(db: AsyncSession, actor: User, task_id: uuid.UUID) -> None:
    await _delete(db, actor, await _managed_task(db, actor, task_id, for_update=True))


async def request_member_run(
    db: AsyncSession, actor: User, task_id: uuid.UUID, *, preview: bool
) -> AiTaskRunOut:
    task = await _managed_task(db, actor, task_id, for_update=True)
    await _require_switch(db, actor)
    if not _ai_admin(actor):
        since = utcnow() - timedelta(days=1)
        if await task_repo.count_requested_runs(db, actor.id, since) >= MEMBER_RUNS_PER_DAY:
            raise AppError(
                429,
                "ai_task_run_limit",
                f"At most {MEMBER_RUNS_PER_DAY} runs and tries a day",
            )
    return await _request(db, actor, task, preview=preview)


async def list_member_runs(db: AsyncSession, actor: User, task_id: uuid.UUID) -> list[AiTaskRunOut]:
    await _managed_task(db, actor, task_id)
    return await list_runs(db, task_id)


async def get_member_run(db: AsyncSession, actor: User, run_id: uuid.UUID) -> AiTaskRunOut:
    run = await task_repo.get_task_run(db, run_id)
    if run is None:
        raise not_found("ai_task_run_not_found", "Task run not found")
    try:
        await _managed_task(db, actor, run.task_id)
    except AppError as exc:
        raise not_found("ai_task_run_not_found", "Task run not found") from exc
    return await _run_out(db, run)


# --- planning (the scheduled loop) --------------------------------------------------------------


async def plan_due(db: AsyncSession, *, now: datetime | None = None, limit: int = 20) -> int:
    """docs/AI.md §15.3: each enabled task whose slot has come gets one run for that slot (the
    oldest missed one: a server that was down runs once, not once per missed slot), and its next
    slot moves past now in the same transaction. Tasks are locked (SKIP LOCKED) and the slot is
    unique per task, so two workers or a restart never plan a slot twice."""
    moment = now or utcnow()
    planned = 0
    members_on: bool | None = None
    for task in await task_repo.due_tasks(db, moment, limit):
        once = task.schedule.get("kind") == "once"  # M252: a job that runs once
        if task.owner_id is not None:
            if members_on is None:
                members_on = await workspace.ai_member_tasks_enabled(db)
            if not members_on:
                # M241: the administrator's switch is off; the slot passes without a run.
                if once:
                    task.enabled = False
                else:
                    task.next_run_at = next_slot(task.schedule, task.tz, moment)
                await db.flush()
                continue
        if await task_repo.insert_slot_run(db, task.id, task.next_run_at, moment) is not None:
            planned += 1
        if once:
            task.enabled = False  # done once its run is planned (the list says 済み)
        else:
            task.next_run_at = next_slot(task.schedule, task.tz, moment)
        await db.flush()
    await db.commit()
    return planned


# --- running (the task loop) --------------------------------------------------------------------


@dataclass
class _Context:
    """What one claimed run works with, read at its start."""

    run_id: uuid.UUID
    generation: int
    trigger: str
    task_id: uuid.UUID
    slot: datetime
    agent_id: uuid.UUID
    bot_user_id: uuid.UUID
    channel_id: uuid.UUID
    model: str
    effort: str
    web_search: bool
    max_items: int
    language: str
    period: str
    post_when_empty: bool
    instructions: str
    keywords: list[str]
    venue_names: list[str]
    # M248 (docs/AI.md §15.15): the database the posted papers also go to, and who writes them.
    database_id: uuid.UUID | None = None
    writer_id: uuid.UUID | None = None
    # M250 (docs/AI.md §15.16): false: the picks only go to the database.
    post_to_channel: bool = True


class _Retry(Exception):
    """A temporary failure: the run waits and is tried again (up to MAX_ATTEMPTS)."""


class _Fail(Exception):
    """The run ends as failed with this reason."""


def _client_msg_id(ctx: _Context) -> uuid.UUID:
    if ctx.trigger == "schedule":
        return uuid.uuid5(_POST_NAMESPACE, f"{ctx.task_id}/{ctx.slot.isoformat()}")
    return uuid.uuid5(_POST_NAMESPACE, f"{ctx.task_id}/run/{ctx.run_id}")


async def _problem(
    db: AsyncSession, task: AiTask, agent: AiAgent | None, posting: bool
) -> str | None:
    """Why the run may not go on (nothing is sent then), checked before any call and again right
    before posting."""
    if agent is None or agent.deleted_at is not None or not agent.enabled:
        return GONE_AGENT
    bot = await users.get_user(db, agent.bot_user_id)
    if bot is None or not bot.is_active:
        return GONE_AGENT
    if task.owner_id is not None:
        owner_problem = await _owner_problem(db, task)
        if owner_problem is not None:
            return owner_problem
    if not posting:
        return None
    channel = await channels.find_channel(db, task.channel_id)
    if channel is None:
        return GONE_CHANNEL
    if channel.is_archived:
        return ARCHIVED
    if not task.post_to_channel:
        # M250: nothing is posted there (the channel stays the task's home): the bot need not be in.
        return None
    if await channels.membership_of(db, agent.bot_user_id, channel.id) is None:
        return NOT_MEMBER
    if channel.type != "public" and not agent.allow_private:
        return PRIVATE_REVOKED
    return None


async def _owner_problem(db: AsyncSession, task: AiTask) -> str | None:
    """M241: a member's task runs only while the switch is on and its maker is still an active
    member of the channel who may post there (nothing goes out in their name otherwise)."""
    assert task.owner_id is not None
    if not await workspace.ai_member_tasks_enabled(db):
        return MEMBER_TASKS_OFF
    owner = await users.get_user(db, task.owner_id)
    if owner is None or not owner.is_active or owner.is_guest:
        return OWNER_GONE
    membership = await channels.membership_of(db, owner.id, task.channel_id)
    if membership is None:
        return OWNER_GONE
    channel = await channels.find_channel(db, task.channel_id)
    if (
        channel is not None
        and channel.posting_policy == "owners"
        and membership.role != "owner"
        and not has_capability(owner, "channels.moderate")
    ):
        return OWNER_CANNOT_POST
    return None


def _spec(task: AiTask, since: datetime, until: datetime) -> papers.SearchSpec:
    return papers.SearchSpec(
        keywords=tuple(task.keywords or []),
        since=since,
        until=until,
        arxiv_categories=tuple(task.arxiv_categories or []),
        venues=tuple(
            papers.Venue(v["name"], v.get("issn"), v.get("openalex_id")) for v in task.venues or []
        ),
        feeds=tuple((f["url"], f.get("name")) for f in task.feeds or []),
        language=task.language,
    )


def _chosen_sources(task: AiTask) -> list[str]:
    flags = task.sources or {}
    chosen = [name for name in papers.SOURCES if flags.get(name)]
    if task.feeds:
        chosen.append(papers.FEED)
    return chosen


async def _load(
    database: Database, run_id: uuid.UUID, generation: int
) -> tuple[_Context | None, AiTaskRun | None, str | None]:
    async with database.session_factory() as db:
        run = await task_repo.get_task_run(db, run_id)
        if run is None or run.status != "running" or run.attempts != generation:
            return None, None, None
        task = await task_repo.get_task(db, run.task_id)
        if task is None:
            return None, run, "定期のしごとが削除されました"
        agent = await repo.get_agent_any(db, task.agent_id)
        if run.attempts > MAX_ATTEMPTS:
            return None, run, STUCK
        problem = await _problem(db, task, agent, posting=run.trigger != "preview")
        if problem is None and run.trigger != "preview" and not task.post_to_channel:
            # M250: the database is all such a run has; nothing is spent when it cannot be written.
            writer_id = task_database.writer_of(task)
            problem = await task_database.problem(db, writer_id, task.database_id)
        if problem is not None or agent is None:
            return None, run, problem or GONE_AGENT
        ctx = _Context(
            run_id=run.id,
            generation=generation,
            trigger=run.trigger,
            task_id=task.id,
            slot=run.slot,
            agent_id=agent.id,
            bot_user_id=agent.bot_user_id,
            channel_id=task.channel_id,
            model=agent.model,
            effort=agent.effort,
            web_search=bool((task.sources or {}).get("web_search")),
            max_items=task.max_items,
            language=task.language,
            period=period_of(task.schedule),
            post_when_empty=task.post_when_empty,
            instructions=task.instructions,
            keywords=list(task.keywords or []),
            venue_names=[v["name"] for v in task.venues or []],
            database_id=task.database_id,
            writer_id=task_database.writer_of(task),
            post_to_channel=task.post_to_channel,
        )
        return ctx, run, None


async def _owned(db: AsyncSession, ctx: _Context) -> AiTaskRun | None:
    """The run, locked, while this claim still holds it (else None: a stale attempt)."""
    run = await task_repo.get_task_run(db, ctx.run_id, for_update=True)
    if run is None or run.status != "running" or run.attempts != ctx.generation:
        return None
    return run


async def _settle_ai_run(
    db: AsyncSession,
    ai_run_id: uuid.UUID,
    *,
    error: str | None,
    now: datetime,
    output: str | None = None,
) -> None:
    ai_run = await repo.get_run(db, ai_run_id, for_update=True)
    if ai_run is None or ai_run.status not in ("pending", "running"):
        return
    ai_run.status = "failed" if error is not None else "done"
    ai_run.error = error
    if output is not None:
        ai_run.output = output
    ai_run.reserved_usd = Decimal(0)
    ai_run.finished_at = now
    ai_run.locked_until = None
    await db.flush()


async def _end(
    database: Database,
    ctx: _Context | None,
    run_id: uuid.UUID,
    generation: int,
    *,
    status: str,
    error: str | None = None,
    body: str | None = None,
    message_id: uuid.UUID | None = None,
) -> None:
    """The run's end (failed / empty / preview; posted is written with the message)."""
    async with database.session_factory() as db:
        run = await task_repo.get_task_run(db, run_id, for_update=True)
        if run is None or run.status != "running" or run.attempts != generation:
            await db.commit()
            return
        now = utcnow()
        if run.ai_run_id is not None:
            await _settle_ai_run(
                db, run.ai_run_id, error=error if status == "failed" else None, now=now
            )
        run.status = status
        run.error = error
        run.finished_at = now
        run.locked_until = None
        run.candidates = None
        if body is not None:
            run.body = body
        if message_id is not None:
            run.message_id = message_id
        if run.trigger != "preview":
            task = await task_repo.get_task(db, run.task_id, for_update=True)
            if task is not None:
                _note_on_task(task, run, now)
        await db.commit()
    if status == "failed":
        log.warning("AI task run %s failed: %s", run_id, error)


def _note_on_task(task: AiTask, run: AiTaskRun, now: datetime) -> None:
    task.last_run_at = now
    task.last_status = run.status if run.status in ("posted", "empty", "failed") else None
    task.last_error = run.error if run.status == "failed" else None
    task.last_run_id = run.id
    if run.status in ("posted", "empty") and run.until is not None:
        task.covered_until = max(run.until, task.covered_until or run.until)


async def _later(database: Database, ctx: _Context, reason: str) -> None:
    """A temporary failure: tried again after BACKOFF, or failed after MAX_ATTEMPTS."""
    async with database.session_factory() as db:
        run = await _owned(db, ctx)
        if run is None:
            await db.commit()
            return
        if run.attempts >= MAX_ATTEMPTS:
            await db.commit()
            await _end(database, ctx, ctx.run_id, ctx.generation, status="failed", error=reason)
            return
        run.status = "pending"
        run.locked_until = None
        run.error = reason
        run.next_attempt_at = utcnow() + timedelta(
            seconds=BACKOFF[min(run.attempts, len(BACKOFF)) - 1]
        )
        await db.commit()
    log.warning("AI task run %s: %s (attempt %d)", ctx.run_id, reason, ctx.generation)


async def _candidates(
    database: Database, http: papers.PaperHttp, ctx: _Context, run: AiTaskRun
) -> list[papers.Candidate]:
    """The run's candidates: kept from an earlier attempt, or fetched now (and kept)."""
    if run.candidates is not None:
        return [papers.Candidate.from_json(c) for c in run.candidates]
    async with database.session_factory() as db:
        task = await task_repo.get_task(db, ctx.task_id)
        if task is None:
            raise _Fail("定期のしごとが削除されました")
        posted = await task_repo.posted_keys(db, task.id)
        since, until = papers.window(last_covered=task.covered_until, now=utcnow())
        spec = _spec(task, since, until)
        chosen = _chosen_sources(task)
        await db.commit()
    results = await papers.gather(http, spec, chosen)
    found = [c for r in results for c in r.candidates]
    if results and found == [] and all(r.error for r in results):
        raise _Retry(
            ALL_SOURCES_FAILED + ": " + "; ".join(f"{r.source}: {r.error}" for r in results)
        )
    merged = papers.mark_watched(papers.dedupe(found), spec.venues)
    selected = [papers.trim(c) for c in papers.select(merged, posted=posted)]
    async with database.session_factory() as db:
        current = await _owned(db, ctx)
        if current is None:
            await db.commit()
            raise _Fail("")  # stale: another attempt holds the run
        current.since, current.until = since, until
        current.candidates = [c.to_json() for c in selected]
        current.candidate_count = len(selected)
        current.source_counts = papers.summarise_counts(results)
        await db.commit()
    return selected


def _reserve(model: str, chars: int, web_search: bool) -> Decimal:
    """docs/AI.md §15.7: the most the model calls may cost (both calls, the whole output)."""
    max_output = digest.DIGEST_MAX_TOKENS
    if provider_of(model) == OPENAI:
        max_output += OPENAI_REASONING_ROOM
    if web_search:
        max_output += WEB_SEARCH_ROOM
    per_call = estimate_usd(
        model,
        input_chars=chars,
        max_output_tokens=max_output,
        web_searches=WEB_SEARCH_MAX_USES if web_search else 0,
    )
    return per_call * MODEL_CALLS


async def _open_ai_run(
    database: Database, runtime: AiRuntime, ctx: _Context, chars: int
) -> uuid.UUID:
    """The model run of this task run (kept across attempts), with its estimated cost reserved
    against the month's budget under the AI budget lock; refused over the budget."""
    async with database.session_factory() as db:
        run = await _owned(db, ctx)
        if run is None:
            await db.commit()
            raise _Fail("")
        if run.ai_run_id is not None:
            ai_run_id = run.ai_run_id
            await db.commit()
            return ai_run_id
        now = utcnow()
        reserve = _reserve(ctx.model, chars, ctx.web_search)
        await repo.lock_new_runs(db, ctx.bot_user_id)
        budget = Decimal(str(runtime.monthly_budget_usd))
        if await month_committed(db, now) + reserve > budget:
            await db.commit()
            raise _Fail(OVER_BUDGET)
        ai_run = AiRun(
            kind="paper_digest",
            status="running",
            agent_id=ctx.agent_id,
            model=ctx.model,
            provider=provider_of(ctx.model),
            reserved_usd=reserve,
            requester_id=ctx.bot_user_id,
            channel_id=ctx.channel_id,
            web_search=ctx.web_search,
            attempts=1,
            created_at=now,
            started_at=now,
        )
        db.add(ai_run)
        await db.flush()
        run.ai_run_id = ai_run.id
        ai_run_id = ai_run.id
        await db.commit()
        return ai_run_id


async def _record(
    database: Database, ai_run_id: uuid.UUID, usage: LlmResult | None, output: str | None
) -> None:
    if usage is None or not usage.has_tokens:
        if output is None:
            return
    async with database.session_factory() as db:
        ai_run = await repo.get_run(db, ai_run_id, for_update=True)
        if ai_run is not None:
            if usage is not None and usage.has_tokens:
                record_usage(ai_run, usage)
            if output is not None:
                ai_run.output = output
        await db.commit()


async def _choose(
    database: Database,
    runtime: AiRuntime,
    ctx: _Context,
    candidates: list[papers.Candidate],
    ai_run_id: uuid.UUID,
    categories: digest.Categories | None = None,
) -> digest.Answer:
    """Ask the bot's model to pick (M248: and to classify them with the database's options);
    once more when the answer is not the JSON asked for."""
    provider = await runtime.get_provider(ctx.model)
    if provider is None:
        raise _Fail(NO_KEY)
    user = digest.user_prompt(
        instructions=ctx.instructions,
        keywords=ctx.keywords,
        venues=ctx.venue_names,
        candidates=candidates,
        max_items=ctx.max_items,
        language=ctx.language,
        web_search=ctx.web_search,
        categories=categories,
    )
    system = digest.system_prompt(web_search=ctx.web_search, categories=bool(categories))
    last_error = ""
    for call in range(MODEL_CALLS):
        prompt = user if call == 0 else f"{user}\n\n{digest.RETRY_NOTE}"
        request = LlmRequest(
            model=ctx.model,
            effort=ctx.effort,
            system=system,
            user=prompt,
            max_tokens=digest.DIGEST_MAX_TOKENS,
            web_search=ctx.web_search,
        )
        try:
            result = await provider.complete(request)
        except LlmError as exc:
            await _record(database, ai_run_id, exc.usage, None)
            if exc.retryable:
                raise _Retry(exc.reason) from exc
            raise _Fail(exc.reason) from exc
        await _record(database, ai_run_id, result, result.text)
        if result.stop_reason == "refusal":
            raise _Fail(REFUSED)
        try:
            return digest.parse_answer(
                result.text,
                count=len(candidates),
                max_items=ctx.max_items,
                cited_urls=[s.url for s in result.sources] if ctx.web_search else None,
                categories=categories,
            )
        except digest.AnswerError as exc:
            last_error = str(exc)
            log.warning("AI task run %s: unreadable answer (%s)", ctx.run_id, exc)
    raise _Fail(f"{UNREADABLE} ({last_error})")


def _picked(answer: digest.Answer, candidates: list[papers.Candidate]) -> list[dict[str, Any]]:
    """What to remember of each posted paper (J-STAGE's: its identities only, docs/AI.md §15.8)."""
    rows: list[dict[str, Any]] = []
    for pick in answer.picks:
        c = candidates[pick.index]
        keys = c.keys()
        if not keys:
            continue
        keep_text = c.source != papers.JSTAGE
        rows.append(
            {
                "key": keys[0],
                "keys": keys,
                "source": c.source,
                "title": c.title[:500] if keep_text else None,
                "url": c.url if keep_text else None,
            }
        )
    for extra in answer.extras:
        rows.append(
            {
                "key": "url:" + extra.url[:290],
                "keys": ["url:" + extra.url[:290]],
                "source": papers.WEB,
                "title": extra.title[:500],
                "url": extra.url,
            }
        )
    return rows


async def _post(
    database: Database, ctx: _Context, body: str, picks: list[dict[str, Any]], status: str
) -> None:
    """The post, the remembered papers and the run's end in one transaction (client_msg_id from
    the task and the slot: a repeated attempt finds the message it made)."""
    async with database.session_factory() as db:
        run = await _owned(db, ctx)
        if run is None:
            await db.commit()
            return
        task = await task_repo.get_task(db, ctx.task_id, for_update=True)
        agent = await repo.get_agent_any(db, ctx.agent_id)
        if task is None:
            await db.commit()
            raise _Fail("定期のしごとが削除されました")
        problem = await _problem(db, task, agent, posting=True)
        if problem is not None:
            await db.commit()
            raise _Fail(problem)
        bot = await users.require_user(db, ctx.bot_user_id)
        try:
            async with db.begin_nested():
                message, _ = await messages.create_message(
                    db,
                    bot,
                    task.channel_id,
                    MessageCreate(client_msg_id=_client_msg_id(ctx), body=body),
                    advance_read=False,
                    commit=False,
                    mentions=False,
                )
        except AppError as exc:
            await db.commit()
            raise _Fail(f"投稿できませんでした ({exc.code})") from exc
        now = utcnow()
        await task_repo.remember_items(
            db,
            [
                {**row, "task_id": task.id, "message_id": message.id, "posted_at": now}
                for row in picks
            ],
        )
        if run.ai_run_id is not None:
            await _settle_ai_run(db, run.ai_run_id, error=None, now=now)
        run.status = status
        run.message_id = message.id
        run.error = None
        # M248: the rows are written right after this commit (or by the loop, if the process
        # goes down first).
        if task.database_id is not None and run.database_rows:
            run.database_state = "pending"
        run.finished_at = now
        run.locked_until = None
        run.candidates = None
        _note_on_task(task, run, now)
        await db.commit()


async def _store(database: Database, ctx: _Context, picks: list[dict[str, Any]]) -> None:
    """M250 (docs/AI.md §15.16): a task that only adds to its database. Its rows are written first
    (each keyed by the run: a repeated attempt doubles nothing); then the papers that went in are
    remembered and the run ends (posted, without a message), in one transaction. Nothing went in:
    the run fails with why, its papers left unremembered (the next run may pick them again)."""
    async with database.session_factory() as db:
        run = await _owned(db, ctx)
        if run is None:
            await db.commit()
            return
        task = await task_repo.get_task(db, ctx.task_id)
        agent = await repo.get_agent_any(db, ctx.agent_id)
        if task is None:
            await db.commit()
            raise _Fail("定期のしごとが削除されました")
        problem = await _problem(db, task, agent, posting=True)
        await db.commit()
    if problem is not None:
        raise _Fail(problem)
    outcome = await task_database.write_run(database, ctx.run_id)
    if outcome.failed:
        raise _Fail(outcome.error or task_database.GONE)
    async with database.session_factory() as db:
        run = await _owned(db, ctx)
        if run is None:
            await db.commit()
            return
        task = await task_repo.get_task(db, ctx.task_id, for_update=True)
        if task is None:
            await db.commit()
            raise _Fail("定期のしごとが削除されました")
        now = utcnow()
        written = outcome.written
        await task_repo.remember_items(
            db,
            [
                {**row, "task_id": task.id, "message_id": None, "posted_at": now}
                for row in picks
                if row["key"] in written.keys
            ],
        )
        if run.ai_run_id is not None:
            await _settle_ai_run(db, run.ai_run_id, error=None, now=now)
        run.status = "posted"
        run.message_id = None
        run.error = None
        run.database_state = "done"
        run.database_added = written.made
        run.database_merged = written.merged
        run.database_error = outcome.error
        run.database_rows = None
        run.finished_at = now
        run.locked_until = None
        run.candidates = None
        _note_on_task(task, run, now)
        await db.commit()


async def _deliver(
    database: Database, ctx: _Context, body: str, picks: list[dict[str, Any]]
) -> None:
    """The picks to their places: the post (and the database after it, M248), or only the
    database (M250)."""
    if not ctx.post_to_channel:
        await _store(database, ctx, picks)
        return
    await _post(database, ctx, body, picks, "posted")
    await task_database.fill(database, ctx.run_id)


async def _execute(
    database: Database,
    runtime: AiRuntime,
    http: papers.PaperHttp,
    run_id: uuid.UUID,
    generation: int,
) -> None:
    ctx, run, problem = await _load(database, run_id, generation)
    if ctx is None or run is None:
        if run is not None and problem is not None:
            await _end(database, None, run_id, generation, status="failed", error=problem)
        return
    try:
        # A crash after the model answered and before the post: post what was kept.
        if run.body is not None and run.picks is not None and ctx.trigger != "preview":
            await _deliver(database, ctx, run.body, list(run.picks))
            return
        candidates = await _candidates(database, http, ctx, run)
        if not candidates:
            await _finish_empty(database, ctx)
            return
        chars = sum(
            len(digest.candidate_block(i, c, ctx.language)) for i, c in enumerate(candidates)
        )
        chars += len(ctx.instructions) + 2000
        categories = None
        if ctx.database_id is not None:
            async with database.session_factory() as db:
                categories = await task_database.categories(db, ctx.writer_id, ctx.database_id)
            if categories:
                chars += sum(len(n) + 3 for n in (*categories.areas, *categories.themes))
        if await runtime.get_provider(ctx.model) is None:  # before anything is reserved
            raise _Fail(NO_KEY)
        ai_run_id = await _open_ai_run(database, runtime, ctx, chars)
        answer = await _choose(database, runtime, ctx, candidates, ai_run_id, categories)
        entries = digest.entries_for(answer, candidates, ctx.language)
        async with database.session_factory() as db:
            current = await _owned(db, ctx)
            if current is None:
                await db.commit()
                return
            current.picked_count = len(entries)
            await db.commit()
        if not entries:
            await _finish_empty(database, ctx)
            return
        body = digest.render_post(
            entries, language=ctx.language, period=ctx.period, limit=MAX_BODY_LENGTH
        )
        if ctx.trigger == "preview":
            await _end(database, ctx, run_id, generation, status="preview", body=body)
            return
        picks = _picked(answer, candidates)
        rows = (
            task_database.rows_for(answer, candidates, ctx.language)
            if ctx.database_id is not None
            else None
        )
        async with database.session_factory() as db:
            current = await _owned(db, ctx)
            if current is None:
                await db.commit()
                return
            current.body, current.picks = body, picks
            current.database_rows = rows or None
            await db.commit()
        await _deliver(database, ctx, body, picks)
    except _Retry as exc:
        await _later(database, ctx, str(exc))
    except _Fail as exc:
        if str(exc):
            await _end(database, ctx, run_id, generation, status="failed", error=str(exc))
    except Exception as exc:
        log.exception("AI task run %s crashed", run_id)
        await _later(database, ctx, f"予期しないエラー ({type(exc).__name__})")


async def _finish_empty(database: Database, ctx: _Context) -> None:
    """Nothing new or relevant: nothing posted (status empty), or the short notice when the task
    posts even then (M250: never for a task that does not post). A preview shows the notice it
    would post (or none)."""
    text = digest.empty_post(ctx.language, ctx.period)
    notice = ctx.post_when_empty and ctx.post_to_channel
    if ctx.trigger == "preview":
        await _end(
            database,
            ctx,
            ctx.run_id,
            ctx.generation,
            status="preview",
            body=text if notice else "",
        )
        return
    if notice:
        await _post(database, ctx, text, [], "empty")
        return
    await _end(database, ctx, ctx.run_id, ctx.generation, status="empty")


async def process_due(
    database: Database,
    runtime: AiRuntime,
    http: papers.PaperHttp,
    *,
    now: datetime | None = None,
    env: Any = None,
) -> int:
    """The task loop: claims one open run and carries it out. Returns how many it claimed (the
    loop goes again at once while there are some). Model runs left open by a task that went
    away are closed first. M252: a job's run goes to jobs.execute (`env`: what its tools need,
    job_tools.JobEnv; main.py passes the app's)."""
    # A local import: jobs.py builds on this module.
    from app.modules.ai import jobs
    from app.modules.ai.job_tools import JobEnv

    moment = now or utcnow()
    async with database.session_factory() as db:
        await task_repo.close_orphan_digest_runs(db, moment - timedelta(hours=2), moment)
        claimed = await task_repo.claim_runs(db, moment, moment + LEASE, 1)
        kinds = {run_id: await task_repo.run_kind(db, run_id) for run_id, _ in claimed}
        await db.commit()
    for run_id, generation in claimed:
        if kinds.get(run_id) == "job":
            job_env = (
                env if isinstance(env, JobEnv) else JobEnv(settings=get_settings(), limiters={})
            )
            await jobs.execute(database, runtime, job_env, run_id, generation)
            continue
        await _execute(database, runtime, http, run_id, generation)
    # M248: rows a run could not write after its post (the process went down in between).
    await task_database.fill_stale(database)
    return len(claimed)


async def purge(db: AsyncSession, *, now: datetime | None = None) -> int:
    """docs/AI.md §15.8: the texts of runs that ended more than a day ago."""
    purged = await task_repo.purge_finished(db, (now or utcnow()) - timedelta(days=1))
    await db.commit()
    return purged
