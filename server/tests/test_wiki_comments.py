"""M226 (docs/WIKI.md §34.3-8, §34.11): page comments — anchors kept outside the body and moved by
the server, threads, resolve / reopen, who may do what, mentions, the activity, push and events."""

import json
import re
import time
import unicodedata
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.doctext import anchors
from app.core.doctext.anchors import Anchor, loose, place, reanchor, relocate, visible_line
from app.core.settings import Settings
from app.events.models import OutboxEvent
from app.events.outbox import OutboxRelay
from app.modules.audit.models import AuditLog
from app.modules.channels import service as channels
from app.modules.notifications.planner import PushPlanner
from app.modules.wiki import comment_anchors, comments, events
from app.modules.wiki.models import WikiComment, WikiPage, WikiPageRevision
from tests.helpers import make_user
from tests.test_outbox import RecordingBus
from tests.test_push_planner import add_device, deliveries
from tests.wiki_helpers import API, Actor, create_page, key, save, set_access

SHARED = Path(__file__).resolve().parents[2] / "apps" / "shared" / "comment-anchors.json"
VECTORS: dict[str, Any] = json.loads(SHARED.read_text())


# --- the shared vectors --------------------------------------------------------------------------


def test_emoji_name_pattern_is_the_shared_one() -> None:
    assert anchors.EMOJI_NAME.pattern == VECTORS["emoji_name"]


@pytest.mark.parametrize("case", VECTORS["loose"], ids=lambda c: c["in"][:20])
def test_loose(case: dict[str, str]) -> None:
    assert loose(case["in"]) == case["out"]


@pytest.mark.parametrize("case", VECTORS["visible_line"], ids=lambda c: c["in"][:20])
def test_visible_line(case: dict[str, Any]) -> None:
    assert visible_line(case["in"], case.get("names")) == case["out"]


def _locate(text: str, quote: str, prefix: str, suffix: str) -> tuple[int, int] | None:
    """The clients' locate (apps/shared/comment-anchors.json), written once more to keep the
    vectors honest."""
    mask = [False] * len(text)
    for m in re.finditer(VECTORS["emoji_name"], text):
        for i in range(m.start(), m.end()):
            mask[i] = True
    chars: list[str] = []
    origin: list[int] = []
    for i, ch in enumerate(text):
        if mask[i]:
            continue
        for c in unicodedata.normalize("NFKC", ch).lower():
            if unicodedata.category(c)[0] in "LN":
                chars.append(c)
                origin.append(i)
    flat = "".join(chars)
    q = loose(quote)
    if not q:
        return None
    hits = [m.start() for m in re.finditer(f"(?={re.escape(q)})", flat)]
    if not hits:
        return None
    pick = hits[0]
    before, after = loose(prefix), loose(suffix)
    if len(hits) > 1 and (before or after):
        fitting = [
            h
            for h in hits
            if (not before or flat[:h].endswith(before))
            and (not after or flat.startswith(after, h + len(q)))
        ]
        if len(fitting) == 1:
            pick = fitting[0]
    return origin[pick], origin[pick + len(q) - 1] + 1


@pytest.mark.parametrize("case", VECTORS["locate"], ids=lambda c: c["text"][:20])
def test_locate_vectors(case: dict[str, Any]) -> None:
    found = _locate(case["text"], case["quote"], case["prefix"], case["suffix"])
    if case["found"] is None:
        assert found is None
        return
    assert found is not None
    assert case["text"][found[0] : found[1]] == case["found"]
    if "found_at" in case:
        assert found[0] == case["found_at"]


# --- placing and moving anchors (pure) -----------------------------------------------------------

BODY = "\n".join(
    [
        "# 研究計画",  # 0
        "",  # 1
        "We will **submit** the report by Friday.",  # 2
        "Then the group reviews it.",  # 3
        "",  # 4
        "- 実験 A を来週までに終える",  # 5
        "- 実験 B は保留",  # 6
        "",  # 7
        "最後の段落。",  # 8
    ]
)


def _at(body: str, quote: str, **kw: Any) -> Anchor:
    lines = anchors.split_lines(body)
    return place(lines, line_start=0, line_end=len(lines) - 1, quote=quote, **kw)


def test_place_narrows_to_the_quote_and_squashes_it() -> None:
    a = _at(BODY, "submit  the\n report", prefix="We will ", suffix=" by Friday")
    assert (a.line_start, a.line_end, a.state, a.by) == (2, 2, "ok", "text")
    assert a.quote == "submit the report" and a.prefix == "We will" and a.suffix == "by Friday"
    spanning = _at(BODY, "by Friday. Then the group")
    assert (spanning.line_start, spanning.line_end) == (2, 3)
    # A quote that is nowhere (or has no letters) follows its lines alone.
    lines = anchors.split_lines(BODY)
    nowhere = place(lines, line_start=5, line_end=6, quote="存在しない文")
    assert (nowhere.line_start, nowhere.line_end, nowhere.by) == (5, 6, "lines")
    symbols = place(lines, line_start=8, line_end=8, quote="🎉 —")
    assert symbols.by == "lines"
    clamped = place(lines, line_start=50, line_end=40, quote="")
    assert (clamped.line_start, clamped.line_end) == (8, 8)
    # Two hits: its own lines first; else the prefix and suffix tell.
    twice = "Alpha beta.\nAlpha beta gamma."
    assert (
        place(anchors.split_lines(twice), line_start=1, line_end=1, quote="Alpha beta").line_start
        == 1
    )
    tie = place(
        anchors.split_lines(twice), line_start=0, line_end=1, quote="Alpha beta", suffix="gamma"
    )
    assert tie.line_start == 1


def test_lines_inserted_and_removed_above_move_the_anchor() -> None:
    a = _at(BODY, "submit the report")
    more = "前置き\n\n" + BODY
    (moved,) = reanchor([a], BODY, more)
    assert (moved.line_start, moved.line_end, moved.state) == (4, 4, "ok")
    fewer = "\n".join(anchors.split_lines(BODY)[2:])
    (back,) = reanchor([a], BODY, fewer)
    assert (back.line_start, back.state) == (0, "ok")
    # Nothing changed: the same anchor.
    assert reanchor([a], BODY, BODY) == [a]


def test_an_edit_beside_the_quote_keeps_it_and_one_of_the_quote_orphans_it() -> None:
    a = _at(BODY, "submit the report")
    beside = BODY.replace("by Friday.", "by Monday, not Friday.")
    (kept,) = reanchor([a], BODY, beside)
    assert (kept.line_start, kept.state) == (2, "ok")
    gone = BODY.replace("We will **submit** the report by Friday.", "We will hand in a paper.")
    (lost,) = reanchor([a], BODY, gone)
    assert lost.state == "orphaned" and lost.line_start == 2
    # Orphaned anchors come back where the words are again (a restored version).
    (again,) = reanchor([lost], gone, BODY)
    assert (again.state, again.line_start) == ("ok", 2)
    # Not when they come back twice (nobody can tell which).
    twice = BODY + "\nsubmit the report\n"
    (still,) = reanchor([lost], gone, twice)
    assert still.state == "orphaned"


def test_a_moved_paragraph_takes_its_comment_along() -> None:
    a = _at(BODY, "実験 A を来週までに終える")
    lines = anchors.split_lines(BODY)
    moved_body = "\n".join([lines[5], "", *lines[:5], *lines[6:]])
    (moved,) = reanchor([a], BODY, moved_body)
    assert (moved.line_start, moved.state) == (0, "ok")
    # Formatting changed around it: the loose text is the same.
    bolder = BODY.replace("- 実験 A を来週までに終える", "- **実験 A** を`来週`までに終える")
    (same,) = reanchor([a], BODY, bolder)
    assert (same.line_start, same.state) == (5, "ok")


def test_the_same_quote_twice_is_told_apart() -> None:
    body = "x = 1;\ny = 1;\nz = 1;"
    a = place(anchors.split_lines(body), line_start=1, line_end=1, quote="1", prefix="y =")
    assert a.line_start == 1
    # Line 1 edited (its text changed): the hit nearest to where it was wins.
    edited = "x = 1;\ny = 1 ;\nz = 1;"
    (moved,) = reanchor([a], body, edited)
    assert (moved.line_start, moved.state) == (1, "ok")
    # Gone from its place and found twice elsewhere: the prefix tells.
    shuffled = "w = 2;\ny = 1;\nq = 1;\nx = 1;\n"
    (told,) = reanchor([a], body, shuffled)
    assert told.line_start == 1 and told.state == "ok"


def test_anchors_that_follow_lines() -> None:
    lines = anchors.split_lines(BODY)
    a = place(lines, line_start=5, line_end=6, quote="nothing like it")
    assert a.by == "lines"
    (above,) = reanchor([a], BODY, "x\n" + BODY)
    assert (above.line_start, above.line_end) == (6, 7)
    # One of its lines edited: the kept one.
    edited = BODY.replace("- 実験 B は保留", "- 実験 B は中止")
    (kept,) = reanchor([a], BODY, edited)
    assert (kept.line_start, kept.line_end, kept.state) == (5, 5, "ok")
    # Both replaced: the lines that took their place.
    replaced = BODY.replace("- 実験 A を来週までに終える\n- 実験 B は保留", "- C\n- D")
    (taken,) = reanchor([a], BODY, replaced)
    assert (taken.line_start, taken.line_end, taken.state) == (5, 6, "ok")
    # Both deleted: orphaned.
    removed = BODY.replace("- 実験 A を来週までに終える\n- 実験 B は保留\n", "")
    (lost,) = reanchor([a], BODY, removed)
    assert lost.state == "orphaned"


def test_out_of_time_falls_back_to_the_quote() -> None:
    a = _at(BODY, "submit the report")
    (moved,) = reanchor([a], BODY, "intro\n" + BODY, budget_seconds=-1)
    assert (moved.line_start, moved.state) == (3, "ok")


def test_relocate_without_the_old_version() -> None:
    a = _at(BODY, "submit the report")
    assert relocate(a, "x\ny\n" + BODY).line_start == 4
    assert relocate(a, "nothing").state == "orphaned"
    by_lines = Anchor(line_start=7, line_end=9, quote="", by="lines")
    assert (relocate(by_lines, "a\nb").line_start, relocate(by_lines, "a\nb").line_end) == (1, 1)


def test_long_bodies_are_not_slow() -> None:
    lines = [f"段落 {n} の文。研究室の記録 {n * 7} 番" for n in range(20_000)]
    body = "\n".join(lines)
    made = [
        Anchor(line_start=n, line_end=n, quote=f"研究室の記録 {n * 7} 番")
        for n in range(0, 20_000, 100)
    ]
    # Lines inserted, and the first anchored line edited (its quote is looked for).
    changed = [f"変えた {lines[0]}", *lines[1:]]
    edited = "\n".join(["新しい先頭", *changed[:5000], "途中の行", *changed[5000:]])
    started = time.monotonic()
    moved = reanchor(made, body, edited)
    assert time.monotonic() - started < 5.0  # about 0.3 s alone; a loaded CI runner is slower
    assert all(m.state == "ok" for m in moved)
    assert [m.line_start for m in moved[:3]] == [1, 101, 201]
    assert moved[-1].line_start == 19_900 + 2


# --- the API -------------------------------------------------------------------------------------


async def _comment(
    client: AsyncClient,
    page_id: str,
    body: str = "コメント",
    *,
    expect: int = 201,
    **extra: Any,
) -> dict[str, Any]:
    response = await client.post(
        f"{API}/wiki/pages/{page_id}/comments",
        json={"body": body, "client_id": key(), **extra},
    )
    assert response.status_code == expect, response.text
    out: dict[str, Any] = response.json()
    return out


async def _list(client: AsyncClient, page_id: str, **params: Any) -> dict[str, Any]:
    response = await client.get(f"{API}/wiki/pages/{page_id}/comments", params=params)
    assert response.status_code == 200, response.text
    out: dict[str, Any] = response.json()
    return out


async def _page(client: AsyncClient, page_id: str) -> dict[str, Any]:
    out: dict[str, Any] = (await client.get(f"{API}/wiki/pages/{page_id}")).json()
    return out


def _anchor(quote: str, line_start: int = 0, line_end: int = 100, **extra: Any) -> dict[str, Any]:
    return {"line_start": line_start, "line_end": line_end, "quote": quote, **extra}


async def _stored(db: AsyncSession, page_id: str) -> tuple[str, Any, int, int]:
    """The page's body, head, version and number of versions as stored (read afresh)."""
    row = (
        await db.execute(
            select(WikiPage.body, WikiPage.head_rev_id, WikiPage.version).where(
                WikiPage.id == uuid.UUID(page_id)
            )
        )
    ).one()
    versions = await db.scalar(
        select(func.count())
        .select_from(WikiPageRevision)
        .where(WikiPageRevision.page_id == uuid.UUID(page_id))
    )
    return row[0], row[1], row[2], int(versions or 0)


def _code(response: Any) -> str:
    return str(response.json()["error"]["code"])


async def _relay(app: FastAPI, settings: Settings) -> None:
    """The outbox relay with the push planner and the wiki's audience (as main.py builds it)."""
    relay = OutboxRelay(
        app.state.db,
        RecordingBus(),
        events.audience_resolver(channels.resolve_event_audience),
        handlers=[PushPlanner(settings, is_active=lambda _uid: False)],
    )
    while await relay.process_batch():
        pass


async def test_readers_comment_and_the_body_never_changes(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    carol = await make_user(db, "carol")
    as_user(alice)
    page = await create_page(client, title="計画", body=BODY, access_="private")
    await set_access(
        client, page["id"], [("user", str(alice.id), "full"), ("user", str(bob.id), "view")]
    )
    before = await _stored(db, page["id"])

    # A reader (view) starts a thread on a range and one on the whole page.
    as_user(bob)
    thread = await _comment(
        client,
        page["id"],
        "ここは **金曜** で確定ですか",
        anchor=_anchor("submit the report", 0, 8, prefix="We will", suffix="by Friday"),
    )
    assert thread["anchor"]["line_start"] == 2 and thread["anchor"]["state"] == "ok"
    assert thread["anchor"]["quote"] == "submit the report"
    assert thread["anchor"]["rev_id"] == page["head_rev_id"]
    assert [c["body"] for c in thread["comments"]] == ["ここは **金曜** で確定ですか"]
    whole = await _comment(client, page["id"], "全体として良いと思います")
    assert whole["anchor"] is None

    # Someone who cannot read the page: 404 everywhere, as if it were not there.
    as_user(carol)
    hidden = await client.get(f"{API}/wiki/pages/{page['id']}/comments")
    assert hidden.status_code == 404 and _code(hidden) == "page_not_found"
    posted = await client.post(
        f"{API}/wiki/pages/{page['id']}/comments", json={"body": "x", "client_id": key()}
    )
    assert posted.status_code == 404
    for path in ("resolve", "reopen"):
        refused = await client.post(f"{API}/wiki/comments/{thread['id']}/{path}")
        assert refused.status_code == 404 and _code(refused) == "wiki_comment_not_found"
    assert (await client.delete(f"{API}/wiki/comments/{thread['id']}")).status_code == 404
    patched = await client.patch(f"{API}/wiki/comments/{thread['id']}", json={"body": "y"})
    assert patched.status_code == 404
    missing = await client.patch(f"{API}/wiki/comments/{uuid.uuid4()}", json={"body": "y"})
    assert missing.status_code == 404 and _code(missing) == "wiki_comment_not_found"

    # Replies, then the listing: ranges first, then the whole page.
    as_user(alice)
    reply = await _comment(client, page["id"], "はい", thread_id=thread["id"])
    assert [c["author_id"] for c in reply["comments"]] == [str(bob.id), str(alice.id)]
    listed = await _list(client, page["id"])
    assert [t["id"] for t in listed["threads"]] == [thread["id"], whole["id"]]
    assert listed["open_count"] == 2 and listed["resolved_count"] == 0
    assert listed["head_rev_id"] == page["head_rev_id"]

    # Not a byte of the body, nor a version, nor the page's version, came from comments.
    assert await _stored(db, page["id"]) == before
    assert (await _page(client, page["id"]))["body"] == BODY


async def test_guests_comment_only_where_named(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    guest = await make_user(db, "gina", role="guest")
    as_user(alice)
    everyone = await create_page(client, title="全員", body="a")
    named = await create_page(client, title="名指し", body="b", access_="private")
    await set_access(
        client, named["id"], [("user", str(alice.id), "full"), ("user", str(guest.id), "view")]
    )
    as_user(guest)
    refused = await client.post(
        f"{API}/wiki/pages/{everyone['id']}/comments", json={"body": "x", "client_id": key()}
    )
    assert refused.status_code == 404
    mine = await _comment(client, named["id"], "ゲストの質問")
    # A guest who started a thread may resolve it, though they only read the page.
    resolved = await client.post(f"{API}/wiki/comments/{mine['id']}/resolve")
    assert resolved.status_code == 200 and resolved.json()["resolved_by"] == str(guest.id)


async def test_saves_merges_and_restores_move_anchors(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    as_user(alice)
    page = await create_page(client, title="P", body=BODY)
    thread = await _comment(client, page["id"], "確認", anchor=_anchor("submit the report"))
    by_lines = await _comment(client, page["id"], "この 2 行", anchor=_anchor("見えない文", 5, 6))
    await db.execute(delete(OutboxEvent))
    await db.commit()

    # A save above the range: it moves (and readers hear of it once).
    current = await _page(client, page["id"])
    saved = await save(client, current, "前置き\n\n" + BODY)
    assert saved.status_code == 200
    listed = await _list(client, page["id"])
    moved = {t["id"]: t["anchor"] for t in listed["threads"]}
    assert moved[thread["id"]]["line_start"] == 4
    assert (moved[by_lines["id"]]["line_start"], moved[by_lines["id"]]["line_end"]) == (7, 8)
    assert listed["head_rev_id"] == saved.json()["page"]["head_rev_id"]
    assert moved[thread["id"]]["rev_id"] == listed["head_rev_id"]
    changed = (
        (
            await db.execute(
                select(OutboxEvent).where(OutboxEvent.event_type == events.WIKI_COMMENTS_CHANGED)
            )
        )
        .scalars()
        .all()
    )
    assert [e.payload["thread_id"] for e in changed] == [None]
    assert changed[0].audience_type == "page" and changed[0].payload["open_count"] == 2

    # Two people saving from the same version: the merged head carries the anchor too.
    base = await _page(client, page["id"])
    head_body = base["body"]
    as_user(bob)
    first = await save(client, base, "見出しの前\n" + head_body)
    assert first.status_code == 200
    as_user(alice)
    second = await save(client, base, head_body + "\n末尾に一行")
    assert second.status_code == 200 and second.json()["merged"] is True
    merged = await _page(client, page["id"])
    assert merged["body"].startswith("見出しの前\n") and merged["body"].endswith("末尾に一行")
    listed = await _list(client, page["id"])
    assert {t["id"]: t["anchor"]["line_start"] for t in listed["threads"]}[thread["id"]] == 5

    # The quoted words go: orphaned (kept, with the quote). A restored version brings them back.
    history = (await client.get(f"{API}/wiki/pages/{page['id']}/revisions")).json()["items"]
    gone_body = merged["body"].replace("We will **submit** the report by Friday.", "変えた。")
    assert (await save(client, merged, gone_body)).status_code == 200
    listed = await _list(client, page["id"])
    lost = next(t for t in listed["threads"] if t["id"] == thread["id"])
    assert lost["anchor"]["state"] == "orphaned"
    assert lost["anchor"]["quote"] == "submit the report"
    create_rev = history[-1]["id"]
    restored = await client.post(
        f"{API}/wiki/pages/{page['id']}/revisions/{create_rev}/restore",
        json={"client_save_id": key()},
    )
    assert restored.status_code == 200
    listed = await _list(client, page["id"])
    back = next(t for t in listed["threads"] if t["id"] == thread["id"])
    assert (back["anchor"]["state"], back["anchor"]["line_start"]) == ("ok", 2)


async def test_an_anchor_on_an_older_version_is_moved_to_the_head(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    as_user(alice)
    page = await create_page(client, title="P", body=BODY)
    old_rev = page["head_rev_id"]
    current = await _page(client, page["id"])
    assert (await save(client, current, "1\n2\n3\n" + BODY)).status_code == 200
    # The client still shows the first version: its lines are moved to the head.
    thread = await _comment(
        client,
        page["id"],
        "古い画面から",
        anchor=_anchor("submit the report", 2, 2, rev_id=old_rev),
    )
    assert thread["anchor"]["line_start"] == 5
    head = (await _page(client, page["id"]))["head_rev_id"]
    assert thread["anchor"]["rev_id"] == head
    # A reply has no anchor of its own.
    bad = await client.post(
        f"{API}/wiki/pages/{page['id']}/comments",
        json={
            "body": "x",
            "client_id": key(),
            "thread_id": thread["id"],
            "anchor": _anchor("submit"),
        },
    )
    assert bad.status_code == 400 and _code(bad) == "invalid_comment_anchor"
    blank = await client.post(
        f"{API}/wiki/pages/{page['id']}/comments", json={"body": "  \n ", "client_id": key()}
    )
    assert blank.status_code == 422
    too_long = await client.post(
        f"{API}/wiki/pages/{page['id']}/comments", json={"body": "x" * 4001, "client_id": key()}
    )
    assert too_long.status_code == 422


async def test_resolve_reopen_edit_and_delete_rights(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")  # full
    bob = await make_user(db, "bob")  # edit
    carol = await make_user(db, "carol")  # view
    dave = await make_user(db, "dave")  # view
    as_user(alice)
    page = await create_page(client, title="P", body=BODY, access_="private")
    await set_access(
        client,
        page["id"],
        [
            ("user", str(alice.id), "full"),
            ("user", str(bob.id), "edit"),
            ("user", str(carol.id), "view"),
            ("user", str(dave.id), "view"),
        ],
    )
    as_user(carol)
    thread = await _comment(client, page["id"], "質問", anchor=_anchor("Then the group"))
    as_user(dave)
    reply = await _comment(client, page["id"], "同じく", thread_id=thread["id"])
    dave_reply = reply["comments"][-1]["id"]

    # Only an editor or the thread's starter resolves and reopens.
    refused = await client.post(f"{API}/wiki/comments/{thread['id']}/resolve")
    assert refused.status_code == 403 and _code(refused) == "wiki_comment_resolve_restricted"
    as_user(bob)
    done = (await client.post(f"{API}/wiki/comments/{thread['id']}/resolve")).json()
    assert done["resolved_by"] == str(bob.id) and done["resolved_at"] is not None
    again = (await client.post(f"{API}/wiki/comments/{thread['id']}/resolve")).json()
    assert again["resolved_at"] == done["resolved_at"]
    listed = await _list(client, page["id"])
    assert listed["open_count"] == 0 and listed["resolved_count"] == 1
    assert (await _list(client, page["id"], resolved="false"))["threads"] == []
    assert len((await _list(client, page["id"], resolved="true"))["threads"]) == 1
    # A resolved thread takes no reply until it is reopened.
    blocked = await client.post(
        f"{API}/wiki/pages/{page['id']}/comments",
        json={"body": "まだ", "client_id": key(), "thread_id": thread["id"]},
    )
    assert blocked.status_code == 409 and _code(blocked) == "wiki_comment_resolved"
    # The body changed while it was resolved: reopening moves its anchor from that version.
    current = await _page(client, page["id"])
    assert (await save(client, current, "追加\n追加\n" + BODY)).status_code == 200
    as_user(carol)
    reopened = (await client.post(f"{API}/wiki/comments/{thread['id']}/reopen")).json()
    assert reopened["resolved_at"] is None and reopened["anchor"]["line_start"] == 5
    assert reopened["anchor"]["state"] == "ok"

    # Edit: the author only.
    as_user(bob)
    other = await client.patch(f"{API}/wiki/comments/{dave_reply}", json={"body": "書き換え"})
    assert other.status_code == 403 and _code(other) == "wiki_comment_edit_restricted"
    as_user(dave)
    edited = (await client.patch(f"{API}/wiki/comments/{dave_reply}", json={"body": "訂正"})).json()
    changed = edited["comments"][-1]
    assert changed["body"] == "訂正" and changed["edited_at"] is not None

    # Delete: the author, or full access (audited); not an editor's on someone else's.
    as_user(bob)
    refused = await client.delete(f"{API}/wiki/comments/{dave_reply}")
    assert refused.status_code == 403 and _code(refused) == "wiki_comment_delete_restricted"
    as_user(alice)
    assert (await client.delete(f"{API}/wiki/comments/{dave_reply}")).status_code == 204
    assert (await client.delete(f"{API}/wiki/comments/{dave_reply}")).status_code == 204
    audit = (
        (await db.execute(select(AuditLog).where(AuditLog.action == "wiki.comment_deleted")))
        .scalars()
        .all()
    )
    assert len(audit) == 1 and audit[0].details["comment_id"] == dave_reply
    listed = await _list(client, page["id"])
    shown = listed["threads"][0]["comments"]
    assert [c["deleted"] for c in shown] == [False, True] and shown[1]["body"] == ""
    gone = await client.patch(f"{API}/wiki/comments/{dave_reply}", json={"body": "x"})
    assert gone.status_code == 404
    # The last live comment deleted: the thread is gone.
    as_user(carol)
    assert (await client.delete(f"{API}/wiki/comments/{thread['id']}")).status_code == 204
    assert (await _list(client, page["id"]))["threads"] == []
    late = await client.post(
        f"{API}/wiki/pages/{page['id']}/comments",
        json={"body": "x", "client_id": key(), "thread_id": thread["id"]},
    )
    assert late.status_code == 404


async def test_mentions_and_replies_notify_readers_only(
    app: FastAPI,
    client: AsyncClient,
    db: AsyncSession,
    as_user: Actor,
    test_settings: Settings,
) -> None:
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    carol = await make_user(db, "carol")
    dave = await make_user(db, "dave")
    as_user(alice)
    page = await create_page(client, title="計画書", body=BODY, access_="private")
    await set_access(
        client,
        page["id"],
        [
            ("user", str(alice.id), "full"),
            ("user", str(bob.id), "view"),
            ("user", str(dave.id), "view"),
        ],
    )
    await add_device(db, bob, "bob-tok")
    await add_device(db, carol, "carol-tok")
    await add_device(db, dave, "dave-tok")
    await db.execute(delete(OutboxEvent))
    await db.commit()

    thread = await _comment(
        client,
        page["id"],
        f"<@{bob.id}> と <@{carol.id}> に確認したい",
        anchor=_anchor("submit the report"),
    )
    told = (
        (
            await db.execute(
                select(OutboxEvent).where(OutboxEvent.event_type == events.WIKI_COMMENTED)
            )
        )
        .scalars()
        .all()
    )
    assert [e.audience_id for e in told] == [bob.id]
    assert told[0].payload["reason"] == "mention"
    assert told[0].payload["thread_id"] == thread["id"]

    # bob's activity has it (asked for by name), and a push with the thread.
    as_user(bob)
    items = (await client.get(f"{API}/activity", params={"include": ["page_comment"]})).json()
    assert [i["kind"] for i in items["items"]] == ["page_comment"]
    item = items["items"][0]["page"]
    assert item["thread_id"] == thread["id"] and item["page_id"] == page["id"]
    assert item["excerpt"] == "@Bob と @Carol に確認したい"
    assert (await client.get(f"{API}/activity")).json()["items"] == []
    summary = (
        await client.get(f"{API}/activity/summary", params={"include": ["page_comment"]})
    ).json()
    assert summary["unread_count"] == 1 and summary["mention_unread"] is True
    await _relay(app, test_settings)
    pushes = [d for d in await deliveries(db) if d.payload.get("kind") == "page"]
    assert [d.user_id for d in pushes] == [bob.id]
    assert pushes[0].payload["collapse_key"] == f"page_comment:{thread['id']}"
    assert pushes[0].payload["comment_thread_id"] == thread["id"]
    assert pushes[0].payload["page_id"] == page["id"]
    assert "Alice が「計画書」にコメントしました" in pushes[0].payload["body"]

    # A reply tells those who wrote in the thread (not its writer).
    await db.execute(delete(OutboxEvent))
    await db.commit()
    reply = await _comment(client, page["id"], "了解です", thread_id=thread["id"])
    told = (
        (
            await db.execute(
                select(OutboxEvent).where(OutboxEvent.event_type == events.WIKI_COMMENTED)
            )
        )
        .scalars()
        .all()
    )
    assert [(e.audience_id, e.payload["reason"]) for e in told] == [(alice.id, "thread")]

    # An edit tells only who it newly mentions.
    await db.execute(delete(OutboxEvent))
    await db.commit()
    reply_id = reply["comments"][-1]["id"]
    await client.patch(
        f"{API}/wiki/comments/{reply_id}", json={"body": f"了解です <@{dave.id}> <@{alice.id}>"}
    )
    told = (
        (
            await db.execute(
                select(OutboxEvent).where(OutboxEvent.event_type == events.WIKI_COMMENTED)
            )
        )
        .scalars()
        .all()
    )
    assert sorted(str(e.audience_id) for e in told) == sorted([str(dave.id), str(alice.id)])

    # Deleting the comment empties the excerpts quoting it (and tells their owners).
    await client.delete(f"{API}/wiki/comments/{reply_id}")
    as_user(dave)
    items = (await client.get(f"{API}/activity", params={"include": ["page_comment"]})).json()
    assert items["items"][0]["page"]["excerpt"] == ""
    updated = (
        (await db.execute(select(OutboxEvent).where(OutboxEvent.event_type == "activity.updated")))
        .scalars()
        .all()
    )
    assert {e.audience_id for e in updated} == {dave.id, alice.id}
    # The push planner drops a deleted comment's push.
    await db.execute(delete(OutboxEvent).where(OutboxEvent.event_type != events.WIKI_COMMENTED))
    await db.commit()
    before = len(await deliveries(db))
    await _relay(app, test_settings)
    assert len(await deliveries(db)) == before


async def test_events_reach_readers_when_sent(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    as_user(alice)
    page = await create_page(client, title="P", body="a")
    await db.execute(delete(OutboxEvent))
    await db.commit()
    thread = await _comment(client, page["id"], "x")
    row = (
        (
            await db.execute(
                select(OutboxEvent).where(OutboxEvent.event_type == events.WIKI_COMMENTS_CHANGED)
            )
        )
        .scalars()
        .one()
    )
    assert row.payload == {"page_id": page["id"], "thread_id": thread["id"], "open_count": 1}
    resolve = events.audience_resolver(app.state.relay.resolve_audience)
    assert set((await resolve(db, row)).ids) == {alice.id, bob.id}
    await set_access(client, page["id"], [("user", str(alice.id), "full")], inherit=False)
    row_id, alice_id = row.id, alice.id
    db.expire_all()
    again = await db.get(OutboxEvent, row_id)
    assert again is not None
    assert (await resolve(db, again)).ids == (alice_id,)


async def test_trashed_pages_hide_their_comments(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    as_user(alice)
    page = await create_page(client, title="P", body=BODY)
    thread = await _comment(client, page["id"], "x", anchor=_anchor("Then the group"))
    assert (await client.delete(f"{API}/wiki/pages/{page['id']}")).status_code == 204
    hidden = await client.get(f"{API}/wiki/pages/{page['id']}/comments")
    assert hidden.status_code == 404
    resolve = await client.post(f"{API}/wiki/comments/{thread['id']}/resolve")
    assert resolve.status_code == 404 and _code(resolve) == "wiki_comment_not_found"
    assert (await client.post(f"{API}/wiki/pages/{page['id']}/restore")).status_code == 200
    assert len((await _list(client, page["id"]))["threads"]) == 1
    # Purged: the comments go with the page.
    await db.execute(delete(WikiPage).where(WikiPage.id == uuid.UUID(page["id"])))
    await db.commit()
    left = await db.scalar(select(WikiComment.id).where(WikiComment.id == uuid.UUID(thread["id"])))
    assert left is None


async def test_retries_limits_locks_and_unread(
    client: AsyncClient, db: AsyncSession, as_user: Actor, monkeypatch: pytest.MonkeyPatch
) -> None:
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    as_user(alice)
    page = await create_page(client, title="P", body=BODY)
    other = await create_page(client, title="Q", body="q")

    # The same client_id: the comment made before (200), never a second one.
    client_id = key()
    payload = {"body": "一度だけ", "client_id": client_id}
    first = await client.post(f"{API}/wiki/pages/{page['id']}/comments", json=payload)
    retry = await client.post(f"{API}/wiki/pages/{page['id']}/comments", json=payload)
    assert (first.status_code, retry.status_code) == (201, 200)
    assert first.json()["id"] == retry.json()["id"]
    elsewhere = await client.post(f"{API}/wiki/pages/{other['id']}/comments", json=payload)
    assert elsewhere.status_code == 409 and _code(elsewhere) == "idempotency_conflict"

    # A locked page still takes comments (they are not its content).
    assert (
        await client.patch(f"{API}/wiki/pages/{page['id']}", json={"locked": True})
    ).status_code == 200
    await _comment(client, page["id"], "ロック中でも")

    # At most MAX_OPEN_THREADS open threads; resolving one makes room.
    monkeypatch.setattr(comments, "MAX_OPEN_THREADS", 3)
    third = await _comment(client, page["id"], "3")
    full = await client.post(
        f"{API}/wiki/pages/{page['id']}/comments", json={"body": "4", "client_id": key()}
    )
    assert full.status_code == 409 and _code(full) == "wiki_comment_limit"
    resolved = await client.post(f"{API}/wiki/comments/{third['id']}/resolve")
    assert resolved.status_code == 200, resolved.text
    fourth = await _comment(client, page["id"], "4")
    reopen = await client.post(f"{API}/wiki/comments/{third['id']}/reopen")
    assert reopen.status_code == 409 and _code(reopen) == "wiki_comment_limit"

    # Unread: others' live comments after my read position.
    as_user(bob)
    mine = await _list(client, page["id"])
    assert mine["read_at"] is None and mine["unread_count"] == 4
    assert all(t["unread_count"] == 1 for t in mine["threads"])
    newest = max(t["last_at"] for t in mine["threads"])
    read = await client.put(
        f"{API}/wiki/pages/{page['id']}/comments/read", json={"read_at": newest}
    )
    assert read.status_code == 200
    back = await client.put(
        f"{API}/wiki/pages/{page['id']}/comments/read", json={"read_at": "2020-01-01T00:00:00Z"}
    )
    assert back.json()["read_at"] == read.json()["read_at"]
    after = await _list(client, page["id"])
    assert after["unread_count"] == 0 and after["read_at"] is not None
    await _comment(client, page["id"], "bob の", thread_id=fourth["id"])
    assert (await _list(client, page["id"]))["unread_count"] == 0
    as_user(alice)
    assert (await _list(client, page["id"]))["unread_count"] == 1


async def test_a_new_head_from_elsewhere_moves_anchors(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    """The Notion import and sync write a head themselves (notion_import._overwrite): they call
    comment_anchors.after_body_change in their transaction too."""
    alice = await make_user(db, "alice")
    as_user(alice)
    page = await create_page(client, title="P", body=BODY)
    thread = await _comment(client, page["id"], "x", anchor=_anchor("実験 B は保留"))
    row = await db.get(WikiPage, uuid.UUID(page["id"]))
    assert row is not None
    before = row.body
    row.body = "同期で増えた行\n" + before
    await comment_anchors.after_body_change(db, row, before)
    await db.commit()
    listed = await _list(client, page["id"])
    assert listed["threads"][0]["id"] == thread["id"]
    assert listed["threads"][0]["anchor"]["line_start"] == 7
