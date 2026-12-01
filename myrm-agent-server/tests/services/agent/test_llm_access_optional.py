"""``get_optional_llm_for_user`` returns the configured model, or a stand-in that refuses to answer when none is."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langchain_core.language_models.chat_models import BaseChatModel

from app.services.agent.llm_access import get_optional_llm_for_user

_GET_LLM = "app.services.agent.llm_access.get_llm_for_user"


@pytest.mark.asyncio
async def test_a_configured_model_is_returned_as_built() -> None:
    built = MagicMock(spec=BaseChatModel)

    with patch(_GET_LLM, new=AsyncMock(return_value=built)) as get_llm:
        assert await get_optional_llm_for_user("openai/gpt-4o") is built

    get_llm.assert_awaited_once_with("openai/gpt-4o")


@pytest.mark.asyncio
async def test_missing_provider_config_yields_a_model_that_refuses_to_answer() -> None:
    with patch(_GET_LLM, new=AsyncMock(side_effect=RuntimeError("no provider configured"))):
        stand_in = await get_optional_llm_for_user()

    assert isinstance(stand_in, BaseChatModel)
    assert stand_in._llm_type == "dummy"
    with pytest.raises(NotImplementedError, match="LLM is not configured"):
        stand_in.invoke("hello")
