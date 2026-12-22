"""Sending through the open push relay (docs/PUSH_RELAY.md §4), PUSH_RELAY_PUBLIC=true.

This server never holds a device's push token then: its devices register the handle the relay made
for them (`devices.push_token` keeps it, `push_relay_tag` names the device). A push says which
handle, one of two kinds and the badge; no text, name or id leaves this server.
"""

import logging
import time
from typing import Any

import httpx
from pydantic import ValidationError

from app.core.settings import Settings
from app.modules.auth.models import Device
from app.modules.notifications.providers import PushResult
from app.modules.notifications.relay import RELAY_TIMEOUT_SECONDS, USER_AGENT, RelayAnswer
from app.modules.notifications.relay_handles import public_key, sign, signing_key
from app.modules.outbound import signed

log = logging.getLogger("app.push.relay_public")

# After "the service is over" (410) the relay is asked again only this much later.
ENDED_FOR_SECONDS = 24 * 3600
BADGE_MAX = 9999


def server_key(settings: Settings) -> str:
    """This server's public key: what the app has its handles made for (GET /server)."""
    return public_key(signing_key(settings.secret_key))


def relay_origin(settings: Settings) -> str:
    return settings.push_relay_public_url.strip().rstrip("/")


class PublicRelayPushProvider:
    # A relay never relays through another relay (REVIEW-v0.1.62 #7).
    delivers = False
    # Devices are registered with a handle, and repeated pushes to one say nothing new (§4.4).
    takes_handles = True

    def __init__(
        self, provider: str, *, settings: Settings, client: httpx.AsyncClient | None = None
    ) -> None:
        self.provider = provider
        self.url = f"{relay_origin(settings)}/api/v1/push-relay/public/send"
        self.key = signing_key(settings.secret_key)
        self.client = client or httpx.AsyncClient(
            timeout=RELAY_TIMEOUT_SECONDS, follow_redirects=False
        )
        self._ended_until = 0.0

    def body(self, device: Device, payload: dict[str, Any]) -> bytes:
        return signed.body_bytes(
            {
                "handle": device.push_token,
                "kind": "message" if payload.get("kind") == "message" else "other",
                "badge": max(0, min(BADGE_MAX, int(payload.get("badge") or 0))),
            }
        )

    async def send(self, device: Device, payload: dict[str, Any]) -> PushResult:
        if time.monotonic() < self._ended_until:
            return PushResult("failed", "relay_ended")
        body = self.body(device, payload)
        timestamp = int(time.time())
        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": USER_AGENT,
            "X-Taylis-Timestamp": str(timestamp),
            "X-Taylis-Signature": sign(self.key, timestamp, body),
        }
        try:
            response = await self.client.post(self.url, content=body, headers=headers)
        except httpx.HTTPError as exc:
            return PushResult("retry", f"relay transport: {type(exc).__name__}")
        status = response.status_code
        if status == 200:
            try:
                answer = RelayAnswer.model_validate(response.json())
            except (ValueError, ValidationError):
                return PushResult("retry", "relay answer unreadable")
            return PushResult(answer.outcome, answer.detail, answer.retry_after)
        if status == 410:
            self._ended_until = time.monotonic() + ENDED_FOR_SECONDS
            log.error("open push relay: the service has ended; phones get no pushes")
            return PushResult("failed", "relay_ended")
        if status in (401, 403, 404):
            log.error("open push relay refused us (%s): see docs/PUSH_RELAY.md §4.3", status)
            return PushResult("retry", f"relay {status}")
        if status == 429 or status >= 500:
            wait = response.headers.get("retry-after", "")
            return PushResult("retry", f"relay {status}", float(wait) if wait.isdigit() else None)
        return PushResult("failed", f"relay {status}")
