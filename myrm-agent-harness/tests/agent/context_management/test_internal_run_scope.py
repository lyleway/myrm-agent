"""The model calls the agent makes for its own bookkeeping never reach the user's token stream.

Such a call (a context summary, an archive checkpoint, a memory extraction from evicted tool results) runs inside the
model node of the run it serves, so it inherits the run's callbacks, and LangGraph's messages stream forwards every
token of every model call under the run: unprotected, a summary's JSON or an extraction's ``[]`` arrives in the chat as
part of the answer. Each case runs the work inside a real graph node, followed by the node's own answer call, and reads
what the messages stream carried: the answer and nothing else.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import cast
from uuid import UUID

from langchain.agents.middleware import ModelRequest, ModelResponse
from langchain_core.callbacks import AsyncCallbackHandler
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from typing_extensions import TypedDict

from myrm_agent_harness.agent.context_management.infra.internal_run_scope import internal_run_scope
from myrm_agent_harness.agent.context_management.pipeline import ContextPipeline, ProcessorContext
from myrm_agent_harness.agent.context_management.pipeline.base import BaseProcessor
from myrm_agent_harness.agent.middlewares.context_pipeline.context_pipeline_middleware import (
    create_context_pipeline_middleware,
)

_BOOKKEEPING = '{"user_goal": "ship the release"}'
_ANSWER = "the answer for the user"


class _State(TypedDict):
    answer: str


class _Calls(AsyncCallbackHandler):
    """Counts the chat-model calls a run's callbacks are told about, which is what usage accounting sees."""

    def __init__(self) -> None:
        self.started = 0

    async def on_chat_model_start(
        self,
        serialized: dict[str, object],
        messages: list[list[BaseMessage]],
        *,
        run_id: UUID,
        **kwargs: object,
    ) -> None:
        self.started += 1


def _scripted() -> tuple[GenericFakeChatModel, GenericFakeChatModel]:
    """The bookkeeping model and the answering model."""
    return (
        GenericFakeChatModel(messages=iter([AIMessage(content=_BOOKKEEPING)])),
        GenericFakeChatModel(messages=iter([AIMessage(content=_ANSWER)])),
    )


async def _streamed_by_a_node_that(
    work: Callable[[], Awaitable[object]],
    calls: _Calls | None = None,
) -> str:
    """Run ``work`` inside one graph node; return what the messages stream carried."""

    async def node(_: _State) -> _State:
        await work()
        return {"answer": ""}

    graph = StateGraph(_State)
    graph.add_node("model", node)
    graph.add_edge(START, "model")
    graph.add_edge("model", END)
    config = {"callbacks": [calls]} if calls is not None else None
    streamed: list[str] = []
    async for chunk, _metadata in graph.compile().astream({"answer": ""}, config, stream_mode="messages"):
        streamed.append(chunk.text)
    return "".join(streamed)


async def test_a_call_inside_the_scope_stays_out_of_the_messages_stream_and_the_answer_after_it_streams() -> None:
    bookkeeping, answering = _scripted()

    async def work() -> None:
        with internal_run_scope():
            await bookkeeping.ainvoke([HumanMessage(content="summarize")])
        await answering.ainvoke([HumanMessage(content="answer")])

    assert await _streamed_by_a_node_that(work) == _ANSWER


async def test_a_task_started_inside_the_scope_stays_out_of_the_stream_after_the_scope_ends() -> None:
    bookkeeping, answering = _scripted()

    async def work() -> None:
        scope_ended = asyncio.Event()

        async def background() -> None:
            await scope_ended.wait()
            await bookkeeping.ainvoke([HumanMessage(content="extract")])

        with internal_run_scope():
            task = asyncio.create_task(background())
        scope_ended.set()
        await answering.ainvoke([HumanMessage(content="answer")])
        await task

    assert await _streamed_by_a_node_that(work) == _ANSWER


async def test_usage_accounting_still_sees_a_call_inside_the_scope() -> None:
    bookkeeping, answering = _scripted()
    calls = _Calls()

    async def work() -> None:
        with internal_run_scope():
            await bookkeeping.ainvoke([HumanMessage(content="summarize")])
        await answering.ainvoke([HumanMessage(content="answer")])

    assert await _streamed_by_a_node_that(work, calls) == _ANSWER
    assert calls.started == 2


class _Bookkeeping(BaseProcessor):
    """What the pipeline does for itself: a summary-like call, and a task a host callback would start."""

    name = "bookkeeping"

    def __init__(self, summarizer: GenericFakeChatModel, extractor: GenericFakeChatModel) -> None:
        self._summarizer = summarizer
        self._extractor = extractor
        self.extraction: asyncio.Task[object] | None = None

    async def should_process(self, context: ProcessorContext) -> bool:
        return True

    async def process(self, context: ProcessorContext) -> ProcessorContext:
        await self._summarizer.ainvoke([HumanMessage(content="summarize")])
        self.extraction = asyncio.create_task(self._extractor.ainvoke([HumanMessage(content="extract")]))
        return context


async def test_what_the_context_pipeline_does_for_itself_stays_out_of_the_messages_stream() -> None:
    summarizer, answering = _scripted()
    extractor = GenericFakeChatModel(messages=iter([AIMessage(content="[]")]))
    processor = _Bookkeeping(summarizer, extractor)
    middleware = create_context_pipeline_middleware(llm=answering, pipeline=ContextPipeline([processor]))

    async def answer(request: ModelRequest) -> ModelResponse:
        reply = await answering.ainvoke(request.messages)
        return ModelResponse(result=[reply])

    async def work() -> None:
        request = ModelRequest(
            model=answering,
            messages=[HumanMessage(content="question")],
            runtime=Runtime(context={"chat_id": "chat-1", "max_context_tokens": 128_000}),
        )
        await middleware.awrap_model_call(cast("ModelRequest[None]", request), answer)  # type: ignore[attr-defined]
        assert processor.extraction is not None
        await processor.extraction

    assert await _streamed_by_a_node_that(work) == _ANSWER
