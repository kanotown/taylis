"""M212 / N14 (docs/NOTION_SYNC.md): the scheduled one-way sync from the Notion API into the Docs,
against a fake Notion (tests/notion_fake.py; nothing reaches Notion).

Covered: the first run (tree, blocks, databases with each property type, relations, people by
email, files), N6 (only what changed is read again; files are not fetched again), the merge rules
shared with the zip import (new / unchanged / changed / edited in Taylis / in Taylis' trash / gone
from Notion), pages imported from a zip updated by the sync, files over the limit, Retry-After,
401 and the notice after three failures, the 30-minute cap and its continuation, the schedule and
the lease, the API (administrators only) and 「Notion の内容で上書き」 (N14).
"""

import io
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from PIL import Image
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.ids import uuid7
from app.core.time import utcnow
from app.modules.attachments.models import Attachment
from app.modules.audit.models import AuditLog
from app.modules.emoji.models import CustomEmoji
from app.modules.importer import notion_sync
from app.modules.importer import notion_sync_service as service
from app.modules.importer.models import ImportRef, NotionSync, NotionSyncRun
from app.modules.importer.notion_import import Options, import_notion
from app.modules.importer.notion_sync import stamp
from app.modules.messages.models import Message
from app.modules.provider_keys.checks import HttpChecker
from app.modules.users.models import User
from app.modules.wiki import access
from app.modules.wiki.models import WikiDatabase, WikiPage, WikiPageRevision
from tests.helpers import make_user
from tests.notion_fake import (
    FILES,
    TOKEN,
    FakeNotion,
    block,
    compact,
    file_block,
    mention_page,
    mention_user,
    nid,
    para,
    rt,
)
from tests.wiki_helpers import API, key, save

SYNC = f"{API}/admin/wiki/notion-sync"
TOKYO = ZoneInfo("Asia/Tokyo")
Actor = Callable[[User], None]


def _png(width: int = 30, height: int = 20) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), (10, 120, 200)).save(buffer, "PNG")
    return buffer.getvalue()


@dataclass
class World:
    fake: FakeNotion
    home: str
    guide: str
    sub: str
    papers: str
    people: str
    alpha: str
    beta: str
    gamma: str
    ann: str
    bob: str
    taro: str


def world() -> World:
    """Home / Guide (a picture, a PDF, Sub in a column) and two related databases."""
    fake = FakeNotion()
    taro = fake.add_user("Taro Yamada", "taro@lab.example")
    visitor = fake.add_user("Visitor", "visitor@elsewhere.example")
    home, guide, sub, papers, people = nid(), nid(), nid(), nid(), nid()
    alpha, beta, gamma, ann, bob = nid(), nid(), nid(), nid(), nid()
    column = nid()
    fake.files[f"{FILES}/s3/img-1/diagram.png"] = _png()
    fake.files[f"{FILES}/s3/pdf-1/spec.pdf"] = b"%PDF-1.4\n%fake\n"
    fake.files[f"{FILES}/s3/csv-1/data.csv"] = b"a,b\n1,2\n"
    fake.add_page(
        "Home",
        page_id=home,
        blocks=[
            para("Intro with ", mention_page(guide, "guide"), " inline."),
            block(
                "callout",
                rich_text=[rt("Remember "), rt("this", bold=True)],
                icon={"type": "emoji", "emoji": "💡"},
            ),
            block("child_page", id=guide, title="Guide"),
            block("child_database", id=papers, title="Papers"),
            block("child_database", id=people, title="People"),
            para(
                "Ask ", mention_user(taro, "Taro Yamada"), " and ", mention_user(visitor, "Visitor")
            ),
            block("toggle", rich_text=[rt("More")], children=[para("hidden text")]),
        ],
    )
    fake.add_page(
        "Guide",
        page_id=guide,
        parent={"type": "page_id", "page_id": home},
        blocks=[
            file_block("image", f"{FILES}/s3/img-1/diagram.png?X-Amz-Signature=1"),
            file_block("pdf", f"{FILES}/s3/pdf-1/spec.pdf?X-Amz-Signature=1", name="spec.pdf"),
            block(
                "column_list",
                children=[
                    block("column", id=column, children=[block("child_page", id=sub, title="Sub")])
                ],
            ),
            block("equation", expression="E = mc^2"),
        ],
    )
    fake.add_page(
        "Sub",
        page_id=sub,
        parent={"type": "block_id", "block_id": column},
        blocks=[para("Back to ", mention_page(home, "Home"))],
    )
    under_home = {"type": "page_id", "page_id": home}
    fake.add_database(
        "Papers",
        {
            "Done": {"id": "done", "type": "checkbox", "checkbox": {}},
            "Count": {"id": "cnt", "type": "number", "number": {"format": "number_with_commas"}},
            "Ratio": {"id": "rat", "type": "number", "number": {"format": "percent"}},
            "Stage": {
                "id": "stg",
                "type": "status",
                "status": {
                    "options": [
                        {"id": "s1", "name": "draft", "color": "yellow"},
                        {"id": "s2", "name": "done", "color": "green"},
                    ],
                    # M229: Notion's groups (by name; the second one by its place).
                    "groups": [
                        {"id": "g1", "name": "To-do", "option_ids": ["s1"]},
                        {"id": "g2", "name": "作業中", "option_ids": []},
                        {"id": "g3", "name": "Complete", "option_ids": ["s2"]},
                    ],
                },
            },
            # M229: a rollup over a synced relation is a rollup; one with a function the Docs
            # do not have stays its values.
            "Author count": {
                "id": "ac",
                "type": "rollup",
                "rollup": {
                    "relation_property_name": "Authors",
                    "rollup_property_name": "Name",
                    "function": "count",
                },
            },
            "Author share": {
                "id": "as",
                "type": "rollup",
                "rollup": {
                    "relation_property_name": "Authors",
                    "rollup_property_name": "Name",
                    "function": "percent_per_group",
                },
            },
            "Tags": {
                "id": "tag",
                "type": "multi_select",
                "multi_select": {
                    "options": [{"name": "ml", "color": "blue"}, {"name": "vision", "color": "red"}]
                },
            },
            "When": {"id": "whn", "type": "date", "date": {}},
            "Owner": {"id": "own", "type": "people", "people": {}},
            "Link": {"id": "lnk", "type": "url", "url": {}},
            "Mail": {"id": "eml", "type": "email", "email": {}},
            "Note": {"id": "nte", "type": "rich_text", "rich_text": {}},
            "Score": {"id": "scr", "type": "formula", "formula": {"expression": "1+2"}},
            "Created": {"id": "crt", "type": "created_time", "created_time": {}},
            "Key": {"id": "key", "type": "unique_id", "unique_id": {"prefix": "P"}},
            "Files": {"id": "fls", "type": "files", "files": {}},
            "Authors": {
                "id": "aut",
                "type": "relation",
                "relation": {
                    "database_id": people,
                    "type": "dual_property",
                    "dual_property": {
                        "synced_property_id": "pap",
                        "synced_property_name": "Papers",
                    },
                },
            },
            "Press": {"id": "btn", "type": "button", "button": {}},
        },
        parent=under_home,
        database_id=papers,
    )
    fake.add_database(
        "People",
        {
            "Papers": {
                "id": "pap",
                "type": "relation",
                "relation": {
                    "database_id": papers,
                    "type": "dual_property",
                    "dual_property": {
                        "synced_property_id": "aut",
                        "synced_property_name": "Authors",
                    },
                },
            }
        },
        parent=under_home,
        database_id=people,
    )
    fake.add_row(
        papers,
        "Alpha",
        {
            "Done": True,
            "Count": 1200,
            "Ratio": 0.5,
            "Stage": {"id": "s1", "name": "draft"},
            "Tags": [{"name": "ml"}, {"name": "vision"}],
            "When": {"start": "2026-10-07T10:00:00.000+09:00", "end": None},
            "Owner": [{"object": "user", "id": taro}],
            "Link": "https://example.com/a",
            "Mail": "a@example.com",
            "Note": [rt("first one")],
            "Score": {"type": "number", "number": 3},
            "Author count": {"type": "number", "number": 1, "function": "count"},
            "Author share": {"type": "number", "number": 0.5, "function": "percent_per_group"},
            "Created": "2026-10-01T04:40:00.000Z",
            "Key": {"prefix": "P", "number": 1},
            "Files": [
                {
                    "name": "data.csv",
                    "type": "file",
                    "file": {"url": f"{FILES}/s3/csv-1/data.csv?s=1"},
                }
            ],
            "Authors": [{"id": ann}],
        },
        [para("Alpha's notes.")],
        row_id=alpha,
    )
    fake.add_row(
        papers,
        "Beta",
        {
            "Done": False,
            "When": {"start": "2026-10-07", "end": "2026-10-09"},
            "Stage": {"name": "draft"},
        },
        row_id=beta,
    )
    fake.add_row(
        papers,
        "Gamma",
        {"Stage": {"name": "done"}, "Authors": [{"id": ann}, {"id": bob}]},
        [para("See ", mention_page(alpha, "Alpha"), ".")],
        row_id=gamma,
    )
    fake.add_row(people, "Ann", {"Papers": [{"id": alpha}, {"id": gamma}]}, row_id=ann)
    fake.add_row(people, "Bob", {"Papers": [{"id": gamma}]}, row_id=bob)
    return World(fake, home, guide, sub, papers, people, alpha, beta, gamma, ann, bob, taro)


async def _no_sleep(_: float) -> None:
    return None


async def _setup(
    app: FastAPI, db: AsyncSession, client: AsyncClient, as_user: Actor, fake: FakeNotion
) -> dict[str, User]:
    admin = await make_user(db, "admin", role="admin")
    admin.email = "admin@lab.example"
    taro = await make_user(db, "taro")
    taro.email = "taro@lab.example"
    taro.display_name = "Taro Yamada"
    member = await make_user(db, "member")
    await db.commit()
    as_user(admin)
    response = await client.put(f"{API}/admin/ai/keys/notion", json={"key": TOKEN})
    assert response.status_code == 200, response.text
    runtime: service.NotionSyncRuntime = app.state.notion_sync
    runtime.transport = fake.transport()
    runtime.sleep = _no_sleep
    return {"admin": admin, "taro": taro, "member": member}


async def _sync(app: FastAPI, client: AsyncClient) -> dict[str, Any]:
    started = await client.post(f"{SYNC}/run")
    assert started.status_code == 202, started.text
    assert started.json()["status"] == "running"
    done = await service.process_due(
        app.state.db,
        app.state.provider_keys,
        app.state.blobs,
        app.state.settings,
        app.state.notion_sync,
    )
    assert done == 1
    runs = (await client.get(f"{SYNC}/runs")).json()
    run: dict[str, Any] = runs[0]
    assert run["id"] == started.json()["id"]
    return run


async def _page(db: AsyncSession, notion_id: str) -> WikiPage:
    target = await db.scalar(
        select(ImportRef.target_id).where(
            ImportRef.source == "notion",
            ImportRef.kind == "page",
            ImportRef.source_id == compact(notion_id),
        )
    )
    assert target is not None, notion_id
    page = await db.get(WikiPage, target, populate_existing=True)
    assert page is not None
    return page


async def _count(db: AsyncSession, model: Any) -> int:
    return int(await db.scalar(select(func.count()).select_from(model)) or 0)


def _results(run: dict[str, Any]) -> dict[str, str]:
    return {i["title"]: i["result"] for i in run["items"] if i["kind"] != "file"}


# --- the first run -------------------------------------------------------------------------------


async def test_first_run_writes_the_tree_databases_people_and_files(
    app: FastAPI, db: AsyncSession, client: AsyncClient, as_user: Actor
) -> None:
    w = world()
    people = await _setup(app, db, client, as_user, w.fake)
    run = await _sync(app, client)
    assert run["status"] == "done" and run["error"] is None and not run["incomplete"], run
    assert run["added"] == 10 and run["updated"] == 0 and run["failed"] == 0
    assert set(_results(run).values()) == {"added"}

    home, guide, sub = (await _page(db, w.home), await _page(db, w.guide), await _page(db, w.sub))
    papers, people_db = await _page(db, w.papers), await _page(db, w.people)
    assert home.parent_id is None and guide.parent_id == home.id
    assert sub.parent_id == guide.id  # its parent was a column block of Guide
    assert papers.kind == "database" and papers.parent_id == home.id
    # siblings in the order Home's body has them
    assert guide.position < papers.position < people_db.position

    assert f"Intro with [guide](page:{guide.id}) inline." in home.body
    assert "::: callout 💡\nRemember **this**\n:::" in home.body
    assert "::: toggle More\nhidden text\n:::" in home.body
    assert f"Ask <@{people['taro'].id}> and @Visitor" in home.body  # by email; else the name
    assert f"[Papers](page:{papers.id})" in home.body
    assert f"Back to [Home](page:{home.id})" in sub.body
    files = {
        a.filename: a
        for a in (
            await db.execute(select(Attachment).where(Attachment.page_id == guide.id))
        ).scalars()
    }
    assert set(files) == {"diagram.png", "spec.pdf"}
    assert files["diagram.png"].thumbnail_key is not None
    assert f"![](attachment:{files['diagram.png'].id})" in guide.body
    assert f"[spec.pdf](attachment:{files['spec.pdf'].id})" in guide.body
    assert f"[Sub](page:{sub.id})" in guide.body and "$$\nE = mc^2\n$$" in guide.body

    record = await db.get(WikiDatabase, papers.id)
    assert record is not None
    props = {p["name"]: p for p in record.schema_doc["properties"]}
    assert {n: p["type"] for n, p in props.items()} == {
        "Name": "title",
        "Done": "checkbox",
        "Count": "number",
        "Ratio": "number",
        "Stage": "select",
        "Tags": "multi_select",
        "When": "date",
        "Owner": "person",
        "Link": "url",
        "Mail": "text",
        "Note": "text",
        "Score": "number",
        "Author count": "rollup",
        "Author share": "number",
        "Created": "date",
        "Key": "unique_id",
        "Files": "files",
        "Authors": "relation",
    }  # no button
    assert props["Ratio"]["number_format"] == "percent"
    assert [o["name"] for o in props["Stage"]["options"]] == ["draft", "done"]
    # M229: a status with its groups, a unique ID with Notion's prefix and numbers, a rollup.
    assert props["Stage"]["status"] is True
    assert [o["group"] for o in props["Stage"]["options"]] == ["todo", "done"]
    assert props["Key"]["unique_id"] == {"prefix": "P", "next": 2}
    assert [o["color"] for o in props["Tags"]["options"]] == ["blue", "red"]
    alpha = await _page(db, w.alpha)
    values = alpha.props or {}

    def option(name: str, prop: str) -> str:
        return str(next(o["id"] for o in props[prop]["options"] if o["name"] == name))

    assert values[props["Done"]["id"]] is True
    assert values[props["Count"]["id"]] == 1200
    assert values[props["Ratio"]["id"]] == 0.5
    assert values[props["Stage"]["id"]] == option("draft", "Stage")
    assert values[props["Tags"]["id"]] == [option("ml", "Tags"), option("vision", "Tags")]
    assert values[props["When"]["id"]] == {
        "start": "2026-10-07T10:00:00+09:00",
        "end": None,
        "time": True,
    }
    assert values[props["Owner"]["id"]] == [str(people["taro"].id)]
    assert values[props["Link"]["id"]] == "https://example.com/a"
    assert values[props["Mail"]["id"]] == "a@example.com"
    assert values[props["Note"]["id"]] == "first one"
    assert values[props["Score"]["id"]] == 3
    assert values[props["Created"]["id"]]["start"] == "2026-10-01T13:40:00+09:00"
    assert values[props["Key"]["id"]] == 1
    assert values[props["Author share"]["id"]] == 0.5
    assert props["Author count"]["id"] not in values  # worked out at every read
    csv = await db.scalar(select(Attachment).where(Attachment.page_id == alpha.id))
    assert csv is not None and csv.filename == "data.csv"
    # M229: the row's files cell (no longer a link at the end of its body).
    assert values[props["Files"]["id"]] == [str(csv.id)]
    assert alpha.body == "Alpha's notes.\n"
    beta = await _page(db, w.beta)
    assert (beta.props or {})[props["When"]["id"]] == {
        "start": "2026-10-07",
        "end": "2026-10-09",
        "time": False,
    }
    gamma = await _page(db, w.gamma)
    assert gamma.body == f"See [Alpha](page:{alpha.id}).\n"

    # two-way: Papers.Authors is the primary side, People.Papers its reverse
    people_record = await db.get(WikiDatabase, people_db.id)
    assert people_record is not None
    reverse = next(p for p in people_record.schema_doc["properties"] if p["name"] == "Papers")
    assert reverse["relation"]["primary"] is False
    assert reverse["relation"]["pair_id"] == props["Authors"]["id"]
    links = (await db.execute(text("SELECT src_page_id, dst_page_id FROM wiki_relations"))).all()
    ann, bob = await _page(db, w.ann), await _page(db, w.bob)
    assert sorted(links) == sorted([(alpha.id, ann.id), (gamma.id, ann.id), (gamma.id, bob.id)])

    head = await db.get(WikiPageRevision, home.head_rev_id)
    assert head is not None and head.kind == "import" and head.author_id == people["admin"].id
    versions = {
        r.source_id: r.source_version
        for r in (await db.execute(select(ImportRef).where(ImportRef.kind == "page"))).scalars()
    }
    assert versions[compact(w.home)] == stamp(w.fake.pages[w.home]["last_edited_time"])
    assert all(versions.values())
    audit = (
        await db.execute(select(AuditLog).where(AuditLog.action == "wiki.notion_synced"))
    ).scalar_one()
    assert audit.details["added"] == 10 and audit.details["status"] == "done"
    assert (await access.verify(db)) == []
    # the workspace's name the run read
    assert (await client.get(SYNC)).json()["workspace_name"] == "Kano Lab"


async def test_only_what_changed_is_read_again(
    app: FastAPI, db: AsyncSession, client: AsyncClient, as_user: Actor
) -> None:
    w = world()
    await _setup(app, db, client, as_user, w.fake)
    await _sync(app, client)
    revisions, files = await _count(db, WikiPageRevision), await _count(db, Attachment)
    children = w.fake.count("/children")
    downloads = sum(1 for r in w.fake.requests if r.url.host == "files.notion-test.example")

    again = await _sync(app, client)
    assert again["added"] == again["updated"] == again["skipped_edited"] == 0
    assert again["items"] == []
    assert w.fake.count("/children") == children  # no page's blocks were read
    assert (await _count(db, WikiPageRevision), await _count(db, Attachment)) == (revisions, files)

    # Guide changes in Notion (the same picture, a new line); Beta's values change.
    blocks = [b for b in w.fake.children[w.guide] if b["type"] == "image"]
    w.fake.set_blocks(w.guide, [*blocks, para("New line.")])
    w.fake.pages[w.beta]["properties"]["Done"]["checkbox"] = True
    w.fake.touch(w.beta)
    third = await _sync(app, client)
    assert _results(third) == {"Guide": "updated", "Beta": "updated"}
    assert w.fake.count("/children") == children + 2  # Guide's and Beta's only
    after = sum(1 for r in w.fake.requests if r.url.host == "files.notion-test.example")
    assert after == downloads  # the same picture is not fetched again
    guide = await _page(db, w.guide)
    assert guide.body.endswith("New line.\n") and "spec.pdf" not in guide.body
    head = await db.get(WikiPageRevision, guide.head_rev_id)
    assert head is not None and head.kind == "import" and head.version == 2
    beta = await _page(db, w.beta)
    papers = await db.get(WikiDatabase, (await _page(db, w.papers)).id)
    assert papers is not None
    done = next(p["id"] for p in papers.schema_doc["properties"] if p["name"] == "Done")
    assert (beta.props or {})[done] is True


async def test_merge_rules_edited_trashed_gone_and_new(
    app: FastAPI, db: AsyncSession, client: AsyncClient, as_user: Actor
) -> None:
    w = world()
    people = await _setup(app, db, client, as_user, w.fake)
    await _sync(app, client)
    guide, sub, beta = await _page(db, w.guide), await _page(db, w.sub), await _page(db, w.beta)

    # Taylis: Guide edited, Sub to the trash
    page = (await client.get(f"{API}/wiki/pages/{guide.id}")).json()
    assert (await save(client, page, page["body"] + "\nMy addition.\n")).status_code == 200
    assert (await client.delete(f"{API}/wiki/pages/{sub.id}")).status_code in (200, 204)
    # Notion: both changed, Beta to the trash, a new page under Home
    w.fake.set_blocks(w.guide, [para("Rewritten in Notion.")])
    w.fake.set_blocks(w.sub, [para("Sub changed.")])
    w.fake.pages[w.beta]["in_trash"] = True
    fresh = w.fake.add_page(
        "New", parent={"type": "page_id", "page_id": w.home}, blocks=[para("x")]
    )

    run = await _sync(app, client)
    results = _results(run)
    assert results["Guide"] == "skipped_edited" and results["Sub"] == "skipped_trashed"
    assert results["New"] == "added"
    gone = next(i for i in run["items"] if i["result"] == "deleted_in_notion")
    assert gone["notion_id"] == compact(w.beta) and gone["reason"] == "in_notion_trash"
    assert gone["page_id"] == str(beta.id)
    assert run["skipped_edited"] == 1 and run["deleted_in_notion"] == 1
    guide = await _page(db, w.guide)
    assert "My addition." in guide.body and "Rewritten" not in guide.body
    assert (await _page(db, w.sub)).deleted_at is not None  # not made again
    assert (await _page(db, w.beta)).deleted_at is None  # never deleted in Taylis (N10)
    assert (await _page(db, fresh)).parent_id == (await _page(db, w.home)).id

    # Reported once: nothing changed since, nothing is listed again.
    again = await _sync(app, client)
    assert again["items"] == []
    assert people["admin"] is not None


async def test_pages_imported_from_a_zip_are_updated_by_the_sync(
    app: FastAPI, db: AsyncSession, client: AsyncClient, as_user: Actor, tmp_path: Path
) -> None:
    fake = FakeNotion()
    await _setup(app, db, client, as_user, fake)
    home, guide = nid(), nid()
    picture = _png()
    export = tmp_path / "export.zip"
    with zipfile.ZipFile(export, "w") as zf:
        zf.writestr(
            f"Home {compact(home)}.md",
            "# Home\n\nIntro.\n\n[Guide](Home/Guide%20" + compact(guide) + ".md)\n",
        )
        zf.writestr(f"Home/Guide {compact(guide)}.md", "# Guide\n\n![](Guide/diagram.png)\n")
        zf.writestr("Home/Guide/diagram.png", picture)
    await import_notion(
        db,
        export,
        actor_username="admin",
        blobs=app.state.blobs,
        settings=app.state.settings,
        options=Options(),
        dry_run=False,
    )
    pages, files = await _count(db, WikiPage), await _count(db, Attachment)
    zipped_guide = await _page(db, guide)

    fake.files[f"{FILES}/s3/img-9/diagram.png"] = picture
    fake.add_page(
        "Home",
        page_id=home,
        blocks=[para("Intro, now longer."), block("child_page", id=guide, title="Guide")],
    )
    fake.add_page(
        "Guide",
        page_id=guide,
        parent={"type": "page_id", "page_id": home},
        blocks=[file_block("image", f"{FILES}/s3/img-9/diagram.png?sig=2")],
    )
    run = await _sync(app, client)
    assert run["added"] == 0, run
    assert _results(run) == {"Home": "updated"}
    assert (await _count(db, WikiPage), await _count(db, Attachment)) == (pages, files)
    home_page = await _page(db, home)
    assert home_page.body.startswith("Intro, now longer.")
    head = await db.get(WikiPageRevision, home_page.head_rev_id)
    assert head is not None and head.kind == "import" and head.version == 2
    # The picture the zip brought is the same file: used again, not stored twice.
    guide_page = await _page(db, guide)
    assert guide_page.id == zipped_guide.id and guide_page.body == zipped_guide.body


async def test_files_too_large_or_not_fetched_are_reported(
    app: FastAPI, db: AsyncSession, client: AsyncClient, as_user: Actor
) -> None:
    fake = FakeNotion()
    await _setup(app, db, client, as_user, fake)
    fake.files[f"{FILES}/s3/big/huge.bin"] = b"x" * (app.state.settings.attachment_max_bytes + 1)
    fake.add_page(
        "Files",
        blocks=[
            file_block("file", f"{FILES}/s3/big/huge.bin?s=1", name="huge.bin"),
            file_block("file", f"{FILES}/s3/none/missing.pdf?s=1", name="missing.pdf"),
        ],
    )
    run = await _sync(app, client)
    failed = [(i["title"], i["reason"]) for i in run["items"] if i["result"] == "failed"]
    assert failed == [("huge.bin", "too_large"), ("missing.pdf", "fetch_failed:http_403")]
    assert run["failed"] == 2 and run["added"] == 1
    page = await db.scalar(select(WikiPage).where(WikiPage.title == "Files"))
    assert page is not None and page.body == "huge.bin\n\nmissing.pdf\n"
    assert await _count(db, Attachment) == 0


async def test_retry_after_is_honoured_within_a_run(
    app: FastAPI, db: AsyncSession, client: AsyncClient, as_user: Actor
) -> None:
    fake = FakeNotion()
    await _setup(app, db, client, as_user, fake)
    fake.add_page("Only", blocks=[para("x")])
    slept: list[float] = []

    async def sleep(seconds: float) -> None:
        slept.append(seconds)

    app.state.notion_sync.sleep = sleep
    fake.fail["/v1/search"] = [429, 429]
    fake.retry_after = "3"
    run = await _sync(app, client)
    assert run["status"] == "done" and run["added"] == 1
    assert slept.count(3.0) >= 1 or sum(slept) >= 6.0


async def test_401_fails_the_run_and_the_third_failure_tells_the_admins(
    app: FastAPI, db: AsyncSession, client: AsyncClient, as_user: Actor
) -> None:
    fake = FakeNotion()
    await _setup(app, db, client, as_user, fake)
    fake.unauthorized = True
    for n in range(1, 4):
        run = await _sync(app, client)
        assert run["status"] == "failed" and run["error"] == "notion_unauthorized"
        assert (await client.get(SYNC)).json()["failures"] == n
    notices = (
        (await db.execute(select(Message).where(Message.body.contains("Notion からの同期が 3 回"))))
        .scalars()
        .all()
    )
    assert len(notices) == 1  # one administrator
    fake.unauthorized = False
    fake.add_page("Back", blocks=[])
    assert (await _sync(app, client))["status"] == "done"
    assert (await client.get(SYNC)).json()["failures"] == 0


async def test_the_cap_stops_reading_and_the_next_run_goes_on(
    app: FastAPI, db: AsyncSession, client: AsyncClient, as_user: Actor
) -> None:
    w = world()
    await _setup(app, db, client, as_user, w.fake)
    runtime: service.NotionSyncRuntime = app.state.notion_sync
    runtime.cap_seconds = -1  # past the deadline before the first page is read
    cut = await _sync(app, client)
    assert cut["status"] == "done" and cut["incomplete"] is True
    assert cut["added"] == 0 and await _count(db, WikiPage) == 0
    settings = (await client.get(SYNC)).json()
    from datetime import datetime

    soon = datetime.fromisoformat(settings["next_run_at"])
    assert soon <= utcnow() + service.CONTINUE_AFTER + timedelta(seconds=5)

    runtime.cap_seconds = service.CAP_SECONDS
    rest = await _sync(app, client)
    assert rest["incomplete"] is False and rest["added"] == 10


# --- schedule, lease, API ------------------------------------------------------------------------


async def test_schedule_lease_and_one_run_at_a_time(
    app: FastAPI, db: AsyncSession, client: AsyncClient, as_user: Actor
) -> None:
    from datetime import datetime

    fake = FakeNotion()
    await _setup(app, db, client, as_user, fake)
    fake.add_page("P", blocks=[])
    first = await client.get(SYNC)
    assert first.json()["schedule"] == {"kind": "daily", "time": "04:00"}
    nxt = datetime.fromisoformat(first.json()["next_run_at"]).astimezone(TOKYO)
    assert (nxt.hour, nxt.minute) == (4, 0) and utcnow() < nxt <= utcnow() + timedelta(days=1)

    hourly = await client.put(SYNC, json={"schedule": {"kind": "hourly"}})
    assert hourly.status_code == 200 and hourly.json()["schedule"] == {
        "kind": "hourly",
        "time": None,
    }
    nxt = datetime.fromisoformat(hourly.json()["next_run_at"])
    assert nxt.minute == 0 and utcnow() < nxt <= utcnow() + timedelta(hours=1)
    daily = await client.put(SYNC, json={"schedule": {"kind": "daily", "time": "22:30"}})
    nxt = datetime.fromisoformat(daily.json()["next_run_at"]).astimezone(TOKYO)
    assert (nxt.hour, nxt.minute) == (22, 30)
    off = await client.put(SYNC, json={"schedule": {"kind": "off"}})
    assert off.json()["next_run_at"] is None
    for bad in (
        {"kind": "daily"},
        {"kind": "daily", "time": "25:00"},
        {"kind": "off", "time": "04:00"},
    ):
        assert (await client.put(SYNC, json={"schedule": bad})).status_code == 422

    # 「今すぐ同期」 twice: one at a time
    assert (await client.post(f"{SYNC}/run")).status_code == 202
    second = await client.post(f"{SYNC}/run")
    assert second.status_code == 409 and second.json()["error"]["code"] == "notion_sync_running"
    assert (await client.get(SYNC)).json()["running"] is True
    # an overwrite holds the lock: the loop gives the run back and does not spin
    async with service.exclusive(app.state.db) as got:
        assert got
        assert (
            await service.process_due(
                app.state.db,
                app.state.provider_keys,
                app.state.blobs,
                app.state.settings,
                app.state.notion_sync,
            )
            == 0
        )
    assert (
        await service.process_due(
            app.state.db,
            app.state.provider_keys,
            app.state.blobs,
            app.state.settings,
            app.state.notion_sync,
        )
        == 1
    )
    assert (await client.get(SYNC)).json()["last_run"]["status"] == "done"

    # the schedule's time has come: the loop writes a run and carries it out
    await client.put(SYNC, json={"schedule": {"kind": "daily", "time": "04:00"}})
    await db.execute(update(NotionSync).values(next_run_at=utcnow() - timedelta(minutes=1)))
    await db.commit()
    assert (
        await service.process_due(
            app.state.db,
            app.state.provider_keys,
            app.state.blobs,
            app.state.settings,
            app.state.notion_sync,
        )
        == 1
    )
    latest = (await client.get(f"{SYNC}/runs")).json()[0]
    assert latest["trigger"] == "schedule" and latest["status"] == "done"
    assert datetime.fromisoformat((await client.get(SYNC)).json()["next_run_at"]) > utcnow()

    # a run whose lease ran out (its process died) is closed as failed
    stale = NotionSyncRun(
        trigger="manual", status="running", locked_until=utcnow() - timedelta(minutes=1), items=[]
    )
    db.add(stale)
    await db.commit()
    await service.process_due(
        app.state.db,
        app.state.provider_keys,
        app.state.blobs,
        app.state.settings,
        app.state.notion_sync,
    )
    await db.refresh(stale)
    assert stale.status == "failed" and stale.error == "notion_sync_interrupted"


async def test_api_is_for_administrators_and_says_what_is_missing(
    app: FastAPI, db: AsyncSession, client: AsyncClient, as_user: Actor
) -> None:
    fake = FakeNotion()
    people = await _setup(app, db, client, as_user, fake)
    as_user(people["member"])
    for method, path, body in (
        ("GET", SYNC, None),
        ("PUT", SYNC, {"root_access": "private"}),
        ("POST", f"{SYNC}/run", None),
        ("GET", f"{SYNC}/runs", None),
        ("POST", f"{SYNC}/overwrite", {"page_id": "0190a2b4-0000-7000-8000-000000000001"}),
    ):
        response = await client.request(method, path, json=body)
        assert response.status_code == 403, (path, response.text)
        assert response.json()["error"]["code"] == "admin_required"
    as_user(people["admin"])

    status = (await client.get(SYNC)).json()
    assert status["configured"] is True and status["can_store"] is True
    assert status["token"]["provider"] == "notion" and status["token"]["hint"] == TOKEN[-4:]
    assert TOKEN not in str(status)
    assert status["root_access"] == "workspace-edit" and status["parent_page_id"] is None

    # the place: a page the administrator can edit, not a database
    page = (
        await client.post(
            f"{API}/wiki/pages",
            json={"client_save_id": key(), "title": "Notion", "body": "", "access": "workspace"},
        )
    ).json()
    placed = await client.put(SYNC, json={"parent_page_id": page["id"], "root_access": "private"})
    assert placed.status_code == 200
    assert placed.json()["parent_title"] == "Notion" and placed.json()["root_access"] == "private"
    database = (
        await client.post(
            f"{API}/wiki/pages",
            json={
                "client_save_id": key(),
                "title": "DB",
                "body": "",
                "access": "workspace",
                "kind": "database",
            },
        )
    ).json()
    wrong = await client.put(SYNC, json={"parent_page_id": database["id"]})
    assert (
        wrong.status_code == 400 and wrong.json()["error"]["code"] == "notion_sync_invalid_parent"
    )
    missing = await client.put(
        SYNC, json={"parent_page_id": "0190a2b4-0000-7000-8000-000000000009"}
    )
    assert missing.status_code == 404
    # the synced top pages go under it, with the parent's sharing
    fake.add_page("Top", blocks=[])
    await _sync(app, client)
    top = await db.scalar(select(WikiPage).where(WikiPage.title == "Top"))
    assert top is not None and str(top.parent_id) == page["id"]
    back = await client.put(SYNC, json={"parent_page_id": None})
    assert back.json()["parent_page_id"] is None

    # no token: nothing to run
    assert (await client.delete(f"{API}/admin/ai/keys/notion")).status_code == 200
    assert (await client.get(SYNC)).json()["configured"] is False
    refused = await client.post(f"{SYNC}/run")
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "notion_sync_not_configured"

    # the last 20 runs are kept
    for _ in range(22):
        db.add(NotionSyncRun(trigger="manual", status="done", items=[]))
    await db.commit()
    await client.put(f"{API}/admin/ai/keys/notion", json={"key": TOKEN})
    await _sync(app, client)
    assert len((await client.get(f"{SYNC}/runs")).json()) == 20
    assert await _count(db, NotionSyncRun) == 20


async def test_the_token_check_reads_the_workspace_and_the_shared_pages(
    app: FastAPI, db: AsyncSession, client: AsyncClient, as_user: Actor
) -> None:
    fake = FakeNotion()
    await _setup(app, db, client, as_user, fake)
    for n in range(3):
        fake.add_page(f"Shared {n}", blocks=[])
    database, _ = fake.add_database("Table", {})
    fake.add_row(database, "A row", {})  # rows are not counted
    app.state.provider_key_checker = HttpChecker(transport=fake.transport())
    wrong = await client.put(f"{API}/admin/ai/keys/notion", json={"key": "sk-" + "x" * 30})
    assert wrong.status_code == 400 and wrong.json()["error"]["details"]["reason"] == "prefix"
    checked = await client.post(f"{API}/admin/ai/keys/notion/check")
    assert checked.status_code == 200 and checked.json()["last_check_ok"] is True
    status = (await client.get(SYNC)).json()
    assert status["workspace_name"] == "Kano Lab" and status["shared_count"] == 4
    assert status["shared_more"] is False and status["checked_at"] is not None
    assert [r.url.path for r in fake.requests[-2:]] == ["/v1/users/me", "/v1/search"]
    # a new token: what the old one's check said is forgotten
    assert (
        await client.put(f"{API}/admin/ai/keys/notion", json={"key": "secret_" + "y" * 40})
    ).status_code == 200
    assert (await client.get(SYNC)).json()["workspace_name"] is None
    fake.unauthorized = True
    failed = await client.post(f"{API}/admin/ai/keys/notion/check")
    assert failed.json()["last_check_error"] == "invalid_key"


# --- N14: 「Notion の内容で上書き」 --------------------------------------------------------------


async def test_overwrite_from_notion_keeps_the_history_and_syncs_again(
    app: FastAPI, db: AsyncSession, client: AsyncClient, as_user: Actor
) -> None:
    w = world()
    people = await _setup(app, db, client, as_user, w.fake)
    await _sync(app, client)
    guide = await _page(db, w.guide)
    page = (await client.get(f"{API}/wiki/pages/{guide.id}")).json()
    assert (await save(client, page, "Edited in Taylis.\n")).status_code == 200
    w.fake.set_blocks(w.guide, [para("Notion's version.")])
    run = await _sync(app, client)
    assert _results(run)["Guide"] == "skipped_edited"

    done = await client.post(f"{SYNC}/overwrite", json={"page_id": str(guide.id)})
    assert done.status_code == 200, done.text
    assert done.json()["result"] == "updated" and done.json()["reason"] == "overwritten"
    assert done.json()["notion_id"] == compact(w.guide) and done.json()["page_id"] == str(guide.id)
    guide = await _page(db, w.guide)
    assert guide.body == "Notion's version.\n"
    kinds = [
        r.kind
        for r in (
            await db.execute(
                select(WikiPageRevision)
                .where(WikiPageRevision.page_id == guide.id, WikiPageRevision.kind != "side")
                .order_by(WikiPageRevision.version)
            )
        ).scalars()
    ]
    assert kinds[0] == "import" and kinds[-1] == "import" and len(kinds) >= 3  # the edit stays
    # the report shows it
    last = (await client.get(f"{SYNC}/runs")).json()[0]
    item = next(i for i in last["items"] if i["notion_id"] == compact(w.guide))
    assert item["result"] == "updated" and item["reason"] == "overwritten"
    assert last["skipped_edited"] == 0
    audit = (
        await db.execute(select(AuditLog).where(AuditLog.action == "wiki.notion_overwritten"))
    ).scalar_one()
    assert audit.actor_id == people["admin"].id

    # unchanged since the import again: the next change in Notion comes through
    w.fake.set_blocks(w.guide, [para("Later in Notion.")])
    later = await _sync(app, client)
    assert _results(later)["Guide"] == "updated"
    assert (await _page(db, w.guide)).body == "Later in Notion.\n"


async def test_overwrite_of_a_row_keeps_its_relations(
    app: FastAPI, db: AsyncSession, client: AsyncClient, as_user: Actor
) -> None:
    w = world()
    await _setup(app, db, client, as_user, w.fake)
    await _sync(app, client)
    alpha = await _page(db, w.alpha)
    papers = await db.get(WikiDatabase, (await _page(db, w.papers)).id)
    assert papers is not None
    note = next(p["id"] for p in papers.schema_doc["properties"] if p["name"] == "Note")
    changed = await client.patch(
        f"{API}/wiki/rows/{alpha.id}/props", json={"set": {note: "mine"}, "client_op_id": key()}
    )
    assert changed.status_code == 200, changed.text
    done = await client.post(f"{SYNC}/overwrite", json={"page_id": str(alpha.id)})
    assert done.status_code == 200 and done.json()["result"] == "updated"
    alpha = await _page(db, w.alpha)
    assert (alpha.props or {})[note] == "first one"
    links = (
        await db.execute(
            text("SELECT dst_page_id FROM wiki_relations WHERE src_page_id = :a"), {"a": alpha.id}
        )
    ).all()
    assert [r[0] for r in links] == [(await _page(db, w.ann)).id]


async def test_overwrite_refusals(
    app: FastAPI, db: AsyncSession, client: AsyncClient, as_user: Actor
) -> None:
    w = world()
    await _setup(app, db, client, as_user, w.fake)
    await _sync(app, client)
    mine = (
        await client.post(
            f"{API}/wiki/pages",
            json={"client_save_id": key(), "title": "Mine", "body": "", "access": "workspace"},
        )
    ).json()
    no_ref = await client.post(f"{SYNC}/overwrite", json={"page_id": mine["id"]})
    assert no_ref.status_code == 404 and no_ref.json()["error"]["code"] == "notion_ref_not_found"

    sub = await _page(db, w.sub)
    w.fake.pages[w.sub]["in_trash"] = True
    gone = await client.post(f"{SYNC}/overwrite", json={"page_id": str(sub.id)})
    assert gone.status_code == 409 and gone.json()["error"]["code"] == "notion_page_gone"
    assert gone.json()["error"]["details"]["reason"] == "in_notion_trash"
    del w.fake.pages[w.sub]
    gone = await client.post(f"{SYNC}/overwrite", json={"page_id": str(sub.id)})
    assert gone.json()["error"]["details"]["reason"] == "deleted_or_unshared"

    guide = await _page(db, w.guide)
    async with service.exclusive(app.state.db):
        busy = await client.post(f"{SYNC}/overwrite", json={"page_id": str(guide.id)})
    assert busy.status_code == 409 and busy.json()["error"]["code"] == "notion_sync_running"
    w.fake.unauthorized = True
    refused = await client.post(f"{SYNC}/overwrite", json={"page_id": str(guide.id)})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "notion_unauthorized"
    assert (await client.delete(f"{API}/wiki/pages/{guide.id}")).status_code in (200, 204)
    trashed = await client.post(f"{SYNC}/overwrite", json={"page_id": str(guide.id)})
    assert trashed.status_code == 409
    assert trashed.json()["error"]["code"] == "notion_overwrite_in_trash"
    assert httpx is not None and pytest is not None


# --- M220: icons, covers, inline databases and the `dropped` report ------------------------------


def _dropped(run: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {d["kind"]: d for d in run["dropped"]}


async def test_m220_icons_covers_inline_databases_and_what_is_dropped(
    app: FastAPI, db: AsyncSession, client: AsyncClient, as_user: Actor
) -> None:
    w = world()
    fake = w.fake
    fake.files[f"{FILES}/s3/cover-1/cover.png"] = _png(60, 20)
    fake.files["https://www.notion.so/images/page-cover/gradients_8.png"] = _png(40, 20)
    home = fake.pages[w.home]
    home["icon"] = {"type": "emoji", "emoji": "🏠"}
    home["cover"] = {
        "type": "file",
        "file": {"url": f"{FILES}/s3/cover-1/cover.png?X-Amz-Signature=1"},
    }
    guide = fake.pages[w.guide]
    guide["icon"] = {"type": "custom_emoji", "custom_emoji": {"id": nid(), "name": "Taylis"}}
    guide["cover"] = {
        "type": "external",
        "external": {"url": "https://www.notion.so/images/page-cover/gradients_8.png"},
    }
    sub = fake.pages[w.sub]
    sub["icon"] = {"type": "external", "external": {"url": "https://img.example/icon.png"}}
    sub["cover"] = {"type": "external", "external": {"url": "https://img.example/cover.jpg"}}
    fake.pages[w.alpha]["icon"] = {"type": "emoji", "emoji": "📄"}
    fake.databases[w.papers]["is_inline"] = True
    fake.databases[w.papers]["icon"] = {"type": "emoji", "emoji": "📚"}
    papers_schema = fake.sources[fake.databases[w.papers]["data_sources"][0]["id"]]["properties"]
    papers_schema["Score"]["formula"]["expression"] = (
        'if(prop("Done"), 1, 0) + dateBetween(now(), prop("When"), "days") + length("if(")'
    )
    fake.views[w.papers] = ["v1", "v2", "v3"]
    fake.add_comment(w.home, "First note")
    fake.add_comment(w.home, "Second note")
    fake.set_blocks(
        w.home,
        [
            *fake.children[w.home],
            para(
                rt("red words", color="red"),
                rt(" "),
                rt("blue marked", color="blue_background"),
                rt(" "),
                rt("yellow marked", color="yellow_background"),
                rt(" "),
                rt("under", underline=True),
            ),
            block("synced_block", synced_from=None, children=[para("shared")]),
            block("embed", url="https://www.youtube.com/watch?v=abc", caption=[]),
            block("button"),
        ],
    )
    people = await _setup(app, db, client, as_user, fake)
    db.add(
        CustomEmoji(
            id=uuid7(),
            name="taylis",
            created_by=people["admin"].id,
            content_type="image/png",
            size_bytes=10,
            width=16,
            height=16,
            storage_key="emoji/taylis",
        )
    )
    await db.commit()
    run = await _sync(app, client)
    assert run["status"] == "done" and run["added"] == 10 and run["failed"] == 0, run

    home_page, guide_page = await _page(db, w.home), await _page(db, w.guide)
    sub_page, papers = await _page(db, w.sub), await _page(db, w.papers)
    alpha = await _page(db, w.alpha)
    assert (home_page.icon, guide_page.icon, sub_page.icon) == ("🏠", ":taylis:", None)
    assert (papers.icon, alpha.icon) == ("📚", "📄")
    home_cover = await db.get(Attachment, home_page.cover_attachment_id)
    assert home_cover is not None and home_cover.page_id == home_page.id
    assert home_cover.filename == "cover.png" and home_cover.thumbnail_key is not None
    guide_cover = await db.get(Attachment, guide_page.cover_attachment_id)
    assert guide_cover is not None and guide_cover.filename == "gradients_8.png"
    assert sub_page.cover_attachment_id is None  # an outside link: not fetched
    assert f"attachment:{home_cover.id}" not in home_page.body
    # the inline database is the Docs' embed; the other a link line
    assert f"![Papers](page:{papers.id})" in home_page.body
    people_db = await _page(db, w.people)
    assert f"\n[People](page:{people_db.id})" in home_page.body
    assert "https://www.youtube.com/watch?v=abc" in home_page.body.split("\n")
    # M230: the colours themselves (before: plain words, and the yellow marker for every background)
    coloured = "{red}red words{/} =={blue}blue marked== =={yellow}yellow marked== under"
    assert coloured in home_page.body

    dropped = _dropped(run)
    expect = {
        "underline": (1, 1),
        "columns": (1, 1),
        "synced_block": (1, 1),
        "embed:youtube.com": (1, 1),
        "block:button": (1, 1),
        "icon:image": (1, 1),
        "cover:external": (1, 1),
        "property:formula:number": (1, 1),
        "property:rollup:number": (1, 1),  # M229: only the one that stays values
        "rollup_fn:percent_per_group": (1, 1),
        "property:button:none": (1, 1),
        "formula_fn:if": (1, 1),
        "formula_fn:dateBetween": (1, 1),
        "formula_fn:now": (1, 1),
        "formula_fn:length": (1, 1),
    }
    for kind, (count, pages) in expect.items():
        assert (dropped[kind]["count"], dropped[kind]["pages"]) == (count, pages), kind
    assert "formula_fn:prop" not in dropped
    assert not any(k.startswith(("text_color:", "background:", "block_")) for k in dropped)  # M230
    for kept in ("status:select", "unique_id:unique_id", "files:files", "rollup:rollup"):
        assert f"property:{kept}" not in dropped  # M229
    assert "rollup_fn:count" not in dropped
    assert "icon:custom_emoji" not in dropped
    example = dropped["underline"]["examples"][0]
    assert example == {"title": "Home", "notion_id": compact(w.home), "page_id": str(home_page.id)}
    assert dropped["columns"]["examples"][0]["title"] == "Guide"
    assert not any(k.startswith("view") for k in dropped)  # M222 brings the 4 views over
    counts = [d["count"] for d in run["dropped"]]
    assert counts == sorted(counts, reverse=True)
    # the report is kept with the run, not as one of its items
    assert all(i["kind"] in ("page", "database", "row", "file") for i in run["items"])
    stored = await db.scalar(select(NotionSyncRun.items).where(NotionSyncRun.id == run["id"]))
    assert stored is not None and stored[-1]["kind"] == "_dropped"
    assert (await client.get(SYNC)).json()["last_run"]["dropped"] == run["dropped"]

    # Taylis' own icon stays; an empty one is filled from Notion's next change; a locked page
    # is not touched.
    await db.execute(update(WikiPage).where(WikiPage.id == home_page.id).values(icon="📘"))
    beta = await _page(db, w.beta)
    await db.execute(update(WikiPage).where(WikiPage.id == beta.id).values(locked=True))
    await db.commit()
    gamma = await _page(db, w.gamma)
    gamma_version, gamma_head = gamma.version, gamma.head_rev_id
    home["icon"] = {"type": "emoji", "emoji": "🏡"}
    fake.touch(w.home)
    fake.pages[w.gamma]["icon"] = {"type": "emoji", "emoji": "🧪"}
    fake.touch(w.gamma)
    fake.pages[w.beta]["icon"] = {"type": "emoji", "emoji": "🔒"}
    fake.touch(w.beta)
    again = await _sync(app, client)
    assert again["added"] == again["updated"] == 0 and again["items"] == []
    assert (await _page(db, w.home)).icon == "📘"
    gamma = await _page(db, w.gamma)
    assert gamma.icon == "🧪" and gamma.version == gamma_version + 1
    assert gamma.head_rev_id == gamma_head  # no new version of the body
    assert (await _page(db, w.beta)).icon is None
    # M227: the comments came over (no longer counted as dropped); Home was read again, its
    # comments are known.
    assert run["comments"]["threads"] == 2 and "comments" not in dropped
    assert again["comments"] == dict.fromkeys(
        ("threads", "comments", "updated", "resolved", "reopened", "skipped"), 0
    )
    assert (await access.verify(db)) == []


async def test_m220_comments_without_the_capability_are_noted_once(
    app: FastAPI, db: AsyncSession, client: AsyncClient, as_user: Actor
) -> None:
    w = world()
    w.fake.comments_forbidden = True
    await _setup(app, db, client, as_user, w.fake)
    run = await _sync(app, client)
    assert run["status"] == "done" and run["added"] == 10
    note = _dropped(run)["comments_unreadable"]
    assert (note["count"], note["pages"], note["examples"]) == (0, 0, [])
    assert run["dropped"][-1]["kind"] == "comments_unreadable"  # the notes come last
    assert w.fake.count("/v1/comments") == 1  # not asked again for the other pages
    assert run["comments"] is None  # M227: none read


async def test_m220_a_new_converter_reads_every_page_once(
    app: FastAPI,
    db: AsyncSession,
    client: AsyncClient,
    as_user: Actor,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    w = world()
    await _setup(app, db, client, as_user, w.fake)
    await _sync(app, client)
    revisions = await _count(db, WikiPageRevision)
    children = w.fake.count("/children")
    monkeypatch.setattr(notion_sync, "CONVERTER", "next")
    again = await _sync(app, client)
    assert w.fake.count("/children") > children  # every page read once more
    assert again["items"] == [] and await _count(db, WikiPageRevision) == revisions  # same form
    children = w.fake.count("/children")
    third = await _sync(app, client)
    assert w.fake.count("/children") == children and third["dropped"] == []


async def test_m229_rollups_ids_files_and_statuses_from_notion(
    app: FastAPI, db: AsyncSession, client: AsyncClient, as_user: Actor
) -> None:
    w = world()
    users = await _setup(app, db, client, as_user, w.fake)
    run = await _sync(app, client)
    assert run["status"] == "done", run
    papers_id = (await _page(db, w.papers)).id
    record = await db.get(WikiDatabase, papers_id)
    assert record is not None
    props = {p["name"]: p for p in record.schema_doc["properties"]}
    # The rollup reads the synced relation (Authors) and the related database's title.
    assert props["Author count"]["rollup"] == {
        "relation_prop_id": props["Authors"]["id"],
        "target_prop_id": "title",
        "fn": "count_all",
    }
    response = await client.post(f"{API}/wiki/databases/{papers_id}/query", json={"limit": 10})
    rows = response.json()["rows"]
    counts = {r["title"]: r["computed"][props["Author count"]["id"]]["value"] for r in rows}
    assert counts == {"Alpha": 1, "Beta": 0, "Gamma": 2}
    alpha = next(r for r in rows if r["title"] == "Alpha")
    assert [f["filename"] for f in alpha["computed"][props["Files"]["id"]]] == ["data.csv"]

    # A column an earlier sync made as values (before M229) becomes the new type, its views'
    # filters that no longer fit go, and its numbers are Notion's again.
    key_id = props["Key"]["id"]
    old = []
    for prop in record.schema_doc["properties"]:
        if prop["id"] == key_id:
            prop = {"id": key_id, "name": "Key", "type": "text"}
        old.append(prop)
    contains = {"prop_id": key_id, "op": "contains", "value": "P"}
    views = [{**v, "filter": {"combinator": "and", "conditions": [contains]}} for v in record.views]
    record.schema_doc = {"properties": old}
    record.views = views
    alpha_page = await _page(db, w.alpha)
    alpha_page.props = {**(alpha_page.props or {}), key_id: "P-1"}
    await db.commit()
    w.fake.touch(w.alpha)
    again = await _sync(app, client)
    assert again["status"] == "done", again
    db.expire_all()
    await db.refresh(users["admin"])
    record = await db.get(WikiDatabase, papers_id)
    assert record is not None
    props = {p["name"]: p for p in record.schema_doc["properties"]}
    assert props["Key"]["id"] == key_id and props["Key"]["type"] == "unique_id"
    assert sum(1 for p in record.schema_doc["properties"] if p["name"] == "Key") == 1
    assert all(v["filter"]["conditions"] == [] for v in record.views)
    assert ((await _page(db, w.alpha)).props or {})[key_id] == 1
    # A row made in Taylis takes the next number; the next run never takes it back.
    response = await client.post(
        f"{API}/wiki/databases/{papers_id}/rows",
        json={"title": "made in Taylis", "client_save_id": key()},
    )
    assert response.status_code == 201, response.text
    assert response.json()["row"]["props"][key_id] == 2
    w.fake.touch(w.beta)
    await _sync(app, client)
    db.expire_all()
    await db.refresh(users["admin"])
    record = await db.get(WikiDatabase, papers_id)
    assert record is not None
    numbered = next(p for p in record.schema_doc["properties"] if p["id"] == key_id)
    assert numbered["unique_id"]["next"] == 3

    # An ID added in Taylis to a synced database: the rows the sync makes take its next numbers.
    people_id = (await _page(db, w.people)).id
    current = (await client.get(f"{API}/wiki/databases/{people_id}")).json()
    response = await client.patch(
        f"{API}/wiki/databases/{people_id}/schema",
        json={
            "base_schema_version": current["schema_version"],
            "ops": [{"op": "add", "name": "No", "type": "unique_id"}],
        },
    )
    assert response.status_code == 200, response.text
    no_id = next(p["id"] for p in response.json()["properties"] if p["name"] == "No")
    w.fake.add_row(w.people, "Carol", {})
    await _sync(app, client)
    db.expire_all()
    await db.refresh(users["admin"])
    carol = (
        await db.execute(
            select(WikiPage).where(WikiPage.parent_id == people_id, WikiPage.title == "Carol")
        )
    ).scalar_one()
    assert (carol.props or {})[no_id] == 3  # Ann 1, Bob 2


# --- REVIEW-v0.1.105-main: what Taylis keeps of a synced database ------------------------------


async def _schema_of(client: AsyncClient, database_id: Any) -> dict[str, Any]:
    response = await client.get(f"{API}/wiki/databases/{database_id}")
    assert response.status_code == 200, response.text
    out: dict[str, Any] = response.json()
    return out


async def _change_schema(
    client: AsyncClient, database_id: Any, *ops: dict[str, Any]
) -> dict[str, Any]:
    current = await _schema_of(client, database_id)
    response = await client.patch(
        f"{API}/wiki/databases/{database_id}/schema",
        json={"base_schema_version": current["schema_version"], "ops": list(ops)},
    )
    assert response.status_code == 200, response.text
    out: dict[str, Any] = response.json()
    return out


def _prop_id(schema: dict[str, Any], name: str) -> str:
    return str(next(p["id"] for p in schema["properties"] if p["name"] == name))


async def _cells(db: AsyncSession, database_id: Any, prop_id: str) -> dict[str, Any]:
    """Each row's value of a property, by title."""
    rows = await db.execute(
        select(WikiPage.title, WikiPage.props).where(WikiPage.parent_id == database_id)
    )
    return {title: (props or {}).get(prop_id) for title, props in rows.all()}


def _notion_source(fake: FakeNotion, database_id: str) -> dict[str, Any]:
    dsid = fake.databases[database_id]["data_sources"][0]["id"]
    source: dict[str, Any] = fake.sources[dsid]
    return source


async def test_review_v0_1_105_p1_a_resync_keeps_the_numbers_given_in_taylis(
    app: FastAPI, db: AsyncSession, client: AsyncClient, as_user: Actor
) -> None:
    """P1: an ID added in Taylis numbers the synced rows; a run with nothing changed on either
    side keeps the numbers and writes nothing, and a row changed in Notion keeps its number."""
    w = world()
    await _setup(app, db, client, as_user, w.fake)
    await _sync(app, client)
    people_id = (await _page(db, w.people)).id
    schema = await _change_schema(
        client, people_id, {"op": "add", "name": "No", "type": "unique_id"}
    )
    no_id = _prop_id(schema, "No")
    assert await _cells(db, people_id, no_id) == {"Ann": 1, "Bob": 2}
    revisions = await _count(db, WikiPageRevision)
    versions = {p.title: p.version for p in [await _page(db, w.ann), await _page(db, w.bob)]}

    again = await _sync(app, client)
    assert again["status"] == "done" and again["updated"] == 0 and again["items"] == [], again
    assert await _cells(db, people_id, no_id) == {"Ann": 1, "Bob": 2}
    assert await _count(db, WikiPageRevision) == revisions
    assert {
        p.title: p.version for p in [await _page(db, w.ann), await _page(db, w.bob)]
    } == versions
    assert (await _schema_of(client, people_id))["schema_version"] == schema["schema_version"]

    # Changed in Notion: the synced values are Notion's, the number stays.
    w.fake.pages[w.ann]["properties"]["Name"]["title"] = [rt("Ann Smith")]
    w.fake.touch(w.ann)
    later = await _sync(app, client)
    assert _results(later) == {"Ann Smith": "updated"}, later
    assert await _cells(db, people_id, no_id) == {"Ann Smith": 1, "Bob": 2}
    assert (await _page(db, w.bob)).version == versions["Bob"]


async def test_review_v0_1_105_p1_values_of_columns_the_sync_does_not_fill_stay(
    app: FastAPI, db: AsyncSession, client: AsyncClient, as_user: Actor
) -> None:
    """P1: a text column added in Taylis keeps its values when Notion's content overwrites the
    row (N14), and a column Notion renamed keeps the values it had (N10: nothing is deleted)."""
    w = world()
    await _setup(app, db, client, as_user, w.fake)
    await _sync(app, client)
    people_id = (await _page(db, w.people)).id
    schema = await _change_schema(
        client,
        people_id,
        {"op": "add", "name": "LocalNote", "type": "text"},
        {"op": "add", "name": "No", "type": "unique_id"},
    )
    note_id, no_id = _prop_id(schema, "LocalNote"), _prop_id(schema, "No")
    ann = await _page(db, w.ann)
    response = await client.patch(
        f"{API}/wiki/rows/{ann.id}/props",
        json={"set": {note_id: "met at the workshop"}, "client_op_id": key()},
    )
    assert response.status_code == 200, response.text
    w.fake.pages[w.ann]["properties"]["Name"]["title"] = [rt("Ann Smith")]
    w.fake.touch(w.ann)
    run = await _sync(app, client)
    assert _results(run)["Ann Smith"] == "skipped_edited"  # N2: changed in Taylis, left

    done = await client.post(f"{SYNC}/overwrite", json={"page_id": str(ann.id)})
    assert done.status_code == 200 and done.json()["result"] == "updated", done.text
    ann = await _page(db, w.ann)
    assert ann.title == "Ann Smith"
    assert (ann.props or {}) == {note_id: "met at the workshop", no_id: 1}

    # A column renamed in Notion: a new property; the one it was keeps its values.
    papers_id = (await _page(db, w.papers)).id
    note = _prop_id(await _schema_of(client, papers_id), "Note")
    source = _notion_source(w.fake, w.papers)
    source["properties"]["Memo"] = {**source["properties"].pop("Note"), "name": "Memo"}
    for row in (w.alpha, w.beta, w.gamma):
        props = w.fake.pages[row]["properties"]
        if "Note" in props:
            props["Memo"] = props.pop("Note")
    await _sync(app, client)
    memo = _prop_id(await _schema_of(client, papers_id), "Memo")
    assert (await _cells(db, papers_id, note))["Alpha"] == "first one"
    assert (await _cells(db, papers_id, memo))["Alpha"] == "first one"


async def test_review_v0_1_105_p2_p3_a_row_and_a_column_made_while_the_sync_plans(
    app: FastAPI,
    db: AsyncSession,
    client: AsyncClient,
    as_user: Actor,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P2: a row made in Taylis between the sync's plan and its write takes the next number;
    the row the sync makes takes the one after (numbered under the database's lock). P3: a
    column added meanwhile stays."""
    w = world()
    await _setup(app, db, client, as_user, w.fake)
    await _sync(app, client)
    people_id = (await _page(db, w.people)).id
    no_id = _prop_id(
        await _change_schema(client, people_id, {"op": "add", "name": "No", "type": "unique_id"}),
        "No",
    )
    w.fake.add_row(w.people, "Carol", {})
    real = notion_sync.NotionSync._write_pages

    async def taylis_first(job: notion_sync.NotionSync) -> None:
        response = await client.post(
            f"{API}/wiki/databases/{people_id}/rows",
            json={"title": "Dave", "client_save_id": key()},
        )
        assert response.status_code == 201, response.text
        assert response.json()["row"]["props"][no_id] == 3
        await _change_schema(client, people_id, {"op": "add", "name": "LocalNote", "type": "text"})
        await real(job)

    monkeypatch.setattr(notion_sync.NotionSync, "_write_pages", taylis_first)
    run = await _sync(app, client)
    assert run["status"] == "done" and _results(run) == {"Carol": "added"}, run
    assert await _cells(db, people_id, no_id) == {"Ann": 1, "Bob": 2, "Dave": 3, "Carol": 4}
    schema = await _schema_of(client, people_id)
    assert [p["name"] for p in schema["properties"]] == ["Name", "Papers", "No", "LocalNote"]
    numbered = next(p for p in schema["properties"] if p["id"] == no_id)
    assert numbered["unique_id"]["next"] == 5

    # The next row made in Taylis goes on from there.
    monkeypatch.setattr(notion_sync.NotionSync, "_write_pages", real)
    response = await client.post(
        f"{API}/wiki/databases/{people_id}/rows", json={"title": "Erin", "client_save_id": key()}
    )
    assert response.json()["row"]["props"][no_id] == 5


async def test_review_v0_1_105_p3_the_sync_s_changes_go_onto_taylis_latest_properties(
    app: FastAPI,
    db: AsyncSession,
    client: AsyncClient,
    as_user: Actor,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P3: Notion adds a column and an option while Taylis adds a column, places it, adds an
    option to the same property and recolours another: both sides' changes are there."""
    w = world()
    await _setup(app, db, client, as_user, w.fake)
    await _sync(app, client)
    papers_id = (await _page(db, w.papers)).id
    source = _notion_source(w.fake, w.papers)
    source["properties"]["Tags"]["multi_select"]["options"].append(
        {"name": "robotics", "color": "green"}
    )
    source["properties"]["Venue"] = {
        "id": "ven",
        "name": "Venue",
        "type": "rich_text",
        "rich_text": {},
    }
    w.fake.add_row(w.papers, "Delta", {"Tags": [{"name": "robotics"}], "Venue": [rt("CVPR")]})
    real = notion_sync.NotionSync._write_pages
    taylis: dict[str, Any] = {}

    async def taylis_first(job: notion_sync.NotionSync) -> None:
        current = await _schema_of(client, papers_id)
        tags = next(p for p in current["properties"] if p["name"] == "Tags")
        options = [
            {"id": o["id"], "name": o["name"], "color": "red" if o["name"] == "ml" else o["color"]}
            for o in tags["options"]
        ]
        taylis["schema"] = await _change_schema(
            client,
            papers_id,
            {"op": "update", "id": tags["id"], "options": [*options, {"name": "theory"}]},
            {"op": "add", "name": "LocalNote", "type": "text", "after_id": "title"},
        )
        await real(job)

    monkeypatch.setattr(notion_sync.NotionSync, "_write_pages", taylis_first)
    run = await _sync(app, client)
    assert run["status"] == "done" and _results(run) == {"Delta": "added"}, run
    schema = await _schema_of(client, papers_id)
    assert schema["schema_version"] == taylis["schema"]["schema_version"] + 1
    names = [p["name"] for p in schema["properties"]]
    assert names[:2] == ["Name", "LocalNote"] and names[-1] == "Venue"
    assert names[:-1] == [p["name"] for p in taylis["schema"]["properties"]]
    tags = next(p for p in schema["properties"] if p["name"] == "Tags")
    assert [(o["name"], o["color"]) for o in tags["options"]] == [
        ("ml", "red"),
        ("vision", "red"),
        ("theory", "gray"),
        ("robotics", "green"),
    ]
    robotics = next(o["id"] for o in tags["options"] if o["name"] == "robotics")
    assert (await _cells(db, papers_id, tags["id"]))["Delta"] == [robotics]
    assert (await _cells(db, papers_id, _prop_id(schema, "Venue")))["Delta"] == "CVPR"
