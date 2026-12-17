"""Conversation Fork Types

[INPUT]
- none (imports no other project module)

[OUTPUT]
- ForkCreateResult: Fork operation result NamedTuple
- ForkChildInfo: One child fork of a chat
- ForkInfoResponse: Fork info query result NamedTuple with root_chat_id and depth

[POS]
Result shapes returned by ``ConversationForkManager``; they live apart from the manager so it holds only the
fork operations.
"""

from __future__ import annotations

from typing import NamedTuple


class ForkCreateResult(NamedTuple):
    """Fork creation operation result."""

    success: bool
    new_chat_id: str | None
    parent_chat_id: str
    fork_point: int | None
    error: str | None = None


class ForkChildInfo(NamedTuple):
    """Single child fork info."""

    chat_id: str
    title: str
    created_at: str  # ISO format timestamp


class ForkInfoResponse(NamedTuple):
    """Fork info query response."""

    parent_chat_id: str | None
    fork_point: int | None
    children: list[ForkChildInfo]
    root_chat_id: str | None = None
    depth: int = 0
