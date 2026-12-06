"""M123 (docs/WIKI.md §5.4, §12 M123): a database of 5,000 rows (the limit) is sorted and
filtered by the server in plain Python under 50 ms. Measured as the query of the API (load the
rows, filter, sort, page of 100, relation cells), median of several runs; the test allows twice
the target so a busy parallel run does not fail it (as test_wiki_perf.py). On CI (GitHub's
shared runners, about 3x slower than the development Mac the targets were set on; `CI` is set
there) the allowance doubles again, so the check still catches a regression of several times
without failing on the runner's speed (2026-12-04: M221's grouped calculations and M229's rollup
sort sat at 108 / 155 ms there, 28 / 50 ms on the Mac)."""

import os
import statistics
import time
import uuid
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.wiki import access, databases
from app.modules.wiki.db_schemas import RowQuery
from tests.helpers import make_user
from tests.wiki_helpers import Actor, create_database, option_id, prop_id, schema

# Timed: CI runs these one at a time after the parallel tests (`-m perf`, .github/workflows/ci.yml).
pytestmark = pytest.mark.perf

ROWS = 5000
TARGET_MS = 50.0
# How far over the target a case may go: twice it, and twice again on CI (see the docstring).
ALLOWED_MS = TARGET_MS * 2 * (2 if os.environ.get("CI") else 1)
WORDS = [
    "院ゼミ",
    "修論",
    "卒論",
    "Transformer",
    "BERT",
    "実験",
    "論文",
    "合宿",
    "Attention",
    "輪講",
]


async def _fill(db: AsyncSession, database: dict[str, Any], user_id: uuid.UUID) -> None:
    year, stage, notes, due = (prop_id(database, n) for n in ("Year", "Stage", "Notes", "Due"))
    options = [option_id(database, "Stage", n) for n in ("A", "B", "C")]
    await db.execute(
        text(
            """
            INSERT INTO wiki_pages (id, parent_id, path, position, kind, title, body, version,
              head_rev_id, meta_seq, vis_seq, created_seq, props, props_text, created_by,
              updated_by)
            SELECT gen_random_uuid(), CAST(:db AS uuid), ARRAY[CAST(:db AS uuid)],
              lpad(n::text, 6, '0'), 'row',
              (CAST(:words AS text[]))[1 + n % 10] || ' ' || n, '', 1, gen_random_uuid(), 1, 1,
              1,
              jsonb_build_object(
                CAST(:year AS text), 1990 + n % 37,
                CAST(:stage AS text), (CAST(:options AS text[]))[1 + n % 3],
                CAST(:notes AS text), 'note ' || (n * 7919 % 5000),
                CAST(:due AS text), jsonb_build_object(
                  'start', to_char(DATE '2026-01-01' + (n % 365), 'YYYY-MM-DD'),
                  'end', NULL, 'time', false)),
              'note ' || (n * 7919 % 5000), CAST(:user AS uuid), CAST(:user AS uuid)
            FROM generate_series(1, :rows) AS n
            """
        ),
        {
            "db": database["page_id"],
            "words": WORDS,
            "year": year,
            "stage": stage,
            "notes": notes,
            "due": due,
            "options": options,
            "user": user_id,
            "rows": ROWS,
        },
    )
    await db.commit()


async def _median_ms(run: Any, times: int = 7) -> float:
    await run()  # warm (the name keys are cached per process, as on the server)
    samples = []
    for _ in range(times):
        start = time.perf_counter()
        await run()
        samples.append((time.perf_counter() - start) * 1000)
    return statistics.median(samples)


async def test_query_of_5000_rows(client: AsyncClient, db: AsyncSession, as_user: Actor) -> None:
    alice = await make_user(db, "alice")
    as_user(alice)
    database = await create_database(client)
    await schema(
        client,
        database,
        {"op": "add", "name": "Year", "type": "number"},
        {"op": "add", "name": "Stage", "type": "select", "options": [{"name": n} for n in "ABC"]},
        {"op": "add", "name": "Notes", "type": "text"},
        {"op": "add", "name": "Due", "type": "date"},
    )
    await _fill(db, database, alice.id)
    await db.refresh(alice)
    db_id = uuid.UUID(database["page_id"])
    year, stage = prop_id(database, "Year"), prop_id(database, "Stage")
    due, notes = prop_id(database, "Due"), prop_id(database, "Notes")
    cases = {
        "title sort + text filter": RowQuery(
            sort=[{"prop_id": "title"}],  # type: ignore[list-item]
            filter={"conditions": [{"prop_id": "title", "op": "contains", "value": "論"}]},  # type: ignore[arg-type]
        ),
        "number sort desc + select filter": RowQuery(
            sort=[{"prop_id": year, "direction": "desc"}, {"prop_id": "title"}],  # type: ignore[list-item]
            filter={
                "conditions": [
                    {
                        "prop_id": stage,
                        "op": "not_equals",
                        "value": option_id(database, "Stage", "B"),
                    }
                ]
            },  # type: ignore[arg-type]
        ),
        "everything by date": RowQuery(sort=[{"prop_id": prop_id(database, "Due")}]),  # type: ignore[list-item]
        "calendar month": RowQuery(
            range={"prop_id": prop_id(database, "Due"), "start": "2026-10-01", "end": "2026-10-31"},  # type: ignore[arg-type]
            limit=1000,
        ),
        # M147 (WIKI.md §22.4): a board's first 1,000 cards in groups, a table by week.
        "board by select (1,000 cards)": RowQuery(
            grouped=True,
            group_by={"prop_id": stage},  # type: ignore[arg-type]
            limit=1000,
        ),
        "groups by week + covers": RowQuery(
            grouped=True,
            group_by={"prop_id": prop_id(database, "Due"), "date_unit": "week"},  # type: ignore[arg-type]
            covers=True,
        ),
        # M221 (WIKI.md §34.3-2): a group in the filter with relative dates, the search in the
        # view, and calculations over every row (and per group).
        "nested groups + relative dates": RowQuery(
            sort=[{"prop_id": due}],  # type: ignore[list-item]
            filter={  # type: ignore[arg-type]
                "conditions": [
                    {
                        "prop_id": stage,
                        "op": "not_equals",
                        "value": option_id(database, "Stage", "B"),
                    }
                ],
                "groups": [
                    {
                        "combinator": "or",
                        "conditions": [
                            {"prop_id": due, "op": "equals", "value": {"relative": "this_month"}},
                            {
                                "prop_id": due,
                                "op": "on_or_after",
                                "value": {"relative": "past_days", "n": 30},
                            },
                            {"prop_id": year, "op": "gte", "value": 2020},
                        ],
                    }
                ],
            },
            tz="Asia/Tokyo",
        ),
        "search in the view": RowQuery(q="論 note", sort=[{"prop_id": "title"}]),  # type: ignore[list-item]
        "calculations on every row": RowQuery(
            calcs={
                year: "median",
                stage: "count_unique",
                due: "date_range",
                notes: "count_unique",
                "title": "count_all",
            }
        ),
        "board + calculations per group": RowQuery(
            grouped=True,
            group_by={"prop_id": stage},  # type: ignore[arg-type]
            calcs={year: "average", due: "latest", "title": "count_all"},
            limit=1000,
        ),
    }
    results: dict[str, float] = {}
    for name, q in cases.items():

        async def run(q: RowQuery = q) -> None:
            out = await databases.query(db, alice, db_id, q)
            assert out.total > 0

        results[name] = await _median_ms(run)
    print({k: round(v, 1) for k, v in results.items()})
    for name, ms in results.items():
        assert ms < ALLOWED_MS, (name, ms)


async def test_rollups_and_ids_of_5000_rows(
    client: AsyncClient, db: AsyncSession, as_user: Actor
) -> None:
    """M229 (WIKI.md §34.3-10): 5,000 rows, each linked to two of 1,000 related rows, with
    rollups worked out at the query (sorted, filtered and calculated on: every row's) and a unique
    ID (numbered when it was added)."""
    alice = await make_user(db, "alice")
    as_user(alice)
    tasks = await create_database(client, title="Tasks")
    await schema(client, tasks, {"op": "add", "name": "Hours", "type": "number"})
    database = await create_database(client)
    await schema(
        client,
        database,
        {"op": "add", "name": "Year", "type": "number"},
        {"op": "add", "name": "Stage", "type": "select", "options": [{"name": n} for n in "ABC"]},
        {"op": "add", "name": "Notes", "type": "text"},
        {"op": "add", "name": "Due", "type": "date"},
        {
            "op": "add",
            "name": "Tasks",
            "type": "relation",
            "relation": {"database_id": tasks["page_id"]},
        },
    )
    await _fill(db, database, alice.id)
    hours, rel = prop_id(tasks, "Hours"), prop_id(database, "Tasks")
    await db.execute(
        text(
            """
            INSERT INTO wiki_pages (id, parent_id, path, position, kind, title, body, version,
              head_rev_id, meta_seq, vis_seq, created_seq, props, props_text, created_by,
              updated_by)
            SELECT gen_random_uuid(), CAST(:db AS uuid), ARRAY[CAST(:db AS uuid)],
              lpad(n::text, 6, '0'), 'row', 'task ' || n, '', 1, gen_random_uuid(), 1, 1, 1,
              jsonb_build_object(CAST(:hours AS text), n % 40), '', CAST(:user AS uuid),
              CAST(:user AS uuid)
            FROM generate_series(1, 1000) AS n
            """
        ),
        {"db": tasks["page_id"], "hours": hours, "user": alice.id},
    )
    await db.execute(
        text(
            """
            INSERT INTO wiki_relations
              (src_page_id, prop_id, dst_page_id, src_database_id, position)
            SELECT r.id, CAST(:prop AS varchar), t.id, CAST(:db AS uuid), k
            FROM (SELECT id, row_number() OVER (ORDER BY position) AS n FROM wiki_pages
                  WHERE parent_id = CAST(:db AS uuid)) r
            CROSS JOIN generate_series(0, 1) AS k
            JOIN (SELECT id, row_number() OVER (ORDER BY position) AS n FROM wiki_pages
                  WHERE parent_id = CAST(:tasks AS uuid)) t ON t.n = 1 + (r.n * 7 + k * 13) % 1000
            """
        ),
        {"prop": rel, "db": database["page_id"], "tasks": tasks["page_id"]},
    )
    # The related rows' access (as a row made through the API gets it).
    await access.recompute_subtree(db, uuid.UUID(tasks["page_id"]))
    await db.commit()
    # Added to 5,000 rows: every row numbered (and its search text) in one schema change.
    start = time.perf_counter()
    await schema(
        client,
        database,
        {
            "op": "add",
            "name": "Total",
            "type": "rollup",
            "rollup": {"relation_prop_id": rel, "target_prop_id": hours, "fn": "sum"},
        },
        {
            "op": "add",
            "name": "Names",
            "type": "rollup",
            "rollup": {"relation_prop_id": rel, "target_prop_id": "title", "fn": "show_original"},
        },
        {"op": "add", "name": "ID", "type": "unique_id", "unique_id": {"prefix": "EQ"}},
    )
    numbering_ms = (time.perf_counter() - start) * 1000
    await db.refresh(alice)
    db_id = uuid.UUID(database["page_id"])
    total, names, uid = (prop_id(database, n) for n in ("Total", "Names", "ID"))
    cases = {
        "a page of 100 with its rollups": RowQuery(),
        "sorted by a rollup (every row)": RowQuery(
            sort=[{"prop_id": total, "direction": "desc"}],  # type: ignore[list-item]
        ),
        "filtered on two rollups + calculation": RowQuery(
            filter={  # type: ignore[arg-type]
                "conditions": [
                    {"prop_id": total, "op": "gte", "value": 20},
                    {"prop_id": names, "op": "contains", "value": "task 1"},
                ]
            },
            calcs={total: "average"},
        ),
        "unique ID sort + search": RowQuery(
            q="EQ-4",
            sort=[{"prop_id": uid, "direction": "desc"}],  # type: ignore[list-item]
        ),
    }
    results: dict[str, float] = {}
    for name, q in cases.items():

        async def run(q: RowQuery = q) -> None:
            out = await databases.query(db, alice, db_id, q)
            assert out.total > 0

        results[name] = await _median_ms(run)
    print({k: round(v, 1) for k, v in results.items()}, {"numbering": round(numbering_ms)})
    for name, ms in results.items():
        assert ms < ALLOWED_MS, (name, ms)
    out = await databases.query(db, alice, db_id, cases["sorted by a rollup (every row)"])
    sums = [float(r.computed[total].value or 0) for r in out.rows]  # type: ignore[union-attr, arg-type]
    assert sums == sorted(sums, reverse=True) and out.total == ROWS
