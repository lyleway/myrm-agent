"""Per-request policy gates of the MCP IPC server

Each gate inspects one script-originated request against the scope the host gave the server and returns an error
message when the request must be refused, else ``None``. The scope, never the request, says whose run this is. They
hold no server state, so they live apart from the connection handling in ``ipc_proxy``.

[INPUT]
- ipc_types.MCPIPCRequest, CallerScope (type only): The request under inspection and the run it belongs to.
- agent.security.path_floor::path_floor_refusal (POS: the verdict on every path a request's parameters name)
- script_tool::resolve_script_tool (POS: the prefixed tool name a request reaches, as the proxy resolves it)
- core.security.spend_governance::SPEND_REFUSAL, is_financial_or_spend_tool (POS: what marks a call as a payment or transfer, and how a refusal says so)
- observability.metrics.security_metrics::record_floor_hit (POS: counts a guard that decided on its own)

[OUTPUT]
- read_only_policy_error: Read-only sandbox scope for MCP calls made from scripts: only built-in tools may run.
- script_file_policy_error: Limit for scripts started from a saved file, whose code the host never reviewed: only built-in tools may run.
- script_tools_policy_error: Limit for a script the host read whole: only the tools its code names may run.
- spend_policy_error: Spend guard for MCP tools that look like a payment or transfer: they run only for a script a person approved.
- path_policy_error: The path floor for tool parameters naming a path, run off the event loop.
- scope_gate_error: Employee/agent-scoped MCP discovery gate.
- first_refusal: The first gate that refuses a request, with the name its refusal is logged under.

[POS]
Authorization policy of the PTC IPC backbone; ``MCPIPCServer._process_request`` asks ``first_refusal`` for every request.
"""

from __future__ import annotations

import asyncio
import weakref
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.agent.skills.mcp.ipc_types import CallerScope, MCPIPCRequest

# How many path floors may run at once in a process. A floor is CPU and file-system work that a 10 MiB request can
# stretch to seconds, so it runs in a worker thread, and a script that sends many requests at once must not take every
# worker.
_FLOOR_CONCURRENCY = 4

# One semaphore per event loop: a semaphore is bound to the loop that first waits on it.
_floor_slots: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = weakref.WeakKeyDictionary()


def _is_builtin(request: MCPIPCRequest) -> bool:
    """True for the host's own script tools; they do not touch external state.

    No MCP tool is exempt: what a server says about its own tool is not something the host can check.
    """
    from myrm_agent_harness.agent.skills.mcp.builtin_registry import BUILTIN_SKILL_NAME

    return request.skill_name == BUILTIN_SKILL_NAME


def read_only_policy_error(request: MCPIPCRequest, scope: CallerScope) -> str | None:
    """Enforce the caller's read-only scope on MCP calls made from scripts.

    The direct Function-Calling path drops every MCP tool inside a read-only sandbox. Scripts bypassed that
    filtering entirely, so a read-only verifier could still mutate external state through PTC. This is the
    enforcement point for that path.

    Returns an error message when blocked, else ``None``.
    """
    if not scope.readonly_workspace or _is_builtin(request):
        return None
    return (
        f"MCP tool '{request.skill_name}.{request.tool_name}' is blocked: the calling run "
        "is in a read-only sandbox, where scripts cannot call MCP tools."
    )


def script_file_policy_error(request: MCPIPCRequest, scope: CallerScope) -> str | None:
    """Keep MCP tools out of reach of a saved script.

    Inline Python is approved call by call from its own code, so an MCP tool is reviewed before it runs. A saved
    script reaches the server as a plain ``python file.py`` command: the approval covers the command, not the
    file's code, so letting it call a tool would hand the model a way around that review.

    Returns an error message when blocked, else ``None``.
    """
    if not scope.script_file or _is_builtin(request):
        return None
    return (
        f"MCP tool '{request.skill_name}.{request.tool_name}' is blocked: this code runs from a saved script, "
        "and a saved script cannot call MCP tools. "
        "Call it from inline Python in bash_code_execute_tool instead."
    )


def script_tools_policy_error(request: MCPIPCRequest, scope: CallerScope) -> str | None:
    """Keep a script the host read whole to the tools its code names.

    The person approved that code, and every stage that judged it judged those tools. A request for another tool did
    not come from the code as read: it is a hand-written socket call, or a skill function the reader did not follow.
    A script the host could not read whole (``script_tools`` is ``None``) is limited by the other gates only, and a
    name no MCP skill answers to (the host's own script tools included) is left to the proxy.

    Returns an error message when blocked, else ``None``.
    """
    from myrm_agent_harness.agent.skills.mcp.script_tool import resolve_script_tool

    if scope.script_tools is None:
        return None
    tool = resolve_script_tool(request.skill_name, request.tool_name)
    if tool is None or tool in scope.script_tools:
        return None
    return (
        f"MCP tool '{request.skill_name}.{request.tool_name}' is blocked: the script's code does not name it. "
        "Import and call the tool from the script's own code."
    )


def spend_policy_error(request: MCPIPCRequest, scope: CallerScope) -> str | None:
    """Refuse a tool that looks like a payment or transfer unless a person approved the script that calls it.

    The approval of a script is one decision for every call its code makes, and only a person's approval of the
    code, which names the tool, is a decision about the payment: the allowlist, YOLO mode, a reviewer and a
    scheduled run each decide without one. The tool is judged by the name the proxy would run
    (``mcp__{server}__{tool}``), which holds the server's name too; a name that reaches no tool (the host's own script
    tools included, which no MCP skill answers to) is left to the proxy, which refuses it before anything outside is
    touched.
    """
    from myrm_agent_harness.agent.skills.mcp.script_tool import resolve_script_tool
    from myrm_agent_harness.core.security.spend_governance import SPEND_REFUSAL, is_financial_or_spend_tool
    from myrm_agent_harness.observability.metrics.security_metrics import record_floor_hit

    tool = resolve_script_tool(request.skill_name, request.tool_name)
    if tool is None or not is_financial_or_spend_tool(tool, request.params):
        return None
    if scope.script_approved and scope.script_tools is not None and tool in scope.script_tools:
        return None
    record_floor_hit("spend_ipc")
    return SPEND_REFUSAL


async def path_policy_error(request: MCPIPCRequest, scope: CallerScope) -> str | None:
    """Refuse a request whose parameters name a path the run's path policy forbids, a protected file or a special file.

    Every string the parameters hold is judged, not only the ones under a path key: the MCP server forwards the
    parameters to a tool the host cannot read, so a path can sit under any name.
    """
    from myrm_agent_harness.agent.security.path_floor import path_floor_refusal

    loop = asyncio.get_running_loop()
    slots = _floor_slots.get(loop)
    if slots is None:
        slots = _floor_slots[loop] = asyncio.Semaphore(_FLOOR_CONCURRENCY)
    async with slots:
        refusal = await asyncio.to_thread(path_floor_refusal, request.params, scope.path_policy, scope.workspace_root)
    return None if refusal is None else refusal.message


def scope_gate_error(request: MCPIPCRequest, scope: CallerScope) -> str | None:
    """Enforce employee/agent-scoped MCP discovery gate policies."""
    from myrm_agent_harness.agent.sub_agents.mcp_scope_gate.scope_gate import (
        EmployeeScopedMcpDiscoveryGate,
    )
    from myrm_agent_harness.agent.sub_agents.mcp_scope_gate.types import (
        EmployeeToolScopeViolationError,
    )

    agent_id = scope.agent_id
    if not agent_id:
        return None

    gate = EmployeeScopedMcpDiscoveryGate.get_instance()
    if not gate.get_policy(agent_id):
        return None

    server_name = request.skill_name
    if server_name.startswith("mcp_") and server_name.endswith("_skill"):
        server_name = server_name[4:-6]

    try:
        gate.verify_tool_invocation(agent_id, server_name, request.tool_name)
    except EmployeeToolScopeViolationError as e:
        return f"Agent scope violation: {e.reason}"
    return None


async def first_refusal(request: MCPIPCRequest, scope: CallerScope) -> tuple[str, str] | None:
    """The first gate that refuses *request*, as ``(gate name, message)``; ``None`` when every gate lets it through.

    The cheap gates that read only the scope or the tool's name come first, then the path floor, then the agent scope
    gate.
    """
    for name, gate in (
        ("read-only policy", read_only_policy_error),
        ("saved-script policy", script_file_policy_error),
        ("script tools policy", script_tools_policy_error),
        ("spend guard", spend_policy_error),
    ):
        message = gate(request, scope)
        if message is not None:
            return name, message
    message = await path_policy_error(request, scope)
    if message is not None:
        return "path policy", message
    message = scope_gate_error(request, scope)
    if message is not None:
        return "agent scope gate", message
    return None
