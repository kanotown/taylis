"""Semantic search over the database (M204, docs/SEMANTIC_SEARCH.md §2, §4) with the fake embedder
(tests/semantic_helpers.py): the indexing loop (new, edited, deleted, short messages, newest
first, another model's rows), loading the vectors at start, the status, the errors, and what the
search returns: only messages the caller can read now, as the message search decides it."""

import asyncio
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.channels.models import Channel, ChannelMember
from app.modules.semantic import indexer
from app.modules.semantic.models import MessageEmbedding
from app.modules.semantic.runtime import SemanticRuntime
from app.modules.users.models import User
from tests.helpers import make_user
from tests.semantic_helpers import FakeEmbedder, ready_runtime

API = "/api/v1"


async def _channel(client: AsyncClient, name: str, type: str = "public") -> str:
    response = await client.post(f"{API}/channels", json={"name": name, "type": type})
    assert response.status_code in (200, 201), response.text
    return str(response.json()["id"])


async def _post(client: AsyncClient, channel_id: str, body: str) -> dict[str, Any]:
    response = await client.post(
        f"{API}/channels/{channel_id}/messages",
        json={"client_msg_id": str(uuid.uuid4()), "body": body},
    )
    assert response.status_code == 201, response.text
    result: dict[str, Any] = response.json()
    return result


async def _drain(app: FastAPI, runtime: SemanticRuntime) -> int:
    """Rounds of the loop until it has nothing to do; how many rounds did something."""
    rounds = 0
    for _ in range(50):
        if not await indexer.step(app.state.db.session_factory, runtime):
            return rounds
        rounds += 1
    raise AssertionError("the indexing loop never ran out of work")


async def _rows(app: FastAPI) -> dict[uuid.UUID, MessageEmbedding]:
    async with app.state.db.session_factory() as session:
        rows = (await session.execute(select(MessageEmbedding))).scalars()
        return {r.message_id: r for r in rows}


async def _semantic(client: AsyncClient, q: str, **params: Any) -> dict[str, Any]:
    response = await client.get(f"{API}/search/semantic", params={"q": q, **params})
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


def _bodies(result: dict[str, Any]) -> list[str]:
    return sorted(hit["message"]["body"] for hit in result["items"])


async def test_the_loop_embeds_new_edited_and_short_messages_and_drops_deleted_ones(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    alice = await make_user(db, "alice")
    as_user(alice)
    general = await _channel(client, "general")
    fake = FakeEmbedder()
    runtime = ready_runtime(app, fake)
    index = runtime.index
    assert index is not None

    long_one = await _post(client, general, f"GPU の予約は <@{alice.id}> さんに聞いてください")
    short = await _post(client, general, "了解です")
    gone = await _post(client, general, "この投稿はあとで消します")
    await _drain(app, runtime)

    rows = await _rows(app)
    ids = {m["id"] for m in (long_one, short, gone)}
    assert {str(k) for k in rows} == ids
    assert all(r.model == "fake-embedder" for r in rows.values())
    first = rows[uuid.UUID(long_one["id"])]
    assert first.vec is not None and len(first.vec) == fake.dim
    # The row records the version of the body it was made from (here: the post itself).
    assert first.updated_at == datetime.fromisoformat(long_one["created_at"])
    # Too short once mentions read as names: looked at (a row without a vector), not embedded.
    assert rows[uuid.UUID(short["id"])].vec is None
    assert len(index) == 2 and uuid.UUID(short["id"]) not in index
    # Mentions read as names, and only the texts long enough were given to the model.
    embedded = [t for call in fake.passages for t in call]
    assert "GPU の予約は @Alice さんに聞いてください" in embedded
    assert "了解です" not in embedded
    assert runtime.progress.backlog_done is True

    # After the backlog, the changes come through the channel's seq: a new post, an edit (a new
    # vector from the new body), a deletion (row and vector removed).
    fake.passages.clear()
    newer = await _post(client, general, "新しい投稿：機材予約のチャンネルを作りました")
    edited = await client.patch(
        f"{API}/messages/{long_one['id']}", json={"body": "GPU の予約は機材予約チャンネルで"}
    )
    assert edited.status_code == 200, edited.text
    assert (await client.delete(f"{API}/messages/{gone['id']}")).status_code == 200
    assert await _drain(app, runtime) >= 1
    assert sorted(t for call in fake.passages for t in call) == sorted(
        ["新しい投稿：機材予約のチャンネルを作りました", "GPU の予約は機材予約チャンネルで"]
    )
    rows = await _rows(app)
    assert uuid.UUID(gone["id"]) not in rows and uuid.UUID(gone["id"]) not in index
    assert uuid.UUID(newer["id"]) in index
    again = rows[uuid.UUID(long_one["id"])]
    assert again.updated_at == datetime.fromisoformat(edited.json()["edited_at"])
    assert again.vec != first.vec

    # A short message edited to a long one gets its vector; nothing left to do afterwards.
    await client.patch(
        f"{API}/messages/{short['id']}", json={"body": "了解です、明日の 10 時に伺います"}
    )
    await _drain(app, runtime)
    assert uuid.UUID(short["id"]) in index
    fake.passages.clear()
    assert await indexer.step(app.state.db.session_factory, runtime) == 0
    assert fake.passages == []

    # The status counts: every live message has a current row.
    await indexer.refresh_counts(app.state.db.session_factory, runtime)
    assert (runtime.counts.indexed, runtime.counts.total) == (3, 3)


async def test_the_backlog_goes_newest_first_in_batches(
    app: FastAPI,
    client: AsyncClient,
    db: AsyncSession,
    as_user: Callable[[User], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    alice = await make_user(db, "alice")
    as_user(alice)
    general = await _channel(client, "general")
    posted = [await _post(client, general, f"研究室のお知らせ その {i} です") for i in range(5)]
    fake = FakeEmbedder()
    runtime = ready_runtime(app, fake)
    monkeypatch.setattr(indexer, "BATCH", 2)
    monkeypatch.setattr(indexer, "PAGE", 3)

    await indexer.step(app.state.db.session_factory, runtime)
    assert fake.passages == [["研究室のお知らせ その 4 です", "研究室のお知らせ その 3 です"]]
    # A message posted while the backlog is under way goes first, then the backlog goes on.
    posted.append(await _post(client, general, "新着：今日の輪講は中止です"))
    await _drain(app, runtime)
    assert fake.passages == [
        ["研究室のお知らせ その 4 です", "研究室のお知らせ その 3 です"],
        ["新着：今日の輪講は中止です", "研究室のお知らせ その 2 です"],
        ["研究室のお知らせ その 1 です", "研究室のお知らせ その 0 です"],
    ]
    assert {str(k) for k in await _rows(app)} == {m["id"] for m in posted}


async def test_rows_of_another_model_are_made_again_and_loading_skips_deleted_ones(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    alice = await make_user(db, "alice")
    as_user(alice)
    general = await _channel(client, "general")
    kept = await _post(client, general, "装置の使い方の動画をアップしました")
    removed = await _post(client, general, "古いマニュアルは使わないでください")
    runtime = ready_runtime(app)
    await _drain(app, runtime)

    # Deleted while the server was off: the change feed never sees it; loading removes its row.
    assert (await client.delete(f"{API}/messages/{removed['id']}")).status_code == 200
    loaded = await indexer.load_index(app.state.db.session_factory, "fake-embedder", 64)
    assert len(loaded) == 1 and uuid.UUID(kept["id"]) in loaded
    assert set(await _rows(app)) == {uuid.UUID(kept["id"])}
    # Another model's vectors are not loaded.
    assert len(await indexer.load_index(app.state.db.session_factory, "other-model", 64)) == 0

    # SEMANTIC_MODEL changed: every row is made again with the new model.
    class OtherModel(FakeEmbedder):
        model = "other-model"

    other = OtherModel()
    fresh = ready_runtime(app, other)
    await _drain(app, fresh)
    assert other.passages == [["装置の使い方の動画をアップしました"]]
    assert {r.model for r in (await _rows(app)).values()} == {"other-model"}


async def test_run_gets_ready_and_indexes(
    app: FastAPI,
    client: AsyncClient,
    db: AsyncSession,
    as_user: Callable[[User], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    alice = await make_user(db, "alice")
    as_user(alice)
    general = await _channel(client, "general")
    await _post(client, general, "来週の輪講の資料を共有ドライブに置きました")
    monkeypatch.setattr(indexer, "IDLE_SECONDS", 0.01)
    monkeypatch.setattr(indexer, "RETRY_SECONDS", 0.01)
    fake = FakeEmbedder()
    runtime = SemanticRuntime(
        enabled=True, model_id="cl-nagoya/ruri-v3-30m", model_dir="", threads=1
    )
    attempts: list[str] = []

    def prepare(rt: SemanticRuntime, spec: Any) -> FakeEmbedder:
        attempts.append(spec.id)
        if len(attempts) == 1:
            raise OSError("no route to huggingface.co")  # retried later
        return fake

    stop = asyncio.Event()
    task = asyncio.create_task(
        indexer.run(app.state.db.session_factory, runtime, stop, prepare=prepare)
    )
    try:
        for _ in range(500):
            if runtime.ready and runtime.progress.backlog_done:
                break
            await asyncio.sleep(0.01)
        assert runtime.ready and runtime.error is None
        assert attempts == ["cl-nagoya/ruri-v3-30m", "cl-nagoya/ruri-v3-30m"]
        assert runtime.index is not None and len(runtime.index) == 1
        assert runtime.counts.total == 1
    finally:
        stop.set()
        await asyncio.wait_for(task, timeout=5)

    unknown = SemanticRuntime(enabled=True, model_id="no/such-model", model_dir="", threads=1)
    await indexer.run(app.state.db.session_factory, unknown, asyncio.Event())
    assert unknown.error == "unknown_model" and not unknown.ready


async def test_status_and_errors(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    admin = await make_user(db, "admin", role="admin")
    member = await make_user(db, "member")
    as_user(member)

    # Off (the default): said so, and the search answers 409.
    assert app.state.semantic.enabled is False
    status = await client.get(f"{API}/search/semantic/status")
    assert status.status_code == 200
    assert status.json() == {
        "enabled": False,
        "ready": False,
        "model": None,
        "indexed": None,
        "total": None,
    }
    off = await client.get(f"{API}/search/semantic", params={"q": "GPU の予約"})
    assert off.status_code == 409 and off.json()["error"]["code"] == "semantic_search_disabled"

    # On, while the model loads: not ready, 503.
    loading = SemanticRuntime(
        enabled=True, model_id="cl-nagoya/ruri-v3-30m", model_dir="", threads=1
    )
    app.state.semantic = loading
    assert (await client.get(f"{API}/search/semantic/status")).json()["ready"] is False
    busy = await client.get(f"{API}/search/semantic", params={"q": "GPU の予約"})
    assert busy.status_code == 503 and busy.json()["error"]["code"] == "semantic_search_not_ready"

    # Ready: the counts only for those who manage AI.
    runtime = ready_runtime(app)
    runtime.counts.indexed, runtime.counts.total = 7, 9
    shown = (await client.get(f"{API}/search/semantic/status")).json()
    assert shown == {
        "enabled": True,
        "ready": True,
        "model": "fake-embedder",
        "indexed": None,
        "total": None,
    }
    as_user(admin)
    shown = (await client.get(f"{API}/search/semantic/status")).json()
    assert (shown["indexed"], shown["total"]) == (7, 9)

    # The query: 1 to 200 characters, not only spaces.
    for bad in ("", " " * 3, "x" * 201):
        response = await client.get(f"{API}/search/semantic", params={"q": bad})
        assert response.status_code == 422, bad
        assert response.json()["error"]["code"] == "validation_error"
    assert (
        await client.get(f"{API}/search/semantic", params={"q": "GPU", "limit": 51})
    ).status_code == 422
    # Modifiers alone, or one naming nothing visible: nothing to compare, nothing found.
    assert (await _semantic(client, f"from:@{admin.username}"))["items"] == []
    assert (await _semantic(client, "GPU in:#nowhere"))["items"] == []


async def _empty_archive(db: AsyncSession, channel_id: str) -> None:
    """As a Slack import leaves it: archived, and nobody is a member."""
    await db.execute(
        update(Channel)
        .where(Channel.id == uuid.UUID(channel_id))
        .values(archived_at=datetime.now(UTC))
    )
    await db.execute(
        ChannelMember.__table__.delete().where(  # type: ignore[attr-defined]
            ChannelMember.channel_id == uuid.UUID(channel_id)
        )
    )
    await db.commit()


async def test_only_what_the_caller_can_read_now_as_the_message_search_decides(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    alice = await make_user(db, "alice")
    bob = await make_user(db, "bob")
    guest = await make_user(db, "guest", role="guest")
    as_user(bob)
    general = await _channel(client, "general")
    lounge = await _channel(client, "lounge")
    imported = await _channel(client, "old-project")
    secret = await _channel(client, "secret", type="private")
    await client.post(f"{API}/channels/{general}/members", json={"user_id": str(alice.id)})
    await client.post(f"{API}/channels/{general}/members", json={"user_id": str(guest.id)})
    await _post(client, general, "実験の記録 general")
    await _post(client, lounge, "実験の記録 lounge")
    await _post(client, imported, "実験の記録 old-project")
    await _post(client, secret, "実験の記録 secret")
    dm = (await client.post(f"{API}/dms", json={"user_ids": [str(guest.id)]})).json()["id"]
    await _post(client, dm, "実験の記録 dm")
    later_deleted = await _post(client, general, "実験の記録 deleted later")
    await _empty_archive(db, imported)
    fake = FakeEmbedder()
    runtime = ready_runtime(app, fake)
    await _drain(app, runtime)
    assert runtime.index is not None and len(runtime.index) == 6

    # Deleted after it was indexed (the loop has not run since): the database check leaves it out.
    as_user(bob)
    assert (await client.delete(f"{API}/messages/{later_deleted['id']}")).status_code == 200

    # A member: their channels, and the public ones they have not joined (archived too); never
    # the private channel or the DM they are not in.
    as_user(alice)
    found = await _semantic(client, "実験の記録")
    assert _bodies(found) == ["実験の記録 general", "実験の記録 lounge", "実験の記録 old-project"]
    assert fake.queries[-1] == "実験の記録"
    scores = [hit["score"] for hit in found["items"]]
    assert scores == sorted(scores, reverse=True) and all(-1 <= s <= 1.0001 for s in scores)
    assert found["items"][0]["message"]["channel_id"] in {general, lounge, imported}
    # The channels of hits alice is not in, named as the message search names them.
    rows = {c["id"]: c for c in found["channels"]}
    assert set(rows) == {lounge, imported}
    assert rows[imported]["archived"] is True and all(
        c["membership"] is None for c in rows.values()
    )

    # Narrowed: to a channel (public unjoined too), with in:#, and with from:@.
    assert _bodies(await _semantic(client, "実験", channel_id=lounge)) == ["実験の記録 lounge"]
    assert _bodies(await _semantic(client, "実験 in:#old-project")) == ["実験の記録 old-project"]
    assert _bodies(await _semantic(client, f"実験 from:@{alice.username}")) == []
    assert len((await _semantic(client, "実験の記録", limit=1))["items"]) == 1
    for unreadable in (secret, dm):
        response = await client.get(
            f"{API}/search/semantic", params={"q": "実験", "channel_id": unreadable}
        )
        assert response.status_code == 403
    assert (await _semantic(client, "実験 in:#secret"))["items"] == []

    # A guest: only their own conversations; public channels they are not in stay out of reach.
    as_user(guest)
    mine = await _semantic(client, "実験の記録")
    assert _bodies(mine) == ["実験の記録 dm", "実験の記録 general"]
    assert mine["channels"] == []
    response = await client.get(
        f"{API}/search/semantic", params={"q": "実験", "channel_id": lounge}
    )
    assert response.status_code == 403

    # Bob, in the private channel: it is his to search.
    as_user(bob)
    assert "実験の記録 secret" in _bodies(await _semantic(client, "実験の記録"))
