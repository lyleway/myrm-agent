"""A request nobody answers ends the turn of a task; every other answer passes through untouched."""

from __future__ import annotations

import pytest
from myrm_agent_harness.toolkits.acp.types import PermissionRequest, PermissionVerdict
from myrm_agent_harness.utils import CancellationToken

from app.services.approvals.external_agent_permission import NO_ANSWER_MESSAGE, TASK_RUN_INACTIVE_MESSAGE
from app.services.kanban.task_runner.external.permissions import UnansweredWatch

_REQUEST = PermissionRequest(
    agent="claude", session_id="claude-t1", tool_name="Bash", kind="execute", title="Run tests", input={"command": "pytest"}
)


class _Answers:
    def __init__(self, verdict: PermissionVerdict | Exception) -> None:
        self._verdict = verdict
        self.asked: list[PermissionRequest] = []

    async def decide(self, request: PermissionRequest) -> PermissionVerdict:
        self.asked.append(request)
        if isinstance(self._verdict, Exception):
            raise self._verdict
        return self._verdict


async def test_a_request_nobody_answered_is_refused_and_stops_the_turn() -> None:
    stop = CancellationToken()
    watch = UnansweredWatch(_Answers(PermissionVerdict(allowed=False, message=NO_ANSWER_MESSAGE)), stop)

    verdict = await watch.decide(_REQUEST)

    assert verdict == PermissionVerdict(allowed=False, message=NO_ANSWER_MESSAGE)
    assert watch.unanswered is True
    assert stop.is_cancelled


async def test_an_inactive_task_run_refusal_stops_the_turn_without_marking_unanswered() -> None:
    stop = CancellationToken()
    watch = UnansweredWatch(_Answers(PermissionVerdict(allowed=False, message=TASK_RUN_INACTIVE_MESSAGE)), stop)

    verdict = await watch.decide(_REQUEST)

    assert verdict == PermissionVerdict(allowed=False, message=TASK_RUN_INACTIVE_MESSAGE)
    assert watch.unanswered is False
    assert stop.is_cancelled is True
    assert stop.cancel_reason == "task_run_inactive"


async def test_a_refusal_by_the_person_does_not_stop_the_turn() -> None:
    stop = CancellationToken()
    watch = UnansweredWatch(_Answers(PermissionVerdict(allowed=False, message="not that file")), stop)

    verdict = await watch.decide(_REQUEST)

    assert verdict == PermissionVerdict(allowed=False, message="not that file")
    assert watch.unanswered is False
    assert not stop.is_cancelled


async def test_an_approval_passes_through() -> None:
    inner = _Answers(PermissionVerdict(allowed=True))
    stop = CancellationToken()
    watch = UnansweredWatch(inner, stop)

    assert await watch.decide(_REQUEST) == PermissionVerdict(allowed=True)
    assert inner.asked == [_REQUEST]
    assert watch.unanswered is False
    assert not stop.is_cancelled


async def test_a_broker_that_raises_is_not_swallowed() -> None:
    watch = UnansweredWatch(_Answers(RuntimeError("approvals are down")), CancellationToken())

    with pytest.raises(RuntimeError, match="approvals are down"):
        await watch.decide(_REQUEST)
    assert watch.unanswered is False
