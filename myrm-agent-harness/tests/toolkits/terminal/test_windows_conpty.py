"""A process on a real Windows ConPTY through pywinpty; the suite runs only on a Windows host."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import psutil
import pytest

from myrm_agent_harness.toolkits.terminal import TerminalSize, open_terminal, terminal_supported

from ._helpers import TIMEOUT_S, WORK_DIR, read_to_end, read_until
from .conftest import Spawn, host_env

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="ConPTY exists on Windows only")

_PING = "ping -n 60 127.0.0.1"


def test_a_windows_host_with_the_terminal_extra_supports_terminals() -> None:
    assert terminal_supported() is True


async def test_the_output_and_the_exit_code_of_a_short_job_arrive(spawn: Spawn) -> None:
    terminal = await spawn(["cmd.exe", "/c", "echo hello & exit 3"])

    assert b"hello" in await read_to_end(terminal)
    assert await asyncio.wait_for(terminal.wait(), TIMEOUT_S) == 3
    assert terminal.returncode == 3


async def test_typed_bytes_reach_the_shell_and_the_shell_ends_on_exit(spawn: Spawn) -> None:
    # The shell gets only the variables it is given, so the one it expands is one of the test's own.
    terminal = await spawn(["cmd.exe"], env={**host_env(), "TERMINAL_PROBE": "probe-value"})
    await read_until(terminal, b">")

    await terminal.write(b"echo typed-%TERMINAL_PROBE%\r")
    await read_until(terminal, b"typed-probe-value")
    await terminal.write(b"exit 0\r")

    assert await asyncio.wait_for(terminal.wait(), TIMEOUT_S) == 0


async def test_the_process_starts_in_the_directory_with_the_environment_it_was_given(
    spawn: Spawn, tmp_path_factory: pytest.TempPathFactory
) -> None:
    directory = tmp_path_factory.mktemp("conpty_cwd")
    terminal = await spawn(
        ["cmd.exe", "/c", "cd & echo %TERMINAL_PROBE%"],
        cwd=directory,
        env={**host_env(), "TERMINAL_PROBE": "probe-value"},
    )

    output = (await read_to_end(terminal)).decode(errors="replace")

    assert str(directory.resolve()).lower() in output.lower()
    assert "probe-value" in output


async def test_the_process_sees_the_requested_size_and_a_resize_reaches_it(spawn: Spawn) -> None:
    terminal = await spawn(["cmd.exe"], size=TerminalSize(columns=100, rows=30))
    await read_until(terminal, b">")
    await terminal.write(b"mode con\r")
    await read_until(terminal, b"100")

    terminal.resize(TerminalSize(columns=120, rows=40))
    await terminal.write(b"mode con\r")

    assert b"120" in await read_until(terminal, b"120")


async def test_ctrl_c_interrupts_the_foreground_job(spawn: Spawn) -> None:
    terminal = await spawn(["cmd.exe", "/c", _PING])
    await read_until(terminal, b"Pinging")

    await terminal.write(b"\x03")

    await asyncio.wait_for(terminal.wait(), TIMEOUT_S)


async def test_close_ends_the_shell_and_everything_it_started(spawn: Spawn) -> None:
    terminal = await spawn(["cmd.exe", "/c", f"{_PING} > nul"])
    await asyncio.sleep(1.0)
    started = psutil.Process(terminal.pid).children(recursive=True)
    assert started, "the shell must have started the job before the terminal is closed"

    await terminal.close(grace_seconds=TIMEOUT_S)

    assert not psutil.pid_exists(terminal.pid)
    assert not [process for process in started if process.is_running()]


async def test_writing_to_a_closed_terminal_is_a_broken_pipe(spawn: Spawn) -> None:
    terminal = await spawn(["cmd.exe"])
    await terminal.close(grace_seconds=TIMEOUT_S)

    with pytest.raises(BrokenPipeError):
        await terminal.write(b"late")


async def test_a_batch_script_found_on_the_path_runs_with_its_arguments_and_reports_its_exit_code(
    spawn: Spawn, tmp_path: Path
) -> None:
    # The command shims that npm puts next to a CLI are batch scripts.
    script_dir = tmp_path / "scripts with spaces"
    script_dir.mkdir()
    (script_dir / "say.cmd").write_text("@echo off\r\necho says %1\r\nexit /b 5\r\n")

    terminal = await spawn(["say", "two words"], env={**host_env(), "PATH": f"{script_dir};{host_env()['PATH']}"})

    assert b'says "two words"' in await read_to_end(terminal)
    assert await asyncio.wait_for(terminal.wait(), TIMEOUT_S) == 5


async def test_a_missing_command_or_directory_is_reported() -> None:
    with pytest.raises(FileNotFoundError):
        await open_terminal(["no-such-command-4731"], cwd=WORK_DIR, env=host_env())
    with pytest.raises(FileNotFoundError):
        await open_terminal(["cmd.exe"], cwd=Path(WORK_DIR) / "no-such-directory", env=host_env())
