"""Tests for the FTS5 index check of the database health probe."""

from __future__ import annotations

import sqlite3
from unittest.mock import patch


class TestCheckFts5Indexes:
    """Outcomes of the wiki FTS5 index check: missing, intact, rebuilt, failed."""

    def test_fts5_missing_db_returns_empty(self):
        import tempfile

        from myrm_agent_harness.observability.diagnostics.probes import _check_fts5_indexes

        with tempfile.TemporaryDirectory() as tmpdir:
            result = _check_fts5_indexes(tmpdir)
        assert result == ""

    def test_fts5_integrity_ok(self, tmp_path):
        from myrm_agent_harness.observability.diagnostics.probes import _check_fts5_indexes

        wiki_dir = tmp_path / "wiki"
        wiki_dir.mkdir()
        db_path = wiki_dir / ".wiki_index.db"
        conn = sqlite3.connect(str(db_path))
        conn.execute("CREATE TABLE wiki_fts (id INTEGER)")
        conn.close()

        with patch(
            "myrm_agent_harness.utils.db.fts5_health.fts5_integrity_check",
            return_value=True,
        ):
            result = _check_fts5_indexes(str(tmp_path))
        assert "wiki_fts OK" in result

    def test_fts5_rebuild_when_corrupted(self, tmp_path):
        from myrm_agent_harness.observability.diagnostics.probes import _check_fts5_indexes

        wiki_dir = tmp_path / "wiki"
        wiki_dir.mkdir()
        db_path = wiki_dir / ".wiki_index.db"
        conn = sqlite3.connect(str(db_path))
        conn.execute("CREATE TABLE wiki_fts (id INTEGER)")
        conn.close()

        with (
            patch(
                "myrm_agent_harness.utils.db.fts5_health.fts5_integrity_check",
                return_value=False,
            ),
            patch("myrm_agent_harness.utils.db.fts5_health.fts5_rebuild") as rebuild,
        ):
            result = _check_fts5_indexes(str(tmp_path))
        assert "rebuilt" in result
        rebuild.assert_called_once()

    def test_fts5_error_reported(self, tmp_path):
        from myrm_agent_harness.observability.diagnostics.probes import _check_fts5_indexes

        wiki_dir = tmp_path / "wiki"
        wiki_dir.mkdir()
        db_path = wiki_dir / ".wiki_index.db"
        conn = sqlite3.connect(str(db_path))
        conn.execute("CREATE TABLE wiki_fts (id INTEGER)")
        conn.close()

        with patch(
            "myrm_agent_harness.observability.diagnostics.probes.sqlite3.connect",
            side_effect=sqlite3.DatabaseError("file is not a database"),
        ):
            result = _check_fts5_indexes(str(tmp_path))
        assert "check failed" in result
