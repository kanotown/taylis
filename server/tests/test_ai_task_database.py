"""M248 (docs/AI.md §15.15): a scheduled task's posted papers also as rows of a database — the
setting (a database the task's maker can edit), the model classifying the picks with the
database's options only, the cells found by the properties' names, the channel added to 見つけた
times (and to a paper already there instead of a second row), J-STAGE's papers never written, a
problem with the database never stopping the post, and pending rows written by the loop after a
crash. The paper services and the model are fakes (tests.test_ai_tasks)."""

import json
import uuid
from collections.abc import Callable
from datetime import timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.settings import get_settings
from app.core.time import utcnow
from app.modules.ai import digest, task_database
from app.modules.ai.llm import LlmRequest
from app.modules.ai.models import AiTaskRun
from app.modules.ai.papers import JSTAGE, Candidate
from app.modules.users.models import User
from tests.test_ai_member_tasks import _make, _plan, _world
from tests.test_ai_tasks import _bot_posts, _fake, _papers, _work
from tests.wiki_helpers import (
    add_row,
    create_database,
    create_page,
    option_id,
    prop_id,
    query,
    schema,
    set_access,
)

API = "/api/v1"


def _classified(*picks: dict[str, Any]) -> Callable[[LlmRequest], str]:
    def reply(request: LlmRequest) -> str:
        return json.dumps({"picks": list(picks)}, ensure_ascii=False)

    return reply


async def _papers_database(client: AsyncClient, **kwargs: Any) -> dict[str, Any]:
    """A database with the properties M248 fills (and one it leaves alone)."""
    database = await create_database(client, title="関連研究", **kwargs)
    await schema(
        client,
        database,
        {
            "op": "add",
            "name": "領域",
            "type": "select",
            "options": [{"name": "歯科の 3D"}, {"name": "教育"}],
        },
        {
            "op": "add",
            "name": "テーマ",
            "type": "multi_select",
            "options": [{"name": "トラッキング"}, {"name": "位置合わせ"}],
        },
        {"op": "add", "name": "URL", "type": "url"},
        {"op": "add", "name": "著者", "type": "text"},
        {"op": "add", "name": "掲載先", "type": "text"},
        {"op": "add", "name": "掲載", "type": "text"},
        {"op": "add", "name": "要点", "type": "text"},
        {"op": "add", "name": "研究室との関係", "type": "text"},
        {"op": "add", "name": "見つけた times", "type": "multi_select"},
        {"op": "add", "name": "投稿", "type": "url"},
        {"op": "add", "name": "読んだ", "type": "checkbox"},
    )
    return database


def _cells(database: dict[str, Any], row: dict[str, Any]) -> dict[str, Any]:
    """A row's values by property name (options by name)."""
    out: dict[str, Any] = {}
    for prop in database["properties"]:
        value = row["props"].get(prop["id"])
        if value is None:
            continue
        names = {o["id"]: o["name"] for o in prop.get("options") or []}
        if prop["type"] == "select":
            value = names[value]
        elif prop["type"] == "multi_select":
            value = [names[v] for v in value]
        out[prop["name"]] = value
    return out


async def _fresh(client: AsyncClient, database: dict[str, Any]) -> dict[str, Any]:
    response = await client.get(f"{API}/wiki/databases/{database['page_id']}")
    assert response.status_code == 200, response.text
    out: dict[str, Any] = response.json()
    return out


async def _run(db: AsyncSession) -> AiTaskRun:
    rows = await db.execute(
        select(AiTaskRun)
        .where(AiTaskRun.trigger == "schedule")
        .order_by(AiTaskRun.created_at.desc())
        .execution_options(populate_existing=True)
    )
    run = rows.scalars().first()
    assert run is not None
    return run


# --- the setting ---------------------------------------------------------------------------------


async def test_the_database_is_one_the_tasks_maker_can_edit(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    w = await _world(client, db, as_user)
    as_user(w["bob"])
    bobs = await create_database(client, title="ボブの表", access_="private")
    as_user(w["root"])
    viewed = await create_database(client, title="見るだけ", access_="private")
    await set_access(
        client,
        viewed["page_id"],
        [("user", str(w["root"].id), "full"), ("user", str(w["alice"].id), "view")],
    )
    as_user(w["alice"])
    mine = await _papers_database(client, access_="private")
    page = await create_page(client, title="ふつうのページ")
    url = f"{API}/channels/{w['cid']}/ai-tasks"
    from tests.test_ai_member_tasks import _body

    for target, status, code in (
        (bobs["page_id"], 404, "ai_task_database_not_found"),
        (str(uuid.uuid4()), 404, "ai_task_database_not_found"),
        (page["id"], 400, "ai_task_not_a_database"),
        (viewed["page_id"], 403, "ai_task_database_edit_restricted"),
    ):
        refused = await client.post(url, json=_body(database_id=target))
        assert refused.status_code == status, refused.text
        assert refused.json()["error"]["code"] == code
    task = await _make(client, w["cid"], database_id=mine["page_id"])
    assert task["database_id"] == mine["page_id"] and task["database_title"] == "関連研究"
    assert task["last_database_state"] is None

    # Bob reads the channel's tasks but not alice's private database: no title for him.
    as_user(w["bob"])
    listed = (await client.get(url)).json()
    assert listed[0]["database_id"] == mine["page_id"] and listed[0]["database_title"] is None

    # Cleared with null; set again (checked for alice, the maker, even when root edits it).
    as_user(w["alice"])
    cleared = await client.patch(f"{API}/ai-tasks/{task['id']}", json={"database_id": None})
    assert cleared.status_code == 200 and cleared.json()["database_id"] is None
    as_user(w["root"])
    refused = await client.patch(
        f"{API}/ai-tasks/{task['id']}", json={"database_id": viewed["page_id"]}
    )
    assert refused.status_code == 403, refused.text
    as_user(w["alice"])
    again = await client.patch(
        f"{API}/ai-tasks/{task['id']}", json={"database_id": mine["page_id"]}
    )
    assert again.status_code == 200 and again.json()["database_title"] == "関連研究"


# --- the rows ------------------------------------------------------------------------------------


async def test_posted_papers_become_rows_classified_with_the_databases_options(
    app: FastAPI,
    client: AsyncClient,
    db: AsyncSession,
    as_user: Callable[[User], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "public_base_url", "https://chat.example.com/")
    w = await _world(client, db, as_user)
    _papers(app)
    provider = _fake(
        app,
        reply=_classified(
            {
                "n": 1,
                "summary": "歯を追跡する",
                "relation": "追跡の研究に直結",
                "area": "歯科の３Ｄ",  # matched as people read it
                "themes": ["トラッキング", "新しいテーマ"],  # a name not in the list is dropped
            },
            {
                "n": 2,
                "summary": "点群の位置合わせ",
                "relation": "",
                "area": "ない領域",
                "themes": "位置合わせ",
            },
        ),
    )
    as_user(w["alice"])
    database = await _papers_database(client)
    task = await _make(client, w["cid"], database_id=database["page_id"])
    await _plan(app, task["id"], db)
    assert await _work(app) == 1

    prompt = provider.requests[0].user
    assert "<categories>" in prompt and "歯科の 3D / 教育" in prompt
    assert "トラッキング / 位置合わせ" in prompt and '"area"' in prompt and '"themes"' in prompt
    assert "分類の一覧" in provider.requests[0].system
    posts = await _bot_posts(db, w["agent"]["bot_user_id"])
    assert len(posts) == 1

    run = await _run(db)
    assert run.status == "posted" and run.database_state == "done"
    assert (run.database_added, run.database_merged, run.database_error) == (2, 0, None)
    assert run.database_rows is None
    database = await _fresh(client, database)
    found = await query(client, database, limit=10)
    rows = {r["title"]: _cells(database, r) for r in found["rows"]}
    assert len(rows) == 2
    teeth = next(v for k, v in rows.items() if k.startswith("Tracking Teeth"))
    assert teeth["領域"] == "歯科の 3D" and teeth["テーマ"] == ["トラッキング"]
    assert teeth["要点"] == "歯を追跡する" and teeth["研究室との関係"] == "追跡の研究に直結"
    assert teeth["著者"] == "Alice Smith, Bob Tanaka"
    assert teeth["URL"].startswith("https://") and teeth["掲載"].startswith("2026-11")
    assert teeth["見つけた times"] == ["#papers"]
    assert teeth["投稿"] == f"https://chat.example.com/m/{posts[0].id}"
    cloud = rows["Point Cloud Registration for Dental Models"]
    assert "領域" not in cloud and cloud["テーマ"] == ["位置合わせ"]
    assert "研究室との関係" not in cloud and "読んだ" not in cloud
    # The channel became an option of 見つけた times; no new 領域 / テーマ options.
    by_name = {p["name"]: p for p in database["properties"]}
    assert [o["name"] for o in by_name["見つけた times"]["options"]] == ["#papers"]
    assert [o["name"] for o in by_name["テーマ"]["options"]] == ["トラッキング", "位置合わせ"]

    listed = (await client.get(f"{API}/channels/{w['cid']}/ai-tasks")).json()
    assert listed[0]["last_database_state"] == "done" and listed[0]["last_database_added"] == 2
    runs = (await client.get(f"{API}/ai-tasks/{task['id']}/runs")).json()
    assert runs[0]["database_state"] == "done" and runs[0]["database_added"] == 2


async def test_a_paper_already_there_gets_the_channel_not_a_second_row(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    w = await _world(client, db, as_user)
    _papers(app)
    _fake(app, reply=_classified({"n": 1, "summary": "a"}, {"n": 2, "summary": "b"}))
    as_user(w["alice"])
    database = await _papers_database(client)
    await schema(
        client,
        database,
        {
            "op": "update",
            "id": prop_id(database, "見つけた times"),
            "options": [{"name": "#times-yoshikawa"}],
        },
    )
    old = await add_row(
        client,
        database,
        "point cloud registration for  dental models",  # the same title, as people typed it
        {
            prop_id(database, "見つけた times"): [
                option_id(database, "見つけた times", "#times-yoshikawa")
            ]
        },
    )
    task = await _make(client, w["cid"], database_id=database["page_id"])
    await _plan(app, task["id"], db)
    await _work(app)

    run = await _run(db)
    assert (run.database_state, run.database_added, run.database_merged) == ("done", 1, 1)
    database = await _fresh(client, database)
    found = await query(client, database, limit=10)
    assert found["total"] == 2
    kept = next(r for r in found["rows"] if r["id"] == old["id"])
    assert _cells(database, kept)["見つけた times"] == ["#times-yoshikawa", "#papers"]


async def test_a_problem_with_the_database_never_stops_the_post(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    w = await _world(client, db, as_user)
    _papers(app)
    _fake(app, reply=_classified({"n": 1, "summary": "a"}))
    as_user(w["root"])
    database = await _papers_database(client, access_="private")
    await set_access(
        client,
        database["page_id"],
        [("user", str(w["root"].id), "full"), ("user", str(w["alice"].id), "edit")],
    )
    as_user(w["alice"])
    task = await _make(client, w["cid"], database_id=database["page_id"])
    as_user(w["root"])
    await set_access(
        client,
        database["page_id"],
        [("user", str(w["root"].id), "full"), ("user", str(w["alice"].id), "view")],
    )
    await _plan(app, task["id"], db)
    await _work(app)

    assert len(await _bot_posts(db, w["agent"]["bot_user_id"])) == 1
    run = await _run(db)
    assert run.status == "posted" and run.database_state == "failed"
    assert run.database_error == task_database.NOT_EDITABLE and run.database_rows is None
    assert (await query(client, database))["total"] == 0
    as_user(w["alice"])
    listed = (await client.get(f"{API}/channels/{w['cid']}/ai-tasks")).json()
    assert listed[0]["last_status"] == "posted"
    assert listed[0]["last_database_error"] == task_database.NOT_EDITABLE


async def test_rows_left_pending_by_a_crash_are_written_by_the_loop(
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
    task = await _make(client, w["cid"], database_id=database["page_id"])
    real_fill = task_database.fill

    async def crashed(*_: Any) -> None:  # the process went down right after the post
        return None

    monkeypatch.setattr(task_database, "fill", crashed)
    await _plan(app, task["id"], db)
    await _work(app)
    run = await _run(db)
    assert run.status == "posted" and run.database_state == "pending"
    assert run.database_rows is not None and len(run.database_rows) == 2

    monkeypatch.setattr(task_database, "fill", real_fill)
    await _work(app)  # too soon: the loop leaves a fresh post to its own worker
    assert (await _run(db)).database_state == "pending"
    await db.execute(
        update(AiTaskRun)
        .where(AiTaskRun.id == run.id)
        .values(finished_at=utcnow() - timedelta(minutes=3))
    )
    await db.commit()
    await _work(app)
    run = await _run(db)
    assert (run.database_state, run.database_added) == ("done", 2)
    await task_database.fill(app.state.db, run.id)  # again: nothing more
    assert (await query(client, database))["total"] == 2


# --- the pure parts -----------------------------------------------------------------------------


def test_the_answer_keeps_only_the_databases_names_and_jstage_is_never_written() -> None:
    kinds = digest.Categories(areas=("歯科の 3D", "教育"), themes=("トラッキング", "位置合わせ"))
    answer = digest.parse_answer(
        json.dumps(
            {
                "picks": [
                    {"n": 1, "summary": "s", "relation": "r", "area": "教育", "themes": ["IOS"]},
                    {"n": 2, "summary": "s", "area": 3, "themes": ["位置 合わせ", "位置合わせ"]},
                ]
            },
            ensure_ascii=False,
        ),
        count=2,
        max_items=5,
        categories=kinds,
    )
    assert (answer.picks[0].area, answer.picks[0].themes) == ("教育", ())
    assert (answer.picks[1].area, answer.picks[1].themes) == (None, ("位置合わせ",))
    plain = digest.parse_answer('{"picks": [{"n": 1, "area": "教育"}]}', count=1, max_items=5)
    assert plain.picks[0].area is None  # no categories sent: none kept
    assert (
        digest.user_prompt(
            instructions="x",
            keywords=[],
            venues=[],
            candidates=[],
            max_items=3,
            language="ja",
            web_search=False,
        ).count("<categories>")
        == 0
    )

    candidates = [
        Candidate(source=JSTAGE, title="日本の論文", url="https://www.jstage.jst.go.jp/a"),
        Candidate(
            source="arxiv", title="An arXiv paper", url="https://arxiv.org/abs/1", arxiv_id="1"
        ),
    ]
    rows = task_database.rows_for(
        digest.Answer(
            picks=[digest.Pick(0, "a", "b"), digest.Pick(1, "c", "d", "教育")],
            extras=[],
            rejected=0,
        ),
        candidates,
        "ja",
    )
    assert [r["title"] for r in rows] == ["An arXiv paper"]
    assert rows[0]["area"] == "教育" and rows[0]["key"] == "arxiv:1"
