"""A model call the agent makes for its own bookkeeping never reaches the user's token stream.

Such a call (a context summary, an archive checkpoint) runs inside the model node of the run it serves, so it
inherits the run's callbacks, and LangGraph's messages stream forwards every token of every model call under the run:
unprotected, the summary's JSON arrives in the chat as part of the answer. Each case runs the call inside a real graph
node, followed by the node's own answer call, and reads what the messages stream carried: the answer and nothing else.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from unittest.mock import AsyncMock

from langchain_core.language_models import LanguageModelInput
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage
from langchain_core.output_parsers import PydanticOutputParser
from langchain_core.runnables import RunnableConfig, RunnableLambda
from langgraph.graph import END, START, StateGraph
from typing_extensions import TypedDict

from myrm_agent_harness.agent.context_management.archive_checkpoint import (
    ArchiveCheckpointRecord,
    ArchiveSummaryService,
    reset_archive_summary_pending_state,
)
from myrm_agent_harness.agent.context_management.infra.schemas import CacheTtlPruneConfig
from myrm_agent_harness.agent.context_management.strategies.summary.progress_timeout import ProgressClock
from myrm_agent_harness.agent.context_management.strategies.summary.summarizer import (
    _FallbackSummaryModel,
    _invoke_summary,
)

_SUMMARY = '{"user_goal": "ship the release"}'
_ANSWER = "the answer for the user"


class _State(TypedDict):
    answer: str


class _BlockingOnlyModel(GenericFakeChatModel):
    """A model that offers no ``astream``, so a summary call falls back to the blocking call."""

    def astream(
        self,
        input: LanguageModelInput,
        config: RunnableConfig | None = None,
        **kwargs: object,
    ) -> AsyncIterator[AIMessageChunk]:
        raise NotImplementedError("no astream")


def _scripted(model_type: type[GenericFakeChatModel], summary: str = _SUMMARY) -> GenericFakeChatModel:
    """A model whose first call writes the summary and whose second call writes the user's answer."""
    return model_type(messages=iter([AIMessage(content=summary), AIMessage(content=_ANSWER)]))


async def _streamed_by_a_node_that(
    bookkeeping: Callable[[], Awaitable[object]],
    model: GenericFakeChatModel,
) -> str:
    """Run the bookkeeping call and then the answer call inside one graph node; return what the messages stream carried."""

    async def node(_: _State) -> _State:
        await bookkeeping()
        answer = await model.ainvoke([HumanMessage(content="answer")])
        return {"answer": answer.text}

    graph = StateGraph(_State)
    graph.add_node("model", node)
    graph.add_edge(START, "model")
    graph.add_edge("model", END)
    streamed: list[str] = []
    async for chunk, _metadata in graph.compile().astream({"answer": ""}, stream_mode="messages"):
        streamed.append(chunk.text)
    return "".join(streamed)


async def test_a_structured_summary_stays_out_of_the_messages_stream() -> None:
    model = _scripted(GenericFakeChatModel)
    structured = model | RunnableLambda(lambda _: {"user_goal": "ship the release"})

    streamed = await _streamed_by_a_node_that(
        lambda: _invoke_summary(model, structured, None, "prompt", "/dump", progress_tracker=ProgressClock()),
        model,
    )

    assert streamed == _ANSWER


async def test_a_streamed_summary_stays_out_of_the_messages_stream() -> None:
    model = _scripted(GenericFakeChatModel)
    parser = PydanticOutputParser(pydantic_object=_FallbackSummaryModel)

    streamed = await _streamed_by_a_node_that(
        lambda: _invoke_summary(model, None, parser, "prompt", "/dump", progress_tracker=ProgressClock()),
        model,
    )

    assert streamed == _ANSWER


async def test_a_blocking_summary_stays_out_of_the_messages_stream() -> None:
    model = _scripted(_BlockingOnlyModel)
    parser = PydanticOutputParser(pydantic_object=_FallbackSummaryModel)

    streamed = await _streamed_by_a_node_that(
        lambda: _invoke_summary(model, None, parser, "prompt", "/dump", progress_tracker=ProgressClock()),
        model,
    )

    assert streamed == _ANSWER


async def test_an_archive_summary_stays_out_of_the_messages_stream() -> None:
    chat_id = "stream-isolation"
    stored = asyncio.Event()

    async def store_checkpoint(**kwargs: object) -> ArchiveCheckpointRecord:
        stored.set()
        return ArchiveCheckpointRecord(
            memory_id="mem-1", tool_name="grep_tool", archive_path="out.txt", summary="summary", chat_id=chat_id
        )

    store = AsyncMock()
    store.store_checkpoint.side_effect = store_checkpoint
    config = CacheTtlPruneConfig(archive_summary_enabled=True, archive_summary_min_tokens=1)
    service = ArchiveSummaryService(config=config, store=store)
    model = _scripted(GenericFakeChatModel, summary="a summary of the tool output")
    reset_archive_summary_pending_state()

    async def dispatch_and_wait_for_the_checkpoint() -> None:
        # The summary runs in a background task the node spawns, so the node waits for it: the stream is read for
        # the whole run, and a summary that leaked would be in it by the time the node's own answer streams.
        service.dispatch(
            tool_name="grep_tool",
            content="x" * 100,
            archive_path=".context/stream-isolation/compacted/out.txt",
            chat_id=chat_id,
            summarizer_llm=model,
        )
        await asyncio.wait_for(stored.wait(), timeout=10)

    streamed = await _streamed_by_a_node_that(dispatch_and_wait_for_the_checkpoint, model)

    assert streamed == _ANSWER
