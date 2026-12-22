"""An ACP agent older than the floor of its contract is refused when a turn starts it, and every other agent is left alone.

The judgement is shown on the answer of ``initialize`` itself, then through the real runtime and a real child process: the
scripted agent runs behind a one-line wrapper named like a known backend, so the runtime reads its contract (and its floor)
exactly as it does for a real ``gemini``, and the agent says the version it was told to.
"""

from __future__ import annotations

import logging
import os
import stat
import sys
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from pathlib import Path

import pytest
from acp.schema import Implementation, InitializeResponse

from myrm_agent_harness.toolkits.acp.drivers import DriverSpec, driver_for
from myrm_agent_harness.toolkits.acp.runtime.acp.startup import StartRefusedError, require_supported_version
from myrm_agent_harness.toolkits.acp.runtime.pool import RuntimePool
from myrm_agent_harness.toolkits.acp.types import AcpError, AcpErrorCode, RuntimeConfig, RuntimeEventType
from tests.toolkits.acp._events import error_of
from tests.toolkits.acp.adapter_engine import ADAPTER_ENGINE

from ._fakes import MOCK_AGENT

_GEMINI = driver_for("gemini")
_QWEN = driver_for("qwen")
assert _GEMINI is not None
assert _GEMINI.minimum_version is not None
assert _QWEN is not None
# The floor the registry names for Gemini, as the text an agent says it is.
_REGISTRY_FLOOR = ".".join(map(str, _GEMINI.minimum_version))
# An agent with a floor of its own for the judgement table, so the table holds whatever the registry names.
_FLOORED = replace(_GEMINI, minimum_version=(0, 58, 0))


def _greeting(version: str | None) -> InitializeResponse:
    """What an agent answers to ``initialize``: with its version, or (``None``) without saying who it is."""
    info = None if version is None else Implementation(name="agent", version=version)
    return InitializeResponse(protocol_version=1, agent_info=info)


def _refused(version: str | None, driver: DriverSpec | None = _FLOORED) -> AcpError | None:
    try:
        require_supported_version(_greeting(version), driver, "agent")
    except StartRefusedError as refusal:
        assert refusal.reason == "agent_too_old"
        return refusal.error
    return None


class TestTheJudgement:
    @pytest.mark.parametrize(
        "version", ["0.57.0", "0.57.99", "0.52.0", "0.38.2", "0.1.0", "v0.57.0", "0.58.0-preview.0", "0.58.0-nightly.1"]
    )
    def test_an_agent_older_than_the_floor_is_refused(self, version: str) -> None:
        error = _refused(version)

        assert error is not None
        assert error.code is AcpErrorCode.PROCESS_CRASHED
        assert not error.retryable
        assert error.message == (
            f"The installed Gemini CLI ({version}) is too old: 0.58.0 or newer is needed. Update Gemini CLI and try again."
        )

    @pytest.mark.parametrize(
        "version", ["0.58.0", "0.58.1", "0.59.0-preview.1", "0.71.1", "1.0.0", "v0.58.0", "0.58.0+build.5", " 0.58.0 "]
    )
    def test_an_agent_at_or_above_the_floor_is_not(self, version: str) -> None:
        assert _refused(version) is None

    @pytest.mark.parametrize("version", ["", "nightly", "0.58", "0.58.x", "latest-0.58.0"])
    def test_an_agent_whose_version_cannot_be_read_is_let_through_and_noted(
        self, version: str, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING):
            assert _refused(version) is None

        assert "acp_agent_version_unreadable name=agent" in caplog.text

    def test_an_agent_that_does_not_say_who_it_is_is_let_through_and_noted(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING):
            assert _refused(None) is None

        assert "acp_agent_version_unreadable" in caplog.text

    def test_an_agent_outside_the_contract_or_with_no_floor_is_never_refused(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING):
            assert _refused("0.0.1", None) is None
            assert _refused("0.0.1", _QWEN) is None
            assert _refused(None, _QWEN) is None

        assert caplog.text == ""


class TestTheAgentWithAnAdapter:
    """The version an agent says is its adapter's, so it is the adapter that is named as out of date."""

    @pytest.mark.parametrize("version", ["0.9.0", "0.9.99", "1.0.0-preview.0"])
    def test_an_adapter_below_the_floor_is_named_with_its_package(self, version: str) -> None:
        error = _refused(version, ADAPTER_ENGINE)

        assert error is not None
        assert error.message == (
            f"The installed Relay adapter relay-acp-bridge ({version}) is too old: 1.0.0 or newer is needed. "
            "Update Relay adapter relay-acp-bridge and try again."
        )

    @pytest.mark.parametrize("version", ["1.0.0", "1.2.3", "2.0.0-preview.1"])
    def test_an_adapter_at_or_above_the_floor_is_let_through(self, version: str) -> None:
        assert _refused(version, ADAPTER_ENGINE) is None


@dataclass(frozen=True)
class _Turn:
    text: str
    error: AcpError | None


_NEEDS_A_SHELL = pytest.mark.skipif(sys.platform == "win32", reason="the stand-in command is a shell script")


def _command(directory: Path, name: str) -> tuple[Path, Path]:
    """A wrapper named ``name`` that runs the scripted agent in its own process and records the PID of it."""
    pid_file = directory / f"{name}.pid"
    wrapper = directory / name
    wrapper.write_text(
        f'#!/bin/sh\necho $$ > "{pid_file}"\nexec "{sys.executable}" "{MOCK_AGENT}" "$@"\n', encoding="utf-8"
    )
    wrapper.chmod(wrapper.stat().st_mode | stat.S_IXUSR)
    return wrapper, pid_file


@asynccontextmanager
async def _pool(command: Path, args: list[str]) -> AsyncIterator[RuntimePool]:
    pool = RuntimePool(max_concurrent=1)
    pool.register(
        "agent",
        RuntimeConfig(
            backend_type="acp", command=str(command), args=args, timeout_seconds=60, permission_mode="allow_all"
        ),
    )
    try:
        yield pool
    finally:
        await pool.close_all()


async def _run(pool: RuntimePool, workspace: Path) -> _Turn:
    text: list[str] = []
    error: AcpError | None = None
    async for event in pool.run_turn("agent", "hello", session_id="chat-1", workspace=str(workspace)):
        if event.type is RuntimeEventType.ERROR:
            error = error_of(event)
        if event.type is RuntimeEventType.TEXT_DELTA:
            text.append(str(event.data["content"]))
    return _Turn("".join(text), error)


async def _turn(command: Path, args: list[str], workspace: Path) -> _Turn:
    async with _pool(command, args) as pool:
        return await _run(pool, workspace)


def _gone(pid: int) -> bool:
    """Whether the process has ended, waiting a moment for the last of its teardown."""
    for _ in range(100):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


@_NEEDS_A_SHELL
class TestTheTurn:
    async def test_an_agent_below_the_floor_ends_the_turn_with_a_named_error_and_is_stopped(
        self, tmp_path: Path
    ) -> None:
        command, pid_file = _command(tmp_path, "gemini")

        async with _pool(command, ["--agent-version", "0.1.0"]) as pool:
            turn = await _run(pool, tmp_path)

            # Before the pool is closed: it is the refusal that ended the agent, not the teardown after the test.
            assert _gone(int(pid_file.read_text()))

        assert turn.text == ""
        assert turn.error is not None
        assert turn.error.code is AcpErrorCode.PROCESS_CRASHED
        assert not turn.error.retryable
        assert (
            f"The installed Gemini CLI (0.1.0) is too old: {_REGISTRY_FLOOR} or newer is needed" in turn.error.message
        )

    async def test_an_agent_at_the_floor_runs_the_turn(self, tmp_path: Path) -> None:
        command, _ = _command(tmp_path, "gemini")

        turn = await _turn(command, ["--agent-version", _REGISTRY_FLOOR], tmp_path)

        assert turn.error is None
        assert turn.text == "[echo] hello"

    async def test_an_agent_that_says_nothing_about_itself_runs_the_turn(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        command, _ = _command(tmp_path, "gemini")

        with caplog.at_level(logging.WARNING):
            turn = await _turn(command, ["--no-agent-info"], tmp_path)

        assert turn.error is None
        assert turn.text == "[echo] hello"
        assert "acp_agent_version_unreadable" in caplog.text

    async def test_an_agent_outside_the_contract_is_not_asked_for_a_version(self, tmp_path: Path) -> None:
        command, _ = _command(tmp_path, "my-agent")

        turn = await _turn(command, ["--agent-version", "0.0.1"], tmp_path)

        assert turn.error is None
        assert turn.text == "[echo] hello"

    async def test_an_adapter_below_the_floor_ends_the_turn_naming_the_adapter_and_is_stopped(
        self, tmp_path: Path, adapter_engine: DriverSpec
    ) -> None:
        _, pid_file = _command(tmp_path, "relay-acp")

        async with _pool(tmp_path / "relay", ["--agent-version", "0.9.0"]) as pool:
            turn = await _run(pool, tmp_path)

            assert _gone(int(pid_file.read_text()))

        assert turn.text == ""
        assert turn.error is not None
        assert turn.error.code is AcpErrorCode.PROCESS_CRASHED
        assert "The installed Relay adapter relay-acp-bridge (0.9.0) is too old" in turn.error.message

    async def test_an_adapter_at_the_floor_runs_the_turn(self, tmp_path: Path, adapter_engine: DriverSpec) -> None:
        _command(tmp_path, "relay-acp")

        turn = await _turn(tmp_path / "relay", ["--agent-version", "1.0.0"], tmp_path)

        assert turn.error is None
        assert turn.text == "[echo] hello"

    async def test_the_refusal_is_logged_with_its_reason(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        command, _ = _command(tmp_path, "gemini")

        with caplog.at_level(logging.WARNING):
            await _turn(command, ["--agent-version", "0.1.0"], tmp_path)

        assert "acp_start_refused name=agent reason=agent_too_old" in caplog.text
