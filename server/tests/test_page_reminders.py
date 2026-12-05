"""M233 (docs/WIKI.md §34.24): date mentions in the canvas dialect and reminders on them.

The dialect's shared cases (apps/shared/inline-format.json `date_mention`), the readings and the
search indexes, the page reminders' API, how they follow their dates when the page changes, the
worker and the push, and what the clients before M233 get (nothing about pages).
"""

import json
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.doctext import dates
from app.core.doctext.blocks import reading_text
from app.core.settings import Settings
from app.core.time import utcnow
from app.events.models import OutboxEvent
from app.modules.importer.notion_blocks import comment_text, date_value
from app.modules.reminders import service as reminders
from app.modules.reminders.models import Reminder
from app.modules.wiki.models import WikiPage
from tests.helpers import make_user
from tests.test_notion_blocks import Hooks
from tests.test_push_planner import add_device, deliveries, relay_with_planner
from tests.wiki_helpers import API, Actor, create_page, key, save
from tests.wiki_helpers import set_access as share

SHARED = json.loads(
    (Path(__file__).resolve().parents[2] / "apps" / "shared" / "inline-format.json").read_text()
)["date_mention"]


def _code(response: Any) -> str:
    return str(response.json()["error"]["code"])


async def _page(client: AsyncClient, page_id: str) -> dict[str, Any]:
    response = await client.get(f"{API}/wiki/pages/{page_id}")
    assert response.status_code == 200, response.text
    out: dict[str, Any] = response.json()
    return out


async def _edit(client: AsyncClient, page_id: str, body: str) -> dict[str, Any]:
    page = await _page(client, page_id)
    response = await save(client, page, body)
    assert response.status_code == 200, response.text
    out: dict[str, Any] = response.json()["page"]
    return out


async def _remind(
    client: AsyncClient, page_id: str, mention: str, at: datetime, **extra: Any
) -> Any:
    return await client.post(
        f"{API}/wiki/pages/{page_id}/reminders",
        json={"mention": mention, "remind_at": at.isoformat(), **extra},
    )


async def _mine(client: AsyncClient, *, pages: bool = True) -> list[dict[str, Any]]:
    params = {"include": "page"} if pages else {}
    response = await client.get(f"{API}/reminders", params=params)
    assert response.status_code == 200, response.text
    out: list[dict[str, Any]] = response.json()
    return out


async def _events(db: AsyncSession, kind: str) -> list[OutboxEvent]:
    stmt = select(OutboxEvent).where(OutboxEvent.event_type == kind).order_by(OutboxEvent.id)
    return list((await db.execute(stmt)).scalars().all())


# --- the dialect -------------------------------------------------------------------------------


def test_shared_cases_read_the_same_values() -> None:
    """The values the shared cases make chips of are the ones `values_in` finds — also inside a
    code span, emphasis, a highlight or a link, which hold text (review v0.1.105-main: the
    server's reading skipped those cases and followed a date made bold) — and the readings are the
    cases' (the server's reading_text)."""
    highlights = json.loads(
        (Path(__file__).resolve().parents[2] / "apps" / "shared" / "inline-format.json").read_text()
    )["highlight"]["cases"]
    checked = 0
    for case in [*SHARED["cases"], *highlights]:
        if case.get("canvas", True) is False:
            continue
        chips = [token[1] for token in case["tokens"] if token[0] == "date"]
        assert dates.values_in(case["line"]) == chips, case["name"]
        checked += 1
        if "reading" in case:
            assert reading_text(case["line"]) == case["reading"], case["name"]
    assert checked >= 25


def test_values_and_readings() -> None:
    assert dates.parse("2026-02-30") is None
    assert dates.parse("2026-12-04T15:00+15:00") is None
    assert dates.parse("2028-02-29") is not None
    assert dates.reading("2026-12-04T09:30-05:00") == "2026-12-04 09:30"
    body = (
        "a <@date:2026-12-04>\n```\n<@date:2026-12-05>\n```\n"
        "`<@date:2026-12-06>` <@date:2026-12-04>"
    )
    assert dates.values_in(body) == ["2026-12-04", "2026-12-04"]
    assert (
        reading_text(body)
        == "a 2026-12-04\n```\n<@date:2026-12-05>\n```\n`<@date:2026-12-06>` 2026-12-04"
    )
    assert dates.line_of(body, "2026-12-05") is None
    assert dates.shift("2026-12-04", "2026-12-06") == timedelta(days=2)
    assert dates.shift("2026-12-04T15:00+09:00", "2026-12-04T17:30+09:00") == timedelta(
        hours=2, minutes=30
    )
    assert dates.shift("2026-12-04", "2026-12-05T09:00+09:00") == timedelta(days=1)
    stamp = datetime.fromisoformat("2026-12-04T06:00:00+00:00")
    assert dates.format_value(stamp.date(), stamp) == "2026-12-04T06:00+00:00"


def test_notion_dates_become_chips_in_pages_and_text_in_comments() -> None:
    assert date_value({"start": "2026-12-03"}) == ("2026-12-03", False)
    assert date_value({"start": "2026-12-03T06:00:00.000Z"}) == ("2026-12-03T15:00+09:00", False)
    assert date_value({"start": "2026-12-03T15:00:00", "time_zone": "America/New_York"}) == (
        "2026-12-04T05:00+09:00",
        False,
    )
    assert date_value({"start": "2026-12-24", "end": "2026-12-26"}) == ("2026-12-24", True)
    assert date_value({"start": "soon"}) is None
    item = {
        "type": "mention",
        "mention": {"type": "date", "date": {"start": "2026-12-03", "end": None}},
        "annotations": {"bold": True},
        "plain_text": "2026-12-03",
        "href": None,
    }
    assert comment_text([item], Hooks()) == "**2026-12-03**"


# --- the search ----------------------------------------------------------------------------------


async def test_search_finds_the_date_not_the_signs(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    as_user(alice)
    page = await create_page(
        client, title="予定", body="提出 <@date:2026-12-04T15:00+09:00> zebra\n"
    )
    for q in ("2026-12-04", "zebra"):
        found = (await client.get(f"{API}/search/pages", params={"q": q})).json()
        assert [h["page"]["id"] for h in found["hits"]] == [page["id"]], q
        assert "<@date:" not in found["hits"][0]["snippet"], q
    for q in ("date", "+09"):
        found = (await client.get(f"{API}/search/pages", params={"q": q})).json()
        assert found["hits"] == [], q


# --- the API -------------------------------------------------------------------------------------


async def test_a_page_reminder_is_personal_and_validated(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    as_user(alice)
    page = await create_page(client, title="締切", body="申請書：<@date:2026-12-04>\n")
    later = utcnow() + timedelta(hours=2)
    made = await _remind(client, page["id"], "2026-12-04", later, note=" 出す ")
    assert made.status_code == 201, made.text
    row = made.json()
    assert row["message_id"] is None and row["channel_id"] is None
    assert row["page_id"] == page["id"] and row["page_title"] == "締切"
    assert (row["mention"], row["mention_state"], row["note"]) == ("2026-12-04", "ok", "出す")
    assert row["preview"] == "申請書：2026-12-04" and row["status"] == "pending"
    # The same again is the one there (a retry).
    again = await _remind(client, page["id"], "2026-12-04", later)
    assert again.status_code == 200 and again.json()["id"] == row["id"]

    # Old clients (no include) never see it; the event is its own type.
    assert await _mine(client, pages=False) == []
    assert [r["id"] for r in await _mine(client)] == [row["id"]]
    assert await _events(db, "reminder.updated") == []
    sent = await _events(db, "wiki.reminder.updated")
    assert [(e.audience_id, e.payload["reminder"]["status"]) for e in sent] == [
        (alice.id, "pending")
    ]

    missing = await _remind(client, page["id"], "2026-12-05", later)
    assert missing.status_code == 409 and _code(missing) == "date_mention_not_found"
    wrong = await _remind(client, page["id"], "2026-02-30", later)
    assert wrong.status_code == 400 and _code(wrong) == "invalid_date_mention"
    soon = await _remind(client, page["id"], "2026-12-04", utcnow())
    assert soon.status_code == 400 and _code(soon) == "remind_at_too_soon"
    far = await _remind(client, page["id"], "2026-12-04", utcnow() + timedelta(days=400))
    assert far.status_code == 400 and _code(far) == "remind_at_too_far"
    gone = await _remind(client, str(uuid.uuid4()), "2026-12-04", later)
    assert gone.status_code == 404 and _code(gone) == "page_not_found"
    # A code span is not a chip.
    coded = await create_page(client, title="C", body="`<@date:2026-12-04>`\n")
    assert (await _remind(client, coded["id"], "2026-12-04", later)).status_code == 409

    # Bob cannot read a private page: 404; he sees nothing of Alice's.
    private = await create_page(
        client, title="秘密", body="<@date:2026-12-04>\n", access_="private"
    )
    as_user(bob)
    hidden = await _remind(client, private["id"], "2026-12-04", later)
    assert hidden.status_code == 404 and _code(hidden) == "page_not_found"
    assert await _mine(client) == []
    assert (await client.delete(f"{API}/reminders/{row['id']}")).status_code == 404
    # Cancelling is the owner's; it leaves the list.
    as_user(alice)
    assert (await client.delete(f"{API}/reminders/{row['id']}")).status_code == 204
    assert await _mine(client) == []
    assert (await client.delete(f"{API}/reminders/{row['id']}")).status_code == 404
    statuses = [e.payload["reminder"]["status"] for e in await _events(db, "wiki.reminder.updated")]
    assert statuses == ["pending", "cancelled"]


async def test_the_body_never_changes_and_the_reminder_follows_its_date(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    as_user(alice)
    body = "# 予定\n\n- 申請 <@date:2026-12-04>\n- 面談 <@date:2026-12-10T15:00+09:00>\n"
    page = await create_page(client, title="予定", body=body)
    at = utcnow() + timedelta(days=3)
    row = (await _remind(client, page["id"], "2026-12-04", at)).json()
    timed = (
        await _remind(client, page["id"], "2026-12-10T15:00+09:00", at + timedelta(hours=1))
    ).json()
    after = await _page(client, page["id"])
    assert after["body"] == body and after["version"] == page["version"]

    # Bob (who may edit) moves the date: Alice's reminder moves by the same two days.
    as_user(bob)
    moved = body.replace("<@date:2026-12-04>", "<@date:2026-12-06>")
    await _edit(client, page["id"], moved)
    as_user(alice)
    mine = {r["id"]: r for r in await _mine(client)}
    assert mine[row["id"]]["mention"] == "2026-12-06"
    assert datetime.fromisoformat(mine[row["id"]]["remind_at"]) == at + timedelta(days=2)
    assert mine[row["id"]]["preview"] == "- 申請 2026-12-06"
    assert mine[timed["id"]]["mention"] == "2026-12-10T15:00+09:00"

    # A time moved by 90 minutes moves its reminder by as much.
    later = moved.replace("2026-12-10T15:00+09:00", "2026-12-10T16:30+09:00")
    await _edit(client, page["id"], later)
    mine = {r["id"]: r for r in await _mine(client)}
    assert datetime.fromisoformat(mine[timed["id"]]["remind_at"]) == at + timedelta(
        hours=2, minutes=30
    )

    # Deleted: orphaned (kept, still due); written again: ok.
    deleted = later.replace(" <@date:2026-12-06>", "")
    await _edit(client, page["id"], deleted)
    mine = {r["id"]: r for r in await _mine(client)}
    assert (mine[row["id"]]["mention_state"], mine[row["id"]]["preview"]) == ("orphaned", "")
    assert mine[row["id"]]["mention"] == "2026-12-06"
    await _edit(client, page["id"], later)
    assert {r["id"]: r for r in await _mine(client)}[row["id"]]["mention_state"] == "ok"

    # Two dates changed at once: which went where is not known — orphaned, not moved.
    both = later.replace("2026-12-06", "2026-12-07").replace("T16:30", "T17:00")
    await _edit(client, page["id"], both)
    mine = {r["id"]: r for r in await _mine(client)}
    assert {mine[row["id"]]["mention_state"], mine[timed["id"]]["mention_state"]} == {"orphaned"}
    assert datetime.fromisoformat(mine[row["id"]]["remind_at"]) == at + timedelta(days=2)

    # A restored version brings the dates back (the one before the two changes); the first
    # version's dates are not theirs any more (they moved).
    history = (await client.get(f"{API}/wiki/pages/{page['id']}/revisions")).json()["items"]
    for version, states in ((history[-1]["id"], {"orphaned"}), (history[1]["id"], {"ok"})):
        restored = await client.post(
            f"{API}/wiki/pages/{page['id']}/revisions/{version}/restore",
            json={"client_save_id": key()},
        )
        assert restored.status_code == 200, restored.text
        mine = {r["id"]: r for r in await _mine(client)}
        assert {mine[row["id"]]["mention_state"], mine[timed["id"]]["mention_state"]} == states
    assert {e.audience_id for e in await _events(db, "wiki.reminder.updated")} == {alice.id}


async def test_due_page_reminders_fire_and_nudge_the_owner(
    app: FastAPI,
    client: AsyncClient,
    db: AsyncSession,
    as_user: Actor,
    test_settings: Settings,
) -> None:
    alice = await make_user(db, "alice")
    await add_device(db, alice)
    as_user(alice)
    page = await create_page(client, title="学会", body="締切 <@date:2026-12-04>\n")
    later = utcnow() + timedelta(hours=1)
    row = (await _remind(client, page["id"], "2026-12-04", later, note="原稿")).json()
    async with app.state.db.session_factory() as worker_db:
        assert await reminders.fire_due(worker_db, now=utcnow()) == 0
        assert await reminders.fire_due(worker_db, now=later + timedelta(minutes=1)) == 1
        assert await reminders.fire_due(worker_db, now=later + timedelta(minutes=1)) == 0
    listed = await _mine(client)
    assert [(r["id"], r["status"]) for r in listed] == [(row["id"], "fired")]
    assert await reminders.fired_count(db, alice.id) == 1

    relay = relay_with_planner(app, test_settings)
    while await relay.process_batch():
        pass
    rows = await deliveries(db)
    assert len(rows) == 1
    payload = rows[0].payload
    assert payload["kind"] == "page" and payload["page_id"] == page["id"]
    assert payload["title"] == "リマインダー"
    assert payload["body"] == "原稿 — 「学会」：締切 2026-12-04"
    assert payload["collapse_key"] == f"reminder:{row['id']}"
    assert payload["channel_id"] is None and payload["message_id"] is None

    assert (await client.delete(f"{API}/reminders/{row['id']}")).status_code == 204
    assert await _mine(client) == []
    assert await reminders.fired_count(db, alice.id) == 0


async def test_a_page_no_longer_readable_hides_and_cancels_its_reminders(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    as_user(alice)
    page = await create_page(client, title="共有", body="<@date:2026-12-04>\n", access_="private")
    await share(
        client,
        page["id"],
        [("user", str(alice.id), "full"), ("user", str(bob.id), "view")],
        inherit=False,
    )
    as_user(bob)
    later = utcnow() + timedelta(hours=1)
    row = (await _remind(client, page["id"], "2026-12-04", later)).json()
    assert [r["id"] for r in await _mine(client)] == [row["id"]]
    # Trashed: out of the list; restored: back.
    as_user(alice)
    assert (await client.delete(f"{API}/wiki/pages/{page['id']}")).status_code == 204
    as_user(bob)
    assert await _mine(client) == []
    as_user(alice)
    assert (await client.post(f"{API}/wiki/pages/{page['id']}/restore")).status_code == 200
    as_user(bob)
    assert [r["id"] for r in await _mine(client)] == [row["id"]]
    # No longer shared with Bob: hidden, and cancelled when due (nothing fires).
    as_user(alice)
    await share(client, page["id"], [("user", str(alice.id), "full")], inherit=False)
    as_user(bob)
    assert await _mine(client) == []
    async with app.state.db.session_factory() as worker_db:
        assert await reminders.fire_due(worker_db, now=later + timedelta(minutes=1)) == 0
    status = await db.scalar(select(Reminder.status).where(Reminder.id == uuid.UUID(row["id"])))
    assert status == "cancelled"
    # Deleted for good: the reminders go with the page.
    as_user(alice)
    other = await create_page(client, title="X", body="<@date:2026-12-04>\n")
    gone = (await _remind(client, other["id"], "2026-12-04", later)).json()
    await db.execute(delete(WikiPage).where(WikiPage.id == uuid.UUID(other["id"])))
    await db.commit()
    assert await db.scalar(select(Reminder.id).where(Reminder.id == uuid.UUID(gone["id"]))) is None


async def test_message_reminders_are_unchanged_beside_page_ones(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    """A client that sends include=page gets both kinds; the message's keeps its event type."""
    alice = await make_user(db, "alice")
    as_user(alice)
    general = (await client.post(f"{API}/channels", json={"name": "general"})).json()
    message = (
        await client.post(
            f"{API}/channels/{general['id']}/messages",
            json={"client_msg_id": str(uuid.uuid4()), "body": "<@date:2026-12-04> は文字"},
        )
    ).json()
    later = utcnow() + timedelta(hours=1)
    by_message = await client.post(
        f"{API}/messages/{message['id']}/reminders", json={"remind_at": later.isoformat()}
    )
    assert by_message.status_code == 201
    assert by_message.json()["preview"] == "<@date:2026-12-04> は文字"
    page = await create_page(client, title="P", body="<@date:2026-12-04>\n")
    by_page = (await _remind(client, page["id"], "2026-12-04", later)).json()
    assert [r["id"] for r in await _mine(client, pages=False)] == [by_message.json()["id"]]
    assert {r["id"] for r in await _mine(client)} == {by_message.json()["id"], by_page["id"]}
    assert len(await _events(db, "reminder.updated")) == 1
    assert len(await _events(db, "wiki.reminder.updated")) == 1
