"""The exclusive file lock: real contention between descriptors, and the Windows protocol against a fake msvcrt."""

from __future__ import annotations

import errno
import importlib
import os
import sys
import threading
import types
from pathlib import Path

import pytest

from myrm_agent_harness.utils import file_lock

_WINDOWS_LOCK_OFFSET = 0x7FFFFFFF


def test_a_second_descriptor_is_refused_until_the_first_unlocks(tmp_path: Path) -> None:
    path = tmp_path / "data.lock"
    first = os.open(path, os.O_CREAT | os.O_RDWR)
    second = os.open(path, os.O_RDWR)
    try:
        assert file_lock.try_lock_exclusive(first)
        assert not file_lock.try_lock_exclusive(second)
        file_lock.unlock(first)
        assert file_lock.try_lock_exclusive(second)
        file_lock.unlock(second)
    finally:
        os.close(first)
        os.close(second)


def test_lock_exclusive_waits_for_the_holder(tmp_path: Path) -> None:
    path = tmp_path / "data.lock"
    holder = os.open(path, os.O_CREAT | os.O_RDWR)
    acquired = threading.Event()

    def wait_for_the_lock() -> None:
        fd = os.open(path, os.O_RDWR)
        try:
            file_lock.lock_exclusive(fd)
            acquired.set()
            file_lock.unlock(fd)
        finally:
            os.close(fd)

    assert file_lock.try_lock_exclusive(holder)
    waiter = threading.Thread(target=wait_for_the_lock)
    waiter.start()
    try:
        assert not acquired.wait(0.2)
        file_lock.unlock(holder)
        assert acquired.wait(5)
    finally:
        # Closing the holder releases its lock on every platform, so a failed assertion cannot leave the waiter blocked.
        os.close(holder)
        waiter.join(5)


def test_exclusive_lock_creates_its_lock_file_and_releases_it(tmp_path: Path) -> None:
    path = tmp_path / "data.lock"
    with file_lock.exclusive_lock(path):
        assert path.exists()
    with file_lock.exclusive_lock(path):
        pass
    probe = os.open(path, os.O_RDWR)
    try:
        assert file_lock.try_lock_exclusive(probe)
        file_lock.unlock(probe)
    finally:
        os.close(probe)


@pytest.mark.skipif(sys.platform == "win32", reason="the real Windows lock is exercised by the tests above")
def test_the_windows_branch_locks_one_byte_far_from_the_data(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # (mode, length, offset of the lock) of every call the branch makes to msvcrt.locking
    calls: list[tuple[int, int, int]] = []
    refusals: list[OSError] = []

    def locking(fd: int, mode: int, length: int) -> None:
        calls.append((mode, length, os.lseek(fd, 0, os.SEEK_CUR)))
        if refusals:
            raise refusals.pop()

    fake_msvcrt = types.SimpleNamespace(LK_NBLCK=2, LK_UNLCK=0, locking=locking)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "msvcrt", fake_msvcrt)
    # The Windows branch reads errno.EDEADLOCK at import, and macOS's errno lacks it; Windows' CRT value is 36.
    monkeypatch.setattr(errno, "EDEADLOCK", 36, raising=False)
    windows = importlib.reload(file_lock)
    try:
        fd = os.open(tmp_path / "data.lock", os.O_CREAT | os.O_RDWR)
        try:
            os.write(fd, b"data")
            assert windows.try_lock_exclusive(fd)
            assert os.lseek(fd, 0, os.SEEK_CUR) == 4  # the lock leaves the write position where it was

            refusals.append(OSError(errno.EACCES, "held by another handle"))
            assert not windows.try_lock_exclusive(fd)

            refusals.append(OSError(errno.EINVAL, "bad descriptor"))
            with pytest.raises(OSError, match="bad descriptor"):
                windows.try_lock_exclusive(fd)

            windows.unlock(fd)
        finally:
            os.close(fd)
    finally:
        monkeypatch.undo()
        importlib.reload(file_lock)

    assert calls == [
        (2, 1, _WINDOWS_LOCK_OFFSET),
        (2, 1, _WINDOWS_LOCK_OFFSET),
        (2, 1, _WINDOWS_LOCK_OFFSET),
        (0, 1, _WINDOWS_LOCK_OFFSET),
    ]
