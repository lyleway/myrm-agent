"""The restore review counts the host folders an archive names that this machine does not have."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from app.services.instance_archive.stage_db import _missing_paths

pytestmark = pytest.mark.unit


def _kanban_db(rows: list[tuple[str | None, object]]) -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE kanban_tasks (id INTEGER PRIMARY KEY, workspace_path TEXT, extra_repos JSON)")
    conn.executemany("INSERT INTO kanban_tasks (workspace_path, extra_repos) VALUES (?, ?)", rows)
    return conn


def test_the_extra_repositories_of_a_task_count_like_its_working_folder(tmp_path: Path) -> None:
    present = tmp_path / "present"
    present.mkdir()
    conn = _kanban_db(
        [
            ("/gone/primary", json.dumps([str(present), "/gone/api", "/gone/web"])),
            # The same missing folder named by two tasks counts once.
            (str(present), json.dumps(["/gone/api"])),
        ]
    )

    assert _missing_paths(conn) == 3


def test_a_task_without_extra_repositories_adds_nothing(tmp_path: Path) -> None:
    conn = _kanban_db([(str(tmp_path), None), (None, None)])

    assert _missing_paths(conn) == 0


@pytest.mark.parametrize(
    "stored",
    ["not json", json.dumps({"api": "/gone/api"}), json.dumps([1, None, "relative/dir"]), json.dumps("/gone/api")],
)
def test_content_that_is_not_a_list_of_folders_names_no_folder(stored: str) -> None:
    conn = _kanban_db([(None, stored)])

    assert _missing_paths(conn) == 0
