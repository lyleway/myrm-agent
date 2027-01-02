"""Approval authority: who may answer a chat's open request, when the chat is a group, and what a group's answer saves.

[INPUT]
- channels.routing.commands.parsers::ApprovalDecision, DenyWithReason (POS: the decisions an approval answer parses to.)
- channels.routing.pending_approvals::PendingApproval (POS: one open approval request of a chat; the message of the turn that asked says who asked.)
- channels.types::InboundMessage (POS: channel message types.)

[OUTPUT]
- is_group_chat: whether the chat of an answer counts as a group
- may_decide: whether the sender of an answer may take the chat's open request
- without_standing_grant: an answer with every standing approval taken as a one-time approval
- approval_outcome_key: localized outcome line for a record's real terminal status (stale task approvals read as already handled)
- log_refusal: the log record of an answer that was not taken

[POS]
The rules of approval authority, in one place so that a typed word, a reaction and a button click are judged the same
way against the request the chat waits on. The request is the message of the turn that asked, so it says who asked and
what kind of chat it was asked in; the answer says what kind of chat it came from. The handlers in ``approval.py`` apply
them where an answer is taken.
"""

from __future__ import annotations

import logging

from app.channels.routing.pending_approvals import PendingApproval
from app.channels.types import InboundMessage

from ..parsers import ApprovalDecision, DenyWithReason

logger = logging.getLogger("app.channels.routing.router")


def is_group_chat(msg: InboundMessage, asked: PendingApproval | None) -> bool:
    """Whether the chat of the answer ``msg`` counts as a group.

    It does when the open request ``asked`` or the answer says so: a flag is only evidence when it says group, because a
    channel that cannot tell what chat an event came from reports a direct chat.
    """
    return msg.is_group or (asked is not None and asked.message.is_group)


def may_decide(msg: InboundMessage, asked: PendingApproval) -> bool:
    """Whether the sender of ``msg`` may answer the chat's open request ``asked``.

    In a DM whoever writes decides; in a group only the member who asked. A missing identity never matches: nobody
    qualifies when ``msg`` names no sender, or when no member is known to have asked.
    """
    if not is_group_chat(msg, asked):
        return True
    return bool(msg.sender_id) and msg.sender_id == asked.message.sender_id


def without_standing_grant(
    decision: ApprovalDecision | DenyWithReason | list[ApprovalDecision],
) -> ApprovalDecision | DenyWithReason | list[ApprovalDecision]:
    """``decision`` with every standing approval (``allow_always``) taken as a one-time approval (``allow_once``).

    A standing approval is saved under the answering member's account, and every later request of that account rides
    it, in this chat and outside it. A group is a mixed-trust surface (other members' messages reach the agent as
    context), so only a direct chat may save one. The answer is still taken: it approves this request once, which is
    what the member was deciding on. A new value is returned; the parsed answer is left as it was.
    """
    if decision == "allow_always":
        return "allow_once"
    if isinstance(decision, list):
        return ["allow_once" if d == "allow_always" else d for d in decision]
    return decision


def approval_outcome_key(status: str) -> str:
    """The localized card outcome line for a resolved record's real status, never based on the clicked action."""
    if status == "APPROVED":
        return "approval_resolved_approved"
    if status == "REJECTED":
        return "approval_resolved_denied"
    return "approval_already_resolved"


def log_refusal(msg: InboundMessage, requester_id: str | None) -> None:
    logger.info(
        "Approval answer refused: sender=%s requester=%s channel=%s chat=%s",
        msg.sender_id,
        requester_id,
        msg.channel,
        msg.chat_id,
    )
