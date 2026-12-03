"""How a turn that holds its scope's turn guard takes its unit through the prewarm coordinator.

The guard serializes the turns of a scope, so the holder is the only turn using the unit and may replace it when its
fingerprint changed; what it replaces is a unit nothing else runs on, and it ends on the unit of its own fingerprint
even when it joined an acquire that a prewarm started without the guard.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from unittest.mock import AsyncMock

import pytest

from app.services.agent.execution_cache.prewarm.coordinator import TurnPrewarmCoordinator
from app.services.agent.execution_cache.registry import get_execution_cache
from app.services.agent.execution_cache.types import BuiltExecutionUnit
from tests.support.execution_unit_mocks import agent_close, idle_unit, set_running_children


@pytest.fixture(autouse=True)
async def _fresh_execution_cache() -> AsyncIterator[None]:
    await get_execution_cache().close_all()
    yield
    await get_execution_cache().close_all()


async def _build_while_holding_registry_lock(entered: asyncio.Event, finish: asyncio.Event) -> BuiltExecutionUnit:
    entered.set()
    await finish.wait()
    return idle_unit()


@pytest.mark.asyncio
async def test_guard_holder_finishes_the_replacement_a_prewarm_deferred() -> None:
    """A prewarm acquires without the turn guard, so once the turn holds it that acquire is deferred to the
    unit being replaced. The turn that joined it must still end on a unit of its own fingerprint."""
    coordinator = TurnPrewarmCoordinator()
    cache = get_execution_cache()
    scope_key = "c-holder-join:default"
    old_unit, new_unit = idle_unit(), idle_unit()
    await cache.acquire(scope_key, "fp-a", AsyncMock(return_value=old_unit))

    # Another chat's build holds the registry lock, so the prewarm and the turn queue behind it in this order.
    build_entered, finish_build = asyncio.Event(), asyncio.Event()
    other_chat_build = asyncio.create_task(
        cache.acquire("c-other:default", "fp-x", lambda: _build_while_holding_registry_lock(build_entered, finish_build))
    )
    await build_entered.wait()
    prewarm = asyncio.create_task(coordinator.coalesced_acquire(scope_key, "fp-b", AsyncMock(return_value=new_unit)))
    await asyncio.sleep(0.01)

    async with cache.guard_turn(scope_key):
        turn = asyncio.create_task(
            coordinator.coalesced_acquire(scope_key, "fp-b", AsyncMock(return_value=new_unit), holds_turn_guard=True)
        )
        await asyncio.sleep(0.01)
        finish_build.set()
        turn_unit = await turn

    assert await prewarm is old_unit
    assert turn_unit is new_unit
    assert await cache.is_warm(scope_key, "fp-b")
    agent_close(old_unit).assert_awaited_once()
    await other_chat_build


@pytest.mark.asyncio
async def test_guard_holder_takes_the_unit_whose_subagents_still_run_whatever_its_own_fingerprint() -> None:
    """A wake turn comes up while detached subagents of the chat's unit still run, with a fingerprint of its own: it
    takes the unit they run on, which a replacement would close under them."""
    coordinator = TurnPrewarmCoordinator()
    cache = get_execution_cache()
    scope_key = "c-holder-children:default"
    old_unit = idle_unit()
    await cache.acquire(scope_key, "fp-a", AsyncMock(return_value=old_unit))
    set_running_children(old_unit, True)
    build = AsyncMock(return_value=idle_unit())

    async with cache.guard_turn(scope_key):
        turn_unit = await coordinator.coalesced_acquire(scope_key, "fp-b", build, holds_turn_guard=True)

    assert turn_unit is old_unit
    build.assert_not_awaited()
    agent_close(old_unit).assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("prewarmed", [True, False])
async def test_guard_holder_builds_at_most_once(prewarmed: bool) -> None:
    """Checking the outcome of the acquire never costs a second build."""
    coordinator = TurnPrewarmCoordinator()
    scope_key = f"c-holder-once-{prewarmed}:default"
    prewarmed_unit = idle_unit()
    if prewarmed:
        await coordinator.coalesced_acquire(scope_key, "fp-a", AsyncMock(return_value=prewarmed_unit))
    own_unit = idle_unit()
    build = AsyncMock(return_value=own_unit)

    async with get_execution_cache().guard_turn(scope_key):
        unit = await coordinator.coalesced_acquire(scope_key, "fp-a", build, holds_turn_guard=True)

    assert unit is (prewarmed_unit if prewarmed else own_unit)
    assert build.await_count == (0 if prewarmed else 1)
