"""The context window a custom subagent is routed under: its own model's, else the delegating agent's."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from myrm_agent_harness.agent.sub_agents.types import MemoryIsolationPolicy, SubagentConfig

from app.ai_agents.custom_agent_factory import CustomAgentFactory


def _factory() -> CustomAgentFactory:
    profile = SimpleNamespace(
        display_name="Windowed",
        skills=[],
        enabled_builtin_tools=(),
        max_iterations=8,
        memory_policy=None,
        metadata={},
    )
    factory = CustomAgentFactory(agent_id="custom-window", agent_profile=profile)
    factory._initialized = True
    return factory


def _parent(*, window: int | None) -> SimpleNamespace:
    parent = SimpleNamespace(
        llm=SimpleNamespace(model="parent"),
        executor=None,
        enable_conversation_search=False,
        incognito_mode=False,
        enable_wiki=False,
        _last_context={"chat_id": "chat-window"},
    )
    if window is not None:
        parent.model_cfg = SimpleNamespace(max_context_tokens=window)
    return parent


async def _spec_built_for(monkeypatch: pytest.MonkeyPatch, config: SubagentConfig, parent: SimpleNamespace) -> object:
    captured: list[object] = []

    async def fake_create_skill_agent(**kwargs: object) -> SimpleNamespace:
        captured.append(kwargs["spec"])
        return SimpleNamespace()

    import myrm_agent_harness.api as api_module

    monkeypatch.setattr(api_module, "create_skill_agent", fake_create_skill_agent)
    monkeypatch.setattr("app.platform_utils.get_storage_provider", lambda: SimpleNamespace())

    await _factory().build(config, [], "task", parent, current_depth=1)

    (spec,) = captured
    return spec


def _config(**fields: object) -> SubagentConfig:
    return SubagentConfig(
        display_name="Windowed",
        system_prompt="Work.",
        memory_isolation=MemoryIsolationPolicy.EPHEMERAL_SESSION,
        **fields,
    )


@pytest.mark.asyncio
async def test_a_subagent_on_the_parents_model_is_routed_under_the_parents_window(monkeypatch) -> None:
    spec = await _spec_built_for(monkeypatch, _config(), _parent(window=24_000))

    assert spec.max_context_tokens == 24_000


@pytest.mark.asyncio
async def test_a_parent_that_states_no_window_leaves_it_to_the_model_the_harness_reads(monkeypatch) -> None:
    spec = await _spec_built_for(monkeypatch, _config(), _parent(window=None))

    assert spec.max_context_tokens is None


@pytest.mark.asyncio
async def test_a_model_the_subagent_names_brings_its_own_window(monkeypatch) -> None:
    async def fake_load_user_configs() -> SimpleNamespace:
        return SimpleNamespace(providers_dict={"openai": {}})

    async def fake_get_llm_from_config(*args: object, **kwargs: object) -> SimpleNamespace:
        return SimpleNamespace(model="named")

    monkeypatch.setattr("app.core.channel_bridge.config_loader.load_user_configs", fake_load_user_configs)
    monkeypatch.setattr(
        "app.core.channel_bridge.model_resolver.resolve_model_config",
        lambda providers_dict, **kwargs: SimpleNamespace(api_keys=None, max_context_tokens=8_192),
    )
    monkeypatch.setattr("myrm_agent_harness.toolkits.llms.llm_manager.get_llm_from_config", fake_get_llm_from_config)

    spec = await _spec_built_for(monkeypatch, _config(model="small-local"), _parent(window=200_000))

    assert spec.max_context_tokens == 8_192


@pytest.mark.asyncio
async def test_a_model_that_cannot_be_resolved_falls_back_to_the_parents_model_and_window(monkeypatch) -> None:
    async def fail() -> SimpleNamespace:
        raise RuntimeError("no providers")

    monkeypatch.setattr("app.core.channel_bridge.config_loader.load_user_configs", fail)

    spec = await _spec_built_for(monkeypatch, _config(model="small-local"), _parent(window=24_000))

    assert spec.max_context_tokens == 24_000
