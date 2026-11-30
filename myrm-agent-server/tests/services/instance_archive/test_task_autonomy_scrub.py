"""A board task's Full Autonomy is the person's choice on the machine that made the card, so no archive carries it.

[INPUT]
app.services.instance_archive.export_service::DataDbScrubber
app.services.instance_archive.stage_db::prepare_staged_db
app.services.instance_archive.table_policy::scrub_sensitive_surface

[OUTPUT]
That an exported copy, and an import staged from any archive, hold every board task asking first while keeping its agent,
and that an archive from before the column existed passes through.

[POS]
The two shared scrub paths (export and import staging) over a database with a kanban_tasks table.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from app.services.instance_archive.export_service import DataDbScrubber
from app.services.instance_archive.stage_db import StageContext, prepare_staged_db
from tests.services.instance_archive.archive_flow import query_rows
from tests.services.instance_archive.conftest import SOURCE_KEY, create_instance_db

_TASKS = """
CREATE TABLE kanban_tasks (
    id VARCHAR(36) PRIMARY KEY, external_agent VARCHAR(100), external_permission_mode VARCHAR(16) NOT NULL DEFAULT 'safe'
)
"""
_TASKS_BEFORE_THE_COLUMN = "CREATE TABLE kanban_tasks (id VARCHAR(36) PRIMARY KEY, external_agent VARCHAR(100))"


def _export(db: Path) -> None:
    DataDbScrubber(source_key=SOURCE_KEY, carry_sensitive=True)(db)


def _stage(db: Path) -> None:
    ctx = StageContext(
        live_db=None, source_user_id="u", target_user_id="u", max_schema_version=10**6, source_key=None, target_key=None
    )
    prepare_staged_db(db, ctx)


@pytest.fixture(params=[_export, _stage], ids=["export", "import-staging"])
def scrub(request: pytest.FixtureRequest) -> Callable[[Path], None]:
    return request.param


def _database(tmp_path: Path, table: str, rows: list[tuple[object, ...]]) -> Path:
    db = tmp_path / "data.db"
    create_instance_db(db).close()
    conn = sqlite3.connect(db)
    try:
        conn.execute(table)
        conn.executemany(f"INSERT INTO kanban_tasks VALUES ({', '.join('?' * len(rows[0]))})", rows)
        conn.commit()
    finally:
        conn.close()
    return db


def test_every_task_comes_back_asking_first_and_keeps_its_agent(scrub: Callable[[Path], None], tmp_path: Path) -> None:
    db = _database(
        tmp_path, _TASKS, [("unattended", "claude", "allow_all"), ("asks", "claude", "safe"), ("worker", None, "safe")]
    )

    scrub(db)

    assert query_rows(db, "SELECT id, external_agent, external_permission_mode FROM kanban_tasks ORDER BY id") == [
        ("asks", "claude", "safe"),
        ("unattended", "claude", "safe"),
        ("worker", None, "safe"),
    ]


def test_an_archive_from_before_the_column_existed_passes_through(scrub: Callable[[Path], None], tmp_path: Path) -> None:
    db = _database(tmp_path, _TASKS_BEFORE_THE_COLUMN, [("old", "claude")])

    scrub(db)

    assert query_rows(db, "SELECT id, external_agent FROM kanban_tasks") == [("old", "claude")]


def test_a_database_without_tasks_is_scrubbed_without_creating_the_table(scrub: Callable[[Path], None], tmp_path: Path) -> None:
    db = tmp_path / "data.db"
    create_instance_db(db).close()

    scrub(db)

    assert query_rows(db, "SELECT name FROM sqlite_master WHERE name = 'kanban_tasks'") == []
