"""Extended coverage for adapters.converters without TransportChatModel."""

from __future__ import annotations

import json
from typing import Literal
from unittest.mock import MagicMock, patch

import pytest
from langchain_core.messages import (
    AIMessage,
    ChatMessage,
    FunctionMessage,
    HumanMessage,
    SystemMessage,
    ToolCall,
    ToolMessage,
)
from langchain_core.messages.base import BaseMessage

from myrm_agent_harness.core.message_origin import runtime_human_message, runtime_system_message
from myrm_agent_harness.toolkits.llms.adapters.converters import (
    convert_dict_to_message,
    convert_message_to_dict,
    create_usage_metadata,
    ensure_arguments_json_string,
    lc_tool_call_to_openai_tool_call,
)


class OddMessage(BaseMessage):
    """Deliberately unsupported BaseMessage subtype for negative-path coverage."""

    type: Literal["odd"] = "odd"


_TRUNCATED_TOOL_CALL = {
    "type": "function",
    "id": "call_truncated",
    "function": {"name": "write_file", "arguments": '{"path": "/tmp/x"'},
}
_CACHE_MARKER = {"type": "ephemeral", "ttl": "1h"}


class TestLcToolCallFormat:
    def test_lc_tool_call_to_openai_sorts_keys(self) -> None:
        tc = ToolCall(name="fn", args={"b": 2, "a": 1}, id="call_x")
        out = lc_tool_call_to_openai_tool_call(tc)
        assert out["function"]["arguments"] == json.dumps({"a": 1, "b": 2}, sort_keys=True)


class TestEnsureArgumentsJsonString:
    def test_coerces_dict_none_invalid_str_and_scalar(self) -> None:
        calls: list[dict] = [
            {
                "type": "function",
                "function": {"name": "a", "arguments": {"x": 1}},
            },
            {
                "type": "function",
                "function": {"name": "b", "arguments": None},
            },
            {
                "type": "function",
                "function": {"name": "c", "arguments": "{not json"},
            },
            {
                "type": "function",
                "function": {"name": "d", "arguments": 42},
            },
            {
                "type": "function",
                "function": "not-a-dict",
            },
        ]
        out = ensure_arguments_json_string(calls)
        assert json.loads(out[0]["function"]["arguments"]) == {"x": 1}
        assert out[1]["function"]["arguments"] == "{}"
        assert out[2]["function"]["arguments"] == "{}"
        parsed_d = json.loads(out[3]["function"]["arguments"])
        assert parsed_d == {"value": 42}


class TestConvertMessageToDict:
    def test_chat_human_system_function_tool_roles(self) -> None:
        assert convert_message_to_dict(ChatMessage(role="custom", content="c"))["role"] == "custom"
        assert convert_message_to_dict(HumanMessage(content="h", name="u"))["name"] == "u"
        assert convert_message_to_dict(SystemMessage(content="s"))["role"] == "system"
        fm = FunctionMessage(content="fc", name="f")
        d = convert_message_to_dict(fm)
        assert d["role"] == "function" and d["name"] == "f"
        tm = ToolMessage(content="t", tool_call_id="tid", name="tn")
        td = convert_message_to_dict(tm)
        assert td["role"] == "tool" and td["tool_call_id"] == "tid"

    def test_a_runtime_message_reaches_the_wire_without_its_provenance_marker(self) -> None:
        # The marker lives in additional_kwargs for the runtime's own readers; a strict provider rejects unknown fields.
        assert convert_message_to_dict(runtime_system_message("rules")) == {"content": "rules", "role": "system"}
        assert convert_message_to_dict(runtime_human_message("notice")) == {"content": "notice", "role": "user"}

    def test_ai_message_reasoning_function_call_tool_calls_kwargs(self) -> None:
        ai = AIMessage(
            content="x",
            additional_kwargs={
                "reasoning_content": "rc",
                "function_call": {"name": "legacy", "arguments": "{}"},
                "tool_calls": [
                    {
                        "type": "function",
                        "id": "1",
                        "function": {"name": "z", "arguments": {"q": 1}},
                    }
                ],
            },
        )
        d = convert_message_to_dict(ai)
        assert d["reasoning_content"] == "rc"
        assert "function_call" in d
        assert d["tool_calls"][0]["function"]["name"] == "z"

    def test_ai_message_prefers_structured_tool_calls(self) -> None:
        ai = AIMessage(
            content="",
            tool_calls=[ToolCall(name="t", args={"k": True}, id="id1")],
        )
        d = convert_message_to_dict(ai)
        assert d["tool_calls"][0]["function"]["name"] == "t"

    def test_name_from_additional_kwargs(self) -> None:
        ai = AIMessage(content="a", additional_kwargs={"name": "n1"})
        d = convert_message_to_dict(ai)
        assert d.get("name") == "n1"

    def test_unknown_message_type_raises(self) -> None:
        with pytest.raises(ValueError, match="unknown type"):
            convert_message_to_dict(OddMessage(content="z"))


class TestCacheMarkerDelivery:
    """The pipeline's breakpoint rides in ``additional_kwargs``; the wires read it from the message dict."""

    @pytest.mark.parametrize(
        "message",
        [
            SystemMessage(content="s"),
            HumanMessage(content="h"),
            AIMessage(content="a", tool_calls=[ToolCall(name="t", args={}, id="c1")]),
            ToolMessage(content="r", tool_call_id="c1"),
            ChatMessage(role="custom", content="c"),
            FunctionMessage(content="f", name="fn"),
        ],
        ids=["system", "human", "assistant", "tool", "chat", "function"],
    )
    def test_a_marked_message_dict_carries_the_marker_of_every_role(self, message: BaseMessage) -> None:
        message.additional_kwargs["cache_control"] = _CACHE_MARKER

        assert convert_message_to_dict(message)["cache_control"] == _CACHE_MARKER

    def test_the_dict_holds_a_copy_so_one_wire_cannot_change_the_pipelines_marker(self) -> None:
        message = HumanMessage(content="h", additional_kwargs={"cache_control": dict(_CACHE_MARKER)})

        sent = convert_message_to_dict(message)
        sent["cache_control"]["ttl"] = "5m"

        assert message.additional_kwargs["cache_control"] == _CACHE_MARKER

    def test_an_unmarked_message_dict_is_unchanged(self) -> None:
        assert convert_message_to_dict(HumanMessage(content="h")) == {"content": "h", "role": "user"}

    @pytest.mark.parametrize("value", [None, True, "ephemeral", ["ephemeral"]])
    def test_a_marker_that_is_no_mapping_is_not_carried(self, value: object) -> None:
        message = HumanMessage(content="h", additional_kwargs={"cache_control": value})

        assert "cache_control" not in convert_message_to_dict(message)


class TestConvertDictToMessage:
    def test_assistant_with_citations_and_custom_role_fallback(self) -> None:
        msg = convert_dict_to_message(
            {
                "role": "assistant",
                "content": "hello",
                "annotations": [
                    {"url": "https://a.example", "title": "A", "start_index": 0, "end_index": 1},
                    {"invalid": True},
                    {"url": "", "title": "skip"},
                ],
            }
        )
        assert isinstance(msg, AIMessage)
        assert msg.additional_kwargs.get("citations")

        fallback = convert_dict_to_message({"role": "developer", "content": "dev"})
        assert isinstance(fallback, ChatMessage)
        assert fallback.role == "developer"

    def test_user_system_tool_roles(self) -> None:
        assert isinstance(convert_dict_to_message({"role": "user", "content": "u"}), HumanMessage)
        assert isinstance(convert_dict_to_message({"role": "system", "content": "s"}), SystemMessage)
        tm = convert_dict_to_message({"role": "tool", "content": "ok", "tool_call_id": "t1", "name": "tool_a"})
        assert isinstance(tm, ToolMessage)

    def test_assistant_function_call_passthrough(self) -> None:
        msg = convert_dict_to_message(
            {
                "role": "assistant",
                "content": "",
                "function_call": {"name": "old", "arguments": "{}"},
            }
        )
        assert isinstance(msg, AIMessage)
        assert msg.additional_kwargs.get("function_call") == {"name": "old", "arguments": "{}"}

    def test_assistant_preserves_reasoning_content(self) -> None:
        """Non-streaming path must keep reasoning_content like _process_chunk does,
        otherwise reasoning-model answers are lost for content-less responses."""
        msg = convert_dict_to_message(
            {
                "role": "assistant",
                "content": "",
                "reasoning_content": "reasoned output",
            }
        )
        assert isinstance(msg, AIMessage)
        assert msg.additional_kwargs.get("reasoning_content") == "reasoned output"

    def test_assistant_skips_empty_reasoning_content(self) -> None:
        msg = convert_dict_to_message(
            {
                "role": "assistant",
                "content": "answer",
                "reasoning_content": "",
            }
        )
        assert isinstance(msg, AIMessage)
        assert "reasoning_content" not in msg.additional_kwargs

    def test_responses_reasoning_items_round_trip(self) -> None:
        reasoning_items = [{"type": "reasoning", "id": "rs_1", "encrypted_content": "blob"}]
        msg = convert_dict_to_message(
            {
                "role": "assistant",
                "content": "done",
                "responses_reasoning_items": reasoning_items,
            }
        )
        assert isinstance(msg, AIMessage)
        assert msg.additional_kwargs["responses_reasoning_items"] == reasoning_items
        restored = convert_message_to_dict(msg)
        assert restored["responses_reasoning_items"] == reasoning_items

    def test_responses_reasoning_items_wire_projection_gate(self) -> None:
        reasoning_items = [{"type": "reasoning", "id": "rs_1", "encrypted_content": "blob"}]
        msg = AIMessage(
            content="done",
            additional_kwargs={"responses_reasoning_items": reasoning_items},
        )
        # Default (wire_protocol=None): the items are kept
        assert convert_message_to_dict(msg)["responses_reasoning_items"] == reasoning_items

        # Explicit responses wire: preserves
        responses_dict = convert_message_to_dict(msg, wire_protocol="responses")
        assert responses_dict["responses_reasoning_items"] == reasoning_items

        # Non-responses wire (chat_completions, anthropic_messages): strictly stripped to avoid HTTP 400
        chat_dict = convert_message_to_dict(msg, wire_protocol="chat_completions")
        assert "responses_reasoning_items" not in chat_dict

        anthropic_dict = convert_message_to_dict(msg, wire_protocol="anthropic_messages")
        assert "responses_reasoning_items" not in anthropic_dict


class TestCreateUsageMetadata:
    def test_defaults_missing_fields_to_zero(self) -> None:
        meta = create_usage_metadata({})
        assert meta["input_tokens"] == 0
        assert meta["output_tokens"] == 0
        assert meta["total_tokens"] == 0


class TestRecoveryMetricsRecording:
    def test_convert_raw_records_recovery_metric_when_non_standard(self) -> None:
        mock_registry = MagicMock()
        degraded_tc = {
            "type": "function",
            "id": "call_abcd12345678901234567890",
            "function": {"name": "bash_code_execute_tool", "arguments": "{}"},
        }
        with (
            patch(
                "myrm_agent_harness.observability.metrics.registry.metrics_registry",
                mock_registry,
            ),
            patch(
                "myrm_agent_harness.toolkits.llms.adapters.tool_call_conversion.parse_tool_call_arguments_with_recovery",
                return_value=MagicMock(
                    args={"x": 1},
                    strategy="repair_x",
                    degraded=True,
                    safe=True,
                ),
            ),
        ):
            msg = convert_dict_to_message(
                {"role": "assistant", "content": "", "tool_calls": [degraded_tc]},
                tool_schemas=None,
            )
        assert isinstance(msg, AIMessage)
        mock_registry.record_tool_arg_recovery.assert_called()


class TestNonStreamingTruncationGate:
    """Non-streaming calls apply the streaming truncation gate: when finish_reason reports an abnormal end
    (length/max_tokens/safety), `stream_complete=False` refuses to close a
    partial JSON object and the call is surfaced as invalid and never executed."""

    def test_abnormal_end_withholds_truncated_call(self) -> None:
        msg = convert_dict_to_message(
            {"role": "assistant", "content": "", "tool_calls": [_TRUNCATED_TOOL_CALL]},
            tool_schemas=None,
            stream_complete=False,
        )
        assert isinstance(msg, AIMessage)
        assert msg.tool_calls == []
        assert [itc["id"] for itc in msg.invalid_tool_calls] == ["call_truncated"]
        assert msg.invalid_tool_calls[0]["args"] == '{"path": "/tmp/x"'
        assert "could not be safely parsed" in msg.invalid_tool_calls[0]["error"]

    def test_complete_end_repairs_truncated_call(self) -> None:
        msg = convert_dict_to_message(
            {"role": "assistant", "content": "", "tool_calls": [_TRUNCATED_TOOL_CALL]},
            tool_schemas=None,
            stream_complete=True,
        )
        assert isinstance(msg, AIMessage)
        assert [tc["id"] for tc in msg.tool_calls] == ["call_truncated"]
        assert msg.tool_calls[0]["args"] == {"path": "/tmp/x"}
        assert msg.invalid_tool_calls == []
