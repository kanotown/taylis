"""M227 (docs/WIKI.md §34.3-8, §34.20, NOTION_SYNC.md §4.12): the sync brings Notion's open
comments over as the pages' comment threads, against the fake Notion (tests/notion_fake.py;
nothing reaches Notion).

Covered: threads by discussion with Notion's times, comments on the page, on blocks (on the lines
the block became, quoting its start; one on a nested block; one the body does not have and one on
a property: on the whole page with a note), people by email and anyone else as the sync's author
with 「（Notion：名前）」, mentions, attachments not fetched; nobody told (no activity, no
wiki.commented, no push) and the body untouched; runs again (nothing repeated; a reply, an edit,
a new discussion; a thread Notion no longer lists resolved once unless someone replied in Taylis;
listed again, reopened; a comment changed in Taylis or a thread deleted there left; Taylis' own
thread untouched; anchors follow Notion's edit of the page); no Read comments capability (403
noted, the pages read again once it is there); Notion listing a page's block comments by its id;
the deadline in the middle of a page's comments; N14."""

from dataclasses import dataclass
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.events.models import OutboxEvent
from app.modules.importer import notion_sync
from app.modules.importer.models import ImportRef
from app.modules.wiki import events
from app.modules.wiki.models import WikiComment, WikiNotice
from tests.notion_fake import FakeNotion, block, compact, mention_user, nid, para, rt
from tests.test_notion_sync import SYNC, Actor, _dropped, _page, _setup, _sync
from tests.wiki_helpers import API, key, save

ZERO = dict.fromkeys(("threads", "comments", "updated", "resolved", "reopened", "skipped"), 0)
UNPLACED = "（Notion ではブロックへのコメント。場所は移せませんでした）"


@dataclass
class Lab:
    fake: FakeNotion
    notes: str  # a page
    heading: str  # its blocks
    item: str
    toggle: str
    hidden: str  # in the toggle
    button: str  # writes nothing in the Docs
    tasks: str  # a database under it
    task: str  # its row
    taro: str  # Notion's people (taro@lab.example is a Taylis person)
    visitor: str


def lab() -> Lab:
    fake = FakeNotion()
    taro = fake.add_user("Taro Yamada", "taro@lab.example")
    visitor = fake.add_user("Visitor", "visitor@elsewhere.example")
    notes, tasks, task = nid(), nid(), nid()
    heading, item, toggle, hidden, button = nid(), nid(), nid(), nid(), nid()
    fake.add_page(
        "Notes",
        page_id=notes,
        blocks=[
            para("Intro paragraph for the meeting."),
            block("heading_2", id=heading, rich_text=[rt("Decisions for the next month")]),
            block("bulleted_list_item", id=item, rich_text=[rt("Buy a new GPU")]),
            block(
                "toggle",
                [block("paragraph", id=hidden, rich_text=[rt("hidden detail text")])],
                id=toggle,
                rich_text=[rt("Details")],
            ),
            block("button", id=button),
            block("child_database", id=tasks, title="Tasks"),
        ],
    )
    fake.add_database(
        "Tasks",
        {
            "Status": {
                "id": "sts",
                "type": "select",
                "select": {"options": [{"name": "todo", "color": "red"}]},
            }
        },
        parent={"type": "page_id", "page_id": notes},
        database_id=tasks,
    )
    fake.add_row(tasks, "Task A", {"Status": {"name": "todo"}}, [para("Row body.")], row_id=task)
    return Lab(fake, notes, heading, item, toggle, hidden, button, tasks, task, taro, visitor)


def _comments(lab: Lab) -> dict[str, str]:
    """Seven discussions, eight comments; their discussion ids by name."""
    fake = lab.fake
    out: dict[str, str] = {}
    _, out["page"] = fake.add_comment(lab.notes, "Looks good", user=lab.taro)
    fake.add_comment(lab.notes, "Thanks!", discussion=out["page"], user=lab.visitor)
    _, out["heading"] = fake.add_comment(
        lab.heading,
        rt("Ask "),
        mention_user(lab.taro, "Taro Yamada"),
        rt(" and "),
        mention_user(lab.visitor, "Visitor"),
        rt(" "),
        rt("now", bold=True),
        user=lab.taro,
    )
    _, out["hidden"] = fake.add_comment(lab.hidden, "Is this right?", user=nid(), name="Guest Prof")
    _, out["item"] = fake.add_comment(lab.item, "Which one?", user=lab.visitor, attachments=2)
    _, out["button"] = fake.add_comment(lab.button, "Press it", user=lab.taro)
    _, out["row"] = fake.add_comment(lab.task, "On the row", user=lab.taro)
    _, out["property"] = fake.add_comment(lab.task, "Status is wrong", property_id="sts")
    return out


async def _threads(client: AsyncClient, page_id: Any) -> list[dict[str, Any]]:
    response = await client.get(f"{API}/wiki/pages/{page_id}/comments")
    assert response.status_code == 200, response.text
    threads: list[dict[str, Any]] = response.json()["threads"]
    return threads


def _by_text(threads: list[dict[str, Any]], text: str) -> dict[str, Any]:
    return next(t for t in threads if text in t["comments"][0]["body"])


async def _n(db: AsyncSession, model: Any, *where: Any) -> int:
    return int(await db.scalar(select(func.count()).select_from(model).where(*where)) or 0)


async def test_notion_comments_become_threads_nobody_is_told_of(
    app: FastAPI, db: AsyncSession, client: AsyncClient, as_user: Actor
) -> None:
    w = lab()
    ids = _comments(w)
    people = await _setup(app, db, client, as_user, w.fake)
    admin, taro = people["admin"].id, people["taro"].id
    run = await _sync(app, client)
    assert run["status"] == "done" and run["added"] == 3, run
    assert run["comments"] == {**ZERO, "threads": 7, "comments": 8}
    dropped = _dropped(run)
    assert "comments" not in dropped  # M220's count: brought over now
    assert (dropped["comment_unplaced"]["count"], dropped["comment_unplaced"]["pages"]) == (1, 1)
    assert dropped["comment_attachments"]["count"] == 2

    notes = await _page(db, w.notes)
    lines = notes.body.split("\n")
    assert "Looks good" not in notes.body  # comments are never in the body
    threads = await _threads(client, notes.id)
    assert len(threads) == 5 and all(t["resolved_at"] is None for t in threads)

    page = _by_text(threads, "Looks good")
    assert page["anchor"] is None
    first, reply = page["comments"]
    assert (first["author_id"], first["body"]) == (str(taro), "Looks good")
    assert (reply["author_id"], reply["body"]) == (str(admin), "（Notion：Visitor）Thanks!")
    made = next(c for c in w.fake.comments if c["discussion_id"] == ids["page"])
    assert page["created_at"].startswith(made["created_time"][:19])  # Notion's time

    heading = _by_text(threads, "Ask")
    assert heading["comments"][0]["body"] == f"Ask <@{taro}> and @Visitor **now**"
    anchor = heading["anchor"]
    assert lines[anchor["line_start"]] == "## Decisions for the next month"
    assert anchor["line_end"] == anchor["line_start"] and anchor["state"] == "ok"
    assert anchor["quote"] == "Decisions for the next month"
    assert anchor["rev_id"] == str(notes.head_rev_id)

    hidden = _by_text(threads, "Is this right?")
    assert hidden["comments"][0]["body"] == "（Notion：Guest Prof）Is this right?"
    assert hidden["comments"][0]["author_id"] == str(admin)  # someone Taylis does not know
    assert lines[hidden["anchor"]["line_start"]] == "hidden detail text"  # inside the toggle

    item = _by_text(threads, "Which one?")
    assert item["comments"][0]["body"] == (
        "（Notion：Visitor）Which one?\n（Notion の添付 2 件は移していません）"
    )
    assert lines[item["anchor"]["line_start"]] == "- Buy a new GPU"
    assert item["anchor"]["quote"] == "Buy a new GPU"

    button = _by_text(threads, "Press it")  # the button wrote nothing: on the whole page
    assert button["anchor"] is None
    assert button["comments"][0]["body"] == f"{UNPLACED}\nPress it"

    task = await _page(db, w.task)
    row_threads = await _threads(client, task.id)
    assert {t["comments"][0]["body"] for t in row_threads} == {
        "On the row",
        "（Notion ではプロパティ「Status」へのコメント）\nStatus is wrong",
    }
    assert all(t["anchor"] is None for t in row_threads)

    # nobody is told: no activity, no wiki.commented (no push), only the panels' reload
    assert await _n(db, WikiNotice) == 0
    assert await _n(db, OutboxEvent, OutboxEvent.event_type == events.WIKI_COMMENTED) == 0
    assert await _n(db, OutboxEvent, OutboxEvent.event_type == events.WIKI_COMMENTS_CHANGED) == 2
    # what the sync remembers
    kinds = dict(
        (
            await db.execute(
                select(ImportRef.kind, func.count())
                .where(ImportRef.kind.in_(("comment_thread", "comment")))
                .group_by(ImportRef.kind)
            )
        ).all()
    )
    assert kinds == {"comment_thread": 7, "comment": 8}
    # the page's every block was asked (the page's own answer has no block's comment)
    assert w.fake.count("/v1/comments") >= 1 + 6 + 2
    stored = await db.scalar(
        select(ImportRef.source_version).where(ImportRef.target_id == notes.id)
    )
    assert stored is not None and not stored.endswith("n")  # its comments were all read


async def test_runs_again_add_what_is_new_and_leave_taylis_alone(
    app: FastAPI, db: AsyncSession, client: AsyncClient, as_user: Actor
) -> None:
    w = lab()
    fake = w.fake
    ids = _comments(w)
    people = await _setup(app, db, client, as_user, fake)
    admin = people["admin"]
    await _sync(app, client)
    notes = await _page(db, w.notes)
    total = await _n(db, WikiComment)

    # nothing changed in Notion: no page is read, nothing is written again
    again = await _sync(app, client)
    assert again["comments"] is None and again["items"] == []
    assert await _n(db, WikiComment) == total

    # Taylis: its own thread, a reply in one synced thread, Taro's edit of his comment, a
    # synced thread deleted
    own = await client.post(
        f"{API}/wiki/pages/{notes.id}/comments", json={"body": "Taylis' own", "client_id": key()}
    )
    assert own.status_code == 201, own.text
    threads = await _threads(client, notes.id)
    heading = _by_text(threads, "Ask")
    replied = await client.post(
        f"{API}/wiki/pages/{notes.id}/comments",
        json={"thread_id": heading["id"], "body": "Agreed in Taylis", "client_id": key()},
    )
    assert replied.status_code == 201, replied.text
    as_user(people["taro"])
    looks = _by_text(threads, "Looks good")["comments"][0]
    edited = await client.patch(f"{API}/wiki/comments/{looks['id']}", json={"body": "Looks fine"})
    assert edited.status_code == 200, edited.text
    as_user(admin)
    button = _by_text(threads, "Press it")
    assert (await client.delete(f"{API}/wiki/comments/{button['id']}")).status_code == 204

    # Notion: a new first line on the page, a reply, two edits, two discussions resolved, a new
    # one, a reply in the thread deleted in Taylis
    fake.set_blocks(w.notes, [para("A new first line."), *fake.children[w.notes]])
    fake.add_comment(w.hidden, "Yes it is", discussion=ids["hidden"], user=w.taro)
    hidden_first = next(c for c in fake.comments if c["discussion_id"] == ids["hidden"])
    fake.edit_comment(hidden_first["id"], "Is this right now?")
    looks_notion = next(c for c in fake.comments if c["discussion_id"] == ids["page"])
    fake.edit_comment(looks_notion["id"], "Looks great")
    item_comments = [c for c in fake.comments if c["discussion_id"] == ids["item"]]
    fake.resolve(ids["item"])
    fake.resolve(ids["heading"])
    fake.add_comment(w.item, "Which brand?", user=w.taro)
    fake.add_comment(w.button, "Still there", discussion=ids["button"], user=w.taro)
    told = await _n(db, WikiNotice)  # Taro hears of the Taylis reply (M226), not of the sync's
    commented = await _n(db, OutboxEvent, OutboxEvent.event_type == events.WIKI_COMMENTED)
    third = await _sync(app, client)
    assert third["comments"] == {
        **ZERO,
        "threads": 1,
        "comments": 2,
        "updated": 1,
        "resolved": 1,
        "skipped": 2,
    }
    dropped = _dropped(third)
    assert dropped["comment_skipped:edited_in_taylis"]["count"] == 1
    assert dropped["comment_skipped:deleted_in_taylis"]["count"] == 1

    notes = await _page(db, w.notes)
    lines = notes.body.split("\n")
    assert lines[0] == "A new first line."
    threads = await _threads(client, notes.id)
    assert _by_text(threads, "Taylis' own")["resolved_at"] is None  # never touched
    heading = _by_text(threads, "Ask")
    assert heading["resolved_at"] is None  # resolved in Notion, but replied to in Taylis
    assert lines[heading["anchor"]["line_start"]] == "## Decisions for the next month"  # moved
    item = _by_text(threads, "Which one?")
    assert item["resolved_at"] is not None and item["resolved_by"] == str(admin.id)
    hidden = _by_text(threads, "Is this right")
    assert [c["body"] for c in hidden["comments"]] == [
        "（Notion：Guest Prof）Is this right now?",
        "Yes it is",
    ]
    assert hidden["comments"][0]["edited_at"] is not None
    assert _by_text(threads, "Looks fine")["comments"][0]["body"] == "Looks fine"  # Taro's
    brand = _by_text(threads, "Which brand?")
    assert lines[brand["anchor"]["line_start"]] == "- Buy a new GPU"
    assert not any("Press it" in t["comments"][0]["body"] for t in threads)  # stays deleted
    assert await _n(db, WikiNotice) == told == 1  # the reply in the thread Taro wrote in
    assert await _n(db, OutboxEvent, OutboxEvent.event_type == events.WIKI_COMMENTED) == commented

    # Notion lists the resolved discussion again: reopened; resolved again: resolved again (what
    # stays left is reported by every run that reads the page)
    fake.comments.extend(item_comments)
    fake.touch(w.notes)
    fourth = await _sync(app, client)
    assert fourth["comments"] == {**ZERO, "reopened": 1, "skipped": 2}
    item = _by_text(await _threads(client, notes.id), "Which one?")
    assert item["resolved_at"] is None and item["anchor"]["state"] == "ok"
    assert lines[item["anchor"]["line_start"]] == "- Buy a new GPU"
    fake.resolve(ids["item"])
    fake.touch(w.notes)
    assert (await _sync(app, client))["comments"] == {**ZERO, "resolved": 1, "skipped": 2}

    # someone reopens it in Taylis: the sync leaves it open (it resolves a thread once)
    item = _by_text(await _threads(client, notes.id), "Which one?")
    assert (await client.post(f"{API}/wiki/comments/{item['id']}/reopen")).status_code == 200
    fake.touch(w.notes)
    assert (await _sync(app, client))["comments"] == {**ZERO, "skipped": 2}
    assert _by_text(await _threads(client, notes.id), "Which one?")["resolved_at"] is None


async def test_without_read_comments_the_pages_wait_for_it(
    app: FastAPI, db: AsyncSession, client: AsyncClient, as_user: Actor
) -> None:
    w = lab()
    _comments(w)
    w.fake.comments_forbidden = True
    await _setup(app, db, client, as_user, w.fake)
    run = await _sync(app, client)
    assert run["status"] == "done" and run["comments"] is None
    assert _dropped(run)["comments_unreadable"]["count"] == 0
    assert w.fake.count("/v1/comments") == 1  # asked once
    assert await _n(db, WikiComment) == 0
    notes = await _page(db, w.notes)
    stored = await db.scalar(
        select(ImportRef.source_version).where(ImportRef.target_id == notes.id)
    )
    assert stored is not None and stored.endswith(f"#{notion_sync.CONVERTER}n")

    children = w.fake.count("/children")
    still = await _sync(app, client)  # still no capability: nothing read again
    assert w.fake.count("/children") == children and still["comments"] is None

    w.fake.comments_forbidden = False  # the integration gets Read comments
    now = await _sync(app, client)
    assert w.fake.count("/children") > children  # the pages are read once more
    assert now["comments"] == {**ZERO, "threads": 7, "comments": 8}
    assert now["items"] == []  # the same bodies: no new versions
    children = w.fake.count("/children")
    await _sync(app, client)
    assert w.fake.count("/children") == children


async def test_notion_listing_block_comments_by_the_page(
    app: FastAPI, db: AsyncSession, client: AsyncClient, as_user: Actor
) -> None:
    w = lab()
    _comments(w)
    w.fake.page_lists_block_comments = True
    await _setup(app, db, client, as_user, w.fake)
    run = await _sync(app, client)
    assert run["comments"] == {**ZERO, "threads": 7, "comments": 8}
    # the page's own answer held its blocks' comments: no block was asked
    assert w.fake.count("/v1/comments") == 2  # Notes (the run's first answer) and the row
    notes = await _page(db, w.notes)
    lines = notes.body.split("\n")
    heading = _by_text(await _threads(client, notes.id), "Ask")
    assert lines[heading["anchor"]["line_start"]] == "## Decisions for the next month"


async def test_the_deadline_in_a_pages_comments(
    app: FastAPI,
    db: AsyncSession,
    client: AsyncClient,
    as_user: Actor,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    w = lab()
    ids = _comments(w)
    await _setup(app, db, client, as_user, w.fake)
    fake = w.fake

    def past(self: notion_sync.NotionSync) -> bool:
        return fake.count("/v1/comments") >= 3  # in the middle of Notes' blocks

    monkeypatch.setattr(notion_sync.NotionSync, "_past_deadline", past)
    cut = await _sync(app, client)
    assert cut["incomplete"] is True and cut["comments"]["threads"] == 2  # the page's, a block's
    notes = await _page(db, w.notes)
    stored = await db.scalar(
        select(ImportRef.source_version).where(ImportRef.target_id == notes.id)
    )
    assert stored is not None and stored.endswith("n")  # read again for the rest
    # not all were read: nothing is resolved meanwhile
    fake.resolve(ids["page"])
    monkeypatch.undo()
    rest = await _sync(app, client)
    assert rest["incomplete"] is False
    # Notes' other blocks, and the row (left for this run)
    assert rest["comments"] == {**ZERO, "threads": 5, "comments": 5, "resolved": 1}
    assert await _n(db, WikiComment) == 8  # nothing twice


async def test_overwrite_from_notion_brings_the_comments(
    app: FastAPI, db: AsyncSession, client: AsyncClient, as_user: Actor
) -> None:
    w = lab()
    await _setup(app, db, client, as_user, w.fake)
    await _sync(app, client)
    notes = await _page(db, w.notes)
    page = (await client.get(f"{API}/wiki/pages/{notes.id}")).json()
    assert (await save(client, page, "Edited in Taylis.\n")).status_code == 200
    _comments(w)
    w.fake.touch(w.notes)
    run = await _sync(app, client)  # left (edited in Taylis): its comments are not read
    assert run["comments"] is None and await _threads(client, notes.id) == []

    done = await client.post(f"{SYNC}/overwrite", json={"page_id": str(notes.id)})
    assert done.status_code == 200, done.text
    notes = await _page(db, w.notes)
    lines = notes.body.split("\n")
    threads = await _threads(client, notes.id)
    assert len(threads) == 5
    heading = _by_text(threads, "Ask")
    assert lines[heading["anchor"]["line_start"]] == "## Decisions for the next month"
    stored = await db.scalar(
        select(ImportRef.source_version).where(
            ImportRef.source_id == compact(w.notes), ImportRef.kind == "page"
        )
    )
    assert stored is not None and not stored.endswith("n")
