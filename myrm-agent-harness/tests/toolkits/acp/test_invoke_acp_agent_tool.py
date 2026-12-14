"""The delegation tool: its schema, workspace, permissions and the call with its retries."""

from __future__ import annotations

import os
from collections.abc import AsyncGenerator
from typing import Unpack
from unittest.mock import MagicMock

import pytest

from myrm_agent_harness.toolkits.acp.acp_agent_tools import (
    MAX_TASK_BYTES,
    create_invoke_acp_agent_tool,
)
from myrm_agent_harness.toolkits.acp.delegate_report import DelegatedTurnError
from myrm_agent_harness.toolkits.acp.types import (
    AcpErrorCode,
    PermissionRequest,
    PermissionVerdict,
    RuntimeEvent,
    RuntimeEventType,
    create_event,
)
from tests.toolkits.acp._delegate_pool import TurnOptions, config, make_pool
from tests.toolkits.acp.host_paths import absolute

_WORKSPACE = absolute("workspace")


class TestStableDelegateSchema:
    def test_description_identical_regardless_of_pool_backends(self) -> None:
        pool_empty = make_pool()
        pool_many = make_pool({"claude": config("Claude"), "codex": config("Codex")})
        desc_empty = create_invoke_acp_agent_tool(pool_empty, workspace=_WORKSPACE).description
        desc_many = create_invoke_acp_agent_tool(pool_many, workspace=_WORKSPACE).description
        assert desc_empty == desc_many
        assert "Available agents" not in desc_empty

    @pytest.mark.asyncio
    async def test_key_error_lists_runtime_backends(self) -> None:
        pool = make_pool({"claude": config(), "codex": config()})

        async def raise_key_error(
            name: str, task: str, session_id: str, **options: Unpack[TurnOptions]
        ) -> AsyncGenerator[RuntimeEvent]:
            raise KeyError("Unknown backend 'nope'")
            yield  # unreachable: makes the stand-in an async generator, which fails at its first step

        pool.run_turn = raise_key_error
        tool_func = create_invoke_acp_agent_tool(pool, workspace=_WORKSPACE)
        result = await tool_func.ainvoke({"agent_name": "nope", "task": "test", "mode": "persistent"})
        assert "Unknown backend" in result
        assert "Available backends: claude, codex" in result


class TestDelegationWorkspace:
    @pytest.mark.asyncio
    async def test_the_pool_is_told_the_workspace_and_the_task_goes_through_as_written(self) -> None:
        pool = make_pool({"claude": config()})
        seen: list[tuple[str, str]] = []

        async def capture(
            name: str, task: str, session_id: str, **options: Unpack[TurnOptions]
        ) -> AsyncGenerator[RuntimeEvent]:
            seen.append((task, options["workspace"]))
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = capture
        repo = absolute("work", "repo")
        tool_func = create_invoke_acp_agent_tool(pool, workspace=repo + os.sep)
        await tool_func.ainvoke({"agent_name": "claude", "task": "fix the bug", "mode": "persistent"})

        # The directory is an argument of the turn; the model's task is not rewritten to carry it.
        assert seen == [("fix the bug", repo)]

    def test_a_relative_workspace_is_refused_when_the_tool_is_created(self) -> None:
        with pytest.raises(ValueError, match="absolute path"):
            create_invoke_acp_agent_tool(make_pool(), workspace="repo")

    @pytest.mark.asyncio
    async def test_the_extra_folders_are_asked_for_at_every_call_and_go_to_the_pool_each_in_one_spelling(self) -> None:
        pool = make_pool({"claude": config()})
        seen: list[tuple[str, ...]] = []
        repo, second, third = (absolute("work", name) for name in ("repo", "second", "third"))
        granted = [[second + os.sep, repo + os.sep, second], [third], []]

        async def capture(
            name: str, task: str, session_id: str, **options: Unpack[TurnOptions]
        ) -> AsyncGenerator[RuntimeEvent]:
            seen.append(tuple(options["roots"]))
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = capture
        tool_func = create_invoke_acp_agent_tool(pool, workspace=repo, roots=lambda: granted.pop(0))
        for mode in ("persistent", "oneshot", "persistent"):
            await tool_func.ainvoke({"agent_name": "claude", "task": "a", "mode": mode})

        # A folder granted (or taken back) between two calls is in effect at the next one.
        assert seen == [(second,), (third,), ()]

    @pytest.mark.asyncio
    async def test_a_relative_extra_folder_fails_the_call_with_the_error_text_and_runs_no_turn(self) -> None:
        pool = make_pool({"claude": config()})
        turns: list[str] = []

        async def capture(
            name: str, task: str, session_id: str, **options: Unpack[TurnOptions]
        ) -> AsyncGenerator[RuntimeEvent]:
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
        pool = make_pool({"claude": config()})
        seen: list[object] = []

        async def capture(
            name: str, task: str, session_id: str, **options: Unpack[TurnOptions]
        ) -> AsyncGenerator[RuntimeEvent]:
            seen.append(options["permissions"])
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
        pool = make_pool({"claude": config()})
        tool_func = create_invoke_acp_agent_tool(pool, workspace=_WORKSPACE)
        assert tool_func.name == "invoke_acp_agent_tool"
        assert "Available agents" not in tool_func.description
        assert "configured backend" in tool_func.description

    @pytest.mark.asyncio
    async def test_invalid_mode_validation_error(self) -> None:
        from pydantic import ValidationError

        pool = make_pool({"claude": config()})
        tool_func = create_invoke_acp_agent_tool(pool, workspace=_WORKSPACE)
        with pytest.raises(ValidationError) as exc_info:
            await tool_func.ainvoke({"agent_name": "claude", "task": "test", "mode": "bad"})
        assert "Input should be 'persistent' or 'oneshot'" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_task_too_large(self) -> None:
        pool = make_pool({"claude": config()})
        tool_func = create_invoke_acp_agent_tool(pool, workspace=_WORKSPACE)
        huge_task = "x" * (MAX_TASK_BYTES + 100)
        result = await tool_func.ainvoke({"agent_name": "claude", "task": huge_task, "mode": "persistent"})
        assert "[error]" in result
        assert "too large" in result

    @pytest.mark.asyncio
    async def test_successful_delegation(self) -> None:
        pool = make_pool({"claude": config()})

        async def fake_run_turn(
            name: str, task: str, session_id: str, **options: Unpack[TurnOptions]
        ) -> AsyncGenerator[RuntimeEvent]:
            yield create_event(RuntimeEventType.TEXT_DELTA, session_id, content="response text")
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = fake_run_turn
        tool_func = create_invoke_acp_agent_tool(pool, workspace=_WORKSPACE)
        result = await tool_func.ainvoke({"agent_name": "claude", "task": "write tests", "mode": "persistent"})
        assert "response text" in result
        assert "[Delegation:" in result

    @pytest.mark.asyncio
    async def test_unknown_agent_key_error(self) -> None:
        pool = make_pool()

        async def raise_key_error(
            name: str, task: str, session_id: str, **options: Unpack[TurnOptions]
        ) -> AsyncGenerator[RuntimeEvent]:
            raise KeyError("Unknown backend 'nope'")
            yield  # unreachable: makes the stand-in an async generator, which fails at its first step

        pool.run_turn = raise_key_error
        pool.get_config = MagicMock(return_value=None)
        tool_func = create_invoke_acp_agent_tool(pool, workspace=_WORKSPACE)
        result = await tool_func.ainvoke({"agent_name": "nope", "task": "test", "mode": "persistent"})
        assert "Unknown backend" in result

    @pytest.mark.asyncio
    async def test_runtime_error_non_retryable(self) -> None:
        pool = make_pool({"claude": config()})

        async def raise_error(
            name: str, task: str, session_id: str, **options: Unpack[TurnOptions]
        ) -> AsyncGenerator[RuntimeEvent]:
            raise RuntimeError("boom")
            yield  # unreachable: makes the stand-in an async generator, which fails at its first step

        pool.run_turn = raise_error
        tool_func = create_invoke_acp_agent_tool(pool, workspace=_WORKSPACE)
        result = await tool_func.ainvoke({"agent_name": "claude", "task": "test", "mode": "persistent"})
        assert "[error]" in result
        assert "boom" in result

    @pytest.mark.asyncio
    async def test_a_crash_before_any_tool_call_is_run_once_more(self) -> None:
        pool = make_pool({"claude": config()})
        call_count = 0

        async def crash_then_succeed(
            name: str, task: str, session_id: str, **options: Unpack[TurnOptions]
        ) -> AsyncGenerator[RuntimeEvent]:
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                raise DelegatedTurnError("transient", code=AcpErrorCode.PROCESS_CRASHED, retryable=True)
            yield create_event(RuntimeEventType.TEXT_DELTA, session_id, content="ok")
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = crash_then_succeed
        tool_func = create_invoke_acp_agent_tool(pool, workspace=_WORKSPACE)
        result = await tool_func.ainvoke({"agent_name": "claude", "task": "test", "mode": "persistent"})
        assert "ok" in result
        assert call_count == 2

    @pytest.mark.asyncio
    async def test_a_task_that_crashes_every_time_is_run_twice_and_then_reported(self) -> None:
        pool = make_pool({"claude": config()})
        call_count = 0

        async def always_crash(
            name: str, task: str, session_id: str, **options: Unpack[TurnOptions]
        ) -> AsyncGenerator[RuntimeEvent]:
            nonlocal call_count
            call_count += 1
            raise DelegatedTurnError("always transient", code=AcpErrorCode.PROCESS_CRASHED, retryable=True)
            yield  # unreachable: makes the stand-in an async generator, which fails at its first step

        pool.run_turn = always_crash
        tool_func = create_invoke_acp_agent_tool(pool, workspace=_WORKSPACE)
        result = await tool_func.ainvoke({"agent_name": "claude", "task": "test", "mode": "persistent"})
        assert result == "[error] Delegation to 'claude' failed: process_crashed: always transient"
        assert call_count == 2
