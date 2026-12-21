"""What each web search error tells the model and the logs: the wording, the retry verdict and the diagnostics.

``format_for_llm()`` is the text a failed search call puts in front of the model, so the wording pinned here is the
instruction the model acts on: whether waiting can help and what to check, with none of the provider's own answer in
it. ``str()`` is what the logs and the error classifiers read.
"""

from __future__ import annotations

from myrm_agent_harness.toolkits.web_search.core.exceptions import (
    AllQueriesFailedError,
    ErrorContext,
    SearchAPIError,
    SearchConfigError,
    SearchFailureKind,
    WebSearchError,
)


class TestWebSearchError:
    def test_the_model_reads_the_message_behind_an_error_label(self) -> None:
        assert WebSearchError("Search is unavailable").format_for_llm() == "Error: Search is unavailable"


class TestSearchAPIError:
    def test_the_log_text_carries_the_status_and_the_code_but_not_the_query(self) -> None:
        context = ErrorContext(query="how to raise an API quota", status_code=503, error_code="UNAVAILABLE")

        text = str(SearchAPIError("Brave search failed", context))

        assert text == "Brave search failed | status=503 | code=UNAVAILABLE"

    def test_the_log_text_is_the_bare_message_without_a_context(self) -> None:
        assert str(SearchAPIError("Brave search failed")) == "Brave search failed"

    def test_the_model_is_told_the_status_the_code_and_that_waiting_can_help(self) -> None:
        context = ErrorContext(status_code=503, error_code="UNAVAILABLE", retryable=True)

        told = SearchAPIError("Provider is down", context).format_for_llm()

        assert told.splitlines()[:3] == ["Error: Provider is down", "Error Code: UNAVAILABLE", "HTTP Status: 503"]
        assert "This error is retryable" in told
        assert "not retryable" not in told

    def test_the_model_is_not_invited_to_retry_what_no_retry_fixes(self) -> None:
        told = SearchAPIError("Plan exhausted", ErrorContext(status_code=402)).format_for_llm()

        assert "This error is not retryable" in told
        assert "Wait a moment" not in told

    def test_the_model_is_told_to_leave_the_accounts_own_state_to_its_owner(self) -> None:
        context = ErrorContext(status_code=402, kind=SearchFailureKind.ACCOUNT_STATE)

        told = SearchAPIError("Plan exhausted", context).format_for_llm()

        assert "Do not retry or reword the query" in told
        assert "search account needs attention" in told
        assert "This error is not retryable" not in told

    def test_the_diagnostics_hold_the_query_and_never_the_providers_answer(self) -> None:
        context = ErrorContext(query="solar panels", response_body="r" * 300)

        told = SearchAPIError("Provider failed", context).format_for_llm()

        assert "query: solar panels" in told
        assert "response_snippet" not in told
        assert "r" * 20 not in told

    def test_a_context_without_facts_leaves_the_diagnostics_out(self) -> None:
        told = SearchAPIError("Provider failed").format_for_llm()

        assert "Error Code" not in told
        assert "HTTP Status" not in told
        assert "Diagnostic Info" not in told


class TestSearchConfigError:
    def test_the_log_text_names_the_setting_to_fix(self) -> None:
        error = SearchConfigError("Search API key is not configured", config_key="api_key")

        assert str(error) == "Search API key is not configured (config_key=api_key)"

    def test_the_log_text_is_the_bare_message_without_a_setting(self) -> None:
        assert str(SearchConfigError("Search is switched off")) == "Search is switched off"

    def test_the_model_is_told_the_setting_and_that_the_service_stays_unusable_until_it_is_fixed(self) -> None:
        told = SearchConfigError("Search API key is not configured", config_key="api_key").format_for_llm()

        assert "Error: Search API key is not configured" in told
        assert "config_key: api_key" in told
        assert "server configuration issue" in told
        assert "retry" not in told.lower()

    def test_without_a_setting_the_diagnostics_are_left_out(self) -> None:
        told = SearchConfigError("Search is switched off").format_for_llm()

        assert "Diagnostic Info" not in told
        assert "server configuration issue" in told

    def test_a_key_the_provider_turned_away_names_the_provider_and_the_key_setting(self) -> None:
        error = SearchConfigError.key_rejected("brave")

        assert error.message == "brave search reported an invalid API key"
        assert error.config_key == "api_key"
        assert "retry" not in error.format_for_llm().lower()


class TestAllQueriesFailedError:
    def test_the_log_text_lists_the_first_three_failed_queries_cut_short_and_the_total(self) -> None:
        failed = [(letter * 30, "boom") for letter in "abcd"]

        text = str(AllQueriesFailedError("Web search failed", failed_queries=failed))

        assert text == f"Web search failed | failed: {'a' * 20}..., {'b' * 20}..., {'c' * 20}... (total: 4)"

    def test_the_log_text_is_the_bare_message_without_failed_queries(self) -> None:
        assert str(AllQueriesFailedError("Web search failed")) == "Web search failed"

    def test_the_model_is_told_a_retryable_failure_can_be_tried_again(self) -> None:
        context = ErrorContext(error_code="504", status_code=504, retryable=True, kind=SearchFailureKind.TRANSIENT)

        told = AllQueriesFailedError("Web search failed", primary_context=context).format_for_llm()

        assert "Error Code: 504" in told
        assert "This error is retryable" in told
        assert "not retryable" not in told

    def test_the_model_is_told_a_failure_no_retry_fixes_is_not_retryable(self) -> None:
        context = ErrorContext(
            error_code="401", status_code=401, retryable=False, kind=SearchFailureKind.CONFIG_OR_AUTH
        )

        told = AllQueriesFailedError("Web search failed", primary_context=context).format_for_llm()

        assert "Error Code: 401" in told
        assert "This error is not retryable" in told

    def test_without_a_primary_failure_the_model_is_asked_for_simpler_queries(self) -> None:
        told = AllQueriesFailedError("Web search failed").format_for_llm()

        assert "Error Code" not in told
        assert "Try different or simpler search queries" in told
        assert "Failed queries" not in told

    def test_the_failed_query_list_is_bounded(self) -> None:
        failed = [(f"{index}-" + "q" * 80, "r" * 150) for index in range(7)]

        told = AllQueriesFailedError("Web search failed", failed_queries=failed).format_for_llm()

        assert "Failed queries (7):" in told
        assert told.splitlines()[-5:] == [f'  - "{index}-' + "q" * 48 + '": ' + "r" * 100 for index in range(5)]
