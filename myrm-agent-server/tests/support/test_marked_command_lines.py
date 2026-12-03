"""Unit tests: the lookup of live processes by the marker in their command line survives processes it cannot read."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass

import psutil
import pytest

from tests.support import marked_command_lines
from tests.support.marked_command_lines import processes_with_marker

_MARKER = "marked-command-lines-unit-test-marker"


@dataclass
class _FakeProcess:
    """The part of ``psutil.Process`` the lookup reads: ``cmdline`` and ``status`` answer from what the test gives."""

    pid: int
    cmdline: Callable[[], list[str]]
    status: Callable[[], str] = lambda: psutil.STATUS_RUNNING


def _lookup_over(monkeypatch: pytest.MonkeyPatch, *processes: _FakeProcess) -> list[int]:
    monkeypatch.setattr(psutil, "process_iter", lambda: iter(processes))
    monkeypatch.setattr(marked_command_lines, "_READ_RETRY_SECONDS", 0)
    return processes_with_marker(_MARKER)


def _raise(error: BaseException) -> Callable[[], list[str]]:
    def read() -> list[str]:
        raise error

    return read


def test_a_live_process_carrying_the_marker_is_found_until_it_exits() -> None:
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", _MARKER])
    try:
        assert child.pid in processes_with_marker(_MARKER)
    finally:
        child.kill()
        child.wait()

    assert child.pid not in processes_with_marker(_MARKER)


def test_a_process_whose_command_line_cannot_be_read_does_not_stop_the_lookup(monkeypatch: pytest.MonkeyPatch) -> None:
    refused = _FakeProcess(1, _raise(SystemError("proc_cmdline returned a result with an exception set")))
    ours = _FakeProcess(2, lambda: ["python3", "-c", "pass", _MARKER])

    assert _lookup_over(monkeypatch, refused, ours) == [2]


def test_a_read_that_is_refused_once_is_tried_again_and_the_process_is_found(monkeypatch: pytest.MonkeyPatch) -> None:
    reads: list[int] = []

    def refused_once() -> list[str]:
        reads.append(1)
        if len(reads) == 1:
            raise SystemError("proc_cmdline returned a result with an exception set")
        return ["python3", _MARKER]

    assert _lookup_over(monkeypatch, _FakeProcess(7, refused_once)) == [7]
    assert len(reads) == 2


def test_a_process_that_is_never_readable_is_read_twice_and_then_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    reads: list[int] = []

    def refused() -> list[str]:
        reads.append(1)
        raise SystemError("proc_cmdline returned a result with an exception set")

    assert _lookup_over(monkeypatch, _FakeProcess(7, refused)) == []
    assert len(reads) == 2


@pytest.mark.parametrize(
    "error",
    [psutil.NoSuchProcess(9), psutil.AccessDenied(9), psutil.ZombieProcess(9), PermissionError("not ours")],
    ids=["exited", "access-denied", "zombie-error", "os-error"],
)
def test_a_process_that_exited_or_is_not_ours_to_read_is_skipped_at_once(
    monkeypatch: pytest.MonkeyPatch, error: BaseException
) -> None:
    reads: list[int] = []

    def refused() -> list[str]:
        reads.append(1)
        raise error

    assert _lookup_over(monkeypatch, _FakeProcess(9, refused)) == []
    assert len(reads) == 1


def test_a_zombie_that_still_carries_the_marker_is_not_a_live_process(monkeypatch: pytest.MonkeyPatch) -> None:
    zombie = _FakeProcess(3, lambda: ["python3", _MARKER], status=lambda: psutil.STATUS_ZOMBIE)

    assert _lookup_over(monkeypatch, zombie) == []


def test_only_the_processes_that_carry_the_marker_are_listed(monkeypatch: pytest.MonkeyPatch) -> None:
    other = _FakeProcess(4, lambda: ["python3", "-c", "pass"])
    ours = _FakeProcess(5, lambda: ["python3", "-c", "pass", _MARKER])
    empty = _FakeProcess(6, lambda: [])

    assert _lookup_over(monkeypatch, other, ours, empty) == [5]
