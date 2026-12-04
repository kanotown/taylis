"""Page-only views of a database (M222, docs/WIKI.md §34.3-3, Notion's linked views): a view
that belongs to a page (`host_page_id`) and shows only in that page's embed of the database.

Covered: who may make, change and delete one (edit access to the page and read access to the
database; not the database's edit), that the database's own views never list one (only `?view=`
names it), the query and CSV by its id, the limits apart from the database's 20, a view that
stays what it is (own / the same page's), the private keys never shown, the leftovers when the
page's embed is gone (pruned with the next save of the database's views or schema), and the purge
of the page."""

from typing import Any

from httpx import AsyncClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import utcnow
from app.modules.wiki import dbschema
from app.modules.wiki.models import WikiDatabase, WikiPage
from tests.helpers import make_user
from tests.wiki_helpers import (
    API,
    Actor,
    add_row,
    create_database,
    create_page,
    option_id,
    prop_id,
    save,
    schema,
    set_access,
)


async def _put(
    client: AsyncClient, database_id: str, view_id: str, *, expect: int = 200, **body: Any
) -> dict[str, Any]:
    response = await client.put(f"{API}/wiki/databases/{database_id}/views/{view_id}", json=body)
    assert response.status_code == expect, response.text
    out: dict[str, Any] = response.json()
    return out


async def _get(client: AsyncClient, database_id: str, view: str | None = None) -> dict[str, Any]:
    suffix = f"?view={view}" if view else ""
    response = await client.get(f"{API}/wiki/databases/{database_id}{suffix}")
    assert response.status_code == 200, response.text
    out: dict[str, Any] = response.json()
    return out


async def _world(client: AsyncClient, db: AsyncSession, as_user: Actor) -> dict[str, Any]:
    """Alice's Tasks (Bob may read it), her page Weekly (Bob may edit it, Cy only read it)."""
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    cy = await make_user(db, "cy")
    dee = await make_user(db, "dee")
    as_user(alice)
    database = await create_database(client, title="Tasks")
    await schema(
        client,
        database,
        {
            "op": "add",
            "name": "Status",
            "type": "select",
            "options": [{"name": "A"}, {"name": "B"}],
        },
    )
    status = prop_id(database, "Status")
    await add_row(client, database, "one", {status: option_id(database, "Status", "A")})
    await add_row(client, database, "two", {status: option_id(database, "Status", "B")})
    db_id = database["page_id"]
    await set_access(
        client,
        db_id,
        [
            ("user", str(alice.id), "full"),
            ("user", str(bob.id), "view"),
            ("user", str(cy.id), "view"),
        ],
        inherit=False,
    )
    weekly = await create_page(client, title="Weekly", body=f"![Tasks](page:{db_id})\n")
    await set_access(
        client,
        weekly["id"],
        [
            ("user", str(alice.id), "full"),
            ("user", str(bob.id), "edit"),
            ("user", str(cy.id), "view"),
        ],
        inherit=False,
    )
    return {
        "alice": alice,
        "bob": bob,
        "cy": cy,
        "dee": dee,
        "db": db_id,
        "status": status,
        "a": option_id(database, "Status", "A"),
        "weekly": weekly,
        "own": database["views"][0]["id"],
    }


def _filter(prop: str, option: str) -> dict[str, Any]:
    return {"combinator": "and", "conditions": [{"prop_id": prop, "op": "equals", "value": option}]}


async def test_a_page_editor_makes_a_page_view_the_database_does_not_list(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    w = await _world(client, db, as_user)
    host = w["weekly"]["id"]
    # Bob reads the database (no edit) and edits the page: he may make its own view.
    as_user(w["bob"])
    denied = await _put(client, w["db"], "mine", expect=403, name="Mine")
    assert denied["error"]["code"] == "page_edit_restricted"  # the database's own: edit only
    out = await _put(
        client,
        w["db"],
        "pv1",
        name="Only A",
        type="list",
        filter=_filter(w["status"], w["a"]),
        host_page_id=host,
    )
    assert [v["id"] for v in out["views"]] == [w["own"], "pv1"]
    made = out["views"][-1]
    assert made["host_page_id"] == host and made["name"] == "Only A"
    assert "saved_at" not in made and "source_hash" not in made
    assert out["limits"]["views"] == 20 and out["limits"]["page_views"] == 100
    # The database's own views: never the page's (its tabs, phones' view lists, the row's page).
    as_user(w["alice"])
    listed = await _get(client, w["db"])
    assert [v["id"] for v in listed["views"]] == [w["own"]]
    assert listed["views"][0]["host_page_id"] is None
    asked = await _get(client, w["db"], "pv1")
    assert [v["id"] for v in asked["views"]] == [w["own"], "pv1"]
    assert [v["id"] for v in (await _get(client, w["db"], w["own"]))["views"]] == [w["own"]]
    row = (await client.post(f"{API}/wiki/databases/{w['db']}/query", json={})).json()["rows"][0]
    detail = (await client.get(f"{API}/wiki/rows/{row['id']}")).json()
    assert [v["id"] for v in detail["database"]["views"]] == [w["own"]]
    # Its rows by its id, for anyone who reads the database (an old phone's embed asks so).
    as_user(w["cy"])
    rows = await client.post(f"{API}/wiki/databases/{w['db']}/query", json={"view_id": "pv1"})
    assert [r["title"] for r in rows.json()["rows"]] == ["one"]
    csv = await client.get(f"{API}/wiki/databases/{w['db']}/export.csv?view_id=pv1")
    assert csv.status_code == 200 and "two" not in csv.text
    # Cy only reads the page: neither changes nor deletes it; Dee reads neither.
    denied = await _put(client, w["db"], "pv1", expect=403, name="x", host_page_id=host)
    assert denied["error"]["code"] == "page_edit_restricted"
    gone = await client.delete(f"{API}/wiki/databases/{w['db']}/views/pv1")
    assert gone.status_code == 403
    as_user(w["dee"])
    assert (await client.get(f"{API}/wiki/databases/{w['db']}?view=pv1")).status_code == 404
    hidden = await _put(client, w["db"], "pv2", expect=404, name="x", host_page_id=host)
    assert hidden["error"]["code"] == "page_not_found"
    # Bob changes it (the same page) and deletes it.
    as_user(w["bob"])
    changed = await _put(client, w["db"], "pv1", name="Only A!", type="table", host_page_id=host)
    assert changed["views"][-1]["name"] == "Only A!"
    deleted = await client.delete(f"{API}/wiki/databases/{w['db']}/views/pv1")
    assert deleted.status_code == 200
    assert [v["id"] for v in deleted.json()["views"]] == [w["own"]]


async def test_a_view_stays_what_it_is_and_the_limits_are_apart(
    client: AsyncClient, db: AsyncSession, as_user: Actor, monkeypatch: Any
) -> None:
    w = await _world(client, db, as_user)
    host = w["weekly"]["id"]
    other = await create_page(client, title="Other", body="")
    await _put(client, w["db"], "pv1", name="P", host_page_id=host)
    for body in ({"host_page_id": other["id"]}, {}):
        refused = await _put(client, w["db"], "pv1", expect=400, name="P", **body)
        assert refused["error"]["code"] == "wiki_invalid_view"
    refused = await _put(client, w["db"], w["own"], expect=400, name="T", host_page_id=host)
    assert refused["error"]["code"] == "wiki_invalid_view"
    # The last view of the database's own stays, whatever page views it has.
    last = await client.delete(f"{API}/wiki/databases/{w['db']}/views/{w['own']}")
    assert last.status_code == 409 and last.json()["error"]["code"] == "wiki_last_view"
    # 20 of its own whatever page views it has; page views up to their own limit.
    for n in range(dbschema.MAX_VIEWS - 1):
        await _put(client, w["db"], f"own{n}", name=f"O{n}")
    full = await _put(client, w["db"], "own99", expect=409, name="one too many")
    assert full["error"]["code"] == "wiki_too_many_views"
    monkeypatch.setattr(dbschema, "MAX_HOST_VIEWS", 2)
    await _put(client, w["db"], "pv2", name="P2", host_page_id=host)
    over = await _put(client, w["db"], "pv3", expect=409, name="P3", host_page_id=host)
    assert over["error"]["code"] == "wiki_too_many_views"
    # A locked page keeps its views (M157); a locked database does not stop them.
    await db.execute(update(WikiPage).where(WikiPage.id == w["db"]).values(locked=True))
    await db.commit()
    await _put(client, w["db"], "pv2", name="P2 again", host_page_id=host)
    await db.execute(update(WikiPage).where(WikiPage.id == host).values(locked=True))
    await db.commit()
    locked = await _put(client, w["db"], "pv2", expect=409, name="P2", host_page_id=host)
    assert locked["error"]["code"] == "wiki_page_locked"


async def test_leftover_page_views_go_with_the_next_save_and_the_purge(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    w = await _world(client, db, as_user)
    weekly = w["weekly"]
    host = weekly["id"]
    await _put(client, w["db"], "kept", name="K", host_page_id=host)
    await _put(client, w["db"], "fresh", name="F", host_page_id=host)
    await _put(client, w["db"], "dropped", name="D", host_page_id=host)
    body = f"![Tasks](page:{w['db']}#view=kept)\n\n![Tasks](page:{w['db'].upper()}#view=dropped)\n"
    saved = await save(client, weekly, body)
    assert saved.status_code == 200, saved.text
    # The page is saved again without `dropped`'s embed (and never had `fresh`'s, made since).
    page = (await client.get(f"{API}/wiki/pages/{host}")).json()
    await save(client, page, f"![Tasks](page:{w['db']}#view=kept)\n")
    record = await db.get(WikiDatabase, w["db"], populate_existing=True)
    assert record is not None
    fresh = next(v for v in record.views if v["id"] == "fresh")
    later = utcnow().isoformat()
    views = [{**v, "saved_at": later} if v["id"] == "fresh" else v for v in record.views]
    await db.execute(
        update(WikiDatabase).where(WikiDatabase.page_id == w["db"]).values(views=views)
    )
    await db.commit()
    assert fresh["saved_at"]
    # The next save of the database's views takes the leftover away (the database's own stay).
    await _put(client, w["db"], "tab2", name="Second")
    record = await db.get(WikiDatabase, w["db"], populate_existing=True)
    assert record is not None
    assert [v["id"] for v in record.views] == [w["own"], "kept", "fresh", "tab2"]
    # A page in the trash keeps them; deleted for good, they go with it.
    other = await create_page(client, title="Scratch", body=f"![T](page:{w['db']}#view=s1)\n")
    await _put(client, w["db"], "s1", name="S", host_page_id=other["id"])
    assert (await client.delete(f"{API}/wiki/pages/{other['id']}")).status_code in (200, 204)
    await schema(client, {"page_id": w["db"]}, {"op": "add", "name": "Note", "type": "text"})
    record = await db.get(WikiDatabase, w["db"], populate_existing=True)
    assert record is not None and "s1" in [v["id"] for v in record.views]
    root = await make_user(db, "root", role="admin")
    as_user(root)
    purged = await client.delete(f"{API}/admin/wiki/pages/{other['id']}")
    assert purged.status_code == 204, purged.text
    record = await db.get(WikiDatabase, w["db"], populate_existing=True)
    assert record is not None
    assert [v["id"] for v in record.views] == [w["own"], "kept", "fresh", "tab2"]


async def test_who_cannot_read_the_page_is_not_told_which_page_it_is(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    w = await _world(client, db, as_user)
    host = w["weekly"]["id"]
    await _put(
        client, w["db"], "pv1", name="P", filter=_filter(w["status"], w["a"]), host_page_id=host
    )
    await set_access(
        client,
        w["db"],
        [("user", str(w["alice"].id), "full"), ("user", str(w["dee"].id), "view")],
        inherit=False,
    )
    # Dee reads the database, not Weekly (a duplicated page's embed may name its view).
    as_user(w["dee"])
    response = await client.get(f"{API}/wiki/databases/{w['db']}?view=pv1")
    assert response.status_code == 200 and host not in response.text
    shown = response.json()["views"][-1]
    assert shown["id"] == "pv1" and shown["host_page_id"] == dbschema.HIDDEN_HOST
    rows = await client.post(f"{API}/wiki/databases/{w['db']}/query", json={"view_id": "pv1"})
    assert [r["title"] for r in rows.json()["rows"]] == ["one"]
    # Sent back as shown, it names no page of hers: refused, nothing said about the page.
    resent = await _put(
        client, w["db"], "pv1", expect=400, name="P", host_page_id=dbschema.HIDDEN_HOST
    )
    assert resent["error"]["code"] == "wiki_invalid_view"


async def test_a_resave_keeps_what_the_api_does_not_show(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    w = await _world(client, db, as_user)
    record = await db.get(WikiDatabase, w["db"], populate_existing=True)
    assert record is not None
    first = dict(record.views[0])
    first["source_hash"] = dbschema.view_hash(first)
    await db.execute(
        update(WikiDatabase).where(WikiDatabase.page_id == w["db"]).values(views=[first])
    )
    await db.commit()
    out = await _put(client, w["db"], w["own"], name="", type="table")
    assert "source_hash" not in out["views"][0]
    record = await db.get(WikiDatabase, w["db"], populate_existing=True)
    assert record is not None and record.views[0]["source_hash"] == first["source_hash"]
    # The same settings again: still the sync's (its fingerprint matches).
    assert dbschema.view_hash(record.views[0]) == first["source_hash"]
