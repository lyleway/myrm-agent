"""A chat's list file travels with the sandbox it works in: after a restore the agent reads the list the source wrote.

[INPUT]
- app.services.instance_archive::run_pending_promotion, OutcomeStatus (POS: the pre-boot promotion that replaces the target's files)
- app.database.migrations::run_migrations (POS: the migration ledger a fresh install writes, which the export reads the schema version from)
- myrm_agent_harness.agent.meta_tools.progress.storage::todos_path, read_todos_sync_from_workspace (POS: where the list file lives and how the agent reads it)
- tests.services.instance_archive.archive_flow::export_archive, stage_archive (POS: the real export and staging of a source instance)
- tests.support.branch_plan::READING_PLAN, REVIEWED_PLAN, message_row, saved_extra_data, seed_chat, shown_and_read, turn_todo_write (POS: the real todo_write that writes the list, the snapshot the branch keeps, and the panel's view of the chat)
- tests.support.policy_sqlite::policy_database (POS: the file database the chat rows are kept in, running the production transaction policy)

[OUTPUT]
- Coverage that a sandbox's list file survives export, staging, confirmation and promotion byte for byte, and reads back as the
  plan the source wrote; and that after a restore onto the same path the panel shows the list the agent reads, not the plan
  the branch kept

[POS]
The archive carries the sandbox folders of the instance as user data, so a list written into a sandbox is restored with it.
The chat row keeps the folder path the source recorded; a restore onto another path, or a project folder the archive does
not carry, leaves the list out of reach of the agent while the user still sees the branch's plan. That limit is recorded
in the archive and workspace docs and is not asserted here.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from myrm_agent_harness.agent.meta_tools.progress.storage import read_todos_sync_from_workspace, todos_path
from sqlalchemy.ext.asyncio import AsyncEngine

from app.database.migrations import run_migrations
from app.services.instance_archive import OutcomeStatus, run_pending_promotion
from app.services.instance_archive.schema_gate import current_schema_version
from tests.services.instance_archive.archive_flow import export_archive, stage_archive
from tests.support.branch_plan import (
    READING_PLAN,
    REVIEWED_PLAN,
    message_row,
    saved_extra_data,
    seed_chat,
    shown_and_read,
    turn_todo_write,
)
from tests.support.policy_sqlite import PolicyDb, policy_database

_STARTED = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)


def test_a_sandbox_list_survives_export_and_promotion_and_reads_back_as_the_same_plan(
    source_state: Path, target_state: Path, tmp_path: Path, dead_requester: Callable[[Path], None]
) -> None:
    chat = str(uuid.uuid4())
    source_sandbox = source_state / "harness" / "workspaces" / f"chat_{chat}"
    source_sandbox.mkdir(parents=True)
    written = turn_todo_write(source_sandbox, chat, READING_PLAN)
    written_bytes = todos_path(str(source_sandbox), chat).read_bytes()

    _, importer, _, session_id = stage_archive(target_state, export_archive(source_state, tmp_path / "out.zip"))
    importer.confirm(session_id, acknowledge_executables=True)
    dead_requester(target_state)
    outcome = run_pending_promotion(target_state, wait_seconds=0)

    assert outcome is not None and outcome.status is OutcomeStatus.RESTORED
    restored_sandbox = target_state / "harness" / "workspaces" / f"chat_{chat}"
    assert todos_path(str(restored_sandbox), chat).read_bytes() == written_bytes
    restored = read_todos_sync_from_workspace(str(restored_sandbox), chat)
    assert restored is not None and restored.model_dump() == written.model_dump()


async def _fresh_install_schema(db: PolicyDb) -> None:
    """The ORM tables plus the migration ledger a fresh install writes; the export reads the schema version from the ledger."""
    async with db.factory() as session:
        engine = session.bind
    assert isinstance(engine, AsyncEngine)
    await run_migrations(engine)


async def test_a_same_path_restore_shows_the_panel_the_list_the_agent_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, dead_requester: Callable[[Path], None]
) -> None:
    state = tmp_path / "instance"
    chat = str(uuid.uuid4())
    sandbox = state / "harness" / "workspaces" / f"chat_{chat}"
    sandbox.mkdir(parents=True)
    # The branch keeps the first snapshot and the list file moves past it: the panel shows the file only when it reads the file.
    async with policy_database(state / "data.db", monkeypatch) as db:
        branch_snapshot = turn_todo_write(sandbox, chat, READING_PLAN)
        reviewed = turn_todo_write(sandbox, chat, REVIEWED_PLAN)
        await _fresh_install_schema(db)
        await seed_chat(
            db,
            chat,
            [
                message_row(chat, "user-1", "user", _STARTED, content="Plan it"),
                message_row(
                    chat,
                    "assistant-1",
                    "assistant",
                    _STARTED + timedelta(seconds=1),
                    extra_data=saved_extra_data(branch_snapshot),
                ),
            ],
            workspace=sandbox,
        )

    archive = export_archive(state, tmp_path / "out.zip")
    _, importer, _, session_id = stage_archive(state, archive, max_version=current_schema_version())
    importer.confirm(session_id, acknowledge_executables=True)
    dead_requester(state)
    outcome = run_pending_promotion(state, wait_seconds=0)

    assert outcome is not None and outcome.status is OutcomeStatus.RESTORED
    async with policy_database(state / "data.db", monkeypatch) as restored:
        # The chat lookup opens its own unit of work on the app's factory, which the policy database does not reach.
        monkeypatch.setattr("app.database.repositories.uow.get_session_factory", lambda: restored.factory)
        shown, read = await shown_and_read(chat)
    assert read is not None and read.model_dump() == reviewed.model_dump()
    assert shown == read, "after a restore onto the same path the panel shows a plan other than the list the agent reads"
