import argparse
import asyncio
import os
import socket
import threading
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from pathlib import Path

import asyncpg
import pytest
import uvicorn
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.settings import Settings, build_settings
from app.main import create_app
from app.modules.auth.deps import get_current_user
from app.modules.users.models import User

SERVER_DIR = Path(__file__).resolve().parents[1]
TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+asyncpg://chikuwa:chikuwa@localhost:5432/chikuwa_test"
)
# `pytest -n auto` (pytest-xdist): each worker gets its own database (chikuwa_test_gw0, …),
# created and migrated on its first test, so the workers never truncate each other's rows.
_WORKER = os.environ.get("PYTEST_XDIST_WORKER")
if _WORKER:
    _url = make_url(TEST_DATABASE_URL)
    _url = _url.set(database=f"{_url.database}_{_WORKER}")
    TEST_DATABASE_URL = _url.render_as_string(hide_password=False)
TABLES = [
    "workspace_settings",
    # M197: the entered API keys (set_by is SET NULL, so name it rather than rely on CASCADE).
    "provider_keys",
    # M212: the Notion sync's settings and runs (their user references are SET NULL).
    "notion_sync_runs",
    "notion_sync",
    # M195-2: OAuth clients have no foreign key to users (their requests and tokens go with them).
    "mcp_oauth_clients",
    # M140: the settings row and the workspace's states have no foreign key to users.
    "attendance_deliveries",
    "attendance_integrations",
    "attendance_log",
    "attendance_current",
    "attendance_states",
    "attendance_settings",
    # M143: the settings row has no foreign key to users (the buttons go with users' CASCADE too).
    "action_invocations",
    "actions",
    "action_settings",
    # M167: the categories have no foreign key to users (the items and the settings row do).
    "lending_notices",
    "lending_watches",
    "lending_loans",
    "lending_item_events",
    "lending_items",
    "lending_categories",
    "lending_settings",
    # M120: no foreign key to users, so not emptied by the CASCADE below.
    "wiki_tombstones",
    "wiki_feed_state",
    "sso_tickets",
    "sso_requests",
    "user_identities",
    "canvas_revisions",
    "canvases",
    "import_refs",
    "audit_logs",
    "invites",
    "webhooks",
    "attachments",
    "read_states",
    "message_revisions",
    "poll_votes",
    "reactions",
    "push_deliveries",
    "notification_preferences",
    "outbox_events",
    "messages",
    "channel_members",
    "channels",
    "sessions",
    "devices",
    "users",
]


def _run_in_thread(fn: Callable[[], None]) -> None:
    """Alembic's async env uses asyncio.run(); run it outside the test event loop."""
    errors: list[BaseException] = []

    def target() -> None:
        try:
            fn()
        except BaseException as exc:
            errors.append(exc)

    thread = threading.Thread(target=target)
    thread.start()
    thread.join()
    if errors:
        raise errors[0]


async def _ensure_database(url: str) -> None:
    parsed = make_url(url)
    conn = await asyncpg.connect(
        user=parsed.username,
        password=parsed.password,
        host=parsed.host,
        port=parsed.port or 5432,
        database="postgres",
    )
    try:
        exists = await conn.fetchval(
            "SELECT 1 FROM pg_database WHERE datname = $1", parsed.database
        )
        if not exists:
            await conn.execute(f'CREATE DATABASE "{parsed.database}"')
    finally:
        await conn.close()


@pytest.fixture(scope="session")
def test_settings() -> Settings:
    return build_settings(
        environment="test",
        debug=False,
        database_url=TEST_DATABASE_URL,
        secret_key="test-secret-key-" + "0" * 40,
        log_json=False,
        login_rate_limit_per_ip=100_000,
        login_rate_limit_per_account=100_000,
        invite_rate_limit_per_ip=100_000,
        sso_rate_limit_per_ip=100_000,
        sign_in_methods_rate_limit_per_hour=100_000,
        webhook_rate_limit_per_hook=100_000,
        upload_rate_limit_per_user=100_000,
        search_rate_limit_per_user=100_000,
        attachment_max_bytes=200_000,
        avatar_max_bytes=200_000,
    )


@pytest.fixture(scope="session")
def migrated_database() -> str:
    def prepare() -> None:
        asyncio.run(_ensure_database(TEST_DATABASE_URL))
        os.environ["DATABASE_URL"] = TEST_DATABASE_URL
        cfg = Config(str(SERVER_DIR / "alembic.ini"))
        cfg.set_main_option("script_location", str(SERVER_DIR / "migrations"))
        # A commit after each migration: `pytest -n 10` workers that migrated in one transaction
        # each held hundreds of locks and ran PostgreSQL out of lock slots (migrations/env.py).
        cfg.attributes["transaction_per_migration"] = True
        # A test database left with rows by a run that stopped half-way: the downgrades that
        # refuse to drop what an older server would break (REVIEW-v0.1.82 #1, #2) go on.
        cfg.cmd_opts = argparse.Namespace(x=["channel_files=detach", "album_links=revoke"])
        command.downgrade(cfg, "base")
        cfg.cmd_opts = None
        command.upgrade(cfg, "head")

    _run_in_thread(prepare)
    return TEST_DATABASE_URL


# M88: the join / leave lines are on by default in a workspace, but they take channel seqs, and
# most tests count seqs and messages from a channel's start. Tests begin with the lines off; the
# M88 tests (test_membership_messages.py) turn them on.
TEST_WORKSPACE_SETTINGS = text(
    "INSERT INTO workspace_settings (singleton, show_membership_messages, preview_before_join) "
    "VALUES (true, false, true) ON CONFLICT (singleton) DO UPDATE "
    "SET show_membership_messages = false, preview_before_join = true"
)


@pytest.fixture
async def app(test_settings: Settings, migrated_database: str) -> AsyncIterator[FastAPI]:
    application = create_app(test_settings)
    async with application.state.db.engine.begin() as conn:
        await conn.execute(TEST_WORKSPACE_SETTINGS)
    try:
        yield application
    finally:
        async with application.state.db.engine.begin() as conn:
            await conn.execute(text(f"TRUNCATE TABLE {', '.join(TABLES)} RESTART IDENTITY CASCADE"))
        await application.state.db.dispose()


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as c:
        yield c


@pytest.fixture
async def db(app: FastAPI) -> AsyncIterator[AsyncSession]:
    async with app.state.db.session_factory() as session:
        yield session


@pytest.fixture
def as_user(app: FastAPI) -> Callable[[User], None]:
    """Act as the given user by overriding the auth dependency."""

    def _apply(user: User) -> None:
        app.dependency_overrides[get_current_user] = lambda: user

    return _apply


@dataclass
class LiveServer:
    """A real uvicorn server (with background tasks) for WebSocket and contract tests."""

    app: FastAPI
    base_url: str
    ws_url: str


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture
async def live(test_settings: Settings, migrated_database: str) -> AsyncIterator[LiveServer]:
    settings = test_settings.model_copy(
        update={
            "run_background_tasks": True,
            "outbox_poll_interval_seconds": 0.2,
            "ws_heartbeat_interval_seconds": 1,
            "ws_auth_timeout_seconds": 0.5,
        }
    )
    application = create_app(settings)
    async with application.state.db.engine.begin() as conn:
        await conn.execute(TEST_WORKSPACE_SETTINGS)
    port = _free_port()
    config = uvicorn.Config(
        application, host="127.0.0.1", port=port, log_config=None, access_log=False, lifespan="on"
    )
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    for _ in range(500):
        if server.started:
            break
        await asyncio.sleep(0.02)
    else:
        raise RuntimeError("uvicorn did not start")
    try:
        yield LiveServer(
            app=application,
            base_url=f"http://127.0.0.1:{port}",
            ws_url=f"ws://127.0.0.1:{port}/api/v1/ws",
        )
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, timeout=15)
        async with application.state.db.engine.begin() as conn:
            await conn.execute(text(f"TRUNCATE TABLE {', '.join(TABLES)} RESTART IDENTITY CASCADE"))
        await application.state.db.dispose()
