"""MCP registry API contract: the servers a registry lists and the ways to add them.

[INPUT]
- pydantic (POS: DTO validation and camelCase aliases)

[OUTPUT]
- RegistryInput: a slot of an install option the user fills, or a credential it declares
- RegistryInstallOption: one ready-to-save MCP connection
- RegistryServer: one listed server with its install options
- RegistrySearchResult: one page of listed servers

[POS]
Response model of ``GET /integrations/mcp/registry/search``. ``services.integrations.mcp_registry`` builds it from the
registry's ``server.json`` entries and the route returns it as it is (camelCase on the wire).
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel


class _Contract(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, frozen=True)


class RegistryInput(_Contract):
    """A slot the user (or the agent's secret vault) fills before the server can run."""

    target: Literal["env", "header"]
    name: str
    description: str = ""
    required: bool = False
    # A credential: the UI only declares it, the value is added later in Agent Secrets.
    secret: bool = False
    default: str | None = None
    choices: list[str] = Field(default_factory=list)


class RegistryInstallOption(_Contract):
    """One way to add a registry server to the MCP configuration."""

    transport: Literal["streamable_http", "sse", "stdio"]
    url: str | None = None
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    # Publisher-fixed values, written to the config as they are.
    env: dict[str, str] = Field(default_factory=dict)
    headers: dict[str, str] = Field(default_factory=dict)
    inputs: list[RegistryInput] = Field(default_factory=list)


class RegistryServer(_Contract):
    """A listed server; with no install option it is shown with a details link only."""

    # The registry's name for the server (``io.github.org/server``).
    qualified_name: str
    display_name: str
    description: str = ""
    version: str = ""
    icon_url: str | None = None
    homepage: str | None = None
    install_options: list[RegistryInstallOption] = Field(default_factory=list)


class RegistrySearchResult(_Contract):
    """One page of servers; ``next_cursor`` is opaque and ``None`` on the last page."""

    servers: list[RegistryServer] = Field(default_factory=list)
    next_cursor: str | None = None
