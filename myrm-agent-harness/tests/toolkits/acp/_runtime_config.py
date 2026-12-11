"""The ``RuntimeConfig`` fields a test may set, typed field by field, so a config built from them is checked."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TypedDict

from myrm_agent_harness.toolkits.acp.client_identity import ClientIdentity
from myrm_agent_harness.toolkits.acp.mcp_servers import McpServerConfig
from myrm_agent_harness.toolkits.acp.types import AuthMode, PermissionMode


class RuntimeConfigOverrides(TypedDict, total=False):
    """The ``RuntimeConfig`` fields that have a default; a test passes the ones it needs another value for."""

    command: str | None
    args: list[str]
    env: dict[str, str] | None
    timeout_seconds: int
    permission_mode: PermissionMode
    auth_mode: AuthMode
    mcp_servers: Sequence[McpServerConfig]
    max_response_chars: int
    max_turns: int
    description: str
    account_home: str | None
    client: ClientIdentity
    history_token_budget: int
    ask_mode: str | None
