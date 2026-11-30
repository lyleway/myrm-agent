"""MCP Configuration.

MCP server configuration models passed to the Agent.

[INPUT]
- server_identity::fold_mcp_name, mcp_server_component (POS: server identity rule)
- tool_name::TOOL_NAME_MARKER, TOOL_NAME_DELIMITER, clamp_tool_name (POS: shape and 64-character budget of a tool name)

[OUTPUT]
- MCPAuthProvider: Authentication provider protocol for remote MCP servers.
- MCPConfig: MCP server configuration (SSE, Stdio, Streamable HTTP).
- mcp_config_to_runtime_dict: Serialize MCPServerConfigProtocol into a complete runtime dict preserving auth, TLS, filters, and callbacks.
- should_register_mcp_tool: Per-server include/exclude filter for MCP tool whitelisting.
- sanitize_mcp_name_component: Sanitize name component for ``mcp__{server}__{tool}`` generation (replaces non-alnum, collapses consecutive underscores, strips leading/trailing underscores, falls back to 'unnamed').
- is_mcp_tool_name: Check if a tool name follows the ``mcp__{server}__{tool}`` convention.
- mcp_tool_prefix: The ``mcp__{server}__`` prefix every tool of one server carries, the single place it is derived from a server name (the ``{server}`` segment is ``mcp_server_component``).
- mcp_tool_name: The name the model sees for one tool of one server: the prefix plus the sanitized tool name, clamped to the 64-character name budget; registration and bare-name lookup both build it here.
- parse_mcp_tool_name: Parse ``mcp__{server}__{tool}`` into (server, tool) tuple.
- mcp_config_to_runtime_dict: Serialize an MCPServerConfigProtocol into a complete runtime dictionary preserving auth, TLS, filtering, and callback attributes.

[POS]
MCP Configuration
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from pydantic import BaseModel, Field, model_validator

from .server_identity import fold_mcp_name, mcp_server_component
from .tool_name import TOOL_NAME_DELIMITER, TOOL_NAME_MARKER, clamp_tool_name


@runtime_checkable
class MCPAuthProvider(Protocol):
    """Authentication provider for remote MCP servers.

    Framework-level Protocol — business layer injects concrete implementations
    (e.g. OAuth 2.0 + PKCE, API key, custom token exchange).

    A pooled HTTP session asks the provider as each request goes out, so a credential that rotates or is revoked
    reaches the next request without a reconnect, and a refusal (HTTP 401) makes the session ask again at once.
    Answers are reused for a few seconds, so ``get_auth_headers`` has to be cheap while its credential is unchanged.
    A one-off connection (tool enumeration, a settings check) asks once. The headers returned override the config's
    static ``headers`` of the same name; leave a header out of the answer when its value cannot be produced right now.
    """

    async def get_auth_headers(self, server_name: str, server_url: str) -> dict[str, str]:
        """Return authentication headers for the given MCP server.

        Args:
            server_name: Unique MCP server identifier from MCPConfig.name
            server_url: Target URL for SSE/HTTP connections

        Returns:
            Dict of HTTP headers (e.g. {"Authorization": "Bearer <token>"}).
            Return empty dict if no auth is needed.
        """
        ...


class MCPConfig(BaseModel):
    """MCP server configuration passed to the Agent.

    Supports three transport types:
    - SSE: Server-Sent Events (HTTP)
    - Stdio: Standard I/O
    - Streamable HTTP

    Attributes:
        name: Unique server identifier
        type: Transport type (sse, stdio, streamable_http)
        url: URL for SSE/HTTP connections (required when type=sse/streamable_http)
        command: Command for stdio connections (required when type=stdio)
        args: Arguments for stdio command
        description: Service description for LLM skill selection
        extra_params: Extra parameters passed to the underlying client
        auth_provider: Authentication provider (injected by business layer)

    Example:
        >>> config = MCPConfig(
        ...     name="filesystem",
        ...     type="stdio",
        ...     command="npx",
        ...     args=["-y", "@modelcontextprotocol/server-filesystem", "/workspace"],
        ...     description="File system operations",
        ... )
    """

    model_config = {"arbitrary_types_allowed": True}

    name: str = Field(..., description="MCP server name (unique identifier)")
    type: str = Field(default="", description="Connection type: sse, stdio, streamable_http (auto-inferred if omitted)")
    url: str | None = Field(default=None, description="URL for SSE or HTTP connections")
    command: str | None = Field(default=None, description="Command for stdio connections")

    @model_validator(mode="before")
    @classmethod
    def _infer_type(cls, data: dict[str, object]) -> dict[str, object]:
        """Auto-infer transport type from url/command when type is omitted."""
        if isinstance(data, dict) and not data.get("type"):
            if data.get("command"):
                data["type"] = "stdio"
            elif data.get("url"):
                url = str(data["url"])
                data["type"] = "streamable_http" if "/mcp" in url else "sse"
            else:
                raise ValueError(
                    f"MCPConfig '{data.get('name', '?')}': cannot infer 'type' — provide 'type', 'command', or 'url'"
                )
        return data

    args: list[str] | None = Field(default=None, description="Arguments for stdio connections")
    description: str = Field(
        default="",
        description="Service description for LLM skill selection",
    )
    headers: dict[str, str] | None = Field(
        default=None,
        description=(
            "HTTP headers for SSE/streamable_http connections. "
            "Values may contain secret references (e.g. {{secret:KEY_NAME}}) "
            "that the MCPAuthProvider resolves as each request goes out; "
            "with a provider, a reference it does not resolve is left off the request."
        ),
    )
    extra_params: dict[str, object] | None = Field(default=None, description="Additional parameters for client")
    required_secrets: list[str] | None = Field(
        default=None,
        description="List of secret keys this MCP server is allowed to access (Scoped Secret Injection)",
    )
    tool_include: list[str] | None = Field(
        default=None,
        description=(
            "Tool whitelist: only these tool names are registered. "
            "None/empty = no whitelist constraint. Takes precedence over tool_exclude."
        ),
    )
    tool_exclude: list[str] | None = Field(
        default=None,
        description=(
            "Tool blacklist: all tools EXCEPT these are registered. "
            "Ignored when tool_include is non-empty. None/empty = no blacklist constraint."
        ),
    )
    host_serial: bool = Field(
        default=False,
        description=(
            "Host-level serial execution policy. When true, none of this server's tools runs alongside "
            "another tool call the model issues, whatever the server declares about its tools. Calls made "
            "from a script are not covered: they queue one at a time on this server's session but may "
            "overlap calls to other servers."
        ),
    )
    cache_ttl_seconds: int | None = Field(
        default=None,
        ge=0,
        description=(
            "Session-scoped result-cache TTL for tools explicitly listed in cacheable_tools. "
            "None or 0 disables caching; positive values enable the listed tools only."
        ),
    )
    cacheable_tools: list[str] | None = Field(
        default=None,
        description=(
            "Explicit allowlist of canonical `tools/list` names whose results may be cached (needs "
            "cache_ttl_seconds). Only list stable read-only tools; never list writes or volatile ticket/status queries."
        ),
    )
    connect_timeout: float = Field(
        default=15.0,
        ge=1.0,
        le=600.0,
        description="Connection timeout in seconds (stdio startup may be slow)",
    )
    execute_timeout: float = Field(
        default=120.0,
        ge=1.0,
        le=600.0,
        description="Tool execution timeout in seconds (complex operations like DB queries need more time)",
    )
    keepalive_interval: float | None = Field(
        default=None,
        ge=5.0,
        le=3600.0,
        description=(
            "Optional keepalive interval for remote MCP transports (sse/streamable_http). "
            "None uses the framework default; stdio always ignores keepalive."
        ),
    )
    max_output_chars: int = Field(
        default=100_000,
        ge=1000,
        le=10_000_000,
        description=(
            "Maximum characters for tool result text before truncation. "
            "Prevents oversized MCP responses from blowing up the LLM context window. "
            "Set to a higher value for servers that legitimately return large payloads."
        ),
    )
    ssl_verify: bool | str | None = Field(
        default=None,
        description=(
            "TLS certificate verification for HTTP/SSE transports. "
            "None or True = default CA verification; False = disable; "
            "str = path to a custom CA bundle — a PEM file or an OpenSSL "
            "capath directory of hashed certs (supports ~ expansion)"
        ),
    )
    client_cert: str | None = Field(
        default=None,
        description=(
            "TLS client certificate path for mTLS (mutual TLS). "
            "PEM file containing the client certificate (supports ~ expansion). "
            "Only applies to sse/streamable_http transports."
        ),
    )
    client_key: str | None = Field(
        default=None,
        description=(
            "TLS client private key path (separate from cert). "
            "Optional — omit if the key is bundled in the client_cert PEM. "
            "Supports ~ expansion."
        ),
    )
    client_key_password: str | None = Field(
        default=None,
        description=(
            "Passphrase for an encrypted client private key. "
            "Stored encrypted at rest by the business layer; never logged. "
            "Required only when the key (separate or bundled in client_cert) is passphrase-protected."
        ),
    )
    auth_provider: MCPAuthProvider | None = Field(
        default=None,
        exclude=True,
        description="Authentication provider for remote connections (business layer injects)",
    )
    oversized_result_handler: object | None = Field(
        default=None,
        exclude=True,
        description=(
            "Callback to persist the oversized MCP tool outputs of the calls made with this config "
            "(business layer injects); applied per call, never held by the shared session"
        ),
    )
    elicitation_handler: object | None = Field(
        default=None,
        exclude=True,
        description="Async callback for MCP elicitation (user confirmation, business layer injects)",
    )

    @model_validator(mode="after")
    def _validate_transport(self) -> MCPConfig:
        if self.type in ("sse", "streamable_http") and not self.url:
            raise ValueError(f"MCPConfig '{self.name}': type='{self.type}' requires 'url'")
        if self.type == "stdio" and not self.command:
            raise ValueError(f"MCPConfig '{self.name}': type='stdio' requires 'command'")
        if self.client_key and not self.client_cert:
            raise ValueError(
                f"MCPConfig '{self.name}': 'client_key' requires 'client_cert' "
                f"(a private key cannot be used without its certificate)"
            )
        if self.client_key_password and not self.client_cert:
            raise ValueError(
                f"MCPConfig '{self.name}': 'client_key_password' requires 'client_cert' "
                f"(set the client certificate whose key is passphrase-protected)"
            )
        return self


def should_register_mcp_tool(
    tool_name: str,
    tool_include: list[str] | None,
    tool_exclude: list[str] | None,
) -> bool:
    """Decide whether an MCP tool passes the per-server include/exclude filter.

    Single source of truth for MCP tool whitelisting (mirrors the include/exclude
    semantics so direct and PTC-skill paths stay consistent):
    - ``tool_include`` non-empty → only listed tools register (whitelist).
    - else ``tool_exclude`` non-empty → all but listed tools register (blacklist).
    - both empty/None → register all (zero-config default = full registration).
    """
    if tool_include:
        return tool_name in tool_include
    if tool_exclude:
        return tool_name not in tool_exclude
    return True


def sanitize_mcp_name_component(value: str) -> str:
    """Sanitize an MCP name component for safe tool-name generation.

    Replaces any character outside ``[A-Za-z0-9_]`` with ``_``,
    collapses consecutive underscores into one, and strips leading/
    trailing underscores so the ``__`` delimiter in
    ``mcp__{server}__{tool}`` stays unambiguous.  Falls back to
    ``'unnamed'`` when the result would otherwise be empty.
    Generated names satisfy provider validation rules
    (e.g. OpenAI's function-name regex).
    """
    return fold_mcp_name(str(value or "")) or "unnamed"


def is_mcp_tool_name(name: str) -> bool:
    """Return True if *name* follows the ``mcp__{server}__{tool}`` convention."""
    return name.startswith(TOOL_NAME_MARKER) and TOOL_NAME_DELIMITER in name[len(TOOL_NAME_MARKER) :]


def mcp_tool_prefix(server_name: str) -> str:
    """Return the ``mcp__{server}__`` prefix that every tool of *server_name* carries.

    The server component never contains ``__``, so one server's prefix is never
    the start of another server's tool names (``mcp__a__`` does not match ``mcp__a_b__x``).
    Names that differ only in characters the component drops (``天气`` and ``我的服务``) still get
    different prefixes: see ``mcp_server_component``.
    """
    return f"{TOOL_NAME_MARKER}{mcp_server_component(server_name)}{TOOL_NAME_DELIMITER}"


def mcp_tool_name(server_name: str, tool_name: str) -> str:
    """Return the name the model sees for the tool *tool_name* of *server_name*: ``mcp__{server}__{tool}``.

    The tool name is sanitized (see ``sanitize_mcp_name_component``). A name over the 64-character budget keeps the
    server's prefix and ends with a digest of the whole name (see ``clamp_tool_name``), so every key derived from the
    prefix is unchanged. Registration and bare-name lookup both call this, which is what makes them agree.
    """
    return clamp_tool_name(mcp_tool_prefix(server_name), sanitize_mcp_name_component(tool_name))


def parse_mcp_tool_name(name: str) -> tuple[str, str] | None:
    """Parse ``mcp__{server}__{tool}`` into ``(server, tool)``.

    Returns None if *name* does not match the convention.
    The double-underscore delimiter is unambiguous even when server or
    tool names contain single underscores.
    """
    if not name.startswith(TOOL_NAME_MARKER):
        return None
    rest = name[len(TOOL_NAME_MARKER) :]
    idx = rest.find(TOOL_NAME_DELIMITER)
    if idx <= 0:
        return None
    return rest[:idx], rest[idx + len(TOOL_NAME_DELIMITER) :]


def mcp_config_to_runtime_dict(cfg: object) -> dict[str, object]:
    """Serialize an MCP server config into a complete runtime dictionary.

    Single source of truth used by ``mcp_routing`` and ``core_generator`` when
    persisting MCP configs into ``MCPSkillData.config``. Preserves every field
    the pool key reads (``pool_key.KEYED_FIELDS`` and the per-chat objects of
    ``pool_key.KEYED_BY_PRESENCE``), so PTC execution reuses the warm pooled
    session without cache misses or credential loss.
    """
    return {
        "name": getattr(cfg, "name", ""),
        "type": getattr(cfg, "type", "stdio"),
        "url": getattr(cfg, "url", None),
        "command": getattr(cfg, "command", None),
        "args": getattr(cfg, "args", None),
        "description": getattr(cfg, "description", ""),
        "headers": getattr(cfg, "headers", None),
        "extra_params": getattr(cfg, "extra_params", None),
        "required_secrets": getattr(cfg, "required_secrets", None),
        "tool_include": getattr(cfg, "tool_include", None),
        "tool_exclude": getattr(cfg, "tool_exclude", None),
        "host_serial": getattr(cfg, "host_serial", False),
        "cache_ttl_seconds": getattr(cfg, "cache_ttl_seconds", None),
        "cacheable_tools": getattr(cfg, "cacheable_tools", None),
        "connect_timeout": getattr(cfg, "connect_timeout", 15.0),
        "execute_timeout": getattr(cfg, "execute_timeout", 120.0),
        "keepalive_interval": getattr(cfg, "keepalive_interval", None),
        "max_output_chars": getattr(cfg, "max_output_chars", 100_000),
        "ssl_verify": getattr(cfg, "ssl_verify", None),
        "client_cert": getattr(cfg, "client_cert", None),
        "client_key": getattr(cfg, "client_key", None),
        "client_key_password": getattr(cfg, "client_key_password", None),
        "auth_provider": getattr(cfg, "auth_provider", None),
        "oversized_result_handler": getattr(cfg, "oversized_result_handler", None),
        "elicitation_handler": getattr(cfg, "elicitation_handler", None),
    }


__all__ = [
    "MCPAuthProvider",
    "MCPConfig",
    "is_mcp_tool_name",
    "mcp_config_to_runtime_dict",
    "mcp_tool_name",
    "mcp_tool_prefix",
    "parse_mcp_tool_name",
    "sanitize_mcp_name_component",
    "should_register_mcp_tool",
]
