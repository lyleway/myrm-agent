"""Approval authority: who may answer a chat's open approval request, and when the chat counts as a group.

[INPUT]
- channels.routing.pending_approvals::PendingApproval (POS: one open approval request of a chat; the message of the turn that asked says who asked.)
- channels.types::InboundMessage (POS: channel message types.)

[OUTPUT]
- is_group_chat: whether the chat of an answer counts as a group
- may_decide: whether the sender of an answer may take the chat's open request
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


def log_refusal(msg: InboundMessage, requester_id: str | None) -> None:
    logger.info(
        "Approval answer refused: sender=%s requester=%s channel=%s chat=%s",
        msg.sender_id,
        requester_id,
        msg.channel,
        msg.chat_id,
    )
