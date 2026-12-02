"""A revert acts on the file a snapshot's path names: the file the file tools opened for that text."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from myrm_agent_harness.agent.meta_tools.file_ops.observers.snapshot_observer import (
    FileSnapshot,
    SnapshotOp,
    SnapshotStore,
)
from myrm_agent_harness.agent.meta_tools.file_ops.revert_service import RevertService, resolve_snapshot_path
from myrm_agent_harness.core.context_vars import workspace_root_var
from myrm_agent_harness.toolkits.code_execution.utils.workspace_path import (
    WorkspacePathResolver,
    WorkspaceResolutionError,
)


@pytest.fixture(autouse=True)
def reset_store() -> Iterator[None]:
    SnapshotStore.reset()
    yield
    SnapshotStore.reset()


@pytest.fixture
def workspace(tmp_path: Path) -> Iterator[Path]:
    """The chat workspace, bound the way the hydrate step of a revert request binds it."""
    root = tmp_path / "chat_workspace"
    root.mkdir()
    token = workspace_root_var.set(str(root))
    yield root
    workspace_root_var.reset(token)


@pytest.fixture
def server_cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The server's working directory: not the workspace, so a path read against it finds the wrong file."""
    cwd = tmp_path / "server_cwd"
    cwd.mkdir()
    monkeypatch.chdir(cwd)
    return cwd


class TestResolveSnapshotPath:
    @pytest.mark.parametrize("typed", ["created.txt", "./created.txt", "sub/dir/created.txt"])
    def test_a_relative_path_names_the_file_below_the_workspace(self, workspace: Path, typed: str) -> None:
        assert resolve_snapshot_path(typed) == workspace / typed

    def test_the_container_alias_is_the_workspace(self, workspace: Path) -> None:
        assert resolve_snapshot_path("/workspace/sub/a.txt") == workspace / "sub" / "a.txt"

    def test_an_absolute_path_is_the_file_itself(self, workspace: Path, tmp_path: Path) -> None:
        elsewhere = tmp_path / "elsewhere" / "a.txt"
        assert resolve_snapshot_path(str(elsewhere)) == elsewhere

    def test_a_home_path_names_the_file_in_the_home_directory(
        self, workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        home = tmp_path / "home"
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.setenv("USERPROFILE", str(home))
        assert resolve_snapshot_path("~/notes.txt") == home / "notes.txt"

    def test_a_path_stays_as_typed_when_no_workspace_can_be_resolved(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def refuse() -> Path:
            raise WorkspaceResolutionError("no workspace", {}, [])

        monkeypatch.setattr(WorkspacePathResolver, "resolve_workspace_root", staticmethod(refuse))

        assert resolve_snapshot_path("a/b.txt") == Path("a/b.txt")
        assert resolve_snapshot_path("/workspace/a.txt") == Path("/workspace/a.txt")


class TestRevertOfAWorkspaceRelativePath:
    """The model types ``created_e2e.txt``, not ``/workspace/created_e2e.txt``; the snapshot keeps what it typed."""

    @pytest.mark.asyncio
    async def test_a_created_file_is_removed_from_the_workspace(self, workspace: Path, server_cwd: Path) -> None:
        created = workspace / "created_e2e.txt"
        created.write_text("created by the turn", encoding="utf-8")
        bystander = server_cwd / "created_e2e.txt"
        bystander.write_text("another file with the same name", encoding="utf-8")
        SnapshotStore.get().record("s1", "m1", FileSnapshot("created_e2e.txt", SnapshotOp.CREATE, None))

        result = await RevertService.revert_message("s1", "m1")

        assert result.reverted_files == ["created_e2e.txt"]
        assert not created.exists()
        assert bystander.read_text(encoding="utf-8") == "another file with the same name"

    @pytest.mark.asyncio
    async def test_a_modified_file_is_restored_in_the_workspace(self, workspace: Path, server_cwd: Path) -> None:
        edited = workspace / "notes" / "todo.md"
        edited.parent.mkdir()
        edited.write_text("after", encoding="utf-8")
        bystander = server_cwd / "notes" / "todo.md"
        bystander.parent.mkdir()
        bystander.write_text("not the agent's file", encoding="utf-8")
        SnapshotStore.get().record("s1", "m1", FileSnapshot("notes/todo.md", SnapshotOp.MODIFY, "before"))

        result = await RevertService.revert_message("s1", "m1")

        assert result.reverted_files == ["notes/todo.md"]
        assert edited.read_text(encoding="utf-8") == "before"
        assert bystander.read_text(encoding="utf-8") == "not the agent's file"
