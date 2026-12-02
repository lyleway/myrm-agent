"""Run a call that may block for good and fail the test instead of hanging the suite.

[INPUT]
- (stdlib: threading)

[OUTPUT]
- within_deadline(call, seconds, blocked): the value ``call`` returns, the exception it raises, or a failed assertion
  saying ``blocked`` when it has not returned after ``seconds``

[POS]
Shared by the tests that pin "this never waits": opening a pipe waits for its writer, so a regression there would stop
the whole run rather than fail one test. The call runs on a daemon thread, because a thread stuck in a system call
cannot be stopped; left behind, it does not keep the test process from ending.
"""

from __future__ import annotations

import threading
from collections.abc import Callable


def within_deadline[T](call: Callable[[], T], seconds: float = 5.0, blocked: str = "the call did not return") -> T:
    outcome: list[T] = []
    failure: list[BaseException] = []

    def run() -> None:
        try:
            outcome.append(call())
        except BaseException as error:  # handed to the caller below, not lost with the thread
            failure.append(error)

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(seconds)
    assert not worker.is_alive(), blocked
    if failure:
        raise failure[0]
    return outcome[0]
