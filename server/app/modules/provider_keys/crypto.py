"""The encryption of administrator-entered API keys (M197, docs/AI.md §16, SECURITY.md §7).

AES-256-GCM with a 32-byte key derived by HKDF-SHA256 from the server's SECRET_KEY under a fixed
label, so it is separate from every other use of SECRET_KEY (access tokens, signed avatar links,
the drive's share cookies). A fresh random 96-bit nonce per encryption; the provider name is the
associated data, so a row copied onto another provider does not decrypt. A row that does not
decrypt (SECRET_KEY changed, the database restored on another server, a damaged row) reads as
unreadable, never as an error.
"""

import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

KDF_INFO = b"taylis/provider-keys/aes-256-gcm/v1"
NONCE_BYTES = 12


def derive_key(secret_key: str) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=KDF_INFO).derive(
        secret_key.encode("utf-8")
    )


class KeyBox:
    """Seals and opens API keys with the key derived from SECRET_KEY."""

    def __init__(self, secret_key: str) -> None:
        self._aead = AESGCM(derive_key(secret_key))

    def __repr__(self) -> str:  # never shows the derived key
        return "KeyBox()"

    def seal(self, provider: str, plaintext: str) -> tuple[bytes, bytes]:
        """(nonce, ciphertext with the GCM tag)."""
        nonce = os.urandom(NONCE_BYTES)
        return nonce, self._aead.encrypt(nonce, plaintext.encode("utf-8"), provider.encode())

    def open(self, provider: str, nonce: bytes, ciphertext: bytes) -> str | None:
        """The key, or None when it does not decrypt with this SECRET_KEY (or is damaged)."""
        try:
            raw = self._aead.decrypt(bytes(nonce), bytes(ciphertext), provider.encode())
        except (InvalidTag, ValueError):
            return None
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            return None
