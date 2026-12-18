"""HTTP tests for the MCP registry proxy: GET /api/v1/integrations/mcp/registry/{search,detail}."""

from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient

from app.services.integrations.mcp_registry import RegistrySearchResult, RegistryServer, RegistryServerDetail
from app.services.integrations.mcp_registry_install import RegistryInput, RegistryInstallPlan
from tests.support.minimal_app import build_minimal_app

app = build_minimal_app(preset="integrations")

_SEARCH_URL = "/api/v1/integrations/mcp/registry/search"
_DETAIL_URL = "/api/v1/integrations/mcp/registry/detail"
_GET_REGISTRY = "app.services.integrations.mcp_registry.get_mcp_registry"


@pytest.fixture
def client() -> Iterator[TestClient]:
    with patch(
        "app.core.security.auth.identity.is_loopback_ip",
        return_value=True,
    ):
        yield TestClient(app)


@pytest.mark.e2e
class TestMCPRegistryLiveEndpoint:
    """Live proxy to the official MCP Registry: validates registry.modelcontextprotocol.io wiring (needs network)."""

    def test_search_pages_through_servers_with_a_cursor(self, client: TestClient) -> None:
        response = client.get(_SEARCH_URL, params={"limit": 5})

        assert response.status_code == 200, response.text
        data = response.json()["data"]
        assert len(data["servers"]) == 5
        assert data["servers"][0]["qualifiedName"]
        assert data["nextCursor"]

        follow_up = client.get(_SEARCH_URL, params={"limit": 5, "cursor": data["nextCursor"]})
        assert follow_up.status_code == 200, follow_up.text
        first_page = {server["qualifiedName"] for server in data["servers"]}
        assert first_page.isdisjoint(server["qualifiedName"] for server in follow_up.json()["data"]["servers"])

    def test_search_by_text_matches_server_names(self, client: TestClient) -> None:
        response = client.get(_SEARCH_URL, params={"q": "github", "limit": 5})

        assert response.status_code == 200, response.text
        servers = response.json()["data"]["servers"]
        assert servers
        assert all("github" in server["qualifiedName"].lower() for server in servers)

    def test_detail_of_a_listed_installable_server_returns_its_recipe(self, client: TestClient) -> None:
        listing = client.get(_SEARCH_URL, params={"limit": 50})
        assert listing.status_code == 200, listing.text
        installable = [server for server in listing.json()["data"]["servers"] if server["installable"]]
        assert installable, "no installable server among the first 50 registry entries"

        response = client.get(f"{_DETAIL_URL}/{installable[0]['qualifiedName']}")

        assert response.status_code == 200, response.text
        data = response.json()["data"]
        assert data["qualifiedName"] == installable[0]["qualifiedName"]
        assert data["transportType"] in {"stdio", "streamable_http", "sse"}
        assert data["url"] or data["command"]


class _StubRegistry:
    """Registry double returning real service DTOs (or failing), recording how the endpoint calls it."""

    def __init__(
        self,
        *,
        search_result: RegistrySearchResult | None = None,
        detail: RegistryServerDetail | None = None,
        error: Exception | None = None,
    ) -> None:
        self._search_result = search_result
        self._detail = detail
        self._error = error
        self.search_calls: list[tuple[str, str | None, int]] = []
        self.detail_calls: list[str] = []

    async def search(self, *, query: str, cursor: str | None, limit: int) -> RegistrySearchResult:
        self.search_calls.append((query, cursor, limit))
        if self._error is not None:
            raise self._error
        assert self._search_result is not None
        return self._search_result

    async def get_detail(self, qualified_name: str) -> RegistryServerDetail:
        self.detail_calls.append(qualified_name)
        if self._error is not None:
            raise self._error
        assert self._detail is not None
        return self._detail


def _detail(install: RegistryInstallPlan | None) -> RegistryServerDetail:
    server = RegistryServer(
        qualified_name="io.github.acme/git",
        display_name="Git",
        description="Git tools",
        icon_url="https://cdn.example.com/git.png",
        homepage="https://example.com/git",
        installable=install is not None,
    )
    return RegistryServerDetail(server=server, install=install)


class TestMCPRegistrySearchMapping:
    """Deterministic search behaviour against a stub registry: DTO mapping, validation and upstream failures."""

    def test_search_forwards_the_query_cursor_and_limit_and_maps_servers(self, client: TestClient) -> None:
        registry = _StubRegistry(
            search_result=RegistrySearchResult(
                servers=(
                    RegistryServer(
                        qualified_name="acme/git",
                        display_name="Git",
                        description="Git tools",
                        icon_url="https://cdn.example.com/git.png",
                        homepage="https://example.com/git",
                        installable=True,
                    ),
                    RegistryServer(qualified_name="acme/bare", display_name="Bare"),
                ),
                next_cursor="acme/bare:1.0.0",
            )
        )

        with patch(_GET_REGISTRY, return_value=registry):
            response = client.get(_SEARCH_URL, params={"q": " git ", "cursor": "acme/git:2.0.0", "limit": 7})

        assert response.status_code == 200, response.text
        data = response.json()["data"]
        assert registry.search_calls == [("git", "acme/git:2.0.0", 7)]
        assert data["nextCursor"] == "acme/bare:1.0.0"
        assert data["servers"][0] == {
            "qualifiedName": "acme/git",
            "displayName": "Git",
            "description": "Git tools",
            "iconUrl": "https://cdn.example.com/git.png",
            "homepage": "https://example.com/git",
            "installable": True,
        }
        assert data["servers"][1]["iconUrl"] is None
        assert data["servers"][1]["installable"] is False

    def test_browsing_sends_no_query_or_cursor_and_the_last_page_has_a_null_cursor(self, client: TestClient) -> None:
        registry = _StubRegistry(search_result=RegistrySearchResult(servers=()))

        with patch(_GET_REGISTRY, return_value=registry):
            response = client.get(_SEARCH_URL, params={"q": "   "})

        assert response.status_code == 200, response.text
        assert registry.search_calls == [("", None, 20)]
        assert response.json()["data"] == {"servers": [], "nextCursor": None}

    @pytest.mark.parametrize("query", ["a", "ab", " ab "])
    def test_text_shorter_than_the_registry_minimum_is_rejected_without_calling_it(self, client: TestClient, query: str) -> None:
        registry = _StubRegistry(search_result=RegistrySearchResult(servers=()))

        with patch(_GET_REGISTRY, return_value=registry):
            response = client.get(_SEARCH_URL, params={"q": query})

        assert response.status_code == 400
        assert "at least 3 characters" in response.json()["detail"]["message"]
        assert registry.search_calls == []

    def test_search_upstream_failure_returns_502_with_the_cause(self, client: TestClient) -> None:
        registry = _StubRegistry(error=RuntimeError("upstream down"))

        with patch(_GET_REGISTRY, return_value=registry):
            response = client.get(_SEARCH_URL)

        assert response.status_code == 502
        assert "Search failed: upstream down" in response.json()["detail"]["message"]


class TestMCPRegistryDetailMapping:
    """Deterministic detail behaviour against a stub registry: the install recipe, validation and upstream failures."""

    def test_stdio_recipe_carries_its_command_environment_and_inputs(self, client: TestClient) -> None:
        plan = RegistryInstallPlan(
            transport_type="stdio",
            command="npx",
            args=("-y", "@acme/git@1.2.3"),
            env={"API_KEY": "{API_KEY}"},
            inputs=(RegistryInput(name="API_KEY", description="Key", required=True, secret=True, choices=("a", "b")),),
        )
        registry = _StubRegistry(detail=_detail(plan))

        with patch(_GET_REGISTRY, return_value=registry):
            response = client.get(f"{_DETAIL_URL}/io.github.acme/git")

        assert response.status_code == 200, response.text
        assert registry.detail_calls == ["io.github.acme/git"]
        assert response.json()["data"] == {
            "qualifiedName": "io.github.acme/git",
            "displayName": "Git",
            "description": "Git tools",
            "iconUrl": "https://cdn.example.com/git.png",
            "homepage": "https://example.com/git",
            "installable": True,
            "transportType": "stdio",
            "command": "npx",
            "args": ["-y", "@acme/git@1.2.3"],
            "env": {"API_KEY": "{API_KEY}"},
            "url": None,
            "headers": {},
            "inputs": [
                {
                    "name": "API_KEY",
                    "description": "Key",
                    "required": True,
                    "secret": True,
                    "default": None,
                    "choices": ["a", "b"],
                }
            ],
        }

    def test_remote_recipe_carries_its_url_and_headers(self, client: TestClient) -> None:
        plan = RegistryInstallPlan(
            transport_type="streamable_http",
            url="https://mcp.acme.dev/git",
            headers={"Authorization": "Bearer {key}"},
            inputs=(RegistryInput(name="key", required=True, secret=True),),
        )
        registry = _StubRegistry(detail=_detail(plan))

        with patch(_GET_REGISTRY, return_value=registry):
            data = client.get(f"{_DETAIL_URL}/io.github.acme/git").json()["data"]

        assert (data["transportType"], data["url"], data["headers"], data["command"], data["args"]) == (
            "streamable_http",
            "https://mcp.acme.dev/git",
            {"Authorization": "Bearer {key}"},
            None,
            [],
        )

    @pytest.mark.parametrize("name", ["no-slash", "a/b/c", "acme/has space", "acme/..%2Fx"])
    def test_name_that_is_not_namespaced_is_rejected_without_calling_the_registry(self, client: TestClient, name: str) -> None:
        registry = _StubRegistry(detail=_detail(None))

        with patch(_GET_REGISTRY, return_value=registry):
            response = client.get(f"{_DETAIL_URL}/{name}")

        assert response.status_code == 400
        assert registry.detail_calls == []

    def test_server_this_app_cannot_run_is_a_400_naming_what_is_supported(self, client: TestClient) -> None:
        registry = _StubRegistry(detail=_detail(None))

        with patch(_GET_REGISTRY, return_value=registry):
            response = client.get(f"{_DETAIL_URL}/io.github.acme/git")

        assert response.status_code == 400
        assert "npm/PyPI package" in response.json()["detail"]["message"]

    def test_unknown_server_returns_404(self, client: TestClient) -> None:
        request = httpx.Request("GET", "https://registry.example/v0.1/servers/x")
        missing = httpx.HTTPStatusError("not found", request=request, response=httpx.Response(404, request=request))
        registry = _StubRegistry(error=missing)

        with patch(_GET_REGISTRY, return_value=registry):
            response = client.get(f"{_DETAIL_URL}/io.github.acme/missing")

        assert response.status_code == 404

    def test_detail_upstream_failure_returns_502_with_the_cause(self, client: TestClient) -> None:
        registry = _StubRegistry(error=LookupError("registry unreachable"))

        with patch(_GET_REGISTRY, return_value=registry):
            response = client.get(f"{_DETAIL_URL}/io.github.acme/git")

        assert response.status_code == 502
        assert "Detail lookup failed: registry unreachable" in response.json()["detail"]["message"]
