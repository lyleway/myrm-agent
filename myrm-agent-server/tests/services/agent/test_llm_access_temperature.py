"""``get_llm_for_user`` hands the model factory the saved model config; ``temperature`` replaces the configured one."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.core.types.business import ModelConfig
from app.services.agent.llm_access import get_llm_for_user

_FACTORY = "myrm_agent_harness.toolkits.llms.llm_manager.get_llm_from_config"
_LOAD_CONFIGS = "app.core.channel_bridge.config_loader.load_user_configs"
_RESOLVE = "app.core.channel_bridge.model_resolver.resolve_model_config"


def _config(temperature: float | None) -> ModelConfig:
    return ModelConfig(model="openai/gpt-4o", api_key="sk-test", temperature=temperature)


async def _built_config(*, configured: float | None, requested: float | None, model_id: str | None) -> ModelConfig:
    """The config the model factory received for one ``get_llm_for_user`` call."""
    configs = SimpleNamespace(model_cfg=_config(configured), providers_dict={})
    with (
        patch(_LOAD_CONFIGS, new=AsyncMock(return_value=configs)),
        patch(_RESOLVE, return_value=_config(configured)),
        patch(_FACTORY, new=AsyncMock()) as factory,
    ):
        await get_llm_for_user(model_id=model_id, temperature=requested)
    factory.assert_awaited_once()
    config = factory.await_args_list[0].args[0]
    assert isinstance(config, ModelConfig)
    return config


@pytest.mark.asyncio
@pytest.mark.parametrize("model_id", [None, "openai/gpt-4o"], ids=["default-model", "named-model"])
async def test_a_requested_temperature_replaces_the_configured_one(model_id: str | None) -> None:
    config = await _built_config(configured=0.9, requested=0, model_id=model_id)

    assert config.temperature == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("model_id", [None, "openai/gpt-4o"], ids=["default-model", "named-model"])
async def test_without_a_request_the_configured_temperature_stands(model_id: str | None) -> None:
    config = await _built_config(configured=0.9, requested=None, model_id=model_id)

    assert config.temperature == 0.9
