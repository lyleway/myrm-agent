"""What the context pipeline marks is what the provider is sent: processor -> model call -> request body.

The processor writes its breakpoints on the messages; the wire of each API has to read them from there. These tests
run the real processor, build the model through the production factory and look at the request that reaches the
network layer, so a break anywhere between the producer and the consumer fails here and not in a bill.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping

import pytest
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool

from myrm_agent_harness.core.message_tail import append_block_to_last_user_message
from myrm_agent_harness.core.thinking_blocks import THINKING_BLOCKS_KEY
from myrm_agent_harness.toolkits.llms.core.llm import create_chat_model
from tests.mocks.llm_wire_server import FakeProviderServer, FakeReply, JsonBody, anthropic_text_stream

from .cache_marker_chain import (
    CARRIERS,
    anthropic_anchors,
    expected_anchors,
    marked_by_pipeline,
    marks_in,
    nested_marks,
    request_blocks,
    sent_request,
    tool_call,
)
from .golden_recorder import Record

MODEL = "anthropic/claude-sonnet-4-5-20250929"
# What the pipeline asks for on an ``anthropic/`` model that has no custom address: the one-hour tier.
ONE_HOUR = {"type": "ephemeral", "ttl": "1h"}
THINKING = {"type": "thinking", "thinking": "hm", "signature": "sig"}

Scenario = Callable[[], list[BaseMessage]]
Transform = Callable[[list[BaseMessage]], list[BaseMessage]]


@pytest.fixture(autouse=True)
def _loopback_without_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")


@tool
def read_file(path: str) -> str:
    """Read a file."""
    return path


def _tool_loop(rounds: int, *, narrated: bool = True) -> list[BaseMessage]:
    messages: list[BaseMessage] = [SystemMessage(content="rules"), HumanMessage(content="start")]
    for index in range(rounds):
        messages += [
            AIMessage(content=f"step {index}" if narrated else "", tool_calls=[tool_call(f"call_{index}")]),
            ToolMessage(content=f"result {index}", tool_call_id=f"call_{index}"),
        ]
    return messages


def _with_reasoning() -> list[BaseMessage]:
    reasoning = AIMessage(
        content="",
        tool_calls=[tool_call("call_0")],
        additional_kwargs={THINKING_BLOCKS_KEY: [THINKING]},
    )
    return [
        SystemMessage(content="rules"),
        HumanMessage(content="start"),
        reasoning,
        ToolMessage(content="result", tool_call_id="call_0"),
        AIMessage(content="done"),
        HumanMessage(content="next"),
    ]


def _chat() -> list[BaseMessage]:
    return [
        SystemMessage(content="rules"),
        HumanMessage(content="hi"),
        AIMessage(content="hello"),
        HumanMessage(content="more"),
    ]


def _closing_user(*parts: str) -> list[BaseMessage]:
    """A chat whose last user message is made of text parts."""
    content: list[str | dict[str, object]] = [{"type": "text", "text": part} for part in parts]
    return [*_chat()[:3], HumanMessage(content=content)]


def _adjacent_users() -> list[BaseMessage]:
    return [SystemMessage(content="rules"), HumanMessage(content="a"), HumanMessage(content="b")]


def _prefill() -> list[BaseMessage]:
    return [SystemMessage(content="rules"), HumanMessage(content="hi"), AIMessage(content="Hello ")]


def _unchanged(messages: list[BaseMessage]) -> list[BaseMessage]:
    return messages


def _notice_after_the_marks(messages: list[BaseMessage]) -> list[BaseMessage]:
    return [*append_block_to_last_user_message(messages, "<notice>")]


async def _request_for(messages: list[BaseMessage], *, tools: bool = False) -> JsonBody:
    """The one request ``messages`` produce on the Messages API, streamed as the agent's calls are."""
    with FakeProviderServer(lambda _body: FakeReply(anthropic_text_stream("ok"))) as server:
        llm = create_chat_model(MODEL, base_url=server.base_url, api_key="sk-offline", streaming=True, max_tokens=256)
        async for _ in (llm.bind_tools([read_file]) if tools else llm).astream(messages):
            pass
    assert len(server.requests) == 1
    return server.requests[0]


class TestAnthropicRequest:
    @pytest.mark.parametrize(
        ("history", "after", "tools"),
        [
            pytest.param(_chat, _unchanged, False, id="system-and-chat"),
            pytest.param(lambda: _tool_loop(2), _unchanged, True, id="streamed-tool-loop-ending-in-a-tool-result"),
            pytest.param(_with_reasoning, _unchanged, True, id="assistant-with-reasoning-and-a-tool-call"),
            pytest.param(
                lambda: _closing_user("look", "   "), _unchanged, False, id="user-message-ending-in-blank-text"
            ),
            pytest.param(
                lambda: _closing_user("first", "second"), _unchanged, False, id="user-message-of-several-parts"
            ),
            pytest.param(_adjacent_users, _unchanged, False, id="adjacent-user-messages-merged-into-one-turn"),
            pytest.param(_prefill, _unchanged, False, id="closing-assistant-prefill"),
            pytest.param(_chat, _notice_after_the_marks, False, id="notice-appended-to-the-last-user-message"),
        ],
    )
    async def test_every_breakpoint_the_pipeline_set_is_on_its_own_message(
        self, history: Scenario, after: Transform, tools: bool
    ) -> None:
        messages = after(await marked_by_pipeline(history(), MODEL))
        expected = expected_anchors(messages)
        assert expected, "the pipeline marked nothing, so there is nothing to follow"

        body = await _request_for(messages, tools=tools)

        anchors = anthropic_anchors(body)
        assert anchors == expected
        assert len(anchors) <= 4
        assert {kind for kind, _ in anchors} <= CARRIERS
        assert nested_marks(body) == 0
        assert marks_in(body) == [ONE_HOUR] * len(anchors)

    async def test_a_long_tool_conversation_is_sent_with_the_four_breakpoints_the_api_allows(self) -> None:
        messages = await marked_by_pipeline(_tool_loop(8), MODEL)
        assert len(expected_anchors(messages)) == 4

        body = await _request_for(messages, tools=True)

        assert anthropic_anchors(body) == expected_anchors(messages)
        assert len(marks_in(body)) == 4

    async def test_the_reasoning_of_a_marked_assistant_message_is_replayed_unmarked(self) -> None:
        body = await _request_for(await marked_by_pipeline(_with_reasoning(), MODEL), tools=True)

        assert [block for block in request_blocks(body) if block["type"] == "thinking"] == [THINKING]


class TestAcrossTurns:
    async def test_breakpoints_follow_the_conversation_and_never_pile_up_or_reach_the_history(self) -> None:
        history: list[BaseMessage] = [SystemMessage(content="rules"), HumanMessage(content="turn 0")]
        tails: list[tuple[str, str]] = []
        for turn in range(6):
            marked = await marked_by_pipeline(history, MODEL)
            body = await _request_for(marked, tools=True)

            assert len(marks_in(body)) == len(expected_anchors(marked)) <= 4
            tails.append(anthropic_anchors(body)[-1])
            history = [
                *history,
                AIMessage(content=f"step {turn}", tool_calls=[tool_call(f"call_{turn}")]),
                ToolMessage(content=f"result {turn}", tool_call_id=f"call_{turn}"),
            ]

        assert tails == [("tool_result", f"call_{turn - 1}") if turn else ("text", "turn 0") for turn in range(6)]
        assert not any("cache_control" in message.additional_kwargs for message in history)


BEDROCK = "bedrock/us.anthropic.claude-sonnet-4-5-20991231-v1:0"
POINT = {"cachePoint": {"type": "default", "ttl": "1h"}}
PICTURE = {"type": "image_url", "image_url": {"url": "data:image/png;base64,iVBORw0KGgo="}}
BEDROCK_PICTURE = {"image": {"format": "png", "source": {"bytes": "iVBORw0KGgo="}}}
TOOL_USE = {"toolUse": {"toolUseId": "a", "name": "read_file", "input": {"path": "a"}}}


def _text(text: str) -> dict[str, object]:
    return {"type": "text", "text": text}


def _marked(*messages: BaseMessage, at: int) -> list[BaseMessage]:
    """``messages`` with the pipeline's breakpoint on the one at ``at``."""
    messages[at].additional_kwargs["cache_control"] = dict(ONE_HOUR)
    return list(messages)


def _exchange(narration: str) -> tuple[BaseMessage, ...]:
    """A user request, the assistant's tool call (with ``narration`` before it) and the tool's result."""
    return (
        HumanMessage(content="go"),
        AIMessage(content=narration, tool_calls=[tool_call("a")]),
        ToolMessage(content="r", tool_call_id="a"),
    )


def _only_tool_calls(message: BaseMessage) -> bool:
    """Bedrock puts a cache point behind a message's content, so an assistant message of tool calls alone has none."""
    return isinstance(message, AIMessage) and bool(message.tool_calls) and not str(message.content).strip()


def _blocks_with_a_cache_point(body: object) -> list[list[Mapping[str, object]]]:
    """The block lists of a Converse request, system included, that hold a ``cachePoint``."""
    assert isinstance(body, dict)
    system = body.get("system")
    turns = body["messages"]
    assert isinstance(turns, list)
    lists = [system if isinstance(system, list) else [], *(turn["content"] for turn in turns)]
    return [blocks for blocks in lists if any("cachePoint" in block for block in blocks)]


class TestBedrockRequest:
    @pytest.mark.parametrize(
        ("build", "expected"),
        [
            pytest.param(
                lambda: _marked(HumanMessage(content="hi"), at=0), [[{"text": "hi"}, POINT]], id="user-string"
            ),
            pytest.param(
                lambda: _marked(HumanMessage(content=[_text("a"), _text("b")]), at=0),
                [[{"text": "a"}, {"text": "b"}, POINT]],
                id="user-text-parts",
            ),
            pytest.param(
                lambda: _marked(HumanMessage(content=[_text("look"), PICTURE]), at=0),
                [[{"text": "look"}, BEDROCK_PICTURE, POINT]],
                id="user-text-and-image",
            ),
            pytest.param(
                lambda: _marked(SystemMessage(content="rules"), HumanMessage(content="hi"), at=0),
                [[{"text": "rules"}, POINT]],
                id="system-string",
            ),
            pytest.param(
                lambda: _marked(SystemMessage(content=[_text("rules")]), HumanMessage(content="hi"), at=0),
                [[{"text": "rules"}, POINT]],
                id="system-parts",
            ),
            pytest.param(
                lambda: _marked(*_exchange("calling"), at=1),
                [[{"text": "calling"}, POINT, TOOL_USE]],
                id="assistant-text-and-tool-call",
            ),
            pytest.param(
                lambda: _marked(*_exchange("calling"), at=2),
                [[{"toolResult": {"toolUseId": "a", "content": [{"text": "r"}]}}, POINT]],
                id="tool-result",
            ),
            pytest.param(lambda: _marked(*_exchange(""), at=1), [], id="assistant-tool-call-only-loses-its-marker"),
        ],
    )
    async def test_a_marked_message_ends_in_a_cache_point_unless_it_has_nothing_to_put_it_behind(
        self, sent_requests: list[Record], build: Scenario, expected: list[list[Mapping[str, object]]]
    ) -> None:
        record = await sent_request(sent_requests, BEDROCK, build())

        assert _blocks_with_a_cache_point(record["body"]) == expected

    @pytest.mark.parametrize("narrated", [True, False], ids=["narrated-tool-calls", "tool-calls-only"])
    async def test_the_pipelines_breakpoints_become_cache_points_where_a_message_can_carry_one(
        self, sent_requests: list[Record], narrated: bool
    ) -> None:
        messages = await marked_by_pipeline(_tool_loop(8, narrated=narrated), BEDROCK)
        marked = [message for message in messages if "cache_control" in message.additional_kwargs]
        carrying = [message for message in marked if not _only_tool_calls(message)]
        assert marked
        assert (len(carrying) < len(marked)) is not narrated

        record = await sent_request(sent_requests, BEDROCK, messages)

        assert len(marks_in(record["body"], "cachePoint")) == len(carrying)
