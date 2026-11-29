"""Tests for tools.py — invoke_acp_agent_tool tool and _run_turn_and_collect."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from myrm_agent_harness.toolkits.acp.acp_agent_tools import (
    MAX_TASK_BYTES,
    _run_turn_and_collect,
    create_invoke_acp_agent_tool,
)
from myrm_agent_harness.toolkits.acp.types import (
    AcpError,
    AcpErrorCode,
    PermissionRequest,
    PermissionVerdict,
    RuntimeConfig,
    RuntimeEventType,
    create_event,
)

_WORKSPACE = "/workspace"


def _make_pool(backends: dict[str, RuntimeConfig] | None = None) -> MagicMock:
    pool = MagicMock()
    _configs = backends or {}
    pool.available_backends = list(_configs.keys())
    pool.get_config = MagicMock(side_effect=lambda name: _configs.get(name))
    pool.cancel = AsyncMock()
    return pool


def _cfg(desc: str = "", max_turns: int = 25, command: str = "claude") -> RuntimeConfig:
    return RuntimeConfig(
        backend_type="cli",
        command=command,
        description=desc,
        max_turns=max_turns,
    )


class TestStableDelegateSchema:
    def test_description_identical_regardless_of_pool_backends(self) -> None:
        pool_empty = _make_pool()
        pool_many = _make_pool({"claude": _cfg("Claude"), "codex": _cfg("Codex")})
        desc_empty = create_invoke_acp_agent_tool(pool_empty, workspace=_WORKSPACE).description
        desc_many = create_invoke_acp_agent_tool(pool_many, workspace=_WORKSPACE).description
        assert desc_empty == desc_many
        assert "Available agents" not in desc_empty

    @pytest.mark.asyncio
    async def test_key_error_lists_runtime_backends(self) -> None:
        pool = _make_pool({"claude": _cfg(), "codex": _cfg()})

        async def raise_key_error(*args, **kwargs):
            raise KeyError("Unknown backend 'nope'")
            yield  # type: ignore[misc]

        pool.run_turn = raise_key_error
        tool_func = create_invoke_acp_agent_tool(pool, workspace=_WORKSPACE)
        result = await tool_func.ainvoke({"agent_name": "nope", "task": "test", "mode": "persistent"})
        assert "Unknown backend" in result
        assert "Available backends: claude, codex" in result


class TestDelegationWorkspace:
    @pytest.mark.asyncio
    async def test_the_pool_is_told_the_workspace_and_the_task_goes_through_as_written(self) -> None:
        pool = _make_pool({"claude": _cfg()})
        seen: list[tuple[str, str]] = []

        async def capture(name, task, session_id, *, workspace, mode="persistent", roots=(), permissions=None):
            seen.append((task, workspace))
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = capture
        tool_func = create_invoke_acp_agent_tool(pool, workspace="/work/repo/")
        await tool_func.ainvoke({"agent_name": "claude", "task": "fix the bug", "mode": "persistent"})

        # The directory is an argument of the turn; the model's task is not rewritten to carry it.
        assert seen == [("fix the bug", "/work/repo")]

    def test_a_relative_workspace_is_refused_when_the_tool_is_created(self) -> None:
        with pytest.raises(ValueError, match="absolute path"):
            create_invoke_acp_agent_tool(_make_pool(), workspace="repo")

    @pytest.mark.asyncio
    async def test_the_extra_folders_are_asked_for_at_every_call_and_go_to_the_pool_each_in_one_spelling(self) -> None:
        pool = _make_pool({"claude": _cfg()})
        seen: list[tuple[str, ...]] = []
        granted = [["/work/second/", "/work/repo/", "/work/second"], ["/work/third"], []]

        async def capture(name, task, session_id, *, workspace, mode="persistent", roots=(), permissions=None):
            seen.append(tuple(roots))
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = capture
        tool_func = create_invoke_acp_agent_tool(pool, workspace="/work/repo", roots=lambda: granted.pop(0))
        for mode in ("persistent", "oneshot", "persistent"):
            await tool_func.ainvoke({"agent_name": "claude", "task": "a", "mode": mode})

        # A folder granted (or taken back) between two calls is in effect at the next one.
        assert seen == [("/work/second",), ("/work/third",), ()]

    @pytest.mark.asyncio
    async def test_a_relative_extra_folder_fails_the_call_with_the_error_text_and_runs_no_turn(self) -> None:
        pool = _make_pool({"claude": _cfg()})
        turns: list[str] = []

        async def capture(name, task, session_id, *, workspace, mode="persistent", roots=(), permissions=None):
            turns.append(name)
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = capture
        tool_func = create_invoke_acp_agent_tool(pool, workspace=_WORKSPACE, roots=lambda: ["second"])
        result = await tool_func.ainvoke({"agent_name": "claude", "task": "a", "mode": "persistent"})

        assert "root must be an absolute path" in result
        assert turns == []


class TestDelegationPermissions:
    @pytest.mark.asyncio
    async def test_the_hosts_permission_broker_goes_to_the_pool_with_every_turn(self) -> None:
        pool = _make_pool({"claude": _cfg()})
        seen: list[object] = []

        async def capture(name, task, session_id, *, workspace, mode="persistent", roots=(), permissions=None):
            seen.append(permissions)
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        class _Broker:
            async def decide(self, request: PermissionRequest) -> PermissionVerdict:
                return PermissionVerdict(allowed=True)

        broker = _Broker()
        pool.run_turn = capture

        with_broker = create_invoke_acp_agent_tool(pool, workspace=_WORKSPACE, permissions=broker)
        without_broker = create_invoke_acp_agent_tool(pool, workspace=_WORKSPACE)
        await with_broker.ainvoke({"agent_name": "claude", "task": "a", "mode": "persistent"})
        await without_broker.ainvoke({"agent_name": "claude", "task": "b", "mode": "persistent"})

        assert seen == [broker, None]


class TestCreateDelegateTool:
    def test_returns_tool_function(self) -> None:
        pool = _make_pool({"claude": _cfg()})
        tool_func = create_invoke_acp_agent_tool(pool, workspace=_WORKSPACE)
        assert tool_func.name == "invoke_acp_agent_tool"
        assert "Available agents" not in tool_func.description
        assert "configured backend" in tool_func.description

    @pytest.mark.asyncio
    async def test_invalid_mode_validation_error(self) -> None:
        from pydantic import ValidationError

        pool = _make_pool({"claude": _cfg()})
        tool_func = create_invoke_acp_agent_tool(pool, workspace=_WORKSPACE)
        with pytest.raises(ValidationError) as exc_info:
            await tool_func.ainvoke({"agent_name": "claude", "task": "test", "mode": "bad"})
        assert "Input should be 'persistent' or 'oneshot'" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_task_too_large(self) -> None:
        pool = _make_pool({"claude": _cfg()})
        tool_func = create_invoke_acp_agent_tool(pool, workspace=_WORKSPACE)
        huge_task = "x" * (MAX_TASK_BYTES + 100)
        result = await tool_func.ainvoke({"agent_name": "claude", "task": huge_task, "mode": "persistent"})
        assert "[error]" in result
        assert "too large" in result

    @pytest.mark.asyncio
    async def test_successful_delegation(self) -> None:
        pool = _make_pool({"claude": _cfg()})

        async def fake_run_turn(
            name: str,
            task: str,
            session_id: str,
            *,
            workspace: str,
            mode: str = "persistent",
            roots=(),
            permissions=None,
        ):
            yield create_event(RuntimeEventType.TEXT_DELTA, session_id, content="response text")
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = fake_run_turn
        tool_func = create_invoke_acp_agent_tool(pool, workspace=_WORKSPACE)
        result = await tool_func.ainvoke({"agent_name": "claude", "task": "write tests", "mode": "persistent"})
        assert "response text" in result
        assert "[Delegation:" in result

    @pytest.mark.asyncio
    async def test_unknown_agent_key_error(self) -> None:
        pool = _make_pool()

        async def raise_key_error(*args, **kwargs):
            raise KeyError("Unknown backend 'nope'")
            yield  # type: ignore[misc]

        pool.run_turn = raise_key_error
        pool.get_config = MagicMock(return_value=None)
        tool_func = create_invoke_acp_agent_tool(pool, workspace=_WORKSPACE)
        result = await tool_func.ainvoke({"agent_name": "nope", "task": "test", "mode": "persistent"})
        assert "Unknown backend" in result

    @pytest.mark.asyncio
    async def test_runtime_error_non_retryable(self) -> None:
        pool = _make_pool({"claude": _cfg()})

        async def raise_error(*args, **kwargs):
            raise RuntimeError("boom")
            yield  # type: ignore[misc]

        pool.run_turn = raise_error
        tool_func = create_invoke_acp_agent_tool(pool, workspace=_WORKSPACE)
        result = await tool_func.ainvoke({"agent_name": "claude", "task": "test", "mode": "persistent"})
        assert "[error]" in result
        assert "boom" in result

    @pytest.mark.asyncio
    async def test_retryable_error_retries(self) -> None:
        pool = _make_pool({"claude": _cfg()})
        call_count = 0

        async def fail_then_succeed(
            name, task, session_id, *, workspace, mode="persistent", roots=(), permissions=None
        ):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                exc = RuntimeError("transient")
                exc.retryable = True  # type: ignore[attr-defined]
                raise exc
            yield create_event(RuntimeEventType.TEXT_DELTA, session_id, content="ok")
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = fail_then_succeed
        tool_func = create_invoke_acp_agent_tool(pool, workspace=_WORKSPACE)
        result = await tool_func.ainvoke({"agent_name": "claude", "task": "test", "mode": "persistent"})
        assert "ok" in result
        assert call_count == 2

    @pytest.mark.asyncio
    async def test_retryable_error_exhausts_retries(self) -> None:
        pool = _make_pool({"claude": _cfg()})

        async def always_fail(name, task, session_id, *, workspace, mode="persistent", roots=(), permissions=None):
            exc = RuntimeError("always transient")
            exc.retryable = True  # type: ignore[attr-defined]
            raise exc
            yield  # type: ignore[misc]

        pool.run_turn = always_fail
        tool_func = create_invoke_acp_agent_tool(pool, workspace=_WORKSPACE)
        result = await tool_func.ainvoke({"agent_name": "claude", "task": "test", "mode": "persistent"})
        assert "[error]" in result
        assert "always transient" in result


class TestRunTurnAndCollect:
    @pytest.mark.asyncio
    async def test_text_collection(self) -> None:
        pool = _make_pool({"claude": _cfg()})

        async def fake_run_turn(name, task, session_id, *, workspace, mode="persistent", roots=(), permissions=None):
            yield create_event(RuntimeEventType.TEXT_DELTA, session_id, content="hello ")
            yield create_event(RuntimeEventType.TEXT_DELTA, session_id, content="world")
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = fake_run_turn
        result, meta = await _run_turn_and_collect(pool, "claude", "task", workspace=_WORKSPACE, mode="persistent")
        assert result == "hello world"
        assert meta["tool_calls"] == 0
        assert meta["errors"] == 0

    @pytest.mark.asyncio
    async def test_tool_start_counting(self) -> None:
        pool = _make_pool({"claude": _cfg()})

        async def fake_run_turn(name, task, session_id, *, workspace, mode="persistent", roots=(), permissions=None):
            yield create_event(RuntimeEventType.TOOL_START, session_id, tool_name="bash")
            yield create_event(RuntimeEventType.TOOL_START, session_id, tool_name="read")
            yield create_event(RuntimeEventType.TEXT_DELTA, session_id, content="done")
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = fake_run_turn
        _result, meta = await _run_turn_and_collect(pool, "claude", "task", workspace=_WORKSPACE, mode="persistent")
        assert meta["tool_calls"] == 2

    @pytest.mark.asyncio
    async def test_max_turns_exceeded(self) -> None:
        """A CLI without a native turn limit is stopped once its tool calls reach the configured limit."""
        pool = _make_pool({"codex": _cfg(max_turns=2, command="codex")})

        async def fake_run_turn(name, task, session_id, *, workspace, mode="persistent", roots=(), permissions=None):
            yield create_event(RuntimeEventType.TOOL_START, session_id, tool_name="bash")
            yield create_event(RuntimeEventType.TOOL_START, session_id, tool_name="read")
            yield create_event(RuntimeEventType.TOOL_START, session_id, tool_name="write")

        pool.run_turn = fake_run_turn
        result, _meta = await _run_turn_and_collect(pool, "codex", "task", workspace=_WORKSPACE, mode="persistent")
        assert "max turns limit reached (2/2)" in result
        pool.cancel.assert_awaited()

    @pytest.mark.asyncio
    async def test_usage_tracking(self) -> None:
        pool = _make_pool({"claude": _cfg()})

        async def fake_run_turn(name, task, session_id, *, workspace, mode="persistent", roots=(), permissions=None):
            yield create_event(RuntimeEventType.USAGE_UPDATE, session_id, input_tokens=100, output_tokens=50)
            yield create_event(RuntimeEventType.USAGE_UPDATE, session_id, input_tokens=200, output_tokens=100)
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = fake_run_turn
        _result, meta = await _run_turn_and_collect(pool, "claude", "task", workspace=_WORKSPACE, mode="persistent")
        assert "usage" in meta
        assert meta["usage"]["input_tokens"] == 300
        assert meta["usage"]["output_tokens"] == 150
        assert meta["usage"]["total_tokens"] == 450

    @pytest.mark.asyncio
    async def test_status_update_warning_increments_errors_without_abort(self) -> None:
        """Non-fatal item warning must increment errors in meta and allow text to complete."""
        pool = _make_pool({"codex": _cfg()})

        async def fake_run_turn(name, task, session_id, *, workspace, mode="persistent", roots=(), permissions=None):
            yield create_event(
                RuntimeEventType.STATUS_UPDATE,
                session_id,
                status="warning",
                message="Model metadata fallback warning",
            )
            yield create_event(RuntimeEventType.TEXT_DELTA, session_id, content="analysis completed")
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = fake_run_turn
        result, meta = await _run_turn_and_collect(pool, "codex", "task", workspace=_WORKSPACE, mode="persistent")
        assert result == "analysis completed"
        assert meta["errors"] == 1

    @pytest.mark.asyncio
    async def test_error_event_raises(self) -> None:
        pool = _make_pool({"claude": _cfg()})

        async def fake_run_turn(name, task, session_id, *, workspace, mode="persistent", roots=(), permissions=None):
            yield create_event(
                RuntimeEventType.ERROR,
                session_id,
                error=AcpError(code=AcpErrorCode.UNKNOWN, message="API error", retryable=True),
            )

        pool.run_turn = fake_run_turn
        with pytest.raises(RuntimeError, match="API error"):
            await _run_turn_and_collect(pool, "claude", "task", workspace=_WORKSPACE, mode="persistent")

    @pytest.mark.asyncio
    async def test_cancellation_propagation(self) -> None:
        pool = _make_pool({"claude": _cfg()})

        class FakeCancelToken:
            is_cancelled = True

        async def fake_run_turn(name, task, session_id, *, workspace, mode="persistent", roots=(), permissions=None):
            yield create_event(RuntimeEventType.TEXT_DELTA, session_id, content="partial")

        pool.run_turn = fake_run_turn
        with patch("myrm_agent_harness.toolkits.acp.acp_agent_tools.get_cancel_token", return_value=FakeCancelToken()):
            result, _meta = await _run_turn_and_collect(pool, "claude", "task", workspace=_WORKSPACE, mode="persistent")
        assert "cancelled" in result
        pool.cancel.assert_awaited()

    @pytest.mark.asyncio
    async def test_reasoning_delta_forwarded_to_sink(self) -> None:
        pool = _make_pool({"claude": _cfg()})
        sink = AsyncMock()

        async def fake_run_turn(name, task, session_id, *, workspace, mode="persistent", roots=(), permissions=None):
            yield create_event(RuntimeEventType.REASONING_DELTA, session_id, content="thinking...")
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = fake_run_turn
        with patch("myrm_agent_harness.toolkits.acp.acp_agent_tools.get_tool_progress_sink", return_value=sink):
            _result, _meta = await _run_turn_and_collect(
                pool, "claude", "task", workspace=_WORKSPACE, mode="persistent"
            )
        sink.emit.assert_awaited()

    @pytest.mark.asyncio
    async def test_status_update_forwarded_to_sink(self) -> None:
        pool = _make_pool({"claude": _cfg()})
        sink = AsyncMock()

        async def fake_run_turn(name, task, session_id, *, workspace, mode="persistent", roots=(), permissions=None):
            yield create_event(RuntimeEventType.STATUS_UPDATE, session_id, status="starting", message="boot")
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = fake_run_turn
        with patch("myrm_agent_harness.toolkits.acp.acp_agent_tools.get_tool_progress_sink", return_value=sink):
            _result, _meta = await _run_turn_and_collect(
                pool, "claude", "task", workspace=_WORKSPACE, mode="persistent"
            )
        sink.emit.assert_awaited()

    @pytest.mark.asyncio
    async def test_tool_start_forwarded_to_sink(self) -> None:
        pool = _make_pool({"claude": _cfg()})
        sink = AsyncMock()

        async def fake_run_turn(name, task, session_id, *, workspace, mode="persistent", roots=(), permissions=None):
            yield create_event(RuntimeEventType.TOOL_START, session_id, tool_name="bash")
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = fake_run_turn
        with patch("myrm_agent_harness.toolkits.acp.acp_agent_tools.get_tool_progress_sink", return_value=sink):
            _result, _meta = await _run_turn_and_collect(
                pool, "claude", "task", workspace=_WORKSPACE, mode="persistent"
            )
        sink.emit.assert_awaited()

    @pytest.mark.asyncio
    async def test_oneshot_session_id_unique(self) -> None:
        pool = _make_pool({"claude": _cfg()})
        captured_sessions: list[str] = []

        async def capture_session(name, task, session_id, *, workspace, mode="persistent", roots=(), permissions=None):
            captured_sessions.append(session_id)
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = capture_session
        await _run_turn_and_collect(pool, "claude", "t1", workspace=_WORKSPACE, mode="oneshot")
        await _run_turn_and_collect(pool, "claude", "t2", workspace=_WORKSPACE, mode="oneshot")
        assert len(captured_sessions) == 2
        assert captured_sessions[0] != captured_sessions[1]
        assert "oneshot" in captured_sessions[0]

    @pytest.mark.asyncio
    async def test_persistent_session_id_stable(self) -> None:
        pool = _make_pool({"claude": _cfg()})
        captured_sessions: list[str] = []

        async def capture_session(name, task, session_id, *, workspace, mode="persistent", roots=(), permissions=None):
            captured_sessions.append(session_id)
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = capture_session
        await _run_turn_and_collect(pool, "claude", "t1", workspace=_WORKSPACE, mode="persistent")
        await _run_turn_and_collect(pool, "claude", "t2", workspace=_WORKSPACE, mode="persistent")
        assert captured_sessions[0] == captured_sessions[1]
        assert "default" in captured_sessions[0]

    @pytest.mark.asyncio
    async def test_persistent_session_id_uses_scope(self) -> None:
        pool = _make_pool({"claude": _cfg()})
        captured_sessions: list[str] = []

        async def capture_session(name, task, session_id, *, workspace, mode="persistent", roots=(), permissions=None):
            captured_sessions.append(session_id)
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = capture_session
        await _run_turn_and_collect(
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
        pool = _make_pool({"claude": _cfg()})

        async def fake_run_turn(name, task, session_id, *, workspace, mode="persistent", roots=(), permissions=None):
            yield create_event(RuntimeEventType.TEXT_DELTA, session_id, content=None)
            yield create_event(RuntimeEventType.TEXT_DELTA, session_id, content="real text")
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = fake_run_turn
        result, _meta = await _run_turn_and_collect(pool, "claude", "task", workspace=_WORKSPACE, mode="persistent")
        assert result == "real text"

    @pytest.mark.asyncio
    async def test_no_usage_when_zero_tokens(self) -> None:
        pool = _make_pool({"claude": _cfg()})

        async def fake_run_turn(name, task, session_id, *, workspace, mode="persistent", roots=(), permissions=None):
            yield create_event(RuntimeEventType.TEXT_DELTA, session_id, content="result")
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = fake_run_turn
        _result, meta = await _run_turn_and_collect(pool, "claude", "task", workspace=_WORKSPACE, mode="persistent")
        assert "usage" not in meta

    @pytest.mark.asyncio
    async def test_truncation_applied(self) -> None:
        pool = _make_pool({"claude": _cfg()})

        async def fake_run_turn(name, task, session_id, *, workspace, mode="persistent", roots=(), permissions=None):
            yield create_event(RuntimeEventType.TEXT_DELTA, session_id, content="x" * 100_000)
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = fake_run_turn
        result, _meta = await _run_turn_and_collect(pool, "claude", "task", workspace=_WORKSPACE, mode="persistent")
        assert len(result) <= 50_100


class TestDelegateToolWithUsageEmit:
    @pytest.mark.asyncio
    async def test_usage_emitted_to_sink(self) -> None:
        pool = _make_pool({"claude": _cfg()})
        sink = AsyncMock()

        async def fake_run_turn(name, task, session_id, *, workspace, mode="persistent", roots=(), permissions=None):
            yield create_event(RuntimeEventType.USAGE_UPDATE, session_id, input_tokens=100, output_tokens=50)
            yield create_event(RuntimeEventType.TEXT_DELTA, session_id, content="done")
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = fake_run_turn
        tool_func = create_invoke_acp_agent_tool(pool, workspace=_WORKSPACE)
        with patch("myrm_agent_harness.toolkits.acp.acp_agent_tools.get_tool_progress_sink", return_value=sink):
            result = await tool_func.ainvoke({"agent_name": "claude", "task": "test", "mode": "persistent"})
        assert "tokens=" in result
        sink.emit.assert_awaited()
