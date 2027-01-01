# browser/session_vault/

## Overview

Encrypted session vault for browser authentication persistence. Stores Playwright storageState (cookies + the localStorage of one origin, recorded as `SessionEntry.origin`) encrypted with AES-256-GCM. Never stores plaintext credentials — only post-login session state. Every load reads and decrypts the backend, so the stored file is the only copy of a session; metrics count encryptions and decryptions. A deletion leaves a record in the backend (`mark_deleted`) that stays until an explicit save: a write-back that must not resurrect a deleted login (`save(..., unless_deleted=True)`) is refused while it stands, and a plain save clears it. Saves, deletions and removals of expired or unreadable sessions run under two locks: the in-process `_lock`, and the backend's `locked()`, an exclusive lock on `.vault.lock` (`utils/file_lock`: `flock` on POSIX, a byte-range lock on Windows) that holds across processes (the server runs several worker processes over one directory). A write-back in one process therefore cannot land after a deletion made in another. A removal deletes only the bytes it read (`_remove_if_unchanged`), so a session saved in the meantime survives.

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| `__init__.py` | Package | Public facade: `SessionVault` (save / load / delete + encryption, metrics, the deletion record and the `unless_deleted` write-back guard) | ✅ |
| `maintenance.py` | Mixin | `SessionVaultMaintenanceMixin`: `list_summaries` (metadata of every saved session) and `cleanup_expired` (removes expired sessions, and sets unreadable ones — wrong key, bad payload — aside as `.corrupted`, like `load`; both removals go through `_remove_if_unchanged`) | ✅ |
| `exceptions.py` | Config | Fine-grained exception hierarchy: `SessionVaultError`/`EncryptionError`/`DecryptionError`/`CorruptedSessionError`/`InvalidDomainError` | ✅ |
| `types.py` | Config | Data types: `SessionEntry`/`SessionSummary`/`VaultMetrics` | ✅ |
| `backends/` | Submodule | Pluggable storage backends (file/protocol) — see its `_ARCH.md` | ✅ |

## Key Dependencies

- `cryptography` — AES-256-GCM (lazy import)
- `orjson` — fast serialization
