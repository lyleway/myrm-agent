"""Key material helpers for remote-access E2EE: X25519 key pairs, URL-safe base64, session ids.

[INPUT]
- Raw bytes or URL-safe base64 text

[OUTPUT]
- ``E2EECryptoError``: the one error the E2EE modules raise for invalid key material or ciphertext
- ``generate_keypair`` / ``public_key_b64`` / ``public_key_from_b64`` / ``b64url_decode`` / ``new_session_id``

[POS]
Pure helpers, no I/O, no state. The handshake and the cipher live in ``noise.py`` and ``frames.py``.
"""

from __future__ import annotations

import base64
import binascii
import secrets

from nacl.public import PrivateKey

KEY_BYTES = 32


class E2EECryptoError(ValueError):
    """Invalid key material or ciphertext for E2EE operations."""


def generate_keypair() -> tuple[bytes, bytes]:
    """Return (public_key, secret_key) of a fresh X25519 key pair, each 32 bytes."""
    private = PrivateKey.generate()
    return bytes(private.public_key), bytes(private)


def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def b64url_decode(value: str) -> bytes:
    try:
        return base64.urlsafe_b64decode(value.encode("ascii") + b"=" * (-len(value) % 4))
    except (binascii.Error, UnicodeEncodeError) as exc:
        raise E2EECryptoError("Invalid base64") from exc


def public_key_b64(public_key: bytes) -> str:
    if len(public_key) != KEY_BYTES:
        raise E2EECryptoError("Invalid public key length")
    return b64url_encode(public_key)


def public_key_from_b64(value: str) -> bytes:
    raw = b64url_decode(value)
    if len(raw) != KEY_BYTES:
        raise E2EECryptoError("Invalid public key length")
    return raw


def new_session_id() -> str:
    return secrets.token_urlsafe(24)


__all__ = [
    "E2EECryptoError",
    "KEY_BYTES",
    "b64url_decode",
    "b64url_encode",
    "generate_keypair",
    "new_session_id",
    "public_key_b64",
    "public_key_from_b64",
]
