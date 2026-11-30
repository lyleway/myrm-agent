"""What a test of the chat's permission broker needs to watch it work: the approval it opens, and the events it publishes.

[INPUT]
- app.services.approvals.external_agent_permission::pending_permission_answers (POS: 外部 Agent 权限请求的决定交还给等待它的回合)
- app.services.approvals.registry::ApprovalRegistry (POS: 统一审批注册与唤醒中枢)
- app.services.event.app_event_bus::AppEventType (POS: 服务器级 SSE 总线事件类型)

[OUTPUT]
- asked: the approval the broker opened for the request a pending decision is deciding
- resolved_events: the ``APPROVAL_RESOLVED`` events the (mock) bus received

[POS]
Shared by the broker's tests (``test_permission_broker.py``, ``test_permission_broker_rules.py``), whose ``session_factory`` /
``bus`` / ``created`` fixtures live in ``tests/services/external_agents/conftest.py``.
"""

from __future__ import annotations

import asyncio
from unittest.mock import MagicMock

from myrm_agent_harness.toolkits.acp.types import PermissionVerdict

from app.database.models.approval import ApprovalRecord
from app.services.approvals.external_agent_permission import pending_permission_answers
from app.services.approvals.registry import ApprovalRegistry
from app.services.event.app_event_bus import AppEventType


async def asked(decision: asyncio.Task[PermissionVerdict]) -> ApprovalRecord:
    """The approval the broker opened for the request ``decision`` is deciding."""
    async with asyncio.timeout(5):
        while pending_permission_answers.waiting_count == 0:
            assert not decision.done(), "the broker answered before anybody decided"
            await asyncio.sleep(0.01)
    (record,) = await ApprovalRegistry.list_pending()
    return record


def resolved_events(bus: MagicMock) -> list[dict[str, object]]:
    return [event.data for (event,), _ in bus.publish.call_args_list if event.event_type == AppEventType.APPROVAL_RESOLVED]
