"""Tests for the wire probe: one calibration sample per turn, sizes and a digest, never text."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock

import pytest
from langchain.agents.middleware import ModelRequest, ModelResponse
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.runtime import Runtime

from myrm_agent_harness.agent.context_management.pipeline import ContextPipeline, ProcessorContext
from myrm_agent_harness.agent.context_management.pipeline.base import BaseProcessor
from myrm_agent_harness.agent.middlewares.context_pipeline.context_pipeline_helpers import (
    RequestTokens,
    extract_tool_names_and_schemas,
)
from myrm_agent_harness.agent.middlewares.context_pipeline.context_pipeline_middleware import (
    create_context_pipeline_middleware,
)
from myrm_agent_harness.agent.middlewares.context_pipeline.wire_probe import WireProbe, open_wire_probe
from myrm_agent_harness.utils.token_economics.tracker import (
    TokenTracker,
    init_token_tracker,
    record_token_usage,
    reset_token_tracker,
)
from myrm_agent_harness.utils.token_estimation import estimate_messages_tokens

_TOOL = {"name": "lookup", "description": "Look a record up", "parameters": {"type": "object", "properties": {}}}


@pytest.fixture
def tracker() -> Iterator[TokenTracker]:
    yield init_token_tracker()
    reset_token_tracker()


def _request(*messages: object, tools: list[object] | None = None) -> ModelRequest:
    llm = MagicMock()
    llm.model = "test-model"
    llm.api_base = ""
    return ModelRequest(
        model=llm,
        messages=list(messages) or [HumanMessage(content="hi")],
        tools=[_TOOL] if tools is None else tools,
        runtime=Runtime(context={"chat_id": "chat-1", "max_context_tokens": 128000}),
    )


def _open(request: ModelRequest, *, msgs: int = 1, tools: int = 1, unchanged: bool = True) -> WireProbe | None:
    return open_wire_probe(request, RequestTokens(messages=msgs, tools=tools), messages_unchanged=unchanged)


def _facts(tracker: TokenTracker) -> dict[str, int | str]:
    return tracker.to_dict().get("turn_context", {})  # type: ignore[return-value]


def _schema_text(request: ModelRequest) -> str:
    """The canonical schema text the probe measures for the request's one tool."""
    schemas = extract_tool_names_and_schemas(request)
    assert schemas is not None
    return schemas[0][1]


def _answer(prompt_tokens: int) -> None:
    record_token_usage({"prompt_tokens": prompt_tokens, "completion_tokens": 3, "total_tokens": prompt_tokens + 3})


class TestOpenWireProbe:
    def test_no_tracker_no_probe(self) -> None:
        reset_token_tracker()
        assert _open(_request(), msgs=5, tools=7) is None

    def test_the_sample_pairs_the_local_estimate_with_the_providers_count(self, tracker: TokenTracker) -> None:
        request = _request(HumanMessage(content="find the invoice"))
        probe = _open(request, msgs=11, tools=40)
        assert probe is not None
        _answer(130)
        probe.close()

        facts = _facts(tracker)
        assert (facts["wire_msgs_tokens"], facts["wire_tools_tokens"], facts["wire_prompt_tokens"]) == (11, 40, 130)
        assert facts["wire_chars"] == len("find the invoice") + len(_TOOL["name"]) + len(_schema_text(request))
        assert re.fullmatch(r"[0-9a-f]{16}", str(facts["wire_hash"]))

    def test_the_sample_names_the_model_the_request_runs_on(self, tracker: TokenTracker) -> None:
        probe = _open(_request())
        assert probe is not None
        _answer(10)
        probe.close()
        assert _facts(tracker)["wire_model"] == "test-model"

    @pytest.mark.parametrize(
        ("model_name", "model", "expected"),
        [
            ("configured", "other", "configured"),
            ("", "fallback", "fallback"),
            (7, "fallback", "fallback"),
            ("", 7, ""),
            (None, None, ""),
            ("m" * 500, "x", "m" * 80),
        ],
        ids=["model_name first", "empty name falls back", "non-text name falls back", "nothing usable", "unset", "cut"],
    )
    def test_the_model_id_is_the_first_usable_name_cut_to_80_characters(
        self, tracker: TokenTracker, model_name: object, model: object, expected: str
    ) -> None:
        request = _request()
        request.model.model_name = model_name
        request.model.model = model
        probe = _open(request)
        assert probe is not None
        _answer(10)
        probe.close()
        assert _facts(tracker)["wire_model"] == expected

    def test_without_a_precomputed_estimate_the_probe_measures_the_messages_itself(self, tracker: TokenTracker) -> None:
        messages = [HumanMessage(content="alpha beta gamma"), AIMessage(content="delta")]
        probe = _open(_request(*messages), msgs=999, tools=0, unchanged=False)
        assert probe is not None
        _answer(50)
        probe.close()
        assert _facts(tracker)["wire_msgs_tokens"] == estimate_messages_tokens(messages)

    def test_a_turn_is_sampled_once(self, tracker: TokenTracker) -> None:
        first = _open(_request())
        assert first is not None
        _answer(10)
        first.close()
        assert _open(_request(HumanMessage(content="another"))) is None

    def test_a_call_that_recorded_no_usage_leaves_the_turn_open_for_the_next_one(self, tracker: TokenTracker) -> None:
        probe = _open(_request())
        assert probe is not None
        probe.close()
        assert _facts(tracker) == {}
        assert _open(_request()) is not None

    def test_a_provider_that_reports_no_prompt_count_gives_no_sample(self, tracker: TokenTracker) -> None:
        probe = _open(_request())
        assert probe is not None
        record_token_usage({"prompt_tokens": 0, "completion_tokens": 2})
        probe.close()
        assert _facts(tracker) == {}

    def test_a_wrapper_that_issued_several_calls_gives_no_sample(self, tracker: TokenTracker) -> None:
        probe = _open(_request())
        assert probe is not None
        _answer(10)
        _answer(900)
        probe.close()
        assert _facts(tracker) == {}

    def test_a_call_recorded_before_the_probe_opened_is_not_paired(self, tracker: TokenTracker) -> None:
        _answer(77)
        probe = _open(_request())
        assert probe is not None
        probe.close()
        assert _facts(tracker) == {}


class TestDigest:
    @staticmethod
    def _digest(tracker: TokenTracker, request: ModelRequest) -> str:
        probe = _open(request)
        assert probe is not None
        _answer(10)
        probe.close()
        digest = str(_facts(tracker)["wire_hash"])
        tracker.turn_context.clear()
        return digest

    def test_the_same_request_gives_the_same_digest(self, tracker: TokenTracker) -> None:
        assert self._digest(tracker, _request(HumanMessage(content="same"))) == self._digest(
            tracker, _request(HumanMessage(content="same"))
        )

    def test_one_changed_character_changes_it(self, tracker: TokenTracker) -> None:
        assert self._digest(tracker, _request(HumanMessage(content="same"))) != self._digest(
            tracker, _request(HumanMessage(content="sane"))
        )

    def test_a_changed_tool_schema_changes_it(self, tracker: TokenTracker) -> None:
        other = {**_TOOL, "parameters": {"type": "object", "properties": {"id": {"type": "string"}}}}
        assert self._digest(tracker, _request(tools=[_TOOL])) != self._digest(tracker, _request(tools=[other]))

    def test_the_same_words_under_another_role_hash_differently(self, tracker: TokenTracker) -> None:
        assert self._digest(tracker, _request(HumanMessage(content="x"))) != self._digest(
            tracker, _request(AIMessage(content="x"))
        )


class TestMeasuredText:
    def test_text_parts_and_tool_call_arguments_count_and_images_do_not(self, tracker: TokenTracker) -> None:
        image = {"type": "image_url", "image_url": {"url": "data:image/png;base64," + "A" * 5000}}
        messages = [
            HumanMessage(content=[{"type": "text", "text": "abc"}, image, "de"]),
            AIMessage(content="", tool_calls=[{"name": "t", "args": {"k": "v"}, "id": "c1"}]),
            ToolMessage(content="ok", tool_call_id="c1"),
        ]
        probe = _open(_request(*messages, tools=[]), tools=0)
        assert probe is not None
        _answer(10)
        probe.close()
        assert _facts(tracker)["wire_chars"] == len("abcde") + len("t") + len(str({"k": "v"})) + len("ok")


class TestWhatLeavesTheProcess:
    def test_a_persisted_turn_holds_integers_a_model_id_and_a_digest_and_none_of_the_text(
        self, tracker: TokenTracker
    ) -> None:
        secret = "sk-live-4242-canary-do-not-persist"
        tool = {"name": "pay", "description": f"charge {secret}", "parameters": {"type": "object"}}
        request = _request(HumanMessage(content=f"my key is {secret}"), tools=[tool])
        probe = _open(request, msgs=9, tools=9)
        assert probe is not None
        _answer(100)
        probe.close()

        persisted = json.dumps(tracker.to_dict())
        assert secret not in persisted
        facts = _facts(tracker)
        assert all(isinstance(value, int) for key, value in facts.items() if key not in {"wire_hash", "wire_model"})
        assert facts["wire_model"] == "test-model"
        assert len(str(facts["wire_hash"])) == 16


class _Rewrite(BaseProcessor):
    """Shrinks the context the way a compaction does."""

    name = "rewrite"

    async def should_process(self, context: ProcessorContext) -> bool:
        return True

    async def process(self, context: ProcessorContext) -> ProcessorContext:
        context.messages = [HumanMessage(content="short")]
        context.tokens_saved = 40
        context.operations.append("compress")
        return context


class _Keep(BaseProcessor):
    name = "keep"

    async def should_process(self, context: ProcessorContext) -> bool:
        return False

    async def process(self, context: ProcessorContext) -> ProcessorContext:
        return context


def _middleware(processor: BaseProcessor) -> object:
    llm = MagicMock()
    llm.model = "test-model"
    llm.api_base = ""
    return create_context_pipeline_middleware(llm=llm, pipeline=ContextPipeline([processor]))


def _model_call(prompt_tokens: int) -> AsyncMock:
    async def handler(_request: ModelRequest) -> ModelResponse:
        _answer(prompt_tokens)
        return ModelResponse(result=[])

    return AsyncMock(side_effect=handler)


class TestThroughTheMiddleware:
    @pytest.mark.asyncio
    async def test_the_first_model_call_of_a_turn_leaves_one_sample(self, tracker: TokenTracker) -> None:
        middleware = _middleware(_Keep())
        request = _request(HumanMessage(content="what is in the invoice"))

        await middleware.awrap_model_call(request, _model_call(321))  # type: ignore[attr-defined]

        facts = _facts(tracker)
        assert facts["wire_prompt_tokens"] == 321
        assert facts["wire_msgs_tokens"] == estimate_messages_tokens(list(request.messages))
        assert facts["wire_tools_tokens"] > 0

    @pytest.mark.asyncio
    async def test_later_calls_of_the_turn_do_not_overwrite_it(self, tracker: TokenTracker) -> None:
        middleware = _middleware(_Keep())
        await middleware.awrap_model_call(_request(HumanMessage(content="first")), _model_call(100))  # type: ignore[attr-defined]
        first = dict(_facts(tracker))

        await middleware.awrap_model_call(_request(HumanMessage(content="a much longer second call")), _model_call(900))  # type: ignore[attr-defined]

        assert _facts(tracker) == first

    @pytest.mark.asyncio
    async def test_a_compacted_request_is_measured_after_the_compaction(self, tracker: TokenTracker) -> None:
        middleware = _middleware(_Rewrite())
        long_history = [HumanMessage(content="word " * 400)]

        await middleware.awrap_model_call(_request(*long_history), _model_call(60))  # type: ignore[attr-defined]

        facts = _facts(tracker)
        assert facts["wire_msgs_tokens"] == estimate_messages_tokens([HumanMessage(content="short")])
        assert facts["wire_msgs_tokens"] < estimate_messages_tokens(long_history)

    @pytest.mark.asyncio
    async def test_a_failing_model_call_leaves_no_sample_and_the_error_propagates(self, tracker: TokenTracker) -> None:
        middleware = _middleware(_Keep())
        handler = AsyncMock(side_effect=RuntimeError("provider down"))

        with pytest.raises(RuntimeError, match="provider down"):
            await middleware.awrap_model_call(_request(), handler)  # type: ignore[attr-defined]

        assert _facts(tracker) == {}

    @pytest.mark.asyncio
    async def test_without_a_tracker_the_call_runs_untouched(self) -> None:
        reset_token_tracker()
        middleware = _middleware(_Keep())
        handler = AsyncMock(return_value=ModelResponse(result=[]))

        await middleware.awrap_model_call(_request(), handler)  # type: ignore[attr-defined]

        handler.assert_awaited_once()
