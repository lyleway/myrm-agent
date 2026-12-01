"""Additional coverage for execution_cache edge paths."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.ai_agents.general_agent.agent import GeneralAgent
from app.core.types import ModelConfig
from app.services.agent.execution_cache.fingerprint import (
    _stable_json,
    build_execution_scope_key,
    compute_execution_fingerprint,
)
from app.services.agent.execution_cache.registry import (
    ChatAgentExecutionCache,
    close_execution_cache_for_chat,
    close_execution_cache_for_chat_all_agents,
    get_execution_cache,
)
from app.services.agent.execution_cache.session_lifecycle import (
    finalize_agent_session,
    resolve_execution_mode,
)
from app.services.agent.execution_cache.types import BuiltExecutionUnit, ExecutionMode
from tests.support.execution_unit_mocks import agent_close


def test_stable_json_nested_and_model_dump() -> None:
    from pydantic import BaseModel as PydanticBaseModel

    class Dumpable(PydanticBaseModel):
        z: int = 1
        nested: dict[str, int] = {"a": 2}

    assert _stable_json({"b": 1, "a": [Dumpable()]}) == {"a": [{"nested": {"a": 2}, "z": 1}], "b": 1}

    class Plain:
        def __str__(self) -> str:
            return "plain-value"

    assert _stable_json(Plain()) == "plain-value"


def test_build_execution_scope_key_edge_cases() -> None:
    assert build_execution_scope_key(None, "a") is None
    assert build_execution_scope_key("  ", "a") is None
    assert build_execution_scope_key(" chat ", None) == "chat:default"


def test_compute_execution_fingerprint_includes_mcp() -> None:
    from app.core.types.business import MCPServerConfig

    cfg_a = MCPServerConfig(name="github", type="sse", url="http://mcp")
    wrapper_a = GeneralAgent(
        model_cfg=ModelConfig(model="m", api_key="k", base_url="http://x"),
        mcp_config=[cfg_a],
        engine_params={"nested": {"x": 1}},
        skill_configs={"s1": {"k": "v"}},
    )
    first = compute_execution_fingerprint(wrapper_a)

    cfg_b = MCPServerConfig(name="github", type="sse", url="http://other")
    wrapper_b = GeneralAgent(
        model_cfg=ModelConfig(model="m", api_key="k", base_url="http://x"),
        mcp_config=[cfg_b],
        engine_params={"nested": {"x": 1}},
        skill_configs={"s1": {"k": "v"}},
    )
    second = compute_execution_fingerprint(wrapper_b)
    assert first != second


def test_compute_execution_fingerprint_keys_by_active_goal() -> None:
    """An active goal mounts complete_goal_tool and planning at build time, so a unit built
    without one must not be reused for a turn that runs under a goal."""
    wrapper = GeneralAgent(
        model_cfg=ModelConfig(model="m", api_key="k", base_url="http://x"),
        mcp_config=None,
    )
    idle = compute_execution_fingerprint(wrapper)

    assert compute_execution_fingerprint(wrapper, has_active_goal=False) == idle
    assert compute_execution_fingerprint(wrapper, has_active_goal=True) != idle


@pytest.mark.asyncio
async def test_built_execution_unit_teardown_closes_all_resources() -> None:
    browser = MagicMock()
    browser.close = AsyncMock(side_effect=RuntimeError("browser boom"))
    desktop = MagicMock()
    desktop.close = MagicMock(return_value=None)
    skill_agent = MagicMock(executor=None)
    skill_agent.close = AsyncMock()

    unit = BuiltExecutionUnit(
        skill_agent=skill_agent,
        browser_session=browser,
        desktop_session=desktop,
    )
    await unit.teardown()

    browser.close.assert_awaited_once()
    desktop.close.assert_called_once()
    skill_agent.close.assert_awaited_once()
    assert unit.browser_session is None
    assert unit.desktop_session is None


@pytest.mark.asyncio
async def test_built_execution_unit_teardown_desktop_close_raises() -> None:
    desktop = MagicMock()
    desktop.close = AsyncMock(side_effect=RuntimeError("desktop boom"))
    skill_agent = MagicMock(executor=None)
    skill_agent.close = AsyncMock()

    unit = BuiltExecutionUnit(skill_agent=skill_agent, desktop_session=desktop)
    await unit.teardown()

    desktop.close.assert_awaited_once()
    skill_agent.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_registry_idle_eviction() -> None:
    registry = ChatAgentExecutionCache(idle_seconds=0.01)

    async def build_unit() -> BuiltExecutionUnit:
        skill = MagicMock(executor=None)
        skill.close = AsyncMock()
        return BuiltExecutionUnit(skill_agent=skill)

    first = await registry.acquire("chat-1:default", "fp-a", build_unit)
    await registry.release("chat-1:default")
    await asyncio.sleep(0.02)
    second = await registry.acquire("chat-2:default", "fp-a", build_unit)
    assert first.skill_agent is not second.skill_agent
    agent_close(first).assert_awaited_once()


@pytest.mark.asyncio
async def test_registry_proactively_evicts_idle_units_without_new_acquire() -> None:
    registry = ChatAgentExecutionCache(idle_seconds=0.02)

    async def build_unit() -> BuiltExecutionUnit:
        skill = MagicMock(executor=None)
        skill.close = AsyncMock()
        return BuiltExecutionUnit(skill_agent=skill)

    first = await registry.acquire("chat-idle:default", "fp-a", build_unit)
    await registry.release("chat-idle:default")
    await asyncio.sleep(0.08)

    assert await registry.snapshot_warm_units() == []
    agent_close(first).assert_awaited_once()


@pytest.mark.asyncio
async def test_registry_idle_reaper_preserves_active_turn() -> None:
    registry = ChatAgentExecutionCache(idle_seconds=0.02)

    async def build_unit() -> BuiltExecutionUnit:
        skill = MagicMock(executor=None)
        skill.close = AsyncMock()
        return BuiltExecutionUnit(skill_agent=skill)

    first = await registry.acquire("chat-active:default", "fp-a", build_unit)
    async with registry.guard_turn("chat-active:default"):
        await asyncio.sleep(0.08)
        assert await registry.snapshot_warm_units() != []
        agent_close(first).assert_not_awaited()

    await asyncio.sleep(0.08)
    assert await registry.snapshot_warm_units() == []
    agent_close(first).assert_awaited_once()


@pytest.mark.asyncio
async def test_registry_close_all_stops_idle_reaper() -> None:
    registry = ChatAgentExecutionCache(idle_seconds=60.0)

    async def build_unit() -> BuiltExecutionUnit:
        skill = MagicMock(executor=None)
        skill.close = AsyncMock()
        return BuiltExecutionUnit(skill_agent=skill)

    await registry.acquire("chat-close:default", "fp-a", build_unit)
    reaper = registry._idle_reaper_task
    assert reaper is not None

    await registry.close_all()

    assert registry._idle_reaper_task is None
    assert reaper.done()


@pytest.mark.asyncio
async def test_registry_defer_replace_during_active_turn() -> None:
    registry = ChatAgentExecutionCache(idle_seconds=3600.0)
    skill = MagicMock(executor=None)
    skill.close = AsyncMock()
    unit = BuiltExecutionUnit(skill_agent=skill)
    build_count = 0

    async def build_one() -> BuiltExecutionUnit:
        nonlocal build_count
        build_count += 1
        return unit

    first = await registry.acquire("chat-3:default", "fp-a", build_one)
    release = asyncio.Event()

    async def holding_turn() -> None:
        async with registry.guard_turn("chat-3:default"):
            await release.wait()

    turn_task = asyncio.create_task(holding_turn())
    await asyncio.sleep(0.02)

    second = await registry.acquire("chat-3:default", "fp-b", build_one)
    assert second is first
    skill.close.assert_not_called()
    assert build_count == 1

    release.set()
    await turn_task

    third = await registry.acquire("chat-3:default", "fp-b", build_one)
    assert third is unit
    skill.close.assert_awaited_once()
    assert build_count == 2


@pytest.mark.asyncio
async def test_registry_guard_holder_replaces_the_unit_it_is_about_to_use() -> None:
    """Inside its own guard a caller cannot tell it is the active turn; ``holds_turn_guard`` says so."""
    registry = ChatAgentExecutionCache(idle_seconds=3600.0)
    old_unit = BuiltExecutionUnit(skill_agent=MagicMock(executor=None, close=AsyncMock()))
    new_unit = BuiltExecutionUnit(skill_agent=MagicMock(executor=None, close=AsyncMock()))
    build_new = AsyncMock(return_value=new_unit)
    await registry.acquire("chat-4:default", "fp-a", AsyncMock(return_value=old_unit))

    async with registry.guard_turn("chat-4:default"):
        deferred = await registry.acquire("chat-4:default", "fp-b", build_new)
        replaced = await registry.acquire("chat-4:default", "fp-b", build_new, holds_turn_guard=True)

    assert deferred is old_unit
    assert replaced is new_unit
    agent_close(old_unit).assert_awaited_once()
    build_new.assert_awaited_once()
    assert await registry.is_warm("chat-4:default", "fp-b")


@pytest.mark.asyncio
async def test_registry_guard_holder_reuses_the_unit_when_the_config_is_unchanged() -> None:
    registry = ChatAgentExecutionCache(idle_seconds=3600.0)
    unit = BuiltExecutionUnit(skill_agent=MagicMock(executor=None, close=AsyncMock()))
    build = AsyncMock(return_value=unit)
    await registry.acquire("chat-5:default", "fp-a", build)

    async with registry.guard_turn("chat-5:default"):
        reused = await registry.acquire("chat-5:default", "fp-a", build, holds_turn_guard=True)

    assert reused is unit
    build.assert_awaited_once()
    agent_close(unit).assert_not_called()


@pytest.mark.asyncio
async def test_registry_guard_turn_noop_for_empty_scope() -> None:
    registry = ChatAgentExecutionCache()
    async with registry.guard_turn(None):
        pass
    async with registry.guard_turn(""):
        pass


@pytest.mark.asyncio
async def test_close_execution_cache_helpers() -> None:
    cache = get_execution_cache()

    async def build_unit() -> BuiltExecutionUnit:
        skill = MagicMock(executor=None)
        skill.close = AsyncMock()
        return BuiltExecutionUnit(skill_agent=skill)

    await cache.acquire("chat-x:default", "fp", build_unit)
    await close_execution_cache_for_chat("chat-x", agent_id="default")
    await close_execution_cache_for_chat(None)
    await close_execution_cache_for_chat_all_agents("")


def test_resolve_execution_mode() -> None:
    assert resolve_execution_mode(None) == ExecutionMode.POOLED
    assert resolve_execution_mode({"execution_mode": "ephemeral"}) == ExecutionMode.EPHEMERAL
    assert resolve_execution_mode({"execution_mode": ExecutionMode.EPHEMERAL}) == ExecutionMode.EPHEMERAL


@pytest.mark.asyncio
async def test_finalize_agent_session_ephemeral_closes_agent() -> None:
    wrapper = GeneralAgent(
        model_cfg=ModelConfig(model="m", api_key="k", base_url="http://x"),
        mcp_config=None,
    )
    skill = MagicMock()
    skill.close = AsyncMock()
    wrapper.agent = skill
    wrapper_close = AsyncMock()

    with patch.object(wrapper, "close", wrapper_close):
        await finalize_agent_session(
            wrapper,
            chat_id="c1",
            agent_id="a1",
            extra_context={"execution_mode": ExecutionMode.EPHEMERAL},
        )
    wrapper_close.assert_awaited_once()


@pytest.mark.asyncio
async def test_finalize_pooled_swallows_release_errors() -> None:
    wrapper = GeneralAgent(
        model_cfg=ModelConfig(model="m", api_key="k", base_url="http://x"),
        mcp_config=None,
        chat_id="c2",
        agent_id="a2",
    )
    skill = MagicMock()
    wrapper.agent = skill

    with (
        patch.object(wrapper, "release_pooled_session", AsyncMock(side_effect=RuntimeError("boom"))),
        patch(
            "app.services.agent.execution_cache.session_lifecycle.get_execution_cache",
        ) as cache_mock,
    ):
        cache_mock.return_value.refresh_unit = AsyncMock(side_effect=RuntimeError("refresh"))
        cache_mock.return_value.release = AsyncMock(side_effect=RuntimeError("release"))
        await finalize_agent_session(
            wrapper,
            chat_id="c2",
            agent_id="a2",
            extra_context={"execution_mode": ExecutionMode.POOLED},
        )

    assert wrapper.agent is None


@pytest.mark.asyncio
@pytest.mark.parametrize("parked", [True, False])
async def test_finalize_pooled_tells_the_release_whether_the_turn_ended_at_an_interrupt(parked: bool) -> None:
    wrapper = GeneralAgent(
        model_cfg=ModelConfig(model="m", api_key="k", base_url="http://x"),
        mcp_config=None,
        chat_id="c3",
        agent_id="a3",
    )
    wrapper.agent = MagicMock()

    with (
        patch.object(wrapper, "release_pooled_session", AsyncMock()),
        patch("app.services.agent.execution_cache.session_lifecycle.get_execution_cache") as cache_mock,
    ):
        cache_mock.return_value.refresh_unit = AsyncMock()
        cache_mock.return_value.release = AsyncMock()
        await finalize_agent_session(
            wrapper,
            chat_id="c3",
            agent_id="a3",
            extra_context={"execution_mode": ExecutionMode.POOLED},
            parked=parked,
        )

    cache_mock.return_value.release.assert_awaited_once_with("c3:a3", parked=parked)
