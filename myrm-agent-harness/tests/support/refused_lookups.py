"""Make the file system refuse the lookup of chosen paths, the way it does for a directory the user may not read.

[INPUT]
- os.stat (POS: the call ``os.path.isfile``, ``os.path.isdir`` and ``Path.is_file`` reach, wrapped)
- genericpath.isfile / isdir (POS: the ``os.stat``-based answers every POSIX host gives, put back in place of the native
  ones Windows uses)

[OUTPUT]
- refuse_lookups: from now on ``os.stat`` raises ``PermissionError(EACCES)`` for the given paths and for everything
  below them (a bytes path is judged by its text, a file descriptor is never refused), and ``os.path.isfile`` /
  ``isdir`` answer through it on every host

[POS]
Lets a test pin "an entry the user may not read is skipped, not raised" on every host, without file modes: a user with
elevated rights reads a directory whose mode forbids it, and Windows answers ``isfile`` without ``os.stat``. The patches
go through ``monkeypatch`` and are undone at the end of the test.
"""

from __future__ import annotations

import errno
import genericpath
import os
from pathlib import Path

import pytest


def refuse_lookups(monkeypatch: pytest.MonkeyPatch, *paths: Path) -> None:
    """From now on ``os.stat`` raises ``PermissionError`` for ``paths`` and for everything below them."""
    refused = [str(path) for path in paths]
    real_stat = os.stat

    def stat(
        path: int | str | bytes | os.PathLike[str] | os.PathLike[bytes],
        *,
        dir_fd: int | None = None,
        follow_symlinks: bool = True,
    ) -> os.stat_result:
        # A file descriptor names no path, so nothing about it can be refused.
        if not isinstance(path, int):
            text = os.fsdecode(path)
            if any(text == entry or text.startswith(entry + os.sep) for entry in refused):
                raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), text)
        return real_stat(path, dir_fd=dir_fd, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(os, "stat", stat)
    monkeypatch.setattr(os.path, "isfile", genericpath.isfile)
    monkeypatch.setattr(os.path, "isdir", genericpath.isdir)
