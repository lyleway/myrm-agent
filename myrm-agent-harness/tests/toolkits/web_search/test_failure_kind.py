"""The one reading of a failed search: its kind.

The chain's cooldown, the retry inside a hop, the circuit breaker and the settings probe all ask what a failed search
asks of whoever acts on it. A failure carries the answer in its context when its adapter declared it, and is read from
its status and its words otherwise; the order of those readings is the priority pinned below. The predicates the engine
calls are one-line reads of that kind, so no decision words a test of its own.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest

from myrm_agent_harness.toolkits.web_search.core.error_handling import (
    build_search_error_context,
    failure_kind,
    is_config_or_auth_context,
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

from ._fakes import FakeAPIConnectionError

CONFIG = SearchFailureKind.CONFIG_OR_AUTH
ACCOUNT = SearchFailureKind.ACCOUNT_STATE
RATE = SearchFailureKind.RATE_LIMITED
TRANSIENT = SearchFailureKind.TRANSIENT

_PLAN_PHRASE = "This request exceeds your plan's set usage limit"

_ROWS: list[tuple[str, Callable[[], BaseException], SearchFailureKind | None]] = [
    # The owner of the configuration has to act.
    ("missing_key", lambda: SearchConfigError("tavily search requires an API key", config_key="api_key"), CONFIG),
    ("key_the_adapter_recognised", lambda: SearchConfigError.key_rejected("brave"), CONFIG),
    ("http_401", lambda: SearchHTTPError("tavily", 401, "Unauthorized"), CONFIG),
    ("http_403_naming_a_quota", lambda: SearchHTTPError("google_pse", 403, "dailyLimitExceeded: quota"), CONFIG),
    ("wrapped_http_401", lambda: SearchAPIError("Search request failed", ErrorContext(status_code=401)), CONFIG),
    # The account's own state.
    ("http_402", lambda: SearchHTTPError("exa_ai", 402, ""), ACCOUNT),
    ("wrapped_http_402", lambda: SearchAPIError("Search request failed", ErrorContext(status_code=402)), ACCOUNT),
    ("plan_phrase_with_a_status", lambda: SearchHTTPError("tavily", 432, _PLAN_PHRASE), ACCOUNT),
    ("plan_phrase_without_a_status", lambda: Exception(_PLAN_PHRASE), ACCOUNT),
    (
        "plan_phrase_only_in_the_body_of_the_context",
        lambda: SearchAPIError("limited", ErrorContext(response_body=_PLAN_PHRASE)),
        ACCOUNT,
    ),
    # A throttle: a short wait helps.
    ("http_429", lambda: SearchHTTPError("brave", 429, '{"meta": {"quota_limit": 2000}}'), RATE),
    ("statusless_quota_word", lambda: Exception("quota exhausted"), RATE),
    ("statusless_rate_limit_words", lambda: Exception("Too many requests: rate limit 10/s"), RATE),
    ("http_400_naming_a_quota", lambda: SearchHTTPError("tavily", 400, "insufficient_quota"), RATE),
    # What a retry may outlast.
    ("http_408", lambda: SearchHTTPError("tavily", 408, ""), TRANSIENT),
    ("http_425", lambda: SearchHTTPError("tavily", 425, ""), TRANSIENT),
    ("http_500", lambda: SearchHTTPError("tavily", 500, "<html>Internal Server Error</html>"), TRANSIENT),
    ("http_503", lambda: SearchHTTPError("tavily", 503, ""), TRANSIENT),
    ("timeout_without_a_message", lambda: TimeoutError(), TRANSIENT),
    ("connection_error", lambda: ConnectionError("tavily search connection failed: ConnectError: boom"), TRANSIENT),
    ("dns_failure", lambda: OSError("nodename nor servname provided, or not known"), TRANSIENT),
    ("statusless_upstream_timeout", lambda: Exception("upstream request timeout"), TRANSIENT),
    ("statusless_bad_gateway", lambda: Exception("502 Bad Gateway"), TRANSIENT),
    ("statusless_connection_refused", lambda: Exception("connection refused"), TRANSIENT),
    ("connection_error_named_in_the_text", lambda: FakeAPIConnectionError("ConnectionError: boom"), TRANSIENT),
    ("generic_client_wrapper_answering_500", lambda: FakeAPIConnectionError("Something went wrong"), TRANSIENT),
    # None of the four: asking again changes nothing and nobody has anything to fix.
    ("invalid_key_words", lambda: Exception("Invalid API key"), None),
    ("http_400", lambda: SearchHTTPError("tavily", 400, "Bad request"), None),
    ("http_404", lambda: SearchHTTPError("tavily", 404, "Not Found"), None),
    ("http_422", lambda: SearchHTTPError("brave", 422, "Unable to validate"), None),
    ("unrelated_error", lambda: ValueError("boom"), None),
    ("generic_client_wrapper_with_an_unlisted_status", lambda: FakeAPIConnectionError("Oops", status_code=418), None),
    # A kind the adapter declared stands, whatever the status and the words say; one it left out is read.
    (
        "declared_kind_wins",
        lambda: SearchAPIError("upstream timeout", ErrorContext(status_code=503, kind=ACCOUNT)),
        ACCOUNT,
    ),
    (
        "declared_final_wins_over_a_transient_status",
        lambda: SearchAPIError("target unreachable", ErrorContext(status_code=503, declared_final=True)),
        None,
    ),
    (
        "declared_final_wins_over_a_credential_status",
        lambda: SearchAPIError("target blocked", ErrorContext(status_code=403, declared_final=True)),
        None,
    ),
    ("undeclared_kind_is_read", lambda: SearchAPIError("upstream timeout", ErrorContext(status_code=503)), TRANSIENT),
]


@pytest.mark.parametrize(
    ("make_error", "kind"),
    [pytest.param(make_error, kind, id=name) for name, make_error, kind in _ROWS],
)
def test_a_failure_has_the_kind_its_row_records_and_each_decision_reads_that_kind(
    make_error: Callable[[], BaseException], kind: SearchFailureKind | None
) -> None:
    error = make_error()

    assert failure_kind(error) is kind
    assert is_persistent_quota_depleted_error(error) is (kind is ACCOUNT)
    assert is_quota_or_rate_limit_error(error) is (kind in (ACCOUNT, RATE))
    assert is_retryable_search_error(error) is (kind is TRANSIENT)


def test_the_builder_states_the_kind_once_and_writes_no_class_name_as_a_code() -> None:
    context = build_search_error_context(
        SearchHTTPError("tavily", 429, ""), query="weather", provider="tavily", attempt_index=2
    )

    assert (context.kind, context.status_code, context.error_code, context.retryable) == (RATE, 429, None, False)
    assert context.metadata == {"provider": "tavily", "attempt_index": "2"}


def test_a_transient_failure_is_recorded_as_retryable() -> None:
    context = build_search_error_context(TimeoutError(), query="q", provider="tavily", attempt_index=0)

    assert (context.kind, context.retryable) == (TRANSIENT, True)


def test_the_kind_an_adapter_declares_wins_over_the_words_of_the_failure() -> None:
    context = build_search_error_context(
        Exception("upstream timeout"), query="q", provider="volcengine_doubao", attempt_index=0, kind=ACCOUNT
    )

    assert (context.kind, context.retryable) == (ACCOUNT, False)


def test_a_declared_final_failure_keeps_that_statement_through_the_wrap() -> None:
    own = ErrorContext(status_code=502, error_code="target_unreachable", declared_final=True, kind=None)

    wrapped = build_search_error_context(
        SearchAPIError("keenable search failed: HTTP 502", own),
        query="q",
        provider="keenable",
        attempt_index=0,
    )

    assert (wrapped.kind, wrapped.declared_final, wrapped.retryable) == (None, True, False)
    assert failure_kind(SearchAPIError("keenable search failed: HTTP 502", wrapped)) is None


def test_a_declared_final_403_is_not_read_as_a_rejected_credential() -> None:
    context = ErrorContext(status_code=403, error_code="target_blocked", declared_final=True, kind=None)
    error = SearchAPIError("keenable search failed: HTTP 403", context)

    assert failure_kind(error) is None
    assert not is_config_or_auth_context(context)
    assert not is_retryable_search_error(error)


def test_an_undeclared_403_context_is_still_a_rejected_credential() -> None:
    context = ErrorContext(status_code=403, error_code="FORBIDDEN")

    assert failure_kind(SearchAPIError("forbidden", context)) is CONFIG
    assert is_config_or_auth_context(context)


def test_a_search_api_error_an_adapter_raised_keeps_its_whole_context_through_the_wrap() -> None:
    own = ErrorContext(
        query="adapter's query",
        status_code=200,
        error_code="10406",
        response_body="API Error [10406]: out of quota",
        kind=ACCOUNT,
        metadata={"phase": "adapter"},
    )

    wrapped = build_search_error_context(
        SearchAPIError("Volcengine search API error [10406]", own),
        query="q",
        provider="volcengine_doubao",
        attempt_index=1,
    )

    assert (wrapped.query, wrapped.status_code, wrapped.error_code) == ("q", 200, "10406")
    assert (wrapped.response_body, wrapped.kind, wrapped.retryable) == (
        "API Error [10406]: out of quota",
        ACCOUNT,
        False,
    )
    assert wrapped.metadata == {"phase": "adapter", "provider": "volcengine_doubao", "attempt_index": "1"}
    assert own.query == "adapter's query"
    assert own.metadata == {"phase": "adapter"}


def test_the_kind_is_part_of_the_package_surface() -> None:
    import myrm_agent_harness.toolkits.web_search as web_search

    assert web_search.SearchFailureKind is SearchFailureKind
    assert "SearchFailureKind" in web_search.__all__
