"""The end of a subagent reaches the page as an updated tree.

The harness announces the end of a child as a lifecycle event and the bridge builds the tree the page shows from it. Each side was tried only with an
event made by hand; here the event is the one a real manager emits for a parent shaped like the product's agent, which keeps its session in its run
context. An end announced under no session is ignored by the bridge, and the page then keeps showing the subagent as running.
"""

import asyncio
from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from myrm_agent_harness.agent.base_agent import BaseAgent
from myrm_agent_harness.agent.sub_agents.manager import (
    ACTIVE_SUBAGENT_SESSIONS,
    COMPLETED_SUBAGENT_RESULTS,
    SubagentManager,
)
from myrm_agent_harness.runtime.events.system_events import SubagentLifecycleEvent

from app.lifecycle.harness_bridge import _handle_subagent_event, _pending_subagent_events
from app.services.event.app_event_bus import AppEventType

_SESSION_ID = "chat_7"


@pytest.fixture(autouse=True)
def _no_leftovers() -> Iterator[None]:
    yield
    ACTIVE_SUBAGENT_SESSIONS.pop("t1", None)
    COMPLETED_SUBAGENT_RESULTS.pop("t1", None)
    _pending_subagent_events.pop(_SESSION_ID, None)


def _manager_of_an_agent_that_has_no_session_attribute() -> SubagentManager:
    parent = MagicMock(spec=BaseAgent)
    parent._last_context = {"session_id": _SESSION_ID}
    with patch("myrm_agent_harness.agent.hooks.graceful_shutdown.get_shutdown_manager") as shutdown:
        shutdown.return_value = MagicMock()
        return SubagentManager(parent_agent=parent)


@pytest.mark.asyncio
async def test_a_cancelled_subagent_is_in_the_tree_the_page_is_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.lifecycle.harness_bridge._COALESCE_DELAY_SECONDS", 0.0)
    manager = _manager_of_an_agent_that_has_no_session_attribute()
    ACTIVE_SUBAGENT_SESSIONS["t1"] = _SESSION_ID
    task = MagicMock()
    task.cancelled.return_value = True
    manager._children["t1"] = task
    manager._children_types["t1"] = "worker"

    announced: list[SubagentLifecycleEvent] = []
    harness_bus = MagicMock()
    harness_bus.publish.side_effect = announced.append
    with (
        patch("myrm_agent_harness.runtime.events.get_event_bus", return_value=harness_bus),
        patch("myrm_agent_harness.agent.sub_agents.manager.drop_subagent_checkpoint_if_terminal", new=AsyncMock()),
    ):
        manager._cleanup_child("t1", task)
    assert [event.event_name for event in announced] == ["complete"]

    gateway = MagicMock()
    gateway._session_info.get.return_value = None
    with (
        patch("app.lifecycle.harness_bridge.get_server_bus") as server_bus,
        patch("app.lifecycle.harness_bridge.get_agent_gateway", return_value=gateway),
        patch(
            "myrm_agent_harness.agent.sub_agents.checkpoint.saver.SubagentCheckpointStorage.list_checkpoints",
            new_callable=AsyncMock,
            return_value=[],
        ),
    ):
        await _handle_subagent_event(announced[0])
        for _ in range(100):
            if _SESSION_ID not in _pending_subagent_events:
                break
            await asyncio.sleep(0.01)

    updates = [
        call.args[0]
        for call in server_bus.return_value.publish.call_args_list
        if call.args[0].event_type == AppEventType.SUBAGENTS_UPDATED
    ]
    assert [[(node["task_id"], node["status"]) for node in update.data["tree"]] for update in updates] == [[("t1", "cancelled")]]
    assert updates[0].data["chat_id"] == "7"
