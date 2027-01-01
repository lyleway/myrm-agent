"""Shared helpers for kanban completion-verifier API tests.

[INPUT]
- myrm_agent_harness.toolkits.kanban.types::KanbanTask, TaskStatus (POS: task entity under test)
- unittest.mock (POS: AsyncMock / MagicMock LLM doubles)

[OUTPUT]
- make_task, mock_platform_llm, init_git_repo, UNSET sentinel

[POS]
tests/api/kanban/_kanban_verifier_support.py — fixture-free helpers shared by strict verifier tests.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

from myrm_agent_harness.toolkits.kanban.types import KanbanTask, TaskStatus

UNSET = object()

INVALID_CRITERIA_VALUES: tuple[object, ...] = (
    "",
    "   \n\t  ",
    [],
    [{"type": "unknown", "command": "echo hi"}],
    [{"type": "shell", "command": ""}],
    [{"type": "shell", "command": "   "}],
    [{"type": "semantic", "criteria": ""}],
    [{"type": "shell", "command": "echo ok", "timeout_seconds": "not_a_number"}],
    [{"type": "shell", "command": "echo ok", "timeout_seconds": True}],
    [{"type": "semantic", "criteria": "ok", "extra": "bad"}],
    [
        {"type": "shell", "command": "ls"},
        {"type": "invalid"},
        42,
        {"type": "semantic", "criteria": "ok"},
        {"type": "shell", "command": "  "},
    ],
)


def make_task(
    criteria: object = UNSET,
    *,
    title: str = "Test task",
    description: str = "",
    workspace_path: str | None = None,
    branch: str | None = None,
    external_agent: str | None = None,
    task_id: str = "test123",
) -> KanbanTask:
    metadata: dict[str, object] = {}
    if criteria is not UNSET:
        metadata["completion_criteria"] = criteria
    return KanbanTask(
        task_id=task_id,
        board_id="board1",
        title=title,
        description=description,
        status=TaskStatus.RUNNING,
        workspace_path=workspace_path,
        branch=branch,
        external_agent=external_agent,
        metadata=metadata,
    )


def mock_platform_llm(content: str) -> MagicMock:
    llm = MagicMock()
    response = MagicMock()
    response.content = content
    llm.ainvoke = AsyncMock(return_value=response)
    return llm


def init_git_repo(tmp_path: Path) -> tuple[Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.com",
    }
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True, env=env)
    (repo / "a.txt").write_text("x", encoding="utf-8")
    subprocess.run(["git", "add", "a.txt"], cwd=repo, check=True, env=env)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True, env=env)
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True, env=env).strip()
    return repo, head
