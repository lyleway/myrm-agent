"""Stand-ins for the model the transcript classifier asks for a structured verdict."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

from langchain_core.messages import BaseMessage


def make_mock_llm(
    response: object | None = None,
    side_effect: Exception | None = None,
) -> tuple[MagicMock, AsyncMock]:
    """Build a model whose ``with_structured_output(...)`` runnable answers ``response`` or raises ``side_effect``.

    Returns (mock_llm, chain): ``chain.ainvoke`` is the one call the classifier makes, so its arguments are the
    messages the model was asked to judge.
    """
    chain = AsyncMock()
    if side_effect is not None:
        chain.ainvoke.side_effect = side_effect
    else:
        chain.ainvoke.return_value = response
    mock_llm = MagicMock()
    mock_llm.with_structured_output.return_value = chain
    return mock_llm, chain


def get_messages_from_chain(chain_mock: AsyncMock) -> list[BaseMessage]:
    """Extract the messages list passed to chain.ainvoke(messages)."""
    messages: list[BaseMessage] = chain_mock.ainvoke.call_args[0][0]
    return messages
