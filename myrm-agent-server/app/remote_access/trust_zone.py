"""Admission path and trust zone resolution for remote access security.

Trust decisions are driven by *how* the client reached the server, not client IP
alone. Reverse proxies and Cloudflare Tunnel terminate locally (127.0.0.1) while
the request is effectively public — ``AdmissionPath.PUBLIC_INGRESS`` captures that.

[POS]
Resolve AdmissionPath / TrustZone from request headers and ingress URL. A request the relay connector forwarded
(``RELAY``) is remote-exposed whatever Host or forwarding headers it carries; so is one whose source is an upstream that
forwards for another client without being declared in ``FORWARDED_ALLOW_IPS``.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Mapping
from enum import Enum
from urllib.parse import urlparse

from app.core.security.auth.identity import (
    _normalize_client_ip,
    is_loopback_ip,
    is_private_network_ip,
    is_tailscale_ip,
)

# Inbound platform callbacks: /api/channels/{provider}/webhook[/…]
_CHANNEL_PROVIDER_WEBHOOK_RE = re.compile(
    r"^/api/channels/[^/]+/webhook(?:/|$)",
    re.IGNORECASE,
)
_CHANNEL_PROVIDER_WEBHOOK_V1_RE = re.compile(
    r"^/api/v1/channels/[^/]+/webhook(?:/|$)",
    re.IGNORECASE,
)


# Set by this machine's relay connector on every request it forwards to the local WebUI. The relay's reported phone
# address and its host are untrusted text, so the marker (not a header heuristic) is what classifies the request.
RELAY_INGRESS_HEADER = "x-myrm-ingress"
RELAY_INGRESS_VALUE = "relay"


_FORWARDING_HEADERS = frozenset(
    {
        "cf-connecting-ip",
        "cf-ray",
        "cf-visitor",
        "forwarded",
        "true-client-ip",
        "x-client-ip",
        "x-forwarded-for",
        "x-forwarded-host",
        "x-forwarded-proto",
        "x-myrm-ingress",
        "x-real-ip",
    }
)


class AdmissionPath(str, Enum):
    """How the HTTP/WebSocket request reached agent-server."""

    LOOPBACK_DIRECT = "loopback_direct"
    LAN_DIRECT = "lan_direct"
    TAILSCALE_DIRECT = "tailscale_direct"
    PUBLIC_INGRESS = "public_ingress"
    RELAY = "relay"
    REMOTE_BIND = "remote_bind"
    CHANNEL = "channel"
    SANDBOX_CP = "sandbox_cp"


class TrustZone(str, Enum):
    """Coarse trust bucket consumed by session policy, tool policy, and idle timeout."""

    LOCAL_TRUSTED = "local_trusted"
    REMOTE_EXPOSED = "remote_exposed"
    MANAGED = "managed"


def _host_only(host_header: str) -> str:
    clean = host_header.strip().lower()
    if clean.startswith("["):
        end_idx = clean.find("]")
        if end_idx != -1:
            return clean[1:end_idx]
    if clean.count(":") > 1:
        return clean
    return clean.split(":")[0]


def is_public_host(host_header: str) -> bool:
    host = _host_only(host_header)
    if not host or host in {"localhost", "0.0.0.0"} or host.endswith(".local") or host.endswith(".ts.net"):
        return False
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return True
    return not (address.is_loopback or address.is_private or address.is_link_local or is_tailscale_ip(host))


def _host_matches_ingress(host_header: str, public_ingress_base_url: str) -> bool:
    if not public_ingress_base_url:
        return False
    parsed = urlparse(public_ingress_base_url)
    ingress_host = (parsed.hostname or "").lower()
    request_host = _host_only(host_header)
    if not ingress_host or not request_host:
        return False
    return request_host == ingress_host or request_host.endswith(f".{ingress_host}")


def _is_channel_webhook_path(path: str) -> bool:
    """True for inbound platform webhook/ingress callbacks, not manage API channel ids."""
    lowered = path.lower()
    # Settings manage API: /api/v1/channels/manage/{channelId}/… (channelId may be "webhook").
    if "/channels/manage/" in lowered:
        return False
    # Shared-context binding target: …/bindings/targets/channel/{targetId}.
    if "/bindings/targets/channel/" in lowered:
        return False
    if _CHANNEL_PROVIDER_WEBHOOK_RE.match(path) or _CHANNEL_PROVIDER_WEBHOOK_V1_RE.match(path):
        return True
    return lowered.startswith("/api/v1/channels/") and "/ingress" in lowered


def has_forwarding_headers(headers: Mapping[str, str]) -> bool:
    """True when any forwarding/proxy/relay header carries a non-empty value."""
    return any(
        key.lower() in _FORWARDING_HEADERS and value.strip()
        for key, value in headers.items()
    )


def has_tunnel_proxy_headers(headers: Mapping[str, str]) -> bool:
    """Return True when common reverse-proxy or tunnel headers are present."""
    for key, value in headers.items():
        if not value:
            continue
        lower_key = key.lower()
        if lower_key in {
            "cf-connecting-ip",
            "cf-ray",
            "cf-visitor",
            "x-forwarded-host",
            "x-forwarded-proto",
            "forwarded",
        }:
            return True
    return False


def _is_local_forwarded_header(value: str) -> bool:
    """True when RFC 7239 Forwarded only references loopback/local hosts."""
    for segment in value.split(","):
        segment = segment.strip()
        if not segment:
            continue
        for part in segment.split(";"):
            part = part.strip()
            if not part or "=" not in part:
                continue
            key, raw = part.split("=", 1)
            if key.lower() not in {"for", "host"}:
                continue
            token = raw.strip().strip('"')
            if key.lower() == "for":
                host = _normalize_client_ip(token.strip("[]").split(":")[0])
                if host not in {"127.0.0.1", "localhost", "::1"}:
                    return False
            elif _host_only(token) not in {"localhost", "127.0.0.1"}:
                return False
    return True


def _is_relayed(headers: Mapping[str, str]) -> bool:
    return any(
        key.lower() == RELAY_INGRESS_HEADER and value.strip().lower() == RELAY_INGRESS_VALUE for key, value in headers.items()
    )


def _forwarded_chain(headers: Mapping[str, str]) -> list[str]:
    """The ``X-Forwarded-For`` hops, visitor first and nearest hop last, IPv4-mapped IPv6 unwrapped."""
    chain: list[str] = []
    for key, value in headers.items():
        if key.lower() == "x-forwarded-for":
            chain.extend(_normalize_client_ip(hop.strip().strip("[]")) for hop in value.split(",") if hop.strip())
    return chain


def _is_undeclared_relay(client_ip: str, headers: Mapping[str, str]) -> bool:
    """True when the source is the last hop of a chain that names someone before it.

    uvicorn takes the right-most hop outside ``FORWARDED_ALLOW_IPS`` as the source. When that hop is also the last one of
    a longer chain, the source is a forwarder uvicorn was not told about, vouching for a visitor nobody here can verify.
    """
    chain = _forwarded_chain(headers)
    return len(chain) >= 2 and chain[-1] == _normalize_client_ip(client_ip)


def _is_local_dev_proxy(headers: Mapping[str, str]) -> bool:
    """Loopback requests with only local X-Forwarded-Host (same-origin dev proxy)."""
    forwarded_host_local = False
    external_tunnel_marker = False
    for key, value in headers.items():
        if not value:
            continue
        lower_key = key.lower()
        if lower_key == "x-forwarded-host":
            if _host_only(value) in {"localhost", "127.0.0.1"}:
                forwarded_host_local = True
        elif lower_key == "forwarded":
            if _is_local_forwarded_header(value):
                forwarded_host_local = True
            else:
                external_tunnel_marker = True
        elif lower_key == "x-forwarded-for":
            first_hop = _normalize_client_ip(value.split(",")[0].strip().strip("[]").split(":")[0])
            if first_hop in {"127.0.0.1", "localhost", "::1"}:
                forwarded_host_local = True
        elif lower_key in {"cf-connecting-ip", "cf-ray", "cf-visitor"}:
            external_tunnel_marker = True
    return forwarded_host_local and not external_tunnel_marker


def resolve_admission_path(
    *,
    path: str,
    client_ip: str,
    host_header: str,
    headers: Mapping[str, str],
    public_ingress_base_url: str = "",
    is_sandbox: bool = False,
) -> AdmissionPath:
    """Classify request admission path from connection metadata."""
    if is_sandbox:
        return AdmissionPath.SANDBOX_CP

    if _is_channel_webhook_path(path):
        return AdmissionPath.CHANNEL

    loopback = is_loopback_ip(client_ip)
    # Before every host and forwarding heuristic below: a relay on a private address, or a phone address the relay
    # reports as 127.0.0.1, must not read as the local machine.
    if loopback and _is_relayed(headers):
        return AdmissionPath.RELAY

    private_net = is_private_network_ip(client_ip)
    tailscale_peer = is_tailscale_ip(client_ip)
    public_host = is_public_host(host_header)
    ingress_match = _host_matches_ingress(host_header, public_ingress_base_url)
    tunnel_headers = has_tunnel_proxy_headers(headers)

    if public_host or ingress_match:
        return AdmissionPath.PUBLIC_INGRESS

    if loopback and tunnel_headers and not _is_local_dev_proxy(headers):
        return AdmissionPath.PUBLIC_INGRESS

    # Tailscale Serve reverse proxy terminating at loopback with MagicDNS Host header
    if loopback and _host_only(host_header).endswith(".ts.net"):
        return AdmissionPath.TAILSCALE_DIRECT

    # What an undeclared forwarder says about its visitor cannot be checked, so a private or Tailscale source that is
    # only that forwarder does not read as the LAN or the mesh. Declaring the forwarder in FORWARDED_ALLOW_IPS makes
    # uvicorn skip it and the visitor becomes the source.
    if not loopback and _is_undeclared_relay(client_ip, headers):
        return AdmissionPath.REMOTE_BIND

    # Direct mesh access from a verified Tailscale network peer IP
    if tailscale_peer:
        return AdmissionPath.TAILSCALE_DIRECT

    if loopback:
        return AdmissionPath.LOOPBACK_DIRECT

    if private_net:
        return AdmissionPath.LAN_DIRECT

    return AdmissionPath.REMOTE_BIND


def admission_path_to_trust_zone(path: AdmissionPath) -> TrustZone:
    if path in {
        AdmissionPath.LOOPBACK_DIRECT,
        AdmissionPath.LAN_DIRECT,
        AdmissionPath.TAILSCALE_DIRECT,
    }:
        return TrustZone.LOCAL_TRUSTED
    if path == AdmissionPath.SANDBOX_CP:
        return TrustZone.MANAGED
    return TrustZone.REMOTE_EXPOSED


def is_local_trusted_admission(path: AdmissionPath) -> bool:
    """Whether local loopback/LAN auth bypass is allowed for this admission path."""
    return admission_path_to_trust_zone(path) == TrustZone.LOCAL_TRUSTED


__all__ = [
    "AdmissionPath",
    "TrustZone",
    "admission_path_to_trust_zone",
    "has_forwarding_headers",
    "has_tunnel_proxy_headers",
    "is_local_trusted_admission",
    "is_public_host",
    "resolve_admission_path",
]
