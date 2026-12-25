"""Draft-first tier: route third-party-visible tool sends through the outbound_draft approval lifecycle.

[INPUT]
- core.security.tool_registry::resolve_safety_metadata (POS: the third-party-visible safety dimension)
- services.approvals.registry::ApprovalRegistry.create_approval (POS: the staging entry — entry IS the review)
- services.approvals.outbound_draft::finalize_outbound_draft (POS: the one terminal step)
- core.channel_bridge.channel_policy::draft_first_enabled (POS: per-channel per-agent config toggle)

[OUTPUT]
- should_stage_outbound: whether a third-party-visible tool send must stage (the registered predicate + channel config)
- stage_tool_send_as_draft: create an outbound_draft approval for a tool send, replacing direct dispatch
- DraftFirstTierError: what the tool wrapper returns to the model when the send was staged instead of executed

[POS]
The existing draft approval lifecycle is extended, not duplicated — entry IS the review (no double-ask
by construction). The five decision surfaces (WebUI, IM button, owner command, batch, TTL sweeper) and
the one terminal step (finalize_outbound_draft) are untouched; what changes is what enters the funnel:
registered third-party-visible tool sends in interactive channels stage instead of dispatching directly.
Unattended tasks never enter the queue — they follow the unattended cron semantics.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from app.services.approvals.registry import ApprovalRegistry

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class DraftFirstTierError(Exception):
    """Returned to the model when the send was staged for human review instead of executing.

    The model sees a clear message: the content is safe, it just needs the owner to release it.
    The draft_code names the staged reply in the review request.
    """

    tool_name: str
    draft_code: str
    target: str

    def __str__(self) -> str:
        return (
            f"Draft staged for owner review (code={self.draft_code}) for "
            f"{self.tool_name} -> {self.target}. Do not re-send; wait for owner approval."
        )


def should_stage_outbound(tool_name: str, channel: str, draft_first_channels: frozenset[str]) -> bool:
    """Whether a third-party-visible tool send must stage in this channel.

    The tier is a per-channel config state: channels in ``draft_first_channels`` stage their
    third-party-visible tool sends; others rely on the per-call approval cards.
    """
    from myrm_agent_harness.core.security.tool_registry import resolve_safety_metadata

    if channel not in draft_first_channels:
        return False
    return resolve_safety_metadata(tool_name).is_third_party_visible


async def stage_tool_send_as_draft(
    *,
    tool_name: str,
    target: str,
    content: str,
    chat_id: str,
    session_id: str,
    agent_id: str | None = None,
    channel: str = "",
    recipient_id: str = "",
    outbound_snapshot: dict[str, object] | None = None,
) -> str:
    """Stage a third-party-visible tool send as an outbound_draft approval.

    Returns the approval record id; the DraftFirstTierError tells the model what happened.
    Entry IS the review — the approval lifecycle's five decision surfaces handle release.
    """
    payload: dict[str, object] = {
        "tool_name": tool_name,
        "target": target,
        "content": content,
        "draft_content": content,
        "session_id": session_id,
        "origin": "tool_send",  # distinguishes tool-class staging from channel replies
    }
    if channel:
        payload["channel"] = channel
    if recipient_id:
        payload["recipient_id"] = recipient_id
    if outbound_snapshot is not None:
        payload["outbound"] = outbound_snapshot

    record = await ApprovalRegistry.create_approval(
        agent_id=agent_id or "default",
        action_type="outbound_draft",
        severity="info",
        chat_id=chat_id,
        payload=payload,
    )
    logger.info(
        "[DRAFT_FIRST] Staged %s to %s as outbound_draft %s (session %s)",
        tool_name,
        target,
        record.id[:8],
        session_id,
    )
    return record.id
