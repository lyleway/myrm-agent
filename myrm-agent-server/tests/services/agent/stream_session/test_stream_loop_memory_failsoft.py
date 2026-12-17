"""A failing memory hook or status step must never cost a turn its ``message_end``; the memory fields are just left out."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import MagicMock, PropertyMock, patch

import pytest

from app.services.agent.stream_session import stream_message_end
from tests.support.stream_loop_session import Event, drive, lane_votes, make_session, of_type, scripted_stream

_HOOKS = "myrm_agent_harness.api.hooks"
_BRIEF_STATUS: dict[str, object] = {"state": "ready"}


@pytest.fixture(autouse=True)
def _quiet_memory_runtime() -> Iterator[None]:
    """No lane heuristics, no memory runtime state and no telemetry side effects, unless a test overrides one."""
    with (
        lane_votes(),
        patch(f"{_HOOKS}.get_memory_runtime_budget", return_value=None),
        patch(f"{_HOOKS}.get_memory_runtime_injection", return_value=None),
        patch.object(stream_message_end, "observe_memory_brief_status_payload"),
        patch.object(stream_message_end, "enqueue_memory_brief_status_telemetry"),
    ):
        yield


def _session_with_brief_status() -> SimpleNamespace:
    return make_session(extra_context={"memory_brief_status": dict(_BRIEF_STATUS)})


async def _message_end_of(session: SimpleNamespace) -> Event:
    return of_type(await drive(session, scripted_stream([{"type": "message_end"}])), "message_end")[0]


@pytest.mark.asyncio
async def test_unreadable_reply_content_leaves_out_the_citations() -> None:
    session = make_session()
    type(session.collector).content = PropertyMock(side_effect=RuntimeError("no content"))

    end = await _message_end_of(session)

    assert "citations" not in end


@pytest.mark.asyncio
async def test_unavailable_memory_hooks_leave_out_the_budget_and_keep_the_brief_status() -> None:
    with patch.dict(sys.modules, {_HOOKS: None}):
        end = await _message_end_of(_session_with_brief_status())

    assert "memoryBudget" not in end
    assert end["memory_brief_status"] == _BRIEF_STATUS


@pytest.mark.asyncio
async def test_an_unreadable_injection_leaves_out_the_injection_and_keeps_the_brief_status() -> None:
    with patch(f"{_HOOKS}.get_memory_runtime_injection", side_effect=RuntimeError("no injection")):
        end = await _message_end_of(_session_with_brief_status())

    assert end["memory_brief_status"] == _BRIEF_STATUS


@pytest.mark.asyncio
async def test_a_status_payload_that_cannot_be_built_leaves_out_the_status() -> None:
    with patch.object(stream_message_end, "build_memory_brief_status_payload", side_effect=RuntimeError("bad status")):
        end = await _message_end_of(_session_with_brief_status())

    assert "memory_brief_status" not in end


@pytest.mark.asyncio
async def test_a_failing_status_observer_keeps_the_status() -> None:
    observer = MagicMock(side_effect=RuntimeError("observer down"))

    with patch.object(stream_message_end, "observe_memory_brief_status_payload", observer):
        end = await _message_end_of(_session_with_brief_status())

    observer.assert_called_once()
    assert end["memory_brief_status"] == _BRIEF_STATUS
