"""Encrypted session vault for browser authentication persistence.

Stores Playwright storageState (cookies + localStorage) encrypted with
AES-256-GCM.  **Never stores plaintext credentials** (usernames/passwords) —
only post-login session state.  This makes the vault safe for all auth
methods: password, SMS code, QR scan, OAuth, 2FA.

Architecture
~~~~~~~~~~~~

1. ``SessionVault`` provides high-level save / load / delete / list / cleanup.
   Every ``load`` reads the backend: the stored file is the only copy of a
   session, so there is no second copy to keep in sync.
2. Encryption uses AES-256-GCM via Python ``cryptography`` (lazy import).
   AESGCM instance is cached to avoid repeated object creation.
3. Storage is delegated to a ``SessionVaultBackend`` protocol — swap in a
   database backend for Sandbox with zero changes to vault logic.
4. ``cleanup_expired()`` uses asyncio.gather for parallel processing of all sessions. It deletes expired
   sessions and sets unreadable ones aside as ``.corrupted`` (as ``load`` does) instead of destroying them.


[INPUT]
- .backends.protocols::SessionVaultBackend (POS: storage backend interface)
- .exceptions::* (POS: Exception type definitions for SessionVault. Provides fine-grained error classification for targeted error handling by callers.)
- .maintenance::SessionVaultMaintenanceMixin (POS: metadata listing and expired / unreadable session sweep)

[OUTPUT]
- SessionEntry: immutable saved session record
- VaultMetrics: runtime encryption and decryption metrics
- SessionVault: encrypted session CRUD manager with metrics

[POS]
Encrypted session storage module for the browser toolkit. Called by BrowserSession's
save_session / restore_session / list_sessions / delete_session methods.
Protects data at rest via AES-256-GCM; Backend Protocol supports local file and database storage.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import TYPE_CHECKING, Any

import orjson

if TYPE_CHECKING:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from .backends.protocols import SessionVaultBackend
from .exceptions import (
    CorruptedSessionError,
    DecryptionError,
    EncryptionError,
    InvalidDomainError,
    SessionVaultError,
)
from .maintenance import SessionVaultMaintenanceMixin
from .types import SessionEntry, SessionSummary, VaultMetrics

logger = logging.getLogger(__name__)

_DEFAULT_TTL_DAYS = 30


class SessionVault(SessionVaultMaintenanceMixin):
    """AES-256-GCM encrypted session storage.

    Each entry is serialized to JSON, encrypted with a per-vault key, and
    stored as ``nonce(12) || ciphertext || tag(16)`` via the backend.
    """

    def __init__(self, backend: SessionVaultBackend, encryption_key: bytes) -> None:
        """Initialize SessionVault.

        Args:
            backend: Storage backend implementation
            encryption_key: 256-bit AES key
        """
        if len(encryption_key) != 32:
            raise ValueError(f"Encryption key must be 32 bytes, got {len(encryption_key)}")
        self._backend = backend
        self._key = encryption_key
        self._cipher: AESGCM | None = None
        self._metrics = VaultMetrics()
        # Every change to a stored session and to the deletion records runs under this lock among the coroutines of
        # this process, and under the backend's lock across processes, so a write-back, a deletion and an explicit
        # save of one domain never interleave.
        self._lock = asyncio.Lock()

    def _get_cipher(self) -> AESGCM:
        """Get cached AESGCM instance (lazy initialization)."""
        if self._cipher is None:
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM

            self._cipher = AESGCM(self._key)
        return self._cipher

    def _encrypt(self, plaintext: bytes) -> bytes:
        start = time.perf_counter()
        try:
            nonce = os.urandom(12)
            ciphertext_with_tag = self._get_cipher().encrypt(nonce, plaintext, None)
            elapsed_ms = (time.perf_counter() - start) * 1000
            self._metrics.encryption_count += 1
            self._metrics.encryption_total_ms += elapsed_ms
            return nonce + ciphertext_with_tag
        except Exception as exc:
            logger.error("Encryption failed: %s", exc)
            raise EncryptionError(f"Failed to encrypt session data: {exc}") from exc

    def _decrypt(self, data: bytes) -> bytes:
        if len(data) < 29:
            raise DecryptionError(f"Ciphertext too short: {len(data)} bytes (expected >= 29)")

        start = time.perf_counter()
        try:
            nonce = data[:12]
            ciphertext_with_tag = data[12:]
            plaintext = self._get_cipher().decrypt(nonce, ciphertext_with_tag, None)
            elapsed_ms = (time.perf_counter() - start) * 1000
            self._metrics.decryption_count += 1
            self._metrics.decryption_total_ms += elapsed_ms
            return plaintext
        except Exception as exc:
            logger.error("Decryption failed: %s", exc)
            raise DecryptionError(f"Failed to decrypt session data: {exc}") from exc

    async def save(
        self,
        domain: str,
        storage_state: Any,
        *,
        origin: str | None = None,
        ttl_days: int | None = _DEFAULT_TTL_DAYS,
        unless_deleted: bool = False,
    ) -> bool:
        """Encrypt and persist a session for *domain*; returns False when nothing was written.

        *origin* is the web origin the session's localStorage belongs to; None stores a session without one. An explicit
        save re-adds a domain deleted before. A write-back of a live session passes ``unless_deleted=True``: a domain
        deleted since stays deleted until an explicit save.
        """
        async with self._lock, self._backend.locked():
            if unless_deleted and await self._backend.is_deleted(domain):
                return False
            await self._write(domain, storage_state, origin=origin, ttl_days=ttl_days)
            await self._backend.clear_deleted(domain)
            return True

    async def _write(self, domain: str, storage_state: Any, *, origin: str | None, ttl_days: int | None) -> None:
        now = time.time()
        expires_at = (now + ttl_days * 86400) if ttl_days is not None else None

        try:
            payload = orjson.dumps(
                {
                    "domain": domain,
                    "origin": origin,
                    "storage_state": storage_state,
                    "created_at": now,
                    "expires_at": expires_at,
                }
            )
        except (TypeError, ValueError) as exc:
            logger.error("Failed to serialize session data for %s: %s", domain, exc)
            raise ValueError(f"Invalid session data for {domain}: {exc}") from exc

        try:
            encrypted = self._encrypt(payload)
            await self._backend.write(domain, encrypted)
        except (EncryptionError, InvalidDomainError):
            raise
        except Exception as exc:
            logger.error("Failed to write session for %s: %s", domain, exc)
            raise OSError(f"Failed to save session for {domain}: {exc}") from exc

    async def load(self, domain: str) -> SessionEntry | None:
        """Load and decrypt a session.  Returns ``None`` if absent or expired.

        A file that cannot be decrypted is set aside as ``.corrupted`` and reported as absent.
        A decrypted payload with an invalid structure is set aside the same way, then raises
        ``CorruptedSessionError``.
        """
        data = await self._backend.read(domain)
        if data is None:
            return None

        try:
            plaintext = self._decrypt(data)
        except DecryptionError as exc:
            logger.error("Decryption failed for %s: %s", domain, exc)
            await self._remove_if_unchanged(domain, data, backup_as_corrupted=True)
            return None

        try:
            raw = orjson.loads(plaintext)
            entry = SessionEntry(
                domain=raw["domain"],
                origin=raw.get("origin"),
                storage_state=raw["storage_state"],
                created_at=raw["created_at"],
                expires_at=raw.get("expires_at"),
            )
        except (KeyError, ValueError, TypeError) as exc:
            logger.error("Invalid session data for %s: %s", domain, exc)
            await self._remove_if_unchanged(domain, data, backup_as_corrupted=True)
            raise CorruptedSessionError(f"Session data for {domain} is corrupted") from exc

        if entry.is_expired:
            await self._remove_if_unchanged(domain, data)
            logger.warning("Session for %s expired, removed", domain)
            return None

        return entry

    async def _remove_if_unchanged(self, domain: str, data: bytes, *, backup_as_corrupted: bool = False) -> bool:
        """Delete the stored session of *domain* if it still holds *data*, the bytes that were judged; True if removed.

        A save may have replaced the file since it was read: the replacement is not the one that was judged, so it stays.
        """
        async with self._lock, self._backend.locked():
            if await self._backend.read(domain) != data:
                return False
            if backup_as_corrupted:
                await self._backend.backup_corrupted(domain, data)
            await self._backend.delete(domain)
            return True

    async def delete(self, domain: str) -> bool:
        """Delete the session for *domain* and leave a deletion record. Returns whether a session existed.

        The record is what keeps a live session that still holds the login from writing it back on close.
        """
        async with self._lock, self._backend.locked():
            await self._backend.mark_deleted(domain)
            return await self._backend.delete(domain)

    @property
    def metrics(self) -> VaultMetrics:
        """Get runtime encryption and decryption metrics."""
        return self._metrics

    async def list_domains(self) -> list[str]:
        """Return all domains that have a saved session."""
        return await self._backend.list_all()


__all__ = [
    "CorruptedSessionError",
    "DecryptionError",
    "EncryptionError",
    "InvalidDomainError",
    "SessionEntry",
    "SessionSummary",
    "SessionVault",
    "SessionVaultError",
    "VaultMetrics",
]
