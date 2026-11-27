"""FTS5 index health: integrity check and heal of a really damaged index."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest

from myrm_agent_harness.utils.db import fts5_health
from myrm_agent_harness.utils.db.fts5_health import fts5_auto_heal, fts5_integrity_check
from tests.support.fts5_corruption import CORRUPTIONS, corrupt_fts5_content_page, corrupt_fts5_index

_NOTES = 60


@pytest.fixture
def notes(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    """An FTS5 table of ``_NOTES`` rows that all match "payment"."""
    conn = sqlite3.connect(tmp_path / "notes.db")
    conn.execute("CREATE VIRTUAL TABLE notes_fts USING fts5(title, body)")
    conn.executemany(
        "INSERT INTO notes_fts VALUES (?, ?)",
        [(f"note {i}", f"payment gateway topic {i} " * 20) for i in range(_NOTES)],
    )
    conn.commit()
    yield conn
    conn.close()


def _payment_matches(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT count(*) FROM notes_fts WHERE notes_fts MATCH 'payment'").fetchone()[0])


def test_integrity_check_passes_on_a_healthy_index(notes: sqlite3.Connection) -> None:
    assert fts5_integrity_check(notes, "notes_fts") is True


@pytest.mark.parametrize("kind", CORRUPTIONS)
def test_integrity_check_reports_a_really_damaged_index(notes: sqlite3.Connection, kind: str) -> None:
    corrupt_fts5_index(notes, "notes_fts", kind)

    assert fts5_integrity_check(notes, "notes_fts") is False


@pytest.mark.parametrize("kind", CORRUPTIONS)
def test_auto_heal_rebuilds_a_really_damaged_index(notes: sqlite3.Connection, kind: str) -> None:
    corrupt_fts5_index(notes, "notes_fts", kind)

    assert fts5_auto_heal(notes, "notes_fts") is True
    assert fts5_integrity_check(notes, "notes_fts") is True
    assert _payment_matches(notes) == _NOTES


def test_auto_heal_declines_when_the_stored_text_cannot_be_read(tmp_path: Path, notes: sqlite3.Connection) -> None:
    """The rebuild reads the stored text, so a table whose rows are unreadable is not reported as healed."""
    notes.close()
    db_path = tmp_path / "notes.db"
    corrupt_fts5_content_page(db_path, "notes_fts")

    with closing(sqlite3.connect(db_path)) as conn:
        assert fts5_auto_heal(conn, "notes_fts") is False
        assert fts5_integrity_check(conn, "notes_fts") is False


def test_auto_heal_leaves_a_healthy_index_alone(notes: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    def rebuilt(conn: sqlite3.Connection, table: str) -> None:
        raise AssertionError("a healthy index must not be rebuilt")

    monkeypatch.setattr(fts5_health, "fts5_rebuild", rebuilt)

    assert fts5_auto_heal(notes, "notes_fts") is False
