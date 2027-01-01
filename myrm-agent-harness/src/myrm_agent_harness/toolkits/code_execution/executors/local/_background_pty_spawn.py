"""Optional POSIX PTY spawn for background bash jobs (PIPE fallback elsewhere).

[INPUT]
- executors.models::AsyncProcessProtocol (POS: subprocess handle protocol)
- utils.os_compat::kill_process_group, kill_spawned_group, SIGKILL (POS: cross-platform process-group control)

[OUTPUT]
- try_spawn_background_pty: Spawn with merged stdout/stderr on a PTY master fd

[POS]
POSIX PTY spawn adapter for interactive CLIs (npm create, python input()); skipped when an OS sandbox wraps the
command or on non-POSIX hosts, where callers fall back to PIPE. A job that exits at once keeps its output (the Linux
EIO hang-up reads as a clean end of stream; the slave descriptor is released on a thread of its own once the reader is
attached), a spawn that fails or is cancelled once the child runs stops the child's process group, closing the
input after an unfinished line sends the end-of-input twice, which is what a terminal in canonical mode needs to end it,
and the line the terminal echoes of such an unfinished line ends before the job's next output, so the two never read as
one token.
"""

from __future__ import annotations

import asyncio
import errno
import logging
import os
import signal
import threading
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path

from myrm_agent_harness.toolkits.code_execution.executors.models import (
    AsyncProcessProtocol,
)
from myrm_agent_harness.utils import os_compat

logger = logging.getLogger(__name__)

_STREAM_LIMIT_BYTES = 8 * 1024 * 1024
_EOT = b"\x04"
# What a BSD or macOS terminal prints back for each EOT it is sent: the two characters ``^D``, then two backspaces that
# erase them.
_EOT_ECHO = b"^D\x08\x08"
# Only the end of a line is compared with what was typed, so memory per line stays bounded however long the line is.
_LINE_END_BYTES = 4096


class _PtyStdinWriter:
    """Write-only stdin shim over a PTY master fd.

    ``close`` ends the job's input with Ctrl-D (EOT). A terminal in canonical mode hands a reader a line that is still
    unfinished on the first EOT and ends the input only on a second one met at the start of a line, so the writer keeps
    the unfinished line it was sent: whether there is one decides how many EOTs ``close`` sends, and the terminal echoes
    that text back, which the reader needs to know to tell the echo from the job's own output.
    """

    def __init__(self, master_fd: int) -> None:
        self._fd = master_fd
        self._closed = False
        self._unfinished = b""

    def unfinished_line(self) -> bytes:
        """The end of the last line the terminal took that no newline or return finished; empty once it is finished."""
        return self._unfinished

    def write(self, data: bytes) -> None:
        if self._closed:
            raise BrokenPipeError("PTY stdin is closed")
        taken = os.write(self._fd, data)
        if taken:
            sent = self._unfinished + data[:taken]
            self._unfinished = sent[max(sent.rfind(b"\n"), sent.rfind(b"\r")) + 1 :][-_LINE_END_BYTES:]

    async def drain(self) -> None:
        await asyncio.sleep(0)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        # Both bytes go out in one write so that they reach the terminal back to back.
        with suppress(OSError):
            os.write(self._fd, _EOT * 2 if self._unfinished else _EOT)

    async def wait_closed(self) -> None:
        return None


def _nothing_typed() -> bytes:
    return b""


class _EchoSeparatedReader(asyncio.StreamReader):
    """The master read side: what the terminal echoed of an unfinished line the model typed ends before the job's output.

    The terminal echoes typed text at once, and when no newline finished it the job's next output continues the same
    line. A digest the job prints after ``HALF_9f3c2a71b0`` then reads ``HALF_9f3c2a71b0DIGEST_6e93743fd2ef``, one long
    token that credential redaction takes for a secret and hides. ``read`` ends the line when the text open at the end of
    the output is what the model typed and printable output follows. A job that does not echo (a password prompt) or a
    terminal that shows the text another way leaves nothing equal to what was typed, and then nothing is added.
    """

    def __init__(self, *, limit: int) -> None:
        super().__init__(limit=limit)
        self._typed = _nothing_typed
        self._open_line = b""  # the end of the line the job has not finished
        self._held = b""  # what was read behind the line end that ``read`` returned ahead of it

    def follow_typing(self, unfinished_line: Callable[[], bytes]) -> None:
        self._typed = unfinished_line

    async def read(self, n: int = -1) -> bytes:
        if self._held:
            size = len(self._held) if n < 0 else n
            chunk, self._held = self._held[:size], self._held[size:]
        else:
            chunk = await super().read(n)
            split = self._output_start_after_the_echo(chunk)
            if split is not None:
                # The line end goes out ahead of the job's output, after the echo of an EOT when one leads the chunk. The
                # rest waits for the next read, so that no chunk is longer than the caller asked for.
                if split:
                    self._held, chunk = b"\n" + chunk[split:], chunk[:split]
                else:
                    self._held, chunk = chunk, b"\n"
        self._keep_the_open_line(chunk)
        return chunk

    def _keep_the_open_line(self, chunk: bytes) -> None:
        """Remember the end of the line the job has not finished, looking no further back than ``_LINE_END_BYTES``."""
        window = max(len(chunk) - _LINE_END_BYTES, 0)
        newline = chunk.rfind(b"\n", window)
        if newline >= 0:
            self._open_line = chunk[newline + 1 :]
        else:
            self._open_line = (self._open_line + chunk[window:])[-_LINE_END_BYTES:]

    def _output_start_after_the_echo(self, chunk: bytes) -> int | None:
        """Where the job's own output begins in ``chunk`` when it follows the echo of the unfinished line, else ``None``."""
        typed = self._typed()
        if not chunk or not typed:
            return None
        start = 0
        while chunk.startswith(_EOT_ECHO, start):
            start += len(_EOT_ECHO)
        # A control byte (a carriage return, an escape sequence) is no output of the job's own.
        if start == len(chunk) or chunk[start] < 0x20 or chunk[start] == 0x7F:
            return None
        line = self._open_line
        while line.endswith(_EOT_ECHO):
            line = line[: -len(_EOT_ECHO)]
        return start if line.endswith(typed) else None


class _PtyProcessWrapper(AsyncProcessProtocol):
    """AsyncProcessProtocol backed by a subprocess attached to a PTY slave."""

    def __init__(
        self,
        proc: asyncio.subprocess.Process,
        *,
        master_fd: int,
        stdout_reader: _EchoSeparatedReader,
        read_transport: asyncio.BaseTransport,
        read_file: object,
    ) -> None:
        self._proc = proc
        self._master_fd = master_fd
        self._stdout_reader = stdout_reader
        self._read_transport = read_transport
        self._read_file = read_file
        self._stdin_writer = _PtyStdinWriter(master_fd)
        stdout_reader.follow_typing(self._stdin_writer.unfinished_line)

    @property
    def stdin(self) -> _PtyStdinWriter:
        return self._stdin_writer

    @property
    def stdout(self) -> asyncio.StreamReader:
        return self._stdout_reader

    @property
    def stderr(self) -> None:
        return None

    async def wait(self) -> int:
        return await self._proc.wait()

    def terminate(self) -> None:
        os_compat.kill_process_group(self._proc.pid, signal.SIGTERM)

    def kill(self) -> None:
        os_compat.kill_process_group(self._proc.pid, os_compat.SIGKILL)


def pty_spawn_eligible(*, sandbox_enabled: bool) -> bool:
    """PTY is only attempted on POSIX hosts without OS-level sandbox wrapping."""
    return os.name != "nt" and not sandbox_enabled


class _PtyReaderProtocol(asyncio.StreamReaderProtocol):
    """Stream protocol that reads the PTY hang-up as a clean end of stream.

    Once the slave side is closed, Linux fails the next master read with EIO (macOS returns EOF).
    asyncio then calls ``StreamReader.set_exception``, which makes every later read raise and
    drops the bytes still buffered, so the tail of a short-lived job's output would be lost.
    """

    def connection_lost(self, exc: Exception | None) -> None:
        if isinstance(exc, OSError) and exc.errno == errno.EIO:
            exc = None
        super().connection_lost(exc)


async def _connect_pty_reader(master_fd: int) -> tuple[_EchoSeparatedReader, asyncio.BaseTransport, object]:
    loop = asyncio.get_running_loop()
    reader = _EchoSeparatedReader(limit=_STREAM_LIMIT_BYTES)
    protocol = _PtyReaderProtocol(reader)
    read_file = os.fdopen(master_fd, "rb", buffering=0)
    try:
        transport, _ = await loop.connect_read_pipe(lambda: protocol, read_file)
    except BaseException:
        read_file.close()
        raise
    return reader, transport, read_file


def _close_quietly(fd: int) -> None:
    with suppress(OSError):
        os.close(fd)


async def try_spawn_background_pty(
    *,
    full_cmd_array: list[str],
    effective_cwd: Path | None,
    env: dict[str, str],
    preexec_fn: Callable[[], None] | None,
    process_group_kwargs: os_compat.ProcessGroupKwargs,
) -> AsyncProcessProtocol | None:
    """Spawn via PTY; returns None when the platform cannot create a PTY pair."""
    import pty  # POSIX-only: a module-level import would make this module unimportable on Windows

    try:
        master_fd, slave_fd = pty.openpty()
    except OSError as exc:
        logger.debug("PTY openpty unavailable: %s", exc)
        return None

    master_open = slave_open = True
    try:
        try:
            proc = await asyncio.create_subprocess_exec(
                *full_cmd_array,
                stdin=slave_fd,
                stdout=slave_fd,
                stderr=slave_fd,
                cwd=str(effective_cwd) if effective_cwd else "/tmp",
                env=env,
                limit=_STREAM_LIMIT_BYTES,
                preexec_fn=preexec_fn,
                **process_group_kwargs,
            )
        except OSError as exc:
            logger.warning("PTY subprocess spawn failed: %s", exc)
            return None

        # The file object that the reader wraps around the master owns that descriptor from here on.
        master_open = False
        try:
            stdout_reader, read_transport, read_file = await _connect_pty_reader(master_fd)
            # A child that has already finished leaves this process holding the last descriptor of the slave. Closing it
            # then waits until the master's reader has taken what the child wrote, and macOS discards that output when
            # the wait runs out. The reader runs on this loop, so the close must not block it. A thread of its own does
            # the close, not the shared default executor: a spawn must never wait for a worker that a busy executor
            # holds.
            threading.Thread(target=_close_quietly, args=(slave_fd,), name="pty-slave-close", daemon=True).start()
            slave_open = False
        except BaseException:
            # The job runs and no wrapper owns it yet, so nothing would ever stop it. The hang-up of the master that
            # closes with the reader does not reach a job that ignores SIGHUP, as one started with ``nohup`` does.
            os_compat.kill_spawned_group(proc.pid)
            raise
    finally:
        if master_open:
            _close_quietly(master_fd)
        if slave_open:
            _close_quietly(slave_fd)

    logger.info(" [LocalExecutor] Background PTY spawn pid=%s", proc.pid)
    return _PtyProcessWrapper(
        proc,
        master_fd=master_fd,
        stdout_reader=stdout_reader,
        read_transport=read_transport,
        read_file=read_file,
    )


__all__ = ["pty_spawn_eligible", "try_spawn_background_pty"]
