"""What an agent reports of the mode of a session, and how a session is held to the mode that asks.

The reports are the SDK's own typed objects, as the real Gemini 0.71.1 (session modes), Qwen 0.28.6 (both) and
OpenCode 2.3.2 (a ``mode`` config option only) send them; the connection is a double that records the requests.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from unittest.mock import AsyncMock, MagicMock

import pytest
from acp import RequestError
from acp.schema import (
    SessionConfigOptionBoolean,
    SessionConfigOptionSelect,
    SessionConfigSelectGroup,
    SessionConfigSelectOption,
    SessionMode,
    SessionModeState,
    SetSessionConfigOptionResponse,
)

from myrm_agent_harness.toolkits.acp.drivers import DriverSpec
from myrm_agent_harness.toolkits.acp.runtime.acp.ask_mode import (
    SessionReport,
    ask_proof_refusal,
    expected_ask_mode,
    hold_to_ask_mode,
)
from myrm_agent_harness.toolkits.acp.types import PermissionMode, RuntimeConfig
from tests.toolkits.acp.host_paths import absolute

_AGENT = "gemini-cli"


def _modes(current: str, *offered: str) -> SessionModeState:
    return SessionModeState(
        current_mode_id=current, available_modes=[SessionMode(id=mode, name=mode) for mode in offered or (current,)]
    )


def _select(option_id: str, current: str, *values: str, category: str | None = "mode") -> SessionConfigOptionSelect:
    return SessionConfigOptionSelect(
        id=option_id,
        name=option_id,
        category=category,
        type="select",
        current_value=current,
        options=[SessionConfigSelectOption(value=value, name=value) for value in values],
    )


def _connection(reply: SetSessionConfigOptionResponse | None = None, failure: Exception | None = None) -> MagicMock:
    conn = MagicMock()
    conn.set_session_mode = AsyncMock(side_effect=failure)
    conn.set_config_option = AsyncMock(return_value=reply, side_effect=failure)
    return conn


def test_a_report_with_session_modes_names_the_current_mode_and_the_offered_ones() -> None:
    mode = SessionReport(modes=_modes("default", "default", "yolo", "plan")).mode

    assert mode is not None
    assert (mode.current, mode.offered, mode.option) == ("default", frozenset({"default", "yolo", "plan"}), None)


def test_a_report_with_only_config_options_is_read_from_the_option_of_category_mode() -> None:
    options = [_select("model", "big", "big", "small", category="model"), _select("mode", "build", "build", "plan")]

    mode = SessionReport(config_options=options).mode

    assert mode is not None
    assert (mode.current, mode.offered, mode.option) == ("build", frozenset({"build", "plan"}), "mode")


def test_session_modes_outrank_the_config_options_when_an_agent_reports_both() -> None:
    report = SessionReport(modes=_modes("default", "default"), config_options=[_select("mode", "yolo", "yolo")])

    assert report.mode is not None
    assert report.mode.current == "default"


def test_the_modes_inside_the_groups_of_an_option_are_on_offer_too() -> None:
    grouped = SessionConfigOptionSelect(
        id="mode",
        name="mode",
        category="mode",
        type="select",
        current_value="a",
        options=[
            SessionConfigSelectGroup(group="g", name="G", options=[SessionConfigSelectOption(value="a", name="a")])
        ],
    )

    mode = SessionReport(config_options=[grouped]).mode

    assert mode is not None
    assert mode.offered == frozenset({"a"})


@pytest.mark.parametrize(
    "options",
    [
        None,
        [],
        [_select("model", "big", "big", category="model")],
        [_select("mode", "build", "build", category=None)],
        [SessionConfigOptionBoolean(id="mode", name="mode", category="mode", type="boolean", current_value=True)],
    ],
)
def test_an_agent_that_reports_no_mode_has_none_to_be_held_to(options: list[SessionConfigOptionSelect] | None) -> None:
    assert SessionReport(config_options=options).mode is None
    assert SessionReport().mode is None


async def test_an_agent_with_no_mode_that_asks_cannot_be_held_to_safe() -> None:
    conn = _connection()

    problem = await hold_to_ask_mode(conn, "s1", SessionReport(modes=_modes("yolo")), None, _AGENT)

    assert problem is not None
    assert "not a known agent" in problem
    assert "allow_all" in problem
    conn.set_session_mode.assert_not_awaited()


async def test_an_agent_that_reports_no_mode_is_not_taken_on_its_word() -> None:
    conn = _connection()

    problem = await hold_to_ask_mode(conn, "s1", SessionReport(), "default", _AGENT)

    assert problem is not None
    assert "reports neither session modes nor a mode option" in problem


async def test_a_session_already_in_the_mode_that_asks_is_left_alone(caplog: pytest.LogCaptureFixture) -> None:
    conn = _connection()

    with caplog.at_level(logging.WARNING):
        problem = await hold_to_ask_mode(
            conn, "s1", SessionReport(modes=_modes("default", "default", "yolo")), "default", _AGENT
        )

    assert problem is None
    assert "acp_session_mode_reset" not in caplog.text
    conn.set_session_mode.assert_not_awaited()
    conn.set_config_option.assert_not_awaited()


async def test_session_modes_are_put_back_with_a_session_mode_request(caplog: pytest.LogCaptureFixture) -> None:
    conn = _connection()

    with caplog.at_level(logging.WARNING):
        problem = await hold_to_ask_mode(
            conn, "s1", SessionReport(modes=_modes("yolo", "default", "yolo")), "default", _AGENT
        )

    assert problem is None
    conn.set_session_mode.assert_awaited_once_with(session_id="s1", mode_id="default")
    assert "acp_session_mode_reset name=gemini-cli from=yolo to=default" in caplog.text


async def test_a_config_option_is_put_back_with_a_config_request_and_the_reply_is_believed() -> None:
    conn = _connection(SetSessionConfigOptionResponse(config_options=[_select("mode", "ask", "ask", "yolo")]))

    problem = await hold_to_ask_mode(
        conn, "s1", SessionReport(config_options=[_select("mode", "yolo", "ask", "yolo")]), "ask", _AGENT
    )

    assert problem is None
    conn.set_config_option.assert_awaited_once_with(config_id="mode", session_id="s1", value="ask")
    conn.set_session_mode.assert_not_awaited()


async def test_an_agent_that_says_it_is_still_in_the_other_mode_after_the_request_is_refused() -> None:
    conn = _connection(SetSessionConfigOptionResponse(config_options=[_select("mode", "yolo", "ask", "yolo")]))

    problem = await hold_to_ask_mode(
        conn, "s1", SessionReport(config_options=[_select("mode", "yolo", "ask", "yolo")]), "ask", _AGENT
    )

    assert problem is not None
    assert "still reports 'yolo'" in problem


async def test_a_reply_that_does_not_say_which_mode_the_session_is_in_is_taken_as_done() -> None:
    conn = _connection(SetSessionConfigOptionResponse(config_options=[]))

    problem = await hold_to_ask_mode(
        conn, "s1", SessionReport(config_options=[_select("mode", "yolo", "ask", "yolo")]), "ask", _AGENT
    )

    assert problem is None


async def test_an_agent_that_offers_no_mode_that_asks_is_refused_without_a_request() -> None:
    conn = _connection()

    problem = await hold_to_ask_mode(conn, "s1", SessionReport(modes=_modes("yolo", "yolo", "plan")), "default", _AGENT)

    assert problem is not None
    assert "reports session mode 'yolo'" in problem
    assert "offers no mode 'default'" in problem
    conn.set_session_mode.assert_not_awaited()


@pytest.mark.parametrize("config_option", [False, True])
async def test_an_agent_that_cannot_be_moved_is_refused_with_its_own_words(config_option: bool) -> None:
    conn = _connection(failure=RequestError.invalid_params({"why": "pinned"}))
    report = (
        SessionReport(config_options=[_select("mode", "yolo", "default", "yolo")])
        if config_option
        else SessionReport(modes=_modes("yolo", "default", "yolo"))
    )

    problem = await hold_to_ask_mode(conn, "s1", report, "default", _AGENT)

    assert problem is not None
    assert "could not be put in 'default'" in problem
    assert "Invalid params" in problem


def _config(command: str, mode: PermissionMode = "safe") -> RuntimeConfig:
    return RuntimeConfig(backend_type="acp", command=command, permission_mode=mode)


class TestWhatTheContractAloneRefuses:
    """``safe`` is refused from the contract, before any session exists to be held to a mode."""

    @pytest.mark.parametrize("command", ["relay", "relay-acp", absolute("opt", "bin", "relay-acp")])
    def test_an_agent_that_gives_no_proof_that_it_asks_cannot_be_held_to_safe(
        self, adapter_engine: DriverSpec, command: str
    ) -> None:
        assert ask_proof_refusal(_config(command), "relay-agent") == (
            "Agent 'relay-agent' (Relay) gives the host nothing that shows it asks before it acts, so it cannot be "
            "held to 'safe': run it with permission mode 'allow_all'"
        )

    def test_allow_all_is_not_refused(self, adapter_engine: DriverSpec) -> None:
        assert ask_proof_refusal(_config("relay", "allow_all"), "relay-agent") is None

    @pytest.mark.parametrize("command", ["gemini", "opencode", "my-agent", "relay-wrapper"])
    def test_an_agent_the_contract_does_not_rule_out_is_judged_on_its_session(
        self, adapter_engine: DriverSpec, command: str
    ) -> None:
        assert ask_proof_refusal(_config(command), "agent") is None

    def test_a_config_cannot_name_the_mode_the_contract_says_there_is_none_of(self, adapter_engine: DriverSpec) -> None:
        assert expected_ask_mode(replace(_config("relay"), ask_mode="default")) is None
