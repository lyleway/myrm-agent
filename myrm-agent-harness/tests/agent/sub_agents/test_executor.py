"""Tests for sub_agents/executor.py — execution logic and retry mechanism."""

from __future__ import annotations

from typing import ClassVar
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from myrm_agent_harness.agent.sub_agents.executor import SubagentExecutor
from myrm_agent_harness.agent.sub_agents.types import (
    SubagentConfig,
    SubAgentResult,
    SubAgentStatus,
)


@pytest.fixture
def basic_config():
    """Basic subagent config for testing."""
    return SubagentConfig(
        system_prompt="system",
        budget_tokens=10000,
        max_result_tokens=5000,
        timeout_seconds=60,
        max_retries=2,
        retry_backoff_seconds=1,
    )


@pytest.fixture
def executor():
    """Create executor instance."""
    return SubagentExecutor()


class TestExecutorInit:
    """Test SubagentExecutor initialization."""

    def test_init_creates_executor(self, executor):
        assert executor is not None


class TestRetryLogic:
    """Test retry mechanism."""

    @pytest.mark.asyncio
    async def test_single_attempt_success(self, executor, basic_config):
        """Test successful execution without retry."""
        parent_agent = MagicMock()
        cancel_flags = {}
        children_agents = {}
        children_steering = {}

        # Mock _run_single_attempt to return success
        with patch.object(executor, "_run_single_attempt", new_callable=AsyncMock) as mock_attempt:
            mock_result = SubAgentResult(
                success=True,
                task_id="test-task",
                agent_type="system",
                result="done",
                completed_at=0.0,
                status=SubAgentStatus.COMPLETED,
            )
            mock_attempt.return_value = mock_result

            result = await executor.run_with_retry(
                task_id="test-task",
                agent_type="system",
                task_description="test",
                config=basic_config,
                context={},
                tool_registry_getter=lambda: [],
                start_time=0.0,
                parent_agent=parent_agent,
                cancel_flags=cancel_flags,
                children_agents=children_agents,
                children_steering=children_steering,
            )

            assert result.success is True
            assert mock_attempt.call_count == 1  # Only one attempt needed

    @pytest.mark.asyncio
    async def test_retry_on_failure(self, executor, basic_config):
        """Test retry mechanism on failure."""
        parent_agent = MagicMock()
        cancel_flags = {}
        children_agents = {}
        children_steering = {}

        # Mock _run_single_attempt to fail once then succeed
        with patch.object(executor, "_run_single_attempt", new_callable=AsyncMock) as mock_attempt:
            mock_attempt.side_effect = [
                Exception("First attempt failed"),
                SubAgentResult(
                    success=True,
                    task_id="test-task",
                    agent_type="system",
                    result="done",
                    completed_at=0.0,
                    status=SubAgentStatus.COMPLETED,
                ),
            ]

            result = await executor.run_with_retry(
                task_id="test-task",
                agent_type="system",
                task_description="test",
                config=basic_config,
                context={},
                tool_registry_getter=lambda: [],
                start_time=0.0,
                parent_agent=parent_agent,
                cancel_flags=cancel_flags,
                children_agents=children_agents,
                children_steering=children_steering,
            )

            assert result.success is True
            assert mock_attempt.call_count == 2  # Retry once

    @pytest.mark.asyncio
    async def test_max_retries_exceeded(self, executor, basic_config):
        """Test that max retries limit is respected."""
        parent_agent = MagicMock()
        cancel_flags = {}
        children_agents = {}
        children_steering = {}

        # Mock _run_single_attempt to always fail
        with patch.object(executor, "_run_single_attempt", new_callable=AsyncMock) as mock_attempt:
            mock_attempt.side_effect = Exception("Always fails")

            result = await executor.run_with_retry(
                task_id="test-task",
                agent_type="system",
                task_description="test",
                config=basic_config,
                context={},
                tool_registry_getter=lambda: [],
                start_time=0.0,
                parent_agent=parent_agent,
                cancel_flags=cancel_flags,
                children_agents=children_agents,
                children_steering=children_steering,
            )

            assert result.success is False
            assert result.status == SubAgentStatus.FAILED
            assert mock_attempt.call_count == basic_config.max_retries

    @pytest.mark.asyncio
    async def test_zero_retries_returns_failed(self, executor):
        """max_retries=0 should immediately return FAILED without any attempt."""
        config = SubagentConfig(system_prompt="s", max_retries=0)
        parent_agent = MagicMock()

        result = await executor.run_with_retry(
            task_id="t1",
            agent_type="sys",
            task_description="d",
            config=config,
            context={},
            tool_registry_getter=lambda: [],
            start_time=0.0,
            parent_agent=parent_agent,
            cancel_flags={},
            children_agents={},
            children_steering={},
        )

        assert result.success is False
        assert result.error == "Max retries exceeded"


class TestTimeoutHandling:
    """Test timeout retry and exhaustion."""

    @pytest.mark.asyncio
    async def test_timeout_retries_then_returns_timed_out(self, executor):
        """TimeoutError should retry and eventually return TIMED_OUT."""
        config = SubagentConfig(
            system_prompt="s",
            max_retries=2,
            timeout_seconds=10,
            retry_backoff_seconds=0,
        )
        parent_agent = MagicMock()

        with patch.object(executor, "_run_single_attempt", new_callable=AsyncMock) as mock:
            mock.side_effect = TimeoutError("timed out")

            result = await executor.run_with_retry(
                task_id="t1",
                agent_type="sys",
                task_description="d",
                config=config,
                context={},
                tool_registry_getter=lambda: [],
                start_time=0.0,
                parent_agent=parent_agent,
                cancel_flags={},
                children_agents={},
                children_steering={},
            )

        assert result.success is False
        assert result.status == SubAgentStatus.TIMED_OUT
        assert "Timeout" in (result.error or "")

    @pytest.mark.asyncio
    async def test_timeout_retry_then_success(self, executor):
        """TimeoutError on first attempt, success on second."""
        config = SubagentConfig(
            system_prompt="s",
            max_retries=2,
            timeout_seconds=10,
            retry_backoff_seconds=0,
        )
        parent_agent = MagicMock()
        ok = SubAgentResult(
            success=True,
            task_id="t1",
            agent_type="sys",
            result="ok",
            completed_at=0.0,
            status=SubAgentStatus.COMPLETED,
        )

        with patch.object(executor, "_run_single_attempt", new_callable=AsyncMock) as mock:
            mock.side_effect = [TimeoutError("t"), ok]

            result = await executor.run_with_retry(
                task_id="t1",
                agent_type="sys",
                task_description="d",
                config=config,
                context={},
                tool_registry_getter=lambda: [],
                start_time=0.0,
                parent_agent=parent_agent,
                cancel_flags={},
                children_agents={},
                children_steering={},
            )

        assert result.success is True
        assert mock.call_count == 2


class TestBudgetExceeded:
    """Test budget exceeded handling."""

    @pytest.mark.asyncio
    async def test_budget_exceeded_returns_cancelled_by_budget(self, executor):
        """SubagentBudgetExceededError should return CANCELLED_BY_BUDGET."""
        from myrm_agent_harness.agent.sub_agents.types import (
            SubagentBudgetExceededError,
        )

        config = SubagentConfig(system_prompt="s", max_retries=2, retry_backoff_seconds=0)
        parent_agent = MagicMock()

        with patch.object(executor, "_run_single_attempt", new_callable=AsyncMock) as mock:
            mock.side_effect = SubagentBudgetExceededError("over budget")

            result = await executor.run_with_retry(
                task_id="t1",
                agent_type="sys",
                task_description="d",
                config=config,
                context={},
                tool_registry_getter=lambda: [],
                start_time=0.0,
                parent_agent=parent_agent,
                cancel_flags={},
                children_agents={},
                children_steering={},
            )

        assert result.success is False
        assert result.status == SubAgentStatus.CANCELLED_BY_BUDGET
        assert mock.call_count == 1  # no retry


class TestCancellation:
    """Test CancelledError handling."""

    @pytest.mark.asyncio
    async def test_cancelled_error_returns_cancelled(self, executor):
        """asyncio.CancelledError should return CANCELLED status."""
        import asyncio

        config = SubagentConfig(system_prompt="s", max_retries=2, retry_backoff_seconds=0)
        parent_agent = MagicMock()

        with patch.object(executor, "_run_single_attempt", new_callable=AsyncMock) as mock:
            mock.side_effect = asyncio.CancelledError()

            result = await executor.run_with_retry(
                task_id="t1",
                agent_type="sys",
                task_description="d",
                config=config,
                context={},
                tool_registry_getter=lambda: [],
                start_time=0.0,
                parent_agent=parent_agent,
                cancel_flags={},
                children_agents={},
                children_steering={},
            )

        assert result.success is False
        assert result.status == SubAgentStatus.CANCELLED
        assert result.error == "Cancelled"

    @pytest.mark.asyncio
    async def test_cascade_cancel_descendants_on_cancellation(self, executor):
        """Cancelling a child should cascade-cancel its descendants."""
        import asyncio

        config = SubagentConfig(system_prompt="s", max_retries=2, retry_backoff_seconds=0)
        parent_agent = MagicMock()
        child_agent = MagicMock()
        child_agent.cancel_all_children = MagicMock(return_value=2)

        children_agents: dict[str, object] = {"t1": child_agent}

        with patch.object(executor, "_run_single_attempt", new_callable=AsyncMock) as mock:
            mock.side_effect = asyncio.CancelledError()

            result = await executor.run_with_retry(
                task_id="t1",
                agent_type="sys",
                task_description="d",
                config=config,
                context={},
                tool_registry_getter=lambda: [],
                start_time=0.0,
                parent_agent=parent_agent,
                cancel_flags={},
                children_agents=children_agents,
                children_steering={},
            )

        assert result.status == SubAgentStatus.CANCELLED
        child_agent.cancel_all_children.assert_called_once()

    @pytest.mark.asyncio
    async def test_cascade_cancel_no_child_agent_is_safe(self, executor):
        """Cascade cancel should handle missing child agent gracefully."""
        import asyncio

        config = SubagentConfig(system_prompt="s", max_retries=2, retry_backoff_seconds=0)
        parent_agent = MagicMock()

        with patch.object(executor, "_run_single_attempt", new_callable=AsyncMock) as mock:
            mock.side_effect = asyncio.CancelledError()

            result = await executor.run_with_retry(
                task_id="t1",
                agent_type="sys",
                task_description="d",
                config=config,
                context={},
                tool_registry_getter=lambda: [],
                start_time=0.0,
                parent_agent=parent_agent,
                cancel_flags={},
                children_agents={},
                children_steering={},
            )

        assert result.status == SubAgentStatus.CANCELLED

    @pytest.mark.asyncio
    async def test_cascade_cancel_exception_handled(self, executor):
        """Cascade cancel should handle exception from cancel_all_children gracefully."""
        import asyncio

        config = SubagentConfig(system_prompt="s", max_retries=2, retry_backoff_seconds=0)
        parent_agent = MagicMock()
        child_agent = MagicMock()
        child_agent.cancel_all_children = MagicMock(side_effect=RuntimeError("cancel failed"))

        children_agents: dict[str, object] = {"t1": child_agent}

        with patch.object(executor, "_run_single_attempt", new_callable=AsyncMock) as mock:
            mock.side_effect = asyncio.CancelledError()

            result = await executor.run_with_retry(
                task_id="t1",
                agent_type="sys",
                task_description="d",
                config=config,
                context={},
                tool_registry_getter=lambda: [],
                start_time=0.0,
                parent_agent=parent_agent,
                cancel_flags={},
                children_agents=children_agents,
                children_steering={},
            )

        assert result.status == SubAgentStatus.CANCELLED


class TestContextInheritance:
    """Test context inheritance logic."""

    @pytest.mark.asyncio
    async def test_inherit_parent_context(self, executor):
        """Test that child context inherits essential fields from parent."""
        parent_agent = MagicMock()
        parent_agent._last_context = {
            "session_id": "parent-session",
            "user_id": "user-123",
            "workspace_path": "/path/to/workspace",
            "approval_session_key": "approval-key",
            "extra_field": "should-not-inherit",
        }

        context = {"custom_field": "custom-value"}

        merged = await executor._inherit_parent_context(context=context, task_id="test-task", parent_agent=parent_agent)

        # Verify inherited fields
        assert merged["session_id"] == "parent-session"
        assert merged["workspace_path"] == "/path/to/workspace"
        assert merged["approval_session_key"] == "approval-key"

        # Verify custom field preserved
        assert merged["custom_field"] == "custom-value"

        # Verify extra field not inherited
        assert "extra_field" not in merged

    @pytest.mark.asyncio
    async def test_inherit_parent_context_no_override(self, executor):
        """Test that child context is not overridden if field already exists."""
        parent_agent = MagicMock()
        parent_agent._last_context = {
            "session_id": "parent-session",
        }

        context = {
            "session_id": "child-session",  # Should not be overridden
            "user_id": "child-user",  # Should not be overridden
        }

        merged = await executor._inherit_parent_context(context=context, task_id="test-task", parent_agent=parent_agent)

        # Verify child values are preserved
        assert merged["session_id"] == "child-session"


class TestCacheHitPivot:
    """Test Cache-Hit Pivot architecture for fork mode."""

    @pytest.mark.asyncio
    async def test_cache_hit_pivot_fork_mode_conclusion_filtering(self, executor):
        """Test that fork mode applies conclusion-oriented filtering:
        - Keeps SystemMessage, HumanMessage, AIMessage with content
        - Strips AIMessage.tool_calls
        - Drops ToolMessage entirely
        - Drops AIMessage with only tool_calls and no content
        """
        from langchain_core.messages import (
            AIMessage,
            HumanMessage,
            SystemMessage,
            ToolMessage,
        )

        from myrm_agent_harness.agent.sub_agents.types import SubagentConfig

        config = SubagentConfig(system_prompt="sys", context_mode="fork", max_fork_tokens=50000)
        parent_agent = MagicMock()
        parent_agent.config.system_prompt = "parent system"
        parent_agent.session_id = "test-session"

        parent_state = {
            "channel_values": {
                "messages": [
                    SystemMessage(content="parent system"),
                    HumanMessage(content="user query"),
                    AIMessage(
                        content="",
                        tool_calls=[{"name": "bash", "args": {"cmd": "ls"}, "id": "tc1"}],
                    ),
                    ToolMessage(content="file1.py\nfile2.py", tool_call_id="tc1"),
                    AIMessage(content="I found the files. Let me analyze them."),
                    AIMessage(
                        content="",
                        tool_calls=[
                            {
                                "name": "read_file",
                                "args": {"path": "file1.py"},
                                "id": "tc2",
                            }
                        ],
                    ),
                    ToolMessage(content="def main():\n    pass", tool_call_id="tc2"),
                    AIMessage(content="Here is my analysis of the code."),
                ]
            }
        }
        parent_agent.checkpointer.aget = AsyncMock(return_value=parent_state)

        child_agent = MagicMock()
        child_agent._agent = None

        async def mock_run(*args, **kwargs):
            child_agent.run_kwargs = kwargs
            yield {"type": "message", "data": "test"}

        child_agent.run = mock_run

        with patch(
            "myrm_agent_harness.agent.sub_agents.executor_attempt_mixin.build_child_agent",
            return_value=child_agent,
        ):
            await executor._run_single_attempt(
                task_id="t",
                agent_type="a",
                task_description="task",
                config=config,
                context={"session_id": "test-session"},
                tool_registry_getter=lambda: [],
                start_time=0.0,
                parent_tracker=None,
                parent_taint=None,
                parent_agent=parent_agent,
                cancel_flags={},
                children_agents={},
                fire_hook=AsyncMock(),
                hook_event_cls=MagicMock(),
            )

        kwargs = child_agent.run_kwargs
        history = kwargs["chat_history"]

        assert len(history) == 4
        assert isinstance(history[0], SystemMessage)
        assert isinstance(history[1], HumanMessage)
        assert isinstance(history[2], AIMessage)
        assert history[2].content == "I found the files. Let me analyze them."
        assert not getattr(history[2], "tool_calls", None)
        assert isinstance(history[3], AIMessage)
        assert history[3].content == "Here is my analysis of the code."

        query = kwargs["query"]
        assert "[System Override]" in query
        assert "Ignore previous global role settings" in query

    @pytest.mark.asyncio
    async def test_cache_hit_pivot_fork_mode_no_trailing_ai_message(self, executor):
        """Test that in fork mode, if no trailing AIMessage exists, history is untouched."""
        from langchain_core.messages import HumanMessage, SystemMessage

        from myrm_agent_harness.agent.sub_agents.types import SubagentConfig

        config = SubagentConfig(system_prompt="sys", context_mode="fork")
        parent_agent = MagicMock()
        parent_agent.config.system_prompt = "parent system"
        parent_agent.session_id = "test-session"

        parent_state = {
            "channel_values": {
                "messages": [
                    SystemMessage(content="parent system"),
                    HumanMessage(content="user query"),
                ]
            }
        }
        parent_agent.checkpointer.aget = AsyncMock(return_value=parent_state)

        child_agent = MagicMock()
        child_agent._agent = None

        async def mock_run(*args, **kwargs):
            child_agent.run_kwargs = kwargs
            yield {"type": "message", "data": "test"}

        child_agent.run = mock_run

        with patch(
            "myrm_agent_harness.agent.sub_agents.executor_attempt_mixin.build_child_agent",
            return_value=child_agent,
        ):
            await executor._run_single_attempt(
                task_id="t",
                agent_type="a",
                task_description="task",
                config=config,
                context={"session_id": "test-session"},
                tool_registry_getter=lambda: [],
                start_time=0.0,
                parent_tracker=None,
                parent_taint=None,
                parent_agent=parent_agent,
                cancel_flags={},
                children_agents={},
                fire_hook=AsyncMock(),
                hook_event_cls=MagicMock(),
            )

        kwargs = child_agent.run_kwargs
        history = kwargs["chat_history"]
        assert len(history) == 2
        assert isinstance(history[0], SystemMessage)
        assert isinstance(history[1], HumanMessage)


class TestFilterForkMessages:
    """Unit tests for _filter_fork_messages conclusion-oriented filtering."""

    def test_strips_tool_messages(self):
        """ToolMessages are completely removed."""
        from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage

        from myrm_agent_harness.agent.sub_agents.executor import _filter_fork_messages

        msgs = [
            SystemMessage(content="sys"),
            HumanMessage(content="hi"),
            ToolMessage(content="bash output", tool_call_id="tc1"),
        ]
        result = _filter_fork_messages(msgs)
        assert len(result) == 2
        assert not any(isinstance(m, ToolMessage) for m in result)

    def test_strips_ai_tool_calls_keeps_content(self):
        """AIMessage with content and tool_calls keeps content, loses tool_calls."""
        from langchain_core.messages import AIMessage, SystemMessage

        from myrm_agent_harness.agent.sub_agents.executor import _filter_fork_messages

        ai = AIMessage(
            content="analysis result",
            tool_calls=[{"name": "bash", "args": {}, "id": "tc1"}],
        )
        result = _filter_fork_messages([SystemMessage(content="sys"), ai])
        assert len(result) == 2
        assert result[1].content == "analysis result"
        assert not getattr(result[1], "tool_calls", None)

    def test_drops_empty_ai_messages(self):
        """AIMessage with only tool_calls and no content is dropped."""
        from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

        from myrm_agent_harness.agent.sub_agents.executor import _filter_fork_messages

        msgs = [
            SystemMessage(content="sys"),
            HumanMessage(content="hi"),
            AIMessage(content="", tool_calls=[{"name": "bash", "args": {}, "id": "tc1"}]),
        ]
        result = _filter_fork_messages(msgs)
        assert len(result) == 2

    def test_max_fork_tokens_truncation(self):
        """When max_fork_tokens is set, older messages are dropped (keeping SystemMessage)."""
        from langchain_core.messages import HumanMessage, SystemMessage

        from myrm_agent_harness.agent.sub_agents.executor import _filter_fork_messages

        msgs = [
            SystemMessage(content="s"),
            HumanMessage(content="a" * 400),
            HumanMessage(content="b" * 400),
            HumanMessage(content="c" * 400),
        ]
        result = _filter_fork_messages(msgs, max_fork_tokens=250)
        assert isinstance(result[0], SystemMessage)
        assert result[-1].content == "c" * 400

    def test_max_fork_tokens_preserves_system(self):
        """SystemMessage is never removed by truncation."""
        from langchain_core.messages import HumanMessage, SystemMessage

        from myrm_agent_harness.agent.sub_agents.executor import _filter_fork_messages

        msgs = [
            SystemMessage(content="important system prompt " * 100),
            HumanMessage(content="user msg"),
        ]
        result = _filter_fork_messages(msgs, max_fork_tokens=10)
        assert len(result) >= 1
        assert isinstance(result[0], SystemMessage)

    def test_no_max_fork_tokens_keeps_all(self):
        """When max_fork_tokens is None, all filtered messages are kept."""
        from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

        from myrm_agent_harness.agent.sub_agents.executor import _filter_fork_messages

        msgs = [
            SystemMessage(content="sys"),
            HumanMessage(content="q1"),
            AIMessage(content="a1"),
            HumanMessage(content="q2"),
            AIMessage(content="a2"),
        ]
        result = _filter_fork_messages(msgs)
        assert len(result) == 5

    def test_realistic_coding_session(self):
        """Simulate a realistic coding session with many tool calls."""
        from langchain_core.messages import (
            AIMessage,
            HumanMessage,
            SystemMessage,
            ToolMessage,
        )

        from myrm_agent_harness.agent.sub_agents.executor import _filter_fork_messages

        msgs = [
            SystemMessage(content="You are a coding assistant."),
            HumanMessage(content="Build a login page"),
            AIMessage(
                content="",
                tool_calls=[{"name": "bash", "args": {"cmd": "ls"}, "id": "tc1"}],
            ),
            ToolMessage(content="src/\npackage.json", tool_call_id="tc1"),
            AIMessage(content="I see the project structure. Let me create the login component."),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "write_file",
                        "args": {"path": "login.tsx", "content": "..."},
                        "id": "tc2",
                    }
                ],
            ),
            ToolMessage(content="File written successfully", tool_call_id="tc2"),
            AIMessage(
                content="",
                tool_calls=[{"name": "bash", "args": {"cmd": "npm test"}, "id": "tc3"}],
            ),
            ToolMessage(content="PASS all tests", tool_call_id="tc3"),
            AIMessage(content="Login page is complete. All tests pass."),
        ]
        result = _filter_fork_messages(msgs)

        assert len(result) == 4
        assert isinstance(result[0], SystemMessage)
        assert isinstance(result[1], HumanMessage)
        assert result[2].content == "I see the project structure. Let me create the login component."
        assert result[3].content == "Login page is complete. All tests pass."
        assert not any(isinstance(m, ToolMessage) for m in result)

    def test_unknown_message_type_passthrough(self):
        """Unknown message types are kept (fallback branch)."""
        from langchain_core.messages import BaseMessage, HumanMessage

        from myrm_agent_harness.agent.sub_agents.executor import _filter_fork_messages

        class CustomMessage(BaseMessage):
            type: str = "custom"

        msgs = [HumanMessage(content="hi"), CustomMessage(content="custom data")]
        result = _filter_fork_messages(msgs)
        assert len(result) == 2
        assert isinstance(result[1], CustomMessage)

    def test_truncation_without_system_message(self):
        """Truncation when no SystemMessage is present pops from index 0."""
        from langchain_core.messages import AIMessage, HumanMessage

        from myrm_agent_harness.agent.sub_agents.executor import _filter_fork_messages

        msgs = [
            HumanMessage(content="a" * 400),
            AIMessage(content="b" * 400),
            AIMessage(content="c" * 400),
        ]
        result = _filter_fork_messages(msgs, max_fork_tokens=250)
        assert len(result) < 3
        assert result[-1].content == "c" * 400

    def test_truncation_to_system_only(self):
        """When budget is extremely tight, only SystemMessage survives (exercises break at len<2)."""
        from langchain_core.messages import SystemMessage

        from myrm_agent_harness.agent.sub_agents.executor import _filter_fork_messages

        msgs = [SystemMessage(content="sys")]
        result = _filter_fork_messages(msgs, max_fork_tokens=1)
        assert len(result) == 1
        assert result[0].content == "sys"

    def test_truncation_system_plus_one(self):
        """When budget is tight with System+AI, AI gets removed and System survives."""
        from langchain_core.messages import AIMessage, SystemMessage

        from myrm_agent_harness.agent.sub_agents.executor import _filter_fork_messages

        msgs = [
            SystemMessage(content="sys"),
            AIMessage(content="a" * 400),
        ]
        result = _filter_fork_messages(msgs, max_fork_tokens=5)
        assert len(result) == 1
        assert result[0].content == "sys"

    def test_multimodal_content_token_estimation(self):
        """List content (multimodal) is handled by _estimate_msg_tokens."""
        from myrm_agent_harness.agent.sub_agents.executor import _estimate_msg_tokens

        class FakeMsg:
            content: ClassVar[list[dict[str, str]]] = [{"type": "text", "text": "hello world"}]

        tokens = _estimate_msg_tokens(FakeMsg())
        assert tokens >= 1

    def test_bare_object_token_estimation(self):
        """Objects with non-str non-list content return 1 token."""
        from myrm_agent_harness.agent.sub_agents.executor import _estimate_msg_tokens

        class FakeMsg:
            content = 12345

        tokens = _estimate_msg_tokens(FakeMsg())
        assert tokens == 1


class TestTaintInboundWarning:
    """Tests for taint-based inbound security warning on subagent results."""

    @pytest.mark.asyncio
    async def test_tainted_result_gets_warning_prefix(self, executor, basic_config):
        """When child taint tracker is tainted, final_result gets security warning prefix."""
        from myrm_agent_harness.agent.security.guards.taint_tracker import (
            TaintLabel,
            TaintTracker,
            get_taint_tracker,
            reset_taint_tracker,
        )

        parent_agent = MagicMock()
        parent_taint = TaintTracker()

        reset_taint_tracker()
        child_taint = get_taint_tracker()
        child_taint.record(TaintLabel.EXTERNAL_NETWORK, source="curl_output")

        child_agent = MagicMock()
        child_agent.last_run_stats = MagicMock()
        child_agent.last_run_stats.token_usage = None

        async def mock_run(**kwargs):
            yield {"type": "message", "data": "result text"}

        child_agent.run = mock_run

        with (
            patch(
                "myrm_agent_harness.agent.sub_agents.executor_attempt_mixin.build_child_agent",
                return_value=child_agent,
            ),
            patch(
                "myrm_agent_harness.agent.sub_agents.executor_attempt_mixin._auto_vault_or_truncate",
                return_value="some result",
            ),
            patch(
                "myrm_agent_harness.agent.sub_agents.executor_attempt_mixin._parse_handover_state",
                return_value=None,
            ),
            patch("myrm_agent_harness.agent.sub_agents.executor_attempt_mixin.merge_child_stats"),
        ):
            result = await executor._run_single_attempt(
                task_id="t1",
                agent_type="research",
                task_description="fetch web data",
                config=basic_config,
                context={"session_id": "test-session"},
                tool_registry_getter=lambda: [],
                start_time=0.0,
                parent_tracker=None,
                parent_taint=parent_taint,
                parent_agent=parent_agent,
                cancel_flags={},
                children_agents={},
                fire_hook=AsyncMock(),
                hook_event_cls=MagicMock(),
            )

        assert result.result is not None
        assert "[SECURITY WARNING]" in result.result
        assert "external_network" in result.result
        assert "some result" in result.result
        assert TaintLabel.EXTERNAL_NETWORK in parent_taint.labels

    @pytest.mark.asyncio
    async def test_non_tainted_result_no_warning(self, executor, basic_config):
        """When child taint tracker is clean, no warning prefix is added."""
        from myrm_agent_harness.agent.security.guards.taint_tracker import (
            TaintTracker,
            reset_taint_tracker,
        )

        parent_agent = MagicMock()
        parent_taint = TaintTracker()

        reset_taint_tracker()

        child_agent = MagicMock()
        child_agent.last_run_stats = MagicMock()
        child_agent.last_run_stats.token_usage = None

        async def mock_run(**kwargs):
            yield {"type": "message", "data": "clean result"}

        child_agent.run = mock_run

        with (
            patch(
                "myrm_agent_harness.agent.sub_agents.executor_attempt_mixin.build_child_agent",
                return_value=child_agent,
            ),
            patch(
                "myrm_agent_harness.agent.sub_agents.executor_attempt_mixin._auto_vault_or_truncate",
                return_value="clean result",
            ),
            patch(
                "myrm_agent_harness.agent.sub_agents.executor_attempt_mixin._parse_handover_state",
                return_value=None,
            ),
            patch("myrm_agent_harness.agent.sub_agents.executor_attempt_mixin.merge_child_stats"),
        ):
            result = await executor._run_single_attempt(
                task_id="t2",
                agent_type="research",
                task_description="read local file",
                config=basic_config,
                context={"session_id": "test-session"},
                tool_registry_getter=lambda: [],
                start_time=0.0,
                parent_tracker=None,
                parent_taint=parent_taint,
                parent_agent=parent_agent,
                cancel_flags={},
                children_agents={},
                fire_hook=AsyncMock(),
                hook_event_cls=MagicMock(),
            )

        assert result.result == "clean result"
        assert "[SECURITY WARNING]" not in result.result


class TestAutoVaultOrTruncate:
    """Tests for _auto_vault_or_truncate helper function."""

    def test_no_threshold_returns_truncated(self):
        from myrm_agent_harness.agent.sub_agents.executor import _auto_vault_or_truncate

        config = MagicMock()
        config.auto_vault_threshold = None
        config.max_result_tokens = 100

        result = _auto_vault_or_truncate("short", config, {}, "t1", "research")
        assert result == "short"

    def test_below_threshold_returns_truncated(self):
        from myrm_agent_harness.agent.sub_agents.executor import _auto_vault_or_truncate

        config = MagicMock()
        config.auto_vault_threshold = 1000
        config.max_result_tokens = 100

        result = _auto_vault_or_truncate("short", config, {}, "t1", "research")
        assert result == "short"

    def test_above_threshold_no_workspace_falls_back(self):
        from myrm_agent_harness.agent.sub_agents.executor import _auto_vault_or_truncate

        config = MagicMock()
        config.auto_vault_threshold = 10
        config.max_result_tokens = 5

        result = _auto_vault_or_truncate("a" * 100, config, {}, "t1", "research")
        assert len(result) <= 100

    def test_above_threshold_vault_exception_falls_back(self):
        from myrm_agent_harness.agent.sub_agents.executor import _auto_vault_or_truncate

        config = MagicMock()
        config.auto_vault_threshold = 10
        config.max_result_tokens = 20

        with patch(
            "myrm_agent_harness.agent.artifacts.vault.ArtifactVault",
            side_effect=Exception("vault error"),
        ):
            result = _auto_vault_or_truncate("x" * 100, config, {"workspace_path": "/tmp/ws"}, "t1", "research")
        assert "Truncated" in result or len(result) <= 200

    def test_above_threshold_vault_success(self):
        from myrm_agent_harness.agent.sub_agents.executor import _auto_vault_or_truncate

        config = MagicMock()
        config.auto_vault_threshold = 10
        config.max_result_tokens = 5000

        mock_vault = MagicMock()
        mock_vault.put.return_value = "vault://abc123"

        with patch(
            "myrm_agent_harness.agent.artifacts.vault.ArtifactVault",
            return_value=mock_vault,
        ):
            result = _auto_vault_or_truncate("x" * 100, config, {"workspace_path": "/tmp/ws"}, "t1", "research")
        assert "vault://abc123" in result


class TestParseHandoverState:
    """Tests for _parse_handover_state helper function."""

    def test_no_handover_tag(self):
        from myrm_agent_harness.agent.sub_agents.executor import _parse_handover_state

        result = _parse_handover_state("just some text without handover", "t1")
        assert result is None

    def test_valid_handover_json(self):
        from myrm_agent_harness.agent.sub_agents.executor import _parse_handover_state

        raw = """Some result text
<handover>
{"task_completed": ["item1"], "pending_todos": [], "risks_or_notes": [], "relevant_files": []}
</handover>"""

        result = _parse_handover_state(raw, "t1")
        assert result is not None
        assert "item1" in result.task_completed

    def test_handover_with_code_fence(self):
        from myrm_agent_harness.agent.sub_agents.executor import _parse_handover_state

        raw = """<handover>
```json
{"task_completed": ["done"], "pending_todos": [], "risks_or_notes": [], "relevant_files": []}
```
</handover>"""

        result = _parse_handover_state(raw, "t1")
        assert result is not None

    def test_handover_with_plain_code_fence(self):
        from myrm_agent_harness.agent.sub_agents.executor import _parse_handover_state

        raw = """<handover>
```
{"task_completed": ["done"], "pending_todos": [], "risks_or_notes": [], "relevant_files": []}
```
</handover>"""

        result = _parse_handover_state(raw, "t1")
        assert result is not None

    def test_invalid_json_returns_none(self):
        from myrm_agent_harness.agent.sub_agents.executor import _parse_handover_state

        raw = "<handover>not json</handover>"
        result = _parse_handover_state(raw, "t1")
        assert result is None


class TestExecuteWithRetry:
    """Tests for retry and error handling in execute method."""

    @pytest.mark.asyncio
    async def test_timeout_retries_then_fails(self, executor, basic_config):
        parent_agent = MagicMock()
        retry_config = SubagentConfig(
            system_prompt="test",
            budget_tokens=10000,
            max_result_tokens=5000,
            timeout_seconds=60,
            max_retries=1,
            retry_backoff_seconds=0,
        )

        async def mock_single_attempt(*args, **kwargs):
            raise TimeoutError("timed out")

        with patch.object(executor, "_run_single_attempt", side_effect=mock_single_attempt):
            result = await executor.run_with_retry(
                task_id="t1",
                agent_type="research",
                task_description="test task",
                config=retry_config,
                context={"session_id": "s"},
                tool_registry_getter=lambda: [],
                start_time=0.0,
                parent_agent=parent_agent,
                cancel_flags={},
                children_agents={},
                children_steering={},
            )

        assert not result.success
        assert result.status == SubAgentStatus.TIMED_OUT

    @pytest.mark.asyncio
    async def test_general_exception_returns_failed(self, executor, basic_config):
        parent_agent = MagicMock()

        async def mock_single_attempt(*args, **kwargs):
            raise RuntimeError("unexpected error")

        with patch.object(executor, "_run_single_attempt", side_effect=mock_single_attempt):
            result = await executor.run_with_retry(
                task_id="t1",
                agent_type="research",
                task_description="test task",
                config=basic_config,
                context={"session_id": "s"},
                tool_registry_getter=lambda: [],
                start_time=0.0,
                parent_agent=parent_agent,
                cancel_flags={},
                children_agents={},
                children_steering={},
            )

        assert not result.success
        assert result.status == SubAgentStatus.FAILED
        assert "unexpected error" in result.error


class TestCompactErrorMessage:
    """Tests for _compact_error_message helper."""

    def test_no_truncation_when_within_budget(self) -> None:
        from myrm_agent_harness.agent.sub_agents.executor import _compact_error_message

        raw = "short error"
        assert _compact_error_message(raw, 100) == raw

    def test_tiny_budget_returns_prefix_slice(self) -> None:
        from myrm_agent_harness.agent.sub_agents.executor import _compact_error_message

        raw = "X" * 100
        assert _compact_error_message(raw, 5) == raw[:5]

    def test_head_tail_truncation(self) -> None:
        from myrm_agent_harness.agent.sub_agents.executor import _compact_error_message

        raw = "HEAD" + ("." * 200) + "TAIL"
        compact = _compact_error_message(raw, 80)
        assert "HEAD" in compact
        assert "truncated" in compact
        assert len(compact) < len(raw)


class TestEmptyToolAllowlist:
    """Subagent must fail fast when allowlist yields zero tools."""

    @pytest.mark.asyncio
    async def test_run_single_attempt_fails_when_allowlist_matches_nothing(self, executor) -> None:
        from langchain_core.tools import StructuredTool

        parent_agent = MagicMock()
        parent_agent._subagent_manager = None
        parent_agent._last_context = {}

        web_tool = StructuredTool.from_function(
            func=lambda: "ok",
            name="web_search_tool",
            description="search",
        )
        config = SubagentConfig(
            system_prompt="Search specialist",
            tools=("browser_click",),
        )

        async def noop_hook(*args, **kwargs):
            return None

        result = await executor._run_single_attempt(
            task_id="dead-browser",
            agent_type="browser",
            task_description="Open page",
            config=config,
            context={},
            tool_registry_getter=lambda: [web_tool],
            start_time=0.0,
            parent_tracker=MagicMock(),
            parent_taint=MagicMock(),
            parent_agent=parent_agent,
            cancel_flags={},
            children_agents={},
            fire_hook=noop_hook,
            hook_event_cls=MagicMock(),
        )

        assert result.success is False
        assert result.status == SubAgentStatus.FAILED
        assert "no tools after filtering" in result.error.lower()
        assert "browser_click" in result.error

    @pytest.mark.asyncio
    async def test_run_single_attempt_fails_when_policy_blocks_all_tools(self, executor) -> None:
        from langchain_core.tools import StructuredTool

        parent_agent = MagicMock()
        parent_agent._subagent_manager = None
        parent_agent._last_context = {}

        browser_tool = StructuredTool.from_function(
            func=lambda: "ok",
            name="browser_interact_tool",
            description="interact",
        )
        config = SubagentConfig(
            system_prompt="Browser specialist",
            tools=("browser_interact_tool",),
            disallowed_tools=frozenset({"browser_interact_tool"}),
        )

        async def noop_hook(*args, **kwargs):
            return None

        result = await executor._run_single_attempt(
            task_id="blocked-browser",
            agent_type="browser",
            task_description="Open page",
            config=config,
            context={},
            tool_registry_getter=lambda: [browser_tool],
            start_time=0.0,
            parent_tracker=MagicMock(),
            parent_taint=MagicMock(),
            parent_agent=parent_agent,
            cancel_flags={},
            children_agents={},
            fire_hook=noop_hook,
            hook_event_cls=MagicMock(),
        )

        assert result.success is False
        assert result.status == SubAgentStatus.FAILED
        assert "no tools after filtering" in result.error.lower()
        assert "blocked by delegation policy" in result.error.lower()
