"""The relay's Sign in with Apple revocation (M218, docs/SIGN_IN.md §6.2, PUSH_RELAY.md §6).

When a person deletes their account in the iOS app, the app asks Apple once more (no scope) for a
fresh authorization code and sends it here, to the developer-operated relay
(`APPLE_REVOKE_SERVE=true`). The relay alone holds the developer's Sign in with Apple key: it signs
a client secret (ES256, `kid` = key ID, `iss` = Team ID, `sub` = the app's bundle ID, one day,
kept in memory until an hour before it ends), exchanges the code at Apple's /auth/token and revokes
the refresh token (or the access token) at /auth/revoke.

Nothing is stored: no code, token or Apple user ID. The log carries only the outcome and the
client ID. No authentication: a valid code is itself the proof that the person just confirmed
with Apple in this app, and using one can only end that person's own grant. Rate-limited per IP
and overall. `AppleRevoker` is the boundary to Apple (tests give it an httpx MockTransport).
"""

import logging
import time
from pathlib import Path
from typing import Literal

import httpx
import jwt
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError

from app.core.ratelimit import RateLimiter
from app.core.settings import Settings

log = logging.getLogger("app.sso.apple_revoke")

APPLE_AUDIENCE = "https://appleid.apple.com"
TOKEN_URL = "https://appleid.apple.com/auth/token"
REVOKE_URL = "https://appleid.apple.com/auth/revoke"
SECRET_TTL_SECONDS = 24 * 3600
SECRET_RENEW_BEFORE_SECONDS = 3600
DEFAULT_KEY_DIR = "/run/secrets/apple-siwa"
MAX_BODY_BYTES = 4096
TIMEOUT_SECONDS = 10.0
USER_AGENT = "Taylis-AppleRevoke/1"

Outcome = Literal["revoked", "invalid_code", "failed"]


class RevokeRequest(BaseModel):
    client_id: str = Field(min_length=1, max_length=255)
    authorization_code: str = Field(min_length=1, max_length=1024, repr=False)


class AppleRevoker:
    """Exchanges a code and revokes its token with the developer's Sign in with Apple key."""

    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout_seconds: float = TIMEOUT_SECONDS,
    ) -> None:
        self.settings = settings
        self._transport = transport
        self._timeout = timeout_seconds
        self._secrets: dict[str, tuple[str, float]] = {}  # client id → (secret, expiry)

    def key_path(self) -> Path:
        configured = self.settings.apple_siwa_key_file.strip()
        if configured:
            return Path(configured)
        return Path(DEFAULT_KEY_DIR) / f"AuthKey_{self.settings.apple_siwa_key_id.strip()}.p8"

    def client_secret(self, client_id: str, now: float | None = None) -> str | None:
        """The ES256 client secret for `client_id`, or None (logged) when the key or its
        identifiers are missing."""
        now = time.time() if now is None else now
        cached = self._secrets.get(client_id)
        if cached is not None and cached[1] - SECRET_RENEW_BEFORE_SECONDS > now:
            return cached[0]
        team_id = self.settings.apple_siwa_team_id.strip()
        key_id = self.settings.apple_siwa_key_id.strip()
        if not team_id or not key_id:
            log.error("apple revoke: APPLE_SIWA_TEAM_ID and APPLE_SIWA_KEY_ID must be set")
            return None
        try:
            key = self.key_path().read_text()
        except OSError as exc:
            log.error(
                "apple revoke: the Sign in with Apple key is not readable (%s)", type(exc).__name__
            )
            return None
        expires = int(now) + SECRET_TTL_SECONDS
        try:
            secret = jwt.encode(
                {
                    "iss": team_id,
                    "iat": int(now),
                    "exp": expires,
                    "aud": APPLE_AUDIENCE,
                    "sub": client_id,
                },
                key,
                algorithm="ES256",
                headers={"kid": key_id},
            )
        except (ValueError, TypeError, jwt.PyJWTError) as exc:
            log.error(
                "apple revoke: the Sign in with Apple key cannot sign (%s)", type(exc).__name__
            )
            return None
        self._secrets[client_id] = (secret, float(expires))
        return secret

    async def revoke(self, client_id: str, code: str) -> Outcome:
        secret = self.client_secret(client_id)
        if secret is None:
            return "failed"
        headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout, transport=self._transport, follow_redirects=False
            ) as http:
                exchanged = await http.post(
                    TOKEN_URL,
                    data={
                        "client_id": client_id,
                        "client_secret": secret,
                        "code": code,
                        "grant_type": "authorization_code",
                    },
                    headers=headers,
                )
                if exchanged.status_code != 200:
                    return self._refused(exchanged, client_id)
                try:
                    body = exchanged.json()
                except ValueError:
                    body = None
                if not isinstance(body, dict):
                    log.warning("apple revoke: Apple's token answer is not a JSON object")
                    return "failed"
                token, hint = body.get("refresh_token"), "refresh_token"
                if not isinstance(token, str) or not token:
                    token, hint = body.get("access_token"), "access_token"
                if not isinstance(token, str) or not token:
                    log.warning("apple revoke: Apple's token answer has no token")
                    return "failed"
                revoked = await http.post(
                    REVOKE_URL,
                    data={
                        "client_id": client_id,
                        "client_secret": secret,
                        "token": token,
                        "token_type_hint": hint,
                    },
                    headers=headers,
                )
        except httpx.HTTPError as exc:
            log.warning("apple revoke: Apple unreachable (%s)", type(exc).__name__)
            return "failed"
        if revoked.status_code != 200:
            log.warning("apple revoke: Apple's revoke answered %s", revoked.status_code)
            return "failed"
        return "revoked"

    def _refused(self, response: httpx.Response, client_id: str) -> Outcome:
        """Apple's /auth/token said no: a bad code is the app's; anything else is ours."""
        error = ""
        try:
            data = response.json()
            error = data.get("error", "") if isinstance(data, dict) else ""
        except ValueError:
            pass
        if response.status_code == 400 and error == "invalid_grant":
            return "invalid_code"  # expired (5 minutes), used, or not this app's
        if error == "invalid_client":
            # The key, Team ID, key ID or the client ID's Sign in with Apple capability.
            self._secrets.pop(client_id, None)
            log.error("apple revoke: Apple refused our client secret for %s", client_id)
        else:
            log.warning(
                "apple revoke: Apple's token endpoint answered %s %s",
                response.status_code,
                error[:40],
            )
        return "failed"


router = APIRouter(tags=["apple-revoke"])

_STATUS: dict[str, int] = {"revoked": 200, "invalid_code": 400, "failed": 502}


def _answer(outcome: str, status: int, retry_after: int | None = None) -> JSONResponse:
    response = JSONResponse({"outcome": outcome}, status_code=status)
    if retry_after is not None:
        response.headers["Retry-After"] = str(retry_after)
    response.headers["Cache-Control"] = "no-store"
    return response


@router.post("/apple/revoke", include_in_schema=False)
async def apple_revoke(request: Request) -> JSONResponse:
    """`{client_id, authorization_code}` → `{outcome: revoked}` (200), `invalid_code` (400: expired,
    used or not this app's), `invalid_client` / `invalid_request` (400), `failed` (502: Apple
    unreachable or refusing, or this relay's key missing), `rate_limited` (429). Off: 404."""
    settings: Settings = request.app.state.settings
    if not settings.apple_revoke_serve:
        raise HTTPException(status_code=404)
    limiters: dict[str, RateLimiter] = request.app.state.limiters
    ip = request.client.host[:45] if request.client else "unknown"
    for name, key in (("apple_revoke_ip", ip), ("apple_revoke_all", "all")):
        limiter = limiters[name]
        if not limiter.try_acquire(key):
            return _answer("rate_limited", 429, limiter.retry_after_seconds(key))
    # Stop reading past MAX_BODY_BYTES, whatever the proxy in front lets through.
    raw = b""
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > MAX_BODY_BYTES:
            return _answer("invalid_request", 400)
    try:
        ask = RevokeRequest.model_validate_json(raw)
    except ValidationError:
        return _answer("invalid_request", 400)
    if ask.client_id not in settings.apple_siwa_client_id_list:
        log.info("apple revoke: invalid_client")
        return _answer("invalid_client", 400)
    revoker: AppleRevoker = request.app.state.apple_revoker
    outcome = await revoker.revoke(ask.client_id, ask.authorization_code)
    log.info(
        "apple revoke: %s for %s",
        outcome,
        ask.client_id,
        extra={"outcome": outcome, "client_id": ask.client_id},
    )
    return _answer(outcome, _STATUS[outcome])
