"""Review and revert of files the model typed with a workspace-relative path, through the real HTTP chain.

A snapshot keeps the path as the tool call spelled it (``created_e2e.txt``). The chain under test: the snapshot is
persisted under the chat's workspace, a request hydrates it from disk and binds that workspace, then the review diff
and the revert act on the file below the chat workspace, never on a file of the same name below the server's working
directory.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from myrm_agent_harness.agent.file_snapshot.restore_inbox import drain_restore_notifications
from myrm_agent_harness.agent.meta_tools.file_ops.observers.snapshot_observer import (
    FileSnapshot,
    SnapshotOp,
    SnapshotStore,
)

from tests.support.minimal_app import build_minimal_app

app = build_minimal_app("files", preset="chats")

_API = "/api/v1/files/revert"
_BYSTANDER_TEXT = "a file of the server, not the agent's"


@pytest.fixture
def client(init_test_database) -> TestClient:
    return TestClient(app)


@pytest.fixture(autouse=True)
def _empty_restore_inbox() -> Iterator[None]:
    drain_restore_notifications()
    yield
    drain_restore_notifications()


@pytest.fixture
def server_cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The server's working directory: a path read against it finds a file that is not the agent's."""
    cwd = tmp_path / "server_cwd"
    cwd.mkdir()
    monkeypatch.chdir(cwd)
    monkeypatch.delenv("WORKSPACE_ROOT", raising=False)
    return cwd


@pytest.fixture
def chat_workspace(tmp_path: Path, server_cwd: Path) -> Path:
    root = (tmp_path / "chat_workspace").resolve()
    root.mkdir()
    return root


async def _create_chat(chat_id: str, workspace: Path) -> None:
    from app.database.dto import ChatCreate
    from app.database.models.agent import Agent
    from app.platform_utils import get_session_factory
    from app.services.chat.chat_service import ChatService

    agent_id = f"agent_{uuid.uuid4().hex[:8]}"
    async with get_session_factory()() as db:
        db.add(Agent(id=agent_id, name="Relative path revert agent", model_selection={"model": "gpt-4o-mini"}))
        await db.commit()
    await ChatService.create_or_update_chat(
        ChatCreate(chat_id=chat_id, title="Relative path revert", agent_id=agent_id, messages=[]),
    )
    await ChatService.update_chat_fields(chat_id, {"workspace_dir": str(workspace)})


def _persist_turns(chat_id: str, workspace: Path, turns: dict[str, FileSnapshot]) -> None:
    """Persist one snapshot per turn the way the observer does, then forget the in-memory copy."""
    SnapshotStore.reset()
    store = SnapshotStore.get()
    for message_id, snapshot in turns.items():
        store.record(chat_id, message_id, snapshot)
        asyncio.run(store.persist_to_disk(str(workspace), chat_id, message_id))
    SnapshotStore.reset()


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


class TestRelativePathThroughTheHttpChain:
    def test_the_review_diff_shows_the_file_below_the_chat_workspace(
        self, client: TestClient, chat_workspace: Path, server_cwd: Path
    ) -> None:
        chat_id = f"e2erevert{uuid.uuid4().hex[:8]}"
        asyncio.run(_create_chat(chat_id, chat_workspace))
        _write(chat_workspace / "notes" / "todo.md", "after\n")
        _write(server_cwd / "notes" / "todo.md", _BYSTANDER_TEXT)
        _persist_turns(chat_id, chat_workspace, {"m1": FileSnapshot("notes/todo.md", SnapshotOp.MODIFY, "before\n")})

        response = client.get(f"{_API}/diff/{chat_id}/m1")

        assert response.status_code == 200
        [item] = response.json()
        assert (item["path"], item["original"], item["current"]) == ("notes/todo.md", "before\n", "after\n")

    def test_reverting_a_turn_removes_the_created_file_below_the_chat_workspace(
        self, client: TestClient, chat_workspace: Path, server_cwd: Path
    ) -> None:
        chat_id = f"e2erevert{uuid.uuid4().hex[:8]}"
        asyncio.run(_create_chat(chat_id, chat_workspace))
        created = _write(chat_workspace / "created_e2e.txt", "created by the turn")
        bystander = _write(server_cwd / "created_e2e.txt", _BYSTANDER_TEXT)
        _persist_turns(chat_id, chat_workspace, {"m1": FileSnapshot("created_e2e.txt", SnapshotOp.CREATE, None)})

        response = client.post(f"{_API}/message", json={"session_id": chat_id, "message_id": "m1"})

        assert response.status_code == 200
        body = response.json()
        assert (body["success"], body["reverted_files"], body["warnings"]) == (True, ["created_e2e.txt"], [])
        assert not created.exists()
        assert bystander.read_text(encoding="utf-8") == _BYSTANDER_TEXT

    def test_reverting_a_session_restores_every_file_below_the_chat_workspace(
        self, client: TestClient, chat_workspace: Path, server_cwd: Path
    ) -> None:
        chat_id = f"e2erevert{uuid.uuid4().hex[:8]}"
        asyncio.run(_create_chat(chat_id, chat_workspace))
        edited = _write(chat_workspace / "notes" / "todo.md", "after\n")
        created = _write(chat_workspace / "created_e2e.txt", "created by the turn")
        bystanders = [
            _write(server_cwd / "notes" / "todo.md", _BYSTANDER_TEXT),
            _write(server_cwd / "created_e2e.txt", _BYSTANDER_TEXT),
        ]
        _persist_turns(
            chat_id,
            chat_workspace,
            {
                "m1": FileSnapshot("notes/todo.md", SnapshotOp.MODIFY, "before\n"),
                "m2": FileSnapshot("created_e2e.txt", SnapshotOp.CREATE, None),
            },
        )

        response = client.post(f"{_API}/session", json={"session_id": chat_id})

        assert response.status_code == 200
        body = response.json()
        assert (body["success"], set(body["reverted_files"]), body["warnings"]) == (
            True,
            {"notes/todo.md", "created_e2e.txt"},
            [],
        )
        assert edited.read_text(encoding="utf-8") == "before\n"
        assert not created.exists()
        assert [bystander.read_text(encoding="utf-8") for bystander in bystanders] == [_BYSTANDER_TEXT] * 2
