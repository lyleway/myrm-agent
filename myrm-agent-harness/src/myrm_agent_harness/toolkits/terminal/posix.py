"""POSIX terminal: a process on a pty that is its controlling terminal.

[INPUT]
- toolkits.code_execution.session.process_tree::kill_process_tree (POS: ends a shell and everything it started)
- toolkits.terminal.output_buffer::OutputBuffer (POS: flow control between the pty reader and the consumer)
- toolkits.terminal.types::Terminal, TerminalSize, TerminalUnavailableError (POS: platform-neutral contract)
- utils.os_compat::kill_spawned_group, SIGKILL (POS: cross-platform process-group control)

[OUTPUT]
- PosixTerminal: the Terminal of a POSIX host
- spawn_posix_terminal: start a process on a new pty

[POS]
The process leads a session of its own and holds the pty as its controlling terminal, so the line discipline turns
Ctrl-C into SIGINT for the foreground job and the shell does job control. Output is read on the event loop without a
thread; once the process has exited, what it wrote is read before the output ends, whether or not a job it left behind
still holds the pty open. The host keeps its own end of the pty open until then: the kernel throws away output that
nobody has read when the last holder of the pty goes. The master descriptor is non-blocking, and input a full
terminal cannot take yet waits for the descriptor to become writable.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import struct
import threading
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from myrm_agent_harness.toolkits.code_execution.session.process_tree import kill_process_tree
from myrm_agent_harness.toolkits.terminal.output_buffer import OutputBuffer
from myrm_agent_harness.toolkits.terminal.types import Terminal, TerminalSize, TerminalUnavailableError
from myrm_agent_harness.utils import os_compat

_READ_SIZE = 64 * 1024
# Past this much unread output the pty is no longer read, so the process blocks in its own write.
_HIGH_WATER_BYTES = 1024 * 1024


def _set_window_size(master_fd: int, size: TerminalSize) -> None:
    import fcntl
    import termios

    fcntl.ioctl(master_fd, termios.TIOCSWINSZ, struct.pack("HHHH", size.rows, size.columns, 0, 0))


def _controlling_terminal_hook(slave_fd: int) -> Callable[[], None]:
    """Build the hook that runs in the child between fork and exec and makes the pty its controlling terminal.

    Event loops differ in what they have done to the child when the hook runs: the default loop has made the pty its
    standard input and started a session if asked to, uvloop has done neither yet. So the hook starts the session itself
    and names the pty by its descriptor, which both loops keep open in the child until the exec.

    Everything the hook touches is bound before the fork: the child runs no import machinery and takes no lock that
    another thread of this process could hold.
    """
    import fcntl
    import termios

    setsid, ioctl, request = os.setsid, fcntl.ioctl, termios.TIOCSCTTY

    def make_controlling_terminal() -> None:
        setsid()
        ioctl(slave_fd, request, 0)

    return make_controlling_terminal


def _close_quietly(fd: int) -> None:
    with contextlib.suppress(OSError):
        os.close(fd)


class PosixTerminal(Terminal):
    """A process on a POSIX pty; the terminal owns both descriptors of the pty."""

    def __init__(self, process: asyncio.subprocess.Process, master_fd: int, slave_fd: int) -> None:
        self._loop = asyncio.get_running_loop()
        self._process = process
        self._fd = master_fd
        self._slave_fd = slave_fd
        self._closed = False
        self._reading = False
        self._ended = False
        self._write_lock = asyncio.Lock()
        self._writable: asyncio.Future[None] | None = None
        self._output = OutputBuffer(high_water=_HIGH_WATER_BYTES, pause=self._stop_reading, resume=self._start_reading)
        os.set_blocking(master_fd, False)
        self._start_reading()
        self._watcher = self._loop.create_task(self._watch_exit(), name="terminal-exit-watcher")

    @property
    def pid(self) -> int:
        return self._process.pid

    @property
    def returncode(self) -> int | None:
        return self._process.returncode

    async def read(self) -> bytes:
        return await self._output.read()

    async def write(self, data: bytes) -> None:
        async with self._write_lock:
            view = memoryview(data)
            while view:
                if self._fd < 0:
                    raise BrokenPipeError("The terminal is closed")
                # Whether the kernel refuses input for a process that is gone differs between hosts, so this does not wait
                # for it to.
                if self._process.returncode is not None:
                    raise BrokenPipeError("The process has exited")
                try:
                    sent = os.write(self._fd, view)
                except BlockingIOError:
                    await self._wait_writable()
                    continue
                except OSError as exc:
                    raise BrokenPipeError(f"The terminal no longer accepts input: {exc}") from exc
                view = view[sent:]

    def resize(self, size: TerminalSize) -> None:
        if self._fd < 0:
            return
        # The slave may already have hung up; a window that changes after the process is gone has nobody to tell.
        with contextlib.suppress(OSError):
            _set_window_size(self._fd, size)

    async def wait(self) -> int:
        return await self._process.wait()

    async def close(self, *, grace_seconds: float = 1.0) -> int:
        if not self._closed:
            self._closed = True
            # The output of a closing terminal has no reader any more. It is still read, and dropped: macOS keeps a
            # process that has output nobody read from exiting, and a paused reader would hold the hang-up for ever.
            self._start_reading()
            try:
                # SIGHUP is what a closing terminal window sends: an interactive shell ignores SIGTERM but hangs up
                # its jobs and exits on SIGHUP.
                await kill_process_tree(
                    self._process, is_windows=False, grace_period=grace_seconds, terminate_signal=os_compat.SIGHUP
                )
                # The watcher reads the output the process wrote before the descriptor goes.
                await self._watcher
            finally:
                if self._process.returncode is None:
                    os_compat.kill_spawned_group(self._process.pid, os_compat.SIGKILL)
                self._release()
        return await self._process.wait()

    def _start_reading(self) -> None:
        if not self._reading and not self._ended:
            self._loop.add_reader(self._fd, self._on_readable)
            self._reading = True

    def _stop_reading(self) -> None:
        if self._reading:
            self._loop.remove_reader(self._fd)
            self._reading = False

    def _on_readable(self) -> None:
        try:
            data = os.read(self._fd, _READ_SIZE)
        except BlockingIOError:
            return
        except OSError:
            # The host holds the slave, so a failing read is a pty that broke, not the end of the output.
            data = b""
        if not data:
            self._end_output()
        elif not self._closed:
            self._output.feed(data)

    def _end_output(self) -> None:
        if self._ended:
            return
        self._ended = True
        self._stop_reading()
        self._output.finish()

    async def _watch_exit(self) -> None:
        await self._process.wait()
        self._drain()
        self._end_output()
        self._fail_waiting_write("The process has exited")
        self._release_slave()

    def _drain(self) -> None:
        """Read what the process wrote before it exited.

        The end of the process ends the output. A job that outlives the shell can keep the pty open for ever, so waiting
        for the pty to hang up would never return; the host's end of the pty is still open, so the kernel still holds
        everything the process wrote, even what the paused reader has not taken yet.
        """
        while not self._ended and self._fd >= 0:
            try:
                data = os.read(self._fd, _READ_SIZE)
            except OSError:  # nothing left to read (BlockingIOError), or a pty that broke
                return
            if not data:
                return
            if not self._closed:
                self._output.feed(data)

    async def _wait_writable(self) -> None:
        ready: asyncio.Future[None] = self._loop.create_future()
        self._writable = ready

        def on_writable() -> None:
            if not ready.done():
                ready.set_result(None)

        self._loop.add_writer(self._fd, on_writable)
        try:
            await ready
        finally:
            self._writable = None
            if self._fd >= 0:
                self._loop.remove_writer(self._fd)

    def _release(self) -> None:
        """Close the master descriptor and wake everything that waits on it."""
        self._end_output()
        self._fail_waiting_write("The terminal is closed")
        if self._fd >= 0:
            fd, self._fd = self._fd, -1
            # The loop must not keep watching a number that the next pty is given: on Linux that makes registering it fail.
            self._loop.remove_writer(fd)
            _close_quietly(fd)

    def _fail_waiting_write(self, reason: str) -> None:
        """End the write that waits for the pty to take more: its bytes have nowhere to go."""
        if self._writable is not None and not self._writable.done():
            self._writable.set_exception(BrokenPipeError(reason))

    def _release_slave(self) -> None:
        """Let go of the host's end of the pty, which is held until the output has been read.

        The last close of a pty with unread output waits for a reader, and the reader runs on the event loop, so the
        close happens on a thread of its own, not on the loop or on the shared executor that a busy server may have
        exhausted.
        """
        if self._slave_fd >= 0:
            fd, self._slave_fd = self._slave_fd, -1
            threading.Thread(target=_close_quietly, args=(fd,), name="terminal-slave-close", daemon=True).start()


async def spawn_posix_terminal(
    argv: Sequence[str], *, cwd: Path, env: Mapping[str, str], size: TerminalSize
) -> PosixTerminal:
    """Start ``argv`` on a new pty and return the terminal that drives it."""
    import pty

    try:
        master_fd, slave_fd = pty.openpty()
    except OSError as exc:
        raise TerminalUnavailableError(f"The host cannot create a pseudo terminal: {exc}") from exc
    master_open = slave_open = True
    try:
        _set_window_size(master_fd, size)
        process = await asyncio.create_subprocess_exec(
            *argv,
            stdin=slave_fd,
            stdout=slave_fd,
            stderr=slave_fd,
            cwd=cwd,
            env=dict(env),
            preexec_fn=_controlling_terminal_hook(slave_fd),
        )
        try:
            terminal = PosixTerminal(process, master_fd, slave_fd)
        except BaseException:
            os_compat.kill_spawned_group(process.pid)
            raise
        master_open = slave_open = False
        return terminal
    finally:
        if master_open:
            _close_quietly(master_fd)
        if slave_open:
            _close_quietly(slave_fd)
