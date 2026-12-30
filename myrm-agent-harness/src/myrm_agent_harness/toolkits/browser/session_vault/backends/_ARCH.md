# session_vault/backends/

## Overview
Storage backend abstraction layer for SessionVault. Defines interfaces via Protocol,

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Storage backend abstraction layer for SessionVault. Defines interfaces via Protocol, | ✅ |
| file_backend.py | Core | Local file system backend for SessionVault. Uses URL encoding for bijective domain-to-file names. The deletion record (`mark_deleted` / `is_deleted` / `clear_deleted`) is an empty `.deleted` file beside the session file; `backup_corrupted` writes unreadable bytes to a `.corrupted` file. `locked()` is the cross-process lock: an exclusive `flock` on `.vault.lock` in the vault directory (POSIX; elsewhere only the in-process lock of SessionVault applies). | ✅ |
| protocols.py | Core | Defines the storage backend interface for SessionVault, including the deletion record (`mark_deleted`, `is_deleted`, `clear_deleted`), `backup_corrupted` and `locked` (the lock held across processes). Implements dependency inversion, so the vault does not depend on a concrete backend. | ✅ |
