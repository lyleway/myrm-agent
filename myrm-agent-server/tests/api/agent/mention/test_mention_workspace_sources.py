"""References read from the workspace: text tokens, git diffs, folder trees, workspace files and the codebase overview.

[INPUT]
- app.services.agent.params.mention (POS: mention handlers)
- myrm_agent_harness path security (POS: patched collaborator)

[OUTPUT]
- Branch coverage for the refusal, truncation and read-failure paths of the workspace-backed reference kinds

[POS]
A handler answers with an XML refusal instead of raising; these tests pin each refusal branch of the kinds that read
the user's working tree.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.services.agent.params import mention
from app.services.agent.params.mention.references import codebase as mention_codebase
from app.services.agent.params.mention.references import folder as mention_folder
from app.services.agent.params.mention.references import git as mention_git
from app.services.agent.params.mention.references import workspace_file as mention_workspace_file

_PATH_SECURITY = "myrm_agent_harness.agent.security.path_security"


def test_read_file_lines_returns_the_requested_range(tmp_path: Path) -> None:
    path = tmp_path / "note.txt"
    path.write_text("\n".join(f"line{i}" for i in range(1, 6)), encoding="utf-8")

    assert mention._read_file_lines(str(path), 2, 3).splitlines() == ["line2", "line3"]
    assert mention._read_file_lines(str(path), 4, None).splitlines() == ["line4", "line5"]


@pytest.mark.parametrize(
    ("raw", "expected_type"),
    [
        ("@diff", "git_diff"),
        ("@codebase", "codebase"),
        ("@folder:src", "workspace_folder"),
        ("@url:https://example.com", "url"),
    ],
)
def test_text_reference_kinds_map_to_structured_types(raw: str, expected_type: str) -> None:
    assert mention._text_reference_to_structured(raw).type == expected_type


def test_text_reference_line_range_swaps_reversed_bounds() -> None:
    ref = mention._text_reference_to_structured("app.py:9-4")

    assert (ref.start_line, ref.end_line) == (4, 9)
    assert mention._text_reference_to_structured("app.py:7").start_line == 7


def test_git_staged_diff_non_zero_exit_is_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        mention_git.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=1, stdout="", stderr="boom"),
    )

    assert mention._get_git_staged_diff("/tmp") == ""


@pytest.mark.parametrize(
    "failure",
    [subprocess.TimeoutExpired(cmd="git", timeout=30), FileNotFoundError("no git"), RuntimeError("boom")],
)
def test_git_staged_diff_error_paths_return_empty(monkeypatch: pytest.MonkeyPatch, failure: Exception) -> None:
    def _raise(*args: object, **kwargs: object) -> object:
        raise failure

    monkeypatch.setattr(mention_git.subprocess, "run", _raise)

    assert mention._get_git_staged_diff("/tmp") == ""


def test_folder_tree_returns_empty_for_a_missing_path(tmp_path: Path) -> None:
    assert mention._get_folder_tree(str(tmp_path / "missing"), str(tmp_path)) == ""


def test_folder_tree_truncates_at_the_entry_cap(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("a", encoding="utf-8")
    (tmp_path / "b.txt").write_text("b", encoding="utf-8")
    monkeypatch.setattr(mention_folder, "_FOLDER_TREE_MAX_ENTRIES", 1)

    assert "(truncated)" in mention._get_folder_tree(str(tmp_path), str(tmp_path))


def test_folder_tree_survives_a_walk_failure(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def _raise(*args: object, **kwargs: object) -> object:
        raise OSError("walk boom")

    monkeypatch.setattr(mention_folder.os, "walk", _raise)

    assert mention._get_folder_tree(str(tmp_path), str(tmp_path)) == ""


def test_workspace_file_part_denies_a_sensitive_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(f"{_PATH_SECURITY}.is_sensitive_file", lambda path: True)

    part, consumed = mention._workspace_file_part("/tmp/.env", ".env", None, None, 0)

    assert "access denied" in part
    assert consumed == 0


def test_workspace_file_part_survives_a_missing_size(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    path = tmp_path / "note.txt"
    path.write_text("hi", encoding="utf-8")

    def _raise(path: str) -> int:
        raise OSError("stat boom")

    monkeypatch.setattr(mention_workspace_file.os.path, "getsize", _raise)

    part, consumed = mention._workspace_file_part(str(path), "note.txt", None, None, 0)

    assert "hi" in part
    assert consumed > 0


def test_workspace_file_part_rejects_a_line_range_for_an_office_document(tmp_path: Path) -> None:
    path = tmp_path / "report.docx"
    path.write_bytes(b"x")

    part, consumed = mention._workspace_file_part(str(path), "report.docx", 1, 5, 0)

    assert "line range not supported" in part
    assert consumed == 0


def test_workspace_file_part_reports_a_document_too_large_to_inline(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    path = tmp_path / "report.docx"
    path.write_bytes(b"x")
    monkeypatch.setattr(mention_workspace_file, "_parse_document", lambda path, ext: "ready")
    monkeypatch.setattr(mention_workspace_file, "_can_inline", lambda *args: False)

    part, consumed = mention._workspace_file_part(str(path), "report.docx", None, None, 0)

    assert "Document too large" in part
    assert consumed == 0


def test_workspace_file_part_reports_content_too_large_to_inline(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    path = tmp_path / "note.txt"
    path.write_text("x" * 64, encoding="utf-8")
    monkeypatch.setattr(mention_workspace_file, "_can_inline", lambda *args: False)

    part, consumed = mention._workspace_file_part(str(path), "note.txt", None, None, 0)

    assert "Content too large to inline" in part
    assert consumed == 0


def test_workspace_file_part_reports_a_document_without_text(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    path = tmp_path / "scan.docx"
    path.write_bytes(b"x")
    monkeypatch.setattr(mention_workspace_file, "_parse_document", lambda path, ext: None)

    part, consumed = mention._workspace_file_part(str(path), "scan.docx", None, None, 0)

    assert "No extractable text" in part
    assert consumed == 0


def test_codebase_overview_skips_dotfiles_and_caps_the_scan(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / ".hidden").write_text("x", encoding="utf-8")
    (tmp_path / "a.py").write_text("x", encoding="utf-8")
    (tmp_path / "b.py").write_text("x", encoding="utf-8")
    monkeypatch.setattr(mention_codebase, "_CODEBASE_SCAN_MAX_FILES", 1)

    overview = mention._build_codebase_overview(tmp_path)

    assert "capped at 1 files" in overview
    assert ".hidden" not in overview


@pytest.mark.asyncio
async def test_codebase_overview_part_reports_an_unavailable_workspace() -> None:
    part, consumed = await mention._codebase_overview_part("/nonexistent-workspace", 0)

    assert "Workspace unavailable" in part
    assert consumed == 0


@pytest.mark.asyncio
async def test_codebase_overview_part_reports_a_truncated_overview(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("x", encoding="utf-8")
    monkeypatch.setattr(mention_codebase, "_can_inline", lambda *args: False)

    part, consumed = await mention._codebase_overview_part(str(tmp_path), 0)

    assert "codebase-overview" in part
    assert consumed == 0


def test_workspace_file_part_reports_a_read_failure(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    path = tmp_path / "note.txt"
    path.write_text("hi", encoding="utf-8")

    def _raise(file_path: str, start_line: int | None, end_line: int | None) -> str:
        raise OSError("read boom")

    monkeypatch.setattr(mention_workspace_file, "_read_file_lines", _raise)

    part, consumed = mention._workspace_file_part(str(path), "note.txt", None, None, 0)

    assert 'error="read failed"' in part
    assert consumed == 0


@pytest.mark.asyncio
async def test_folder_tree_truncates_inside_the_directory_walk(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / "one").mkdir()
    (tmp_path / "two").mkdir()
    monkeypatch.setattr(mention_folder, "_FOLDER_TREE_MAX_ENTRIES", 1)

    assert "(truncated)" in mention._get_folder_tree(str(tmp_path), str(tmp_path))
