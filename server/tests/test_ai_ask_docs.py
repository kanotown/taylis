"""M202 (docs/AI.md §17): 「AI に聞く」 also over wiki pages and drive files — found by the
question's words with the searches' own rules, numbered after the messages, private ones only for
a bot allowed private conversations (and counted otherwise), checked again before sending, and
cited in `doc_sources`. FakeProviders only: no network."""

import re
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import select, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.ai import ask, prompts
from app.modules.ai.llm import LlmRequest
from app.modules.ai.models import AiRun
from app.modules.drive import texts
from app.modules.messages.models import Message
from app.modules.search import repository as search_repo
from app.modules.users.models import User
from tests.drive_helpers import act_as, drive_settings, folder, location, upload, workspace_root
from tests.helpers import make_user
from tests.test_ai import _agent, _channel, _fake, _post, _work
from tests.wiki_helpers import create_page, set_access

API = "/api/v1"
FIXTURES = Path(__file__).parent / "fixtures" / "drive_text"
DAY = r"\d{4}-\d{2}-\d{2}"


@pytest.fixture
def as_user(app: FastAPI) -> Callable[[User], None]:
    # The user loaded in the request's own session, as the real authentication does: the
    # retrieval must not touch it after a rollback.
    return act_as(app)


async def _index(app: FastAPI) -> None:
    """The drive's text step until nothing is due (docs/DRIVE.md §29)."""
    for _ in range(100):
        if not await texts.process_due(
            app.state.db.session_factory, app.state.settings, app.state.blobs
        ):
            return
    raise AssertionError("the drive's texts were never all read")


async def _ask(client: AsyncClient, q: str, **extra: Any) -> Any:
    response = await client.post(f"{API}/ai/ask", json={"q": q, "tz_offset_minutes": 540, **extra})
    assert response.status_code == 202, response.text
    return response.json()


def _number(request: LlmRequest, needle: str) -> int:
    line = next(x for x in request.user.splitlines() if needle in x and re.match(r"\[\d+\] ", x))
    found = re.match(r"\[(\d+)\]", line)
    assert found is not None
    return int(found.group(1))


def _cite(*needles: str) -> Callable[[LlmRequest], str]:
    def reply(request: LlmRequest) -> str:
        return "答えです " + "".join(f"[{_number(request, n)}]" for n in needles) + " [99]"

    return reply


def _numbers(request: LlmRequest) -> list[int]:
    return [int(m.group(1)) for m in re.finditer(r"^\[(\d+)\] ", request.user, re.MULTILINE)]


async def _stored(db: AsyncSession, run_id: str) -> AiRun:
    rows = await db.execute(
        select(AiRun).where(AiRun.id == uuid.UUID(run_id)).execution_options(populate_existing=True)
    )
    return rows.scalar_one()


async def _setup(
    app: FastAPI,
    client: AsyncClient,
    db: AsyncSession,
    as_user: Callable[[User], None],
    *,
    allow_private: bool = False,
) -> tuple[User, User, Any, str]:
    """An admin, a member, the default bot, and #general with the member."""
    drive_settings(app)
    root = await make_user(db, "root", role="admin")
    alice = await make_user(db, "alice")
    as_user(root)
    agent = await _agent(client, allow_private=allow_private)
    general = await _channel(client, "general", [alice.id])
    return root, alice, agent, general


async def test_pages_and_files_are_sent_numbered_after_the_messages(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    provider = _fake(app)
    _, alice, _, general = await _setup(app, client, db, as_user)
    as_user(alice)
    message = await _post(client, general, "GPU サーバの予約は田中さんに頼む")
    manual = await create_page(client, title="研究室の手引き", body="ようこそ")
    long_body = (
        "前置きの文。" * 100 + "GPU サーバは予約制です。**太字** も残る。" + "後の文。" * 300
    )
    page = await create_page(
        client, parent_id=manual["id"], title="GPU サーバの使い方", body=long_body
    )
    root_folder = await workspace_root(client)
    year = await folder(client, root_folder, "2025 年度")
    ops = await upload(
        client, year, "サーバ運用.txt", "GPU サーバの電源は月曜に落とします".encode()
    )
    await upload(client, root_folder, "予約表.txt", "サーバの予約表は廊下に貼る".encode())
    report = await upload(
        client, root_folder, "四半期報告.pdf", (FIXTURES / "report.pdf").read_bytes()
    )
    await _index(app)

    provider.reply = _cite("田中さんに頼む", "GPU サーバの使い方", "サーバ運用.txt")
    created = await _ask(client, "GPU サーバの予約")
    assert created["doc_sources"] == [] and created["omitted_count"] == 0
    await _work(app)
    sent = provider.requests[-1]
    assert "「ドキュメント /」で始まる資料" in sent.system
    assert "ドキュメントのページ、ドライブのファイル" in sent.user
    # Numbered together: the messages first, then the pages, then the files.
    numbers = _numbers(sent)
    assert numbers == list(range(1, len(numbers) + 1))
    message_n = _number(sent, "田中さんに頼む")
    page_n = _number(sent, "GPU サーバの使い方")
    file_n = _number(sent, "サーバ運用.txt")
    assert message_n < page_n < file_n
    lines = sent.user.splitlines()
    page_line = next(x for x in lines if x.startswith(f"[{page_n}] "))
    assert re.fullmatch(
        rf"\[{page_n}\] ドキュメント / 研究室の手引き / GPU サーバの使い方（{DAY} 更新）:",
        page_line,
    )
    # Its text: from just before the word found, cut ("…"), the Markdown kept, at most 1,200.
    piece = lines[lines.index(page_line) + 1]
    assert piece.startswith("…") and piece.endswith("…")
    assert piece.index("GPU サーバは予約制です。**太字** も残る。") == 1 + prompts.ASK_DOC_BEFORE
    assert len(piece) <= prompts.ASK_DOC_TEXT_CHARS + 2
    file_line = next(x for x in lines if x.startswith(f"[{file_n}] "))
    assert re.fullmatch(
        rf"\[{file_n}\] ドライブ / 研究室ドライブ / 2025 年度 / サーバ運用.txt（{DAY} 更新）:",
        file_line,
    )
    assert lines[lines.index(file_line) + 1] == "GPU サーバの電源は月曜に落とします"
    assert "予約表は廊下" in sent.user  # found and sent, though not cited

    done = (await client.get(f"{API}/ai/runs/{created['id']}")).json()
    assert [s["message_id"] for s in done["sources"]] == [message["id"]]
    # Only what the answer cites, in number order; the server's own mark stays out.
    assert [s["n"] for s in done["doc_sources"]] == [page_n, file_n]
    page_source, file_source = done["doc_sources"]
    assert page_source == {
        "n": page_n,
        "kind": "page",
        "title": "GPU サーバの使い方",
        "path": "ドキュメント / 研究室の手引き",
        "page_id": page["id"],
        "file_id": None,
        "location_id": None,
        "page_number": None,
        "updated_at": page_source["updated_at"],
        "excerpt": page_source["excerpt"],
    }
    assert "GPU サーバは予約制" in page_source["excerpt"]
    assert page_source["excerpt"].startswith("…")
    assert file_source["kind"] == "file" and file_source["title"] == "サーバ運用.txt"
    assert file_source["path"] == "ドライブ / 研究室ドライブ / 2025 年度"
    assert file_source["file_id"] == ops["id"] and file_source["location_id"] == ops["location_id"]
    assert file_source["page_id"] is None and file_source["page_number"] is None
    assert "電源は月曜" in file_source["excerpt"]
    # The event carries them too.
    listed = (await client.get(f"{API}/ai/runs", params={"kind": "ask"})).json()
    assert [s["n"] for s in listed[0]["doc_sources"]] == [page_n, file_n]

    # A PDF: the page the text sent is on (p.2), for the app to open it there.
    provider.reply = _cite("四半期報告.pdf")
    pdf = await _ask(client, "共振器の品質係数")
    await _work(app)
    sent = provider.requests[-1]
    pdf_line = next(x for x in sent.user.splitlines() if "四半期報告.pdf" in x)
    assert re.search(rf"四半期報告.pdf（{DAY} 更新、p\.2）:$", pdf_line)
    (cited,) = (await client.get(f"{API}/ai/runs/{pdf['id']}")).json()["doc_sources"]
    assert cited["file_id"] == report["id"] and cited["page_number"] == 2
    assert (
        cited["n"] == 1 and (await client.get(f"{API}/ai/runs/{pdf['id']}")).json()["sources"] == []
    )


async def test_private_pages_and_files_need_allow_private(
    app: FastAPI,
    client: AsyncClient,
    db: AsyncSession,
    as_user: Callable[[User], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(prompts, "ASK_PAGES", 5)
    monkeypatch.setattr(prompts, "ASK_FILES", 5)
    provider = _fake(app)
    root, alice, agent, _ = await _setup(app, client, db, as_user)
    bob = await make_user(db, "bob")
    as_user(root)
    lounge = await _channel(client, "lounge", [alice.id])
    secret = await _channel(client, "secret", [alice.id], type="private")
    as_user(bob)
    await create_page(client, title="ボブのメモ", body="予算の申請 ボブだけ", access_="private")
    as_user(alice)
    shared = await create_page(client, title="予算の手引き", body="予算の申請は来月 公開")
    await create_page(client, title="自分用", body="予算の申請 自分だけ", access_="private")
    two = await create_page(client, title="二人用", body="予算の申請 二人だけ")
    await set_access(
        client,
        two["id"],
        [("user", str(alice.id), "full"), ("user", str(bob.id), "view")],
        inherit=False,
    )
    await upload(client, await workspace_root(client), "全体.txt", "予算の申請 研究室".encode())
    public_drive = await location(client, "channel", channel_id=lounge)
    await upload(client, public_drive["root_id"], "公開.txt", "予算の申請 lounge".encode())
    secret_drive = await location(client, "channel", channel_id=secret)
    await upload(client, secret_drive["root_id"], "秘密.txt", "予算の申請 secret".encode())
    mine = await location(client, "me")
    await upload(client, mine["root_id"], "私物.txt", "予算の申請 マイドライブ".encode())
    await _index(app)

    # Without allow_private: the pages every member reads (a `workspace` entry), 研究室ドライブ
    # and a public channel's drive; the private page, the page for two, the private channel's
    # drive and マイドライブ are counted, not sent. Bob's page is not Alice's to count.
    created = await _ask(client, "予算の申請")
    assert created["omitted_count"] == 4
    await _work(app)
    sent = provider.requests[-1].user
    for found in ("来月 公開", "研究室", "lounge"):
        assert found in sent
    for hidden in ("自分だけ", "二人だけ", "secret", "マイドライブ", "ボブだけ"):
        assert hidden not in sent
    assert "非公開のページ・ファイルの 4 件" in sent
    stored = await _stored(db, created["id"])
    assert stored.doc_sources is not None
    assert {s["title"]: s["private"] for s in stored.doc_sources} == {
        "予算の手引き": False,
        "全体.txt": False,
        "公開.txt": False,
    }
    # Messages and documents counted together.
    as_user(root)
    await _post(client, secret, "予算の申請 内緒の話")
    as_user(alice)
    both = await _ask(client, "予算の申請")
    assert both["omitted_count"] == 5
    await _work(app)

    # With allow_private: all of them are sent (and marked private where they are).
    as_user(root)
    await client.patch(f"{API}/admin/ai/agents/{agent['id']}", json={"allow_private": True})
    as_user(alice)
    allowed = await _ask(client, "予算の申請")
    assert allowed["omitted_count"] == 0
    await _work(app)
    sent = provider.requests[-1].user
    for found in ("自分だけ", "二人だけ", "secret", "マイドライブ", "来月 公開"):
        assert found in sent
    assert "ボブだけ" not in sent
    stored = await _stored(db, allowed["id"])
    assert stored.doc_sources is not None
    marks = {s["title"]: s["private"] for s in stored.doc_sources}
    assert marks == {
        "予算の手引き": False,
        "自分用": True,
        "二人用": True,
        "全体.txt": False,
        "公開.txt": False,
        "秘密.txt": True,
        "私物.txt": True,
    }
    assert shared["id"] in {s["page_id"] for s in stored.doc_sources}
    paths = {s["title"]: s["path"] for s in stored.doc_sources}
    assert paths["公開.txt"] == "ドライブ / #lounge"
    assert paths["秘密.txt"] == "ドライブ / #secret"
    assert paths["私物.txt"] == "ドライブ / マイドライブ"


async def test_taking_allow_private_away_and_narrowed_access_stop_the_question(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    provider = _fake(app)
    root, alice, agent, _ = await _setup(app, client, db, as_user, allow_private=True)
    as_user(alice)
    await create_page(client, title="個人", body="合宿の宿は内緒", access_="private")
    public = await create_page(client, title="手引き", body="装置の予約は水曜")
    private_q = await _ask(client, "合宿の宿")
    public_q = await _ask(client, "装置の予約")
    assert len((await _stored(db, private_q["id"])).doc_sources or []) == 1

    # §8 #3 / §17.1: the administrator takes allow_private away; the waiting question with a
    # private page is cancelled, the other one stays.
    as_user(root)
    await client.patch(f"{API}/admin/ai/agents/{agent['id']}", json={"allow_private": False})
    as_user(alice)
    cancelled = (await client.get(f"{API}/ai/runs/{private_q['id']}")).json()
    assert cancelled["status"] == "failed"
    assert cancelled["error"] == "このボットは非公開のページやファイルを扱えなくなりました"
    assert cancelled["doc_sources"] == []
    assert (await client.get(f"{API}/ai/runs/{public_q['id']}")).json()["status"] == "pending"

    # Checked again just before sending, as the page is now: shared with Alice alone since.
    await set_access(client, public["id"], [("user", str(alice.id), "full")], inherit=False)
    await _work(app)
    failed = (await client.get(f"{API}/ai/runs/{public_q['id']}")).json()
    assert failed["status"] == "failed" and "非公開のページ" in failed["error"]
    assert provider.requests == []

    # A file moved from 研究室ドライブ into マイドライブ is no longer public either.
    root_folder = await workspace_root(client)
    item = await upload(client, root_folder, "宿の候補.txt", "合宿の宿は海の近く".encode())
    await _index(app)
    moved_q = await _ask(client, "合宿の宿")
    assert moved_q["omitted_count"] == 1  # the private page
    mine = await location(client, "me")
    response = await client.post(
        f"{API}/drive/items/move",
        json={"item_ids": [item["id"]], "target_folder_id": mine["root_id"]},
    )
    assert response.status_code == 200, response.text
    await _work(app)
    moved = (await client.get(f"{API}/ai/runs/{moved_q['id']}")).json()
    assert moved["status"] == "failed" and "非公開のページ" in moved["error"]
    assert provider.requests == []


async def test_docs_have_at_most_their_share_and_messages_the_rest(
    app: FastAPI,
    client: AsyncClient,
    db: AsyncSession,
    as_user: Callable[[User], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert prompts.ASK_DOC_CHARS == prompts.ASK_CHARS * 40 // 100
    root, alice, _, general = await _setup(app, client, db, as_user)
    as_user(root)
    other = await _channel(client, "other", [alice.id])
    as_user(alice)
    first = await _post(client, general, "予算 " + "あ" * 300)
    second = await _post(client, other, "予算 " + "い" * 300)
    rows = (
        (
            await db.execute(
                select(Message).where(
                    Message.id.in_([uuid.UUID(first["id"]), uuid.UUID(second["id"])])
                )
            )
        )
        .scalars()
        .all()
    )
    hits = sorted(rows, key=lambda m: m.channel_id != uuid.UUID(general))  # #general first

    def doc(title: str, size: int) -> ask.DocPiece:
        return ask.DocPiece(
            header=f"ドキュメント / {title}（2026-01-01 更新）",
            text="う" * size,
            source={"kind": "page", "title": title, "page_id": str(uuid.uuid4())},
        )

    docs = [doc("大", 900), doc("中", 600), doc("小", 100)]

    async def gathered() -> ask.Gathered:
        return await ask.gather(
            db, hits, keywords=["予算"], channels={}, tz_offset_minutes=540, visible=None, docs=docs
        )

    # Everything fits: the messages, then the pages, numbered on.
    out = await gathered()
    assert [s["n"] for s in out.sources] == [1, 2]
    assert [(s["n"], s["title"]) for s in out.doc_sources] == [(3, "大"), (4, "中"), (5, "小")]
    # The documents' share: one that would pass it is left out, a later smaller one still goes.
    monkeypatch.setattr(prompts, "ASK_DOC_CHARS", docs[0].size + docs[2].size)
    out = await gathered()
    assert [(s["n"], s["title"]) for s in out.doc_sources] == [(3, "大"), (4, "小")]
    # The messages have what the documents leave: one message block no longer fits.
    used = docs[0].size + docs[2].size
    monkeypatch.setattr(prompts, "ASK_CHARS", used + 400)
    out = await gathered()
    assert [s["message_id"] for s in out.sources] == [first["id"]]
    assert [(s["n"], s["title"]) for s in out.doc_sources] == [(2, "大"), (3, "小")]
    assert out.blocks[-1][0].startswith("[3] ドキュメント / 小（2026-01-01 更新）:\n")


async def test_modifiers_narrow_the_messages_only(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    provider = _fake(app)
    _, alice, _, general = await _setup(app, client, db, as_user)
    as_user(alice)
    await _post(client, general, "ゼミの発表順は山田から")
    await create_page(client, title="ゼミの手引き", body="ゼミの発表は 15 分")
    # Narrowed to a conversation: its messages, and the pages and files anyway.
    await _ask(client, "ゼミの発表", channel_id=general)
    await _work(app)
    assert "山田から" in provider.requests[-1].user and "15 分" in provider.requests[-1].user
    # A condition naming nothing finds nothing at all.
    nothing = await _ask(client, "ゼミの発表 in:#nowhere")
    assert nothing["status"] == "done" and "in:#nowhere" in nothing["output"]
    # Only a page found: the model is still asked.
    calls = len(provider.requests)
    only_page = await _ask(client, "手引き")
    assert only_page["status"] == "pending"
    await _work(app)
    assert len(provider.requests) == calls + 1
    assert "ゼミの手引き" in provider.requests[-1].user
    # Nothing anywhere: done at once, and it says what was looked through.
    none = await _ask(client, "合宿の宿")
    assert none["status"] == "done"
    assert (
        none["output"]
        == "関係のありそうなメッセージ・ドキュメント・ファイルが見つかりませんでした。"
    )


async def test_the_retrieval_uses_the_search_indexes(db: AsyncSession) -> None:
    """The OR query of the pages (with the public filter) and of the files (unescaped) still goes
    through the PGroonga indexes: no index of its own."""
    actor = await make_user(db, "alice")
    query = ask.groonga_query(["予算", "申請"])
    page = search_repo.page_search_statement(
        query,
        search_repo.PageScope(actor=actor, everyone=True),
        sort="relevance",
        limit=3,
        offset=0,
        escaped=False,
    )
    files = search_repo.drive_search_statement(
        query, [uuid.uuid4()], kind="file", limit=3, offset=0, content=True, escaped=False
    )
    async with db.begin():
        await db.execute(text("SET LOCAL enable_seqscan = off"))
        for statement, indexes in (
            (page, ["wiki_pages_search_idx"]),
            (files, ["drive_texts_body_pgroonga_idx", "drive_items_name_pgroonga_idx"]),
        ):
            sql = str(
                statement.compile(
                    dialect=postgresql.dialect(),  # type: ignore[no-untyped-call]
                    compile_kwargs={"literal_binds": True},
                )
            )
            plan = "\n".join(row[0] for row in (await db.execute(text(f"EXPLAIN {sql}"))).all())
            for index in indexes:
                assert index in plan, plan


async def test_the_openapi_has_the_doc_sources(client: AsyncClient) -> None:
    spec = (await client.get(f"{API}/openapi.json")).json()
    schemas = spec["components"]["schemas"]
    run = schemas["AiRunOut"]["properties"]
    assert run["doc_sources"]["items"]["$ref"].endswith("/AiDocSourceOut")
    assert run["sources"]["items"]["$ref"].endswith("/AiSourceOut")  # as it was
    doc = schemas["AiDocSourceOut"]
    assert set(doc["properties"]) == {
        "n",
        "kind",
        "title",
        "path",
        "page_id",
        "file_id",
        "location_id",
        "page_number",
        "updated_at",
        "excerpt",
    }
    assert doc["properties"]["kind"]["enum"] == ["page", "file"]
