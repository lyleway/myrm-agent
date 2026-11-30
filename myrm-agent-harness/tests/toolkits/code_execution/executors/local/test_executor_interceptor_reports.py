"""LocalExecutor reports every run it starts for the agent to the host's interceptor, before the run.

A command line does not tell whether it changes files (``python build.py``, ``make clean``), so each route reports
itself and the host judges: a foreground shell command (as the agent typed it, never the script the shell receives), a
background command the agent started (one the harness owns is not the agent's), and a Python run.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from myrm_agent_harness.toolkits.code_execution.config import ExecutionConfig
from myrm_agent_harness.toolkits.code_execution.executors.local.executor import LocalExecutor
from myrm_agent_harness.toolkits.code_execution.executors.models import ExecutionContext, ExecutionResult
from myrm_agent_harness.toolkits.code_execution.interceptor import ActionPayload, set_execution_interceptor

_BACKGROUND_SPAWN = (
    "myrm_agent_harness.toolkits.code_execution.executors.local._background_spawn.spawn_background_process"
)


class _Recorder:
    """Keeps what the interceptor was told, and when, among the steps the executor takes."""

    def __init__(self) -> None:
        self.steps: list[str] = []
        self.reports: list[tuple[str, str, ActionPayload]] = []

    async def before_action(self, workspace_path: str, action_type: str, payload: ActionPayload) -> None:
        self.steps.append(f"report:{action_type}")
        self.reports.append((workspace_path, action_type, payload))


@pytest.fixture
def interceptor() -> Iterator[_Recorder]:
    recorder = _Recorder()
    set_execution_interceptor(recorder)
    yield recorder
    set_execution_interceptor(None)


async def test_a_foreground_command_is_reported_as_the_agent_typed_it(tmp_path: Path, interceptor: _Recorder) -> None:
    executor = LocalExecutor(ExecutionConfig(), workspace_path=str(tmp_path))
    try:
        await executor.execute_bash(
            ExecutionContext(
                code="# text the tool adds in front of the command\necho hi",
                original_code="echo hi",
                session_id="chat-1",
                work_dir=str(tmp_path),
                workspace_root=str(tmp_path),
                timeout=30,
            )
        )
    finally:
        await executor.close()

    assert interceptor.reports == [
        (
            str(tmp_path.resolve()),
            "bash",
            {"command": "echo hi", "session_id": "chat-1", "external_effects": []},
        )
    ]


async def test_a_python_run_is_reported_before_it_runs(tmp_path: Path, interceptor: _Recorder) -> None:
    executor = LocalExecutor(ExecutionConfig(), workspace_path=str(tmp_path))

    async def run(*_args: object, **_kwargs: object) -> ExecutionResult:
        interceptor.steps.append("run")
        return ExecutionResult(success=True)

    with patch.object(executor, "_run_subprocess", side_effect=run):
        await executor.execute(
            ExecutionContext(code="print(1)", session_id="chat-1", work_dir=str(tmp_path), workspace_root=str(tmp_path))
        )

    assert interceptor.steps == ["report:python", "run"]
    assert interceptor.reports == [(str(tmp_path.resolve()), "python", {"session_id": "chat-1"})]


@pytest.mark.parametrize(
    ("original_code", "reported_command"),
    [("sleep 30", "sleep 30"), (None, "bash -c sleep 30")],
    ids=["typed-command", "no-typed-command"],
)
async def test_a_background_command_is_reported_before_it_starts(
    tmp_path: Path, interceptor: _Recorder, original_code: str | None, reported_command: str
) -> None:
    executor = LocalExecutor(ExecutionConfig(), workspace_path=str(tmp_path))
    context = ExecutionContext(code="bash", args=["-c", "sleep 30"], original_code=original_code, session_id="chat-1")

    async def spawn(**_kwargs: object) -> None:
        interceptor.steps.append("spawn")

    with patch(_BACKGROUND_SPAWN, side_effect=spawn):
        await executor.spawn_background_process(context)

    assert interceptor.steps == ["report:bash", "spawn"]
    assert interceptor.reports == [
        (
            str(tmp_path.resolve()),
            "bash",
            {"command": reported_command, "session_id": "chat-1", "external_effects": []},
        )
    ]


async def test_a_background_command_the_harness_owns_is_not_reported(tmp_path: Path, interceptor: _Recorder) -> None:
    executor = LocalExecutor(ExecutionConfig(), workspace_path=str(tmp_path))
    context = ExecutionContext(code="bash", args=["-c", "sleep 30"], harness_owned=True)

    with patch(_BACKGROUND_SPAWN, new=AsyncMock()) as spawn:
        await executor.spawn_background_process(context)

    spawn.assert_awaited_once()
    assert interceptor.reports == []
