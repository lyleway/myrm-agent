"""web_search 错误处理和边缘情况测试

测试未覆盖的关键错误处理路径和边缘情况
"""

from unittest.mock import AsyncMock, Mock, patch

import pytest

from myrm_agent_harness.toolkits.web_search.core.common import SearchResult
from myrm_agent_harness.toolkits.web_search.core.error_handling import (
    ACCOUNT_STATE_SENTENCE,
    build_search_error_context,
    failure_sentence,
    is_persistent_quota_depleted_error,
    is_quota_or_rate_limit_error,
    is_retryable_search_error,
)
from myrm_agent_harness.toolkits.web_search.core.exceptions import (
    ErrorContext,
    SearchAPIError,
    SearchConfigError,
    SearchFailureKind,
)
from myrm_agent_harness.toolkits.web_search.providers.rest_search import SearchHTTPError
from myrm_agent_harness.toolkits.web_search.providers.web_searcher import (
    SearchServiceConfig,
    WebSearcher,
)

from ._fakes import PROVIDER_SLUGS, FakeAPIConnectionError, FakeProviderHTTPError


class TestErrorClassification:
    """测试错误分类逻辑"""

    def test_retryable_timeout_errors(self) -> None:
        """测试超时错误可重试"""
        assert is_retryable_search_error(TimeoutError())
        assert is_retryable_search_error(TimeoutError())

    def test_retryable_connection_errors(self) -> None:
        """测试连接错误可重试"""
        assert is_retryable_search_error(ConnectionError("Connection failed"))
        assert is_retryable_search_error(OSError("Network error"))

    def test_retryable_status_codes(self) -> None:
        """测试可重试的HTTP状态码"""
        for code in [408, 425, 500, 502, 503, 504]:
            exc = FakeProviderHTTPError(status_code=code)
            assert is_retryable_search_error(exc), f"Status {code} should be retryable"

    def test_quota_status_code_not_retryable(self) -> None:
        """429 / quota should not retry on the same provider hop."""
        exc = FakeProviderHTTPError(status_code=429)
        assert not is_retryable_search_error(exc)

    def test_non_retryable_status_codes(self) -> None:
        """测试不可重试的HTTP状态码"""
        for code in [400, 401, 403, 404, 405, 422]:
            exc = FakeProviderHTTPError(status_code=code)
            assert not is_retryable_search_error(exc), f"Status {code} should not be retryable"

    def test_retryable_error_messages(self) -> None:
        """测试通过错误消息判断可重试"""
        test_cases = [
            "502 Bad Gateway",
            "Connection timeout",
            "Server timed out",
            "Connection refused",
            "Broken pipe error",
        ]
        for msg in test_cases:
            assert is_retryable_search_error(Exception(msg)), f"Message '{msg}' should be retryable"

    def test_http_status_attribute(self) -> None:
        """测试 http_status 属性"""
        exc = FakeProviderHTTPError(http_status=503)
        assert is_retryable_search_error(exc)

    def test_quota_exceeded_not_retryable(self) -> None:
        """配额超限不可重试（即使 status=500）"""
        exc = FakeAPIConnectionError(
            'TavilyException - {"detail":{"error":"This request exceeds your plan\'s set usage limit."}}'
        )
        assert not is_retryable_search_error(exc)

    def test_invalid_api_key_not_retryable(self) -> None:
        """无效 API key 不可重试"""
        exc = FakeAPIConnectionError('TavilyException - {"detail":{"error":"Invalid API key"}}')
        assert not is_retryable_search_error(exc)

    def test_real_connection_refused_still_retryable(self) -> None:
        """真实连接拒绝仍可重试"""
        assert is_retryable_search_error(ConnectionError("Connection refused"))

    def test_apiconnectionerror_wrapper_not_matched_as_connection_error(self) -> None:
        """网关的 APIConnectionError 包装器不应被当作真实连接错误"""
        exc = FakeAPIConnectionError("Something went wrong with the provider")
        # status=500 makes it retryable, but not because of "connection" keyword
        assert is_retryable_search_error(exc)  # retryable due to status=500


class TestRestClientFailures:
    """The failures the REST search client raises are classified from their status code and body."""

    @pytest.mark.parametrize("status", [408, 500, 502, 503, 504])
    def test_server_side_statuses_are_retried(self, status: int) -> None:
        assert is_retryable_search_error(SearchHTTPError("tavily", status, "upstream trouble"))

    @pytest.mark.parametrize("status", [400, 401, 403, 404, 422])
    def test_client_side_statuses_are_not_retried(self, status: int) -> None:
        assert not is_retryable_search_error(SearchHTTPError("tavily", status, "request rejected"))

    def test_a_rate_limit_hops_to_the_next_provider_instead_of_retrying(self) -> None:
        exc = SearchHTTPError("tavily", 429, "Too Many Requests")

        assert is_quota_or_rate_limit_error(exc)
        assert not is_retryable_search_error(exc)

    def test_a_plan_limit_in_the_body_beats_a_generic_server_status(self) -> None:
        exc = SearchHTTPError(
            "tavily", 500, '{"detail":{"error":"This request exceeds your plan\'s set usage limit."}}'
        )

        assert not is_retryable_search_error(exc)
        assert is_persistent_quota_depleted_error(exc)

    def test_the_clients_connection_and_timeout_errors_are_retried(self) -> None:
        assert is_retryable_search_error(ConnectionError("tavily search connection failed: ConnectError: refused"))
        assert is_retryable_search_error(TimeoutError("tavily search request timed out"))


class TestErrorContext:
    """测试错误上下文构建"""

    def test_build_context_with_status_code(self) -> None:
        """测试带状态码的上下文"""
        exc = FakeProviderHTTPError("API error", status_code=429)

        ctx = build_search_error_context(
            exc,
            query="test query",
            provider="tavily",
            attempt_index=0,
        )

        assert ctx.query == "test query"
        assert ctx.status_code == 429
        assert ctx.retryable is False
        assert ctx.metadata["provider"] == "tavily"
        assert ctx.metadata["attempt_index"] == "0"

    def test_build_context_with_response_body(self) -> None:
        """测试带响应体的上下文"""
        exc = FakeProviderHTTPError(status_code=400, response="Invalid request: missing field 'query'")

        ctx = build_search_error_context(
            exc,
            query="test",
            provider="searxng",
            attempt_index=1,
            error_code="ValidationError",
        )

        assert ctx.response_body == "Invalid request: missing field 'query'"
        assert ctx.error_code == "ValidationError"
        assert ctx.retryable is False

    def test_build_context_with_body_attribute(self) -> None:
        """测试 body 属性"""
        exc = FakeProviderHTTPError(body="Error body content")

        ctx = build_search_error_context(
            exc,
            query="test",
            provider="test",
            attempt_index=0,
        )

        assert ctx.response_body == "Error body content"


class TestTimeoutHandling:
    """测试超时处理"""

    @pytest.mark.asyncio
    async def test_search_and_process_timeout(self) -> None:
        """测试 search_and_process 超时错误处理"""
        config = SearchServiceConfig(
            search_service="tavily",
            api_key="test_key",
        )
        searcher = WebSearcher(config)

        with patch.object(
            searcher,
            "search",
            side_effect=TimeoutError("Search timeout"),
        ):
            query, docs, error = await searcher.search_and_process("test", 5)

            assert query == "test"
            assert docs == []
            assert error is not None
            assert isinstance(error, SearchAPIError)
            assert "time budget" in error.message
            assert error.context.retryable is True
            assert error.context.error_code == "TimeoutError"


class TestSearchRowParsing:
    """测试搜索结果行解析的边缘情况"""

    def test_result_parsing_with_all_fields(self) -> None:
        """测试带完整字段的结果解析"""
        mock_result = Mock()
        mock_result.title = "Test Article"
        mock_result.url = "https://example.com"
        mock_result.snippet = "Test snippet"
        mock_result.date = "2024-03-19"

        result_dict = {
            "title": mock_result.title if hasattr(mock_result, "title") else "",
            "link": mock_result.url if hasattr(mock_result, "url") else "",
            "snippet": mock_result.snippet if hasattr(mock_result, "snippet") else "",
        }
        if hasattr(mock_result, "date") and mock_result.date:
            result_dict["date"] = mock_result.date

        result = SearchResult.from_dict(result_dict)
        assert result.title == "Test Article"
        assert result.link == "https://example.com"
        assert result.date == "2024-03-19"

    def test_result_parsing_with_missing_attributes(self) -> None:
        """测试缺少属性的结果解析"""
        mock_result = Mock(spec=[])  # Empty spec, no attributes

        result_dict = {
            "title": mock_result.title if hasattr(mock_result, "title") else "",
            "link": mock_result.url if hasattr(mock_result, "url") else "",
            "snippet": mock_result.snippet if hasattr(mock_result, "snippet") else "",
        }

        result = SearchResult.from_dict(result_dict)
        assert result.title == "Untitled"
        assert result.link == ""
        assert result.snippet == ""


class TestFailureSentence:
    """The sentence a failure is told in: its words decide before the exception class does."""

    @pytest.mark.parametrize(
        "failure",
        [
            pytest.param(SearchHTTPError("tavily", 402, "Payment Required"), id="402"),
            pytest.param(SearchHTTPError("tavily", 402, '{"message":"Not enough credits"}'), id="402_with_a_body"),
            pytest.param(
                FakeAPIConnectionError(
                    'TavilyException - {"detail":{"error":"This request exceeds your plan\'s set usage limit."}}'
                ),
                id="plan_limit_phrase_under_a_server_status",
            ),
            pytest.param(
                SearchAPIError(
                    "Volcengine search API error [10406]: Free quota has been exhausted.",
                    context=ErrorContext(error_code="10406", kind=SearchFailureKind.ACCOUNT_STATE),
                ),
                id="declared_by_the_adapter",
            ),
            pytest.param(
                SearchAPIError(
                    "Search request failed: Search service access denied (403 Forbidden)",
                    context=ErrorContext(status_code=402, kind=SearchFailureKind.ACCOUNT_STATE),
                ),
                id="wrapped_by_the_retry_loop",
            ),
        ],
    )
    def test_the_accounts_own_state_is_worded_once_whatever_the_provider_wrote(self, failure: Exception) -> None:
        assert failure_sentence(failure) == ACCOUNT_STATE_SENTENCE

    def test_the_account_state_sentence_holds_no_provider_name_status_or_guard_trigger(self) -> None:
        lowered = ACCOUNT_STATE_SENTENCE.lower()

        assert not any(character.isdigit() for character in lowered)
        for word in ("permission denied", "access denied", "forbidden", "timeout", "network", "connection", "invalid"):
            assert word not in lowered
        for name in (*PROVIDER_SLUGS, "volcengine", "console", "dashboard"):
            assert name not in lowered

    def test_the_account_state_sentence_differs_from_every_other_kinds_within_the_guards_signature(self) -> None:
        """The loop guard keys a failure on the first 120 characters of the text, so no other kind may share them."""
        others = [
            failure_sentence(failure)
            for failure in (
                SearchHTTPError("tavily", 429, "Too Many Requests"),
                SearchHTTPError("tavily", 401, "Unauthorized"),
                SearchHTTPError("tavily", 403, "Forbidden"),
                SearchHTTPError("tavily", 502, ""),
                SearchHTTPError("tavily", 503, ""),
                SearchHTTPError("tavily", 504, ""),
                TimeoutError("timed out"),
                ConnectionError("Connection refused"),
                SearchConfigError.key_rejected("tavily"),
                Exception("Some unknown error happened"),
            )
        ]

        assert ACCOUNT_STATE_SENTENCE not in others
        assert ACCOUNT_STATE_SENTENCE[:120] not in {sentence[:120] for sentence in others}

    def test_a_plan_limit_phrase_under_a_rejected_credential_reads_as_the_credential(self) -> None:
        """The phrase is read once, by the kind: a 401 is a rejected key whatever else its body says."""
        failure = SearchHTTPError("tavily", 401, "This request exceeds your plan's set usage limit.")

        assert "authentication failed" in failure_sentence(failure).lower()

    def test_invalid_api_key(self) -> None:
        exc = FakeAPIConnectionError('TavilyException - {"detail":{"error":"Invalid API key"}}')
        assert "invalid api key" in failure_sentence(exc).lower()

    def test_real_connection_refused(self) -> None:
        assert failure_sentence(ConnectionError("Connection refused")) == "Cannot connect to search service"

    @pytest.mark.parametrize(
        ("failure", "sentence"),
        [
            pytest.param(
                Exception("ConnectionError: all connection attempts failed"),
                "Cannot connect to search service",
                id="connection_error_named_in_the_text",
            ),
            pytest.param(Exception("the search timed out"), "Search request timeout", id="timed_out"),
            pytest.param(
                ValueError("Expecting value: line 1 column 1 (char 0)"),
                "Search service returned invalid response",
                id="body_that_is_no_json",
            ),
        ],
    )
    def test_a_failure_with_no_status_or_semantic_word_is_told_by_what_it_names(
        self, failure: Exception, sentence: str
    ) -> None:
        assert failure_sentence(failure) == sentence

    def test_rate_limit(self) -> None:
        assert "rate limit" in failure_sentence(Exception("Rate limit exceeded")).lower()

    def test_http_401(self) -> None:
        assert "authentication failed" in failure_sentence(Exception("401 Unauthorized")).lower()

    def test_fallback_to_default(self) -> None:
        assert "Exception:" in failure_sentence(Exception("Some unknown error happened"))

    def test_apiconnectionerror_not_matched_as_connection_error(self) -> None:
        """APIConnectionError 包装的未知错误不应返回 'Cannot connect'"""
        assert failure_sentence(FakeAPIConnectionError("Something went wrong")) != "Cannot connect to search service"


class TestWebSearcherCacheLogLevel:
    """测试缓存日志级别"""

    @pytest.mark.asyncio
    async def test_cache_hit_uses_info_level(self) -> None:
        """测试缓存命中使用 INFO 级别日志"""
        config = SearchServiceConfig(
            search_service="tavily",
            api_key="test_key",
        )
        searcher = WebSearcher(config)

        mock_service = AsyncMock()
        mock_service.search.return_value = [
            SearchResult(
                title="Test",
                link="https://example.com",
                snippet="Test snippet",
            )
        ]

        with patch.object(searcher, "_get_search_service", return_value=mock_service):
            await searcher.search("test query", 5)

        with patch("myrm_agent_harness.toolkits.web_search.coalescing.search_coalescing.logger") as mock_logger:
            result = await searcher.search("test query", 5)

            assert len(result) == 1
            mock_logger.info.assert_called_once()
            call_args = mock_logger.info.call_args[0][0]
            assert "cache hit" in call_args.lower() or "Search cache hit" in call_args
