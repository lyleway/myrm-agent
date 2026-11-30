"""Integration tests: BashExecutor._prepare_execution routes via toolkits code_detector."""

from contextlib import AsyncExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from myrm_agent_harness.agent.meta_tools.bash._executor.context_mixin import BashExecutorContextMixin
from myrm_agent_harness.agent.meta_tools.bash._executor.executor import (
    BashExecutionError,
    BashExecutor,
)
from myrm_agent_harness.agent.skills.mcp.ipc_proxy import CallerScope
from myrm_agent_harness.toolkits.code_execution import MCPConfigItem


@pytest.fixture
def bash_executor() -> BashExecutor:
    mock_code_executor = MagicMock()
    mock_code_executor.config = MagicMock()
    return BashExecutor(mock_code_executor, enable_skill_execution=False)


async def _prepare(bash_executor: BashExecutor, command: str) -> tuple[bool, str, object, str | None]:
    async with AsyncExitStack() as ipc_servers:
        return await bash_executor._prepare_execution(command, CallerScope(session_id="s1"), ipc_servers)


class TestPrepareExecutionPythonRouting:
    async def test_bash_command_stays_bash_mode(self, bash_executor: BashExecutor) -> None:
        use_python, prepared, mcp, _ = await _prepare(bash_executor, "ls -la")
        assert use_python is False
        assert prepared == "ls -la"
        assert mcp is None

    async def test_python_c_extracts_and_enables_python_mode(self, bash_executor: BashExecutor) -> None:
        use_python, prepared, mcp, _ = await _prepare(bash_executor, 'python3 -c "print(1)"')
        assert use_python is True
        assert prepared == "print(1)"
        assert mcp is None
        hint = bash_executor.consume_python_c_transform_hint()
        assert hint is not None
        assert "`python -c` wrapper" in hint

    async def test_a_python_c_command_with_anything_around_it_stays_a_shell_command(
        self, bash_executor: BashExecutor
    ) -> None:
        for command in ('python3 -c "print(1)" && echo done', 'echo PREFIX && python3 -c "print(1)"'):
            use_python, prepared, mcp, _ = await _prepare(bash_executor, command)
            assert use_python is False
            assert prepared == command
            assert mcp is None
            assert bash_executor.consume_python_c_transform_hint() is None

    async def test_a_stdin_heredoc_runs_as_python_without_a_rewrite_hint(self, bash_executor: BashExecutor) -> None:
        use_python, prepared, _, _ = await _prepare(bash_executor, "python3 - <<'EOF'\nprint('python3 -c x')\nEOF")
        assert use_python is True
        assert prepared == "print('python3 -c x')"
        assert bash_executor.consume_python_c_transform_hint() is None

    async def test_a_cat_heredoc_python_file_gets_its_own_rewrite_hint(self, bash_executor: BashExecutor) -> None:
        command = "cat > job.py <<'EOF'\nprint(1)\nEOF\npython3 job.py"
        use_python, prepared, _, _ = await _prepare(bash_executor, command)
        assert use_python is True
        assert prepared == "print(1)"
        hint = bash_executor.consume_python_c_transform_hint()
        assert hint is not None
        assert "cat > file << EOF" in hint

    async def test_multiline_python_enables_python_mode(self, bash_executor: BashExecutor) -> None:
        code = "import os\nimport sys\n\ndef main():\n    pass\nmain()"
        use_python, prepared, _, _ = await _prepare(bash_executor, code)
        assert use_python is True
        assert prepared == code

    async def test_invalid_python_raises_before_executor(self, bash_executor: BashExecutor) -> None:
        with pytest.raises(BashExecutionError) as exc_info:
            await _prepare(bash_executor, 'python3 -c "def broken("')
        assert exc_info.value.phase == "preparation"
        assert exc_info.value.error_hint is not None
        assert "python3 -c command produced invalid Python" in exc_info.value.error_hint

    async def test_a_syntax_error_in_a_heredoc_program_is_not_blamed_on_a_python_c_wrapper(
        self, bash_executor: BashExecutor
    ) -> None:
        command = "python3 - <<'EOF'\nprint('python3 -c')\ndef broken(\nEOF"
        with pytest.raises(BashExecutionError) as exc_info:
            await _prepare(bash_executor, command)
        assert exc_info.value.error_category == "syntax"
        assert exc_info.value.error_hint is not None
        assert exc_info.value.error_hint.startswith("Pre-execution syntax check failed")

    async def test_await_async_python(self, bash_executor: BashExecutor) -> None:
        use_python, prepared, _, _ = await _prepare(bash_executor, "result = await fetch()")
        assert use_python is True
        assert "await" in prepared

    async def test_top_level_await_passes_preflight_syntax_validation(self, bash_executor: BashExecutor) -> None:
        code = "import asyncio\nres = await fetch_something()\nprint(res)"
        use_python, prepared, _, _ = await _prepare(bash_executor, code)
        assert use_python is True
        assert "await" in prepared

    async def test_top_level_async_for_with_future_annotations_passes_preflight(
        self, bash_executor: BashExecutor
    ) -> None:
        code = (
            "from __future__ import annotations\nimport sys\nimport os\nasync for row in async_iter():\n    print(row)"
        )
        use_python, prepared, _, _ = await _prepare(bash_executor, code)
        assert use_python is True
        assert "async for" in prepared

    def test_mcp_timeout_floor_applied(self, bash_executor: BashExecutor) -> None:
        from myrm_agent_harness.agent.meta_tools.bash._executor.constants import MCP_MIN_TIMEOUT

        short_limit_server = MCPConfigItem(name="demo", execute_timeout=10.0)
        assert bash_executor._maybe_extend_timeout_for_mcp([short_limit_server], 30) == MCP_MIN_TIMEOUT
        assert bash_executor._maybe_extend_timeout_for_mcp(None, 600) == 600


class TestProgramBehindCd:
    """The wrapper starts in the workspace root and runs no ``cd``: a program behind one runs there, or is refused."""

    @staticmethod
    def _executor(workspace_path: str | None) -> BashExecutor:
        code_executor = MagicMock()
        code_executor.config = MagicMock()
        code_executor.workspace_path = workspace_path
        return BashExecutor(code_executor, enable_skill_execution=False)

    @pytest.mark.parametrize("target", ["/workspace", "/workspace/", ".", "./", "{root}", "'{root}'", '"{root}"'])
    async def test_a_cd_that_ends_in_the_root_leaves_the_program_to_the_wrapper(
        self, tmp_path: Path, target: str
    ) -> None:
        command = f'cd {target.format(root=tmp_path)} && python3 -c "print(1)"'
        use_python, prepared, _, _ = await _prepare(self._executor(str(tmp_path)), command)
        assert use_python is True
        assert prepared == "print(1)"

    async def test_a_cd_spelled_through_a_symlink_to_the_root_ends_in_the_root(self, tmp_path: Path) -> None:
        root = tmp_path / "root"
        root.mkdir()
        (tmp_path / "link").symlink_to(root)
        use_python, prepared, _, _ = await _prepare(
            self._executor(str(root)), f'cd {tmp_path / "link"} && python3 -c "print(1)"'
        )
        assert use_python is True
        assert prepared == "print(1)"

    @pytest.mark.parametrize(
        "command",
        [
            'cd src && python3 -c "print(1)"',
            "cd src; python3 - <<'PY'\nprint(1)\nPY",
            "cd src\npython3 - <<'PY'\nprint(1)\nPY",
            "cd src && cat > job.py <<'PY'\nprint(1)\nPY\npython3 job.py",
            'cd .. && python3 -c "print(1)"',
            'cd /tmp && python3 -c "print(1)"',
            'cd /workspace/src && python3 -c "print(1)"',
            'cd /workspace && cd src && python3 -c "print(1)"',
            'cd src && cd /workspace && python3 -c "print(1)"',
            'cd link && python3 -c "print(1)"',
            'cd a\x00b && python3 -c "print(1)"',
            'cd \ud800 && python3 -c "print(1)"',
        ],
        ids=[
            "python-c",
            "heredoc",
            "heredoc-after-newline",
            "cat-heredoc",
            "parent",
            "absolute-elsewhere",
            "container-subdirectory",
            "root-then-subdirectory",
            "subdirectory-then-root",
            "symlink-out-of-root",
            "null-byte",
            "lone-surrogate",
        ],
    )
    async def test_a_cd_that_leaves_the_root_refuses_the_program(self, tmp_path: Path, command: str) -> None:
        root = tmp_path / "root"
        (root / "src").mkdir(parents=True)
        (tmp_path / "link").symlink_to(tmp_path)
        (root / "link").symlink_to(tmp_path)
        with pytest.raises(BashExecutionError) as refusal:
            await _prepare(self._executor(str(root)), command)
        assert refusal.value.phase == "preparation"
        assert refusal.value.error_category == "PYTHON_DIRECTORY_UNSUPPORTED"
        message = str(refusal.value)
        assert "the Python wrapper always starts in the workspace root" in message
        assert "os.chdir(" in message
        assert "cd <dir> && python3 <file>.py" in message

    @pytest.mark.parametrize(
        "command",
        [
            "cd src && ls",
            "cd src && python3 job.py",
            'cd src && echo x && python3 -c "print(1)"',
            'cd /workspace || python3 -c "print(1)"',
            'cd ~ && python3 -c "print(1)"',
            'cd src* && python3 -c "print(1)"',
        ],
    )
    async def test_a_command_a_shell_runs_is_not_refused(self, tmp_path: Path, command: str) -> None:
        use_python, prepared, _, _ = await _prepare(self._executor(str(tmp_path)), command)
        assert use_python is False
        assert prepared == command

    async def test_without_a_root_only_the_spellings_that_mean_it_end_in_it(self, tmp_path: Path) -> None:
        executor = self._executor(None)
        for target in ("/workspace", "."):
            use_python, _, _, _ = await _prepare(executor, f'cd {target} && python3 -c "print(1)"')
            assert use_python is True
        with pytest.raises(BashExecutionError):
            await _prepare(executor, f'cd {tmp_path} && python3 -c "print(1)"')

    async def test_the_session_root_stands_in_when_the_executor_is_bound_to_none(self, tmp_path: Path) -> None:
        async with AsyncExitStack() as ipc_servers:
            use_python, _, _, _ = await self._executor(None)._prepare_execution(
                f'cd {tmp_path} && python3 -c "print(1)"',
                CallerScope(session_id="s1", workspace_root=str(tmp_path)),
                ipc_servers,
            )
        assert use_python is True


class TestExecutionWorkspaceRoot:
    """``/workspace`` is the executor's bound root; the session's own directory is the fallback."""

    @staticmethod
    def _root(executor: object, session_root: str | None) -> str | None:
        owner = SimpleNamespace(_executor=executor)
        return BashExecutorContextMixin._execution_workspace_root(owner, session_root)  # type: ignore[arg-type]

    def test_a_bound_executor_wins(self) -> None:
        assert self._root(SimpleNamespace(workspace_path="/bound"), "/session") == "/bound"

    def test_an_executor_without_a_workspace_falls_back_to_the_session_root(self) -> None:
        assert self._root(SimpleNamespace(), "/session") == "/session"
        assert self._root(SimpleNamespace(workspace_path=""), "/session") == "/session"

    def test_no_root_anywhere_is_none(self) -> None:
        assert self._root(SimpleNamespace(), None) is None
