"""M196 (docs/AI.md §15): scheduled tasks of AI bots, the paper digest, end to end against the
database. The paper services are an httpx MockTransport and the model a FakeProvider: nothing
here touches the network."""

import asyncio
import json
import re
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import utcnow
from app.modules.ai import tasks
from app.modules.ai.llm import AiRuntime, FakeProvider, LlmError, LlmRequest
from app.modules.ai.models import AiRun, AiTask, AiTaskItem, AiTaskRun
from app.modules.ai.papers import PaperHttp
from app.modules.messages.models import Message
from app.modules.users.models import User
from tests.helpers import make_user
from tests.test_ai_task_papers import ARXIV_XML, CROSSREF_JSON, OPENALEX_JSON

API = "/api/v1"


# --- helpers ------------------------------------------------------------------------------------


def _runtime(app: FastAPI) -> AiRuntime:
    runtime: AiRuntime = app.state.ai
    return runtime


def _picks(*numbers: int) -> Callable[[LlmRequest], str]:
    def reply(request: LlmRequest) -> str:
        return json.dumps(
            {
                "picks": [
                    {"n": n, "summary": f"要約 {n} の 1 行目\n2 行目", "relation": f"関係 {n}"}
                    for n in numbers
                ]
            },
            ensure_ascii=False,
        )

    return reply


def _fake(app: FastAPI, **kwargs: Any) -> FakeProvider:
    provider = FakeProvider(**kwargs)
    _runtime(app).provider = provider
    return provider


def _papers(app: FastAPI, routes: dict[str, Any] | None = None) -> list[httpx.Request]:
    """The paper services answer from `routes` (by host); unknown hosts answer 503."""
    seen: list[httpx.Request] = []
    table = routes if routes is not None else {"export.arxiv.org": ARXIV_XML}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        body = table.get(request.url.host)
        if body is None:
            return httpx.Response(503)
        if isinstance(body, bytes):
            return httpx.Response(200, content=body)
        return httpx.Response(200, json=body)

    async def no_sleep(_: float) -> None:
        return None

    app.state.paper_http = PaperHttp(
        user_agent="Taylis-Papers/test", transport=httpx.MockTransport(handler), sleep=no_sleep
    )
    return seen


async def _work(app: FastAPI, *, now: datetime | None = None) -> int:
    return await tasks.process_due(app.state.db, _runtime(app), app.state.paper_http, now=now)


async def _setup(
    client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None], **agent: Any
) -> tuple[User, dict[str, Any], str]:
    root = await make_user(db, "root", role="admin")
    as_user(root)
    response = await client.post(
        f"{API}/admin/ai/agents",
        json={
            "username": "ai-claude",
            "name": "Claude, do it.",
            "character": "",
            "model": "claude-opus-5-5",
            **agent,
        },
    )
    assert response.status_code == 201, response.text
    created = await client.post(f"{API}/channels", json={"name": "papers"})
    assert created.status_code == 201, created.text
    return root, response.json(), str(created.json()["id"])


def _task_body(channel_id: str, **fields: Any) -> dict[str, Any]:
    return {
        "name": "論文ピックアップ",
        "channel_id": channel_id,
        "instructions": "歯科の 3D モデルと追跡に関係するもの。",
        "keywords": ["intraoral scan", "tooth tracking"],
        "schedule": {"kind": "weekly", "weekdays": [0], "time": "09:00"},
        "tz": "Asia/Tokyo",
        "max_items": 3,
        "sources": {"arxiv": True, "openalex": False, "crossref": False},
        **fields,
    }


async def _task(client: AsyncClient, agent_id: str, channel_id: str, **fields: Any) -> Any:
    response = await client.post(
        f"{API}/admin/ai/agents/{agent_id}/tasks", json=_task_body(channel_id, **fields)
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _bot_posts(db: AsyncSession, bot_id: str) -> list[Message]:
    rows = await db.execute(
        select(Message)
        .where(Message.sender_id == uuid.UUID(bot_id), Message.type == "user")
        .order_by(Message.seq)
        .execution_options(populate_existing=True)
    )
    return list(rows.scalars().all())


async def _runs(db: AsyncSession) -> list[AiTaskRun]:
    rows = await db.execute(
        select(AiTaskRun).order_by(AiTaskRun.created_at).execution_options(populate_existing=True)
    )
    return list(rows.scalars().all())


async def _ai_runs(db: AsyncSession) -> list[AiRun]:
    rows = await db.execute(
        select(AiRun).order_by(AiRun.created_at).execution_options(populate_existing=True)
    )
    return list(rows.scalars().all())


async def _items(db: AsyncSession) -> list[AiTaskItem]:
    rows = await db.execute(select(AiTaskItem).execution_options(populate_existing=True))
    return list(rows.scalars().all())


# --- admin API ----------------------------------------------------------------------------------


async def test_admin_api_and_permissions(
    client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    root, agent, channel_id = await _setup(client, db, as_user)
    task = await _task(client, agent["id"], channel_id)
    assert task["kind"] == "paper_digest"
    assert task["sources"] == {
        "arxiv": True,
        "openalex": False,
        "crossref": False,
        "pubmed": False,
        "jstage": False,
        "web_search": False,
    }
    assert task["last_status"] is None and task["open_run_id"] is None
    # Monday 09:00 in Tokyo.
    next_run = datetime.fromisoformat(task["next_run_at"]).astimezone(UTC)
    assert next_run.weekday() == 0 and next_run.hour == 0
    # The bot joined the channel.
    members = await client.get(f"{API}/channels/{channel_id}/members")
    assert agent["bot_user_id"] in {m["user_id"] for m in members.json()}

    listed = await client.get(f"{API}/admin/ai/agents/{agent['id']}/tasks")
    assert [t["id"] for t in listed.json()] == [task["id"]]
    patched = await client.patch(
        f"{API}/admin/ai/tasks/{task['id']}",
        json={
            "max_items": 5,
            "schedule": {"kind": "daily", "time": "08:30"},
            "venues": [{"name": "Journal of Dentistry", "issn": "03005712"}],
            "feeds": [{"url": "https://example.org/rss", "name": "MIA"}],
        },
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["max_items"] == 5
    assert patched.json()["venues"] == [
        {"name": "Journal of Dentistry", "issn": "0300-5712", "openalex_id": None}
    ]
    assert patched.json()["schedule"] == {"kind": "daily", "time": "08:30"}

    # Bad input.
    for body in (
        _task_body(channel_id, keywords=[], venues=[], feeds=[]),
        _task_body(channel_id, feeds=[{"url": "http://127.0.0.1/rss"}]),
        _task_body(channel_id, feeds=[{"url": "file:///etc/passwd"}]),
        _task_body(channel_id, max_items=11),
        _task_body(channel_id, arxiv_categories=["cs.CV; DROP"]),
        _task_body(channel_id, venues=[{"name": "X", "issn": "12"}]),
    ):
        bad = await client.post(f"{API}/admin/ai/agents/{agent['id']}/tasks", json=body)
        assert bad.status_code == 422, body
    emptied = await client.patch(
        f"{API}/admin/ai/tasks/{task['id']}", json={"keywords": [], "venues": [], "feeds": []}
    )
    assert emptied.status_code == 400 and emptied.json()["error"]["code"] == "validation_error"

    # A DM is not a target; a private channel needs allow_private.
    alice = await make_user(db, "alice")
    dm = await client.post(f"{API}/dms", json={"user_ids": [str(alice.id)]})
    assert dm.status_code in (200, 201), dm.text
    refused = await client.post(
        f"{API}/admin/ai/agents/{agent['id']}/tasks", json=_task_body(str(dm.json()["id"]))
    )
    assert refused.status_code == 400
    assert refused.json()["error"]["code"] == "ai_task_channel_unsupported"
    private = await client.post(f"{API}/channels", json={"name": "secret", "type": "private"})
    refused = await client.post(
        f"{API}/admin/ai/agents/{agent['id']}/tasks", json=_task_body(str(private.json()["id"]))
    )
    assert refused.status_code == 400
    assert refused.json()["error"]["code"] == "ai_private_not_allowed"

    # Members are not administrators.
    as_user(alice)
    for method, path in (
        ("GET", f"/admin/ai/agents/{agent['id']}/tasks"),
        ("POST", f"/admin/ai/agents/{agent['id']}/tasks"),
        ("PATCH", f"/admin/ai/tasks/{task['id']}"),
        ("DELETE", f"/admin/ai/tasks/{task['id']}"),
        ("POST", f"/admin/ai/tasks/{task['id']}/run"),
        ("POST", f"/admin/ai/tasks/{task['id']}/preview"),
        ("GET", f"/admin/ai/tasks/{task['id']}/runs"),
        ("GET", f"/admin/ai/task-runs/{uuid.uuid4()}"),
        ("GET", "/admin/ai/venues?q=dentistry"),
    ):
        response = await client.request(method, f"{API}{path}", json={})
        assert response.status_code == 403, (method, path, response.text)

    as_user(root)
    assert (await client.get(f"{API}/admin/ai/task-runs/{uuid.uuid4()}")).status_code == 404
    deleted = await client.delete(f"{API}/admin/ai/tasks/{task['id']}")
    assert deleted.status_code == 204
    missing = await client.patch(f"{API}/admin/ai/tasks/{task['id']}", json={"max_items": 2})
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "ai_task_not_found"


async def test_venue_lookup(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    await _setup(client, db, as_user)
    seen = _papers(
        app,
        {
            "api.openalex.org": {
                "results": [
                    {
                        "id": "https://openalex.org/S123",
                        "display_name": "Journal of Dentistry",
                        "issn_l": "0300-5712",
                        "issn": ["0300-5712", "1879-176X"],
                        "host_organization_name": "Elsevier BV",
                        "type": "journal",
                        "works_count": 9000,
                    }
                ]
            }
        },
    )
    found = await client.get(f"{API}/admin/ai/venues", params={"q": "journal of dentistry"})
    assert found.status_code == 200, found.text
    assert found.json() == [
        {
            "name": "Journal of Dentistry",
            "issn": "0300-5712",
            "openalex_id": "S123",
            "publisher": "Elsevier BV",
            "type": "journal",
            "works_count": 9000,
        }
    ]
    assert seen[0].url.path == "/sources"
    _papers(app, {})
    failed = await client.get(f"{API}/admin/ai/venues", params={"q": "journal"})
    assert failed.status_code == 502 and failed.json()["error"]["code"] == "ai_venue_lookup_failed"


# --- scheduling ---------------------------------------------------------------------------------


async def test_one_run_per_slot_with_two_workers_and_restarts(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    _, agent, channel_id = await _setup(client, db, as_user)
    task = await _task(client, agent["id"], channel_id)
    slot = datetime.fromisoformat(task["next_run_at"])
    moment = slot + timedelta(seconds=5)

    async def plan() -> int:
        async with app.state.db.session_factory() as session:
            return await tasks.plan_due(session, now=moment)

    # Two workers at once, then a "restart" that plans again: one run for the slot.
    planned = await asyncio.gather(plan(), plan())
    assert sorted(planned) == [0, 1]
    assert await plan() == 0
    runs = await _runs(db)
    assert [(r.trigger, r.slot) for r in runs] == [("schedule", slot)]
    row = await db.get(AiTask, uuid.UUID(task["id"]), populate_existing=True)
    assert row is not None and row.next_run_at == slot + timedelta(days=7)

    # The slot row is unique even if a planner lost its lock: inserting it again does nothing.
    from app.modules.ai import task_repository

    assert await task_repository.insert_slot_run(db, row.id, slot, moment) is None
    await db.rollback()


async def test_missed_slots_run_once(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    _, agent, channel_id = await _setup(client, db, as_user)
    task = await _task(client, agent["id"], channel_id)
    slot = datetime.fromisoformat(task["next_run_at"])
    # The server was down for three weeks and some days.
    moment = slot + timedelta(days=23)
    async with app.state.db.session_factory() as session:
        assert await tasks.plan_due(session, now=moment) == 1
    async with app.state.db.session_factory() as session:
        assert await tasks.plan_due(session, now=moment + timedelta(minutes=1)) == 0
    runs = await _runs(db)
    assert len(runs) == 1 and runs[0].slot == slot
    row = await db.get(AiTask, uuid.UUID(task["id"]), populate_existing=True)
    assert row is not None and row.next_run_at > moment
    assert row.next_run_at - moment <= timedelta(days=7)


async def test_paused_tasks_are_not_planned(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    _, agent, channel_id = await _setup(client, db, as_user)
    task = await _task(client, agent["id"], channel_id, enabled=False)
    moment = datetime.fromisoformat(task["next_run_at"]) + timedelta(days=1)
    async with app.state.db.session_factory() as session:
        assert await tasks.plan_due(session, now=moment) == 0


# --- running ------------------------------------------------------------------------------------


async def _scheduled_run(app: FastAPI, task: dict[str, Any]) -> datetime:
    slot = datetime.fromisoformat(task["next_run_at"])
    async with app.state.db.session_factory() as session:
        assert await tasks.plan_due(session, now=slot + timedelta(seconds=1)) == 1
    return slot


async def test_a_scheduled_run_posts_the_picks(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    _, agent, channel_id = await _setup(client, db, as_user)
    seen = _papers(
        app,
        {
            "export.arxiv.org": ARXIV_XML,
            "api.openalex.org": OPENALEX_JSON,
            "api.crossref.org": CROSSREF_JSON,
        },
    )
    provider = _fake(app, reply=_picks(2, 99, 1))
    task = await _task(
        client,
        agent["id"],
        channel_id,
        sources={"arxiv": True, "openalex": True, "crossref": True},
    )
    await _scheduled_run(app, task)
    assert await _work(app) == 1

    # One request to the model: the lab's instructions and the numbered candidates, nothing else.
    assert len(provider.requests) == 1
    request = provider.requests[0]
    assert request.model == "claude-opus-5-5" and request.effort == "medium"
    assert not request.web_search
    assert "歯科の 3D モデルと追跡に関係するもの。" in request.user
    numbers = re.findall(r"^\[(\d+)\] 題名: (.+)$", request.user, re.MULTILINE)
    titles = [t for _, t in numbers]
    # arXiv's preprint and OpenAlex's record of it are one candidate.
    assert titles.count("Point Cloud Registration for Dental Models") == 1
    assert len(titles) == 5

    posts = await _bot_posts(db, agent["bot_user_id"])
    assert len(posts) == 1
    body = posts[0].body
    assert body.startswith("**今週の論文ピックアップ（2 件）**")
    assert f"**1.** [{titles[1]}](" in body and f"**2.** [{titles[0]}](" in body
    assert body.index(titles[1]) < body.index(titles[0])  # the model's order
    assert "研究室との関係：関係 2" in body
    assert "99" not in body.split("\n")[0]
    assert posts[0].mentioned_user_ids in (None, [])

    runs = await _runs(db)
    assert runs[0].status == "posted" and runs[0].message_id == posts[0].id
    assert runs[0].candidate_count == 5 and runs[0].picked_count == 2
    assert runs[0].candidates is None  # not kept once the run ended
    assert set(runs[0].source_counts or {}) == {"arxiv", "openalex", "crossref"}
    items = await _items(db)
    assert len(items) == 2 and all(i.message_id == posts[0].id for i in items)
    ai_runs = await _ai_runs(db)
    assert [(r.kind, r.status) for r in ai_runs] == [("paper_digest", "done")]
    assert ai_runs[0].cost_usd > 0 and ai_runs[0].reserved_usd == 0
    assert ai_runs[0].requester_id == uuid.UUID(agent["bot_user_id"])
    row = await db.get(AiTask, uuid.UUID(task["id"]), populate_existing=True)
    assert row is not None and row.last_status == "posted" and row.covered_until is not None
    listed = await client.get(f"{API}/admin/ai/agents/{agent['id']}/tasks")
    assert listed.json()[0]["last_cost_usd"] == pytest.approx(float(ai_runs[0].cost_usd))
    user_agents = {r.headers["user-agent"] for r in seen}
    assert user_agents == {"Taylis-Papers/test"}

    # The next run does not offer the posted papers again.
    provider.requests.clear()
    await _scheduled_run(app, {"next_run_at": row.next_run_at.isoformat()})
    assert await _work(app) == 1
    again = re.findall(r"^\[\d+\] 題名: (.+)$", provider.requests[0].user, re.MULTILINE)
    assert titles[0] not in again and titles[1] not in again
    assert len(again) == 3


async def test_a_retry_after_a_crash_posts_once(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    _, agent, channel_id = await _setup(client, db, as_user)
    _papers(app)
    provider = _fake(app, reply=_picks(1))
    task = await _task(client, agent["id"], channel_id)
    await _scheduled_run(app, task)
    assert await _work(app) == 1
    run = (await _runs(db))[0]
    message_id = run.message_id
    # As if the process died after posting but before the run was marked: a lease that ran out
    # with the post text kept. The retry posts with the same client_msg_id: no second message.
    await db.execute(
        update(AiTaskRun)
        .where(AiTaskRun.id == run.id)
        .values(
            status="running",
            body="**今週の論文ピックアップ（1 件）**\n\nsame",
            picks=[],
            locked_until=utcnow() - timedelta(minutes=1),
        )
    )
    await db.commit()
    assert await _work(app) == 1
    posts = await _bot_posts(db, agent["bot_user_id"])
    assert [p.id for p in posts] == [message_id]
    assert len(provider.requests) == 1  # the model was not asked again
    assert (await _runs(db))[0].status == "posted"


async def test_two_workers_claim_a_run_once(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    _, agent, channel_id = await _setup(client, db, as_user)
    _papers(app)
    _fake(app, reply=_picks(1))
    task = await _task(client, agent["id"], channel_id)
    await _scheduled_run(app, task)
    claimed = await asyncio.gather(_work(app), _work(app))
    assert sorted(claimed) == [0, 1]
    assert len(await _bot_posts(db, agent["bot_user_id"])) == 1


async def test_nothing_new_posts_nothing_unless_asked(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    _, agent, channel_id = await _setup(client, db, as_user)
    _papers(app)
    provider = _fake(app, reply=lambda _: '{"picks": []}')
    task = await _task(client, agent["id"], channel_id)
    await _scheduled_run(app, task)
    assert await _work(app) == 1
    assert await _bot_posts(db, agent["bot_user_id"]) == []
    assert (await _runs(db))[0].status == "empty"
    row = await db.get(AiTask, uuid.UUID(task["id"]), populate_existing=True)
    assert row is not None and row.last_status == "empty"

    # With post_when_empty, the short notice.
    await client.patch(f"{API}/admin/ai/tasks/{task['id']}", json={"post_when_empty": True})
    response = await client.post(f"{API}/admin/ai/tasks/{task['id']}/run")
    assert response.status_code == 202, response.text
    assert await _work(app) == 1
    posts = await _bot_posts(db, agent["bot_user_id"])
    assert [p.body for p in posts] == [
        "今週の論文ピックアップ：新しく紹介する論文はありませんでした。"
    ]
    # No candidate at all: the model is not asked.
    _papers(app, {"export.arxiv.org": b'<feed xmlns="http://www.w3.org/2005/Atom"/>'})
    provider.requests.clear()
    await client.post(f"{API}/admin/ai/tasks/{task['id']}/run")
    assert await _work(app) == 1
    assert provider.requests == []


async def test_the_budget_is_kept(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    _, agent, channel_id = await _setup(client, db, as_user)
    _papers(app)
    provider = _fake(app, reply=_picks(1))
    _runtime(app).monthly_budget_usd = 0.01
    task = await _task(client, agent["id"], channel_id)
    await _scheduled_run(app, task)
    assert await _work(app) == 1
    assert provider.requests == []
    run = (await _runs(db))[0]
    assert run.status == "failed" and run.error == "今月の AI の利用上限に達しました"
    assert await _ai_runs(db) == []
    assert await _bot_posts(db, agent["bot_user_id"]) == []
    listed = await client.get(f"{API}/admin/ai/agents/{agent['id']}/tasks")
    assert listed.json()[0]["last_status"] == "failed"
    assert listed.json()[0]["last_error"] == "今月の AI の利用上限に達しました"


async def test_a_bad_answer_is_asked_again_once(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    _, agent, channel_id = await _setup(client, db, as_user)
    _papers(app)
    answers = iter(["I think paper 1 is great!", json.dumps({"picks": [{"n": 2}]})])
    provider = _fake(app, reply=lambda _: next(answers))
    task = await _task(client, agent["id"], channel_id)
    response = await client.post(f"{API}/admin/ai/tasks/{task['id']}/run")
    assert response.status_code == 202
    assert await _work(app) == 1
    assert len(provider.requests) == 2
    assert "JSON だけを返してください" in provider.requests[1].user
    assert len(await _bot_posts(db, agent["bot_user_id"])) == 1
    ai_run = (await _ai_runs(db))[0]
    assert ai_run.input_tokens == 2000  # both calls are counted

    # Twice unreadable: the run fails, nothing is posted.
    provider.reply = lambda _: "still not JSON"
    provider.requests.clear()
    await client.post(f"{API}/admin/ai/tasks/{task['id']}/run")
    assert await _work(app) == 1
    assert len(provider.requests) == 2
    run = (await _runs(db))[-1]
    assert run.status == "failed" and (run.error or "").startswith("AI の答えを読めませんでした")
    assert len(await _bot_posts(db, agent["bot_user_id"])) == 1
    assert (await _ai_runs(db))[-1].status == "failed"


async def test_a_busy_provider_is_tried_again_later(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    _, agent, channel_id = await _setup(client, db, as_user)
    seen = _papers(app)
    provider = _fake(app, reply=_picks(1), errors=[LlmError("混み合っています", retryable=True)])
    task = await _task(client, agent["id"], channel_id)
    await client.post(f"{API}/admin/ai/tasks/{task['id']}/run")
    assert await _work(app) == 1
    run = (await _runs(db))[0]
    assert run.status == "pending" and run.next_attempt_at is not None
    assert run.candidates is not None  # kept: the retry does not fetch again
    fetched = len(seen)
    assert await _work(app, now=run.next_attempt_at + timedelta(seconds=1)) == 1
    assert len(seen) == fetched
    assert len(provider.requests) == 2
    assert len(await _bot_posts(db, agent["bot_user_id"])) == 1
    assert len(await _ai_runs(db)) == 1  # one model run for the task run


async def test_preview_returns_the_post_without_posting(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    _, agent, channel_id = await _setup(client, db, as_user)
    _papers(app)
    _fake(app, reply=_picks(1))
    task = await _task(client, agent["id"], channel_id)
    started = await client.post(f"{API}/admin/ai/tasks/{task['id']}/preview")
    assert started.status_code == 202 and started.json()["status"] == "pending"
    busy = await client.post(f"{API}/admin/ai/tasks/{task['id']}/run")
    assert busy.status_code == 409 and busy.json()["error"]["code"] == "ai_task_busy"
    listed = await client.get(f"{API}/admin/ai/agents/{agent['id']}/tasks")
    assert listed.json()[0]["open_run_id"] == started.json()["id"]
    assert await _work(app) == 1
    run = await client.get(f"{API}/admin/ai/task-runs/{started.json()['id']}")
    body = run.json()
    assert body["status"] == "preview"
    assert body["body"].startswith("**今週の論文ピックアップ（1 件）**")
    assert body["cost_usd"] > 0 and body["picked_count"] == 1
    assert body["source_counts"]["arxiv"]["found"] == 2
    assert await _bot_posts(db, agent["bot_user_id"]) == []
    assert await _items(db) == []
    row = await db.get(AiTask, uuid.UUID(task["id"]), populate_existing=True)
    assert row is not None and row.last_status is None and row.covered_until is None
    # It counts against the budget like any call.
    assert (await _ai_runs(db))[0].cost_usd > Decimal(0)
    history = await client.get(f"{API}/admin/ai/tasks/{task['id']}/runs")
    assert [r["trigger"] for r in history.json()] == ["preview"]
    # A day later its text is gone.
    async with app.state.db.session_factory() as session:
        assert await tasks.purge(session, now=utcnow() + timedelta(days=2)) == 1
    again = await client.get(f"{API}/admin/ai/task-runs/{started.json()['id']}")
    assert again.json()["body"] is None


async def test_the_bot_must_still_be_able_to_post(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    _, agent, channel_id = await _setup(client, db, as_user)
    _papers(app)
    provider = _fake(app, reply=_picks(1))
    task = await _task(client, agent["id"], channel_id)
    removed = await client.delete(f"{API}/channels/{channel_id}/members/{agent['bot_user_id']}")
    assert removed.status_code in (200, 204), removed.text
    await client.post(f"{API}/admin/ai/tasks/{task['id']}/run")
    assert await _work(app) == 1
    run = (await _runs(db))[0]
    assert run.status == "failed" and run.error == "ボットが投稿先のチャンネルから外されています"
    assert provider.requests == []  # nothing was sent anywhere

    # A turned-off bot: no run can be asked for.
    await client.patch(f"{API}/admin/ai/agents/{agent['id']}", json={"enabled": False})
    refused = await client.post(f"{API}/admin/ai/tasks/{task['id']}/run")
    assert refused.status_code == 409


async def test_deleting_the_bot_or_the_task_releases_the_budget(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    _, agent, channel_id = await _setup(client, db, as_user)
    _papers(app)
    gate = asyncio.Event()

    class Slow(FakeProvider):
        async def complete(self, request: LlmRequest) -> Any:
            await gate.wait()
            return await super().complete(request)

    _runtime(app).provider = Slow(reply=_picks(1))
    task = await _task(client, agent["id"], channel_id)
    await client.post(f"{API}/admin/ai/tasks/{task['id']}/run")
    worker = asyncio.create_task(_work(app))
    for _ in range(200):
        if await _ai_runs(db):
            break
        await asyncio.sleep(0.02)
    assert (await _ai_runs(db))[0].reserved_usd > 0
    deleted = await client.delete(f"{API}/admin/ai/agents/{agent['id']}")
    assert deleted.status_code == 204
    gate.set()
    await worker
    ai_run = (await _ai_runs(db))[0]
    assert ai_run.status == "failed" and ai_run.reserved_usd == 0
    assert await db.scalar(select(func.count()).select_from(AiTask)) == 0
    assert await _bot_posts(db, agent["bot_user_id"]) == []


async def test_web_search_extras_need_the_providers_citation(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    from app.modules.ai.llm import WebSource

    _, agent, channel_id = await _setup(client, db, as_user)
    _papers(app)
    reply = json.dumps(
        {
            "picks": [{"n": 1, "summary": "s", "relation": "r"}],
            "extra": [
                {"title": "Found on the web", "url": "https://example.org/p", "summary": "w"},
                {"title": "Invented", "url": "https://invented.example/p", "summary": "x"},
            ],
        }
    )
    provider = _fake(
        app,
        reply=lambda _: reply,
        web_search_requests=2,
        sources=(WebSource(url="https://example.org/p", title="P"),),
    )
    task = await _task(client, agent["id"], channel_id, sources={"arxiv": True, "web_search": True})
    await client.post(f"{API}/admin/ai/tasks/{task['id']}/run")
    assert await _work(app) == 1
    assert provider.requests[0].web_search
    body = (await _bot_posts(db, agent["bot_user_id"]))[0].body
    assert "[Found on the web](https://example.org/p)" in body
    assert "example.org (ウェブ検索)" in body
    assert "Invented" not in body
    assert (await _ai_runs(db))[0].web_search_requests == 2
