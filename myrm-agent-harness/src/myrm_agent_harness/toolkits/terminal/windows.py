"""Windows terminal: a process on a ConPTY pseudo console, driven through pywinpty.

[INPUT]
- winpty::PtyProcess, WinptyError (POS: pywinpty's pseudo console; the ``terminal`` extra installs it on Windows)
- toolkits.terminal.output_buffer::OutputBuffer (POS: flow control between the console reader and the consumer)
- toolkits.terminal.types::Terminal, TerminalSize, TerminalUnavailableError (POS: platform-neutral contract)
- utils.os_compat::kill_process_group (POS: ends a process tree with taskkill)

[OUTPUT]
- WindowsTerminal: the Terminal of a Windows host
- spawn_windows_terminal: start a process on a new pseudo console

[POS]
pywinpty reads and writes with blocking calls, so a thread of its own pumps the console output into the event loop and
a one-worker executor performs the writes in order; neither blocks the loop. Windows has no SIGHUP: closing the
terminal ends the whole process tree at once. pywinpty hands out text, so output is encoded to UTF-8 and input is
decoded from it.
"""

from __future__ import annotations

import asyncio
import codecs
import contextlib
import logging
import os
import shutil
import threading
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Protocol

from myrm_agent_harness.toolkits.terminal.output_buffer import OutputBuffer
from myrm_agent_harness.toolkits.terminal.types import Terminal, TerminalSize, TerminalUnavailableError
from myrm_agent_harness.utils import os_compat

logger = logging.getLogger(__name__)

_READ_SIZE = 16 * 1024
_HIGH_WATER_BYTES = 1024 * 1024
# What close() reports when the process tree was killed but its exit was never observed.
_UNKNOWN_EXIT_CODE = -1


class _PtyProcess(Protocol):
    """The part of ``winpty.PtyProcess`` this module uses."""

    pid: int

    def read(self, size: int = ...) -> str: ...

    def write(self, s: str) -> int: ...

    def setwinsize(self, rows: int, cols: int) -> None: ...

    def wait(self) -> int | None: ...

    def close(self, force: bool = ...) -> None: ...


class WindowsTerminal(Terminal):
    """A process on a ConPTY; the terminal owns the pywinpty process."""

    def __init__(self, process: _PtyProcess) -> None:
        self._loop = asyncio.get_running_loop()
        self._pty = process
        self._input_decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self._returncode: int | None = None
        self._exited = asyncio.Event()
        self._closed = False
        self._write_lock = asyncio.Lock()
        self._writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="terminal-writer")
        # Set while the reader thread may read; the flow control of the output buffer clears it.
        self._may_read = threading.Event()
        self._may_read.set()
        self._output = OutputBuffer(high_water=_HIGH_WATER_BYTES, pause=self._may_read.clear, resume=self._may_read.set)
        threading.Thread(target=self._pump, name="terminal-reader", daemon=True).start()

    @property
    def pid(self) -> int:
        return self._pty.pid

    @property
    def returncode(self) -> int | None:
        return self._returncode

    async def read(self) -> bytes:
        return await self._output.read()

    async def write(self, data: bytes) -> None:
        async with self._write_lock:
            if self._closed or self._returncode is not None:
                raise BrokenPipeError("The terminal is closed")
            text = self._input_decoder.decode(data)
            if not text:
                return
            try:
                await self._loop.run_in_executor(self._writer, self._pty.write, text)
            except (EOFError, OSError) as exc:
                raise BrokenPipeError(f"The terminal no longer accepts input: {exc}") from exc

    def resize(self, size: TerminalSize) -> None:
        if self._closed or self._returncode is not None:
            return
        # pywinpty raises its own error types; a resize that races the exit has nobody left to tell.
        with contextlib.suppress(Exception):
            self._pty.setwinsize(size.rows, size.columns)

    async def wait(self) -> int:
        await self._exited.wait()
        return self._result()

    async def close(self, *, grace_seconds: float = 1.0) -> int:
        if not self._closed:
            self._closed = True
            # The output of a closing terminal has no reader any more; the thread keeps reading and the output is
            # dropped, so that the thread is never held back and sees the console end.
            self._may_read.set()
            try:
                if self._returncode is None:
                    await asyncio.to_thread(os_compat.kill_process_group, self._pty.pid)
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(self._exited.wait(), timeout=grace_seconds)
            finally:
                self._writer.shutdown(wait=False, cancel_futures=True)
                await asyncio.to_thread(_close_pty, self._pty)
        return self._result()

    def _result(self) -> int:
        return _UNKNOWN_EXIT_CODE if self._returncode is None else self._returncode

    def _pump(self) -> None:
        """Reader thread: move console output into the event loop until the console closes, then report the exit."""
        try:
            while True:
                self._may_read.wait()
                text = self._pty.read(_READ_SIZE)
                if text:
                    self._post(self._accept, text.encode("utf-8"))
        except Exception:
            # EOFError is the regular end of the console; pywinpty raises other errors when it is closed under a read.
            logger.debug("Terminal console read ended", exc_info=True)
        self._post(self._finish, self._exit_code())

    def _exit_code(self) -> int:
        with contextlib.suppress(Exception):
            code = self._pty.wait()
            if code is not None:
                return code
        return _UNKNOWN_EXIT_CODE

    def _post(self, callback: Callable[..., None], *args: object) -> None:
        # The loop is gone when the host shut down before the console closed; nobody reads the output then.
        with contextlib.suppress(RuntimeError):
            self._loop.call_soon_threadsafe(callback, *args)

    def _accept(self, data: bytes) -> None:
        if not self._closed:
            self._output.feed(data)

    def _finish(self, returncode: int) -> None:
        self._returncode = returncode
        self._output.finish()
        self._exited.set()


def _close_pty(process: _PtyProcess) -> None:
    # pywinpty sleeps while it closes, so this runs off the event loop.
    with contextlib.suppress(Exception):
        process.close(force=True)


def _executable(argv0: str, env: Mapping[str, str]) -> str:
    """Resolve the command the way Windows does: case-insensitive PATH and PATHEXT."""
    search_path = next((value for key, value in env.items() if key.upper() == "PATH"), os.defpath)
    resolved = shutil.which(argv0, path=search_path)
    if resolved is None:
        raise FileNotFoundError(f"Command not found: {argv0}")
    return resolved


async def spawn_windows_terminal(
    argv: Sequence[str], *, cwd: Path, env: Mapping[str, str], size: TerminalSize
) -> WindowsTerminal:
    """Start ``argv`` on a new pseudo console and return the terminal that drives it."""
    try:
        from winpty import PtyProcess, WinptyError
    except ImportError as exc:
        raise TerminalUnavailableError(
            "Terminals on Windows need pywinpty: install myrm-agent-harness with the terminal extra"
        ) from exc
    command = _executable(argv[0], env)
    try:
        process: _PtyProcess = await asyncio.to_thread(
            PtyProcess.spawn, [command, *argv[1:]], cwd=str(cwd), env=dict(env), dimensions=(size.rows, size.columns)
        )
    except WinptyError as exc:
        raise TerminalUnavailableError(f"The host cannot start a pseudo console: {exc}") from exc
    try:
        return WindowsTerminal(process)
    except BaseException:
        await asyncio.to_thread(os_compat.kill_process_group, process.pid)
        await asyncio.to_thread(_close_pty, process)
        raise
