"""How a run is set up for a task that spans several repositories: what the agent is told and allowed, and what is locked.

[INPUT]
- app.services.kanban.task_runner.runner::KanbanTaskRunner (POS: the production run entry; its context hint and workspace locks)
- app.services.kanban.task_runner.agent_run::declared_roots, execute_agent (POS: the folders a worker agent may write in, and the agent built with them)
- app.services.kanban.task_runner.wait_note::wait_note (POS: the line a task shows while it queues for a shared folder)

[OUTPUT]
Pins that the worker is told about the task's further repositories and is built to write in them, its own workspace first; that
every folder of a task is locked while it runs, in one fixed order so two tasks sharing several of them cannot wait on
each other, a folder reached twice being locked once; and that the waiting line follows the user's language and never
fails the task.

[POS]
tests/services/kanban/test_task_runner_multi_repo.py
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from myrm_agent_harness.toolkits.kanban.stores import InMemoryKanbanStore
from myrm_agent_harness.toolkits.kanban.types import KanbanBoard, KanbanTask

from app.ai_agents.agents import GeneralAgentParams
from app.core.channel_bridge.config_loader import UserConfigs
from app.core.types import ModelConfig
from app.services.kanban.task_runner.agent_run import declared_roots, execute_agent
from app.services.kanban.task_runner.runner import KanbanTaskRunner
from app.services.kanban.task_runner.stream import _StreamAccumulator
from app.services.kanban.task_runner.wait_note import wait_note

WAIT_SECONDS = 5


def _task(task_id: str) -> KanbanTask:
    return KanbanTask(task_id=task_id, board_id="board-1", title=task_id)


# --- what the worker is told and allowed -----------------------------------------------------------------------


def test_the_worker_may_write_in_its_workspace_first_and_then_in_the_further_repositories() -> None:
    assert declared_roots("/work/api", ("/work/web", "/work/docs")) == ("/work/api", "/work/web", "/work/docs")


def test_a_task_of_one_repository_may_write_in_its_workspace_only() -> None:
    assert declared_roots("/work/api", ()) == ("/work/api",)


def test_a_task_without_a_workspace_may_write_nowhere_whatever_its_further_repositories_are() -> None:
    assert declared_roots(None, ("/work/web",)) == ()


class _AgentNotBuilt(Exception):
    """Raised by the stand-in factory: the parameters the agent would have been built with are all a test needs."""


async def _params_the_worker_is_built_with(*, workspace_root: str | None, extra_roots: tuple[str, ...]) -> GeneralAgentParams:
    store = InMemoryKanbanStore()
    await store.save_board(KanbanBoard(board_id="board-1", name="Board"))
    model = ModelConfig(model="openai/gpt-test", api_key="sk-test")
    configs = UserConfigs(
        model_cfg=model,
        search_cfg=None,
        search_is_user_configured=False,
        retrieval_dict=None,
        personal_settings_dict=None,
        mcp_dict=None,
    )
    built: list[GeneralAgentParams] = []

    def build(params: GeneralAgentParams) -> None:
        built.append(params)
        raise _AgentNotBuilt

    with (
        patch("app.core.channel_bridge.config_loader.load_user_configs", new=AsyncMock(return_value=configs)),
        patch("app.core.channel_bridge.model_resolver.resolve_model_config", return_value=model),
        patch("app.ai_agents.agents.AgentFactory.create_general_agent", side_effect=build),
        pytest.raises(_AgentNotBuilt),
    ):
        await execute_agent(
            store,
            _task("t1"),
            "Do it.",
            None,
            acc=_StreamAccumulator(),
            workspace_root=workspace_root,
            extra_roots=extra_roots,
        )
    return built[0]


@pytest.mark.parametrize(
    ("workspace_root", "extra_roots", "allowed"),
    [
        ("/work/api", ("/work/web", "/work/docs"), ("/work/api", "/work/web", "/work/docs")),
        ("/work/api", (), ("/work/api",)),
        (None, ("/work/web",), ()),
    ],
    ids=["several-repositories", "one-repository", "no-workspace"],
)
async def test_the_worker_agent_is_built_to_write_where_the_task_works(
    workspace_root: str | None, extra_roots: tuple[str, ...], allowed: tuple[str, ...]
) -> None:
    params = await _params_the_worker_is_built_with(workspace_root=workspace_root, extra_roots=extra_roots)

    assert params.declared_allowed_roots == allowed


async def test_the_worker_run_is_handed_the_further_repositories_it_was_given_by_the_runner() -> None:
    runner = KanbanTaskRunner(AsyncMock())

    with patch("app.services.kanban.task_runner.runner.execute_agent", new=AsyncMock(return_value=(True, "ok"))) as execute:
        await runner._execute_agent(
            _task("t1"), "Do it.", None, "/work/api", extra_roots=("/work/web",), acc=_StreamAccumulator()
        )

    assert execute.await_args is not None
    assert execute.await_args.kwargs["workspace_root"] == "/work/api"
    assert execute.await_args.kwargs["extra_roots"] == ("/work/web",)


def test_the_worker_is_told_where_its_workspace_and_its_further_repositories_are() -> None:
    context = KanbanTaskRunner._augment_context(_task("t1"), "Do it.", "/work/api", ("/work/web", "/work/docs"))

    assert context == (
        "Do it.\n\n## Execution environment\n"
        "Workspace root: /work/api\n"
        "Further repositories of this task (work in them as well): /work/web, /work/docs"
    )


def test_a_task_of_one_repository_is_told_its_workspace_only() -> None:
    context = KanbanTaskRunner._augment_context(_task("t1"), "Do it.", "/work/api")

    assert context == "Do it.\n\n## Execution environment\nWorkspace root: /work/api"


# --- what is locked --------------------------------------------------------------------------------------------


async def _hold(runner: KanbanTaskRunner, task: KanbanTask, roots: Sequence[str | None], *, seconds: float = 0.0) -> None:
    async with runner._workspaces_lock(task, roots):
        await asyncio.sleep(seconds)


async def test_every_folder_of_a_task_is_locked_while_it_runs() -> None:
    runner = KanbanTaskRunner(AsyncMock())

    async with runner._workspaces_lock(_task("a"), ("/tmp/kb-api", "/tmp/kb-web")):
        waiting = asyncio.ensure_future(_hold(runner, _task("b"), ("/tmp/kb-web",)))
        await asyncio.sleep(0.05)
        assert not waiting.done(), "a task needing one of the folders must wait for the one holding it"

    await asyncio.wait_for(waiting, WAIT_SECONDS)
    assert runner._workspace_locks == {}


async def test_tasks_on_different_folders_do_not_wait_for_each_other() -> None:
    runner = KanbanTaskRunner(AsyncMock())

    async with runner._workspaces_lock(_task("a"), ("/tmp/kb-api", "/tmp/kb-web")):
        await asyncio.wait_for(_hold(runner, _task("b"), ("/tmp/kb-docs",)), WAIT_SECONDS)


class _YieldingRunner(KanbanTaskRunner):
    """Gives other tasks a turn after every lock it takes, as a lock that has to wait would."""

    @asynccontextmanager
    async def _workspace_lock(self, task: KanbanTask, workspace_root: str | None) -> AsyncIterator[None]:
        async with super()._workspace_lock(task, workspace_root):
            await asyncio.sleep(0)
            yield


async def test_two_tasks_sharing_several_folders_do_not_wait_on_each_other() -> None:
    runner = _YieldingRunner(AsyncMock())

    await asyncio.wait_for(
        asyncio.gather(
            _hold(runner, _task("a"), ("/tmp/kb-api", "/tmp/kb-web"), seconds=0.01),
            _hold(runner, _task("b"), ("/tmp/kb-web", "/tmp/kb-api"), seconds=0.01),
        ),
        WAIT_SECONDS,
    )

    assert runner._workspace_locks == {}


async def test_a_folder_reached_twice_is_locked_once(tmp_path: Path) -> None:
    runner = KanbanTaskRunner(AsyncMock())
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real)

    await asyncio.wait_for(_hold(runner, _task("a"), (str(real), str(link), str(real))), WAIT_SECONDS)

    assert runner._workspace_locks == {}


async def test_a_task_without_folders_locks_nothing() -> None:
    runner = KanbanTaskRunner(AsyncMock())

    await asyncio.wait_for(_hold(runner, _task("a"), (None,)), WAIT_SECONDS)

    assert runner._workspace_locks == {}


async def test_the_locks_are_released_when_the_task_raises() -> None:
    runner = KanbanTaskRunner(AsyncMock())

    with pytest.raises(RuntimeError):
        async with runner._workspaces_lock(_task("a"), ("/tmp/kb-api", "/tmp/kb-web")):
            raise RuntimeError("the run failed")

    await asyncio.wait_for(_hold(runner, _task("b"), ("/tmp/kb-api", "/tmp/kb-web")), WAIT_SECONDS)
    assert runner._workspace_locks == {}


# --- the line a waiting task shows -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("locale", "note"),
    [
        ("en", "Waiting for another task to finish using this working directory…"),
        ("zh-CN", "正在等待其他任务释放此工作目录…"),
    ],
)
async def test_the_waiting_line_is_in_the_language_of_the_user(locale: str, note: str) -> None:
    with (
        patch("app.core.channel_bridge.config_loader.load_user_configs", new=AsyncMock()),
        patch("app.core.agent.tool_description_locale.resolve_agent_params_locale", return_value=locale),
    ):
        assert await wait_note() == note


async def test_the_waiting_line_is_in_english_when_the_language_of_the_user_cannot_be_read() -> None:
    with patch("app.core.channel_bridge.config_loader.load_user_configs", new=AsyncMock(side_effect=RuntimeError("no settings"))):
        assert await wait_note() == "Waiting for another task to finish using this working directory…"
