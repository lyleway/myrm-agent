"""A profile row under a retired key is deleted when the store next opens, in every scope; every other row is kept.

No code writes the retired key, but a memory database can still hold rows under it, and the agent context loads every
profile row. The rows must therefore go on the first open that finds them.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from myrm_agent_harness.toolkits.memory.relational import SQLiteRelationalStore

RETIRED_KEY = "active_browser_sessions"


def insert_profile_rows(path: Path, rows: list[tuple[str, str]]) -> None:
    """Insert (key, primary_namespace) profile rows into a database the store has already created."""
    connection = sqlite3.connect(path)
    try:
        connection.executemany(
            """INSERT INTO profiles (id, user_id, key, value, primary_namespace, namespaces, created_at, updated_at)
               VALUES (?, 'default', ?, '[]', ?, '[]', '2026-03-01T00:00:00+00:00', '2026-03-01T00:00:00+00:00')""",
            [(f"row-{index}", key, namespace) for index, (key, namespace) in enumerate(rows)],
        )
        connection.commit()
    finally:
        connection.close()


def stored_keys(path: Path) -> list[str]:
    connection = sqlite3.connect(path)
    try:
        return [str(row[0]) for row in connection.execute("SELECT key FROM profiles ORDER BY key")]
    finally:
        connection.close()


async def test_the_next_open_deletes_retired_rows_in_every_scope_and_keeps_the_rest(tmp_path: Path) -> None:
    path = tmp_path / "memory.db"
    store = SQLiteRelationalStore(str(path))
    try:
        # The write goes through the store API, so the key is stored exactly as given.
        await store.set_profile(RETIRED_KEY, '[{"domain": "example.com"}]')
        await store.set_profile("language", "en")
    finally:
        await store.close()
    # A row in an agent scope, and a key that only shares a prefix with the retired one.
    insert_profile_rows(path, [(RETIRED_KEY, "agent:default"), ("active_browser_session", "global")])

    reopened = SQLiteRelationalStore(str(path))
    try:
        loaded_keys = sorted(entry.key for entry in await reopened.list_profiles())
    finally:
        await reopened.close()

    assert loaded_keys == ["active_browser_session", "language"]
    assert stored_keys(path) == ["active_browser_session", "language"]
