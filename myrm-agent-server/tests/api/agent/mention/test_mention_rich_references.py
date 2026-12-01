"""Tests for @staged, @diff and @folder: references over real git repositories and temp workspaces."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

from app.services.agent.params.models import MentionReferenceRequest

_STAGED = MentionReferenceRequest(type="git_staged", label="@staged")


def _file(path: str) -> MentionReferenceRequest:
    return MentionReferenceRequest(type="workspace_file", path=path, label=path)


def _folder(path: str = "") -> MentionReferenceRequest:
    """The reference the page sends for ``@folder:<path>``; an empty path is the workspace root."""
    return MentionReferenceRequest(type="workspace_folder", path=path or ".", label=f"@folder:{path}")


class TestRichContextReferences:
    """Tests for @staged and @folder: references."""

    def _make_git_workspace(self, files: dict[str, str]) -> str:
        """Create a temporary git workspace with staged files."""
        import subprocess

        tmpdir = tempfile.mkdtemp()
        subprocess.run(["git", "init"], cwd=tmpdir, check=True, capture_output=True)
        subprocess.run(["git", "config", "user.email", "test@test.com"], cwd=tmpdir, check=True, capture_output=True)
        subprocess.run(["git", "config", "user.name", "Test User"], cwd=tmpdir, check=True, capture_output=True)

        for rel_path, content in files.items():
            abs_path = os.path.join(tmpdir, rel_path)
            os.makedirs(os.path.dirname(abs_path), exist_ok=True)
            with open(abs_path, "w") as f:
                f.write(content)

        return tmpdir

    @pytest.mark.asyncio
    async def test_staged_reference_no_changes(self) -> None:
        from app.services.agent.params.mention import _build_mention_reference_context

        workspace = self._make_git_workspace({"test.txt": "hello"})
        result, warnings, tokens = await _build_mention_reference_context([_STAGED], workspace)

        assert "<mentioned_file" in result
        assert 'path="@staged"' in result
        assert 'type="git-diff"' in result
        assert "No staged changes" in result

    @pytest.mark.asyncio
    async def test_staged_reference_with_changes(self) -> None:
        import subprocess

        from app.services.agent.params.mention import _build_mention_reference_context

        workspace = self._make_git_workspace({"test.txt": "original"})
        subprocess.run(["git", "add", "test.txt"], cwd=workspace, check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "initial"], cwd=workspace, check=True, capture_output=True)

        with open(os.path.join(workspace, "test.txt"), "w") as f:
            f.write("modified")
        subprocess.run(["git", "add", "test.txt"], cwd=workspace, check=True, capture_output=True)

        result, warnings, tokens = await _build_mention_reference_context([_STAGED], workspace)

        assert 'path="@staged"' in result
        assert 'type="git-diff"' in result
        assert "diff --git" in result or "+modified" in result

    @pytest.mark.asyncio
    async def test_folder_reference_empty(self) -> None:
        from app.services.agent.params.mention import _build_mention_reference_context

        workspace = tempfile.mkdtemp()
        result, warnings, tokens = await _build_mention_reference_context([_folder()], workspace)

        assert "<mentioned_file" in result
        assert 'path="@folder:"' in result

    @pytest.mark.asyncio
    async def test_folder_reference_with_files(self) -> None:
        from app.services.agent.params.mention import _build_mention_reference_context

        workspace = tempfile.mkdtemp()
        os.makedirs(os.path.join(workspace, "src"))
        os.makedirs(os.path.join(workspace, "src", "utils"))
        Path(os.path.join(workspace, "src", "main.py")).write_text("print('hello')")
        Path(os.path.join(workspace, "src", "utils", "helper.py")).write_text("def helper(): pass")

        result, warnings, tokens = await _build_mention_reference_context([_folder("src")], workspace)

        assert 'path="@folder:src"' in result
        assert 'type="folder-tree"' in result
        assert "main.py" in result
        assert "utils/" in result
        assert "helper.py" in result

    @pytest.mark.asyncio
    async def test_folder_reference_outside_workspace(self) -> None:
        from app.services.agent.params.mention import _build_mention_reference_context

        workspace = tempfile.mkdtemp()
        result, warnings, tokens = await _build_mention_reference_context([_folder("../../etc")], workspace)

        assert 'error="path outside workspace"' in result

    @pytest.mark.asyncio
    async def test_folder_reference_filters_excluded_dirs(self) -> None:
        from app.services.agent.params.mention import _build_mention_reference_context

        workspace = tempfile.mkdtemp()
        os.makedirs(os.path.join(workspace, ".git"))
        os.makedirs(os.path.join(workspace, "node_modules"))
        os.makedirs(os.path.join(workspace, "src"))
        Path(os.path.join(workspace, ".git", "config")).write_text("git config")
        Path(os.path.join(workspace, "node_modules", "package.json")).write_text("{}")
        Path(os.path.join(workspace, "src", "main.py")).write_text("code")

        result, warnings, tokens = await _build_mention_reference_context([_folder()], workspace)

        assert "main.py" in result
        assert ".git" not in result
        assert "node_modules" not in result

    @pytest.mark.asyncio
    async def test_mixed_references(self) -> None:
        from app.services.agent.params.mention import _build_mention_reference_context

        workspace = self._make_git_workspace({"test.txt": "hello", "data.md": "# Data"})

        result, warnings, tokens = await _build_mention_reference_context([_STAGED, _file("test.txt"), _folder()], workspace)

        assert 'path="@staged"' in result
        assert 'path="test.txt"' in result
        assert 'path="@folder:"' in result
        assert "hello" in result
