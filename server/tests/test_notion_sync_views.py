"""M222 (docs/WIKI.md §34.3-3, NOTION_SYNC.md §4.10): the sync brings Notion's views over, against
the fake Notion (tests/notion_fake.py; nothing reaches Notion).

Covered: each kind of view of a database (table, board, list, gallery, calendar, (M231) a
timeline; a form not made), the filter in M221's shape (a group, a relative date) and a filter that
cannot come (dropped whole, the name marked), a linked view on another page as a page-only view
embedded in that page, the report, a run with nothing new, Notion's change on a view nobody
changed in Taylis, a view changed or deleted in Taylis (left; reported), the lab's own view, N14
(Notion's views win), and views Notion does not answer for."""

from typing import Any

from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.importer import notion_views as nv
from app.modules.importer.models import ImportRef
from app.modules.wiki.models import WikiDatabase
from tests.notion_fake import block, compact, nid
from tests.test_notion_sync import SYNC, Actor, _dropped, _page, _setup, _sync, world
from tests.wiki_helpers import API


def _views(fake: Any, papers: str) -> dict[str, str]:
    """Papers' views in Notion (and a linked view of it on Guide); their Notion ids by name."""
    ids: dict[str, str] = {}
    ids["all"] = fake.add_view(
        papers,
        "table",
        "All papers",
        sorts=[{"property": "whn", "direction": "descending"}],
        configuration={
            "properties": [
                {"property_id": "title", "visible": True, "width": 240},
                {"property_id": "stg", "visible": True},
                {"property_id": "nte", "visible": False},
            ]
        },
        filter={
            "and": [
                {"property": "done", "checkbox": {"equals": False}},
                {
                    "or": [
                        {"property": "stg", "status": {"equals": "draft"}},
                        {"property": "whn", "date": {"on_or_after": "one_week_ago"}},
                    ]
                },
            ]
        },
    )
    ids["board"] = fake.add_view(
        papers,
        "board",
        "Board",
        configuration={
            "group_by": {
                "type": "status",
                "property_id": "stg",
                "group_by": "option",
                "sort": {"type": "manual"},
                "hide_empty_groups": False,
            }
        },
    )
    ids["calendar"] = fake.add_view(
        papers, "calendar", "Calendar", configuration={"date_property_id": "whn"}
    )
    ids["gallery"] = fake.add_view(
        papers,
        "gallery",
        "Gallery",
        configuration={"cover": {"type": "page_cover"}, "cover_size": "large"},
    )
    ids["timeline"] = fake.add_view(
        papers,
        "timeline",
        "Plan",
        configuration={"date_property_id": "whn", "preference": {"zoom_level": "quarter"}},
    )
    ids["form"] = fake.add_view(papers, "form", "Ask")
    ids["ends"] = fake.add_view(
        papers, "table", "Ends", filter={"property": "nte", "rich_text": {"ends_with": "one"}}
    )
    return ids


def _linked(fake: Any, papers: str, guide: str) -> tuple[str, str]:
    """A linked database of Papers on Guide (a child_database block of its own) with 2 views."""
    container = nid()
    fake.set_blocks(
        guide, [*fake.children[guide], block("child_database", id=container, title="Drafts")]
    )
    first = fake.add_view(
        papers,
        "list",
        "Drafts",
        filter={"property": "stg", "status": {"equals": "draft"}},
        linked_from=container,
    )
    fake.add_view(papers, "table", "More", linked_from=container)
    return container, first


async def _record(db: AsyncSession, page_id: Any) -> WikiDatabase:
    record = await db.get(WikiDatabase, page_id, populate_existing=True)
    assert record is not None
    return record


def _by_name(views: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {v["name"]: v for v in views}


async def test_views_come_over_with_their_filters_and_linked_views_become_page_views(
    app: FastAPI, db: AsyncSession, client: AsyncClient, as_user: Actor
) -> None:
    w = world()
    ids = _views(w.fake, w.papers)
    container, linked = _linked(w.fake, w.papers, w.guide)
    await _setup(app, db, client, as_user, w.fake)
    run = await _sync(app, client)
    assert run["status"] == "done" and run["failed"] == 0, run

    papers = await _page(db, w.papers)
    guide = await _page(db, w.guide)
    record = await _record(db, papers.id)
    props = {p["name"]: p["id"] for p in record.schema_doc["properties"]}
    stages = next(p for p in record.schema_doc["properties"] if p["name"] == "Stage")["options"]
    draft = next(o["id"] for o in stages if o["name"] == "draft")
    want = [nv.view_id(ids[k]) for k in ("all", "board", "calendar", "gallery", "timeline", "ends")]
    # Notion's views in its order (the import's default table and calendar gave way), the form
    # not made, the page-only view last.
    assert [v["id"] for v in record.views] == [*want, nv.view_id(linked)]

    out = (await client.get(f"{API}/wiki/databases/{papers.id}")).json()
    assert [v["id"] for v in out["views"]] == want  # no page-only view among the tabs
    views = _by_name(out["views"])
    every = views["All papers"]
    assert every["type"] == "table" and every["sort"] == [
        {"prop_id": props["When"], "direction": "desc"}
    ]
    assert every["columns"][:3] == [
        {"prop_id": "title", "width": 240, "hidden": False},
        {"prop_id": props["Stage"], "width": None, "hidden": False},
        {"prop_id": props["Note"], "width": None, "hidden": True},
    ]
    assert every["filter"] == {
        "combinator": "and",
        "conditions": [{"prop_id": props["Done"], "op": "equals", "value": False}],
        "groups": [
            {
                "combinator": "or",
                "conditions": [
                    {"prop_id": props["Stage"], "op": "equals", "value": draft},
                    {
                        "prop_id": props["When"],
                        "op": "on_or_after",
                        "value": {"relative": "past_days", "n": 7},
                    },
                ],
            }
        ],
    }
    assert "source_hash" not in every and "saved_at" not in every
    assert views["Board"]["type"] == "board"
    assert views["Board"]["group_by"]["prop_id"] == props["Stage"]
    assert views["Calendar"]["date_prop_id"] == props["When"]
    assert (views["Gallery"]["cover"], views["Gallery"]["card_size"]) == ("page_cover", "large")
    # M231: a timeline (a table before), by its date, at its scale.
    plan = views["Plan"]
    assert (plan["type"], plan["date_prop_id"], plan["zoom"]) == (
        "timeline",
        props["When"],
        "quarter",
    )
    assert (plan["end_prop_id"], plan["arrows_by"]) == (None, None)
    ends = views["Ends" + nv.FILTER_MARK]
    assert ends["filter"] is None

    rows = await client.post(
        f"{API}/wiki/databases/{papers.id}/query", json={"view_id": every["id"]}
    )
    assert [r["title"] for r in rows.json()["rows"]] == ["Beta"]

    # The linked view on Guide: a page-only view of Papers, embedded in Guide's body.
    page_view = nv.view_id(linked)
    assert f"![Drafts](page:{papers.id}#view={page_view})" in guide.body
    asked = (await client.get(f"{API}/wiki/databases/{papers.id}?view={page_view}")).json()
    assert [v["id"] for v in asked["views"]] == [*want, page_view]
    shown = asked["views"][-1]
    assert shown["host_page_id"] == str(guide.id) and shown["type"] == "list"
    rows = await client.post(f"{API}/wiki/databases/{papers.id}/query", json={"view_id": page_view})
    assert sorted(r["title"] for r in rows.json()["rows"]) == ["Alpha", "Beta"]

    dropped = _dropped(run)
    for kind in ("view:form", "view_filter:op:ends_with", "view_linked:extra"):
        assert dropped[kind]["count"] == 1, kind
    assert "view:timeline" not in dropped  # M231
    assert dropped["view:form"]["examples"][0]["title"] == "Papers"
    assert dropped["view_linked:extra"]["examples"][0]["title"] == "Guide"
    refs = {
        (r.kind, r.source_id): (r.target_id, r.source_version)
        for r in (
            await db.execute(select(ImportRef).where(ImportRef.kind.in_(("view", "linked"))))
        ).scalars()
    }
    assert refs[("view", compact(ids["all"]))] == (papers.id, nv.view_id(ids["all"]))
    assert ("view", compact(ids["form"])) not in refs
    assert refs[("linked", compact(container))] == (papers.id, page_view)

    # Nothing changed in Notion: nothing is written or reported.
    version = record.schema_version
    again = await _sync(app, client)
    assert not any(k.startswith("view") for k in _dropped(again)), again["dropped"]
    assert (await _record(db, papers.id)).schema_version == version


async def test_notions_changes_taylis_changes_and_n14(
    app: FastAPI, db: AsyncSession, client: AsyncClient, as_user: Actor
) -> None:
    w = world()
    ids = _views(w.fake, w.papers)
    container, linked = _linked(w.fake, w.papers, w.guide)
    await _setup(app, db, client, as_user, w.fake)
    await _sync(app, client)
    papers = await _page(db, w.papers)
    base = f"{API}/wiki/databases/{papers.id}"
    out = (await client.get(base)).json()
    views = _by_name(out["views"])
    props = {p["name"]: p["id"] for p in out["properties"]}

    # In Taylis: the board gets a sort, the calendar goes, the lab adds a view of its own.
    board = {k: v for k, v in views["Board"].items() if k != "id"}
    board["sort"] = [{"prop_id": props["When"], "direction": "asc"}]
    assert (await client.put(f"{base}/views/{views['Board']['id']}", json=board)).status_code == 200
    calendar = views["Calendar"]["id"]
    assert (await client.delete(f"{base}/views/{calendar}")).status_code == 200
    mine = await client.put(f"{base}/views/mine1", json={"name": "Mine", "type": "list"})
    assert mine.status_code == 200
    # A re-save that changes nothing keeps the view the sync's.
    plan = {k: v for k, v in views["Plan"].items() if k != "id"}
    assert (await client.put(f"{base}/views/{views['Plan']['id']}", json=plan)).status_code == 200

    # In Notion: All papers renamed, the board's groups changed, the plan and the linked view too.
    for view in w.fake.views[w.papers]:
        if view["id"] == ids["all"]:
            view["name"] = "Everything"
        elif view["id"] == ids["board"]:
            view["configuration"]["group_by"]["hide_empty_groups"] = True
        elif view["id"] == ids["timeline"]:
            view["name"] = "Roadmap"
        elif view["id"] == linked:
            view["name"] = "Drafts only"
    run = await _sync(app, client)
    assert run["status"] == "done"
    out = (await client.get(base)).json()
    names = [v["name"] for v in out["views"]]
    assert names == ["Everything", "Board", "Gallery", "Roadmap", "Ends" + nv.FILTER_MARK, "Mine"]
    shown = _by_name(out["views"])
    assert shown["Board"]["sort"] == [{"prop_id": props["When"], "direction": "asc"}]
    assert shown["Board"]["group_by"]["hide_empty"] is False  # Taylis' version stays
    assert _dropped(run)["views_edited"]["count"] == 1
    assert _dropped(run)["views_edited"]["examples"][0]["title"] == "Papers"
    page_view = (await client.get(f"{base}?view={nv.view_id(linked)}")).json()["views"][-1]
    assert page_view["name"] == "Drafts only"

    # N14 on the database: Notion's views win (the board's change and the deleted calendar).
    done = await client.post(f"{SYNC}/overwrite", json={"page_id": str(papers.id)})
    assert done.status_code == 200, done.text
    shown = _by_name((await client.get(base)).json()["views"])
    assert shown["Board"]["sort"] == [] and shown["Board"]["group_by"]["hide_empty"] is True
    assert "Calendar" in shown and "Mine" in shown

    # Notion does not answer for views (an older API, a capability): noted, nothing changes.
    w.fake.fail["/v1/views"] = [400]
    before = (await _record(db, papers.id)).views
    quiet = await _sync(app, client)
    assert _dropped(quiet)["views_unreadable"]["count"] == 0
    assert (await _record(db, papers.id)).views == before
    guide = await _page(db, w.guide)
    assert f"#view={nv.view_id(linked)})" in guide.body
    assert container
