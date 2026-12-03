"""A chat with a workspace and the turn snapshots persisted under it: where a revert request starts in a test.

A revert request hydrates the turn snapshots from the chat workspace and acts on the files below it. A test seeds that
state the way a finished turn leaves it: the chat row names the workspace, the snapshots are on disk, and the in-memory
copy is gone, as it is in a new request context.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path

from myrm_agent_harness.agent.meta_tools.file_ops.observers.snapshot_observer import FileSnapshot, SnapshotStore


async def create_chat(chat_id: str, workspace: Path) -> None:
    """Create ``chat_id`` bound to ``workspace`` and to an agent."""
    from app.database.dto import ChatCreate
    from app.database.models.agent import Agent
    from app.platform_utils import get_session_factory
    from app.services.chat.chat_service import ChatService

    agent_id = f"agent_{uuid.uuid4().hex[:8]}"
    async with get_session_factory()() as db:
        db.add(Agent(id=agent_id, name="Revert chain agent", model_selection={"model": "gpt-4o-mini"}))
        await db.commit()
    await ChatService.create_or_update_chat(
        ChatCreate(chat_id=chat_id, title="Revert chain", agent_id=agent_id, messages=[]),
    )
    await ChatService.update_chat_fields(chat_id, {"workspace_dir": str(workspace)})


async def persist_turns(chat_id: str, workspace: Path, turns: Mapping[str, Sequence[FileSnapshot]]) -> None:
    """Persist the snapshots of each turn, in the order given, the way the observer does; keep no in-memory copy."""
    SnapshotStore.reset()
    store = SnapshotStore.get()
    for message_id, snapshots in turns.items():
        for snapshot in snapshots:
            store.record(chat_id, message_id, snapshot)
        await store.persist_to_disk(str(workspace), chat_id, message_id)
    SnapshotStore.reset()


def write_file(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path
