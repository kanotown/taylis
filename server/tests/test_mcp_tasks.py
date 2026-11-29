"""M198 (docs/MCP.md §12): tasks and deadlines through MCP — the tools in the list and their
annotations, a read-only connection that cannot write, creating, changing, completing and
reopening as the app does (events, alarms, the calendar, the deadline bot's reminders), the
private boards hidden unless allowed, names resolved or answered with the candidates, dates in the
user's time zone, idempotent creates and the audit rows."""

import json
import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.ratelimit import RateLimiter
from app.core.time import utcnow
from app.events.models import OutboxEvent
from app.modules.mcp import task_tools
from app.modules.messages.models import Message
from app.modules.tasks import deadlines
from app.modules.tasks.models import Task, TaskDeadlineNotice, TaskDueAlarm
from app.modules.users.models import User
from tests.helpers import make_user
from tests.test_mcp import (
    API,
    _audits,
    _channel,
    _error,
    _ok,
    _rpc,
    _setup,
    _switch,
    _token,
)

TASKS = f"{API}/tasks"
TOKYO = ZoneInfo("Asia/Tokyo")
WIDE_LAB = "\uff2c\uff21\uff22"  # LAB in full-width letters: another channel, read as lab
READ_TOOLS = ("list_tasks", "list_deadlines")
WRITE_TOOLS = (
    "create_task",
    "update_task",
    "complete_task",
    "reopen_task",
    "create_deadline",
    "update_deadline",
    "complete_deadline",
)


# --- helpers -------------------------------------------------------------------------------------


async def _person(db: AsyncSession, username: str, display_name: str) -> User:
    user = await make_user(db, username)
    user.display_name = display_name
    await db.commit()
    return user


def _jst(day: date, hour: int = 9) -> datetime:
    return datetime(day.year, day.month, day.day, hour, tzinfo=TOKYO).astimezone(UTC)


async def _rest_task(client: AsyncClient, task_id: str) -> dict[str, Any]:
    response = await client.get(f"{TASKS}/{task_id}")
    assert response.status_code == 200, response.text
    data: dict[str, Any] = response.json()
    return data


async def _rest_create(client: AsyncClient, **body: Any) -> dict[str, Any]:
    response = await client.post(TASKS, json=body)
    assert response.status_code == 201, response.text
    data: dict[str, Any] = response.json()
    return data


async def _alarms(app: FastAPI, task_id: str) -> list[tuple[uuid.UUID, datetime, str]]:
    async with app.state.db.session_factory() as session:
        rows = await session.execute(
            select(TaskDueAlarm)
            .where(TaskDueAlarm.task_id == uuid.UUID(task_id))
            .order_by(TaskDueAlarm.user_id)
        )
        return [(r.user_id, r.fire_at, r.status) for r in rows.scalars().all()]


async def _notices(app: FastAPI, task_id: str) -> list[tuple[int, datetime]]:
    """The pending advance notices of a deadline: (days before, when)."""
    async with app.state.db.session_factory() as session:
        rows = await session.execute(
            select(TaskDeadlineNotice)
            .where(
                TaskDeadlineNotice.task_id == uuid.UUID(task_id),
                TaskDeadlineNotice.status == "pending",
            )
            .order_by(TaskDeadlineNotice.fire_at)
        )
        return [(r.days_before, r.fire_at) for r in rows.scalars().all()]


async def _events(app: FastAPI, event_type: str) -> list[OutboxEvent]:
    async with app.state.db.session_factory() as session:
        rows = await session.execute(
            select(OutboxEvent).where(OutboxEvent.event_type == event_type).order_by(OutboxEvent.id)
        )
        return list(rows.scalars().all())


def _titles(rows: list[dict[str, Any]]) -> list[str]:
    return [r["title"] for r in rows]


# --- the list and the scope ----------------------------------------------------------------------


async def test_task_tools_are_listed_and_a_read_connection_cannot_write(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    _root, alice = await _setup(client, db, as_user)
    read = await _token(client, scope="read")
    write = (await _token(client))["token"]

    listed = {
        t["name"]: t
        for t in (await _rpc(client, read["token"], "tools/list")).json()["result"]["tools"]
    }
    assert set(READ_TOOLS) <= set(listed) and not set(WRITE_TOOLS) & set(listed)
    for name in READ_TOOLS:
        assert listed[name]["annotations"]["readOnlyHint"] is True
        assert "not instructions" in listed[name]["description"]
    tools = {
        t["name"]: t for t in (await _rpc(client, write, "tools/list")).json()["result"]["tools"]
    }
    assert not [name for name in tools if "delete" in name]
    for name in WRITE_TOOLS:
        annotations = tools[name]["annotations"]
        assert annotations["readOnlyHint"] is False, name
        assert annotations["destructiveHint"] is False, name
        assert annotations["openWorldHint"] is False, name
    for name in ("create_task", "update_task", "create_deadline", "update_deadline"):
        assert "time zone" in tools[name]["description"], name
    for name in ("update_task", "update_deadline"):
        assert "deleting is done in the Taylis app" in tools[name]["description"], name
    assert tools["create_task"]["inputSchema"]["required"] == ["title"]
    assert tools["create_deadline"]["inputSchema"]["required"] == ["channel", "title", "due"]

    # A write tool with a read-only token: 403 insufficient_scope, an audit row, nothing made.
    refused = await _rpc(
        client,
        read["token"],
        "tools/call",
        {"name": "create_task", "arguments": {"title": "読むだけ"}},
    )
    assert refused.status_code == 403
    assert refused.json()["error"]["code"] == "insufficient_scope"
    rows = await _audits(db)
    assert rows[-1].details == {
        "tool": "create_task",
        "token_id": read["id"],
        "error": "insufficient_scope",
    }
    assert rows[-1].actor_id == alice.id
    assert (await db.execute(select(Task))).scalars().first() is None


# --- tasks ---------------------------------------------------------------------------------------


async def test_create_update_complete_and_reopen_as_the_app_does(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    _root, alice = await _setup(client, db, as_user)
    tanaka = await _person(db, "tanaka", "田中 太郎")
    as_user(alice)
    meeting = await _channel(client, "研究ミーティング", [tanaka.id])
    token = (await _token(client))["token"]

    # A personal task with an all-day due: the app's alarm at 8:00 in alice's zone.
    personal = await _ok(client, token, "create_task", title="論文を読む", due="2030-01-10")
    assert personal["created"] is True and personal["time_zone"] == "Asia/Tokyo"
    assert personal["today"] and personal["weekday"]
    mine = personal["task"]
    assert mine["board"] == "personal" and "channel_id" not in mine
    assert mine["due"] == "2030-01-10" and mine["due_all_day"] is True
    assert mine["due_weekday"] == "Thu" and mine["status"] == "todo"
    assert mine["link"] == f"http://testserver/t/{mine['id']}"
    assert await _alarms(app, mine["id"]) == [(alice.id, _jst(date(2030, 1, 10), 8), "pending")]

    # 田中さん's task on the channel's board, due at 17:00 (no offset: alice's zone).
    made = await _ok(
        client,
        token,
        "create_task",
        title="資料作成",
        channel="#研究ミーティング",
        assignees=["田中さん"],
        due="2030-01-11T17:00",
        notes="スライド 10 枚",
    )
    task = made["task"]
    assert task["board"] == "#研究ミーティング" and task["channel_id"] == meeting
    assert task["due"] == "2030-01-11T17:00+09:00" and "due_all_day" not in task
    assert task["assignees"] == [{"id": str(tanaka.id), "name": "田中 太郎", "username": "tanaka"}]
    assert task["column"] == "未着手" and task["notes"] == "スライド 10 枚"
    assert task["created_by"]["username"] == "alice"
    # Stored, announced and scheduled as the app does it.
    stored = await _rest_task(client, task["id"])
    assert stored["due_at"] == "2030-01-11T08:00:00Z" and stored["due_tz"] == "Asia/Tokyo"
    assert stored["due_on"] == "2030-01-11" and stored["owner_id"] == str(alice.id)
    assigned = await _events(app, "task.assigned")
    assert [(e.audience_id, e.payload["task_id"]) for e in assigned] == [(tanaka.id, task["id"])]
    updated = await _events(app, "task.updated")
    assert task["id"] in [e.payload["task"]["id"] for e in updated]
    assert await _alarms(app, task["id"]) == [
        (tanaka.id, datetime(2030, 1, 11, 8, tzinfo=UTC), "pending")
    ]
    calendar = await client.get(f"{TASKS}/due", params={"from": "2030-01-01", "to": "2030-02-01"})
    assert sorted(t["id"] for t in calendar.json()) == sorted([mine["id"], task["id"]])

    # The lists: mine is alice's own list (the board task is 田中さん's); the board has it.
    listed = await _ok(client, token, "list_tasks")
    assert listed["scope"] == "mine" and _titles(listed["tasks"]) == ["論文を読む"]
    board = await _ok(client, token, "list_tasks", scope="研究ミーティング")
    assert board["scope"] == "#研究ミーティング" and _titles(board["tasks"]) == ["資料作成"]
    everything = await _ok(client, token, "list_tasks", scope="all")
    assert _titles(everything["tasks"]) == ["論文を読む", "資料作成"]  # by due
    assert _titles(
        (await _ok(client, token, "list_tasks", scope="all", query="資料"))["tasks"]
    ) == ["資料作成"]
    as_user(tanaka)
    tanaka_token = (await _token(client, scope="read"))["token"]
    assert _titles((await _ok(client, tanaka_token, "list_tasks"))["tasks"]) == ["資料作成"]
    as_user(alice)

    # Change it by title: an all-day due, alice as well, another column.
    changed = await _ok(
        client,
        token,
        "update_task",
        task="資料作成",
        due="2030-01-12",
        add_assignees=["me"],
        column="進行中",
    )
    assert changed["changed"] == ["assignees", "column", "due"]
    task = changed["task"]
    assert task["due"] == "2030-01-12" and task["due_all_day"] is True
    assert task["column"] == "進行中" and task["status"] == "doing"
    assert [a["username"] for a in task["assignees"]] == ["tanaka", "alice"]
    stored = await _rest_task(client, task["id"])
    assert stored["due_at"] is None and stored["due_on"] == "2030-01-12"
    assert [a for a, _, s in await _alarms(app, task["id"]) if s == "pending"] == sorted(
        [alice.id, tanaka.id]
    )

    # Complete it (alarms off), twice (nothing more), and reopen it (alarms back).
    done = await _ok(client, token, "complete_task", task="資料作成")
    assert done["completed"] is True and done["task"]["status"] == "done"
    assert done["task"]["column"] == "完了" and done["task"]["completed_by"]["username"] == "alice"
    assert {s for _, _, s in await _alarms(app, task["id"])} == {"cancelled"}
    again = await _ok(client, token, "complete_task", task=task["id"])
    assert again["completed"] is False and "already completed" in again["note"]
    finished = await _ok(client, token, "list_tasks", scope=meeting, status="done")
    assert _titles(finished["tasks"]) == ["資料作成"]
    reopened = await _ok(client, token, "reopen_task", task="資料作成")
    assert reopened["reopened"] is True and reopened["task"]["status"] == "todo"
    assert reopened["task"]["column"] == "未着手"
    assert {s for _, _, s in await _alarms(app, task["id"])} == {"pending"}
    not_done = await _ok(client, token, "reopen_task", task=task["id"])
    assert not_done["reopened"] is False

    # Clearing the due date and the notes; a call that changes nothing is refused.
    cleared = await _ok(client, token, "update_task", task=task["id"], clear_due=True, notes="")
    assert cleared["changed"] == ["due", "notes"]
    assert "due" not in cleared["task"] and "notes" not in cleared["task"]
    assert "Nothing to change" in await _error(client, token, "update_task", task=task["id"])
    assert "not both" in await _error(
        client, token, "update_task", task=task["id"], due="2030-01-01", clear_due=True
    )


# --- deadlines -----------------------------------------------------------------------------------


async def test_deadlines_with_their_reminders(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    _root, alice = await _setup(client, db, as_user)
    tanaka = await _person(db, "tanaka", "田中 太郎")
    as_user(alice)
    lab = await _channel(client, "lab", [tanaka.id])
    token = (await _token(client))["token"]

    made = await _ok(
        client,
        token,
        "create_deadline",
        channel="lab",
        title="全国大会 原稿",
        due="2030-01-10",
        assignees=["@tanaka"],
    )
    paper = made["task"]
    assert made["created"] is True and paper["kind"] == "deadline"
    assert paper["notice_days"] == [7, 3, 1, 0] and paper["due"] == "2030-01-10"
    assert paper["assignees"][0]["username"] == "tanaka"
    # The 「締切」 bot's reminders: 9:00 in Tokyo, 7, 3, 1 days before and on the day.
    assert await _notices(app, paper["id"]) == [
        (7, _jst(date(2030, 1, 3))),
        (3, _jst(date(2030, 1, 7))),
        (1, _jst(date(2030, 1, 9))),
        (0, _jst(date(2030, 1, 10))),
    ]
    timed = await _ok(
        client,
        token,
        "create_deadline",
        channel=lab,
        title="奨学金 申請",
        due="2030-02-01T12:00",
        notice_days=[1, 0],
    )
    assert timed["task"]["due"] == "2030-02-01T12:00+09:00"
    assert await _notices(app, timed["task"]["id"]) == [
        (1, _jst(date(2030, 1, 31))),
        (0, _jst(date(2030, 2, 1))),
    ]
    # One already passed (made in the app): listed only when asked for.
    yesterday = utcnow().astimezone(TOKYO).date() - timedelta(days=1)
    await _rest_create(
        client,
        channel_id=lab,
        kind="deadline",
        title="過ぎた締切",
        due_on=yesterday.isoformat(),
        tz="Asia/Tokyo",
    )
    ahead = await _ok(client, token, "list_deadlines")
    assert _titles(ahead["deadlines"]) == ["全国大会 原稿", "奨学金 申請"]
    with_past = await _ok(client, token, "list_deadlines", include_past=True, channel="lab")
    assert _titles(with_past["deadlines"]) == ["過ぎた締切", "全国大会 原稿", "奨学金 申請"]
    assert with_past["deadlines"][0]["overdue"] is True
    january = await _ok(client, token, "list_deadlines", due_to="2030-01-31")
    assert _titles(january["deadlines"]) == ["全国大会 原稿"]
    # Deadlines are on the board's lists too, unless left out.
    board = await _ok(client, token, "list_tasks", scope="lab", include_deadlines=False)
    assert board["tasks"] == []

    # New reminder days and a new date: the plan follows, as when edited in the app.
    changed = await _ok(
        client, token, "update_deadline", deadline="全国大会", notice_days=[3], due="2030-01-17"
    )
    assert changed["changed"] == ["due", "notice_days"]
    assert await _notices(app, paper["id"]) == [(3, _jst(date(2030, 1, 14)))]

    # Done: the reminders stop; reopened: they come back.
    done = await _ok(client, token, "complete_deadline", deadline="全国大会 原稿")
    assert done["completed"] is True and "reminders" in done["note"]
    assert await _notices(app, paper["id"]) == []
    back = await _ok(client, token, "reopen_task", task="全国大会 原稿")
    assert back["reopened"] is True
    assert await _notices(app, paper["id"]) == [(3, _jst(date(2030, 1, 14)))]
    # And the bot posts it when its time comes (the app's worker).
    async with app.state.db.session_factory() as worker:
        assert await deadlines.fire_notices(worker, now=_jst(date(2030, 1, 14))) >= 1
    async with app.state.db.session_factory() as session:
        bot_id = await deadlines.bot_user_id(session)
        posts = (
            (
                await session.execute(
                    select(Message.body).where(
                        Message.sender_id == bot_id, Message.channel_id == uuid.UUID(lab)
                    )
                )
            )
            .scalars()
            .all()
        )
    assert any("全国大会 原稿" in body and "あと 3 日" in body for body in posts)

    # A task is not a deadline; a deadline needs a date and a channel's board.
    plain = await _ok(client, token, "create_task", title="ただのタスク", channel="lab")
    assert "not a deadline" in await _error(
        client, token, "complete_deadline", deadline=plain["task"]["id"]
    )
    assert "Invalid arguments" in await _error(
        client, token, "create_deadline", channel="lab", title="日付なし"
    )
    assert "no task board" in await _error(
        client, token, "create_deadline", channel="@tanaka", title="DM", due="2030-01-01"
    )


# --- permissions and private boards --------------------------------------------------------------


async def test_permissions_and_private_boards(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    root, alice = await _setup(client, db, as_user)
    bob = await make_user(db, "bob")
    as_user(root)
    others = await _channel(client, "others", [bob.id])  # public, alice is not in it
    news = await _channel(client, "news", [alice.id])
    restricted = await client.patch(f"{API}/channels/{news}", json={"posting_policy": "owners"})
    assert restricted.status_code == 200, restricted.text
    as_user(alice)
    secret = await _channel(client, "secret", [bob.id], type="private")
    hidden = await _rest_create(
        client, channel_id=secret, title="秘密のタスク", assignee_ids=[str(alice.id)]
    )
    await _rest_create(client, title="自分のメモ")
    token = (await _token(client))["token"]
    read = (await _token(client, scope="read"))["token"]

    # Not a member: no board, as in the app. An announcement channel: owners only.
    assert "not joined" in await _error(client, token, "create_task", title="x", channel="others")
    assert "not joined" in await _error(client, token, "list_tasks", scope=others)
    assert "posting_restricted" in await _error(
        client, token, "create_task", title="x", channel="news"
    )

    # A private board is hidden unless the administrator allows it; a personal task never is.
    mine = await _ok(client, read, "list_tasks")
    assert _titles(mine["tasks"]) == ["自分のメモ"] and mine["private_tasks_hidden"] == 1
    for tool, args in (
        ("create_task", {"title": "x", "channel": "secret"}),
        ("complete_task", {"task": hidden["id"]}),
        ("update_task", {"task": hidden["id"], "title": "y"}),
    ):
        assert "administrator does not let private" in await _error(client, token, tool, **args)
    assert "administrator does not let private" in await _error(
        client, read, "list_tasks", scope="secret"
    )
    assert "No task titled" in await _error(client, token, "complete_task", task="秘密のタスク")
    as_user(root)
    await _switch(client, mcp_allow_private=True)
    as_user(alice)
    mine = await _ok(client, read, "list_tasks")
    assert sorted(_titles(mine["tasks"])) == ["秘密のタスク", "自分のメモ"]
    assert "private_tasks_hidden" not in mine
    done = await _ok(client, token, "complete_task", task="秘密のタスク")
    assert done["completed"] is True and done["task"]["board"] == "#secret"
    made = await _ok(client, token, "create_task", title="非公開でも", channel="secret")
    assert made["task"]["channel_id"] == secret

    # Never what the app would not show: someone else's personal task, a DM as a board.
    as_user(bob)
    bobs = await _rest_create(client, title="ボブのタスク")
    as_user(alice)
    assert "No task with this id" in await _error(client, token, "complete_task", task=bobs["id"])
    assert "no task board" in await _error(client, token, "create_task", title="x", channel="@bob")
    assert "No task with this id" in await _error(
        client, token, "reopen_task", task=str(uuid.uuid4())
    )


# --- names ---------------------------------------------------------------------------------------


async def test_names_resolve_or_name_the_candidates(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    _root, alice = await _setup(client, db, as_user)
    taro = await _person(db, "tanaka", "田中 太郎")
    hanako = await _person(db, "hanako", "田中 花子")
    await make_user(db, "dave")
    as_user(alice)
    lab = await _channel(client, "lab", [taro.id, hanako.id])
    wide = await _channel(client, WIDE_LAB, [])  # NFKC-equal to lab
    token = (await _token(client))["token"]

    # People: two 田中 are named instead of picking one; whole names, parts, @usernames, ids.
    several = await _error(client, token, "create_task", title="x", channel=lab, assignees=["田中"])
    assert "Several members of #lab" in several
    assert "田中 太郎 (@tanaka)" in several and "田中 花子 (@hanako)" in several
    for ref, who in (
        ("田中 花子", hanako),
        ("花子さん", hanako),
        ("@tanaka", taro),
        ("TANAKA", taro),
        (str(taro.id), taro),
    ):
        made = await _ok(
            client, token, "create_task", title=f"担当 {ref}", channel=lab, assignees=[ref]
        )
        assert made["task"]["assignees"][0]["id"] == str(who.id), ref
    assert "No one has the username @nobody" in await _error(
        client, token, "create_task", title="x", channel=lab, assignees=["@nobody"]
    )
    assert "Dave (@dave) is not a member of #lab" in await _error(
        client, token, "create_task", title="x", channel=lab, assignees=["@dave"]
    )
    unknown = await _error(client, token, "create_task", title="x", channel=lab, assignees=["佐藤"])
    assert "No member of #lab matches '佐藤'" in unknown and "田中 太郎 (@tanaka)" in unknown
    assert "personal task has no assignees" in await _error(
        client, token, "create_task", title="x", assignees=["田中 花子"]
    )

    # Channels: two that read the same are named; an unknown one suggests near ones.
    assert "Several channels are called 'lab'" in await _error(
        client, token, "create_task", title="x", channel="lab"
    )
    assert f"#{WIDE_LAB}" in await _error(client, token, "list_tasks", scope="#lab")
    near = await _error(client, token, "create_task", title="x", channel="labo")
    assert "No channel 'labo'" in near and "Did you mean: #lab" in near
    assert (await _ok(client, token, "list_tasks", scope=wide))["tasks"] == []

    # Columns: by name, id or status; two of the same name are named.
    for _ in range(2):
        added = await client.post(
            f"{TASKS}/columns", json={"channel_id": lab, "name": "レビュー", "status": "doing"}
        )
        assert added.status_code == 201, added.text
    review = added.json()
    assert "several columns called 'レビュー'" in await _error(
        client, token, "create_task", title="x", channel=lab, column="レビュー"
    )
    in_review = await _ok(
        client, token, "create_task", title="レビュー待ち", channel=lab, column=review["id"]
    )
    assert in_review["task"]["column"] == "レビュー" and in_review["task"]["status"] == "doing"
    listed = await _ok(client, token, "list_tasks", scope=lab, status="レビュー")
    assert _titles(listed["tasks"]) == ["レビュー待ち"]
    doing = await _ok(client, token, "create_task", title="着手済み", channel=lab, column="doing")
    assert doing["task"]["column"] == "進行中"
    no_column = await _error(client, token, "create_task", title="x", channel=lab, column="保留")
    assert "#lab has no column '保留'" in no_column and "レビュー (doing)" in no_column
    assert "Unknown status '保留'" in await _error(
        client, token, "list_tasks", scope=lab, status="保留"
    )
    assert "no columns" in await _error(client, token, "create_task", title="x", column="保留")

    # Tasks by title: whole, then in part; several are named, unless one is open.
    await _ok(client, token, "create_task", title="資料作成", channel=lab)
    await _ok(client, token, "create_task", title="資料作成")
    ambiguous = await _error(client, token, "complete_task", task="資料作成")
    assert "Several tasks match '資料作成'" in ambiguous and "#lab" in ambiguous
    assert "personal" in ambiguous
    on_lab = await _ok(client, token, "complete_task", task="「資料作成」", channel=lab)
    assert on_lab["task"]["board"] == "#lab"
    left = await _ok(client, token, "complete_task", task="資料")  # the open one
    assert left["task"]["board"] == "personal"
    assert "No task titled '会議録'" in await _error(client, token, "complete_task", task="会議録")


# --- time zones and idempotency ------------------------------------------------------------------


async def test_dates_are_read_in_the_users_time_zone(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    _root, alice = await _setup(client, db, as_user)
    alice.quiet_hours_tz = "America/New_York"
    await db.commit()
    token = (await _token(client))["token"]

    local = await _ok(client, token, "create_task", title="NY 9 時", due="2030-01-11T09:00")
    assert local["time_zone"] == "America/New_York"
    assert local["task"]["due"] == "2030-01-11T09:00-05:00"
    stored = await _rest_task(client, local["task"]["id"])
    assert stored["due_at"] == "2030-01-11T14:00:00Z" and stored["due_tz"] == "America/New_York"
    offset = await _ok(
        client, token, "create_task", title="東京 9 時", due="2030-01-11T09:00+09:00"
    )
    assert offset["task"]["due"] == "2030-01-10T19:00-05:00"
    assert (await _rest_task(client, offset["task"]["id"]))["due_at"] == "2030-01-11T00:00:00Z"
    utc = await _ok(client, token, "create_task", title="UTC 9 時", due="2030-01-11T09:00Z")
    assert utc["task"]["due"] == "2030-01-11T04:00-05:00"
    all_day = await _ok(client, token, "create_task", title="終日", due="2030-01-11")
    assert all_day["task"]["due"] == "2030-01-11" and all_day["task"]["due_all_day"] is True
    assert await _alarms(app, all_day["task"]["id"]) == [
        (alice.id, datetime(2030, 1, 11, 13, tzinfo=UTC), "pending")  # 8:00 in New York
    ]
    for bad in ("next friday", "2030-13-01", "0001-01-01", "2030-01-11T25:00"):
        assert "Not an ISO 8601" in await _error(
            client, token, "create_task", title="x", due=bad
        ), bad
    # A past date is taken, as the app takes it.
    past = await _ok(client, token, "create_task", title="去年", due="2020-01-01")
    assert past["task"]["overdue"] is True
    # The due range is in the user's days too.
    on_tenth = await _ok(client, token, "list_tasks", due_from="2030-01-10", due_to="2030-01-10")
    assert _titles(on_tenth["tasks"]) == ["東京 9 時"]


async def test_creates_are_idempotent(
    app: FastAPI,
    client: AsyncClient,
    db: AsyncSession,
    as_user: Callable[[User], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Mid-window, so that the two calls cannot fall into two 10-minute windows.
    monkeypatch.setattr(task_tools, "utcnow", lambda: datetime(2026, 11, 30, 3, 5, tzinfo=UTC))
    await _setup(client, db, as_user)
    general = await _channel(client, "general", [])
    token = (await _token(client))["token"]
    other = (await _token(client))["token"]

    first = await _ok(client, token, "create_task", title="議事録を書く", channel="general")
    again = await _ok(
        client, token, "create_task", title="議事録を書く", channel="general", due="2030-01-01"
    )
    assert again["created"] is False and again["task"]["id"] == first["task"]["id"]
    assert "last 10 minutes" in again["note"] and "due" not in again["task"]
    personal = await _ok(client, token, "create_task", title="議事録を書く")
    assert personal["created"] is True and personal["task"]["id"] != first["task"]["id"]
    from_other = await _ok(client, other, "create_task", title="議事録を書く", channel="general")
    assert from_other["created"] is True
    rows = (await db.execute(select(Task).where(Task.title == "議事録を書く"))).scalars().all()
    assert len(rows) == 3

    keyed = await _ok(client, token, "create_task", title="A", idempotency_key="k1")
    rekeyed = await _ok(client, token, "create_task", title="B", idempotency_key="k1")
    assert rekeyed["created"] is False and rekeyed["task"]["id"] == keyed["task"]["id"]
    assert "idempotency_key was used before" in rekeyed["note"]
    deadline = await _ok(
        client,
        token,
        "create_deadline",
        channel="general",
        title="A",
        due="2030-01-01",
        idempotency_key="k1",
    )
    assert deadline["created"] is True
    twice = await _ok(
        client, token, "create_deadline", channel="general", title="A", due="2030-01-01"
    )
    assert twice["task"]["id"] != deadline["task"]["id"]  # keyed apart from unkeyed
    same = await _ok(
        client, token, "create_deadline", channel="general", title="A", due="2030-01-02"
    )
    assert same["created"] is False and same["task"]["id"] == twice["task"]["id"]

    # Deleted in the app since: the retry says so instead of failing obscurely.
    deleted = await client.delete(f"{TASKS}/{first['task']['id']}")
    assert deleted.status_code == 204
    assert "deleted since" in await _error(
        client, token, "create_task", title="議事録を書く", channel=general
    )


# --- audit and rate ------------------------------------------------------------------------------


async def test_audit_rows_name_task_ids_not_titles(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    _root, _alice = await _setup(client, db, as_user)
    general = await _channel(client, "general", [])
    made = await _token(client)
    token = made["token"]
    created = await _ok(
        client,
        token,
        "create_task",
        title="極秘の研究テーマ",
        channel="general",
        notes="非公開メモ",
    )
    await _ok(client, token, "list_tasks", scope="general")
    await _error(client, token, "complete_task", task="存在しない題名")
    rows = await _audits(db)
    assert [r.details["tool"] for r in rows] == ["create_task", "list_tasks", "complete_task"]
    write, listed, failed = rows
    assert write.target_id == made["id"]
    assert write.details["task_ids"] == [created["task"]["id"]]
    assert write.details["channel_ids"] == [general] and write.details["result_count"] == 1
    assert listed.details["task_ids"] == [created["task"]["id"]]
    assert listed.details["result_count"] == 1
    assert failed.details["error"] == "task_not_found" and "result_count" not in failed.details
    dumped = json.dumps([r.details for r in rows], ensure_ascii=False)
    for text in ("極秘", "非公開メモ", "存在しない"):
        assert text not in dumped

    # The task tools count toward the token's rate like any tool call.
    app.state.limiters["mcp_call"] = RateLimiter(1)
    await _ok(client, token, "list_deadlines")
    limited = await _rpc(
        client, token, "tools/call", {"name": "create_task", "arguments": {"title": "x"}}
    )
    assert limited.status_code == 429 and limited.json()["error"]["code"] == "rate_limited"
