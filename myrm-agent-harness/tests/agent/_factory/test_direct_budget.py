"""The schema budget all external services share, and the order in which they lose their place in it."""

from __future__ import annotations

import itertools
import random

import pytest

from myrm_agent_harness.agent._factory.direct_budget import (
    AGGREGATE_DIRECT_TOKEN_BUDGET,
    SMALL_CONTEXT_WINDOW_TOKENS,
    demote_over_budget,
    direct_budget,
)


class TestDirectBudget:
    def test_the_standard_pool_is_fifteen_thousand_tokens(self):
        assert AGGREGATE_DIRECT_TOKEN_BUDGET == 15_000

    def test_an_unknown_window_gets_the_standard_pool(self):
        assert direct_budget(None, scripts_available=True) == AGGREGATE_DIRECT_TOKEN_BUDGET

    @pytest.mark.parametrize("window", [1, 8_192, 16_000, SMALL_CONTEXT_WINDOW_TOKENS])
    def test_a_known_small_window_gets_no_direct_service_when_scripts_can_run(self, window: int):
        assert direct_budget(window, scripts_available=True) == 0

    @pytest.mark.parametrize("window", [SMALL_CONTEXT_WINDOW_TOKENS + 1, 64_000, 128_000, 1_000_000])
    def test_a_window_above_the_small_one_gets_the_standard_pool(self, window: int):
        assert direct_budget(window, scripts_available=True) == AGGREGATE_DIRECT_TOKEN_BUDGET

    @pytest.mark.parametrize("window", [None, 8_192, SMALL_CONTEXT_WINDOW_TOKENS, 128_000])
    def test_without_scripts_every_window_gets_the_standard_pool(self, window: int | None):
        """A service moved off the tools could not be reached at all, so nothing is moved for the window's sake."""
        assert direct_budget(window, scripts_available=False) == AGGREGATE_DIRECT_TOKEN_BUDGET

    def test_the_64k_window_ollama_is_given_is_not_a_small_one(self):
        assert SMALL_CONTEXT_WINDOW_TOKENS == 32_768
        assert direct_budget(64_000, scripts_available=True) > 0


class TestDemoteOverBudget:
    def test_nothing_is_demoted_while_the_services_fit(self):
        assert demote_over_budget([5_000, 5_000, 5_000], 15_000) == set()
        assert demote_over_budget([], 15_000) == set()

    def test_the_largest_goes_first_until_the_rest_fit(self):
        assert demote_over_budget([6_000, 9_000, 5_000], 15_000) == {1}
        assert demote_over_budget([9_000, 10_000, 8_000], 15_000) == {0, 1}

    def test_a_service_that_alone_exceeds_the_budget_is_demoted(self):
        assert demote_over_budget([15_001], 15_000) == {0}

    def test_a_service_that_fills_the_budget_exactly_stays(self):
        assert demote_over_budget([15_000], 15_000) == set()

    def test_of_two_services_that_cost_the_same_the_earlier_goes_first(self):
        assert demote_over_budget([8_000, 8_000], 15_000) == {0}

    def test_a_budget_of_zero_demotes_every_service_that_costs_anything(self):
        assert demote_over_budget([1, 5_000, 2], 0) == {0, 1, 2}
        assert demote_over_budget([0, 0], 0) == set()

    def test_the_same_total_routes_alike_however_it_is_split(self):
        """Fitting the pool never depends on how a provider divides its tools across servers."""
        for split in ([14_000], [7_000, 7_000], [5_000, 5_000, 4_000], [1_000] * 14):
            assert demote_over_budget(split, 15_000) == set()
        for split in ([16_000], [8_000, 8_000], [6_000, 5_000, 5_000], [1_000] * 16):
            demoted = demote_over_budget(split, 15_000)
            assert demoted
            assert sum(size for position, size in enumerate(split) if position not in demoted) <= 15_000

    def test_the_order_of_the_services_does_not_decide_which_go(self):
        sizes = {"a": 4_000, "b": 9_000, "c": 5_000, "d": 6_000}
        outcomes = set()
        for names in itertools.permutations(sizes):
            demoted = demote_over_budget([sizes[name] for name in names], 15_000)
            outcomes.add(frozenset(names[position] for position in demoted))
        assert outcomes == {frozenset({"b"})}

    def test_a_service_sent_to_scripts_stays_there_when_it_grows_and_one_kept_stays_when_it_shrinks(self):
        """Own size moves a service across the line in one direction only: no flip-flop around the boundary."""
        generator = random.Random(7)
        for _ in range(400):
            sizes = [generator.randint(0, 9_000) for _ in range(generator.randint(1, 6))]
            demoted = demote_over_budget(sizes, 15_000)
            position = generator.randrange(len(sizes))
            changed = list(sizes)
            if position in demoted:
                changed[position] += generator.randint(0, 5_000)
                assert position in demote_over_budget(changed, 15_000), (sizes, changed, position)
            else:
                changed[position] = generator.randint(0, sizes[position])
                assert position not in demote_over_budget(changed, 15_000), (sizes, changed, position)
