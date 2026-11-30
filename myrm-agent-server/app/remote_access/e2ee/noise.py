"""Noise_NK_25519_ChaChaPoly_SHA256: the handshake that keys a remote-access E2EE session.

[INPUT]
- The responder's static X25519 secret key; for the initiator, the responder's static public key
  (the pairing link carries it)
- A prologue both sides bind into the handshake hash (protocol version and purpose)

[OUTPUT]
- ``Handshake``: both roles of the NK pattern, ``-> e, es`` then ``<- e, ee`` (Noise Protocol Framework, rev. 34)
- ``TransportKeys``: the two 32-byte keys ``split`` yields, named by direction
- ``aead_seal`` / ``aead_open``: ChaCha20-Poly1305 with the framework's nonce layout (4 zero bytes, then the
  64-bit counter little-endian)

[POS]
Pure primitives, no I/O, no state beyond one handshake. The standard pattern is used as published so that the
official test vectors apply; nothing in it is specific to Myrm.
NK: the initiator carries no static key, so the responder learns nothing about who connected and the session is
authorised by what travels inside it (the pair token). The ``ee`` of the second message gives every session
forward secrecy against a later leak of the responder's static key.
"""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass
from enum import Enum

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from nacl import bindings
from nacl.exceptions import RuntimeError as NaClRuntimeError

from app.remote_access.e2ee.crypto import E2EECryptoError

PROTOCOL_NAME = b"Noise_NK_25519_ChaChaPoly_SHA256"
KEY_BYTES = 32
TAG_BYTES = 16
MAX_MESSAGE_BYTES = 65535
# Counters travel as 64-bit values but both ends of the protocol stay below 2**53, where a JavaScript number is
# still exact; the browser never has to hold a counter it cannot represent.
COUNTER_LIMIT = 1 << 53

_NONCE_PREFIX = b"\x00\x00\x00\x00"


class HandshakeError(E2EECryptoError):
    """The handshake message is malformed, out of order, or does not authenticate."""


class Role(Enum):
    INITIATOR = "initiator"
    RESPONDER = "responder"


@dataclass(frozen=True, slots=True)
class TransportKeys:
    """The keys of a finished handshake, by direction of travel."""

    initiator_to_responder: bytes
    responder_to_initiator: bytes


# The AEAD is OpenSSL's, not libsodium's: the libsodium PyNaCl ships seals at about 45 MB/s on arm64 (an Apple Silicon
# desktop is where this daemon runs), OpenSSL's at about 1.3 GB/s, and the output is the same bytes.
def aead_seal(key: bytes, counter: int, ad: bytes, plaintext: bytes) -> bytes:
    return ChaCha20Poly1305(key).encrypt(_nonce(counter), plaintext, ad)


def aead_open(key: bytes, counter: int, ad: bytes, ciphertext: bytes) -> bytes:
    try:
        return ChaCha20Poly1305(key).decrypt(_nonce(counter), ciphertext, ad)
    except InvalidTag as exc:
        raise E2EECryptoError("Decryption failed") from exc


def _nonce(counter: int) -> bytes:
    if not 0 <= counter < COUNTER_LIMIT:
        raise E2EECryptoError("Counter out of range")
    return _NONCE_PREFIX + counter.to_bytes(8, "little")


def _hmac(key: bytes, data: bytes) -> bytes:
    return hmac.new(key, data, hashlib.sha256).digest()


def _hkdf(chaining_key: bytes, material: bytes) -> tuple[bytes, bytes]:
    temp_key = _hmac(chaining_key, material)
    first = _hmac(temp_key, b"\x01")
    return first, _hmac(temp_key, first + b"\x02")


def _dh(secret: bytes, public: bytes) -> bytes:
    try:
        return bindings.crypto_scalarmult(secret, public)
    except NaClRuntimeError as exc:
        # libsodium refuses a low-order public key, whose shared secret would be all zeros.
        raise HandshakeError("Invalid public key") from exc


def _public_of(secret: bytes) -> bytes:
    return bindings.crypto_scalarmult_base(secret)


def _new_secret() -> bytes:
    return bindings.randombytes(KEY_BYTES)


class Handshake:
    """One NK handshake. The initiator writes first; the responder reads, writes, and both then ``split``."""

    def __init__(
        self,
        role: Role,
        *,
        prologue: bytes,
        remote_static: bytes | None = None,
        static_secret: bytes | None = None,
        ephemeral_secret: bytes | None = None,
    ) -> None:
        if role is Role.INITIATOR:
            if remote_static is None or len(remote_static) != KEY_BYTES:
                raise HandshakeError("The initiator needs the responder's static public key")
            self._responder_static = remote_static
        else:
            if static_secret is None or len(static_secret) != KEY_BYTES:
                raise HandshakeError("The responder needs its static secret key")
            self._responder_static = _public_of(static_secret)
        self._role = role
        self._static_secret = static_secret
        self._ephemeral_secret = ephemeral_secret if ephemeral_secret is not None else _new_secret()
        self._remote_ephemeral: bytes | None = None

        # Noise: h = the protocol name (it is exactly 32 bytes, so no padding and no hash), ck = h, then the
        # prologue and the responder's static key, which both sides know before the first message.
        self._h = PROTOCOL_NAME
        self._ck = PROTOCOL_NAME
        self._k: bytes | None = None
        self._n = 0
        self._step = 0
        self._mix_hash(prologue)
        self._mix_hash(self._responder_static)

    @property
    def handshake_hash(self) -> bytes:
        return self._h

    @property
    def finished(self) -> bool:
        return self._step == 2

    def write_message(self, payload: bytes = b"") -> bytes:
        """The next message this role sends, carrying ``payload`` (encrypted once ``es`` or ``ee`` has been mixed)."""
        if self._step != (0 if self._role is Role.INITIATOR else 1):
            raise HandshakeError("Not this role's turn to write")
        ephemeral_public = _public_of(self._ephemeral_secret)
        self._mix_hash(ephemeral_public)
        if self._role is Role.INITIATOR:
            self._mix_key(_dh(self._ephemeral_secret, self._responder_static))  # es
        else:
            self._mix_key(_dh(self._ephemeral_secret, self._require_remote_ephemeral()))  # ee
        message = ephemeral_public + self._encrypt_and_hash(payload)
        if len(message) > MAX_MESSAGE_BYTES:
            raise HandshakeError("Handshake message too long")
        self._step += 1
        return message

    def read_message(self, message: bytes) -> bytes:
        """Take the peer's next message; return the payload it carried."""
        if self._step != (1 if self._role is Role.INITIATOR else 0):
            raise HandshakeError("Not this role's turn to read")
        if not KEY_BYTES + TAG_BYTES <= len(message) <= MAX_MESSAGE_BYTES:
            raise HandshakeError("Handshake message has an invalid length")
        remote_ephemeral = message[:KEY_BYTES]
        self._remote_ephemeral = remote_ephemeral
        self._mix_hash(remote_ephemeral)
        if self._role is Role.RESPONDER:
            assert self._static_secret is not None
            self._mix_key(_dh(self._static_secret, remote_ephemeral))  # es
        else:
            self._mix_key(_dh(self._ephemeral_secret, remote_ephemeral))  # ee
        payload = self._decrypt_and_hash(message[KEY_BYTES:])
        self._step += 1
        return payload

    def split(self) -> TransportKeys:
        """The transport keys of the finished handshake."""
        if not self.finished:
            raise HandshakeError("The handshake is not finished")
        first, second = _hkdf(self._ck, b"")
        return TransportKeys(initiator_to_responder=first, responder_to_initiator=second)

    def _require_remote_ephemeral(self) -> bytes:
        if self._remote_ephemeral is None:
            raise HandshakeError("The peer's ephemeral key has not arrived")
        return self._remote_ephemeral

    def _mix_hash(self, data: bytes) -> None:
        self._h = hashlib.sha256(self._h + data).digest()

    def _mix_key(self, material: bytes) -> None:
        self._ck, self._k = _hkdf(self._ck, material)
        self._n = 0

    def _encrypt_and_hash(self, plaintext: bytes) -> bytes:
        if self._k is None:
            ciphertext = plaintext
        else:
            ciphertext = aead_seal(self._k, self._n, self._h, plaintext)
            self._n += 1
        self._mix_hash(ciphertext)
        return ciphertext

    def _decrypt_and_hash(self, ciphertext: bytes) -> bytes:
        if self._k is None:
            plaintext = ciphertext
        else:
            try:
                plaintext = aead_open(self._k, self._n, self._h, ciphertext)
            except E2EECryptoError as exc:
                raise HandshakeError("The handshake message does not authenticate") from exc
            self._n += 1
        self._mix_hash(ciphertext)
        return plaintext


__all__ = [
    "COUNTER_LIMIT",
    "KEY_BYTES",
    "MAX_MESSAGE_BYTES",
    "PROTOCOL_NAME",
    "TAG_BYTES",
    "Handshake",
    "HandshakeError",
    "Role",
    "TransportKeys",
    "aead_open",
    "aead_seal",
]
