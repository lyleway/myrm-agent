"""When a LIVE E2E that starts over after an inconclusive model turn gives up on a turn, and whether it can afford one more attempt.

[INPUT]
- seconds the test has run, seconds its last attempt spent on the turn itself, the budget the test must finish within
- the number of delegations a model made so far, the number it was asked for, and the clock

[OUTPUT]
- another_attempt_fits(): whether one more attempt is expected to end inside the budget
- FanOutWatch: whether the model's delegations stopped arriving short of the number asked for

[POS]
Shared by the LIVE E2E nodes that send one real-model turn per attempt and try again when the model did not do what the node needs
(tests/e2e/test_stop_exclusive_batch_chrome_e2e.py, tests/e2e/test_parallel_delegation_queue_live_chrome_e2e.py,
tests/e2e/test_delegation_queue_panel_chrome_e2e.py, tests/api/agent/test_stop_delegation_queue_live_e2e.py).
"""

from __future__ import annotations

from dataclasses import dataclass, field

# What a later attempt spends opening its chat page: the first attempt pays the page's cold compile, the later ones find the routes
# compiled, so the time the first attempt took says nothing about them.
PAGE_OPEN_SECONDS = 90.0
# A later turn may run longer than the last one did.
TURN_MARGIN = 1.5


def another_attempt_fits(elapsed_seconds: float, last_turn_seconds: float, *, budget_seconds: float) -> bool:
    """Whether an attempt like the last one, opening its page and with a margin on its turn, ends inside ``budget_seconds``."""
    return elapsed_seconds + PAGE_OPEN_SECONDS + TURN_MARGIN * last_turn_seconds <= budget_seconds


@dataclass
class FanOutWatch:
    """Whether a model's delegations stopped arriving short of the number it was asked for.

    A model asked for many delegations makes them together, in one message, so the count a page or a stream shows reaches the number
    asked for within seconds. A count that has stood short of it for ``stall_sec`` is final: the model made fewer calls than asked,
    and waiting on for the workers it never asked for only holds up the next attempt.
    """

    expected: int
    stall_sec: float
    _seen: int = field(default=0, init=False)
    _since: float | None = field(default=None, init=False)

    def stalled(self, calls: int, now: float) -> bool:
        """Whether ``calls``, counted at the monotonic time ``now``, has stood between none and ``expected`` for ``stall_sec``."""
        if self._since is None or calls != self._seen:
            self._seen, self._since = calls, now
        return 0 < calls < self.expected and now - self._since >= self.stall_sec
