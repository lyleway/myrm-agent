"""The broker of a task's delegated turns: a request nobody answers in time ends the turn.

[INPUT]
- myrm_agent_harness.toolkits.acp.types::PermissionBroker, PermissionRequest, PermissionVerdict (POS: 外部 Agent 委托协议：权限请求与裁决)
- myrm_agent_harness.utils::CancellationToken (POS: the token whose cancellation stops a delegated turn)
- app.services.approvals.external_agent_permission::NO_ANSWER_MESSAGE (POS: what an agent is told when nobody answered its request in time)

[OUTPUT]
- UnansweredWatch: a ``PermissionBroker`` that passes every request to the one it wraps and stops the turn on the first one nobody answered

[POS]
A task runs while nobody is looking, so a request no one answers is not a reason to keep the agent going on refusals: it
would try something else the person never approved, and the task would end without the step it needed. The turn is
stopped on the spot and the task is held for the person, who answers when they return; the agent's session is kept, so
the next run carries on from where it stood.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.services.approvals.external_agent_permission import NO_ANSWER_MESSAGE

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.acp.types import PermissionBroker, PermissionRequest, PermissionVerdict
    from myrm_agent_harness.utils import CancellationToken

_STOP_REASON = "permission_unanswered"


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
        return verdict
