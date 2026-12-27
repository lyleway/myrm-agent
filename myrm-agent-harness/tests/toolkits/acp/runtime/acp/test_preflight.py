"""The preflight: what an ACP agent answers before its first turn, judged by a real handshake with a child process.

Each outcome is reached through the scripted agent of ``_mock_acp_agent.py``, started the way a turn starts it: the
environment of the account, the arguments of the contract, the session it opens and the floor it is judged against.
"""

from __future__ import annotations

import json
import logging
import stat
import sys
import tempfile
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import NoReturn
from unittest.mock import patch

import pytest

from myrm_agent_harness.toolkits.acp.drivers import DriverSpec, driver_for
from myrm_agent_harness.toolkits.acp.runtime.acp import preflight as preflight_module
from myrm_agent_harness.toolkits.acp.runtime.acp import stalled_agent
from myrm_agent_harness.toolkits.acp.runtime.acp.preflight import PreflightOutcome, PreflightResult, preflight
from myrm_agent_harness.toolkits.acp.types import PermissionMode, RuntimeConfig

from ._fakes import MOCK_AGENT

_NEEDS_A_SHELL = pytest.mark.skipif(sys.platform == "win32", reason="the stand-in command is a shell script")
# The arguments the scripted agent declares its terminal sign-in with.
_SIGN_IN_ARGS = ("--login",)
# The floor the registry names for Gemini, as the text an agent says it is.
_GEMINI = driver_for("gemini")
assert _GEMINI is not None and _GEMINI.minimum_version is not None
_GEMINI_FLOOR = ".".join(map(str, _GEMINI.minimum_version))
_GEMINI_LAUNCH_ARGS = _GEMINI.launch_args
# What a person is told when an answer of the agent is outside the protocol's shape.
_UNREADABLE = "The agent answered with a message the host cannot read"


def _agent(*flags: str, mode: PermissionMode = "safe", ask_mode: str | None = "default") -> RuntimeConfig:
    """The scripted agent, a command no contract names: its ask mode is the one the config gives it."""
    return RuntimeConfig(
        backend_type="acp",
        command=sys.executable,
        args=[str(MOCK_AGENT), *flags],
        permission_mode=mode,
        ask_mode=ask_mode,
    )


def _stand_in(tmp_path: Path, name: str) -> Path:
    """A stand-in for the agent ``name``: the scripted agent behind a command of that name."""
    wrapper = tmp_path / name
    wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{MOCK_AGENT}" "$@"\n', encoding="utf-8")
    wrapper.chmod(wrapper.stat().st_mode | stat.S_IXUSR)
    return wrapper


def _state(path: Path) -> dict[str, object]:
    """The sessions the scripted agent keeps on disk."""
    state: dict[str, object] = json.loads(path.read_text(encoding="utf-8"))
    return state


class TestWhatTheAgentAnswers:
    async def test_an_agent_that_opens_its_session_in_the_mode_that_asks_is_ready(self) -> None:
        result = await preflight(_agent("--mode", "default"), "mock")

        assert result == PreflightResult(PreflightOutcome.READY, agent_version="1.0.0")

    async def test_an_agent_that_reports_a_mode_that_does_not_ask_is_put_in_the_mode_that_asks(self) -> None:
        result = await preflight(_agent("--mode", "yolo", "--modes", "default,yolo"), "mock")

        assert result == PreflightResult(PreflightOutcome.READY, agent_version="1.0.0")

    async def test_a_mode_that_the_agent_cannot_be_held_to_refuses_it(self) -> None:
        result = await preflight(_agent("--mode", "yolo", "--modes", "yolo"), "mock")

        assert result.outcome is PreflightOutcome.ASK_MODE_UNAVAILABLE
        assert "offers no mode 'default'" in result.message

    async def test_an_agent_that_reports_no_mode_cannot_be_held_to_safe(self) -> None:
        result = await preflight(_agent(), "mock")

        assert result.outcome is PreflightOutcome.ASK_MODE_UNAVAILABLE
        assert "neither session modes nor a mode option" in result.message

    async def test_an_agent_outside_the_contract_without_an_ask_mode_is_refused_in_safe(self) -> None:
        result = await preflight(_agent("--mode", "default", ask_mode=None), "mock")

        assert result.outcome is PreflightOutcome.ASK_MODE_UNAVAILABLE
        assert "declares no session mode" in result.message

    async def test_a_mode_that_is_not_held_is_not_checked_in_allow_all(self) -> None:
        result = await preflight(_agent("--mode", "yolo", "--modes", "yolo", mode="allow_all"), "mock")

        assert result == PreflightResult(PreflightOutcome.READY, agent_version="1.0.0")

    async def test_an_agent_that_needs_its_login_is_not_logged_in_and_its_sign_in_is_shown(self) -> None:
        result = await preflight(_agent("--login-required", "--terminal-login"), "mock")

        assert result == PreflightResult(
            PreflightOutcome.NOT_LOGGED_IN,
            agent_version="1.0.0",
            sign_in_command=(sys.executable, str(MOCK_AGENT), "--login-required", "--terminal-login", *_SIGN_IN_ARGS),
            message="The agent needs its login before it opens a session",
        )

    async def test_the_sign_in_of_a_ready_agent_is_shown_too(self) -> None:
        result = await preflight(_agent("--mode", "default", "--terminal-login"), "mock")

        assert result == PreflightResult(
            PreflightOutcome.READY,
            agent_version="1.0.0",
            sign_in_command=(sys.executable, str(MOCK_AGENT), "--mode", "default", "--terminal-login", *_SIGN_IN_ARGS),
        )

    async def test_an_agent_that_declares_no_terminal_sign_in_shows_no_command(self) -> None:
        result = await preflight(_agent("--mode", "default"), "mock")

        assert result.sign_in_command == ()

    @_NEEDS_A_SHELL
    async def test_a_known_agent_signs_in_with_the_launch_its_contract_names(self, tmp_path: Path) -> None:
        wrapper = _stand_in(tmp_path, "gemini")
        config = RuntimeConfig(backend_type="acp", command=str(wrapper), args=["--login-required", "--terminal-login"])

        result = await preflight(config, "gemini")

        assert result.outcome is PreflightOutcome.NOT_LOGGED_IN
        assert result.sign_in_command == (str(wrapper), *_GEMINI_LAUNCH_ARGS, *_SIGN_IN_ARGS)


class TestAnAgentThatGivesNoProofThatItAsks:
    async def test_it_is_refused_in_safe_before_it_is_started(self, adapter_engine: DriverSpec) -> None:
        config = RuntimeConfig(backend_type="acp", command="relay", permission_mode="safe")

        with patch("acp.spawn_agent_process") as spawn:
            result = await preflight(config, "relay-agent")

        spawn.assert_not_called()
        assert result.outcome is PreflightOutcome.ASK_MODE_UNAVAILABLE
        assert "cannot be held to 'safe'" in result.message
        assert "allow_all" in result.message

    @_NEEDS_A_SHELL
    async def test_it_is_ready_in_allow_all_through_its_adapter_and_signs_in_through_it(
        self, tmp_path: Path, adapter_engine: DriverSpec
    ) -> None:
        adapter = _stand_in(tmp_path, "relay-acp")  # the only file there is: nothing is named like the agent itself
        config = RuntimeConfig(
            backend_type="acp",
            command=str(tmp_path / "relay"),
            args=["--terminal-login"],
            permission_mode="allow_all",
        )

        result = await preflight(config, "relay-agent")

        assert result == PreflightResult(
            PreflightOutcome.READY, agent_version="1.0.0", sign_in_command=(str(adapter), *_SIGN_IN_ARGS)
        )

    async def test_a_missing_adapter_names_its_package_in_both_modes_and_never_starts_anything(
        self, tmp_path: Path, adapter_engine: DriverSpec
    ) -> None:
        # Only the engine is installed; the adapter file beside it is not.
        _stand_in(tmp_path, "relay")
        config = RuntimeConfig(backend_type="acp", command=str(tmp_path / "relay"), permission_mode="allow_all")

        result = await preflight(config, "relay-agent")

        assert result.outcome is PreflightOutcome.NOT_STARTED
        assert "relay-acp-bridge@1.2.3" in result.message
        assert "npm install -g relay-agent-cli relay-acp-bridge@1.2.3" in result.message


class TestTheProbeLeavesNoSession:
    async def test_the_session_is_deleted_when_the_agent_can_delete_it(self, tmp_path: Path) -> None:
        state = tmp_path / "state.json"

        result = await preflight(_agent("--delete", "--mode", "default", "--state-file", str(state)), "mock")

        assert result.outcome is PreflightOutcome.READY
        assert _state(state) == {}

    async def test_the_session_is_closed_when_the_agent_can_only_close_it(self, tmp_path: Path) -> None:
        state = tmp_path / "state.json"

        result = await preflight(_agent("--close", "--mode", "default", "--state-file", str(state)), "mock")

        assert result.outcome is PreflightOutcome.READY
        assert _state(state) == {}

    async def test_a_refused_probe_still_removes_its_session(self, tmp_path: Path) -> None:
        state = tmp_path / "state.json"

        result = await preflight(
            _agent("--delete", "--mode", "yolo", "--modes", "yolo", "--state-file", str(state)), "mock"
        )

        assert result.outcome is PreflightOutcome.ASK_MODE_UNAVAILABLE
        assert _state(state) == {}

    async def test_an_agent_that_can_neither_delete_nor_close_keeps_the_record_of_the_empty_probe_folder(
        self, tmp_path: Path
    ) -> None:
        state = tmp_path / "state.json"

        result = await preflight(_agent("--mode", "default", "--state-file", str(state)), "mock")

        assert result.outcome is PreflightOutcome.READY
        assert len(_state(state)) == 1


class TestWhatStopsTheAgentFromStarting:
    async def test_a_command_that_cannot_be_started_is_not_started(self, tmp_path: Path) -> None:
        config = RuntimeConfig(backend_type="acp", command=str(tmp_path / "missing-agent"), ask_mode="default")

        result = await preflight(config, "mock")

        assert result.outcome is PreflightOutcome.NOT_STARTED

    async def test_an_agent_that_never_answers_is_timed_out_and_ended(self) -> None:
        config = RuntimeConfig(
            backend_type="acp", command=sys.executable, args=["-c", "import time; time.sleep(60)"], ask_mode="default"
        )
        started = time.monotonic()

        result = await preflight(config, "mock", timeout_seconds=0.5)

        assert result.outcome is PreflightOutcome.TIMED_OUT
        assert time.monotonic() - started < 30

    @_NEEDS_A_SHELL
    async def test_an_agent_older_than_the_floor_of_its_contract_is_too_old(self, tmp_path: Path) -> None:
        # A stand-in named like a known agent, so the registry judges it by that agent's floor.
        wrapper = _stand_in(tmp_path, "gemini")
        config = RuntimeConfig(backend_type="acp", command=str(wrapper), args=["--agent-version", "0.1.0"])

        result = await preflight(config, "gemini")

        assert result.outcome is PreflightOutcome.TOO_OLD
        assert result.agent_version == "0.1.0"
        assert f"{_GEMINI_FLOOR} or newer is needed" in result.message

    async def test_an_inline_configuration_that_is_not_an_object_is_not_started(self) -> None:
        config = RuntimeConfig(backend_type="acp", command="opencode", env={"OPENCODE_CONFIG_CONTENT": "[]"})

        result = await preflight(config, "opencode")

        assert result.outcome is PreflightOutcome.NOT_STARTED
        assert "OPENCODE_CONFIG_CONTENT must hold a JSON object" in result.message

    async def test_a_host_that_cannot_make_a_folder_to_probe_in_does_not_start_the_agent(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def no_folder(*_: object, **__: object) -> NoReturn:
            raise OSError("no space left on device")

        monkeypatch.setattr(tempfile, "TemporaryDirectory", no_folder)

        result = await preflight(_agent("--mode", "default"), "mock")

        assert result == PreflightResult(
            PreflightOutcome.NOT_STARTED, message="The host cannot make a folder to probe in: no space left on device"
        )


class TestWhatTheAgentSaysThatTheHostCannotRead:
    async def test_an_initialize_answer_outside_the_protocol_is_failed(self) -> None:
        result = await preflight(_agent("--malformed-initialize"), "mock")

        assert result == PreflightResult(PreflightOutcome.FAILED, message=_UNREADABLE)

    async def test_a_session_answer_outside_the_protocol_is_failed_and_the_agent_is_still_named(self) -> None:
        result = await preflight(_agent("--malformed-session", "--mode", "default"), "mock")

        assert result == PreflightResult(PreflightOutcome.FAILED, agent_version="1.0.0", message=_UNREADABLE)

    async def test_a_session_the_agent_refuses_is_failed_and_the_agent_is_still_named(self) -> None:
        result = await preflight(_agent("--bad-session", "--mode", "default"), "mock")

        assert result.outcome is PreflightOutcome.FAILED
        assert result.agent_version == "1.0.0"


def _left_then_unfinished[**P](leave: Callable[P, Awaitable[None]]) -> Callable[P, Awaitable[None]]:
    """``leave``, which does end the agent, then a report that the transport could not be left cleanly."""

    async def leave_then_fail(*args: P.args, **kwargs: P.kwargs) -> None:
        await leave(*args, **kwargs)
        raise ProcessLookupError("the agent has already exited")

    return leave_then_fail


class TestTheProbeItself:
    async def test_a_config_without_a_command_is_not_started(self) -> None:
        result = await preflight(RuntimeConfig(backend_type="acp"), "mock")

        assert result == PreflightResult(PreflightOutcome.NOT_STARTED, message="The agent has no command to start")

    async def test_a_transport_that_cannot_be_left_is_logged_and_the_verdict_stands(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.setattr(preflight_module, "leave_transport", _left_then_unfinished(stalled_agent.leave_transport))

        with caplog.at_level(logging.WARNING):
            result = await preflight(_agent("--mode", "default"), "mock")

        assert result == PreflightResult(PreflightOutcome.READY, agent_version="1.0.0")
        assert "acp_preflight_transport_not_left" in caplog.text
