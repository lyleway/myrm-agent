"""Unit tests for MCP IPC server lifecycle and guard edge cases.

[INPUT]
- myrm_agent_harness.agent.skills.mcp.ipc_proxy (POS: IPC server)
- myrm_agent_harness.agent.skills.mcp.ipc_types (POS: caller scope, wire types)
- myrm_agent_harness.agent.skills.mcp.ipc_request_policy (POS: authorization gates)

[OUTPUT]
- Coverage for already-running/stopped lifecycle, path/scope gate early returns and the order the gates are asked in.

[POS]
IPC proxy edge-case tests. No sandbox or real MCP server is spawned.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from myrm_agent_harness.agent.skills.mcp import ipc_request_policy
from myrm_agent_harness.agent.skills.mcp.ipc_call_budget import CallBudget
from myrm_agent_harness.agent.skills.mcp.ipc_proxy import MCPIPCServer
from myrm_agent_harness.agent.skills.mcp.ipc_request_policy import (
    first_refusal,
    path_policy_error,
    scope_gate_error,
    script_file_policy_error,
)
from myrm_agent_harness.agent.skills.mcp.ipc_types import CallerScope, MCPIPCRequest


def _server(tmp_path: Path, name: str) -> MCPIPCServer:
    return MCPIPCServer(str(tmp_path / name), CallerScope(), CallBudget())


def _request(**params: object) -> MCPIPCRequest:
    return MCPIPCRequest(skill_name="mcp_demo_skill", tool_name="read", params=params)


def test_start_is_idempotent_when_already_running(tmp_path: Path) -> None:
    server = _server(tmp_path, "already.sock")
    server._running = True

    asyncio.run(server.start())

    assert server._running is True
    assert server._server is None


def test_stop_is_noop_when_never_started(tmp_path: Path) -> None:
    server = _server(tmp_path, "stopped.sock")

    asyncio.run(server.stop())
    asyncio.run(server.stop())

    assert server._running is False


async def test_path_policy_skips_request_without_path(tmp_path: Path) -> None:
    assert await path_policy_error(_request(), CallerScope(workspace_root=str(tmp_path))) is None


async def test_path_policy_allows_path_inside_workspace(tmp_path: Path) -> None:
    allowed = tmp_path / "inside.txt"
    allowed.write_text("ok", encoding="utf-8")

    assert await path_policy_error(_request(path=str(allowed)), CallerScope(workspace_root=str(tmp_path))) is None


async def test_path_policy_judges_a_scope_without_workspace(tmp_path: Path) -> None:
    assert await path_policy_error(_request(path=str(tmp_path / "any.txt")), CallerScope()) is None
    assert await path_policy_error(_request(path="/etc/passwd"), CallerScope()) is not None


def test_scope_gate_skips_without_agent_or_policy() -> None:
    assert scope_gate_error(_request(), CallerScope(agent_id=None)) is None
    assert scope_gate_error(_request(), CallerScope(agent_id="agent-without-policy")) is None


def test_script_file_policy_skips_a_scope_that_is_not_a_saved_script() -> None:
    assert script_file_policy_error(_request(), CallerScope()) is None


async def test_first_refusal_asks_the_gates_in_their_documented_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ipc_request_policy, "scope_gate_error", lambda _request, _scope: "agent scope message")
    request = _request(path="/etc/passwd")
    workspace = str(tmp_path)

    async def gate_of(scope: CallerScope) -> str | None:
        refusal = await first_refusal(request, scope)
        return None if refusal is None else refusal[0]

    assert (
        await gate_of(CallerScope(workspace_root=workspace, readonly_workspace=True, script_file=True))
        == "read-only policy"
    )
    assert await gate_of(CallerScope(workspace_root=workspace, script_file=True)) == "saved-script policy"
    assert await gate_of(CallerScope(workspace_root=workspace)) == "path policy"

    clean = _request(path=str(tmp_path / "clean.txt"))
    assert await first_refusal(clean, CallerScope(workspace_root=workspace)) == (
        "agent scope gate",
        "agent scope message",
    )
