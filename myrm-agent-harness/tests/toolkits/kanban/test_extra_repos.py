"""KanbanTask.extra_repos: the further repositories a task spans, carried as given and kept apart per task."""

from __future__ import annotations

from myrm_agent_harness.toolkits.kanban.stores import InMemoryKanbanStore
from myrm_agent_harness.toolkits.kanban.types import KanbanBoard, KanbanTask


class TestKanbanTaskExtraRepos:
    def test_a_task_spans_no_further_repository_by_default(self) -> None:
        task = KanbanTask(task_id="t1", board_id="b1", title="Test")
        assert task.extra_repos == []
        assert task.to_dict()["extra_repos"] == []

    def test_the_list_is_carried_in_order(self) -> None:
        task = KanbanTask(task_id="t1", board_id="b1", title="Test", extra_repos=["/work/api", "/work/web"])
        assert task.to_dict()["extra_repos"] == ["/work/api", "/work/web"]

    def test_two_tasks_never_share_one_list(self) -> None:
        first = KanbanTask(task_id="t1", board_id="b1", title="First")
        second = KanbanTask(task_id="t2", board_id="b1", title="Second")
        first.extra_repos.append("/work/api")
        assert second.extra_repos == []

    async def test_the_store_returns_the_list_it_was_given(self) -> None:
        store = InMemoryKanbanStore()
        await store.save_board(KanbanBoard(board_id="b1", name="Board"))
        await store.save_task(KanbanTask(task_id="t1", board_id="b1", title="Test", extra_repos=["/work/api"]))
        saved = await store.get_task("t1")
        assert saved is not None
        assert saved.extra_repos == ["/work/api"]
