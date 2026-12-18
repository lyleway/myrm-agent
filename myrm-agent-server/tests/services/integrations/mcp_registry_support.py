"""Stub upstream and ``server.json`` builders shared by the MCP registry client tests."""

from __future__ import annotations

from collections.abc import Callable
from typing import Final

import httpx
import pytest

from app.config.settings import settings
from app.services.integrations.mcp_registry import MCPRegistryService

BASE_URL: Final = "https://registry.example.test"
OFFICIAL_META: Final = "io.modelcontextprotocol.registry/official"

# Smithery's hosting is gone: nothing answers at this endpoint any more.
RETIRED_REMOTE: Final = {"type": "streamable-http", "url": "https://server.smithery.ai/@acme/x/mcp"}

Handler = Callable[[httpx.Request], httpx.Response]


def make_entry(name: str, *, status: str | None = "active", latest: bool = True, **server: object) -> dict[str, object]:
    entry: dict[str, object] = {
        "server": {
            "name": name,
            "description": f"{name} description",
            "version": "1.0.0",
            "remotes": [{"type": "streamable-http", "url": f"https://{name.split('/')[-1]}.example.test/mcp"}],
            **server,
        }
    }
    if status is not None:
        entry["_meta"] = {OFFICIAL_META: {"status": status, "isLatest": latest}}
    return entry


def make_retired_entry(name: str) -> dict[str, object]:
    """An entry whose only way in is the retired host."""
    return make_entry(name, remotes=[RETIRED_REMOTE])


def make_page(*entries: dict[str, object], next_cursor: str | None = None) -> dict[str, object]:
    metadata: dict[str, object] = {"count": len(entries)}
    if next_cursor is not None:
        metadata["nextCursor"] = next_cursor
    return {"servers": list(entries), "metadata": metadata}


class Upstream:
    """Records the requests a client sends and answers them from ``handler``."""

    def __init__(self, handler: Handler) -> None:
        self.requests: list[httpx.Request] = []
        self._handler = handler

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self._handler(request)

    @property
    def pages(self) -> list[httpx.Request]:
        """The page reads; the one-entry requests with which the client checks a cursor are left out."""
        return [request for request in self.requests if request.url.params.get("limit") != "1"]


def serving(monkeypatch: pytest.MonkeyPatch, handler: Handler) -> tuple[MCPRegistryService, Upstream]:
    upstream = Upstream(handler)
    client = httpx.AsyncClient(transport=httpx.MockTransport(upstream))
    service = MCPRegistryService()
    monkeypatch.setattr(service, "_get_client", lambda: client)
    return service, upstream


def json_answer(body: object, status: int = 200) -> Handler:
    return lambda _request: httpx.Response(status, json=body)


def use_registry_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Point the service at :data:`BASE_URL` on a deployment that allows local servers and requires HTTPS."""
    monkeypatch.setattr(settings.mcp, "registry_url", BASE_URL)
    monkeypatch.setattr(settings.mcp, "allow_stdio", True)
    monkeypatch.setattr(settings.mcp, "require_https", True)
