"""Exclusive advisory locks on files, with one contract on POSIX and Windows.

[INPUT]
- fcntl (POS: flock on POSIX)
- msvcrt (POS: byte-range locks on Windows)

[OUTPUT]
- lock_exclusive: block until the descriptor holds the exclusive lock of its file
- try_lock_exclusive: take the exclusive lock without waiting; False while another holder has it
- unlock: release the lock the descriptor holds
- exclusive_lock: hold the exclusive lock of a lock file for the body of a with block

[POS]
Serializes the writers of one file across processes and threads: the event log appends, the toolchain install and the
auth audit log all rely on it. A lock is released when its descriptor closes, so a crashed holder never blocks later
ones. Windows locks are mandatory for the other handles, so they sit at an offset no file reaches: a reader of the
file's own bytes is never refused by a writer's lock.
"""

from __future__ import annotations

import contextlib
import os
import sys
from collections.abc import Iterator
from pathlib import Path

if sys.platform == "win32":
    import errno
    import msvcrt
    import time

    _LOCK_OFFSET = 0x7FFFFFFF
    _POLL_S = 0.01
    # LK_NBLCK refuses with EACCES while another handle holds the byte; LK_LOCK gives up with EDEADLOCK.
    _CONTENDED_ERRNOS = frozenset({errno.EACCES, errno.EDEADLOCK})

    def try_lock_exclusive(fd: int) -> bool:
        position = os.lseek(fd, 0, os.SEEK_CUR)
        os.lseek(fd, _LOCK_OFFSET, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError as error:
            if error.errno in _CONTENDED_ERRNOS:
                return False
            raise
        finally:
            os.lseek(fd, position, os.SEEK_SET)
        return True

    def lock_exclusive(fd: int) -> None:
        while not try_lock_exclusive(fd):
            time.sleep(_POLL_S)

    def unlock(fd: int) -> None:
        position = os.lseek(fd, 0, os.SEEK_CUR)
        os.lseek(fd, _LOCK_OFFSET, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        finally:
            os.lseek(fd, position, os.SEEK_SET)

else:
    import fcntl

    def try_lock_exclusive(fd: int) -> bool:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return True

    def lock_exclusive(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_EX)

    def unlock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)


@contextlib.contextmanager
def exclusive_lock(lock_path: Path) -> Iterator[None]:
    """Hold the exclusive lock of *lock_path*, created when missing, for the body of the block."""
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        lock_exclusive(fd)
        try:
            yield
        finally:
            unlock(fd)
    finally:
        os.close(fd)


__all__ = ["exclusive_lock", "lock_exclusive", "try_lock_exclusive", "unlock"]
