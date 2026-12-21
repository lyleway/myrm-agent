"""Test doubles and builders shared by the web_search error-classification and provider-chain tests."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from myrm_agent_harness.toolkits.web_search.core.error_handling import is_config_or_auth_failure
from myrm_agent_harness.toolkits.web_search.core.exceptions import AllQueriesFailedError
from myrm_agent_harness.toolkits.web_search.providers.chain import (
    ProviderQuotaStatus,
    ProviderQuotaTracker,
    quota_tracker_key,
    search_provider_chain,
)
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


@dataclass(frozen=True)
class HopVerdict:
    """What the engine does with one failing provider.

    ``attempts`` is how often the retry loop asked it, ``cooldown`` what the chain did to its credential afterwards,
    ``terminal`` whether the failure ends in the hands of whoever owns the search configuration.
    """

    attempts: int
    cooldown: ProviderQuotaStatus
    terminal: bool = False


def failing_hop_config(slug: str) -> SearchServiceConfig:
    """A provider config whose retry loop spends its whole budget without waiting."""
    return SearchServiceConfig(
        search_service=slug, api_key="key", retry_backoff_base_seconds=0.0, retry_backoff_max_seconds=0.0
    )


async def hop_verdict(config: SearchServiceConfig, attempts: Callable[[], int]) -> HopVerdict:
    """Search through a chain of the one hop ``config``, whose provider fails, and report what became of the hop."""
    tracker = ProviderQuotaTracker()
    with pytest.raises(AllQueriesFailedError) as raised:
        await search_provider_chain([config], "weather", 3, quota_tracker=tracker)
    cooldown, _reason = tracker.get_status(quota_tracker_key(config))
    return HopVerdict(attempts(), cooldown, is_config_or_auth_failure(raised.value))


async def raising_hop_verdict(error: Exception, slug: str = "tavily") -> HopVerdict:
    """The verdict on a provider whose every attempt raises ``error``."""
    service = AsyncMock()
    service.search.side_effect = error

    async def get_service(searcher: WebSearcher, bypass_gateway: bool = False) -> AsyncMock:
        return service

    with patch.object(WebSearcher, "_get_search_service", get_service):
        return await hop_verdict(failing_hop_config(slug), lambda: service.search.await_count)


VOLCENGINE_HTTP_CLIENT = "myrm_agent_harness.toolkits.web_search.providers.volcengine_doubao_search.create_httpx_client"


def volcengine_envelope(code: str, message: str, code_n: int | None = None) -> dict[str, object]:
    """The error envelope the Volcengine search service answers with under HTTP 200."""
    error: dict[str, object] = {"Code": code, "Message": message}
    if code_n is not None:
        error["CodeN"] = code_n
    return {"ResponseMetadata": {"Error": error}}


def answering_http(response: httpx.Response) -> MagicMock:
    """An HTTP client whose every ``post`` is answered with ``response``."""
    response.request = httpx.Request("POST", "https://example.com")
    http = MagicMock()
    http.post = AsyncMock(return_value=response)
    http.__aenter__ = AsyncMock(return_value=http)
    http.__aexit__ = AsyncMock(return_value=None)
    return http
