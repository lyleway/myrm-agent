"""Runtime status of one MCP server as the connection pool sees it.

[INPUT]
- connection_pool_types::ConnectionStatus, MCPConnection, MCPServerState, MCPStartupBackoff (POS: the pool's connection, state and backoff models)

[OUTPUT]
- describe_server_runtime: state and usage metrics of one server across a pool's connections, startup cooldown and standing refusal

[POS]
Internal support module for ``connection_manager.py``.
"""

from __future__ import annotations

from collections.abc import Iterable

from .connection_pool_types import ConnectionStatus, MCPConnection, MCPServerState, MCPStartupBackoff


def describe_server_runtime(
    connections: Iterable[MCPConnection],
    backoff: MCPStartupBackoff,
    server_name: str,
    *,
    auth_required: bool,
) -> dict[str, object]:
    """Describe *server_name*: its live session if a connection holds one, else why it has none.

    A server without a live session is ``AUTH_REQUIRED`` while its latest answer refused our credentials (*auth_required*),
    otherwise ``ERROR`` while its startup cools down, otherwise ``OFFLINE``.
    """
    for conn in connections:
        if conn.status == ConnectionStatus.CLOSED:
            continue
        actor = conn._resolve_actor(server_name)
        if actor is not None:
            return {
                "server_name": server_name,
                "state": conn.get_server_state(server_name).value,
                "healthy": actor.is_healthy(),
                "tool_count": len(actor.tools),
                "use_count": conn.metrics.use_count,
                "error_count": conn.metrics.error_count,
                "total_tokens_consumed": conn.metrics.total_tokens_consumed,
                "last_used": conn.metrics.last_used,
                "last_error": conn.metrics.last_error,
            }

    cooldown = backoff.cooldown_for_server(server_name)
    if cooldown is None and not auth_required:
        return {
            "server_name": server_name,
            "state": MCPServerState.OFFLINE.value,
            "healthy": False,
            "tool_count": 0,
            "use_count": 0,
            "error_count": 0,
            "total_tokens_consumed": 0,
        }
    status: dict[str, object] = {
        "server_name": server_name,
        "state": (MCPServerState.AUTH_REQUIRED if auth_required else MCPServerState.ERROR).value,
        "healthy": False,
        "tool_count": 0,
    }
    if cooldown is not None:
        status["cooldown_remaining_seconds"] = round(cooldown[0], 1)
        status["last_error"] = cooldown[1]
    return status
