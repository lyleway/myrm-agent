"""Each pruning stage reads its own protection set.

The web tools skip the generic filter, but the cache-TTL prune and the active prune still archive their old results;
file reads, skills and plans keep the protection they had in each stage.
"""

from __future__ import annotations

import time
from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage

from myrm_agent_harness.agent.context_management.infra.schemas import CacheTtlPruneConfig
from myrm_agent_harness.agent.context_management.pipeline.base import ProcessorContext
from myrm_agent_harness.agent.context_management.pipeline.processors.active_tool_result_prune_processor import (
    ActiveToolResultPruneProcessor,
)
from myrm_agent_harness.agent.context_management.pipeline.processors.cache_ttl_prune_processor import (
    CacheTtlPruneProcessor,
)

_BODY = "Y" * 5000


def _context(messages: list[BaseMessage], metadata: dict[str, object] | None = None) -> ProcessorContext:
    return ProcessorContext(
        messages=messages, user_query="test", chat_id="chat-1", metadata=metadata or {}, merged_context={}
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tool", "pruned"),
    [
        ("web_search_tool", True),
        ("web_fetch_tool", True),
        ("file_read_tool", False),
        ("skill_select_tool", False),
        ("todo_write", False),
    ],
)
async def test_cache_ttl_prune_archives_web_results_but_not_the_ttl_protected_tools(tool: str, pruned: bool) -> None:
    config = CacheTtlPruneConfig(
        soft_trim_ratio=0.01, hard_clear_ratio=0.02, min_prunable_tokens=100, keep_last_assistant_turns=0
    )
    processor = CacheTtlPruneProcessor(config=config, max_context_tokens=10000)
    context = _context(
        [HumanMessage(content="hi"), ToolMessage(content=_BODY, tool_call_id="tc1", name=tool)],
        metadata={"last_activity_time": time.time() - 400},
    )

    result = await processor.process(context)

    assert (result.messages[1].content != _BODY) is pruned


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tool", "archived"),
    [
        ("web_search_tool", True),
        ("web_fetch_tool", True),
        ("file_read_tool", True),
        ("skill_select_tool", False),
        ("todo_write", False),
    ],
)
async def test_active_prune_archives_web_results_but_not_skill_and_plan_results(tool: str, archived: bool) -> None:
    offload = AsyncMock(return_value="/archive/test.gz")
    processor = ActiveToolResultPruneProcessor(threshold_tokens=100, keep_recent_calls=2, on_prune_offload=offload)
    messages: list[BaseMessage] = [HumanMessage(content="hi")]
    for step in range(3):
        name = tool if step == 0 else "grep_tool"
        messages.append(AIMessage(content="", tool_calls=[{"id": f"tc{step}", "name": name, "args": {}}]))
        messages.append(
            ToolMessage(content="x " * 12_000 if step == 0 else "small", tool_call_id=f"tc{step}", name=name)
        )

    result = await processor.process(_context(messages))

    assert ("[Tool result archived" in str(result.messages[2].content)) is archived
