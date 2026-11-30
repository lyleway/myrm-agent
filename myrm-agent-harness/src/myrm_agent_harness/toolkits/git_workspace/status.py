"""Read what a working tree holds against its branch: a status, and the two sides of every changed file.

[INPUT]
- runner::run_git (POS: every command, through the hardened argv)
- types (POS: ChangeKind / ChangedFile / FileDiff / RepositoryStatus)

[OUTPUT]
- repository_status: branch, head, upstream, ahead/behind and the changed files; ``None`` outside a repository
- change_diffs: for each file changed since a base commit (committed or not, untracked included), its text before and after
- commits_ahead: how many commits one revision has that another lacks; ``None`` when git cannot tell

[POS]
The read-only half of ``toolkits.git_workspace``: it feeds a review screen and the delivery step, and changes nothing.
Large files and long lists are cut and flagged instead of loaded, so a worktree full of generated output cannot make a
status call expensive.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

from myrm_agent_harness.core.security.safe_git import GitHardeningError

from .runner import run_git
from .types import ChangedFile, ChangeKind, FileDiff, RepositoryStatus

__all__ = ["change_diffs", "commits_ahead", "repository_status"]

MAX_STATUS_FILES = 1000
MAX_DIFF_FILES = 100
MAX_SIDE_BYTES = 256 * 1024
# What is kept of one listing (status, name-status, numstat, untracked files): about 40,000 entries. A longer one is cut,
# and the result says so.
LISTING_OUTPUT_BYTES = 4 * 1024 * 1024
_BINARY_PROBE_BYTES = 8000
_STATUS_TIMEOUT = 30
_CONCURRENT_READS = 8
_RENAME_OR_COPY = frozenset({"R", "C"})


def _kind_of(xy: str) -> ChangeKind:
    if "D" in xy:
        return ChangeKind.DELETED
    if "A" in xy:
        return ChangeKind.ADDED
    if _RENAME_OR_COPY & set(xy):
        return ChangeKind.RENAMED
    return ChangeKind.MODIFIED


def _parse_status(output: str, *, cut: bool) -> tuple[dict[str, str], list[ChangedFile], bool]:
    """Headers and files of ``git status --porcelain=v2 --branch -z``. The file list is cut at ``MAX_STATUS_FILES``;
    when the *output* itself was cut, the record it ended in is dropped."""
    headers: dict[str, str] = {}
    files: list[ChangedFile] = []
    truncated = cut
    records = output.split("\0")
    if cut:
        records.pop()
    index = 0
    while index < len(records):
        record = records[index]
        index += 1
        if not record:
            continue
        marker = record[0]
        if marker == "#":
            name, _, value = record[2:].partition(" ")
            headers[name] = value
            continue
        if len(files) >= MAX_STATUS_FILES:
            truncated = True
            if marker == "2":
                index += 1
            continue
        if marker == "?":
            files.append(ChangedFile(record[2:], ChangeKind.UNTRACKED))
        elif marker == "1":
            fields = record.split(" ", 8)
            files.append(ChangedFile(fields[8], _kind_of(fields[1])))
        elif marker == "2":
            fields = record.split(" ", 9)
            if index >= len(records):  # the cut fell between a rename and the path it came from
                break
            files.append(ChangedFile(fields[9], ChangeKind.RENAMED, records[index]))
            index += 1
        elif marker == "u":
            files.append(ChangedFile(record.split(" ", 10)[10], ChangeKind.CONFLICTED))
    return headers, files, truncated


async def repository_status(path: str) -> RepositoryStatus | None:
    """The state of the working tree at *path*, or ``None`` when *path* is not inside a git working tree."""
    status, top = await asyncio.gather(
        run_git(
            ("status", "--porcelain=v2", "--branch", "-z", "--untracked-files=all"),
            cwd=path,
            timeout=_STATUS_TIMEOUT,
            max_bytes=LISTING_OUTPUT_BYTES,
        ),
        run_git(("rev-parse", "--show-toplevel"), cwd=path, timeout=10),
    )
    if status.returncode != 0 or top.returncode != 0:
        return None
    headers, files, truncated = _parse_status(status.stdout, cut=status.truncated)
    oid = headers.get("branch.oid", "")
    branch = headers.get("branch.head", "(detached)")
    ahead = behind = 0
    if "branch.ab" in headers:
        plus, minus = headers["branch.ab"].split(" ")
        ahead, behind = int(plus.lstrip("+")), int(minus.lstrip("-"))
    return RepositoryStatus(
        root=top.stdout.strip(),
        branch=None if branch == "(detached)" else branch,
        head=None if oid == "(initial)" else oid or None,
        upstream=headers.get("branch.upstream"),
        ahead=ahead,
        behind=behind,
        files=tuple(files),
        truncated=truncated,
    )


async def commits_ahead(path: str, branch: str, base: str) -> int | None:
    """How many commits *branch* has that *base* has not (``git rev-list --count base..branch``), or ``None`` when git
    cannot tell: a name that is no revision, a folder that is no repository, a repository git cannot be run in safely,
    or a read that ran out of time. A caller that skips work on zero never skips it on ``None``."""
    try:
        result = await run_git(("rev-list", "--count", "--end-of-options", f"{base}..{branch}"), cwd=path, timeout=10)
    except (GitHardeningError, TimeoutError):
        return None
    if result.returncode != 0:
        return None
    try:
        return int(result.stdout.strip())
    except ValueError:
        return None


def _split_nul(output: str, *, cut: bool) -> list[str]:
    """The NUL-terminated records of *output*; a *cut* output ends in a record that may be incomplete, which is left out."""
    parts = output.split("\0")
    return parts[:-1] if parts and (cut or parts[-1] == "") else parts


def _tracked_changes(name_status: str, *, cut: bool) -> list[ChangedFile]:
    """Files of ``git diff --name-status -z``: ``M\\0path`` and ``R<score>\\0old\\0new`` records."""
    parts = _split_nul(name_status, cut=cut)
    files: list[ChangedFile] = []
    index = 0
    while index < len(parts):
        code = parts[index]
        if code[:1] in _RENAME_OR_COPY:
            if index + 2 >= len(parts):
                break
            files.append(ChangedFile(parts[index + 2], ChangeKind.RENAMED, parts[index + 1]))
            index += 3
        elif index + 1 < len(parts):
            files.append(ChangedFile(parts[index + 1], _kind_of(code[:1])))
            index += 2
        else:
            break
    return files


def _line_counts(numstat: str, *, cut: bool) -> tuple[dict[str, tuple[int, int]], frozenset[str]]:
    """``path -> (added, deleted)`` from ``git diff --numstat -z``, and the paths git calls binary (``-``)."""
    parts = _split_nul(numstat, cut=cut)
    counts: dict[str, tuple[int, int]] = {}
    binary: set[str] = set()
    index = 0
    while index < len(parts):
        added, _, rest = parts[index].partition("\t")
        deleted, _, path = rest.partition("\t")
        index += 1
        if not path:  # a rename lists ``old`` and ``new`` as the next two records
            if index + 1 >= len(parts):
                break
            path = parts[index + 1]
            index += 2
        if added == "-":
            binary.add(path)
        counts[path] = (int(added) if added.isdigit() else 0, int(deleted) if deleted.isdigit() else 0)
    return counts, frozenset(binary)


def _decode(data: bytes) -> str | None:
    """Text of *data*, or ``None`` when it is binary (a NUL in the first bytes, as git decides, or not UTF-8)."""
    if b"\0" in data[:_BINARY_PROBE_BYTES]:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _read_current(root: str, change: ChangedFile) -> tuple[str | None, bool, bool]:
    """``(text, binary, too_large)`` of a file as it is on disk. A symlink's content is its target, and a path whose
    directory leads out of the repository is not read: neither may be followed to a file outside it."""
    if change.kind is ChangeKind.DELETED:
        return None, False, False
    target = Path(root) / change.path
    try:
        if target.is_symlink():
            return str(target.readlink()), False, False
        real_root = os.path.realpath(root)
        if os.path.commonpath((real_root, os.path.realpath(target.parent))) != real_root:
            return None, False, False
        if target.stat().st_size > MAX_SIDE_BYTES:
            return None, False, True
        data = target.read_bytes()
    except (OSError, ValueError):
        return None, False, False
    text = _decode(data)
    return text, text is None, False


async def _read_original(root: str, base: str, change: ChangedFile) -> tuple[str | None, bool]:
    """``(text, too_large)`` of a file as it was at *base*; nothing for a file that did not exist there."""
    if change.kind in (ChangeKind.ADDED, ChangeKind.UNTRACKED):
        return None, False
    spec = f"{base}:{change.original_path or change.path}"
    size = await run_git(("cat-file", "-s", spec), cwd=root, timeout=10)
    if size.returncode != 0:
        return None, False
    if int(size.stdout.strip() or 0) > MAX_SIDE_BYTES:
        return None, True
    shown = await run_git(("cat-file", "blob", spec), cwd=root, timeout=10)
    return (shown.stdout if shown.returncode == 0 else None), False


async def _file_diff(
    root: str, base: str, change: ChangedFile, counts: dict[str, tuple[int, int]], binary_paths: frozenset[str]
) -> FileDiff:
    kind = ChangeKind.ADDED if change.kind is ChangeKind.UNTRACKED else change.kind
    if change.path in binary_paths:
        return FileDiff(change.path, kind, None, None, True, False, 0, 0)
    (original, original_large), (current, binary, current_large) = (
        await _read_original(root, base, change),
        await asyncio.to_thread(_read_current, root, change),
    )
    if binary or original_large or current_large:
        added, deleted = counts.get(change.path, (0, 0))
        return FileDiff(change.path, kind, None, None, binary, original_large or current_large, added, deleted)
    added, deleted = counts.get(change.path) or (len((current or "").splitlines()), 0)
    return FileDiff(change.path, kind, original, current, False, False, added, deleted)


async def change_diffs(path: str, *, base: str = "HEAD") -> tuple[tuple[FileDiff, ...], bool]:
    """Every file that differs between *base* and the working tree at *path*, committed or not, untracked included.

    Returns the files (at most ``MAX_DIFF_FILES``, ordered by path) and whether more were left out. A binary file, or
    one with a side over ``MAX_SIDE_BYTES``, carries no text and is flagged, with its line counts. Raises
    ``ValueError`` for a *base* that git could read as an option.
    """
    if not base or base.startswith("-"):
        raise ValueError("base must be a commit-ish")
    top = await run_git(("rev-parse", "--show-toplevel"), cwd=path, timeout=10)
    if top.returncode != 0:
        return (), False
    root = top.stdout.strip()
    listings = (
        ("diff", "--name-status", "-z", "--find-renames", base, "--"),
        ("diff", "--numstat", "-z", "--find-renames", base, "--"),
        ("ls-files", "--others", "--exclude-standard", "-z"),
    )
    name_status, numstat, untracked = await asyncio.gather(
        *(run_git(args, cwd=root, timeout=_STATUS_TIMEOUT, max_bytes=LISTING_OUTPUT_BYTES) for args in listings)
    )
    changes = _tracked_changes(name_status.stdout, cut=name_status.truncated) if name_status.returncode == 0 else []
    changes += [
        ChangedFile(item, ChangeKind.UNTRACKED) for item in _split_nul(untracked.stdout, cut=untracked.truncated)
    ]
    changes.sort(key=lambda change: change.path)
    more = len(changes) > MAX_DIFF_FILES or name_status.truncated or untracked.truncated
    counts, binary_paths = (
        _line_counts(numstat.stdout, cut=numstat.truncated) if numstat.returncode == 0 else ({}, frozenset())
    )
    gate = asyncio.Semaphore(_CONCURRENT_READS)

    async def bounded(change: ChangedFile) -> FileDiff:
        async with gate:
            return await _file_diff(root, base, change, counts, binary_paths)

    return tuple(await asyncio.gather(*(bounded(change) for change in changes[:MAX_DIFF_FILES]))), more
