"""Public delegation surface: hand a turn to an external coding agent and decide what it may do.

[INPUT]
- toolkits.acp.acp_agent_tools::create_invoke_acp_agent_tool (POS: Delegate tasks to external ACP-compatible agents)
- toolkits.acp.client_identity::ClientIdentity (POS: How a host introduces itself to the agents it delegates to)
- toolkits.acp.context_brief::BriefTurn, HISTORY_RELAYED_STATUS, HistoryProvider (POS: The earlier conversation a fresh agent session is given back)
- toolkits.acp.mcp_servers::HttpMcpServer, McpServerConfig, StdioMcpServer (POS: The MCP servers a host hands a delegated agent)
- toolkits.acp.runtime.acp.preflight::PreflightOutcome, PreflightResult, preflight (POS: Whether an ACP agent can take a turn, judged by a real handshake before the first turn starts it)
- toolkits.acp.runtime.orphans::reap_orphaned_agents (POS: Agents that outlive the host that started them, and the sweep that ends them)
- toolkits.acp.runtime.pool::RuntimePool (POS: Runtime pool management layer: one runtime instance per agent and workspace)
- toolkits.acp.types::the permission, event, error, session and configuration types (POS: ACP runtime type definitions layer)

[OUTPUT]
- RuntimePool, RuntimeConfig, ClientIdentity: register an agent, name the host to it, run turns on it
- RuntimeEvent, RuntimeEventType, StopReason, ContinuityStatus, AcpError, AcpErrorCode: what a turn streams back
- PermissionBroker, PermissionRequest, PermissionVerdict, PermissionMode: how the host decides what the agent may do
- CliSessionStore, CliSessionRecord: where the host keeps the agent's own conversations between turns
- BriefTurn, HistoryProvider: the earlier messages a host hands a turn that starts a conversation fresh (``run_turn(history=...)``)
- HISTORY_RELAYED_STATUS: the ``status_update`` a turn opens with when it did hand them over
- StdioMcpServer, HttpMcpServer, McpServerConfig: the MCP servers a host mounts into the agent's session
- AuthMode, BackendType: the literals ``RuntimeConfig`` takes
- create_invoke_acp_agent_tool: the tool that lets a LangChain agent delegate a task to a registered agent
- PreflightOutcome, PreflightResult, preflight: whether an agent can take a turn now, judged by a real handshake that runs no turn
- reap_orphaned_agents: the sweep a host runs once when it starts, to end the agents a host that was killed left running

[POS]
Everything a host that embeds the harness needs to run turns on an agent it does not own, and nothing else. The login
and credential state of the vendors' CLIs, installing a CLI and the inbound ACP server stay internal: a host that needs
a subscription login runs the vendor's own login command.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.acp.acp_agent_tools import create_invoke_acp_agent_tool
    from myrm_agent_harness.toolkits.acp.client_identity import ClientIdentity
    from myrm_agent_harness.toolkits.acp.context_brief import HISTORY_RELAYED_STATUS, BriefTurn, HistoryProvider
    from myrm_agent_harness.toolkits.acp.mcp_servers import HttpMcpServer, McpServerConfig, StdioMcpServer
    from myrm_agent_harness.toolkits.acp.runtime.acp.preflight import PreflightOutcome, PreflightResult, preflight
    from myrm_agent_harness.toolkits.acp.runtime.orphans import reap_orphaned_agents
    from myrm_agent_harness.toolkits.acp.runtime.pool import RuntimePool
    from myrm_agent_harness.toolkits.acp.status_updates import ContinuityStatus, StopReason
    from myrm_agent_harness.toolkits.acp.types import (
        AcpError,
        AcpErrorCode,
        AuthMode,
        BackendType,
        CliSessionRecord,
        CliSessionStore,
        PermissionBroker,
        PermissionMode,
        PermissionRequest,
        PermissionVerdict,
        RuntimeConfig,
        RuntimeEvent,
        RuntimeEventType,
    )

_EXPORTS: dict[str, tuple[str, str]] = {
    "AcpError": ("myrm_agent_harness.toolkits.acp.types", "AcpError"),
    "AcpErrorCode": ("myrm_agent_harness.toolkits.acp.types", "AcpErrorCode"),
    "AuthMode": ("myrm_agent_harness.toolkits.acp.types", "AuthMode"),
    "BackendType": ("myrm_agent_harness.toolkits.acp.types", "BackendType"),
    "BriefTurn": ("myrm_agent_harness.toolkits.acp.context_brief", "BriefTurn"),
    "CliSessionRecord": ("myrm_agent_harness.toolkits.acp.types", "CliSessionRecord"),
    "CliSessionStore": ("myrm_agent_harness.toolkits.acp.types", "CliSessionStore"),
    "ClientIdentity": ("myrm_agent_harness.toolkits.acp.client_identity", "ClientIdentity"),
    "ContinuityStatus": ("myrm_agent_harness.toolkits.acp.status_updates", "ContinuityStatus"),
    "HISTORY_RELAYED_STATUS": ("myrm_agent_harness.toolkits.acp.context_brief", "HISTORY_RELAYED_STATUS"),
    "HistoryProvider": ("myrm_agent_harness.toolkits.acp.context_brief", "HistoryProvider"),
    "HttpMcpServer": ("myrm_agent_harness.toolkits.acp.mcp_servers", "HttpMcpServer"),
    "McpServerConfig": ("myrm_agent_harness.toolkits.acp.mcp_servers", "McpServerConfig"),
    "PermissionBroker": ("myrm_agent_harness.toolkits.acp.types", "PermissionBroker"),
    "PermissionMode": ("myrm_agent_harness.toolkits.acp.types", "PermissionMode"),
    "PermissionRequest": ("myrm_agent_harness.toolkits.acp.types", "PermissionRequest"),
    "PermissionVerdict": ("myrm_agent_harness.toolkits.acp.types", "PermissionVerdict"),
    "PreflightOutcome": ("myrm_agent_harness.toolkits.acp.runtime.acp.preflight", "PreflightOutcome"),
    "PreflightResult": ("myrm_agent_harness.toolkits.acp.runtime.acp.preflight", "PreflightResult"),
    "RuntimeConfig": ("myrm_agent_harness.toolkits.acp.types", "RuntimeConfig"),
    "RuntimeEvent": ("myrm_agent_harness.toolkits.acp.types", "RuntimeEvent"),
    "RuntimeEventType": ("myrm_agent_harness.toolkits.acp.types", "RuntimeEventType"),
    "RuntimePool": ("myrm_agent_harness.toolkits.acp.runtime.pool", "RuntimePool"),
    "StdioMcpServer": ("myrm_agent_harness.toolkits.acp.mcp_servers", "StdioMcpServer"),
    "StopReason": ("myrm_agent_harness.toolkits.acp.status_updates", "StopReason"),
    "create_invoke_acp_agent_tool": ("myrm_agent_harness.toolkits.acp.acp_agent_tools", "create_invoke_acp_agent_tool"),
    "preflight": ("myrm_agent_harness.toolkits.acp.runtime.acp.preflight", "preflight"),
    "reap_orphaned_agents": ("myrm_agent_harness.toolkits.acp.runtime.orphans", "reap_orphaned_agents"),
}

__all__ = [
    "AcpError",
    "AcpErrorCode",
    "AuthMode",
    "BackendType",
    "BriefTurn",
    "CliSessionRecord",
    "CliSessionStore",
    "ClientIdentity",
    "ContinuityStatus",
    "HISTORY_RELAYED_STATUS",
    "HistoryProvider",
    "HttpMcpServer",
    "McpServerConfig",
    "PermissionBroker",
    "PermissionMode",
    "PermissionRequest",
    "PermissionVerdict",
    "PreflightOutcome",
    "PreflightResult",
    "RuntimeConfig",
    "RuntimeEvent",
    "RuntimeEventType",
    "RuntimePool",
    "StdioMcpServer",
    "StopReason",
    "create_invoke_acp_agent_tool",
    "preflight",
    "reap_orphaned_agents",
]


def __getattr__(name: str) -> object:
    try:
        module_name, attr_name = _EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from exc

    value = getattr(import_module(module_name), attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(__all__ + [name for name in globals() if not name.startswith("_")]))
