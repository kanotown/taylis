"""M241 (docs/AI.md §15.14): members' scheduled AI tasks — who makes, sees and manages them, the
administrator's switch, the limits, and the checks on the maker before a run. The paper services
and the model are fakes (tests.test_ai_tasks)."""

import uuid
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.ai import tasks
from app.modules.ai.models import AiTask, AiTaskRun
from app.modules.users.models import User
from tests.helpers import make_user
from tests.test_ai_tasks import _bot_posts, _fake, _papers, _picks, _task_body, _work

API = "/api/v1"


async def _world(
    client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None], **agent: Any
) -> dict[str, Any]:
    """An administrator, a default bot, a public channel 「papers」 (the administrator owns it) with
    the members alice and bob, and carol who is not in it."""
    root = await make_user(db, "root", role="admin")
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    carol = await make_user(db, "carol")
    as_user(root)
    made = await client.post(
        f"{API}/admin/ai/agents",
        json={
            "username": "ai-claude",
            "name": "Claude, do it.",
            "character": "",
            "model": "claude-opus-5-5",
            "is_default": True,
            **agent,
        },
    )
    assert made.status_code == 201, made.text
    channel = await client.post(f"{API}/channels", json={"name": "papers"})
    assert channel.status_code == 201, channel.text
    cid = channel.json()["id"]
    for person in (alice, bob):
        added = await client.post(f"{API}/channels/{cid}/members", json={"user_id": str(person.id)})
        assert added.status_code in (200, 201, 204), added.text
    return {
        "root": root,
        "alice": alice,
        "bob": bob,
        "carol": carol,
        "agent": made.json(),
        "cid": cid,
    }


def _body(**fields: Any) -> dict[str, Any]:
    body = _task_body("", **fields)
    body.pop("channel_id")
    return body


async def _make(client: AsyncClient, cid: str, **fields: Any) -> dict[str, Any]:
    made = await client.post(f"{API}/channels/{cid}/ai-tasks", json=_body(**fields))
    assert made.status_code == 201, made.text
    out: dict[str, Any] = made.json()
    return out


async def _switch(client: AsyncClient, on: bool) -> None:
    changed = await client.patch(
        f"{API}/admin/workspace-settings", json={"ai_member_tasks_enabled": on}
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["ai_member_tasks_enabled"] is on


# --- making, seeing, managing --------------------------------------------------------------------


async def test_a_member_makes_a_task_and_others_see_but_cannot_change_it(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    w = await _world(client, db, as_user)
    _fake(app)
    as_user(w["alice"])
    status = await client.get(f"{API}/ai/status")
    assert status.json()["member_tasks"] is True
    task = await _make(client, w["cid"])
    assert task["owner_id"] == str(w["alice"].id) and task["can_manage"] is True
    assert task["agent_id"] == w["agent"]["id"]  # the default bot
    members = await client.get(f"{API}/channels/{w['cid']}/members")
    assert w["agent"]["bot_user_id"] in str(members.json())  # the bot joined the channel

    # Another member sees it, read only.
    as_user(w["bob"])
    listed = await client.get(f"{API}/channels/{w['cid']}/ai-tasks")
    assert listed.status_code == 200
    assert [(t["id"], t["can_manage"]) for t in listed.json()] == [(task["id"], False)]
    refused = await client.patch(f"{API}/ai-tasks/{task['id']}", json={"name": "別の名前"})
    assert refused.status_code == 403 and refused.json()["error"]["code"] == (
        "ai_task_manage_restricted"
    )
    assert (await client.delete(f"{API}/ai-tasks/{task['id']}")).status_code == 403
    assert (await client.post(f"{API}/ai-tasks/{task['id']}/preview")).status_code == 403

    # Its maker changes it; an administrator may too.
    as_user(w["alice"])
    renamed = await client.patch(f"{API}/ai-tasks/{task['id']}", json={"name": "新しい名前"})
    assert renamed.status_code == 200 and renamed.json()["name"] == "新しい名前"
    as_user(w["root"])
    paused = await client.patch(f"{API}/ai-tasks/{task['id']}", json={"enabled": False})
    assert paused.status_code == 200 and paused.json()["enabled"] is False
    admin_list = await client.get(f"{API}/admin/ai/agents/{w['agent']['id']}/tasks")
    assert admin_list.json()[0]["owner_id"] == str(w["alice"].id)


async def test_the_channel_owner_manages_members_tasks_but_not_the_administrators(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    w = await _world(client, db, as_user)
    _fake(app)
    # carol makes a channel of her own (its owner) and alice joins it.
    as_user(w["carol"])
    mine = await client.post(f"{API}/channels", json={"name": "carols"})
    cid = mine.json()["id"]
    await client.post(f"{API}/channels/{cid}/members", json={"user_id": str(w["alice"].id)})
    as_user(w["alice"])
    task = await _make(client, cid)
    # An administrator's task from the admin screen, in the same channel.
    as_user(w["root"])
    await client.post(f"{API}/channels/{cid}/join")
    admins = await client.post(
        f"{API}/admin/ai/agents/{w['agent']['id']}/tasks", json=_task_body(cid, name="管理者の")
    )
    assert admins.status_code == 201, admins.text
    assert admins.json()["owner_id"] is None

    as_user(w["carol"])
    listed = {
        t["name"]: t["can_manage"]
        for t in (await client.get(f"{API}/channels/{cid}/ai-tasks")).json()
    }
    assert listed == {"論文ピックアップ": True, "管理者の": False}
    assert (await client.delete(f"{API}/ai-tasks/{task['id']}")).status_code == 204
    gone = await client.patch(f"{API}/ai-tasks/{admins.json()['id']}", json={"name": "x"})
    assert gone.status_code == 403


async def test_who_may_make_one(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    w = await _world(client, db, as_user)
    guest = await make_user(db, "guest", role="guest")
    as_user(w["root"])
    await client.post(f"{API}/channels/{w['cid']}/members", json={"user_id": str(guest.id)})
    news = await client.post(f"{API}/channels", json={"name": "news"})
    news_id = news.json()["id"]
    await client.patch(f"{API}/channels/{news_id}", json={"posting_policy": "owners"})
    await client.post(f"{API}/channels/{news_id}/members", json={"user_id": str(w["alice"].id)})

    as_user(guest)
    refused = await client.post(f"{API}/channels/{w['cid']}/ai-tasks", json=_body())
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "guest_restricted"
    # Not a member of the channel.
    as_user(w["carol"])
    outside = await client.post(f"{API}/channels/{w['cid']}/ai-tasks", json=_body())
    assert outside.status_code in (403, 404)
    # An announcement channel: only those who may post there.
    as_user(w["alice"])
    news_task = await client.post(f"{API}/channels/{news_id}/ai-tasks", json=_body())
    assert news_task.status_code == 403
    assert news_task.json()["error"]["code"] == "posting_restricted"
    # The body's channel must be the path's.
    other = await client.post(
        f"{API}/channels/{w['cid']}/ai-tasks", json={**_body(), "channel_id": news_id}
    )
    assert other.status_code == 400
    assert (await db.execute(select(AiTask))).scalars().all() == []


async def test_three_each_for_members_and_web_search_only_with_a_bot_allowed_to(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    w = await _world(client, db, as_user)
    as_user(w["alice"])
    web = await client.post(
        f"{API}/channels/{w['cid']}/ai-tasks",
        json=_body(sources={"arxiv": True, "web_search": True}),
    )
    assert web.status_code == 400 and web.json()["error"]["code"] == "ai_web_search_not_allowed"
    for n in range(3):
        await _make(client, w["cid"], name=f"しごと {n}")
    fourth = await client.post(f"{API}/channels/{w['cid']}/ai-tasks", json=_body())
    assert fourth.status_code == 409 and fourth.json()["error"]["code"] == "too_many_own_ai_tasks"
    # An administrator is not counted per person.
    as_user(w["root"])
    for n in range(4):
        await _make(client, w["cid"], name=f"管理者 {n}")


async def test_someone_who_cannot_read_the_channel_learns_nothing(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    w = await _world(client, db, as_user, allow_private=True)
    as_user(w["alice"])
    private = await client.post(f"{API}/channels", json={"name": "secret", "type": "private"})
    pid = private.json()["id"]
    task = await _make(client, pid)
    run = await client.post(f"{API}/ai-tasks/{task['id']}/preview")
    assert run.status_code == 202, run.text

    as_user(w["bob"])
    assert (await client.get(f"{API}/channels/{pid}/ai-tasks")).status_code in (403, 404)
    for response in (
        await client.patch(f"{API}/ai-tasks/{task['id']}", json={"name": "x"}),
        await client.delete(f"{API}/ai-tasks/{task['id']}"),
        await client.get(f"{API}/ai-tasks/{task['id']}/runs"),
    ):
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "ai_task_not_found"
    seen = await client.get(f"{API}/ai-task-runs/{run.json()['id']}")
    assert seen.status_code == 404 and seen.json()["error"]["code"] == "ai_task_run_not_found"


async def test_the_related_place_lists_the_tasks_of_channels_i_can_read(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    """M253 (docs/AI.md §15.17): GET /ai-tasks, the desktop's 「関連研究」."""
    w = await _world(client, db, as_user, allow_private=True)
    guest = await make_user(db, "gus", role="guest")
    as_user(w["alice"])
    public = await _make(client, w["cid"], name="公開のしごと")
    private = await client.post(f"{API}/channels", json={"name": "secret", "type": "private"})
    secret = await _make(client, private.json()["id"], name="非公開のしごと")

    async def seen() -> list[tuple[str, bool]]:
        listed = await client.get(f"{API}/ai-tasks")
        assert listed.status_code == 200, listed.text
        return [(t["name"], t["can_manage"]) for t in listed.json()]

    # Its maker: both, oldest first, managed.
    assert await seen() == [(public["name"], True), (secret["name"], True)]
    # A member of the public channel and someone outside it (who could read it before joining):
    # the public one only, read only.
    for person in (w["bob"], w["carol"]):
        as_user(person)
        assert await seen() == [(public["name"], False)]
    # An administrator outside the private channel does not see it either.
    as_user(w["root"])
    assert await seen() == [(public["name"], True)]
    # A guest reads only the channels they are in.
    as_user(guest)
    assert await seen() == []


# --- the switch ----------------------------------------------------------------------------------


async def test_the_switch_off_stops_members_tasks_but_not_the_administrators(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    w = await _world(client, db, as_user)
    _fake(app)
    as_user(w["alice"])
    task = await _make(client, w["cid"])
    as_user(w["root"])
    admins = await client.post(
        f"{API}/admin/ai/agents/{w['agent']['id']}/tasks",
        json=_task_body(w["cid"], name="管理者の"),
    )
    await _switch(client, False)

    as_user(w["alice"])
    assert (await client.get(f"{API}/ai/status")).json()["member_tasks"] is False
    for response in (
        await client.post(f"{API}/channels/{w['cid']}/ai-tasks", json=_body()),
        await client.patch(f"{API}/ai-tasks/{task['id']}", json={"name": "x"}),
        await client.post(f"{API}/ai-tasks/{task['id']}/run"),
        await client.post(f"{API}/ai-tasks/{task['id']}/preview"),
    ):
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "ai_member_tasks_disabled"
    # Pausing stays possible.
    paused = await client.patch(f"{API}/ai-tasks/{task['id']}", json={"enabled": False})
    assert paused.status_code == 200
    as_user(w["root"])
    resumed = await client.patch(f"{API}/ai-tasks/{task['id']}", json={"enabled": True})
    assert resumed.status_code == 200

    # Planning: the member's slot passes without a run; the administrator's is planned.
    rows = (await db.execute(select(AiTask).execution_options(populate_existing=True))).scalars()
    slots = {str(r.id): r.next_run_at for r in rows}
    moment = max(slots.values()) + timedelta(seconds=1)
    async with app.state.db.session_factory() as session:
        assert await tasks.plan_due(session, now=moment) == 1
    runs = (await db.execute(select(AiTaskRun))).scalars().all()
    assert [str(r.task_id) for r in runs] == [admins.json()["id"]]
    member_row = await db.get(AiTask, uuid.UUID(task["id"]), populate_existing=True)
    assert member_row is not None and member_row.next_run_at > moment

    # Back on: from the next slot.
    await _switch(client, True)
    as_user(w["alice"])
    assert (await client.get(f"{API}/ai/status")).json()["member_tasks"] is True


# --- running -------------------------------------------------------------------------------------


async def _plan(app: FastAPI, task_id: str, db: AsyncSession) -> datetime:
    row = await db.get(AiTask, uuid.UUID(task_id), populate_existing=True)
    assert row is not None
    slot = row.next_run_at
    async with app.state.db.session_factory() as session:
        assert await tasks.plan_due(session, now=slot + timedelta(seconds=1)) == 1
    return slot


async def test_a_members_task_posts_as_the_bot(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    w = await _world(client, db, as_user)
    _papers(app)
    provider = _fake(app, reply=_picks(1))
    as_user(w["alice"])
    task = await _make(client, w["cid"])
    await _plan(app, task["id"], db)
    assert await _work(app) == 1
    assert len(provider.requests) == 1
    posts = await _bot_posts(db, w["agent"]["bot_user_id"])
    assert len(posts) == 1 and posts[0].body.startswith("**今週の論文ピックアップ（1 件）**")


async def test_a_task_whose_maker_left_sends_nothing(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    w = await _world(client, db, as_user)
    seen = _papers(app)
    provider = _fake(app, reply=_picks(1))
    as_user(w["alice"])
    task = await _make(client, w["cid"])
    assert (await client.post(f"{API}/channels/{w['cid']}/leave")).status_code == 204
    await _plan(app, task["id"], db)
    await _work(app)
    assert seen == [] and provider.requests == []  # nothing went out
    assert await _bot_posts(db, w["agent"]["bot_user_id"]) == []
    row = await db.get(AiTask, uuid.UUID(task["id"]), populate_existing=True)
    assert row is not None and row.last_status == "failed"
    assert row.last_error == tasks.OWNER_GONE
    # She no longer reads the channel's tasks; bob sees why it stopped.
    as_user(w["bob"])
    listed = (await client.get(f"{API}/channels/{w['cid']}/ai-tasks")).json()
    assert listed[0]["last_error"] == tasks.OWNER_GONE


async def test_members_may_run_and_try_ten_times_a_day(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    w = await _world(client, db, as_user)
    as_user(w["alice"])
    task = await _make(client, w["cid"])
    for _ in range(10):
        asked = await client.post(f"{API}/ai-tasks/{task['id']}/preview")
        assert asked.status_code == 202, asked.text
        await db.execute(
            update(AiTaskRun)
            .where(AiTaskRun.id == uuid.UUID(asked.json()["id"]))
            .values(status="preview")
        )
        await db.commit()
    over = await client.post(f"{API}/ai-tasks/{task['id']}/run")
    assert over.status_code == 429 and over.json()["error"]["code"] == "ai_task_run_limit"
    # The channel's owner (an administrator here) is not counted.
    as_user(w["root"])
    assert (await client.post(f"{API}/ai-tasks/{task['id']}/preview")).status_code == 202
