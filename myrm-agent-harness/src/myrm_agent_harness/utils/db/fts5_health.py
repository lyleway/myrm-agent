"""FTS5 Index Health

Integrity check, rebuild, startup guard and silent auto-healing for corrupted FTS5 indexes (power-loss survival guard).

[INPUT]
- sqlite3.Connection (POS: open connection for integrity/rebuild operations)
- pathlib.Path (POS: database file whose identity keys the once-per-process startup check)
- .fts5::validate_fts5_identifier (POS: table name guard against SQL injection)

[OUTPUT]
- Fts5Health: verdict of one integrity check (OK, DAMAGED, BUSY).
- fts5_index_health: Run the official integrity-check and tell a damaged index from a held write lock by SQLite's error code.
- fts5_rebuild: Rebuild the FTS5 inverted index from the text the table itself stores, committed before it returns.
- fts5_auto_heal: Detect corruption on query failure and rebuild transparently; declines when the stored rows cannot be read or the index is busy.
- ensure_fts5_healthy: Startup guard of a store: check once per database file and table per process, rebuild only a damaged index.

[POS]
Leaf FTS5 module in the unified SQLite hardening factory. Extends the file-level guards in
``sqlite/integrity.py`` to cover FTS5 virtual table indexes.
"""

from __future__ import annotations

import logging
import sqlite3
from enum import Enum
from pathlib import Path

from .fts5 import validate_fts5_identifier

logger = logging.getLogger(__name__)

# SQLite reports extended result codes (SQLITE_CORRUPT_VTAB = 267 is SQLITE_CORRUPT | 1 << 8); the primary code is the low byte.
_PRIMARY_CODE_MASK = 0xFF
_BUSY_CODES = frozenset({sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED})

# (device, inode, table) of every FTS5 index that passed its startup check in this process.
_verified: set[tuple[int, int, str]] = set()


class Fts5Health(Enum):
    """Verdict of one FTS5 integrity check."""

    OK = "ok"
    DAMAGED = "damaged"
    # Another connection held the write lock past this connection's timeout: the index was not examined.
    BUSY = "busy"


def _primary_error_code(exc: sqlite3.DatabaseError) -> int:
    """Primary SQLite result code behind ``exc``; 0 for an error Python raised itself (a closed connection)."""
    extended: int = getattr(exc, "sqlite_errorcode", 0)
    return extended & _PRIMARY_CODE_MASK


def fts5_index_health(conn: sqlite3.Connection, table: str) -> Fts5Health:
    """Run the official FTS5 ``integrity-check`` and report whether the index is sound, damaged or busy.

    The command is an ``INSERT``, so it needs the write lock: a lock held past the connection's busy
    timeout fails it with ``SQLITE_BUSY``, which says nothing about the index (``BUSY``). Damage surfaces as
    ``SQLITE_CORRUPT`` ("database disk image is malformed", e.g. after an unclean shutdown) or
    ``SQLITE_CORRUPT_VTAB`` (the inverted index disagrees with the stored text). Any other failure (a closed
    connection, a missing table, a read-only file) is neither verdict and propagates.
    """
    table = validate_fts5_identifier(table)
    try:
        conn.execute(f"INSERT INTO {table}({table}) VALUES('integrity-check')")
    except sqlite3.DatabaseError as exc:
        code = _primary_error_code(exc)
        if code in _BUSY_CODES:
            return Fts5Health.BUSY
        if code == sqlite3.SQLITE_CORRUPT:
            return Fts5Health.DAMAGED
        raise
    return Fts5Health.OK


def fts5_rebuild(conn: sqlite3.Connection, table: str) -> None:
    """Rebuild the FTS5 inverted index from the text the table itself stores.

    The ``rebuild`` command re-reads every stored row and reconstructs the
    index from scratch, so no row is dropped. It cannot tell whether the stored
    text is intact: text that was altered inside readable pages is indexed as it
    now reads. Typical cost: <100 ms for tables with <10 000 rows.

    The rebuild is committed before the call returns: a caller that closes the connection, or whose next step
    fails and rolls back, keeps the repaired index instead of finding the damage again.
    """
    table = validate_fts5_identifier(table)
    conn.execute(f"INSERT INTO {table}({table}) VALUES('rebuild')")
    conn.commit()
    logger.info("FTS5 index rebuilt successfully: %s", table)


def fts5_auto_heal(conn: sqlite3.Connection, table: str) -> bool:
    """Attempt to heal a corrupted FTS5 index after a query failure.

    Call this from an ``except sqlite3.DatabaseError`` block that lets
    ``ProgrammingError`` (a query the code built wrongly) propagate. It runs
    ``integrity-check`` to confirm corruption, then ``rebuild`` to fix it.
    Returns True if the index was repaired, False if repair failed or was
    unnecessary. An index that could not be examined because another connection
    holds the write lock is left alone: the query failed on the lock, not on damage.

    The rebuild reads the stored text, so it repairs damage to the inverted
    index and returns False when the stored rows cannot be read. Stored text
    that was altered inside readable pages looks the same as a damaged index to
    the integrity check and is indexed as it now reads; a caller that keeps the
    source documents re-indexes them to restore it.
    """
    try:
        if fts5_index_health(conn, table) is not Fts5Health.DAMAGED:
            return False
        fts5_rebuild(conn, table)
        return fts5_index_health(conn, table) is Fts5Health.OK
    except sqlite3.Error as exc:
        logger.error("FTS5 auto-heal failed for %s: %s", table, exc)
        return False


def ensure_fts5_healthy(conn: sqlite3.Connection, table: str, db_path: Path) -> None:
    """Startup guard of a store: check its FTS5 index once per database file and table per process.

    The check reads every index segment, so its cost grows with the index. A passed check is remembered by
    file identity (device and inode, so every path to one file shares it) until the process ends: damage that
    appears later surfaces as a query error, which ``fts5_auto_heal`` repairs. A damaged index is rebuilt. An
    index whose check met a held write lock is neither rebuilt nor remembered, so the next open checks it again.
    A rebuild or a check that fails for any other reason propagates.
    """
    status = db_path.stat()
    key = (status.st_dev, status.st_ino, table)
    if key in _verified:
        return
    health = fts5_index_health(conn, table)
    if health is Fts5Health.BUSY:
        logger.info("FTS5 integrity check skipped, the write lock is held by another connection: %s", table)
        return
    if health is Fts5Health.DAMAGED:
        logger.warning("FTS5 index corrupted on startup, rebuilding: %s", table)
        fts5_rebuild(conn, table)
    _verified.add(key)
