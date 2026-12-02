"""Unit tests for ManagedLLM."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from langchain_core.messages import AIMessageChunk, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult

from myrm_agent_harness.toolkits.llms.errors import MyrmLLMError
from myrm_agent_harness.toolkits.llms.errors.error_types import FailoverReason
from myrm_agent_harness.toolkits.llms.fallback import ManagedLLM, ScenarioType


@pytest.fixture
def mock_main_llm():
    """Create mock main LLM."""
    llm = MagicMock()
    llm._agenerate = AsyncMock()
    return llm


@pytest.fixture
def mock_fallback_llm():
    """Create mock fallback LLM."""
    llm = MagicMock()
    llm._agenerate = AsyncMock()
    return llm


@pytest.mark.asyncio
async def test_managed_llm_basic_success(mock_main_llm, mock_fallback_llm):
    """Test ManagedLLM with successful main LLM call."""
    # Arrange
    expected_result = ChatResult(generations=[ChatGeneration(message=HumanMessage(content="Success"))])
    mock_main_llm._agenerate.return_value = expected_result

    managed_llm = ManagedLLM(
        main_llm=mock_main_llm,
        fallback_llm=mock_fallback_llm,
        main_model_name="gpt-4",
        fallback_model_name="claude-3",
    )

    # Act
    messages = [HumanMessage(content="Test")]
    result = await managed_llm.ainvoke(messages)

    # Assert
    assert result is not None
    mock_main_llm._agenerate.assert_called_once()
    mock_fallback_llm._agenerate.assert_not_called()


@pytest.mark.asyncio
async def test_managed_llm_failover_to_fallback(mock_main_llm, mock_fallback_llm):
    """Test ManagedLLM failover when main LLM fails."""
    # Arrange
    mock_main_llm._agenerate.side_effect = Exception("Rate limit")
    expected_result = ChatResult(generations=[ChatGeneration(message=HumanMessage(content="Fallback success"))])
    mock_fallback_llm._agenerate.return_value = expected_result

    managed_llm = ManagedLLM(
        main_llm=mock_main_llm,
        fallback_llm=mock_fallback_llm,
        main_model_name="gpt-4",
        fallback_model_name="claude-3",
    )

    # Act
    messages = [HumanMessage(content="Test")]
    result = await managed_llm.ainvoke(messages)

    # Assert
    assert result is not None
    mock_main_llm._agenerate.assert_called_once()
    mock_fallback_llm._agenerate.assert_called_once()


@pytest.mark.asyncio
async def test_managed_llm_without_fallback(mock_main_llm):
    """Test ManagedLLM without fallback LLM."""
    # Arrange
    expected_result = ChatResult(generations=[ChatGeneration(message=HumanMessage(content="Success"))])
    mock_main_llm._agenerate.return_value = expected_result

    managed_llm = ManagedLLM(
        main_llm=mock_main_llm,
        fallback_llm=None,
        main_model_name="gpt-4",
    )

    # Act
    messages = [HumanMessage(content="Test")]
    result = await managed_llm.ainvoke(messages)

    # Assert
    assert result is not None
    mock_main_llm._agenerate.assert_called_once()


@pytest.mark.asyncio
async def test_managed_llm_cooldown_behavior(mock_main_llm, mock_fallback_llm):
    """Test ManagedLLM cooldown behavior after main LLM failure."""
    # Arrange
    mock_main_llm._agenerate.side_effect = Exception("Rate limit")
    fallback_result = ChatResult(generations=[ChatGeneration(message=HumanMessage(content="Fallback"))])
    mock_fallback_llm._agenerate.return_value = fallback_result

    managed_llm = ManagedLLM(
        main_llm=mock_main_llm,
        fallback_llm=mock_fallback_llm,
        main_model_name="gpt-4",
        fallback_model_name="claude-3",
    )

    # Act - first call should failover to fallback
    messages = [HumanMessage(content="Test 1")]
    result1 = await managed_llm.ainvoke(messages)

    # Act - second call should skip main (cooldown) and use fallback directly
    result2 = await managed_llm.ainvoke(messages)

    # Assert
    assert result1 is not None
    assert result2 is not None
    # Main should be called at least once (first attempt)
    assert mock_main_llm._agenerate.call_count >= 1
    # Fallback should be called twice (both calls)
    assert mock_fallback_llm._agenerate.call_count == 2


@pytest.mark.asyncio
async def test_managed_llm_scenario_types(mock_main_llm, mock_fallback_llm):
    """Test ManagedLLM with different scenario types."""
    # Arrange
    expected_result = ChatResult(generations=[ChatGeneration(message=HumanMessage(content="Success"))])
    mock_main_llm._agenerate.return_value = expected_result

    for scenario in [ScenarioType.REALTIME, ScenarioType.BATCH, ScenarioType.BALANCED]:
        managed_llm = ManagedLLM(
            main_llm=mock_main_llm,
            fallback_llm=mock_fallback_llm,
            main_model_name="gpt-4",
            fallback_model_name="claude-3",
            scenario=scenario,
        )

        # Act
        messages = [HumanMessage(content="Test")]
        result = await managed_llm.ainvoke(messages)

        # Assert
        assert result is not None


@pytest.mark.asyncio
async def test_managed_llm_both_models_fail(mock_main_llm, mock_fallback_llm):
    """Test ManagedLLM when both main and fallback fail."""
    # Arrange
    mock_main_llm._agenerate.side_effect = ValueError("Main error")
    mock_fallback_llm._agenerate.side_effect = ValueError("Fallback error")

    managed_llm = ManagedLLM(
        main_llm=mock_main_llm,
        fallback_llm=mock_fallback_llm,
        main_model_name="gpt-4",
        fallback_model_name="claude-3",
    )

    # Act & Assert
    messages = [HumanMessage(content="Test")]
    with pytest.raises(ValueError):
        await managed_llm.ainvoke(messages)

    mock_main_llm._agenerate.assert_called_once()
    mock_fallback_llm._agenerate.assert_called_once()


@pytest.mark.parametrize(
    ("call_kwargs", "refused"),
    [
        ({"max_tokens": 10}, False),
        ({"max_tokens": 100}, True),
        ({"max_tokens": 50, "tools": [{"type": "function"}]}, True),
    ],
    ids=["fits", "output_budget_too_large", "tools_tip_it_over"],
)
@pytest.mark.asyncio
async def test_managed_llm_guards_the_context_before_calling_any_model(
    mock_main_llm, mock_fallback_llm, measure_prompt, call_kwargs, refused
):
    """The call's own output budget and tools reach the preflight guard, which runs ahead of the failover manager."""
    measure_prompt(window=1000, prompt=900, tools=50)
    mock_main_llm._agenerate.return_value = ChatResult(generations=[ChatGeneration(message=HumanMessage(content="ok"))])
    managed_llm = ManagedLLM(main_llm=mock_main_llm, fallback_llm=mock_fallback_llm, main_model_name="gpt-4")

    if refused:
        with pytest.raises(MyrmLLMError) as raised:
            await managed_llm.ainvoke([HumanMessage(content="Test")], **call_kwargs)
        assert raised.value.error_code == FailoverReason.CONTEXT_OVERFLOW
        mock_main_llm._agenerate.assert_not_called()
    else:
        await managed_llm.ainvoke([HumanMessage(content="Test")], **call_kwargs)
        mock_main_llm._agenerate.assert_called_once()
    mock_fallback_llm._agenerate.assert_not_called()


@pytest.mark.parametrize(("max_tokens", "refused"), [(10, False), (100, True)], ids=["fits", "output_budget_too_large"])
@pytest.mark.asyncio
async def test_managed_llm_guards_the_context_before_streaming(mock_main_llm, measure_prompt, max_tokens, refused):
    async def _stream(*args, **kwargs):
        yield ChatGenerationChunk(message=AIMessageChunk(content="ok"))

    mock_main_llm._astream = MagicMock(side_effect=_stream)
    measure_prompt(window=1000, prompt=900)
    managed_llm = ManagedLLM(main_llm=mock_main_llm, main_model_name="gpt-4")
    stream = managed_llm._astream([HumanMessage(content="Test")], max_tokens=max_tokens)

    if refused:
        with pytest.raises(MyrmLLMError) as raised:
            [chunk async for chunk in stream]
        assert raised.value.error_code == FailoverReason.CONTEXT_OVERFLOW
        mock_main_llm._astream.assert_not_called()
    else:
        assert [chunk.message.content async for chunk in stream] == ["ok"]


def test_managed_llm_binds_tools_on_the_main_model(mock_main_llm):
    managed_llm = ManagedLLM(main_llm=mock_main_llm, main_model_name="gpt-4")

    bound = managed_llm.bind_tools(["lookup"], tool_choice="auto")

    assert bound is mock_main_llm.bind_tools.return_value
    mock_main_llm.bind_tools.assert_called_once_with(["lookup"], tool_choice="auto")


def test_managed_llm_has_no_synchronous_path(mock_main_llm):
    managed_llm = ManagedLLM(main_llm=mock_main_llm, main_model_name="gpt-4")

    with pytest.raises(NotImplementedError, match="ainvoke"):
        managed_llm.invoke([HumanMessage(content="Test")])


@pytest.mark.asyncio
async def test_managed_llm_does_not_replay_run_manager(mock_main_llm):
    """Regression: `run_manager` must NOT be forwarded to `llm.agenerate()`.

    LangChain injects ``run_manager`` into ``_agenerate_with_cache`` internally.
    Replaying it from stored kwargs caused:
    ``TypeError: _agenerate_with_cache() got multiple values for keyword
    argument 'run_manager'``, silently aborting every wrapped LLM call.
    """
    captured_kwargs: dict | None = None

    async def collecting_agenerate(messages, **kwargs):
        nonlocal captured_kwargs
        captured_kwargs = kwargs
        if kwargs.get("run_manager") is not None:
            raise TypeError("got multiple values for keyword argument 'run_manager'")
        return ChatResult(generations=[ChatGeneration(message=HumanMessage(content="ok"))])

    mock_main_llm._agenerate = AsyncMock(side_effect=collecting_agenerate)

    managed_llm = ManagedLLM(main_llm=mock_main_llm, main_model_name="gpt-4")
    result = await managed_llm.ainvoke([HumanMessage(content="Test")])

    assert result is not None
    assert "run_manager" not in (captured_kwargs or {})
