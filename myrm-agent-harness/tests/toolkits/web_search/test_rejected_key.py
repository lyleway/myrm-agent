"""A provider turning the key away ends the search as a credential failure, whatever status the answer comes with.

Most providers answer an unknown key with 401 or 403, the statuses the failure classifier reads. Brave answers 422
and Google 400, statuses that name a bad request in general, so each of those adapters recognises its provider's own
refusal in the error body. The answers below were recorded from each provider's real endpoint, asked with a dummy key
(request ids left out); the guard fails a provider that is added without one.
"""

from __future__ import annotations

from collections.abc import Callable

import httpx
import pytest

from myrm_agent_harness.toolkits.web_search.core.error_handling import (
    failure_sentence,
    is_config_or_auth_context,
    is_retryable_search_error,
)
from myrm_agent_harness.toolkits.web_search.core.exceptions import AllQueriesFailedError, SearchConfigError
from myrm_agent_harness.toolkits.web_search.providers import rest_search
from myrm_agent_harness.toolkits.web_search.providers.rest_search import RestSearch, SearchHTTPError
from myrm_agent_harness.toolkits.web_search.providers.search_adapters import ADAPTERS
from myrm_agent_harness.toolkits.web_search.providers.web_searcher import SearchServiceConfig, WebSearcher

REFUSALS: dict[str, tuple[int, dict[str, object]]] = {
    "perplexity": (
        401,
        {
            "error": {
                "message": "Invalid API key provided. You can find your API key at https://console.perplexity.ai.",
                "type": "invalid_api_key",
                "code": 401,
            }
        },
    ),
    "tavily": (401, {"detail": {"error": "Unauthorized: missing or invalid API key."}}),
    "exa_ai": (401, {"error": "Invalid API key.", "tag": "INVALID_API_KEY"}),
    "parallel_ai": (401, {"code": 16, "message": "Invalid API key (C.1)"}),
    "google_pse": (
        400,
        {
            "error": {
                "code": 400,
                "message": "API key not valid. Please pass a valid API key.",
                "errors": [
                    {
                        "message": "API key not valid. Please pass a valid API key.",
                        "domain": "global",
                        "reason": "badRequest",
                    }
                ],
                "status": "INVALID_ARGUMENT",
                "details": [
                    {
                        "@type": "type.googleapis.com/google.rpc.ErrorInfo",
                        "reason": "API_KEY_INVALID",
                        "domain": "googleapis.com",
                        "metadata": {"service": "customsearch.googleapis.com"},
                    },
                    {
                        "@type": "type.googleapis.com/google.rpc.LocalizedMessage",
                        "locale": "en-US",
                        "message": "API key not valid. Please pass a valid API key.",
                    },
                ],
            }
        },
    ),
    "dataforseo": (
        401,
        {"status_code": 40100, "status_message": "You are not authorized to access this resource.", "tasks": None},
    ),
    "firecrawl": (401, {"success": False, "error": "Unauthorized: Invalid token"}),
    "brave": (
        422,
        {
            "error": {
                "code": "SUBSCRIPTION_TOKEN_INVALID",
                "detail": "The provided subscription token is invalid.",
                "meta": {"component": "authentication"},
                "status": 422,
            },
            "type": "ErrorResponse",
        },
    ),
    "serper": (403, {"message": "Unauthorized.", "statusCode": 403}),
    "keenable": (
        401,
        {
            "error": "Authentication failed",
            "type": "authentication_error",
            "code": "invalid_api_key",
            "message": "Authentication failed",
            "retryable": False,
        },
    ),
}

_KEYS = {"dataforseo": "login:password"}
_EXTRAS: dict[str, dict[str, object]] = {"google_pse": {"search_engine_id": "engine"}}
_BRAVE_HOST = "api.search.brave.com"


def _config(provider: str) -> SearchServiceConfig:
    """One provider, no retries: a refused attempt ends its hop at once."""
    return SearchServiceConfig(
        search_service=provider,
        api_key=_KEYS.get(provider, f"{provider}-key"),
        extra_params=_EXTRAS.get(provider),
        search_max_retries=0,
    )


def _network(monkeypatch: pytest.MonkeyPatch, answer: Callable[[httpx.Request], httpx.Response]) -> None:
    def client_with_fake_network(*, timeout: float, follow_redirects: bool) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.MockTransport(answer), timeout=timeout, follow_redirects=follow_redirects
        )

    monkeypatch.setattr(rest_search, "create_httpx_client", client_with_fake_network)


def _answer(status: int, body: dict[str, object] | str) -> Callable[[httpx.Request], httpx.Response]:
    def answer(request: httpx.Request) -> httpx.Response:
        if isinstance(body, str):
            return httpx.Response(status, text=body, request=request)
        return httpx.Response(status, json=body, request=request)

    return answer


def test_every_keyed_provider_has_a_recorded_refusal() -> None:
    """SearXNG is self-hosted and has no key to refuse; a provider added to the adapters needs its own recording."""
    assert set(REFUSALS) == set(ADAPTERS) - {"searxng"}


@pytest.mark.parametrize("provider", sorted(REFUSALS))
async def test_a_refused_key_ends_the_search_as_a_credential_failure(
    provider: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _network(monkeypatch, _answer(*REFUSALS[provider]))

    with pytest.raises(AllQueriesFailedError) as raised:
        await WebSearcher(_config(provider)).multi_query_parallel_search(["q"], 3)

    context = raised.value.primary_context
    assert is_config_or_auth_context(context)
    assert context is not None
    assert not context.retryable


@pytest.mark.parametrize("provider", sorted(REFUSALS))
async def test_the_text_for_the_model_names_the_refused_key_and_says_retrying_will_not_help(
    provider: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The failure text the error writes for the model puts the cause on the credential and rules out a retry."""
    _network(monkeypatch, _answer(*REFUSALS[provider]))

    with pytest.raises(AllQueriesFailedError) as raised:
        await WebSearcher(_config(provider)).multi_query_parallel_search(["q"], 3)

    told = raised.value.format_for_llm()
    assert "Search service authentication failed" in told
    assert "This error is not retryable" in told


async def test_a_chain_whose_every_hop_refused_the_key_is_settled(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.host)
        refusal = REFUSALS["brave" if request.url.host == _BRAVE_HOST else "google_pse"]
        return _answer(*refusal)(request)

    _network(monkeypatch, answer)
    hops = [_config("brave"), _config("google_pse")]
    searcher = WebSearcher(SearchServiceConfig(search_service="brave", api_key="brave-key", provider_chain=hops))

    with pytest.raises(AllQueriesFailedError) as raised:
        await searcher.multi_query_parallel_search(["q"], 3)

    assert asked == [_BRAVE_HOST, "www.googleapis.com"]
    assert is_config_or_auth_context(raised.value.primary_context)


async def test_a_refused_key_hands_the_search_to_the_next_provider_which_serves_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The refusal ends only its own hop: the chain goes on and the next provider's answer is the search result."""
    asked: list[str] = []
    served = {"items": [{"title": "Served", "link": "https://example.com/served", "snippet": "second provider"}]}

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.host)
        if request.url.host == _BRAVE_HOST:
            return _answer(*REFUSALS["brave"])(request)
        return httpx.Response(200, json=served, request=request)

    _network(monkeypatch, answer)
    hops = [_config("brave"), _config("google_pse")]
    searcher = WebSearcher(SearchServiceConfig(search_service="brave", api_key="brave-key", provider_chain=hops))

    [(_, documents, failure)] = await searcher.multi_query_parallel_search(["q"], 3)

    assert asked == [_BRAVE_HOST, "www.googleapis.com"]
    assert failure is None
    assert [document.metadata.get("url") for document in documents] == ["https://example.com/served"]


@pytest.mark.parametrize(
    ("provider", "status", "body"),
    [
        (
            "brave",
            422,
            {"error": {"code": "VALIDATION", "detail": "Unable to validate request parameter(s).", "status": 422}},
        ),
        (
            "google_pse",
            400,
            {
                "error": {
                    "code": 400,
                    "message": "Request contains an invalid argument.",
                    "status": "INVALID_ARGUMENT",
                    "details": [{"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": "INVALID_ARGUMENT"}],
                }
            },
        ),
        ("brave", 502, "<html>Bad Gateway</html>"),
        ("google_pse", 400, "[]"),
        ("brave", 502, "[" * 100_000),
    ],
    ids=[
        "brave_bad_parameter",
        "google_bad_argument",
        "brave_error_page",
        "google_unexpected_json",
        "brave_deep_nesting",
    ],
)
async def test_an_answer_that_does_not_name_the_key_stays_an_http_error(
    provider: str, status: int, body: dict[str, object] | str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Synthetic controls: the statuses the two refusals share with ordinary failures, and bodies that are no object."""
    _network(monkeypatch, _answer(status, body))
    config = _config(provider)

    with pytest.raises(SearchHTTPError) as caught:
        await RestSearch(provider, api_key=config.api_key).search("q", 3, **(config.extra_params or {}))

    assert caught.value.status_code == status


def test_the_message_of_a_refused_key_is_the_one_the_classifiers_read_as_beyond_a_retry() -> None:
    error = SearchConfigError.key_rejected("brave")

    assert not is_retryable_search_error(error)
    assert failure_sentence(error) == "Search service authentication failed — invalid API key"
