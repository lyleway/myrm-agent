"""Unit tests: how the chat page's runs are read after a Stop (no browser; the page answers with scripted readings)."""

from __future__ import annotations

import time
from types import SimpleNamespace
from typing import cast

import pytest

from tests.support import chrome_run_settle as settle
from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage

_PAGE = cast(McpPage, object())


def _raw_run(
    *,
    status: str | None = "cancelled",
    steps: tuple[str, ...] = ("analyzing_query", "agent_cancelled"),
    running: int = 0,
    animations: tuple[str, ...] = (),
    notice: bool = True,
) -> dict[str, object]:
    return {
        "messageId": "m-1",
        "completionStatus": status,
        "stepKeys": list(steps),
        "runningSteps": running,
        "rowPresent": True,
        "reasoningOnly": True,
        "endlessAnimations": list(animations),
        "stopNoticeShown": notice,
    }


def _raw_page(run: dict[str, object], *, page_ms: int = 1000) -> dict[str, object]:
    return {"ready": True, "pageMs": page_ms, "loading": False, "reducedMotion": False, "runs": [run]}


_SETTLED = _raw_page(_raw_run())
_WITHOUT_CANCELLED_STEP = _raw_page(_raw_run(steps=("analyzing_query",)), page_ms=1900)
_MOVING = _raw_page(_raw_run(status=None, steps=("analyzing_query",), animations=("pulse<svg>",), notice=False))
_SPINNING = _raw_page(_raw_run(animations=("spin<svg>",)))
_MOTION_AT = {
    "visibility": "visible",
    "animations": ["spin<svg>"],
    "animateClassed": [{"tag": "svg", "classes": "animate-spin", "answer": "m-1"}],
}


class _Page:
    """Answers each reading with the next scripted one, and the last one for good once the script is used up."""

    def __init__(self, *readings: dict[str, object]) -> None:
        self._readings = readings
        self.reads = 0
        self.motion_reads = 0

    def evaluate(self, page: object, expression: str, *, timeout_sec: float) -> dict[str, object]:
        if "visibilityState" in expression:  # the question of where the page's motion is, not a reading of the runs
            self.motion_reads += 1
            return _MOTION_AT
        reading = self._readings[min(self.reads, len(self._readings) - 1)]
        self.reads += 1
        return reading

    @property
    def client(self) -> ChromeMcpClient:
        return cast(ChromeMcpClient, self)


@pytest.fixture(autouse=True)
def _quick_readings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settle, "heartbeat_once", lambda: None)
    monkeypatch.setattr(settle, "SETTLE_SECONDS", 0.3)
    monkeypatch.setattr(settle, "AT_REST_DELAY_SECONDS", 0.2)
    monkeypatch.setattr(settle, "_SAMPLE_SECONDS", 0.01)


def _stopped(*readings: dict[str, object]) -> settle.StoppedRun:
    return settle.read_stopped_run(_Page(*readings).client, _PAGE, pressed_at=time.monotonic())


def test_a_run_reads_as_stopped_with_its_status_one_cancelled_step_and_the_notice_and_no_step_running() -> None:
    run = settle.read_page(_Page(_SETTLED).client, _PAGE).runs[0]

    assert run.marked_cancelled
    assert run.settled


@pytest.mark.parametrize(
    "run",
    [
        _raw_run(status="complete"),
        _raw_run(steps=("analyzing_query",)),
        _raw_run(steps=("agent_cancelled", "agent_cancelled")),
        _raw_run(notice=False),
        _raw_run(running=1),
    ],
    ids=["other-status", "no-cancelled-step", "two-cancelled-steps", "no-notice", "step-running"],
)
def test_a_run_missing_any_part_of_the_stopped_state_is_not_marked_cancelled(run: dict[str, object]) -> None:
    reading = settle.read_page(_Page(_raw_page(run)).client, _PAGE).runs[0]

    assert not reading.marked_cancelled
    assert not reading.settled


def test_a_stopped_run_that_still_moves_is_marked_cancelled_but_not_settled() -> None:
    reading = settle.read_page(_Page(_raw_page(_raw_run(animations=("pulse<svg>",)))).client, _PAGE).runs[0]

    assert reading.marked_cancelled
    assert not reading.settled


def test_a_state_that_lasts_a_moment_is_kept_with_its_time_and_the_page_clock() -> None:
    stopped = _stopped(_SETTLED, _SETTLED, _WITHOUT_CANCELLED_STEP)

    assert len(stopped.changes) == 2
    assert "steps=['analyzing_query', 'agent_cancelled']" in stopped.changes[0]
    assert "(page 1000ms)" in stopped.changes[0]
    assert "steps=['analyzing_query']" in stopped.changes[1]
    assert "(page 1900ms)" in stopped.changes[1]
    assert stopped.run.step_keys == ("analyzing_query",)


def test_a_page_that_starts_loading_again_after_stop_shows_in_the_changes() -> None:
    reloading = {**_SETTLED, "loading": True}

    stopped = _stopped(_SETTLED, reloading, _SETTLED)

    assert [("loading=True" in change) for change in stopped.changes] == [False, True, False]


def test_the_claim_of_a_lost_cancelled_step_says_how_the_run_changed() -> None:
    stopped = _stopped(_SETTLED, _WITHOUT_CANCELLED_STEP)

    claims = settle.stopped_run_claims(stopped)

    assert len(claims) == 1
    assert claims[0].startswith("A1. the stopped run is not marked cancelled")
    assert "changes after Stop:" in claims[0]
    assert "steps=['analyzing_query', 'agent_cancelled']" in claims[0]


def test_a_run_that_settles_and_stays_at_rest_breaks_no_claim() -> None:
    stopped = _stopped(_MOVING, _MOVING, _SETTLED)

    assert settle.stopped_run_claims(stopped) == []
    assert 0.0 < stopped.settled_after < settle.SETTLE_SECONDS
    assert len(stopped.changes) == 2
    assert "moves=['pulse<svg>']" in stopped.changes[0]


def test_a_run_that_never_settles_is_read_after_the_whole_wait_and_claims_that_it_moves() -> None:
    stopped = _stopped(_raw_page(_raw_run(animations=("pulse<svg>",))))

    claims = settle.stopped_run_claims(stopped)

    assert stopped.settled_after >= settle.SETTLE_SECONDS
    assert [claim[:2] for claim in claims] == ["A2"]
    assert "moves=['pulse<svg>']" in claims[0]


def test_the_run_in_flight_is_the_control_of_the_at_rest_claims() -> None:
    moving = settle.read_page(_Page(_MOVING).client, _PAGE)
    at_rest = settle.read_page(_Page(_SETTLED).client, _PAGE)

    assert moving.newest_run_moves
    assert settle.motion_claims("P1", moving) == []
    claims = settle.motion_claims("P1", at_rest, where="no animation on the page")
    assert len(claims) == 1
    assert claims[0].startswith("P1. the run in flight shows no motion")
    assert claims[0].endswith("no animation on the page")


def test_a_page_without_any_answer_has_no_run_in_motion() -> None:
    empty = settle.read_page(
        _Page({"ready": True, "pageMs": 5, "loading": False, "reducedMotion": True, "runs": []}).client, _PAGE
    )

    assert not empty.newest_run_moves
    assert "reduced_motion=True" in settle.motion_claims("P1", empty)[0]


def test_a_page_that_attached_to_nothing_after_stop_breaks_no_claim() -> None:
    assert settle.reattach_claims([]) == []


def test_every_attach_the_page_made_after_stop_is_named_in_the_claim() -> None:
    claims = settle.reattach_claims(["65317ms remoteFetch < attachForHitlRecovery < sendMessage"])

    assert len(claims) == 1
    assert claims[0].startswith("A3. the page attached to the run it had just stopped")
    assert "attachForHitlRecovery" in claims[0]


def test_a_page_whose_spy_is_gone_cannot_show_that_it_did_not_attach() -> None:
    claims = settle.reattach_claims("the spy is gone: the document was replaced")

    assert [claim[:2] for claim in claims] == ["A3"]
    assert "the spy is gone" in claims[0]


def test_where_the_page_moved_is_kept_once_the_first_time_the_stopped_run_moves() -> None:
    page = _Page(_SPINNING, _SPINNING, _SPINNING, _SETTLED)

    stopped = settle.read_stopped_run(page.client, _PAGE, pressed_at=time.monotonic())

    assert "animate-spin" in stopped.motion_where
    assert "motion after Stop first seen at:" in stopped.summary
    assert page.motion_reads == 1


def test_a_run_that_never_moved_after_stop_keeps_no_motion_location() -> None:
    stopped = _stopped(_SETTLED)

    assert stopped.motion_where == ""
    assert "motion after Stop" not in stopped.summary


class _Clock:
    """A clock that only moves when the polling helpers sleep, so waiting costs no real time."""

    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> _Clock:
    fake = _Clock()
    monkeypatch.setattr(settle, "time", SimpleNamespace(monotonic=fake.monotonic, sleep=fake.sleep))
    return fake


def test_wait_until_returns_as_soon_as_the_condition_holds(clock: _Clock) -> None:
    settle.wait_until(lambda: clock.now >= 1.0, what="the answer settles", timeout_sec=30.0)

    assert clock.now == 1.0


def test_wait_until_fails_naming_what_it_waited_for_once_the_timeout_has_passed(clock: _Clock) -> None:
    with pytest.raises(AssertionError, match="the answer settles: not reached within 3s"):
        settle.wait_until(lambda: False, what="the answer settles", timeout_sec=3.0)

    assert clock.now == 3.0


def test_wait_for_page_returns_the_first_reading_that_meets_the_condition(clock: _Clock) -> None:
    page = _Page(_MOVING, _MOVING, _SETTLED)

    reading = settle.wait_for_page(
        page.client, _PAGE, lambda read: read.runs[0].settled, what="the run settles", timeout_sec=30.0
    )

    assert reading.runs[0].settled
    assert page.reads == 3


def test_wait_for_page_keeps_reading_until_the_timeout_and_fails_with_the_last_reading(clock: _Clock) -> None:
    page = _Page(_MOVING)

    with pytest.raises(AssertionError, match=r"the run settles: not reached within 2s; last reading PageReading"):
        settle.wait_for_page(page.client, _PAGE, lambda read: read.runs[0].settled, what="the run settles", timeout_sec=2.0)

    assert page.reads == 5


def test_a_run_in_flight_that_shows_motion_breaks_no_claim(clock: _Clock) -> None:
    page = _Page(_SETTLED, _MOVING)

    assert settle.in_flight_motion_claims(page.client, _PAGE, "P1", timeout_sec=30.0) == []
    assert page.motion_reads == 0


def test_a_run_in_flight_that_never_moves_breaks_the_claim_and_says_where_the_page_moves(clock: _Clock) -> None:
    page = _Page(_SETTLED)

    claims = settle.in_flight_motion_claims(page.client, _PAGE, "P1", timeout_sec=2.0)

    assert len(claims) == 1
    assert claims[0].startswith("P1. the run in flight shows no motion")
    assert "animate-spin" in claims[0]
    assert page.motion_reads == 1
