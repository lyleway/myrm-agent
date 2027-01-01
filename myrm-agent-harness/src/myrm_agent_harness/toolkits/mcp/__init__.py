"""MCP (Model Context Protocol) module.

Provides MCP client integration with:
- SSE, Stdio, Streamable HTTP transports
- Parallel multi-server tool fetching
- User-friendly configuration interface
- Connection pool management
- URL SSRF protection and response validation (security submodule)


[INPUT]
- agent::MCPAgent (POS: MCP agent layer)
- annotations::recorded_annotations (POS: what an MCP server declares about its own tools, as the host recorded it)
- client::MCPClientManager, MCPServerConfigProtocol (POS: MCP client management layer)
- config::MCPConfig (POS: MCP user-facing configuration)
- connection_manager::MCPConnectionManager, get_mcp_connection, get_mcp_connection_manager (POS: MCP connection pool layer)
- env_guard::is_dangerous_env_key, sanitize_mcp_env (POS: MCP stdio security guard layer. Framework-level pure functions for environment variable sanitization.)
- oauth::MCPOAuthConfig, MCPOAuthProvider, MCPOAuthRefreshFailure, MCPOAuthToken, MCPOAuthTokenStore, build_authorization_url, generate_pkce_pair, server_origin_of (POS: MCP OAuth 2.0 + PKCE authentication. Framework-level provider implementing MCPAuthProvider, delegating token storage to the business layer.)
- placeholders::expand_placeholders, resolve_stdio_launch (POS: Framework-level MCP runtime parameter resolution. Plain functions, no agent or business coupling.)
- result_processing::OversizedResultHandler (POS: MCP tool result normalization)
- security (POS: MCP security — URL SSRF protection and response validation)
- schema (POS: MCP inbound tool schema normalization — canonicalization, $ref inlining, composite flattening, argument coercion)
- structured_tool::SafeStructuredTool (POS: MCP/OpenAPI tool construction. Framework-level handling of the langchain-core ``config``/``run_manager`` parameter-name collision.)

[OUTPUT]
- MCPAgent, MCPClientManager, MCPConfig, MCPConnectionManager, MCPServerConfigProtocol: core MCP types
- OversizedResultHandler: callback type for vault-spilling oversized MCP tool outputs
- get_schema_coercion_stats/reset_schema_coercion_stats: runtime counters for MCP schema coercion observability
- MCPResponseError, MCPResponseValidator, MCPURLValidator, ResolvedURL, URLValidationError: security types
- get_mcp_connection, get_mcp_connection_manager: connection pool accessors
- recorded_annotations: the hints a converted tool's server declared for it, to show and never to trust
- MCPOAuthConfig, MCPOAuthProvider, MCPOAuthRefreshFailure, MCPOAuthToken, MCPOAuthTokenStore, build_authorization_url, generate_pkce_pair: OAuth provider, token types and PKCE helpers
- server_origin_of: the origin an OAuth token is bound to
- expand_placeholders, resolve_stdio_launch, is_dangerous_env_key, sanitize_mcp_env: stdio launch resolution and environment guard
- SafeStructuredTool: the tool class converted MCP tools are built on

[POS]
MCP toolkit entry point. Aggregates client management, agent tool fetching, connection pooling,
configuration, and security validation for unified MCP protocol support.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.mcp.agent import MCPAgent
    from myrm_agent_harness.toolkits.mcp.annotations import recorded_annotations
    from myrm_agent_harness.toolkits.mcp.client import MCPClientManager, MCPServerConfigProtocol
    from myrm_agent_harness.toolkits.mcp.config import MCPConfig
    from myrm_agent_harness.toolkits.mcp.connection_manager import (
        MCPConnectionManager,
        get_mcp_connection,
        get_mcp_connection_manager,
    )
    from myrm_agent_harness.toolkits.mcp.env_guard import is_dangerous_env_key, sanitize_mcp_env
    from myrm_agent_harness.toolkits.mcp.oauth import (
        MCPOAuthConfig,
        MCPOAuthProvider,
        MCPOAuthRefreshFailure,
        MCPOAuthToken,
        MCPOAuthTokenStore,
        build_authorization_url,
        generate_pkce_pair,
        server_origin_of,
    )
    from myrm_agent_harness.toolkits.mcp.placeholders import expand_placeholders, resolve_stdio_launch
    from myrm_agent_harness.toolkits.mcp.result_processing import OversizedResultHandler
    from myrm_agent_harness.toolkits.mcp.schema import get_schema_coercion_stats, reset_schema_coercion_stats
    from myrm_agent_harness.toolkits.mcp.security import (
        MCPResponseError,
        MCPResponseValidator,
        MCPURLValidator,
        ResolvedURL,
        URLValidationError,
    )
    from myrm_agent_harness.toolkits.mcp.structured_tool import SafeStructuredTool

_EXPORTS: dict[str, tuple[str, str]] = {
    "MCPAgent": ("myrm_agent_harness.toolkits.mcp.agent", "MCPAgent"),
    "MCPClientManager": ("myrm_agent_harness.toolkits.mcp.client", "MCPClientManager"),
    "MCPConfig": ("myrm_agent_harness.toolkits.mcp.config", "MCPConfig"),
    "MCPConnectionManager": ("myrm_agent_harness.toolkits.mcp.connection_manager", "MCPConnectionManager"),
    "MCPOAuthConfig": ("myrm_agent_harness.toolkits.mcp.oauth", "MCPOAuthConfig"),
    "MCPOAuthProvider": ("myrm_agent_harness.toolkits.mcp.oauth", "MCPOAuthProvider"),
    "MCPOAuthRefreshFailure": ("myrm_agent_harness.toolkits.mcp.oauth", "MCPOAuthRefreshFailure"),
    "MCPOAuthToken": ("myrm_agent_harness.toolkits.mcp.oauth", "MCPOAuthToken"),
    "MCPOAuthTokenStore": ("myrm_agent_harness.toolkits.mcp.oauth", "MCPOAuthTokenStore"),
    "MCPResponseError": ("myrm_agent_harness.toolkits.mcp.security", "MCPResponseError"),
    "MCPResponseValidator": ("myrm_agent_harness.toolkits.mcp.security", "MCPResponseValidator"),
    "MCPServerConfigProtocol": ("myrm_agent_harness.toolkits.mcp.client", "MCPServerConfigProtocol"),
    "MCPURLValidator": ("myrm_agent_harness.toolkits.mcp.security", "MCPURLValidator"),
    "OversizedResultHandler": ("myrm_agent_harness.toolkits.mcp.result_processing", "OversizedResultHandler"),
    "ResolvedURL": ("myrm_agent_harness.toolkits.mcp.security", "ResolvedURL"),
    "SafeStructuredTool": ("myrm_agent_harness.toolkits.mcp.structured_tool", "SafeStructuredTool"),
    "URLValidationError": ("myrm_agent_harness.toolkits.mcp.security", "URLValidationError"),
    "build_authorization_url": ("myrm_agent_harness.toolkits.mcp.oauth", "build_authorization_url"),
    "expand_placeholders": ("myrm_agent_harness.toolkits.mcp.placeholders", "expand_placeholders"),
    "generate_pkce_pair": ("myrm_agent_harness.toolkits.mcp.oauth", "generate_pkce_pair"),
    "get_mcp_connection": ("myrm_agent_harness.toolkits.mcp.connection_manager", "get_mcp_connection"),
    "get_mcp_connection_manager": ("myrm_agent_harness.toolkits.mcp.connection_manager", "get_mcp_connection_manager"),
    "get_schema_coercion_stats": ("myrm_agent_harness.toolkits.mcp.schema", "get_schema_coercion_stats"),
    "is_dangerous_env_key": ("myrm_agent_harness.toolkits.mcp.env_guard", "is_dangerous_env_key"),
    "recorded_annotations": ("myrm_agent_harness.toolkits.mcp.annotations", "recorded_annotations"),
    "reset_schema_coercion_stats": ("myrm_agent_harness.toolkits.mcp.schema", "reset_schema_coercion_stats"),
    "resolve_stdio_launch": ("myrm_agent_harness.toolkits.mcp.placeholders", "resolve_stdio_launch"),
    "sanitize_mcp_env": ("myrm_agent_harness.toolkits.mcp.env_guard", "sanitize_mcp_env"),
    "server_origin_of": ("myrm_agent_harness.toolkits.mcp.oauth", "server_origin_of"),
}

__all__ = [
    "MCPAgent",
    "MCPClientManager",
    "MCPConfig",
    "MCPConnectionManager",
    "MCPOAuthConfig",
    "MCPOAuthProvider",
    "MCPOAuthRefreshFailure",
    "MCPOAuthToken",
    "MCPOAuthTokenStore",
    "MCPResponseError",
    "MCPResponseValidator",
    "MCPServerConfigProtocol",
    "MCPURLValidator",
    "OversizedResultHandler",
    "ResolvedURL",
    "SafeStructuredTool",
    "URLValidationError",
    "build_authorization_url",
    "expand_placeholders",
    "generate_pkce_pair",
    "get_mcp_connection",
    "get_mcp_connection_manager",
    "get_schema_coercion_stats",
    "is_dangerous_env_key",
    "recorded_annotations",
    "reset_schema_coercion_stats",
    "resolve_stdio_launch",
    "sanitize_mcp_env",
    "server_origin_of",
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
