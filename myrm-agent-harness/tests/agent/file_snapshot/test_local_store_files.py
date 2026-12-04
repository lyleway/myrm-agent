"""The file-copy store's blocking helpers: what a snapshot holds, whether the tree changed, what differs, the copy back.

A snapshot is taken at the start of every turn, so "unchanged" has to be a decision the store can trust: a stale
yes hides a change from every restore point, a stale no only costs one more copy. The doubt window, the file set
and the size, mtime and ctime of each file therefore all have to match before a scan counts as the stored tree.
"""

from __future__ import annotations

import errno
import os
import stat
import sys
from pathlib import Path

import pytest

from myrm_agent_harness.agent.file_snapshot.local_store_files import (
    FileState,
    RecordedFile,
    changes_since,
    copy_back,
    copy_in,
    scan_workspace,
    unchanged_since,
)
from myrm_agent_harness.agent.file_snapshot.workspace_admission import MAX_FILE_SIZE

_CREATED_AT = 1_000_000.0
_LONG_BEFORE = _CREATED_AT - 3600
_CTIME_NS = 1_700_000_000_000_000_000
_MANIFEST_FILE = {"size": 4, "mtime": _LONG_BEFORE, "ctime_ns": _CTIME_NS}


def _manifest(files: dict[str, dict[str, float]] | None = None, created_at: object = _CREATED_AT) -> dict[str, object]:
    return {"created_at": created_at, "files": {"a.txt": dict(_MANIFEST_FILE)} if files is None else files}


def _scan(**overrides: FileState) -> dict[str, FileState]:
    return {"a.txt": FileState(4, _LONG_BEFORE, _CTIME_NS)} | overrides


def test_a_scan_that_equals_the_manifest_is_unchanged() -> None:
    assert unchanged_since(_scan(), _manifest())


@pytest.mark.parametrize(
    ("current", "why"),
    [
        (_scan(**{"b.txt": FileState(1, _LONG_BEFORE, _CTIME_NS)}), "a file was added"),
        ({}, "a file was removed"),
        (_scan(**{"a.txt": FileState(5, _LONG_BEFORE, _CTIME_NS)}), "the size differs"),
        (_scan(**{"a.txt": FileState(4, _LONG_BEFORE + 1, _CTIME_NS)}), "the mtime differs"),
        (_scan(**{"a.txt": FileState(4, _LONG_BEFORE, _CTIME_NS + 1)}), "only the ctime differs"),
    ],
)
def test_any_difference_from_the_manifest_is_a_change(current: dict[str, FileState], why: str) -> None:
    assert not unchanged_since(current, _manifest()), why


@pytest.mark.parametrize("age_s", [0.0, 1.0, 1.99, -5.0])
def test_a_file_written_near_the_snapshot_is_never_trusted(age_s: float) -> None:
    """An equal timestamp proves nothing for a file written within the clock's granularity of the snapshot."""
    near = _CREATED_AT - age_s
    manifest = _manifest({"a.txt": {"size": 4, "mtime": near, "ctime_ns": _CTIME_NS}})

    assert not unchanged_since({"a.txt": FileState(4, near, _CTIME_NS)}, manifest)


def test_a_file_written_just_outside_the_doubt_window_is_trusted() -> None:
    outside = _CREATED_AT - 2.5
    manifest = _manifest({"a.txt": {"size": 4, "mtime": outside, "ctime_ns": _CTIME_NS}})

    assert unchanged_since({"a.txt": FileState(4, outside, _CTIME_NS)}, manifest)


@pytest.mark.parametrize(
    "manifest",
    [
        {},
        {"created_at": _CREATED_AT},
        {"files": {"a.txt": dict(_MANIFEST_FILE)}},
        {"created_at": "yesterday", "files": {"a.txt": dict(_MANIFEST_FILE)}},
        {"created_at": _CREATED_AT, "files": ["a.txt"]},
        {"created_at": _CREATED_AT, "files": {"a.txt": "4 bytes"}},
        {"created_at": _CREATED_AT, "files": {"a.txt": {"size": 4, "mtime": _LONG_BEFORE}}},
    ],
)
def test_a_manifest_that_cannot_be_read_is_never_trusted(manifest: dict[str, object]) -> None:
    """The last manifest recorded no ctime: it cannot vouch for a tree, so the tree is copied once more."""
    assert not unchanged_since(_scan(), manifest)


def test_a_scan_holds_what_a_snapshot_holds(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("print(1)\n")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "pkg.js").write_text("x")
    (tmp_path / ".env").write_text("TOKEN=real\n")
    (tmp_path / "huge.bin").write_bytes(b"\0" * (MAX_FILE_SIZE + 1))

    assert set(scan_workspace(tmp_path)) == {os.path.join("src", "app.py")}


def test_a_scan_records_the_size_mtime_and_ctime_of_each_file(tmp_path: Path) -> None:
    target = tmp_path / "a.txt"
    target.write_text("four")
    os.utime(target, (_LONG_BEFORE, _LONG_BEFORE))

    assert scan_workspace(tmp_path) == {"a.txt": FileState(4, _LONG_BEFORE, target.stat().st_ctime_ns)}


def test_a_file_above_the_size_limit_never_reads_as_added(tmp_path: Path) -> None:
    """A snapshot cannot hold it, so no diff against any snapshot can call it new."""
    (tmp_path / "huge.bin").write_bytes(b"\0" * (MAX_FILE_SIZE + 1))
    (tmp_path / "new.txt").write_text("new")

    changes = changes_since(tmp_path, {})

    assert [(c.path, c.change_type) for c in changes] == [("new.txt", "added")]


def test_changes_since_names_deleted_modified_and_added_files(tmp_path: Path) -> None:
    """The mtime alone decides: kept.txt records a ctime that is not its own, as after a restore, and is not modified."""
    kept = tmp_path / "kept.txt"
    kept.write_text("same")
    os.utime(kept, (_LONG_BEFORE, _LONG_BEFORE))
    (tmp_path / "edited.txt").write_text("edited")
    (tmp_path / "added.txt").write_text("added")
    recorded: dict[str, RecordedFile] = {
        "kept.txt": {"size": 4, "mtime": _LONG_BEFORE, "ctime_ns": _CTIME_NS},
        "edited.txt": {"size": 6, "mtime": _LONG_BEFORE, "ctime_ns": _CTIME_NS},
        "gone.txt": {"size": 3, "mtime": _LONG_BEFORE, "ctime_ns": _CTIME_NS},
    }

    changes = changes_since(tmp_path, recorded)

    assert sorted((c.path, c.change_type) for c in changes) == [
        ("added.txt", "added"),
        ("edited.txt", "modified"),
        ("gone.txt", "deleted"),
    ]


def test_copy_back_puts_the_snapshot_files_over_the_workspace_and_counts_them(tmp_path: Path) -> None:
    files_dir = tmp_path / "snapshot_files"
    (files_dir / "src").mkdir(parents=True)
    (files_dir / "src" / "app.py").write_text("old app\n")
    (files_dir / "top.txt").write_text("old top\n")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "top.txt").write_text("edited\n")

    assert copy_back(files_dir, str(workspace), ["src/app.py", "top.txt"]) == (2, None)

    assert (workspace / "src" / "app.py").read_text() == "old app\n", (
        "the directory the file lived in was not recreated"
    )
    assert (workspace / "top.txt").read_text() == "old top\n"


def test_copy_back_skips_a_file_the_snapshot_no_longer_holds(tmp_path: Path) -> None:
    files_dir = tmp_path / "snapshot_files"
    files_dir.mkdir()
    (files_dir / "kept.txt").write_text("kept")
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    assert copy_back(files_dir, str(workspace), ["gone.txt", "kept.txt"]) == (1, None)

    assert not (workspace / "gone.txt").exists()


def test_copy_back_stops_at_a_directory_standing_where_a_file_is_restored(tmp_path: Path) -> None:
    """The file must not land inside the directory and count as restored; the restore reports how far it got."""
    files_dir = tmp_path / "snapshot_files"
    files_dir.mkdir()
    for name in ("a.txt", "b.txt", "c.txt"):
        (files_dir / name).write_text(name)
    workspace = tmp_path / "workspace"
    (workspace / "b.txt").mkdir(parents=True)

    restored, error = copy_back(files_dir, str(workspace), ["a.txt", "b.txt", "c.txt"])

    assert restored == 1
    assert error is not None
    assert "b.txt" in error, "the error does not say which path could not be restored"
    assert (workspace / "a.txt").read_text() == "a.txt"
    assert list((workspace / "b.txt").iterdir()) == [], "the file was put inside the directory"
    assert not (workspace / "c.txt").exists(), "the copy went on past the file that failed"


def test_copy_back_breaks_a_hard_link_instead_of_writing_through_it(tmp_path: Path) -> None:
    """A hard link is one file under two names: writing it in place would change the other name as well."""
    files_dir = tmp_path / "snapshot_files"
    files_dir.mkdir()
    (files_dir / "main.py").write_text("recorded\n")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    elsewhere = tmp_path / "elsewhere.txt"
    elsewhere.write_text("not the workspace's\n")
    try:
        os.link(elsewhere, workspace / "main.py")
    except (OSError, NotImplementedError):
        pytest.skip("hard links are not available")

    assert copy_back(files_dir, str(workspace), ["main.py"]) == (1, None)

    assert (workspace / "main.py").read_text() == "recorded\n"
    assert elsewhere.read_text() == "not the workspace's\n"


def test_copy_back_replaces_a_read_only_file(tmp_path: Path) -> None:
    """What stands at the path is removed rather than opened for writing, so its mode does not stop the restore."""
    files_dir = tmp_path / "snapshot_files"
    files_dir.mkdir()
    (files_dir / "main.py").write_text("recorded\n")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "main.py").write_text("edited\n")
    (workspace / "main.py").chmod(0o444)

    assert copy_back(files_dir, str(workspace), ["main.py"]) == (1, None)

    assert (workspace / "main.py").read_text() == "recorded\n"


@pytest.mark.skipif(sys.platform == "win32", reason="named pipes are POSIX only")
def test_copy_back_replaces_a_pipe_standing_at_the_path(tmp_path: Path) -> None:
    files_dir = tmp_path / "snapshot_files"
    files_dir.mkdir()
    (files_dir / "main.py").write_text("recorded\n")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    os.mkfifo(workspace / "main.py")

    assert copy_back(files_dir, str(workspace), ["main.py"]) == (1, None)

    assert (workspace / "main.py").read_text() == "recorded\n"


@pytest.mark.skipif(sys.platform == "win32", reason="a Windows file keeps no permission bits")
@pytest.mark.parametrize("by_descriptor", [True, False], ids=["descriptor", "path"])
def test_a_copy_in_and_back_keep_the_mode_and_the_mtime_of_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, by_descriptor: bool
) -> None:
    """A restored file must not read as modified: the diff compares its mtime with the recorded one.

    A platform whose chmod and utime take no descriptor stamps the file through its path instead.
    """
    if not by_descriptor:
        monkeypatch.setattr(os, "supports_fd", set(os.supports_fd) - {os.chmod, os.utime})
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    script = workspace / "run.sh"
    script.write_text("#!/bin/sh\n")
    script.chmod(0o750)
    os.utime(script, (_LONG_BEFORE, _LONG_BEFORE))
    files_dir = tmp_path / "snapshot_files"

    recorded = copy_in(workspace, files_dir, scan_workspace(workspace))

    assert recorded == {"run.sh": {"size": 10, "mtime": _LONG_BEFORE, "ctime_ns": script.stat().st_ctime_ns}}
    kept = files_dir / "run.sh"
    assert (kept.read_text(), stat.S_IMODE(kept.stat().st_mode), kept.stat().st_mtime) == (
        "#!/bin/sh\n",
        0o750,
        _LONG_BEFORE,
    )

    script.unlink()
    assert copy_back(files_dir, str(workspace), ["run.sh"]) == (1, None)

    assert (script.read_text(), stat.S_IMODE(script.stat().st_mode), script.stat().st_mtime) == (
        "#!/bin/sh\n",
        0o750,
        _LONG_BEFORE,
    )


def test_copy_in_leaves_out_a_file_that_outgrew_the_size_limit_after_the_scan(tmp_path: Path) -> None:
    """The scan is old by the time its last file is copied: a file written to a huge size meanwhile is not read."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "grown.bin").write_bytes(b"small")
    (workspace / "kept.txt").write_text("kept")
    scanned = scan_workspace(workspace)
    (workspace / "grown.bin").write_bytes(b"\0" * (MAX_FILE_SIZE + 1))
    files_dir = tmp_path / "snapshot_files"

    recorded = copy_in(workspace, files_dir, scanned)

    assert set(recorded) == {"kept.txt"}
    assert not (files_dir / "grown.bin").exists()


def test_copy_in_closes_the_descriptor_of_a_file_whose_kind_cannot_be_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The descriptor opened for a file is closed when reading its kind fails: a long walk must not run out of them."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "a.txt").write_text("a")
    scanned = scan_workspace(workspace)
    real_fstat, real_close = os.fstat, os.close
    copying = False
    unreadable: list[int] = []
    closed: list[int] = []

    def fstat(fd: int) -> os.stat_result:
        info = real_fstat(fd)
        # Only while copying: pytest's capture calls fstat on its own files once the test body returns.
        if copying and stat.S_ISREG(info.st_mode):
            unreadable.append(fd)
            raise OSError(errno.EIO, "the kind of the file cannot be read")
        return info

    def close(fd: int) -> None:
        closed.append(fd)
        real_close(fd)

    monkeypatch.setattr(os, "fstat", fstat)
    monkeypatch.setattr(os, "close", close)
    copying = True
    try:
        recorded = copy_in(workspace, tmp_path / "snapshot_files", scanned)
    finally:
        copying = False

    assert recorded == {}
    assert len(unreadable) == 1
    assert unreadable[0] in closed, "the descriptor of the file stayed open"
