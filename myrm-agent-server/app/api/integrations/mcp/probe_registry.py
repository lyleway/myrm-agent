"""MCP registry search and localhost connectivity probe endpoints.

[INPUT]
- app.core.utils.errors::external_service_error, validation_error (POS: Error response helpers)
- app.core.utils.response_utils::success_response (POS: Standard JSON response builder)
- app.platform_utils.deployment_capabilities::get_deployment_capabilities (POS: Deployment mode capabilities)
- app.services.integrations.mcp_registry::get_mcp_registry, MCPRegistryError (POS: MCP registry client)

[OUTPUT]
- router: FastAPI APIRouter with /registry/search and /probe
- MCPProbeBody, MCPProbeData
- _is_tls_verification_connect_error, _is_network_unreachable_connect_error

[POS]
Sub-router included by ``app.api.integrations.mcp.inspection``.
"""

from __future__ import annotations

import errno
import logging
import ssl
import time
from typing import Literal
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from pydantic.alias_generators import to_camel

from app.core.utils.errors import external_service_error, validation_error
from app.core.utils.response_utils import success_response
from app.platform_utils.deployment_capabilities import get_deployment_capabilities
from app.schemas.responses import StandardSuccessResponse
from app.services.integrations.mcp_registry import MCPRegistryError, get_mcp_registry

logger = logging.getLogger(__name__)

router = APIRouter()


# =============================================================================
# Registry search endpoint
# =============================================================================


@router.get("/registry/search", response_model=StandardSuccessResponse)
async def registry_search(
    q: str = Query("", max_length=100, description="Name search; text shorter than 3 characters lists the first page"),
    cursor: str | None = Query(None, max_length=2048, description="next_cursor of the previous page"),
) -> JSONResponse:
    """One page of servers from the configured MCP registry, each with the ways to install it."""
    try:
        result = await get_mcp_registry().search(query=q, cursor=cursor)
    except MCPRegistryError as exc:
        logger.warning("MCP registry search failed: %s", exc)
        raise external_service_error("MCP Registry", f"Search failed: {exc}") from exc
    return success_response(data=result.model_dump(by_alias=True))


# =============================================================================
# Connection probe endpoint
# =============================================================================


class MCPProbeBody(BaseModel):
    """Request body for probing an MCP endpoint reachability."""

    url: str = Field(..., description="URL to probe (e.g. http://127.0.0.1:8000/mcp)")
    timeout: float = Field(default=5.0, ge=1.0, le=15.0, description="Probe timeout in seconds")

    class Config:
        alias_generator = to_camel
        populate_by_name = True


class MCPProbeData(BaseModel):
    """Result of an MCP connectivity probe."""

    status: Literal["reachable", "unreachable", "cloud_not_supported"] = Field(
        ...,
        description="reachable | unreachable | cloud_not_supported",
    )
    latency_ms: float | None = Field(default=None, description="Round-trip time if reachable")
    error: str | None = Field(default=None, description="Human-readable error if unreachable")
    reason_code: (
        Literal[
            "reachable",
            "connection_refused",
            "connection_unreachable",
            "tls_verification_failed",
            "connection_timeout",
            "probe_failed_unknown",
            "loopback_unavailable_in_cloud",
        ]
        | None
    ) = Field(
        default=None,
        description="Machine-friendly reason code for frontend UX routing",
    )
    recommended_mode: (
        Literal[
            "local_or_tauri",
            "start_local_editor_mcp",
            "verify_local_network_and_editor",
        ]
        | None
    ) = Field(
        default=None,
        description="Suggested mode for user action (e.g. local_or_tauri)",
    )
    should_block_connect: bool | None = Field(
        default=None,
        description="Whether the frontend should stop the connect flow immediately",
    )

    class Config:
        alias_generator = to_camel
        populate_by_name = True


_TLS_VERIFY_ERROR_MARKERS = (
    "certificate verify failed",
    "certificateverifyfailed",
    "self-signed certificate",
    "unable to get local issuer certificate",
    "certificate has expired",
    "hostname/ip does not match certificate",
    "hostname does not match",
)

_CONNECT_UNREACHABLE_ERRNOS = frozenset(
    {
        errno.EADDRNOTAVAIL,
        errno.EHOSTDOWN,
        errno.EHOSTUNREACH,
        errno.ENETDOWN,
        errno.ENETUNREACH,
    }
)

_CONNECT_UNREACHABLE_MARKERS = (
    "network is unreachable",
    "no route to host",
    "host is down",
    "cannot assign requested address",
)


def _iter_exception_chain(exc: BaseException) -> list[BaseException]:
    stack: list[BaseException] = [exc]
    ordered: list[BaseException] = []
    seen: set[int] = set()
    while stack:
        current = stack.pop()
        marker = id(current)
        if marker in seen:
            continue
        seen.add(marker)
        ordered.append(current)
        cause = getattr(current, "__cause__", None)
        if isinstance(cause, BaseException):
            stack.append(cause)
        context = getattr(current, "__context__", None)
        if isinstance(context, BaseException) and context is not cause:
            stack.append(context)
    return ordered


def _is_tls_verification_connect_error(exc: Exception) -> bool:
    chain = _iter_exception_chain(exc)
    if any(isinstance(item, ssl.SSLCertVerificationError) for item in chain):
        return True
    parts = [str(part) for part in chain]
    lowered = " | ".join(part.lower() for part in parts if part)
    return any(marker in lowered for marker in _TLS_VERIFY_ERROR_MARKERS)


def _is_network_unreachable_connect_error(exc: Exception) -> bool:
    chain = _iter_exception_chain(exc)
    lowered = " | ".join(str(part).lower() for part in chain if str(part))
    if any(marker in lowered for marker in _CONNECT_UNREACHABLE_MARKERS):
        return True
    return any(isinstance(item, OSError) and item.errno in _CONNECT_UNREACHABLE_ERRNOS for item in chain)


@router.post("/probe", response_model=StandardSuccessResponse)
async def probe_mcp_endpoint(body: MCPProbeBody, request: Request) -> JSONResponse:
    """Probe a local MCP server URL for reachability before connecting."""
    _ = request
    caps = get_deployment_capabilities()
    if caps.is_sandbox_instance:
        data = MCPProbeData(
            status="cloud_not_supported",
            reason_code="loopback_unavailable_in_cloud",
            recommended_mode="local_or_tauri",
            should_block_connect=True,
        )
        return success_response(data=data.model_dump(by_alias=True))

    parsed = urlparse(body.url)
    hostname = parsed.hostname or ""
    safe_probe_host = parsed.hostname or ""
    if ":" in safe_probe_host and not safe_probe_host.startswith("["):
        safe_probe_host = f"[{safe_probe_host}]"
    safe_probe_port = f":{parsed.port}" if parsed.port is not None else ""
    safe_probe_target = f"{parsed.scheme}://{safe_probe_host}{safe_probe_port}{parsed.path}"
    if hostname not in ("127.0.0.1", "localhost", "::1", "0.0.0.0"):
        raise validation_error("Probe is restricted to localhost addresses only (127.0.0.1, localhost, ::1)")

    try:
        start = time.monotonic()
        async with httpx.AsyncClient(timeout=body.timeout) as client:
            await client.get(body.url)
            latency = (time.monotonic() - start) * 1000
            data = MCPProbeData(
                status="reachable",
                latency_ms=round(latency, 1),
                reason_code="reachable",
                should_block_connect=False,
            )
            return success_response(data=data.model_dump(by_alias=True))
    except httpx.ConnectError as exc:
        if _is_tls_verification_connect_error(exc):
            data = MCPProbeData(
                status="unreachable",
                error="TLS certificate verification failed — trust the MCP certificate or configure a valid CA bundle",
                reason_code="tls_verification_failed",
                should_block_connect=True,
            )
            return success_response(data=data.model_dump(by_alias=True))
        if _is_network_unreachable_connect_error(exc):
            data = MCPProbeData(
                status="unreachable",
                error="Local network route unavailable — verify localhost routing, VPN/proxy policy, and editor MCP settings",
                reason_code="connection_unreachable",
                recommended_mode="verify_local_network_and_editor",
                should_block_connect=True,
            )
            return success_response(data=data.model_dump(by_alias=True))
        data = MCPProbeData(
            status="unreachable",
            error="Connection refused — editor or MCP server not running",
            reason_code="connection_refused",
            recommended_mode="start_local_editor_mcp",
            should_block_connect=True,
        )
        return success_response(data=data.model_dump(by_alias=True))
    except httpx.ConnectTimeout:
        data = MCPProbeData(
            status="unreachable",
            error="Connection timed out — host unreachable",
            reason_code="connection_timeout",
            recommended_mode="verify_local_network_and_editor",
            should_block_connect=True,
        )
        return success_response(data=data.model_dump(by_alias=True))
    except Exception:
        logger.exception("Unexpected MCP probe failure for target=%s", safe_probe_target)
        data = MCPProbeData(
            status="unreachable",
            error="Connectivity check failed unexpectedly — verify editor MCP settings and retry",
            reason_code="probe_failed_unknown",
            recommended_mode="verify_local_network_and_editor",
            should_block_connect=True,
        )
        return success_response(data=data.model_dump(by_alias=True))
