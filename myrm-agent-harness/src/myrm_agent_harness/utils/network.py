"""Network utility functions.

[INPUT]
- psutil (POS: the machine's interface table, with each interface's addresses and up/down state)

[OUTPUT]
- get_local_ip: str (the private LAN IPv4 address a phone on the same network can reach; "" when the machine has none)

[POS]
Pure network utilities. A LAN address is a private IPv4 address on an up, physical interface. The routing table alone
cannot name it: with a VPN or proxy tunnel up, the route to the internet leaves through the tunnel, so asking the OS which
address that route uses returns the tunnel's address. Interfaces are listed instead, and tunnels and the bridges of
containers and virtual machines are left out, because an address on them is not one a phone on the Wi-Fi can open.
"""

from __future__ import annotations

import ipaddress
import logging
import os
import socket

import psutil

logger = logging.getLogger(__name__)

# RFC 1918 only, which also leaves out loopback and link-local. ``ipaddress.is_private`` would accept 198.18.0.0/15
# (proxy tunnels) and 100.64.0.0/10 (carrier-grade NAT, VPN overlays such as Tailscale); a phone joins neither by Wi-Fi.
_LAN_NETWORKS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
)

# Interfaces whose private addresses are not the Wi-Fi's: VPN and proxy tunnels, the bridges Docker, libvirt and the VM
# products put on the host, Hyper-V and WSL adapters, and Apple's peer-to-peer links. Matched case-insensitively on the
# start of the name, because Windows names such as "vEthernet (WSL)" differ from Unix ones in case and suffix. "br-"
# carries its dash so that a host bridge named "br0", which can hold the LAN address itself, is kept.
_VIRTUAL_INTERFACE_PREFIXES = (
    "utun",
    "tun",
    "tap",
    "wg",
    "ppp",
    "ipsec",
    "gif",
    "stf",
    "awdl",
    "llw",
    "anpi",
    "bridge",
    "docker",
    "br-",
    "veth",
    "virbr",
    "vmnet",
    "vmenet",
    "vmware",
    "vbox",
    "virtualbox",
    "vethernet",
    "tailscale",
    "zt",
    "cni",
    "flannel",
    "podman",
    "openvpn",
)

# A container's own address is on a network that only its host sees.
_CONTAINER_MARKERS = ("/.dockerenv", "/run/.containerenv")

# Only asked which address the OS would send from, to break a tie between several LAN interfaces: no packet is sent.
_ROUTE_PROBE_TARGET = ("8.8.8.8", 80)


def _inside_container() -> bool:
    return any(os.path.exists(marker) for marker in _CONTAINER_MARKERS)


def _is_virtual_interface(name: str) -> bool:
    return name.lower().startswith(_VIRTUAL_INTERFACE_PREFIXES)


def _is_lan_address(address: str) -> bool:
    try:
        ip = ipaddress.IPv4Address(address)
    except ValueError:
        return False
    return any(ip in network for network in _LAN_NETWORKS)


def _lan_addresses() -> list[str]:
    """The private IPv4 addresses of the up, physical interfaces, in the order the OS lists them."""
    stats = psutil.net_if_stats()
    addresses: list[str] = []
    for name, entries in psutil.net_if_addrs().items():
        if _is_virtual_interface(name) or (name in stats and not stats[name].isup):
            continue
        addresses.extend(
            entry.address for entry in entries if entry.family == socket.AF_INET and _is_lan_address(entry.address)
        )
    return addresses


def _route_source_address() -> str | None:
    """The address the OS would send from towards the internet, or None when there is no route."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(_ROUTE_PROBE_TARGET)
            return str(probe.getsockname()[0])
    except OSError:
        return None


def get_local_ip() -> str:
    """The machine's private LAN IPv4 address, or "" when it has none a phone could reach.

    Never a loopback address: a caller that put it into a link would hand out an address that only the machine itself
    can open. Inside a container the answer is "" too, because the address the container sees belongs to a network
    that its host does not share with the LAN.

    With several LAN interfaces up (Ethernet and Wi-Fi), the one the route to the internet leaves through wins, since
    it is the network the machine is most likely used from; otherwise the first one listed.

    Example:
        >>> get_local_ip()  # e.g. "192.168.1.100", or "" on an offline machine
    """
    if _inside_container():
        return ""
    try:
        addresses = _lan_addresses()
    except (OSError, psutil.Error) as exc:
        logger.warning("Failed to list network interfaces: %s", exc)
        return ""
    if not addresses:
        return ""
    route_source = _route_source_address()
    if route_source is not None and route_source in addresses:
        return route_source
    return addresses[0]
