"""REVIEW-v0.1.105-main: what a person who can no longer read a Docs page gets of it, and one
reminder per date however the requests come.

- P1: a page reminder's wiki.reminder.updated (the page's title and the line of the date) never
  reaches an owner who can no longer read the page — not when the edit writes it, not when the
  relay sends it; a row without the page's text (a cancellation) still does.
- P2: a push about a page (a comment, a page's reminder) queued while the recipient could read it
  is skipped when sent, on a retry too, once they cannot (`page_unreadable`).
- P2: the same page reminder asked for twice at once is made once.
- P3: a date made bold (or struck, highlighted, a link's label…) is no chip: its reminder is
  orphaned, and the preview of a date's line shows no formatting marks.
"""

import asyncio
import secrets
import uuid
from datetime import datetime, timedelta
from typing import Any

from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.doctext import dates
from app.core.settings import Settings
from app.core.time import utcnow
from app.events.models import OutboxEvent
from app.events.outbox import OutboxRelay
from app.modules.auth.models import Device, UserSession
from app.modules.channels import service as channels
from app.modules.notifications.models import PushDelivery
from app.modules.notifications.planner import PushPlanner
from app.modules.notifications.providers import FakePushProvider, PushResult
from app.modules.notifications.sender import PushSender
from app.modules.reminders import page_anchors
from app.modules.reminders import service as reminders
from app.modules.reminders.models import Reminder
from app.modules.users.models import User
from app.modules.wiki import events as wiki_events
from tests.helpers import make_user
from tests.test_outbox import RecordingBus
from tests.wiki_helpers import API, Actor, create_page, key, save, set_access


async def _page(client: AsyncClient, page_id: str) -> dict[str, Any]:
    response = await client.get(f"{API}/wiki/pages/{page_id}")
    assert response.status_code == 200, response.text
    out: dict[str, Any] = response.json()
    return out


async def _edit(client: AsyncClient, page_id: str, body: str) -> None:
    response = await save(client, await _page(client, page_id), body)
    assert response.status_code == 200, response.text


async def _remind(client: AsyncClient, page_id: str, mention: str, at: datetime) -> Any:
    return await client.post(
        f"{API}/wiki/pages/{page_id}/reminders",
        json={"mention": mention, "remind_at": at.isoformat()},
    )


async def _events(db: AsyncSession, kind: str) -> list[OutboxEvent]:
    stmt = (
        select(OutboxEvent)
        .where(OutboxEvent.event_type == kind)
        .order_by(OutboxEvent.id)
        .execution_options(populate_existing=True)
    )
    return list((await db.execute(stmt)).scalars().all())


def _relay(app: FastAPI, bus: RecordingBus, settings: Settings | None = None) -> OutboxRelay:
    """The relay as main.py builds it (the wiki's audience), with the push planner if asked."""
    handlers = [PushPlanner(settings, is_active=lambda _uid: False)] if settings else []
    return OutboxRelay(
        app.state.db,
        bus,
        wiki_events.audience_resolver(channels.resolve_event_audience),
        handlers=handlers,
    )


async def _drain(relay: OutboxRelay) -> None:
    while await relay.process_batch():
        pass


async def _phone(db: AsyncSession, user: User, token: str) -> Device:
    """A device the sender sends to: a push token and a live session."""
    device = Device(
        user_id=user.id,
        platform="ios",
        push_provider="apns",
        push_token=token,
        push_environment="sandbox",
    )
    db.add(device)
    await db.flush()
    db.add(
        UserSession(
            user_id=user.id,
            device_id=device.id,
            refresh_token_hash=secrets.token_bytes(32),
            expires_at=utcnow() + timedelta(hours=1),
        )
    )
    await db.commit()
    return device


async def _deliveries(db: AsyncSession, user: User) -> list[PushDelivery]:
    stmt = (
        select(PushDelivery)
        .where(PushDelivery.user_id == user.id)
        .order_by(PushDelivery.id)
        .execution_options(populate_existing=True)
    )
    return list((await db.execute(stmt)).scalars().all())


async def _shared_page(client: AsyncClient, alice: User, bob: User, body: str) -> dict[str, Any]:
    page = await create_page(client, title="審査日程", body=body, access_="private")
    await set_access(
        client,
        page["id"],
        [("user", str(alice.id), "full"), ("user", str(bob.id), "view")],
        inherit=False,
    )
    return page


# --- P1: wiki.reminder.updated ------------------------------------------------------------------


async def test_an_owner_who_lost_the_page_gets_none_of_its_text(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    # Dates long past: the last check looks for the moved date in the event's text, which
    # also carries today's timestamps (with 2026-12-07 it failed on that day). Only the
    # shifts between the dates matter.
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    as_user(alice)
    body = "面接 <@date:2001-03-04>\n"
    page = await _shared_page(client, alice, bob, body)
    as_user(bob)
    later = utcnow() + timedelta(days=3)
    made = await _remind(client, page["id"], "2001-03-04", later)
    assert made.status_code == 201, made.text
    reminder_id = made.json()["id"]

    # Written while Bob reads the page (Alice moves the date), not yet sent: the relay checks
    # again when it sends, and Bob no longer reads the page by then.
    as_user(alice)
    await _edit(client, page["id"], "面接 <@date:2001-03-05>（候補者 A）\n")
    [queued] = [
        e
        for e in await _events(db, "wiki.reminder.updated")
        if e.payload["reminder"]["mention"] == "2001-03-05"
    ]
    assert queued.payload["reminder"]["preview"] == "面接 2001-03-05（候補者 A）"
    await set_access(client, page["id"], [("user", str(alice.id), "full")], inherit=False)
    resolve = wiki_events.audience_resolver(channels.resolve_event_audience)
    assert (await resolve(db, queued)).ids == ()

    # Written after Bob lost the page: Alice's next edit moves his reminder (it still follows its
    # date) but writes him nothing.
    await db.execute(delete(OutboxEvent))
    await db.commit()
    await _edit(client, page["id"], "面接 <@date:2001-03-07>（候補者 B に変更）\n")
    assert await _events(db, "wiki.reminder.updated") == []
    row = await db.scalar(
        select(Reminder)
        .where(Reminder.id == uuid.UUID(reminder_id))
        .execution_options(populate_existing=True)
    )
    assert row is not None and row.mention == "2001-03-07"

    # Nothing of the page reaches Bob's connections.
    bus = RecordingBus()
    await _drain(_relay(app, bus))
    assert not [e for e in bus.published if e.audience and bob.id in e.audience.ids]

    # When it comes due, the worker cancels it: that event goes to Bob, without the page's title,
    # its line or the date it was moved to, so his devices drop the reminder.
    async with app.state.db.session_factory() as worker_db:
        assert await reminders.fire_due(worker_db, now=later + timedelta(days=5)) == 0
    [cancelled] = await _events(db, "wiki.reminder.updated")
    sent = cancelled.payload["reminder"]
    assert sent["status"] == "cancelled" and sent["id"] == reminder_id
    assert (sent["page_title"], sent["preview"], sent["mention"]) == (None, "", None)
    bus = RecordingBus()
    await _drain(_relay(app, bus))
    [envelope] = [e for e in bus.published if e.event == "wiki.reminder.updated"]
    assert envelope.audience is not None and envelope.audience.ids == (bob.id,)
    assert "候補者" not in str(envelope.data) and "2001-03-07" not in str(envelope.data)


async def test_an_owner_who_reads_the_page_still_gets_the_moved_reminder(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    as_user(alice)
    page = await _shared_page(client, alice, bob, "締切 <@date:2026-12-04>\n")
    as_user(bob)
    made = await _remind(client, page["id"], "2026-12-04", utcnow() + timedelta(days=3))
    assert made.status_code == 201
    await db.execute(delete(OutboxEvent))
    await db.commit()
    as_user(alice)
    await _edit(client, page["id"], "締切 <@date:2026-12-06>\n")
    bus = RecordingBus()
    await _drain(_relay(app, bus))
    [envelope] = [e for e in bus.published if e.event == "wiki.reminder.updated"]
    assert envelope.audience is not None and envelope.audience.ids == (bob.id,)
    assert envelope.data["reminder"]["page_title"] == "審査日程"
    assert envelope.data["reminder"]["preview"] == "締切 2026-12-06"
    assert envelope.data["reminder"]["mention"] == "2026-12-06"


# --- P2: queued pushes about a page --------------------------------------------------------------


async def test_a_queued_page_push_is_skipped_once_the_page_is_not_readable(
    app: FastAPI,
    client: AsyncClient,
    db: AsyncSession,
    as_user: Actor,
    test_settings: Settings,
) -> None:
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    carol = await make_user(db, "carol")
    as_user(alice)
    page = await create_page(client, title="人事案", body="本文\n", access_="private")
    await set_access(
        client,
        page["id"],
        [
            ("user", str(alice.id), "full"),
            ("user", str(bob.id), "view"),
            ("user", str(carol.id), "view"),
        ],
        inherit=False,
    )
    await _phone(db, bob, "bob-tok")
    await _phone(db, carol, "carol-tok")
    await db.execute(delete(OutboxEvent))  # the shares' own notices
    await db.commit()
    # Alice mentions both in a comment: a push each, planned while both read the page.
    response = await client.post(
        f"{API}/wiki/pages/{page['id']}/comments",
        json={"body": f"<@{bob.id}> <@{carol.id}> 候補は D さん", "client_id": key()},
    )
    assert response.status_code == 201, response.text
    await _drain(_relay(app, RecordingBus(), test_settings))
    [bob_push] = await _deliveries(db, bob)
    [carol_push] = await _deliveries(db, carol)
    assert bob_push.payload["page_id"] == page["id"] and bob_push.status == "pending"

    # Carol's first try fails for the moment (a retry later); then both lose the page.
    provider = FakePushProvider()
    provider.outcomes = [PushResult("retry", "503", retry_after=30)]
    sender = PushSender(app.state.db, {"apns": provider})
    await sender.deliver(carol_push.id)
    [carol_push] = await _deliveries(db, carol)
    assert carol_push.status == "pending" and len(provider.sent) == 1
    await set_access(client, page["id"], [("user", str(alice.id), "full")], inherit=False)

    later = utcnow() + timedelta(seconds=60)
    assert await sender.process_batch(now=later) == 2
    assert len(provider.sent) == 1  # nothing more went out
    for user in (bob, carol):
        [row] = await _deliveries(db, user)
        assert (row.status, row.last_error) == ("skipped", "page_unreadable"), user.username


async def test_a_page_reminders_push_is_skipped_when_the_page_went_to_the_trash(
    app: FastAPI,
    client: AsyncClient,
    db: AsyncSession,
    as_user: Actor,
    test_settings: Settings,
) -> None:
    alice = await make_user(db, "alice")
    await _phone(db, alice, "alice-tok")
    as_user(alice)
    page = await create_page(client, title="学会", body="締切 <@date:2026-12-04>\n")
    other = await create_page(client, title="別件", body="締切 <@date:2026-12-04>\n")
    later = utcnow() + timedelta(hours=1)
    for target in (page, other):
        assert (await _remind(client, target["id"], "2026-12-04", later)).status_code == 201
    async with app.state.db.session_factory() as worker_db:
        assert await reminders.fire_due(worker_db, now=later + timedelta(minutes=1)) == 2
    await _drain(_relay(app, RecordingBus(), test_settings))
    pushes = await _deliveries(db, alice)
    assert sorted(p.payload["page_id"] for p in pushes) == sorted([page["id"], other["id"]])
    # The page goes to the trash before the sender runs: its push is skipped, the other's sent.
    assert (await client.delete(f"{API}/wiki/pages/{page['id']}")).status_code == 204
    provider = FakePushProvider()
    assert await PushSender(app.state.db, {"apns": provider}).process_batch() == 2
    assert [payload["page_id"] for _, payload in provider.sent] == [other["id"]]
    states = {p.payload["page_id"]: (p.status, p.last_error) for p in await _deliveries(db, alice)}
    assert states == {page["id"]: ("skipped", "page_unreadable"), other["id"]: ("sent", None)}


# --- P2: one reminder per date --------------------------------------------------------------------


async def test_the_same_page_reminder_asked_twice_at_once_is_made_once(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Actor, monkeypatch: Any
) -> None:
    alice = await make_user(db, "alice")
    as_user(alice)
    page = await create_page(client, title="締切", body="提出 <@date:2026-12-04>\n")
    at = utcnow() + timedelta(days=2)

    # Each request waits after its search for an open row until the other has searched too (or
    # half a second): without the lock both searched before either made its row.
    searched = 0
    both = asyncio.Event()
    found = page_anchors.open_on_page

    async def slow_search(*args: Any) -> list[Reminder]:
        nonlocal searched
        rows = await found(*args)
        searched += 1
        if searched >= 2:
            both.set()
        try:
            await asyncio.wait_for(both.wait(), 0.5)
        except TimeoutError:
            pass
        return rows

    monkeypatch.setattr(page_anchors, "open_on_page", slow_search)
    statuses = await asyncio.gather(
        *(_remind(client, page["id"], "2026-12-04", at) for _ in range(2))
    )
    assert sorted(r.status_code for r in statuses) == [200, 201]
    assert statuses[0].json()["id"] == statuses[1].json()["id"]
    rows = (await db.execute(select(Reminder).where(Reminder.user_id == alice.id))).scalars().all()
    assert len(rows) == 1


# --- P3: a date made bold is no chip ------------------------------------------------------------


def test_only_chips_are_dates_of_a_page() -> None:
    """The renderers' inline precedence (apps/shared/inline-format.json `date_mention`): a date
    inside emphasis, a highlight, code, a link or math is the text it was."""
    held = (
        "**<@date:2026-12-01>** *<@date:2026-12-02>* _<@date:2026-12-03>_ ~~<@date:2026-12-04>~~ "
        "==<@date:2026-12-05>== `<@date:2026-12-06>` [<@date:2026-12-07>](https://example.com) "
        "[x](https://example.com/<@date:2026-12-08>) $a <@date:2026-12-09>$"
    )
    assert dates.values_in(held) == []
    assert dates.line_of(held, "2026-12-01") is None
    # Beside them, and where `_` or `*` opens nothing, a date is a chip.
    shown = (
        "x_<@date:2026-12-10>_ \\*<@date:2026-12-11>\\* https://example.com/<@date:2026-12-12>\n"
        "* 項目 <@date:2026-12-13>*\n"
        "| **a | <@date:2026-12-14>** |\n"
    )
    assert dates.values_in(shown) == [
        "2026-12-10",
        "2026-12-11",
        "2026-12-12",
        "2026-12-13",
        "2026-12-14",
    ]


async def test_a_date_made_bold_orphans_its_reminder_and_the_preview_has_no_marks(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    as_user(alice)
    page = await create_page(client, title="参考文献", body="参考：<@date:2026-12-10>\n")
    made = await _remind(client, page["id"], "2026-12-10", utcnow() + timedelta(days=2))
    assert made.status_code == 201 and made.json()["preview"] == "参考：2026-12-10"

    async def mine() -> dict[str, Any]:
        listed = await client.get(f"{API}/reminders", params={"include": "page"})
        [row] = listed.json()
        return dict(row)

    await _edit(client, page["id"], "参考：**<@date:2026-12-10>**\n")
    row = await mine()
    assert (row["mention_state"], row["preview"], row["mention"]) == ("orphaned", "", "2026-12-10")
    # A chip again (the bold elsewhere on its line): ok, and the line without the marks.
    await _edit(
        client, page["id"], "**参考**：<@date:2026-12-10> `isbn` [本](https://example.com)\n"
    )
    row = await mine()
    assert (row["mention_state"], row["preview"]) == ("ok", "参考：2026-12-10 isbn 本")
    # Nor can a reminder be set on a date that is no chip.
    await _edit(client, page["id"], "参考：~~<@date:2026-12-10>~~\n")
    refused = await _remind(client, page["id"], "2026-12-10", utcnow() + timedelta(days=3))
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "date_mention_not_found"
