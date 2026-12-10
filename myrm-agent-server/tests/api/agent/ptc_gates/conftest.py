"""Fixtures of the gate tests: a server whose calls are logged, and a chat whose model is scripted.

[INPUT]
- tests.api.agent.scripted_model::scripted_model_environment (POS: points the app's model credentials at the scripted endpoint)
- tests.api.agent.ptc_gates.driver::GateRun (POS: the chat a test drives)

[OUTPUT]
- books: the MCP server the agent is given, with the log of its calls
- start_gate: starts a chat whose scripted model makes one given tool call, in a given approval mode
- _own_allowlist: autouse; every test runs with an allowlist of its own

[POS]
One chat per test. The user's network setting is the one the app ships with (on), because the test client skips the
server startup hook that applies it.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from myrm_agent_harness.agent._factory import external_tools
from myrm_agent_harness.agent.security import approval_flow

from tests.api.agent.ptc_gates.driver import SECURITY_CONFIGS, BooksServer, GateRun, Mode, StartGate, ToolCall, script_for
from tests.api.agent.scripted_model import scripted_model_environment
from tests.support.scripted_openai_endpoint import ScriptedOpenAIEndpoint


@pytest.fixture(autouse=True)
def _own_allowlist(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start every test without a standing approval and leave none behind.

    The allowlist belongs to the process: the always-allow answer of one test would otherwise lift the ask of the next
    test of the worker, and of any other suite that shares it.
    """
    monkeypatch.setattr(approval_flow, "_allowlist", approval_flow.Allowlist())


@pytest.fixture
def books(tmp_path: Path) -> BooksServer:
    return BooksServer(tmp_path / "books_calls.log")


@pytest.fixture
def start_gate(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, mock_load_user_configs: AsyncMock, books: BooksServer
) -> Iterator[StartGate]:
    """``start_gate(mode, call, network=True)``: a chat whose model makes ``call`` each time the user speaks."""
    cleanup = ExitStack()

    def start(mode: Mode, call: ToolCall, *, network: bool = True) -> GateRun:
        endpoint = ScriptedOpenAIEndpoint(script_for(call))
        cleanup.callback(endpoint.close)
        cleanup.enter_context(scripted_model_environment(endpoint, monkeypatch, tmp_path, mock_load_user_configs))
        mock_load_user_configs.return_value = dataclasses.replace(
            mock_load_user_configs.return_value,
            security_config_dict=SECURITY_CONFIGS[mode],
            personal_settings_dict={"codeExecutionAllowNetwork": network},
        )
        if call.is_script:
            # The server's tools reach the agent as functions of a script (the benchmark's script-only arm); production
            # binds a server this small as direct tools, which the direct-call tests exercise without this switch.
            monkeypatch.setattr(external_tools, "direct_budget", lambda *_args, **_kwargs: 0)
        return GateRun(client, endpoint, books)

    with cleanup:
        yield start
