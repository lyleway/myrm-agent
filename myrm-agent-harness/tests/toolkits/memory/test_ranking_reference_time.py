"""A ranking pass judges every candidate against one instant, whatever the scheduler does between two candidates.

Memories written a millisecond apart differ in score only by how long ago each was created, so a pass that read the clock
once per candidate would let the time it took to reach a candidate decide its place: a pause of a few milliseconds in the
middle of the pass put older memories above newer ones, and the same search paged twice came back in two orders.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta, tzinfo

import pytest

from myrm_agent_harness.toolkits.memory import retriever as retriever_module
from myrm_agent_harness.toolkits.memory import signals
from myrm_agent_harness.toolkits.memory.config import RetrievalConfig
from myrm_agent_harness.toolkits.memory.retriever import MemoryRetriever
from myrm_agent_harness.toolkits.memory.strategies import gravity_decay
from myrm_agent_harness.toolkits.memory.types import MemorySearchResult, MemoryType, SemanticMemory

_WRITTEN_AT = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
_MILLISECOND = timedelta(milliseconds=1)
_COUNT = 40
_NEWEST_FIRST = [f"m{index:02d}" for index in reversed(range(_COUNT))]

Pipeline = Callable[[MemoryRetriever, list[MemorySearchResult]], list[MemorySearchResult]]


class _AnyDatetime(type):
    """Lets the stand-in clock stay the ``datetime`` of the module it replaces, which tests values with ``isinstance``."""

    def __instancecheck__(cls, instance: object) -> bool:
        return isinstance(instance, datetime)


class _TickingClock(datetime, metaclass=_AnyDatetime):
    """A ``datetime`` whose ``now`` is ten minutes after the memories were written and 5 ms later at every read."""

    reads = 0

    @classmethod
    def now(cls, tz: tzinfo | None = None) -> datetime:
        cls.reads += 1
        return _WRITTEN_AT + timedelta(minutes=10) + cls.reads * 5 * _MILLISECOND


def _candidates() -> list[MemorySearchResult]:
    """Memories one millisecond apart, listed the way a backend lists equal matches: oldest first."""
    return [
        MemorySearchResult(
            memory=SemanticMemory(
                id=f"m{index:02d}", content="typescript note", created_at=_WRITTEN_AT + index * _MILLISECOND
            ),
            score=1.0,
            memory_type=MemoryType.SEMANTIC,
        )
        for index in range(_COUNT)
    ]


def _rank(retriever: MemoryRetriever, results: list[MemorySearchResult]) -> list[MemorySearchResult]:
    return retriever.rank(results, limit=_COUNT)


def _fuse(retriever: MemoryRetriever, results: list[MemorySearchResult]) -> list[MemorySearchResult]:
    return retriever.fuse([results], limit=_COUNT)


@pytest.fixture(autouse=True)
def _ticking_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    _TickingClock.reads = 0
    for module in (retriever_module, signals, gravity_decay):
        monkeypatch.setattr(module, "datetime", _TickingClock)


@pytest.mark.parametrize("gravity", [False, True], ids=["half-life-recency", "gravity-recency"])
@pytest.mark.parametrize("pipeline", [_rank, _fuse], ids=["rank", "fuse"])
def test_one_clock_read_orders_a_pass_by_when_each_candidate_was_created(pipeline: Pipeline, gravity: bool) -> None:
    # The rank gaps of an RRF fusion are made negligible, so only the time signals separate the candidates.
    config = RetrievalConfig(enable_gravity_decay=gravity, rrf_k=10**12)

    ranked = pipeline(MemoryRetriever(config), _candidates())

    assert [result.id for result in ranked] == _NEWEST_FIRST
    assert _TickingClock.reads == 1
