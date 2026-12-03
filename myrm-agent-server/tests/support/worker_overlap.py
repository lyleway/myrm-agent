"""How many of a chat's workers ran at the same time, read from the rows the server lists for them.

[INPUT]
- the rows of a chat's subagent list: ``completed_at`` (epoch seconds when the run ended) and ``duration_seconds`` (how long it ran)

[OUTPUT]
- peak_overlap(): the most workers whose runs overlapped

[POS]
Shared by the delegation LIVE E2E nodes that check the manager's concurrency slots
(tests/e2e/test_parallel_delegation_queue_live_chrome_e2e.py, tests/api/agent/test_stop_delegation_queue_live_e2e.py). The rows are the
manager's own record of each run, which starts when the worker holds a slot, so nothing else the chat asked a model for is in them.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

# The manager starts the next waiting worker the instant a slot frees, and a run's length is listed to the millisecond: a run can
# then look as if it began a fraction of a millisecond before the one it replaced ended. A real extra worker overlaps for seconds.
OVERLAP_TOLERANCE_SECONDS = 0.02


def peak_overlap(rows: Iterable[Mapping[str, object]], *, tolerance_sec: float = OVERLAP_TOLERANCE_SECONDS) -> int:
    """The most runs that overlapped; an overlap no longer than ``tolerance_sec`` is not counted.

    A row of a worker that has not ended carries no ``completed_at`` and is left out.
    """
    edges: list[tuple[float, int]] = []
    for row in rows:
        ended, ran = row.get("completed_at"), row.get("duration_seconds")
        if not isinstance(ended, int | float) or not isinstance(ran, int | float):
            continue
        edges.append((ended - ran, 1))
        # A run shorter than the tolerance still ends after it starts.
        edges.append((ended - min(tolerance_sec, ran / 2), -1))
    running = peak = 0
    # An end and a start at one instant: the end sorts first, so the two runs are not counted together.
    for _, change in sorted(edges):
        running += change
        peak = max(peak, running)
    return peak
