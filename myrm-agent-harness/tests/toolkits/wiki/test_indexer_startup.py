"""Opening a wiki index: the FTS5 check runs once per file, a held write lock is not damage, and a migration does not hide a lock error."""

from __future__ import annotations

import dataclasses
import logging
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.wiki.core.config import WikiConfig
from myrm_agent_harness.toolkits.wiki.core.structure import WikiStructure
from myrm_agent_harness.toolkits.wiki.pipeline.pending import WikiPendingEditsManager
from myrm_agent_harness.toolkits.wiki.retrieval.indexer import WikiIndexer
from myrm_agent_harness.utils.db import fts5_health
from myrm_agent_harness.utils.db import sqlite as sqlite_hardening
from tests.support.fts5_corruption import corrupt_fts5_index
from tests.support.sqlite_write_lock import write_lock_held

_HELD_LOCK_TIMEOUT_MS = 50
_PAGES = 40


@pytest.fixture
def structure(tmp_path: Path) -> WikiStructure:
    vault = WikiStructure(tmp_path)
    vault.ensure_structure()
    return vault


@pytest.fixture
def executed_sql(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every SQL statement run on a connection opened while the test runs, in order."""
    statements: list[str] = []
    real_connect = sqlite3.connect

    def traced_connect(database: str | Path, *args: object, **kwargs: object) -> sqlite3.Connection:
        conn = real_connect(database, *args, **kwargs)  # type: ignore[arg-type]
        conn.set_trace_callback(statements.append)
        return conn

    monkeypatch.setattr(sqlite3, "connect", traced_connect)
    return statements


@pytest.fixture
def short_busy_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    """Let a connection give up on a held write lock after milliseconds instead of seconds."""
    for preset in ("CACHE", "DEFAULT"):
        original = getattr(sqlite_hardening, preset)
        monkeypatch.setattr(
            sqlite_hardening, preset, dataclasses.replace(original, busy_timeout_ms=_HELD_LOCK_TIMEOUT_MS)
        )


def _integrity_checks(statements: list[str]) -> list[str]:
    return [sql for sql in statements if "integrity-check" in sql]


def _damage_reports(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [record.getMessage() for record in caplog.records if "corrupt" in record.getMessage().lower()]


def _leave_edges_table_without_target_slug(db_path: Path) -> None:
    """Make ``wiki_edges`` the table an older release wrote, with the indexes that table could hold."""
    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute("DROP TABLE wiki_edges")
        conn.execute(
            "CREATE TABLE wiki_edges(source TEXT, target TEXT, weight REAL DEFAULT 1.0, target_key TEXT,"
            " PRIMARY KEY (source, target))"
        )
        conn.execute("CREATE INDEX idx_wiki_edges_target ON wiki_edges(target)")
        conn.execute("CREATE INDEX idx_wiki_edges_target_key ON wiki_edges(target_key)")
        conn.commit()


def _write_draft_queue_without_provenance(db_path: Path) -> None:
    """Write the draft queue an older release wrote, with the indexes that queue held, in WAL mode like every store."""
    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(
            "CREATE TABLE pending_edits (id INTEGER PRIMARY KEY AUTOINCREMENT, concept_name TEXT NOT NULL,"
            " proposed_content TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',"
            " created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
        )
        conn.execute("CREATE INDEX idx_status ON pending_edits(status)")
        conn.execute("CREATE INDEX idx_created_at ON pending_edits(created_at)")
        conn.commit()


def test_the_index_is_checked_once_per_file_however_often_it_is_opened(
    structure: WikiStructure, executed_sql: list[str]
) -> None:
    for _ in range(3):
        WikiIndexer(structure, WikiConfig())

    assert len(_integrity_checks(executed_sql)) == 1


def test_opening_an_index_under_a_held_write_lock_neither_raises_nor_reports_damage(
    structure: WikiStructure, short_busy_timeout: None, caplog: pytest.LogCaptureFixture
) -> None:
    WikiIndexer(structure, WikiConfig())
    fts5_health._verified.clear()  # as in a process that has not opened this index yet

    with write_lock_held(structure.base_dir / ".wiki_index.db"), caplog.at_level(logging.INFO):
        WikiIndexer(structure, WikiConfig())

    assert not _damage_reports(caplog)


def test_a_check_that_met_a_held_write_lock_is_not_remembered_as_passed(
    structure: WikiStructure, short_busy_timeout: None, caplog: pytest.LogCaptureFixture, executed_sql: list[str]
) -> None:
    WikiIndexer(structure, WikiConfig())
    fts5_health._verified.clear()  # as in a process that has not opened this index yet

    with write_lock_held(structure.base_dir / ".wiki_index.db"), caplog.at_level(logging.INFO):
        WikiIndexer(structure, WikiConfig())
    executed_sql.clear()
    WikiIndexer(structure, WikiConfig())

    assert not _damage_reports(caplog)
    assert len(_integrity_checks(executed_sql)) == 1


def test_a_damaged_index_is_rebuilt_when_it_is_first_opened(structure: WikiStructure) -> None:
    indexer = WikiIndexer(structure, WikiConfig())
    with indexer._get_conn() as conn:
        conn.executemany(
            "INSERT INTO wiki_fts(concept_name, truth_content, search_terms) VALUES (?, ?, ?)",
            [(f"page{i}", f"payment gateway topic {i} " * 20, "payment") for i in range(_PAGES)],
        )
        conn.commit()
        corrupt_fts5_index(conn, "wiki_fts", "truncated-segment")
    fts5_health._verified.clear()  # as in a process that has not opened this index yet

    WikiIndexer(structure, WikiConfig())

    with closing(sqlite3.connect(structure.base_dir / ".wiki_index.db")) as conn:
        assert fts5_health.fts5_index_health(conn, "wiki_fts") is fts5_health.Fts5Health.OK
        assert conn.execute("SELECT count(*) FROM wiki_fts WHERE wiki_fts MATCH 'payment'").fetchone()[0] == _PAGES


def test_a_lock_error_while_adding_a_wiki_edges_column_is_not_taken_for_an_existing_column(
    structure: WikiStructure, short_busy_timeout: None
) -> None:
    db_path = structure.base_dir / ".wiki_index.db"
    WikiIndexer(structure, WikiConfig())
    _leave_edges_table_without_target_slug(db_path)

    with write_lock_held(db_path), pytest.raises(sqlite3.OperationalError, match="locked"):
        WikiIndexer(structure, WikiConfig())


def test_an_index_without_the_target_slug_column_gets_it(structure: WikiStructure) -> None:
    db_path = structure.base_dir / ".wiki_index.db"
    WikiIndexer(structure, WikiConfig())
    _leave_edges_table_without_target_slug(db_path)

    WikiIndexer(structure, WikiConfig())

    with closing(sqlite3.connect(db_path)) as conn:
        assert "target_slug" in {row[1] for row in conn.execute("PRAGMA table_info(wiki_edges)")}


def test_a_lock_error_while_adding_the_provenance_column_is_not_taken_for_an_existing_column(
    structure: WikiStructure, short_busy_timeout: None
) -> None:
    db_path = structure.base_dir / ".pending_edits.db"
    _write_draft_queue_without_provenance(db_path)

    with write_lock_held(db_path), pytest.raises(sqlite3.OperationalError, match="locked"):
        WikiPendingEditsManager(structure)


def test_a_draft_queue_without_the_provenance_column_gets_it(structure: WikiStructure) -> None:
    _write_draft_queue_without_provenance(structure.base_dir / ".pending_edits.db")

    manager = WikiPendingEditsManager(structure)
    manager.add_pending_edit("Gravity", "## Compiled Truth\nGravity attracts mass.", provenance="chat")

    assert [edit["provenance"] for edit in manager.get_pending_edits()] == ["chat"]
