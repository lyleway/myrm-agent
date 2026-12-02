"""Messages that carry a plan the way a saved turn carries it, for tests of the plan a conversation branch holds.

[INPUT]
- myrm_agent_harness.agent.meta_tools.progress.events::emit_plan_update (POS: the producer of the plan snapshot; its output is not rebuilt by hand)
- app.services.agent.streaming_support.stream_collector::StreamContentCollector (POS: builds the extra_data a message is saved with)
- app.database.dto::MessageDTO (POS: the message a branch is folded from)
- tests.support.policy_sqlite::PolicyDb (POS: a file database running the production transaction policy)

[OUTPUT]
- saved_extra_data: the extra_data the collector saves for a turn whose last todo_write wrote a plan
- message_row: a message of a chat at a given time
- assistant_message: an assistant message of a chat, created now
- seed_chat: a chat with its messages in a policy database

[POS]
A test that writes the slot key into a message by hand keeps passing when the collector stops writing it. The extra_data
here is what the real collector saves for the event the real producer emits.
"""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import patch

from myrm_agent_harness.agent.meta_tools.progress.events import emit_plan_update
from myrm_agent_harness.agent.meta_tools.progress.schemas import TodoStore

from app.database.dto import MessageDTO
from app.database.models import Chat
from app.database.repositories.chat_repo import ChatRepository
from app.services.agent.streaming_support.stream_collector import StreamContentCollector
from tests.support.policy_sqlite import PolicyDb

_EMIT = "myrm_agent_harness.agent.meta_tools.progress.events.emit_custom_event_sync"


def saved_extra_data(store: TodoStore) -> dict[str, object]:
    """The extra_data the collector saves for a turn whose last ``todo_write`` wrote ``store``."""
    sent: list[tuple[str, object]] = []
    with patch(_EMIT, lambda name, data: sent.append((name, data))):
        emit_plan_update(store)
    collector = StreamContentCollector()
    for name, snapshot in sent:
        collector.feed_event({"type": name, "data": snapshot})
    extra_data = collector.extra_data
    assert extra_data is not None, "the collector saved nothing for a turn that wrote a plan"
    return extra_data


def message_row(
    chat_id: str,
    message_id: str,
    role: str,
    created_at: datetime,
    *,
    content: str = "",
    extra_data: dict[str, object] | None = None,
    sibling_group_id: str | None = None,
    is_active: bool = True,
) -> MessageDTO:
    return MessageDTO(
        id=message_id,
        chat_id=chat_id,
        role=role,
        content=content,
        sent_at=created_at,
        sent_timezone="UTC",
        created_at=created_at,
        extra_data=extra_data,
        sibling_group_id=sibling_group_id,
        is_active=is_active,
    )


def assistant_message(
    chat_id: str,
    *,
    extra_data: dict[str, object] | None = None,
    message_id: str | None = None,
    content: str = "",
) -> MessageDTO:
    now = datetime.now(UTC)
    return message_row(chat_id, message_id or f"msg-{now.timestamp()}", "assistant", now, content=content, extra_data=extra_data)


async def seed_chat(db: PolicyDb, chat_id: str, messages: list[MessageDTO]) -> None:
    async with db.factory() as session:
        session.add(Chat(id=chat_id, title="Test", source="web"))
        await session.flush()
        await ChatRepository.add_messages(session, messages)
        await session.commit()
