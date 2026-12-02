"""The plan a model writes in a live turn is saved with the turn's message, and folds back to the list on disk.

[INPUT]
- tests.support.plan_turn (POS: a real agent turn over a scripted model; the real ``todo_write`` tool and the real collector)
- myrm_agent_harness.runtime.context.tree_state::PLAN_SLOT_KEY, fold_branch_todo_state (POS: the slot a message keeps its
  plan in, and the fold that reads it back)

[OUTPUT]
Fails when a live turn that writes a plan leaves no plan in what the collector saves, when the saved plan is not the list
the agent reads next turn, or when a turn that never meets a plan saves one.

[POS]
tests/services/agent/streaming_support/test_plan_slot_live_turn.py; the chain from ``todo_write`` through the stream and
the collector to the fold, which no test that seeds a message by hand can see.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import cast

import pytest
from myrm_agent_harness.agent.background_worker.registry import reset_idle_task_registry_for_tests
from myrm_agent_harness.agent.meta_tools.progress.storage import read_todos_sync_from_workspace
from myrm_agent_harness.agent.middlewares._session_context import clear_active_tools_for_tests
from myrm_agent_harness.runtime.context.tree_state import PLAN_SLOT_KEY, fold_branch_todo_state

from tests.support.plan_turn import FINISHED, PlanTurnModel, run_turn, write_plan_call

_CHAT_ID = "chat_plan_slot_live_turn"


@pytest.fixture(autouse=True)
def _each_turn_starts_clean() -> Iterator[None]:
    # The idle-task registry binds to the first storage root and event loop it sees; the tool registry outlives a run.
    reset_idle_task_registry_for_tests()
    yield
    clear_active_tools_for_tests()
    reset_idle_task_registry_for_tests()


async def test_the_plan_a_turn_ends_with_is_saved_in_the_message_and_is_the_list_on_disk(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    model = PlanTurnModel(
        script=[
            write_plan_call("call-1", [("1", "Read the module", "in_progress"), ("2", "Write the change", "pending")]),
            write_plan_call("call-2", [("1", "Read the module", "completed"), ("2", "Write the change", "in_progress")]),
            FINISHED,
        ]
    )

    extra_data = await run_turn(tmp_path, workspace, _CHAT_ID, model, planning=True)

    on_disk = read_todos_sync_from_workspace(str(workspace), _CHAT_ID)
    assert on_disk is not None
    assert on_disk.revision == 2
    saved = cast("dict[str, object]", extra_data.get(PLAN_SLOT_KEY))
    assert saved is not None, f"the turn's plan was not saved with its message; it saved {sorted(extra_data)}"
    assert saved["revision"] == 2
    folded = fold_branch_todo_state([{"extra_data": extra_data}])
    assert folded is not None
    assert [(item.id, item.status) for item in folded.todos] == [(item.id, item.status) for item in on_disk.todos]


async def test_a_turn_that_never_meets_a_plan_saves_none(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    extra_data = await run_turn(tmp_path, workspace, _CHAT_ID, PlanTurnModel(script=[FINISHED]), planning=False)

    assert PLAN_SLOT_KEY not in extra_data
