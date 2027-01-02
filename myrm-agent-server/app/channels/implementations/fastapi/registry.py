"""Channel route registry for automatic route discovery and registration.

Collects routes from all channels and registers them with FastAPI,
managing lifecycle, observability, and health reporting.

[INPUT]
- fastapi::FastAPI (POS: Out-of-the-box FastAPI implementation. Users can directly use these classes without implementing RouteRegistrar Protocol themselves.)
- app.channels.core.gateway::ChannelGateway (POS: Channel system entry point. Manages all channel lifecycles, health checks, and error isolation. Supports outbound-only mode (push only) and bidirectional mode (push + receive + agent processing).)
- app.channels.protocols.route_registrar::RouteSecurityPolicy (POS: Protocol layer for dynamic HTTP route registration. Enables channels to declare their own HTTP endpoints while maintaining framework independence. Business layer implements RouteRegistrar for a specific web framework (e.g. FastAPI via ``myrm-agent-harness[fastapi]``).)
- app.channels.protocols.rate_limiter::RateLimiterProtocol (POS: Per-User Rate Limiter for Skill Optimization)
- app.channels.implementations.fastapi.registrar::FastAPIRouteRegistrar, StableRouteStore (POS: Framework-layer implementation of route registration for FastAPI. Enforces security policies, applies middleware, and manages route lifecycle. Business layer injects authentication dependency via auth_dependency parameter.)

[OUTPUT]
- ChannelRouteRegistry: Manages channel route registration lifecycle and runtime handler swaps

[POS]
Orchestration layer for channel route registration. Discovers channels
from Gateway, creates registrars, manages stable route slots across
instance hot-swap/removal and checks the live channel state before dispatch.
"""

from __future__ import annotations

import logging

from fastapi import FastAPI

from app.channels.core.gateway import ChannelGateway
from app.channels.implementations.fastapi.registrar import (
    FastAPIRouteRegistrar,
    StableRouteStore,
)
from app.channels.protocols.rate_limiter import (
    NoOpRateLimiter,
    RateLimiterProtocol,
)
from app.channels.protocols.route_registrar import (
    RouteSecurityPolicy,
)
from app.channels.types import ChannelStatus

logger = logging.getLogger(__name__)


class ChannelRouteRegistry:
    """Manages automatic route registration from all channels.

    Discovers channels from ChannelGateway and registers their custom
    HTTP routes (webhooks, login pages, status endpoints). Routes are backed
    by stable proxy slots so a hot-swapped channel instance takes over the
    same URL and a removed instance is refused until re-registered.
    """

    def __init__(
        self,
        gateway: ChannelGateway,
        security_policy: RouteSecurityPolicy | None = None,
        rate_limiter: RateLimiterProtocol | None = None,
        auth_dependency: object | None = None,
    ) -> None:
        self.gateway = gateway
        self.security_policy = security_policy or self._default_security_policy()
        self.rate_limiter = rate_limiter or NoOpRateLimiter()
        self.auth_dependency = auth_dependency
        self.registered_channels: dict[str, int] = {}
        self.total_routes_count = 0
        self._app: FastAPI | None = None
        self._store = StableRouteStore()
        self._channel_route_keys: dict[str, set[tuple[str, str]]] = {}

    @staticmethod
    def _default_security_policy() -> RouteSecurityPolicy:
        """Create default security policy."""
        return RouteSecurityPolicy(
            enforce_prefix=True,
            blocked_paths=[
                "/admin",
                "/api/users",
                "/api/config",
                "/api/auth",
                "/api/database",
            ],
        )

    def _channel_guard(self, channel_name: str) -> int | None:
        """Reject requests when the channel is missing (404) or not running (503)."""
        channel = self.gateway.bus.get_channel(channel_name)
        if channel is None:
            return 404
        if channel.status != ChannelStatus.RUNNING:
            return 503
        return None

    def _make_registrar(self, channel_name: str) -> FastAPIRouteRegistrar:
        assert self._app is not None
        return FastAPIRouteRegistrar(
            app=self._app,
            channel_name=channel_name,
            security_policy=self.security_policy,
            apply_middleware=True,
            rate_limiter=self.rate_limiter,
            auth_dependency=self.auth_dependency,
            route_store=self._store,
            route_guard=lambda: self._channel_guard(channel_name),
        )

    def register_all(self, app: FastAPI) -> None:
        """Discover and register routes from all channels currently on the bus."""
        logger.info("Starting channel route registration")
        self._app = app

        for channel_name, channel in list(self.gateway.bus.channels.items()):
            self.sync_channel(channel_name, channel)

        logger.info(
            "Channel route registration complete",
            extra={
                "total_channels": len(self.gateway.bus.channels),
                "registered_channels": len(self.registered_channels),
                "total_routes": self.total_routes_count,
            },
        )

    def sync_channel(self, channel_name: str, channel: object | None) -> None:
        """Register or refresh the routes of *channel_name* without duplicating paths."""
        if self._app is None:
            return
        if channel is None or not hasattr(channel, "register_routes"):
            self.drop_channel(channel_name)
            return

        registrar = self._make_registrar(channel_name)
        try:
            channel.register_routes(registrar)  # type: ignore[attr-defined]
            registrar.commit()
        except Exception as e:
            logger.error(
                "Failed to register channel routes",
                extra={"channel": channel_name, "error": str(e)},
                exc_info=True,
            )
            self._unbind_channel(channel_name)
            return

        route_keys = set(registrar.registered_route_keys)
        previous_keys = self._channel_route_keys.get(channel_name, set())
        for key in previous_keys - route_keys:
            for slot in self._store.slots_for_channel(channel_name):
                if (slot.method, slot.full_path) == key:
                    slot.set_handler(None)
        self._channel_route_keys[channel_name] = route_keys
        self.registered_channels[channel_name] = len(registrar.registered_paths)
        self.total_routes_count = sum(self.registered_channels.values())
        if route_keys:
            logger.info(
                "Registered channel routes",
                extra={
                    "channel": channel_name,
                    "route_count": len(route_keys),
                    "paths": sorted(registrar.registered_paths),
                },
            )

    def _unbind_channel(self, channel_name: str) -> None:
        for slot in self._store.slots_for_channel(channel_name):
            slot.set_handler(None)
        self._channel_route_keys.pop(channel_name, None)
        self.registered_channels.pop(channel_name, None)
        self.total_routes_count = sum(self.registered_channels.values())

    def drop_channel(self, channel_name: str) -> None:
        """Invalidate the routes of a removed channel while keeping their stable paths."""
        if channel_name not in self.registered_channels and channel_name not in self._channel_route_keys:
            return
        self._unbind_channel(channel_name)

    def get_health_report(self) -> dict[str, object]:
        """Get health report of all registered routes."""
        return {
            "total_channels": len(self.gateway.bus.channels),
            "channels_with_routes": list(self.registered_channels.keys()),
            "registered_channels_count": len(self.registered_channels),
            "total_routes": self.total_routes_count,
            "routes_by_channel": self.registered_channels,
            "security_policy": {
                "enforce_prefix": self.security_policy.enforce_prefix,
                "blocked_paths": self.security_policy.blocked_paths,
                "allowed_paths": self.security_policy.allowed_paths,
            },
        }

    def get_channels_with_routes(self) -> list[str]:
        """Get list of channel names that registered routes."""
        return list(self.registered_channels.keys())

    def get_route_count(self, channel_name: str) -> int | None:
        """Get route count for a specific channel, or None when it has no routes."""
        return self.registered_channels.get(channel_name)
