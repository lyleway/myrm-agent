"""Stand-ins for the model the transcript classifier asks for a structured verdict."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

from myrm_agent_harness.agent.security.transcript_classifier import ClassifierResultSchema


def make_mock_llm(
    response: ClassifierResultSchema | None = None,
    side_effect: Exception | None = None,
) -> tuple[MagicMock, AsyncMock]:
    """Build a mock LLM that mimics the RunnableSequence from with_structured_output.

    Returns (mock_llm, chain_ainvoke_mock) where chain_ainvoke_mock captures
    the final chain.ainvoke() call arguments.

    The real code does:
        raw_chain = self._llm.with_structured_output(schema)  # RunnableSequence
        deterministic = raw_chain.first.bind(**overrides)      # rebound LLM step
        chain = deterministic | raw_chain.last                 # new RunnableSequence
        response = await chain.ainvoke(messages)

    We mock `deterministic | raw_chain.last` to return a mock chain whose
    ainvoke we control.
    """
    mock_llm = MagicMock()

    mock_first = MagicMock()
    mock_last = MagicMock()
    mock_bound = MagicMock()

    mock_raw_chain = MagicMock()
    mock_raw_chain.first = mock_first
    mock_raw_chain.last = mock_last

    mock_first.bind.return_value = mock_bound

    final_chain = AsyncMock()
    if side_effect:
        final_chain.ainvoke.side_effect = side_effect
    elif response:
        final_chain.ainvoke.return_value = response

    mock_bound.__or__ = MagicMock(return_value=final_chain)

    mock_llm.with_structured_output.return_value = mock_raw_chain

    return mock_llm, final_chain


def get_messages_from_chain(chain_mock: AsyncMock) -> list:
    """Extract the messages list passed to chain.ainvoke(messages)."""
    return chain_mock.ainvoke.call_args[0][0]
