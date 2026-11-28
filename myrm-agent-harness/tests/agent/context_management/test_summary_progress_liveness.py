"""A summary call tells the watchdog it is alive for every chunk the model streams, reasoning chunks included.

The structured-output call returns once, at its very end, so without a signal from inside it the inactivity window
caps the whole call, and a reasoning model that thinks for a while before it answers is cut off while still working.
Each case replays one model against a log that records, in order, the chunks the model produced and the touches
the watchdog received: the order is the evidence, so nothing here depends on how long anything takes.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import cast

from langchain_core.callbacks import AsyncCallbackHandler
from langchain_core.language_models import BaseChatModel, LanguageModelInput
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, HumanMessage
from langchain_core.outputs import ChatGenerationChunk, ChatResult
from langchain_core.runnables import RunnableConfig, RunnableLambda

from myrm_agent_harness.agent.context_management.strategies.summary.summarizer import (
    _invoke_summary,
    _stream_with_progress,
)

_THINKING_CHUNKS = 3
_ANSWER = "the summary"
_GOAL = "ship the release"


class _Log:
    """The order in which the model streamed and the watchdog was told: ``chunk`` and ``touch`` entries."""

    def __init__(self) -> None:
        self.events: list[str] = []

    def touch(self) -> None:
        self.events.append("touch")

    def chunk(self) -> None:
        self.events.append("chunk")


def _thinking_model(log: _Log, *, has_astream: bool = True) -> BaseChatModel:
    """A streaming model that thinks first: reasoning-only chunks without a word of text, then the answer."""

    class _ThinkingModel(BaseChatModel):
        # A declared field, like the real adapter's: LangChain streams a blocking call only for a model that says so.
        streaming: bool = True

        @property
        def _llm_type(self) -> str:
            return "thinking-double"

        def _generate(
            self,
            messages: list[BaseMessage],
            stop: list[str] | None = None,
            run_manager: object = None,
            **kwargs: object,
        ) -> ChatResult:
            raise NotImplementedError("the double only streams")

        def astream(
            self,
            input: LanguageModelInput,
            config: RunnableConfig | None = None,
            *,
            stop: list[str] | None = None,
            **kwargs: object,
        ) -> AsyncIterator[AIMessageChunk]:
            if not has_astream:
                raise NotImplementedError("no astream")
            return super().astream(input, config, stop=stop, **kwargs)

        async def _astream(
            self,
            messages: list[BaseMessage],
            stop: list[str] | None = None,
            run_manager: object = None,
            **kwargs: object,
        ) -> AsyncIterator[ChatGenerationChunk]:
            for step in range(_THINKING_CHUNKS):
                log.chunk()
                yield ChatGenerationChunk(
                    message=AIMessageChunk(content="", additional_kwargs={"reasoning_content": f"step {step}"})
                )
            log.chunk()
            yield ChatGenerationChunk(message=AIMessageChunk(content=_ANSWER))

    return _ThinkingModel(streaming=True)


def _structured(model: BaseChatModel) -> RunnableLambda[BaseMessage, dict[str, str]]:
    """What ``with_structured_output`` builds: the model piped into a parser that returns the summary fields."""
    return cast("RunnableLambda[BaseMessage, dict[str, str]]", model | RunnableLambda(lambda _: {"user_goal": _GOAL}))


def _assert_every_chunk_is_followed_by_a_touch(log: _Log) -> None:
    chunk_positions = [index for index, event in enumerate(log.events) if event == "chunk"]
    assert len(chunk_positions) == _THINKING_CHUNKS + 1, log.events
    for index in chunk_positions:
        assert log.events[index + 1 : index + 2] == ["touch"], log.events


class _TokenCounter(AsyncCallbackHandler):
    """A handler of the run around the summary call, standing for tracing or a surrounding stream."""

    def __init__(self) -> None:
        self.tokens = 0

    async def on_llm_new_token(self, token: str, **kwargs: object) -> None:
        self.tokens += 1


async def test_a_structured_call_reports_liveness_for_every_chunk_the_model_streams() -> None:
    log = _Log()
    model = _thinking_model(log)

    summary = await _invoke_summary(model, _structured(model), None, "prompt", "/dump", progress_tracker=log)

    assert summary.user_goal == _GOAL
    _assert_every_chunk_is_followed_by_a_touch(log)


async def test_a_streamed_call_counts_a_chunk_without_text_as_liveness() -> None:
    log = _Log()

    message = await _stream_with_progress(_thinking_model(log), [HumanMessage(content="prompt")], log)

    assert message.content == _ANSWER
    _assert_every_chunk_is_followed_by_a_touch(log)


async def test_the_blocking_fallback_reports_liveness_for_every_chunk_too() -> None:
    log = _Log()

    message = await _stream_with_progress(
        _thinking_model(log, has_astream=False), [HumanMessage(content="prompt")], log
    )

    assert isinstance(message, AIMessage)
    assert message.content == _ANSWER
    _assert_every_chunk_is_followed_by_a_touch(log)


async def test_the_liveness_signal_joins_the_callbacks_of_the_surrounding_run() -> None:
    """An agent turn summarizes inside a run whose handlers (tracing, streaming) keep seeing the model's output."""
    log = _Log()
    model = _thinking_model(log)
    surrounding = _TokenCounter()

    async def summarize_inside_a_run(_: str) -> str:
        summary = await _invoke_summary(model, _structured(model), None, "prompt", "/dump", progress_tracker=log)
        return summary.user_goal

    goal = await RunnableLambda(summarize_inside_a_run).ainvoke("go", config={"callbacks": [surrounding]})

    assert goal == _GOAL
    assert surrounding.tokens >= _THINKING_CHUNKS + 1
    _assert_every_chunk_is_followed_by_a_touch(log)
