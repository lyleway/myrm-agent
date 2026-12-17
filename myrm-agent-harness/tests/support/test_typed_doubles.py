"""Unit tests for ``tests.support.typed_doubles``.

[INPUT]
- tests.support.typed_doubles::as_chat_model, coroutine_of, as_mutable (POS: present a test double to code annotated for the real type)

[OUTPUT]
- test_the_helpers_hand_back_the_object_they_were_given: a cast changes the annotation, never the object
- test_coroutine_of_returns_the_async_entry_point_of_a_structured_tool: the function the tool was built from
- test_coroutine_of_names_the_tool_that_has_no_async_entry_point: a sync-only tool and a plain tool both fail with the tool's name

[POS]
The casts are identity at run time and need no test of their own beyond that; ``coroutine_of`` is the one helper that
decides something, so what it does for a tool without an async entry point is pinned here.
"""

from __future__ import annotations

from types import MappingProxyType

import pytest
from langchain_core.tools import BaseTool, StructuredTool

from tests.support.typed_doubles import as_chat_model, as_mutable, coroutine_of


class _PlainTool(BaseTool):
    name: str = "plain_tool"
    description: str = "A tool that is not a structured tool"

    def _run(self) -> str:
        return ""


async def _answer() -> dict[str, str]:
    return {"answer": "yes"}


def test_the_helpers_hand_back_the_object_they_were_given() -> None:
    double = object()
    view = MappingProxyType({"key": "value"})

    assert as_chat_model(double) is double
    assert as_mutable(view) is view


@pytest.mark.asyncio
async def test_coroutine_of_returns_the_async_entry_point_of_a_structured_tool() -> None:
    tool = StructuredTool.from_function(coroutine=_answer, name="answer_tool", description="Answers")

    assert coroutine_of(tool) is _answer
    assert await coroutine_of(tool)() == {"answer": "yes"}


@pytest.mark.parametrize(
    "tool",
    [
        StructuredTool.from_function(func=lambda: "sync", name="sync_only_tool", description="Sync only"),
        _PlainTool(),
    ],
    ids=["structured-without-coroutine", "not-structured"],
)
def test_coroutine_of_names_the_tool_that_has_no_async_entry_point(tool: BaseTool) -> None:
    with pytest.raises(AssertionError, match=tool.name):
        coroutine_of(tool)
