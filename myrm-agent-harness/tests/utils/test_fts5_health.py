"""FTS5 index health: the verdict of an integrity check, the heal of a really damaged index and the startup guard."""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest

from myrm_agent_harness.utils.db import fts5_health
from myrm_agent_harness.utils.db.fts5_health import (
    Fts5Health,
    ensure_fts5_healthy,
    fts5_auto_heal,
    fts5_index_health,
    fts5_rebuild,
)
from tests.support.fts5_corruption import CORRUPTIONS, corrupt_fts5_content_page, corrupt_fts5_index
from tests.support.sqlite_write_lock import write_lock_held
from tests.support.symlinks import make_symlink

_NOTES = 60
_HELD_LOCK_TIMEOUT_SECONDS = 0.05


@pytest.fixture(autouse=True)
def _forget_verified_indexes() -> Iterator[None]:
    """Make every test the first open of its files in a process: a deleted temporary directory frees its inode for the next one."""
    fts5_health._verified.clear()
    yield
    fts5_health._verified.clear()


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "notes.db"


@pytest.fixture
def notes(db_path: Path) -> Iterator[sqlite3.Connection]:
    """An FTS5 table of ``_NOTES`` rows that all match "payment"; a write lock held by another connection fails its writers within milliseconds."""
    conn = sqlite3.connect(db_path, timeout=_HELD_LOCK_TIMEOUT_SECONDS)
    conn.execute("CREATE VIRTUAL TABLE notes_fts USING fts5(title, body)")
    conn.executemany(
        "INSERT INTO notes_fts VALUES (?, ?)",
        [(f"note {i}", f"payment gateway topic {i} " * 20) for i in range(_NOTES)],
    )
    conn.commit()
    yield conn
    conn.close()


@pytest.fixture
def statements(notes: sqlite3.Connection) -> list[str]:
    """Every statement run on ``notes`` from now on, in order."""
    traced: list[str] = []
    notes.set_trace_callback(traced.append)
    return traced


def _payment_matches(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT count(*) FROM notes_fts WHERE notes_fts MATCH 'payment'").fetchone()[0])


def _integrity_checks(statements: list[str]) -> list[str]:
    return [sql for sql in statements if "integrity-check" in sql]


def _rebuild_is_forbidden(conn: sqlite3.Connection, table: str) -> None:
    raise AssertionError("an index that is not damaged must not be rebuilt")


def test_a_sound_index_is_ok(notes: sqlite3.Connection) -> None:
    assert fts5_index_health(notes, "notes_fts") is Fts5Health.OK


@pytest.mark.parametrize("kind", CORRUPTIONS)
def test_a_really_damaged_index_is_damaged(notes: sqlite3.Connection, kind: str) -> None:
    corrupt_fts5_index(notes, "notes_fts", kind)

    assert fts5_index_health(notes, "notes_fts") is Fts5Health.DAMAGED


def test_an_index_checked_under_a_held_write_lock_is_busy_not_damaged(notes: sqlite3.Connection, db_path: Path) -> None:
    with write_lock_held(db_path):
        assert fts5_index_health(notes, "notes_fts") is Fts5Health.BUSY

    assert fts5_index_health(notes, "notes_fts") is Fts5Health.OK


def test_a_closed_connection_is_no_verdict_on_the_index(notes: sqlite3.Connection) -> None:
    notes.close()

    with pytest.raises(sqlite3.ProgrammingError):
        fts5_index_health(notes, "notes_fts")


def test_a_missing_table_is_no_verdict_on_the_index(notes: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.OperationalError, match="no such table"):
        fts5_index_health(notes, "absent_fts")


@pytest.mark.parametrize("kind", CORRUPTIONS)
def test_auto_heal_rebuilds_a_really_damaged_index(notes: sqlite3.Connection, kind: str) -> None:
    corrupt_fts5_index(notes, "notes_fts", kind)

    assert fts5_auto_heal(notes, "notes_fts") is True
    assert fts5_index_health(notes, "notes_fts") is Fts5Health.OK
    assert _payment_matches(notes) == _NOTES


@pytest.mark.parametrize("kind", CORRUPTIONS)
def test_a_rebuild_outlives_a_connection_that_closes_without_committing(
    notes: sqlite3.Connection, db_path: Path, kind: str
) -> None:
    """A repair that a plain close rolls back is no repair: the next connection finds the same damage."""
    corrupt_fts5_index(notes, "notes_fts", kind)
    notes.rollback()  # the helper's failed integrity-check left a write transaction open

    with closing(sqlite3.connect(db_path)) as repairing:
        fts5_rebuild(repairing, "notes_fts")

    with closing(sqlite3.connect(db_path)) as reader:
        assert fts5_index_health(reader, "notes_fts") is Fts5Health.OK


def test_auto_heal_declines_when_the_stored_text_cannot_be_read(db_path: Path, notes: sqlite3.Connection) -> None:
    """The rebuild reads the stored text, so a table whose rows are unreadable is not reported as healed."""
    notes.close()
    corrupt_fts5_content_page(db_path, "notes_fts")

    with closing(sqlite3.connect(db_path)) as conn:
        assert fts5_auto_heal(conn, "notes_fts") is False
        assert fts5_index_health(conn, "notes_fts") is Fts5Health.DAMAGED


def test_auto_heal_leaves_a_healthy_index_alone(notes: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fts5_health, "fts5_rebuild", _rebuild_is_forbidden)

    assert fts5_auto_heal(notes, "notes_fts") is False


def test_auto_heal_leaves_a_busy_index_alone_and_reports_no_failure(
    notes: sqlite3.Connection, db_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(fts5_health, "fts5_rebuild", _rebuild_is_forbidden)

    with write_lock_held(db_path), caplog.at_level(logging.DEBUG):
        assert fts5_auto_heal(notes, "notes_fts") is False

    assert not caplog.records


def test_the_startup_guard_checks_an_index_once_per_file(
    notes: sqlite3.Connection, db_path: Path, statements: list[str]
) -> None:
    ensure_fts5_healthy(notes, "notes_fts", db_path)
    ensure_fts5_healthy(notes, "notes_fts", db_path)

    assert len(_integrity_checks(statements)) == 1


def test_the_startup_guard_checks_each_table_of_a_file(
    notes: sqlite3.Connection, db_path: Path, statements: list[str]
) -> None:
    notes.execute("CREATE VIRTUAL TABLE other_fts USING fts5(title)")

    for _ in range(2):
        ensure_fts5_healthy(notes, "notes_fts", db_path)
        ensure_fts5_healthy(notes, "other_fts", db_path)

    assert len(_integrity_checks(statements)) == 2


def test_the_startup_guard_checks_each_file_of_a_table_name(
    notes: sqlite3.Connection, db_path: Path, tmp_path: Path, statements: list[str]
) -> None:
    second_path = tmp_path / "second.db"
    with closing(sqlite3.connect(second_path)) as second:
        second.execute("CREATE VIRTUAL TABLE notes_fts USING fts5(title, body)")
        second.set_trace_callback(statements.append)

        ensure_fts5_healthy(notes, "notes_fts", db_path)
        ensure_fts5_healthy(second, "notes_fts", second_path)

    assert len(_integrity_checks(statements)) == 2


def test_the_startup_guard_knows_a_file_by_identity_not_by_path(
    notes: sqlite3.Connection, db_path: Path, tmp_path: Path, statements: list[str]
) -> None:
    alias = tmp_path / "alias.db"
    make_symlink(alias, db_path)

    ensure_fts5_healthy(notes, "notes_fts", db_path)
    ensure_fts5_healthy(notes, "notes_fts", alias)

    assert len(_integrity_checks(statements)) == 1


def test_the_startup_guard_rebuilds_a_damaged_index(
    notes: sqlite3.Connection, db_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    corrupt_fts5_index(notes, "notes_fts", "truncated-segment")

    with caplog.at_level(logging.WARNING):
        ensure_fts5_healthy(notes, "notes_fts", db_path)

    assert fts5_index_health(notes, "notes_fts") is Fts5Health.OK
    assert _payment_matches(notes) == _NOTES
    assert any("corrupted on startup" in record.getMessage() for record in caplog.records)


def test_the_startup_guard_remembers_an_index_it_rebuilt(
    notes: sqlite3.Connection, db_path: Path, statements: list[str]
) -> None:
    corrupt_fts5_index(notes, "notes_fts", "truncated-segment")
    ensure_fts5_healthy(notes, "notes_fts", db_path)
    statements.clear()

    ensure_fts5_healthy(notes, "notes_fts", db_path)

    assert not statements


def test_the_startup_guard_leaves_a_busy_index_alone_and_checks_it_again_later(
    notes: sqlite3.Connection, db_path: Path, statements: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fts5_health, "fts5_rebuild", _rebuild_is_forbidden)

    with write_lock_held(db_path):
        ensure_fts5_healthy(notes, "notes_fts", db_path)
    statements.clear()
    ensure_fts5_healthy(notes, "notes_fts", db_path)

    assert len(_integrity_checks(statements)) == 1


def test_the_startup_guard_does_not_remember_a_check_that_failed(notes: sqlite3.Connection, db_path: Path) -> None:
    notes.close()
    with pytest.raises(sqlite3.ProgrammingError):
        ensure_fts5_healthy(notes, "notes_fts", db_path)

    with closing(sqlite3.connect(db_path)) as conn:
        checks: list[str] = []
        conn.set_trace_callback(checks.append)
        ensure_fts5_healthy(conn, "notes_fts", db_path)

    assert len(_integrity_checks(checks)) == 1
