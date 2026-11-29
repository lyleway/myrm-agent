"""Keep a unit test off the real network: the same answers to its lookups on every machine, and no browser download.

[INPUT]
- socket::getaddrinfo (POS: the resolver every Python lookup goes through, the one of the event loop included)
- os.environ::PLAYWRIGHT_DOWNLOAD_HOST (POS: where the Chromium installer, a child process, downloads from)

[OUTPUT]
- honest_resolver: context manager; ``getaddrinfo`` raises ``gaierror(EAI_NONAME)`` for a name under ``.example``,
  ``.invalid`` or ``.test``; unless ``real_network``, it answers the public names the unit tests use with one fixed
  public IPv4 address, answers an address literal and ``localhost`` as before, fails every other name as an
  offline machine does, and points the Chromium installer's download host at ``OFFLINE_DOWNLOAD_HOST``; with
  ``real_network`` every other name is answered as before and the download host is left as it is
- PUBLIC_TEST_NAMES, PUBLIC_TEST_ADDRESS: the pinned names and their address
- OFFLINE_DOWNLOAD_HOST: the closed loopback address a unit test's browser download goes to
- uses_real_network: whether a test is marked ``integration``, ``e2e`` or ``performance``
- _honest_resolver: autouse fixture; every test runs inside ``honest_resolver``, a test marked for the real network
  with ``real_network``

[POS]
Registered from ``tests/conftest.py`` (``pytest_plugins``). A unit test never asks the real DNS: what a lookup answers
must not depend on the machine the test runs on.

RFC 6761 reserves the ``.example``, ``.invalid`` and ``.test`` suffixes for tests and documentation, so no honest
resolver answers them. A resolver that does (a VPN or proxy in fake-IP mode, a captive portal) lets a test that never
stubbed DNS pass on that machine and fail on a runner whose resolver is honest: ``FetchEngine.crawl`` refuses a URL
whose name does not resolve, so the failure reasons it records for ``blocked.example`` existed only where the name was
answered.

The unit tests that use ``example.com`` or ``www.youtube.com`` as "some public site" and let the SSRF guard look it up
failed the other way: the guard refuses a name that does not resolve, so with no DNS (an offline machine, a sandboxed
runner) 49 of them failed. They never open a connection to it, so one fixed public address serves them on every machine
and spares each of them a lookup. Any other name fails as it does offline, so a new test that depends on a live
answer fails on every machine at once, not only where DNS is missing: it lists its name in ``PUBLIC_TEST_NAMES`` or
stubs the resolver itself (its patch is applied inside this one and wins). The real-network tests keep the real
answers.

The Chromium installer is the one place a unit test reaches the network without a lookup of its own: ``BrowserLauncher``
runs it as a child process, out of reach of the patched resolver, when a launch finds no browser. A test that drives a
real Chromium without being marked ``integration`` therefore passed on any runner that could download one and failed on
the others. The installer takes its download host from ``PLAYWRIGHT_DOWNLOAD_HOST`` and the product's own probe skips
the CDN when that is set, so pointing it at a closed loopback port fails such an install at once, offline, on every
machine.
"""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Protocol

import pytest

_RESERVED_SUFFIXES = (".example", ".invalid", ".test")
_REAL_NETWORK_MARKS = ("integration", "e2e", "performance")

PUBLIC_TEST_NAMES = frozenset({"example.com", "www.youtube.com", "youtu.be", "mp.weixin.qq.com"})
# A globally routable address: the SSRF guard refuses the documentation ranges (192.0.2.0/24 and the like).
PUBLIC_TEST_ADDRESS = "93.184.216.34"
# Port 9 (discard) is closed on every host a test runs on: a download aimed at it is refused at once.
OFFLINE_DOWNLOAD_HOST = "http://127.0.0.1:9"
_DOWNLOAD_HOST_VARIABLE = "PLAYWRIGHT_DOWNLOAD_HOST"


class _MarkedNode(Protocol):
    def get_closest_marker(self, name: str) -> object | None: ...


_AddressInfo = tuple[int, int, int, str, tuple[str, int]]
# The kinds of socket a lookup without a type answers with, and each one's protocol number.
_SOCKET_KINDS = ((socket.SOCK_STREAM, 6), (socket.SOCK_DGRAM, 17), (socket.SOCK_RAW, 0))


def _is_address_literal(name: str) -> bool:
    """Whether ``name`` is an IP address, which the resolver parses without a lookup (the legacy IPv4 spellings too)."""
    text = name.split("%", 1)[0]  # an IPv6 scope id
    try:
        ipaddress.ip_address(text)
    except ValueError:
        try:
            socket.inet_aton(text)
        except OSError:
            return False
    return True


def _pinned_answer(port: bytes | int | str | None, family: int, socket_type: int, proto: int) -> list[_AddressInfo]:
    """What ``getaddrinfo`` answers for a name that has one IPv4 address and no IPv6 address."""
    if family not in (socket.AF_UNSPEC, socket.AF_INET):
        raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")
    text = port.decode("ascii", "replace") if isinstance(port, bytes) else port
    if isinstance(text, str) and not text.isdigit():
        raise socket.gaierror(socket.EAI_SERVICE, "Service not known")
    number = 0 if text is None else int(text)
    kinds = [(socket_type, proto)] if socket_type else list(_SOCKET_KINDS)
    return [(socket.AF_INET, kind, kind_proto, "", (PUBLIC_TEST_ADDRESS, number)) for kind, kind_proto in kinds]


@contextmanager
def honest_resolver(*, real_network: bool = False) -> Iterator[None]:
    resolve: Callable[..., object] = socket.getaddrinfo

    # The parameters carry the names of ``socket.getaddrinfo`` because callers pass them by keyword.
    def getaddrinfo(
        host: bytes | str | None,
        port: bytes | int | str | None = None,
        family: int = 0,
        type: int = 0,
        proto: int = 0,
        flags: int = 0,
    ) -> object:
        name = host.decode("ascii", "replace") if isinstance(host, bytes) else host
        if name:
            normalized = name.rstrip(".").lower()
            if normalized.endswith(_RESERVED_SUFFIXES):
                raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")
            if (
                not real_network
                and normalized not in ("localhost", *PUBLIC_TEST_NAMES)
                and not _is_address_literal(name)
            ):
                raise socket.gaierror(
                    socket.EAI_NONAME,
                    f"{name!r} is not looked up in a unit test: list it in PUBLIC_TEST_NAMES or stub the resolver",
                )
            if not real_network and normalized in PUBLIC_TEST_NAMES:
                return _pinned_answer(port, family, type, proto)
        return resolve(host, port, family, type, proto, flags)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(socket, "getaddrinfo", getaddrinfo)
        if not real_network:
            patch.setenv(_DOWNLOAD_HOST_VARIABLE, OFFLINE_DOWNLOAD_HOST)
        yield


def uses_real_network(node: _MarkedNode) -> bool:
    """Whether the test is marked as one that talks to the real network, here and at its class or module."""
    return any(node.get_closest_marker(mark) is not None for mark in _REAL_NETWORK_MARKS)


@pytest.fixture(autouse=True)
def _honest_resolver(request: pytest.FixtureRequest) -> Iterator[None]:
    with honest_resolver(real_network=uses_real_network(request.node)):
        yield
