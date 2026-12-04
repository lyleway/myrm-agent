"""The subagent tree the bridge publishes after a burst of lifecycle events is the tree as it stands when the build ends its one wait.

The bridge coalesces a burst of events into one build of the tree. The build waits once, for the checkpoint listing, and an event that
lands during that wait is swallowed by the build's pending slot: the tree it publishes has to show the children as they are once the
wait is over. Read before the wait, it would reach the page out of date, and the page (which only changes on an update) would keep it.
"""

import asyncio
from unittest.mock import MagicMock, patch

import pytest
from myrm_agent_harness.runtime.events.system_events import SubagentLifecycleData, SubagentLifecycleEvent

from app.lifecycle.harness_bridge import _handle_subagent_event, _pending_subagent_events
from app.services.event.app_event_bus import AppEventType

_SESSION_ID = "chat_test_event_during_build"


def _progress() -> SubagentLifecycleEvent:
    return SubagentLifecycleEvent(
        session_id=_SESSION_ID, event_name="progress", task_id="t1", data=SubagentLifecycleData(extra={})
    )


def _gateway_holding(children: list[dict[str, object]]) -> MagicMock:
    """A gateway whose session's agent lists ``children`` as they are at the moment it is asked."""
    agent = MagicMock()
    agent.subagent_manager.list_children.side_effect = lambda: [dict(child) for child in children]
    info = MagicMock()
    info.agent.return_value = agent
    gateway = MagicMock()
    gateway._session_info.get.return_value = info
    return gateway


@pytest.mark.asyncio
async def test_a_subagent_that_ends_while_the_checkpoints_are_being_listed_is_in_the_tree_that_is_published(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.lifecycle.harness_bridge._COALESCE_DELAY_SECONDS", 0.0)
    _pending_subagent_events.pop(_SESSION_ID, None)
    children: list[dict[str, object]] = [{"task_id": "t1", "status": "running"}]
    listing_started = asyncio.Event()
    release_listing = asyncio.Event()

    async def list_checkpoints(_storage: object, **_: object) -> list[object]:
        listing_started.set()
        await release_listing.wait()
        return []

    with (
        patch("app.lifecycle.harness_bridge.get_server_bus") as mock_get_bus,
        patch("app.lifecycle.harness_bridge.get_agent_gateway", return_value=_gateway_holding(children)),
        patch(
            "myrm_agent_harness.agent.sub_agents.checkpoint.saver.SubagentCheckpointStorage.list_checkpoints",
            new=list_checkpoints,
        ),
    ):
        await _handle_subagent_event(_progress())
        await asyncio.wait_for(listing_started.wait(), timeout=5)
        # The subagent ends while the build waits for the listing; its own event finds the build's slot taken.
        children[0]["status"] = "completed"
        await _handle_subagent_event(_progress())
        release_listing.set()
        for _ in range(100):
            if _SESSION_ID not in _pending_subagent_events:
                break
            await asyncio.sleep(0.01)

    published = [call.args[0] for call in mock_get_bus.return_value.publish.call_args_list]
    trees = [
        [node["status"] for node in event.data["tree"]]
        for event in published
        if event.event_type == AppEventType.SUBAGENTS_UPDATED
    ]
    assert trees[-1] == ["completed"], trees
    assert _SESSION_ID not in _pending_subagent_events


@pytest.mark.asyncio
async def test_an_event_after_the_tree_was_published_schedules_the_next_build(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.lifecycle.harness_bridge._COALESCE_DELAY_SECONDS", 0.0)
    _pending_subagent_events.pop(_SESSION_ID, None)
    children: list[dict[str, object]] = [{"task_id": "t1", "status": "running"}]

    async def list_checkpoints(_storage: object, **_: object) -> list[object]:
        return []

    async def wait_until_built() -> None:
        for _ in range(100):
            if _SESSION_ID not in _pending_subagent_events:
                return
            await asyncio.sleep(0.01)

    with (
        patch("app.lifecycle.harness_bridge.get_server_bus") as mock_get_bus,
        patch("app.lifecycle.harness_bridge.get_agent_gateway", return_value=_gateway_holding(children)),
        patch(
            "myrm_agent_harness.agent.sub_agents.checkpoint.saver.SubagentCheckpointStorage.list_checkpoints",
            new=list_checkpoints,
        ),
    ):
        await _handle_subagent_event(_progress())
        await wait_until_built()
        children[0]["status"] = "completed"
        await _handle_subagent_event(_progress())
        await wait_until_built()

    published = [call.args[0] for call in mock_get_bus.return_value.publish.call_args_list]
    trees = [
        [node["status"] for node in event.data["tree"]]
        for event in published
        if event.event_type == AppEventType.SUBAGENTS_UPDATED
    ]
    assert trees == [["running"], ["completed"]]
