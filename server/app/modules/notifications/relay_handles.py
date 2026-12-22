"""What the open push relay's two sides share (docs/PUSH_RELAY.md §4): signatures and handles.

- A server that uses the relay signs with an Ed25519 key derived from its SECRET_KEY; the public
  half (base64url) is its name. Nothing is registered or handed over.
- A handle is the relay's own ciphertext (AES-GCM) over what it needs to push to one device for
  one server: only the relay opens it, and only the server named in it may use it.
- A tag names the pair (server, device token) without revealing either: handles are different each
  time, the tag is not.
"""

import base64
import binascii
import hashlib
import hmac
import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path

from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

HANDLE_PREFIX = "trh1."
HANDLE_MAX_LENGTH = 2600  # PostgreSQL's btree row limit (devices_push_token_uniq) is 2704 bytes
SIGNATURE_PREFIX = "ed25519="
_NONCE_BYTES = 12
_KEY_BYTES = 32
_SIGNING_CONTEXT = b"taylis-push-relay-v1."


def b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def unb64(text: str) -> bytes | None:
    try:
        raw = base64.b64decode(text + "=" * (-len(text) % 4), altchars=b"-_", validate=True)
    except (ValueError, binascii.Error):
        return None
    return raw


# --- the asking server's key ---------------------------------------------------------------


def signing_key(secret_key: str) -> Ed25519PrivateKey:
    seed = HKDF(
        algorithm=hashes.SHA256(), length=32, salt=None, info=b"taylis push relay signing key"
    ).derive(secret_key.encode())
    return Ed25519PrivateKey.from_private_bytes(seed)


def public_key(key: Ed25519PrivateKey) -> str:
    return b64(key.public_key().public_bytes_raw())


def valid_public_key(text: str) -> bool:
    raw = unb64(text)
    return raw is not None and len(raw) == _KEY_BYTES and b64(raw) == text


def _signed(timestamp: int, body: bytes) -> bytes:
    return _SIGNING_CONTEXT + str(timestamp).encode() + b"." + body


def sign(key: Ed25519PrivateKey, timestamp: int, body: bytes) -> str:
    return SIGNATURE_PREFIX + b64(key.sign(_signed(timestamp, body)))


def verify(server_key: str, timestamp: int, body: bytes, signature: str) -> bool:
    raw_key = unb64(server_key)
    if not signature.startswith(SIGNATURE_PREFIX) or raw_key is None or len(raw_key) != _KEY_BYTES:
        return False
    given = unb64(signature[len(SIGNATURE_PREFIX) :])
    if given is None:
        return False
    try:
        Ed25519PublicKey.from_public_bytes(raw_key).verify(given, _signed(timestamp, body))
    except (InvalidSignature, ValueError):
        return False
    return True


# --- the relay's keys and handles ----------------------------------------------------------


@dataclass(frozen=True)
class HandleContent:
    server_key: str
    provider: str  # apns | fcm
    token: str
    environment: str | None
    ref: str  # the app's own random name for the workspace, returned in the push
    lang: str
    issued_ms: int
    expires_ms: int


@dataclass(frozen=True)
class RelayKeys:
    """`handle`: the newest first (it seals; the older ones still open); `tag`: never changes."""

    handle: tuple[bytes, ...]
    tag: bytes

    @classmethod
    def load(cls, folder: str) -> "RelayKeys | None":
        """`public_handle_keys` (one base64url 32-byte key per line, the newest first) and
        `public_tag_key` in `folder`; None when either is missing or malformed."""
        try:
            lines = (Path(folder) / "public_handle_keys").read_text().split()
            tag_text = (Path(folder) / "public_tag_key").read_text().strip()
        except (OSError, UnicodeDecodeError):
            return None
        keys = [unb64(line) for line in lines]
        tag = unb64(tag_text)
        if not keys or tag is None or len(tag) != _KEY_BYTES:
            return None
        good = tuple(k for k in keys if k is not None and len(k) == _KEY_BYTES)
        return cls(good, tag) if len(good) == len(keys) else None

    def tag_for(self, server_key: str, provider: str, token: str) -> str:
        message = "\n".join((server_key, provider, token)).encode()
        return b64(hmac.new(self.tag, message, hashlib.sha256).digest())

    def seal(self, content: HandleContent) -> str:
        nonce = os.urandom(_NONCE_BYTES)
        plain = json.dumps(asdict(content), separators=(",", ":")).encode()
        sealed = AESGCM(self.handle[0]).encrypt(nonce, plain, HANDLE_PREFIX.encode())
        return HANDLE_PREFIX + b64(nonce + sealed)

    def open(self, handle: str) -> HandleContent | None:
        if not handle.startswith(HANDLE_PREFIX):
            return None
        raw = unb64(handle[len(HANDLE_PREFIX) :])
        if raw is None or len(raw) <= _NONCE_BYTES:
            return None
        for key in self.handle:
            try:
                plain = AESGCM(key).decrypt(
                    raw[:_NONCE_BYTES], raw[_NONCE_BYTES:], HANDLE_PREFIX.encode()
                )
            except InvalidTag:
                continue
            return HandleContent(**json.loads(plain))
        return None
