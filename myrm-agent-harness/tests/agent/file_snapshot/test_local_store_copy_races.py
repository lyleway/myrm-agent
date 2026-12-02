"""A path swapped while the file-copy store copies must not redirect the copy.

On a large workspace the scan is seconds old when its last file is copied, and the agent keeps writing the workspace
while a restore runs. A second process plays that agent: it swaps one entry of the workspace between a plain file and a
link or a pipe, or between a directory and a link, each swap atomic, as fast as it can while the helpers copy. What lies
outside the workspace is looked at afterwards: a snapshot must hold none of it, a restore must leave it as it was, and a
copy must never wait for the writer of a pipe that was swapped in.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from myrm_agent_harness.agent.file_snapshot.local_store_files import copy_back, copy_in, scan_workspace
from tests.support.deadline import within_deadline

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="swapping links and pipes needs POSIX")

# One round is one copy. A copy that looks at a path twice is caught by a swap in one round of a few dozen, and one that
# opens a pipe in about one round of a hundred, so these many rounds leave such a copy no realistic chance to pass.
_ROUNDS = 300
_PIPE_ROUNDS = 1500
_BLOCKED_AFTER_S = 15.0
_SECRET = "OUTSIDE-SECRET\n"
_VICTIM = "VICTIM-ORIGINAL\n"
_RECORDED = "SNAPSHOT-CONTENT\n"

# argv: path, kind ("link" or "pipe"), target, scratch directory. ``path`` is always a plain file, a link to ``target`` or
# a pipe, never absent.
_FILE_SWAPPER = """
import os, sys
path, kind, target, scratch = sys.argv[1:5]
entry, plain = scratch + "/entry", scratch + "/plain"
while True:
    try:
        if kind == "pipe":
            os.mkfifo(entry)
        else:
            os.symlink(target, entry)
        os.replace(entry, path)
        with open(plain, "w") as handle:
            handle.write("plain\\n")
        os.replace(plain, path)
    except OSError:
        pass
"""

# argv: real directory, aside name, target directory. The directory is swapped for a link and put back whole, so a scan
# keeps finding the files in it.
_SNAPSHOT_DIR_SWAPPER = """
import os, sys
real, aside, target = sys.argv[1:4]
while True:
    try:
        os.rename(real, aside)
        os.symlink(target, real)
        os.unlink(real)
        os.rename(aside, real)
    except OSError:
        pass
"""

# argv: path, target. Whatever stands at ``path`` (a link, or the directory a restore has just made) is replaced by a
# link to ``target``.
_RESTORE_DIR_SWAPPER = """
import os, shutil, sys
path, target = sys.argv[1:3]
while True:
    try:
        if os.path.islink(path):
            os.unlink(path)
        else:
            shutil.rmtree(path, ignore_errors=True)
        os.symlink(target, path)
    except OSError:
        pass
"""


@dataclass(frozen=True)
class _Scene:
    """A workspace holding the one file whose entry gets swapped, and a directory outside it that no copy may reach."""

    workspace: Path
    outside: Path
    scratch: Path
    rel_path: str
    leaked: Path  # the file outside that a copy through a swapped-in link would read or overwrite


def _scene(tmp_path: Path, kind: str) -> _Scene:
    """``kind`` is what gets swapped: the file itself, or the directory it lies in."""
    workspace, outside, scratch = tmp_path / "workspace", tmp_path / "outside", tmp_path / "scratch"
    for directory in (workspace, outside, scratch):
        directory.mkdir()
    rel_path = os.path.join("docs", "readme.txt") if kind == "directory" else "main.py"
    (workspace / rel_path).parent.mkdir(exist_ok=True)
    (workspace / rel_path).write_text("plain\n")
    return _Scene(workspace, outside, scratch, rel_path, leaked=outside / Path(rel_path).name)


@contextlib.contextmanager
def _running(script: str, *args: Path | str) -> Iterator[None]:
    process = subprocess.Popen(
        [sys.executable, "-c", script, *map(str, args)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    try:
        yield
    finally:
        process.kill()
        process.wait()


def _swapping(scene: _Scene, kind: str, *, restoring: bool) -> contextlib.AbstractContextManager[None]:
    if kind == "file":
        return _running(_FILE_SWAPPER, scene.workspace / scene.rel_path, "link", scene.leaked, scene.scratch)
    directory = scene.workspace / "docs"
    if restoring:
        return _running(_RESTORE_DIR_SWAPPER, directory, scene.outside)
    return _running(_SNAPSHOT_DIR_SWAPPER, directory, scene.scratch / "aside", scene.outside)


def _snapshot_files(tmp_path: Path, scene: _Scene) -> Path:
    files_dir = tmp_path / "snapshot_files"
    (files_dir / scene.rel_path).parent.mkdir(parents=True, exist_ok=True)
    (files_dir / scene.rel_path).write_text(_RECORDED)
    return files_dir


@pytest.mark.parametrize("kind", ["file", "directory"])
def test_a_snapshot_never_holds_what_a_swapped_in_link_points_to(tmp_path: Path, kind: str) -> None:
    scene = _scene(tmp_path, kind)
    scene.leaked.write_text(_SECRET)
    scanned = scan_workspace(scene.workspace)
    leaks = 0

    with _swapping(scene, kind, restoring=False):
        for round_ in range(_ROUNDS):
            files_dir = tmp_path / f"files_{round_}"
            copy_in(scene.workspace, files_dir, scanned)
            copied = files_dir / scene.rel_path
            leaks += int(copied.is_file() and copied.read_text() == _SECRET)
            shutil.rmtree(files_dir, ignore_errors=True)

    assert leaks == 0, f"{leaks} of {_ROUNDS} snapshots held the content a swapped-in link led to"


@pytest.mark.parametrize("kind", ["file", "directory"])
def test_a_restore_never_writes_where_a_swapped_in_link_points(tmp_path: Path, kind: str) -> None:
    scene = _scene(tmp_path, kind)
    scene.leaked.write_text(_VICTIM)
    files_dir = _snapshot_files(tmp_path, scene)

    with _swapping(scene, kind, restoring=True):
        for _ in range(_ROUNDS):
            copy_back(files_dir, str(scene.workspace), [scene.rel_path])  # may fail while the entry is swapped

    assert scene.leaked.read_text() == _VICTIM


@pytest.mark.parametrize("restoring", [False, True], ids=["snapshot", "restore"])
def test_a_copy_never_waits_for_the_writer_of_a_pipe_swapped_in(tmp_path: Path, restoring: bool) -> None:
    """Opening a pipe waits for the other end, so one swapped in between the look at a path and its opening hangs a copy."""
    scene = _scene(tmp_path, "file")
    files_dir = _snapshot_files(tmp_path, scene)
    scanned = scan_workspace(scene.workspace)

    def copy_rounds() -> None:
        for round_ in range(_PIPE_ROUNDS):
            if restoring:
                copy_back(files_dir, str(scene.workspace), [scene.rel_path])
            else:
                copy_in(scene.workspace, tmp_path / f"files_{round_}", scanned)

    with _running(_FILE_SWAPPER, scene.workspace / scene.rel_path, "pipe", scene.leaked, scene.scratch):
        within_deadline(copy_rounds, _BLOCKED_AFTER_S, "a copy stayed blocked on a pipe that nobody writes")
