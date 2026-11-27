"""Tests for the FTS5 index check of the database health probe, run against real FTS5 indexes."""

from __future__ import annotations

import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import pytest

from myrm_agent_harness.observability.diagnostics.probes import _check_fts5_indexes
from myrm_agent_harness.utils.db.fts5_health import Fts5Health, fts5_index_health
from tests.support.fts5_corruption import corrupt_fts5_index
from tests.support.sqlite_write_lock import write_lock_held

_PAGES = 40
_HELD_LOCK_TIMEOUT_SECONDS = 0.05
_PROBE_CONNECT = "myrm_agent_harness.observability.diagnostics.probes.sqlite3.connect"


@pytest.fixture
def wiki_index(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The ``.wiki_index.db`` of a workspace whose ``wiki_fts`` table holds ``_PAGES`` rows."""
    monkeypatch.delenv("MYRM_WORKSPACE_DIR", raising=False)
    wiki_dir = tmp_path / "wiki"
    wiki_dir.mkdir()
    db_path = wiki_dir / ".wiki_index.db"
    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute("CREATE VIRTUAL TABLE wiki_fts USING fts5(concept_name, truth_content)")
        conn.executemany(
            "INSERT INTO wiki_fts VALUES (?, ?)",
            [(f"page{i}", f"payment gateway topic {i} " * 20) for i in range(_PAGES)],
        )
        conn.commit()
    return db_path


class TestCheckFts5Indexes:
    """Outcomes of the wiki FTS5 index check: missing, intact, rebuilt, busy, failed."""

    def test_fts5_missing_db_returns_empty(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("MYRM_WORKSPACE_DIR", raising=False)
        with tempfile.TemporaryDirectory() as tmpdir:
            result = _check_fts5_indexes(Path(tmpdir))
        assert result == ""

    def test_fts5_integrity_ok(self, wiki_index: Path) -> None:
        assert "wiki_fts OK" in _check_fts5_indexes(wiki_index.parent.parent)

    def test_fts5_rebuild_when_corrupted(self, wiki_index: Path) -> None:
        with closing(sqlite3.connect(wiki_index)) as conn:
            corrupt_fts5_index(conn, "wiki_fts", "truncated-segment")

        result = _check_fts5_indexes(wiki_index.parent.parent)

        assert "rebuilt" in result
        with closing(sqlite3.connect(wiki_index)) as conn:
            assert fts5_index_health(conn, "wiki_fts") is Fts5Health.OK
            assert conn.execute("SELECT count(*) FROM wiki_fts WHERE wiki_fts MATCH 'payment'").fetchone()[0] == _PAGES

    def test_fts5_held_write_lock_is_reported_as_busy_not_corrupted(self, wiki_index: Path) -> None:
        real_connect = sqlite3.connect

        def connect_with_short_timeout(database: str, timeout: float) -> sqlite3.Connection:
            return real_connect(database, timeout=_HELD_LOCK_TIMEOUT_SECONDS)

        with write_lock_held(wiki_index), patch(_PROBE_CONNECT, side_effect=connect_with_short_timeout):
            result = _check_fts5_indexes(wiki_index.parent.parent)

        assert "busy" in result
        assert "corrupt" not in result
        assert "rebuilt" not in result

    def test_fts5_error_reported(self, wiki_index: Path) -> None:
        with patch(_PROBE_CONNECT, side_effect=sqlite3.DatabaseError("file is not a database")):
            result = _check_fts5_indexes(wiki_index.parent.parent)
        assert "check failed" in result
