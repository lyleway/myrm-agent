"""The search provider endpoints of Settings: the catalog it lists and what it tells a user whose key fails.

Real routes and the real search engine talking HTTP to a provider on loopback. The provider is a stand-in that answers
the way Brave does: it refuses a token it does not accept (HTTP 422 and its error body), serves a result, or finds
nothing.
"""

from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient

from app.schemas.responses import BusinessCode
from app.services.integrations.search_verify import ProbeVerdict
from tests.support.minimal_app import build_minimal_app
from tests.support.search_provider_standins import (
    KEY,
    SERVED_KEY,
    EmptySearchProvider,
    RefusingSearchProvider,
    ServingSearchProvider,
)

app = build_minimal_app(preset="integrations")

_PROVIDER_KEYS = {
    "slug",
    "name",
    "nameZh",
    "deploymentScope",
    "requiresApiKey",
    "requiresApiBase",
    "backendReady",
    "acceptsNewConfig",
}


@pytest.fixture
def client() -> Iterator[TestClient]:
    """TestClient with auth bypassed via loopback IP mock."""
    with patch("app.core.security.auth.identity.is_loopback_ip", return_value=True):
        yield TestClient(app)


def _verify_through(
    client: TestClient, provider: RefusingSearchProvider | ServingSearchProvider | EmptySearchProvider, key: str
) -> httpx.Response:
    """Verify a Brave configuration whose endpoint is ``provider``."""
    return client.post(
        "/api/v1/integrations/search/verify",
        json={"search_service": "brave", "api_key": key, "api_base": provider.url},
    )


class TestProviderCatalog:
    """GET /api/v1/integrations/search/providers."""

    @pytest.mark.parametrize("is_local", ["true", "false"])
    def test_every_entry_is_keyed_the_way_the_settings_client_reads_it(self, client: TestClient, is_local: str) -> None:
        response = client.get(f"/api/v1/integrations/search/providers?isLocal={is_local}")

        assert response.status_code == 200
        providers = response.json()["data"]["providers"]
        assert providers
        assert all(set(entry) == _PROVIDER_KEYS for entry in providers)

    def test_only_google_pse_is_closed_to_new_configurations_and_it_stays_usable(self, client: TestClient) -> None:
        providers = client.get("/api/v1/integrations/search/providers?isLocal=false").json()["data"]["providers"]

        closed = [entry for entry in providers if not entry["acceptsNewConfig"]]
        assert [entry["slug"] for entry in closed] == ["google_pse"]
        assert closed[0]["backendReady"] is True


class TestVerify:
    """POST /api/v1/integrations/search/verify."""

    def test_a_key_the_provider_refuses_is_reported_as_rejected_credentials(self, client: TestClient) -> None:
        with RefusingSearchProvider() as provider:
            response = _verify_through(client, provider, KEY)

        assert response.status_code == 502
        # The Settings client tells a refused key apart by this exact number (`isSearchCredentialsRejected`).
        assert response.json()["detail"]["code"] == 52004

    def test_a_search_that_finds_nothing_is_not_reported_as_a_rejected_key(self, client: TestClient) -> None:
        with EmptySearchProvider() as provider:
            response = _verify_through(client, provider, SERVED_KEY)

        assert response.status_code == 502
        assert response.json()["detail"]["code"] == BusinessCode.EXTERNAL_SERVICE_ERROR.value

    def test_a_key_the_provider_accepts_is_verified(self, client: TestClient) -> None:
        with ServingSearchProvider() as provider:
            response = _verify_through(client, provider, SERVED_KEY)

        assert response.status_code == 200
        assert response.json()["success"] is True

    @pytest.mark.parametrize(
        ("body", "message"),
        [
            pytest.param({"search_service": "no-such-provider", "api_key": "k"}, "Unknown or unavailable", id="unknown_provider"),
            pytest.param({"search_service": "tavily"}, "API key is required", id="key_missing"),
            pytest.param({"search_service": "searxng"}, "api_base is required", id="endpoint_missing"),
        ],
    )
    def test_a_request_that_lacks_what_the_provider_needs_is_refused_before_any_probe(
        self, client: TestClient, body: dict[str, str], message: str
    ) -> None:
        probe = AsyncMock(return_value=ProbeVerdict.AVAILABLE)

        with patch("app.api.integrations.search.probe_search_config", probe):
            response = client.post("/api/v1/integrations/search/verify", json=body)

        assert response.status_code == 400
        detail = response.json()["detail"]
        assert detail["code"] == BusinessCode.VALIDATION_ERROR.value
        assert message in detail["message"]
        probe.assert_not_awaited()

    def test_a_configuration_of_a_provider_closed_to_new_ones_is_still_verified(self, client: TestClient) -> None:
        probe = AsyncMock(return_value=ProbeVerdict.AVAILABLE)

        with patch("app.api.integrations.search.probe_search_config", probe):
            response = client.post(
                "/api/v1/integrations/search/verify", json={"search_service": "google_pse", "api_key": "existing-key"}
            )

        assert response.status_code == 200
        probe.assert_awaited_once()
