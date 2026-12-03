"""A process on a real POSIX pty: what it writes, what it is typed, the size it sees, and how it ends."""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import time

import psutil
import pytest

from myrm_agent_harness.toolkits.terminal import TerminalSize, open_terminal
from tests.support.marked_processes import kill_marked, process_alive, wait_until

from ._helpers import TIMEOUT_S, WORK_DIR, python_argv, read_to_end, read_until
from .conftest import Spawn, host_env

pytestmark = pytest.mark.skipif(os.name == "nt", reason="POSIX pty; the Windows ConPTY has its own suite")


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


async def test_a_resize_after_the_process_ended_is_ignored(spawn: Spawn) -> None:
    terminal = await spawn(["/bin/sh", "-c", "exit 0"])
    await terminal.close()

    terminal.resize(TerminalSize(columns=90, rows=20))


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
