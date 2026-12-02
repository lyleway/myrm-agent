"""Which MCP config fields decide that two configs share one warm connection.

[INPUT]
- config::MCPConfig (POS: the config model whose every field is classified here)
- client::MCPServerConfigProtocol (POS: the config shape the pool is handed)
- credential_owner::credential_owner_of (POS: whose credentials an auth provider presents)

[OUTPUT]
- KEYED_FIELDS: the fields whose value makes a config a different connection
- KEYED_BY_PRESENCE: the per-chat objects whose being set, not which object, makes a config a different connection
- UNKEYED_FIELDS: the fields left out of the key, each with the reason
- pool_key: the digest that names the warm connection of a list of server configs

[POS]
MCP connection pool layer. Two configs may share a session only when nothing the session is or does differs between
them: a field the session reads when it connects or on every call belongs in the key, otherwise the later config
silently gets the earlier one's value. Every ``MCPConfig`` field is listed in one of the three places, and a test fails
on a field that is in none, so a new field cannot end up outside the key by accident. The owner of a provider's
credentials is part of the key as well, so two principals never share a session that presents one's credentials.
"""

from __future__ import annotations

import hashlib
import json
from typing import TYPE_CHECKING, Final

from .config import MCPConfig
from .credential_owner import credential_owner_of

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from .client import MCPServerConfigProtocol

KEYED_FIELDS: Final[tuple[str, ...]] = (
    "name",
    "type",
    "url",
    "command",
    "args",
    "headers",
    "extra_params",
    "tool_include",
    "tool_exclude",
    "keepalive_interval",
    "connect_timeout",
    "execute_timeout",
    "max_output_chars",
    "ssl_verify",
    "client_cert",
    "client_key",
    "client_key_password",
)

# Objects built anew for every chat: keying on which object it is would stop all sharing, and the session keeps the
# one of the chat that created it. Whether one is set still decides what the session is: a provider takes over the
# ``{{secret:..}}`` headers (``static_headers``) and is asked for the credentials of every request, a handler decides
# what becomes of a question from the server. A session made by a caller that sets none (for example a background
# sync) must not be handed to a chat that sets them, nor the other way round. A provider also decides whose credentials
# the session presents (``credential_owner_of``): that owner is keyed too, so the chats of one agent share a session
# and another agent's chat does not borrow it.
KEYED_BY_PRESENCE: Final[tuple[str, ...]] = (
    "auth_provider",
    "elicitation_handler",
)

UNKEYED_FIELDS: Final[Mapping[str, str]] = {
    "description": "Skill-selection text for the model; the session never reads it.",
    "host_serial": (
        "Read when an agent is built, to judge whether the tools it reaches may run side by side; "
        "the session never reads it."
    ),
    "required_secrets": (
        "Read when the config is assembled: it selects the secrets baked into the keyed env of a stdio server."
    ),
    "cache_ttl_seconds": "Result-cache policy of the tool wrapper in front of the session; the session never reads it.",
    "cacheable_tools": "Result-cache policy of the tool wrapper in front of the session; the session never reads it.",
    "oversized_result_handler": (
        "Resolved per call from the context of the caller (``call_scope``); the session never holds one."
    ),
}

_HTTP_TYPES: Final = frozenset({"sse", "streamable_http"})
# A stdio server has no endpoint and an HTTP server has no launch command, so the other transport's value is noise.
_STDIO_ONLY: Final = frozenset({"command", "args"})
_HTTP_ONLY: Final = frozenset({"url"})
# A config object that lacks a field is read as the model's default, as the connection itself reads it.
_DEFAULTS: Final[Mapping[str, object]] = {
    name: info.default for name, info in MCPConfig.model_fields.items() if not info.is_required()
}


def _applies(field: str, transport: str) -> bool:
    if field in _STDIO_ONLY:
        return transport == "stdio"
    if field in _HTTP_ONLY:
        return transport in _HTTP_TYPES
    return True


def _keyed_values(server: MCPServerConfigProtocol) -> dict[str, object]:
    values: dict[str, object] = {
        field: getattr(server, field, _DEFAULTS.get(field)) if _applies(field, server.type) else None
        for field in KEYED_FIELDS
    }
    values.update({f"{field}_set": getattr(server, field, None) is not None for field in KEYED_BY_PRESENCE})
    values["auth_provider_owner"] = credential_owner_of(getattr(server, "auth_provider", None))
    return values


def pool_key(config: Sequence[MCPServerConfigProtocol]) -> str:
    """Name the warm connection of *config*: configs whose keyed fields are all equal get the same digest."""
    servers = [_keyed_values(server) for server in sorted(config, key=lambda server: server.name)]
    return hashlib.sha256(json.dumps(servers, sort_keys=True, default=str).encode()).hexdigest()
