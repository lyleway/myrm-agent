"""Pressure both ways on a real POSIX pty: output nobody reads, input the pty cannot take yet, and what a close or an
exit does to a read or a write that waits."""

from __future__ import annotations

import asyncio
import os
import signal
from typing import cast

import psutil
import pytest

from myrm_agent_harness.toolkits.terminal import Terminal
from myrm_agent_harness.toolkits.terminal import posix as posix_module
from tests.support.marked_processes import kill_marked, process_alive, wait_until

from ._helpers import TIMEOUT_S, python_argv, read_to_end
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
