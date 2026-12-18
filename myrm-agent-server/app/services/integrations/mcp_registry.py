"""MCP registry proxy service.

[INPUT]
- httpx (POS: async HTTP client for the registry)
- app.services.integrations.mcp_registry_schema (POS: ``server.json`` wire models)
- app.services.integrations.mcp_registry_install (POS: install plan for an entry)

[OUTPUT]
- MCPRegistryService: search / detail against the official MCP Registry with TTL-LRU caching
- RegistryServer / RegistrySearchResult / RegistryServerDetail: results handed to the API layer
- get_mcp_registry: module-level singleton accessor

[POS]
Proxy for the official MCP Registry (registry.modelcontextprotocol.io). The browser never
calls the registry itself, so listings are cached once for all users and the response
carries the install plan the wizard needs.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections import OrderedDict
from dataclasses import dataclass
from urllib.parse import quote

import httpx
from pydantic import ValidationError

from app.services.integrations.mcp_registry_install import RegistryInstallPlan, build_install_plan, is_retired_listing
from app.services.integrations.mcp_registry_schema import WireServer, WireServerList, WireServerResponse

logger = logging.getLogger(__name__)

REGISTRY_BASE_URL = "https://registry.modelcontextprotocol.io"
SERVERS_PATH = "/v0.1/servers"
DEFAULT_PAGE_SIZE = 20
# The registry answers a shorter ``search`` with 422.
MIN_QUERY_LENGTH = 3
CACHE_TTL_SECONDS = 300  # 5 minutes
CACHE_MAX_ENTRIES = 100
HTTP_TIMEOUT = 10.0

# ``<reverse-DNS namespace>/<name>``, as the registry's server.json schema defines it.
_SERVER_NAME = re.compile(r"[a-zA-Z0-9.-]+/[a-zA-Z0-9._-]+")
_SERVER_NAME_MAX_LENGTH = 200


@dataclass(frozen=True, slots=True)
class RegistryServer:
    """Lightweight representation of a registry server entry."""

    qualified_name: str
    display_name: str
    description: str = ""
    icon_url: str | None = None
    homepage: str | None = None
    installable: bool = False


@dataclass(frozen=True, slots=True)
class RegistrySearchResult:
    """One page of search results; ``next_cursor`` is None on the last page."""

    servers: tuple[RegistryServer, ...]
    next_cursor: str | None = None


@dataclass(frozen=True, slots=True)
class RegistryServerDetail:
    """A server and how to install it (None when this app cannot run any of its remotes or packages)."""

    server: RegistryServer
    install: RegistryInstallPlan | None


class _TtlLru[K, V]:
    """Bounded cache whose entries expire after ``CACHE_TTL_SECONDS``."""

    def __init__(self) -> None:
        self._entries: OrderedDict[K, tuple[float, V]] = OrderedDict()

    def get(self, key: K) -> V | None:
        entry = self._entries.get(key)
        if entry is None:
            return None
        expires_at, value = entry
        if time.monotonic() > expires_at:
            del self._entries[key]
            return None
        self._entries.move_to_end(key)
        return value

    def put(self, key: K, value: V) -> None:
        self._entries[key] = (time.monotonic() + CACHE_TTL_SECONDS, value)
        self._entries.move_to_end(key)
        while len(self._entries) > CACHE_MAX_ENTRIES:
            self._entries.popitem(last=False)


def is_valid_server_name(name: str) -> bool:
    return len(name) <= _SERVER_NAME_MAX_LENGTH and _SERVER_NAME.fullmatch(name) is not None


def _icon_url(server: WireServer) -> str | None:
    # An icon without a theme suits every background; a themed one may vanish on the wrong one.
    ordered = sorted(server.icons, key=lambda icon: icon.theme is not None)
    return next((icon.src for icon in ordered if icon.src.startswith("https://")), None)


def _homepage(server: WireServer) -> str | None:
    """The site, else the repository; only http(s) is passed on so the UI never renders a ``javascript:`` link."""
    candidates = (server.website_url, server.repository.url if server.repository else None)
    return next((url for url in candidates if url and url.startswith(("https://", "http://"))), None)


def _summary(server: WireServer, install: RegistryInstallPlan | None) -> RegistryServer:
    return RegistryServer(
        qualified_name=server.name,
        display_name=(server.title or "").strip() or server.name.rpartition("/")[2],
        description=server.description,
        icon_url=_icon_url(server),
        homepage=_homepage(server),
        installable=install is not None,
    )


class MCPRegistryService:
    """Async proxy to the official MCP server registry."""

    def __init__(self) -> None:
        self._searches: _TtlLru[tuple[str, str | None, int], RegistrySearchResult] = _TtlLru()
        self._details: _TtlLru[str, RegistryServerDetail] = _TtlLru()
        self._client: httpx.AsyncClient | None = None
        self._client_loop_id: int | None = None

    def _get_client(self) -> httpx.AsyncClient:
        loop_id: int | None
        try:
            loop_id = id(asyncio.get_running_loop())
        except RuntimeError:
            loop_id = None

        if self._client is None or self._client.is_closed or self._client_loop_id != loop_id:
            self._client = httpx.AsyncClient(timeout=HTTP_TIMEOUT)
            self._client_loop_id = loop_id
        return self._client

    async def close(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
            self._client = None
            self._client_loop_id = None

    async def search(
        self,
        query: str = "",
        cursor: str | None = None,
        limit: int = DEFAULT_PAGE_SIZE,
    ) -> RegistrySearchResult:
        """One page of latest versions, minus deprecated or deleted entries and entries only hosted on retired platforms.

        ``query`` is empty (browse) or at least ``MIN_QUERY_LENGTH`` long.
        """
        cache_key = (query, cursor, limit)
        cached = self._searches.get(cache_key)
        if cached is not None:
            return cached

        params: dict[str, str | int] = {"version": "latest", "limit": limit}
        if query:
            params["search"] = query
        if cursor:
            params["cursor"] = cursor

        resp = await self._get_client().get(f"{REGISTRY_BASE_URL}{SERVERS_PATH}", params=params)
        resp.raise_for_status()
        page = WireServerList.model_validate(resp.json())

        servers: list[RegistryServer] = []
        for raw in page.servers:
            try:
                entry = WireServerResponse.model_validate(raw)
            except ValidationError as e:
                # One malformed entry must not take the whole page down.
                logger.warning("Skipping malformed MCP registry entry: %s", e.errors(include_url=False, include_input=False)[0])
                continue
            if not entry.is_active or is_retired_listing(entry.server):
                continue
            servers.append(_summary(entry.server, build_install_plan(entry.server)))

        result = RegistrySearchResult(servers=tuple(servers), next_cursor=page.metadata.next_cursor or None)
        self._searches.put(cache_key, result)
        return result

    async def get_detail(self, qualified_name: str) -> RegistryServerDetail:
        cached = self._details.get(qualified_name)
        if cached is not None:
            return cached

        url = f"{REGISTRY_BASE_URL}{SERVERS_PATH}/{quote(qualified_name, safe='')}/versions/latest"
        resp = await self._get_client().get(url)
        resp.raise_for_status()
        entry = WireServerResponse.model_validate(resp.json())

        # A deprecated or deleted entry is not offered for new installs, whatever it ships.
        install = build_install_plan(entry.server) if entry.is_active else None
        detail = RegistryServerDetail(server=_summary(entry.server, install), install=install)
        self._details.put(qualified_name, detail)
        return detail


_registry_instance: MCPRegistryService | None = None


def get_mcp_registry() -> MCPRegistryService:
    """Module-level singleton."""
    global _registry_instance
    if _registry_instance is None:
        _registry_instance = MCPRegistryService()
    return _registry_instance
