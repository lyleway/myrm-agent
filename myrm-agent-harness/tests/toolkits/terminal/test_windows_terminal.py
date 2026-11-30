"""The Windows adapter: reader thread, encoding, writes, exit code and cleanup, against a double of pywinpty."""

from __future__ import annotations

import asyncio
import os
import signal
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.terminal import TerminalSize, TerminalUnavailableError
from myrm_agent_harness.toolkits.terminal import windows as windows_module
from myrm_agent_harness.toolkits.terminal.windows import WindowsTerminal, spawn_windows_terminal
from myrm_agent_harness.utils import os_compat

from ._helpers import TIMEOUT_S, WORK_DIR, read_to_end, read_until
from .fake_winpty import FakePtyProcess, FakeWinptyError, winpty_module

_SIZE = TerminalSize(columns=100, rows=30)


@pytest.fixture(autouse=True)
def fake_pywinpty(monkeypatch: pytest.MonkeyPatch) -> None:
    FakePtyProcess.spawned.clear()
    FakePtyProcess.spawn_error = None
    monkeypatch.setitem(sys.modules, "winpty", winpty_module())


@pytest.fixture
def program(tmp_path: Path) -> Path:
    """The program the tests start, alone in a directory. Windows finds a program by its extension (PATHEXT)."""
    path = tmp_path / ("shell.exe" if os.name == "nt" else "shell")
    path.write_text("#!/bin/sh\n")
    path.chmod(0o755)
    return path


@pytest.fixture
def path_dir(program: Path) -> Path:
    """A directory on PATH that holds the program the tests start."""
    return program.parent


async def _open(path_dir: Path) -> tuple[WindowsTerminal, FakePtyProcess]:
    terminal = await spawn_windows_terminal(["shell", "--flag"], cwd=WORK_DIR, env={"Path": str(path_dir)}, size=_SIZE)
    return terminal, FakePtyProcess.spawned[-1]


async def _until(condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(TIMEOUT_S):
        while not condition():
            await asyncio.sleep(0.01)


async def test_the_command_starts_in_the_directory_with_the_environment_and_the_window_size(
    path_dir: Path, program: Path
) -> None:
    terminal, pty = await _open(path_dir)

    # Windows spells the extension as PATHEXT does and ignores case.
    assert [os.path.normcase(pty.argv[0]), *pty.argv[1:]] == [os.path.normcase(str(program)), "--flag"], (
        "the command is resolved through the PATH of the environment"
    )
    assert pty.cwd == str(WORK_DIR)
    assert pty.env == {"Path": str(path_dir)}
    assert pty.dimensions == (30, 100), "pywinpty takes rows first, columns second"
    assert terminal.pid == pty.pid

    pty.exit(0)
    await terminal.close()


async def test_output_arrives_as_utf8_bytes_in_order(path_dir: Path) -> None:
    terminal, pty = await _open(path_dir)
    pty.emit("héllo ")
    pty.emit("世界")

    assert await read_until(terminal, "世界".encode()) == "héllo 世界".encode()

    pty.exit(0)
    await terminal.close()


async def test_the_end_of_the_console_ends_the_output_after_what_was_queued_and_reports_the_exit_code(
    path_dir: Path,
) -> None:
    terminal, pty = await _open(path_dir)
    pty.emit("last words")
    pty.exit(7)

    assert await read_to_end(terminal) == b"last words"
    assert await asyncio.wait_for(terminal.wait(), TIMEOUT_S) == 7
    assert terminal.returncode == 7


async def test_an_exit_code_that_cannot_be_read_is_reported_as_unknown(path_dir: Path) -> None:
    terminal, pty = await _open(path_dir)
    pty.wait_error = OSError("process handle is gone")
    pty.exit(0)

    assert await asyncio.wait_for(terminal.wait(), TIMEOUT_S) == -1


async def test_the_terminal_has_no_exit_code_while_the_process_runs(path_dir: Path) -> None:
    terminal, pty = await _open(path_dir)

    assert terminal.returncode is None

    pty.exit(0)
    await terminal.close()


async def test_typed_bytes_reach_the_console_as_text_and_a_split_character_is_reassembled(path_dir: Path) -> None:
    terminal, pty = await _open(path_dir)
    encoded = "你".encode()

    await terminal.write(b"dir\r")
    await terminal.write(encoded[:2])
    await terminal.write(encoded[2:])
    await terminal.write(b"")

    # An incomplete character waits for its last byte; no bytes at all write nothing.
    assert pty.written == ["dir\r", "你"]

    pty.exit(0)
    await terminal.close()


async def test_writes_are_delivered_in_the_order_they_were_made(path_dir: Path) -> None:
    terminal, pty = await _open(path_dir)

    await asyncio.gather(*(terminal.write(f"{index};".encode()) for index in range(20)))

    assert pty.written == [f"{index};" for index in range(20)]

    pty.exit(0)
    await terminal.close()


async def test_writing_after_the_process_exited_or_the_terminal_closed_is_a_broken_pipe(path_dir: Path) -> None:
    exited, exited_pty = await _open(path_dir)
    exited_pty.exit(0)
    await asyncio.wait_for(exited.wait(), TIMEOUT_S)
    closed, closed_pty = await _open(path_dir)
    closed_pty.exit(0)
    await closed.close()

    for terminal in (exited, closed):
        with pytest.raises(BrokenPipeError):
            await terminal.write(b"late")


async def test_a_console_that_refuses_input_is_a_broken_pipe(path_dir: Path) -> None:
    terminal, pty = await _open(path_dir)
    pty.write_error = EOFError("Pty is closed")

    with pytest.raises(BrokenPipeError):
        await terminal.write(b"x")

    pty.exit(0)
    await terminal.close()


async def test_a_resize_reaches_the_console_rows_first(path_dir: Path) -> None:
    terminal, pty = await _open(path_dir)

    terminal.resize(TerminalSize(columns=120, rows=40))

    assert pty.window_sizes == [(40, 120)]

    pty.exit(0)
    await terminal.close()


async def test_a_resize_that_fails_or_comes_after_the_exit_is_ignored(path_dir: Path) -> None:
    terminal, pty = await _open(path_dir)
    pty.resize_error = FakeWinptyError("console is gone")
    terminal.resize(TerminalSize(columns=90, rows=20))

    pty.resize_error = None
    pty.exit(0)
    await asyncio.wait_for(terminal.wait(), TIMEOUT_S)
    terminal.resize(TerminalSize(columns=91, rows=21))

    assert pty.window_sizes == []


async def test_close_ends_the_whole_process_tree_and_releases_the_console(
    path_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    terminal, pty = await _open(path_dir)
    killed: list[int] = []

    def kill_tree(pid: int, sig: int = os_compat.SIGKILL) -> None:
        killed.append(pid)
        pty.exit(1)

    monkeypatch.setattr(os_compat, "kill_process_group", kill_tree)

    assert await terminal.close(grace_seconds=TIMEOUT_S) == 1
    assert killed == [pty.pid]
    assert pty.closed_with == [True]
    assert await terminal.close() == 1, "closing again changes nothing"
    assert killed == [pty.pid]


async def test_close_of_a_terminal_whose_process_already_exited_kills_nothing(
    path_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    terminal, pty = await _open(path_dir)
    monkeypatch.setattr(
        os_compat, "kill_process_group", lambda pid, sig=os_compat.SIGKILL: pytest.fail("nothing to kill")
    )
    pty.exit(5)
    await asyncio.wait_for(terminal.wait(), TIMEOUT_S)

    assert await terminal.close() == 5
    assert pty.closed_with == [True]


async def test_close_reports_an_unknown_exit_code_when_the_exit_is_never_seen(
    path_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    terminal, pty = await _open(path_dir)
    monkeypatch.setattr(os_compat, "kill_process_group", lambda pid, sig=os_compat.SIGKILL: None)

    started = time.monotonic()
    assert await terminal.close(grace_seconds=0.2) == -1
    assert time.monotonic() - started < TIMEOUT_S

    pty.exit(0)


async def test_a_process_that_writes_faster_than_it_is_read_is_held_back(
    path_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(windows_module, "_HIGH_WATER_BYTES", 100)
    terminal, pty = await _open(path_dir)
    chunk = "x" * 70

    pty.emit(chunk)
    pty.emit(chunk)  # 140 bytes are queued: the reader pauses
    await _until(lambda: pty.delivered == 2)
    await asyncio.sleep(0.1)  # the pause takes effect on the event loop
    pty.emit(chunk)  # taken only by a read that began before the pause
    await asyncio.sleep(0.3)
    taken = pty.delivered
    pty.emit(chunk)
    await asyncio.sleep(0.3)
    assert pty.delivered == taken, "the reader does not read while the consumer is behind"

    for _ in range(taken):
        assert await terminal.read() == chunk.encode()
    await _until(lambda: pty.delivered == 4)
    for _ in range(4 - taken):
        assert await terminal.read() == chunk.encode()

    pty.exit(0)
    await terminal.close()


async def test_closing_releases_a_reader_that_flow_control_had_paused(
    path_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(windows_module, "_HIGH_WATER_BYTES", 100)
    monkeypatch.setattr(os_compat, "kill_process_group", lambda pid, sig=os_compat.SIGKILL: None)
    known = set(threading.enumerate())
    terminal, pty = await _open(path_dir)
    (reader,) = (t for t in threading.enumerate() if t not in known and t.name == "terminal-reader")
    pty.emit("x" * 120)  # past the mark: the reader pauses
    await _until(lambda: pty.delivered == 1)
    await asyncio.sleep(0.1)  # the pause takes effect on the event loop, after the next read has begun
    pty.emit("y")  # taken when the thread's read began before the pause, held back otherwise
    await asyncio.sleep(0.3)
    taken = pty.delivered
    pty.emit("z")
    await asyncio.sleep(0.3)
    assert pty.delivered == taken, "the thread waits at the gate while the consumer is behind"

    await terminal.close(grace_seconds=0.2)
    pty.exit(0)  # the process is gone, so the thread's last call returns once it reads the end of the console

    await _until(lambda: not reader.is_alive())


async def test_output_a_closing_terminal_receives_is_dropped(path_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    terminal, pty = await _open(path_dir)

    def kill_and_print(pid: int, sig: signal.Signals = os_compat.SIGKILL) -> None:
        pty.emit("goodbye")
        pty.exit(3)

    monkeypatch.setattr(os_compat, "kill_process_group", kill_and_print)

    assert await terminal.close() == 3

    assert await read_to_end(terminal) == b"", "what the console printed while closing has no reader"


async def test_a_host_without_pywinpty_is_told_how_to_get_it(path_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "winpty", None)

    with pytest.raises(TerminalUnavailableError, match="terminal extra"):
        await _open(path_dir)


async def test_a_pseudo_console_that_cannot_start_is_reported_as_unavailable(path_dir: Path) -> None:
    FakePtyProcess.spawn_error = FakeWinptyError("Unable to create pseudoconsole")

    with pytest.raises(TerminalUnavailableError, match="Unable to create pseudoconsole"):
        await _open(path_dir)


async def test_a_command_that_is_not_on_the_path_is_not_found(path_dir: Path) -> None:
    with pytest.raises(FileNotFoundError, match="no-such-tool"):
        await spawn_windows_terminal(["no-such-tool"], cwd=WORK_DIR, env={"PATH": str(path_dir)}, size=_SIZE)
