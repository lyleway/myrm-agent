"""``get_local_ip`` names the address a phone on the same Wi-Fi can open, and answers "" when there is none.

The interface tables are what ``psutil`` reports on real machines. The first case is a Mac with a proxy tunnel up: the
route to the internet leaves through the tunnel (198.18.0.1), so asking the OS which address that route uses, as the
function once did, answered with the tunnel's address instead of the Wi-Fi's.
"""

from __future__ import annotations

import ipaddress
import logging
import socket
from types import SimpleNamespace

import psutil
import pytest

from myrm_agent_harness.utils import network

_WIFI = "192.168.1.20"
_LINK_ENTRY = SimpleNamespace(family=getattr(socket, "AF_LINK", socket.AF_UNSPEC), address="aa:bb:cc:dd:ee:ff")
_IPV6_ENTRY = SimpleNamespace(family=socket.AF_INET6, address="fe80::1")


def _machine(
    monkeypatch: pytest.MonkeyPatch,
    interfaces: dict[str, list[str]],
    *,
    down: tuple[str, ...] = (),
    route_source: str | None = None,
    container: bool = False,
) -> None:
    """Make ``get_local_ip`` see this interface table, this default route and this container state."""
    addresses = {
        name: [_LINK_ENTRY, *(SimpleNamespace(family=socket.AF_INET, address=a) for a in ips), _IPV6_ENTRY]
        for name, ips in interfaces.items()
    }
    stats = {name: SimpleNamespace(isup=name not in down) for name in interfaces}
    monkeypatch.setattr(psutil, "net_if_addrs", lambda: addresses)
    monkeypatch.setattr(psutil, "net_if_stats", lambda: stats)
    monkeypatch.setattr(network, "_route_source_address", lambda: route_source)
    monkeypatch.setattr(network, "_inside_container", lambda: container)


def test_names_the_wifi_when_a_proxy_tunnel_owns_the_route_to_the_internet(monkeypatch: pytest.MonkeyPatch) -> None:
    _machine(
        monkeypatch,
        {"lo0": ["127.0.0.1"], "en0": ["10.203.80.168"], "utun4": ["198.18.0.1"]},
        route_source="198.18.0.1",
    )

    assert network.get_local_ip() == "10.203.80.168"


@pytest.mark.parametrize(
    ("name", "address"),
    [
        ("docker0", "172.17.0.1"),
        ("br-4f2a9c1e7b3d", "172.18.0.1"),
        ("virbr0", "192.168.122.1"),
        ("vmnet8", "192.168.32.1"),
        ("vboxnet0", "192.168.56.1"),
        ("bridge100", "192.168.64.1"),
        ("utun3", "10.8.0.2"),
        ("tun0", "10.8.0.6"),
        ("tap0", "10.9.0.1"),
        ("wg0", "10.66.0.2"),
        ("zt5u4abcde", "172.27.1.1"),
        ("vEthernet (WSL)", "172.28.16.1"),
        ("VMware Network Adapter VMnet8", "192.168.45.1"),
        ("Tailscale", "100.101.102.103"),
    ],
)
def test_skips_tunnels_and_the_bridges_of_containers_and_virtual_machines(
    monkeypatch: pytest.MonkeyPatch, name: str, address: str
) -> None:
    # The decoy owns the route to the internet, so only the interface name can rule it out.
    _machine(monkeypatch, {"en0": [_WIFI], name: [address]}, route_source=address)
    assert network.get_local_ip() == _WIFI

    _machine(monkeypatch, {name: [address]}, route_source=address)
    assert network.get_local_ip() == ""


def test_keeps_a_host_bridge_that_carries_the_lan_address_itself(monkeypatch: pytest.MonkeyPatch) -> None:
    _machine(monkeypatch, {"br0": ["192.168.1.10"], "docker0": ["172.17.0.1"]})

    assert network.get_local_ip() == "192.168.1.10"


@pytest.mark.parametrize("address", ["10.0.0.5", "172.16.4.2", "172.31.255.254", "192.168.0.7"])
def test_accepts_the_three_private_ranges(monkeypatch: pytest.MonkeyPatch, address: str) -> None:
    _machine(monkeypatch, {"en0": [address]})

    assert network.get_local_ip() == address


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",  # loopback
        "198.18.0.1",  # proxy tunnel range, which ipaddress.is_private accepts
        "100.64.1.1",  # carrier-grade NAT and VPN overlays, which ipaddress.is_private accepts
        "169.254.12.34",  # link-local: no DHCP lease
        "172.32.0.1",  # just outside 172.16.0.0/12
        "172.15.255.255",  # just below it
        "8.8.8.8",  # a public address
    ],
)
def test_rejects_addresses_a_phone_on_the_wifi_cannot_reach(monkeypatch: pytest.MonkeyPatch, address: str) -> None:
    _machine(monkeypatch, {"en0": [address]})

    assert network.get_local_ip() == ""


def test_skips_interfaces_that_are_down(monkeypatch: pytest.MonkeyPatch) -> None:
    _machine(monkeypatch, {"en0": [_WIFI], "en1": ["10.0.0.9"]}, down=("en0",))

    assert network.get_local_ip() == "10.0.0.9"


def test_ignores_entries_that_are_not_ipv4(monkeypatch: pytest.MonkeyPatch) -> None:
    _machine(monkeypatch, {"en0": []})

    assert network.get_local_ip() == ""


@pytest.mark.parametrize(
    ("route_source", "expected"),
    [
        ("10.0.0.9", "10.0.0.9"),  # the interface the route leaves through wins
        ("198.18.0.1", _WIFI),  # a route through a tunnel says nothing: first listed
        (None, _WIFI),  # no route at all: first listed
    ],
)
def test_prefers_the_interface_the_route_to_the_internet_leaves_through(
    monkeypatch: pytest.MonkeyPatch, route_source: str | None, expected: str
) -> None:
    _machine(monkeypatch, {"en0": [_WIFI], "en1": ["10.0.0.9"]}, route_source=route_source)

    assert network.get_local_ip() == expected


def test_answers_nothing_instead_of_loopback_on_a_machine_without_a_lan(monkeypatch: pytest.MonkeyPatch) -> None:
    _machine(monkeypatch, {"lo0": ["127.0.0.1"]})

    assert network.get_local_ip() == ""


def test_answers_nothing_inside_a_container(monkeypatch: pytest.MonkeyPatch) -> None:
    _machine(monkeypatch, {"eth0": ["172.17.0.2"]}, container=True)

    assert network.get_local_ip() == ""


@pytest.mark.parametrize("error", [OSError("no table"), psutil.Error("no table")])
def test_answers_nothing_when_the_interface_table_cannot_be_read(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, error: Exception
) -> None:
    _machine(monkeypatch, {"en0": [_WIFI]})

    def _unreadable() -> dict[str, list[SimpleNamespace]]:
        raise error

    monkeypatch.setattr(psutil, "net_if_addrs", _unreadable)

    with caplog.at_level(logging.WARNING, logger=network.logger.name):
        assert network.get_local_ip() == ""
    assert "Failed to list network interfaces" in caplog.text


def test_route_source_is_the_address_the_os_would_send_from(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Probe:
        def __enter__(self) -> _Probe:
            return self

        def __exit__(self, *exc_info: object) -> None:
            return None

        def connect(self, target: tuple[str, int]) -> None:
            assert target == network._ROUTE_PROBE_TARGET

        def getsockname(self) -> tuple[str, int]:
            return ("10.1.2.3", 54321)

    fake_socket = SimpleNamespace(AF_INET=socket.AF_INET, SOCK_DGRAM=socket.SOCK_DGRAM, socket=lambda *_: _Probe())
    monkeypatch.setattr(network, "socket", fake_socket)

    assert network._route_source_address() == "10.1.2.3"


def test_route_source_is_none_without_a_route(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Unreachable:
        def __enter__(self) -> _Unreachable:
            return self

        def __exit__(self, *exc_info: object) -> None:
            return None

        def connect(self, target: tuple[str, int]) -> None:
            raise OSError("Network is unreachable")

    fake_socket = SimpleNamespace(
        AF_INET=socket.AF_INET, SOCK_DGRAM=socket.SOCK_DGRAM, socket=lambda *_: _Unreachable()
    )
    monkeypatch.setattr(network, "socket", fake_socket)

    assert network._route_source_address() is None


def test_the_real_answer_is_empty_or_a_private_address_that_is_not_loopback() -> None:
    """Whatever machine runs the suite (a laptop, a CI runner, a container): never a loopback or tunnel address."""
    address = network.get_local_ip()

    assert address == "" or any(ipaddress.ip_address(address) in net for net in network._LAN_NETWORKS)
