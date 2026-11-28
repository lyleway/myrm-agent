"""Idempotent column additions for tables an older release created without them.

[INPUT]
- sqlite3.Connection (POS: connection of the store being opened)
- collections.abc.Mapping (POS: column name to column declaration)

[OUTPUT]
- add_missing_columns: Add the columns a table lacks; a column another opener added meanwhile is the only tolerated failure.

[POS]
Leaf of the SQLite hardening package, used by stores whose ``CREATE TABLE IF NOT EXISTS`` already lists every
column and which only need to bring a table written by an older release up to that shape.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Mapping

_IDENTIFIER_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_DUPLICATE_COLUMN_MESSAGE = "duplicate column name"


def _require_identifier(name: str) -> None:
    if not _IDENTIFIER_RE.fullmatch(name):
        raise ValueError(f"Invalid SQL identifier: {name!r}")


def add_missing_columns(conn: sqlite3.Connection, table: str, columns: Mapping[str, str]) -> None:
    """Add each column of ``columns`` (name to declaration, e.g. ``"REAL DEFAULT 1.0"``) that ``table`` lacks.

    The table's column list is read first, so a complete table costs neither a write nor the write lock. When
    an ``ALTER`` still fails because another opener added the column after that read, the failure is tolerated.
    Every other error propagates, a held write lock included: both are ``OperationalError``, and only the
    message tells a column that already exists from a database that is busy. Declarations are constant text
    written by the caller; names are validated because an identifier cannot be bound as a parameter.
    """
    _require_identifier(table)
    present = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    for name, declaration in columns.items():
        if name in present:
            continue
        _require_identifier(name)
        try:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {declaration}")
        except sqlite3.OperationalError as exc:
            if _DUPLICATE_COLUMN_MESSAGE not in str(exc):
                raise
