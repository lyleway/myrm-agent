"""What a delegated turn becomes: its text, tool calls, usage and errors collected, and what is forwarded to the sink."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from typing import Unpack
from unittest.mock import AsyncMock, patch

import pytest

from myrm_agent_harness.toolkits.acp.acp_agent_tools import create_invoke_acp_agent_tool
from myrm_agent_harness.toolkits.acp.delegate_report import DelegatedTurnError
from myrm_agent_harness.toolkits.acp.delegate_turn import run_turn_and_collect
from myrm_agent_harness.toolkits.acp.types import AcpError, AcpErrorCode, RuntimeEvent, RuntimeEventType, create_event
from tests.toolkits.acp._delegate_pool import TurnOptions, config, make_pool
from tests.toolkits.acp.host_paths import absolute

_WORKSPACE = absolute("workspace")


class TestRunTurnAndCollect:
    @pytest.mark.asyncio
    async def test_text_collection(self) -> None:
        pool = make_pool({"claude": config()})

        async def fake_run_turn(
            name: str, task: str, session_id: str, **options: Unpack[TurnOptions]
        ) -> AsyncGenerator[RuntimeEvent]:
            yield create_event(RuntimeEventType.TEXT_DELTA, session_id, content="hello ")
            yield create_event(RuntimeEventType.TEXT_DELTA, session_id, content="world")
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = fake_run_turn
        result, meta = await run_turn_and_collect(pool, "claude", "task", workspace=_WORKSPACE, mode="persistent")
        assert result == "hello world"
        assert meta["tool_calls"] == 0
        assert meta["errors"] == 0

    @pytest.mark.asyncio
    async def test_tool_start_counting(self) -> None:
        pool = make_pool({"claude": config()})

        async def fake_run_turn(
            name: str, task: str, session_id: str, **options: Unpack[TurnOptions]
        ) -> AsyncGenerator[RuntimeEvent]:
            yield create_event(RuntimeEventType.TOOL_START, session_id, tool_name="bash")
            yield create_event(RuntimeEventType.TOOL_START, session_id, tool_name="read")
            yield create_event(RuntimeEventType.TEXT_DELTA, session_id, content="done")
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = fake_run_turn
        _result, meta = await run_turn_and_collect(pool, "claude", "task", workspace=_WORKSPACE, mode="persistent")
        assert meta["tool_calls"] == 2

    @pytest.mark.asyncio
    async def test_max_turns_exceeded(self) -> None:
        """A CLI without a native turn limit is stopped once its tool calls reach the configured limit."""
        pool = make_pool({"codex": config(max_turns=2, command="codex")})

        async def fake_run_turn(
            name: str, task: str, session_id: str, **options: Unpack[TurnOptions]
        ) -> AsyncGenerator[RuntimeEvent]:
            yield create_event(RuntimeEventType.TOOL_START, session_id, tool_name="bash")
            yield create_event(RuntimeEventType.TOOL_START, session_id, tool_name="read")
            yield create_event(RuntimeEventType.TOOL_START, session_id, tool_name="write")

        pool.run_turn = fake_run_turn
        result, _meta = await run_turn_and_collect(pool, "codex", "task", workspace=_WORKSPACE, mode="persistent")
        assert "max turns limit reached (2/2)" in result
        pool.cancel.assert_awaited()

    @pytest.mark.asyncio
    async def test_usage_tracking(self) -> None:
        pool = make_pool({"claude": config()})

        async def fake_run_turn(
            name: str, task: str, session_id: str, **options: Unpack[TurnOptions]
        ) -> AsyncGenerator[RuntimeEvent]:
            yield create_event(RuntimeEventType.USAGE_UPDATE, session_id, input_tokens=100, output_tokens=50)
            yield create_event(RuntimeEventType.USAGE_UPDATE, session_id, input_tokens=200, output_tokens=100)
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = fake_run_turn
        _result, meta = await run_turn_and_collect(pool, "claude", "task", workspace=_WORKSPACE, mode="persistent")
        assert "usage" in meta
        assert meta["usage"]["input_tokens"] == 300
        assert meta["usage"]["output_tokens"] == 150
        assert meta["usage"]["total_tokens"] == 450

    @pytest.mark.asyncio
    async def test_status_update_warning_increments_errors_without_abort(self) -> None:
        """Non-fatal item warning must increment errors in meta and allow text to complete."""
        pool = make_pool({"codex": config()})

        async def fake_run_turn(
            name: str, task: str, session_id: str, **options: Unpack[TurnOptions]
        ) -> AsyncGenerator[RuntimeEvent]:
            yield create_event(
                RuntimeEventType.STATUS_UPDATE,
                session_id,
                status="warning",
                message="Model metadata fallback warning",
            )
            yield create_event(RuntimeEventType.TEXT_DELTA, session_id, content="analysis completed")
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = fake_run_turn
        result, meta = await run_turn_and_collect(pool, "codex", "task", workspace=_WORKSPACE, mode="persistent")
        assert result == "analysis completed"
        assert meta["errors"] == 1

    @pytest.mark.asyncio
    async def test_error_event_raises(self) -> None:
        pool = make_pool({"claude": config()})

        async def fake_run_turn(
            name: str, task: str, session_id: str, **options: Unpack[TurnOptions]
        ) -> AsyncGenerator[RuntimeEvent]:
            yield create_event(
                RuntimeEventType.ERROR,
                session_id,
                error=AcpError(code=AcpErrorCode.UNKNOWN, message="API error", retryable=True),
            )

        pool.run_turn = fake_run_turn
        with pytest.raises(DelegatedTurnError, match="API error") as raised:
            await run_turn_and_collect(pool, "claude", "task", workspace=_WORKSPACE, mode="persistent")
        assert (raised.value.code, raised.value.retryable) == (AcpErrorCode.UNKNOWN, True)

    @pytest.mark.asyncio
    async def test_cancellation_propagation(self) -> None:
        pool = make_pool({"claude": config()})

        class FakeCancelToken:
            is_cancelled = True

        async def fake_run_turn(
            name: str, task: str, session_id: str, **options: Unpack[TurnOptions]
        ) -> AsyncGenerator[RuntimeEvent]:
            yield create_event(RuntimeEventType.TEXT_DELTA, session_id, content="partial")

        pool.run_turn = fake_run_turn
        with patch("myrm_agent_harness.toolkits.acp.delegate_turn.get_cancel_token", return_value=FakeCancelToken()):
            result, _meta = await run_turn_and_collect(pool, "claude", "task", workspace=_WORKSPACE, mode="persistent")
        assert "cancelled" in result
        pool.cancel.assert_awaited()

    @pytest.mark.asyncio
    async def test_reasoning_delta_forwarded_to_sink(self) -> None:
        pool = make_pool({"claude": config()})
        sink = AsyncMock()

        async def fake_run_turn(
            name: str, task: str, session_id: str, **options: Unpack[TurnOptions]
        ) -> AsyncGenerator[RuntimeEvent]:
            yield create_event(RuntimeEventType.REASONING_DELTA, session_id, content="thinking...")
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = fake_run_turn
        with patch("myrm_agent_harness.toolkits.acp.delegate_turn.get_tool_progress_sink", return_value=sink):
            _result, _meta = await run_turn_and_collect(pool, "claude", "task", workspace=_WORKSPACE, mode="persistent")
        sink.emit.assert_awaited()

    @pytest.mark.asyncio
    async def test_status_update_forwarded_to_sink(self) -> None:
        pool = make_pool({"claude": config()})
        sink = AsyncMock()

        async def fake_run_turn(
            name: str, task: str, session_id: str, **options: Unpack[TurnOptions]
        ) -> AsyncGenerator[RuntimeEvent]:
            yield create_event(RuntimeEventType.STATUS_UPDATE, session_id, status="starting", message="boot")
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = fake_run_turn
        with patch("myrm_agent_harness.toolkits.acp.delegate_turn.get_tool_progress_sink", return_value=sink):
            _result, _meta = await run_turn_and_collect(pool, "claude", "task", workspace=_WORKSPACE, mode="persistent")
        sink.emit.assert_awaited()

    @pytest.mark.asyncio
    async def test_tool_start_forwarded_to_sink(self) -> None:
        pool = make_pool({"claude": config()})
        sink = AsyncMock()

        async def fake_run_turn(
            name: str, task: str, session_id: str, **options: Unpack[TurnOptions]
        ) -> AsyncGenerator[RuntimeEvent]:
            yield create_event(RuntimeEventType.TOOL_START, session_id, tool_name="bash")
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = fake_run_turn
        with patch("myrm_agent_harness.toolkits.acp.delegate_turn.get_tool_progress_sink", return_value=sink):
            _result, _meta = await run_turn_and_collect(pool, "claude", "task", workspace=_WORKSPACE, mode="persistent")
        sink.emit.assert_awaited()

    @pytest.mark.asyncio
    async def test_oneshot_session_id_unique(self) -> None:
        pool = make_pool({"claude": config()})
        captured_sessions: list[str] = []

        async def capture_session(
            name: str, task: str, session_id: str, **options: Unpack[TurnOptions]
        ) -> AsyncGenerator[RuntimeEvent]:
            captured_sessions.append(session_id)
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = capture_session
        await run_turn_and_collect(pool, "claude", "t1", workspace=_WORKSPACE, mode="oneshot")
        await run_turn_and_collect(pool, "claude", "t2", workspace=_WORKSPACE, mode="oneshot")
        assert len(captured_sessions) == 2
        assert captured_sessions[0] != captured_sessions[1]
        assert "oneshot" in captured_sessions[0]

    @pytest.mark.asyncio
    async def test_persistent_session_id_stable(self) -> None:
        pool = make_pool({"claude": config()})
        captured_sessions: list[str] = []

        async def capture_session(
            name: str, task: str, session_id: str, **options: Unpack[TurnOptions]
        ) -> AsyncGenerator[RuntimeEvent]:
            captured_sessions.append(session_id)
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = capture_session
        await run_turn_and_collect(pool, "claude", "t1", workspace=_WORKSPACE, mode="persistent")
        await run_turn_and_collect(pool, "claude", "t2", workspace=_WORKSPACE, mode="persistent")
        assert captured_sessions[0] == captured_sessions[1]
        assert "default" in captured_sessions[0]

    @pytest.mark.asyncio
    async def test_persistent_session_id_uses_scope(self) -> None:
        pool = make_pool({"claude": config()})
        captured_sessions: list[str] = []

        async def capture_session(
            name: str, task: str, session_id: str, **options: Unpack[TurnOptions]
        ) -> AsyncGenerator[RuntimeEvent]:
            captured_sessions.append(session_id)
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = capture_session
        await run_turn_and_collect(
            pool,
            "claude",
            "t1",
            workspace=_WORKSPACE,
            mode="persistent",
            session_scope="chat-abc",
        )
        assert captured_sessions[0] == "claude-chat-abc"

    @pytest.mark.asyncio
    async def test_text_delta_non_string_content_skipped(self) -> None:
        pool = make_pool({"claude": config()})

        async def fake_run_turn(
            name: str, task: str, session_id: str, **options: Unpack[TurnOptions]
        ) -> AsyncGenerator[RuntimeEvent]:
            yield create_event(RuntimeEventType.TEXT_DELTA, session_id, content=None)
            yield create_event(RuntimeEventType.TEXT_DELTA, session_id, content="real text")
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = fake_run_turn
        result, _meta = await run_turn_and_collect(pool, "claude", "task", workspace=_WORKSPACE, mode="persistent")
        assert result == "real text"

    @pytest.mark.asyncio
    async def test_no_usage_when_zero_tokens(self) -> None:
        pool = make_pool({"claude": config()})

        async def fake_run_turn(
            name: str, task: str, session_id: str, **options: Unpack[TurnOptions]
        ) -> AsyncGenerator[RuntimeEvent]:
            yield create_event(RuntimeEventType.TEXT_DELTA, session_id, content="result")
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = fake_run_turn
        _result, meta = await run_turn_and_collect(pool, "claude", "task", workspace=_WORKSPACE, mode="persistent")
        assert "usage" not in meta

    @pytest.mark.asyncio
    async def test_truncation_applied(self) -> None:
        pool = make_pool({"claude": config()})

        async def fake_run_turn(
            name: str, task: str, session_id: str, **options: Unpack[TurnOptions]
        ) -> AsyncGenerator[RuntimeEvent]:
            yield create_event(RuntimeEventType.TEXT_DELTA, session_id, content="x" * 100_000)
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = fake_run_turn
        result, _meta = await run_turn_and_collect(pool, "claude", "task", workspace=_WORKSPACE, mode="persistent")
        assert len(result) <= 50_100


class TestDelegateToolWithUsageEmit:
    @pytest.mark.asyncio
    async def test_usage_emitted_to_sink(self) -> None:
        pool = make_pool({"claude": config()})
        sink = AsyncMock()

        async def fake_run_turn(
            name: str, task: str, session_id: str, **options: Unpack[TurnOptions]
        ) -> AsyncGenerator[RuntimeEvent]:
            yield create_event(RuntimeEventType.USAGE_UPDATE, session_id, input_tokens=100, output_tokens=50)
            yield create_event(RuntimeEventType.TEXT_DELTA, session_id, content="done")
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = fake_run_turn
        tool_func = create_invoke_acp_agent_tool(pool, workspace=_WORKSPACE)
        with patch("myrm_agent_harness.toolkits.acp.acp_agent_tools.get_tool_progress_sink", return_value=sink):
            result = await tool_func.ainvoke({"agent_name": "claude", "task": "test", "mode": "persistent"})
        assert "tokens=" in result
        sink.emit.assert_awaited()
