"""Tests for chat-scoped execution cache registry."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import pytest

from app.services.agent.execution_cache.registry import (
    ChatAgentExecutionCache,
    close_execution_cache_for_chat_all_agents,
    get_execution_cache,
)
from app.services.agent.execution_cache.types import BuiltExecutionUnit
from tests.support.execution_unit_mocks import agent_close, idle_unit, set_running_children


@pytest.fixture(autouse=True)
async def _reset_execution_cache_singleton() -> AsyncIterator[None]:
    await get_execution_cache().close_all()
    yield
    await get_execution_cache().close_all()


def _make_unit(name: str = "unit") -> BuiltExecutionUnit:
    return idle_unit()


async def _failing_build() -> BuiltExecutionUnit:
    raise RuntimeError("build failed")


@pytest.mark.asyncio
async def test_acquire_reuses_unit_for_same_scope_and_fingerprint() -> None:
    registry = ChatAgentExecutionCache(idle_seconds=3600.0)
    build_count = 0

    async def build_unit() -> BuiltExecutionUnit:
        nonlocal build_count
        build_count += 1
        return _make_unit()

    first = await registry.acquire("chat-1:default", "fp-a", build_unit)
    second = await registry.acquire("chat-1:default", "fp-a", build_unit)

    assert first is second
    assert build_count == 1
    agent_close(first).assert_not_called()


@pytest.mark.asyncio
async def test_acquire_replaces_unit_when_fingerprint_changes() -> None:
    registry = ChatAgentExecutionCache(idle_seconds=3600.0)
    units: list[BuiltExecutionUnit] = []

    async def build_unit() -> BuiltExecutionUnit:
        unit = _make_unit()
        units.append(unit)
        return unit

    first = await registry.acquire("chat-1:default", "fp-a", build_unit)
    second = await registry.acquire("chat-1:default", "fp-b", build_unit)

    assert first is not second
    assert len(units) == 2
    agent_close(first).assert_awaited_once()


@pytest.mark.asyncio
async def test_a_failed_replacement_build_leaves_nothing_cached() -> None:
    registry = ChatAgentExecutionCache(idle_seconds=3600.0)

    async def build_unit() -> BuiltExecutionUnit:
        return _make_unit()

    first = await registry.acquire("chat-1:default", "fp-a", build_unit)
    with pytest.raises(RuntimeError, match="build failed"):
        await registry.acquire("chat-1:default", "fp-b", _failing_build)

    agent_close(first).assert_awaited_once()
    assert registry.warm_entry_count == 0
    assert not await registry.is_warm("chat-1:default", "fp-a")


@pytest.mark.asyncio
async def test_a_scope_whose_replacement_failed_rebuilds_instead_of_reusing_the_closed_unit() -> None:
    registry = ChatAgentExecutionCache(idle_seconds=3600.0)
    units: list[BuiltExecutionUnit] = []

    async def build_unit() -> BuiltExecutionUnit:
        unit = _make_unit()
        units.append(unit)
        return unit

    first = await registry.acquire("chat-1:default", "fp-a", build_unit)
    with pytest.raises(RuntimeError, match="build failed"):
        await registry.acquire("chat-1:default", "fp-b", _failing_build)

    again = await registry.acquire("chat-1:default", "fp-a", build_unit)

    assert again is not first
    assert len(units) == 2
    agent_close(again).assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("holds_turn_guard", [True, False])
async def test_a_unit_whose_subagents_still_run_is_kept_when_the_fingerprint_changes(holds_turn_guard: bool) -> None:
    """A detached subagent outlives the turn that made it and its steps run in the unit's shell: closing the unit
    would end the step each of them is in, so the replacement waits until none is left."""
    registry = ChatAgentExecutionCache(idle_seconds=3600.0)
    units: list[BuiltExecutionUnit] = []

    async def build_unit() -> BuiltExecutionUnit:
        unit = _make_unit()
        units.append(unit)
        return unit

    first = await registry.acquire("chat-1:default", "fp-a", build_unit)
    set_running_children(first, True)

    kept = await registry.acquire("chat-1:default", "fp-b", build_unit, holds_turn_guard=holds_turn_guard)

    assert kept is first
    assert len(units) == 1
    agent_close(first).assert_not_called()

    set_running_children(first, False)
    replacement = await registry.acquire("chat-1:default", "fp-b", build_unit, holds_turn_guard=holds_turn_guard)

    assert replacement is not first
    assert len(units) == 2
    agent_close(first).assert_awaited_once()


@pytest.mark.asyncio
async def test_release_does_not_teardown_unit() -> None:
    registry = ChatAgentExecutionCache(idle_seconds=3600.0)

    async def build_unit() -> BuiltExecutionUnit:
        return _make_unit()

    unit = await registry.acquire("chat-1:default", "fp-a", build_unit)
    await registry.release("chat-1:default")
    agent_close(unit).assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("holds_turn_guard", [True, False])
async def test_a_unit_parked_at_an_interrupt_is_kept_for_whoever_asks_to_reuse_it(holds_turn_guard: bool) -> None:
    """A resume (the guard holder) and a warm-up (no guard) both leave the unit the interrupted turn parked in
    whatever fingerprint they compute: that unit holds the browser tab and the tools the interrupted call needs."""
    registry = ChatAgentExecutionCache(idle_seconds=3600.0)
    build_count = 0

    async def build_unit() -> BuiltExecutionUnit:
        nonlocal build_count
        build_count += 1
        return _make_unit()

    parked = await registry.acquire("chat-1:default", "fp-a", build_unit)
    await registry.release("chat-1:default", parked=True)

    first = await registry.acquire("chat-1:default", "fp-b", build_unit, holds_turn_guard=holds_turn_guard, reuse_parked=True)
    second = await registry.acquire("chat-1:default", "fp-b", build_unit, holds_turn_guard=holds_turn_guard, reuse_parked=True)

    assert first is parked
    assert second is parked
    assert build_count == 1
    agent_close(parked).assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("latest_turn_ended_parked", [True, False])
async def test_the_latest_turn_end_decides_whether_a_unit_is_parked(latest_turn_ended_parked: bool) -> None:
    registry = ChatAgentExecutionCache(idle_seconds=3600.0)

    async def build_unit() -> BuiltExecutionUnit:
        return _make_unit()

    unit = await registry.acquire("chat-1:default", "fp-a", build_unit)
    await registry.release("chat-1:default", parked=not latest_turn_ended_parked)
    await registry.release("chat-1:default", parked=latest_turn_ended_parked)

    taken = await registry.acquire("chat-1:default", "fp-b", build_unit, holds_turn_guard=True, reuse_parked=True)

    assert (taken is unit) is latest_turn_ended_parked
    assert (agent_close(unit).await_count == 0) is latest_turn_ended_parked


@pytest.mark.asyncio
async def test_a_turn_end_is_recorded_while_another_scope_builds_its_unit() -> None:
    """A finishing turn does not queue behind another chat's unit build, and what it records is there for the next turn."""
    registry = ChatAgentExecutionCache(idle_seconds=3600.0)
    build_started, finish_build = asyncio.Event(), asyncio.Event()

    async def build_unit() -> BuiltExecutionUnit:
        return _make_unit()

    async def slow_build_unit() -> BuiltExecutionUnit:
        build_started.set()
        await finish_build.wait()
        return _make_unit()

    await registry.acquire("chat-1:default", "fp-a", build_unit)
    building = asyncio.create_task(registry.acquire("chat-2:default", "fp-b", slow_build_unit))
    await build_started.wait()
    written_back = _make_unit()
    try:
        await asyncio.wait_for(registry.refresh_unit("chat-1:default", written_back), timeout=1)
        await asyncio.wait_for(registry.release("chat-1:default", parked=True), timeout=1)
    finally:
        finish_build.set()
        await building

    taken = await registry.acquire("chat-1:default", "fp-b", build_unit, holds_turn_guard=True, reuse_parked=True)

    assert taken is written_back


@pytest.mark.asyncio
async def test_a_turn_that_is_not_a_resume_replaces_a_parked_unit_whose_fingerprint_changed() -> None:
    registry = ChatAgentExecutionCache(idle_seconds=3600.0)

    async def build_unit() -> BuiltExecutionUnit:
        return _make_unit()

    parked = await registry.acquire("chat-1:default", "fp-a", build_unit)
    await registry.release("chat-1:default", parked=True)

    replacement = await registry.acquire("chat-1:default", "fp-b", build_unit, holds_turn_guard=True)

    assert replacement is not parked
    agent_close(parked).assert_awaited_once()


@pytest.mark.asyncio
async def test_close_scopes_for_chat_all_agents() -> None:
    registry = ChatAgentExecutionCache(idle_seconds=3600.0)
    build_count = 0

    async def build_unit() -> BuiltExecutionUnit:
        nonlocal build_count
        build_count += 1
        return _make_unit()

    await registry.acquire("chat-1:agent-a", "fp-a", build_unit)
    await registry.acquire("chat-1:agent-b", "fp-a", build_unit)
    await registry.acquire("chat-2:default", "fp-a", build_unit)
    assert build_count == 3

    await registry.close_scopes_for_chat("chat-1")

    await registry.acquire("chat-2:default", "fp-a", build_unit)
    assert build_count == 3
    await registry.acquire("chat-1:agent-a", "fp-a", build_unit)
    assert build_count == 4


@pytest.mark.asyncio
async def test_close_execution_cache_for_chat_all_agents_noop_on_empty() -> None:
    await close_execution_cache_for_chat_all_agents(None)
    await close_execution_cache_for_chat_all_agents("")


@pytest.mark.asyncio
async def test_guard_turn_serializes_same_scope() -> None:
    registry = ChatAgentExecutionCache()
    order: list[str] = []
    gate = asyncio.Event()
    release = asyncio.Event()

    async def first_turn() -> None:
        async with registry.guard_turn("chat-1:default"):
            order.append("first_start")
            gate.set()
            await release.wait()
            order.append("first_end")

    async def second_turn() -> None:
        await gate.wait()
        async with registry.guard_turn("chat-1:default"):
            order.append("second")

    task1 = asyncio.create_task(first_turn())
    await gate.wait()
    task2 = asyncio.create_task(second_turn())
    await asyncio.sleep(0.01)
    assert order == ["first_start"]
    release.set()
    await asyncio.gather(task1, task2)
    assert order == ["first_start", "first_end", "second"]


@pytest.mark.asyncio
async def test_idle_reclaim_evicts_stale_units_and_increments_count() -> None:
    registry = ChatAgentExecutionCache(idle_seconds=0.01)
    units: list[BuiltExecutionUnit] = []

    async def build_unit() -> BuiltExecutionUnit:
        unit = _make_unit()
        units.append(unit)
        return unit

    unit1 = await registry.acquire("chat-1:default", "fp-a", build_unit)
    assert registry.warm_entry_count == 1
    assert registry.reclaimed_count == 0

    await asyncio.sleep(0.03)
    # Trigger evict manually or via acquire
    async with registry._lock:
        await registry._evict_idle_unlocked()

    assert registry.warm_entry_count == 0
    assert registry.reclaimed_count == 1
    agent_close(unit1).assert_awaited_once()


@pytest.mark.asyncio
async def test_idle_reclaim_disabled_when_idle_seconds_zero() -> None:
    registry = ChatAgentExecutionCache(idle_seconds=0.0)

    async def build_unit() -> BuiltExecutionUnit:
        return _make_unit()

    await registry.acquire("chat-1:default", "fp-a", build_unit)
    await asyncio.sleep(0.01)
    async with registry._lock:
        await registry._evict_idle_unlocked()

    assert registry.warm_entry_count == 1
    assert registry.reclaimed_count == 0


async def _evict_idle(registry: ChatAgentExecutionCache) -> None:
    async with registry._lock:
        await registry._evict_idle_unlocked()


def _idle_for(registry: ChatAgentExecutionCache, scope_key: str, seconds: float) -> None:
    registry._entries[scope_key].last_used -= seconds


@pytest.mark.asyncio
async def test_a_unit_whose_subagents_still_run_is_not_idle_and_its_clock_starts_again_when_they_end(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry = ChatAgentExecutionCache(idle_seconds=60.0)
    monkeypatch.setattr(registry, "_ensure_idle_reaper", lambda: None)

    async def build_unit() -> BuiltExecutionUnit:
        return _make_unit()

    unit = await registry.acquire("chat-1:default", "fp-a", build_unit)
    set_running_children(unit, True)
    _idle_for(registry, "chat-1:default", 3600.0)

    await _evict_idle(registry)

    assert registry.warm_entry_count == 1
    agent_close(unit).assert_not_called()

    set_running_children(unit, False)
    await _evict_idle(registry)

    assert registry.warm_entry_count == 1, "the unit was idle from before its subagents ended"

    _idle_for(registry, "chat-1:default", 3600.0)
    await _evict_idle(registry)

    assert registry.warm_entry_count == 0
    assert registry.reclaimed_count == 1
    agent_close(unit).assert_awaited_once()
