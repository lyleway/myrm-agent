"""KanbanTask.external_permission_mode: what the task's external agent may do unasked, carried per task and never
carried over to another agent."""

from __future__ import annotations

from myrm_agent_harness.toolkits.kanban.stores import InMemoryKanbanStore
from myrm_agent_harness.toolkits.kanban.types import ExternalPermissionMode, KanbanBoard, KanbanTask


def _task(external_agent: str | None = None, mode: ExternalPermissionMode = "safe") -> KanbanTask:
    return KanbanTask(
        task_id="t1", board_id="b1", title="Test", external_agent=external_agent, external_permission_mode=mode
    )


class TestExternalPermissionMode:
    def test_a_task_asks_before_it_acts_by_default(self) -> None:
        task = KanbanTask(task_id="t1", board_id="b1", title="Test", external_agent="claude")
        assert task.external_permission_mode == "safe"
        assert task.to_dict()["external_permission_mode"] == "safe"

    def test_the_chosen_mode_is_carried(self) -> None:
        assert _task("claude", "allow_all").to_dict()["external_permission_mode"] == "allow_all"

    async def test_the_store_returns_the_mode_it_was_given(self) -> None:
        store = InMemoryKanbanStore()
        await store.save_board(KanbanBoard(board_id="b1", name="Board"))
        await store.save_task(_task("claude", "allow_all"))
        saved = await store.get_task("t1")
        assert saved is not None
        assert saved.external_permission_mode == "allow_all"


class TestSetExternalAgent:
    def test_another_agent_starts_asking_again(self) -> None:
        task = _task("claude", "allow_all")
        task.set_external_agent("codex")
        assert (task.external_agent, task.external_permission_mode) == ("codex", "safe")

    def test_handing_the_task_back_to_the_worker_starts_asking_again(self) -> None:
        task = _task("claude", "allow_all")
        task.set_external_agent(None)
        assert (task.external_agent, task.external_permission_mode) == (None, "safe")

    def test_naming_the_agent_the_task_already_has_keeps_the_mode(self) -> None:
        task = _task("claude", "allow_all")
        task.set_external_agent("claude")
        assert (task.external_agent, task.external_permission_mode) == ("claude", "allow_all")

    def test_an_agent_named_for_the_first_time_asks(self) -> None:
        task = _task()
        task.set_external_agent("claude")
        assert (task.external_agent, task.external_permission_mode) == ("claude", "safe")
