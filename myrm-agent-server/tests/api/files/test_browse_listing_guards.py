"""What the two workspace listings leave out, and how they report a folder the system will not show.

Mirrors `app.api.files.browse.listing`: the entry cap of the tree scan, the paths the dangerous-root guard refuses,
a folder or file whose metadata the operating system will not give, and the errors `/browse` turns them into.
"""

from __future__ import annotations

import contextlib
import errno
import logging
import os
from collections.abc import Iterator
from pathlib import Path
from typing import cast

import pytest
from fastapi import HTTPException
from myrm_agent_harness.agent.security import path_security

from app.api.files.browse.common import FileEntry, logger
from app.api.files.browse.listing import _list_directories, _scan_tree

UNCAPPED = 10_000


def _message_of(refused: HTTPException) -> str:
    """The message in the error body of a refused listing (the body is a dict, though `detail` is typed as text)."""
    return cast(dict[str, str], refused.detail)["message"]


class _VanishedMetadata:
    """A directory entry whose metadata cannot be read, as when its file is removed after the folder was listed."""

    def __init__(self, entry: os.DirEntry[str]) -> None:
        self._entry = entry
        self.name = entry.name
        self.path = entry.path

    def is_dir(self, *, follow_symlinks: bool = True) -> bool:
        return self._entry.is_dir(follow_symlinks=follow_symlinks)

    def stat(self, *, follow_symlinks: bool = True) -> os.stat_result:
        raise OSError(errno.ENOENT, "No such file or directory")


def _scan(root: Path, depth: int = 2, max_entries: int = UNCAPPED) -> list[FileEntry]:
    boundary = os.path.realpath(root)
    return _scan_tree(boundary, boundary, 1, depth, [0], max_entries)


def _names(entries: list[FileEntry]) -> set[str]:
    names: set[str] = set()
    for entry in entries:
        names.add(entry.name)
        names |= _names(entry.children or [])
    return names


def _listing_fails(monkeypatch: pytest.MonkeyPatch, folder: Path, error: OSError) -> None:
    """Make listing ``folder`` raise ``error`` while every other folder lists as usual."""
    scandir = os.scandir
    target = os.path.realpath(folder)

    def failing(path: str) -> object:
        if os.path.realpath(path) == target:
            raise error
        return scandir(path)

    monkeypatch.setattr(os, "scandir", failing)


def _metadata_vanishes(monkeypatch: pytest.MonkeyPatch, folder: Path, name: str) -> None:
    """List ``folder`` as usual, except that the metadata of the entry called ``name`` cannot be read."""
    scandir = os.scandir
    target = os.path.realpath(folder)

    @contextlib.contextmanager
    def listing(path: str) -> Iterator[list[os.DirEntry[str] | _VanishedMetadata]]:
        with scandir(path) as scanner:
            if os.path.realpath(path) == target:
                yield [_VanishedMetadata(entry) if entry.name == name else entry for entry in scanner]
            else:
                yield list(scanner)

    monkeypatch.setattr(os, "scandir", listing)


def _refuse_names_starting_with_danger(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(path_security, "is_dangerous_path", lambda path: os.path.basename(path).startswith("danger"))


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    root = tmp_path / "ws"
    for folder in ("fine", "danger", "a", "b"):
        (root / folder).mkdir(parents=True)
    for file in ("fine/ok.txt", "danger/inside.txt", "a/x.txt", "b/y.txt", "readme.txt", "danger.txt"):
        (root / file).write_text("x")
    return root


def test_the_scan_stops_at_the_cap_and_lists_what_it_had_not_reached_as_empty(workspace: Path) -> None:
    """Counting a folder uses up the cap, so the folder lists as empty and its later siblings are not listed."""
    entries = _scan(workspace, max_entries=1)

    assert [entry.name for entry in entries] == ["a"]
    assert entries[0].children == []


def test_the_scan_leaves_out_what_the_dangerous_root_guard_refuses(workspace: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _refuse_names_starting_with_danger(monkeypatch)

    assert _names(_scan(workspace)) == {"a", "b", "fine", "ok.txt", "x.txt", "y.txt", "readme.txt"}


def test_browse_leaves_out_the_folders_the_dangerous_root_guard_refuses(workspace: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _refuse_names_starting_with_danger(monkeypatch)

    assert [entry.name for entry in _list_directories(str(workspace)).entries] == ["a", "b", "fine"]


def test_a_file_whose_metadata_cannot_be_read_lists_without_size_and_time(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _metadata_vanishes(monkeypatch, workspace, "readme.txt")

    by_name = {entry.name: entry for entry in _scan(workspace, depth=1)}

    assert (by_name["readme.txt"].size, by_name["readme.txt"].mtime) == (None, None)
    assert by_name["danger.txt"].size == 1
    assert by_name["danger.txt"].mtime is not None


def test_a_folder_the_user_may_not_read_lists_as_empty_without_a_warning(
    workspace: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _listing_fails(monkeypatch, workspace / "fine", PermissionError(errno.EACCES, "Permission denied"))

    with caplog.at_level(logging.WARNING, logger=logger.name):
        by_name = {entry.name: entry for entry in _scan(workspace)}

    assert by_name["fine"].children == []
    assert by_name["a"].children
    assert not [record for record in caplog.records if record.name == logger.name]


def test_a_folder_that_fails_while_listing_lists_as_empty_and_is_logged(
    workspace: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _listing_fails(monkeypatch, workspace / "fine", OSError(errno.EIO, "Input/output error"))

    with caplog.at_level(logging.WARNING, logger=logger.name):
        by_name = {entry.name: entry for entry in _scan(workspace)}

    assert by_name["fine"].children == []
    assert by_name["a"].children
    assert [record.getMessage() for record in caplog.records if "Failed to scan" in record.getMessage()]


def test_browse_refuses_a_folder_the_user_may_not_read(workspace: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _listing_fails(monkeypatch, workspace, PermissionError(errno.EACCES, "Permission denied"))

    with pytest.raises(HTTPException) as refused:
        _list_directories(str(workspace))

    assert refused.value.status_code == 400
    assert "Permission denied" in _message_of(refused.value)


def test_browse_refuses_a_folder_that_fails_while_listing_and_logs_it(
    workspace: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _listing_fails(monkeypatch, workspace, OSError(errno.EIO, "Input/output error"))

    with caplog.at_level(logging.WARNING, logger=logger.name), pytest.raises(HTTPException) as refused:
        _list_directories(str(workspace))

    assert refused.value.status_code == 400
    assert "Cannot read directory" in _message_of(refused.value)
    assert [record.getMessage() for record in caplog.records if "Failed to scan directory" in record.getMessage()]
