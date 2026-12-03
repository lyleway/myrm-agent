"""How a chat's prewarm work is started, kept and dropped.

Focusing a chat's input starts a build of its unit and of its memory brief, unless the chat is incognito, the turn
uses no tools, or the work is already done or under way. A brief that was built is kept for the turn that follows, one
that cannot be built leaves nothing behind, and leaving a chat cancels what that chat still has in flight and nothing
of any other chat.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.agent.execution_cache.prewarm.brief_cache import CachedBriefBundle
from app.services.agent.execution_cache.prewarm.coordinator import TurnPrewarmCoordinator
from app.services.agent.execution_cache.registry import get_execution_cache
from app.services.agent.execution_cache.types import ExecutionMode
from tests.support.execution_unit_mocks import idle_unit
from tests.support.prewarm_coordinator import COORDINATOR, PREVIEW, SNAPSHOT, chat_params, settle


@pytest.fixture(autouse=True)
async def _fresh_execution_cache() -> AsyncIterator[None]:
    await get_execution_cache().close_all()
    yield
    await get_execution_cache().close_all()


@pytest.mark.asyncio
async def test_an_incognito_chat_is_not_prewarmed() -> None:
    coordinator = TurnPrewarmCoordinator()

    with patch(f"{COORDINATOR}.AgentFactory.create_general_agent") as create_agent:
        await coordinator.ensure_warming(chat_params("c-incognito", incognito=True))

    create_agent.assert_not_called()


@pytest.mark.parametrize(
    ("mode", "action_mode", "warms"),
    [
        (ExecutionMode.POOLED, "agent", True),
        (ExecutionMode.POOLED, "fast", False),
        (ExecutionMode.EPHEMERAL, "agent", False),
    ],
    ids=["pooled-agent", "pooled-fast", "ephemeral-agent"],
)
def test_an_agent_is_warmed_only_for_a_pooled_turn_that_uses_tools(mode: ExecutionMode, action_mode: str, warms: bool) -> None:
    with patch(f"{COORDINATOR}.resolve_stream_execution_mode", return_value=mode):
        assert TurnPrewarmCoordinator()._should_warm_agent(action_mode) is warms


def test_the_ready_stamps_keep_the_newest_when_they_outgrow_their_cap() -> None:
    coordinator = TurnPrewarmCoordinator()
    now = time.monotonic()
    for seconds_ago, key in zip((4, 3, 2, 1), ("oldest", "older", "newer", "newest"), strict=True):
        coordinator._agent_ready_at[key] = now - seconds_ago

    with patch(f"{COORDINATOR}._AGENT_READY_MAX_ENTRIES", 2):
        coordinator._prune_agent_ready_at()

    assert set(coordinator._agent_ready_at) == {"newer", "newest"}


@pytest.mark.asyncio
async def test_leaving_a_chat_cancels_the_builds_and_briefs_it_has_in_flight_and_only_those() -> None:
    coordinator = TurnPrewarmCoordinator()
    leaving_build, leaving_brief, staying_build = (asyncio.create_task(asyncio.sleep(30)) for _ in range(3))
    coordinator._inflight_acquire["c-leave:default:fp"] = leaving_build
    coordinator._inflight_brief["c-leave:default:fp"] = leaving_brief
    coordinator._inflight_acquire["c-stay:default:fp"] = staying_build

    await coordinator.cancel_scope("c-leave", "default")
    await asyncio.gather(leaving_build, leaving_brief, return_exceptions=True)
    staying_alive = not staying_build.done()
    remaining = dict(coordinator._inflight_acquire)
    await settle(staying_build)

    assert leaving_build.cancelled() and leaving_brief.cancelled()
    assert staying_alive
    assert remaining == {"c-stay:default:fp": staying_build}
    assert coordinator._inflight_brief == {}


@pytest.mark.asyncio
async def test_leaving_a_chat_without_an_id_touches_nothing() -> None:
    coordinator = TurnPrewarmCoordinator()
    build = asyncio.create_task(asyncio.sleep(30))
    coordinator._inflight_acquire["c-stay:default:fp"] = build

    await coordinator.cancel_scope("   ", None)
    survived = not build.done()
    await settle(build)

    assert survived
    assert coordinator._inflight_acquire == {"c-stay:default:fp": build}


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["fresh", "warm", "building"])
async def test_a_prewarm_starts_a_build_only_for_a_unit_neither_warm_nor_already_building(state: str) -> None:
    coordinator = TurnPrewarmCoordinator()
    scope_key, fingerprint = f"c-schedule-{state}:default", "fp"
    task_key = f"{scope_key}:{fingerprint}"
    building = asyncio.create_task(asyncio.sleep(30))
    if state == "warm":
        await get_execution_cache().acquire(scope_key, fingerprint, AsyncMock(return_value=idle_unit()))
    if state == "building":
        coordinator._inflight_acquire[task_key] = building

    with patch.object(coordinator, "coalesced_acquire", new=AsyncMock()) as acquire:
        await coordinator._schedule_agent_warm(scope_key, fingerprint, MagicMock(), chat_params(f"c-schedule-{state}"), task_key)
        await asyncio.sleep(0)
    await settle(building)

    assert acquire.await_count == (1 if state == "fresh" else 0)


async def _warm_brief(coordinator: TurnPrewarmCoordinator, scope_key: str, fingerprint: str, snapshot: AsyncMock) -> None:
    """Prewarm the brief of one chat with ``snapshot`` as its builder, and wait for the background task to end."""
    task_key = f"{scope_key}:{fingerprint}"
    with (
        patch("app.services.agent.stream_session.memory_brief.build_memory_brief_snapshot", snapshot),
        patch(f"{COORDINATOR}._BRIEF_BACKGROUND_TIMEOUT_SECONDS", 0.05),
    ):
        await coordinator._schedule_brief_warm(scope_key, fingerprint, chat_params("c-warm-brief", enable_memory=True), task_key)
        await asyncio.gather(coordinator._inflight_brief[task_key], return_exceptions=True)


@pytest.mark.asyncio
async def test_a_prewarmed_brief_is_kept_for_the_turn_that_follows() -> None:
    coordinator = TurnPrewarmCoordinator()

    await _warm_brief(coordinator, "c-warm-brief:default", "fp", AsyncMock(return_value=(PREVIEW, SNAPSHOT)))

    kept = coordinator._brief_cache.get("c-warm-brief:default", "fp")
    assert isinstance(kept, CachedBriefBundle)
    assert (kept.preview, kept.snapshot) == (PREVIEW, SNAPSHOT)


async def _never_finishes(*_args: object, **_kwargs: object) -> None:
    await asyncio.sleep(30)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("snapshot", "logged"),
    [
        (AsyncMock(return_value=None), None),
        (AsyncMock(side_effect=_never_finishes), "Turn prewarm brief timed out"),
        (AsyncMock(side_effect=RuntimeError("embedding service down")), "Turn prewarm brief failed: embedding service down"),
    ],
    ids=["nothing-to-brief", "too-slow", "failed"],
)
async def test_a_brief_that_cannot_be_built_leaves_nothing_for_the_turn(
    snapshot: AsyncMock, logged: str | None, caplog: pytest.LogCaptureFixture
) -> None:
    coordinator = TurnPrewarmCoordinator()

    with caplog.at_level(logging.INFO, logger=COORDINATOR):
        await _warm_brief(coordinator, "c-warm-brief:default", "fp", snapshot)

    assert coordinator._brief_cache.get("c-warm-brief:default", "fp") is None
    assert logged is None or logged in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["cached", "building"])
async def test_a_brief_is_not_built_again_while_one_is_cached_or_building(state: str) -> None:
    coordinator = TurnPrewarmCoordinator()
    scope_key, fingerprint = f"c-brief-{state}:default", "fp"
    task_key = f"{scope_key}:{fingerprint}"
    building = asyncio.create_task(asyncio.sleep(30))
    if state == "cached":
        coordinator._brief_cache.put(scope_key, fingerprint, PREVIEW, SNAPSHOT)
    else:
        coordinator._inflight_brief[task_key] = building
    snapshot = AsyncMock(return_value=(PREVIEW, SNAPSHOT))

    with patch("app.services.agent.stream_session.memory_brief.build_memory_brief_snapshot", snapshot):
        await coordinator._schedule_brief_warm(
            scope_key, fingerprint, chat_params(f"c-brief-{state}", enable_memory=True), task_key
        )
        await asyncio.sleep(0)
    await settle(building)

    snapshot.assert_not_awaited()
