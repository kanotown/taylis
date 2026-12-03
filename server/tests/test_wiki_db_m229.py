"""M229 (docs/WIKI.md §34.3-10): rollups (worked out by the server at every read, over the related
rows the reader can read), unique IDs (a prefix and a number per database, never given twice),
files cells (attachments of the row's page) and statuses (a select whose options are in the
three groups), with filters, sorts and calculations on them, and the shapes an older phone reads.
"""

import io
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from httpx import AsyncClient
from PIL import Image
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import utcnow
from app.modules.attachments.models import Attachment
from app.modules.users.models import User
from app.modules.wiki import dbschema as ds
from app.modules.wiki import service as wiki
from app.modules.wiki.models import WikiDatabase, WikiPage
from tests.helpers import make_user
from tests.wiki_helpers import (
    API,
    Actor,
    add_row,
    create_database,
    key,
    option_id,
    prop_id,
    query,
    schema,
    set_cells,
    titles,
)


def where(*conditions: dict[str, Any], combinator: str = "and") -> dict[str, Any]:
    return {"combinator": combinator, "conditions": list(conditions)}


def _prop(database: dict[str, Any], name: str) -> dict[str, Any]:
    return next(p for p in database["properties"] if p["name"] == name)


async def _row(client: AsyncClient, row_id: str) -> dict[str, Any]:
    response = await client.get(f"{API}/wiki/rows/{row_id}")
    assert response.status_code == 200, response.text
    out: dict[str, Any] = response.json()
    return out


def _png() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (40, 30), (5, 6, 7)).save(out, format="PNG")
    return out.getvalue()


async def _upload(client: AsyncClient, name: str = "a.png", kind: str = "image/png") -> str:
    data = _png() if kind == "image/png" else b"hello"
    response = await client.post(f"{API}/attachments", files={"file": (name, data, kind)})
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


# --- unique IDs ----------------------------------------------------------------------------------


async def test_unique_ids_number_rows_once_and_never_again(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    as_user(alice)
    database = await create_database(client)
    first = await add_row(client, database, "first")
    trashed = await add_row(client, database, "trashed")
    third = await add_row(client, database, "third")
    response = await client.post(
        f"{API}/wiki/databases/{database['page_id']}/rows",
        json={"title": "tpl", "is_template": True, "client_save_id": key()},
    )
    assert response.status_code == 201, response.text
    template = response.json()["row"]
    assert (await client.delete(f"{API}/wiki/pages/{trashed['id']}")).status_code == 204

    # Added: the rows there are (in the trash too) get 1, 2, 3, oldest first; not the template.
    await schema(
        client,
        database,
        {"op": "add", "name": "ID", "type": "unique_id", "unique_id": {"prefix": " EQ- "}},
    )
    uid = prop_id(database, "ID")
    assert _prop(database, "ID")["unique_id"] == {"prefix": "EQ", "next": 4}
    assert _prop(database, "ID")["type"] == "unique_id"
    assert (await _row(client, first["id"]))["row"]["props"][uid] == 1
    assert (await _row(client, third["id"]))["row"]["props"][uid] == 3
    assert uid not in (await _row(client, template["id"]))["row"]["props"]

    # A new row takes the next; a row made from the template and a copy too (never the
    # template's or the original's number).
    fourth = await add_row(client, database, "fourth")
    assert fourth["props"][uid] == 4
    response = await client.post(
        f"{API}/wiki/databases/{database['page_id']}/rows",
        json={"title": "", "template_id": template["id"], "client_save_id": key()},
    )
    assert response.json()["row"]["props"][uid] == 5
    response = await client.post(
        f"{API}/wiki/pages/{first['id']}/duplicate", json={"client_save_id": key()}
    )
    assert response.status_code in (200, 201), response.text
    copy = response.json()["row"]["row"]
    assert copy["props"][uid] == 6
    # Trashing the newest gives its number to nobody.
    assert (await client.delete(f"{API}/wiki/pages/{copy['id']}")).status_code == 204
    assert (await add_row(client, database, "seventh"))["props"][uid] == 7
    # Nobody sets it.
    bad = await set_cells(client, first["id"], {uid: 99}, expect=422)
    assert bad["error"]["code"] == "wiki_invalid_property_value"
    await add_row(client, database, "x", {uid: 3}, expect=422)

    # Searched as "EQ-3", filtered and sorted as a number; the prefix can change.
    assert await titles(client, database, q="eq-3") == ["third"]
    found = await titles(
        client,
        database,
        filter=where({"prop_id": uid, "op": "gte", "value": 4}),
        sort=[{"prop_id": uid, "direction": "desc"}],
    )
    assert found == ["seventh", "tpl", "fourth"]
    await schema(client, database, {"op": "update", "id": uid, "unique_id": {"prefix": "LAB"}})
    assert await titles(client, database, q="LAB-1") == ["first"]
    assert await titles(client, database, q="eq-3") == []
    # Calculations: the counts.
    out = await query(client, database, calcs={uid: "count_unique"})
    assert out["aggregates"][uid] == {"fn": "count_unique", "value": 5}
    bad_calc = await client.post(
        f"{API}/wiki/databases/{database['page_id']}/query", json={"calcs": {uid: "sum"}}
    )
    assert bad_calc.status_code == 400


async def test_unique_ids_do_not_collide_between_sessions(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    """The database's record is locked FOR UPDATE while a row takes its number."""
    alice = await make_user(db, "alice")
    as_user(alice)
    database = await create_database(client)
    await schema(client, database, {"op": "add", "name": "ID", "type": "unique_id"})
    uid = prop_id(database, "ID")
    made = [await add_row(client, database, f"r{n}") for n in range(5)]
    assert [r["props"][uid] for r in made] == [1, 2, 3, 4, 5]
    record = await db.get(WikiDatabase, uuid.UUID(database["page_id"]))
    assert record is not None
    await db.refresh(record)
    assert ds.unique_props(record.schema_doc)[0]["unique_id"]["next"] == 6
    # A number shows as "12" without a prefix.
    assert ds.unique_text(_prop(database, "ID"), 12) == "12"


# --- statuses ------------------------------------------------------------------------------------


async def test_status_groups_filters_and_boards(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    as_user(alice)
    database = await create_database(client)
    await schema(client, database, {"op": "add", "name": "State", "type": "select", "status": True})
    state = _prop(database, "State")
    assert state["type"] == "select" and state["status"] is True
    assert [(o["name"], o["group"]) for o in state["options"]] == [
        ("未着手", "todo"),
        ("進行中", "doing"),
        ("完了", "done"),
    ]
    sid = state["id"]
    todo, doing, done = (o["id"] for o in state["options"])
    # An older client edits the options without groups: the known keep theirs, a new one goes to
    # todo; the options stay in the groups' order.
    await schema(
        client,
        database,
        {
            "op": "update",
            "id": sid,
            "options": [
                {"id": done, "name": "完了", "color": "green"},
                {"id": todo, "name": "未着手", "color": "gray"},
                {"id": doing, "name": "進行中", "color": "blue"},
                {"name": "保留", "color": "orange"},
                {"name": "レビュー中", "color": "purple", "group": "doing"},
            ],
        },
    )
    state = _prop(database, "State")
    assert [(o["name"], o["group"]) for o in state["options"]] == [
        ("未着手", "todo"),
        ("保留", "todo"),
        ("進行中", "doing"),
        ("レビュー中", "doing"),
        ("完了", "done"),
    ]
    review = option_id(database, "State", "レビュー中")
    a = await add_row(client, database, "a", {sid: todo})
    await add_row(client, database, "b", {sid: doing})
    await add_row(client, database, "c", {sid: review})
    await add_row(client, database, "d", {sid: done})
    await add_row(client, database, "e")
    # A cell set to a group's key takes the group's first option (a board's move, an older
    # phone's too); another word is not an option.
    moved = await set_cells(client, a["id"], {sid: "done"})
    assert moved["row"]["props"][sid] == done
    await set_cells(client, a["id"], {sid: "todo"})
    await set_cells(client, a["id"], {sid: "later"}, expect=422)

    in_doing = where({"prop_id": sid, "op": "group_is", "value": "doing"})
    assert await titles(client, database, filter=in_doing) == ["b", "c"]
    not_done = where({"prop_id": sid, "op": "group_is_not", "value": "done"})
    assert await titles(client, database, filter=not_done) == ["a", "b", "c", "e"]
    bad = await client.post(
        f"{API}/wiki/databases/{database['page_id']}/query",
        json={"filter": where({"prop_id": sid, "op": "group_is", "value": "later"})},
    )
    assert bad.status_code == 400
    # Sorted by the options' order (by group).
    assert await titles(client, database, sort=[{"prop_id": sid}]) == ["a", "b", "c", "d", "e"]

    # A board by the status's groups: todo, doing, done and 「なし」.
    out = await query(
        client,
        database,
        grouped=True,
        group_by={"prop_id": sid, "status_group": True},
        calcs={"title": "count_all"},
    )
    assert [(g["key"], g["count"]) for g in out["groups"]] == [
        ("todo", 1),
        ("doing", 2),
        ("done", 1),
        ("", 1),
    ]
    assert out["row_groups"] == ["todo", "doing", "doing", "done", ""]
    assert out["groups"][1]["aggregates"]["title"]["value"] == 2
    response = await client.put(
        f"{API}/wiki/databases/{database['page_id']}/views/board",
        json={"type": "board", "group_by": {"prop_id": sid, "status_group": True}},
    )
    assert response.status_code == 200, response.text
    # Only a status groups by its groups.
    await schema(client, database, {"op": "add", "name": "Plain", "type": "select"})
    response = await client.put(
        f"{API}/wiki/databases/{database['page_id']}/views/board2",
        json={
            "type": "board",
            "group_by": {"prop_id": prop_id(database, "Plain"), "status_group": True},
        },
    )
    assert response.status_code == 400
    response = await client.put(
        f"{API}/wiki/databases/{database['page_id']}/views/filtered",
        json={"filter": in_doing},
    )
    assert response.status_code == 200

    # A plain select again: the groups go, and the views' filters and groups on them.
    out = await schema(client, database, {"op": "update", "id": sid, "status": False})
    state = _prop(out, "State")
    assert state["status"] is False and all(o["group"] is None for o in state["options"])
    views = {v["id"]: v for v in out["views"]}
    assert views["filtered"]["filter"]["conditions"] == []
    assert views["board"]["group_by"]["status_group"] is False
    # And a status once more: every option to todo.
    out = await schema(client, database, {"op": "update", "id": sid, "status": True})
    assert {o["group"] for o in _prop(out, "State")["options"]} == {"todo"}


# --- files ---------------------------------------------------------------------------------------


async def test_files_cells_are_the_rows_attachments(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    as_user(alice)
    database = await create_database(client)
    await schema(client, database, {"op": "add", "name": "Files", "type": "files"})
    fid = prop_id(database, "Files")
    row = await add_row(client, database, "paper")
    other = await add_row(client, database, "other")
    pdf = await _upload(client, "draft.txt", "text/plain")
    image = await _upload(client, "fig.png")
    out = await set_cells(client, row["id"], {fid: [pdf, image]})
    assert out["row"]["props"][fid] == [pdf, image]
    files = out["row"]["computed"][fid]
    assert [(f["id"], f["filename"]) for f in files] == [(pdf, "draft.txt"), (image, "fig.png")]
    assert files[1]["has_thumbnail"] in (True, False) and files[1]["width"] == 40
    bound = await db.scalar(select(Attachment.page_id).where(Attachment.id == uuid.UUID(pdf)))
    assert str(bound) == row["id"]
    # The files are read like the row: bob reads the database (workspace), so he reads them.
    as_user(bob)
    assert (await client.get(f"{API}/attachments/{pdf}/content")).status_code == 200
    bobs = await _upload(client, "b.txt", "text/plain")
    as_user(alice)
    # Not another row's file, nor someone else's upload, nor a made-up id.
    await set_cells(client, other["id"], {fid: [pdf]}, expect=422)
    await set_cells(client, other["id"], {fid: [bobs]}, expect=422)
    await set_cells(client, other["id"], {fid: [str(uuid.uuid4())]}, expect=422)
    await set_cells(client, other["id"], {fid: ["nope"]}, expect=422)

    # Filters: empty or not; not sortable; counted.
    has = where({"prop_id": fid, "op": "is_not_empty"})
    assert await titles(client, database, filter=has) == ["paper"]
    bad = await client.post(
        f"{API}/wiki/databases/{database['page_id']}/query",
        json={"sort": [{"prop_id": fid}]},
    )
    assert bad.status_code == 400
    out = await query(client, database, calcs={fid: "count_values"})
    assert out["aggregates"][fid]["value"] == 2

    # A gallery's picture can be the first image of the files.
    out = await query(client, database, covers=True, cover="files", cover_prop_id=fid)
    cover = next(r for r in out["rows"] if r["id"] == row["id"])["cover"]
    assert cover["attachment_id"] == image
    response = await client.put(
        f"{API}/wiki/databases/{database['page_id']}/views/gallery",
        json={"type": "gallery", "cover": "files", "cover_prop_id": fid},
    )
    assert response.status_code == 200
    # An older phone asks with `covers` alone: the saved view's picture.
    out = await query(client, database, view_id="gallery", covers=True)
    assert next(r for r in out["rows"] if r["id"] == row["id"])["cover"]["attachment_id"] == image
    response = await client.put(
        f"{API}/wiki/databases/{database['page_id']}/views/gallery2",
        json={"type": "gallery", "cover": "files", "cover_prop_id": "title"},
    )
    assert response.status_code == 400

    # CSV: the files by name.
    response = await client.get(f"{API}/wiki/databases/{database['page_id']}/export.csv")
    assert "draft.txt, fig.png" in response.content.decode("utf-8-sig")

    # The housekeeping keeps a file that is only in a files cell (not in the body).
    await db.execute(
        update(Attachment)
        .where(Attachment.id.in_([uuid.UUID(pdf), uuid.UUID(image)]))
        .values(attached_at=utcnow() - timedelta(days=3))
    )
    await db.commit()
    await wiki.release_unreferenced_files(db, now=utcnow())
    statuses = (
        await db.execute(
            select(Attachment.status).where(Attachment.id.in_([uuid.UUID(pdf), uuid.UUID(image)]))
        )
    ).scalars()
    assert set(statuses) == {"attached"}

    # A copy of the row gets its own copies of the files.
    response = await client.post(
        f"{API}/wiki/pages/{row['id']}/duplicate", json={"client_save_id": key()}
    )
    assert response.status_code in (200, 201), response.text
    copied = response.json()["row"]["row"]
    assert len(copied["props"][fid]) == 2 and not set(copied["props"][fid]) & {pdf, image}
    assert [f["filename"] for f in copied["computed"][fid]] == ["draft.txt", "fig.png"]

    # Removing one: the cell names the other; a file gone is left out of `computed`.
    out = await set_cells(client, row["id"], {fid: [image]})
    assert [f["id"] for f in out["row"]["computed"][fid]] == [image]
    await db.execute(
        update(Attachment).where(Attachment.id == uuid.UUID(image)).values(status="deleted")
    )
    await db.commit()
    assert fid not in (await _row(client, row["id"]))["row"]["computed"]


async def test_files_of_a_row_template_are_copied_for_each_row(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    as_user(alice)
    database = await create_database(client)
    await schema(client, database, {"op": "add", "name": "Files", "type": "files"})
    fid = prop_id(database, "Files")
    response = await client.post(
        f"{API}/wiki/databases/{database['page_id']}/rows",
        json={"title": "tpl", "is_template": True, "client_save_id": key()},
    )
    template = response.json()["row"]
    form = await _upload(client, "form.txt", "text/plain")
    await set_cells(client, template["id"], {fid: [form]})
    mine = await _upload(client, "mine.txt", "text/plain")
    response = await client.post(
        f"{API}/wiki/databases/{database['page_id']}/rows",
        json={
            "title": "a",
            "template_id": template["id"],
            "client_save_id": key(),
        },
    )
    made = response.json()["row"]
    assert len(made["props"][fid]) == 1 and made["props"][fid] != [form]
    assert made["computed"][fid][0]["filename"] == "form.txt"
    # My own upload given with the row wins over the template's.
    response = await client.post(
        f"{API}/wiki/databases/{database['page_id']}/rows",
        json={
            "title": "b",
            "template_id": template["id"],
            "props": {fid: [mine]},
            "client_save_id": key(),
        },
    )
    assert response.status_code == 201, response.text
    assert response.json()["row"]["props"][fid] == [mine]


# --- rollups -------------------------------------------------------------------------------------


async def _projects(
    client: AsyncClient, db: AsyncSession, as_user: Actor, *, private_tasks: bool = False
) -> tuple[User, User, dict[str, Any], dict[str, Any], dict[str, str]]:
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    as_user(alice)
    tasks = await create_database(
        client, title="Tasks", access_="private" if private_tasks else "workspace"
    )
    await schema(
        client,
        tasks,
        {"op": "add", "name": "Hours", "type": "number", "number_format": "yen"},
        {"op": "add", "name": "Done", "type": "checkbox"},
        {"op": "add", "name": "Due", "type": "date"},
        {
            "op": "add",
            "name": "Tags",
            "type": "multi_select",
            "options": [{"name": "x"}, {"name": "y"}],
        },
    )
    hours, done, due, tags = (prop_id(tasks, n) for n in ("Hours", "Done", "Due", "Tags"))
    x, y = option_id(tasks, "Tags", "x"), option_id(tasks, "Tags", "y")
    t1 = await add_row(client, tasks, "T1", {hours: 2, done: True, due: "2026-12-01", tags: [x]})
    t2 = await add_row(client, tasks, "T2", {hours: 3.5, due: "2026-12-09", tags: [x, y]})
    t3 = await add_row(client, tasks, "T3", {hours: 10, done: True})
    t4 = await add_row(client, tasks, "T4", {hours: 1})
    projects = await create_database(client, title="Projects")
    await schema(
        client,
        projects,
        {
            "op": "add",
            "name": "Tasks",
            "type": "relation",
            "relation": {"database_id": tasks["page_id"]},
        },
    )
    rel = prop_id(projects, "Tasks")

    def roll(name: str, target: str, fn: str) -> dict[str, Any]:
        return {
            "op": "add",
            "name": name,
            "type": "rollup",
            "rollup": {"relation_prop_id": rel, "target_prop_id": target, "fn": fn},
        }

    await schema(
        client,
        projects,
        roll("Total", hours, "sum"),
        roll("Count", "title", "count_all"),
        roll("Progress", done, "percent_checked"),
        roll("Latest", due, "latest"),
        roll("Names", "title", "show_original"),
        roll("TagList", tags, "show_unique"),
    )
    p1 = await add_row(client, projects, "P1", {rel: [t1["id"], t2["id"]]})
    p2 = await add_row(client, projects, "P2", {rel: [t3["id"]]})
    await add_row(client, projects, "P3")
    await add_row(client, projects, "P4", {rel: [t4["id"], t1["id"]]})
    ids = {
        n: prop_id(projects, n)
        for n in ("Total", "Count", "Progress", "Latest", "Names", "TagList")
    }
    ids |= {"rel": rel, "p1": p1["id"], "p2": p2["id"], "t1": t1["id"], "hours": hours, "due": due}
    ids |= {"done": done}
    return alice, bob, tasks, projects, ids


async def test_rollups_are_worked_out_at_every_read(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    _, _, tasks, projects, ids = await _projects(client, db, as_user)
    total = _prop(projects, "Total")
    assert total["rollup"] == {
        "relation_prop_id": ids["rel"],
        "target_prop_id": ids["hours"],
        "fn": "sum",
        "result": "number",
        "target_type": "number",
        "number_format": "yen",
    }
    assert _prop(projects, "Progress")["rollup"]["result"] == "percent"
    assert _prop(projects, "Names")["rollup"]["result"] == "list"
    out = await query(client, projects, limit=10)
    by_title = {r["title"]: r["computed"] for r in out["rows"]}
    p1 = by_title["P1"]
    assert p1[ids["Total"]] == {"value": 5.5, "partial": False}
    assert p1[ids["Count"]]["value"] == 2
    assert p1[ids["Progress"]]["value"] == 0.5
    assert p1[ids["Latest"]]["value"] == "2026-12-09"
    assert p1[ids["Names"]]["value"] == ["T1", "T2"]
    assert p1[ids["TagList"]]["value"] == ["x", "y"]
    p3 = by_title["P3"]
    assert p3[ids["Total"]]["value"] is None and p3[ids["Count"]]["value"] == 0
    assert p3[ids["Names"]]["value"] == []
    # Not stored: a change in a related row shows at the next read.
    await set_cells(client, ids["t1"], {ids["hours"]: 20})
    detail = await _row(client, ids["p1"])
    assert detail["row"]["computed"][ids["Total"]]["value"] == 23.5
    assert detail["row"]["props"] == {}
    # Sorted, filtered and calculated on as what it reads as.
    by_total = await titles(client, projects, sort=[{"prop_id": ids["Total"], "direction": "desc"}])
    assert by_total == ["P1", "P4", "P2", "P3"]
    more = where({"prop_id": ids["Total"], "op": "gt", "value": 10})
    assert await titles(client, projects, filter=more) == ["P1", "P4"]
    dated = where({"prop_id": ids["Latest"], "op": "on_or_after", "value": "2026-12-05"})
    assert await titles(client, projects, filter=dated) == ["P1"]
    named = where({"prop_id": ids["Names"], "op": "contains", "value": "t3"})
    assert await titles(client, projects, filter=named) == ["P2"]
    out = await query(client, projects, calcs={ids["Total"]: "sum", ids["Latest"]: "latest"})
    assert out["aggregates"][ids["Total"]]["value"] == 23.5 + 10 + 21
    assert out["aggregates"][ids["Latest"]]["value"] == "2026-12-09"
    bad = await client.post(
        f"{API}/wiki/databases/{projects['page_id']}/query",
        json={"calcs": {ids["Names"]: "sum"}},
    )
    assert bad.status_code == 400
    # Nobody sets it; CSV has the values.
    await set_cells(client, ids["p1"], {ids["Total"]: 3}, expect=422)
    response = await client.get(f"{API}/wiki/databases/{projects['page_id']}/export.csv")
    text = response.content.decode("utf-8-sig")
    assert "23.5" in text and "50%" in text and "T1, T2" in text

    # Settings that do not fit are refused: a function the target's type does not take, a
    # target that is a relation, a relation that is not one.
    for bad_rollup in (
        {"relation_prop_id": ids["rel"], "target_prop_id": "title", "fn": "sum"},
        {"relation_prop_id": ids["rel"], "target_prop_id": "nope", "fn": "count_all"},
        {"relation_prop_id": ids["Total"], "target_prop_id": "title", "fn": "count_all"},
    ):
        await schema(
            client,
            projects,
            {"op": "add", "name": "Bad", "type": "rollup", "rollup": bad_rollup},
            expect=400,
        )
    await schema(client, projects, {"op": "add", "name": "Bad", "type": "rollup"}, expect=400)
    # A new function that reads as something else takes the filters off it.
    response = await client.put(
        f"{API}/wiki/databases/{projects['page_id']}/views/big",
        json={"filter": more, "calcs": {ids["Total"]: "sum"}},
    )
    assert response.status_code == 200
    out = await schema(
        client,
        projects,
        {
            "op": "update",
            "id": ids["Total"],
            "rollup": {
                "relation_prop_id": ids["rel"],
                "target_prop_id": ids["due"],
                "fn": "latest",
            },
        },
    )
    big = next(v for v in out["views"] if v["id"] == "big")
    assert big["filter"]["conditions"] == [] and big["calcs"] == {}
    # The target goes: the rollup stays, empty.
    await schema(client, tasks, {"op": "delete", "id": ids["done"]})
    detail = await _row(client, ids["p1"])
    assert detail["row"]["computed"][ids["Progress"]]["value"] is None
    assert _prop(detail["database"], "Progress")["rollup"]["target_type"] is None


async def test_rollups_read_only_what_the_reader_can_read(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice, bob, _, projects, ids = await _projects(client, db, as_user, private_tasks=True)
    # Alice reads Tasks: the values.
    out = await query(client, projects)
    assert (
        next(r for r in out["rows"] if r["title"] == "P1")["computed"][ids["Total"]]["value"] == 5.5
    )
    # Bob reads Projects but not Tasks: no rollup values, nothing about the target.
    as_user(bob)
    database = (await client.get(f"{API}/wiki/databases/{projects['page_id']}")).json()
    total = _prop(database, "Total")["rollup"]
    assert total["target_type"] is None and total["number_format"] is None
    out = await query(client, projects, calcs={ids["Count"]: "sum", ids["Total"]: "count_empty"})
    for row in out["rows"]:
        assert row["computed"] == {}
        assert row["relations"] == {}
    assert out["aggregates"][ids["Count"]]["value"] is None
    assert out["aggregates"][ids["Total"]]["value"] == 4
    # Filters and sorts find nothing through them (no count leaks).
    some = where({"prop_id": ids["Count"], "op": "gte", "value": 0})
    assert await titles(client, projects, filter=some) == []
    nonempty = where({"prop_id": ids["Names"], "op": "is_not_empty"})
    assert await titles(client, projects, filter=nonempty) == []
    detail = await _row(client, ids["p1"])
    assert detail["row"]["computed"] == {}
    response = await client.get(f"{API}/wiki/databases/{projects['page_id']}/export.csv")
    assert "T1" not in response.content.decode("utf-8-sig")
    # Bob cannot make a rollup over a database he cannot read (nor learn its properties).
    as_user(alice)
    await client.put(
        f"{API}/wiki/pages/{projects['page_id']}/access",
        json={
            "inherit_access": True,
            "grants": [{"principal_type": "user", "principal_id": str(bob.id), "level": "edit"}],
        },
    )
    as_user(bob)
    await schema(
        client,
        projects,
        {
            "op": "add",
            "name": "Peek",
            "type": "rollup",
            "rollup": {
                "relation_prop_id": ids["rel"],
                "target_prop_id": "title",
                "fn": "count_all",
            },
        },
        expect=400,
    )


def test_rollup_value_pure() -> None:
    """Only the rows given (the readable ones) count; `partial` says that there were others,
    never how many; a target that no longer fits reads as empty."""
    now = datetime(2026, 12, 4, tzinfo=UTC)
    me = uuid.uuid4()

    def row(props: dict[str, Any]) -> ds.Row:
        return ds.Row(uuid.uuid4(), "r", None, props, "a", 1, uuid.uuid4(), now, me, now, me)

    number = {"id": "n", "type": "number"}
    rows = [row({"n": 2.0}), row({"n": 3.0}), row({})]
    ctx = ds.Ctx()
    rolled = ds.rollup_value(number, "sum", rows, ctx, partial=True)
    assert (rolled.value, rolled.partial, rolled.effective) == (5.0, True, 5.0)
    assert ds.rollup_value(number, "count_all", rows, ctx).value == 3
    assert ds.rollup_value(number, "count_empty", rows, ctx).value == 1
    assert ds.rollup_value(number, "show_original", rows, ctx).value == ["2", "3"]
    assert ds.rollup_value({"id": "t", "type": "text"}, "sum", rows, ctx).value is None
    assert ds.rollup_value(None, "sum", rows, ctx).value is None
    timed = {"id": "d", "type": "date"}
    when = {"start": "2026-12-04T01:00:00+00:00", "end": None, "time": True}
    tokyo = ds.Ctx(zone=__import__("zoneinfo").ZoneInfo("Asia/Tokyo"))
    assert ds.rollup_value(timed, "show_original", [row({"d": when})], tokyo).value == [
        "2026-12-04 10:00"
    ]
    latest = ds.rollup_value(timed, "latest", [row({"d": when})], tokyo)
    assert latest.effective == {"start": when["start"], "end": None, "time": True}
    assert ds.rollup_result("percent_checked") == "percent"
    assert ds.rollup_result("date_range") == "days"
    assert not ds.rollup_fits({"id": "f", "type": "files"}, "count_all")
    assert not ds.rollup_fits({"id": "r", "type": "relation"}, "show_original")


# --- what an older phone reads -------------------------------------------------------------------


async def test_older_phones_read_the_new_types_safely(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    """A phone before M229 decodes a property's type as a string, the cells as JSON values (an
    unknown type shows as an empty, read-only cell), a select's options by id / name / color and
    the row without `computed`. A status stays a select it can show and set."""
    _, _, _, projects, ids = await _projects(client, db, as_user)
    await schema(
        client,
        projects,
        {"op": "add", "name": "ID", "type": "unique_id", "unique_id": {"prefix": "P"}},
        {"op": "add", "name": "Files", "type": "files"},
        {"op": "add", "name": "State", "type": "select", "status": True},
    )
    database = (await client.get(f"{API}/wiki/databases/{projects['page_id']}")).json()
    types = {p["name"]: p["type"] for p in database["properties"]}
    assert types["ID"] == "unique_id" and types["Files"] == "files" and types["Total"] == "rollup"
    assert types["State"] == "select"
    for option in _prop(database, "State")["options"]:
        assert {"id", "name", "color"} <= set(option)
    out = await query(client, projects, view_id=database["views"][0]["id"])
    row = next(r for r in out["rows"] if r["title"] == "P1")
    # Stored cells stay JSON values (a number, a list of ids); the rollup is not in `props`.
    assert row["props"][prop_id(database, "ID")] == 1
    assert ids["Total"] not in row["props"]
    # An old board moving a card to a status's option sets it as before.
    state = _prop(database, "State")
    moved = await client.post(
        f"{API}/wiki/rows/{row['id']}/move",
        json={"set": {state["id"]: state["options"][1]["id"]}, "client_op_id": key()},
    )
    assert moved.status_code == 200, moved.text
    stored = await db.scalar(select(WikiPage.props).where(WikiPage.id == uuid.UUID(row["id"])))
    assert stored is not None and stored[state["id"]] == state["options"][1]["id"]
