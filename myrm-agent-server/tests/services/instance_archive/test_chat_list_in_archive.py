"""A chat's list file travels with the sandbox it works in: after a restore the agent reads the list the source wrote.

[INPUT]
- app.services.instance_archive::run_pending_promotion, OutcomeStatus (POS: the pre-boot promotion that replaces the target's files)
- myrm_agent_harness.agent.meta_tools.progress.storage::todos_path, read_todos_sync_from_workspace (POS: where the list file lives and how the agent reads it)
- tests.services.instance_archive.archive_flow::export_archive, stage_archive (POS: the real export and staging of a source instance)
- tests.support.branch_plan::turn_todo_write, READING_PLAN (POS: the real todo_write that writes the list)

[OUTPUT]
- Coverage that a sandbox's list file survives export, staging, confirmation and promotion byte for byte, and reads back as the
  plan the source wrote

[POS]
The archive carries the sandbox folders of the instance as user data, so a list written into a sandbox is restored with it.
The chat row keeps the folder path the source recorded; a restore onto another path, or a project folder the archive does
not carry, leaves the list out of reach of the agent while the user still sees the branch's plan. That limit is recorded
in the archive and workspace docs and is not asserted here.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from pathlib import Path

from myrm_agent_harness.agent.meta_tools.progress.storage import read_todos_sync_from_workspace, todos_path

from app.services.instance_archive import OutcomeStatus, run_pending_promotion
from tests.services.instance_archive.archive_flow import export_archive, stage_archive
from tests.support.branch_plan import READING_PLAN, turn_todo_write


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
