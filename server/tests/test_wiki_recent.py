"""M224 (docs/WIKI.md §34.3-6): visits, 「最近」, 「ページの情報」 and 「ページの記録」.

Access: GET /wiki/recent lists only the live pages I can read now (a page unshared after I opened
it never shows, not even its id), info and activity are 404 for whoever cannot read the page, a
change of access shows only to people with full access, and a former parent I cannot read is
「…」. Privacy: nothing lists who opened a page — the info counts people and visits only.
"""

import random
import statistics
import time
import uuid
from datetime import timedelta
from typing import Any

from httpx import AsyncClient
from sqlalchemy import func, insert, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import utcnow
from app.modules.audit.models import AuditLog
from app.modules.wiki import access, visits
from app.modules.wiki import info as wiki_info
from app.modules.wiki import service as wiki
from app.modules.wiki.models import (
    WikiGrant,
    WikiPage,
    WikiPageRevision,
    WikiPageViewDay,
    WikiPageVisit,
)
from tests.helpers import make_user
from tests.wiki_helpers import (
    API,
    Actor,
    add_row,
    create_database,
    create_page,
    save,
    set_access,
)


async def _open(client: AsyncClient, page_id: str, *, expect: int = 200) -> Any:
    response = await client.get(f"{API}/wiki/pages/{page_id}")
    assert response.status_code == expect, response.text
    return response.json()


async def _recent(client: AsyncClient, **params: Any) -> list[dict[str, Any]]:
    response = await client.get(f"{API}/wiki/recent", params=params)
    assert response.status_code == 200, response.text
    pages: list[dict[str, Any]] = response.json()["pages"]
    return pages


async def _age(db: AsyncSession, user_id: uuid.UUID, page_id: str, minutes: float) -> None:
    """Move a visit back in time (as if it were made `minutes` ago)."""
    await db.execute(
        update(WikiPageVisit)
        .where(WikiPageVisit.user_id == user_id, WikiPageVisit.page_id == uuid.UUID(page_id))
        .values(visited_at=utcnow() - timedelta(minutes=minutes))
    )
    await db.commit()


async def _visit(db: AsyncSession, user_id: uuid.UUID, page_id: str) -> WikiPageVisit | None:
    stmt = (
        select(WikiPageVisit)
        .where(WikiPageVisit.user_id == user_id, WikiPageVisit.page_id == uuid.UUID(page_id))
        .execution_options(populate_existing=True)
    )
    return (await db.execute(stmt)).scalar_one_or_none()


async def _views(db: AsyncSession, page_id: str) -> int:
    total = await db.scalar(
        select(func.coalesce(func.sum(WikiPageViewDay.views), 0)).where(
            WikiPageViewDay.page_id == uuid.UUID(page_id)
        )
    )
    return int(total or 0)


# --- visits --------------------------------------------------------------------------------------


async def test_a_visit_is_written_once_every_ten_minutes(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    as_user(alice)
    page = await create_page(client, title="Notes")
    # Making a page is not opening it.
    assert await _visit(db, alice.id, page["id"]) is None

    first = await client.get(f"{API}/wiki/pages/{page['id']}")
    assert first.status_code == 200
    for _ in range(5):
        await _open(client, page["id"])
    row = await _visit(db, alice.id, page["id"])
    assert row is not None and row.visits == 1
    assert await _views(db, page["id"]) == 1

    # Ten minutes later it counts again; an answer 304 (If-None-Match) is a visit too.
    await _age(db, alice.id, page["id"], 11)
    cached = await client.get(
        f"{API}/wiki/pages/{page['id']}", headers={"If-None-Match": first.headers["ETag"]}
    )
    assert cached.status_code == 304
    row = await _visit(db, alice.id, page["id"])
    assert row is not None and row.visits == 2
    assert await _views(db, page["id"]) == 2

    # A page I cannot read is not a visit of mine.
    bob = await make_user(db, "bob")
    secret = await create_page(client, title="Secret", access_="private")
    as_user(bob)
    await _open(client, secret["id"], expect=404)
    assert await _visit(db, bob.id, secret["id"]) is None


async def test_recent_lists_only_the_live_pages_i_can_read_now(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    gina = await make_user(db, "gina", role="guest")
    as_user(alice)
    a = await create_page(client, title="A")
    b = await create_page(client, title="B")
    c = await create_page(client, title="C")
    database = await create_database(client, title="Papers")
    row = await add_row(client, database, "Row one")
    named = await create_page(client, title="For Gina")
    await set_access(
        client,
        named["id"],
        [("user", str(alice.id), "full"), ("user", str(gina.id), "view")],
        inherit=False,
    )

    as_user(bob)
    for page in (a, b, c):
        await _open(client, page["id"])
    await _open(client, row["id"])
    listed = await _recent(client)
    assert [p["title"] for p in listed] == ["Row one", "C", "B", "A"]
    assert listed[0]["kind"] == "row" and listed[0]["my_level"] == "edit"
    assert all(p["visited_at"] for p in listed)
    assert [p["title"] for p in await _recent(client, limit=2)] == ["Row one", "C"]
    # Opening one again (after the gap) brings it to the top.
    await _age(db, bob.id, a["id"], 11)
    await _open(client, a["id"])
    assert [p["title"] for p in await _recent(client)] == ["A", "Row one", "C", "B"]

    # Unshared: gone from my list, not even its id (the row stays: shared again, it is back).
    as_user(alice)
    await set_access(client, b["id"], [("user", str(alice.id), "full")], inherit=False)
    as_user(bob)
    response = await client.get(f"{API}/wiki/recent")
    assert [p["title"] for p in response.json()["pages"]] == ["A", "Row one", "C"]
    assert b["id"] not in response.text
    assert await _visit(db, bob.id, b["id"]) is not None
    as_user(alice)
    await set_access(
        client,
        b["id"],
        [("workspace", None, "view"), ("user", str(alice.id), "full")],
        inherit=False,
    )
    as_user(bob)
    assert [p["title"] for p in await _recent(client)] == ["A", "Row one", "C", "B"]
    assert (await _recent(client))[-1]["my_level"] == "view"

    # In the trash: left out; restored: back.
    as_user(alice)
    assert (await client.delete(f"{API}/wiki/pages/{c['id']}")).status_code == 204
    as_user(bob)
    assert [p["title"] for p in await _recent(client)] == ["A", "Row one", "B"]
    as_user(alice)
    assert (await client.post(f"{API}/wiki/pages/{c['id']}/restore")).status_code == 200
    as_user(bob)
    assert [p["title"] for p in await _recent(client)] == ["A", "Row one", "C", "B"]

    # Mine only: Alice opened nothing; a guest sees only what is shared with her by name, even
    # after she opened a page everyone could read before (workspace entries do not reach guests).
    as_user(alice)
    assert await _recent(client) == []
    as_user(gina)
    await _open(client, named["id"])
    await _open(client, a["id"], expect=404)
    assert [p["title"] for p in await _recent(client)] == ["For Gina"]
    assert (await client.get(f"{API}/wiki/recent", params={"limit": 0})).status_code == 422
    assert (await client.get(f"{API}/wiki/recent", params={"limit": 101})).status_code == 422


# --- the page info -------------------------------------------------------------------------------


async def test_page_info_counts_without_naming_who_read(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    carol = await make_user(db, "carol")
    dave = await make_user(db, "dave")
    as_user(alice)
    page = await create_page(client, title="Plan", body="one")
    saved = await save(client, page, "one two")
    assert saved.status_code == 200, saved.text
    child = await create_page(client, title="Child", parent_id=page["id"])
    hidden_child = await create_page(client, title="Hidden child", parent_id=page["id"])
    await set_access(client, hidden_child["id"], [("user", str(alice.id), "full")], inherit=False)
    await create_page(client, title="Links", body=f"see [P](page:{page['id']})")
    await create_page(client, title="Mine", body=f"[P](page:{page['id']})", access_="private")
    assert child

    as_user(bob)
    await _open(client, page["id"])
    as_user(carol)
    await _open(client, page["id"])
    await _age(db, carol.id, page["id"], 11)
    await _open(client, page["id"])
    # Dave's last visit was 31 days ago: not one of the last 30 days' people.
    as_user(dave)
    await _open(client, page["id"])
    await _age(db, dave.id, page["id"], 31 * 24 * 60)
    await db.execute(
        update(WikiPageViewDay)
        .where(WikiPageViewDay.page_id == uuid.UUID(page["id"]))
        .values(views=WikiPageViewDay.views - 1)
    )
    old_day = visits.utc_day(utcnow() - timedelta(days=31))
    db.add(WikiPageViewDay(page_id=uuid.UUID(page["id"]), day=old_day, views=7))
    await db.commit()

    as_user(bob)
    response = await client.get(f"{API}/wiki/pages/{page['id']}/info")
    assert response.status_code == 200, response.text
    out = response.json()
    assert out["created_by"] == str(alice.id) and out["updated_by"] == str(alice.id)
    assert out["versions"] == 2  # made, then saved
    assert out["backlinks"] == 1  # Alice's private page links here too: not mine to count
    assert out["children"] == 1
    assert [(e["user_id"], e["versions"]) for e in out["editors"]] == [(str(alice.id), 2)]
    assert out["views"] == {"days": 30, "viewers": 2, "views": 3}
    # Who read it is never in the answer.
    for reader in (carol, dave):
        assert str(reader.id) not in response.text
    assert str(bob.id) not in response.text

    as_user(alice)
    mine = (await client.get(f"{API}/wiki/pages/{page['id']}/info")).json()
    assert mine["backlinks"] == 2 and mine["children"] == 2

    # Not readable: it does not exist.
    secret = await create_page(client, title="Secret", access_="private")
    as_user(bob)
    for path in ("info", "activity"):
        missing = await client.get(f"{API}/wiki/pages/{secret['id']}/{path}")
        assert missing.status_code == 404
        assert missing.json()["error"]["code"] == "page_not_found"
    gone = await client.get(f"{API}/wiki/pages/{uuid.uuid4()}/info")
    assert gone.status_code == 404


# --- the page's record ---------------------------------------------------------------------------


async def _activity(client: AsyncClient, page_id: str, **params: Any) -> dict[str, Any]:
    response = await client.get(f"{API}/wiki/pages/{page_id}/activity", params=params)
    assert response.status_code == 200, response.text
    out: dict[str, Any] = response.json()
    return out


async def _all_activity(client: AsyncClient, page_id: str, limit: int) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    cursor: str | None = None
    for _ in range(50):
        params: dict[str, Any] = {"limit": limit}
        if cursor:
            params["cursor"] = cursor
        out = await _activity(client, page_id, **params)
        items.extend(out["items"])
        cursor = out["next_cursor"]
        if cursor is None:
            return items
    raise AssertionError("the cursor never ended")


async def test_activity_tells_what_happened_to_the_page(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    as_user(alice)
    secret_home = await create_page(client, title="Alice's corner", access_="private")
    public_home = await create_page(client, title="Lab")
    page = await create_page(client, title="Draft", parent_id=secret_home["id"])
    await set_access(
        client,
        page["id"],
        [("workspace", None, "edit"), ("user", str(alice.id), "full")],
        inherit=False,
    )
    current = page
    for body in ("a", "a b", "a b c"):
        response = await save(client, current, body)
        assert response.status_code == 200, response.text
        current = response.json()["page"]
    renamed = await client.patch(f"{API}/wiki/pages/{page['id']}", json={"title": "Plan"})
    assert renamed.status_code == 200
    assert (
        await client.patch(f"{API}/wiki/pages/{page['id']}", json={"icon": "📘"})
    ).status_code == 200
    moved = await client.post(
        f"{API}/wiki/pages/{page['id']}/move",
        json={"parent_id": public_home["id"]},
    )
    assert moved.status_code == 200, moved.text

    as_user(bob)
    edited = await save(client, current, "a b c d")
    assert edited.status_code == 200, edited.text

    as_user(alice)
    assert (
        await client.patch(f"{API}/wiki/pages/{page['id']}", json={"locked": True})
    ).status_code == 200
    assert (
        await client.patch(f"{API}/wiki/pages/{page['id']}", json={"locked": False})
    ).status_code == 200
    assert (await client.delete(f"{API}/wiki/pages/{page['id']}")).status_code == 204
    assert (await client.post(f"{API}/wiki/pages/{page['id']}/restore")).status_code == 200

    mine = await _all_activity(client, page["id"], 100)
    kinds = [item["kind"] for item in mine]
    assert kinds == [
        "restored",
        "trashed",
        "unlocked",
        "locked",
        "edited",
        "moved",
        "icon_changed",
        "renamed",
        "edited",
        "access_changed",
        "created",
    ], kinds
    by_kind = {item["kind"]: item for item in mine}
    assert by_kind["renamed"]["title_before"] == "Draft"
    assert by_kind["renamed"]["title_after"] == "Plan"
    assert by_kind["icon_changed"]["icon_before"] is None
    assert by_kind["icon_changed"]["icon_after"] == "📘"
    assert by_kind["created"]["actor_id"] == str(alice.id)
    runs = [item for item in mine if item["kind"] == "edited"]
    assert [(r["actor_id"], r["count"]) for r in runs] == [(str(bob.id), 1), (str(alice.id), 3)]
    assert runs[1]["since"] <= runs[1]["at"]
    moved_item = by_kind["moved"]
    assert moved_item["from_parent"]["title"] == "Alice's corner"
    assert moved_item["to_parent"]["id"] == public_home["id"]

    # Paged two at a time: the same entries in the same order.
    paged = await _all_activity(client, page["id"], 2)
    assert [(i["kind"], i["at"]) for i in paged] == [(i["kind"], i["at"]) for i in mine]

    # Bob (edit) sees no change of access, and the parent he cannot read is 「…」.
    as_user(bob)
    response = await client.get(f"{API}/wiki/pages/{page['id']}/activity")
    theirs = response.json()["items"]
    assert [i["kind"] for i in theirs] == [k for k in kinds if k != "access_changed"]
    moved_item = next(i for i in theirs if i["kind"] == "moved")
    assert moved_item["from_parent"] == {"id": None, "title": None, "icon": None, "readable": False}
    assert moved_item["to_parent"]["title"] == "Lab"
    assert "Alice's corner" not in response.text and secret_home["id"] not in response.text

    bad = await client.get(f"{API}/wiki/pages/{page['id']}/activity", params={"cursor": "x"})
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "invalid_cursor"


async def test_runs_of_edits_part_by_person_and_time(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    """A run of one person's versions is one entry; more than 30 minutes apart, two."""
    alice = await make_user(db, "alice")
    as_user(alice)
    page = await create_page(client, title="Log")
    current = page
    for body in ("1", "2", "3", "4"):
        response = await save(client, current, body)
        current = response.json()["page"]
    revisions = (
        (
            await db.execute(
                select(WikiPageRevision)
                .where(WikiPageRevision.page_id == uuid.UUID(page["id"]))
                .order_by(WikiPageRevision.created_at)
            )
        )
        .scalars()
        .all()
    )
    # The first two saves an hour before the others.
    for revision in revisions[1:3]:
        revision.created_at = revision.created_at - timedelta(hours=1)
    await db.commit()
    items = (await _activity(client, page["id"]))["items"]
    assert [(i["kind"], i["count"]) for i in items] == [
        ("edited", 2),
        ("edited", 2),
        ("created", 1),
    ]


async def test_visits_go_with_an_anonymised_person_and_past_their_time(
    client: AsyncClient, db: AsyncSession, as_user: Actor, monkeypatch: Any
) -> None:
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    as_user(alice)
    pages = [await create_page(client, title=f"P{n}") for n in range(4)]
    as_user(bob)
    for page in pages:
        await _open(client, page["id"])
    as_user(alice)
    await _open(client, pages[0]["id"])

    # Past 90 days: gone. Past bob's newest page and older than 30 days: gone (with a cap of 1).
    await _age(db, bob.id, pages[0]["id"], 91 * 24 * 60)
    await _age(db, bob.id, pages[1]["id"], 40 * 24 * 60)
    await _age(db, bob.id, pages[2]["id"], 20 * 24 * 60)
    monkeypatch.setattr(visits, "KEEP_PER_USER", 1)
    await visits.prune(db, now=utcnow())
    await db.commit()
    assert await _visit(db, bob.id, pages[0]["id"]) is None
    assert await _visit(db, bob.id, pages[1]["id"]) is None
    # Within 30 days it stays past the cap (the counts of the page info need it).
    assert await _visit(db, bob.id, pages[2]["id"]) is not None
    assert await _visit(db, bob.id, pages[3]["id"]) is not None
    assert await _visit(db, alice.id, pages[0]["id"]) is not None

    await wiki.remove_user_grants_in_tx(db, bob.id)
    await db.commit()
    left = await db.scalar(
        select(func.count()).select_from(WikiPageVisit).where(WikiPageVisit.user_id == bob.id)
    )
    assert left == 0
    assert await _visit(db, alice.id, pages[0]["id"]) is not None


async def test_rename_and_icon_are_audited_once(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    alice = await make_user(db, "alice")
    as_user(alice)
    page = await create_page(client, title="One")
    for _ in range(2):  # the same title twice: one change
        response = await client.patch(f"{API}/wiki/pages/{page['id']}", json={"title": "Two"})
        assert response.status_code == 200
    rows = (
        (
            await db.execute(
                select(AuditLog).where(AuditLog.action.in_(["wiki.rename", "wiki.icon"]))
            )
        )
        .scalars()
        .all()
    )
    assert [(r.action, r.details) for r in rows] == [("wiki.rename", {"from": "One", "to": "Two"})]


# --- how fast (WIKI.md §34.10 has the numbers of a quiet run) -----------------------------------

PERF_PAGES = 2_000
PERF_PEOPLE = 40
PERF_VISITS_EACH = 300
MARGIN = 3.0


async def test_visits_stay_cheap_at_two_thousand_pages(db: AsyncSession) -> None:
    """Writing a visit (with its commit, as GET does) when it counts and when it is within the
    ten minutes, 「最近」 and the page info's counts, at 2,000 pages, 40 people who each opened
    300 of them and 30 days of day counts for every page."""
    rng = random.Random(224)
    owner = await make_user(db, "owner", role="admin")
    people = [await make_user(db, f"reader{n}") for n in range(PERF_PEOPLE)]
    page_ids = [uuid.uuid4() for _ in range(PERF_PAGES)]
    await db.execute(
        insert(WikiPage),
        [
            {
                "id": pid,
                "parent_id": None,
                "path": [],
                "position": f"V{n:05d}",
                "kind": "page",
                "title": f"page {n}",
                "body": "",
                "head_rev_id": uuid.uuid4(),
                "meta_seq": 1,
                "vis_seq": 1,
                "created_seq": 1,
                "inherit_access": True,
                "created_by": owner.id,
                "updated_by": owner.id,
            }
            for n, pid in enumerate(page_ids)
        ],
    )
    await db.execute(
        insert(WikiGrant),
        [
            {
                "id": uuid.uuid4(),
                "page_id": pid,
                "principal_type": "workspace",
                "principal_id": None,
                "level": "edit",
                "created_by": owner.id,
            }
            for pid in page_ids
        ],
    )
    await access.rebuild(db)
    now = utcnow()
    visit_rows = [
        {
            "user_id": person.id,
            "page_id": pid,
            "visited_at": now - timedelta(minutes=20 + n * 7),
            "visits": rng.randint(1, 30),
        }
        for person in people
        for n, pid in enumerate(rng.sample(page_ids, PERF_VISITS_EACH))
    ]
    await db.execute(insert(WikiPageVisit), visit_rows)
    today = visits.utc_day(now)
    await db.execute(
        insert(WikiPageViewDay),
        [
            {"page_id": pid, "day": today - timedelta(days=d), "views": rng.randint(1, 10)}
            for pid in page_ids
            for d in range(30)
        ],
    )
    await db.commit()
    for table in ("wiki_pages", "wiki_effective_grants", "wiki_page_visits", "wiki_page_view_days"):
        await db.execute(text(f"ANALYZE {table}"))
    await db.commit()

    writer = people[1]
    targets = page_ids[:200]
    fresh_ms: list[float] = []
    for pid in targets:
        start = time.perf_counter()
        await visits.record(db, writer.id, pid, utcnow())
        await db.commit()
        fresh_ms.append((time.perf_counter() - start) * 1000)
    before = await db.scalar(
        select(func.sum(WikiPageVisit.visits)).where(
            WikiPageVisit.user_id == writer.id, WikiPageVisit.page_id.in_(targets)
        )
    )
    again_ms: list[float] = []
    for pid in targets:
        start = time.perf_counter()
        await visits.record(db, writer.id, pid, utcnow())
        await db.commit()
        again_ms.append((time.perf_counter() - start) * 1000)
    after = await db.scalar(
        select(func.sum(WikiPageVisit.visits)).where(
            WikiPageVisit.user_id == writer.id, WikiPageVisit.page_id.in_(targets)
        )
    )
    assert before == after  # within the ten minutes nothing was written again

    recent_ms: list[float] = []
    for _ in range(20):
        start = time.perf_counter()
        listed = await wiki_info.recent(db, people[0], 20)
        recent_ms.append((time.perf_counter() - start) * 1000)
    assert len(listed.pages) == 20
    count_ms: list[float] = []
    for pid in page_ids[:50]:
        start = time.perf_counter()
        _, views = await visits.counts(db, pid, utcnow())
        count_ms.append((time.perf_counter() - start) * 1000)
        assert views > 0
    write_new, write_again = statistics.median(fresh_ms), statistics.median(again_ms)
    recent_med, count_med = statistics.median(recent_ms), statistics.median(count_ms)
    print(
        f"\nvisits at {PERF_PAGES} pages, {len(visit_rows)} visits: write {write_new:.2f} ms, "
        f"within 10 minutes {write_again:.2f} ms, 最近 {recent_med:.2f} ms, "
        f"counts {count_med:.2f} ms"
    )
    assert write_new <= 5.0 * MARGIN
    assert write_again <= 5.0 * MARGIN
    assert recent_med <= 20.0 * MARGIN
    assert count_med <= 5.0 * MARGIN
