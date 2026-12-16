"""M245 (docs/MEMBERSHIP.md §7): merging channels — the merged ones' members (guests too) join the
channel merged into; each merged one is archived with its history, saying where it went."""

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

API = "/api/v1"


@pytest.fixture
def reconnected(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> list[uuid.UUID]:
    calls: list[uuid.UUID] = []
    monkeypatch.setattr(app.state.hub, "reconnect", calls.append)
    return calls


async def _channel(client: AsyncClient, name: str, **extra: object) -> str:
    made = await client.post(f"{API}/channels", json={"name": name, **extra})
    assert made.status_code == 201, made.text
    return str(made.json()["id"])


async def _add(client: AsyncClient, channel_id: str, *people: User) -> None:
    for person in people:
        added = await client.post(
            f"{API}/channels/{channel_id}/members", json={"user_id": str(person.id)}
        )
        assert added.status_code == 200, added.text


async def _post(client: AsyncClient, channel_id: str, body: str) -> None:
    sent = await client.post(
        f"{API}/channels/{channel_id}/messages",
        json={"client_msg_id": str(uuid.uuid4()), "body": body},
    )
    assert sent.status_code == 201, sent.text


async def test_the_merged_channels_people_guests_too_join_and_each_is_archived_saying_where(
    client: AsyncClient,
    db: AsyncSession,
    as_user: Callable[[User], None],
    reconnected: list[uuid.UUID],
) -> None:
    root = await make_user(db, "root", role="admin")
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    carol = await make_user(db, "carol")
    guest = await make_user(db, "guest", role="guest")
    gone = await make_user(db, "gone")
    as_user(root)
    target = await _channel(client, "seminar")
    beta = await _channel(client, "seminar-2025", type="private")
    gamma = await _channel(client, "reading")
    await _add(client, target, alice)
    await _add(client, beta, alice, bob, guest, gone)
    await _add(client, gamma, carol)
    await _post(client, target, "ゼミの連絡")
    await _post(client, beta, "去年の資料")
    as_user(root)
    deactivated = await client.patch(f"{API}/admin/users/{gone.id}", json={"deactivated": True})
    assert deactivated.status_code == 200
    reconnected.clear()

    url = f"{API}/channels/{target}/merge"
    preview = await client.post(url, json={"source_ids": [beta, gamma], "dry_run": True})
    assert preview.status_code == 200, preview.text
    assert preview.json()["dry_run"] is True
    # bob, guest and carol (alice is in already, gone is deactivated, root is in already).
    assert preview.json()["added_count"] == 3 and preview.json()["guest_count"] == 1
    listed = (await client.get(f"{API}/channels/{target}/members")).json()
    assert len(listed) == 2  # nothing changed yet
    assert reconnected == []

    merged = await client.post(url, json={"source_ids": [beta, gamma]})
    assert merged.status_code == 200, merged.text
    body = merged.json()
    assert body["added_count"] == 3 and body["guest_count"] == 1 and body["dry_run"] is False
    assert body["channel"]["member_count"] == 5
    assert all(s["archived"] and s["merged_into_id"] == target for s in body["sources"])
    assert reconnected == [guest.id]  # the guest's devices connect again
    members = {m["user_id"] for m in (await client.get(f"{API}/channels/{target}/members")).json()}
    assert members == {str(u.id) for u in (root, alice, bob, carol, guest)}

    # The lines: in the channel merged into, naming the merged ones and the people who came; in
    # each merged one, where it went.
    page = (await client.get(f"{API}/channels/{target}/messages")).json()["messages"]
    line = next(
        m for m in page if m["type"] == "system" and m["system_event"]["kind"] == "channels_merged"
    )
    assert line["system_event"]["channel_ids"] == [beta, gamma]
    assert set(line["system_event"]["user_ids"]) == {str(bob.id), str(guest.id), str(carol.id)}
    assert line["body"].startswith("Root が #seminar-2025、#reading を統合しました（")
    old = (await client.get(f"{API}/channels/{beta}/messages")).json()["messages"]
    away = next(m for m in old if (m["system_event"] or {}).get("kind") == "channel_merged_into")
    assert away["system_event"] == {
        "kind": "channel_merged_into",
        "actor_id": str(root.id),
        "user_ids": [],
        "channel_ids": [target],
    }
    assert away["body"] == "Root がこのチャンネルを #seminar に統合しました"
    assert "去年の資料" in [m["body"] for m in old]  # the history stays where it was

    # The guest reads the channel merged into, its past included; the merge's line is their one
    # unread row (M246: the channel shows up bold, no badge number), the past is not.
    as_user(guest)
    history = await client.get(f"{API}/channels/{target}/messages")
    assert history.status_code == 200
    assert "ゼミの連絡" in [m["body"] for m in history.json()["messages"]]
    boot = (await client.get(f"{API}/sync/bootstrap")).json()
    joined = next(c for c in boot["channels"] if c["id"] == target)
    assert joined["read_state"]["unread_count"] == 1
    assert joined["read_state"]["mention_count"] == 0
    assert joined["read_state"]["last_read_seq"] == joined["last_seq"] - 1
    told = (
        (
            await db.execute(
                select(OutboxEvent)
                .where(
                    OutboxEvent.event_type == "channel.created",
                    OutboxEvent.audience_id == guest.id,
                    OutboxEvent.channel_id == uuid.UUID(target),
                )
                .order_by(OutboxEvent.id)
            )
        )
        .scalars()
        .all()
    )
    assert told[-1].payload["channel"]["read_state"]["last_read_seq"] == joined["last_seq"] - 1
    # Alice was in already: the line names only the newcomers, so her one unread row is still
    # 「ゼミの連絡」.
    as_user(alice)
    boot = (await client.get(f"{API}/sync/bootstrap")).json()
    hers = next(c for c in boot["channels"] if c["id"] == target)
    assert hers["read_state"]["unread_count"] == 1
    as_user(guest)
    archived = next(c for c in boot["channels"] if c["id"] == beta)
    assert archived["archived"] and archived["merged_into_id"] == target
    blocked = await client.post(
        f"{API}/channels/{beta}/messages", json={"client_msg_id": str(uuid.uuid4()), "body": "x"}
    )
    assert blocked.status_code == 409

    as_user(root)
    audit = (
        await db.execute(select(AuditLog).where(AuditLog.action == "channel.merged"))
    ).scalar_one()
    assert audit.details == {"source_ids": [beta, gamma], "added": 3}
    # Unarchived: back in use, no longer merged.
    back = await client.post(f"{API}/channels/{gamma}/unarchive")
    assert back.status_code == 200 and back.json()["merged_into_id"] is None


async def test_who_may_merge_and_what(
    client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    root = await make_user(db, "root", role="admin")
    manager = await make_user(db, "manager", role="manager")
    member = await make_user(db, "member")
    as_user(member)
    theirs = await _channel(client, "theirs", type="private")
    as_user(root)
    target = await _channel(client, "target")
    other = await _channel(client, "other")
    url = f"{API}/channels/{target}/merge"

    for person in (member, manager):
        as_user(person)
        refused = await client.post(url, json={"source_ids": [other]})
        assert refused.status_code == 403 and refused.json()["error"]["code"] == "admin_required"
    as_user(root)
    # A private channel only for an administrator who is in it.
    private = await client.post(url, json={"source_ids": [theirs]})
    assert private.status_code == 403 and private.json()["error"]["code"] == "admin_not_member"
    itself = await client.post(url, json={"source_ids": [target]})
    assert itself.status_code == 400 and itself.json()["error"]["code"] == "merge_into_itself"
    times = (await client.post(f"{API}/times")).json()["id"]
    refused = await client.post(url, json={"source_ids": [times]})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "merge_not_allowed"
    dm = (await client.post(f"{API}/dms", json={"user_ids": [str(member.id)]})).json()["id"]
    refused = await client.post(url, json={"source_ids": [dm]})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "merge_not_allowed"
    await client.post(f"{API}/channels/{other}/archive")
    refused = await client.post(url, json={"source_ids": [other]})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "channel_archived"
    empty = await client.post(url, json={"source_ids": []})
    assert empty.status_code == 422
