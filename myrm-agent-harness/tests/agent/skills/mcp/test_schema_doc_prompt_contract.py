"""Prompt-contract tests for generated MCP function documentation."""

from __future__ import annotations

from myrm_agent_harness.agent.meta_tools.bash._tool.tool_description import TOOL_DESCRIPTION_EN
from myrm_agent_harness.agent.skills.mcp.core_generator import SKILL_USAGE_TEMPLATE
from myrm_agent_harness.agent.skills.mcp.schema_doc_utils import TOOL_DOC_TEMPLATE
from myrm_agent_harness.agent.skills.mcp.schema_examples import build_call_example_section
from myrm_agent_harness.agent.skills.mcp.schema_returns import build_returns_section


def test_function_example_awaits_async_mcp_proxy() -> None:
    input_schema = {
        "type": "object",
        "properties": {"query": {"type": "string", "examples": ["hello"]}},
        "required": ["query"],
    }
    rendered = TOOL_DOC_TEMPLATE.format(
        tool_name="search",
        skill_name="demo_skill",
        tool_desc="Search records.",
        params_section="## Parameters\n\nNo parameters required.",
        returns_section=build_returns_section(None),
        call_example_section=build_call_example_section("demo_skill", "search", input_schema),
    )

    assert 'result = await search(query="hello")' in rendered
    assert "result = search(" not in rendered


def test_mcp_prompts_require_await_for_async_functions() -> None:
    assert "MCP functions are async" in SKILL_USAGE_TEMPLATE
    assert "a call without `await` returns a coroutine, not data" in SKILL_USAGE_TEMPLATE


def test_mcp_prompts_distinguish_parsed_values_from_known_fields() -> None:
    assert "only access fields explicitly documented" in SKILL_USAGE_TEMPLATE
    assert "Only access fields explicitly documented" in build_returns_section(None)
    assert "do NOT `json.loads()`" in SKILL_USAGE_TEMPLATE


def test_mcp_usage_prompt_omits_runtime_noise() -> None:
    assert "sandbox blocks it" not in SKILL_USAGE_TEMPLATE
    assert "~500ms" not in SKILL_USAGE_TEMPLATE
    assert "thousands of tokens" not in SKILL_USAGE_TEMPLATE
    assert "built-in PTC" not in SKILL_USAGE_TEMPLATE
    assert "func_a" not in SKILL_USAGE_TEMPLATE
    assert "item['name']" not in SKILL_USAGE_TEMPLATE


def test_mcp_skill_usage_template_owns_workflow_sop() -> None:
    """MCP-specific workflow must live in Skill usage template, not bash tool."""
    assert "/mcp/{skill_name}/<function_name>.md" in SKILL_USAGE_TEMPLATE
    assert "file_read_tool" in SKILL_USAGE_TEMPLATE
    assert "bash_code_execute_tool" in SKILL_USAGE_TEMPLATE
    assert "ONE `bash_code_execute_tool`" in SKILL_USAGE_TEMPLATE
    assert "timeout=120" in SKILL_USAGE_TEMPLATE
    assert "OBSERVATION" in SKILL_USAGE_TEMPLATE
    assert "[RESULT]" in SKILL_USAGE_TEMPLATE


def test_mcp_usage_template_does_not_force_a_doc_read() -> None:
    """L3 is optional: reading docs must not be a precondition for writing the call."""
    assert "Do NOT start bash until" not in SKILL_USAGE_TEMPLATE
    assert "Get docs first" not in SKILL_USAGE_TEMPLATE


def test_mcp_usage_template_batches_independent_and_unknown_shapes() -> None:
    """Weak models must batch independent calls and may observe unknown shapes in-block."""
    assert "Batch every call that can run in that block" in SKILL_USAGE_TEMPLATE
    assert "including independent calls and calls whose exact return shape is unknown" in SKILL_USAGE_TEMPLATE
    assert "Do not split merely because a return shape is undocumented" in SKILL_USAGE_TEMPLATE
    assert "do not call a lookup tool just to discover" in SKILL_USAGE_TEMPLATE
    assert "Emit `[RESULT]` only after the last dependent call" in SKILL_USAGE_TEMPLATE


def test_returns_fallback_observes_an_unknown_shape_in_the_same_block() -> None:
    """The undocumented-shape fallback gives the instruction the usage template and the bash description give.

    The model prints the real value and keeps going in the same block; a split is allowed only when later arguments
    cannot be built without seeing the result.
    """
    fallback = build_returns_section(None)

    assert "[OBSERVATION]" in fallback
    assert "continue in the same block" in fallback
    assert "later call" not in fallback
    assert "never index a field you have not seen documented or printed" in fallback
    assert "Split only when later arguments cannot be built without seeing the result" in fallback


def test_the_unknown_shape_rule_reads_the_same_in_the_fallback_and_the_bash_description() -> None:
    """Both texts reach the model next to each other; a rule edited in one place only would contradict the other."""
    rule = "index a field you have not seen documented or printed"

    assert rule in build_returns_section(None)
    assert rule in TOOL_DESCRIPTION_EN
