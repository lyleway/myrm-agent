from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langchain_core.language_models import BaseChatModel
from myrm_agent_harness.toolkits.llms.fallback import ManagedLLM

from app.ai_agents.general_agent import llm_factory
from app.ai_agents.general_agent.llm_factory import (
    apply_lite_managed_fallback,
    create_agent_llms,
)
from app.core.types import ModelConfig


def _cfg(model: str) -> ModelConfig:
    return ModelConfig(model=model, api_key="test-key")


@pytest.mark.asyncio
async def test_create_agent_llms_returns_stream_fallback_when_managed() -> None:
    main_cfg = _cfg("openai/main-model")
    fallback_cfg = _cfg("openai/fallback-model")
    mock_main = MagicMock(spec=BaseChatModel)
    mock_fallback = MagicMock(spec=BaseChatModel)
    mock_lite = MagicMock(spec=BaseChatModel)

    with patch(
        "app.ai_agents.general_agent.llm_factory.llm_manager.get_llm_from_config",
        new_callable=AsyncMock,
    ) as get_llm:
        get_llm.side_effect = [mock_main, mock_lite, mock_fallback]

        main_llm, lite_llm, stream_fallback, safety, stream_fallbacks = await create_agent_llms(
            main_cfg,
            main_cfg,
            fallback_cfg,
            None,
        )

    assert isinstance(main_llm, ManagedLLM)
    assert lite_llm is mock_lite
    assert stream_fallback is mock_fallback
    assert stream_fallbacks == [mock_fallback]
    assert safety is None


@pytest.mark.asyncio
async def test_create_agent_llms_no_fallback_returns_none_stream_slot() -> None:
    main_cfg = _cfg("openai/main-model")
    mock_main = MagicMock(spec=BaseChatModel)
    mock_lite = MagicMock(spec=BaseChatModel)

    with patch(
        "app.ai_agents.general_agent.llm_factory.llm_manager.get_llm_from_config",
        new_callable=AsyncMock,
    ) as get_llm:
        get_llm.side_effect = [mock_main, mock_lite]

        main_llm, _lite, stream_fallback, _safety, stream_fallbacks = await create_agent_llms(
            main_cfg,
            main_cfg,
            None,
            None,
        )

    assert main_llm is mock_main
    assert stream_fallback is None
    assert stream_fallbacks is None


@pytest.mark.asyncio
async def test_apply_lite_managed_fallback_wraps_when_configured() -> None:
    lite_cfg = _cfg("openai/lite-model")
    fallback_cfg = _cfg("openai/lite-fallback")
    mock_lite = MagicMock(spec=BaseChatModel)
    mock_fallback = MagicMock(spec=BaseChatModel)

    with patch(
        "app.ai_agents.general_agent.llm_factory.llm_manager.get_llm_from_config",
        new_callable=AsyncMock,
        return_value=mock_fallback,
    ):
        wrapped = await apply_lite_managed_fallback(mock_lite, lite_cfg, fallback_cfg)

    assert isinstance(wrapped, ManagedLLM)


@pytest.mark.asyncio
async def test_apply_lite_managed_fallback_passthrough_when_unconfigured() -> None:
    mock_lite = MagicMock(spec=BaseChatModel)
    lite_cfg = _cfg("openai/lite-model")

    result = await apply_lite_managed_fallback(mock_lite, lite_cfg, None)
    assert result is mock_lite


@pytest.mark.asyncio
async def test_global_lite_context_downgrade_is_removed() -> None:
    """Global 85% lite->main replacement must not exist; 1M main keeps independent 128K lite."""
    assert not hasattr(llm_factory, "apply_lite_context_downgrade")

    main_cfg = _cfg("opencode_go/minimax-m3.1-flash")
    lite_cfg = _cfg("openai/gpt-4o-mini")
    mock_main = MagicMock(spec=BaseChatModel)
    mock_lite = MagicMock(spec=BaseChatModel)

    with patch(
        "app.ai_agents.general_agent.llm_factory.llm_manager.get_llm_from_config",
        new_callable=AsyncMock,
    ) as get_llm:
        get_llm.side_effect = [mock_main, mock_lite]
        main_llm, lite_llm, _, _, _ = await create_agent_llms(main_cfg, lite_cfg, None, None)

    assert main_llm is mock_main
    assert lite_llm is mock_lite


@pytest.mark.asyncio
async def test_apply_lite_managed_fallback_uses_lite_cfg() -> None:
    lite_cfg = _cfg("openai/lite-model")
    fallback_cfg = _cfg("openai/lite-fallback")
    mock_lite = MagicMock(spec=BaseChatModel)
    mock_fallback = MagicMock(spec=BaseChatModel)

    with patch(
        "app.ai_agents.general_agent.llm_factory.llm_manager.get_llm_from_config",
        new_callable=AsyncMock,
        return_value=mock_fallback,
    ):
        wrapped = await apply_lite_managed_fallback(mock_lite, lite_cfg, fallback_cfg)

    assert isinstance(wrapped, ManagedLLM)
    assert wrapped._main_model_name == lite_cfg.model


@pytest.mark.asyncio
async def test_create_agent_llms_with_multiple_fallbacks() -> None:
    main_cfg = _cfg("openai/main-model")
    fb1_cfg = _cfg("openai/fallback-1")
    fb2_cfg = _cfg("openai/fallback-2")
    mock_main = MagicMock(spec=BaseChatModel)
    mock_lite = MagicMock(spec=BaseChatModel)
    mock_fb1 = MagicMock(spec=BaseChatModel)
    mock_fb2 = MagicMock(spec=BaseChatModel)

    with patch(
        "app.ai_agents.general_agent.llm_factory.llm_manager.get_llm_from_config",
        new_callable=AsyncMock,
    ) as get_llm:
        get_llm.side_effect = [mock_main, mock_lite, mock_fb1, mock_fb2]

        main_llm, lite_llm, stream_fallback, safety, stream_fallbacks = await create_agent_llms(
            main_cfg,
            main_cfg,
            None,
            None,
            fallback_model_cfgs=[fb1_cfg, fb2_cfg],
        )

    assert isinstance(main_llm, ManagedLLM)
    assert lite_llm is mock_lite
    assert stream_fallback is mock_fb1
    assert stream_fallbacks == [mock_fb1, mock_fb2]
    assert safety is None
