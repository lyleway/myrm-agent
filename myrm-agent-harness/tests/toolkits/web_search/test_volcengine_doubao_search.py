"""Unit tests for Volcengine Doubao native search adapter."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from myrm_agent_harness.toolkits.web_search.core.error_handling import is_config_or_auth_context
from myrm_agent_harness.toolkits.web_search.core.exceptions import (
    AllQueriesFailedError,
    SearchAPIError,
    SearchFailureKind,
)
from myrm_agent_harness.toolkits.web_search.providers.volcengine_doubao_search import (
    VolcengineDoubaoSearch,
)
from myrm_agent_harness.toolkits.web_search.providers.web_searcher import SearchServiceConfig, WebSearcher

from ._fakes import VOLCENGINE_HTTP_CLIENT, answering_http


def _sample_response() -> dict[str, object]:
    return {
        "Result": {
            "ResultCount": 1,
            "WebResults": [
                {
                    "Title": "Example News",
                    "Url": "https://example.com/news",
                    "Snippet": "short",
                    "Summary": "Longer summary from NeedSummary.",
                    "SiteName": "Example",
                    "AuthInfoDes": "Very authoritative",
                    "PublishTime": "2026-07-29",
                }
            ],
        }
    }


@pytest.mark.asyncio
async def test_volcengine_search_parses_web_results() -> None:
    client = VolcengineDoubaoSearch(api_key="test-key", timeout_seconds=10)
    mock_response = httpx.Response(200, json=_sample_response())
    mock_response.request = httpx.Request("POST", "https://example.com")

    mock_http = MagicMock()
    mock_http.post = AsyncMock(return_value=mock_response)
    mock_http.__aenter__ = AsyncMock(return_value=mock_http)
    mock_http.__aexit__ = AsyncMock(return_value=None)

    with patch(
        "myrm_agent_harness.toolkits.web_search.providers.volcengine_doubao_search.create_httpx_client",
        return_value=mock_http,
    ):
        results = await client.search("test query", num_results=3)

    assert len(results) == 1
    assert results[0].title == "Example News"
    assert results[0].link == "https://example.com/news"
    assert results[0].summary == "Longer summary from NeedSummary."
    assert results[0].date == "2026-07-29"
    assert results[0].site_name == "Example"
    assert results[0].authority_description == "Very authoritative"


@pytest.mark.asyncio
async def test_volcengine_search_raises_on_api_error_code() -> None:
    client = VolcengineDoubaoSearch(api_key="test-key", timeout_seconds=10)
    mock_response = httpx.Response(
        200,
        json={
            "ResponseMetadata": {
                "Error": {"Code": "10406", "Message": "quota exhausted"},
            }
        },
    )
    mock_response.request = httpx.Request("POST", "https://example.com")

    mock_http = MagicMock()
    mock_http.post = AsyncMock(return_value=mock_response)
    mock_http.__aenter__ = AsyncMock(return_value=mock_http)
    mock_http.__aexit__ = AsyncMock(return_value=None)

    with (
        patch(
            "myrm_agent_harness.toolkits.web_search.providers.volcengine_doubao_search.create_httpx_client",
            return_value=mock_http,
        ),
        pytest.raises(SearchAPIError, match="10406"),
    ):
        await client.search("quota test", num_results=1)


@pytest.mark.asyncio
async def test_volcengine_search_raises_on_http_429() -> None:
    client = VolcengineDoubaoSearch(api_key="test-key", timeout_seconds=10)
    mock_response = httpx.Response(429, text="rate limited")
    mock_response.request = httpx.Request("POST", "https://example.com")

    mock_http = MagicMock()
    mock_http.post = AsyncMock(return_value=mock_response)
    mock_http.__aenter__ = AsyncMock(return_value=mock_http)
    mock_http.__aexit__ = AsyncMock(return_value=None)

    with (
        patch(
            "myrm_agent_harness.toolkits.web_search.providers.volcengine_doubao_search.create_httpx_client",
            return_value=mock_http,
        ),
        pytest.raises(SearchAPIError, match="429"),
    ):
        await client.search("rate limit test", num_results=1)


def test_volcengine_requires_non_empty_api_key() -> None:
    with pytest.raises(ValueError, match="requires api_key"):
        VolcengineDoubaoSearch(api_key="   ")


def test_volcengine_build_body_optional_fields() -> None:
    client = VolcengineDoubaoSearch(api_key="test-key")
    body = client._build_body(
        query="q",
        count=5,
        extra={
            "TimeRange": "OneWeek",
            "AuthInfoLevel": 2,
            "QueryRewrite": True,
            "NeedSummary": False,
        },
    )
    assert body["TimeRange"] == "OneWeek"
    assert body["Filter"] == {"AuthInfoLevel": 2}
    assert body["QueryControl"] == {"QueryRewrite": True}
    assert body["NeedSummary"] is False


@pytest.mark.asyncio
async def test_volcengine_search_timeout_raises() -> None:
    client = VolcengineDoubaoSearch(api_key="test-key", timeout_seconds=1)
    mock_http = MagicMock()
    mock_http.post = AsyncMock(side_effect=httpx.TimeoutException("timed out"))
    mock_http.__aenter__ = AsyncMock(return_value=mock_http)
    mock_http.__aexit__ = AsyncMock(return_value=None)

    with (
        patch(
            "myrm_agent_harness.toolkits.web_search.providers.volcengine_doubao_search.create_httpx_client",
            return_value=mock_http,
        ),
        pytest.raises(SearchAPIError, match="timed out"),
    ):
        await client.search("timeout test", num_results=1)


@pytest.mark.asyncio
async def test_volcengine_search_http_error_raises() -> None:
    client = VolcengineDoubaoSearch(api_key="test-key")
    mock_http = MagicMock()
    mock_http.post = AsyncMock(side_effect=httpx.ConnectError("connection failed"))
    mock_http.__aenter__ = AsyncMock(return_value=mock_http)
    mock_http.__aexit__ = AsyncMock(return_value=None)

    with (
        patch(
            "myrm_agent_harness.toolkits.web_search.providers.volcengine_doubao_search.create_httpx_client",
            return_value=mock_http,
        ),
        pytest.raises(SearchAPIError, match="HTTP error"),
    ):
        await client.search("connect test", num_results=1)


@pytest.mark.asyncio
async def test_volcengine_search_http_500_raises() -> None:
    client = VolcengineDoubaoSearch(api_key="test-key")
    mock_response = httpx.Response(500, text="internal error")
    mock_response.request = httpx.Request("POST", "https://example.com")
    mock_http = MagicMock()
    mock_http.post = AsyncMock(return_value=mock_response)
    mock_http.__aenter__ = AsyncMock(return_value=mock_http)
    mock_http.__aexit__ = AsyncMock(return_value=None)

    with (
        patch(
            "myrm_agent_harness.toolkits.web_search.providers.volcengine_doubao_search.create_httpx_client",
            return_value=mock_http,
        ),
        pytest.raises(SearchAPIError, match="HTTP 500"),
    ):
        await client.search("server error", num_results=1)


def _answering(response: httpx.Response) -> MagicMock:
    """An HTTP client whose every post is answered with ``response``."""
    response.request = httpx.Request("POST", "https://example.com")
    http = MagicMock()
    http.post = AsyncMock(return_value=response)
    http.__aenter__ = AsyncMock(return_value=http)
    http.__aexit__ = AsyncMock(return_value=None)
    return http


def _answering_http_status(status: int) -> MagicMock:
    """An HTTP client whose every post is answered with ``status`` and a plain-text body."""
    return _answering(httpx.Response(status, text="denied"))


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [401, 403, 500])
async def test_volcengine_search_http_failure_keeps_its_status_in_the_context(status: int) -> None:
    client = VolcengineDoubaoSearch(api_key="test-key")

    with (
        patch(
            "myrm_agent_harness.toolkits.web_search.providers.volcengine_doubao_search.create_httpx_client",
            return_value=_answering_http_status(status),
        ),
        pytest.raises(SearchAPIError) as raised,
    ):
        await client.search("status test", num_results=1)

    assert raised.value.context.status_code == status


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [401, 403])
async def test_a_rejected_volcengine_key_ends_the_search_as_a_credential_failure(status: int) -> None:
    """The searcher wraps the adapter's error once more; the status must survive that wrap to the aggregate."""
    searcher = WebSearcher(SearchServiceConfig(search_service="volcengine_doubao", api_key="key", search_max_retries=0))

    with (
        patch(
            "myrm_agent_harness.toolkits.web_search.providers.volcengine_doubao_search.create_httpx_client",
            return_value=_answering_http_status(status),
        ),
        pytest.raises(AllQueriesFailedError) as raised,
    ):
        await searcher.multi_query_parallel_search(["rejected key"], 3)

    assert raised.value.primary_context is not None
    assert raised.value.primary_context.status_code == status
    assert is_config_or_auth_context(raised.value.primary_context)


@pytest.mark.asyncio
async def test_a_key_the_envelope_calls_unknown_ends_the_search_as_a_credential_failure() -> None:
    """The refusal is recorded from the real endpoint: HTTP 200, so the answer's own error code is its only verdict."""
    envelope = {
        "ResponseMetadata": {
            "Action": "",
            "Version": "",
            "Service": "",
            "Region": "",
            "Error": {"CodeN": 700901, "Code": "invalid_api_key", "Message": "invalid api key"},
        },
        "Result": None,
    }
    searcher = WebSearcher(SearchServiceConfig(search_service="volcengine_doubao", api_key="key", search_max_retries=0))

    with (
        patch(
            "myrm_agent_harness.toolkits.web_search.providers.volcengine_doubao_search.create_httpx_client",
            return_value=_answering(httpx.Response(200, json=envelope)),
        ),
        pytest.raises(AllQueriesFailedError) as raised,
    ):
        await searcher.multi_query_parallel_search(["unknown key"], 3)

    context = raised.value.primary_context
    assert context is not None
    assert context.kind is SearchFailureKind.CONFIG_OR_AUTH
    assert is_config_or_auth_context(context)
    assert not context.retryable


@pytest.mark.asyncio
async def test_volcengine_search_invalid_json_raises() -> None:
    client = VolcengineDoubaoSearch(api_key="test-key")
    mock_response = httpx.Response(200, text="not-json")
    mock_response.request = httpx.Request("POST", "https://example.com")
    mock_http = MagicMock()
    mock_http.post = AsyncMock(return_value=mock_response)
    mock_http.__aenter__ = AsyncMock(return_value=mock_http)
    mock_http.__aexit__ = AsyncMock(return_value=None)

    with (
        patch(
            "myrm_agent_harness.toolkits.web_search.providers.volcengine_doubao_search.create_httpx_client",
            return_value=mock_http,
        ),
        pytest.raises(SearchAPIError, match="invalid JSON"),
    ):
        await client.search("bad json", num_results=1)


@pytest.mark.asyncio
async def test_volcengine_search_payload_that_is_no_object_raises_with_its_context() -> None:
    client = VolcengineDoubaoSearch(api_key="test-key")
    http = answering_http(httpx.Response(200, json=["not", "an", "object"]))

    with (
        patch(VOLCENGINE_HTTP_CLIENT, return_value=http),
        pytest.raises(SearchAPIError, match="unexpected payload") as raised,
    ):
        await client.search("array payload", num_results=1)

    assert raised.value.context.query == "array payload"
    assert raised.value.context.metadata["provider"] == "volcengine_doubao"


@pytest.mark.asyncio
async def test_volcengine_search_empty_or_malformed_results() -> None:
    client = VolcengineDoubaoSearch(api_key="test-key")
    mock_response = httpx.Response(
        200,
        json={
            "Result": "not-a-dict",
        },
    )
    mock_response.request = httpx.Request("POST", "https://example.com")
    mock_http = MagicMock()
    mock_http.post = AsyncMock(return_value=mock_response)
    mock_http.__aenter__ = AsyncMock(return_value=mock_http)
    mock_http.__aexit__ = AsyncMock(return_value=None)

    with patch(
        "myrm_agent_harness.toolkits.web_search.providers.volcengine_doubao_search.create_httpx_client",
        return_value=mock_http,
    ):
        assert await client.search("empty block", num_results=1) == []

    mock_response2 = httpx.Response(
        200,
        json={"Result": {"WebResults": ["bad-item", {"Title": "Ok", "Url": "https://x.com"}]}},
    )
    mock_response2.request = httpx.Request("POST", "https://example.com")
    mock_http.post = AsyncMock(return_value=mock_response2)
    with patch(
        "myrm_agent_harness.toolkits.web_search.providers.volcengine_doubao_search.create_httpx_client",
        return_value=mock_http,
    ):
        results = await client.search("partial", num_results=1)
    assert len(results) == 1
    assert results[0].title == "Ok"


@pytest.mark.asyncio
async def test_volcengine_search_summary_backfills_snippet() -> None:
    client = VolcengineDoubaoSearch(api_key="test-key")
    mock_response = httpx.Response(
        200,
        json={
            "Result": {
                "WebResults": [
                    {
                        "Title": "Only Summary",
                        "Url": "https://example.com/s",
                        "Summary": "A" * 600,
                    }
                ]
            }
        },
    )
    mock_response.request = httpx.Request("POST", "https://example.com")
    mock_http = MagicMock()
    mock_http.post = AsyncMock(return_value=mock_response)
    mock_http.__aenter__ = AsyncMock(return_value=mock_http)
    mock_http.__aexit__ = AsyncMock(return_value=None)

    with patch(
        "myrm_agent_harness.toolkits.web_search.providers.volcengine_doubao_search.create_httpx_client",
        return_value=mock_http,
    ):
        results = await client.search("summary only", num_results=1)

    assert len(results) == 1
    assert results[0].snippet == "A" * 500
    assert results[0].summary == "A" * 600
