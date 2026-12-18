"""MCP registry client behind Settings → MCP → Registry.

[INPUT]
- app.config.settings::settings (POS: ``mcp.registry_url`` and the stdio / HTTPS policy)
- app.schemas.mcp_registry (POS: the search response contract)
- app.services.integrations.mcp_registry_install (POS: install options of a listed server)
- app.services.integrations.mcp_registry_upstream (POS: registry wire models)
- httpx (POS: async HTTP client for the registry)

[OUTPUT]
- MCPRegistryError: the registry could not be queried
- MCPRegistryService: ``search`` with a short-lived cache
- get_mcp_registry: module-level singleton accessor

[POS]
Read-through client for any registry that speaks the MCP Registry REST protocol (``GET /v0.1/servers``); ``settings.mcp``
names which one. It lists what the registry lists, minus superseded versions, deprecated entries and the shells of a
retired host, and turns each ``server.json`` into install options. It keeps no catalogue of its own.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import OrderedDict
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx
from pydantic import ValidationError

from app.config.settings import settings
from app.schemas.mcp_registry import RegistrySearchResult, RegistryServer
from app.services.integrations.mcp_registry_install import InstallPolicy, build_install_options
from app.services.integrations.mcp_registry_upstream import UpstreamEntry, UpstreamPage, UpstreamServer

logger = logging.getLogger(__name__)

PAGE_LIMIT = 30
# The official registry rejects a search shorter than this; one rule for every registry keeps the behavior predictable.
MIN_QUERY_CHARS = 3
# A registry that lists every version of a server leaves only some of an upstream page listable, so one call reads on
# until it has this many servers to show (or runs out of pages).
MIN_PAGE_SERVERS = 15
# Pages one call may read towards that (a registry can hold long runs of entries that are filtered out).
MAX_UPSTREAM_PAGES = 10
CACHE_TTL_SECONDS = 300
CACHE_MAX_ENTRIES = 100
HTTP_TIMEOUT = 10.0

# Their remotes point at ``server.smithery.ai``, whose DNS record is gone, so none of them can be reached.
_DEAD_NAMESPACES = ("ai.smithery/",)


class MCPRegistryError(Exception):
    """The registry did not answer with a usable page."""


@dataclass(frozen=True, slots=True)
class _CacheEntry:
    result: RegistrySearchResult
    expires_at: float


class MCPRegistryService:
    """Async, cached search over the registry configured in ``settings.mcp.registry_url``."""

    def __init__(self) -> None:
        self._cache: OrderedDict[str, _CacheEntry] = OrderedDict()
        self._client: httpx.AsyncClient | None = None
        self._client_loop_id: int | None = None

    def _get_client(self) -> httpx.AsyncClient:
        # One keep-alive connection pool serves every search (a fresh TLS handshake costs seconds on a slow route),
        # but an httpx client is bound to the loop it was created on.
        try:
            loop_id: int | None = id(asyncio.get_running_loop())
        except RuntimeError:
            loop_id = None
        if self._client is None or self._client.is_closed or self._client_loop_id != loop_id:
            self._client = httpx.AsyncClient(timeout=HTTP_TIMEOUT)
            self._client_loop_id = loop_id
        return self._client

    def _get_cached(self, key: str) -> RegistrySearchResult | None:
        entry = self._cache.get(key)
        if entry is None:
            return None
        if time.monotonic() > entry.expires_at:
            del self._cache[key]
            return None
        self._cache.move_to_end(key)
        return entry.result

    def _put_cache(self, key: str, result: RegistrySearchResult) -> None:
        self._cache[key] = _CacheEntry(result=result, expires_at=time.monotonic() + CACHE_TTL_SECONDS)
        self._cache.move_to_end(key)
        while len(self._cache) > CACHE_MAX_ENTRIES:
            self._cache.popitem(last=False)

    async def search(self, query: str = "", cursor: str | None = None) -> RegistrySearchResult:
        """One page of listed servers; ``cursor`` is the ``next_cursor`` of the page before."""
        base_url = settings.mcp.registry_url
        text = query.strip()
        if len(text) < MIN_QUERY_CHARS:
            text = ""
        key = "\0".join((base_url, text, cursor or ""))
        cached = self._get_cached(key)
        if cached is not None:
            return cached

        policy = InstallPolicy(allow_stdio=settings.mcp.allow_stdio, require_https=settings.mcp.require_https)
        servers: list[RegistryServer] = []
        next_cursor = cursor
        for _ in range(MAX_UPSTREAM_PAGES):
            page = await self._fetch_page(base_url, text, next_cursor)
            next_cursor = page.metadata.next_cursor or None
            servers.extend(_listed_servers(page, policy))
            if len(servers) >= MIN_PAGE_SERVERS or next_cursor is None:
                break
        result = RegistrySearchResult(servers=servers, next_cursor=next_cursor)
        self._put_cache(key, result)
        return result

    async def _fetch_page(self, base_url: str, query: str, cursor: str | None) -> UpstreamPage:
        # No ``version=latest``: the GitHub registry derives the cursors of that view from star counts that can lag
        # behind the ones it validates against, and then rejects its own next page as an invalid cursor until they catch
        # up. Superseded versions are dropped by their ``isLatest`` flag instead.
        params: dict[str, str | int] = {"limit": PAGE_LIMIT}
        if query:
            params["search"] = query
        if cursor:
            params["cursor"] = cursor
        try:
            response = await self._get_client().get(f"{base_url}/v0.1/servers", params=params)
            response.raise_for_status()
            return UpstreamPage.model_validate(response.json())
        except httpx.HTTPStatusError as exc:
            raise MCPRegistryError(f"registry answered HTTP {exc.response.status_code}") from exc
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            raise MCPRegistryError(f"registry request failed ({type(exc).__name__})") from exc
        except ValueError as exc:
            # Not JSON, or JSON that is not a page of servers.
            raise MCPRegistryError("registry returned an unexpected answer") from exc


def _listed_servers(page: UpstreamPage, policy: InstallPolicy) -> list[RegistryServer]:
    servers: list[RegistryServer] = []
    for raw in page.servers:
        try:
            entry = UpstreamEntry.model_validate(raw)
        except ValidationError as exc:
            first = exc.errors()[0]
            logger.warning("Skipping malformed MCP registry entry: %s (%s)", ".".join(map(str, first["loc"])), first["type"])
            continue
        if entry.is_latest and entry.is_active and not entry.server.name.startswith(_DEAD_NAMESPACES):
            servers.append(_to_server(entry.server, policy))
    return servers


def _to_server(server: UpstreamServer, policy: InstallPolicy) -> RegistryServer:
    repository_url = server.repository.url if server.repository else None
    return RegistryServer(
        qualified_name=server.name,
        display_name=server.title or server.name.rsplit("/", 1)[-1],
        description=server.description,
        version=server.version,
        icon_url=next((icon.src for icon in server.icons if _is_web_url(icon.src)), None),
        homepage=next((url for url in (server.website_url, repository_url) if url and _is_web_url(url)), None),
        install_options=build_install_options(server, policy),
    )


def _is_web_url(url: str) -> bool:
    """Only http(s) targets reach an ``<a href>`` or ``<img src>`` of the Settings page."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(parts.hostname)


_registry_instance: MCPRegistryService | None = None


def get_mcp_registry() -> MCPRegistryService:
    """Module-level singleton."""
    global _registry_instance
    if _registry_instance is None:
        _registry_instance = MCPRegistryService()
    return _registry_instance
