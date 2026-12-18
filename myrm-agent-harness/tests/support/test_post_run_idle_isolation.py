"""A finished run's idle-task writes end with the test that started them.

[INPUT]
- agent._internals._agent_helpers::schedule_post_run_idle_tasks, _background_tasks (POS: the production entry a finished run queues its idle tasks through, and the tasks it leaves pending)
- agent.background_worker.registry::get_idle_task_registry (POS: the SQLite registry the queueing writes to)
- tests.support.post_run_idle_isolation (POS: the plugin under test)

[OUTPUT]
- test_settling_runs_the_queueing_a_finished_run_left_pending_to_completion: the run's two idle tasks are pending when it returns and persisted once settled
- test_a_pending_task_of_a_closed_loop_is_not_run: nothing is run on a loop that can no longer run it
- test_the_plugin_is_registered_in_every_run: the fixture is in the closure of every test

[POS]
Pins ``_settle_post_run_idle_tasks`` through what it protects: the worker thread of a queueing write must not
outlive the event loop that awaits it. The scenario is the one a real run leaves: the tasks have started (a connection
and its thread exist) and have not finished when the run returns.
"""

from __future__ import annotations

import asyncio
import sqlite3
from contextlib import closing
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from myrm_agent_harness.agent._internals import _agent_helpers
from myrm_agent_harness.agent.background_worker.registry import get_idle_task_registry
from tests.support.post_run_idle_isolation import settle_post_run_idle_tasks

_CONTEXT: dict[str, object] = {"session_id": "chat_real", "chat_id": "chat_real"}


async def _finish_a_run(storage_root: Path) -> list[asyncio.Task[object]]:
    """What a run does last: queue its idle tasks and return without awaiting them."""
    with patch("myrm_agent_harness.agent.background_worker.idle_worker.schedule_idle_task"):
        _agent_helpers.schedule_post_run_idle_tasks({**_CONTEXT, "workspaces_storage_root": str(storage_root)})
    return list(_agent_helpers._background_tasks)


def _queued_task_types(storage_root: Path) -> set[str]:
    with closing(sqlite3.connect(get_idle_task_registry(str(storage_root)).db_path)) as db:
        return {task_type for (task_type,) in db.execute("SELECT task_type FROM idle_tasks")}


def test_settling_runs_the_queueing_a_finished_run_left_pending_to_completion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_agent_helpers, "_background_tasks", set())
    loop = asyncio.new_event_loop()
    try:
        queued = loop.run_until_complete(_finish_a_run(tmp_path))
        assert len(queued) == 2
        assert not any(task.done() for task in queued)

        settle_post_run_idle_tasks()

        assert all(task.done() and task.exception() is None for task in queued)
        assert _queued_task_types(tmp_path) == {"cognitive_consolidation", "context_compaction"}
    finally:
        loop.close()


def test_a_pending_task_of_a_closed_loop_is_not_run(monkeypatch: pytest.MonkeyPatch) -> None:
    loop = MagicMock(spec=asyncio.AbstractEventLoop)
    loop.is_closed.return_value = True
    stuck = MagicMock(spec=asyncio.Task)
    stuck.done.return_value = False
    stuck.get_loop.return_value = loop
    monkeypatch.setattr(_agent_helpers, "_background_tasks", {stuck})

    settle_post_run_idle_tasks()

    loop.run_until_complete.assert_not_called()


def test_the_plugin_is_registered_in_every_run(request: pytest.FixtureRequest) -> None:
    assert "_settle_post_run_idle_tasks" in request.fixturenames
