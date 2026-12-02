"""Blocking file work of the file-copy snapshot store: which workspace is admitted, the files a snapshot holds, what
changed since, the copy in and back.

A snapshot holds plain files only. A symbolic link is never followed, in either direction: its target may lie outside
the workspace, where a copy would carry a credential into snapshot storage and a restore would overwrite a file that is
not the workspace's. The agent keeps writing the workspace while its files are copied, so the copies do not look at a path
twice: on Linux and macOS every file is reached through descriptors of the directories below the workspace, which no
swapped-in link can redirect; on Windows a name is only checked before it is used.

[INPUT]
- core.security.path::is_sensitive_file (POS: path security domain)
- core.security.path::open_directory_beneath, ConfinedDirectory (POS: write and read primitive of the path-safety package: directories opened below a trusted root through descriptors, so no link redirects a file created or opened in them)
- .types::FileChange (POS: One file's change between a snapshot and the workspace)

[OUTPUT]
DEFAULT_EXCLUDES, MAX_FILE_SIZE, MAX_FILE_COUNT: the directories, the file size and the file count a snapshot is
    limited to.
resolve_workspace: the directory a snapshot is taken of, or the reason it is refused.
FileState, RecordedFile, scan_workspace: the files a snapshot would hold with the size, mtime and ctime each has now,
    and the size, mtime and ctime a manifest recorded for one.
unchanged_since: whether a scan equals the tree a stored manifest describes.
changes_since: the deleted, modified and added files of a workspace against a manifest.
copy_in: copy the scanned files into a snapshot and return what its manifest records.
copy_back: put the files a snapshot holds back over the workspace's as new files, replacing whatever stands at their
    paths or links on the way to them.

[POS]
Synchronous, thread-safe functions. The store runs them through ``asyncio.to_thread``: walking and copying a workspace
of thousands of files holds a thread for seconds, and the event loop must not wait for it.
"""

from __future__ import annotations

import contextlib
import os
import shutil
from collections.abc import Iterable, Mapping
from io import BufferedReader
from pathlib import Path
from stat import S_IMODE, S_IRGRP, S_IROTH, S_IRUSR, S_ISREG
from typing import NamedTuple, TypedDict

from myrm_agent_harness.core.security.path import ConfinedDirectory, is_sensitive_file, open_directory_beneath
from myrm_agent_harness.utils.logger_utils import get_agent_logger

from .types import FileChange

logger = get_agent_logger(__name__)

# Default patterns to exclude from snapshots
DEFAULT_EXCLUDES: frozenset[str] = frozenset(
    {
        # Version control
        ".git",
        ".hg",
        ".svn",
        # Dependencies
        "node_modules",
        ".venv",
        "venv",
        "env",
        # Build output
        "dist",
        "build",
        "target",
        "out",
        ".next",
        ".nuxt",
        "__pycache__",
        # Caches
        ".cache",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        # OS files
        ".DS_Store",
        "Thumbs.db",
        # Agent runtime (artifact vault, etc.)
        ".agent",
        # Workspace runtime metadata directory
        ".myrm",
    }
)

# Max file size to snapshot (10 MB)
MAX_FILE_SIZE = 10 * 1024 * 1024

# Max number of files one snapshot holds: a workspace beyond it is refused, because scanning and copying it on every
# turn would stall the turn it is meant to protect.
MAX_FILE_COUNT = 50_000

# A timestamp equal to the stored one proves nothing for a file written within the clock's granularity of the snapshot
# (2 s on FAT): the file may have changed again with the same size under the same stamp.
_TIMESTAMP_DOUBT_S = 2.0

# A mode that lets the owner, the group and everyone else read leaves nothing to ask the kernel about.
_READ_BY_ALL = S_IRUSR | S_IRGRP | S_IROTH


class FileState(NamedTuple):
    size: int
    mtime: float
    ctime_ns: int


class RecordedFile(TypedDict):
    size: int
    mtime: float
    ctime_ns: int


def _home_directory() -> Path | None:
    try:
        return Path.home().resolve()
    except RuntimeError:  # the user running the process has no home directory
        return None


def resolve_workspace(working_dir: str) -> Path:
    """The directory ``working_dir`` names; ``ValueError`` when a snapshot of it must be refused.

    A missing directory has nothing to snapshot. The filesystem root and the home directory are not workspaces of a
    turn: copying one would carry every file of the machine, or of the user, into snapshot storage.
    """
    workspace = Path(working_dir).expanduser().resolve()
    if not workspace.is_dir():
        raise ValueError(f"Workspace does not exist: {working_dir}")
    if workspace == Path(workspace.anchor) or workspace == _home_directory():
        raise ValueError(f"Refusing to snapshot root or home directory: {workspace}")
    return workspace


def _is_readable(path: Path, mode: int) -> bool:
    """Whether the process can read ``path``, whose mode is ``mode``.

    ``os.access`` costs a system call per file on every scan, more than the ``lstat`` the scan makes anyway, so the
    kernel is asked only about a file that some class of users may not read.
    """
    return mode & _READ_BY_ALL == _READ_BY_ALL or os.access(path, os.R_OK)


def scan_workspace(workspace: Path, max_files: int | None = None) -> dict[str, FileState]:
    """Every file a snapshot of ``workspace`` holds, keyed by its path relative to ``workspace``.

    A snapshot holds the plain files the process can read, up to ``MAX_FILE_SIZE``. A symbolic link is none, whatever
    it points to. A socket, a pipe or a device is no file to copy, and a file the process cannot read cannot be copied:
    counted here, each would stay out of the manifest and keep every later scan from matching it.

    With ``max_files`` the scan stops with ``ValueError`` at the first file beyond it, so a workspace too large to
    snapshot is never walked to its end.
    """
    found: dict[str, FileState] = {}
    for root, dirs, files in os.walk(workspace):
        # Filter excluded directories in-place
        dirs[:] = [d for d in dirs if d not in DEFAULT_EXCLUDES]
        for filename in files:
            src = Path(root) / filename
            rel_path = str(src.relative_to(workspace))

            # Credentials never enter a snapshot: they would be copied out of the workspace into snapshot
            # storage on every turn, and a snapshot is a copy of the whole tree rather than of the one file
            # a guard was asked about.
            if is_sensitive_file(rel_path):
                continue

            try:
                stat = src.lstat()  # not stat(): that reports what a link points to, not the link
            except OSError:
                continue
            if S_ISREG(stat.st_mode) and stat.st_size <= MAX_FILE_SIZE and _is_readable(src, stat.st_mode):
                found[rel_path] = FileState(stat.st_size, stat.st_mtime, stat.st_ctime_ns)
                if max_files is not None and len(found) > max_files:
                    raise ValueError(f"Workspace exceeds file count limit ({max_files})")
    return found


def unchanged_since(current: Mapping[str, FileState], manifest: Mapping[str, object]) -> bool:
    """Whether ``current`` is the tree ``manifest`` describes.

    The files are the same, each has the stored size, mtime and ctime, and none was written close enough to the
    snapshot for an equal timestamp to hide a later write. On Linux and macOS ctime is the inode change time, which the
    kernel stamps on every write, also on one that puts the old size and mtime back (``rsync -t``, ``cp -p``, an editor
    that keeps mtime), so it catches what the other two cannot; on Windows CPython reports the creation time instead,
    and size and mtime alone decide. A manifest that recorded no ctime never matches: the tree is copied once more.
    """
    recorded = manifest.get("files")
    created_at = manifest.get("created_at")
    if not isinstance(recorded, dict) or not isinstance(created_at, int | float) or recorded.keys() != current.keys():
        return False
    doubtful_from = created_at - _TIMESTAMP_DOUBT_S
    for rel_path, state in current.items():
        meta = recorded[rel_path]
        if not isinstance(meta, dict) or state.mtime >= doubtful_from:
            return False
        if (meta.get("size"), meta.get("mtime"), meta.get("ctime_ns")) != state:
            return False
    return True


def changes_since(workspace: Path, recorded: Mapping[str, RecordedFile]) -> list[FileChange]:
    """The deleted, modified and added files of ``workspace`` against the files a snapshot recorded.

    A file reads as modified by its mtime alone: where ctime is the inode change time, a restore writes the recorded
    mtime back under a new ctime, so ctime would report every restored file as modified. What stands at a recorded
    path is judged as itself: a link there reads as modified whatever its target's mtime, since a restore replaces it.
    """
    changes: list[FileChange] = []
    for rel_path, meta in recorded.items():
        try:
            current = (workspace / rel_path).lstat()
        except OSError:  # nothing can be looked up at the path
            changes.append(FileChange(path=rel_path, change_type="deleted", old_size=meta.get("size")))
            continue
        if not S_ISREG(current.st_mode) or current.st_mtime > meta.get("mtime", 0):
            changes.append(
                FileChange(
                    path=rel_path,
                    change_type="modified",
                    old_size=meta.get("size"),
                    new_size=current.st_size,
                )
            )

    # A file the snapshot never held reads as added; credentials and oversized files are never held.
    for rel_path, state in scan_workspace(workspace).items():
        if rel_path not in recorded:
            changes.append(FileChange(path=rel_path, change_type="added", new_size=state.size))
    return changes


# Bytes per read when a file is copied through its descriptor: with shutil's 64 KiB a 10 MB file takes 160 round trips
# through the kernel, a third more CPU than a kernel copy of it; 1 MiB costs what the kernel copy does.
_COPY_CHUNK = 1024 * 1024


class _Directories:
    """The directory of each file of one pass over a workspace, opened below its root without following a link.

    A walk lists the files of a directory together, so the directory of the last file stays open for the next one: a
    directory is opened once per run of its files, not once per file. A restore creates the directories it needs and
    replaces a link standing in their place; a snapshot only opens what is there.
    """

    def __init__(self, root: Path, *, restoring: bool) -> None:
        self._root = root
        self._restoring = restoring
        self._held: tuple[str, ConfinedDirectory] | None = None

    def of(self, parent: str) -> ConfinedDirectory:
        """The directory ``parent``, a path below the root (empty for the root itself)."""
        if self._held is not None and self._held[0] == parent:
            return self._held[1]
        self.close()
        if self._restoring:
            self._root.mkdir(parents=True, exist_ok=True)  # a restore brings back a workspace that was deleted
        directory = open_directory_beneath(
            self._root, parent.split(os.sep) if parent else (), create=self._restoring, replace_links=self._restoring
        )
        self._held = (parent, directory)
        return directory

    def close(self) -> None:
        if self._held is not None:
            self._held[1].close()
            self._held = None


def _stamp(fd: int, path: Path, info: os.stat_result) -> None:
    """Give the file open as ``fd``, at ``path``, the permission bits and the times of ``info``.

    Through the descriptor wherever the platform has one: by the time a path is looked up again it may name another file.
    """
    mode, times = S_IMODE(info.st_mode), (info.st_atime_ns, info.st_mtime_ns)
    if os.chmod in os.supports_fd and os.utime in os.supports_fd:
        os.chmod(fd, mode)
        os.utime(fd, ns=times)
    else:
        os.chmod(path, mode)
        os.utime(path, ns=times)


def _open_plain_file(directory: ConfinedDirectory, name: str) -> tuple[BufferedReader, os.stat_result] | None:
    """The file ``name`` of ``directory`` opened for reading, with what ``fstat`` says of it.

    None, with nothing read and the descriptor closed, when what was opened is no plain file or is above
    ``MAX_FILE_SIZE``. The kind is decided on the descriptor, so a path swapped for a pipe or a link cannot make the read
    wait or leave the workspace.
    """
    fd = directory.open_existing(name)
    try:
        info = os.fstat(fd)
        if S_ISREG(info.st_mode) and info.st_size <= MAX_FILE_SIZE:
            return os.fdopen(fd, "rb"), info
    except BaseException:
        os.close(fd)
        raise
    os.close(fd)
    return None


def _copy_in_file(directory: ConfinedDirectory, name: str, dst: Path) -> bool:
    """Copy the file ``name`` of ``directory`` to ``dst``; False, with nothing copied, when it is no plain file in range."""
    opened = _open_plain_file(directory, name)
    if opened is None:
        return False
    source, info = opened
    with source, open(dst, "wb") as target:
        shutil.copyfileobj(source, target, _COPY_CHUNK)
        target.flush()  # the times are set once the last byte is written, or the write would stamp the file again
        _stamp(target.fileno(), dst, info)
    return True


def copy_in(workspace: Path, files_dir: Path, scanned: Mapping[str, FileState]) -> dict[str, RecordedFile]:
    """Copy the scanned files into ``files_dir``; return what the manifest records for each file copied.

    The manifest keeps the size, mtime and ctime the scan saw: a write after the scan then shows as a change. On a large
    workspace the scan is seconds old at its last file, so a file is copied only if it is still a plain file within the
    size limit when it is opened, and a link anywhere on the way to it, a pipe in its place or a file that fails to copy
    leaves it out.
    """
    copied: dict[str, RecordedFile] = {}
    with contextlib.closing(_Directories(workspace, restoring=False)) as directories:
        for rel_path, state in scanned.items():
            parent, _, name = rel_path.rpartition(os.sep)
            dst = files_dir / rel_path
            dst.parent.mkdir(parents=True, exist_ok=True)
            try:
                if not _copy_in_file(directories.of(parent), name, dst):
                    logger.debug("Skipping %s: it is no plain file in range any more", rel_path)
                    continue
            except OSError as e:
                logger.debug("Skipping file %s: %s", rel_path, e)
                continue
            copied[rel_path] = RecordedFile(size=state.size, mtime=state.mtime, ctime_ns=state.ctime_ns)
    return copied


def _restore_file(directory: ConfinedDirectory, name: str, src: Path) -> None:
    """Put the snapshot's file ``src`` at ``name`` of ``directory`` as a new file.

    What stands there is removed and the new file is created exclusively, so the bytes land in a file that nothing else
    names: not through a link or a pipe, and not into one inode that a hard link shares with another path. A directory
    cannot be removed this way, which makes it an error and leaves it as it is.
    """
    with open(src, "rb") as source:
        info = os.fstat(source.fileno())
        with contextlib.suppress(FileNotFoundError):
            directory.unlink(name)
        with os.fdopen(directory.create_new(name, S_IMODE(info.st_mode)), "wb") as target:
            shutil.copyfileobj(source, target, _COPY_CHUNK)
            target.flush()
            _stamp(target.fileno(), directory.path / name, info)


def _require_inside(rel_path: str) -> None:
    """``ValueError`` for a recorded path that would leave the workspace: files are restored only below it."""
    if os.path.isabs(rel_path) or ".." in rel_path.split(os.sep):
        raise ValueError(f"Snapshot path leaves the workspace: {rel_path}")


def copy_back(files_dir: Path, working_dir: str, relative_paths: Iterable[str]) -> tuple[int, str | None]:
    """Copy the snapshot's files over the workspace's; return how many were restored and the error that stopped the copy.

    A file the snapshot no longer holds is skipped. A restored file is made anew: a plain file, a link or a pipe standing
    at its path is removed first, and a link standing on the way to it is replaced by a directory, so no byte is written
    through a link or into a file another name shares. On Linux and macOS this holds even for a link swapped in while the
    restore runs; on Windows a name is only checked before it is used. A directory standing at the path of a file is an
    error, and nothing is put inside it; so is a directory that cannot be written to, since the file is created in it.
    The count is of the files restored before the error, so a restore that fails still reports how far it got.
    """
    restored = 0
    try:
        with contextlib.closing(_Directories(Path(working_dir), restoring=True)) as directories:
            for rel_path in relative_paths:
                _require_inside(rel_path)
                src = files_dir / rel_path
                if not src.exists():
                    continue
                parent, _, name = rel_path.rpartition(os.sep)
                try:
                    _restore_file(directories.of(parent), name, src)
                except OSError as e:
                    if e.filename is not None:  # the system names only the last segment: say which file this was
                        e.filename = rel_path
                    raise
                restored += 1
    except Exception as e:
        return restored, str(e)
    return restored, None
