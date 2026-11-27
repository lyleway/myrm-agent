"""Adding the columns an older table lacks: a held write lock is never taken for an existing column."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import closing
from pathlib import Path

import pytest

from myrm_agent_harness.utils.db.sqlite import add_missing_columns
from tests.support.sqlite_write_lock import write_lock_held

_HELD_LOCK_TIMEOUT_SECONDS = 0.05
_COLUMNS = {"weight": "REAL DEFAULT 1.0", "label": "TEXT"}


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "older.db"
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("CREATE TABLE edges (source TEXT)")
        conn.execute("INSERT INTO edges VALUES ('a')")
        conn.commit()
    return path


@pytest.fixture
def conn(db_path: Path) -> Iterator[sqlite3.Connection]:
    """A connection that gives up on a held write lock after milliseconds."""
    connection = sqlite3.connect(db_path, timeout=_HELD_LOCK_TIMEOUT_SECONDS)
    yield connection
    connection.close()


def _columns(connection: sqlite3.Connection) -> set[str]:
    return {row[1] for row in connection.execute("PRAGMA table_info(edges)")}


def test_the_columns_a_table_lacks_are_added_with_their_declarations(conn: sqlite3.Connection) -> None:
    add_missing_columns(conn, "edges", _COLUMNS)

    assert _columns(conn) == {"source", "weight", "label"}
    assert conn.execute("SELECT weight FROM edges").fetchone()[0] == 1.0


def test_a_table_that_has_every_column_is_not_written(conn: sqlite3.Connection, db_path: Path) -> None:
    add_missing_columns(conn, "edges", _COLUMNS)

    with write_lock_held(db_path):
        add_missing_columns(conn, "edges", _COLUMNS)


def test_a_held_write_lock_is_not_taken_for_an_existing_column(conn: sqlite3.Connection, db_path: Path) -> None:
    with write_lock_held(db_path), pytest.raises(sqlite3.OperationalError, match="locked"):
        add_missing_columns(conn, "edges", _COLUMNS)

    assert _columns(conn) == {"source"}


def test_a_column_another_opener_added_in_the_meantime_is_tolerated(db_path: Path) -> None:
    class ConnectionWhoseAlterLosesTheRace(sqlite3.Connection):
        """Another opener adds the column between this connection's read of the columns and its ALTER."""

        def execute(self, sql: str, parameters: Sequence[object] = (), /) -> sqlite3.Cursor:
            if sql.startswith("ALTER TABLE"):
                with closing(sqlite3.connect(db_path)) as rival:
                    rival.execute(sql)
                    rival.commit()
            return super().execute(sql, parameters)

    with closing(sqlite3.connect(db_path, factory=ConnectionWhoseAlterLosesTheRace)) as conn:
        add_missing_columns(conn, "edges", _COLUMNS)

        assert _columns(conn) == {"source", "weight", "label"}


@pytest.mark.parametrize(("table", "column"), [("edges; DROP TABLE edges", "label"), ("edges", "label TEXT; --")])
def test_a_name_that_is_not_an_identifier_is_refused(conn: sqlite3.Connection, table: str, column: str) -> None:
    with pytest.raises(ValueError, match="Invalid SQL identifier"):
        add_missing_columns(conn, table, {column: "TEXT"})

    assert _columns(conn) == {"source"}
