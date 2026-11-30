"""The entry of the toolkit: argument checks, the platform it opens a terminal on, and what a host without ptys reports."""

from __future__ import annotations

import errno
import importlib.util
import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.terminal import (
    DEFAULT_TERM,
    TerminalSize,
    TerminalUnavailableError,
    open_terminal,
    terminal_supported,
)
from myrm_agent_harness.toolkits.terminal import factory as factory_module
from myrm_agent_harness.toolkits.terminal import posix as posix_module
from myrm_agent_harness.toolkits.terminal import windows as windows_module

from ._helpers import WORK_DIR


class _Spawn:
    """Stands in for a platform's spawn function and records what the factory handed it."""

    def __init__(self) -> None:
        self.calls: list[tuple[Sequence[str], Path, Mapping[str, str], TerminalSize]] = []

    async def __call__(self, argv: Sequence[str], *, cwd: Path, env: Mapping[str, str], size: TerminalSize) -> object:
        self.calls.append((argv, cwd, env, size))
        return self


async def test_an_empty_command_is_refused() -> None:
    with pytest.raises(ValueError, match="command"):
        await open_terminal([], cwd=WORK_DIR, env={})


async def test_a_working_directory_that_does_not_exist_is_refused(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="working directory"):
        await open_terminal(["shell"], cwd=tmp_path / "missing", env={})


async def test_a_posix_host_opens_the_terminal_on_a_pty(monkeypatch: pytest.MonkeyPatch) -> None:
    spawn = _Spawn()
    monkeypatch.setattr(factory_module, "IS_WIN", False)
    monkeypatch.setattr(posix_module, "spawn_posix_terminal", spawn)

    await open_terminal(["sh", "-l"], cwd=WORK_DIR, env={"HOME": "/h"}, size=TerminalSize(columns=90, rows=20))

    assert spawn.calls == [
        (["sh", "-l"], WORK_DIR, {"TERM": DEFAULT_TERM, "HOME": "/h"}, TerminalSize(columns=90, rows=20))
    ]


async def test_a_windows_host_opens_the_terminal_on_a_pseudo_console(monkeypatch: pytest.MonkeyPatch) -> None:
    spawn = _Spawn()
    monkeypatch.setattr(factory_module, "IS_WIN", True)
    monkeypatch.setattr(windows_module, "spawn_windows_terminal", spawn)

    await open_terminal(["cmd"], cwd=WORK_DIR, env={})

    assert spawn.calls == [(["cmd"], WORK_DIR, {"TERM": DEFAULT_TERM}, TerminalSize())]


@pytest.mark.parametrize(
    "marker",
    [
        "CI",
        "ci",
        "CONTINUOUS_INTEGRATION",
        "CI_TOKEN",
        "Ci_Job_Id",
        "GITHUB_ACTIONS",
        "GITLAB_CI",
        "CIRCLECI",
        "TRAVIS",
        "BUILDKITE",
        "JENKINS_URL",
        "TF_BUILD",
        "TEAMCITY_VERSION",
        "APPVEYOR",
        "DRONE",
    ],
)
async def test_the_signs_that_a_pipeline_started_the_host_do_not_reach_the_process(
    monkeypatch: pytest.MonkeyPatch, marker: str
) -> None:
    spawn = _Spawn()
    monkeypatch.setattr(factory_module, "IS_WIN", False)
    monkeypatch.setattr(posix_module, "spawn_posix_terminal", spawn)

    await open_terminal(["sh"], cwd=WORK_DIR, env={"HOME": "/h", marker: "true"})

    assert spawn.calls[0][2] == {"TERM": DEFAULT_TERM, "HOME": "/h"}


async def test_a_name_that_only_resembles_a_pipeline_marker_is_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    spawn = _Spawn()
    monkeypatch.setattr(factory_module, "IS_WIN", False)
    monkeypatch.setattr(posix_module, "spawn_posix_terminal", spawn)
    similar = {"MY_CI_HOME": "/ci", "CITY": "x", "GITHUB_WORKSPACE": "/w", "DRONE_HOME": "/d", "SOCIAL": "1"}

    await open_terminal(["sh"], cwd=WORK_DIR, env=similar)

    assert spawn.calls[0][2] == {"TERM": DEFAULT_TERM, **similar}


async def test_a_term_the_caller_sets_wins_over_the_default(monkeypatch: pytest.MonkeyPatch) -> None:
    spawn = _Spawn()
    monkeypatch.setattr(factory_module, "IS_WIN", False)
    monkeypatch.setattr(posix_module, "spawn_posix_terminal", spawn)

    await open_terminal(["sh"], cwd=WORK_DIR, env={"TERM": "vt100"})

    assert spawn.calls[0][2] == {"TERM": "vt100"}


def test_a_posix_host_always_supports_terminals(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(factory_module, "IS_WIN", False)

    assert terminal_supported() is True


def test_a_windows_host_supports_terminals_when_pywinpty_is_installed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(factory_module, "IS_WIN", True)
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: object() if name == "winpty" else None)
    assert terminal_supported() is True

    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None)
    assert terminal_supported() is False


@pytest.mark.skipif(os.name == "nt", reason="the POSIX pty facility")
async def test_a_host_that_cannot_create_a_pty_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    import pty

    def no_ptys() -> tuple[int, int]:
        raise OSError(errno.ENOENT, "no pty devices")

    monkeypatch.setattr(pty, "openpty", no_ptys)

    with pytest.raises(TerminalUnavailableError, match="no pty devices"):
        await open_terminal([sys.executable], cwd=WORK_DIR, env={})
