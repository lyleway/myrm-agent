"""The approval-card summary contract: a declaration survives the copies a tool makes and reads back only as its type.

[INPUT]
- myrm_agent_harness.utils.call_summary::CallSummary, CallSummaryDeclaration, call_summary_declaration, with_call_summary (POS: the contract under test)

[OUTPUT]
Fails when a declaration is lost on a pydantic copy, when a mock or a value of another type under the same name reads as a
declaration, or when the tool does not hand back the declaration it was given.

[POS]
tests/utils/test_call_summary.py; the tool is a real langchain tool, so the pydantic field check the attribute has to get past
is the real one.
"""

from __future__ import annotations

import copy
from unittest.mock import MagicMock

from langchain_core.tools import BaseTool, tool

from myrm_agent_harness.utils.call_summary import (
    CallSummary,
    CallSummaryDeclaration,
    call_summary_declaration,
    with_call_summary,
)


async def _summarize(tool_input: dict[str, object]) -> CallSummary | None:
    return CallSummary(en="Run it", zh="运行它")


def _tool() -> BaseTool:
    @tool
    def sample_tool(value: str) -> str:
        """Echo the value."""
        return value

    return sample_tool


def test_the_declaration_attached_is_the_one_read_back() -> None:
    declaration = CallSummaryDeclaration(summarize=_summarize)
    tool = _tool()

    assert with_call_summary(tool, declaration) is tool
    assert call_summary_declaration(tool) is declaration


def test_a_copy_of_the_tool_keeps_the_declaration() -> None:
    declaration = CallSummaryDeclaration(summarize=_summarize)
    tool = with_call_summary(_tool(), declaration)

    assert call_summary_declaration(tool.model_copy()) is declaration
    assert call_summary_declaration(copy.copy(tool)) is declaration


def test_a_tool_without_one_reads_none() -> None:
    assert call_summary_declaration(_tool()) is None


def test_a_mock_reads_none_whatever_the_attribute_name() -> None:
    assert call_summary_declaration(MagicMock()) is None


def test_a_value_of_another_type_under_the_name_reads_none() -> None:
    tool = _tool()
    object.__setattr__(tool, "call_summary_declaration", "not a declaration")

    assert call_summary_declaration(tool) is None
