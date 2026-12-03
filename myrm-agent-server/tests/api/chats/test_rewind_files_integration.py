"""Rewinding a conversation together with its files, through the real chain from the snapshots on disk to the files.

The rewind finds the rows it removes in the database and hands their ids to the file revert, which hydrates the turn
snapshots from the chat workspace, restores the files and drops the snapshots; only then are the rows deleted. A turn's
user row is stored under the request id its snapshots are keyed by, and the assistant row has an id of its own. None of
that chain is replaced; only the steps that touch neither files nor messages are: the protective workspace snapshot,
the checkpoint invalidation and the goal pause.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import NamedTuple
from unittest.mock import AsyncMock

import httpx
import pytest
from httpx import ASGITransport
from myrm_agent_harness.agent.meta_tools.file_ops.observers.snapshot_observer import FileSnapshot, SnapshotOp

from tests.support.minimal_app import build_minimal_app
from tests.support.revert_chat import create_chat, persist_turns, write_file

app = build_minimal_app(preset="chats")


class _Conversation(NamedTuple):
    chat_id: str
    first_turn: str
    second_turn: str


@pytest.fixture
async def async_client() -> httpx.AsyncClient:
    async with httpx.AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver",
        headers={"Content-Type": "application/json"},
        timeout=60.0,
    ) as client:
        yield client


@pytest.fixture(autouse=True)
def _steps_that_touch_neither_files_nor_messages(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.services.chat.chat_turn.snapshot_pre_rewind", AsyncMock(return_value=None))
    monkeypatch.setattr("app.services.chat.session_continuity_service.invalidate_chat_checkpoint", AsyncMock(return_value=2))
    monkeypatch.setattr(
        "app.services.chat.session_continuity_service.pause_active_goal_for_rewind", AsyncMock(return_value=False)
    )


@pytest.fixture
def chat_workspace(tmp_path: Path) -> Path:
    root = (tmp_path / "chat_workspace").resolve()
    root.mkdir()
    return root


async def _insert_two_turns(conversation: _Conversation) -> None:
    """Two turns as the chat flow stores them: the user row under the request id, the assistant row under its own."""
    from app.database.models.chat import Message
    from app.platform_utils import get_session_factory

    rows = [
        ("user", conversation.first_turn),
        ("assistant", str(uuid.uuid4())),
        ("user", conversation.second_turn),
        ("assistant", str(uuid.uuid4())),
    ]
    start = datetime.now(UTC) - timedelta(minutes=4)
    async with get_session_factory()() as db:
        for index, (role, message_id) in enumerate(rows):
            sent_at = start + timedelta(seconds=index * 10)
            db.add(
                Message(
                    id=message_id,
                    chat_id=conversation.chat_id,
                    role=role,
                    content=f"{role} {index}",
                    sent_at=sent_at,
                    sent_timezone="UTC",
                    created_at=sent_at,
                )
            )
        await db.commit()


async def _two_turns_that_wrote_files_many_times(workspace: Path) -> _Conversation:
    """The first turn created ``a.txt`` and edited it; the second edited ``a.txt`` and ``b.txt`` twice each."""
    conversation = _Conversation(f"rewindfiles{uuid.uuid4().hex[:8]}", f"r-{uuid.uuid4().hex}", f"r-{uuid.uuid4().hex}")
    await create_chat(conversation.chat_id, workspace)
    await _insert_two_turns(conversation)
    write_file(workspace / "a.txt", "a v4")
    write_file(workspace / "b.txt", "b v2")
    await persist_turns(
        conversation.chat_id,
        workspace,
        {
            conversation.first_turn: [
                FileSnapshot("a.txt", SnapshotOp.CREATE, None, timestamp=1.0),
                FileSnapshot("a.txt", SnapshotOp.MODIFY, "a v1", timestamp=2.0),
            ],
            conversation.second_turn: [
                FileSnapshot("a.txt", SnapshotOp.MODIFY, "a v2", timestamp=3.0),
                FileSnapshot("b.txt", SnapshotOp.MODIFY, "b v0", timestamp=4.0),
                FileSnapshot("a.txt", SnapshotOp.MODIFY, "a v3", timestamp=5.0),
                FileSnapshot("b.txt", SnapshotOp.MODIFY, "b v1", timestamp=6.0),
            ],
        },
    )
    return conversation


def _persisted(workspace: Path, conversation: _Conversation, turn: str) -> Path:
    return workspace / ".myrm" / "snapshots" / conversation.chat_id / f"{turn}.json"


class TestRewindWithFiles:
    @pytest.mark.asyncio
    async def test_rewinding_the_last_turn_returns_its_files_to_the_text_before_that_turn(
        self, async_client: httpx.AsyncClient, chat_workspace: Path
    ) -> None:
        chat = await _two_turns_that_wrote_files_many_times(chat_workspace)

        response = await async_client.post(
            f"/api/v1/chats/{chat.chat_id}/rewind", json={"message_id": chat.second_turn, "scope": "both"}
        )

        assert response.status_code == 200
        assert (chat_workspace / "a.txt").read_text(encoding="utf-8") == "a v2"
        assert (chat_workspace / "b.txt").read_text(encoding="utf-8") == "b v0"
        data = response.json()["data"]
        assert (data["deleted_count"], sorted(data["reverted_files"])) == (2, ["a.txt", "b.txt"])
        assert not _persisted(chat_workspace, chat, chat.second_turn).exists()
        assert _persisted(chat_workspace, chat, chat.first_turn).exists()

    @pytest.mark.asyncio
    async def test_rewinding_the_whole_conversation_removes_the_file_its_first_turn_created(
        self, async_client: httpx.AsyncClient, chat_workspace: Path
    ) -> None:
        chat = await _two_turns_that_wrote_files_many_times(chat_workspace)

        response = await async_client.post(
            f"/api/v1/chats/{chat.chat_id}/rewind", json={"message_id": chat.first_turn, "scope": "both"}
        )

        assert response.status_code == 200
        assert not (chat_workspace / "a.txt").exists()
        assert (chat_workspace / "b.txt").read_text(encoding="utf-8") == "b v0"
        data = response.json()["data"]
        assert (data["deleted_count"], sorted(data["reverted_files"])) == (4, ["a.txt", "b.txt"])
        assert not _persisted(chat_workspace, chat, chat.first_turn).exists()
