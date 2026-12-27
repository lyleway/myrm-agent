"""``AcpRuntime`` starts the command that was configured the way Windows resolves it: a bare name finds the file npm wrote,
and a batch file that cannot take its arguments is refused before anything starts.

The platform is switched to Windows for the rules (``windows_launch``); the agent is the scripted one, behind a stand-in
program that the rules resolve, so the turn is a real ACP exchange with a real child process.
"""

from __future__ import annotations

import logging
import os
import stat
import sys
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.acp.drivers import DriverSpec
from myrm_agent_harness.toolkits.acp.runtime import windows_launch
from myrm_agent_harness.toolkits.acp.runtime.pool import RuntimePool
from myrm_agent_harness.toolkits.acp.types import AcpErrorCode, RuntimeConfig, RuntimeEventType
from tests.toolkits.acp._events import error_of

from ._fakes import ASK_MODE, MOCK_AGENT, run_turn

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the stand-in program is a shell script")


@pytest.fixture(autouse=True)
def _on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(windows_launch, "IS_WIN", True)


def _stand_in(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def _pool(command: str, *args: str) -> RuntimePool:
    pool = RuntimePool(max_concurrent=1)
    pool.register(
        "agent",
        RuntimeConfig(
            backend_type="acp",
            command=command,
            args=["--mode", ASK_MODE, *args],
            timeout_seconds=60,
            permission_mode="safe",
            ask_mode=ASK_MODE,
        ),
    )
    return pool


async def test_a_bare_name_is_found_through_pathext_and_the_turn_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stand_in(tmp_path / "bin" / "agent.exe", f'exec "{sys.executable}" "{MOCK_AGENT}" "$@"')
    monkeypatch.setenv("PATH", os.pathsep.join([str(tmp_path / "bin"), os.environ["PATH"]]))
    monkeypatch.setenv("PATHEXT", ".EXE")
    pool = _pool("agent")
    try:
        text, events = await run_turn(pool, [], workspace=tmp_path, agent="agent", prompt="hello")
    finally:
        await pool.close_all()

    assert text == "[echo] hello"
    assert RuntimeEventType.ERROR not in {event.type for event in events}


async def test_a_batch_file_that_cannot_take_its_arguments_ends_the_turn_and_nothing_starts(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    started = tmp_path / "started"
    agent = _stand_in(tmp_path / "agent.cmd", f'touch "{started}"')
    pool = _pool(str(agent), "--note", "a&b")
    try:
        with caplog.at_level(logging.WARNING):
            text, events = await run_turn(pool, [], workspace=tmp_path, agent="agent", prompt="hello")
    finally:
        await pool.close_all()

    (error,) = [error_of(event) for event in events if event.type is RuntimeEventType.ERROR]
    assert error.code is AcpErrorCode.PROCESS_CRASHED
    assert not error.retryable
    assert error.message.startswith("agent.cmd is a batch file and cmd.exe would read '&'")
    assert text == ""
    assert events[-1].type is RuntimeEventType.ERROR
    assert not started.exists()
    assert "acp_start_refused name=agent reason=launch_unsafe" in caplog.text


async def test_a_missing_adapter_ends_the_turn_as_backend_not_found_naming_its_package(
    tmp_path: Path, adapter_engine: DriverSpec, caplog: pytest.LogCaptureFixture
) -> None:
    # The engine file is there, the adapter file beside it is not: the command names the agent, which starts its adapter.
    _stand_in(tmp_path / "relay", 'exec "$(dirname "$0")/relay-acp" "$@"')
    pool = RuntimePool(max_concurrent=1)
    pool.register(
        "agent",
        RuntimeConfig(
            backend_type="acp",
            command=str(tmp_path / "relay"),
            timeout_seconds=60,
            permission_mode="allow_all",
        ),
    )
    try:
        with caplog.at_level(logging.WARNING):
            text, events = await run_turn(pool, [], workspace=tmp_path, agent="agent", prompt="hello")
    finally:
        await pool.close_all()

    (error,) = [error_of(event) for event in events if event.type is RuntimeEventType.ERROR]
    assert error.code is AcpErrorCode.BACKEND_NOT_FOUND
    assert not error.retryable
    assert "relay-acp-bridge@1.2.3" in error.message
    assert "npm install -g relay-agent-cli relay-acp-bridge@1.2.3" in error.message
    assert text == ""
    assert "acp_start_refused name=agent reason=not_installed" in caplog.text
