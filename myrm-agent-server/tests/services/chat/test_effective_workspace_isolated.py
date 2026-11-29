"""``resolve_effective_chat_workspace`` puts a chat in its own isolated copy before the folder that copy was cut from.

[INPUT]
- app.services.chat.effective_workspace::resolve_effective_chat_workspace (POS: the resolver under test)
- app.services.workspace.session_worktree.paths (POS: where the copies of a chat live)

[OUTPUT]
- Coverage that a chat whose working directory is one of its copies works there even when a project is bound (the
  copy is the chat's answer to the project folder), that a folder outside the copies resolves as before, and that a copy
  the bind gate refuses is skipped like any other stored folder

[POS]
A project-bound chat is resolved to the project's folder, so without this rule an isolated chat would be pointed at its copy
and still run in the project's folder.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.database.dto import ChatDTO
from app.services.chat import effective_workspace
from app.services.chat.effective_workspace import resolve_effective_chat_workspace
from app.services.workspace.session_worktree.paths import worktrees_root
from tests.support.session_worktree_fixtures import home

__all__ = ["home"]

_GET_PROJECT_TARGET = "app.services.project.project_service.ProjectService.get_project"


def _chat(workspace_dir: str | None, project_id: str | None = None) -> ChatDTO:
    now = datetime.now(UTC)
    return ChatDTO(id="c1", workspace_dir=workspace_dir, project_id=project_id, created_at=now, updated_at=now)


@pytest.fixture
def copy_dir(home: Path) -> Path:
    path = worktrees_root() / "c1" / "app-12345678"
    path.mkdir(parents=True)
    return path


@pytest.fixture
def project_dir(tmp_path: Path) -> Path:
    path = tmp_path / "project"
    path.mkdir()
    return path


async def test_a_chat_in_its_copy_works_there_even_though_a_project_is_bound(copy_dir: Path, project_dir: Path) -> None:
    with patch(_GET_PROJECT_TARGET, AsyncMock(return_value=SimpleNamespace(workspace_path=str(project_dir)))):
        resolved = await resolve_effective_chat_workspace(_chat(str(copy_dir), project_id="p1"), jit_fallback=False)

    assert resolved == str(copy_dir)


async def test_a_subfolder_of_the_copy_is_the_working_directory_too(copy_dir: Path, project_dir: Path) -> None:
    (copy_dir / "packages").mkdir()
    with patch(_GET_PROJECT_TARGET, AsyncMock(return_value=SimpleNamespace(workspace_path=str(project_dir)))):
        resolved = await resolve_effective_chat_workspace(_chat(str(copy_dir / "packages"), project_id="p1"), jit_fallback=False)

    assert resolved == str(copy_dir / "packages")


async def test_without_a_copy_the_project_folder_still_comes_before_the_chats_own(tmp_path: Path, project_dir: Path) -> None:
    own = tmp_path / "own"
    own.mkdir()
    with patch(_GET_PROJECT_TARGET, AsyncMock(return_value=SimpleNamespace(workspace_path=str(project_dir)))):
        resolved = await resolve_effective_chat_workspace(_chat(str(own), project_id="p1"), jit_fallback=False)

    assert resolved == str(project_dir)


async def test_a_chat_without_a_project_resolves_to_its_own_folder_as_before(tmp_path: Path, home: Path) -> None:
    assert await resolve_effective_chat_workspace(_chat(str(tmp_path)), jit_fallback=False) == str(tmp_path)


async def test_a_copy_the_bind_gate_refuses_is_skipped_like_any_stored_folder(
    copy_dir: Path, project_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(effective_workspace, "is_workspace_root_grantable", lambda path: path != str(copy_dir))
    with patch(_GET_PROJECT_TARGET, AsyncMock(return_value=SimpleNamespace(workspace_path=str(project_dir)))):
        resolved = await resolve_effective_chat_workspace(_chat(str(copy_dir), project_id="p1"), jit_fallback=False)

    assert resolved == str(project_dir)


async def test_a_path_that_only_looks_like_a_copy_is_not_one(home: Path, project_dir: Path, tmp_path: Path) -> None:
    lookalike = tmp_path / "session-worktrees" / "c1" / "app-12345678"
    lookalike.mkdir(parents=True)
    with patch(_GET_PROJECT_TARGET, AsyncMock(return_value=SimpleNamespace(workspace_path=str(project_dir)))):
        resolved = await resolve_effective_chat_workspace(_chat(str(lookalike), project_id="p1"), jit_fallback=False)

    assert resolved == str(project_dir)
