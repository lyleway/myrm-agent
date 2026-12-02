"""Unit tests for ``tests.support.deadline``.

[INPUT]
- tests.support.deadline::within_deadline (POS: runs a call that may block for good on a daemon thread and fails the test when it has not returned in time)

[OUTPUT]
- test_a_call_that_returns_hands_its_value_back: the value of the call
- test_a_call_that_raises_hands_its_exception_to_the_caller: the same exception object, also one that is not an ``Exception``, raised on the calling thread
- test_a_call_that_does_not_return_fails_with_the_given_message: an ``AssertionError`` that says why, raised while the call is still blocked
- test_the_call_runs_on_a_daemon_thread: a call stuck in a system call cannot keep the test process from ending

[POS]
The helper stands between a regression that makes a call block for good and a suite that hangs until the runner's
timeout kills it. What it does when the call blocks is pinned here; the tests that use it only ever see a call return.
"""

from __future__ import annotations

import threading

import pytest

from tests.support.deadline import within_deadline

_DEADLINE_S = 0.05
# The blocked call ends by itself after this long, so a helper that waited for the call would fail the test after it
# instead of hanging the run.
_BLOCKED_FOR_S = 10.0


def test_a_call_that_returns_hands_its_value_back() -> None:
    assert within_deadline(lambda: 42) == 42


@pytest.mark.parametrize(
    "error", [ValueError("raised on the worker thread"), SystemExit(3)], ids=["exception", "base-exception"]
)
def test_a_call_that_raises_hands_its_exception_to_the_caller(error: BaseException) -> None:
    def fail() -> None:
        raise error

    with pytest.raises(type(error)) as raised:
        within_deadline(fail)

    assert raised.value is error


def test_a_call_that_does_not_return_fails_with_the_given_message() -> None:
    release = threading.Event()
    try:
        with pytest.raises(AssertionError, match="stuck on purpose"):
            within_deadline(lambda: release.wait(_BLOCKED_FOR_S), _DEADLINE_S, "stuck on purpose")
    finally:
        release.set()  # the worker thread ends now instead of at the end of the wait


def test_the_call_runs_on_a_daemon_thread() -> None:
    seen: list[threading.Thread] = []

    within_deadline(lambda: seen.append(threading.current_thread()))

    assert seen[0] is not threading.current_thread()
    assert seen[0].daemon
