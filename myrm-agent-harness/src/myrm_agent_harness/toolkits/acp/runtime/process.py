"""A spawned agent process — line-wise stdout, a bounded stderr tail, and the only code that stops it.

Every way a run can end (EOF, an error, a cancelled task, an abandoned stream, a timeout) leaves through the
``spawn_managed_process`` context, which stops a process that is still running. Stopping is idempotent and runs to
completion even when the task awaiting it is cancelled again, and a stop that is cancelled itself (the event loop
closes) sends the SIGKILL at once, so a stopped run never leaves an agent behind.

[INPUT]
- psutil (POS: lists the processes a stopped agent started, including those that left its process group)
- toolkits.acp.runtime.process_session::session_left_by, start_stamp_of (POS: What an agent's session still holds after the agent itself has exited)
- toolkits.acp.runtime.windows_launch::resolve_launch, LaunchRefusedError (POS: The one step between a configured command and CreateProcess: where a bare command name is found on Windows, and what a batch file does to its arguments)
- toolkits.acp.types::AcpError, AcpErrorCode (POS: ACP runtime type definitions layer. Provides all ACP-related core abstractions and data structures, serving as the foundation for the entire ACP module.)
- utils.os_compat::IS_WIN, get_process_group_kwargs, kill_process_group (POS: Unified abstractions for POSIX/Windows differences (file locks, process groups))

[OUTPUT]
- ManagedProcess: a running agent process with ``start_prompt`` / ``send``, ``lines``, ``wait``, ``terminate`` and the facts a run is judged by
- ProcessLaunchError: no process was started because the agent executable does not exist; ``error()`` is the error a turn ends with
- UnsafeLaunchError: no process was started because a batch file cannot be given its arguments as they are
- spawn_managed_process: async context manager that spawns a ManagedProcess and stops it on exit

[POS]
Process ownership of every runtime that starts an agent: CliRuntime (one process per turn, fed one prompt) and
CodexRuntime (one resident process, driven line by line). Knows nothing about the agent's output format or sessions.
The command is resolved to the file Windows runs before it is spawned, so ``gemini`` finds the ``gemini.cmd`` npm wrote.
Stopping ends the agent's process group and, on POSIX, every process the agent started that left that group (Codex
starts each MCP server in a group of its own, which a group signal does not reach). An agent whose input ends and that
leaves by itself is not stopped, but what it started is listed when its input ends and what it left running is ended
when the process is closed. Closing an agent that is gone, whether it left by itself (a crash, the end of a one-shot
turn) or was stopped, ends what its session still holds (POSIX only: Windows names no session after a pid): every
process it started, in whatever group, except one that started a session of its own. That includes what a stopped agent
started after the stop had listed its descendants (Codex 0.173.0 starts an MCP server again while it ignores the SIGTERM).
A one-shot prompt is written to stdin beside the run, not before it: a CLI reads stdin when it is ready (Claude's
stream-json input is read only after its start hooks have run), and a prompt of several MB, an image, waits in the
pipe until then. A run that waited for the write could neither stream nor be stopped in the meantime.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import signal
from collections.abc import AsyncGenerator, AsyncIterator, Sequence
from contextlib import asynccontextmanager

import psutil

from myrm_agent_harness.toolkits.acp.runtime.process_session import session_left_by, start_stamp_of
from myrm_agent_harness.toolkits.acp.runtime.windows_launch import LaunchRefusedError, resolve_launch
from myrm_agent_harness.toolkits.acp.types import AcpError, AcpErrorCode
from myrm_agent_harness.utils.os_compat import IS_WIN, get_process_group_kwargs, kill_process_group

logger = logging.getLogger(__name__)

# One NDJSON line can carry a whole file (a tool result), far past asyncio's 64 KiB default line limit.
_STDOUT_LINE_LIMIT = 16 * 1024 * 1024
_STDERR_TAIL_BYTES = 8 * 1024
_STDERR_READ_BYTES = 4096
_TERMINATE_GRACE_SECONDS = 5.0
# A grandchild that inherited the pipe can keep stderr open after the agent exited; the tail is enough by then.
_STDERR_DRAIN_SECONDS = 2.0
_EXIT_POLL_SECONDS = 0.05
_KILL = getattr(signal, "SIGKILL", signal.SIGTERM)


def _signal_group(pid: int, sig: int) -> None:
    try:
        kill_process_group(pid, sig)
    except OSError:
        logger.debug("managed_process_signal_failed pid=%d signal=%d", pid, sig, exc_info=True)


def _descendants(pid: int) -> list[psutil.Process]:
    """What ``pid`` started and still has. Listed while ``pid`` lives: once it is gone they re-parent to init."""
    if IS_WIN:
        return []  # ``taskkill /T`` ends the whole tree
    try:
        return psutil.Process(pid).children(recursive=True)
    except psutil.Error:
        return []
    except (OSError, SystemError):
        # psutil fails with a plain OSError when the host is out of file descriptors (its Linux scan opens
        # /proc/<pid>/stat of every process) and, on macOS, with SystemError for a process reaped mid-read
        # (giampaolo/psutil#3024). The stop goes on without the descendants rather than not at all.
        logger.warning("managed_process_descendants_unlisted pid=%d", pid, exc_info=True)
        return []


def _signal_strays(strays: Sequence[psutil.Process], sig: int) -> None:
    """Signal ``strays``; one that is already gone, or whose PID was reused, is not an error."""
    for stray in strays:
        try:
            stray.send_signal(sig)
        except psutil.Error:
            pass
        except (OSError, SystemError):  # the failures ``_descendants`` names: the next stray is still signalled
            logger.warning("managed_process_stray_signal_failed pid=%d signal=%d", stray.pid, sig, exc_info=True)


def _is_running(stray: psutil.Process) -> bool:
    """Whether ``stray`` is still the process it was listed as and has not ended (a zombie has)."""
    try:
        return stray.is_running() and stray.status() != psutil.STATUS_ZOMBIE
    except psutil.Error:
        return False
    except (OSError, SystemError):  # the failures ``_descendants`` names: this stray is left alone, the rest are not
        logger.warning("managed_process_stray_unreadable pid=%d", stray.pid, exc_info=True)
        return False


async def _until_gone(strays: Sequence[psutil.Process]) -> None:
    while any(_is_running(stray) for stray in strays):
        await asyncio.sleep(_EXIT_POLL_SECONDS)


class ProcessLaunchError(Exception):
    """The agent executable does not exist, so no process was started."""

    def error(self) -> AcpError:
        """What the turn ends with: guidance to install the agent follows this code."""
        return AcpError(AcpErrorCode.BACKEND_NOT_FOUND, str(self))


class UnsafeLaunchError(ProcessLaunchError):
    """A batch file cannot be given its arguments as they are, so no process was started."""

    def error(self) -> AcpError:
        """A refusal the person can act on, not a missing install: its text is shown as it is."""
        return AcpError(AcpErrorCode.PROCESS_CRASHED, str(self), retryable=False)


class ManagedProcess:
    """One running agent process and its pipes."""

    def __init__(self, process: asyncio.subprocess.Process) -> None:
        self._process = process
        self._stderr_tail = b""
        self._stderr_task = asyncio.create_task(self._drain_stderr())
        self._termination: asyncio.Future[None] | None = None
        self._killed_by_us = False
        self._prompt_writer: asyncio.Task[None] | None = None
        # What the agent had started when its input ended: it re-parents to init when the agent leaves by itself.
        self._strays: list[psutil.Process] = []
        self._stamp = start_stamp_of(process.pid)

    @property
    def returncode(self) -> int | None:
        return self._process.returncode

    @property
    def killed_by_us(self) -> bool:
        """Whether this runtime stopped the process while it was still running (cancel, timeout, shutdown)."""
        return self._killed_by_us

    @property
    def stderr_text(self) -> str:
        """The last few KiB the process wrote to stderr."""
        return self._stderr_tail.decode("utf-8", errors="replace").strip()

    def start_prompt(self, text: str) -> None:
        """Start writing ``text`` to stdin and return at once; stdin is closed once all of it is written.

        The text is encoded here, so a prompt that cannot be encoded fails the caller. The write runs as a task
        that ``close`` ends: a CLI that is not reading yet holds it in ``drain``, and a process that already left
        is not an error.
        """
        stdin = self._process.stdin
        if stdin is not None:
            self._prompt_writer = asyncio.create_task(self._write_prompt(stdin, text.encode("utf-8") + b"\n"))

    async def _write_prompt(self, stdin: asyncio.StreamWriter, data: bytes) -> None:
        try:
            stdin.write(data)
            await stdin.drain()
            stdin.close()
            await stdin.wait_closed()
        except OSError:
            logger.debug("managed_process_left_before_prompt pid=%d", self._process.pid)
        finally:
            with contextlib.suppress(OSError, RuntimeError):
                stdin.close()

    async def send(self, line: str) -> None:
        """Write ``line`` and a newline to the stdin of a process spawned ``interactive``, and wait until it is flushed.

        A whole line is handed to the transport in one call, so lines sent from different tasks never interleave.
        Raises ``OSError`` when the process is not reading any more (it left, or its stdin was closed).
        """
        stdin = self._process.stdin
        if stdin is None or stdin.is_closing():
            raise BrokenPipeError("The process takes no more input")
        stdin.write(line.encode("utf-8") + b"\n")
        await stdin.drain()

    def close_stdin(self) -> None:
        """End the input of an interactive process: a well-behaved agent finishes what it holds and exits.

        What the agent started is listed first, so ``close`` can still end what it leaves running when it exits.
        """
        stdin = self._process.stdin
        if stdin is not None and not stdin.is_closing():
            self._strays = _descendants(self._process.pid)
            with contextlib.suppress(OSError, RuntimeError):
                stdin.close()

    async def lines(self, idle_tick: float | None = None) -> AsyncGenerator[str | None]:
        """Non-empty stdout lines until the process closes its stdout.

        With ``idle_tick`` a ``None`` is yielded each time that many seconds pass without a line, so a caller can
        show that an agent which is silent (one long tool call) is still running. A tick never loses output: a line
        that is only half written stays in the stream buffer and is returned whole once it is complete.
        """
        stdout = self._process.stdout
        if stdout is None:
            return
        while True:
            try:
                raw = await asyncio.wait_for(stdout.readline(), idle_tick)
            except TimeoutError:
                yield None
                continue
            if not raw:
                return
            line = raw.decode("utf-8", errors="replace").strip()
            if line:
                yield line

    async def wait(self) -> int:
        """Wait for the exit code, and for the stderr drain unless a leaked pipe keeps it open."""
        returncode = await self._exit_code()
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(asyncio.shield(self._stderr_task), _STDERR_DRAIN_SECONDS)
        return returncode

    async def _exit_code(self) -> int:
        """The exit code as soon as the transport knows it.

        ``Process.wait()`` resolves only once every pipe is closed, so a grandchild that inherited stderr keeps a
        waiter registered before the exit pending until the grandchild itself ends. The transport's return code
        does not depend on the pipes.
        """
        while (code := self._process.returncode) is None:
            await asyncio.sleep(_EXIT_POLL_SECONDS)
        return code

    async def terminate(self) -> None:
        """Stop the process group and what the agent started outside it: SIGTERM, then SIGKILL after a grace period.

        Safe to call repeatedly.

        The stop runs as its own task and is shielded from the caller, so cancelling the caller does not leave
        the process half-stopped. A stop that is cancelled itself, as a closing event loop does, sends the SIGKILL
        at once instead of after the grace period.
        """
        if self._process.returncode is not None:
            return
        if self._termination is None:
            self._killed_by_us = True
            # Eager: a task the loop has not run yet is cancelled without its body ever starting, so a loop that closes
            # right after a stop was asked for would end with the agent not even signalled. An eager ``Task`` is not
            # given the running loop by default (CPython 3.13 raises ``AttributeError``), hence ``loop``.
            self._termination = asyncio.Task(self._terminate(), loop=asyncio.get_running_loop(), eager_start=True)
        await asyncio.shield(self._termination)

    async def close(self) -> None:
        """Stop the process if it runs, end what it left running, and release the prompt writer and the stderr drain."""
        try:
            if self._process.returncode is None:
                await self.terminate()
            # What is left in the session of an agent that is gone: what one that left by itself (a crash, the end of a
            # one-shot turn) started, and what a stopped one started after the stop had listed its descendants.
            left = session_left_by(self._process.pid, self._stamp)
            self._strays.extend(member for member in left if member not in self._strays)
            await self._end_strays()
        finally:
            self._stderr_task.cancel()
            writer = self._prompt_writer
            if writer is not None and not writer.done():
                writer.cancel()
                await asyncio.wait({writer})

    async def _terminate(self) -> None:
        pid = self._process.pid
        # Listed and signalled before the first ``await``, which an eager task runs inside ``terminate``: a stop that
        # first waited for a worker thread would not reach the agent while the default executor is busy or closed, nor
        # when this task is cancelled at once. The walk is a short read of the process table, so it runs inline.
        strays = _descendants(pid)
        _signal_group(pid, signal.SIGTERM)
        _signal_strays(strays, signal.SIGTERM)
        try:
            await asyncio.wait_for(self._exit_code(), _TERMINATE_GRACE_SECONDS)
        except asyncio.CancelledError:
            # Callers cannot cancel this task (``terminate`` shields it); only a closing event loop does. Nobody waits
            # out the grace period then, so what ignored the SIGTERM is ended now rather than left running.
            _signal_group(pid, _KILL)
            _signal_strays(strays, _KILL)
            raise
        except TimeoutError:
            logger.warning("managed_process_ignored_sigterm pid=%d", pid)
            _signal_group(pid, _KILL)
            _signal_strays(strays, _KILL)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._exit_code(), _TERMINATE_GRACE_SECONDS)
        # The waits above end with the agent: a descendant that is still alive by then is ended here.
        _signal_strays(strays, _KILL)

    async def _end_strays(self) -> None:
        """End what the agent left running when it exited by itself: SIGTERM, then SIGKILL after a grace period."""
        running = [stray for stray in self._strays if _is_running(stray)]
        if not running:
            return
        _signal_strays(running, signal.SIGTERM)
        try:
            await asyncio.wait_for(_until_gone(running), _TERMINATE_GRACE_SECONDS)
        except TimeoutError:
            logger.warning("managed_process_strays_ignored_sigterm pid=%d", self._process.pid)
        finally:
            _signal_strays(running, _KILL)

    async def _drain_stderr(self) -> None:
        stderr = self._process.stderr
        if stderr is None:
            return
        while chunk := await stderr.read(_STDERR_READ_BYTES):
            self._stderr_tail = (self._stderr_tail + chunk)[-_STDERR_TAIL_BYTES:]


@asynccontextmanager
async def spawn_managed_process(
    args: list[str],
    *,
    env: dict[str, str],
    cwd: str,
    stdin_text: str | None = None,
    interactive: bool = False,
) -> AsyncIterator[ManagedProcess]:
    """Spawn ``args`` as its own process group and stop it on exit.

    ``stdin_text`` (the one-shot prompt of a CLI) starts being fed at once and ends the input; ``interactive`` keeps
    stdin open for ``send`` instead. With neither, stdin is empty.
    """
    if interactive and stdin_text is not None:
        raise ValueError("An interactive process takes no initial stdin text")
    try:
        argv = resolve_launch(args[0], args[1:], env)
    except LaunchRefusedError as exc:
        raise UnsafeLaunchError(str(exc)) from exc
    try:
        process = await asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.PIPE if interactive or stdin_text is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            cwd=cwd,
            limit=_STDOUT_LINE_LIMIT,
            **get_process_group_kwargs(),
        )
    except FileNotFoundError as exc:
        # A missing working directory fails the same way; only a missing program means the agent is not installed.
        if not os.path.isdir(cwd):
            raise
        raise ProcessLaunchError(f"CLI executable not found: {args[0]}") from exc
    managed = ManagedProcess(process)
    try:
        if stdin_text is not None:
            managed.start_prompt(stdin_text)
        yield managed
    finally:
        await managed.close()
