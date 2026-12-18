"""Install plans for official MCP Registry entries.

[INPUT]
- app.services.integrations.mcp_registry_schema (POS: ``server.json`` wire models)

[OUTPUT]
- RegistryInput: one value the user supplies before installing
- RegistryInstallPlan: how to reach or launch a server, with ``{name}`` placeholders
- build_install_plan(): the first remote or package of an entry that this app can run
- is_retired_listing(): whether an entry only offers endpoints on a platform that has shut down

[POS]
Pure mapping (no I/O) from a registry entry to the recipe the install wizard fills in.
Placeholders stay in the recipe and are substituted in the browser from the user's
inputs, so secrets the user types never reach this service.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Literal
from urllib.parse import urlparse

from app.services.integrations.mcp_registry_schema import (
    WireArgument,
    WireInput,
    WireKeyValue,
    WirePackage,
    WireServer,
    WireTransport,
)

TransportType = Literal["stdio", "streamable_http", "sse"]

# Input names double as env-var and header names, hence '-' and '.'. ASCII only: the wizard
# substitutes with the same pattern in JavaScript, where \w is ASCII.
_NAME = r"[A-Za-z0-9_.-]+"
_PLACEHOLDER = re.compile(r"\{(" + _NAME + r")\}")
_VALID_NAME = re.compile(_NAME)

# Identifiers and versions end up as command-line tokens, so anything that could pass for an
# option (leading '-') or carry whitespace is refused rather than escaped.
_NPM_NAME = re.compile(r"(?:@[a-z0-9][a-z0-9._~-]*/)?[a-z0-9][a-z0-9._~-]*", re.IGNORECASE)
_PYPI_NAME = re.compile(r"[a-z0-9][a-z0-9._-]*", re.IGNORECASE)
_VERSION = re.compile(r"[a-z0-9][a-z0-9.+_~-]*", re.IGNORECASE)

_REMOTE_TRANSPORTS: Mapping[str, TransportType] = {"streamable-http": "streamable_http", "sse": "sse"}

# Hosted-server platforms that have shut down: their registry entries still list endpoints whose
# hostnames no longer resolve (Smithery's server.smithery.ai answers NXDOMAIN since 2026-10-31).
_RETIRED_DOMAINS = ("smithery.ai",)

# Stands in for a placeholder that its entry did not declare under ``variables``.
_UNDECLARED = WireInput()


@dataclass(frozen=True, slots=True)
class _Runtime:
    """A package ecosystem this app can launch, and the only index it may be fetched from.

    ``npx`` and ``uvx`` act on everything that precedes the package: ``--registry`` moves the fetch off the
    verified index, ``--call`` runs a shell command, and a bare word names another program to run. An entry's
    runtime arguments are therefore accepted only when each one is a switch in ``accepted_flags``; ``flags``
    are what this app always passes itself.
    """

    command: str
    flags: tuple[str, ...]
    accepted_flags: frozenset[str]
    index_url: str
    name_pattern: re.Pattern[str]


_RUNTIMES: Mapping[str, _Runtime] = {
    "npm": _Runtime("npx", ("-y",), frozenset({"-y", "--yes"}), "https://registry.npmjs.org", _NPM_NAME),
    "pypi": _Runtime("uvx", (), frozenset(), "https://pypi.org", _PYPI_NAME),
}


@dataclass(frozen=True, slots=True)
class RegistryInput:
    """A value the user supplies before installing; ``{name}`` in the plan refers to it."""

    name: str
    description: str = ""
    required: bool = False
    secret: bool = False
    default: str | None = None
    choices: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class RegistryInstallPlan:
    """How to reach (``url`` / ``headers``) or launch (``command`` / ``args`` / ``env``) a server."""

    transport_type: TransportType
    command: str | None = None
    args: tuple[str, ...] = ()
    env: Mapping[str, str] = field(default_factory=dict)
    url: str | None = None
    headers: Mapping[str, str] = field(default_factory=dict)
    inputs: tuple[RegistryInput, ...] = ()


class _InputBook:
    """Collects the inputs one plan needs; a name can carry only one definition."""

    def __init__(self) -> None:
        self._by_name: dict[str, RegistryInput] = {}

    def add(self, name: str, spec: WireInput, *, required: bool, secret: bool) -> bool:
        """Register ``name``; False when it cannot be a placeholder or clashes with another definition."""
        if _VALID_NAME.fullmatch(name) is None:
            return False
        item = RegistryInput(
            name=name,
            description=spec.description,
            required=required or spec.is_required,
            secret=secret or spec.is_secret,
            default=spec.default,
            choices=tuple(spec.choices),
        )
        known = self._by_name.get(name)
        if known is None:
            self._by_name[name] = item
            return True
        if replace(known, required=False, secret=False) != replace(item, required=False, secret=False):
            return False
        self._by_name[name] = replace(known, required=known.required or item.required, secret=known.secret or item.secret)
        return True

    def inputs(self) -> tuple[RegistryInput, ...]:
        return tuple(sorted(self._by_name.values(), key=lambda item: not item.required))


def _render(
    template: str,
    variables: Mapping[str, WireInput],
    book: _InputBook,
    *,
    required: bool,
    secret: bool = False,
) -> str | None:
    """Substitute variables the publisher fixed; every other placeholder becomes a user input.

    A placeholder the entry forgot to declare is asked for too: sent as literal text it would
    only produce a request the server rejects. Returns None when a placeholder cannot be
    represented as an input.
    """
    representable = True

    def swap(match: re.Match[str]) -> str:
        nonlocal representable
        name = match.group(1)
        spec = variables.get(name, _UNDECLARED)
        if spec.value is not None:
            return spec.value
        representable = book.add(name, spec, required=required, secret=secret) and representable
        return match.group(0)

    rendered = _PLACEHOLDER.sub(swap, template)
    return rendered if representable else None


def _key_values(entries: Sequence[WireKeyValue], book: _InputBook) -> dict[str, str] | None:
    """Environment variables or headers: a fixed or templated value, else a user input named after the entry."""
    result: dict[str, str] = {}
    for entry in entries:
        if entry.value:
            rendered = _render(entry.value, entry.variables, book, required=entry.is_required, secret=entry.is_secret)
            if rendered is None:
                return None
        elif book.add(entry.name, entry, required=entry.is_required, secret=entry.is_secret):
            rendered = "{" + entry.name + "}"
        else:
            return None
        result[entry.name] = rendered
    return result


def _is_bare_switch(arg: WireArgument) -> bool:
    """A named argument that carries no value and nothing to ask the user about."""
    return arg.type == "named" and not (arg.description or arg.default is not None or arg.choices or arg.value_hint)


def _arguments(arguments: Sequence[WireArgument], book: _InputBook) -> list[str] | None:
    """Command-line tokens: fixed values are inlined, required ones asked for, optional ones left out."""
    tokens: list[str] = []
    for arg in arguments:
        named = arg.type == "named"
        if not (named or arg.type == "positional") or (named and not arg.name):
            return None
        if arg.value:
            value = _render(arg.value, arg.variables, book, required=True)
        elif arg.is_required:
            hint = arg.value_hint or arg.name.lstrip("-")
            value = "{" + hint + "}" if book.add(hint, arg, required=True, secret=arg.is_secret) else None
        elif _is_bare_switch(arg):
            tokens.append(arg.name)
            continue
        else:
            continue
        if value is None:
            return None
        if named:
            tokens.append(arg.name)
        tokens.append(value)
    return tokens


def _is_retired_endpoint(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return any(host == domain or host.endswith(f".{domain}") for domain in _RETIRED_DOMAINS)


def is_retired_listing(server: WireServer) -> bool:
    """True when every way to run the entry is an endpoint on a retired platform, so listing it only offers a dead end."""
    return bool(server.remotes) and not server.packages and all(_is_retired_endpoint(remote.url) for remote in server.remotes)


def _remote_plan(remote: WireTransport) -> RegistryInstallPlan | None:
    transport = _REMOTE_TRANSPORTS.get(remote.type)
    # https only: headers commonly carry credentials.
    if transport is None or not remote.url.startswith("https://") or _is_retired_endpoint(remote.url):
        return None
    book = _InputBook()
    url = _render(remote.url, remote.variables, book, required=True)
    headers = _key_values(remote.headers, book)
    if url is None or headers is None:
        return None
    return RegistryInstallPlan(transport_type=transport, url=url, headers=headers, inputs=book.inputs())


def _package_plan(package: WirePackage) -> RegistryInstallPlan | None:
    runtime = _RUNTIMES.get(package.registry_type)
    if runtime is None or package.transport.type != "stdio":
        return None
    if package.runtime_hint not in (None, runtime.command):
        return None
    if package.registry_base_url is not None and package.registry_base_url.rstrip("/") != runtime.index_url:
        return None
    if runtime.name_pattern.fullmatch(package.identifier) is None:
        return None
    if package.version and _VERSION.fullmatch(package.version) is None:
        return None
    runtime_args = _arguments(package.runtime_arguments, _InputBook())
    if runtime_args is None or not set(runtime_args) <= runtime.accepted_flags:
        return None
    book = _InputBook()
    package_args = _arguments(package.package_arguments, book)
    env = _key_values(package.environment_variables, book)
    if package_args is None or env is None:
        return None
    target = f"{package.identifier}@{package.version}" if package.version else package.identifier
    return RegistryInstallPlan(
        transport_type="stdio",
        command=runtime.command,
        args=(*runtime.flags, target, *package_args),
        env=env,
        inputs=book.inputs(),
    )


def build_install_plan(server: WireServer) -> RegistryInstallPlan | None:
    """The entry's first remote this app can reach, else its first package it can launch; None when neither."""
    for remote in server.remotes:
        if (plan := _remote_plan(remote)) is not None:
            return plan
    for package in server.packages:
        if (plan := _package_plan(package)) is not None:
            return plan
    return None
