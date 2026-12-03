"""Whether a LIVE Chrome E2E that starts over after an inconclusive model turn can afford one more attempt.

[INPUT]
- seconds the test has run, seconds its last attempt spent on the turn itself, the budget the test must finish within

[OUTPUT]
- another_attempt_fits(): whether one more attempt is expected to end inside the budget

[POS]
Shared by the LIVE Chrome E2E nodes that send one real-model turn per attempt and try again when the model did not do what the
node needs (tests/e2e/test_stop_exclusive_batch_chrome_e2e.py, tests/e2e/test_parallel_delegation_queue_live_chrome_e2e.py).
"""

from __future__ import annotations

# What a later attempt spends opening its chat page: the first attempt pays the page's cold compile, the later ones find the routes
# compiled, so the time the first attempt took says nothing about them.
PAGE_OPEN_SECONDS = 90.0
# A later turn may run longer than the last one did.
TURN_MARGIN = 1.5


def another_attempt_fits(elapsed_seconds: float, last_turn_seconds: float, *, budget_seconds: float) -> bool:
    """Whether an attempt like the last one, opening its page and with a margin on its turn, ends inside ``budget_seconds``."""
    return elapsed_seconds + PAGE_OPEN_SECONDS + TURN_MARGIN * last_turn_seconds <= budget_seconds
