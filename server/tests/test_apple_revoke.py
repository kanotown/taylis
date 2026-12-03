"""M218 (docs/SIGN_IN.md §6.2, PUSH_RELAY.md §6): the relay revokes Sign in with Apple tokens
with the developer's key. A local P-256 key and httpx's MockTransport stand in for Apple."""

import logging
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import FastAPI
from httpx import AsyncClient

from app.modules.sso.apple_revoke import REVOKE_URL, TOKEN_URL, AppleRevoker

URL = "/api/v1/apple/revoke"
CODE = "c0ffee.0.abcd.Secret-Code_1234"
CLIENT = "jp.chikuwachat.ios"
KEY = ec.generate_private_key(ec.SECP256R1())


class FakeApple:
    """Apple's /auth/token and /auth/revoke; `token` and `revoke` choose the answers."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, str]]] = []
        self.token: httpx.Response | Exception = httpx.Response(
            200, json={"refresh_token": "refresh-1", "access_token": "access-1"}
        )
        self.revoke = httpx.Response(200)

    def handler(self, request: httpx.Request) -> httpx.Response:
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        self.calls.append((str(request.url), form))
        if str(request.url) == TOKEN_URL:
            if isinstance(self.token, Exception):
                raise self.token
            return self.token
        assert str(request.url) == REVOKE_URL
        return self.revoke


@pytest.fixture
def apple(app: FastAPI, tmp_path: Path) -> FakeApple:
    key_file = tmp_path / "AuthKey_KEY123.p8"
    key_file.write_bytes(
        KEY.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    settings = app.state.settings.model_copy(
        update={
            "apple_revoke_serve": True,
            "apple_siwa_team_id": "TEAM123456",
            "apple_siwa_key_id": "KEY123",
            "apple_siwa_key_file": str(key_file),
        }
    )
    app.state.settings = settings
    fake = FakeApple()
    app.state.apple_revoker = AppleRevoker(settings, transport=httpx.MockTransport(fake.handler))
    return fake


async def revoke(client: AsyncClient, **body: Any) -> httpx.Response:
    return await client.post(URL, json={"client_id": CLIENT, "authorization_code": CODE, **body})


async def test_off_is_404(client: AsyncClient) -> None:
    assert (await revoke(client)).status_code == 404


async def test_exchange_then_revoke_the_refresh_token(
    client: AsyncClient, apple: FakeApple, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    # Alembic's fileConfig (the migrated database) disables the loggers that existed before it.
    logging.getLogger("app.sso.apple_revoke").disabled = False
    response = await revoke(client)
    assert response.status_code == 200 and response.json() == {"outcome": "revoked"}
    (token_url, exchanged), (revoke_url, revoked) = apple.calls
    assert token_url == TOKEN_URL and revoke_url == REVOKE_URL
    assert exchanged["code"] == CODE and exchanged["grant_type"] == "authorization_code"
    assert exchanged["client_id"] == CLIENT and "redirect_uri" not in exchanged
    secret = exchanged["client_secret"]
    assert jwt.get_unverified_header(secret)["kid"] == "KEY123"
    claims = jwt.decode(
        secret, KEY.public_key(), algorithms=["ES256"], audience="https://appleid.apple.com"
    )
    assert claims["iss"] == "TEAM123456" and claims["sub"] == CLIENT
    assert claims["exp"] - claims["iat"] == 24 * 3600
    assert revoked == {
        "client_id": CLIENT,
        "client_secret": secret,
        "token": "refresh-1",
        "token_type_hint": "refresh_token",
    }
    # Nothing secret reaches the log: no code, token or client secret.
    logged = caplog.text
    assert CODE not in logged and "refresh-1" not in logged and secret not in logged
    assert "revoked" in logged

    # The client secret is kept (in memory) for the next one.
    await revoke(client)
    assert apple.calls[2][1]["client_secret"] == secret


async def test_an_access_token_when_there_is_no_refresh_token(
    client: AsyncClient, apple: FakeApple
) -> None:
    apple.token = httpx.Response(200, json={"access_token": "access-1"})
    assert (await revoke(client)).json() == {"outcome": "revoked"}
    assert apple.calls[1][1]["token"] == "access-1"
    assert apple.calls[1][1]["token_type_hint"] == "access_token"


async def test_a_bad_code_and_apple_failures(client: AsyncClient, apple: FakeApple) -> None:
    apple.token = httpx.Response(400, json={"error": "invalid_grant"})
    bad = await revoke(client)
    assert bad.status_code == 400 and bad.json() == {"outcome": "invalid_code"}
    apple.token = httpx.Response(400, json={"error": "invalid_client"})
    ours = await revoke(client)
    assert ours.status_code == 502 and ours.json() == {"outcome": "failed"}
    apple.token = httpx.Response(503, text="busy")
    assert (await revoke(client)).status_code == 502
    apple.token = httpx.ConnectError("down")
    assert (await revoke(client)).json() == {"outcome": "failed"}
    apple.token = httpx.Response(200, json=["not", "an", "object"])
    assert (await revoke(client)).json() == {"outcome": "failed"}
    apple.token = httpx.Response(200, json={"refresh_token": "r"})
    apple.revoke = httpx.Response(400, json={"error": "invalid_request"})
    assert (await revoke(client)).status_code == 502


async def test_unknown_apps_and_bad_requests(client: AsyncClient, apple: FakeApple) -> None:
    other = await revoke(client, client_id="com.example.other")
    assert other.status_code == 400 and other.json() == {"outcome": "invalid_client"}
    empty = await client.post(URL, json={"client_id": CLIENT})
    assert empty.status_code == 400 and empty.json() == {"outcome": "invalid_request"}
    huge = await revoke(client, authorization_code="x" * 5000)
    assert huge.status_code == 400
    assert apple.calls == []


async def test_without_the_key_nothing_is_sent(
    app: FastAPI, client: AsyncClient, apple: FakeApple, tmp_path: Path
) -> None:
    settings = app.state.settings.model_copy(
        update={"apple_siwa_key_file": str(tmp_path / "missing.p8")}
    )
    app.state.apple_revoker = AppleRevoker(settings, transport=httpx.MockTransport(apple.handler))
    response = await revoke(client)
    assert response.status_code == 502 and apple.calls == []


async def test_rate_limited_per_ip(client: AsyncClient, apple: FakeApple) -> None:
    for _ in range(10):
        assert (await revoke(client)).status_code == 200
    limited = await revoke(client)
    assert limited.status_code == 429 and limited.json() == {"outcome": "rate_limited"}
    assert int(limited.headers["retry-after"]) >= 1


def test_the_default_key_path_follows_the_key_id(app: FastAPI) -> None:
    settings = app.state.settings.model_copy(update={"apple_siwa_key_id": "ABC"})
    assert str(AppleRevoker(settings).key_path()) == "/run/secrets/apple-siwa/AuthKey_ABC.p8"
