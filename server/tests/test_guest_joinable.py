"""M244 (docs/SECURITY.md §3.1): channels open to guests, who find them and join themselves."""

import uuid
from collections.abc import Callable

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.events.models import OutboxEvent
from app.modules.audit.models import AuditLog
from app.modules.users.models import User
from tests.helpers import make_user


@pytest.fixture
def reconnected(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> list[uuid.UUID]:
    """Whose devices the hub was asked to connect again."""
    calls: list[uuid.UUID] = []
    monkeypatch.setattr(app.state.hub, "reconnect", calls.append)
    return calls


async def _channel(client: AsyncClient, name: str, **extra: object) -> dict[str, object]:
    made = await client.post("/api/v1/channels", json={"name": name, **extra})
    assert made.status_code == 201, made.text
    body: dict[str, object] = made.json()
    return body


async def test_a_guest_finds_and_joins_only_channels_open_to_guests(
    client: AsyncClient,
    db: AsyncSession,
    as_user: Callable[[User], None],
    reconnected: list[uuid.UUID],
) -> None:
    root = await make_user(db, "root", role="admin")
    alice = await make_user(db, "alice")
    guest = await make_user(db, "guest", role="guest")
    other_guest = await make_user(db, "other", role="guest")

    as_user(root)
    lobby = await _channel(client, "lobby", topic="ゲストも歓迎")
    closed = await _channel(client, "closed")
    as_user(alice)
    await client.post(f"/api/v1/channels/{lobby['id']}/join")
    await client.post(
        f"/api/v1/channels/{lobby['id']}/messages",
        json={"client_msg_id": str(uuid.uuid4()), "body": "こんにちは"},
    )

    as_user(root)
    opened = await client.patch(f"/api/v1/channels/{lobby['id']}", json={"guest_joinable": True})
    assert opened.status_code == 200 and opened.json()["guest_joinable"] is True
    # Every guest's devices connect again: their browsers load the channel.
    assert set(reconnected) == {guest.id, other_guest.id}
    audit = (
        await db.execute(select(AuditLog).where(AuditLog.action == "channel.guest_joinable"))
    ).scalar_one()
    assert audit.details == {"guest_joinable": True}

    as_user(guest)
    listed = await client.get("/api/v1/channels", params={"include": "public"})
    browsable = [c for c in listed.json() if c["membership"] is None]
    assert [c["name"] for c in browsable] == ["lobby"]
    assert browsable[0]["guest_joinable"] is True and browsable[0]["member_count"] == 2
    # Its name, topic and size before joining, but not its messages or members.
    info = await client.get(f"/api/v1/channels/{lobby['id']}")
    assert info.status_code == 200 and info.json()["topic"] == "ゲストも歓迎"
    assert info.json()["last_message"] is None
    messages = await client.get(f"/api/v1/channels/{lobby['id']}/messages")
    assert messages.status_code == 403
    members = await client.get(f"/api/v1/channels/{lobby['id']}/members")
    assert members.status_code == 403
    # Not the closed one.
    assert (await client.get(f"/api/v1/channels/{closed['id']}")).status_code == 403
    refused = await client.post(f"/api/v1/channels/{closed['id']}/join")
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "guest_restricted"

    reconnected.clear()
    joined = await client.post(f"/api/v1/channels/{lobby['id']}/join")
    assert joined.status_code == 200 and joined.json()["membership"]["role"] == "member"
    assert reconnected == [guest.id]
    # The channel's people are theirs to see now, and its messages to read.
    people = await client.get("/api/v1/users")
    assert {u["username"] for u in people.json()} == {"root", "alice", "guest"}
    read = await client.get(f"/api/v1/channels/{lobby['id']}/messages")
    assert read.status_code == 200
    assert "こんにちは" in [m["body"] for m in read.json()["messages"]]
    # Still nothing more: no creating, no adding people.
    added = await client.post(
        f"/api/v1/channels/{lobby['id']}/members", json={"user_id": str(other_guest.id)}
    )
    assert added.status_code == 403

    reconnected.clear()
    left = await client.post(f"/api/v1/channels/{lobby['id']}/leave")
    assert left.status_code == 204 and reconnected == [guest.id]


async def test_a_guest_finds_and_joins_a_times_opened_to_guests(
    client: AsyncClient,
    db: AsyncSession,
    as_user: Callable[[User], None],
    reconnected: list[uuid.UUID],
) -> None:
    """M249: a times opened by an administrator is in the guests' browser like any other, and
    once in, in their times feed."""
    root = await make_user(db, "root", role="admin")
    alice = await make_user(db, "alice")
    guest = await make_user(db, "guest", role="guest")

    as_user(alice)
    times = await _channel(client, "times-alice")
    await client.post(
        f"/api/v1/channels/{times['id']}/messages",
        json={"client_msg_id": str(uuid.uuid4()), "body": "今日の進み"},
    )
    as_user(root)
    marked = await client.patch(
        f"/api/v1/channels/{times['id']}", json={"times_owner_id": str(alice.id)}
    )
    assert marked.status_code == 200 and marked.json()["times_owner_id"] == str(alice.id)
    as_user(guest)
    listed = await client.get("/api/v1/channels", params={"include": "public"})
    assert [c["name"] for c in listed.json() if c["membership"] is None] == []

    as_user(root)
    reconnected.clear()
    opened = await client.patch(f"/api/v1/channels/{times['id']}", json={"guest_joinable": True})
    assert opened.status_code == 200 and opened.json()["guest_joinable"] is True
    assert reconnected == [guest.id]

    as_user(guest)
    listed = await client.get("/api/v1/channels", params={"include": "public"})
    browsable = [c for c in listed.json() if c["membership"] is None]
    assert [c["name"] for c in browsable] == ["times-alice"]
    assert browsable[0]["times_owner_id"] == str(alice.id)
    joined = await client.post(f"/api/v1/channels/{times['id']}/join")
    assert joined.status_code == 200
    feed = await client.get("/api/v1/times/feed")
    assert feed.status_code == 200
    assert [m["body"] for m in feed.json()["items"]] == ["今日の進み"]


async def test_only_administrators_and_managers_open_a_channel_and_only_a_public_one(
    client: AsyncClient,
    db: AsyncSession,
    as_user: Callable[[User], None],
    reconnected: list[uuid.UUID],
) -> None:
    root = await make_user(db, "root", role="admin")
    manager = await make_user(db, "manager", role="manager")
    owner = await make_user(db, "owner")
    await make_user(db, "guest", role="guest")

    as_user(owner)
    mine = await _channel(client, "mine")
    refused = await client.patch(f"/api/v1/channels/{mine['id']}", json={"guest_joinable": True})
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "manager_required"
    # An owner's other changes go through as before, and false is no change.
    renamed = await client.patch(
        f"/api/v1/channels/{mine['id']}", json={"topic": "x", "guest_joinable": False}
    )
    assert renamed.status_code == 200 and renamed.json()["guest_joinable"] is False
    assert reconnected == []

    as_user(manager)
    opened = await client.patch(f"/api/v1/channels/{mine['id']}", json={"guest_joinable": True})
    assert opened.status_code == 200 and opened.json()["guest_joinable"] is True

    # Made private: closed again (and stays closed when made public again).
    reconnected.clear()
    as_user(owner)
    private = await client.patch(f"/api/v1/channels/{mine['id']}", json={"type": "private"})
    assert private.status_code == 200 and private.json()["guest_joinable"] is False
    assert len(reconnected) == 1
    await client.post(f"/api/v1/channels/{mine['id']}/members", json={"user_id": str(root.id)})
    as_user(root)
    both = await client.patch(
        f"/api/v1/channels/{mine['id']}", json={"type": "private", "guest_joinable": True}
    )
    assert both.status_code == 409 and both.json()["error"]["code"] == "guest_joinable_invalid"
    public = await client.patch(f"/api/v1/channels/{mine['id']}", json={"type": "public"})
    assert public.json()["guest_joinable"] is False

    # M249: a times too. Marking an open channel as a times keeps it open, and a times can be
    # closed and opened again (by administrators and managers, not by its owner alone).
    opened = await client.patch(f"/api/v1/channels/{mine['id']}", json={"guest_joinable": True})
    assert opened.json()["guest_joinable"] is True
    reconnected.clear()
    times = await client.patch(
        f"/api/v1/channels/{mine['id']}", json={"times_owner_id": str(owner.id)}
    )
    assert times.status_code == 200 and times.json()["guest_joinable"] is True
    assert reconnected == []
    closed = await client.patch(f"/api/v1/channels/{mine['id']}", json={"guest_joinable": False})
    assert closed.status_code == 200 and closed.json()["guest_joinable"] is False
    as_user(owner)
    by_owner = await client.patch(f"/api/v1/channels/{mine['id']}", json={"guest_joinable": True})
    assert by_owner.status_code == 403
    as_user(root)
    again = await client.patch(f"/api/v1/channels/{mine['id']}", json={"guest_joinable": True})
    assert again.status_code == 200 and again.json()["guest_joinable"] is True

    # A DM: as for every other channel setting.
    as_user(owner)
    dm = (await client.post("/api/v1/dms", json={"user_ids": [str(root.id)]})).json()
    as_user(root)
    on_dm = await client.patch(f"/api/v1/channels/{dm['id']}", json={"guest_joinable": True})
    assert on_dm.status_code in (400, 403, 409)


async def test_archiving_an_open_channel_takes_it_out_of_the_guests_browser(
    client: AsyncClient,
    db: AsyncSession,
    as_user: Callable[[User], None],
    reconnected: list[uuid.UUID],
) -> None:
    root = await make_user(db, "root", role="admin")
    guest = await make_user(db, "guest", role="guest")
    as_user(root)
    lobby = await _channel(client, "lobby")
    await client.patch(f"/api/v1/channels/{lobby['id']}", json={"guest_joinable": True})
    reconnected.clear()
    await client.post(f"/api/v1/channels/{lobby['id']}/archive")
    assert reconnected == [guest.id]
    as_user(guest)
    listed = await client.get("/api/v1/channels", params={"include": "public"})
    assert listed.json() == []
    joined = await client.post(f"/api/v1/channels/{lobby['id']}/join")
    assert joined.status_code == 409


async def test_the_guests_in_a_channel_learn_a_newcomers_profile(
    client: AsyncClient,
    db: AsyncSession,
    as_user: Callable[[User], None],
    reconnected: list[uuid.UUID],
) -> None:
    root = await make_user(db, "root", role="admin")
    newcomer = await make_user(db, "newcomer")
    guest = await make_user(db, "guest", role="guest")
    as_user(root)
    lobby = await _channel(client, "lobby")
    await client.post(f"/api/v1/channels/{lobby['id']}/members", json={"user_id": str(guest.id)})
    assert reconnected == [guest.id]  # added by a member: connects again as well

    as_user(newcomer)
    await client.post(f"/api/v1/channels/{lobby['id']}/join")
    rows = (
        (
            await db.execute(
                select(OutboxEvent).where(
                    OutboxEvent.event_type == "user.updated", OutboxEvent.audience_type == "user"
                )
            )
        )
        .scalars()
        .all()
    )
    assert [(r.audience_id, r.payload["user"]["username"]) for r in rows] == [
        (guest.id, "newcomer")
    ]
