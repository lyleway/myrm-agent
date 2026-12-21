"""What the model reads when the search account cannot serve requests, through the real engine.

A Volcengine error envelope, answered under HTTP 200, runs through the real retry loop and the real multi-query search.
Whatever the provider wrote, a failure that is the account's own state reads as ``ACCOUNT_STATE_SENTENCE`` on both paths
the model's text takes: ``str(error)``, which the replan middleware hands the model, and ``format_tool_error``, which the
executor hands it when that middleware is off. The other kinds keep the words they had. The envelopes are built from the
documented field shape and their messages are illustrative.
"""

from __future__ import annotations

import logging
from unittest.mock import patch

import httpx
import pytest

from myrm_agent_harness.agent.middlewares.tooling._tool_helpers.helpers import format_tool_error
from myrm_agent_harness.toolkits.web_search.core.error_handling import ACCOUNT_STATE_SENTENCE
from myrm_agent_harness.toolkits.web_search.core.exceptions import AllQueriesFailedError
from myrm_agent_harness.toolkits.web_search.providers.web_searcher import SearchServiceConfig, WebSearcher

from ._fakes import VOLCENGINE_HTTP_CLIENT, answering_http, volcengine_envelope

_QUERY = "current weather in Paris today"
_TOOL = "web_search_tool"
_ACCOUNT_HINT = "Do not retry or reword the query"

_ACCOUNT_STATE_ENVELOPES = [
    pytest.param("10403", "Invalid AccountId or No permissions. Please check the account info.", id="10403"),
    pytest.param("10406", "Free quota has been exhausted. Please contact customer support.", id="10406"),
    pytest.param("10408", "The function is unavailable. Please renew or reactivate.", id="10408"),
    pytest.param("10409", "Package does not match the key. Please check the package.", id="10409"),
    pytest.param("10412", "Daily search package quota has been exhausted.", id="10412"),
]


async def _engine_failure(code: str, message: str) -> tuple[AllQueriesFailedError, int]:
    """The error the engine ends a search with when every answer is this envelope, and how many requests it took."""
    searcher = WebSearcher(
        SearchServiceConfig(
            search_service="volcengine_doubao",
            api_key="key",
            retry_backoff_base_seconds=0.0,
            retry_backoff_max_seconds=0.0,
        )
    )
    http = answering_http(httpx.Response(200, json=volcengine_envelope(code, message)))
    with patch(VOLCENGINE_HTTP_CLIENT, return_value=http), pytest.raises(AllQueriesFailedError) as raised:
        await searcher.multi_query_parallel_search([_QUERY], 3)
    return raised.value, http.post.await_count


@pytest.mark.parametrize(("code", "message"), _ACCOUNT_STATE_ENVELOPES)
async def test_an_account_state_envelope_reads_as_the_fixed_sentence_on_both_paths(code: str, message: str) -> None:
    error, requests = await _engine_failure(code, message)

    default_path = str(error)
    executor_path = format_tool_error(error, _TOOL)
    assert requests == 1
    for text in (default_path, executor_path):
        assert ACCOUNT_STATE_SENTENCE in text
        assert message[:24] not in text
        assert "volcengine" not in text.lower()
    assert _ACCOUNT_HINT in executor_path


@pytest.mark.parametrize(
    ("code", "message"),
    [
        pytest.param("700429", "Request frequency exceeded the limit. Please retry later.", id="throttled"),
        pytest.param("10500", "Internal Service Error. Please retry or contact customer support.", id="service_fault"),
    ],
)
async def test_the_other_kinds_keep_their_own_words(code: str, message: str) -> None:
    error, _ = await _engine_failure(code, message)

    for text in (str(error), format_tool_error(error, _TOOL)):
        assert ACCOUNT_STATE_SENTENCE not in text
        assert _ACCOUNT_HINT not in text


async def test_the_log_keeps_the_providers_code_that_the_sentence_leaves_out(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="myrm_agent_harness.toolkits.web_search.providers.web_searcher"):
        await _engine_failure("10406", "Free quota has been exhausted.")

    failed = [record.getMessage() for record in caplog.records if record.getMessage().startswith(f"Search '{_QUERY}'")]
    assert failed
    assert all("code=10406" in line for line in failed)
