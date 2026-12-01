"""Tests for token estimation covering all message token-consuming fields."""

from unittest.mock import MagicMock

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import StructuredTool

from myrm_agent_harness.utils.token_estimation import (
    SCHEMA_WRAPPER_TOKENS_PER_TOOL,
    estimate_content_tokens,
    estimate_context_tokens,
    estimate_message_tokens,
    estimate_messages_tokens,
    estimate_request_tools_tokens,
    estimate_tool_descriptions_tokens,
    estimate_tool_schema_tokens,
    estimate_tools_schema_tokens,
    tool_input_schema,
)


class TestEstimateContentTokens:
    def test_string_content(self) -> None:
        tokens = estimate_content_tokens("Hello world")
        assert tokens > 0

    def test_empty_string(self) -> None:
        assert estimate_content_tokens("") == 0

    def test_list_content_text_block(self) -> None:
        content: list[dict[str, str]] = [{"type": "text", "text": "Hello world"}]
        tokens = estimate_content_tokens(content)
        assert tokens > 0

    def test_list_content_multiple_blocks(self) -> None:
        content: list[dict[str, str]] = [
            {"type": "text", "text": "Hello"},
            {"type": "text", "text": "world"},
        ]
        tokens = estimate_content_tokens(content)
        assert tokens > 0

    def test_list_content_image_block(self) -> None:
        content: list[dict[str, object]] = [
            {"type": "image_url", "image_url": {"url": "data:image/png;base64,abc123"}},
        ]
        tokens = estimate_content_tokens(content)
        assert tokens > 0, "Image items should use fixed estimate"

    def test_list_content_unknown_block(self) -> None:
        content: list[dict[str, object]] = [
            {"type": "custom", "data": "some custom data"},
        ]
        tokens = estimate_content_tokens(content)
        assert tokens > 0, "Unknown blocks should fall back to json.dumps"


class TestEstimateMessageTokens:
    def test_human_message_includes_framing(self) -> None:
        msg = HumanMessage(content="Hello")
        content_only = estimate_content_tokens("Hello")
        full = estimate_message_tokens(msg)
        assert full > content_only, "Should include framing overhead"

    def test_system_message(self) -> None:
        msg = SystemMessage(content="You are helpful")
        tokens = estimate_message_tokens(msg)
        assert tokens > 0

    def test_ai_message_with_tool_calls(self) -> None:
        msg = AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "bash_code_execute_tool",
                    "args": {"command": "ls -la /tmp", "description": "list files"},
                    "id": "call_abc123",
                }
            ],
        )
        content_tokens = estimate_content_tokens(msg.content)
        full_tokens = estimate_message_tokens(msg)
        assert full_tokens > content_tokens + 4, (
            f"tool_calls args should add tokens: content={content_tokens}, full={full_tokens}"
        )

    def test_ai_message_with_multiple_tool_calls(self) -> None:
        msg = AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "bash_code_execute_tool",
                    "args": {"command": "echo hello"},
                    "id": "call_1",
                },
                {
                    "name": "file_read_tool",
                    "args": {"path": "/tmp/test.py", "line_range": "1-50"},
                    "id": "call_2",
                },
            ],
        )
        tokens = estimate_message_tokens(msg)
        assert tokens > 20, "Multiple tool calls should contribute significant tokens"

    def test_ai_message_without_tool_calls(self) -> None:
        msg = AIMessage(content="I'll help you with that")
        tokens = estimate_message_tokens(msg)
        content_only = estimate_content_tokens("I'll help you with that")
        assert tokens == content_only + 4, "No tool_calls = content + framing only"

    def test_tool_message_includes_metadata(self) -> None:
        msg = ToolMessage(
            content="Command output: success",
            tool_call_id="call_abc123",
            name="bash_code_execute_tool",
        )
        content_only = estimate_content_tokens("Command output: success")
        full = estimate_message_tokens(msg)
        assert full > content_only + 4, f"tool_call_id and name should add tokens: content={content_only}, full={full}"

    def test_tool_message_without_name(self) -> None:
        msg = ToolMessage(content="output", tool_call_id="call_abc123")
        tokens = estimate_message_tokens(msg)
        assert tokens > 0

    def test_ai_message_large_args(self) -> None:
        """Simulates a bash tool call with a long code argument."""
        long_code = "import os\n" * 100
        msg = AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "bash_code_execute_tool",
                    "args": {"command": long_code, "description": "run script"},
                    "id": "call_big",
                }
            ],
        )
        tokens = estimate_message_tokens(msg)
        assert tokens > 200, f"Large args should produce many tokens, got {tokens}"


class TestEstimateMessagesTokens:
    def test_mixed_conversation(self) -> None:
        messages = [
            SystemMessage(content="You are helpful"),
            HumanMessage(content="Run ls"),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "bash_code_execute_tool",
                        "args": {"command": "ls -la"},
                        "id": "call_1",
                    }
                ],
            ),
            ToolMessage(
                content="file1.txt\nfile2.txt",
                tool_call_id="call_1",
                name="bash_code_execute_tool",
            ),
            AIMessage(content="Here are the files"),
        ]
        total = estimate_messages_tokens(messages)
        assert total > 0

        content_only_total = sum(estimate_content_tokens(m.content) for m in messages)
        assert total > content_only_total, (
            f"Full estimation ({total}) should exceed content-only ({content_only_total}) "
            "due to tool_calls, metadata, and framing"
        )

    def test_empty_list(self) -> None:
        assert estimate_messages_tokens([]) == 0

    def test_tool_heavy_conversation(self) -> None:
        """30 tool calls should show significant difference vs content-only."""
        messages: list[BaseMessage] = [
            SystemMessage(content="You are an assistant"),
            HumanMessage(content="Build a project"),
        ]
        for i in range(30):
            messages.append(
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "bash_code_execute_tool",
                            "args": {
                                "command": f"echo 'step {i}' && npm install package-{i}",
                                "description": f"Install package {i}",
                            },
                            "id": f"call_{i}",
                        }
                    ],
                )
            )
            messages.append(
                ToolMessage(
                    content=f"Successfully installed package-{i}",
                    tool_call_id=f"call_{i}",
                    name="bash_code_execute_tool",
                )
            )

        total = estimate_messages_tokens(messages)
        content_only = sum(estimate_content_tokens(m.content) for m in messages)
        diff = total - content_only

        assert diff > 1000, (
            f"30 tool calls should add >1000 tokens from args+metadata+framing, "
            f"got diff={diff} (total={total}, content_only={content_only})"
        )


class TestEstimateContextTokens:
    def test_includes_bound_tool_overhead(self) -> None:
        messages: list[BaseMessage] = [HumanMessage(content="hello")]
        base = estimate_messages_tokens(messages)
        with_tools = estimate_context_tokens(messages, bound_tool_overhead_tokens=500)
        assert with_tools == base + 500

    def test_max_provider_prompt_tokens(self) -> None:
        messages: list[BaseMessage] = [HumanMessage(content="x")]
        estimated = estimate_context_tokens(messages, bound_tool_overhead_tokens=100)
        aligned = estimate_context_tokens(
            messages,
            bound_tool_overhead_tokens=100,
            last_provider_prompt_tokens=estimated + 1000,
        )
        assert aligned == estimated + 1000

    def test_bound_tools_wrapper_budget(self) -> None:
        tool = MagicMock()
        tool.description = "demo tool"
        assert estimate_tool_descriptions_tokens([tool]) > SCHEMA_WRAPPER_TOKENS_PER_TOOL

    def test_bound_tools_empty_returns_zero(self) -> None:
        assert estimate_tool_descriptions_tokens([]) == 0

    def test_bound_tools_without_description(self) -> None:
        tool = MagicMock()
        tool.description = None
        assert estimate_tool_descriptions_tokens([tool]) == SCHEMA_WRAPPER_TOKENS_PER_TOOL


class TestEstimateToolsSchemaTokens:
    """The cost of a tool list is the sum of what its tools cost, so servers and services can be weighed together."""

    @staticmethod
    def _tool(name: str, description_size: int) -> StructuredTool:
        return StructuredTool.from_function(func=lambda q="": q, name=name, description="x" * description_size)

    def test_an_empty_list_costs_nothing(self) -> None:
        assert estimate_tools_schema_tokens([]) == 0

    def test_the_cost_is_the_sum_of_the_tools(self) -> None:
        tools = [self._tool(f"t{n}", 40) for n in range(3)]
        assert estimate_tools_schema_tokens(tools) == sum(estimate_tool_schema_tokens(tool) for tool in tools) > 0

    def test_more_tools_cost_more(self) -> None:
        few = [self._tool(f"t{n}", 40) for n in range(3)]
        many = [self._tool(f"t{n}", 40) for n in range(10)]
        assert estimate_tools_schema_tokens(many) > estimate_tools_schema_tokens(few)

    def test_a_longer_description_costs_more(self) -> None:
        assert estimate_tools_schema_tokens([self._tool("l", 500)]) > estimate_tools_schema_tokens(
            [self._tool("s", 10)]
        )

    def test_a_tool_without_an_input_schema_still_costs_its_name_and_description(self) -> None:
        tool = MagicMock()
        tool.name = "broken"
        tool.description = "no schema"
        del tool.get_input_schema
        assert estimate_tools_schema_tokens([tool]) > 0


class TestEstimateRequestToolsTokens:
    """``estimate_request_tools_tokens`` feeds the GUI breakdown and compress preflight.

    The GUI labels these rows as "… tools schema", so the estimate covers the
    name+description+parameters payload the provider receives.
    """

    def test_empty_returns_zero(self) -> None:
        assert estimate_request_tools_tokens([]) == 0

    def test_base_tool_matches_full_schema(self) -> None:
        tool = StructuredTool.from_function(func=lambda: "ok", name="demo_tool", description="a real BaseTool")
        assert estimate_request_tools_tokens([tool]) == estimate_tool_schema_tokens(tool)

    def test_openai_function_dict_matches_full_schema(self) -> None:
        tool = {"function": {"name": "f", "description": "described via function"}}
        assert estimate_request_tools_tokens([tool]) == estimate_tool_schema_tokens(tool)

    def test_plain_description_dict_matches_full_schema(self) -> None:
        tool = {"description": "described directly"}
        assert estimate_request_tools_tokens([tool]) == estimate_tool_schema_tokens(tool)

    def test_descriptionless_object_is_an_empty_schema(self) -> None:
        assert estimate_request_tools_tokens([object()]) == estimate_tool_schema_tokens(object())

    def test_non_string_description_is_ignored(self) -> None:
        tool = {"description": 123}
        assert estimate_request_tools_tokens([tool]) == estimate_tool_schema_tokens(tool)

    def test_parameter_schema_is_counted(self) -> None:
        minimal = {
            "function": {
                "name": "f",
                "description": "d",
                "parameters": {"type": "object", "properties": {}},
            }
        }
        rich = {
            "function": {
                "name": "f",
                "description": "d",
                "parameters": {
                    "type": "object",
                    "properties": {"q": {"type": "string", "description": "explain " * 40}},
                },
            }
        }
        assert estimate_request_tools_tokens([rich]) > estimate_request_tools_tokens([minimal])


class TestToolSchemaBudget:
    def test_large_tool_schema_is_included_in_context_budget(self) -> None:
        """A 12k tool surface must not be hidden by a small message list."""
        messages: list[BaseMessage] = [HumanMessage(content="x")]
        estimated = estimate_context_tokens(messages, bound_tool_overhead_tokens=12_000)
        assert estimated > 12_000

    def test_schema_estimate_is_not_description_only(self) -> None:
        tool = {
            "function": {
                "name": "f",
                "description": "short",
                "parameters": {
                    "type": "object",
                    "properties": {"q": {"type": "string", "description": "detail " * 60}},
                },
            }
        }
        description_only = SCHEMA_WRAPPER_TOKENS_PER_TOOL
        assert estimate_request_tools_tokens([tool]) > description_only


class TestToolInputSchemaBranches:
    def test_native_dict_schema_is_used_verbatim(self) -> None:
        tool = MagicMock()
        tool.args_schema = {"type": "object", "properties": {"q": {"type": "string"}}}
        assert tool_input_schema(tool) == tool.args_schema

    def test_malformed_tool_returns_empty_schema(self) -> None:
        tool = MagicMock()
        tool.args_schema = None
        tool.get_input_schema.side_effect = RuntimeError("boom")
        assert tool_input_schema(tool) == {}

    def test_a_schema_class_that_cannot_render_json_schema_returns_empty_schema(self) -> None:
        tool = MagicMock()
        tool.args_schema = None
        tool.get_input_schema.return_value = dict
        assert tool_input_schema(tool) == {}

    def test_only_a_real_pydantic_model_is_asked_for_its_json_schema(self) -> None:
        class LooksLikeAModel:
            @classmethod
            def model_json_schema(cls) -> dict[str, object]:
                return {"type": "object", "properties": {"q": {"type": "string"}}}

        tool = MagicMock()
        tool.args_schema = None
        tool.get_input_schema.return_value = LooksLikeAModel
        assert tool_input_schema(tool) == {}
