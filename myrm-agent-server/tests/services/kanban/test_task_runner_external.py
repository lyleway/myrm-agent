"""A kanban task that names an external agent is run on it instead of on a worker agent, under its own envelope.

[INPUT]
- app.services.kanban.task_runner::KanbanTaskRunner (POS: the production run entry; the external run itself is the stand-in)
- app.services.kanban.task_runner.external.run::run_on_external_agent (POS: what the runner hands an external task to)

[OUTPUT]
Pins the routing in ``KanbanTaskRunner.run``: an external task goes to the external run with the store, the task, its query,
its workspace and the folders of its further repositories; the worker agent, the goal mapping and the completion gate are not
involved; the envelope over the run is the task's own limit, or a long default, instead of the worker's short one; a run that
overruns it is a timeout.

[POS]
tests/services/kanban/test_task_runner_external.py
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from unittest.mock import AsyncMock, patch

import pytest
from myrm_agent_harness.toolkits.kanban.stores import InMemoryKanbanStore
from myrm_agent_harness.toolkits.kanban.types import KanbanTask, TaskExecutionResult, TaskStatus, TaskTimeoutError

from app.services.kanban.task_runner import KanbanTaskRunner

_RUNNER = "app.services.kanban.task_runner.runner"
_WORKER_DEFAULT_TIMEOUT_SECONDS = 600
_EXTERNAL_DEFAULT_TIMEOUT_SECONDS = 4 * 3600


def _task(*, external_agent: str | None = "claude", max_runtime_seconds: int | None = None) -> KanbanTask:
    return KanbanTask(
        task_id="task-ext1",
        board_id="b1",
        title="Fix the login bug",
        status=TaskStatus.READY,
        external_agent=external_agent,
        max_runtime_seconds=max_runtime_seconds,
    )


@contextmanager
def _surfaces(
    runner: KanbanTaskRunner, *, workspace: str | None = "/work/repo", extra_workspaces: tuple[str, ...] = ()
) -> Iterator[None]:
    with ExitStack() as stack:
        stack.enter_context(patch(f"{_RUNNER}.build_task_context", new=AsyncMock(return_value="context")))
        stack.enter_context(patch(f"{_RUNNER}.resolve_agent_profile", new=AsyncMock(return_value=None)))
        stack.enter_context(patch(f"{_RUNNER}.resolve_workspace", new=AsyncMock(return_value=workspace)))
        stack.enter_context(patch(f"{_RUNNER}.resolve_extra_workspaces", new=AsyncMock(return_value=extra_workspaces)))
        stack.enter_context(patch(f"{_RUNNER}.build_multimodal_query", new=AsyncMock(return_value="query")))
        yield


async def test_an_external_task_is_run_on_its_agent_and_not_on_a_worker() -> None:
    store = InMemoryKanbanStore()
    runner = KanbanTaskRunner(store)
    task = _task()
    done = TaskExecutionResult.success("Fixed the login bug.")

    with (
        _surfaces(runner),
        patch(f"{_RUNNER}.run_on_external_agent", new=AsyncMock(return_value=done)) as external,
        patch.object(runner, "_execute_agent", new=AsyncMock()) as worker,
        patch.object(runner, "_resolve_run_outcome", new=AsyncMock()) as completion_gate,
    ):
        outcome = await runner.run(task)

    assert outcome is done
    external.assert_awaited_once_with(store, task, "query", workspace_root="/work/repo", extra_roots=())
    worker.assert_not_awaited()
    completion_gate.assert_not_awaited()


async def test_the_folders_of_the_further_repositories_of_a_task_reach_the_agent_it_runs_on() -> None:
    store = InMemoryKanbanStore()
    runner = KanbanTaskRunner(store)
    task = _task()
    done = TaskExecutionResult.success("Fixed the login bug.")

    with (
        _surfaces(runner, extra_workspaces=("/work/api", "/work/web")),
        patch(f"{_RUNNER}.run_on_external_agent", new=AsyncMock(return_value=done)) as external,
    ):
        await runner.run(task)

    external.assert_awaited_once_with(store, task, "query", workspace_root="/work/repo", extra_roots=("/work/api", "/work/web"))


async def test_the_workspace_and_the_further_repositories_of_a_task_are_locked_while_it_runs() -> None:
    runner = KanbanTaskRunner(InMemoryKanbanStore())
    locked_during_the_run: list[set[str]] = []

    async def run_on_agent(*_args: object, **_kwargs: object) -> TaskExecutionResult:
        locked_during_the_run.append(set(runner._workspace_locks))
        return TaskExecutionResult.success("ok")

    with (
        _surfaces(runner, extra_workspaces=("/work/api", "/work/web")),
        patch(f"{_RUNNER}.run_on_external_agent", new=run_on_agent),
    ):
        await runner.run(_task())

    assert locked_during_the_run == [{os.path.realpath(root) for root in ("/work/repo", "/work/api", "/work/web")}]
    assert runner._workspace_locks == {}


async def test_the_folders_of_the_further_repositories_of_a_task_reach_the_worker_agent_too() -> None:
    runner = KanbanTaskRunner(InMemoryKanbanStore())

    with (
        _surfaces(runner, extra_workspaces=("/work/api",)),
        patch.object(runner, "_execute_agent", new=AsyncMock(return_value=(False, "worker ran"))) as worker,
    ):
        await runner.run(_task(external_agent=None))

    assert worker.await_args is not None
    assert worker.await_args.kwargs["extra_roots"] == ("/work/api",)


async def test_a_task_without_an_external_agent_is_still_run_on_a_worker() -> None:
    store = InMemoryKanbanStore()
    task = await store.save_task(_task(external_agent=None))
    runner = KanbanTaskRunner(store)

    with (
        _surfaces(runner),
        patch(f"{_RUNNER}.run_on_external_agent", new=AsyncMock()) as external,
        patch.object(runner, "_execute_agent", new=AsyncMock(return_value=(False, "worker ran"))) as worker,
    ):
        await runner.run(task)

    worker.assert_awaited_once()
    external.assert_not_awaited()


@pytest.mark.parametrize(
    ("external_agent", "max_runtime_seconds", "envelope"),
    [
        ("claude", None, _EXTERNAL_DEFAULT_TIMEOUT_SECONDS),
        ("claude", 900, 900),
        (None, None, _WORKER_DEFAULT_TIMEOUT_SECONDS),
    ],
    ids=["external-default", "external-own-limit", "worker-default"],
)
async def test_the_envelope_over_a_run_is_the_tasks_own_limit_or_the_default_of_its_kind(
    external_agent: str | None, max_runtime_seconds: int | None, envelope: int
) -> None:
    runner = KanbanTaskRunner(InMemoryKanbanStore())
    waited: list[float | None] = []
    real_wait_for = asyncio.wait_for

    async def recording_wait_for(awaitable: object, timeout: float | None) -> object:
        waited.append(timeout)
        return await real_wait_for(awaitable, timeout)  # type: ignore[arg-type]

    with (
        _surfaces(runner),
        patch(f"{_RUNNER}.run_on_external_agent", new=AsyncMock(return_value=TaskExecutionResult.success("ok"))),
        patch.object(runner, "_execute_agent", new=AsyncMock(return_value=(False, "worker ran"))),
        patch(f"{_RUNNER}.asyncio.wait_for", new=recording_wait_for),
    ):
        await runner.run(_task(external_agent=external_agent, max_runtime_seconds=max_runtime_seconds))

    assert waited == [envelope]


async def test_an_external_run_that_overruns_its_limit_is_a_timeout() -> None:
    runner = KanbanTaskRunner(InMemoryKanbanStore())

    async def never_finishes(*_args: object, **_kwargs: object) -> TaskExecutionResult:
        await asyncio.sleep(30)
        return TaskExecutionResult.success("too late")

    with _surfaces(runner), patch(f"{_RUNNER}.run_on_external_agent", new=never_finishes):
        with pytest.raises(TaskTimeoutError) as raised:
            await runner.run(_task(max_runtime_seconds=1))

    assert raised.value.limit_seconds == 1


async def test_an_external_run_that_raises_fails_the_task_with_the_error() -> None:
    runner = KanbanTaskRunner(InMemoryKanbanStore())

    with (
        _surfaces(runner),
        patch(f"{_RUNNER}.run_on_external_agent", new=AsyncMock(side_effect=RuntimeError("pool exploded"))),
    ):
        outcome = await runner.run(_task())

    assert outcome == (False, "pool exploded")
