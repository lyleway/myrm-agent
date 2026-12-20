"""A search that failed for a reason no retry can fix says so in the context of the error it ends with.

A missing key, a rejected key (401) and a refused key (403) end every search of the run, and whoever stops the run's
remaining searches reads that from the aggregate error the engine raises. The aggregate comes in three shapes: one
provider, a chain of providers, a batch of queries. A mixed outcome is no verdict: a hop that could still answer keeps
the chain's verdict open, while the queries of a batch share one credential, so one rejected query decides them all.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import AbstractContextManager
from unittest.mock import AsyncMock, patch

import pytest

from myrm_agent_harness.toolkits.web_search.coalescing.search_coalescing import reset_search_coalescing_state_for_tests
from myrm_agent_harness.toolkits.web_search.core.error_handling import (
    is_config_or_auth_context,
    is_config_or_auth_failure,
)
from myrm_agent_harness.toolkits.web_search.core.exceptions import (
    AllQueriesFailedError,
    ErrorContext,
    SearchAPIError,
    SearchConfigError,
    SearchFailureKind,
)
from myrm_agent_harness.toolkits.web_search.providers.chain import default_quota_tracker, quota_tracker_key
from myrm_agent_harness.toolkits.web_search.providers.search_service_factory import SearchService
from myrm_agent_harness.toolkits.web_search.providers.web_searcher import WebSearcher

from ._fakes import PROVIDER_SLUGS, SEARCH_SHAPES, FakeProviderHTTPError, shaped_searcher


@pytest.fixture(autouse=True)
def _clean_process_state() -> Iterator[None]:
    """The coalescing cache and the quota tracker are process-wide: no test inherits a sibling's cooldown."""
    reset_search_coalescing_state_for_tests()
    default_quota_tracker.reset_all()
    yield
    default_quota_tracker.reset_all()


def _providers_failing_with(behaviours: Mapping[str, object]) -> AbstractContextManager[object]:
    """Give every provider a client whose search raises what is filed under its slug: an error or an async callable."""

    async def get_service(instance: WebSearcher, bypass_gateway: bool = False) -> SearchService:
        service = AsyncMock()
        service.search.side_effect = behaviours[instance.config.search_service]
        return service

    return patch.object(WebSearcher, "_get_search_service", get_service)


async def _failure(searcher: WebSearcher, *queries: str) -> AllQueriesFailedError:
    with pytest.raises(AllQueriesFailedError) as raised:
        await searcher.multi_query_parallel_search(list(queries) or ["q"], 3)
    return raised.value


MISSING_KEY = SearchConfigError("search requires API key configuration", config_key="api_key")
TIMEOUT = TimeoutError("Request timed out")


def _denied(status: int) -> FakeProviderHTTPError:
    return FakeProviderHTTPError("denied", status_code=status)


class TestContextPredicate:
    @pytest.mark.parametrize(
        ("context", "expected"),
        [
            (ErrorContext(status_code=401), True),
            (ErrorContext(status_code=403), True),
            (ErrorContext(kind=SearchFailureKind.CONFIG_OR_AUTH), True),
            (ErrorContext(status_code=500), False),
            (ErrorContext(status_code=429, retryable=True), False),
            (ErrorContext(kind=SearchFailureKind.TRANSIENT, retryable=True), False),
            (ErrorContext(kind=SearchFailureKind.ACCOUNT_STATE), False),
            (ErrorContext(), False),
            (None, False),
        ],
        ids=["401", "403", "config_error", "500", "429", "timeout", "account_state", "empty", "none"],
    )
    def test_only_a_rejected_credential_or_a_configuration_error_is_one_no_retry_fixes(
        self, context: ErrorContext | None, expected: bool
    ) -> None:
        assert is_config_or_auth_context(context) is expected


class TestFailurePredicate:
    """The verdict on an error itself, which the settings probe and the tool-error classifier both read."""

    @pytest.mark.parametrize(
        ("error", "expected"),
        [
            (MISSING_KEY, True),
            (SearchConfigError.key_rejected("brave"), True),
            (SearchAPIError("denied", ErrorContext(status_code=401)), True),
            (SearchAPIError("denied", ErrorContext(status_code=403)), True),
            (SearchAPIError("wrapped", ErrorContext(kind=SearchFailureKind.CONFIG_OR_AUTH)), True),
            (AllQueriesFailedError("all failed", [("q", "401")], primary_context=ErrorContext(status_code=401)), True),
            (SearchAPIError("down", ErrorContext(status_code=500)), False),
            (SearchAPIError("slow down", ErrorContext(status_code=429, retryable=True)), False),
            (AllQueriesFailedError("all failed", [("q", "timeout")]), False),
            (TIMEOUT, False),
            (ValueError("boom"), False),
            (_denied(403), False),
        ],
        ids=[
            "missing_key",
            "key_the_adapter_recognised",
            "http_401",
            "http_403",
            "wrapped_configuration_error",
            "every_query_refused",
            "provider_outage",
            "rate_limited",
            "every_query_timed_out",
            "plain_timeout",
            "unrelated_error",
            "foreign_error_carrying_a_403",
        ],
    )
    def test_only_a_failure_the_owner_of_the_configuration_can_fix_is_one(
        self, error: BaseException, expected: bool
    ) -> None:
        assert is_config_or_auth_failure(error) is expected

    def test_the_server_reads_it_from_the_package_surface(self) -> None:
        import myrm_agent_harness.toolkits.web_search as web_search

        assert web_search.is_config_or_auth_failure is is_config_or_auth_failure
        assert "is_config_or_auth_failure" in web_search.__all__


class TestAggregateShapes:
    @SEARCH_SHAPES
    async def test_a_missing_key_ends_the_aggregate_as_a_configuration_failure(self, hops: int, chained: bool) -> None:
        error = await _failure(shaped_searcher(hops, chained=chained, key=None))

        assert error.primary_context is not None
        assert error.primary_context.kind is SearchFailureKind.CONFIG_OR_AUTH
        assert is_config_or_auth_context(error.primary_context)

    @SEARCH_SHAPES
    @pytest.mark.parametrize("status", [401, 403])
    async def test_a_rejected_key_ends_the_aggregate_with_its_status(
        self, hops: int, chained: bool, status: int
    ) -> None:
        with _providers_failing_with({slug: _denied(status) for slug in PROVIDER_SLUGS}):
            error = await _failure(shaped_searcher(hops, chained=chained, key="key"))

        assert error.primary_context is not None
        assert error.primary_context.status_code == status
        assert is_config_or_auth_context(error.primary_context)

    @SEARCH_SHAPES
    async def test_an_outage_ends_the_aggregate_without_a_verdict(self, hops: int, chained: bool) -> None:
        with _providers_failing_with({slug: TIMEOUT for slug in PROVIDER_SLUGS}):
            error = await _failure(shaped_searcher(hops, chained=chained, key="key"))

        assert not is_config_or_auth_context(error.primary_context)


class TestChainVerdict:
    async def test_a_chain_whose_every_hop_was_turned_away_ends_with_the_last_hops_context(self) -> None:
        with _providers_failing_with({"tavily": MISSING_KEY, "exa_ai": _denied(401)}):
            error = await _failure(shaped_searcher(2, chained=True, key="key"))

        assert error.primary_context is not None
        assert error.primary_context.status_code == 401

    async def test_a_benched_hop_keeps_the_verdict_open(self) -> None:
        """The hop that is not tried may still answer once its cooldown ends, so the other's rejection settles nothing."""
        searcher = shaped_searcher(2, chained=True, key="key")
        chain = searcher.config.provider_chain
        assert chain is not None
        benched, tried = chain
        default_quota_tracker.mark_depleted(quota_tracker_key(benched), reason="quota exhausted")

        with _providers_failing_with({tried.search_service: _denied(401)}):
            error = await _failure(searcher)

        assert error.primary_context is None

    @pytest.mark.parametrize(
        "errors",
        [
            {"tavily": TIMEOUT, "exa_ai": MISSING_KEY},
            {"tavily": MISSING_KEY, "exa_ai": TIMEOUT},
            {"tavily": _denied(401), "exa_ai": TIMEOUT},
            {"tavily": TIMEOUT, "exa_ai": _denied(403)},
        ],
        ids=["timeout_then_missing_key", "missing_key_then_timeout", "401_then_timeout", "timeout_then_403"],
    )
    async def test_a_hop_that_could_still_answer_keeps_the_verdict_open(self, errors: Mapping[str, object]) -> None:
        with _providers_failing_with(errors):
            error = await _failure(shaped_searcher(2, chained=True, key="key"))

        assert error.primary_context is not None
        assert error.primary_context.kind is SearchFailureKind.TRANSIENT
        assert error.primary_context.retryable
        assert not is_config_or_auth_context(error.primary_context)


class TestBatchVerdict:
    async def test_one_rejected_query_decides_a_batch_that_shares_the_credential(self) -> None:
        async def serve(query: str, num_results: int = 5, **_: object) -> None:
            raise TIMEOUT if query == "slow" else _denied(401)

        with _providers_failing_with({"tavily": serve}):
            error = await _failure(shaped_searcher(1, chained=False, key="key"), "slow", "denied")

        assert error.primary_context is not None
        assert error.primary_context.status_code == 401

    async def test_a_batch_of_outages_ends_without_a_verdict(self) -> None:
        with _providers_failing_with({"tavily": TIMEOUT}):
            error = await _failure(shaped_searcher(1, chained=False, key="key"), "first", "second")

        assert not is_config_or_auth_context(error.primary_context)
