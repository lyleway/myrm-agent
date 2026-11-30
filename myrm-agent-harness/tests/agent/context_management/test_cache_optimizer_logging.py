"""显式缓存处理器的日志级别：一次正常运行只写 INFO，WARNING 留给需要人介入的情况。"""

from unittest.mock import patch

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from myrm_agent_harness.agent.context_management.pipeline.base import ProcessorContext
from myrm_agent_harness.agent.context_management.pipeline.processors.cache_optimizer import ExplicitCacheProcessor

LOGGER = "myrm_agent_harness.agent.context_management.pipeline.processors.cache_optimizer.logger"


def _context() -> ProcessorContext:
    messages = [
        SystemMessage(content="rules " * 400),
        HumanMessage(content="first question"),
        AIMessage(content="first answer"),
        HumanMessage(content="second question"),
    ]
    context = ProcessorContext(messages=messages, user_query="second question")
    context.metadata.update(model_name="claude-sonnet-4-5", turn_count=2)
    return context


@pytest.mark.asyncio
async def test_a_normal_run_reports_its_breakpoints_at_info() -> None:
    with patch(LOGGER) as log:
        await ExplicitCacheProcessor().process(_context())

    log.warning.assert_not_called()
    assert any("Breakpoints" in str(call.args[0]) for call in log.info.call_args_list)


@pytest.mark.asyncio
async def test_a_run_with_no_breakpoint_to_set_is_reported_at_info() -> None:
    processor = ExplicitCacheProcessor()
    with patch.object(processor, "_calculate_breakpoints", return_value=[]), patch(LOGGER) as log:
        await processor.process(_context())

    log.warning.assert_not_called()
    assert log.info.call_count == 1
