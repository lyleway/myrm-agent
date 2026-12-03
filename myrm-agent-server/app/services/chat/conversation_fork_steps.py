"""Conversation Fork Steps

[INPUT]
- database.models::Chat, Message (POS: ORM models)
- app.services.chat.chat_service::ChatService (POS: 会话元数据读取)
- app.services.chat.effective_workspace::resolve_effective_chat_workspace (POS: 会话有效工作区 SSOT)
- langgraph.checkpoint.base::BaseCheckpointSaver (POS: checkpointer 类型；实例由调用方传入)
- myrm_agent_harness.agent.event_log::FileEventLogBackend, StructuredEvent (POS: 不可变事件日志)

[OUTPUT]
- load_tip_checkpoint: The parent's checkpoint when the fork point is the last message
- resolve_fork_title: Title of the forked chat
- resolve_fork_workspace: Workspace directory of the forked chat
- clone_messages: Parent messages (and the acceptance audit prompt) as rows of the new chat
- clone_checkpoint: Best-effort copy of the parent's checkpoint to the new thread
- record_fork_point_event: Immutable fork_point event in the parent's event log

[POS]
Steps of ``ConversationForkManager.fork_conversation``. The manager owns the transaction
and the ``get_checkpointer`` lookup; these helpers only build rows or run best-effort side effects.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import TYPE_CHECKING
from uuid import uuid4

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver, ChannelVersions
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import Chat, Message

if TYPE_CHECKING:
    from langgraph.checkpoint.base import CheckpointTuple

logger = logging.getLogger(__name__)


async def load_tip_checkpoint(
    checkpointer: BaseCheckpointSaver[str] | None,
    parent_chat_id: str,
    *,
    message_index: int,
    total_messages: int,
) -> CheckpointTuple | None:
    """The parent's checkpoint, only when the fork point is its last message; a failed read is non-fatal."""
    if not checkpointer or message_index != total_messages - 1:
        return None
    parent_config: RunnableConfig = {"configurable": {"thread_id": parent_chat_id}}
    try:
        checkpoint_tuple = await checkpointer.aget_tuple(parent_config)
        if checkpoint_tuple and not checkpoint_tuple.checkpoint:
            return None
        return checkpoint_tuple
    except Exception as e:
        logger.warning("Checkpoint retrieval failed (non-fatal): %s", e)
        return None


async def resolve_fork_title(
    db: AsyncSession,
    parent_chat: Chat,
    *,
    message_index: int,
    new_title: str | None,
    is_acceptance_mode: bool,
) -> str:
    """The caller's title when given, otherwise one derived from the fork message or the parent."""
    if new_title:
        return new_title.strip()[:255]

    msg_stmt = (
        select(Message)
        .where(
            Message.chat_id == parent_chat.id,
            Message.is_active == True,  # noqa: E712
        )
        .order_by(Message.created_at)
        .offset(message_index)
        .limit(1)
    )
    msg_result = await db.execute(msg_stmt)
    fork_message = msg_result.scalar_one_or_none()

    if is_acceptance_mode:
        base_title = parent_chat.title or "Task"
        title = f"[Audit] Acceptance: {base_title}"
    elif fork_message and fork_message.content:
        snippet = fork_message.content[:40].strip()
        title = f"Branch: {snippet}{'...' if len(fork_message.content) > 40 else ''}"
    else:
        title = f"Branch from: {parent_chat.title or 'Conversation'}"
    return title[:255]


async def resolve_fork_workspace(parent_chat: Chat) -> str | None:
    """The parent's own folder, otherwise the SSOT project bind."""
    if parent_chat.workspace_dir:
        return parent_chat.workspace_dir

    from app.services.chat.chat_service import ChatService
    from app.services.chat.effective_workspace import (
        resolve_effective_chat_workspace,
    )

    parent_dto = await ChatService.get_chat_metadata(parent_chat.id)
    if parent_dto is None:
        return None
    return await resolve_effective_chat_workspace(
        parent_dto,
        jit_fallback=False,
    )


def clone_messages(
    parent_messages: Sequence[Message],
    new_chat_id: str,
    *,
    is_acceptance_mode: bool,
    acceptance_scope: str | None,
) -> tuple[list[Message], dict[str, str]]:
    """New-chat copies of the parent's messages and the old-id to new-id map.

    An acceptance fork appends the audit prompt after the copies.
    """
    id_mapping: dict[str, str] = {}
    cloned_messages: list[Message] = []
    for msg in parent_messages:
        new_msg_id = str(uuid4())
        id_mapping[msg.id] = new_msg_id
        cloned_messages.append(
            Message(
                id=new_msg_id,
                chat_id=new_chat_id,
                role=msg.role,
                content=msg.content,
                sent_at=msg.sent_at,
                sent_timezone=msg.sent_timezone,
                extra_data=msg.extra_data,
                created_at=msg.created_at,
                sibling_group_id=None,
                is_active=True,
            )
        )

    if is_acceptance_mode:
        from datetime import UTC, datetime, timedelta

        now_utc = datetime.now(UTC)
        # Ensure audit prompt timestamp is strictly after the cloned messages so it appears last in chronological ordering
        audit_created_at = (
            (cloned_messages[-1].created_at + timedelta(milliseconds=10))
            if cloned_messages and cloned_messages[-1].created_at
            else now_utc
        )
        scope_hint = f"\nSpecific Audit Scope: {acceptance_scope}" if acceptance_scope else ""
        audit_instruction = (
            "[INDEPENDENT ACCEPTANCE AUDIT INITIATED]\n"
            "You are an adversarial Acceptance Verifier and Critic Agent. "
            "Your objective is to strictly audit and verify the delivered artifacts and final outputs from the previous workflow.\n"
            "- Strip confirmation bias: inspect workspace files, run automated test suites, verify data consistency, and validate boundary constraints.\n"
            "- DO NOT accept self-asserted verbal claims. Require physical tool execution proofs (file reads, command runs, lint checks).\n"
            f"- If any discrepancy, missing test, or hidden defect is found, report it with exact evidence.{scope_hint}"
        )
        audit_msg_id = str(uuid4())
        cloned_messages.append(
            Message(
                id=audit_msg_id,
                chat_id=new_chat_id,
                role="user",
                content=audit_instruction,
                sent_at=now_utc,
                sent_timezone="UTC",
                extra_data={"is_acceptance_audit_prompt": True},
                created_at=audit_created_at,
            )
        )
    return cloned_messages, id_mapping


async def clone_checkpoint(
    checkpointer: BaseCheckpointSaver[str],
    checkpoint_tuple: CheckpointTuple,
    *,
    parent_chat_id: str,
    new_chat_id: str,
    message_index: int,
) -> str | None:
    """Write the parent's checkpoint under the new thread and return its id; a failed write is non-fatal."""
    new_config: RunnableConfig = {"configurable": {"thread_id": new_chat_id}}
    new_versions: ChannelVersions = {}
    try:
        await checkpointer.aput(
            new_config,
            checkpoint_tuple.checkpoint,
            checkpoint_tuple.metadata or {},
            new_versions,
        )
        raw_checkpoint_id = checkpoint_tuple.config.get("checkpoint_id")
        if not raw_checkpoint_id:
            raw_checkpoint_id = getattr(checkpoint_tuple, "checkpoint_ns", None)
        fork_checkpoint_id = str(raw_checkpoint_id) if raw_checkpoint_id is not None else None
        logger.debug(
            "Forked checkpoint: %s -> %s (message_index=%d)",
            parent_chat_id,
            new_chat_id,
            message_index,
        )
        return fork_checkpoint_id
    except Exception as e:
        logger.warning("Checkpoint clone failed (non-fatal): %s", e)
        return None


async def record_fork_point_event(
    *,
    parent_chat_id: str,
    new_chat_id: str,
    message_index: int,
    fork_checkpoint_id: str | None,
    is_acceptance_mode: bool,
) -> None:
    """Append an immutable fork_point event to the parent's event log; failures are only logged."""
    try:
        import time
        from pathlib import Path

        from myrm_agent_harness.agent.event_log.backends.file_backend import FileEventLogBackend
        from myrm_agent_harness.agent.event_log.types import EventPayload, StructuredEvent

        from app.config.settings import get_settings

        event_log_dir = Path(get_settings().database.event_log_dir)
        if event_log_dir.exists():
            fork_event_data = {
                "parent_chat_id": parent_chat_id,
                "child_chat_id": new_chat_id,
                "fork_message_index": message_index,
                "fork_checkpoint_id": fork_checkpoint_id,
                "is_acceptance_mode": is_acceptance_mode,
            }
            backend = FileEventLogBackend(log_dir=event_log_dir, session_id=parent_chat_id)
            parent_events = await backend.get_events(parent_chat_id)
            next_seq = (parent_events[-1].sequence + 1) if parent_events else 1
            fork_event = StructuredEvent(
                sequence=next_seq,
                timestamp=time.time(),
                event_type="fork_point",
                session_id=parent_chat_id,
                data=EventPayload(**fork_event_data),
            )
            await backend.append([fork_event])
            logger.info(
                "Recorded immutable fork_point event in EventLog: parent=%s -> child=%s (index=%d)",
                parent_chat_id,
                new_chat_id,
                message_index,
            )
    except Exception as ev_err:
        logger.debug("Failed recording fork_point event: %s", ev_err)
