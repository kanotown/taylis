"""M157 (docs/WIKI.md §33): a page's cover and look, the page lock, 「お気に入り」 and who is on a
page (`wiki_presence`)."""

import asyncio
import io
import json
import uuid
from datetime import timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from PIL import Image
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import utcnow
from app.events.models import OutboxEvent
from app.modules.attachments.models import Attachment
from app.modules.audit.models import AuditLog
from app.modules.wiki import service as wiki
from app.modules.wiki.models import WikiFavorite
from tests.conftest import LiveServer
from tests.helpers import http_login, make_user
from tests.test_realtime import PASSWORD, _connect, _recv_type, _wait_outbox_drained
from tests.wiki_helpers import (
    API,
    Actor,
    add_row,
    create_database,
    create_page,
    key,
    query,
    save,
    schema,
    set_access,
    set_cells,
)


def _png() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (40, 30), (5, 6, 7)).save(out, format="PNG")
    return out.getvalue()


async def _upload(client: AsyncClient, kind: str = "image/png", data: bytes | None = None) -> str:
    name = "c.png" if kind == "image/png" else "c.txt"
    response = await client.post(f"{API}/attachments", files={"file": (name, data or _png(), kind)})
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


async def _patch(client: AsyncClient, page_id: str, *, expect: int = 200, **body: Any) -> Any:
    response = await client.patch(f"{API}/wiki/pages/{page_id}", json=body)
    assert response.status_code == expect, response.text
    return response.json()


def _code(response: httpx.Response) -> str:
    return str(response.json()["error"]["code"])


# --- the cover and the look --------------------------------------------------------------------


async def test_cover_is_an_image_of_the_page_and_follows_its_access(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    carol = await make_user(db, "carol")
    as_user(alice)
    page = await create_page(client, title="Lab", access_="private")
    await set_access(
        client, page["id"], [("user", str(alice.id), "full"), ("user", str(bob.id), "view")]
    )
    other = await create_page(client, title="Other")

    # My own upload becomes the cover (and the page's file).
    upload = await _upload(client)
    out = await _patch(client, page["id"], cover_attachment_id=upload, cover_offset=30)
    assert out["cover_attachment_id"] == upload and out["cover_offset"] == 30
    stored = await db.get(Attachment, uuid.UUID(upload))
    assert stored is not None and stored.page_id == uuid.UUID(page["id"])
    assert stored.status == "attached"

    # Only an image of this page or my own upload: never another page's file, nor a non-image.
    elsewhere = await _upload(client)
    page_other = (await client.get(f"{API}/wiki/pages/{other['id']}")).json()
    assert (await save(client, page_other, f"![x](attachment:{elsewhere})\n")).status_code == 200
    bad = await client.patch(
        f"{API}/wiki/pages/{page['id']}", json={"cover_attachment_id": elsewhere}
    )
    assert bad.status_code == 400 and _code(bad) == "invalid_page_cover"
    text_file = await _upload(client, "text/plain", b"hello")
    bad = await client.patch(
        f"{API}/wiki/pages/{page['id']}", json={"cover_attachment_id": text_file}
    )
    assert bad.status_code == 400 and _code(bad) == "invalid_page_cover"
    missing = await client.patch(
        f"{API}/wiki/pages/{page['id']}", json={"cover_attachment_id": str(uuid.uuid4())}
    )
    assert missing.status_code == 400 and _code(missing) == "invalid_page_cover"
    # Someone else's pending upload is not mine to use.
    as_user(bob)
    bobs = await _upload(client)
    as_user(alice)
    bad = await client.patch(f"{API}/wiki/pages/{page['id']}", json={"cover_attachment_id": bobs})
    assert bad.status_code == 400
    too_far = await client.patch(f"{API}/wiki/pages/{page['id']}", json={"cover_offset": 101})
    assert too_far.status_code == 422

    # The cover is read like the page: bob (view) can, carol cannot.
    as_user(bob)
    seen = (await client.get(f"{API}/wiki/pages/{page['id']}")).json()
    assert seen["cover_attachment_id"] == upload
    assert (await client.get(f"{API}/attachments/{upload}/content")).status_code == 200
    # A viewer changes nothing of the look.
    denied = await client.patch(f"{API}/wiki/pages/{page['id']}", json={"cover_offset": 10})
    assert denied.status_code == 403
    as_user(carol)
    assert (await client.get(f"{API}/attachments/{upload}/content")).status_code == 404

    # The housekeeping never lets a cover go (it is not in the body).
    await db.execute(
        update(Attachment)
        .where(Attachment.id == uuid.UUID(upload))
        .values(attached_at=utcnow() - timedelta(days=3))
    )
    await db.commit()
    await wiki.release_unreferenced_files(db, now=utcnow())
    status = await db.scalar(select(Attachment.status).where(Attachment.id == uuid.UUID(upload)))
    assert status == "attached"

    # Removing it.
    as_user(alice)
    out = await _patch(client, page["id"], cover_attachment_id=None)
    assert out["cover_attachment_id"] is None


async def test_look_is_the_pages_and_goes_with_a_copy(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    as_user(alice)
    page = await create_page(client, title="Notes", icon="📒")
    cover = await _upload(client)
    out = await _patch(
        client,
        page["id"],
        cover_attachment_id=cover,
        cover_offset=80,
        full_width=True,
        small_text=True,
        font="serif",
    )
    assert (out["full_width"], out["small_text"], out["font"]) == (True, True, "serif")
    assert out["version"] > page["version"]
    bad = await client.patch(f"{API}/wiki/pages/{page['id']}", json={"font": "comic"})
    assert bad.status_code == 422
    # In the tree (everyone sees the same look) and in wiki.page.updated.
    tree = {p["id"]: p for p in (await client.get(f"{API}/wiki/tree")).json()["pages"]}
    assert tree[page["id"]]["font"] == "serif"
    as_user(bob)
    seen = (await client.get(f"{API}/wiki/pages/{page['id']}")).json()
    assert (seen["full_width"], seen["small_text"], seen["font"]) == (True, True, "serif")

    # A copy has its own cover (a copied file) with the same position and look; never locked.
    as_user(alice)
    await _patch(client, page["id"], locked=True)
    copy = (
        await client.post(
            f"{API}/wiki/pages/{page['id']}/duplicate", json={"client_save_id": key()}
        )
    ).json()["page"]
    assert copy["cover_attachment_id"] not in (None, cover)
    assert copy["cover_offset"] == 80 and copy["font"] == "serif" and copy["full_width"] is True
    assert copy["locked"] is False
    stored = await db.get(Attachment, uuid.UUID(copy["cover_attachment_id"]))
    assert stored is not None and stored.page_id == uuid.UUID(copy["id"])
    assert await app.state.blobs.exists(stored.storage_key)

    # A page template's cover and look go to the pages made from it.
    template = (
        await client.post(
            f"{API}/wiki/pages/{copy['id']}/duplicate",
            json={"client_save_id": key(), "as_template": True},
        )
    ).json()["page"]
    response = await client.post(
        f"{API}/wiki/pages",
        json={"client_save_id": key(), "title": "From", "template_page_id": template["id"]},
    )
    assert response.status_code == 201, response.text
    made = response.json()
    assert made["cover_attachment_id"] not in (None, template["cover_attachment_id"])
    assert made["font"] == "serif" and made["small_text"] is True


# --- the lock ------------------------------------------------------------------------------------


async def test_lock_refuses_changes_until_unlocked_by_full_access(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")  # edit through the workspace entry
    carol = await make_user(db, "carol", role="guest")  # view, named
    as_user(alice)
    root = await create_page(client, title="Lab")
    page = await create_page(client, parent_id=root["id"], title="Manual", body="one\n")
    await set_access(client, page["id"], [("user", str(carol.id), "view")])

    # Only full access locks (or unlocks): an editor gets 403.
    as_user(bob)
    denied = await client.patch(f"{API}/wiki/pages/{page['id']}", json={"locked": True})
    assert denied.status_code == 403 and _code(denied) == "page_manage_restricted"
    as_user(alice)
    locked = await _patch(client, page["id"], locked=True)
    assert locked["locked"] is True and locked["locked_by"] == str(alice.id)
    assert locked["locked_at"] is not None
    audit = await db.scalar(select(AuditLog).where(AuditLog.action == "wiki.lock"))
    assert audit is not None

    # Nothing of the page changes now, for anyone (full access too): 409 wiki_page_locked.
    for who in (alice, bob):
        as_user(who)
        current = (await client.get(f"{API}/wiki/pages/{page['id']}")).json()
        refused = await save(client, current, "two\n")
        assert refused.status_code == 409 and _code(refused) == "wiki_page_locked"
        refused = await client.patch(f"{API}/wiki/pages/{page['id']}", json={"title": "X"})
        assert refused.status_code == 409 and _code(refused) == "wiki_page_locked"
        refused = await client.patch(f"{API}/wiki/pages/{page['id']}", json={"font": "mono"})
        assert refused.status_code == 409
    as_user(alice)
    refused = await client.post(f"{API}/wiki/pages/{page['id']}/move", json={"parent_id": None})
    assert refused.status_code == 409 and _code(refused) == "wiki_page_locked"
    refused = await client.delete(f"{API}/wiki/pages/{page['id']}")
    assert refused.status_code == 409 and _code(refused) == "wiki_page_locked"
    revisions = (await client.get(f"{API}/wiki/pages/{page['id']}/revisions")).json()["items"]
    refused = await client.post(
        f"{API}/wiki/pages/{page['id']}/revisions/{revisions[-1]['id']}/restore",
        json={"client_save_id": key()},
    )
    assert refused.status_code == 409
    # A reader still hears 403 (the lock never says more than the level).
    as_user(carol)
    current = (await client.get(f"{API}/wiki/pages/{page['id']}")).json()
    assert (await save(client, current, "x\n")).status_code == 403
    # Sharing, subpages and starring stay possible.
    as_user(alice)
    await set_access(client, page["id"], [("user", str(carol.id), "edit")])
    await create_page(client, parent_id=page["id"], title="Child")
    favorite = await client.put(f"{API}/wiki/pages/{page['id']}/favorite", json={})
    assert favorite.status_code == 201

    # An editor cannot unlock; full access unlocks and renames in one request.
    as_user(bob)
    denied = await client.patch(f"{API}/wiki/pages/{page['id']}", json={"locked": False})
    assert denied.status_code == 403
    as_user(alice)
    out = await _patch(client, page["id"], locked=False, title="Manual v2")
    assert out["locked"] is False and out["locked_by"] is None and out["title"] == "Manual v2"
    current = (await client.get(f"{API}/wiki/pages/{page['id']}")).json()
    assert (await save(client, current, "two\n")).status_code == 200
    assert await db.scalar(select(AuditLog).where(AuditLog.action == "wiki.unlock")) is not None


async def test_locked_database_keeps_schema_and_views_but_not_rows(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    as_user(alice)
    papers = await create_database(client, title="Papers")
    people = await create_database(client, title="People")
    await schema(client, papers, {"op": "add", "name": "Notes", "type": "text"})
    row = await add_row(client, papers, "first")
    await _patch(client, papers["page_id"], locked=True)

    as_user(bob)
    current = (await client.get(f"{API}/wiki/databases/{papers['page_id']}")).json()
    assert current["locked"] is True
    refused = await client.patch(
        f"{API}/wiki/databases/{papers['page_id']}/schema",
        json={
            "base_schema_version": current["schema_version"],
            "ops": [{"op": "add", "name": "More", "type": "text"}],
        },
    )
    assert refused.status_code == 409 and _code(refused) == "wiki_page_locked"
    view = current["views"][0]
    refused = await client.put(
        f"{API}/wiki/databases/{papers['page_id']}/views/{view['id']}",
        json={**{k: view[k] for k in ("name", "type", "columns", "sort")}, "name": "New"},
    )
    assert refused.status_code == 409
    refused = await client.delete(f"{API}/wiki/databases/{papers['page_id']}/views/{view['id']}")
    assert refused.status_code == 409
    # Rows stay editable (Notion): a new row, new values.
    added = await add_row(client, papers, "second")
    notes = next(p["id"] for p in current["properties"] if p["name"] == "Notes")
    await set_cells(client, added["id"], {notes: "ok"})
    # A locked row keeps its values.
    as_user(alice)
    await _patch(client, row["id"], locked=True)
    as_user(bob)
    await set_cells(client, row["id"], {notes: "no"}, expect=409)
    moved = await client.post(
        f"{API}/wiki/rows/{row['id']}/move",
        json={"set": {}, "after_id": added["id"], "client_op_id": key()},
    )
    assert moved.status_code == 409

    # A two-way relation from another database would change the locked one's properties.
    as_user(alice)
    refused = await client.patch(
        f"{API}/wiki/databases/{people['page_id']}/schema",
        json={
            "base_schema_version": (
                await client.get(f"{API}/wiki/databases/{people['page_id']}")
            ).json()["schema_version"],
            "ops": [
                {
                    "op": "add",
                    "name": "Papers",
                    "type": "relation",
                    "relation": {
                        "database_id": papers["page_id"],
                        "two_way": True,
                        "pair_name": "People",
                    },
                }
            ],
        },
    )
    assert refused.status_code == 409 and _code(refused) == "wiki_page_locked"
    # A one-way relation to it changes nothing there: allowed.
    await schema(
        client,
        people,
        {
            "op": "add",
            "name": "Read",
            "type": "relation",
            "relation": {"database_id": papers["page_id"], "two_way": False},
        },
    )


# --- 「お気に入り」 -------------------------------------------------------------------------------


async def test_favorites_are_mine_in_my_order_and_only_readable(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    as_user(alice)
    a = await create_page(client, title="A")
    b = await create_page(client, title="B")
    c = await create_page(client, title="C")
    hidden = await create_page(client, title="Mine", access_="private")

    as_user(bob)
    for page in (a, b, c):
        added = await client.put(f"{API}/wiki/pages/{page['id']}/favorite")
        assert added.status_code == 201, added.text
    again = await client.put(f"{API}/wiki/pages/{a['id']}/favorite", json={})
    assert again.status_code == 200
    assert [p["title"] for p in again.json()["pages"]] == ["A", "B", "C"]
    moved = await client.put(f"{API}/wiki/pages/{c['id']}/favorite", json={"before_id": a["id"]})
    assert [p["title"] for p in moved.json()["pages"]] == ["C", "A", "B"]
    moved = await client.put(f"{API}/wiki/pages/{c['id']}/favorite", json={"after_id": a["id"]})
    assert [p["title"] for p in moved.json()["pages"]] == ["A", "C", "B"]
    bad = await client.put(f"{API}/wiki/pages/{c['id']}/favorite", json={"after_id": hidden["id"]})
    assert bad.status_code == 400
    # A page I cannot read cannot be starred (it does not exist for me).
    assert (await client.put(f"{API}/wiki/pages/{hidden['id']}/favorite")).status_code == 404
    # Each change tells me only.
    events = (
        (
            await db.execute(
                select(OutboxEvent).where(OutboxEvent.event_type == "wiki.favorites.updated")
            )
        )
        .scalars()
        .all()
    )
    assert events and {(e.audience_type, e.audience_id) for e in events} == {("user", bob.id)}

    # Unshared later: gone from my list (the row stays), back when shared again.
    as_user(alice)
    await set_access(client, b["id"], [("user", str(alice.id), "full")], inherit=False)
    as_user(bob)
    listed = (await client.get(f"{API}/wiki/favorites")).json()["pages"]
    assert [p["title"] for p in listed] == ["A", "C"]
    assert await db.get(WikiFavorite, (bob.id, uuid.UUID(b["id"]))) is not None
    as_user(alice)
    await set_access(
        client,
        b["id"],
        [("workspace", None, "edit"), ("user", str(alice.id), "full")],
        inherit=False,
    )
    as_user(bob)
    listed = (await client.get(f"{API}/wiki/favorites")).json()["pages"]
    assert [p["title"] for p in listed] == ["A", "C", "B"]
    # In the trash: left out too.
    as_user(alice)
    assert (await client.delete(f"{API}/wiki/pages/{a['id']}")).status_code == 204
    as_user(bob)
    listed = (await client.get(f"{API}/wiki/favorites")).json()["pages"]
    assert [p["title"] for p in listed] == ["C", "B"]
    removed = await client.delete(f"{API}/wiki/pages/{c['id']}/favorite")
    assert [p["title"] for p in removed.json()["pages"]] == ["B"]
    # Alice's list is her own.
    as_user(alice)
    assert (await client.get(f"{API}/wiki/favorites")).json()["pages"] == []


# --- the gallery's page covers -------------------------------------------------------------------


async def test_gallery_can_show_the_rows_page_covers(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    as_user(alice)
    database = await create_database(client, title="Shelf")
    covered = await add_row(client, database, "covered")
    body_only = await add_row(client, database, "body")
    cover = await _upload(client)
    await _patch(client, covered["id"], cover_attachment_id=cover, cover_offset=20)
    picture = await _upload(client)
    page = (await client.get(f"{API}/wiki/pages/{body_only['id']}")).json()
    assert (await save(client, page, f"![x](attachment:{picture})\n")).status_code == 200

    answer = await query(client, database, covers=True, cover="page_cover", grouped=False)
    covers = {r["title"]: r["cover"] for r in answer["rows"]}
    assert covers["covered"]["attachment_id"] == cover and covers["covered"]["offset"] == 20
    assert covers["body"] is None
    answer = await query(client, database, covers=True, cover="body", grouped=False)
    covers = {r["title"]: r["cover"] for r in answer["rows"]}
    assert covers["covered"] is None and covers["body"]["attachment_id"] == picture
    # A saved gallery with page covers: a phone that does not send `cover` gets them too.
    view = database["views"][0]
    saved = await client.put(
        f"{API}/wiki/databases/{database['page_id']}/views/g1",
        json={"name": "Gallery", "type": "gallery", "cover": "page_cover"},
    )
    assert saved.status_code == 200, saved.text
    answer = await query(client, database, view_id="g1", covers=True, grouped=False)
    assert {r["title"]: r["cover"] for r in answer["rows"]}["covered"]["attachment_id"] == cover
    assert view["id"]


# --- who is on the page (`wiki_presence`) ---------------------------------------------------------


async def test_page_presence_goes_to_readers_only(live: LiveServer) -> None:
    async with live.app.state.db.session_factory() as db:
        for name in ("alice", "bob", "carol"):
            await make_user(db, name, password=PASSWORD)
    alice = await http_login(live.base_url, "alice", PASSWORD)
    bob = await http_login(live.base_url, "bob", PASSWORD)
    carol = await http_login(live.base_url, "carol", PASSWORD)
    async with httpx.AsyncClient(base_url=live.base_url) as client:
        auth = {"Authorization": f"Bearer {alice['access_token']}"}
        made = await client.post(
            f"{API}/wiki/pages",
            json={"client_save_id": key(), "title": "Plan", "access": "private"},
            headers=auth,
        )
        page_id = made.json()["id"]
        shared = await client.put(
            f"{API}/wiki/pages/{page_id}/access",
            json={
                "inherit_access": True,
                "grants": [
                    {
                        "principal_type": "user",
                        "principal_id": alice["user"]["id"],
                        "level": "full",
                    },
                    {"principal_type": "user", "principal_id": bob["user"]["id"], "level": "view"},
                ],
            },
            headers=auth,
        )
        assert shared.status_code == 200, shared.text
    await _wait_outbox_drained(live)
    alice_ws = await _connect(live, alice["access_token"])
    bob_ws = await _connect(live, bob["access_token"])
    carol_ws = await _connect(live, carol["access_token"])

    def frame(state: str, page: str = page_id) -> str:
        return json.dumps({"type": "wiki_presence", "page_id": page, "state": state})

    await alice_ws.send(frame("viewing"))
    got = await _recv_type(bob_ws, "wiki_presence")
    assert got == {
        "type": "wiki_presence",
        "page_id": page_id,
        "user_id": alice["user"]["id"],
        "state": "viewing",
        "caret": None,  # M228: an editor's caret (none while viewing)
    }
    # Never to someone who cannot read the page, nor back to the sender.
    with pytest.raises(TimeoutError):
        await _recv_type(carol_ws, "wiki_presence", wait=0.3)
    with pytest.raises(TimeoutError):
        await _recv_type(alice_ws, "wiki_presence", wait=0.3)
    # The same again within the interval is dropped; a change goes at once.
    await alice_ws.send(frame("viewing"))
    with pytest.raises(TimeoutError):
        await _recv_type(bob_ws, "wiki_presence", wait=0.4)
    await alice_ws.send(frame("editing"))
    assert (await _recv_type(bob_ws, "wiki_presence"))["state"] == "editing"
    # A non-reader's frame (and one for a page that is not there) is dropped.
    await carol_ws.send(frame("viewing"))
    await carol_ws.send(frame("viewing", str(uuid.uuid4())))
    with pytest.raises(TimeoutError):
        await _recv_type(bob_ws, "wiki_presence", wait=0.4)
    # Bob comes to the page: he is told at once that alice is editing it.
    await bob_ws.send(frame("viewing"))
    snapshot = await _recv_type(bob_ws, "wiki_presence")
    assert snapshot["user_id"] == alice["user"]["id"] and snapshot["state"] == "editing"
    assert (await _recv_type(alice_ws, "wiki_presence"))["user_id"] == bob["user"]["id"]
    # Leaving goes at once; a closed window leaves too.
    await bob_ws.send(frame("left"))
    left = await _recv_type(alice_ws, "wiki_presence")
    assert left["state"] == "left" and left["user_id"] == bob["user"]["id"]
    await alice_ws.close()
    ended = await _recv_type(bob_ws, "wiki_presence")
    assert ended == {**got, "state": "left"}
    for ws in (bob_ws, carol_ws):
        await ws.close()
    await asyncio.sleep(0)
