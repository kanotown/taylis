"""M250 (docs/AI.md §15.16): a scheduled task that only adds its papers to its database — the
setting (a database required, J-STAGE refused), runs that post nothing and remember only the papers
that went in, a database that cannot be written stopping the run before anything is spent, the
bot no longer needed in the channel, and a repeated attempt doubling nothing. The paper services
and the model are fakes (tests.test_ai_tasks)."""

import uuid
from collections.abc import Callable
from datetime import timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.time import utcnow
from app.modules.ai import task_database
from app.modules.ai.models import AiTask, AiTaskItem
from app.modules.users.models import User
from app.modules.wiki import databases
from tests.test_ai_member_tasks import _make, _plan, _world
from tests.test_ai_task_database import _cells, _classified, _fresh, _papers_database, _run
from tests.test_ai_tasks import _bot_posts, _fake, _papers, _picks, _task_body, _work
from tests.wiki_helpers import query, set_access

API = "/api/v1"


async def _items(db: AsyncSession, task_id: str) -> list[AiTaskItem]:
    rows = await db.execute(
        select(AiTaskItem)
        .where(AiTaskItem.task_id == uuid.UUID(task_id))
        .execution_options(populate_existing=True)
    )
    return list(rows.scalars().all())


async def _task_row(db: AsyncSession, task_id: str) -> AiTask:
    row = await db.get(AiTask, uuid.UUID(task_id), populate_existing=True)
    assert row is not None
    return row


# --- the setting ---------------------------------------------------------------------------------


async def test_a_task_that_does_not_post_needs_a_database_and_no_jstage(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    w = await _world(client, db, as_user)
    as_user(w["alice"])
    database = await _papers_database(client)
    url = f"{API}/channels/{w['cid']}/ai-tasks"
    from tests.test_ai_member_tasks import _body

    refused = await client.post(url, json=_body(post_to_channel=False))
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["code"] == "ai_task_database_required"
    jstage = await client.post(
        url,
        json=_body(
            post_to_channel=False,
            database_id=database["page_id"],
            sources={"arxiv": True, "jstage": True},
        ),
    )
    assert jstage.status_code == 400, jstage.text
    assert jstage.json()["error"]["code"] == "ai_task_jstage_database_only"

    task = await _make(client, w["cid"], post_to_channel=False, database_id=database["page_id"])
    assert task["post_to_channel"] is False and task["database_id"] == database["page_id"]
    # The database cannot be taken away, nor J-STAGE turned on, while it does not post.
    for patch, code in (
        ({"database_id": None}, "ai_task_database_required"),
        ({"sources": {"arxiv": True, "jstage": True}}, "ai_task_jstage_database_only"),
    ):
        changed = await client.patch(f"{API}/ai-tasks/{task['id']}", json=patch)
        assert changed.status_code == 400, changed.text
        assert changed.json()["error"]["code"] == code
    # Both at once with posting again is fine; and a posting task without a database cannot stop.
    back = await client.patch(
        f"{API}/ai-tasks/{task['id']}", json={"post_to_channel": True, "database_id": None}
    )
    assert back.status_code == 200, back.text
    assert back.json()["post_to_channel"] is True and back.json()["database_id"] is None
    stop = await client.patch(f"{API}/ai-tasks/{task['id']}", json={"post_to_channel": False})
    assert stop.status_code == 400 and stop.json()["error"]["code"] == "ai_task_database_required"

    # The administrators' API checks the same; tasks posting as before say so.
    as_user(w["root"])
    admin = await client.post(
        f"{API}/admin/ai/agents/{w['agent']['id']}/tasks",
        json=_task_body(w["cid"], post_to_channel=False),
    )
    assert admin.status_code == 400 and admin.json()["error"]["code"] == "ai_task_database_required"
    listed = (await client.get(f"{API}/admin/ai/agents/{w['agent']['id']}/tasks")).json()
    assert [t["post_to_channel"] for t in listed] == [True]


# --- the runs ------------------------------------------------------------------------------------


async def test_the_papers_go_only_to_the_database(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    w = await _world(client, db, as_user)
    _papers(app)
    provider = _fake(app, reply=_classified({"n": 1, "summary": "a"}, {"n": 2, "summary": "b"}))
    as_user(w["alice"])
    database = await _papers_database(client)
    task = await _make(client, w["cid"], post_to_channel=False, database_id=database["page_id"])
    # The bot need not stay in the channel: nothing is posted there.
    as_user(w["root"])
    left = await client.delete(f"{API}/channels/{w['cid']}/members/{w['agent']['bot_user_id']}")
    assert left.status_code in (200, 204), left.text
    await _plan(app, task["id"], db)
    assert await _work(app) == 1

    assert len(provider.requests) == 1
    assert await _bot_posts(db, w["agent"]["bot_user_id"]) == []
    run = await _run(db)
    assert run.status == "posted" and run.message_id is None and run.error is None
    assert (run.database_state, run.database_added, run.database_merged) == ("done", 2, 0)
    assert run.database_error is None and run.database_rows is None
    database = await _fresh(client, database)
    found = await query(client, database, limit=10)
    assert found["total"] == 2
    for row in found["rows"]:
        cells = _cells(database, row)
        assert cells["見つけた times"] == ["#papers"] and "投稿" not in cells
    items = await _items(db, task["id"])
    assert len(items) == 2 and all(i.message_id is None for i in items)
    row = await _task_row(db, task["id"])
    assert row.last_status == "posted" and row.covered_until is not None

    as_user(w["alice"])
    listed = (await client.get(f"{API}/channels/{w['cid']}/ai-tasks")).json()
    assert listed[0]["last_status"] == "posted" and listed[0]["last_database_added"] == 2
    runs = (await client.get(f"{API}/ai-tasks/{task['id']}/runs")).json()
    assert runs[0]["message_id"] is None and runs[0]["database_state"] == "done"

    # The next run does not offer them again (remembered), and finds nothing new.
    _fake(app, reply=_picks())
    await _plan(app, task["id"], db)
    await _work(app)
    assert (await _run(db)).status == "empty"


async def test_a_database_that_cannot_be_written_stops_the_run_before_anything_is_spent(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    w = await _world(client, db, as_user)
    seen = _papers(app)
    provider = _fake(app, reply=_classified({"n": 1, "summary": "a"}))
    as_user(w["root"])
    database = await _papers_database(client, access_="private")
    editors: list[tuple[str, str | None, str]] = [
        ("user", str(w["root"].id), "full"),
        ("user", str(w["alice"].id), "edit"),
    ]
    await set_access(client, database["page_id"], editors)
    as_user(w["alice"])
    task = await _make(client, w["cid"], post_to_channel=False, database_id=database["page_id"])
    as_user(w["root"])
    viewers: list[tuple[str, str | None, str]] = [
        ("user", str(w["root"].id), "full"),
        ("user", str(w["alice"].id), "view"),
    ]
    await set_access(client, database["page_id"], viewers)
    await _plan(app, task["id"], db)
    await _work(app)

    assert provider.requests == [] and seen == []
    run = await _run(db)
    assert run.status == "failed" and run.error == task_database.NOT_EDITABLE
    assert await _bot_posts(db, w["agent"]["bot_user_id"]) == []
    assert await _items(db, task["id"]) == []
    row = await _task_row(db, task["id"])
    assert row.last_status == "failed" and row.covered_until is None


async def test_only_the_papers_that_went_in_are_remembered(
    app: FastAPI,
    client: AsyncClient,
    db: AsyncSession,
    as_user: Callable[[User], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    w = await _world(client, db, as_user)
    _papers(app)
    _fake(app, reply=_classified({"n": 1, "summary": "a"}, {"n": 2, "summary": "b"}))
    as_user(w["alice"])
    database = await _papers_database(client)
    task = await _make(client, w["cid"], post_to_channel=False, database_id=database["page_id"])
    real = databases.create_row

    async def picky(db_: AsyncSession, actor: User, database_id: uuid.UUID, data: Any) -> Any:
        if data.title.startswith("Point Cloud"):
            raise AppError(409, "wiki_row_limit", "The database is full")
        return await real(db_, actor, database_id, data)

    monkeypatch.setattr(databases, "create_row", picky)
    await _plan(app, task["id"], db)
    await _work(app)

    run = await _run(db)
    assert run.status == "posted" and run.database_added == 1
    assert run.database_error == "1 件を足せませんでした（wiki_row_limit）"
    items = await _items(db, task["id"])
    assert [i.title for i in items] != [] and all(
        not (i.title or "").startswith("Point Cloud") for i in items
    )
    assert len(items) == 1

    # Nothing goes in at all: the run fails and remembers nothing.
    async def full(*_: Any) -> Any:
        raise AppError(409, "wiki_row_limit", "The database is full")

    monkeypatch.setattr(databases, "create_row", full)
    _fake(app, reply=_classified({"n": 1, "summary": "b"}))
    await _plan(app, task["id"], db)
    await _work(app)
    run = await _run(db)
    assert run.status == "failed"
    assert run.error == "データベースに足せませんでした（wiki_row_limit）"
    assert len(await _items(db, task["id"])) == 1


async def test_a_repeated_attempt_after_a_crash_doubles_nothing(
    app: FastAPI,
    client: AsyncClient,
    db: AsyncSession,
    as_user: Callable[[User], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    w = await _world(client, db, as_user)
    _papers(app)
    provider = _fake(app, reply=_classified({"n": 1, "summary": "a"}, {"n": 2, "summary": "b"}))
    as_user(w["alice"])
    database = await _papers_database(client)
    task = await _make(client, w["cid"], post_to_channel=False, database_id=database["page_id"])
    real = task_database.write_run

    async def crashed(database_: Any, run_id: uuid.UUID) -> Any:
        await real(database_, run_id)  # the rows went in, then the process went down
        raise RuntimeError("gone")

    monkeypatch.setattr(task_database, "write_run", crashed)
    await _plan(app, task["id"], db)
    await _work(app)
    run = await _run(db)
    assert run.status == "pending" and run.body is not None and run.database_rows is not None

    monkeypatch.setattr(task_database, "write_run", real)
    await _work(app, now=utcnow() + timedelta(minutes=2))
    run = await _run(db)
    assert run.status == "posted" and run.database_state == "done"
    assert len(provider.requests) == 1  # the model was not asked again
    assert (await query(client, database))["total"] == 2
    assert len(await _items(db, task["id"])) == 2
    assert await _bot_posts(db, w["agent"]["bot_user_id"]) == []


async def test_nothing_is_posted_even_when_the_task_would_say_nothing_was_found(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    w = await _world(client, db, as_user)
    _papers(app)
    _fake(app, reply=_picks())
    as_user(w["alice"])
    database = await _papers_database(client)
    task = await _make(
        client,
        w["cid"],
        post_to_channel=False,
        database_id=database["page_id"],
        post_when_empty=True,
    )
    await _plan(app, task["id"], db)
    await _work(app)
    assert (await _run(db)).status == "empty"
    assert await _bot_posts(db, w["agent"]["bot_user_id"]) == []
