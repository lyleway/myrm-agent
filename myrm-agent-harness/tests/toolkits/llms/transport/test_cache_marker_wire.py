"""The message-level cache marker on each wire: where the pipeline's breakpoint lands, or why it is dropped.

The context pipeline marks whole messages. The Anthropic API reads a breakpoint on a content block, Bedrock reads a
``cachePoint`` block, and every OpenAI-shaped API reads neither, so each wire has its own answer to the same marker.
"""

from __future__ import annotations

import json

import pytest

from myrm_agent_harness.core.thinking_blocks import THINKING_BLOCKS_KEY
from myrm_agent_harness.toolkits.llms.transport import anthropic_messages, openai_chat
from myrm_agent_harness.toolkits.llms.transport.bedrock_content import Block, to_turns
from myrm_agent_harness.toolkits.llms.transport.cache_marks import place_message_marker
from myrm_agent_harness.toolkits.llms.transport.profile import resolve_route

from .cache_marker_chain import marks_in

Message = dict[str, object]
MARKER = {"type": "ephemeral", "ttl": "1h"}
OWN_MARKER = {"type": "ephemeral"}
PNG = {"type": "image_url", "image_url": {"url": "data:image/png;base64,iVBORw0KGgo="}}
# A dated id the catalog does not list, so only the model name shapes the request.
CLAUDE = "claude-sonnet-4-5-20991231"
CLAUDE_4_5 = "us.anthropic.claude-sonnet-4-5-20250929-v1:0"
POINT = {"cachePoint": {"type": "default"}}


def _anthropic(messages: list[Message]) -> dict[str, object]:
    route = resolve_route(f"anthropic/{CLAUDE}", api_key="k")
    return anthropic_messages.prepare(route, messages, {"max_tokens": 64}).body


def _blocks(body: dict[str, object], index: int) -> list[dict[str, object]]:
    turns = body["messages"]
    assert isinstance(turns, list)
    return turns[index]["content"]


def _call(call_id: str) -> Message:
    return {"id": call_id, "type": "function", "function": {"name": "f", "arguments": json.dumps({"q": 1})}}


class TestAnthropicPlacement:
    def test_a_marked_user_message_marks_its_text_block(self) -> None:
        body = _anthropic([{"role": "user", "content": "hi", "cache_control": MARKER}])

        assert body["messages"] == [
            {"role": "user", "content": [{"type": "text", "text": "hi", "cache_control": MARKER}]}
        ]

    def test_the_marker_goes_to_the_last_block_that_can_carry_one(self) -> None:
        body = _anthropic(
            [{"role": "user", "content": [{"type": "text", "text": "look"}, PNG], "cache_control": MARKER}]
        )

        text, image = _blocks(body, 0)
        assert "cache_control" not in text
        assert image["cache_control"] == MARKER

    def test_a_system_marker_closes_that_system_messages_blocks_only(self) -> None:
        body = _anthropic(
            [
                {"role": "system", "content": "rules", "cache_control": MARKER},
                {"role": "system", "content": "more"},
                {"role": "user", "content": "hi"},
            ]
        )

        assert body["system"] == [
            {"type": "text", "text": "rules", "cache_control": MARKER},
            {"type": "text", "text": "more"},
        ]

    def test_an_assistant_marker_sits_on_its_last_tool_call_not_on_its_text(self) -> None:
        body = _anthropic(
            [
                {"role": "user", "content": "go"},
                {
                    "role": "assistant",
                    "content": "calling",
                    "tool_calls": [_call("a"), _call("b")],
                    "cache_control": MARKER,
                },
            ]
        )

        text, first, last = _blocks(body, 1)
        assert "cache_control" not in text
        assert "cache_control" not in first
        assert last["cache_control"] == MARKER

    def test_reasoning_blocks_never_carry_the_marker(self) -> None:
        reasoning = {"type": "thinking", "thinking": "hm", "signature": "sig"}
        body = _anthropic(
            [
                {"role": "user", "content": "go"},
                {"role": "assistant", "content": "done", THINKING_BLOCKS_KEY: [reasoning], "cache_control": MARKER},
            ]
        )

        assert _blocks(body, 1) == [reasoning, {"type": "text", "text": "done", "cache_control": MARKER}]

    def test_a_message_with_only_reasoning_loses_its_marker_instead_of_sending_a_refused_one(self) -> None:
        reasoning = {"type": "thinking", "thinking": "hm", "signature": "sig"}
        body = _anthropic(
            [
                {"role": "user", "content": "go"},
                {"role": "assistant", "content": "", THINKING_BLOCKS_KEY: [reasoning], "cache_control": MARKER},
            ]
        )

        assert marks_in(body) == []

    def test_a_tool_result_carries_the_marker_on_the_block_itself(self) -> None:
        body = _anthropic(
            [
                {"role": "user", "content": "go"},
                {"role": "assistant", "content": "", "tool_calls": [_call("a")]},
                {"role": "tool", "tool_call_id": "a", "content": "sunny", "cache_control": MARKER},
            ]
        )

        assert _blocks(body, 2) == [
            {"type": "tool_result", "tool_use_id": "a", "content": "sunny", "cache_control": MARKER}
        ]

    @pytest.mark.parametrize("marked", [0, 1])
    def test_tool_results_merged_into_one_turn_keep_each_ones_own_marker(self, marked: int) -> None:
        results = [{"role": "tool", "tool_call_id": call, "content": "r"} for call in ("a", "b")]
        results[marked]["cache_control"] = MARKER
        body = _anthropic(
            [
                {"role": "user", "content": "go"},
                {"role": "assistant", "content": "", "tool_calls": [_call("a"), _call("b")]},
                *results,
            ]
        )

        blocks = _blocks(body, 2)
        assert [b["tool_use_id"] for b in blocks] == ["a", "b"]
        assert ["cache_control" in b for b in blocks] == [index == marked for index in range(2)]

    def test_a_message_that_became_nothing_loses_its_marker_without_an_error(self) -> None:
        body = _anthropic(
            [
                {"role": "user", "content": "hi"},
                {"role": "assistant", "content": "  ", "cache_control": MARKER},
                {"role": "user", "content": "again"},
            ]
        )

        assert marks_in(body) == []

    def test_a_marker_the_caller_put_on_the_last_block_is_kept_as_written(self) -> None:
        body = _anthropic(
            [
                {
                    "role": "user",
                    "content": [{"type": "text", "text": "hi", "cache_control": OWN_MARKER}],
                    "cache_control": MARKER,
                }
            ]
        )

        assert marks_in(body) == [OWN_MARKER]

    def test_a_closing_assistant_message_keeps_its_marker_through_the_prefill_trim(self) -> None:
        body = _anthropic(
            [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "Hello ", "cache_control": MARKER}]
        )

        assert _blocks(body, 1) == [{"type": "text", "text": "Hello", "cache_control": MARKER}]

    def test_one_marker_object_shared_by_every_breakpoint_is_sent_as_separate_copies(self) -> None:
        shared = dict(OWN_MARKER)
        body = _anthropic(
            [
                {"role": "user", "content": "a", "cache_control": shared},
                {"role": "assistant", "content": "b", "cache_control": shared},
            ]
        )

        first, second = marks_in(body)
        assert first == second == shared
        assert first is not second
        assert first is not shared

    @pytest.mark.parametrize("value", [None, True, "ephemeral", ["ephemeral"]])
    def test_a_marker_that_is_no_mapping_is_not_sent(self, value: object) -> None:
        assert marks_in(_anthropic([{"role": "user", "content": "hi", "cache_control": value}])) == []

    def test_four_breakpoints_over_a_tool_conversation_each_land_on_their_message(self) -> None:
        body = _anthropic(
            [
                {"role": "system", "content": "rules", "cache_control": MARKER},
                {"role": "user", "content": "weather?", "cache_control": OWN_MARKER},
                {"role": "assistant", "content": "", "tool_calls": [_call("a")], "cache_control": OWN_MARKER},
                {"role": "tool", "tool_call_id": "a", "content": "sunny", "cache_control": OWN_MARKER},
            ]
        )

        assert body["system"] == [{"type": "text", "text": "rules", "cache_control": MARKER}]
        assert _blocks(body, 0)[-1]["cache_control"] == OWN_MARKER
        assert _blocks(body, 1)[-1]["type"] == "tool_use"
        assert _blocks(body, 1)[-1]["cache_control"] == OWN_MARKER
        assert _blocks(body, 2)[-1]["cache_control"] == OWN_MARKER
        assert len(marks_in(body)) == 4

    def test_an_unmarked_message_is_returned_as_the_same_list(self) -> None:
        blocks: list[Block] = [{"type": "text", "text": "hi"}]

        assert place_message_marker({"role": "user"}, blocks) is blocks


class TestBedrockTail:
    def _turn(self, message: Message) -> list[Block]:
        return to_turns([message], CLAUDE_4_5)[1][0][1]

    def test_a_marked_message_of_parts_ends_in_a_cache_point(self) -> None:
        parts = [{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]

        blocks = self._turn({"role": "user", "content": parts, "cache_control": OWN_MARKER})

        assert blocks == [{"text": "a"}, {"text": "b"}, POINT]

    def test_the_lifetime_of_the_marker_reaches_the_cache_point_where_the_model_takes_one(self) -> None:
        blocks = self._turn({"role": "user", "content": [{"type": "text", "text": "a"}], "cache_control": MARKER})

        assert blocks[-1] == {"cachePoint": {"type": "default", "ttl": "1h"}}

    def test_a_cache_point_of_the_last_part_is_not_doubled(self) -> None:
        parts = [{"type": "text", "text": "a"}, {"type": "text", "text": "b", "cache_control": OWN_MARKER}]

        blocks = self._turn({"role": "user", "content": parts, "cache_control": OWN_MARKER})

        assert blocks == [{"text": "a"}, {"text": "b"}, POINT]

    def test_a_dropped_last_part_still_leaves_the_marker_behind_the_parts_that_remain(self) -> None:
        parts = [{"type": "text", "text": "a"}, {"type": "input_audio"}]

        blocks = self._turn({"role": "user", "content": parts, "cache_control": OWN_MARKER})

        assert blocks == [{"text": "a"}, POINT]

    def test_a_message_without_any_part_left_gets_no_cache_point(self) -> None:
        turns = to_turns(
            [{"role": "user", "content": [{"type": "text", "text": " "}], "cache_control": OWN_MARKER}],
            CLAUDE_4_5,
        )[1]

        assert not any("cachePoint" in block for _, blocks in turns for block in blocks)

    def test_a_tool_result_of_parts_keeps_its_cache_point_beside_it(self) -> None:
        message = {
            "role": "tool",
            "tool_call_id": "c",
            "content": [{"type": "text", "text": "r"}],
            "cache_control": OWN_MARKER,
        }

        assert self._turn(message) == [
            {"toolResult": {"toolUseId": "c", "content": [{"text": "r"}]}},
            POINT,
        ]

    def test_a_system_prompt_of_parts_ends_in_a_cache_point(self) -> None:
        system = to_turns(
            [{"role": "system", "content": [{"type": "text", "text": "s"}], "cache_control": OWN_MARKER}],
            CLAUDE_4_5,
        )[0]

        assert system == [{"text": "s"}, POINT]


ROUTES = [
    pytest.param("openai/gpt-4o-mini", None, id="openai"),
    pytest.param("openai/gpt-4o-mini", "http://gateway.invalid/v1", id="openai-custom-base"),
    pytest.param("openrouter/anthropic/claude-sonnet-4.5", None, id="openrouter-claude"),
    pytest.param("zai/glm-4.6", None, id="zai"),
    pytest.param("dashscope/qwen-plus", None, id="dashscope"),
    pytest.param("minimax/MiniMax-M2", None, id="minimax"),
    pytest.param("deepseek/deepseek-chat", None, id="deepseek"),
    pytest.param("openai/some-model", "http://gateway.invalid/v1", id="unknown-gateway"),
]


class TestOpenAIFamilyDropsTheMessageMarker:
    """No OpenAI-shaped API reads a message-level marker, so no route sends one."""

    @staticmethod
    def _messages(model: str, api_base: str | None, messages: list[Message]) -> object:
        route = resolve_route(model, api_base=api_base, api_key="k")
        return openai_chat.prepare(route, messages, {"max_tokens": 8}).body["messages"]

    @pytest.mark.parametrize(("model", "api_base"), ROUTES)
    def test_a_marked_conversation_is_sent_byte_for_byte_as_an_unmarked_one(
        self, model: str, api_base: str | None
    ) -> None:
        plain: list[Message] = [
            {"role": "system", "content": "rules"},
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "", "tool_calls": [_call("a")]},
            {"role": "tool", "tool_call_id": "a", "content": "sunny"},
        ]
        marked = [{**message, "cache_control": MARKER} for message in plain]

        assert self._messages(model, api_base, marked) == self._messages(model, api_base, plain)

    def test_a_marker_inside_the_content_still_follows_the_routes_own_rule(self) -> None:
        part = {"type": "text", "text": "hi", "cache_control": OWN_MARKER}
        message = {"role": "user", "content": [part], "cache_control": MARKER}

        kept = self._messages("openrouter/anthropic/claude-sonnet-4.5", None, [message])
        stripped = self._messages("openai/gpt-4o-mini", None, [message])

        assert kept == [{"role": "user", "content": [part]}]
        assert stripped == [{"role": "user", "content": [{"type": "text", "text": "hi"}]}]
