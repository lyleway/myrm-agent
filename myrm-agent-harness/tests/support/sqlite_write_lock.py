"""Hold the write lock of a SQLite database from a second connection.

[INPUT]
- sqlite3 (POS: standard library database)

[OUTPUT]
- write_lock_held: context manager during which another connection owns the database's write lock

[POS]
Harness pytest-only fixture helper. A mock cannot show what SQLite does to a writer that meets a held lock
(``OperationalError: database is locked`` once its busy timeout runs out), so the tests that need that
outcome take a real lock.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def write_lock_held(db_path: Path) -> Iterator[None]:
    """Another connection owns the write lock of ``db_path`` until the block ends, then releases it unchanged."""
    holder = sqlite3.connect(db_path, isolation_level=None)
    try:
        holder.execute("BEGIN IMMEDIATE")
        yield
        holder.execute("ROLLBACK")
    finally:
        holder.close()
