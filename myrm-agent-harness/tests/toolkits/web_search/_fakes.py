"""Test doubles and builders shared by the web_search error-classification and provider-chain tests."""

from __future__ import annotations

import pytest

from myrm_agent_harness.toolkits.web_search.providers.web_searcher import SearchServiceConfig, WebSearcher

PROVIDER_SLUGS = ("tavily", "exa_ai")

# The three forms a search takes before the engine's callers see it: one provider alone, a chain of one, a chain of two.
SEARCH_SHAPES = pytest.mark.parametrize(
    ("hops", "chained"), [(1, False), (1, True), (2, True)], ids=["alone", "chain_of_one", "chain_of_two"]
)


def shaped_searcher(hops: int, *, chained: bool, key: str | None) -> WebSearcher:
    """A searcher over the first ``hops`` providers; no retries, so every failed attempt ends its hop at once."""
    configs = [
        SearchServiceConfig(search_service=slug, api_key=key, search_max_retries=0) for slug in PROVIDER_SLUGS[:hops]
    ]
    if not chained:
        return WebSearcher(configs[0])
    head = configs[0]
    return WebSearcher(
        SearchServiceConfig(search_service=head.search_service, api_key=head.api_key, provider_chain=configs)
    )


class FakeAPIConnectionError(Exception):
    """Simulates a gateway's generic APIConnectionError(status=500) wrapper."""

    def __init__(self, message: str, status_code: int = 500) -> None:
        super().__init__(f"APIConnectionError: {message}")
        self.status_code = status_code


class FakeProviderHTTPError(Exception):
    """Provider SDK exception carrying the HTTP fields the error classifier probes with ``getattr``."""

    def __init__(
        self,
        message: str = "",
        *,
        status_code: int | None = None,
        http_status: int | None = None,
        response: str | None = None,
        body: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.http_status = http_status
        self.response = response
        self.body = body
