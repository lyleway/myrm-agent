"""Payload assembly for the Mobile Hub sessions endpoint.

Keeps the hub response self-sufficient: active cards carry agent display
names, and finished chats are listed alongside so the phone keeps an entry
point to task results after a session completes.

[INPUT]
- app.services.approvals.registry::ApprovalRegistry (POS: read-only count of task-bound pending approvals)

[OUTPUT]
- resolve_agent_display_names, annotate_active_sessions, build_recent_sessions
- count_pending_task_approvals: read-only hint count 「有后台任务权限待电脑端处理」 for paired phones

[POS]
Mobile Hub payload assembly layer. Composes agent display names, active
session cards, finished chat listings, and the read-only desktop-task-approval hint into the hub response.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.services.agent.gateway import AgentGateway

logger = logging.getLogger(__name__)


async def resolve_agent_display_names() -> dict[str, str]:
    """Map agent IDs to display names for hub cards (one query per request)."""
    from app.services.agent.agent_service import AgentService

    agents_raw, _ = await AgentService.get_agent_list(page=1, page_size=100)
    return {str(agent.id): agent.display_name or str(agent.id) for agent in agents_raw}


def annotate_active_sessions(
    gateway: AgentGateway,
    agent_names: dict[str, str],
) -> tuple[list[dict[str, object]], set[str]]:
    """Attach agentName to each active session card; return (cards, active chat IDs)."""
    active_sessions = gateway.get_active_sessions()
    active_chat_ids: set[str] = set()
    for session in active_sessions:
        chat_id = session.get("chatId")
        if isinstance(chat_id, str):
            active_chat_ids.add(chat_id)
        agent_id = session.get("agentId")
        if isinstance(agent_id, str):
            session["agentName"] = agent_names.get(agent_id)
    return active_sessions, active_chat_ids


async def count_pending_task_approvals() -> int:
    """Read-only hint for paired phones: 有后台任务权限待电脑端处理 (never grants task approval write access)."""
    try:
        from app.services.approvals.registry import ApprovalRegistry

        return await ApprovalRegistry.count_pending_task_approvals()
    except Exception:
        logger.warning("Failed to count pending task approvals for mobile hub", exc_info=True)
        return 0


async def build_recent_sessions(
    active_chat_ids: set[str],
    agent_names: dict[str, str],
    limit: int = 10,
) -> list[dict[str, object]]:
    """Recently updated chats for the finished-tasks section.

    ``get_chat_list`` already excludes trashed and incognito chats; chats that
    are currently active are skipped so no card appears in both sections.
    """
    from app.services.chat.chat_service import ChatService

    chats, _total = await ChatService.get_chat_list(page=1, page_size=limit)
    recent: list[dict[str, object]] = []
    for chat in chats:
        if chat.id in active_chat_ids:
            continue
        agent_id = chat.agent_id or ""
        recent.append(
            {
                "chatId": chat.id,
                "title": chat.title,
                "agentId": chat.agent_id,
                "agentName": agent_names.get(agent_id),
                "updatedAt": chat.updated_at.isoformat(),
            }
        )
    return recent
