"""M252 (docs/AI.md §18): AI のしごと — a job in the maker's own words, done by the bot with the
connector's tools (fixed to where its answer goes), at a time, its answer posted as the bot. The
model is FakeProvider's scripted tool loop."""

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.ai import jobs, task_repository, tasks
from app.modules.ai.job_tools import MAX_TOOL_CALLS, JobEnv
from app.modules.ai.llm import FakeProvider, LlmError
from app.modules.ai.models import AiRun, AiTask, AiTaskRun
from app.modules.audit.models import AuditLog
from app.modules.calendar.models import CalendarEvent
from app.modules.channels.models import Channel
from app.modules.messages.models import Message
from app.modules.tasks.models import Task
from app.modules.users.models import User
from tests.helpers import make_user
from tests.test_ai import _post
from tests.test_ai_member_tasks import _switch, _world
from tests.test_ai_tasks import _bot_posts, _fake, _runtime

API = "/api/v1"
TOKYO = ZoneInfo("Asia/Tokyo")
CHANNEL_TOOLS = {
    "read_channel",
    "read_thread",
    "search_messages",
    "list_tasks",
    "list_deadlines",
    "list_events",
}


def _env(app: FastAPI) -> JobEnv:
    return JobEnv(
        settings=app.state.settings,
        limiters=app.state.limiters,
        search_gate=getattr(app.state, "search_gate", None),
    )


async def _work(app: FastAPI, *, now: datetime | None = None) -> int:
    return await tasks.process_due(
        app.state.db, _runtime(app), app.state.paper_http, now=now, env=_env(app)
    )


def _job(**fields: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "name": "朝のまとめ",
        "prompt": "#papers の新しい話を 3 行でまとめて",
        "schedule": {"kind": "daily", "time": "09:00"},
        "destination": "me",
    }
    body.update(fields)
    return body


async def _make(client: AsyncClient, **fields: Any) -> dict[str, Any]:
    made = await client.post(f"{API}/ai-jobs", json=_job(**fields))
    assert made.status_code == 201, made.text
    out: dict[str, Any] = made.json()
    return out


async def _run_now(client: AsyncClient, job_id: str, *, preview: bool = False) -> dict[str, Any]:
    started = await client.post(f"{API}/ai-jobs/{job_id}/{'preview' if preview else 'run'}")
    assert started.status_code == 202, started.text
    out: dict[str, Any] = started.json()
    return out


async def _run_row(db: AsyncSession, run_id: str) -> AiTaskRun:
    row = (
        await db.execute(
            select(AiTaskRun)
            .where(AiTaskRun.id == uuid.UUID(run_id))
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    return row


async def _posts_in(db: AsyncSession, channel_id: str) -> list[Message]:
    rows = await db.execute(
        select(Message)
        .where(Message.channel_id == uuid.UUID(channel_id), Message.type == "user")
        .order_by(Message.seq)
        .execution_options(populate_existing=True)
    )
    return list(rows.scalars().all())


# --- a job for me ---------------------------------------------------------------------------------


async def test_a_job_for_me_reads_as_its_maker_and_posts_to_my_dm_with_the_bot(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    w = await _world(client, db, as_user)
    as_user(w["alice"])
    await _post(client, w["cid"], "新しいデータセットの話")
    job = await _make(client)
    assert job["destination"] == "me" and job["owner_id"] == str(w["alice"].id)
    assert job["can_write"] is False and job["web_search"] is False
    dm = (
        await db.execute(select(Channel).where(Channel.id == uuid.UUID(job["channel_id"])))
    ).scalar_one()
    assert dm.type == "dm"
    provider = _fake(
        app,
        agent_steps=[
            [("read_channel", {"channel": "papers", "limit": 5})],
            "データセットの話がありました。",
        ],
    )
    run = await _run_now(client, job["id"])
    assert await _work(app) == 1

    (request,) = provider.agent_requests
    assert request.user == "#papers の新しい話を 3 行でまとめて"
    assert "アリス" in request.system or "alice" in request.system
    assert "DM" in request.system and "作れない" in request.system
    names = {t.name for t in request.tools}
    assert "list_channels" in names and "read_channel" in names  # every read tool
    assert not names & {"create_task", "create_event", "create_reminder", "post_message"}
    ((tool, _, reply),) = provider.tool_replies
    assert tool == "read_channel" and not reply.is_error and "新しいデータセットの話" in reply.text

    (post,) = await _posts_in(db, job["channel_id"])
    assert str(post.sender_id) == w["agent"]["bot_user_id"]
    assert post.body == "**朝のまとめ**\n\nデータセットの話がありました。"
    row = await _run_row(db, run["id"])
    assert row.status == "posted" and row.message_id == post.id and row.tool_calls == 1
    ai_run = (await db.execute(select(AiRun).where(AiRun.id == row.ai_run_id))).scalar_one()
    assert ai_run.kind == "job" and ai_run.requester_id == w["alice"].id
    assert ai_run.status == "done" and ai_run.reserved_usd == 0
    audited = (
        await db.execute(select(AuditLog).where(AuditLog.action == "ai.job_tool_call"))
    ).scalar_one()
    assert audited.actor_id == w["alice"].id and str(audited.target_id) == str(row.id)
    assert audited.details["tool"] == "read_channel" and "新しい" not in str(audited.details)

    listed = (await client.get(f"{API}/ai-jobs")).json()
    assert [j["id"] for j in listed] == [job["id"]]
    assert listed[0]["last_status"] == "posted" and listed[0]["next_run_at"] is not None
    history = (await client.get(f"{API}/ai-jobs/{job['id']}/runs")).json()
    assert history[0]["body"].startswith("**朝のまとめ**") and history[0]["tool_calls"] == 1


async def test_a_job_for_me_sees_private_conversations_only_with_a_bot_allowed_to(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    w = await _world(client, db, as_user)
    as_user(w["alice"])
    dm = await client.post(f"{API}/dms", json={"user_ids": [str(w["bob"].id)]})
    assert dm.status_code in (200, 201), dm.text
    await _post(client, dm.json()["id"], "ふたりだけの話")
    job = await _make(client)
    provider = _fake(app, agent_steps=[[("read_channel", {"channel": "@bob"})], "x"])
    await _run_now(client, job["id"])
    await _work(app)
    ((_, _, reply),) = provider.tool_replies
    assert reply.is_error and "ふたりだけの話" not in reply.text

    as_user(w["root"])
    allowed = await client.patch(
        f"{API}/admin/ai/agents/{w['agent']['id']}", json={"allow_private": True}
    )
    assert allowed.status_code == 200, allowed.text
    as_user(w["alice"])
    provider = _fake(app, agent_steps=[[("read_channel", {"channel": "@bob"})], "x"])
    await _run_now(client, job["id"])
    await _work(app)
    ((_, _, reply),) = provider.tool_replies
    assert not reply.is_error and "ふたりだけの話" in reply.text


# --- a job for a channel --------------------------------------------------------------------------


async def test_a_channel_job_reads_only_its_channel(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    w = await _world(client, db, as_user)
    as_user(w["alice"])
    other = await client.post(f"{API}/channels", json={"name": "secret-talk"})
    secret = await _post(client, other.json()["id"], "ひみつの計画")
    await _post(client, w["cid"], "公開の計画")
    job = await _make(client, destination="channel", channel_id=w["cid"])
    assert job["destination"] == "channel" and job["channel_id"] == w["cid"]
    provider = _fake(
        app,
        agent_steps=[
            [("read_channel", {})],
            [("search_messages", {"query": "in:#secret-talk 計画"})],
            [("read_thread", {"message_id": secret["id"]})],
            [("read_channel", {"channel": "secret-talk"})],
            "今週は「公開の計画」の話がありました。",
        ],
    )
    await _run_now(client, job["id"])
    await _work(app)
    (request,) = provider.agent_requests
    assert {t.name for t in request.tools} == CHANNEL_TOOLS
    assert "#papers" in request.system
    replies = provider.tool_replies
    assert "公開の計画" in replies[0][2].text and "ひみつ" not in replies[0][2].text
    assert "ひみつ" not in replies[1][2].text
    assert replies[2][2].is_error and "ひみつ" not in replies[2][2].text
    assert replies[3][2].is_error  # its arguments have no channel to choose
    posts = await _posts_in(db, w["cid"])
    assert posts[-1].body.endswith("今週は「公開の計画」の話がありました。")

    # Its channel's members see it, read only; its maker and the channel's owner manage it.
    as_user(w["bob"])
    seen = (await client.get(f"{API}/channels/{w['cid']}/ai-jobs")).json()
    assert [(j["id"], j["can_manage"], j["prompt"]) for j in seen] == [
        (job["id"], False, "#papers の新しい話を 3 行でまとめて")
    ]
    assert (await client.patch(f"{API}/ai-jobs/{job['id']}", json={"name": "x"})).status_code == 403
    assert (await client.get(f"{API}/ai-jobs")).json() == []
    as_user(w["root"])  # owns the channel
    assert (await client.patch(f"{API}/ai-jobs/{job['id']}", json={"name": "y"})).status_code == 200


async def test_paper_task_apis_never_show_jobs(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    w = await _world(client, db, as_user)
    as_user(w["alice"])
    job = await _make(client, destination="channel", channel_id=w["cid"])
    assert (await client.get(f"{API}/channels/{w['cid']}/ai-tasks")).json() == []
    assert (
        await client.patch(f"{API}/ai-tasks/{job['id']}", json={"name": "x"})
    ).status_code == 404
    assert (await client.post(f"{API}/ai-tasks/{job['id']}/preview")).status_code == 404
    as_user(w["root"])
    assert (await client.get(f"{API}/admin/ai/agents/{w['agent']['id']}/tasks")).json() == []
    # A job is not counted among the bot's 20 paper digests, nor the person's 3.
    assert await task_repository.count_tasks(db, uuid.UUID(w["agent"]["id"])) == 0


# --- writes ---------------------------------------------------------------------------------------


async def test_writes_only_when_allowed_and_only_where_the_answer_goes(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    w = await _world(client, db, as_user)
    as_user(w["alice"])
    mine = await _make(client, can_write=True, prompt="締切が近いものをタスクにして")
    provider = _fake(
        app,
        agent_steps=[
            [("create_task", {"title": "論文を読む", "due": "2026-12-25"})],
            [("create_task", {"title": "論文を読む", "due": "2026-12-25"})],  # the same again
            "論文を読むタスクを作りました。",
        ],
    )
    await _run_now(client, mine["id"])
    await _work(app)
    (request,) = provider.agent_requests
    create_task = next(t for t in request.tools if t.name == "create_task")
    assert "channel" not in create_task.schema["properties"]  # always the maker's own
    made = (await db.execute(select(Task).where(Task.title == "論文を読む"))).scalars().all()
    assert len(made) == 1 and made[0].channel_id is None and made[0].owner_id == w["alice"].id
    (post,) = await _posts_in(db, mine["channel_id"])
    assert "作ったもの：\n- [タスク「論文を読む」](" in post.body and "（12/25）" in post.body

    # A channel job: its board and its calendar, no announcement of the event in the maker's name.
    there = await _make(client, destination="channel", channel_id=w["cid"], can_write=True)
    provider = _fake(
        app,
        agent_steps=[
            [
                ("create_task", {"title": "発表の準備", "assignees": ["bob"]}),
                ("create_event", {"title": "勉強会", "start": "2026-12-24T15:00"}),
            ],
            "準備のタスクと勉強会の予定を作りました。",
        ],
    )
    await _run_now(client, there["id"])
    await _work(app)
    task = (await db.execute(select(Task).where(Task.title == "発表の準備"))).scalar_one()
    event = (
        await db.execute(select(CalendarEvent).where(CalendarEvent.title == "勉強会"))
    ).scalar_one()
    assert str(task.channel_id) == w["cid"] and str(event.channel_id) == w["cid"]
    posts = await _posts_in(db, w["cid"])
    assert [str(p.sender_id) for p in posts] == [w["agent"]["bot_user_id"]]
    assert "- [予定「勉強会」](" in posts[0].body and "（12/24 15:00）" in posts[0].body


async def test_a_preview_makes_nothing_and_posts_nothing(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    w = await _world(client, db, as_user)
    as_user(w["alice"])
    job = await _make(client, can_write=True)
    _fake(
        app,
        agent_steps=[
            [("create_reminder", {"text": "論文を出す", "when": "2026-12-24T09:00"})],
            "リマインダーを作ります。",
        ],
    )
    run = await _run_now(client, job["id"], preview=True)
    await _work(app)
    seen = (await client.get(f"{API}/ai-job-runs/{run['id']}")).json()
    assert seen["status"] == "preview"
    assert (
        "作るはずのもの（試しなので作っていません）：\n- リマインダー「論文を出す」（12/24 9:00）"
        in seen["body"].replace("09:00", "9:00")
    )
    assert seen["actions"][0]["dry_run"] is True and seen["actions"][0]["kind"] == "reminder"
    assert await _posts_in(db, job["channel_id"]) == []
    listed = (await client.get(f"{API}/ai-jobs")).json()
    assert listed[0]["last_status"] is None  # a preview is not the last run


async def test_a_failure_after_something_was_made_is_not_tried_again(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    w = await _world(client, db, as_user)
    as_user(w["alice"])
    job = await _make(client, can_write=True)
    _fake(
        app,
        agent_steps=[
            [("create_task", {"title": "一度だけ"})],
            LlmError("API の利用が混み合っています", retryable=True),
        ],
    )
    run = await _run_now(client, job["id"])
    await _work(app)
    row = await _run_row(db, run["id"])
    assert row.status == "failed" and row.error is not None and row.error.startswith(jobs.STOPPED)
    assert row.actions is not None and row.actions[0]["title"] == "一度だけ"
    assert (
        len((await db.execute(select(Task).where(Task.title == "一度だけ"))).scalars().all()) == 1
    )

    # Before anything was made, a temporary failure waits and is tried again.
    _fake(app, agent_steps=[LlmError("API の利用が混み合っています", retryable=True)])
    run = await _run_now(client, job["id"])
    await _work(app)
    row = await _run_row(db, run["id"])
    assert row.status == "pending" and row.next_attempt_at is not None

    # Out of requests after something was made: no answer, but what was made is still posted (the
    # last request's own tool calls are never run).
    job = await _make(client, can_write=True, name="もう一つ")
    provider = _fake(
        app,
        agent_steps=[[("create_task", {"title": "最後まで"})]]
        + [[("create_task", {"title": "読まれない"})]] * (jobs.MAX_STEPS - 1),
    )
    provider.errors.clear()
    run = await _run_now(client, job["id"])
    await _work(app)
    row = await _run_row(db, run["id"])
    assert row.status == "posted" and row.body is not None and jobs.NO_ANSWER in row.body
    titles = [a["title"] for a in row.actions or []]
    assert titles[0] == "最後まで" and len(titles) == jobs.MAX_STEPS - 1


# --- answers --------------------------------------------------------------------------------------


async def test_nothing_to_say_posts_nothing_and_mentions_call_no_one(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    w = await _world(client, db, as_user)
    as_user(w["alice"])
    job = await _make(client, destination="channel", channel_id=w["cid"])
    _fake(app, agent_steps=["  \n"])
    run = await _run_now(client, job["id"])
    await _work(app)
    assert (await _run_row(db, run["id"])).status == "empty"
    assert await _posts_in(db, w["cid"]) == []

    _fake(app, agent_steps=[f"<!channel> 見てください <@{w['bob'].id}>"])
    await _run_now(client, job["id"])
    await _work(app)
    (post,) = await _posts_in(db, w["cid"])
    assert "<!channel>" not in post.body and "\uff1c!channel>" in post.body
    assert f"<@{w['bob'].id}>" not in post.body


async def test_the_tool_loop_has_its_limits(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    w = await _world(client, db, as_user)
    as_user(w["alice"])
    job = await _make(client, destination="channel", channel_id=w["cid"])
    provider = _fake(app, agent_steps=[[("read_channel", {})] * (MAX_TOOL_CALLS + 1), "まとめ"])
    await _run_now(client, job["id"])
    await _work(app)
    replies = provider.tool_replies
    assert not replies[MAX_TOOL_CALLS - 1][2].is_error and replies[MAX_TOOL_CALLS][2].is_error

    # Still calling tools when the requests run out: no answer, nothing posted.
    _fake(app, agent_steps=[[("read_channel", {})]] * jobs.MAX_STEPS)
    run = await _run_now(client, job["id"])
    await _work(app)
    row = await _run_row(db, run["id"])
    assert row.status == "failed" and row.error == jobs.NO_ANSWER


async def test_the_answer_kept_before_a_crash_is_posted_without_the_model(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    w = await _world(client, db, as_user)
    as_user(w["alice"])
    job = await _make(client)
    provider = _fake(app)
    run = await _run_now(client, job["id"])
    await db.execute(
        update(AiTaskRun)
        .where(AiTaskRun.id == uuid.UUID(run["id"]))
        .values(body="**朝のまとめ**\n\n保存した答え")
    )
    await db.commit()
    await _work(app)
    assert provider.agent_requests == []
    (post,) = await _posts_in(db, job["channel_id"])
    assert post.body.endswith("保存した答え")


# --- schedules ------------------------------------------------------------------------------------


def test_once_and_monthly_slots() -> None:
    after = datetime(2027, 1, 15, 0, 0, tzinfo=UTC)
    once = {"kind": "once", "at": "2027-01-20T08:30"}
    assert jobs.next_job_slot(once, "Asia/Tokyo", after) == datetime(
        2027, 1, 20, 8, 30, tzinfo=TOKYO
    )
    assert jobs.next_job_slot(once, "Asia/Tokyo", datetime(2027, 2, 1, tzinfo=UTC)) is None
    monthly = {"kind": "monthly", "day": 31, "time": "18:00"}
    assert jobs.next_job_slot(monthly, "Asia/Tokyo", datetime(2027, 2, 1, tzinfo=UTC)) == datetime(
        2027, 2, 28, 18, 0, tzinfo=TOKYO
    )
    assert jobs.schedule_text({"kind": "weekly", "weekdays": [0, 3], "time": "09:00"}) == (
        "毎週 月・木 09:00"
    )


async def test_a_once_job_runs_once_then_is_done(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    w = await _world(client, db, as_user)
    as_user(w["alice"])
    past = await client.post(
        f"{API}/ai-jobs", json=_job(schedule={"kind": "once", "at": "2020-01-01T09:00"})
    )
    assert past.status_code == 400 and past.json()["error"]["code"] == "ai_job_time_past"
    soon = (datetime.now(TOKYO) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
    job = await _make(client, schedule={"kind": "once", "at": soon})
    async with app.state.db.session_factory() as session:
        assert await tasks.plan_due(session, now=datetime.now(UTC) + timedelta(hours=2)) == 1
    _fake(app, agent_steps=["一度だけの答え"])
    await _work(app)
    (shown,) = (await client.get(f"{API}/ai-jobs")).json()
    assert shown["done"] is True and shown["enabled"] is False and shown["next_run_at"] is None
    assert shown["last_status"] == "posted"
    # Its time still ahead (the run was early here): resuming plans it again at that time.
    again = await client.patch(f"{API}/ai-jobs/{job['id']}", json={"enabled": True})
    assert again.status_code == 200 and again.json()["done"] is False
    await client.patch(f"{API}/ai-jobs/{job['id']}", json={"enabled": False})
    await db.execute(
        update(AiTask)
        .where(AiTask.id == uuid.UUID(job["id"]))
        .values(schedule={"kind": "once", "at": "2020-01-01T09:00"})
    )
    await db.commit()
    past_again = await client.patch(f"{API}/ai-jobs/{job['id']}", json={"enabled": True})
    assert past_again.status_code == 400
    assert past_again.json()["error"]["code"] == "ai_job_time_past"
    later = (datetime.now(TOKYO) + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")
    moved = await client.patch(
        f"{API}/ai-jobs/{job['id']}",
        json={"schedule": {"kind": "once", "at": later}, "enabled": True},
    )
    assert moved.status_code == 200 and moved.json()["done"] is False


# --- who and how many -----------------------------------------------------------------------------


async def test_who_may_make_jobs_and_how_many(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    w = await _world(client, db, as_user)
    guest = await make_user(db, "guesto", role="guest")
    as_user(guest)
    assert (await client.post(f"{API}/ai-jobs", json=_job())).status_code == 403
    as_user(w["carol"])  # not in #papers
    refused = await client.post(
        f"{API}/ai-jobs", json=_job(destination="channel", channel_id=w["cid"])
    )
    assert refused.status_code in (403, 404)
    as_user(w["alice"])
    made = [await _make(client, name=f"しごと {n}") for n in range(jobs.MAX_JOBS_PER_PERSON)]
    over = await client.post(f"{API}/ai-jobs", json=_job())
    assert over.status_code == 409 and over.json()["error"]["code"] == "too_many_ai_jobs"
    # A paused one is not counted; resuming it counts again.
    await client.patch(f"{API}/ai-jobs/{made[0]['id']}", json={"enabled": False})
    await _make(client, name="11 件目")
    resumed = await client.patch(f"{API}/ai-jobs/{made[0]['id']}", json={"enabled": True})
    assert resumed.status_code == 409
    # The administrator's switch.
    as_user(w["root"])
    await _switch(client, False)
    as_user(w["alice"])
    off = await client.post(f"{API}/ai-jobs", json=_job())
    assert off.status_code == 403 and off.json()["error"]["code"] == "ai_member_tasks_disabled"
    assert (
        await client.patch(f"{API}/ai-jobs/{made[1]['id']}", json={"enabled": False})
    ).status_code == 200
    # Web search only with a bot allowed to.
    as_user(w["root"])
    await _switch(client, True)
    as_user(w["alice"])
    await client.delete(f"{API}/ai-jobs/{made[2]['id']}")
    searching = await client.post(f"{API}/ai-jobs", json=_job(web_search=True))
    assert searching.status_code == 400
    assert searching.json()["error"]["code"] == "ai_web_search_not_allowed"


async def test_a_job_stops_when_its_maker_leaves_the_channel(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    w = await _world(client, db, as_user)
    as_user(w["alice"])
    job = await _make(client, destination="channel", channel_id=w["cid"])
    run = await _run_now(client, job["id"])
    left = await client.post(f"{API}/channels/{w['cid']}/leave")
    assert left.status_code in (200, 204), left.text
    provider = _fake(app)
    await _work(app)
    row = await _run_row(db, run["id"])
    assert row.status == "failed" and row.error == tasks.OWNER_GONE
    assert provider.agent_requests == []


async def test_a_job_over_the_budget_sends_nothing(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    w = await _world(client, db, as_user)
    as_user(w["alice"])
    job = await _make(client)
    provider = _fake(app)
    _runtime(app).monthly_budget_usd = 0.01
    run = await _run_now(client, job["id"])
    await _work(app)
    row = await _run_row(db, run["id"])
    assert row.status == "failed" and row.error == tasks.OVER_BUDGET
    assert provider.agent_requests == []
    rows = (await db.execute(select(AiTask).where(AiTask.kind == "job"))).scalars().all()
    assert len(rows) == 1


async def test_bot_posts_helper_still_counts_only_the_bot(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    """A job's post is an ordinary post of the bot (the same helper as the paper digest's)."""
    w = await _world(client, db, as_user)
    as_user(w["alice"])
    job = await _make(client, destination="channel", channel_id=w["cid"])
    _fake(app, agent_steps=["こんにちは"])
    await _run_now(client, job["id"])
    await _work(app)
    posts = await _bot_posts(db, w["agent"]["bot_user_id"])
    assert [p.body for p in posts] == ["**朝のまとめ**\n\nこんにちは"]
    assert isinstance(FakeProvider, type)
