"""A search that failed for a reason no retry can fix says so in the context of the error it ends with.

A missing key, a rejected key (401) and a refused key (403) end every search of the run, and whoever stops the run's
remaining searches reads that from the aggregate error the engine raises. The aggregate comes in three shapes: one
provider, a chain of providers, a batch of queries. A mixed outcome is no verdict: a hop that could still answer keeps
the chain's verdict open, while the queries of a batch share one credential, so one rejected query decides them all.
"""

from __future__ import annotations

from collections.abc import Mapping
from unittest.mock import AsyncMock, patch

import pytest

from myrm_agent_harness.toolkits.web_search.coalescing.search_coalescing import reset_search_coalescing_state_for_tests
from myrm_agent_harness.toolkits.web_search.core.error_handling import is_config_or_auth_context
from myrm_agent_harness.toolkits.web_search.core.exceptions import (
    AllQueriesFailedError,
    ErrorContext,
    SearchConfigError,
)
from myrm_agent_harness.toolkits.web_search.providers.chain import default_quota_tracker, quota_tracker_key
from myrm_agent_harness.toolkits.web_search.providers.search_service_factory import SearchService
from myrm_agent_harness.toolkits.web_search.providers.web_searcher import WebSearcher

from ._fakes import PROVIDER_SLUGS, SEARCH_SHAPES, FakeProviderHTTPError, shaped_searcher


@pytest.fixture(autouse=True)
def _clean_process_state():
    """The coalescing cache and the quota tracker are process-wide: no test inherits a sibling's cooldown."""
    reset_search_coalescing_state_for_tests()
    default_quota_tracker.reset_all()
    yield
    default_quota_tracker.reset_all()


def _providers_failing_with(behaviours: Mapping[str, object]):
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
            (ErrorContext(error_code=SearchConfigError.__name__), True),
            (ErrorContext(status_code=500), False),
            (ErrorContext(status_code=429, retryable=True), False),
            (ErrorContext(error_code="TimeoutError", retryable=True), False),
            (ErrorContext(), False),
            (None, False),
        ],
        ids=["401", "403", "config_error", "500", "429", "timeout", "empty", "none"],
    )
    def test_only_a_rejected_credential_or_a_configuration_error_is_one_no_retry_fixes(
        self, context: ErrorContext | None, expected: bool
    ) -> None:
        assert is_config_or_auth_context(context) is expected


class TestAggregateShapes:
    @SEARCH_SHAPES
    async def test_a_missing_key_ends_the_aggregate_as_a_configuration_failure(self, hops: int, chained: bool) -> None:
        error = await _failure(shaped_searcher(hops, chained=chained, key=None))

        assert error.primary_context is not None
        assert error.primary_context.error_code == SearchConfigError.__name__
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
        benched, tried = searcher.config.provider_chain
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
        assert error.primary_context.error_code == "TimeoutError"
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
