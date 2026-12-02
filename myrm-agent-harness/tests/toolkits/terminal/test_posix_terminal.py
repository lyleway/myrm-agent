"""A process on a real POSIX pty: what it writes, what it is typed, the size it sees, and how it ends."""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import time
from typing import cast

import psutil
import pytest

from myrm_agent_harness.toolkits.terminal import Terminal, TerminalSize, open_terminal
from myrm_agent_harness.toolkits.terminal import posix as posix_module
from tests.support.marked_processes import kill_marked, process_alive, wait_until

from ._helpers import TIMEOUT_S, WORK_DIR, python_argv, read_to_end, read_until
from .conftest import Spawn, host_env

pytestmark = pytest.mark.skipif(os.name == "nt", reason="POSIX pty; the Windows ConPTY has its own suite")

_RAW_MODE = "stty raw -echo; "


def _master_fd(terminal: Terminal) -> int:
    return cast(posix_module.PosixTerminal, terminal)._fd


def _watched(fd: int) -> bool:
    """Whether the running loop still watches ``fd``. One that is closed while watched makes the next pty that is given
    the same number fail to register on Linux, and the loop of a server outlives every terminal."""
    selector = asyncio.get_running_loop()._selector  # type: ignore[attr-defined]
    return fd in selector.get_map()


async def _open_descriptors_once_the_closers_are_done(limit: int) -> int:
    """How many descriptors this process holds once it holds no more than ``limit``, or after five seconds.

    The host's end of a pty is closed on a thread of its own, which can still be running when ``close`` returns, so a
    count taken at once may include it.
    """
    me = psutil.Process()
    with contextlib.suppress(TimeoutError):
        await wait_until(lambda: me.num_fds() <= limit, timeout=5)
    return me.num_fds()


async def test_the_output_and_the_exit_code_of_a_short_job_arrive(spawn: Spawn) -> None:
    terminal = await spawn(["/bin/sh", "-c", "printf hello; exit 3"])

    assert await read_to_end(terminal) == b"hello"
    assert await terminal.wait() == 3
    assert terminal.returncode == 3


async def test_typed_bytes_reach_the_process_and_come_back_echoed(spawn: Spawn) -> None:
    terminal = await spawn(["/bin/cat"])

    await terminal.write(b"abc\n")

    # The terminal echoes the typed line, then cat prints it.
    assert await read_until(terminal, b"abc\r\nabc\r\n") == b"abc\r\nabc\r\n"


async def test_the_process_leads_its_own_session_and_the_pty_is_its_controlling_terminal(spawn: Spawn) -> None:
    code = (
        "import os; os.close(os.open('/dev/tty', os.O_RDWR));"
        "print('ctty', os.getsid(0) == os.getpid(), os.tcgetpgrp(0) == os.getpgrp())"
    )
    terminal = await spawn(python_argv(code))

    # /dev/tty only opens for a process that has a controlling terminal; the job is in the terminal's foreground.
    assert b"ctty True True" in await read_to_end(terminal)
    assert await terminal.wait() == 0


async def test_the_process_is_told_it_runs_on_an_xterm(spawn: Spawn) -> None:
    terminal = await spawn(["/bin/sh", "-c", "echo $TERM"])

    assert await read_to_end(terminal) == b"xterm-256color\r\n"


async def test_a_term_the_caller_sets_is_left_alone(spawn: Spawn) -> None:
    terminal = await spawn(["/bin/sh", "-c", "echo $TERM"], env={**host_env(), "TERM": "vt100"})

    assert await read_to_end(terminal) == b"vt100\r\n"


async def test_a_process_is_not_told_that_a_pipeline_started_its_host(spawn: Spawn) -> None:
    # A host that runs in a pipeline has CI set; the terminal's process is a person's, and a CLI that sees the marker
    # would not start interactively.
    env = {
        **host_env(),
        "CI": "true",
        "CONTINUOUS_INTEGRATION": "true",
        "CI_JOB_ID": "7",
        "GITHUB_ACTIONS": "true",
        "KEEP": "kept",
    }
    terminal = await spawn(
        [
            "/bin/sh",
            "-c",
            'echo "[${CI-unset}][${CONTINUOUS_INTEGRATION-unset}][${CI_JOB_ID-unset}][${GITHUB_ACTIONS-unset}][$KEEP]"',
        ],
        env=env,
    )

    assert await read_to_end(terminal) == b"[unset][unset][unset][unset][kept]\r\n"


async def test_the_process_starts_in_the_requested_directory(
    spawn: Spawn, tmp_path_factory: pytest.TempPathFactory
) -> None:
    directory = tmp_path_factory.mktemp("terminal_cwd")
    terminal = await spawn(["/bin/sh", "-c", "pwd -P"], cwd=directory)

    assert (await read_to_end(terminal)).strip().decode() == str(directory.resolve())


async def test_the_process_sees_the_requested_size_and_a_resize_reaches_it(spawn: Spawn) -> None:
    terminal = await spawn(
        ["/bin/sh", "-c", "stty size; read line; stty size"], size=TerminalSize(columns=100, rows=30)
    )
    await read_until(terminal, b"30 100\r\n")

    terminal.resize(TerminalSize(columns=120, rows=40))
    await terminal.write(b"\n")

    assert b"40 120\r\n" in await read_to_end(terminal)


async def test_a_resize_tells_the_foreground_job_through_sigwinch(spawn: Spawn) -> None:
    code = (
        "import os, signal, time\n"
        "signal.signal(signal.SIGWINCH, lambda *_: print('winch', os.get_terminal_size().columns, flush=True))\n"
        "print('ready', flush=True)\n"
        "time.sleep(30)\n"
    )
    terminal = await spawn(python_argv(code))
    await read_until(terminal, b"ready")

    terminal.resize(TerminalSize(columns=132, rows=50))

    assert b"winch 132" in await read_until(terminal, b"winch 132")


async def test_ctrl_c_interrupts_the_foreground_job(spawn: Spawn) -> None:
    terminal = await spawn(python_argv("import time; print('ready', flush=True); time.sleep(60)"))
    await read_until(terminal, b"ready")

    await terminal.write(b"\x03")

    # The line discipline turns the byte into SIGINT for the foreground group; Python dies of KeyboardInterrupt.
    assert await asyncio.wait_for(terminal.wait(), TIMEOUT_S) != 0


async def test_bytes_that_are_not_text_pass_through_unchanged(spawn: Spawn) -> None:
    terminal = await spawn(python_argv("import os; os.write(1, b'\\xff\\xfe\\x00\\x80')"))

    assert await read_to_end(terminal) == b"\xff\xfe\x00\x80"


async def test_output_written_just_before_the_process_exits_is_not_lost(spawn: Spawn) -> None:
    terminal = await spawn(python_argv("import sys; sys.stdout.write('x' * 300_000)"))

    assert len(await read_to_end(terminal)) == 300_000


def _pause_the_reader_after_its_first_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """The reader reads sixteen bytes, and the output buffer then holds the reader back until the consumer reads."""
    monkeypatch.setattr(posix_module, "_READ_SIZE", 16)
    monkeypatch.setattr(posix_module, "_HIGH_WATER_BYTES", 2)


async def test_a_consumer_that_reads_late_still_gets_everything_the_process_wrote(
    spawn: Spawn, monkeypatch: pytest.MonkeyPatch
) -> None:
    _pause_the_reader_after_its_first_read(monkeypatch)
    terminal = await spawn(python_argv("print('x' * 1000, 'end')"))
    await asyncio.sleep(1.0)  # Linux lets the process exit now; macOS holds its exit until the output is read

    assert await read_to_end(terminal) == b"x" * 1000 + b" end\r\n"
    assert await terminal.wait() == 0


async def test_output_the_kernel_still_held_behind_a_paused_reader_is_collected_when_the_process_exits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import pty

    _pause_the_reader_after_its_first_read(monkeypatch)
    master_fd, slave_fd = pty.openpty()
    # A process with a controlling terminal does not exit on macOS before its output is read, so this one has none: it
    # exits while the output waits in the kernel, as every process does on Linux.
    process = await asyncio.create_subprocess_exec(
        *python_argv("print('x' * 1000, 'end')"),
        stdin=slave_fd,
        stdout=slave_fd,
        stderr=slave_fd,
        env=host_env(),
        start_new_session=True,
    )
    terminal = posix_module.PosixTerminal(process, master_fd, slave_fd)
    try:
        await asyncio.wait_for(terminal.wait(), TIMEOUT_S)

        assert await read_to_end(terminal) == b"x" * 1000 + b" end\r\n"
    finally:
        await terminal.close(grace_seconds=0.2)


async def test_the_output_ends_with_the_process_even_when_a_job_it_left_keeps_the_pty_open(spawn: Spawn) -> None:
    marker = "4731.31"
    try:
        # A job that ignores the hang-up the shell's exit sends (as one started with nohup does) outlives the shell.
        terminal = await spawn(["/bin/sh", "-c", f"trap '' HUP; sleep {marker} & echo started"])

        assert await read_to_end(terminal) == b"started\r\n"
        assert await terminal.wait() == 0
        # The shell has only forked the job when it reports; the job is found by its command line once it has exec'd.
        await wait_until(lambda: process_alive(marker))
    finally:
        kill_marked(marker)


async def test_input_larger_than_the_pty_buffer_is_delivered_in_full(spawn: Spawn) -> None:
    size = 1_000_000
    terminal = await spawn(["/bin/sh", "-c", f"{_RAW_MODE}head -c {size} | wc -c"])
    await asyncio.sleep(0.3)  # the shell switches the pty to raw mode before the bytes arrive

    await asyncio.wait_for(terminal.write(b"a" * size), TIMEOUT_S)

    assert (await read_to_end(terminal)).strip() == str(size).encode()


async def test_concurrent_writes_do_not_interleave(spawn: Spawn) -> None:
    size = 200_000
    terminal = await spawn(["/bin/sh", "-c", f"{_RAW_MODE}head -c {2 * size}"])
    await asyncio.sleep(0.3)

    await asyncio.gather(terminal.write(b"a" * size), terminal.write(b"b" * size))

    received = await read_to_end(terminal)
    assert received in {b"a" * size + b"b" * size, b"b" * size + b"a" * size}


async def test_a_process_that_writes_faster_than_it_is_read_does_not_grow_this_process(spawn: Spawn) -> None:
    me = psutil.Process()
    before = me.memory_info().rss
    terminal = await spawn(["yes"])

    await asyncio.sleep(1.5)  # nothing reads: an unbounded buffer would hold everything `yes` wrote meanwhile

    assert me.memory_info().rss - before < 64 * 1024 * 1024
    assert (await terminal.read()) != b"", "the held-back output is still there to read"


async def test_close_hangs_up_the_shell_and_the_jobs_it_started(spawn: Spawn) -> None:
    marker = "4731.32"
    try:
        terminal = await spawn(["/bin/bash", "-i"])
        await terminal.write(f"sleep {marker} &\n".encode())
        await wait_until(lambda: process_alive(marker))

        started = time.monotonic()
        code = await terminal.close(grace_seconds=5.0)

        assert code == -signal.SIGHUP, "the shell answers the hang-up that a closing terminal window sends"
        assert time.monotonic() - started < 4.0, "an interactive shell exits on SIGHUP, it does not wait for SIGKILL"
        assert not process_alive(marker)
    finally:
        kill_marked(marker)


async def test_close_kills_what_ignores_the_hang_up_after_the_grace_period(spawn: Spawn) -> None:
    marker = "4731.33"
    try:
        terminal = await spawn(["/bin/sh", "-c", f"trap '' HUP TERM; sleep {marker}"])
        await wait_until(lambda: process_alive(marker))

        code = await terminal.close(grace_seconds=0.3)

        assert code == -signal.SIGKILL
        assert not process_alive(marker)
    finally:
        kill_marked(marker)


async def test_a_process_whose_output_nobody_reads_is_held_back_at_the_buffer_limit(spawn: Spawn) -> None:
    terminal = cast(posix_module.PosixTerminal, await spawn(["yes"]))
    await wait_until(lambda: terminal._output.size >= 512 * 1024)

    await asyncio.sleep(2.0)  # `yes` writes about ten megabytes in this time, unless the reader is held back

    assert terminal._output.size <= 1280 * 1024


async def test_close_ends_a_process_whose_output_nobody_reads(spawn: Spawn) -> None:
    terminal = await spawn(["yes"])
    await asyncio.sleep(0.5)  # the reader has paused and the process is blocked in its own write

    assert await asyncio.wait_for(terminal.close(grace_seconds=2.0), TIMEOUT_S) == -signal.SIGHUP


async def test_close_ends_a_process_that_cannot_exit_before_its_output_is_read(
    spawn: Spawn, monkeypatch: pytest.MonkeyPatch
) -> None:
    _pause_the_reader_after_its_first_read(monkeypatch)
    terminal = await spawn(["/bin/sh", "-c", "printf '%01000d' 0; sleep 30"])
    await asyncio.sleep(0.5)  # the reader has paused behind the unread output

    assert await asyncio.wait_for(terminal.close(grace_seconds=2.0), TIMEOUT_S) == -signal.SIGHUP


async def test_a_close_that_is_cancelled_still_stops_the_process_and_releases_the_pty(spawn: Spawn) -> None:
    marker = "4731.34"
    me = psutil.Process()
    try:
        before = me.num_fds()
        terminal = await spawn(["/bin/sh", "-c", f"trap '' HUP TERM; sleep {marker}"])
        await wait_until(lambda: process_alive(marker))
        closing = asyncio.ensure_future(terminal.close(grace_seconds=60.0))
        await asyncio.sleep(0.3)  # the hang-up and the polite signal are ignored, so close waits out the grace period
        closing.cancel()
        with pytest.raises(asyncio.CancelledError):
            await closing

        await wait_until(lambda: not process_alive(marker))
        assert terminal.returncode is not None or await terminal.wait() == -signal.SIGKILL
        assert await _open_descriptors_once_the_closers_are_done(before) <= before
    finally:
        kill_marked(marker)


async def test_closing_twice_returns_the_same_exit_code(spawn: Spawn) -> None:
    terminal = await spawn(["/bin/sh", "-c", "exit 4"])
    await read_to_end(terminal)

    assert await terminal.close() == 4
    assert await terminal.close() == 4


async def test_output_written_before_close_is_still_readable_after_it(spawn: Spawn) -> None:
    terminal = await spawn(["/bin/sh", "-c", "echo kept; sleep 30"])
    await read_until(terminal, b"kept")

    await terminal.close(grace_seconds=0.2)

    assert await read_to_end(terminal) == b""


async def test_writing_to_a_closed_terminal_is_a_broken_pipe(spawn: Spawn) -> None:
    terminal = await spawn(["/bin/cat"])
    await terminal.close(grace_seconds=0.2)

    with pytest.raises(BrokenPipeError):
        await terminal.write(b"late")


async def test_writing_to_a_process_that_has_exited_is_a_broken_pipe(spawn: Spawn) -> None:
    terminal = await spawn(["/bin/sh", "-c", "exit 0"])
    await terminal.wait()

    # Whether the kernel refuses a write to a pty whose process is gone differs between hosts; the terminal does not.
    with pytest.raises(BrokenPipeError):
        await terminal.write(b"x")


class _LenientKernel:
    """The ``os`` module as on a kernel that takes input for a pty whose process is gone, as Linux does."""

    def __getattr__(self, name: str) -> object:
        return getattr(os, name)

    @staticmethod
    def write(_fd: int, data: bytes | memoryview) -> int:
        return len(data)


async def test_input_is_refused_once_the_process_has_exited_whatever_the_kernel_does(
    spawn: Spawn, monkeypatch: pytest.MonkeyPatch
) -> None:
    terminal = await spawn(["/bin/sh", "-c", "exit 0"])
    await terminal.wait()
    monkeypatch.setattr(posix_module, "os", _LenientKernel())

    with pytest.raises(BrokenPipeError):
        await terminal.write(b"x")


async def test_input_is_refused_once_the_process_has_exited_when_a_job_it_left_keeps_the_pty_open(spawn: Spawn) -> None:
    marker = "4731.37"
    try:
        terminal = await spawn(["/bin/sh", "-c", f"trap '' HUP; sleep {marker} & exit 0"])
        assert await terminal.wait() == 0
        await wait_until(lambda: process_alive(marker))

        with pytest.raises(BrokenPipeError):
            await terminal.write(b"x")
    finally:
        kill_marked(marker)


async def test_a_write_that_waits_for_the_pty_ends_when_the_process_exits(
    spawn: Spawn, monkeypatch: pytest.MonkeyPatch
) -> None:
    terminal = await spawn(["/bin/sh", "-c", f"{_RAW_MODE}sleep 1"])
    await asyncio.sleep(0.3)
    # Whether and when a kernel reports a pty whose process is gone differs between hosts; the end of the write must not
    # wait for it to, so the loop is told to hear nothing from the descriptor.
    monkeypatch.setattr(asyncio.get_running_loop(), "add_writer", lambda *_args: None)
    writing = asyncio.ensure_future(terminal.write(b"z" * 5_000_000))
    await asyncio.sleep(0.3)
    assert not writing.done()

    with pytest.raises(BrokenPipeError):
        await asyncio.wait_for(writing, TIMEOUT_S)


async def test_a_resize_after_the_process_ended_is_ignored(spawn: Spawn) -> None:
    terminal = await spawn(["/bin/sh", "-c", "exit 0"])
    await terminal.close()

    terminal.resize(TerminalSize(columns=90, rows=20))


async def test_closing_while_a_write_waits_for_the_pty_ends_the_write(spawn: Spawn) -> None:
    # Raw mode and a process that never reads: the pty buffer fills, and a canonical-mode pty would drop the excess.
    terminal = await spawn(["/bin/sh", "-c", f"{_RAW_MODE}sleep 30"])
    fd = _master_fd(terminal)
    await asyncio.sleep(0.3)
    writing = asyncio.ensure_future(terminal.write(b"z" * 5_000_000))
    await asyncio.sleep(0.3)
    assert not writing.done()
    assert _watched(fd), "the write waits for the descriptor to become writable"

    await terminal.close(grace_seconds=0.2)

    with pytest.raises(BrokenPipeError):
        await asyncio.wait_for(writing, TIMEOUT_S)
    assert not _watched(fd)


async def test_a_cancelled_close_still_ends_a_waiting_write(spawn: Spawn) -> None:
    marker = "4731.35"
    try:
        # Neither signal moves the process, so close waits out its grace period while the write waits for the pty.
        terminal = await spawn(["/bin/sh", "-c", f"{_RAW_MODE}trap '' HUP TERM; sleep {marker}"])
        fd = _master_fd(terminal)
        await wait_until(lambda: process_alive(marker))
        writing = asyncio.ensure_future(terminal.write(b"z" * 5_000_000))
        closing = asyncio.ensure_future(terminal.close(grace_seconds=60.0))
        await asyncio.sleep(0.3)
        assert not writing.done()

        # The cancelled close releases the pty before the process is gone to hang it up, so nothing else wakes the write.
        closing.cancel()
        with pytest.raises(asyncio.CancelledError):
            await closing

        with pytest.raises(BrokenPipeError):
            await asyncio.wait_for(writing, TIMEOUT_S)
        assert not _watched(fd)
    finally:
        kill_marked(marker)


async def test_output_a_closing_terminal_receives_is_dropped(spawn: Spawn) -> None:
    terminal = await spawn(
        ["/bin/sh", "-c", "trap 'echo goodbye; exit 7' HUP; echo ready; while :; do sleep 0.1; done"]
    )
    await read_until(terminal, b"ready")

    assert await terminal.close(grace_seconds=5.0) == 7, "the process answered the hang-up by exiting"

    assert await read_to_end(terminal) == b"", "what it printed while closing has no reader"


async def test_a_missing_command_or_directory_is_reported_and_no_descriptor_leaks() -> None:
    me = psutil.Process()
    before = me.num_fds()

    with pytest.raises(FileNotFoundError):
        await open_terminal(["/no/such/command"], cwd=WORK_DIR, env=host_env())
    with pytest.raises(FileNotFoundError):
        await open_terminal(["/bin/sh"], cwd=WORK_DIR / "no-such-directory", env=host_env())

    assert me.num_fds() == before


async def test_the_host_lets_go_of_the_slave_end_once_the_process_has_exited(spawn: Spawn) -> None:
    me = psutil.Process()
    before = me.num_fds()
    terminal = await spawn(["/bin/sh", "-c", "exit 0"])
    await read_to_end(terminal)

    assert await _open_descriptors_once_the_closers_are_done(before + 1) <= before + 1, "only the master end is left"
    await terminal.close()


async def test_closing_every_terminal_releases_its_descriptors(spawn: Spawn) -> None:
    me = psutil.Process()
    before = me.num_fds()
    terminals = [await spawn(["/bin/cat"]) for _ in range(5)]

    for terminal in terminals:
        await terminal.close(grace_seconds=0.2)

    assert await _open_descriptors_once_the_closers_are_done(before) <= before
