"""Per-request policy gates of the MCP IPC server

Each gate inspects one script-originated request against the scope the host gave the server and returns an error
message when the request must be refused, else ``None``. The scope, never the request, says whose run this is. They
hold no server state, so they live apart from the connection handling in ``ipc_proxy``.

[INPUT]
- ipc_types.MCPIPCRequest, CallerScope (type only): The request under inspection and the run it belongs to; ``CallerScope.mcp_skills`` is the set every name a gate judges is resolved in.
- agent.security.path_floor::path_floor_refusal (POS: the verdict on every path a request's parameters name)
- core.security.spend_governance::SPEND_REFUSAL, is_financial_or_spend_tool (POS: what marks a call as a payment or transfer, and how a refusal says so)
- agent.security.ptc_script::UNREADABLE_SCRIPT_REFUSAL (POS: how the refusal of a payment from a script the host could not read says so)
- observability.metrics.security_metrics::record_floor_hit (POS: counts a guard that decided on its own)

[OUTPUT]
- read_only_policy_error: Read-only sandbox scope for MCP calls made from scripts: only built-in tools may run.
- script_file_policy_error: Limit for scripts started from a saved file, whose code the host never reviewed: only built-in tools may run.
- script_tools_policy_error: Limit for a script the host read whole: only the tools its code names may run.
- spend_policy_error: Spend guard for MCP tools that look like a payment or transfer: they run only for a script a person approved.
- path_policy_error: The path floor for tool parameters naming a path, run off the event loop under an overall deadline; its concurrency slot is held until the worker thread really ends.
- scope_gate_error: Employee/agent-scoped MCP discovery gate.
- first_refusal: The first gate that refuses a request, with the name its refusal is logged under.

[POS]
Authorization policy of the PTC IPC backbone; ``MCPIPCServer._process_request`` asks ``first_refusal`` for every request.
"""

from __future__ import annotations

import asyncio
import logging
import weakref
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.agent.security.path_floor import Refusal
    from myrm_agent_harness.agent.skills.mcp.ipc_types import CallerScope, MCPIPCRequest

# How many path floors may run at once in a process. A floor is CPU and file-system work that a 10 MiB request can
# stretch to seconds, so it runs in a worker thread, and a script that sends many requests at once must not take every
# worker.
_FLOOR_CONCURRENCY = 4

logger = logging.getLogger(__name__)

# One semaphore per event loop: a semaphore is bound to the loop that first waits on it.
_floor_slots: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = weakref.WeakKeyDictionary()

# How long one request may spend waiting for a floor slot and for the floor to answer, in seconds. The worst legal
# floor on record took 2.15 s (a 10 MiB single leaf, before keying cut it to 0.32-0.82 s), so 10 s leaves a wide
# margin; a floor stuck on a dead mount never answers at all, and a request that cannot be judged in time is refused,
# never waved through.
_FLOOR_DEADLINE_SECONDS = 10.0
_FLOOR_TIMEOUT_MESSAGE = "Path policy violation: the paths in this call could not be checked in time"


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
    if scope.script_tools is None:
        return None
    tool = scope.mcp_skills.resolve_tool(request.skill_name, request.tool_name)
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

    A script the host could not read whole has no tool set, so no approval covers its call, a person's included. It is
    refused with its own text (the model has to rewrite the script, which "a person has to approve it" does not say)
    and counted apart, so the two refusals add up to every payment refused here.
    """
    from myrm_agent_harness.agent.security.ptc_script import UNREADABLE_SCRIPT_REFUSAL
    from myrm_agent_harness.core.security.spend_governance import SPEND_REFUSAL, is_financial_or_spend_tool
    from myrm_agent_harness.observability.metrics.security_metrics import record_floor_hit

    tool = scope.mcp_skills.resolve_tool(request.skill_name, request.tool_name)
    if tool is None or not is_financial_or_spend_tool(tool, request.params):
        return None
    if scope.script_tools is None:
        record_floor_hit("spend_ipc_unreadable")
        return UNREADABLE_SCRIPT_REFUSAL
    if scope.script_approved and tool in scope.script_tools:
        return None
    record_floor_hit("spend_ipc")
    return SPEND_REFUSAL


async def _run_floor(request: MCPIPCRequest, scope: CallerScope, slots: asyncio.Semaphore) -> Refusal | None:
    """Run one path floor in a worker thread, holding *slots* until the thread really ends.

    A worker thread cannot be killed, so releasing the slot when the waiting coroutine gives up (cancellation or the
    caller's deadline) would let every abandoned call leave one more stuck thread in the shared default executor
    while the semaphore reports itself free. The slot therefore changes hands in the future's done callback, and
    ``asyncio.shield`` keeps the waiter's cancellation from reaching the future; the callback also retrieves the
    exception, so a floor that fails after its waiter left is not reported as an unretrieved exception.
    """
    from myrm_agent_harness.agent.security.path_floor import path_floor_refusal

    await slots.acquire()
    try:
        future = asyncio.get_running_loop().run_in_executor(
            None, path_floor_refusal, request.params, scope.path_policy, scope.workspace_root
        )
    except BaseException:
        slots.release()
        raise

    def release(done: asyncio.Future[Refusal | None]) -> None:
        slots.release()
        if not done.cancelled():
            done.exception()

    future.add_done_callback(release)
    return await asyncio.shield(future)


async def path_policy_error(request: MCPIPCRequest, scope: CallerScope) -> str | None:
    """Refuse a request whose parameters name a path the run's path policy forbids, a protected file or a special file.

    Every string the parameters hold is judged, not only the ones under a path key: the MCP server forwards the
    parameters to a tool the host cannot read, so a path can sit under any name. Waiting for a slot and running the
    floor share one deadline: a floor stuck on a dead mount never answers, and an unjudged request is refused rather
    than queued forever.
    """
    loop = asyncio.get_running_loop()
    slots = _floor_slots.get(loop)
    if slots is None:
        slots = _floor_slots[loop] = asyncio.Semaphore(_FLOOR_CONCURRENCY)
    try:
        refusal = await asyncio.wait_for(_run_floor(request, scope, slots), timeout=_FLOOR_DEADLINE_SECONDS)
    except TimeoutError:
        logger.warning("Path floor did not answer within %.1f seconds; refusing the call", _FLOOR_DEADLINE_SECONDS)
        return _FLOOR_TIMEOUT_MESSAGE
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
