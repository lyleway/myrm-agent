"""Unified SQLite hardening factory.

One authoritative place to configure SQLite durability, privacy, concurrency, and
crash-recovery for every store in the framework — replacing scattered, divergent
per-connection PRAGMA blocks.

[INPUT]
- sqlite3.Connection / aiosqlite.Connection, pathlib.Path, SQLiteProfile

[OUTPUT]
- SQLiteProfile + presets (DEFAULT/DURABLE/SENSITIVE/CACHE/READONLY)
- harden_connection_sync / harden_connection_async
- connect_async (short-lived) / open_hardened_async (long-lived, returned only once fully set up)
- RollbackBeforeCloseConnection (connection class of both; also for any engine that opens its own connections)
- prepare_database_file + integrity guards + WAL checkpoint helpers + incremental_vacuum
- add_missing_columns (idempotent column additions that never mistake a held write lock for an existing column)
- SQLiteIntegrityError

[POS]
Public package facade for ``utils.db.sqlite``. Import this from any store.
"""

from __future__ import annotations

from .hardening import (
    RollbackBeforeCloseConnection,
    connect_async,
    harden_connection_async,
    harden_connection_sync,
    open_hardened_async,
    should_fallback_to_delete,
)
from .integrity import (
    SQLiteIntegrityError,
    check_page_count_invariant,
    checkpoint_truncate_async,
    checkpoint_truncate_sync,
    cleanup_orphan_wal,
    incremental_vacuum_async,
    incremental_vacuum_sync,
    on_disk_journal_mode_is_wal,
    prepare_database_file,
    quick_check_sync,
    validate_sqlite_header,
)
from .profile import CACHE, DEFAULT, DURABLE, READONLY, SENSITIVE, SQLiteProfile
from .schema_columns import add_missing_columns
from .schema_gate import (
    SchemaGateError,
    SchemaShapeMismatchError,
    SchemaVersionTooNewError,
    SchemaVersionTooOldError,
    StorageCapabilities,
    validate_schema_gate_async,
    validate_schema_gate_sync,
)

__all__ = [
    "CACHE",
    "DEFAULT",
    "DURABLE",
    "READONLY",
    "SENSITIVE",
    "RollbackBeforeCloseConnection",
    "SQLiteIntegrityError",
    "SQLiteProfile",
    "SchemaGateError",
    "SchemaShapeMismatchError",
    "SchemaVersionTooNewError",
    "SchemaVersionTooOldError",
    "StorageCapabilities",
    "add_missing_columns",
    "check_page_count_invariant",
    "checkpoint_truncate_async",
    "checkpoint_truncate_sync",
    "cleanup_orphan_wal",
    "connect_async",
    "harden_connection_async",
    "harden_connection_sync",
    "incremental_vacuum_async",
    "incremental_vacuum_sync",
    "on_disk_journal_mode_is_wal",
    "open_hardened_async",
    "prepare_database_file",
    "quick_check_sync",
    "should_fallback_to_delete",
    "validate_schema_gate_async",
    "validate_schema_gate_sync",
    "validate_sqlite_header",
]
