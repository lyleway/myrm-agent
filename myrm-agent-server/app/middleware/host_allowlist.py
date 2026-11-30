"""DNS rebinding protection for WebUI remote exposure.

[POS]
Host allowlist middleware for ingress and tunnel hostnames.
"""

from __future__ import annotations

import ipaddress
from urllib.parse import urlparse

from fastapi import Request, Response, status
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from app.config.deploy_mode import is_sandbox, is_webui_remote_mode
from app.core.infra.ingress import get_public_ingress_base_url
from app.core.security.auth.identity import is_tailscale_ip
from app.core.security.auth.public_paths import is_public_path
from app.middleware.ingress import should_skip_ingress_rewrite
from app.remote_access.trust_zone import TrustZone, is_public_host


def _host_only(host_header: str) -> str:
    clean = host_header.strip().lower()
    if clean.startswith("["):
        end_idx = clean.find("]")
        if end_idx != -1:
            return clean[1:end_idx]
    if clean.count(":") > 1:
        # Raw IPv6 address without port e.g. ::1
        return clean
    return clean.split(":")[0]


def _hostname_from_url(url: str) -> str:
    if not url:
        return ""
    parsed = urlparse(url)
    return (parsed.hostname or "").lower()


def build_allowed_hosts(
    public_ingress_base_url: str,
    *,
    tunnel_public_url: str = "",
    relay_url: str = "",
) -> frozenset[str]:
    allowed = {"localhost", "127.0.0.1", "::1"}
    for url in (public_ingress_base_url, tunnel_public_url, relay_url):
        hostname = _hostname_from_url(url)
        if hostname:
            allowed.add(hostname)
    return frozenset(allowed)


def is_allowed_host(host_header: str, allowed_hosts: frozenset[str]) -> bool:
    host = _host_only(host_header)
    if host in allowed_hosts:
        return True
    if host.endswith(".ts.net"):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_loopback or address.is_private or address.is_link_local or is_tailscale_ip(host)


class HostAllowlistMiddleware(BaseHTTPMiddleware):
    """Reject unexpected Host headers on remote-exposed WebUI requests."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if request.method == "OPTIONS" or is_public_path(request.url.path, request.method):
            return await call_next(request)

        host_header = request.headers.get("host", "")
        if not host_header:
            return JSONResponse(
                status_code=status.HTTP_400_BAD_REQUEST,
                content={"detail": "Missing Host header"},
            )

        trust_zone = getattr(request.state, "trust_zone", None)
        if trust_zone != TrustZone.REMOTE_EXPOSED.value and not is_webui_remote_mode() and not is_sandbox():
            local_allowed = frozenset({"localhost", "127.0.0.1", "::1"})
            # 1. Enforce Host header: reject foreign domain names pointing to local loopback (DNS rebinding)
            if not is_allowed_host(host_header, local_allowed):
                return JSONResponse(
                    status_code=status.HTTP_403_FORBIDDEN,
                    content={"detail": "Host not allowed (DNS rebinding defense)"},
                )
            # 2. Enforce Origin header: reject external browser origins trying to cross-origin hijack local APIs
            origin = request.headers.get("origin", "")
            if origin:
                parsed_origin = urlparse(origin)
                origin_scheme = (parsed_origin.scheme or "").lower()
                origin_host = (parsed_origin.hostname or "").lower()
                is_safe_origin = origin_scheme in ("tauri", "vscode-webview", "app") or is_allowed_host(
                    origin_host, local_allowed
                )
                if not is_safe_origin:
                    return JSONResponse(
                        status_code=status.HTTP_403_FORBIDDEN,
                        content={"detail": "Origin not allowed (DNS rebinding defense)"},
                    )
            return await call_next(request)

        if should_skip_ingress_rewrite(host_header):
            return await call_next(request)

        if trust_zone == TrustZone.REMOTE_EXPOSED.value and is_public_host(host_header):
            return await call_next(request)

        from app.remote_access.relay import get_relay_manager
        from app.remote_access.tunnel_manager import get_tunnel_manager

        public_url = await get_public_ingress_base_url()
        tunnel_url = get_tunnel_manager().status().public_url
        allowed = build_allowed_hosts(public_url, tunnel_public_url=tunnel_url, relay_url=get_relay_manager().relay_url())
        if is_allowed_host(host_header, allowed):
            return await call_next(request)

        return JSONResponse(
            status_code=status.HTTP_403_FORBIDDEN,
            content={"detail": "Host not allowed"},
        )


__all__ = ["HostAllowlistMiddleware", "build_allowed_hosts", "is_allowed_host"]
