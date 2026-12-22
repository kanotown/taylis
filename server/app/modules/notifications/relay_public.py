"""The open push relay (docs/PUSH_RELAY.md §4): pushes for servers nobody registered.

The app, not the operator, gives the permission: it asks this relay for a handle made for one
server (`/handles`) and gives it to that server, which sends it back signed with its own key
(`/send`). Signing out ends the handles (`/revoke`). The texts are the relay's own; a server says
only which of two they are and the badge. Off (404) unless PUSH_RELAY_PUBLIC_SERVE says otherwise.

Kept: a row per ended (server, device) pair, as a hash (push_relay_revocations). Never kept or
logged: tokens, handles, server keys, IP addresses.
"""

import asyncio
import hashlib
import ipaddress
import logging
import time
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app import i18n
from app.core.ratelimit import RateLimiter
from app.core.settings import Settings
from app.core.time import utcnow
from app.modules.auth.models import Device
from app.modules.notifications.models import PushRelayRevocation
from app.modules.notifications.providers import (
    APNsPushProvider,
    FCMPushProvider,
    PushProvider,
    PushResult,
)
from app.modules.notifications.relay_handles import (
    HANDLE_MAX_LENGTH,
    HandleContent,
    RelayKeys,
    valid_public_key,
    verify,
)

log = logging.getLogger("app.push.relay_public")

PUBLIC_PATH = "/push-relay/public"
MAX_SKEW_SECONDS = 300
MAX_BODY_BYTES = 8 * 1024
HANDLE_DAYS = 90
# A revocation outlives every handle made before it.
REVOCATION_DAYS = HANDLE_DAYS + 1
PROVIDER_TIMEOUT_SECONDS = 15.0
SLOT_WAIT_SECONDS = 5.0
TITLE = "Taylis"
TEXTS = {"message": "push.relay.message", "other": "push.relay.other"}


class HandleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    server_key: str = Field(max_length=64)
    provider: Literal["apns", "fcm"]
    # APNs tokens go into the request's path: hexadecimal only.
    token: str = Field(min_length=16, max_length=1024, pattern=r"^[A-Za-z0-9_:\-]+$", repr=False)
    environment: Literal["sandbox", "production"] | None = None
    ref: str = Field(pattern=r"^[A-Za-z0-9_-]{16,64}$")
    lang: Literal["ja", "en", "zh-Hans"] = "ja"

    @model_validator(mode="after")
    def _check(self) -> "HandleRequest":
        if not valid_public_key(self.server_key):
            raise ValueError("server_key")
        if self.provider == "apns" and (
            self.environment is None or any(c not in "0123456789abcdefABCDEF" for c in self.token)
        ):
            raise ValueError("apns")
        return self


class SendRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    handle: str = Field(min_length=1, max_length=HANDLE_MAX_LENGTH, repr=False)
    kind: Literal["message", "other"]
    badge: int = Field(ge=0, le=9999)


class RevokeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    handle: str = Field(min_length=1, max_length=HANDLE_MAX_LENGTH, repr=False)


# --- state kept in memory (one process; PUSH_RELAY.md §4.6) --------------------------------


class Breaker:
    """Pauses the open relay by itself when APNs / FCM keep refusing or failing, so that other
    people's traffic never wears out what the lab's own pushes go through."""

    def __init__(self, failures: int = 20, pause_seconds: float = 600.0) -> None:
        self.failures = failures
        self.pause_seconds = pause_seconds
        self._row = 0
        self._until = 0.0

    def wait(self, now: float | None = None) -> float | None:
        now = time.monotonic() if now is None else now
        return self._until - now if now < self._until else None

    def record(self, ok: bool, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        if ok:
            self._row = 0
            return
        self._row += 1
        if self._row >= self.failures:
            self._row = 0
            self._until = now + self.pause_seconds
            log.error(
                "open push relay: paused for %d s after %d failures in a row",
                int(self.pause_seconds),
                self.failures,
            )


class PublicRelay:
    """The open relay's limits, breaker and own providers (built once per app)."""

    def __init__(self, settings: Settings) -> None:
        def per_minute(count: int) -> RateLimiter:
            return RateLimiter(count)

        def per_day(count: int) -> RateLimiter:
            return RateLimiter(count / (24 * 60), burst=count)

        self.device = (
            per_minute(settings.push_relay_public_device_per_minute),
            per_day(settings.push_relay_public_device_per_day),
        )
        self.server = (
            per_minute(settings.push_relay_public_server_per_minute),
            per_day(settings.push_relay_public_server_per_day),
        )
        self.everyone = (
            per_minute(settings.push_relay_public_total_per_minute),
            per_day(settings.push_relay_public_total_per_day),
        )
        self.ip = per_minute(settings.push_relay_public_ip_per_minute)
        hourly = settings.push_relay_public_handles_per_ip_per_hour
        self.handles = RateLimiter(hourly / 60, burst=hourly)
        self.revokes = RateLimiter(hourly / 60, burst=hourly)
        self.slots = asyncio.Semaphore(settings.push_relay_public_concurrency)
        self.breaker = Breaker()
        self.providers = _own_providers(settings)

    def take(self, tag: str, server_key: str) -> int | None:
        """None when this push may go (and is counted); else the seconds to wait. Nothing is
        counted for a push that any of the limits refuses."""
        wanted = (
            [(limiter, tag) for limiter in self.device]
            + [(limiter, server_key) for limiter in self.server]
            + [(limiter, "all") for limiter in self.everyone]
        )
        waits = [
            limiter.retry_after_seconds(key)
            for limiter, key in wanted
            if not limiter.has_token(key)
        ]
        if waits:
            return max(waits)
        for limiter, key in wanted:
            limiter.try_acquire(key)
        return None


def _own_providers(settings: Settings) -> dict[str, PushProvider]:
    """The keys only third parties' pushes use (§4.6); a platform left out uses the server's."""
    own: dict[str, PushProvider] = {}
    if settings.push_relay_public_serve == "off":
        return own
    if settings.push_relay_public_apns_key_path and settings.push_relay_public_apns_key_id:
        own["apns"] = APNsPushProvider.from_files(
            key_path=settings.push_relay_public_apns_key_path,
            key_id=settings.push_relay_public_apns_key_id,
            team_id=settings.push_apns_team_id,
            bundle_id=settings.push_apns_bundle_id,
        )
    if settings.push_relay_public_fcm_service_account_path:
        own["fcm"] = FCMPushProvider.from_file(settings.push_relay_public_fcm_service_account_path)
    return own


def is_blocked(folder: str, *, server_key: str | None, ip: str) -> bool:
    """`public_blocked` in the relay's secrets folder: a server key or an IP range per line."""
    try:
        lines = (Path(folder) / "public_blocked").read_text().splitlines()
    except (OSError, UnicodeDecodeError):
        return False
    for line in lines:
        entry = line.split("#", 1)[0].strip()
        if not entry:
            continue
        if entry == server_key:
            return True
        try:
            if ipaddress.ip_address(ip) in ipaddress.ip_network(entry, strict=False):
                return True
        except ValueError:
            continue
    return False


# --- revocations -----------------------------------------------------------------------------


def _tag_hash(tag: str) -> bytes:
    return hashlib.sha256(tag.encode()).digest()


async def revoke_tag(db: AsyncSession, tag: str, until_ms: int) -> None:
    """Ends the tag's handles made up to `until_ms`: when the handle given back was made, not now,
    so that a sign-out delivered late never ends the handle of a later sign-in."""
    until = datetime.fromtimestamp(until_ms / 1000, UTC)
    statement = insert(PushRelayRevocation).values(
        tag_hash=_tag_hash(tag),
        revoked_at=until,
        expires_at=until + timedelta(days=REVOCATION_DAYS),
    )
    await db.execute(
        statement.on_conflict_do_update(
            index_elements=[PushRelayRevocation.tag_hash],
            set_={
                "revoked_at": func.greatest(
                    PushRelayRevocation.revoked_at, statement.excluded.revoked_at
                ),
                "expires_at": func.greatest(
                    PushRelayRevocation.expires_at, statement.excluded.expires_at
                ),
            },
        )
    )
    await db.commit()


async def _revoked(db: AsyncSession, tag: str, issued_ms: int) -> bool:
    revoked_at = (
        await db.execute(
            select(PushRelayRevocation.revoked_at).where(
                PushRelayRevocation.tag_hash == _tag_hash(tag)
            )
        )
    ).scalar_one_or_none()
    return revoked_at is not None and issued_ms <= round(revoked_at.timestamp() * 1000)


async def purge_revocations(db: AsyncSession, now: datetime) -> int:
    stmt = (
        delete(PushRelayRevocation)
        .where(PushRelayRevocation.expires_at <= now)
        .returning(PushRelayRevocation.tag_hash)
    )
    return len((await db.execute(stmt)).all())


# --- the endpoints ---------------------------------------------------------------------------

router = APIRouter(tags=["push-relay"], prefix=PUBLIC_PATH)


class _Refused(Exception):
    def __init__(self, status: int, code: str, retry_after: float | None = None) -> None:
        self.status = status
        self.code = code
        self.retry_after = retry_after

    def response(self) -> JSONResponse:
        answer = JSONResponse(
            {"error": {"code": self.code, "message": self.code, "details": {}}},
            status_code=self.status,
        )
        answer.headers["Cache-Control"] = "no-store"
        if self.retry_after is not None:
            answer.headers["Retry-After"] = str(max(1, int(self.retry_after) + 1))
        return answer


def _ok(body: Mapping[str, Any]) -> JSONResponse:
    return JSONResponse(dict(body), headers={"Cache-Control": "no-store"})


def _ip(request: Request) -> str:
    return request.client.host[:45] if request.client else "unknown"


def _ip_bucket(ip: str) -> str:
    """One IPv6 customer has a whole /64: they share one bucket."""
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    if address.version == 6:
        return str(ipaddress.ip_network(f"{ip}/64", strict=False))
    return ip


def _state(request: Request, *, ending: bool = False) -> tuple[Settings, PublicRelay, RelayKeys]:
    """The relay when it serves. `ending`: a sign-out is taken while it is paused or over, too."""
    settings: Settings = request.app.state.settings
    mode = settings.push_relay_public_serve
    if mode == "off":
        raise HTTPException(status_code=404)
    if not ending:
        if mode == "ended":
            raise _Refused(410, "relay_ended")
        if mode == "paused":
            raise _Refused(503, "relay_paused", 300)
    keys = RelayKeys.load(settings.push_relay_secrets_dir)
    if keys is None:
        # Not "invalid handle": every server would drop its devices over our mistake.
        log.error("open push relay: public_handle_keys / public_tag_key missing or malformed")
        raise _Refused(503, "relay_not_configured", 300)
    return settings, request.app.state.push_relay_public, keys


async def _body(request: Request) -> bytes:
    raw = b""
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > MAX_BODY_BYTES:
            raise _Refused(413, "too_large")
    return raw


@router.post("/handles", include_in_schema=False)
async def create_handle(request: Request) -> JSONResponse:
    try:
        settings, relay, keys = _state(request)
        ip = _ip(request)
        bucket = _ip_bucket(ip)
        if not relay.handles.try_acquire(bucket):
            raise _Refused(429, "rate_limited", relay.handles.retry_after_seconds(bucket))
        try:
            ask = HandleRequest.model_validate_json(await _body(request))
        except ValidationError:
            raise _Refused(422, "validation_error") from None
        if is_blocked(settings.push_relay_secrets_dir, server_key=ask.server_key, ip=ip):
            raise _Refused(403, "relay_blocked")
    except _Refused as refused:
        return refused.response()
    now = utcnow()
    expires = now + timedelta(days=HANDLE_DAYS)
    token = ask.token.lower() if ask.provider == "apns" else ask.token
    handle = keys.seal(
        HandleContent(
            server_key=ask.server_key,
            provider=ask.provider,
            token=token,
            environment=ask.environment if ask.provider == "apns" else None,
            ref=ask.ref,
            lang=ask.lang,
            issued_ms=int(now.timestamp() * 1000),
            expires_ms=int(expires.timestamp() * 1000),
        )
    )
    return _ok(
        {
            "handle": handle,
            "tag": keys.tag_for(ask.server_key, ask.provider, token),
            "expires_at": expires.isoformat().replace("+00:00", "Z"),
        }
    )


@router.post("/revoke", include_in_schema=False)
async def revoke_handle(request: Request) -> JSONResponse:
    """Ends this handle and the earlier ones for its (server, device). Holding one is the proof."""
    try:
        _, relay, keys = _state(request, ending=True)
        bucket = _ip_bucket(_ip(request))
        if not relay.revokes.try_acquire(bucket):
            raise _Refused(429, "rate_limited", relay.revokes.retry_after_seconds(bucket))
        try:
            ask = RevokeRequest.model_validate_json(await _body(request))
        except ValidationError:
            raise _Refused(422, "validation_error") from None
    except _Refused as refused:
        return refused.response()
    content = keys.open(ask.handle)
    # A handle this relay cannot open sends nothing either: the app has nothing left to do.
    if content is not None:
        async with request.app.state.db.session_factory() as db:
            tag = keys.tag_for(content.server_key, content.provider, content.token)
            await revoke_tag(db, tag, content.issued_ms)
    return _ok({"outcome": "revoked"})


def _payload(content: HandleContent, kind: str, badge: int, now: datetime) -> dict[str, Any]:
    locale = i18n.normalize(content.lang) or i18n.DEFAULT
    return {
        "kind": "relay",
        "relay_kind": kind,
        "ref": content.ref,
        "title": TITLE,
        "body": i18n.t(TEXTS[kind], locale),
        "badge": badge,
        "collapse_key": content.ref,
        "sent_at": now.isoformat().replace("+00:00", "Z"),
        "expires_at": (now + timedelta(minutes=10)).isoformat(),
    }


@router.post("/send", include_in_schema=False)
async def send(request: Request) -> JSONResponse:
    try:
        settings, relay, keys = _state(request)
        ip = _ip(request)
        bucket = _ip_bucket(ip)
        if not relay.ip.try_acquire(bucket):
            raise _Refused(429, "rate_limited", relay.ip.retry_after_seconds(bucket))
        raw = await _body(request)
        try:
            ask = SendRequest.model_validate_json(raw)
        except ValidationError:
            raise _Refused(422, "validation_error") from None
        content = keys.open(ask.handle)
        if content is None:
            return _ok({"outcome": "invalid_token", "detail": "relay_handle_unknown"})
        try:
            timestamp = int(request.headers.get("X-Taylis-Timestamp", ""))
        except ValueError:
            timestamp = 0
        signature = request.headers.get("X-Taylis-Signature", "")
        if abs(time.time() - timestamp) > MAX_SKEW_SECONDS or not verify(
            content.server_key, timestamp, raw, signature
        ):
            raise _Refused(401, "relay_unauthorized")
        if is_blocked(settings.push_relay_secrets_dir, server_key=content.server_key, ip=ip):
            raise _Refused(403, "relay_blocked")
        now = utcnow()
        if content.expires_ms <= int(now.timestamp() * 1000):
            return _ok({"outcome": "invalid_token", "detail": "relay_handle_expired"})
        tag = keys.tag_for(content.server_key, content.provider, content.token)
        async with request.app.state.db.session_factory() as db:
            if await _revoked(db, tag, content.issued_ms):
                return _ok({"outcome": "invalid_token", "detail": "relay_handle_revoked"})
        provider = relay.providers.get(content.provider) or request.app.state.push_providers.get(
            content.provider
        )
        if provider is None or not getattr(provider, "delivers", False):
            raise _Refused(503, "provider_not_configured", 300)
        paused = relay.breaker.wait()
        if paused is not None:
            raise _Refused(503, "relay_paused", paused)
        wait = relay.take(tag, content.server_key)
        if wait is not None:
            raise _Refused(429, "rate_limited", wait)
        result = await _deliver(
            relay, provider, content, _payload(content, ask.kind, ask.badge, now)
        )
    except _Refused as refused:
        return refused.response()
    log.info(
        "open push relay: %s via %s",
        result.outcome,
        content.provider,
        extra={"outcome": result.outcome, "kind": ask.kind},
    )
    return _ok(
        {"outcome": result.outcome, "detail": result.detail, "retry_after": result.retry_after}
    )


async def _deliver(
    relay: PublicRelay, provider: PushProvider, content: HandleContent, payload: dict[str, Any]
) -> PushResult:
    try:
        await asyncio.wait_for(relay.slots.acquire(), SLOT_WAIT_SECONDS)
    except TimeoutError:
        raise _Refused(429, "rate_limited", 5) from None
    try:
        device = Device(
            id=uuid.uuid4(),
            platform="ios" if content.provider == "apns" else "android",
            push_provider=content.provider,
            push_token=content.token,
            push_environment=content.environment,
        )
        try:
            result = await asyncio.wait_for(
                provider.send(device, payload), PROVIDER_TIMEOUT_SECONDS
            )
        except TimeoutError:
            result = PushResult("retry", "relay: provider timeout")
        except Exception as exc:  # e.g. an unreadable key: ours to fix, the push stays pending
            log.error("open push relay: the provider raised %s", type(exc).__name__)
            result = PushResult("retry", "relay: provider error")
    finally:
        relay.slots.release()
    if result.detail != "TooManyRequests":  # APNs: about this one device, not about us
        relay.breaker.record(result.outcome != "retry")
    if result.outcome == "retry" and (result.detail or "").startswith("transport"):
        result = PushResult("retry", "relay: provider unreachable")
    return result
