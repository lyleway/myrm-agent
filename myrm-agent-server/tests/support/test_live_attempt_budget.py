"""Unit tests: a LIVE Chrome E2E retries an inconclusive model turn only when the retry ends inside the test's budget."""

from __future__ import annotations

from tests.support.live_attempt_budget import PAGE_OPEN_SECONDS, TURN_MARGIN, another_attempt_fits

_BUDGET = 540.0


def test_a_slow_cold_first_attempt_with_a_short_turn_leaves_room_for_another() -> None:
    # The first attempt spent most of its time on the page's cold compile; the turn itself took thirty seconds.
    assert another_attempt_fits(270.0, 30.0, budget_seconds=_BUDGET)


def test_a_turn_that_used_most_of_the_budget_leaves_no_room() -> None:
    assert not another_attempt_fits(300.0, 200.0, budget_seconds=_BUDGET)


def test_an_attempt_ending_exactly_at_the_budget_still_fits() -> None:
    last_turn = 40.0
    elapsed = _BUDGET - PAGE_OPEN_SECONDS - TURN_MARGIN * last_turn

    assert another_attempt_fits(elapsed, last_turn, budget_seconds=_BUDGET)
    assert not another_attempt_fits(elapsed + 1.0, last_turn, budget_seconds=_BUDGET)


def test_the_longer_the_last_turn_the_less_time_must_have_passed() -> None:
    assert another_attempt_fits(200.0, 60.0, budget_seconds=_BUDGET)
    assert not another_attempt_fits(200.0, 200.0, budget_seconds=_BUDGET)
