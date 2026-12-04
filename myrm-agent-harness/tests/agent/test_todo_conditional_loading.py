"""Tests for todo_write conditional registration."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langchain_core.tools import BaseTool

from myrm_agent_harness.agent.meta_tools.mount_policy import FileAccessMode
from myrm_agent_harness.agent.meta_tools.progress.storage import todos_path
from myrm_agent_harness.agent.middlewares._session_context import set_is_subagent
from myrm_agent_harness.agent.skill_agent import SkillAgent
from myrm_agent_harness.agent.skill_agent.tools import SkillAgentToolsMixin
from myrm_agent_harness.backends.skills.types import SkillMetadata


class _TodoHarness(SkillAgentToolsMixin):
    """Minimal harness exposing todo conditional helpers."""

    def __init__(
        self,
        *,
        storage_backend: object | None,
        enable_planning: bool = False,
        task_workspace_root: str | None = None,
        user_tools: list[BaseTool] | None = None,
    ) -> None:
        self.storage_backend = storage_backend
        self._enable_planning = enable_planning
        self._task_workspace_root = task_workspace_root
        self.user_tools = user_tools or []
        self.config = MagicMock()
        self.llm = MagicMock()


def _sample_skill() -> SkillMetadata:
    return SkillMetadata(
        name="demo",
        description="demo skill",
        model_invocable=True,
        available=True,
    )


def test_should_load_todo_when_planning_enabled() -> None:
    harness = _TodoHarness(storage_backend=MagicMock(), enable_planning=True)
    assert harness._should_load_todo_write_tool() is True


def test_should_load_todo_when_workspace_has_todos() -> None:
    harness = _TodoHarness(storage_backend=MagicMock(), enable_planning=False)
    with patch.object(harness, "_workspace_has_todos", return_value=True):
        assert harness._should_load_todo_write_tool() is True


def test_should_skip_todo_when_disabled_and_no_todos() -> None:
    harness = _TodoHarness(storage_backend=MagicMock(), enable_planning=False)
    with patch.object(harness, "_workspace_has_todos", return_value=False):
        assert harness._should_load_todo_write_tool() is False


def test_create_todo_write_skipped_without_planning_or_existing_todos() -> None:
    harness = _TodoHarness(storage_backend=MagicMock(), enable_planning=False)
    with patch.object(harness, "_workspace_has_todos", return_value=False):
        result = harness._create_todo_write_tool()
    assert result is None


def test_create_todo_write_created_when_planning_enabled() -> None:
    harness = _TodoHarness(storage_backend=MagicMock(), enable_planning=True)
    mock_tool = MagicMock(name="todo_write")
    with patch(
        "myrm_agent_harness.agent.meta_tools.progress.todo_write_tool.create_todo_write_tool",
        return_value=mock_tool,
    ) as mock_create:
        result = harness._create_todo_write_tool()
    assert result is mock_tool
    mock_create.assert_called_once()


def test_create_todo_write_skips_when_user_provided_override() -> None:
    user_tool = MagicMock()
    user_tool.name = "todo_write"
    harness = _TodoHarness(
        storage_backend=MagicMock(),
        enable_planning=True,
        user_tools=[user_tool],
    )
    with patch(
        "myrm_agent_harness.agent.meta_tools.progress.todo_write_tool.create_todo_write_tool",
    ) as mock_create:
        result = harness._create_todo_write_tool()
    assert result is None
    mock_create.assert_not_called()


def test_create_todo_write_returns_none_on_factory_exception() -> None:
    harness = _TodoHarness(storage_backend=MagicMock(), enable_planning=True)
    with patch(
        "myrm_agent_harness.agent.meta_tools.progress.todo_write_tool.create_todo_write_tool",
        side_effect=RuntimeError("factory failed"),
    ):
        result = harness._create_todo_write_tool()
    assert result is None


def test_workspace_has_todos_returns_false_without_a_workspace() -> None:
    harness = _TodoHarness(storage_backend=None, enable_planning=False)
    with patch.object(harness, "_resolve_task_workspace_root", return_value=None):
        assert harness._workspace_has_todos() is False


def test_resolve_task_workspace_root_prefers_live_session_context() -> None:
    harness = _TodoHarness(storage_backend=MagicMock(), task_workspace_root="/bound/path")
    with patch(
        "myrm_agent_harness.agent.middlewares._session_context.get_workspace_root",
        return_value="/live/session",
    ):
        assert harness._resolve_task_workspace_root() == "/live/session"


def test_resolve_task_workspace_root_falls_back_to_bound_root() -> None:
    harness = _TodoHarness(storage_backend=MagicMock(), task_workspace_root="  /bound/path  ")
    with patch(
        "myrm_agent_harness.agent.middlewares._session_context.get_workspace_root",
        return_value=None,
    ):
        assert harness._resolve_task_workspace_root() == "/bound/path"


def test_workspace_has_todos_detects_a_chats_list_in_the_workspace(tmp_path: Path) -> None:
    workspace = tmp_path / "chat_resume"
    todos_file = todos_path(str(workspace), "earlier_chat")
    todos_file.parent.mkdir(parents=True)
    todos_file.write_text(
        '{"goal":"g","todos":[{"id":"1","content":"step","status":"pending"}]}',
        encoding="utf-8",
    )
    harness = _TodoHarness(
        storage_backend=None,
        enable_planning=False,
        task_workspace_root=str(workspace),
    )
    assert harness._workspace_has_todos() is True
    assert harness._should_load_todo_write_tool() is True


def test_workspace_without_a_todo_list_does_not_load_todo_write(tmp_path: Path) -> None:
    harness = _TodoHarness(storage_backend=None, enable_planning=False, task_workspace_root=str(tmp_path))
    assert harness._workspace_has_todos() is False
    assert harness._should_load_todo_write_tool() is False


@pytest.mark.asyncio
async def test_build_tools_excludes_todo_when_planning_disabled() -> None:
    mock_llm = AsyncMock()
    storage = MagicMock()

    async def mock_exists(_path: str) -> bool:
        return False

    storage.exists = mock_exists

    agent = SkillAgent(
        llm=mock_llm,
        storage_backend=storage,
        enable_planning=False,
        file_access_mode=FileAccessMode.NONE,
        enable_shell_tools=False,
    )
    agent.skill_backend = AsyncMock()
    agent.skill_backend.list_skills.return_value = [_sample_skill()]

    tools = await agent._build_tools()
    tool_names = [t.name for t in tools]
    assert "todo_write" not in tool_names


@contextmanager
def _delegated_child() -> Iterator[None]:
    """Run the body the way a delegated child runs: the executor marks the task before the child starts."""
    set_is_subagent(True)
    try:
        yield
    finally:
        set_is_subagent(False)


def test_delegated_child_does_not_resume_the_delegators_todos() -> None:
    harness = _TodoHarness(storage_backend=MagicMock(), enable_planning=False)
    has_todos = MagicMock(return_value=True)
    with patch.object(harness, "_workspace_has_todos", new=has_todos), _delegated_child():
        assert harness._should_load_todo_write_tool() is False
    has_todos.assert_not_called()


def test_delegated_child_with_planning_still_loads_todo_write() -> None:
    harness = _TodoHarness(storage_backend=MagicMock(), enable_planning=True)
    with _delegated_child():
        assert harness._should_load_todo_write_tool() is True
