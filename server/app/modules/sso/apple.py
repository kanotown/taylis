"""Sign in with Apple's ID tokens (M214, docs/SIGN_IN.md §5.3).

The iOS app signs in with `ASAuthorizationAppleIDProvider` and sends the ID token here; the server
checks it against Apple's published keys and never needs a Sign in with Apple key or registration
of its own. `AppleIdTokens` is the boundary: Apple's JWKS in production, a local key set in the
tests (no network).

The nonce binds the token to the server that issued it: the app hands Apple
hex(SHA-256("taylis-apple-v1|" + issuer + "|" + nonce)), the issuer being the server URL the app
is connected to. A hostile server that passes another server's nonce to the app gets a token
whose nonce was made with its own URL, which the other server's computation does not match
(SECURITY.md §6.2, the same mix-up as SSO.md §3's `iss`).
"""

import asyncio
import hashlib
from dataclasses import dataclass
from typing import Any

import jwt

from app.modules.sso.oidc import OIDCError, SigningKeySource, jwks_client

ISSUER = "https://appleid.apple.com"
JWKS_URL = "https://appleid.apple.com/auth/keys"
NONCE_PREFIX = "taylis-apple-v1"


def nonce_for_apple(issuer: str, nonce: str) -> str:
    """What the app passes to Apple as the request's nonce (and the token carries back)."""
    raw = f"{NONCE_PREFIX}|{issuer}|{nonce}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _flag(value: Any) -> bool:
    """Apple sends these as booleans or as the strings "true" / "false"."""
    return value is True or (isinstance(value, str) and value.lower() == "true")


@dataclass(frozen=True)
class AppleClaims:
    subject: str
    email: str | None
    email_verified: bool
    is_private_email: bool
    nonce: str | None


class AppleIdTokens:
    """Verifies an Apple ID token: RS256 with Apple's keys (the set cached an hour, no key kept
    longer: oidc.jwks_client; an unknown `kid` refetches the set), `iss`, `aud` among the accepted
    bundle IDs, `exp` / `iat`, `sub`. The nonce is the caller's (it knows the request)."""

    def __init__(self, *, keys: SigningKeySource | None = None, timeout_seconds: int = 10) -> None:
        self._keys: SigningKeySource = keys or jwks_client(JWKS_URL, timeout=timeout_seconds)

    async def verify(self, token: str, *, audiences: list[str]) -> AppleClaims:
        if not audiences:
            raise OIDCError("no accepted audience")
        try:
            key = await asyncio.to_thread(self._keys.get_signing_key_from_jwt, token)
            claims: dict[str, Any] = jwt.decode(
                token,
                key.key,
                algorithms=["RS256"],
                audience=audiences,
                issuer=ISSUER,
                leeway=60,
                options={"require": ["iss", "aud", "exp", "iat", "sub"]},
            )
        except (jwt.PyJWTError, jwt.PyJWKClientError) as exc:
            raise OIDCError(f"invalid apple id token: {type(exc).__name__}") from exc
        subject = claims.get("sub")
        if not isinstance(subject, str) or not subject or len(subject) > 255:
            raise OIDCError("invalid apple id token: subject")
        email = claims.get("email")
        nonce = claims.get("nonce")
        return AppleClaims(
            subject=subject,
            email=email if isinstance(email, str) and len(email) <= 254 else None,
            email_verified=_flag(claims.get("email_verified")),
            is_private_email=_flag(claims.get("is_private_email")),
            nonce=nonce if isinstance(nonce, str) else None,
        )
