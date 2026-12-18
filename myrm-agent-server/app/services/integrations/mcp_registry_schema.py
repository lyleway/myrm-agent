"""Wire models of the official MCP Registry (``server.json``).

[INPUT]
- pydantic (POS: validation of the registry's JSON)

[OUTPUT]
- WireServerResponse: one ``{"server": ...}`` entry of a list or detail response
- WireServerList: a ``GET /v0.1/servers`` page (entries stay raw so one bad entry cannot sink the page)
- WireServer / WirePackage / WireTransport / WireInput / WireKeyValue / WireArgument

[POS]
Only the fields this app reads; everything else the registry sends is ignored.
Spec: https://github.com/modelcontextprotocol/registry (docs/reference/server-json).
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class _Wire(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)


class WireInput(_Wire):
    """A value the user may have to supply (``Input`` in the spec)."""

    description: str = ""
    is_required: bool = Field(default=False, alias="isRequired")
    is_secret: bool = Field(default=False, alias="isSecret")
    default: str | None = None
    choices: list[str] = Field(default_factory=list)
    value: str | None = None


class WireInputWithVariables(WireInput):
    """An input whose ``value`` template references named sub-inputs."""

    variables: dict[str, WireInput] = Field(default_factory=dict)


class WireKeyValue(WireInputWithVariables):
    """An environment variable or HTTP header."""

    name: str


class WireArgument(WireInputWithVariables):
    """A runtime or package command-line argument: ``positional`` or ``named``."""

    type: str
    name: str = ""
    value_hint: str | None = Field(default=None, alias="valueHint")


class WireTransport(_Wire):
    """How a client reaches the server: ``stdio`` for packages, ``streamable-http`` / ``sse`` for remotes."""

    type: str
    url: str = ""
    headers: list[WireKeyValue] = Field(default_factory=list)
    variables: dict[str, WireInput] = Field(default_factory=dict)


class WirePackage(_Wire):
    registry_type: str = Field(alias="registryType")
    registry_base_url: str | None = Field(default=None, alias="registryBaseUrl")
    identifier: str
    version: str | None = None
    runtime_hint: str | None = Field(default=None, alias="runtimeHint")
    runtime_arguments: list[WireArgument] = Field(default_factory=list, alias="runtimeArguments")
    package_arguments: list[WireArgument] = Field(default_factory=list, alias="packageArguments")
    environment_variables: list[WireKeyValue] = Field(default_factory=list, alias="environmentVariables")
    transport: WireTransport


class WireIcon(_Wire):
    src: str
    theme: str | None = None


class WireRepository(_Wire):
    url: str = ""


class WireServer(_Wire):
    name: str
    description: str = ""
    title: str | None = None
    website_url: str | None = Field(default=None, alias="websiteUrl")
    icons: list[WireIcon] = Field(default_factory=list)
    repository: WireRepository | None = None
    remotes: list[WireTransport] = Field(default_factory=list)
    packages: list[WirePackage] = Field(default_factory=list)


class WireServerResponse(_Wire):
    server: WireServer


class WireListMetadata(_Wire):
    next_cursor: str | None = Field(default=None, alias="nextCursor")


class WireServerList(_Wire):
    servers: list[object] = Field(default_factory=list)
    metadata: WireListMetadata = Field(default_factory=WireListMetadata)
