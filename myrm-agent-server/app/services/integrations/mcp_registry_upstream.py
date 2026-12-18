"""Wire models of the MCP Registry REST protocol: the subset the Settings install flow reads.

[INPUT]
- pydantic (POS: tolerant parsing of untrusted registry JSON)

[OUTPUT]
- UpstreamEntry: one ``servers[]`` element of ``GET /v0.1/servers`` (a ``server.json`` plus the registry's own metadata)
- UpstreamServer, UpstreamTransport, UpstreamPackage, UpstreamKeyValue, UpstreamArgument: the ``server.json`` parts
- UpstreamPage: one answer of ``GET /v0.1/servers``

[POS]
Registry JSON is third-party input. Every field has a default, unknown fields are ignored, and the caller validates
entries one by one so a malformed entry is skipped instead of failing the page. Nothing here decides what is safe to
install; that is ``mcp_registry_install``.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

# The registry's own bookkeeping lives under this ``_meta`` key (``status``: active / deprecated / deleted; ``isLatest``).
_OFFICIAL_META_KEY = "io.modelcontextprotocol.registry/official"


class _Wire(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="ignore", frozen=True)


class UpstreamInput(_Wire):
    """What env vars, headers and arguments share: a literal ``value``, or an open slot the user fills."""

    description: str = ""
    is_required: bool = False
    is_secret: bool = False
    value: str | None = None
    default: str | None = None
    choices: list[str] = Field(default_factory=list)
    format: str | None = None
    # Substitution slots of a templated ``value`` (``Bearer {TOKEN}``); only their presence matters here.
    variables: dict[str, object] = Field(default_factory=dict)


class UpstreamKeyValue(UpstreamInput):
    """An environment variable or an HTTP header."""

    name: str


class UpstreamArgument(UpstreamInput):
    """A command-line argument: ``positional``, or ``named`` (``name`` is the flag)."""

    type: str
    name: str | None = None


class UpstreamTransport(_Wire):
    """A way to reach a server: a ``remotes[]`` element, or the ``transport`` of a package."""

    type: str
    url: str | None = None
    headers: list[UpstreamKeyValue] = Field(default_factory=list)
    variables: dict[str, object] = Field(default_factory=dict)


class UpstreamPackage(_Wire):
    """A server distributed as a package of a public registry (npm, PyPI, OCI, ...)."""

    registry_type: str
    identifier: str
    version: str | None = None
    registry_base_url: str | None = None
    runtime_hint: str | None = None
    file_sha256: str | None = None
    transport: UpstreamTransport
    runtime_arguments: list[UpstreamArgument] = Field(default_factory=list)
    package_arguments: list[UpstreamArgument] = Field(default_factory=list)
    environment_variables: list[UpstreamKeyValue] = Field(default_factory=list)


class UpstreamIcon(_Wire):
    src: str
    # ``light`` / ``dark``: the background the publisher drew it for; no theme suits any background.
    theme: str | None = None


class UpstreamRepository(_Wire):
    url: str = ""


class UpstreamServer(_Wire):
    """The publisher-written ``server.json``."""

    name: str
    title: str | None = None
    description: str = ""
    version: str = ""
    website_url: str | None = None
    repository: UpstreamRepository | None = None
    icons: list[UpstreamIcon] = Field(default_factory=list)
    remotes: list[UpstreamTransport] = Field(default_factory=list)
    packages: list[UpstreamPackage] = Field(default_factory=list)


class UpstreamRegistryState(_Wire):
    status: str = "active"
    is_latest: bool = True


class UpstreamMeta(_Wire):
    official: UpstreamRegistryState | None = Field(default=None, alias=_OFFICIAL_META_KEY)


class UpstreamEntry(_Wire):
    server: UpstreamServer
    meta: UpstreamMeta = Field(default_factory=UpstreamMeta, alias="_meta")

    @property
    def is_active(self) -> bool:
        """Entries without registry bookkeeping count as active; deprecated and deleted ones do not."""
        return self.meta.official is None or self.meta.official.status == "active"

    @property
    def is_latest(self) -> bool:
        """A registry that lists every version of a server flags the superseded ones ``isLatest: false``."""
        return self.meta.official is None or self.meta.official.is_latest


class UpstreamPageMeta(_Wire):
    next_cursor: str | None = None


class UpstreamPage(_Wire):
    """One answer of ``GET /v0.1/servers``; ``servers`` stays raw so each entry is validated on its own."""

    servers: list[dict[str, object]] = Field(default_factory=list)
    metadata: UpstreamPageMeta = Field(default_factory=UpstreamPageMeta)
