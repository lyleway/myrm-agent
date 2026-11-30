# db/

## Overview
Database utilities: SQLite migration management plus the unified SQLite hardening
factory (durability / privacy / crash-recovery for every store in the framework).

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Database utilities for SQLite migration management. | — |
| `fts5.py` | Core | FTS5 Utilities (query sanitization whose non-empty result always parses: a term FTS5 cannot read as a word is quoted and a boolean operator stays only between two operands; the result is an FTS5 expression, not the typed text, so a substring fallback reads what was typed, `validate_fts5_identifier` (table and column name guard), `fts5_swap_tokenizer` that re-creates a table with another tokenizer in one transaction of its own (called outside a transaction, taking the write lock before it looks at the table again), keeping every row and rowid and, when it fails (a full disk included), leaving the table as it was, and `relevance_from_rank`: an FTS5 bm25 rank turned into a score in [0, 1) that grows with the match strength) | ✅ |
| `fts5_health.py` | Core | FTS5 index health: `fts5_index_health` runs the integrity check and tells a damaged index (`SQLITE_CORRUPT`) from one that could not be examined because another connection holds the write lock (`SQLITE_BUSY`, a verdict of its own, never damage; any other failure propagates); rebuild from the text the table stores, committed before it returns; auto-heal of a damaged index, which declines when the stored rows cannot be read or the index is busy; `ensure_fts5_healthy`, the startup guard of a store: it checks an index once per database file and table per process (remembered by device and inode), rebuilds a damaged one and remembers neither a busy index nor a failed check | ✅ |
| migration_engine.py | Core | Zero-ops stateful SQLite migration engine (optional `sqlalchemy`; dev/tests). `ledger_checksum_matches` is the one reading of a ledger row's checksum, used by the engine and by every other reader of the ledger: a baselined row is not compared, and a statement skipped as already in place keeps its own checksum behind the `idempotent:` mark, so it is compared like any other row. | ✅ |
| sqlite/ | Subpackage | Unified SQLite hardening factory: `SQLiteProfile` presets, sync/async connection hardening with an EIO-safe WAL fallback, and file-level integrity/crash-recovery primitives. See [`sqlite/_ARCH.md`](sqlite/_ARCH.md). | ✅ |
