"""Shared shapes for the session worktree tests: the factories the fixtures hand out and a stored copy to build records from.

[INPUT]
- app.database.dto::ChatDTO, ChatWorktreeDTO (POS: one chat row, one stored copy)
- app.services.chat.chat_service::ChatService, app.services.workspace.session_worktree.store::repoint_chat (POS: reading a chat, changing it as a user does)

[OUTPUT]
- GitRunner / RepoFactory / ChatFactory: the callables the session worktree fixtures return
- copy_record: a stored copy of a chat with sensible fields, any of which a test overrides
- read_chat / update_chat / root_paths: a chat row as it is stored now, a change written to it, the paths of its extra folders
- FakeConfig: what ``config_service`` answers, kept in memory

[POS]
Test support. The fixtures live in ``tests/services/workspace/session_worktree/conftest.py``; this module only holds what a
test file imports by name (a conftest cannot be imported).
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from types import SimpleNamespace

from app.database.dto import ChatDTO, ChatWorktreeDTO
from app.services.chat.chat_service import ChatService
from app.services.workspace.session_worktree.store import repoint_chat

GitRunner = Callable[..., str]
RepoFactory = Callable[..., Path]
ChatFactory = Callable[..., Awaitable[str]]


async def read_chat(chat_id: str) -> ChatDTO:
    chat = await ChatService.get_chat_metadata(chat_id)
    assert chat is not None
    return chat


async def update_chat(chat_id: str, **fields: object) -> None:
    """Change the chat row the way a user does, outside any run of the session worktree service."""
    await repoint_chat(chat_id, lambda chat: dict(fields))


def root_paths(chat: ChatDTO) -> list[str]:
    return [str(root["path"]) for root in chat.session_access_roots or []]


def copy_record(chat_id: str, **fields: object) -> ChatWorktreeDTO:
    """A stored copy of ``chat_id`` of the repository ``/work/app``; ``fields`` replace any of the defaults."""
    values: dict[str, object] = {
        "id": str(uuid.uuid4()),
        "chat_id": chat_id,
        "source_root": "/work/app",
        "path": "/host/copy",
        "branch": "myrm/chat-test",
        "base_branch": "main",
        "base_commit": "a" * 40,
        "workspace_subpath": "",
        "previous_workspace_dir": "/work/app",
    }
    return ChatWorktreeDTO.model_validate({**values, **fields})


class FakeConfig:
    """The part of ``config_service`` the setup setting uses: a record with a ``value`` per key."""

    def __init__(self) -> None:
        self.rows: dict[str, dict[str, object]] = {}
        self.writes: list[tuple[str, str]] = []

    async def get(self, config_key: str) -> SimpleNamespace | None:
        return SimpleNamespace(value=self.rows[config_key]) if config_key in self.rows else None

    async def set(self, config_key: str, value: dict[str, object], device_id: str) -> SimpleNamespace:
        self.rows[config_key] = value
        self.writes.append((config_key, device_id))
        return SimpleNamespace(value=value)
