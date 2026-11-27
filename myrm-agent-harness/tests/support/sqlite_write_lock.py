"""Hold the write lock of a SQLite database from a second connection.

[INPUT]
- sqlite3 (POS: standard library database)
- myrm_agent_harness.utils.db.sqlite (POS: the connection profiles whose busy timeout a writer waits for)

[OUTPUT]
- write_lock_held: context manager during which another connection owns the database's write lock
- shorten_busy_timeout: let a writer that meets a held lock give up after milliseconds

[POS]
Harness pytest-only fixture helper. A mock cannot show what SQLite does to a writer that meets a held lock
(``OperationalError: database is locked`` once its busy timeout runs out), so the tests that need that
outcome take a real lock.
"""

from __future__ import annotations

import dataclasses
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from myrm_agent_harness.utils.db import sqlite as sqlite_hardening

_HELD_LOCK_TIMEOUT_MS = 50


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


def shorten_busy_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    """Let a connection give up on a held write lock after milliseconds instead of seconds."""
    for preset in ("CACHE", "DEFAULT"):
        original = getattr(sqlite_hardening, preset)
        monkeypatch.setattr(
            sqlite_hardening, preset, dataclasses.replace(original, busy_timeout_ms=_HELD_LOCK_TIMEOUT_MS)
        )
