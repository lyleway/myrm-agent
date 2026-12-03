"""The admission rules both snapshot stores share: which workspaces are refused, which directories are walked.

A snapshot is a full copy of the workspace. Copying the root or the home directory would carry every file of the
machine or the user into snapshot storage, and answering for a workspace that is not there with the id of a snapshot
that was never written would hand every restore a point it cannot go back to. Each rule is also held against both
stores, so that a workspace one store refuses is not one the other store takes.
"""

from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from myrm_agent_harness.agent.file_snapshot import FileSnapshotProtocol, workspace_admission
from myrm_agent_harness.agent.file_snapshot.local_store import LocalFileSnapshotStore
from myrm_agent_harness.agent.file_snapshot.shadow_git_store import ShadowGitSnapshotStore
from myrm_agent_harness.agent.file_snapshot.types import SnapshotTrigger
from myrm_agent_harness.agent.file_snapshot.workspace_admission import (
    EXCLUDED_DIRS,
    RefusalReason,
    WorkspaceRefusedError,
    require_within_file_limit,
    resolve_workspace,
    too_many_files,
    walk_admitted,
)


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "workspace"
    (ws / "docs").mkdir(parents=True)
    (ws / "main.py").write_text("print('main')\n")
    (ws / "docs" / "readme.txt").write_text("readme content\n")
    return ws


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A home directory holding a file, so a snapshot of it that went through would copy something."""
    home_dir = tmp_path / "home"
    home_dir.mkdir()
    (home_dir / "notes.txt").write_text("private\n")
    monkeypatch.setenv("HOME", str(home_dir))
    return home_dir


@pytest.fixture(params=["file-copy store", "shadow git store"])
def stores(request: pytest.FixtureRequest, tmp_path: Path) -> tuple[FileSnapshotProtocol, Path]:
    """A store and the directory it writes into, for each kind of store."""
    if request.param == "file-copy store":
        return LocalFileSnapshotStore(storage_path=tmp_path / "local_snapshots"), tmp_path / "local_snapshots"
    if shutil.which("git") is None:
        pytest.skip("git not found")
    return ShadowGitSnapshotStore(store_path=tmp_path / "git_snapshots"), tmp_path / "git_snapshots"


def _nothing_written(storage: Path) -> bool:
    return not storage.exists() or not any(storage.iterdir())


# ------------------------------------------------------------------
# resolve_workspace
# ------------------------------------------------------------------


def test_a_workspace_resolves_to_its_directory(workspace: Path) -> None:
    assert resolve_workspace(str(workspace / "docs" / "..")) == workspace.resolve()


@pytest.mark.parametrize("name", ["gone", "main.py"], ids=["missing", "a file"])
def test_a_path_that_is_no_directory_is_refused(workspace: Path, name: str) -> None:
    with pytest.raises(WorkspaceRefusedError, match="does not exist") as refused:
        resolve_workspace(str(workspace / name))

    assert refused.value.reason is RefusalReason.MISSING


def test_the_filesystem_root_is_refused(tmp_path: Path) -> None:
    with pytest.raises(WorkspaceRefusedError, match="root or home") as refused:
        resolve_workspace(tmp_path.anchor)

    assert refused.value.reason is RefusalReason.ROOT_OR_HOME


def test_the_home_directory_is_refused_under_any_spelling(home: Path) -> None:
    for spelling in (str(home), "~", str(home / "..") + "/" + home.name):
        with pytest.raises(WorkspaceRefusedError, match="root or home") as refused:
            resolve_workspace(spelling)

        assert refused.value.reason is RefusalReason.ROOT_OR_HOME


def test_a_directory_inside_the_home_directory_is_admitted(home: Path) -> None:
    project = home / "project"
    project.mkdir()

    assert resolve_workspace(str(project)) == project.resolve()


def test_a_user_without_a_home_directory_still_gets_snapshots(workspace: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def no_home(cls: type[Path]) -> Path:
        raise RuntimeError("Could not determine home directory.")

    monkeypatch.setattr(Path, "home", classmethod(no_home))

    assert resolve_workspace(str(workspace)) == workspace.resolve()


def test_a_refusal_is_a_value_error_with_a_stable_code() -> None:
    refused = too_many_files(7)

    assert isinstance(refused, ValueError)
    assert refused.reason is RefusalReason.TOO_MANY_FILES
    assert str(refused) == "Workspace exceeds file count limit (7)"


def test_the_codes_an_api_reports_do_not_change() -> None:
    assert {reason.value for reason in RefusalReason} == {
        "workspace_missing",
        "workspace_root_or_home",
        "workspace_too_many_files",
    }


# ------------------------------------------------------------------
# walk_admitted / require_within_file_limit
# ------------------------------------------------------------------


def _write(root: Path, *relative: str) -> None:
    for name in relative:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text("x")


def test_the_walk_yields_every_directory_outside_the_excluded_ones(tmp_path: Path) -> None:
    _write(tmp_path, "a.txt", "sub/b.txt", "sub/deeper/c.txt", ".github/ci.yml")
    _write(tmp_path, "node_modules/x.js", "sub/node_modules/y.js", "sub/.idea/z.xml", "target/classes/Main.class")

    walked = [(Path(root).relative_to(tmp_path).as_posix(), sorted(files)) for root, files in walk_admitted(tmp_path)]

    assert walked[0] == (".", ["a.txt"]), "a parent comes before its children"
    assert sorted(walked) == [
        (".", ["a.txt"]),
        (".github", ["ci.yml"]),
        ("sub", ["b.txt"]),
        ("sub/deeper", ["c.txt"]),
    ]


@pytest.mark.skipif(sys.platform == "win32", reason="symbolic links need privileges on Windows")
def test_a_link_to_a_directory_is_never_entered_and_is_no_file(tmp_path: Path) -> None:
    _write(tmp_path, "real/f.txt")
    os.symlink(tmp_path / "real", tmp_path / "link")

    walked = {Path(root).relative_to(tmp_path).as_posix(): sorted(files) for root, files in walk_admitted(tmp_path)}

    assert walked == {".": [], "real": ["f.txt"]}


def test_a_workspace_at_the_file_limit_is_admitted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _write(tmp_path, "a.txt", "sub/b.txt")
    monkeypatch.setattr(workspace_admission, "MAX_FILE_COUNT", 2)

    require_within_file_limit(tmp_path)


def test_a_workspace_beyond_the_file_limit_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _write(tmp_path, "a.txt", "sub/b.txt", "sub/c.txt")
    monkeypatch.setattr(workspace_admission, "MAX_FILE_COUNT", 2)

    with pytest.raises(WorkspaceRefusedError, match=r"exceeds file count limit \(2\)") as refused:
        require_within_file_limit(tmp_path)

    assert refused.value.reason is RefusalReason.TOO_MANY_FILES


def test_the_file_limit_counts_only_files_outside_the_excluded_directories(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(tmp_path, "kept.txt")
    for name in sorted(EXCLUDED_DIRS):
        _write(tmp_path, f"{name}/a.bin", f"{name}/b.bin", f"sub/{name}/c.bin")
    monkeypatch.setattr(workspace_admission, "MAX_FILE_COUNT", 1)

    require_within_file_limit(tmp_path)


def test_a_workspace_beyond_the_limit_is_not_walked_to_its_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for directory in ("a", "b", "c"):
        _write(tmp_path, f"{directory}/file.txt")
    monkeypatch.setattr(workspace_admission, "MAX_FILE_COUNT", 1)
    walked: list[str] = []
    real_walk = os.walk

    def recording_walk(top: Path) -> Iterator[tuple[str, list[str], list[str]]]:
        for entry in real_walk(top):
            walked.append(entry[0])
            yield entry

    monkeypatch.setattr(os, "walk", recording_walk)

    with pytest.raises(WorkspaceRefusedError):
        require_within_file_limit(tmp_path)

    assert len(walked) == 3, "the root and the two directories that held the files up to the limit"


# ------------------------------------------------------------------
# both stores
# ------------------------------------------------------------------


async def test_both_stores_refuse_a_missing_workspace_and_write_nothing(
    stores: tuple[FileSnapshotProtocol, Path], tmp_path: Path
) -> None:
    store, storage = stores

    with pytest.raises(WorkspaceRefusedError) as refused:
        await store.take_snapshot(str(tmp_path / "gone"), SnapshotTrigger.MANUAL, "test")

    assert refused.value.reason is RefusalReason.MISSING
    assert _nothing_written(storage)


async def test_both_stores_refuse_the_home_directory_and_write_nothing(
    stores: tuple[FileSnapshotProtocol, Path], home: Path
) -> None:
    store, storage = stores

    with pytest.raises(WorkspaceRefusedError) as refused:
        await store.take_snapshot("~", SnapshotTrigger.MANUAL, "test")

    assert refused.value.reason is RefusalReason.ROOT_OR_HOME
    assert _nothing_written(storage)


async def test_both_stores_refuse_the_filesystem_root_and_write_nothing(
    stores: tuple[FileSnapshotProtocol, Path], tmp_path: Path
) -> None:
    store, storage = stores

    with pytest.raises(WorkspaceRefusedError) as refused:
        await store.take_snapshot(tmp_path.anchor, SnapshotTrigger.MANUAL, "test")

    assert refused.value.reason is RefusalReason.ROOT_OR_HOME
    assert _nothing_written(storage)


async def test_both_stores_count_the_same_files_against_one_limit(
    stores: tuple[FileSnapshotProtocol, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Directories no snapshot walks into do not count in either store; every other file does, dot-directories too."""
    store, _storage = stores
    ws = tmp_path / "counted"
    _write(ws, "main.py", "docs/readme.txt", ".github/ci.yml")
    for name in ("target", "dist", "build", "out", "env", ".idea", ".vscode", "node_modules"):
        for index in range(10):
            _write(ws, f"{name}/generated_{index}.txt")
    monkeypatch.setattr(workspace_admission, "MAX_FILE_COUNT", 3)

    await store.take_snapshot(str(ws), SnapshotTrigger.MANUAL, "at the limit")
    _write(ws, "docs/one_more.txt")

    with pytest.raises(WorkspaceRefusedError) as refused:
        await store.take_snapshot(str(ws), SnapshotTrigger.MANUAL, "past the limit")

    assert refused.value.reason is RefusalReason.TOO_MANY_FILES
    assert str(refused.value) == "Workspace exceeds file count limit (3)"
    assert len(await store.list_snapshots(str(ws))) == 1, "the refusal took no snapshot"
