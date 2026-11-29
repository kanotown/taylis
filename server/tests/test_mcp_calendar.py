"""M199 (docs/MCP.md §13): the calendar and reminders through MCP — the tools in the list and their
annotations, creating and changing events as the app does (the 「予定」 bot's line, the alarms,
repeating events), private calendars hidden unless allowed, free time from what the requester can
see only (no hidden event, title or personal calendar of anyone else), and reminders (a note in
the DM with oneself, a message, completing and cancelling as the app does)."""

import json
import uuid
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import utcnow
from app.modules.calendar.models import CalendarEvent
from app.modules.messages.models import Message
from app.modules.reminders import service as reminders
from app.modules.reminders.models import Reminder
from app.modules.users.models import User
from tests.helpers import make_user
from tests.test_mcp import API, _audits, _channel, _error, _ok, _post, _rpc, _setup, _switch, _token
from tests.test_mcp_tasks import _person

TOKYO = ZoneInfo("Asia/Tokyo")
EVENTS = f"{API}/calendar/events"
READ_TOOLS = ("list_events", "find_free_time", "list_reminders")
WRITE_TOOLS = (
    "create_event",
    "update_event",
    "create_reminder",
    "complete_reminder",
    "cancel_reminder",
)


def _jst(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=TOKYO)


async def _rest_event(client: AsyncClient, **body: Any) -> dict[str, Any]:
    response = await client.post(EVENTS, json={"client_event_id": str(uuid.uuid4()), **body})
    assert response.status_code == 201, response.text
    data: dict[str, Any] = response.json()
    return data


def _timed(day: date, start: int, end: int, **extra: Any) -> dict[str, Any]:
    return {
        "starts_at": _jst(day, start).isoformat(),
        "ends_at": _jst(day, end).isoformat(),
        **extra,
    }


# --- the list ------------------------------------------------------------------------------------


async def test_calendar_and_reminder_tools_are_listed_with_their_annotations(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    await _setup(client, db, as_user)
    read = await _token(client, scope="read")
    write = (await _token(client))["token"]
    listed = {
        t["name"]: t
        for t in (await _rpc(client, read["token"], "tools/list")).json()["result"]["tools"]
    }
    assert set(READ_TOOLS) <= set(listed) and not set(WRITE_TOOLS) & set(listed)
    for name in READ_TOOLS:
        assert listed[name]["annotations"]["readOnlyHint"] is True
    tools = {
        t["name"]: t for t in (await _rpc(client, write, "tools/list")).json()["result"]["tools"]
    }
    for name in WRITE_TOOLS:
        annotations = tools[name]["annotations"]
        assert annotations["readOnlyHint"] is False and annotations["destructiveHint"] is False
        assert annotations["openWorldHint"] is False
    assert tools["update_event"]["annotations"]["idempotentHint"] is True
    assert tools["complete_reminder"]["annotations"]["idempotentHint"] is True
    assert tools["create_event"]["annotations"]["idempotentHint"] is False
    assert "Nothing can be deleted" in tools["update_event"]["description"]
    assert "no delete" in tools["cancel_reminder"]["description"]
    assert "never shows anyone's personal calendar" in tools["find_free_time"]["description"]
    assert tools["create_event"]["inputSchema"]["required"] == ["title", "start"]
    assert not [n for n in tools if "delete" in n or "snooze" in n]

    refused = await _rpc(
        client,
        read["token"],
        "tools/call",
        {"name": "create_event", "arguments": {"title": "x", "start": "2030-01-10"}},
    )
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "insufficient_scope"
    assert (await _audits(db))[-1].details["error"] == "insufficient_scope"
    assert (await db.execute(select(CalendarEvent))).scalars().first() is None


# --- events --------------------------------------------------------------------------------------


async def test_events_are_made_listed_and_changed_as_in_the_app(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    _root, alice = await _setup(client, db, as_user)
    bob = await make_user(db, "bob")
    as_user(alice)
    lab = await _channel(client, "研究ミーティング", [bob.id])
    token = (await _token(client))["token"]

    # A personal timed event, no offset: alice's zone; an hour long by default.
    made = await _ok(
        client,
        token,
        "create_event",
        title="論文を読む会",
        start="2030-01-10T10:00",
        location="A棟",
    )
    assert made["created"] is True and made["time_zone"] == "Asia/Tokyo"
    event = made["event"]
    assert event["calendar"] == "personal" and event["start"] == "2030-01-10T10:00+09:00"
    assert event["end"] == "2030-01-10T11:00+09:00" and event["weekday"] == "Thu"
    assert event["link"] == f"http://testserver/e/{event['id']}" and event["can_edit"] is True
    rest = (await client.get(f"{EVENTS}/{event['id']}")).json()
    assert rest["starts_at"].startswith("2030-01-10T01:00") and rest["location"] == "A棟"
    again = await _ok(
        client,
        token,
        "create_event",
        title="論文を読む会",
        start="2030-01-10T10:00",
        location="A棟",
    )
    assert again["created"] is False and again["event"]["id"] == event["id"]

    # A channel's all-day event: the 「予定」 bot's line in the channel, as the app's default.
    before = await db.scalar(
        select(Message.id).where(Message.channel_id == uuid.UUID(lab)).limit(1)
    )
    assert before is None
    trip = await _ok(
        client,
        token,
        "create_event",
        title="学会出張",
        start="2030-01-11",
        end="2030-01-12",
        calendar="#研究ミーティング",
        idempotency_key="trip",
    )
    assert trip["event"]["all_day"] is True and trip["event"]["end_date"] == "2030-01-12"
    assert trip["event"]["calendar"] == "#研究ミーティング" and "予定" in trip["note"]
    posted = (
        (await db.execute(select(Message).where(Message.channel_id == uuid.UUID(lab))))
        .scalars()
        .all()
    )
    assert len(posted) == 1 and f"/e/{trip['event']['id']}" in posted[0].body
    quiet = await _ok(
        client,
        token,
        "create_event",
        title="打ち合わせ",
        start="2030-01-11T15:00",
        end="2030-01-11T15:30",
        calendar=lab,
        announce=False,
        notes="資料は <@" + str(bob.id) + "> が用意",
    )
    assert quiet["event"]["notes"] == "資料は @Bob が用意"

    # A task due on those days shows too (as the calendar shows it), unless asked not to.
    task = await client.post(
        f"{API}/tasks",
        json={"title": "査読の返事", "due_on": "2030-01-11", "client_task_id": str(uuid.uuid4())},
    )
    assert task.status_code == 201, task.text
    listed = await _ok(client, token, "list_events", from_date="2030-01-10", to_date="2030-01-12")
    assert [e["title"] for e in listed["events"]] == ["論文を読む会", "学会出張", "打ち合わせ"]
    assert [t["title"] for t in listed["tasks_and_deadlines_due"]] == ["査読の返事"]
    personal = await _ok(
        client,
        token,
        "list_events",
        from_date="2030-01-10",
        calendar="personal",
        include_tasks=False,
    )
    assert [e["title"] for e in personal["events"]] == ["論文を読む会"]
    assert "tasks_and_deadlines_due" not in personal
    only_lab = await _ok(client, token, "list_events", from_date="2030-01-10", calendar=lab)
    assert [e["title"] for e in only_lab["events"]] == ["学会出張", "打ち合わせ"]
    assert only_lab["tasks_and_deadlines_due"] == []
    assert "At most 100 days" in await _error(
        client, token, "list_events", from_date="2030-01-01", to_date="2030-06-01"
    )

    # Changing: a new start keeps the length; an empty place clears it; only what is given.
    moved = await _ok(
        client, token, "update_event", event=event["id"], start="2030-01-10T14:00", location=""
    )
    assert moved["changed"] == ["location", "time"]
    assert moved["event"]["start"] == "2030-01-10T14:00+09:00"
    assert moved["event"]["end"] == "2030-01-10T15:00+09:00" and "location" not in moved["event"]
    whole_day = await _ok(client, token, "update_event", event=event["id"], start="2030-01-13")
    assert (
        whole_day["event"]["all_day"] is True and whole_day["event"]["start_date"] == "2030-01-13"
    )
    assert "Nothing to change" in await _error(client, token, "update_event", event=event["id"])
    assert "not on a day" in await _error(
        client, token, "update_event", event=quiet["event"]["id"], end="2030-01-12"
    )

    # Bob may not change alice's event in the channel (only its creator, owners, admins).
    as_user(bob)
    bobs = (await _token(client))["token"]
    assert "calendar_edit_restricted" in await _error(
        client, bobs, "update_event", event=quiet["event"]["id"], title="変更"
    )
    assert "No event with this id that you can see" in await _error(
        client, bobs, "update_event", event=event["id"], title="他人の予定"
    )

    # A repeating event: its time changes per occurrence (occurrence_start and scope).
    as_user(alice)
    weekly = await _rest_event(
        client, title="ゼミ", **_timed(date(2030, 2, 4), 13, 14), rrule="FREQ=WEEKLY"
    )
    found = await _ok(client, token, "list_events", from_date="2030-02-11", to_date="2030-02-11")
    second = found["events"][0]
    assert second["recurring"] is True and second["series_id"] == weekly["id"]
    assert "occurrence_start" in await _error(
        client, token, "update_event", event=weekly["id"], start="2030-02-11T15:00"
    )
    one = await _ok(
        client,
        token,
        "update_event",
        event=weekly["id"],
        occurrence_start=second["occurrence_start"],
        start="2030-02-11T15:00",
    )
    assert one["event"]["start"] == "2030-02-11T15:00+09:00"
    again_week = await _ok(
        client, token, "list_events", from_date="2030-02-18", to_date="2030-02-18"
    )
    assert again_week["events"][0]["start"] == "2030-02-18T13:00+09:00"
    renamed = await _ok(client, token, "update_event", event=weekly["id"], title="輪講")
    assert renamed["event"]["title"] == "輪講"

    # The audit rows name the events, never their titles.
    rows = await _audits(db)
    assert any(event["id"] in r.details.get("event_ids", []) for r in rows)
    assert "論文" not in json.dumps([r.details for r in rows], ensure_ascii=False)


async def test_private_calendars_are_hidden_unless_allowed(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    root, alice = await _setup(client, db, as_user)
    bob = await make_user(db, "bob")
    as_user(alice)
    secret = await _channel(client, "secret", [bob.id], type="private")
    hidden = await _rest_event(
        client, title="内緒の打ち合わせ", channel_id=secret, **_timed(date(2030, 1, 10), 10, 11)
    )
    await _rest_event(client, title="自分の予定", **_timed(date(2030, 1, 10), 12, 13))
    as_user(bob)
    others = await _channel(client, "bobs-public", [])
    as_user(alice)
    token = (await _token(client))["token"]

    listed = await _ok(client, token, "list_events", from_date="2030-01-10")
    assert [e["title"] for e in listed["events"]] == ["自分の予定"]
    assert listed["private_events_hidden"] == 1
    assert "内緒" not in json.dumps(listed, ensure_ascii=False)
    for call in (
        _error(client, token, "list_events", calendar="#secret"),
        _error(client, token, "update_event", event=hidden["id"], title="x"),
        _error(client, token, "create_event", title="x", start="2030-01-10", calendar="secret"),
    ):
        assert "administrator does not let private" in await call
    assert "You have not joined #bobs-public" in await _error(
        client, token, "create_event", title="x", start="2030-01-10", calendar=others
    )
    assert "Direct messages have no shared calendar" in await _error(
        client, token, "create_event", title="x", start="2030-01-10", calendar="@bob"
    )

    as_user(root)
    await _switch(client, mcp_allow_private=True)
    as_user(alice)
    listed = await _ok(client, token, "list_events", from_date="2030-01-10")
    assert [e["title"] for e in listed["events"]] == ["内緒の打ち合わせ", "自分の予定"]
    assert "private_events_hidden" not in listed


# --- free time -----------------------------------------------------------------------------------


async def test_free_time_uses_only_what_the_requester_can_see(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    root, alice = await _setup(client, db, as_user)
    tanaka = await _person(db, "tanaka", "田中 太郎")
    monday = date(2030, 1, 14)
    as_user(alice)
    lab = await _channel(client, "lab", [tanaka.id])
    secret = await _channel(client, "secret", [tanaka.id], type="private")
    await _rest_event(client, title="歯医者", **_timed(monday, 10, 11))
    await _rest_event(client, title="ゼミ", channel_id=lab, **_timed(monday, 16, 17))
    await _rest_event(client, title="内緒の面談", channel_id=secret, **_timed(monday, 11, 12))
    await _rest_event(
        client, title="全日の学会", start_date="2030-01-15", end_date="2030-01-15", all_day=True
    )
    as_user(tanaka)
    await _rest_event(client, title="田中の秘密の予定", **_timed(monday, 13, 15))
    tanaka_only = await _channel(client, "tanaka-room", [])
    await _rest_event(
        client, title="田中だけのゼミ", channel_id=tanaka_only, **_timed(monday, 9, 10)
    )
    as_user(alice)
    token = (await _token(client))["token"]

    free = await _ok(
        client,
        token,
        "find_free_time",
        duration_minutes=60,
        from_date="2030-01-12",
        to_date="2030-01-15",
        people=["田中さん"],
    )
    windows = [(w["start"], w["end"]) for w in free["free"]]
    # Saturday and Sunday are left out; Tuesday is the all-day 学会.
    assert windows == [
        ("2030-01-14T09:00+09:00", "2030-01-14T10:00+09:00"),
        ("2030-01-14T11:00+09:00", "2030-01-14T16:00+09:00"),
        ("2030-01-14T17:00+09:00", "2030-01-14T18:00+09:00"),
    ]
    dumped = json.dumps(free, ensure_ascii=False)
    for title in ("歯医者", "ゼミ", "内緒", "秘密", "学会"):
        assert title not in dumped, title
    me, other = free["considered"]
    assert me["you"] is True and me["events_counted"] == 3
    assert other["person"]["username"] == "tanaka" and other["events_counted"] == 1
    assert "#lab" in other["counted"] and "personal calendar" in other["not_counted"]
    assert any("private channels" in n for n in free["not_considered"])
    assert free["working_hours"] == "09:00-18:00" and free["weekdays_only"] is True

    weekend = await _ok(
        client,
        token,
        "find_free_time",
        duration_minutes=120,
        from_date="2030-01-12",
        to_date="2030-01-12",
        include_weekends=True,
        work_start="10:00",
        work_end="12:00",
    )
    assert [(w["start"], w["minutes"]) for w in weekend["free"]] == [
        ("2030-01-12T10:00+09:00", 120)
    ]
    no_channels = await _ok(
        client,
        token,
        "find_free_time",
        duration_minutes=60,
        from_date="2030-01-14",
        to_date="2030-01-14",
        people=["@tanaka"],
        channel_events_busy=False,
        all_day_events_busy=False,
    )
    assert [(w["start"], w["end"]) for w in no_channels["free"]] == [
        ("2030-01-14T09:00+09:00", "2030-01-14T10:00+09:00"),
        ("2030-01-14T11:00+09:00", "2030-01-14T18:00+09:00"),
    ]
    assert no_channels["considered"][1]["events_counted"] == 0

    # The administrator lets private conversations through: the private channel's event counts.
    as_user(root)
    await _switch(client, mcp_allow_private=True)
    as_user(alice)
    allowed = await _ok(
        client,
        token,
        "find_free_time",
        duration_minutes=60,
        from_date="2030-01-14",
        to_date="2030-01-14",
        people=["tanaka"],
    )
    assert [w["start"] for w in allowed["free"]] == [
        "2030-01-14T09:00+09:00",
        "2030-01-14T12:00+09:00",
        "2030-01-14T17:00+09:00",
    ]

    # Two 田中: the candidates, no guess.
    await _person(db, "tanaka2", "田中 花子")
    as_user(alice)
    ambiguous = await _error(client, token, "find_free_time", duration_minutes=30, people=["田中"])
    assert "Several people match" in ambiguous
    assert "(@tanaka)" in ambiguous and "(@tanaka2)" in ambiguous
    assert "work_end must be after" in await _error(
        client, token, "find_free_time", duration_minutes=30, work_start="18:00", work_end="09:00"
    )


# --- reminders -----------------------------------------------------------------------------------


async def test_reminders_as_the_app_has_them(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    root, alice = await _setup(client, db, as_user)
    bob = await make_user(db, "bob")
    as_user(alice)
    lab = await _channel(client, "lab", [bob.id])
    secret = await _channel(client, "secret", [bob.id], type="private")
    in_lab = await _post(client, lab, "来週の発表資料を共有します")
    in_secret = await _post(client, secret, "内緒の相談")
    soon = utcnow() + timedelta(days=2)
    secret_reminder = await client.post(
        f"{API}/messages/{in_secret['id']}/reminders", json={"remind_at": soon.isoformat()}
    )
    assert secret_reminder.status_code == 201
    token = (await _token(client))["token"]
    day = (utcnow().astimezone(TOKYO) + timedelta(days=1)).date()
    when = f"{day.isoformat()}T09:00"

    # A text: noted in the DM with oneself, the reminder set on that note.
    made = await _ok(client, token, "create_reminder", text="査読の返事を書く", when=when)
    assert made["created"] is True and "DM with yourself" in made["note"]
    reminder = made["reminder"]
    assert reminder["status"] == "pending" and reminder["when"] == f"{when}+09:00"
    assert reminder["message"]["text"] == "査読の返事を書く" and reminder["message"]["your_note"]
    again = await _ok(client, token, "create_reminder", text="査読の返事を書く", when=when)
    assert again["created"] is False and again["reminder"]["id"] == reminder["id"]
    notes = (
        (await db.execute(select(Message).where(Message.body == "査読の返事を書く")))
        .scalars()
        .all()
    )
    assert len(notes) == 1
    rows = (await db.execute(select(Reminder).where(Reminder.user_id == alice.id))).scalars().all()
    assert len(rows) == 2  # this one and the one on the private message

    # About a message, by its permalink: the text is the reminder's note.
    linked = await _ok(
        client,
        token,
        "create_reminder",
        text="資料を見る",
        when=when.replace("09:00", "10:00"),
        message=f"http://testserver/m/{in_lab['id']}",
    )
    assert linked["reminder"]["note"] == "資料を見る"
    assert linked["reminder"]["message"]["conversation"] == "#lab"
    assert "administrator does not let private" in await _error(
        client, token, "create_reminder", text="x", when=when, message=in_secret["id"]
    )
    assert "Give a date and a time" in await _error(
        client, token, "create_reminder", text="x", when=day.isoformat()
    )
    assert "within a year" in await _error(
        client, token, "create_reminder", text="x", when="2099-01-01T09:00"
    )

    listed = await _ok(client, token, "list_reminders")
    by_id = {r["id"]: r for r in listed["reminders"]}
    assert len(by_id) == 3
    hidden = next(r for r in listed["reminders"] if r["message"].get("hidden"))
    assert "text" not in hidden["message"] and "内緒" not in json.dumps(listed, ensure_ascii=False)

    # Not due yet: cancelled, not completed (as 「取り消し」 in the app).
    assert "not gone off yet" in await _error(
        client, token, "complete_reminder", reminder=reminder["id"]
    )
    cancelled = await _ok(client, token, "cancel_reminder", reminder=reminder["id"])
    assert cancelled["cancelled"] is True and cancelled["reminder"]["status"] == "cancelled"
    assert "No open reminder" in await _error(
        client, token, "cancel_reminder", reminder=reminder["id"]
    )
    # Gone off: completed (「完了」), not cancelled.
    async with app.state.db.session_factory() as worker:
        assert await reminders.fire_due(worker, now=utcnow() + timedelta(days=3)) == 2
    fired = await _ok(client, token, "list_reminders", status="fired")
    assert {r["id"] for r in fired["reminders"]} == {
        linked["reminder"]["id"],
        str(uuid.UUID(secret_reminder.json()["id"])),
    }
    assert "already went off" in await _error(
        client, token, "cancel_reminder", reminder=linked["reminder"]["id"]
    )
    done = await _ok(client, token, "complete_reminder", reminder=linked["reminder"]["id"])
    assert done["completed"] is True
    left = (await client.get(f"{API}/reminders")).json()
    assert [r["id"] for r in left] == [secret_reminder.json()["id"]]

    # The audit rows name the reminders, never their text.
    audits = await _audits(db)
    assert any(reminder["id"] in r.details.get("reminder_ids", []) for r in audits)
    assert "査読" not in json.dumps([r.details for r in audits], ensure_ascii=False)
    del root
