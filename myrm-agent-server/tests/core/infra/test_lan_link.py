"""A LAN link is handed out only when the frontend answers on the exact address a phone would dial.

The connect check runs against real sockets: a stub of it would pass for a listener bound to loopback only, which is
the case that matters (the frontend binds loopback unless remote access is on).
"""

from __future__ import annotations

import asyncio
import socket
from collections.abc import Callable, Iterator
from contextlib import closing

import pytest

from app.core.infra import lan_link
from app.core.infra.lan_link import resolve_lan_link_base

_LOOPBACK = "127.0.0.1"


def _free_port() -> int:
    with closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as probe:
        probe.bind((_LOOPBACK, 0))
        return int(probe.getsockname()[1])


@pytest.fixture
def machine(monkeypatch: pytest.MonkeyPatch) -> Callable[[str, int | None], None]:
    """Make the process report this LAN address and frontend port."""

    def _set(address: str, port: int | None) -> None:
        monkeypatch.setattr(lan_link, "get_local_ip", lambda: address)
        monkeypatch.setattr(lan_link, "frontend_port", lambda: port)

    return _set


@pytest.fixture
def listen_on_loopback() -> Iterator[Callable[[], int]]:
    """Open a TCP listener on 127.0.0.1 and return its port; every one is closed afterwards."""
    opened: list[socket.socket] = []

    def _open() -> int:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind((_LOOPBACK, 0))
        sock.listen()
        opened.append(sock)
        return int(sock.getsockname()[1])

    yield _open
    for sock in opened:
        sock.close()


@pytest.fixture
def other_local_address() -> str:
    """A local address that is not 127.0.0.1: Linux routes all of 127.0.0.0/8 to this machine, macOS configures one."""
    address = "127.0.0.2"
    with closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as probe:
        try:
            probe.bind((address, 0))
        except OSError:
            pytest.skip(f"{address} is not a local address on this OS")
    return address


async def test_hands_out_the_address_when_the_frontend_answers_there(
    machine: Callable[[str, int | None], None], listen_on_loopback: Callable[[], int]
) -> None:
    port = listen_on_loopback()
    machine(_LOOPBACK, port)

    assert await resolve_lan_link_base() == f"http://{_LOOPBACK}:{port}"


async def test_hands_out_nothing_when_the_frontend_is_not_bound_to_the_lan_address(
    machine: Callable[[str, int | None], None], listen_on_loopback: Callable[[], int], other_local_address: str
) -> None:
    port = listen_on_loopback()
    machine(other_local_address, port)

    # The port is open on 127.0.0.1, but not on the address a phone dials: the frontend is not shared on the network.
    assert await resolve_lan_link_base() == ""


async def test_hands_out_nothing_when_nobody_listens(machine: Callable[[str, int | None], None]) -> None:
    machine(_LOOPBACK, _free_port())

    assert await resolve_lan_link_base() == ""


async def test_hands_out_nothing_when_the_process_does_not_know_the_frontend_port(
    machine: Callable[[str, int | None], None],
) -> None:
    machine(_LOOPBACK, None)

    assert await resolve_lan_link_base() == ""


async def test_hands_out_nothing_when_the_machine_has_no_lan_address(
    machine: Callable[[str, int | None], None], listen_on_loopback: Callable[[], int]
) -> None:
    machine("", listen_on_loopback())

    assert await resolve_lan_link_base() == ""


async def test_does_not_wait_for_a_firewall_that_drops_the_connection(
    machine: Callable[[str, int | None], None], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _never_answers(host: str, port: int) -> None:
        await asyncio.sleep(60)

    monkeypatch.setattr(asyncio, "open_connection", _never_answers)
    monkeypatch.setattr(lan_link, "_CONNECT_TIMEOUT_SECONDS", 0.05)
    machine(_LOOPBACK, 3000)

    assert await resolve_lan_link_base() == ""
