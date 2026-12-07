"""The search service's shared base only declares the stage hooks, and its background-task callback never raises.

The mixins fill in ``_collect_result_lists``, ``_rank_results`` and ``_strip_raw_exchange``; reaching the base's
version means a stage was not wired, which has to fail loudly instead of answering ``None``. The done-callback runs
inside the event loop's own bookkeeping, so it must not raise: a failed task is logged, a cancelled or finished one
is ignored, and a task that cannot report its outcome is logged as well.
"""

from __future__ import annotations

import asyncio
import logging

import pytest

from myrm_agent_harness.toolkits.memory._internal.search_service.base import MemorySearchBase
from myrm_agent_harness.toolkits.memory._internal.search_service.helpers import _log_background_task_failure
from myrm_agent_harness.toolkits.memory.config import MemoryConfig

CONFIG = MemoryConfig(embedding_model="test")
HELPERS_LOGGER = "myrm_agent_harness.toolkits.memory._internal.search_service.helpers"


async def test_the_collect_stage_is_not_implemented_on_the_base() -> None:
    with pytest.raises(NotImplementedError):
        await MemorySearchBase()._collect_result_lists(
            query="q", memory_types=[], limit=1, include_raw=False, config=CONFIG, query_vector=None, deadline=0.0
        )


def test_the_rank_stage_is_not_implemented_on_the_base() -> None:
    with pytest.raises(NotImplementedError):
        MemorySearchBase()._rank_results(result_lists=[], query="q", limit=1, use_rrf=True, config=CONFIG)


def test_the_raw_exchange_stage_is_not_implemented_on_the_base() -> None:
    with pytest.raises(NotImplementedError):
        MemorySearchBase()._strip_raw_exchange([])


async def test_a_failed_background_task_is_logged_with_its_error(caplog: pytest.LogCaptureFixture) -> None:
    async def fail() -> object:
        raise RuntimeError("index offline")

    task = asyncio.ensure_future(fail())
    await asyncio.wait([task])

    with caplog.at_level(logging.WARNING, logger=HELPERS_LOGGER):
        _log_background_task_failure(task)

    assert "Memory background task failed: index offline" in caplog.text


async def test_a_finished_or_cancelled_background_task_logs_nothing(caplog: pytest.LogCaptureFixture) -> None:
    async def finish() -> object:
        return None

    finished = asyncio.ensure_future(finish())
    cancelled = asyncio.ensure_future(asyncio.Event().wait())
    cancelled.cancel()
    await asyncio.wait([finished, cancelled])

    with caplog.at_level(logging.WARNING, logger=HELPERS_LOGGER):
        _log_background_task_failure(finished)
        _log_background_task_failure(cancelled)

    assert caplog.records == []


async def test_a_task_that_cannot_report_its_outcome_is_logged_not_raised(caplog: pytest.LogCaptureFixture) -> None:
    pending = asyncio.ensure_future(asyncio.Event().wait())
    try:
        with caplog.at_level(logging.WARNING, logger=HELPERS_LOGGER):
            _log_background_task_failure(pending)

        assert "Memory background task exception lookup failed" in caplog.text
    finally:
        pending.cancel()
        await asyncio.wait([pending])
