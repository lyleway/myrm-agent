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
retired host, and turns each ``server.json`` into install options. It keeps no catalogue of its own. A cursor leaves this
module only after the registry has accepted it once, so "load more" does not end on a cursor the registry rejects.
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
from app.services.integrations.mcp_registry_install import InstallPolicy, build_install_options, is_retired_listing
from app.services.integrations.mcp_registry_upstream import UpstreamEntry, UpstreamIcon, UpstreamPage, UpstreamServer

logger = logging.getLogger(__name__)

PAGE_LIMIT = 30
# The official registry rejects a search shorter than this; one rule for every registry keeps the behavior predictable.
MIN_QUERY_CHARS = 3
# A registry that lists every version of a server leaves only some of an upstream page listable, so one call reads on
# until it has this many servers to show (or runs out of pages).
MIN_PAGE_SERVERS = 15
# Pages one call may read towards that (a registry can hold long runs of entries that are filtered out).
MAX_UPSTREAM_PAGES = 10
# The GitHub registry mints a cursor from an entry's star count and rejects it once that count has moved on, for minutes.
# A page one entry shorter ends on another entry, so a page whose cursor is rejected is read again that way, this often.
BOUNDARY_RETRIES = 3
CACHE_TTL_SECONDS = 300
CACHE_MAX_ENTRIES = 100
HTTP_TIMEOUT = 10.0
HTTP_TOO_MANY_REQUESTS = 429


class MCPRegistryError(Exception):
    """The registry did not answer with a usable page."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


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
        """One page whose next cursor the registry has accepted, so the UI is never handed one that is bound to fail."""
        limit = PAGE_LIMIT
        while True:
            page = await self._request_page(base_url, query, cursor, limit)
            if await self._accepts_cursor(base_url, query, page.metadata.next_cursor):
                return page
            if limit <= PAGE_LIMIT - BOUNDARY_RETRIES:
                logger.warning(
                    "MCP registry rejected the cursor of %d page sizes in a row; handing out the last one", BOUNDARY_RETRIES + 1
                )
                return page
            limit -= 1

    async def _accepts_cursor(self, base_url: str, query: str, cursor: str | None) -> bool:
        """Whether the registry takes ``cursor``, asked with a one-entry page (the cursor alone decides the answer)."""
        if not cursor:
            return True
        try:
            await self._request_page(base_url, query, cursor, 1)
        except MCPRegistryError as exc:
            # The same request without the cursor was answered, so a 4xx refuses the cursor (the GitHub registry says
            # 400). A timeout, a 5xx or a rate limit says nothing about it.
            status = exc.status_code
            return not (status is not None and 400 <= status < 500 and status != HTTP_TOO_MANY_REQUESTS)
        return True

    async def _request_page(self, base_url: str, query: str, cursor: str | None, limit: int) -> UpstreamPage:
        # No ``version=latest``: the GitHub registry mints the cursors of that view from a snapshot whose star counts
        # lag behind the ones it validates against, so its next page is rejected for as long as the lag lasts.
        # Superseded versions are dropped by their ``isLatest`` flag instead.
        params: dict[str, str | int] = {"limit": limit}
        if query:
            params["search"] = query
        if cursor:
            params["cursor"] = cursor
        try:
            response = await self._get_client().get(f"{base_url}/v0.1/servers", params=params)
            response.raise_for_status()
            return UpstreamPage.model_validate(response.json())
        except httpx.HTTPStatusError as exc:
            status_code = exc.response.status_code
            raise MCPRegistryError(f"registry answered HTTP {status_code}", status_code=status_code) from exc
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
        if entry.is_latest and entry.is_active and not is_retired_listing(entry.server):
            servers.append(_to_server(entry.server, policy))
    return servers


def _to_server(server: UpstreamServer, policy: InstallPolicy) -> RegistryServer:
    repository_url = server.repository.url if server.repository else None
    return RegistryServer(
        qualified_name=server.name,
        display_name=server.title or server.name.rsplit("/", 1)[-1],
        description=server.description,
        version=server.version,
        icon_url=_icon_url(server.icons),
        homepage=next((url for url in (server.website_url, repository_url) if url and _is_web_url(url)), None),
        install_options=build_install_options(server, policy),
    )


def _icon_url(icons: list[UpstreamIcon]) -> str | None:
    """An icon without a theme suits every background; a themed one is only the fallback when it is all there is."""
    usable = [icon for icon in icons if _is_web_url(icon.src, schemes=("https",))]
    return next((icon.src for icon in usable if icon.theme is None), usable[0].src if usable else None)


def _is_web_url(url: str, schemes: tuple[str, ...] = ("http", "https")) -> bool:
    """Only web targets reach an ``<a href>`` or ``<img src>`` of the Settings page (an ``http`` image is blocked on an https page)."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.scheme in schemes and bool(parts.hostname)


_registry_instance: MCPRegistryService | None = None


def get_mcp_registry() -> MCPRegistryService:
    """Module-level singleton."""
    global _registry_instance
    if _registry_instance is None:
        _registry_instance = MCPRegistryService()
    return _registry_instance
