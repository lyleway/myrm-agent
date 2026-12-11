"""How the delegate tool shows a turn to its host: the steps of its tool calls and the notices of what the turn lacked."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Sequence
from typing import Unpack
from unittest.mock import AsyncMock, patch

import pytest

from myrm_agent_harness.toolkits.acp.context_brief import HISTORY_RELAYED_STATUS
from myrm_agent_harness.toolkits.acp.delegate_turn import run_turn_and_collect
from myrm_agent_harness.toolkits.acp.mcp_servers import MEMORY_SERVER_NAME
from myrm_agent_harness.toolkits.acp.status_updates import (
    IMAGES_NOT_SENT_STATUS,
    MCP_NOT_ATTACHED_STATUS,
    ROOTS_NOT_ATTACHED_STATUS,
    UNAPPROVED_WRITE_STATUS,
    ContinuityStatus,
    mcp_not_attached_event,
    roots_not_attached_event,
)
from myrm_agent_harness.toolkits.acp.types import RuntimeEvent, RuntimeEventType, create_event
from tests.toolkits.acp._delegate_pool import TurnOptions, agent_pool
from tests.toolkits.acp.host_paths import absolute

_RUNNER = "myrm_agent_harness.toolkits.acp.delegate_turn"
_WORKSPACE = absolute("tmp", "ws")


class TestProgressSteps:
    @staticmethod
    def _emitted(sink: AsyncMock) -> list[dict[str, object]]:
        return [call.args[0] for call in sink.emit.await_args_list]

    @pytest.mark.asyncio
    async def test_a_tool_step_says_what_the_call_works_on(self) -> None:
        pool = agent_pool("claude")
        sink = AsyncMock()

        async def stream(
            name: str, task: str, session_id: str, **options: Unpack[TurnOptions]
        ) -> AsyncGenerator[RuntimeEvent]:
            yield create_event(RuntimeEventType.TOOL_START, session_id, tool_name="Bash", summary="npm test")
            yield create_event(RuntimeEventType.TOOL_START, session_id, tool_name="Read", summary="")
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = stream
        with patch(f"{_RUNNER}.get_tool_progress_sink", return_value=sink):
            await run_turn_and_collect(pool, "agent", "task", workspace=_WORKSPACE, mode="persistent")

        steps = self._emitted(sink)
        assert [step["data"] for step in steps] == [[{"text": "agent: Bash — npm test"}], [{"text": "agent: Read"}]]
        assert {step["step_key"] for step in steps} == {"delegation_agent_tool"}

    @pytest.mark.asyncio
    @pytest.mark.parametrize("status", list(ContinuityStatus))
    async def test_a_continuity_notice_is_a_finished_step_without_text(self, status: ContinuityStatus) -> None:
        """The UI words these itself; the harness only says which one happened."""
        pool = agent_pool("claude")
        sink = AsyncMock()

        async def stream(
            name: str, task: str, session_id: str, **options: Unpack[TurnOptions]
        ) -> AsyncGenerator[RuntimeEvent]:
            yield create_event(RuntimeEventType.STATUS_UPDATE, session_id, status=status)
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = stream
        with patch(f"{_RUNNER}.get_tool_progress_sink", return_value=sink):
            await run_turn_and_collect(pool, "agent", "task", workspace=_WORKSPACE, mode="persistent")

        assert self._emitted(sink) == [
            {
                "type": "tasks_steps",
                "step_key": f"delegation_agent_{status.value}",
                "tool_name": "delegate:agent",
                "status": "completed",
                "data": [],
            }
        ]

    @pytest.mark.asyncio
    async def test_folders_an_agent_was_not_given_are_a_finished_step_without_text(self) -> None:
        """Which folders were left out is the host's to word; the user is told only that the agent worked without them."""
        pool = agent_pool("claude")
        sink = AsyncMock()

        async def stream(
            name: str, task: str, session_id: str, **options: Unpack[TurnOptions]
        ) -> AsyncGenerator[RuntimeEvent]:
            yield roots_not_attached_event(session_id, 2)
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = stream
        with patch(f"{_RUNNER}.get_tool_progress_sink", return_value=sink):
            await run_turn_and_collect(pool, "agent", "task", workspace=_WORKSPACE, mode="persistent")

        assert self._emitted(sink) == [
            {
                "type": "tasks_steps",
                "step_key": f"delegation_agent_{ROOTS_NOT_ATTACHED_STATUS}",
                "tool_name": "delegate:agent",
                "status": "completed",
                "data": [],
            }
        ]

    @pytest.mark.asyncio
    async def test_the_folders_of_the_tool_reach_the_pool_with_the_turn(self) -> None:
        pool = agent_pool("claude")
        seen: list[Sequence[str]] = []

        async def stream(
            name: str, task: str, session_id: str, **options: Unpack[TurnOptions]
        ) -> AsyncGenerator[RuntimeEvent]:
            seen.append(options["roots"])
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = stream
        await run_turn_and_collect(
            pool, "agent", "task", workspace=_WORKSPACE, roots=["/work/second"], mode="persistent"
        )

        assert seen == [["/work/second"]]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("servers", "step"),
        [
            pytest.param(
                [MEMORY_SERVER_NAME],
                {"step_key": f"delegation_agent_{MCP_NOT_ATTACHED_STATUS}", "status": "completed", "data": []},
                id="memory",
            ),
            pytest.param(
                ["docs"],
                {"step_key": "delegation_agent_status", "data": [{"text": "agent: mcp_not_attached"}]},
                id="another-server",
            ),
        ],
    )
    async def test_servers_an_agent_was_not_given_are_worded_by_which_server_it_was(
        self, servers: list[str], step: dict[str, object]
    ) -> None:
        """The memory notice is worded about the user's memory, so only the memory server's absence earns it."""
        pool = agent_pool("claude")
        sink = AsyncMock()

        async def stream(
            name: str, task: str, session_id: str, **options: Unpack[TurnOptions]
        ) -> AsyncGenerator[RuntimeEvent]:
            yield mcp_not_attached_event(session_id, servers)
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = stream
        with patch(f"{_RUNNER}.get_tool_progress_sink", return_value=sink):
            await run_turn_and_collect(pool, "agent", "task", workspace=_WORKSPACE, mode="persistent")

        assert self._emitted(sink) == [{"type": "tasks_steps", "tool_name": "delegate:agent", **step}]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("status", "state"),
        [
            (IMAGES_NOT_SENT_STATUS, "completed"),
            (HISTORY_RELAYED_STATUS, "completed"),
            (UNAPPROVED_WRITE_STATUS, "warning"),
        ],
    )
    async def test_a_host_notice_is_the_same_step_in_the_same_state_as_the_direct_stream(
        self, status: str, state: str
    ) -> None:
        """Both paths show these notices as the same step in the same state, and none of them is an error."""
        pool = agent_pool("claude")
        sink = AsyncMock()

        async def stream(
            name: str, task: str, session_id: str, **options: Unpack[TurnOptions]
        ) -> AsyncGenerator[RuntimeEvent]:
            yield create_event(RuntimeEventType.STATUS_UPDATE, session_id, status=status)
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = stream
        with patch(f"{_RUNNER}.get_tool_progress_sink", return_value=sink):
            _result, meta = await run_turn_and_collect(pool, "agent", "task", workspace=_WORKSPACE, mode="persistent")

        assert self._emitted(sink) == [
            {
                "type": "tasks_steps",
                "step_key": f"delegation_agent_{status}",
                "tool_name": "delegate:agent",
                "status": state,
                "data": [],
            }
        ]
        assert meta["errors"] == 0

    @pytest.mark.asyncio
    async def test_other_statuses_stay_running_text_steps(self) -> None:
        pool = agent_pool("claude")
        sink = AsyncMock()

        async def stream(
            name: str, task: str, session_id: str, **options: Unpack[TurnOptions]
        ) -> AsyncGenerator[RuntimeEvent]:
            yield create_event(RuntimeEventType.STATUS_UPDATE, session_id, status="starting")
            yield create_event(RuntimeEventType.DONE, session_id, stop_reason="end_turn")

        pool.run_turn = stream
        with patch(f"{_RUNNER}.get_tool_progress_sink", return_value=sink):
            await run_turn_and_collect(pool, "agent", "task", workspace=_WORKSPACE, mode="persistent")

        assert self._emitted(sink) == [
            {
                "type": "tasks_steps",
                "step_key": "delegation_agent_status",
                "tool_name": "delegate:agent",
                "data": [{"text": "agent: starting"}],
            }
        ]
