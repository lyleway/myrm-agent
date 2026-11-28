"""A stand-in for pywinpty with the surface the terminal toolkit uses, so the Windows adapter runs on any host.

The real ConPTY is covered by ``test_windows_conpty.py`` on a Windows host; this double pins the adapter's own logic:
the reader thread, the encoding, the write path, the exit code and the cleanup.
"""

from __future__ import annotations

import queue
import threading
import time
from collections.abc import Mapping, Sequence
from types import ModuleType
from typing import ClassVar

_POLL_S = 0.01


class FakeWinptyError(Exception):
    """What pywinpty raises when the pseudo console cannot start."""


class FakePtyProcess:
    """``winpty.PtyProcess``: blocking reads that the test feeds, writes and window sizes that it records."""

    spawned: ClassVar[list[FakePtyProcess]] = []
    spawn_error: ClassVar[Exception | None] = None

    def __init__(
        self, argv: Sequence[str], cwd: str | None, env: Mapping[str, str] | None, dimensions: tuple[int, int]
    ):
        self.argv = list(argv)
        self.cwd = cwd
        self.env = dict(env or {})
        self.dimensions = dimensions
        self.pid = 4242
        self.written: list[str] = []
        self.window_sizes: list[tuple[int, int]] = []
        self.closed_with: list[bool] = []
        self.delivered = 0
        self.exit_status: int | None = None
        self.wait_error: Exception | None = None
        self.write_error: Exception | None = None
        self.resize_error: Exception | None = None
        self._output: queue.Queue[str | None] = queue.Queue()
        self._lock = threading.Lock()

    @classmethod
    def spawn(
        cls,
        argv: Sequence[str],
        cwd: str | None = None,
        env: Mapping[str, str] | None = None,
        dimensions: tuple[int, int] = (24, 80),
        backend: int | None = None,
    ) -> FakePtyProcess:
        if cls.spawn_error is not None:
            raise cls.spawn_error
        process = cls(argv, cwd, env, dimensions)
        cls.spawned.append(process)
        return process

    # The surface the toolkit calls ------------------------------------------------------------------------------

    def read(self, size: int = 1024) -> str:
        item = self._output.get()
        if item is None:
            raise EOFError("Pty is closed")
        with self._lock:
            self.delivered += 1
        return item

    def write(self, s: str) -> int:
        if self.write_error is not None:
            raise self.write_error
        self.written.append(s)
        return len(s)

    def setwinsize(self, rows: int, cols: int) -> None:
        if self.resize_error is not None:
            raise self.resize_error
        self.window_sizes.append((rows, cols))

    def wait(self) -> int | None:
        if self.wait_error is not None:
            raise self.wait_error
        while self.exit_status is None:
            time.sleep(_POLL_S)
        return self.exit_status

    def close(self, force: bool = False) -> None:
        self.closed_with.append(force)
        self._output.put(None)

    # What a test does to the process -----------------------------------------------------------------------------

    def emit(self, text: str) -> None:
        self._output.put(text)

    def exit(self, code: int) -> None:
        """The process ends: the console closes, which ends the read, and the exit status becomes known."""
        self.exit_status = code
        self._output.put(None)


def winpty_module() -> ModuleType:
    module = ModuleType("winpty")
    module.__dict__.update(PtyProcess=FakePtyProcess, WinptyError=FakeWinptyError)
    return module
