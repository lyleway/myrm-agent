"""The broker of a task's delegated turns: a request nobody answers in time ends the turn.

[INPUT]
- myrm_agent_harness.toolkits.acp.types::PermissionBroker, PermissionRequest, PermissionVerdict (POS: 外部 Agent 委托协议：权限请求与裁决)
- myrm_agent_harness.utils::CancellationToken (POS: the token whose cancellation stops a delegated turn)
- app.services.approvals.external_agent_permission::NO_ANSWER_MESSAGE, TASK_RUN_INACTIVE_MESSAGE (POS: refusal messages that end a task's delegated turn)

[OUTPUT]
- UnansweredWatch: a ``PermissionBroker`` that passes every request to the one it wraps and stops the turn on the first unanswered or inactive-run refusal

[POS]
A task runs while nobody is looking, so an unanswered request (or one whose bound task run is no longer active) is not a
reason to keep the agent going on refusals: it would try something else the person never approved, and the task would
end without the step it needed. The turn is stopped on the spot and the task is held for the person, who answers when
they return; the agent's session is kept, so the next run carries on from where it stood.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.services.approvals.external_agent_permission import NO_ANSWER_MESSAGE, TASK_RUN_INACTIVE_MESSAGE

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.acp.types import PermissionBroker, PermissionRequest, PermissionVerdict
    from myrm_agent_harness.utils import CancellationToken

_STOP_REASON = "permission_unanswered"
_STOP_TASK_INACTIVE_REASON = "task_run_inactive"


class UnansweredWatch:
    """Wraps ``inner``; ``unanswered`` is set, and ``stop`` cancelled, when a request goes unanswered."""

    def __init__(self, inner: PermissionBroker, stop: CancellationToken) -> None:
        self._inner = inner
        self._stop = stop
        self.unanswered = False

    async def decide(self, request: PermissionRequest) -> PermissionVerdict:
        verdict = await self._inner.decide(request)
        if not verdict.allowed and verdict.message == NO_ANSWER_MESSAGE:
            self.unanswered = True
            self._stop.cancel(_STOP_REASON)
        elif not verdict.allowed and verdict.message == TASK_RUN_INACTIVE_MESSAGE:
            self._stop.cancel(_STOP_TASK_INACTIVE_REASON)
        return verdict
