"""The peak of the memory a call allocates, for tests that hold a reader to a size it was told."""

from __future__ import annotations

import tracemalloc
from collections.abc import Callable


def peak_allocation[T](call: Callable[[], T]) -> tuple[T, int]:
    """Run ``call`` and return its result with the highest number of bytes it held at once (Python allocations only)."""
    tracemalloc.start()
    try:
        result = call()
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return result, peak
