"""A subagent announces its end in the session it was spawned in.

A parent agent keeps its session in its run context, not in a ``session_id`` attribute, so the ``complete`` lifecycle event takes the session
the spawn registered for the child. Announced under an empty session, the end of a subagent reached nobody: the server ignores events without
a session, and the page that showed the subagent running never learned that it had ended.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from unittest.mock import MagicMock, patch

import pytest

from myrm_agent_harness.agent.base_agent import BaseAgent
from myrm_agent_harness.agent.sub_agents.manager import (
    ACTIVE_SUBAGENT_SESSIONS,
    COMPLETED_SUBAGENT_RESULTS,
    SubagentManager,
)
from myrm_agent_harness.agent.sub_agents.types import SubAgentResult, SubAgentStatus

_SESSION_ID = "chat_7"


@pytest.fixture(autouse=True)
def _no_registry_leftovers() -> Iterator[None]:
    yield
    ACTIVE_SUBAGENT_SESSIONS.pop("t1", None)
    COMPLETED_SUBAGENT_RESULTS.pop("t1", None)


def _manager_of_an_agent_that_has_no_session_attribute() -> SubagentManager:
    parent = MagicMock(spec=BaseAgent)
    parent._last_context = {"session_id": _SESSION_ID}
    assert not hasattr(parent, "session_id")
    with patch("myrm_agent_harness.agent.hooks.graceful_shutdown.get_shutdown_manager") as shutdown:
        shutdown.return_value = MagicMock()
        return SubagentManager(parent_agent=parent)


def _task_that_ended_as(ending: SubAgentStatus) -> MagicMock:
    task = MagicMock()
    task.cancelled.return_value = ending is SubAgentStatus.CANCELLED
    if ending is SubAgentStatus.FAILED:
        task.result.side_effect = RuntimeError("boom")
    else:
        task.result.return_value = SubAgentResult(
            success=True,
            task_id="t1",
            agent_type="worker",
            result="done",
            completed_at=time.time(),
            status=SubAgentStatus.COMPLETED,
        )
    return task


@pytest.mark.parametrize("ending", [SubAgentStatus.COMPLETED, SubAgentStatus.FAILED, SubAgentStatus.CANCELLED])
def test_a_subagent_that_ended_announces_it_in_the_session_it_was_spawned_in(ending: SubAgentStatus) -> None:
    manager = _manager_of_an_agent_that_has_no_session_attribute()
    ACTIVE_SUBAGENT_SESSIONS["t1"] = _SESSION_ID
    task = _task_that_ended_as(ending)
    manager._children["t1"] = task
    manager._children_types["t1"] = "worker"

    with patch("myrm_agent_harness.agent.sub_agents.manager._emit_global_subagent_event") as emit:
        manager._cleanup_child("t1", task)

    emit.assert_called_once()
    event_name, task_id, session_id, data = emit.call_args.args
    assert (event_name, task_id, session_id, data.status) == ("complete", "t1", _SESSION_ID, ending.value)
