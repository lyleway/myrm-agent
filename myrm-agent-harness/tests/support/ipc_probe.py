"""The MCP IPC server's own request handler, with a recording stand-in for the proxy behind it.

[INPUT]
- myrm_agent_harness.agent.skills.mcp.ipc_proxy::MCPIPCServer, ipc_types::CallerScope (POS: PTC IPC backbone: the server and the scope it serves)
- myrm_agent_harness.agent.skills.mcp.ipc_call_budget::CallBudget (POS: Admission control of the MCP IPC server, kept apart from the transport so the limits can be reasoned about (and tested) without a socket.)

[OUTPUT]
- RecordingService: stands in for the MCP proxy; ``calls`` holds exactly the parameters that every gate let through
- ipc_server: a server over a socket path in a directory, for a scope; a scope that names no skills of its own serves the
  skills the enclosing ``connected_script_tool`` blocks bind
- ipc_call: one request through ``_process_request``, as the decoded response

[POS]
Pytest-only harness of the IPC gate tests: the gates run for real and nothing behind them does, so a request the tests
see reach the service is a request every gate let through.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from myrm_agent_harness.agent.skills.mcp.ipc_call_budget import CallBudget
from myrm_agent_harness.agent.skills.mcp.ipc_proxy import MCPIPCServer
from myrm_agent_harness.agent.skills.mcp.ipc_types import CallerScope
from myrm_agent_harness.agent.skills.mcp.skill_set import NO_MCP_SKILLS, active_mcp_skills


class RecordingService:
    """Stands in for the MCP proxy: what reaches it is what the gates let through."""

    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    async def invoke_tool(self, skill: str, tool: str, params: dict[str, object], **_: object) -> dict[str, str]:
        self.calls.append(params)
        return {"ok": "1"}


def ipc_server(directory: Path, scope: CallerScope | None = None) -> MCPIPCServer:
    """A server whose socket would live in *directory*, serving calls made for *scope*.

    A scope that names no skills of its own serves the skills bound where the server is built, so a test that serves a
    tool with ``connected_script_tool`` builds the server inside that block.
    """
    scope = scope or CallerScope(session_id="s1")
    if scope.mcp_skills is NO_MCP_SKILLS:
        scope = replace(scope, mcp_skills=active_mcp_skills())
    return MCPIPCServer(str(directory / "ipc.sock"), scope, CallBudget())


async def ipc_call(
    server: MCPIPCServer,
    params: dict[str, object],
    *,
    skill: str = "mcp_demo_skill",
    tool: str = "read",
    **extra: object,
) -> dict[str, object]:
    """One request for ``skill.tool`` with *params*; *extra* fields ride along as a script could add them."""
    body = {"skill_name": skill, "tool_name": tool, "params": params, "auth_token": server.auth_token}
    return json.loads(await server._process_request(json.dumps({**body, **extra})))
