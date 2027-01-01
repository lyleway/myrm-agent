"""A background command takes the path and host verdict the foreground takes, under the same workspace and grants.

A foreground command that names a path outside the session workspace is refused before it runs, and a background job
is refused the same way. Both ask ``LocalExecutor.validate_bash_command``, so the two answers cannot diverge.
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from myrm_agent_harness.agent.meta_tools.bash._executor.error import BashExecutionError
from myrm_agent_harness.agent.meta_tools.bash._executor.executor import BashExecutor
from myrm_agent_harness.toolkits.code_execution.config import ExecutionConfig
from myrm_agent_harness.toolkits.code_execution.executors.base import ExecutionContext
from myrm_agent_harness.toolkits.code_execution.executors.local.executor import LocalExecutor
from myrm_agent_harness.toolkits.code_execution.executors.middleware import CodeExecutorMiddleware
from myrm_agent_harness.toolkits.code_execution.security import validator
from myrm_agent_harness.toolkits.code_execution.security.validator import ValidationResult

_PATH_REFUSED = ("cat ~/.ssh/config", "ls /etc", "tail -f /var/log/system.log", "cd ~/Downloads && ls")
_STARTS = ("npm run build", "sleep 1", "pytest -q", "cat ./README.md")


@pytest.fixture
def executor(tmp_path: Path) -> LocalExecutor:
    config = ExecutionConfig()
    config.local.shared_venv_path = sys.prefix
    local = LocalExecutor(config)
    local.bind_workspace(str(tmp_path))
    return local


@pytest.fixture
def background(executor: LocalExecutor, tmp_path: Path) -> Iterator[tuple[BashExecutor, AsyncMock]]:
    """A bash executor over the real local executor, with the job spawn, the workspace and the registry stubbed."""
    executor.spawn_background_process = AsyncMock(return_value=MagicMock())
    bash_exec = BashExecutor(executor, enable_skill_execution=False)
    with (
        patch.object(bash_exec._workspace_manager, "get_or_create", AsyncMock(return_value=(MagicMock(), None))),
        patch.object(bash_exec._workspace_manager, "get_workspace_path", return_value=str(tmp_path)),
        patch.object(bash_exec, "_log_bash_command_execution", AsyncMock()),
        patch("myrm_agent_harness.agent.meta_tools.bash._background.registry.get_background_registry") as registry,
    ):
        registry.return_value.register = AsyncMock(return_value=MagicMock(pid=1))
        yield bash_exec, executor.spawn_background_process


def _context(command: str, tmp_path: Path) -> ExecutionContext:
    return ExecutionContext(code=command, original_code=command, workspace_root=str(tmp_path), session_id="sess-1")


@pytest.mark.asyncio
@pytest.mark.parametrize("command", _PATH_REFUSED)
async def test_a_background_command_naming_a_path_outside_the_workspace_is_refused_as_in_the_foreground(
    executor: LocalExecutor,
    background: tuple[BashExecutor, AsyncMock],
    tmp_path: Path,
    command: str,
) -> None:
    foreground = await executor.execute_bash(_context(command, tmp_path))
    bash_exec, spawn = background

    with pytest.raises(BashExecutionError) as exc_info:
        await bash_exec.spawn_background(command, session_id="sess-1")

    assert not foreground.success
    assert str(exc_info.value) == foreground.error
    assert exc_info.value.error_category == "PERMISSION_DENIED"
    spawn.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("command", _STARTS)
async def test_a_command_inside_the_workspace_still_starts_in_the_background(
    background: tuple[BashExecutor, AsyncMock], command: str
) -> None:
    bash_exec, spawn = background

    await bash_exec.spawn_background(command, session_id="sess-1")

    spawn.assert_awaited_once()


@pytest.mark.asyncio
async def test_the_shared_venv_is_allowed_in_the_background_as_in_the_foreground(
    executor: LocalExecutor, background: tuple[BashExecutor, AsyncMock], tmp_path: Path
) -> None:
    command = f"cat {sys.prefix}/pyvenv.cfg"
    assert executor.validate_bash_command(_context(command, tmp_path)).is_safe
    bash_exec, spawn = background

    await bash_exec.spawn_background(command, session_id="sess-1")

    spawn.assert_awaited_once()


def test_a_middleware_wrapped_executor_gives_the_verdict_of_the_executor_it_wraps(
    executor: LocalExecutor, tmp_path: Path
) -> None:
    wrapped = CodeExecutorMiddleware(executor)

    assert not wrapped.validate_bash_command(_context("cat ~/.ssh/config", tmp_path)).is_safe


def test_without_a_resolvable_work_directory_the_command_is_judged_from_tmp(
    executor: LocalExecutor, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A foreground shell and a background job both start in /tmp when no work directory resolves, so the path
    verdict places relative words there rather than skipping them."""
    starts: list[Path | None] = []
    real_validate_command = validator.validate_command

    def record_start(
        command: str,
        workspace_path: Path | None = None,
        additional_paths: list[Path] | None = None,
        check_paths: bool = True,
        allowed_hosts: frozenset[str] | None = None,
    ) -> ValidationResult:
        starts.append(workspace_path)
        return real_validate_command(command, workspace_path, additional_paths, check_paths, allowed_hosts)

    monkeypatch.setattr(executor, "_resolve_work_dir", lambda work_dir, workspace_root: None)
    monkeypatch.setattr(validator, "validate_command", record_start)

    executor.validate_bash_command(_context("cat ./README.md", tmp_path))

    assert starts == [Path("/tmp")]
