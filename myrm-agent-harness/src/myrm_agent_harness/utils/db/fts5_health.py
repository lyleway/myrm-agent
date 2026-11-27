"""FTS5 Index Health

Integrity check, rebuild and silent auto-healing for corrupted FTS5 indexes (power-loss survival guard).

[INPUT]
- sqlite3.Connection (POS: open connection for integrity/rebuild operations)
- .fts5::validate_fts5_identifier (POS: table name guard against SQL injection)

[OUTPUT]
- fts5_integrity_check: Check FTS5 virtual table health via official command.
- fts5_rebuild: Rebuild the FTS5 inverted index from the text the table itself stores.
- fts5_auto_heal: Detect corruption on query failure and rebuild transparently; declines when the stored rows cannot be read.

[POS]
Leaf FTS5 module in the unified SQLite hardening factory. Extends the file-level guards in
``sqlite/integrity.py`` to cover FTS5 virtual table indexes.
"""

from __future__ import annotations

import logging
import sqlite3

from .fts5 import validate_fts5_identifier

logger = logging.getLogger(__name__)


def fts5_integrity_check(conn: sqlite3.Connection, table: str) -> bool:
    """Return True if the FTS5 virtual table index is healthy.

    Uses the official FTS5 ``integrity-check`` command. Returns False on any
    ``sqlite3.DatabaseError``: an inconsistent index ("database disk image is
    malformed", e.g. after an unclean shutdown), but also a lock held past the
    connection's timeout or a connection that is closed or used from another
    thread, because the command is an ``INSERT`` and fails like any other write.
    Treat False as a signal to rebuild (which is idempotent), never as proof of
    damage. The statement is constant text with a validated table name, so a
    ``ProgrammingError`` here means the connection itself is unusable, not a bad
    statement. ``OperationalError`` is a subclass of ``DatabaseError``, so
    catching only ``OperationalError`` would miss a really damaged index.
    """
    table = validate_fts5_identifier(table)
    try:
        conn.execute(f"INSERT INTO {table}({table}) VALUES('integrity-check')")
        return True
    except sqlite3.DatabaseError:
        return False


def fts5_rebuild(conn: sqlite3.Connection, table: str) -> None:
    """Rebuild the FTS5 inverted index from the text the table itself stores.

    The ``rebuild`` command re-reads every stored row and reconstructs the
    index from scratch, so no row is dropped. It cannot tell whether the stored
    text is intact: text that was altered inside readable pages is indexed as it
    now reads. Typical cost: <100 ms for tables with <10 000 rows.
    """
    table = validate_fts5_identifier(table)
    conn.execute(f"INSERT INTO {table}({table}) VALUES('rebuild')")
    logger.info("FTS5 index rebuilt successfully: %s", table)


def fts5_auto_heal(conn: sqlite3.Connection, table: str) -> bool:
    """Attempt to heal a corrupted FTS5 index after a query failure.

    Call this from an ``except sqlite3.DatabaseError`` block that lets
    ``ProgrammingError`` (a query the code built wrongly) propagate. It runs
    ``integrity-check`` to confirm corruption, then ``rebuild`` to fix it.
    Returns True if the index was repaired, False if repair failed or was
    unnecessary.

    The rebuild reads the stored text, so it repairs damage to the inverted
    index and returns False when the stored rows cannot be read. Stored text
    that was altered inside readable pages looks the same as a damaged index to
    the integrity check and is indexed as it now reads; a caller that keeps the
    source documents re-indexes them to restore it.
    """
    try:
        if fts5_integrity_check(conn, table):
            return False
        fts5_rebuild(conn, table)
        return fts5_integrity_check(conn, table)
    except sqlite3.Error as exc:
        logger.error("FTS5 auto-heal failed for %s: %s", table, exc)
        return False
