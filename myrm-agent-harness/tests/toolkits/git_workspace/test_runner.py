"""The one place the toolkit starts a process: bounded, detached from any terminal, ended as a group.

[INPUT]
- toolkits.git_workspace.runner (POS: run_process / run_git / merge_lock / git_environment / delivery_errors)

[OUTPUT]
- Real processes: a timeout ends the whole group including a grandchild that holds the pipes, and a descendant that left
  the group cannot keep the caller waiting; the child has no stdin, whatever the caller's own stdin is;
  its output is kept up to a cap and flagged when cut, even for a process that never stops writing; git runs in the C
  locale with no prompt; a merge lock is per repository; a timeout or a refused repository inside a delivery step is a
  ``DeliveryError`` and nothing else is.

[POS]
Enforcement tests for ``runner``: every other module's safety rests on these three properties.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import sys
import time
from pathlib import Path

import pytest

from myrm_agent_harness.core.security.safe_git import GitHardeningError
from myrm_agent_harness.toolkits.git_workspace.runner import (
    delivery_errors,
    git_environment,
    merge_lock,
    run_git,
    run_process,
)
from myrm_agent_harness.toolkits.git_workspace.types import MESSAGE_CHARS, DeliveryError, DeliveryFailure

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="needs POSIX shell")


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@posix_only
async def test_a_timeout_ends_the_whole_group_and_returns_promptly(tmp_path: Path) -> None:
    pidfile = tmp_path / "grandchild.pid"
    started = time.monotonic()

    with pytest.raises(TimeoutError):
        await run_process(
            ["sh", "-c", f"sleep 60 & echo $! > '{pidfile}'; wait"], cwd=str(tmp_path), env=os.environ, timeout=1.0
        )

    assert time.monotonic() - started < 10, "a grandchild holding the pipes must not keep the caller waiting"
    grandchild = int(pidfile.read_text())
    for _ in range(40):
        if not _alive(grandchild):
            break
        await asyncio.sleep(0.05)
    assert not _alive(grandchild)


@posix_only
async def test_output_past_the_cap_is_dropped_and_flagged_on_either_pipe(tmp_path: Path) -> None:
    script = "head -c 100000 /dev/zero | tr '\\0' x; head -c 50000 /dev/zero | tr '\\0' y >&2"

    result = await run_process(["sh", "-c", script], cwd=str(tmp_path), env=os.environ, timeout=10.0, max_bytes=1000)

    assert (result.stdout, result.stderr) == ("x" * 1000, "y" * 1000)
    assert result.truncated is True
    assert result.returncode == 0


@posix_only
async def test_output_within_the_cap_is_kept_whole_and_not_flagged(tmp_path: Path) -> None:
    result = await run_process(["sh", "-c", "echo out; echo err >&2"], cwd=str(tmp_path), env=os.environ, timeout=10.0)

    assert (result.stdout, result.stderr, result.truncated) == ("out\n", "err\n", False)


def _end(pidfile: Path) -> None:
    """Whatever a test left running: a regression must not leave a process writing without end."""
    with contextlib.suppress(OSError, ValueError):
        os.kill(int(pidfile.read_text()), signal.SIGKILL)


@posix_only
async def test_a_process_that_never_stops_writing_ends_at_its_deadline(tmp_path: Path) -> None:
    pidfile = tmp_path / "writer.pid"
    started = time.monotonic()

    try:
        with pytest.raises(TimeoutError):
            await run_process(
                ["sh", "-c", f"echo $$ > '{pidfile}'; exec yes"],
                cwd=str(tmp_path),
                env=os.environ,
                timeout=1.0,
                max_bytes=10_000,
            )

        assert time.monotonic() - started < 10
        writer = int(pidfile.read_text())
        for _ in range(40):
            if not _alive(writer):
                break
            await asyncio.sleep(0.05)
        assert not _alive(writer)
    finally:
        _end(pidfile)


@posix_only
async def test_a_descendant_that_left_the_group_cannot_keep_the_caller_waiting(tmp_path: Path) -> None:
    pidfile = tmp_path / "escaped.pid"
    escape = tmp_path / "escape.py"
    escape.write_text(
        f"import os, time\nos.setsid()\nopen({str(pidfile)!r}, 'w').write(str(os.getpid()))\ntime.sleep(120)\n"
    )
    started = time.monotonic()

    try:
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(
                run_process(
                    ["sh", "-c", f"'{sys.executable}' '{escape}' & wait"],
                    cwd=str(tmp_path),
                    env=os.environ,
                    timeout=1.0,
                ),
                timeout=30,
            )

        # The group is ended and the pipes it left open are given a few seconds to close, no longer.
        assert time.monotonic() - started < 15
    finally:
        _end(pidfile)


@posix_only
async def test_a_git_command_keeps_the_cap_it_is_given(repo: Path) -> None:
    for index in range(30):
        (repo / f"file-{index:02}.txt").write_text("x")

    result = await run_git(("status", "--porcelain", "-z"), cwd=str(repo), timeout=10.0, max_bytes=100)

    assert result.truncated is True
    assert len(result.stdout) == 100


@posix_only
async def test_the_child_has_no_stdin_to_wait_on(tmp_path: Path) -> None:
    # The caller's own stdin is an open pipe that never delivers a byte nor an end: a child that inherited it would wait.
    read_end, write_end = os.pipe()
    saved = os.dup(0)
    os.dup2(read_end, 0)
    try:
        result = await run_process(["cat"], cwd=str(tmp_path), env=os.environ, timeout=5.0)
    finally:
        os.dup2(saved, 0)
        for descriptor in (saved, read_end, write_end):
            os.close(descriptor)

    assert result.returncode == 0
    assert result.stdout == ""


@posix_only
async def test_output_that_is_not_utf8_is_decoded_not_raised(tmp_path: Path) -> None:
    result = await run_process(["printf", r"a\377b"], cwd=str(tmp_path), env=os.environ, timeout=5.0)

    assert result.stdout == "a\ufffdb"


async def test_git_runs_in_the_c_locale_without_a_prompt(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LANG", "zh_CN.UTF-8")

    environment = git_environment()
    result = await run_git(("env",), cwd=str(repo), timeout=10, config=("alias.env=!env",))

    assert environment["LC_ALL"] == "C"
    assert environment["GIT_OPTIONAL_LOCKS"] == "0"
    assert "GIT_TERMINAL_PROMPT=0" in result.stdout.splitlines()
    assert "LC_ALL=C" in result.stdout.splitlines()


async def test_the_environment_is_read_when_a_command_runs_not_when_the_module_loads(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GIT_WORKSPACE_PROBE", "after-import")

    result = await run_git(("env",), cwd=str(repo), timeout=10, config=("alias.env=!env",))

    assert "GIT_WORKSPACE_PROBE=after-import" in result.stdout.splitlines()


async def test_the_callers_config_follows_the_hardened_overrides(repo: Path) -> None:
    result = await run_git(("config", "--get", "user.name"), cwd=str(repo), timeout=5, config=("user.name=Override",))

    assert result.stdout.strip() == "Override"


async def test_a_command_in_a_missing_directory_raises(tmp_path: Path) -> None:
    with pytest.raises(OSError):
        await run_git(("status",), cwd=str(tmp_path / "missing"), timeout=5)


async def test_one_lock_per_repository_whatever_the_spelling(repo: Path, tmp_path: Path) -> None:
    link = tmp_path / "link"
    link.symlink_to(repo)

    assert merge_lock(str(repo)) is merge_lock(str(link))
    assert merge_lock(str(repo)) is not merge_lock(str(tmp_path))


def test_a_timeout_and_a_refused_repository_are_the_delivery_errors_a_person_is_told() -> None:
    with pytest.raises(DeliveryError) as timed_out, delivery_errors():
        raise TimeoutError
    with pytest.raises(DeliveryError) as refused, delivery_errors():
        raise GitHardeningError("x" * 1000)

    assert timed_out.value.reason is DeliveryFailure.TIMEOUT
    assert refused.value.reason is DeliveryFailure.UNSAFE_REPOSITORY
    assert len(refused.value.message) == MESSAGE_CHARS


def test_a_delivery_error_passes_through_and_any_other_exception_is_not_swallowed() -> None:
    with pytest.raises(DeliveryError) as raised, delivery_errors():
        raise DeliveryError(DeliveryFailure.REJECTED, "kept as it was")
    assert (raised.value.reason, raised.value.message) == (DeliveryFailure.REJECTED, "kept as it was")

    with pytest.raises(FileNotFoundError), delivery_errors():
        raise FileNotFoundError
