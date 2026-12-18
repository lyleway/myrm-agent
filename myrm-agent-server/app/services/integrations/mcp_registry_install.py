"""Install options: how a registry ``server.json`` becomes something the Settings UI can add in one click.

[INPUT]
- app.schemas.mcp_registry (POS: the install option contract)
- app.services.integrations.mcp_registry_upstream (POS: registry wire models)

[OUTPUT]
- InstallPolicy: what the deployment accepts (stdio, plain HTTP)
- build_install_options: every option of a server that can be offered safely: a remote URL, or an ``npx`` / ``uvx`` launch
  of a pinned package
- is_retired_listing: whether an entry can only be reached through a host that has shut down

[POS]
Pure conversion, no I/O. An option exists only when every part of it can be written down safely: the publisher's literal
values are taken as they are, and anything left open is either a user input or a declared secret. A server that needs more
(templated URLs or values, runtime arguments, custom package registries, unpinned versions, containers) gets no option and
is shown with a details link. A credential is never an input: its value belongs in the agent's secret vault, so the option
only names it (``required_secrets`` for an env var, ``{{secret:NAME}}`` for a header).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import Literal
from urllib.parse import SplitResult, urlsplit

from app.schemas.mcp_registry import RegistryInput, RegistryInstallOption
from app.services.integrations.mcp_registry_upstream import (
    UpstreamArgument,
    UpstreamKeyValue,
    UpstreamPackage,
    UpstreamServer,
    UpstreamTransport,
)

_REMOTE_TRANSPORTS: dict[str, Literal["streamable_http", "sse"]] = {"streamable-http": "streamable_http", "sse": "sse"}

_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# RFC 9110 token characters.
_HEADER_NAME = re.compile(r"[!#$%&'*+\-.^_`|~0-9A-Za-z]+")

# The name tokens the harness static scan (``toolkits/mcp/config_scan.py``) treats as credentials: it blocks a plaintext
# value under such a name, so these inputs become secret references instead of typed values.
_ENV_SECRET_TOKENS = ("key", "token", "secret", "password", "credential")
_HEADER_SECRET_TOKENS = ("authorization", "api-key", "apikey", "token", "secret")

# Smithery shut its hosting down: ``server.smithery.ai`` no longer resolves, so an endpoint there can never connect.
_RETIRED_DOMAINS = ("smithery.ai",)


@dataclass(frozen=True, slots=True)
class _Runtime:
    """How one package registry's packages are launched."""

    command: str
    # The endpoint a package's ``registryBaseUrl`` may restate; any other one is a custom registry.
    public_registry: str
    # Narrow on purpose: a leading ``-`` would be a flag of the command, ``:`` or a leading ``.`` a URL or a path.
    identifier: re.Pattern[str]
    # An exact version only: a dist-tag (``latest``) or a range (``1.2`` for npm) would let the pin move.
    version: re.Pattern[str]
    # Joins identifier and version into the one argument that names the pinned package.
    pin: str
    # Arguments the launch always starts with, and the publisher's own copies of them.
    leading_args: tuple[str, ...]
    redundant_runtime_args: frozenset[str]


_RUNTIMES = {
    "npm": _Runtime(
        command="npx",
        public_registry="https://registry.npmjs.org",
        identifier=re.compile(r"(@[A-Za-z0-9][A-Za-z0-9._~-]*/)?[A-Za-z0-9][A-Za-z0-9._~-]*"),
        version=re.compile(r"[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?(\+[0-9A-Za-z.-]+)?"),
        pin="@",
        leading_args=("-y",),
        redundant_runtime_args=frozenset({"-y", "--yes"}),
    ),
    "pypi": _Runtime(
        command="uvx",
        public_registry="https://pypi.org",
        identifier=re.compile(r"[A-Za-z0-9]([A-Za-z0-9._-]*[A-Za-z0-9])?"),
        version=re.compile(r"[0-9][0-9A-Za-z.+!_-]*"),
        pin="==",
        leading_args=(),
        redundant_runtime_args=frozenset(),
    ),
}


@dataclass(frozen=True, slots=True)
class InstallPolicy:
    """What the deployment accepts; an option it would refuse is not offered."""

    allow_stdio: bool
    require_https: bool


class _Unsupported(Exception):
    """A part of a ``server.json`` the install flow cannot write down safely."""


def build_install_options(server: UpstreamServer, policy: InstallPolicy) -> list[RegistryInstallOption]:
    """Remote options first, then package options; each only when nothing about it is left open."""
    options = [_offer(partial(_remote_option, remote, policy)) for remote in server.remotes]
    if policy.allow_stdio:
        options += [_offer(partial(_package_option, package)) for package in server.packages]
    return [option for option in options if option is not None]


def _offer(build: Callable[[], RegistryInstallOption]) -> RegistryInstallOption | None:
    try:
        return build()
    except _Unsupported:
        return None


def _remote_option(remote: UpstreamTransport, policy: InstallPolicy) -> RegistryInstallOption:
    transport = _REMOTE_TRANSPORTS.get(remote.type)
    if transport is None or remote.variables:
        raise _Unsupported
    headers, inputs = _key_values(remote.headers, "header")
    return RegistryInstallOption(transport=transport, url=_remote_url(remote.url, policy), headers=headers, inputs=inputs)


def _remote_url(url: str | None, policy: InstallPolicy) -> str:
    if not url or not _is_plain(url):
        raise _Unsupported
    parts = _split(url)
    schemes = ("https",) if policy.require_https else ("https", "http")
    if (
        parts is None
        or parts.scheme not in schemes
        or not parts.hostname
        or parts.username
        or parts.password
        or _is_retired_host(parts.hostname)
    ):
        raise _Unsupported
    return url


def _split(url: str) -> SplitResult | None:
    try:
        return urlsplit(url)
    except ValueError:
        return None


def _is_retired_host(hostname: str | None) -> bool:
    host = hostname or ""
    return any(host == domain or host.endswith(f".{domain}") for domain in _RETIRED_DOMAINS)


def is_retired_listing(server: UpstreamServer) -> bool:
    """True when every way to reach the entry is an endpoint on a retired host: listing it would only offer a dead end."""
    return bool(server.remotes) and not server.packages and all(_is_retired_remote(remote) for remote in server.remotes)


def _is_retired_remote(remote: UpstreamTransport) -> bool:
    parts = _split(remote.url) if remote.url else None
    return parts is not None and _is_retired_host(parts.hostname)


def _package_option(package: UpstreamPackage) -> RegistryInstallOption:
    runtime = _RUNTIMES.get(package.registry_type)
    if runtime is None or package.transport.type != "stdio" or package.file_sha256 is not None:
        raise _Unsupported
    if package.registry_base_url and package.registry_base_url.rstrip("/") != runtime.public_registry:
        raise _Unsupported
    if package.runtime_hint not in (None, runtime.command):
        raise _Unsupported
    # Always pinned: what runs is the version the registry listed, never whatever is newest later.
    version = package.version
    if not runtime.identifier.fullmatch(package.identifier) or not version or not runtime.version.fullmatch(version):
        raise _Unsupported
    # Runtime arguments steer ``npx`` / ``uvx`` itself (``--from git+...``, ``--registry``) and would bypass the pin.
    if any(not _is_redundant(runtime, argument) for argument in package.runtime_arguments):
        raise _Unsupported
    env, inputs = _key_values(package.environment_variables, "env")
    return RegistryInstallOption(
        transport="stdio",
        command=runtime.command,
        args=[*runtime.leading_args, f"{package.identifier}{runtime.pin}{version}", *_arguments(package.package_arguments)],
        env=env,
        inputs=inputs,
    )


def _is_redundant(runtime: _Runtime, argument: UpstreamArgument) -> bool:
    return argument.type == "positional" and argument.value in runtime.redundant_runtime_args and not argument.variables


def _arguments(arguments: list[UpstreamArgument]) -> list[str]:
    """Literal arguments in order; an optional one the publisher left open is dropped, a required one rules the option out."""
    result: list[str] = []
    for argument in arguments:
        if argument.is_secret or argument.variables:
            raise _Unsupported
        literal = argument.value or (argument.default if argument.is_required else None)
        if not literal:
            if argument.is_required:
                raise _Unsupported
            continue
        if argument.type == "named":
            result.append(_flag(argument))
        elif argument.type != "positional":
            raise _Unsupported
        if not _is_plain(literal):
            raise _Unsupported
        result.append(literal)
    return result


def _flag(argument: UpstreamArgument) -> str:
    # A boolean flag has no portable spelling: some parsers take ``--flag``, others ``--flag=true``.
    if not argument.name or not argument.name.startswith("-") or not _is_plain(argument.name) or argument.format == "boolean":
        raise _Unsupported
    return argument.name


def _key_values(items: list[UpstreamKeyValue], target: Literal["env", "header"]) -> tuple[dict[str, str], list[RegistryInput]]:
    """Split env vars or headers into publisher-fixed values and slots to fill; the first of a repeated name wins."""
    pattern = _ENV_NAME if target == "env" else _HEADER_NAME
    fixed: dict[str, str] = {}
    inputs: list[RegistryInput] = []
    seen: set[str] = set()
    for item in items:
        if item.name in seen:
            continue
        seen.add(item.name)
        if not pattern.fullmatch(item.name) or item.variables:
            raise _Unsupported
        secret = item.is_secret or _is_credential_name(item.name, target)
        if not secret and item.value:
            if not _is_plain(item.value):
                raise _Unsupported
            fixed[item.name] = item.value
            continue
        inputs.append(
            RegistryInput(
                target=target,
                name=item.name,
                description=item.description,
                required=item.is_required,
                secret=secret,
                default=None if secret else item.default,
                choices=[] if secret else item.choices,
            )
        )
    return fixed, inputs


def _is_credential_name(name: str, target: Literal["env", "header"]) -> bool:
    tokens = _ENV_SECRET_TOKENS if target == "env" else _HEADER_SECRET_TOKENS
    lowered = name.lower()
    return any(token in lowered for token in tokens)


def _is_plain(text: str) -> bool:
    """No template braces (``{VAR}`` slots are not filled in) and no NUL (a process cannot be handed one)."""
    return "{" not in text and "}" not in text and "\0" not in text
