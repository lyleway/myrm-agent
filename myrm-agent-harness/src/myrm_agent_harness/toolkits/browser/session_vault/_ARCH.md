# browser/session_vault/

## Overview

Encrypted session vault for browser authentication persistence. Stores Playwright storageState (cookies + the localStorage of one origin, recorded as `SessionEntry.origin`) encrypted with AES-256-GCM. Never stores plaintext credentials — only post-login session state. Every load reads and decrypts the backend, so the stored file is the only copy of a session; metrics count encryptions and decryptions.

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| `__init__.py` | Package | Public facade: `SessionVault` (save / load / delete + encryption, metrics) | ✅ |
| `maintenance.py` | Mixin | `SessionVaultMaintenanceMixin`: `list_summaries` (metadata of every saved session) and `cleanup_expired` (deletes expired sessions and sets unreadable ones — wrong key, bad payload — aside as `.corrupted`, like `load`) | ✅ |
| `exceptions.py` | Config | Fine-grained exception hierarchy: `SessionVaultError`/`EncryptionError`/`DecryptionError`/`CorruptedSessionError`/`InvalidDomainError` | ✅ |
| `types.py` | Config | Data types: `SessionEntry`/`SessionSummary`/`VaultMetrics` | ✅ |
| `backends/` | Submodule | Pluggable storage backends (file/protocol) — see its `_ARCH.md` | ✅ |

## Key Dependencies

- `cryptography` — AES-256-GCM (lazy import)
- `orjson` — fast serialization
