"""M228 (docs/WIKI.md §34.3-9, §34.19): following pages (U8: made or commented on, never an edit
alone), the activity item page_update (one per page while unread and on the same day, never a
push), access at delivery and listing, and the editors' carets over `wiki_presence`."""

import asyncio
import json
import uuid
from datetime import timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.settings import Settings
from app.core.time import utcnow
from app.events.models import OutboxEvent
from app.events.outbox import OutboxRelay
from app.modules.channels import service as channels
from app.modules.notifications.planner import PushPlanner
from app.modules.users.models import User
from app.modules.wiki import events, follows
from app.modules.wiki import service as wiki
from app.modules.wiki.models import WikiFollow, WikiNotice
from tests.conftest import LiveServer
from tests.helpers import http_login, make_user
from tests.test_outbox import RecordingBus
from tests.test_push_planner import add_device, deliveries
from tests.test_realtime import PASSWORD, _connect, _recv_type, _wait_outbox_drained
from tests.wiki_helpers import API, Actor, add_row, create_database, create_page, key, save
from tests.wiki_helpers import set_access as share

UPDATES = {"include": ["page_update"]}


async def _page(client: AsyncClient, page_id: str) -> dict[str, Any]:
    response = await client.get(f"{API}/wiki/pages/{page_id}")
    assert response.status_code == 200, response.text
    out: dict[str, Any] = response.json()
    return out


async def _edit(client: AsyncClient, page_id: str, body: str) -> dict[str, Any]:
    """Save `body` on the page's head (as the acting user)."""
    page = await _page(client, page_id)
    response = await save(client, page, body)
    assert response.status_code == 200, response.text
    out: dict[str, Any] = response.json()["page"]
    return out


async def _updates(client: AsyncClient, **params: Any) -> list[dict[str, Any]]:
    response = await client.get(f"{API}/activity", params={**UPDATES, **params})
    assert response.status_code == 200, response.text
    return [i for i in response.json()["items"] if i["kind"] == "page_update"]


async def _events(db: AsyncSession, event_type: str) -> list[OutboxEvent]:
    rows = await db.execute(
        select(OutboxEvent).where(OutboxEvent.event_type == event_type).order_by(OutboxEvent.id)
    )
    return list(rows.scalars().all())


async def _clear_outbox(db: AsyncSession) -> None:
    await db.execute(delete(OutboxEvent))
    await db.commit()


async def _follows(db: AsyncSession, page_id: str) -> dict[uuid.UUID, str]:
    rows = await db.execute(
        select(WikiFollow.user_id, WikiFollow.reason).where(
            WikiFollow.page_id == uuid.UUID(page_id)
        )
    )
    return {r[0]: r[1] for r in rows.all()}


# --- who follows (U8) ----------------------------------------------------------------------------


async def test_making_and_commenting_follow_editing_does_not(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    carol = await make_user(db, "carol")
    bot = await make_user(db, "helper", role="bot")
    as_user(alice)
    page = await create_page(client, title="計画", body="a\n")
    assert page["following"] is True
    assert await _follows(db, page["id"]) == {alice.id: "auto"}
    # bob edits: no follow; carol comments: follows.
    as_user(bob)
    await _edit(client, page["id"], "a\nb\n")
    assert (await _page(client, page["id"]))["following"] is False
    as_user(carol)
    made = await client.post(
        f"{API}/wiki/pages/{page['id']}/comments", json={"body": "いいね", "client_id": key()}
    )
    assert made.status_code == 201, made.text
    assert (await _page(client, page["id"]))["following"] is True
    assert await _follows(db, page["id"]) == {alice.id: "auto", carol.id: "auto"}
    # A row, a copy and a template made: followed by who made them. A bot follows nothing.
    as_user(bob)
    database = await create_database(client, title="Tasks")
    row = await add_row(client, database, "Row")
    assert bob.id in await _follows(db, row["id"])
    assert bob.id in await _follows(db, database["page_id"])
    copy = await client.post(
        f"{API}/wiki/pages/{page['id']}/duplicate", json={"client_save_id": key()}
    )
    assert copy.status_code == 201, copy.text
    assert await _follows(db, copy.json()["page"]["id"]) == {bob.id: "auto"}
    await follows.auto_follow(db, bot, uuid.UUID(page["id"]))
    await db.commit()
    assert bot.id not in await _follows(db, page["id"])


async def test_follow_and_unfollow(client: AsyncClient, db: AsyncSession, as_user: Actor) -> None:
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    carol = await make_user(db, "carol")
    as_user(alice)
    page = await create_page(client, title="P", body="x\n")
    private = await create_page(client, title="Mine", access_="private")
    as_user(bob)
    await _clear_outbox(db)
    first = await client.put(f"{API}/wiki/pages/{page['id']}/follow")
    assert first.status_code == 201, first.text
    assert first.json() == {"page_id": page["id"], "following": True, "reason": "manual"}
    again = await client.put(f"{API}/wiki/pages/{page['id']}/follow")
    assert again.status_code == 200 and again.json()["reason"] == "manual"
    told = await _events(db, events.WIKI_FOLLOW_UPDATED)
    assert [(e.audience_id, e.payload) for e in told] == [
        (bob.id, {"page_id": page["id"], "following": True})
    ]
    # The ETag of the page tells following from not (a 304 would keep the old toggle).
    got = await client.get(f"{API}/wiki/pages/{page['id']}")
    assert got.json()["following"] is True and got.headers["etag"].endswith('-f"')
    etag = got.headers["etag"]
    gone = await client.delete(f"{API}/wiki/pages/{page['id']}/follow")
    assert gone.status_code == 200
    assert gone.json() == {"page_id": page["id"], "following": False, "reason": None}
    assert (await client.delete(f"{API}/wiki/pages/{page['id']}/follow")).status_code == 200
    assert len(await _events(db, events.WIKI_FOLLOW_UPDATED)) == 2
    fresh = await client.get(f"{API}/wiki/pages/{page['id']}", headers={"If-None-Match": etag})
    assert fresh.status_code == 200 and fresh.json()["following"] is False
    # A page I cannot read: 404 either way, as everywhere.
    for method in ("PUT", "DELETE"):
        refused = await client.request(method, f"{API}/wiki/pages/{private['id']}/follow")
        assert refused.status_code == 404
        assert refused.json()["error"]["code"] == "page_not_found"
    # An unfollowed page is followed again by a later comment (as Notion).
    as_user(carol)
    await client.put(f"{API}/wiki/pages/{page['id']}/follow")
    await client.delete(f"{API}/wiki/pages/{page['id']}/follow")
    await client.post(
        f"{API}/wiki/pages/{page['id']}/comments", json={"body": "x", "client_id": key()}
    )
    assert (await _follows(db, page["id"]))[carol.id] == "auto"


# --- the updates ---------------------------------------------------------------------------------


async def test_updates_gather_per_page_while_unread_and_that_day(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    carol = await make_user(db, "carol")
    as_user(alice)
    page = await create_page(client, title="議事録", body="one\n")
    head0 = page["head_rev_id"]
    # My own saves tell me nothing.
    await _edit(client, page["id"], "one\nmine\n")
    assert await _updates(client) == []
    head1 = (await _page(client, page["id"]))["head_rev_id"]
    await _clear_outbox(db)
    as_user(bob)
    await _edit(client, page["id"], "one\nmine\nb1\nb2\n")
    await _edit(client, page["id"], "one\nb1\nb2\nb3\n")
    as_user(carol)
    last = await _edit(client, page["id"], "one\nb1\nb2\nb3\nc1\n")
    as_user(alice)
    items = await _updates(client)
    assert len(items) == 1
    item = items[0]
    assert item["actor_ids"] == [str(carol.id), str(bob.id)]
    assert item["read"] is False
    assert item["page"]["page_id"] == page["id"] and item["page"]["title"] == "議事録"
    assert item["page"]["rev_id"] == last["head_rev_id"]
    assert item["page"]["from_rev_id"] == head1 != head0
    assert (item["page"]["lines_added"], item["page"]["lines_removed"]) == (4, 1)
    # wiki.edited when the item is new and when it gains a person, not on every save.
    told = await _events(db, events.WIKI_EDITED)
    assert [(e.audience_id, e.payload["by_user_id"]) for e in told] == [
        (alice.id, str(bob.id)),
        (alice.id, str(carol.id)),
    ]
    assert told[0].payload == {
        "page_id": page["id"],
        "item_id": item["id"],
        "title": "議事録",
        "by_user_id": str(bob.id),
    }
    # Not a mention: in the badge, not red; under 「すべて」 only; only for clients that ask.
    summary = (await client.get(f"{API}/activity/summary", params=UPDATES)).json()
    assert summary["unread_count"] == 1 and summary["mention_unread"] is False
    assert (await client.get(f"{API}/activity/summary")).json()["unread_count"] == 0
    assert await _updates(client, filter="mentions") == []
    assert (await client.get(f"{API}/activity")).json()["items"] == []
    # Read: the next save starts another item.
    read = await client.put(
        f"{API}/activity/read", json={"read_at": utcnow().isoformat()}, params=UPDATES
    )
    assert read.json()["unread_count"] == 0
    as_user(bob)
    await _edit(client, page["id"], "one\nb1\n")
    as_user(alice)
    items = await _updates(client)
    assert [i["actor_ids"] for i in items] == [[str(bob.id)], [str(carol.id), str(bob.id)]]
    assert items[0]["read"] is False and items[1]["read"] is True
    assert (items[0]["page"]["lines_added"], items[0]["page"]["lines_removed"]) == (0, 3)
    # Opened from the list: read too; the next save starts another.
    opened = await client.put(
        f"{API}/activity/items/read", json={"item_ids": [items[0]["id"]]}, params=UPDATES
    )
    assert opened.json()["unread_count"] == 0
    as_user(carol)
    await _edit(client, page["id"], "one\n")
    as_user(alice)
    assert len(await _updates(client)) == 3
    # Another day (in my zone): another item, even unread.
    await db.execute(
        update(WikiNotice)
        .where(WikiNotice.user_id == alice.id, WikiNotice.kind == "update")
        .values(created_at=WikiNotice.created_at - timedelta(days=2))
    )
    await db.commit()
    as_user(bob)
    await _edit(client, page["id"], "one\ntwo\n")
    as_user(alice)
    assert len(await _updates(client)) == 4


async def test_updates_follow_access_and_never_push(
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
    page = await create_page(client, title="共有", body="x\n", access_="private")
    await share(
        client,
        page["id"],
        [
            ("user", str(alice.id), "full"),
            ("user", str(bob.id), "edit"),
            ("user", str(carol.id), "view"),
        ],
    )
    as_user(carol)
    assert (await client.put(f"{API}/wiki/pages/{page['id']}/follow")).status_code == 201
    await add_device(db, alice, "alice-tok")
    await add_device(db, carol, "carol-tok")
    await _clear_outbox(db)
    as_user(bob)
    await _edit(client, page["id"], "x\ny\n")
    for person in (alice, carol):
        as_user(person)
        assert len(await _updates(client)) == 1
    # No push for an update (the outbox relay with the push planner, as main.py builds it).
    relay = OutboxRelay(
        app.state.db,
        RecordingBus(),
        events.audience_resolver(channels.resolve_event_audience),
        handlers=[PushPlanner(test_settings, is_active=lambda _uid: False)],
    )
    while await relay.process_batch():
        pass
    assert await deliveries(db) == []
    # carol unshared: her item is not listed, a save gives her nothing, the event is not sent.
    as_user(alice)
    await share(
        client, page["id"], [("user", str(alice.id), "full"), ("user", str(bob.id), "edit")]
    )
    await _clear_outbox(db)
    as_user(bob)
    await _edit(client, page["id"], "x\ny\nz\n")
    edited = await _events(db, events.WIKI_EDITED)
    assert [e.audience_id for e in edited] == []  # alice's item only moved
    as_user(carol)
    assert await _updates(client) == []
    count = await db.scalar(
        select(func.count())
        .select_from(WikiNotice)
        .where(WikiNotice.user_id == carol.id, WikiNotice.kind == "update")
    )
    assert count == 1  # the one from before, kept but hidden
    # Shared again: the old item shows again; carol still follows (her row stayed).
    as_user(alice)
    await share(
        client,
        page["id"],
        [
            ("user", str(alice.id), "full"),
            ("user", str(bob.id), "edit"),
            ("user", str(carol.id), "view"),
        ],
    )
    as_user(carol)
    assert len(await _updates(client)) == 1
    assert (await _page(client, page["id"]))["following"] is True
    read = await client.put(
        f"{API}/activity/read", json={"read_at": utcnow().isoformat()}, params=UPDATES
    )
    assert read.status_code == 200
    # An event already in the outbox is checked when sent: unshared meanwhile, it goes nowhere.
    await _clear_outbox(db)
    as_user(bob)
    await _edit(client, page["id"], "x\n")
    as_user(alice)
    await share(
        client, page["id"], [("user", str(alice.id), "full"), ("user", str(bob.id), "edit")]
    )
    edited_row = next(e for e in await _events(db, events.WIKI_EDITED) if e.audience_id == carol.id)
    resolve = events.audience_resolver(app.state.relay.resolve_audience)
    assert (await resolve(db, edited_row)).ids == ()
    # The trash hides the items too.
    as_user(alice)
    assert len(await _updates(client)) >= 1
    assert (await client.delete(f"{API}/wiki/pages/{page['id']}")).status_code == 204
    assert await _updates(client) == []


async def test_followers_hear_of_new_comments(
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
    page = await create_page(client, title="レビュー", body="text\n")
    as_user(carol)
    await client.put(f"{API}/wiki/pages/{page['id']}/follow")
    await add_device(db, alice, "alice-tok")
    await _clear_outbox(db)
    as_user(bob)
    made = await client.post(
        f"{API}/wiki/pages/{page['id']}/comments",
        json={"body": f"<@{carol.id}> 見てください", "client_id": key()},
    )
    assert made.status_code == 201, made.text
    told = {e.audience_id: e.payload["reason"] for e in await _events(db, events.WIKI_COMMENTED)}
    assert told == {alice.id: "follow", carol.id: "mention"}
    as_user(alice)
    items = (await client.get(f"{API}/activity", params={"include": ["page_comment"]})).json()
    assert [i["kind"] for i in items["items"]] == ["page_comment"]
    relay = OutboxRelay(
        app.state.db,
        RecordingBus(),
        events.audience_resolver(channels.resolve_event_audience),
        handlers=[PushPlanner(test_settings, is_active=lambda _uid: False)],
    )
    while await relay.process_batch():
        pass
    pushes = [d for d in await deliveries(db) if d.payload.get("kind") == "page"]
    assert [d.user_id for d in pushes] == [alice.id]
    # An edit of the comment tells no follower again.
    await _clear_outbox(db)
    as_user(bob)
    comment_id = made.json()["comments"][0]["id"]
    await client.patch(f"{API}/wiki/comments/{comment_id}", json={"body": "見てください。"})
    assert await _events(db, events.WIKI_COMMENTED) == []


async def test_cleanup_and_people_who_go(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    as_user(alice)
    page = await create_page(client, title="P", body="a\n")
    as_user(bob)
    await _edit(client, page["id"], "a\nb\n")
    # Items past 90 days go with the hourly housekeeping.
    await db.execute(
        update(WikiNotice)
        .where(WikiNotice.kind == "update")
        .values(at=WikiNotice.at - timedelta(days=follows.KEEP_DAYS + 1))
    )
    await db.commit()
    assert await follows.prune(db, now=utcnow()) == 1
    await db.commit()
    # An anonymised person follows nothing.
    await wiki.remove_user_grants_in_tx(db, alice.id)
    await db.commit()
    assert await _follows(db, page["id"]) == {}


async def test_saves_with_many_followers_stay_quick(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    """40 followers: a save writes their items in one pass (no query per follower to find
    theirs). The time is checked with a wide margin (the full suite runs in parallel)."""
    alice = await make_user(db, "alice")
    people = [await make_user(db, f"user{n:02d}") for n in range(40)]
    as_user(alice)
    page = await create_page(client, title="P", body="a\n")
    db.add_all(
        WikiFollow(user_id=p.id, page_id=uuid.UUID(page["id"]), reason="manual") for p in people
    )
    await db.commit()
    loop = asyncio.get_running_loop()
    started = loop.time()
    for n in range(5):
        await _edit(client, page["id"], f"a\n{n}\n")
    elapsed = (loop.time() - started) / 5
    total = await db.scalar(
        select(func.count()).select_from(WikiNotice).where(WikiNotice.kind == "update")
    )
    assert total == 40
    assert elapsed < 1.5, elapsed


# --- the editors' carets (`wiki_presence` caret) -------------------------------------------------


async def test_carets_go_to_the_page_only_and_are_throttled(live: LiveServer) -> None:
    async with live.app.state.db.session_factory() as db:
        for name in ("alice", "bob", "carol", "dave"):
            await make_user(db, name, password=PASSWORD)
    alice = await http_login(live.base_url, "alice", PASSWORD)
    bob = await http_login(live.base_url, "bob", PASSWORD)
    carol = await http_login(live.base_url, "carol", PASSWORD)
    dave = await http_login(live.base_url, "dave", PASSWORD)
    async with httpx.AsyncClient(base_url=live.base_url) as http:
        auth = {"Authorization": f"Bearer {alice['access_token']}"}
        made = await http.post(
            f"{API}/wiki/pages",
            json={"client_save_id": key(), "title": "Plan", "access": "private"},
            headers=auth,
        )
        page_id = made.json()["id"]
        grants = [
            {"principal_type": "user", "principal_id": alice["user"]["id"], "level": "full"},
            {"principal_type": "user", "principal_id": bob["user"]["id"], "level": "edit"},
            {"principal_type": "user", "principal_id": carol["user"]["id"], "level": "view"},
        ]
        shared = await http.put(
            f"{API}/wiki/pages/{page_id}/access",
            json={"inherit_access": True, "grants": grants},
            headers=auth,
        )
        assert shared.status_code == 200, shared.text
    await _wait_outbox_drained(live)
    alice_ws = await _connect(live, alice["access_token"])
    bob_ws = await _connect(live, bob["access_token"])
    carol_ws = await _connect(live, carol["access_token"])
    dave_ws = await _connect(live, dave["access_token"])

    def frame(state: str, caret: dict[str, int] | None = None) -> str:
        out: dict[str, Any] = {"type": "wiki_presence", "page_id": page_id, "state": state}
        if caret is not None:
            out["caret"] = caret
        return json.dumps(out)

    # bob is on the page; carol can read it but is elsewhere; dave cannot read it.
    await bob_ws.send(frame("viewing"))
    await asyncio.sleep(0.3)
    await alice_ws.send(frame("editing", {"line": 2, "column": 5}))
    got = await _recv_type(bob_ws, "wiki_presence")
    assert got["state"] == "editing" and got["caret"] == {"line": 2, "column": 5}
    assert got["user_id"] == alice["user"]["id"]
    # A change of state goes to every reader connected (as before), with the caret.
    from_alice = await _recv_type(carol_ws, "wiki_presence")
    if from_alice["user_id"] != alice["user"]["id"]:  # bob's arrival came first
        from_alice = await _recv_type(carol_ws, "wiki_presence")
    assert from_alice["caret"] == {"line": 2, "column": 5}
    # A caret that only moved: to the connections on the page only, at most every 0.2 s.
    await asyncio.sleep(0.25)
    await alice_ws.send(frame("editing", {"line": 3, "column": 0}))
    await alice_ws.send(frame("editing", {"line": 3, "column": 1}))  # too soon: dropped
    moved = await _recv_type(bob_ws, "wiki_presence")
    assert moved["caret"] == {"line": 3, "column": 0}
    with pytest.raises(TimeoutError):
        await _recv_type(bob_ws, "wiki_presence", wait=0.15)
    with pytest.raises(TimeoutError):
        await _recv_type(carol_ws, "wiki_presence", wait=0.3)
    await asyncio.sleep(0.25)
    await alice_ws.send(frame("editing", {"line": 3, "column": 2}))
    assert (await _recv_type(bob_ws, "wiki_presence"))["caret"] == {"line": 3, "column": 2}
    with pytest.raises(TimeoutError):
        await _recv_type(dave_ws, "wiki_presence", wait=0.3)
    # A newcomer is told where the editor's caret is.
    await carol_ws.send(frame("viewing"))
    snapshot = await _recv_type(carol_ws, "wiki_presence")
    assert snapshot["user_id"] == alice["user"]["id"]
    assert snapshot["caret"] == {"line": 3, "column": 2}
    # Viewing carries no caret (one sent is dropped); bad values are refused.
    await alice_ws.send(frame("viewing", {"line": 9, "column": 9}))
    viewing = await _recv_type(bob_ws, "wiki_presence")
    assert viewing["state"] == "viewing" and viewing["caret"] is None
    await alice_ws.send(frame("editing", {"line": -1, "column": 0}))
    assert (await _recv_type(alice_ws, "error"))["code"] == "invalid_frame"
    for ws in (alice_ws, bob_ws, carol_ws, dave_ws):
        await ws.close()
    await asyncio.sleep(0)


async def test_bots_and_deactivated_people_get_no_updates(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    gone = await make_user(db, "gone")
    as_user(alice)
    page = await create_page(client, title="P", body="a\n")
    db.add(WikiFollow(user_id=gone.id, page_id=uuid.UUID(page["id"]), reason="manual"))
    await db.commit()
    await db.execute(update(User).where(User.id == gone.id).values(deactivated_at=utcnow()))
    await db.commit()
    as_user(bob)
    await _edit(client, page["id"], "a\nb\n")
    rows = await db.execute(
        select(WikiNotice.user_id).where(
            WikiNotice.page_id == uuid.UUID(page["id"]), WikiNotice.kind == "update"
        )
    )
    assert list(rows.scalars().all()) == [alice.id]
