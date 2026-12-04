"""Unit tests: a LIVE E2E retries an inconclusive model turn only when the retry ends inside the test's budget, and gives up on a turn
whose model stopped making delegations short of the number asked for."""

from __future__ import annotations

from tests.support.live_attempt_budget import PAGE_OPEN_SECONDS, TURN_MARGIN, FanOutWatch, another_attempt_fits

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


def test_a_count_that_stands_short_of_the_number_asked_for_is_given_up_once_the_stall_has_lasted() -> None:
    watch = FanOutWatch(expected=8, stall_sec=20.0)

    assert not watch.stalled(1, 100.0)
    assert not watch.stalled(1, 119.9)
    assert watch.stalled(1, 120.0)


def test_every_delegation_that_arrives_restarts_the_stall() -> None:
    watch = FanOutWatch(expected=8, stall_sec=20.0)

    assert not watch.stalled(1, 0.0)
    assert not watch.stalled(2, 15.0)
    assert not watch.stalled(2, 34.9)
    assert watch.stalled(2, 35.0)


def test_a_model_that_has_made_no_delegation_yet_is_never_given_up_on_by_the_stall() -> None:
    watch = FanOutWatch(expected=8, stall_sec=20.0)

    assert not watch.stalled(0, 0.0)
    assert not watch.stalled(0, 1000.0)


def test_the_number_asked_for_is_never_a_stall() -> None:
    watch = FanOutWatch(expected=8, stall_sec=20.0)

    assert not watch.stalled(8, 0.0)
    assert not watch.stalled(8, 1000.0)


def test_the_stall_counts_from_the_first_look_at_a_count_that_was_already_there() -> None:
    watch = FanOutWatch(expected=8, stall_sec=20.0)

    assert not watch.stalled(3, 500.0)
    assert not watch.stalled(3, 519.0)
    assert watch.stalled(3, 520.0)
