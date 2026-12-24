"""REST search client: one class for every keyed search provider.

[INPUT]
- providers.search_adapters::ADAPTERS (POS: per-provider request and response shapes)
- infra.tls_compat::create_httpx_client (POS: TLS-compatible httpx client factory)
- web_search.core.common::SearchResult (POS: Unified search result dataclass)

[OUTPUT]
- RestSearch: async search client for perplexity, tavily, exa_ai, parallel_ai, google_pse, dataforseo, firecrawl,
  searxng, brave, serper and keenable
- SearchHTTPError: a non-2xx provider answer (status code and body text, for the failure classifier)
- SearchAPIError: a non-2xx answer whose adapter declared its failure kind, with that kind in its error context

[POS]
Sends the request an adapter built and turns the answer into ``SearchResult`` rows. A provider failure surfaces as
an exception that carries ``status_code`` and the body text, so the search retry loop and the quota / rate-limit
classifier read it the same way for every provider; timeouts and dropped connections become the standard
``TimeoutError`` / ``ConnectionError`` the loop already treats as retryable. An answer the adapter recognises as the
provider turning the key away without a 401 or 403 is a ``SearchConfigError`` instead, because no status says what
that answer is. An answer whose adapter declares its failure kind or that no retry fixes (Keenable's ``retryable``
flag, 529 overload and coded 403 target block) becomes a ``SearchAPIError`` carrying that declaration, so that reading
stays in the adapter that owns it. Only the credential passed in is used: no provider key is read from the environment. A redirect is an
error, not a hop: the request carries the provider credential in headers, so an answer that points elsewhere must
not be followed with it.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from typing import cast

import httpx

from myrm_agent_harness.infra.tls_compat import create_httpx_client
from myrm_agent_harness.toolkits.web_search.core.common import SearchResult
from myrm_agent_harness.toolkits.web_search.core.exceptions import (
    ErrorContext,
    SearchAPIError,
    SearchConfigError,
    SearchFailureKind,
)
from myrm_agent_harness.toolkits.web_search.providers.search_adapters import ADAPTERS, SearchRequest

_BODY_LIMIT = 500


class SearchHTTPError(Exception):
    """A provider answered with a non-2xx status."""

    def __init__(self, provider: str, status_code: int, body: str) -> None:
        self.status_code = status_code
        self.body = body[:_BODY_LIMIT]
        super().__init__(f"{provider} search failed: HTTP {status_code}: {self.body}")


class RestSearch:
    """Async search client for one provider; ``search_provider`` is its slug (a key of ``ADAPTERS``)."""

    def __init__(
        self,
        search_provider: str,
        api_key: str | None = None,
        api_base: str | None = None,
        timeout_seconds: int | None = 20,
    ):
        if search_provider not in ADAPTERS:
            raise SearchConfigError(f"Unsupported search provider '{search_provider}'", config_key="search_service")
        self.search_provider = search_provider
        self.api_key = api_key
        self.api_base = api_base
        self.timeout_seconds = timeout_seconds or 20

    async def search(self, query: str, num_results: int = 5, **kwargs: object) -> list[SearchResult]:
        """Search ``query`` for up to ``num_results`` rows.

        ``kwargs`` are the unified parameters (``search_domain_filter``, ``country``, ``max_tokens_per_page``) and
        the provider's own options (Tavily ``topic`` / ``search_depth``, SearXNG ``categories`` / ``engines``,
        Firecrawl ``scrapeOptions``, Google PSE ``search_engine_id``, ...); the latter pass through unchanged.
        """
        adapter = ADAPTERS[self.search_provider]
        request = adapter.build(query, num_results, kwargs, self.api_key, self.api_base)
        payload = await asyncio.wait_for(self._send(request), timeout=self.timeout_seconds)
        return [SearchResult.from_dict(row) for row in adapter.parse(payload, request)]

    async def _send(self, request: SearchRequest) -> Mapping[str, object]:
        provider = self.search_provider
        try:
            async with create_httpx_client(timeout=float(self.timeout_seconds), follow_redirects=False) as client:
                response = await client.request(
                    request.method,
                    request.url,
                    headers=request.headers,
                    # Adapters fill the query only from the provider's documented scalar parameters.
                    params=cast("dict[str, str | int | float | bool | None]", request.params) or None,
                    content=json.dumps(request.json_body, ensure_ascii=False).encode()
                    if request.json_body is not None
                    else None,
                )
        except httpx.TimeoutException as exc:
            raise TimeoutError(f"{provider} search request timed out") from exc
        except httpx.TransportError as exc:
            raise ConnectionError(f"{provider} search connection failed: {type(exc).__name__}: {exc}") from exc
        if not response.is_success:
            raise self._failure(response)
        try:
            payload = response.json()
        except ValueError as exc:
            raise ValueError(f"{provider} search answered with a non-JSON body: {response.text[:200]!r}") from exc
        if not isinstance(payload, dict):
            raise ValueError(f"{provider} search answered with an unexpected JSON payload")
        return payload

    def _failure(self, response: httpx.Response) -> SearchHTTPError | SearchConfigError | SearchAPIError:
        """The error a non-2xx answer is: a refused key is a configuration error, a declared failure kind an API
        error carrying it, anything else an HTTP error."""
        adapter = ADAPTERS[self.search_provider]
        answer = _json_object(response.text)
        if adapter.is_key_rejection(answer):
            return SearchConfigError.key_rejected(self.search_provider)
        declared = adapter.declare_failure(response.status_code, answer)
        if declared is None:
            return SearchHTTPError(self.search_provider, response.status_code, response.text)
        body = response.text[:_BODY_LIMIT]
        return SearchAPIError(
            f"{self.search_provider} search failed: HTTP {response.status_code}: {body}",
            context=ErrorContext(
                status_code=response.status_code,
                error_code=_error_code(answer),
                response_body=body,
                retryable=declared.kind is SearchFailureKind.TRANSIENT,
                kind=declared.kind,
                declared_final=declared.kind is None,
            ),
        )


def _error_code(answer: Mapping[str, object]) -> str | None:
    value = answer.get("code")
    return value if isinstance(value, str) and value else None


def _json_object(text: str) -> Mapping[str, object]:
    """The JSON object ``text`` holds; empty when it holds none, as an error page often is not JSON.

    A body nested deeper than the parser's recursion limit raises ``RecursionError``, not ``ValueError``; it holds no
    object either, and reading an error body must never hide the status the answer came with.
    """
    try:
        value = json.loads(text)
    except (ValueError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}
