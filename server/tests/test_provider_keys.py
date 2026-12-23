"""M197 (docs/AI.md §16): API keys an administrator enters in 管理 → AI → API キー. Encrypted with
a key derived from SECRET_KEY, a non-empty secret file wins, one resolver with a cache that a change
clears, write-only, checked against a mocked service. Nothing here reaches a real service."""

import asyncio
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.ratelimit import RateLimiter
from app.events.models import OutboxEvent
from app.main import create_app
from app.modules.ai import papers
from app.modules.ai.llm import AiRuntime, FakeProvider, LlmProvider
from app.modules.audit.models import AuditLog
from app.modules.provider_keys.checks import CheckResult, HttpChecker
from app.modules.provider_keys.crypto import KeyBox
from app.modules.provider_keys.models import ProviderKey
from app.modules.provider_keys.service import ProviderKeys, reseal
from app.modules.users.models import User
from tests.helpers import make_user
from tests.test_ai import _agent
from tests.test_ai_task_papers import OPENALEX_JSON, PUBMED_XML, _spec

API = "/api/v1"
KEYS = f"{API}/admin/ai/keys"

# Made-up keys of the right shape (never real ones).
ANTHROPIC_KEY = "sk-ant-api03-" + "Fake0Key1" * 10 + "wxyz"
ANTHROPIC_KEY_2 = "sk-ant-api03-" + "Other2Key" * 10 + "9876"
OPENAI_KEY = "sk-proj-" + "NotAReal" * 12 + "ab12"
OPENALEX_KEY = "oa" + "FakeOpenAlexKey" * 2 + "cd34"
NCBI_KEY = "0123456789abcdef0123456789abcdef" + "ef56"
ALL_KEYS = (ANTHROPIC_KEY, ANTHROPIC_KEY_2, OPENAI_KEY, OPENALEX_KEY, NCBI_KEY)


def _keys(app: FastAPI) -> ProviderKeys:
    keys: ProviderKeys = app.state.provider_keys
    return keys


def _no_files(app: FastAPI, tmp_path: Path) -> ProviderKeys:
    """No secret file for any service (whatever the machine running the tests has)."""
    keys = _keys(app)
    keys.files = {p: str(tmp_path / f"missing-{p}") for p in keys.files}
    keys.invalidate()
    return keys


def _secret_free(text: str) -> None:
    for key in ALL_KEYS:
        assert key not in text
        assert key[:-4] not in text  # nothing but the last 4 characters, ever


async def _admin(db: AsyncSession, as_user: Callable[[User], None]) -> User:
    root = await make_user(db, "root", role="admin")
    as_user(root)
    return root


async def _put(client: AsyncClient, provider: str, key: str) -> httpx.Response:
    return await client.put(f"{KEYS}/{provider}", json={"key": key})


def _status(body: dict[str, Any], provider: str) -> dict[str, Any]:
    row: dict[str, Any] = next(p for p in body["providers"] if p["provider"] == provider)
    return row


# --- the encryption -----------------------------------------------------------------------------


def test_round_trip_and_the_associated_data() -> None:
    box = KeyBox("a-secret-key-of-the-server-" + "x" * 20)
    nonce, ciphertext = box.seal("anthropic", ANTHROPIC_KEY)
    assert len(nonce) == 12 and ANTHROPIC_KEY.encode() not in ciphertext
    assert box.open("anthropic", nonce, ciphertext) == ANTHROPIC_KEY
    # A fresh nonce each time.
    assert box.seal("anthropic", ANTHROPIC_KEY)[0] != nonce
    # The provider is the associated data: a row moved to another provider does not open.
    assert box.open("openai", nonce, ciphertext) is None
    # Another SECRET_KEY (a restore on another server): unreadable, no exception.
    assert KeyBox("another-secret-key-" + "y" * 30).open("anthropic", nonce, ciphertext) is None
    # A damaged row neither.
    assert box.open("anthropic", nonce, ciphertext[:-1] + bytes([ciphertext[-1] ^ 1])) is None
    assert box.open("anthropic", b"short", ciphertext) is None
    assert "secret" not in repr(box)


def test_no_store_without_a_secret_key_of_the_servers_own(test_settings: Any) -> None:
    # Development's throw-away SECRET_KEY (_resolve_secret): nothing can be stored.
    app = create_app(test_settings.model_copy(update={"secret_key": ""}))
    assert app.state.provider_keys.can_store is False
    # The app's resolver feeds the AI runtime and the paper sources.
    assert app.state.ai.keys is app.state.provider_keys
    assert app.state.paper_http.keys is app.state.provider_keys
    assert create_app(test_settings).state.provider_keys.can_store is True


# --- the admin API ------------------------------------------------------------------------------


async def test_set_status_and_delete_never_return_the_key(
    app: FastAPI,
    client: AsyncClient,
    db: AsyncSession,
    as_user: Callable[[User], None],
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    keys = _no_files(app, tmp_path)
    root = await _admin(db, as_user)
    empty = await client.get(KEYS)
    assert empty.status_code == 200
    assert empty.json()["can_store"] is True
    assert [p["provider"] for p in empty.json()["providers"]] == [
        "anthropic",
        "openai",
        "openalex",
        "ncbi",
        "notion",  # M212 (docs/NOTION_SYNC.md N4)
    ]
    assert all(p["source"] == "none" and not p["stored"] for p in empty.json()["providers"])

    # White space and a line break around the pasted key are dropped.
    saved = await _put(client, "anthropic", f"  {ANTHROPIC_KEY}\n")
    assert saved.status_code == 200, saved.text
    out = saved.json()
    assert out["source"] == "admin" and out["hint"] == "wxyz" and out["stored"] is True
    assert out["set_by"] == str(root.id) and out["set_at"] is not None
    assert out["last_checked_at"] is None
    assert await keys.resolve("anthropic") == ANTHROPIC_KEY

    # In the database: encrypted, the hint only in clear.
    row = await db.get(ProviderKey, "anthropic")
    assert row is not None
    assert ANTHROPIC_KEY.encode() not in row.ciphertext and row.key_hint == "wxyz"

    listed = await client.get(KEYS)
    assert _status(listed.json(), "anthropic")["source"] == "admin"
    assert _status(listed.json(), "openai")["source"] == "none"

    for provider, key in (("openai", OPENAI_KEY), ("openalex", OPENALEX_KEY), ("ncbi", NCBI_KEY)):
        response = await _put(client, provider, key)
        assert response.status_code == 200, response.text
        assert response.json()["hint"] == key[-4:]
    deleted = await client.delete(f"{KEYS}/openai")
    assert deleted.status_code == 200
    assert deleted.json()["source"] == "none" and deleted.json()["stored"] is False
    # Idempotent.
    assert (await client.delete(f"{KEYS}/openai")).status_code == 200

    # Nothing anywhere carries a key: the answers, the providers' list, the bootstrap, the
    # workspace settings, the logs, the audit rows.
    texts = [saved.text, listed.text, deleted.text, (await client.get(KEYS)).text]
    texts.append((await client.get(f"{API}/admin/ai/providers")).text)
    texts.append((await client.get(f"{API}/sync/bootstrap")).text)
    texts.append((await client.get(f"{API}/admin/workspace-settings")).text)
    texts.append(caplog.text)
    audit_rows = (
        (await db.execute(select(AuditLog).where(AuditLog.action.like("ai.key_%")))).scalars().all()
    )
    texts += [repr(r.details) for r in audit_rows]
    for text in texts:
        _secret_free(text)
    assert sorted(r.action for r in audit_rows) == [
        "ai.key_deleted",
        "ai.key_set",
        "ai.key_set",
        "ai.key_set",
        "ai.key_set",
    ]
    first = next(r for r in audit_rows if r.target_id == "anthropic")
    assert first.actor_id == root.id and first.target_type == "provider_key"
    assert first.details == {"provider": "anthropic", "hint": "wxyz"}


async def test_the_key_is_checked_loosely_and_never_echoed(
    app: FastAPI,
    client: AsyncClient,
    db: AsyncSession,
    as_user: Callable[[User], None],
    tmp_path: Path,
) -> None:
    _no_files(app, tmp_path)
    await _admin(db, as_user)
    cases = [
        ("anthropic", OPENAI_KEY, "prefix"),  # OpenAI's key in Anthropic's place
        ("openai", ANTHROPIC_KEY, "prefix"),  # and the other way round
        ("openai", "sk-" + "x" * 600, "length"),
        ("openalex", "short", "length"),
        ("ncbi", NCBI_KEY[:20] + " " + NCBI_KEY[20:], "characters"),
        ("ncbi", NCBI_KEY + "é", "characters"),
        ("anthropic", "sk-ant-" + "a\nb" * 10, "characters"),
    ]
    for provider, key, reason in cases:
        response = await _put(client, provider, key)
        assert response.status_code == 400, (provider, reason)
        error = response.json()["error"]
        assert error["code"] == "provider_key_invalid"
        assert error["details"] == {"provider": provider, "reason": reason}
        assert key not in response.text and key[:12] not in response.text
    # Not a string at all: 422 without the value either.
    odd = await client.put(f"{KEYS}/anthropic", json={"key": {"x": OPENAI_KEY}})
    assert odd.status_code == 422 and OPENAI_KEY not in odd.text
    bare = await client.put(f"{KEYS}/anthropic", json=ANTHROPIC_KEY)  # the key without {"key": …}
    assert bare.status_code == 422 and ANTHROPIC_KEY not in bare.text
    assert bare.json()["error"]["details"]["errors"][0]["loc"] == ["body"]
    # An unknown service.
    assert (await _put(client, "github", "ghp_" + "x" * 30)).status_code == 422
    assert (await db.execute(select(ProviderKey))).scalars().all() == []


async def test_administrators_only(
    app: FastAPI, client: AsyncClient, db: AsyncSession, as_user: Callable[[User], None]
) -> None:
    for role in ("member", "manager"):
        as_user(await make_user(db, f"u-{role}", role=role))
        for method, path in (
            ("GET", KEYS),
            ("PUT", f"{KEYS}/anthropic"),
            ("DELETE", f"{KEYS}/anthropic"),
            ("POST", f"{KEYS}/anthropic/check"),
        ):
            body = {"key": ANTHROPIC_KEY} if method == "PUT" else None
            response = await client.request(method, path, json=body)
            assert response.status_code == 403, (role, method, path)
            assert response.json()["error"]["code"] == "admin_required"
    assert (await db.execute(select(ProviderKey))).scalars().all() == []


async def test_the_secret_file_wins_and_locks_editing(
    app: FastAPI,
    client: AsyncClient,
    db: AsyncSession,
    as_user: Callable[[User], None],
    tmp_path: Path,
) -> None:
    keys = _no_files(app, tmp_path)
    await _admin(db, as_user)
    assert (await _put(client, "anthropic", ANTHROPIC_KEY)).status_code == 200
    # Operations put the key in the server's file: it wins over the entered one.
    secret = tmp_path / "anthropic_api_key"
    secret.write_text(ANTHROPIC_KEY_2 + "\n")
    keys.files["anthropic"] = str(secret)
    keys.invalidate()
    assert await keys.resolve("anthropic") == ANTHROPIC_KEY_2
    status = _status((await client.get(KEYS)).json(), "anthropic")
    assert status["source"] == "file" and status["hint"] == "9876"
    assert status["stored"] is True  # the entered key is still there, shadowed
    # Not changeable here while the file sets it.
    refused = await _put(client, "anthropic", ANTHROPIC_KEY)
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "provider_key_file_managed"
    # The shadowed entered key may be removed; the file's stays in use.
    gone = await client.delete(f"{KEYS}/anthropic")
    assert gone.json()["source"] == "file" and gone.json()["stored"] is False
    assert await keys.resolve("anthropic") == ANTHROPIC_KEY_2
    # An empty file counts as none: the entered key is used again.
    assert (await _put(client, "openai", OPENAI_KEY)).status_code == 200
    blank = tmp_path / "openai_api_key"
    blank.write_text("\n")
    keys.files["openai"] = str(blank)
    keys.invalidate()
    assert await keys.resolve("openai") == OPENAI_KEY


async def test_the_cache_is_cleared_by_a_change(
    app: FastAPI,
    client: AsyncClient,
    db: AsyncSession,
    as_user: Callable[[User], None],
    tmp_path: Path,
) -> None:
    keys = _no_files(app, tmp_path)
    await _admin(db, as_user)
    clock = [0.0]
    keys._clock = lambda: clock[0]
    assert await keys.resolve("anthropic") is None  # cached as "none"
    assert (await _put(client, "anthropic", ANTHROPIC_KEY)).status_code == 200
    assert await keys.resolve("anthropic") == ANTHROPIC_KEY  # at once, not after the cache time
    assert (await _put(client, "anthropic", ANTHROPIC_KEY_2)).status_code == 200
    assert await keys.resolve("anthropic") == ANTHROPIC_KEY_2
    assert (await client.delete(f"{KEYS}/anthropic")).status_code == 200
    assert await keys.resolve("anthropic") is None
    # A change behind the API's back (a restore) is seen once the cache time has passed.
    nonce, ciphertext = keys.seal("anthropic", ANTHROPIC_KEY)
    db.add(ProviderKey(provider="anthropic", ciphertext=ciphertext, nonce=nonce, key_hint="wxyz"))
    await db.commit()
    assert await keys.resolve("anthropic") is None
    clock[0] += 61
    assert await keys.resolve("anthropic") == ANTHROPIC_KEY


async def test_another_secret_key_reads_as_unreadable(
    app: FastAPI,
    client: AsyncClient,
    db: AsyncSession,
    as_user: Callable[[User], None],
    tmp_path: Path,
) -> None:
    keys = _no_files(app, tmp_path)
    await _admin(db, as_user)
    agent = await _agent(client)
    runtime: AiRuntime = app.state.ai
    runtime.provider = None
    runtime.factory = lambda name, key: FakeProvider()
    assert (await _put(client, "anthropic", ANTHROPIC_KEY)).status_code == 200
    assert (await client.get(f"{API}/ai/status")).json()["available"] is True
    # The database restored on a server with another SECRET_KEY.
    moved = ProviderKeys(app.state.db, files=keys.files, secret_key="another-server-" + "z" * 40)
    app.state.provider_keys = moved
    runtime.keys = moved
    status = _status((await client.get(KEYS)).json(), "anthropic")
    assert (
        status["source"] == "unreadable" and status["stored"] is True and status["hint"] == "wxyz"
    )
    # No crash anywhere: the bot is just unavailable.
    ai_status = (await client.get(f"{API}/ai/status")).json()
    assert ai_status["available"] is False and ai_status["agents"][0]["id"] == agent["id"]
    assert await moved.resolve("anthropic") is None
    unreadable = await client.post(f"{KEYS}/anthropic/check")
    assert unreadable.status_code == 409
    assert unreadable.json()["error"]["code"] == "provider_key_unreadable"
    # Entering it again fixes it.
    assert (await _put(client, "anthropic", ANTHROPIC_KEY)).json()["source"] == "admin"
    assert (await client.get(f"{API}/ai/status")).json()["available"] is True


# --- 確かめる ------------------------------------------------------------------------------------


async def test_check_against_a_mocked_service(
    app: FastAPI,
    client: AsyncClient,
    db: AsyncSession,
    as_user: Callable[[User], None],
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    _no_files(app, tmp_path)
    root = await _admin(db, as_user)
    seen: list[httpx.Request] = []
    mode = ["ok"]

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if mode[0] == "timeout":
            raise httpx.ReadTimeout("timed out", request=request)
        if mode[0] == "down":
            raise httpx.ConnectError("connection refused", request=request)
        if mode[0] == "invalid":
            # A body that echoes the key (some services do) must not reach anything.
            return httpx.Response(
                401, json={"error": f"invalid key {request.url} {request.headers}"}
            )
        return httpx.Response(200, json={"data": [{"id": "claude-opus-5-5"}]})

    app.state.provider_key_checker = HttpChecker(transport=httpx.MockTransport(handler))
    app.state.limiters["provider_key_check"] = RateLimiter(1000)  # the limit is tried at the end
    not_set = await client.post(f"{KEYS}/anthropic/check")
    assert not_set.status_code == 409 and not_set.json()["error"]["code"] == "provider_key_not_set"

    assert (await _put(client, "anthropic", ANTHROPIC_KEY)).status_code == 200
    ok = await client.post(f"{KEYS}/anthropic/check")
    assert ok.status_code == 200, ok.text
    assert ok.json()["last_check_ok"] is True and ok.json()["last_check_error"] is None
    assert ok.json()["last_checked_at"] is not None
    request = seen[-1]
    assert request.url.host == "api.anthropic.com" and request.url.path == "/v1/models"
    assert request.headers["x-api-key"] == ANTHROPIC_KEY
    assert request.headers["anthropic-version"] == "2023-06-01"

    mode[0] = "invalid"
    invalid = await client.post(f"{KEYS}/anthropic/check")
    assert invalid.json()["last_check_ok"] is False
    assert invalid.json()["last_check_error"] == "invalid_key"
    # Kept: the list shows it.
    assert _status((await client.get(KEYS)).json(), "anthropic")["last_check_error"] == (
        "invalid_key"
    )

    mode[0] = "timeout"
    timed_out = await client.post(f"{KEYS}/anthropic/check")
    assert timed_out.json()["last_check_error"] == "timeout"
    mode[0] = "down"
    down = await client.post(f"{KEYS}/anthropic/check")
    assert down.json()["last_check_error"] == "network"

    # The other services' requests.
    mode[0] = "ok"
    assert (await _put(client, "openai", OPENAI_KEY)).status_code == 200
    assert (await client.post(f"{KEYS}/openai/check")).json()["last_check_ok"] is True
    assert seen[-1].url.host == "api.openai.com"
    assert seen[-1].headers["authorization"] == f"Bearer {OPENAI_KEY}"
    assert (await _put(client, "ncbi", NCBI_KEY)).status_code == 200
    assert (await client.post(f"{KEYS}/ncbi/check")).json()["last_check_ok"] is True
    assert seen[-1].url.host == "eutils.ncbi.nlm.nih.gov"
    assert seen[-1].url.params["api_key"] == NCBI_KEY

    # A new key clears the old key's result.
    replaced = await _put(client, "anthropic", ANTHROPIC_KEY_2)
    assert replaced.json()["last_checked_at"] is None and replaced.json()["last_check_ok"] is None

    rows = (
        (await db.execute(select(AuditLog).where(AuditLog.action == "ai.key_checked")))
        .scalars()
        .all()
    )
    assert [(r.target_id, r.details["ok"], r.details["error"]) for r in rows] == [
        ("anthropic", True, None),
        ("anthropic", False, "invalid_key"),
        ("anthropic", False, "timeout"),
        ("anthropic", False, "network"),
        ("openai", True, None),
        ("ncbi", True, None),
    ]
    assert all(r.actor_id == root.id and r.details["source"] == "admin" for r in rows)
    for text in [caplog.text, invalid.text, *(repr(r.details) for r in rows)]:
        _secret_free(text)

    # 6 a minute per administrator (the app's limiter).
    app.state.limiters["provider_key_check"] = RateLimiter(6)
    for _ in range(6):
        assert (await client.post(f"{KEYS}/anthropic/check")).status_code == 200
    limited = await client.post(f"{KEYS}/anthropic/check")
    assert limited.status_code == 429 and limited.json()["error"]["code"] == "rate_limited"


async def test_check_of_a_file_key_and_the_status_codes(
    app: FastAPI,
    client: AsyncClient,
    db: AsyncSession,
    as_user: Callable[[User], None],
    tmp_path: Path,
) -> None:
    keys = _no_files(app, tmp_path)
    await _admin(db, as_user)
    secret = tmp_path / "openalex_api_key"
    secret.write_text(OPENALEX_KEY)
    keys.files["openalex"] = str(secret)
    keys.invalidate()
    checked: list[tuple[str, str]] = []

    async def fake_checker(provider: str, key: str) -> CheckResult:
        checked.append((provider, key))
        return CheckResult(False, "forbidden")

    app.state.provider_key_checker = fake_checker
    response = await client.post(f"{KEYS}/openalex/check")
    assert response.status_code == 200
    assert (
        response.json()["source"] == "file" and response.json()["last_check_error"] == "forbidden"
    )
    assert checked == [("openalex", OPENALEX_KEY)]
    # Kept in memory for the file's key (there is no row).
    assert _status((await client.get(KEYS)).json(), "openalex")["last_check_ok"] is False
    assert (await db.execute(select(ProviderKey))).scalars().all() == []


def test_status_codes_map_to_short_codes() -> None:
    from app.modules.provider_keys.checks import outcome

    assert outcome("anthropic", 200) == CheckResult(True)
    assert outcome("openai", 401).error == "invalid_key"
    assert outcome("ncbi", 400).error == "invalid_key"  # a wrong api_key may be a 400
    assert outcome("openai", 400).error == "http_400"
    assert outcome("openalex", 403).error == "forbidden"
    assert outcome("openai", 429).error == "rate_limited"
    assert outcome("anthropic", 529).error == "server_error"


async def test_a_check_has_an_overall_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.modules.provider_keys import checks

    async def slow(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(5)
        return httpx.Response(200)

    monkeypatch.setattr(checks, "CHECK_DEADLINE", 0.05)
    result = await HttpChecker(transport=httpx.MockTransport(slow))("openai", OPENAI_KEY)
    assert result == CheckResult(False, "timeout")


async def test_the_openapi_marks_the_key_write_only(client: AsyncClient) -> None:
    spec = (await client.get(f"{API}/openapi.json")).json()
    body = spec["components"]["schemas"]["ProviderKeyIn"]
    assert body["properties"]["key"]["writeOnly"] is True
    assert body["properties"]["key"]["format"] == "password"
    out = spec["components"]["schemas"]["ProviderKeyOut"]["properties"]
    assert "key" not in out and "ciphertext" not in out
    for name in ("ProviderKeyIn", "ProviderKeyOut", "ProviderKeysOut"):
        assert "example" not in str(spec["components"]["schemas"][name])


async def test_no_store_answers_409_and_says_so(
    app: FastAPI,
    client: AsyncClient,
    db: AsyncSession,
    as_user: Callable[[User], None],
    tmp_path: Path,
) -> None:
    keys = _no_files(app, tmp_path)
    app.state.provider_keys = ProviderKeys(app.state.db, files=keys.files, secret_key=None)
    await _admin(db, as_user)
    assert (await client.get(KEYS)).json()["can_store"] is False
    refused = await _put(client, "anthropic", ANTHROPIC_KEY)
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "provider_key_storage_unavailable"


# --- the users of the keys ----------------------------------------------------------------------


async def test_the_ai_bots_follow_the_entered_key(
    app: FastAPI,
    client: AsyncClient,
    db: AsyncSession,
    as_user: Callable[[User], None],
    tmp_path: Path,
) -> None:
    _no_files(app, tmp_path)
    await _admin(db, as_user)
    await _agent(client)  # Opus 5.5: Anthropic
    runtime: AiRuntime = app.state.ai
    runtime.provider = None
    built: list[tuple[str, str]] = []

    def factory(name: str, key: str) -> LlmProvider:
        built.append((name, key))
        return FakeProvider()

    runtime.factory = factory
    assert (await client.get(f"{API}/ai/status")).json()["available"] is False
    providers = (await client.get(f"{API}/admin/ai/providers")).json()
    assert [p["configured"] for p in providers] == [False, False]

    assert (await _put(client, "anthropic", ANTHROPIC_KEY)).status_code == 200
    status = (await client.get(f"{API}/ai/status")).json()
    assert status["available"] is True and status["summary_available"] is True
    assert built == [("anthropic", ANTHROPIC_KEY)]
    providers = (await client.get(f"{API}/admin/ai/providers")).json()
    assert [p["configured"] for p in providers] == [True, False]
    # The same key: the same provider (not rebuilt); a new key: a new one.
    first = await runtime.get_provider("claude-opus-5-5")
    assert first is await runtime.get_provider("claude-haiku-4-5") and len(built) == 1
    assert (await _put(client, "anthropic", ANTHROPIC_KEY_2)).status_code == 200
    assert await runtime.get_provider("claude-opus-5-5") is not first
    assert built[-1] == ("anthropic", ANTHROPIC_KEY_2)

    assert (await client.delete(f"{KEYS}/anthropic")).status_code == 200
    assert (await client.get(f"{API}/ai/status")).json()["available"] is False
    assert await runtime.get_provider("claude-opus-5-5") is None


async def test_a_model_key_change_tells_every_open_app(
    app: FastAPI,
    client: AsyncClient,
    db: AsyncSession,
    as_user: Callable[[User], None],
    tmp_path: Path,
) -> None:
    """docs/AI.md §5: entering or removing an Anthropic / OpenAI key sends ai.status_updated (the
    AI may become usable or stop); the paper services' keys and a no-op removal do not."""
    _no_files(app, tmp_path)
    await _admin(db, as_user)

    async def count() -> int:
        rows = await db.execute(
            select(OutboxEvent).where(OutboxEvent.event_type == "ai.status_updated")
        )
        return len(rows.scalars().all())

    assert (await _put(client, "anthropic", ANTHROPIC_KEY)).status_code == 200
    assert await count() == 1
    assert (await _put(client, "openalex", OPENALEX_KEY)).status_code == 200
    assert (await client.delete(f"{KEYS}/openalex")).status_code == 200
    assert await count() == 1
    assert (await client.delete(f"{KEYS}/anthropic")).status_code == 200
    assert await count() == 2
    assert (await client.delete(f"{KEYS}/anthropic")).status_code == 200  # nothing to remove
    assert await count() == 2


async def test_the_paper_digest_uses_the_entered_openalex_and_ncbi_keys(
    app: FastAPI,
    client: AsyncClient,
    db: AsyncSession,
    as_user: Callable[[User], None],
    tmp_path: Path,
) -> None:
    _no_files(app, tmp_path)
    await _admin(db, as_user)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.host == "api.openalex.org":
            return httpx.Response(200, json=OPENALEX_JSON)
        if request.url.path.endswith("esearch.fcgi"):
            return httpx.Response(200, json={"esearchresult": {"idlist": ["41234567"]}})
        return httpx.Response(200, content=PUBMED_XML)

    async def no_sleep(_: float) -> None:
        return None

    http = papers.PaperHttp(
        user_agent="t",
        transport=httpx.MockTransport(handler),
        sleep=no_sleep,
        keys=app.state.provider_keys,
    )
    # Keyless first.
    await papers.fetch_openalex(http, _spec())
    await papers.fetch_pubmed(http, _spec())
    assert "authorization" not in seen[0].headers
    assert all("api_key" not in r.url.params for r in seen if r.url.host.startswith("eutils"))
    seen.clear()

    assert (await _put(client, "openalex", OPENALEX_KEY)).status_code == 200
    assert (await _put(client, "ncbi", NCBI_KEY)).status_code == 200
    result = await papers.fetch_openalex(http, _spec())
    assert result.candidates
    assert seen[0].headers["authorization"] == f"Bearer {OPENALEX_KEY}"
    await papers.fetch_pubmed(http, _spec())
    pubmed = [r for r in seen if r.url.host == "eutils.ncbi.nlm.nih.gov"]
    assert pubmed and all(r.url.params["api_key"] == NCBI_KEY for r in pubmed)
    # With the key, PubMed's spacing is the faster one.
    assert await http._gap("eutils.ncbi.nlm.nih.gov") == papers.NCBI_GAP_WITH_KEY


async def test_reseal_after_a_new_secret_key(db: AsyncSession) -> None:
    old, new = "the-old-secret-" + "o" * 32, "the-new-secret-" + "n" * 32
    for provider, secret, key in (
        ("anthropic", old, ANTHROPIC_KEY),
        ("openai", new, OPENAI_KEY),
        ("ncbi", "some-other-secret-" + "x" * 32, NCBI_KEY),
    ):
        nonce, ciphertext = KeyBox(secret).seal(provider, key)
        db.add(
            ProviderKey(provider=provider, nonce=nonce, ciphertext=ciphertext, key_hint=key[-4:])
        )
    await db.commit()
    first = await reseal(db, old_secret=old, new_secret=new)
    await db.commit()
    assert first == {"anthropic": "resealed", "openai": "current", "ncbi": "unreadable"}
    again = await reseal(db, old_secret=old, new_secret=new)
    assert again == {"anthropic": "current", "openai": "current", "ncbi": "unreadable"}
    rows = {row.provider: row for row in (await db.scalars(select(ProviderKey))).all()}
    opened = KeyBox(new).open("anthropic", rows["anthropic"].nonce, rows["anthropic"].ciphertext)
    assert opened == ANTHROPIC_KEY
    # And back again, which is how a failed change of the secrets is undone.
    back = await reseal(db, old_secret=new, new_secret=old)
    assert back["anthropic"] == back["openai"] == "resealed"
