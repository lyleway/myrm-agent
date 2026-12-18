"""HTTP tests for the MCP registry endpoint: GET /api/v1/integrations/mcp/registry/search."""

from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.schemas.mcp_registry import RegistryInput, RegistryInstallOption, RegistrySearchResult, RegistryServer
from app.services.integrations.mcp_registry import MCPRegistryError
from tests.support.minimal_app import build_minimal_app

app = build_minimal_app(preset="integrations")

_SEARCH_URL = "/api/v1/integrations/mcp/registry/search"
_GET_REGISTRY = "app.api.integrations.mcp.probe_registry.get_mcp_registry"


@pytest.fixture
def client() -> Iterator[TestClient]:
    with patch(
        "app.core.security.auth.identity.is_loopback_ip",
        return_value=True,
    ):
        yield TestClient(app)


class _StubRegistry:
    """Registry double recording how the endpoint calls it; it answers or fails as told."""

    def __init__(self, *, result: RegistrySearchResult | None = None, error: Exception | None = None) -> None:
        self._result = result
        self._error = error
        self.calls: list[tuple[str, str | None]] = []

    async def search(self, *, query: str, cursor: str | None) -> RegistrySearchResult:
        self.calls.append((query, cursor))
        if self._error is not None:
            raise self._error
        assert self._result is not None
        return self._result


class TestMCPRegistrySearchEndpoint:
    def test_forwards_query_and_cursor_and_returns_the_contract_in_camel_case(self, client: TestClient) -> None:
        registry = _StubRegistry(
            result=RegistrySearchResult(
                servers=[
                    RegistryServer(
                        qualified_name="io.acme/git",
                        display_name="Git",
                        description="Git tools",
                        version="1.2.3",
                        icon_url="https://cdn.example.com/git.png",
                        homepage="https://example.com/git",
                        install_options=[
                            RegistryInstallOption(
                                transport="stdio",
                                command="npx",
                                args=["-y", "@acme/git@1.2.3"],
                                env={"ACME_MODE": "readonly"},
                                inputs=[
                                    RegistryInput(
                                        target="env", name="ACME_TOKEN", description="API token", required=True, secret=True
                                    )
                                ],
                            )
                        ],
                    ),
                    RegistryServer(qualified_name="io.acme/bare", display_name="Bare"),
                ],
                next_cursor="c2",
            )
        )

        with patch(_GET_REGISTRY, return_value=registry):
            response = client.get(_SEARCH_URL, params={"q": "git", "cursor": "c1"})

        assert response.status_code == 200, response.text
        assert registry.calls == [("git", "c1")]
        data = response.json()["data"]
        assert data["nextCursor"] == "c2"
        assert data["servers"][0] == {
            "qualifiedName": "io.acme/git",
            "displayName": "Git",
            "description": "Git tools",
            "version": "1.2.3",
            "iconUrl": "https://cdn.example.com/git.png",
            "homepage": "https://example.com/git",
            "installOptions": [
                {
                    "transport": "stdio",
                    "url": None,
                    "command": "npx",
                    "args": ["-y", "@acme/git@1.2.3"],
                    "env": {"ACME_MODE": "readonly"},
                    "headers": {},
                    "inputs": [
                        {
                            "target": "env",
                            "name": "ACME_TOKEN",
                            "description": "API token",
                            "required": True,
                            "secret": True,
                            "default": None,
                            "choices": [],
                        }
                    ],
                }
            ],
        }
        bare = data["servers"][1]
        assert (bare["iconUrl"], bare["homepage"], bare["installOptions"]) == (None, None, [])

    def test_query_and_cursor_are_optional(self, client: TestClient) -> None:
        registry = _StubRegistry(result=RegistrySearchResult(servers=[], next_cursor=None))

        with patch(_GET_REGISTRY, return_value=registry):
            response = client.get(_SEARCH_URL)

        assert response.status_code == 200, response.text
        assert registry.calls == [("", None)]
        assert response.json()["data"] == {"servers": [], "nextCursor": None}

    @pytest.mark.parametrize(
        "params",
        [
            pytest.param({"q": "x" * 101}, id="query-too-long"),
            pytest.param({"cursor": "x" * 2049}, id="cursor-too-long"),
        ],
    )
    def test_oversized_parameters_are_rejected_before_the_registry_is_asked(
        self, client: TestClient, params: dict[str, str]
    ) -> None:
        registry = _StubRegistry(result=RegistrySearchResult(servers=[]))

        with patch(_GET_REGISTRY, return_value=registry):
            response = client.get(_SEARCH_URL, params=params)

        assert response.status_code == 422
        assert registry.calls == []

    def test_registry_failure_returns_502_with_the_cause(self, client: TestClient) -> None:
        registry = _StubRegistry(error=MCPRegistryError("registry answered HTTP 503"))

        with patch(_GET_REGISTRY, return_value=registry):
            response = client.get(_SEARCH_URL)

        assert response.status_code == 502
        assert "Search failed: registry answered HTTP 503" in response.json()["detail"]["message"]
