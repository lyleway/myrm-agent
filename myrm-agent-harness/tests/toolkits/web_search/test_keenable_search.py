"""Keenable integration through the real search orchestrator with only the HTTP round trip faked."""

from __future__ import annotations

import json

import httpx
import pytest

from myrm_agent_harness.toolkits.web_search.core.exceptions import SearchAPIError
from myrm_agent_harness.toolkits.web_search.providers import rest_search
from myrm_agent_harness.toolkits.web_search.providers.web_searcher import SearchServiceConfig, WebSearcher


def _network(
    monkeypatch: pytest.MonkeyPatch,
    answers: list[tuple[int, dict[str, object]]],
    sent: list[dict[str, object]],
) -> None:
    """Fake only the HTTP round trip: answer each request in order and record what was sent."""
    queue = list(answers)

    def answer(request: httpx.Request) -> httpx.Response:
        status, body = queue.pop(0)
        headers = {key.lower(): value for key, value in request.headers.items()}
        sent.append({"url": str(request.url), "headers": headers, "body": json.loads(request.content)})
        return httpx.Response(status, json=body, request=request)

    def client_with_fake_network(*, timeout: float, follow_redirects: bool) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.MockTransport(answer), timeout=timeout, follow_redirects=follow_redirects
        )

    monkeypatch.setattr(rest_search, "create_httpx_client", client_with_fake_network)


@pytest.mark.asyncio
async def test_contract_defaults_and_a_retryable_answer_through_the_orchestrator(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[dict[str, object]] = []
    _network(
        monkeypatch,
        [
            (422, {"error": "Search failed", "code": "search_failed_upstream", "retryable": True}),
            (
                200,
                {
                    "query": "q",
                    "mode": "pro",
                    "results": [
                        {
                            "title": "T",
                            "url": "https://a.example",
                            "snippet": "S",
                            "published_at": "2026-11-27T22:35:07Z",
                        }
                    ],
                },
            ),
        ],
        sent,
    )
    searcher = WebSearcher(
        SearchServiceConfig(
            search_service="keenable",
            api_key="kk",
            search_max_retries=1,
            retry_backoff_base_seconds=0.0,
            retry_backoff_max_seconds=0.0,
        )
    )

    results = await searcher.search("q", 3)

    assert len(sent) == 2
    first = sent[0]
    assert first["url"] == "https://api.keenable.ai/v1/search"
    headers = first["headers"]
    assert isinstance(headers, dict)
    assert headers["x-api-key"] == "kk"
    assert first["body"] == {
        "query": "q",
        "max_results": 10,
        "snippet_max_length": 2000,
        "disable_cards": True,
    }
    assert [(r.title, r.link, r.snippet, r.date, r.provider) for r in results] == [
        ("T", "https://a.example", "S", "2026-11-27T22:35:07Z", "keenable")
    ]


@pytest.mark.asyncio
async def test_a_declared_final_answer_is_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[dict[str, object]] = []
    _network(
        monkeypatch,
        [(502, {"error": "Target unreachable", "code": "target_unreachable", "retryable": False})],
        sent,
    )
    searcher = WebSearcher(
        SearchServiceConfig(
            search_service="keenable",
            api_key="kk",
            search_max_retries=2,
            retry_backoff_base_seconds=0.0,
            retry_backoff_max_seconds=0.0,
        )
    )

    with pytest.raises(SearchAPIError) as raised:
        await searcher.search("q", 3)

    assert len(sent) == 1
    context = raised.value.context
    assert context.status_code == 502
    assert context.error_code == "target_unreachable"
    assert context.kind is None
    assert context.retryable is False
    assert context.declared_final is True


@pytest.mark.asyncio
async def test_a_target_blocked_403_is_final_and_not_a_refused_key(monkeypatch: pytest.MonkeyPatch) -> None:
    from myrm_agent_harness.toolkits.web_search.core.error_handling import is_config_or_auth_failure

    sent: list[dict[str, object]] = []
    _network(
        monkeypatch,
        [
            (
                403,
                {"error": "Upstream forbidden", "type": "target_error", "code": "target_blocked", "retryable": False},
            )
        ],
        sent,
    )
    searcher = WebSearcher(
        SearchServiceConfig(
            search_service="keenable",
            api_key="kk",
            search_max_retries=2,
            retry_backoff_base_seconds=0.0,
            retry_backoff_max_seconds=0.0,
        )
    )

    with pytest.raises(SearchAPIError) as raised:
        await searcher.search("q", 3)

    assert len(sent) == 1
    assert raised.value.context.status_code == 403
    assert raised.value.context.kind is None
    assert raised.value.context.declared_final is True
    assert raised.value.context.error_code == "target_blocked"
    assert not is_config_or_auth_failure(raised.value)


@pytest.mark.asyncio
async def test_week_time_range_reaches_keenable_as_published_after(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[dict[str, object]] = []
    _network(monkeypatch, [(200, {"results": []})], sent)
    searcher = WebSearcher(SearchServiceConfig(search_service="keenable", api_key="kk"))

    results = await searcher.search("x site:a.com", 3, time_range="week")

    assert results == []
    assert sent[0]["body"] == {
        "query": "x site:a.com",
        "max_results": 10,
        "published_after": "7d",
        "snippet_max_length": 2000,
        "disable_cards": True,
    }
