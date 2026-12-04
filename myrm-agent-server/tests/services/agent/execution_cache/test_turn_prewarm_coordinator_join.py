"""How a turn joins the work a prewarm started.

A page prewarms its chat when the input gets focus, and the send that follows joins that work for a short window: it
learns whether its unit is warm, whether a build is still running and which memory brief is ready. The join never fails
the turn: a build that was cancelled, that failed or that outlasts the window is reported, not raised.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Coroutine, Iterator
from contextlib import contextmanager
from unittest.mock import AsyncMock, patch

import pytest

from app.services.agent.execution_cache.prewarm.coordinator import TurnPrewarmCoordinator
from app.services.agent.execution_cache.registry import get_execution_cache
from app.services.agent.execution_cache.types import BuiltExecutionUnit
from tests.support.execution_unit_mocks import idle_unit
from tests.support.prewarm_coordinator import COORDINATOR, PREVIEW, SNAPSHOT, chat_params, settle


@pytest.fixture(autouse=True)
async def _fresh_execution_cache() -> AsyncIterator[None]:
    await get_execution_cache().close_all()
    yield
    await get_execution_cache().close_all()


@contextmanager
def _joined_without_own_work(coordinator: TurnPrewarmCoordinator, fingerprint: str, *, warm_agent: bool) -> Iterator[None]:
    """Fix the key a join works under, and keep the join from starting any warm-up of its own."""
    with (
        patch(f"{COORDINATOR}.AgentFactory.create_general_agent"),
        patch(f"{COORDINATOR}.compute_execution_fingerprint", return_value=fingerprint),
        patch.object(coordinator, "_should_warm_agent", return_value=warm_agent),
        patch.object(coordinator, "_schedule_agent_warm", new=AsyncMock()),
        patch.object(coordinator, "_schedule_brief_warm", new=AsyncMock()),
    ):
        yield


@contextmanager
def _announcing_the_wait() -> Iterator[asyncio.Event]:
    """Set the yielded event when a join starts waiting on a task, so a test finishes that task only afterwards.

    A join waits on a task through ``asyncio.shield``; one that finds the task already done does not wait at all.
    """
    waiting = asyncio.Event()
    shield = asyncio.shield

    def announcing_shield(task: asyncio.Future[object]) -> asyncio.Future[object]:
        waiting.set()
        return shield(task)

    with patch(f"{COORDINATOR}.asyncio.shield", announcing_shield):
        yield waiting


def _in_flight_build(
    coordinator: TurnPrewarmCoordinator, scope_key: str, fingerprint: str, body: Coroutine[object, object, BuiltExecutionUnit]
) -> asyncio.Task[BuiltExecutionUnit]:
    """Register the build a focus-time prewarm leaves in flight, as a join looks it up.

    The build is registered without running through the cache: ``acquire`` holds the registry lock for as long as a build
    runs, and a join takes that lock to ask whether its unit is warm, so a join could never see such a build still
    running. A build the join can see is one that has not reached the lock yet.
    """
    build = asyncio.create_task(body)
    coordinator._inflight_acquire[f"{scope_key}:{fingerprint}"] = build
    return build


async def _reached(event: asyncio.Event) -> None:
    async with asyncio.timeout(5):
        await event.wait()


@pytest.mark.asyncio
async def test_a_turn_that_finds_its_unit_warm_reports_the_hit_and_how_long_it_had_been_ready() -> None:
    coordinator = TurnPrewarmCoordinator()
    scope_key, fingerprint = "c-join-hit:default", "fp-hit"
    await get_execution_cache().acquire(scope_key, fingerprint, AsyncMock(return_value=idle_unit()))
    coordinator._agent_ready_at[f"{scope_key}:{fingerprint}"] = time.monotonic() - 1.5

    with _joined_without_own_work(coordinator, fingerprint, warm_agent=True):
        result = await coordinator.join_for_turn(chat_params("c-join-hit"))

    assert result.prewarm_hit is True
    assert result.prewarm_ms is not None and result.prewarm_ms >= 1500
    assert result.still_warming is False
    assert coordinator._agent_ready_at == {}, "the stamp serves the one turn that took the unit"


@pytest.mark.asyncio
async def test_a_turn_waits_for_the_build_a_prewarm_has_under_way_and_finds_the_unit_warm() -> None:
    coordinator = TurnPrewarmCoordinator()
    scope_key, fingerprint = "c-join-wait:default", "fp-wait"
    finish_build = asyncio.Event()

    async def build() -> BuiltExecutionUnit:
        await finish_build.wait()
        return await get_execution_cache().acquire(scope_key, fingerprint, AsyncMock(return_value=idle_unit()))

    prewarm = _in_flight_build(coordinator, scope_key, fingerprint, build())
    with _announcing_the_wait() as waiting, _joined_without_own_work(coordinator, fingerprint, warm_agent=True):
        joined = asyncio.create_task(coordinator.join_for_turn(chat_params("c-join-wait"), join_timeout=30.0))
        await _reached(waiting)
        finish_build.set()
        result = await joined
    await prewarm

    assert result.prewarm_hit is True
    assert result.still_warming is False


@pytest.mark.asyncio
async def test_a_turn_does_not_wait_past_its_window_for_a_build_still_running() -> None:
    coordinator = TurnPrewarmCoordinator()
    scope_key, fingerprint = "c-join-slow:default", "fp-slow"
    finish_build = asyncio.Event()

    async def build() -> BuiltExecutionUnit:
        await finish_build.wait()
        return await get_execution_cache().acquire(scope_key, fingerprint, AsyncMock(return_value=idle_unit()))

    prewarm = _in_flight_build(coordinator, scope_key, fingerprint, build())
    with _joined_without_own_work(coordinator, fingerprint, warm_agent=True):
        result = await coordinator.join_for_turn(chat_params("c-join-slow"), join_timeout=0.01)

    assert result.prewarm_hit is False
    assert result.still_warming is True
    finish_build.set()
    await prewarm
    assert await get_execution_cache().is_warm(scope_key, fingerprint), "leaving the window does not cancel the build"


@pytest.mark.asyncio
async def test_a_turn_stops_reporting_a_build_that_was_cancelled_while_it_waited() -> None:
    coordinator = TurnPrewarmCoordinator()
    scope_key, fingerprint = "c-join-cancel:default", "fp-cancel"

    async def build() -> BuiltExecutionUnit:
        await asyncio.sleep(30)
        return idle_unit()

    prewarm = _in_flight_build(coordinator, scope_key, fingerprint, build())
    with _announcing_the_wait() as waiting, _joined_without_own_work(coordinator, fingerprint, warm_agent=True):
        joined = asyncio.create_task(coordinator.join_for_turn(chat_params("c-join-cancel"), join_timeout=30.0))
        await _reached(waiting)
        prewarm.cancel()
        result = await joined
    await settle(prewarm)

    assert result.prewarm_hit is False
    assert result.still_warming is False


@pytest.mark.asyncio
async def test_a_turn_runs_on_when_the_build_it_waited_for_failed(caplog: pytest.LogCaptureFixture) -> None:
    coordinator = TurnPrewarmCoordinator()
    scope_key, fingerprint = "c-join-failed:default", "fp-failed"
    fail_build = asyncio.Event()

    async def build() -> BuiltExecutionUnit:
        await fail_build.wait()
        raise RuntimeError("model gateway down")

    prewarm = _in_flight_build(coordinator, scope_key, fingerprint, build())
    with (
        caplog.at_level(logging.WARNING, logger=COORDINATOR),
        _announcing_the_wait() as waiting,
        _joined_without_own_work(coordinator, fingerprint, warm_agent=True),
    ):
        joined = asyncio.create_task(coordinator.join_for_turn(chat_params("c-join-failed"), join_timeout=30.0))
        await _reached(waiting)
        fail_build.set()
        result = await joined
    await asyncio.gather(prewarm, return_exceptions=True)

    assert result.prewarm_hit is False
    assert result.still_warming is False
    assert "Turn prewarm join agent task failed: model gateway down" in caplog.text


@pytest.mark.asyncio
async def test_a_turn_takes_the_brief_a_prewarm_finishes_within_its_window() -> None:
    coordinator = TurnPrewarmCoordinator()
    scope_key, fingerprint = "c-brief-ready:default", "fp-brief"
    finish_brief = asyncio.Event()

    async def build_brief() -> None:
        await finish_brief.wait()
        coordinator._brief_cache.put(scope_key, fingerprint, PREVIEW, SNAPSHOT)

    coordinator._inflight_brief[f"{scope_key}:{fingerprint}"] = asyncio.create_task(build_brief())
    with _announcing_the_wait() as waiting, _joined_without_own_work(coordinator, fingerprint, warm_agent=False):
        joined = asyncio.create_task(
            coordinator.join_for_turn(chat_params("c-brief-ready", enable_memory=True), join_timeout=30.0),
        )
        await _reached(waiting)
        finish_brief.set()
        result = await joined

    assert result.preview == PREVIEW
    assert result.snapshot == SNAPSHOT
    assert result.brief_status == {"state": "ready", "source": "preflight"}
    assert coordinator._brief_cache.get(scope_key, fingerprint) is None, "a brief serves only the turn that takes it"


@pytest.mark.asyncio
async def test_a_turn_does_not_wait_past_its_window_for_a_brief_still_building() -> None:
    coordinator = TurnPrewarmCoordinator()
    scope_key, fingerprint = "c-brief-slow:default", "fp-brief"
    brief = asyncio.create_task(asyncio.sleep(30))
    coordinator._inflight_brief[f"{scope_key}:{fingerprint}"] = brief

    with _joined_without_own_work(coordinator, fingerprint, warm_agent=False):
        result = await coordinator.join_for_turn(chat_params("c-brief-slow", enable_memory=True), join_timeout=0.01)
    still_building = not brief.done()
    await settle(brief)

    assert result.preview is None
    assert result.brief_status == {"state": "skipped", "reason": "brief_pending"}
    assert still_building, "the window ends the wait, not the build"


@pytest.mark.asyncio
async def test_a_turn_runs_on_when_the_brief_it_waited_for_failed(caplog: pytest.LogCaptureFixture) -> None:
    coordinator = TurnPrewarmCoordinator()
    scope_key, fingerprint = "c-brief-failed:default", "fp-brief"
    fail_brief = asyncio.Event()

    async def build_brief() -> None:
        await fail_brief.wait()
        raise RuntimeError("memory store locked")

    brief = asyncio.create_task(build_brief())
    coordinator._inflight_brief[f"{scope_key}:{fingerprint}"] = brief
    with (
        caplog.at_level(logging.WARNING, logger=COORDINATOR),
        _announcing_the_wait() as waiting,
        _joined_without_own_work(coordinator, fingerprint, warm_agent=False),
    ):
        joined = asyncio.create_task(
            coordinator.join_for_turn(chat_params("c-brief-failed", enable_memory=True), join_timeout=30.0),
        )
        await _reached(waiting)
        fail_brief.set()
        result = await joined
    await asyncio.gather(brief, return_exceptions=True)

    assert result.preview is None
    assert result.brief_status == {"state": "skipped", "reason": "brief_pending"}
    assert "Turn prewarm join brief task failed: memory store locked" in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("chat_id", ["", "   "], ids=["empty", "blank"])
async def test_a_chat_without_an_id_has_nothing_to_prewarm_or_join(chat_id: str) -> None:
    coordinator = TurnPrewarmCoordinator()

    with patch(f"{COORDINATOR}.AgentFactory.create_general_agent") as create_agent:
        await coordinator.ensure_warming(chat_params(chat_id))
        result = await coordinator.join_for_turn(chat_params(chat_id))

    create_agent.assert_not_called()
    assert result.brief_status == {"state": "skipped", "reason": "no_chat_id"}
    assert (result.prewarm_hit, result.prewarm_ms, result.still_warming) == (False, None, False)
