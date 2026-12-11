"""Tests for FilterProcessor."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from myrm_agent_harness.agent.context_management.infra.schemas import ToolProtectionConfig
from myrm_agent_harness.agent.context_management.pipeline.base import ProcessorContext
from myrm_agent_harness.agent.context_management.pipeline.processors import filter_processor as filter_processor_module
from myrm_agent_harness.agent.context_management.pipeline.processors.filter_processor import FilterProcessor
from myrm_agent_harness.core.context_vars import chat_id_var, workspace_root_var

_FILTER_LOGGER = filter_processor_module.__name__


def _filter_warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == _FILTER_LOGGER and r.levelno >= logging.WARNING]


def _make_context(messages: list, user_query: str = "test", llm: object | None = None, **kwargs) -> ProcessorContext:
    return ProcessorContext(messages=messages, user_query=user_query, llm=llm, **kwargs)


@contextmanager
def _evicted_scope(workspace: str, chat_id: str) -> Iterator[None]:
    """Bind the ContextVars that decide whether evicted output can be persisted."""
    workspace_token = workspace_root_var.set(workspace)
    chat_token = chat_id_var.set(chat_id)
    try:
        yield
    finally:
        workspace_root_var.reset(workspace_token)
        chat_id_var.reset(chat_token)


class TestFilterProcessor:
    def test_name(self) -> None:
        fp = FilterProcessor()
        assert fp.name == "filter"

    @pytest.mark.asyncio
    async def test_should_process_no_tool_messages(self) -> None:
        fp = FilterProcessor()
        ctx = _make_context([HumanMessage(content="hi"), AIMessage(content="hello")])
        assert await fp.should_process(ctx) is False

    @pytest.mark.asyncio
    async def test_should_process_small_tool_result(self) -> None:
        fp = FilterProcessor()
        ctx = _make_context([ToolMessage(content="short result", tool_call_id="t1")])
        assert await fp.should_process(ctx) is False

    @pytest.mark.asyncio
    async def test_should_process_large_tool_result(self) -> None:
        fp = FilterProcessor()
        large_content = "word " * 25_000  # ~25k tokens
        ctx = _make_context([ToolMessage(content=large_content, tool_call_id="t1")])
        assert await fp.should_process(ctx) is True

    @pytest.mark.asyncio
    async def test_should_process_non_string_content(self) -> None:
        fp = FilterProcessor()
        msg = ToolMessage(content="", tool_call_id="t1")
        msg.content = 12345
        ctx = _make_context([msg])
        assert await fp.should_process(ctx) is False

    @pytest.mark.asyncio
    async def test_process_skips_resume_session(self) -> None:
        fp = FilterProcessor()
        large_content = "word " * 25_000
        ctx = _make_context([ToolMessage(content=large_content, tool_call_id="t1")], is_resume=True)
        result = await fp.process(ctx)
        assert result.messages[0].content == large_content

    @pytest.mark.asyncio
    async def test_process_skips_hitl_session(self) -> None:
        fp = FilterProcessor()
        large_content = "word " * 25_000
        ctx = _make_context(
            [ToolMessage(content=large_content, tool_call_id="t1")], merged_context={"hitl_session_active": True}
        )
        result = await fp.process(ctx)
        assert result.messages[0].content == large_content

    @pytest.mark.asyncio
    async def test_process_filters_large_tool_output(self) -> None:
        fp = FilterProcessor()
        large_content = "word " * 25_000
        ctx = _make_context([ToolMessage(content=large_content, tool_call_id="t1", name="some_tool")])

        mock_result = AsyncMock()
        mock_result.return_value = type("R", (), {"estimated_tokens": 5000, "structured_summary": "summary"})()

        with (
            patch(
                "myrm_agent_harness.agent.context_management.pipeline.processors.filter_processor.persist_large_tool_output",
                new_callable=AsyncMock,
                return_value="/tmp/saved.txt",
            ),
            patch(
                "myrm_agent_harness.agent.context_management.pipeline.processors.filter_processor.create_filtered_result",
                new_callable=AsyncMock,
                return_value=type("R", (), {"estimated_tokens": 5000, "structured_summary": "summary"})(),
            ),
            patch(
                "myrm_agent_harness.agent.context_management.pipeline.processors.filter_processor.format_filtered_message",
                return_value="[Filtered] summary /tmp/saved.txt",
            ),
        ):
            result = await fp.process(ctx)
            assert result.messages[0].content == "[Filtered] summary /tmp/saved.txt"
            assert result.tokens_saved == 5000

    @pytest.mark.asyncio
    async def test_process_protects_tool(self) -> None:
        protection = ToolProtectionConfig(business_protected={"critical_tool"})
        fp = FilterProcessor(protection_config=protection)
        large_content = "word " * 25_000
        ctx = _make_context([ToolMessage(content=large_content, tool_call_id="t1", name="critical_tool")])

        result = await fp.process(ctx)
        assert result.messages[0].content == large_content
        assert any("protected_tools" in op for op in result.operations)

    @pytest.mark.asyncio
    async def test_process_no_llm_warning(self) -> None:
        fp = FilterProcessor()
        large_content = "word " * 25_000
        ctx = _make_context([ToolMessage(content=large_content, tool_call_id="t1", name="tool")], llm=None)

        with (
            patch(
                "myrm_agent_harness.agent.context_management.pipeline.processors.filter_processor.persist_large_tool_output",
                new_callable=AsyncMock,
                return_value="/tmp/saved.txt",
            ),
            patch(
                "myrm_agent_harness.agent.context_management.pipeline.processors.filter_processor.create_filtered_result",
                new_callable=AsyncMock,
                return_value=type("R", (), {"estimated_tokens": 3000, "structured_summary": "s"})(),
            ),
            patch(
                "myrm_agent_harness.agent.context_management.pipeline.processors.filter_processor.format_filtered_message",
                return_value="[Filtered]",
            ),
        ):
            result = await fp.process(ctx)
            assert result.tokens_saved == 3000

    @pytest.mark.asyncio
    async def test_process_retains_failed_tool_with_structure_trim(self) -> None:
        fp = FilterProcessor()
        error_body = ("Traceback (most recent call last):\nValueError: boom\n" + "detail line\n") * 800
        ctx = _make_context(
            [
                ToolMessage(
                    content=error_body,
                    tool_call_id="call_failed",
                    name="some_tool",
                )
            ],
            metadata={
                "compression_intent": {
                    "failed_tool_call_ids": ["call_failed"],
                }
            },
        )

        with (
            patch(
                "myrm_agent_harness.agent.context_management.pipeline.processors.filter_processor.persist_large_tool_output",
                new_callable=AsyncMock,
                return_value="/tmp/saved.txt",
            ),
            patch(
                "myrm_agent_harness.agent.context_management.pipeline.processors.filter_processor.create_filtered_result",
                new_callable=AsyncMock,
            ) as mock_llm_filter,
        ):
            result = await fp.process(ctx)
            mock_llm_filter.assert_not_called()
            assert "RETAINED TOOL OUTPUT" in str(result.messages[0].content)
            assert "Traceback" in str(result.messages[0].content)
            assert "ValueError" in str(result.messages[0].content)

    @pytest.mark.asyncio
    async def test_process_retains_focus_file_tool_with_structure_trim(self) -> None:
        fp = FilterProcessor()
        large_body = ("Read myrm-agent-server/app/main.py\n" + "line\n") * 1200
        ctx = _make_context(
            [
                ToolMessage(
                    content=large_body,
                    tool_call_id="call_read",
                    name="grep_tool",
                )
            ],
            metadata={
                "compression_intent": {
                    "focus_files": ["myrm-agent-server/app/main.py"],
                }
            },
        )

        with (
            patch(
                "myrm_agent_harness.agent.context_management.pipeline.processors.filter_processor.persist_large_tool_output",
                new_callable=AsyncMock,
                return_value="/tmp/saved.txt",
            ),
            patch(
                "myrm_agent_harness.agent.context_management.pipeline.processors.filter_processor.create_filtered_result",
                new_callable=AsyncMock,
            ) as mock_llm_filter,
        ):
            result = await fp.process(ctx)
            mock_llm_filter.assert_not_called()
            assert "RETAINED TOOL OUTPUT" in str(result.messages[0].content)
            assert "myrm-agent-server/app/main.py" in str(result.messages[0].content)

    @pytest.mark.asyncio
    async def test_process_retains_focus_file_when_path_only_in_tool_args(self) -> None:
        fp = FilterProcessor()
        large_body = "import os\n" + ("def handler() -> None:\n    pass\n" * 900)
        ctx = _make_context(
            [
                HumanMessage(content="review login module"),
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "call_read",
                            "name": "grep_tool",
                            "args": {"pattern": "TODO", "path": "src/auth/login.py"},
                        }
                    ],
                ),
                ToolMessage(
                    content=large_body,
                    tool_call_id="call_read",
                    name="grep_tool",
                ),
            ],
            metadata={
                "compression_intent": {
                    "focus_files": ["src/auth/login.py"],
                }
            },
        )

        with (
            patch(
                "myrm_agent_harness.agent.context_management.pipeline.processors.filter_processor.persist_large_tool_output",
                new_callable=AsyncMock,
                return_value="/tmp/saved.txt",
            ),
            patch(
                "myrm_agent_harness.agent.context_management.pipeline.processors.filter_processor.create_filtered_result",
                new_callable=AsyncMock,
            ) as mock_llm_filter,
        ):
            result = await fp.process(ctx)
            mock_llm_filter.assert_not_called()
            tool_msg = result.messages[2]
            assert "RETAINED TOOL OUTPUT" in str(tool_msg.content)
            assert "import os" in str(tool_msg.content)

    @pytest.mark.asyncio
    async def test_process_retains_goal_hint_when_signal_only_in_tool_args(self) -> None:
        fp = FilterProcessor()
        large_body = "stdout chunk\n" + ("line output without error markers\n" * 1500)
        ctx = _make_context(
            [
                HumanMessage(content="fix login timeout"),
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "id": "call_bash",
                            "name": "bash_code_execute_tool",
                            "args": {"command": "pytest tests/test_login_timeout.py -q"},
                        }
                    ],
                ),
                ToolMessage(
                    content=large_body,
                    tool_call_id="call_bash",
                    name="bash_code_execute_tool",
                ),
            ],
            metadata={
                "compression_intent": {
                    "user_goal_hint": "fix login timeout issue",
                }
            },
        )

        with (
            patch(
                "myrm_agent_harness.agent.context_management.pipeline.processors.filter_processor.persist_large_tool_output",
                new_callable=AsyncMock,
                return_value="/tmp/saved.txt",
            ),
            patch(
                "myrm_agent_harness.agent.context_management.pipeline.processors.filter_processor.create_filtered_result",
                new_callable=AsyncMock,
            ) as mock_llm_filter,
        ):
            result = await fp.process(ctx)
            mock_llm_filter.assert_not_called()
            tool_msg = result.messages[2]
            assert "RETAINED TOOL OUTPUT" in str(tool_msg.content)
            assert "stdout chunk" in str(tool_msg.content)

    @pytest.mark.asyncio
    async def test_aggregate_does_not_mutate_medium_messages(self) -> None:
        """Medium tool results below single-message threshold stay intact.

        Ensures prefix cache stability: multiple medium ToolMessages whose
        combined size exceeds 15k tokens must NOT be truncated, preserving
        the prompt prefix for LLM cache hits.
        """
        fp = FilterProcessor()
        medium_chunk = "word " * 3_500
        ctx = _make_context(
            [
                HumanMessage(content="hi"),
                AIMessage(
                    content="parallel",
                    tool_calls=[
                        {"id": "t1", "name": "grep_tool", "args": {}},
                        {"id": "t2", "name": "grep_tool", "args": {}},
                        {"id": "t3", "name": "grep_tool", "args": {}},
                        {"id": "t4", "name": "grep_tool", "args": {}},
                        {"id": "t5", "name": "grep_tool", "args": {}},
                    ],
                ),
                ToolMessage(content=medium_chunk, tool_call_id="t1", name="grep_tool"),
                ToolMessage(content=medium_chunk, tool_call_id="t2", name="grep_tool"),
                ToolMessage(content=medium_chunk, tool_call_id="t3", name="grep_tool"),
                ToolMessage(content=medium_chunk, tool_call_id="t4", name="grep_tool"),
                ToolMessage(content=medium_chunk, tool_call_id="t5", name="grep_tool"),
            ]
        )

        result = await fp.process(ctx)

        tool_msgs = [m for m in result.messages if isinstance(m, ToolMessage)]
        for msg in tool_msgs:
            assert msg.content == medium_chunk, "Medium message was mutated — prefix cache would break"
        assert result.tokens_saved == 0

    @pytest.mark.asyncio
    async def test_process_skips_zero_savings_single_tool(self) -> None:
        fp = FilterProcessor()
        large_content = "word " * 25_000
        ctx = _make_context([ToolMessage(content=large_content, tool_call_id="t1", name="some_tool")])

        with (
            patch(
                "myrm_agent_harness.agent.context_management.pipeline.processors.filter_processor.persist_large_tool_output",
                new_callable=AsyncMock,
                return_value="/tmp/saved.txt",
            ),
            patch(
                "myrm_agent_harness.agent.context_management.pipeline.processors.filter_processor.create_filtered_result",
                new_callable=AsyncMock,
                return_value=type("R", (), {"estimated_tokens": 0, "structured_summary": "summary"})(),
            ),
            patch(
                "myrm_agent_harness.agent.context_management.pipeline.processors.filter_processor.format_filtered_message",
                return_value="[Filtered]",
            ),
        ):
            result = await fp.process(ctx)

        assert result.tokens_saved == 0
        assert result.messages[0].content == "[Filtered]"


class TestFilteredOutputRecovery:
    """The agent is only sent to a saved copy when one exists (real persistence, no mocks)."""

    @staticmethod
    def _large_tool_context() -> ProcessorContext:
        return _make_context([ToolMessage(content="word " * 25_000, tool_call_id="t1", name="some_tool")])

    @pytest.mark.asyncio
    async def test_saved_output_points_the_read_suggestions_at_the_saved_file(self, tmp_path: Path) -> None:
        with _evicted_scope(str(tmp_path), "chat-1"):
            result = await FilterProcessor().process(self._large_tool_context())

        saved = list((tmp_path / ".context" / "chat-1" / "evicted").glob("*.txt"))
        assert len(saved) == 1
        rel_path = f".context/chat-1/evicted/{saved[0].name}"
        message = str(result.messages[0].content)
        assert f'file_read_tool(paths=["{rel_path}"])' in message
        assert f"Full output saved to: {rel_path}" in message
        assert 'paths=[""' not in message

    @pytest.mark.asyncio
    async def test_unsaved_output_says_no_copy_exists_instead_of_pointing_at_a_phantom_file(
        self, tmp_path: Path
    ) -> None:
        with _evicted_scope(str(tmp_path), ""):
            result = await FilterProcessor().process(self._large_tool_context())

        assert not (tmp_path / ".context").exists()
        message = str(result.messages[0].content)
        assert "NO SAVED COPY" in message
        assert "No copy of the full output was saved" in message
        for phantom in ("TO GET FULL CONTENT", "Full output saved to", "saved path below", "file_read_tool(paths"):
            assert phantom not in message

    @pytest.mark.asyncio
    async def test_unsaved_retained_error_output_does_not_claim_a_copy_on_disk(self, tmp_path: Path) -> None:
        error_body = ("Traceback (most recent call last):\nValueError: boom\n" + "detail line\n") * 800
        context = _make_context(
            [ToolMessage(content=error_body, tool_call_id="call_failed", name="some_tool")],
            metadata={"compression_intent": {"failed_tool_call_ids": ["call_failed"]}},
        )
        with _evicted_scope(str(tmp_path), ""):
            result = await FilterProcessor().process(context)

        message = str(result.messages[0].content)
        assert "RETAINED TOOL OUTPUT" in message
        assert "ValueError" in message
        assert "preserved on disk" not in message
        assert "no full copy was saved" in message


class TestProtectedToolResultsPassThrough:
    """A filter-protected tool's oversized result reaches the model as it came (real persistence, no mocks)."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("tool", ["web_search_tool", "web_fetch_tool", "file_read_tool"])
    async def test_an_oversized_result_is_left_untouched_with_no_copy_and_no_model_call(
        self, tmp_path: Path, tool: str
    ) -> None:
        body = "word " * 25_000
        llm = AsyncMock()
        context = _make_context([ToolMessage(content=body, tool_call_id="t1", name=tool)], llm=llm)

        with _evicted_scope(str(tmp_path), "chat-1"):
            result = await FilterProcessor().process(context)

        assert result.messages[0].content == body
        assert result.tokens_saved == 0
        assert not (tmp_path / ".context").exists()
        assert llm.mock_calls == []

    @pytest.mark.asyncio
    async def test_a_protected_result_stays_whole_next_to_a_filtered_one(self, tmp_path: Path) -> None:
        """Also the control for the test above: the same setup does rewrite and save an unprotected tool's result."""
        body = "word " * 25_000
        context = _make_context(
            [
                ToolMessage(content=body, tool_call_id="t1", name="web_search_tool"),
                ToolMessage(content=body, tool_call_id="t2", name="some_tool"),
            ]
        )

        with _evicted_scope(str(tmp_path), "chat-1"):
            result = await FilterProcessor().process(context)

        assert result.messages[0].content == body
        assert result.messages[1].content != body
        assert len(list((tmp_path / ".context" / "chat-1" / "evicted").glob("*.txt"))) == 1

    @pytest.mark.asyncio
    @pytest.mark.parametrize("tool", ["web_search_tool", "file_read_tool"])
    async def test_a_pass_that_only_skips_protected_tools_logs_no_warning(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture, tool: str
    ) -> None:
        """The result stays in context for the rest of the turn, so this pass repeats on every model call."""
        body = "word " * 25_000
        protected_only = _make_context([ToolMessage(content=body, tool_call_id="t1", name=tool)], llm=AsyncMock())
        filtered = _make_context([ToolMessage(content=body, tool_call_id="t1", name="some_tool")])

        with caplog.at_level(logging.WARNING, logger=_FILTER_LOGGER), _evicted_scope(str(tmp_path), "chat-1"):
            await FilterProcessor().process(protected_only)
            assert _filter_warnings(caplog) == []
            await FilterProcessor().process(filtered)

        assert any("过滤 1 个" in message for message in _filter_warnings(caplog))
