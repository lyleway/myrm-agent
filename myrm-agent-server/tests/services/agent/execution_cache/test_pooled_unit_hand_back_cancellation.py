"""A pooled run's unit is handed back to the cache even when the run is cancelled at its end.

A client that disconnects cancels the run's scope for good: every await of the hand-back that has to wait raises at
once. So the hand-back must have none of them: the cache records a turn end without taking the lock a unit build holds,
and the request's finalize hands the unit back before it releases anything that can wait.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from unittest.mock import AsyncMock, MagicMock, patch

import anyio
import pytest

from app.ai_agents.general_agent.agent import GeneralAgent
from app.core.types import ModelConfig
from app.services.agent.execution_cache import (
    BuiltExecutionUnit,
    ExecutionMode,
    apply_built_unit,
    build_execution_scope_key,
    finalize_agent_session,
    get_execution_cache,
    hand_back_pooled_unit,
)
from app.services.agent.execution_cache.registry import _reset_execution_cache_for_testing
from tests.support.pooled_pipeline import skill_agent_mock

_CHAT = "chat-hand-back-cancelled"
_AGENT = "agent-hand-back-cancelled"


@pytest.fixture(autouse=True)
async def _fresh_execution_cache() -> AsyncGenerator[None, None]:
    _reset_execution_cache_for_testing()
    yield
    await get_execution_cache().close_all()
    _reset_execution_cache_for_testing()


def _unit() -> BuiltExecutionUnit:
    skill_agent = skill_agent_mock()
    skill_agent.close = AsyncMock()
    return BuiltExecutionUnit(skill_agent=skill_agent)


async def _wrapper_whose_run_ended_waiting_for_an_answer() -> tuple[GeneralAgent, str, MagicMock]:
    """A wrapper that opened a browser session in a run that ended at an interrupt, on its scope's cached unit."""
    scope_key = build_execution_scope_key(_CHAT, _AGENT)
    assert scope_key is not None
    unit = _unit()

    async def build_unit() -> BuiltExecutionUnit:
        return unit

    await get_execution_cache().acquire(scope_key, "fp-run", build_unit)
    wrapper = GeneralAgent(
        model_cfg=ModelConfig(model="model-a", api_key="test-key", base_url="http://test"),
        mcp_config=None,
        chat_id=_CHAT,
        agent_id=_AGENT,
    )
    apply_built_unit(wrapper, unit, continues_turn=False)
    session = MagicMock()
    wrapper._browser_session = session
    wrapper._turn_awaits_answer = True
    return wrapper, scope_key, session


async def _another_chat_building_its_unit() -> tuple[asyncio.Task[BuiltExecutionUnit], asyncio.Event]:
    """Start another chat's unit build and leave it unfinished: until the event is set it holds the cache's lock."""
    started, finish = asyncio.Event(), asyncio.Event()

    async def build_unit() -> BuiltExecutionUnit:
        started.set()
        await finish.wait()
        return _unit()

    building = asyncio.create_task(get_execution_cache().acquire("chat-other:agent-other", "fp-other", build_unit))
    await started.wait()
    return building, finish


async def _unit_a_resume_takes(scope_key: str) -> BuiltExecutionUnit:
    """What the resume of the answer gets whatever build its own request carries; an unparked scope would rebuild."""

    async def build_unit() -> BuiltExecutionUnit:
        raise AssertionError("the resume found no parked unit and built its own")

    return await get_execution_cache().acquire(scope_key, "fp-resume", build_unit, holds_turn_guard=True, reuse_parked=True)


@pytest.mark.asyncio
async def test_a_run_cancelled_while_another_chat_builds_its_unit_still_hands_its_unit_back() -> None:
    wrapper, scope_key, session = await _wrapper_whose_run_ended_waiting_for_an_answer()
    building, finish = await _another_chat_building_its_unit()

    with anyio.CancelScope() as cancelled:
        cancelled.cancel()
        await hand_back_pooled_unit(wrapper, scope_key)
    finish.set()
    await building

    assert (await _unit_a_resume_takes(scope_key)).browser_session is session


@pytest.mark.asyncio
async def test_a_finalize_cancelled_while_releasing_the_external_agent_pool_has_handed_the_unit_back_before() -> None:
    wrapper, scope_key, session = await _wrapper_whose_run_ended_waiting_for_an_answer()

    async def release_pooled_session() -> None:
        await asyncio.sleep(0)

    with patch.object(wrapper, "release_pooled_session", release_pooled_session), anyio.CancelScope() as cancelled:
        cancelled.cancel()
        await finalize_agent_session(
            wrapper, chat_id=_CHAT, agent_id=_AGENT, extra_context={"execution_mode": ExecutionMode.POOLED}
        )

    assert (await _unit_a_resume_takes(scope_key)).browser_session is session
