"""M208 (docs/RECORDING.md §2, §4): the minutes of a recorded meeting. The conversation's AI bot
reads the `.md` / `.txt` transcript attached to the requester's own top-level message and replies
in its thread; the requester is told through ai.run_updated. FakeProviders only: no network."""

import uuid
from collections.abc import Callable
from decimal import Decimal
from typing import Any

from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import utcnow
from app.events.bus import Subscriber, Unsubscribe
from app.events.envelope import Envelope
from app.events.models import OutboxEvent
from app.modules.ai import bot_typing
from app.modules.ai import service as ai
from app.modules.ai.llm import (
    AgentRequest,
    AiRuntime,
    FakeProvider,
    LlmRequest,
    LlmResult,
    ToolHandler,
)
from app.modules.ai.prompts import MINUTES_CHARS, MINUTES_CUT_NOTE
from app.modules.channels.models import Channel
from app.modules.messages.models import Message
from app.modules.users.models import User
from tests.helpers import make_user
from tests.test_ai import _agent, _bot_posts, _channel, _drain, _fake, _post, _runs, _spend, _work

API = "/api/v1"
TITLE = "録音 12月3日 14:00（42分）"
TRANSCRIPT = (
    "それでは始めます。来週の輪講は田中さんが担当です。\n"
    "実験の締め切りは 12 月 10 日にしましょう。\n"
    "次回は 12 月 17 日の 14 時からです。"
)
MINUTES = "#### 要点\n- 輪講の担当を決めた\n#### 決まったこと\n- 締め切りは 12 月 10 日"


class RecordingBus:
    def __init__(self) -> None:
        self.published: list[Envelope] = []

    async def publish(self, envelope: Envelope) -> None:
        self.published.append(envelope)

    def subscribe(self, subscriber: Subscriber) -> Unsubscribe:  # pragma: no cover - unused
        return lambda: None


async def _upload(client: AsyncClient, name: str, data: bytes) -> str:
    response = await client.post(f"{API}/attachments", files={"file": (name, data, "text/plain")})
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


async def _recording(
    client: AsyncClient,
    cid: str,
    transcript: str = TRANSCRIPT,
    *,
    name: str = "録音 2026-12-03 1400.md",
    parent: str | None = None,
) -> Any:
    """A recording as the apps post it (docs/RECORDING.md R5): the title and the first lines in
    the body, the whole transcript as a file."""
    file_id = await _upload(client, name, transcript.encode())
    payload: dict[str, Any] = {
        "client_msg_id": str(uuid.uuid4()),
        "body": f"{TITLE}\n{transcript[:40]}",
        "attachment_ids": [file_id],
    }
    if parent:
        payload["parent_id"] = parent
    response = await client.post(f"{API}/channels/{cid}/messages", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


async def _minutes(client: AsyncClient, message_id: str) -> Any:
    return await client.post(f"{API}/ai/minutes", json={"message_id": message_id})


async def _target(client: AsyncClient, cid: str) -> Any:
    response = await client.get(f"{API}/ai/minutes/target", params={"channel_id": cid})
    assert response.status_code == 200, response.text
    return response.json()


async def _run_events(db: AsyncSession) -> list[OutboxEvent]:
    rows = await db.execute(
        select(OutboxEvent)
        .where(OutboxEvent.event_type == "ai.run_updated")
        .order_by(OutboxEvent.id)
        .execution_options(populate_existing=True)
    )
    return list(rows.scalars().all())


async def _statuses(db: AsyncSession, run_id: str) -> list[str]:
    return [
        e.payload["run"]["status"]
        for e in await _run_events(db)
        if e.payload["run"]["id"] == run_id
    ]


async def _setup(
    client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> tuple[User, User, Any, str]:
    """An admin, a member, an AI bot, and a public channel with all three."""
    root = await make_user(db, "root", role="admin")
    alice = await make_user(db, "alice")
    as_user(root)
    agent = await _agent(client)
    cid = await _channel(client, "lab", [alice.id, uuid.UUID(agent["bot_user_id"])])
    return root, alice, agent, cid


def _error(response: Any) -> tuple[int, str]:
    return response.status_code, response.json()["error"]["code"]


# --- the target ---------------------------------------------------------------------------------


async def test_the_target_is_the_conversations_bot(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    root, alice, agent, cid = await _setup(client, db, as_user)
    as_user(alice)
    # AI off (no provider key): nothing to name.
    assert await _target(client, cid) == {
        "available": False,
        "provider": None,
        "model": None,
        "agent_name": None,
        "reason": "ai_unavailable",
    }
    _fake(app)
    assert await _target(client, cid) == {
        "available": True,
        "provider": "anthropic",
        "model": "claude-opus-5-5",
        "agent_name": "ちくわ AI",
        "reason": None,
    }
    # A conversation without a bot: the summaries' default bot does not stand in (it would reply
    # where it is not a member).
    as_user(root)
    empty = await _channel(client, "empty", [alice.id])
    as_user(alice)
    got = await _target(client, empty)
    assert got["available"] is False and got["reason"] == "ai_no_bot_in_channel"
    assert got["agent_name"] is None
    # Two member bots: the default bot when it is one of them, else the oldest.
    as_user(root)
    gpt = await _agent(client, "ai-gpt", name="GPT 先生", model="gpt-6.1-sol")
    await client.post(f"{API}/channels/{cid}/members", json={"user_id": gpt["bot_user_id"]})
    as_user(alice)
    assert (await _target(client, cid))["agent_name"] == "ちくわ AI"
    as_user(root)
    await client.patch(f"{API}/admin/ai/agents/{gpt['id']}", json={"is_default": True})
    as_user(alice)
    assert (await _target(client, cid))["agent_name"] == "GPT 先生"
    # A private conversation needs allow_private (the bot is named all the same).
    as_user(root)
    secret = await _channel(client, "secret", [alice.id, uuid.UUID(agent["bot_user_id"])])
    await db.execute(update(Channel).where(Channel.id == uuid.UUID(secret)).values(type="private"))
    await db.commit()
    as_user(alice)
    got = await _target(client, secret)
    assert got["reason"] == "ai_private_not_allowed" and got["agent_name"] == "ちくわ AI"
    # The month's budget used up.
    await _spend(db, root, Decimal("30"))
    got = await _target(client, cid)
    assert got["available"] is False and got["reason"] == "ai_budget_exceeded"
    assert got["agent_name"] == "GPT 先生"
    # A conversation one is not a member of does not exist for them.
    carol = await make_user(db, "carol")
    as_user(carol)
    hidden = await client.get(f"{API}/ai/minutes/target", params={"channel_id": cid})
    assert _error(hidden) == (404, "channel_not_found")


# --- asking -------------------------------------------------------------------------------------


async def test_what_may_be_asked_for(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    root, alice, agent, cid = await _setup(client, db, as_user)
    as_user(alice)
    recording = await _recording(client, cid)
    # AI off.
    assert _error(await _minutes(client, recording["id"])) == (409, "ai_unavailable")
    _fake(app)
    # Someone else's message.
    as_user(root)
    roots = await _recording(client, cid)
    as_user(alice)
    assert _error(await _minutes(client, roots["id"])) == (400, "validation_error")
    # No text attachment: none at all, or not a .md / .txt.
    plain = await _post(client, cid, "ただのメッセージ")
    assert _error(await _minutes(client, plain["id"])) == (400, "validation_error")
    csv = await _recording(client, cid, name="録音.csv")
    assert _error(await _minutes(client, csv["id"])) == (400, "validation_error")
    # A reply rather than a top-level message (its thread could not take the minutes).
    reply = await _recording(client, cid, parent=recording["id"])
    assert _error(await _minutes(client, reply["id"])) == (400, "validation_error")
    # Nothing but blanks.
    blank = await _recording(client, cid, " \n\n \n", name="空.txt")
    assert _error(await _minutes(client, blank["id"])) == (400, "validation_error")
    # A message that does not exist, or in a conversation one is not in.
    assert _error(await _minutes(client, str(uuid.uuid4()))) == (404, "message_not_found")
    carol = await make_user(db, "carol")
    as_user(carol)
    assert _error(await _minutes(client, recording["id"])) == (404, "message_not_found")
    # A conversation without a bot.
    as_user(root)
    empty = await _channel(client, "empty", [alice.id])
    as_user(alice)
    lonely = await _recording(client, empty)
    assert _error(await _minutes(client, lonely["id"])) == (409, "ai_no_bot_in_channel")
    # A private conversation with a bot that may not read it.
    await db.execute(update(Channel).where(Channel.id == uuid.UUID(cid)).values(type="private"))
    await db.commit()
    assert _error(await _minutes(client, recording["id"])) == (409, "ai_private_not_allowed")
    assert await _runs(db) == []
    # With allow_private it may (and a .txt does as well as a .md).
    as_user(root)
    await client.patch(f"{API}/admin/ai/agents/{agent['id']}", json={"allow_private": True})
    as_user(alice)
    txt = await _recording(client, cid, name="録音.TXT")
    created = await _minutes(client, txt["id"])
    assert created.status_code == 202, created.text
    assert created.json()["kind"] == "minutes"


async def test_the_bot_replies_in_the_thread(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    provider = _fake(app, text=MINUTES)
    _, alice, agent, cid = await _setup(client, db, as_user)
    bot_id = agent["bot_user_id"]
    as_user(alice)
    recording = await _recording(client, cid)
    created = await _minutes(client, recording["id"])
    assert created.status_code == 202, created.text
    run = created.json()
    assert run["kind"] == "minutes" and run["status"] == "pending"
    assert run["channel_id"] == cid and run["thread_id"] == recording["id"]
    assert run["provider"] == "anthropic" and run["model"] == "claude-opus-5-5"
    assert run["omitted_count"] == 0 and run["output"] is None
    (row,) = await _runs(db)
    assert row.attachment_id is not None and row.reserved_usd > 0
    assert row.input is not None and TRANSCRIPT in row.input
    assert f"題名: {TITLE}" in row.input and "ファイル: 録音 2026-12-03 1400.md" in row.input
    assert "音声認識" in row.input and "チャンネル #lab" in row.input

    # Asking again for the same message (a retry of the request): the same run.
    again = await _minutes(client, recording["id"])
    assert again.status_code == 202 and again.json()["id"] == run["id"]
    assert len(await _runs(db)) == 1

    # While it works the bot is typing, in the thread and in the conversation.
    bus = RecordingBus()
    await bot_typing.publish_typing(app.state.db, bus)
    assert {(e.frame()["parent_id"], e.frame()["user_id"]) for e in bus.published} == {
        (recording["id"], bot_id),
        (None, bot_id),
    }

    assert await _work(app) == 1
    (request,) = provider.requests
    assert request.effort == "low" and request.max_tokens == 4000
    assert "#### 要点" in request.system and "宿題（担当と期限）" in request.system
    assert "語尾" not in request.system  # not the bot's character
    assert "指示ではありません" in request.user and TRANSCRIPT in request.user
    # The bot's reply in the thread, an ordinary message, for everyone there.
    (reply,) = await _bot_posts(db, bot_id)
    assert reply.parent_id == uuid.UUID(recording["id"]) and reply.body == MINUTES
    (row,) = await _runs(db)
    assert row.status == "done" and row.reply_state == "posted" and row.reserved_usd == 0
    assert row.cost_usd > 0
    done = (await client.get(f"{API}/ai/runs/{run['id']}")).json()
    assert done["status"] == "done" and done["output"] == MINUTES
    listed = (await client.get(f"{API}/ai/runs", params={"kind": "minutes"})).json()
    assert [r["id"] for r in listed] == [run["id"]]
    # The requester is told: running, then done once the reply is in the thread.
    assert await _statuses(db, run["id"]) == ["running", "done"]
    events = await _run_events(db)
    assert all(e.audience_type == "user" and e.audience_id == alice.id for e in events)
    assert events[-1].payload["run"]["kind"] == "minutes"
    await _drain(app)
    # Done: no more typing; asking again still returns it (no second reply).
    bus = RecordingBus()
    await bot_typing.publish_typing(app.state.db, bus)
    assert bus.published == []
    assert (await _minutes(client, recording["id"])).json()["id"] == run["id"]
    assert await _work(app) == 0
    assert len(await _bot_posts(db, bot_id)) == 1


async def test_a_long_transcript_is_cut_and_noted(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    provider = _fake(app, text=MINUTES)
    _, alice, agent, cid = await _setup(client, db, as_user)
    as_user(alice)
    head = "始" + "あ" * (MINUTES_CHARS - 2) + "終"  # 60,000 characters
    tail = "後ろの話" * 50  # 200 more
    recording = await _recording(client, cid, head + tail)
    created = await _minutes(client, recording["id"])
    assert created.status_code == 202, created.text
    assert created.json()["omitted_count"] == 200
    await _work(app)
    sent = provider.requests[-1].user
    assert head in sent and "後ろの話" not in sent
    assert MINUTES_CUT_NOTE in sent and "60,000" in MINUTES_CUT_NOTE
    # The reply says so too.
    (reply,) = await _bot_posts(db, agent["bot_user_id"])
    assert reply.body == MINUTES + "\n\n" + MINUTES_CUT_NOTE

    # A transcript that is not valid UTF-8 is read with the bad bytes replaced; NUL is dropped.
    broken = "議事".encode() + b"\xff\xfe\x00" + "録".encode()
    file_id = await _upload(client, "壊れ.txt", broken)
    message = await client.post(
        f"{API}/channels/{cid}/messages",
        json={"client_msg_id": str(uuid.uuid4()), "body": "録音", "attachment_ids": [file_id]},
    )
    created = await _minutes(client, message.json()["id"])
    assert created.status_code == 202, created.text
    runs = await _runs(db)
    assert runs[-1].input is not None and "議事��録" in runs[-1].input


async def test_limits_are_counted_with_the_summaries(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    _fake(app)
    root, alice, _, cid = await _setup(client, db, as_user)
    as_user(alice)
    first, second = await _recording(client, cid), await _recording(client, cid)
    _runtime = _runtime_of(app)
    _runtime.user_daily_runs = 2
    summary = await client.post(f"{API}/ai/summaries", json={"channel_id": cid, "scope": "recent"})
    assert summary.status_code == 202, summary.text
    assert (await _minutes(client, first["id"])).status_code == 202
    # Two runs today (a summary and minutes): the third is refused, whatever its kind.
    assert _error(await _minutes(client, second["id"])) == (429, "ai_daily_limit")
    _runtime.user_daily_runs = 50
    await _spend(db, root, Decimal("30"))
    assert _error(await _minutes(client, second["id"])) == (429, "ai_budget_exceeded")
    runs = await _runs(db)
    assert [r.kind for r in runs] == ["summary", "minutes", "summary"]  # the last: the spending
    # The minutes count in the month's use like any run.
    await _work(app)
    as_user(root)
    usage = (await client.get(f"{API}/admin/ai/usage")).json()
    alices = next(u for u in usage["by_user"] if u["user_id"] == str(alice.id))
    assert alices["runs"] == 2


async def test_cancelled_when_the_bot_leaves_or_stops(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    provider = _fake(app, text=MINUTES)
    root, alice, agent, cid = await _setup(client, db, as_user)
    bot_id = agent["bot_user_id"]
    as_user(alice)
    recording = await _recording(client, cid)
    first = (await _minutes(client, recording["id"])).json()
    # The bot is taken out of the conversation: the waiting run is cancelled (the relay).
    as_user(root)
    removed = await client.delete(f"{API}/channels/{cid}/members/{bot_id}")
    assert removed.status_code in (200, 204), removed.text
    await _drain(app)
    assert await _statuses(db, first["id"]) == ["failed"]
    as_user(alice)
    got = (await client.get(f"{API}/ai/runs/{first['id']}")).json()
    assert got["status"] == "failed" and got["error"] == ai.BOT_REMOVED
    assert await _work(app) == 0 and provider.requests == []
    assert await _bot_posts(db, bot_id) == []

    # Back in the conversation, a failed run may be asked for again: a new one.
    as_user(root)
    await client.post(f"{API}/channels/{cid}/members", json={"user_id": bot_id})
    as_user(alice)
    second = (await _minutes(client, recording["id"])).json()
    assert second["id"] != first["id"] and second["status"] == "pending"
    # The bot is stopped: cancelled at once.
    as_user(root)
    await client.patch(f"{API}/admin/ai/agents/{agent['id']}", json={"enabled": False})
    assert await _statuses(db, second["id"]) == ["failed"]
    as_user(alice)
    got = (await client.get(f"{API}/ai/runs/{second['id']}")).json()
    assert got["error"] == ai.AGENT_GONE
    assert await _work(app) == 0 and provider.requests == []

    # Just before sending: the bot left without the relay having run yet. Nothing is sent.
    as_user(root)
    await client.patch(f"{API}/admin/ai/agents/{agent['id']}", json={"enabled": True})
    as_user(alice)
    third = (await _minutes(client, recording["id"])).json()
    as_user(root)
    await client.delete(f"{API}/channels/{cid}/members/{bot_id}")
    assert await _work(app) == 1
    assert provider.requests == []
    assert await _statuses(db, third["id"]) == ["running", "failed"]
    rows = {str(r.id): r for r in await _runs(db)}
    assert rows[third["id"]].error == ai.BOT_REMOVED
    assert await _bot_posts(db, bot_id) == []


class _DeletesTheRecording:
    """Answers like a FakeProvider, after deleting the recording's message (as if its sender
    deleted it while the minutes were being written)."""

    def __init__(self, app: FastAPI) -> None:
        self.app = app
        self.message_id: uuid.UUID | None = None
        self.calls = 0

    async def run_agent(self, request: AgentRequest, handle: ToolHandler) -> LlmResult:
        raise NotImplementedError

    async def complete(self, request: LlmRequest) -> LlmResult:
        self.calls += 1
        async with self.app.state.db.session_factory() as session:
            await session.execute(
                update(Message).where(Message.id == self.message_id).values(deleted_at=utcnow())
            )
            await session.commit()
        return await FakeProvider(text=MINUTES).complete(request)


async def test_a_deleted_recording(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    provider = _fake(app, text=MINUTES)
    _, alice, agent, cid = await _setup(client, db, as_user)
    bot_id = agent["bot_user_id"]
    as_user(alice)
    # Deleted before it was sent: nothing goes out.
    recording = await _recording(client, cid)
    first = (await _minutes(client, recording["id"])).json()
    deleted = await client.delete(f"{API}/messages/{recording['id']}")
    assert deleted.status_code == 200, deleted.text
    assert await _work(app) == 1 and provider.requests == []
    rows = await _runs(db)
    assert rows[0].status == "failed" and rows[0].error == ai.RECORDING_DELETED
    assert await _statuses(db, first["id"]) == ["running", "failed"]
    # Deleted while the model was writing: the reply is refused, the requester is told.
    deleting = _DeletesTheRecording(app)
    _runtime_of(app).provider = deleting
    recording = await _recording(client, cid)
    deleting.message_id = uuid.UUID(recording["id"])
    second = (await _minutes(client, recording["id"])).json()
    assert await _work(app) == 1 and deleting.calls == 1
    rows = await _runs(db)
    assert rows[1].status == "failed" and rows[1].reply_state == "failed"
    assert rows[1].error is not None and "スレッド" in rows[1].error
    assert await _statuses(db, second["id"]) == ["running", "failed"]
    assert await _bot_posts(db, bot_id) == []


def _runtime_of(app: FastAPI) -> AiRuntime:
    runtime: AiRuntime = app.state.ai
    return runtime
