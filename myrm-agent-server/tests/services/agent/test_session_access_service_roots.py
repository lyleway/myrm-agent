"""Session access roots on a chat: the deployment gate on a grant, saving a chat's roots, and granting or revoking one directly."""

from __future__ import annotations

import os

import pytest
from myrm_agent_harness.agent.security.session_access import (
    get_session_access_roots,
    grant_session_access_root,
    set_session_access_roots,
)
from myrm_agent_harness.agent.security.types import AccessRoot

from app.services.agent.session_access_service import (
    access_roots_to_json,
    grant_chat_session_access_root,
    is_directory_grant_allowed_for_deployment,
    persist_chat_session_access_roots,
    revoke_chat_session_access_root,
)


@pytest.fixture(autouse=True)
def _reset_session_roots() -> None:
    set_session_access_roots(())


def test_cloud_deployment_rejects_host_path_outside_volume(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(
        "app.services.agent.session_access_service._is_cloud_volume_deployment",
        lambda: True,
    )

    host_path = str(tmp_path / "host-only")
    os.makedirs(host_path, exist_ok=True)
    assert (
        is_directory_grant_allowed_for_deployment(
            host_path,
            workspace_dir=str(tmp_path / "ws"),
        )
        is False
    )

    under_volume = "/persistent/workspace/project-a"
    assert (
        is_directory_grant_allowed_for_deployment(
            under_volume,
            workspace_dir=None,
        )
        is True
    )


def test_write_grant_containing_a_dangerous_root_is_refused_but_read_grant_is_not(tmp_path) -> None:
    home = os.path.expanduser("~")
    kwargs = {"workspace_dir": None}

    assert is_directory_grant_allowed_for_deployment(home, writable=True, **kwargs) is False
    assert is_directory_grant_allowed_for_deployment(home, writable=False, **kwargs) is True

    project = tmp_path / "project"
    project.mkdir()
    assert is_directory_grant_allowed_for_deployment(str(project), writable=True, **kwargs) is True


@pytest.mark.asyncio
async def test_persist_session_access_roots_direct_call(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    extra = tmp_path / "extra"
    extra.mkdir()

    grant_session_access_root(
        AccessRoot(path=str(extra), writable=False, source="path_ask_grant"),
        workspace_root=str(workspace),
    )

    captured: dict[str, object] = {}

    async def _fake_update(chat_id: str, updates: dict[str, object]) -> None:
        captured["chat_id"] = chat_id
        captured["updates"] = updates

    monkeypatch.setattr(
        "app.services.chat.chat_service.ChatService.update_chat_fields",
        _fake_update,
    )

    await persist_chat_session_access_roots("chat-direct")

    assert captured["chat_id"] == "chat-direct"
    updates = captured["updates"]
    assert isinstance(updates, dict)
    expected = access_roots_to_json(get_session_access_roots())
    assert updates["session_access_roots"] == expected
    assert len(expected) == 1
    assert expected[0]["path"] == os.path.realpath(str(extra))


@pytest.mark.asyncio
async def test_revoke_chat_session_access_root_persists(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    downloads = tmp_path / "downloads"
    downloads.mkdir()
    extra = tmp_path / "extra"
    extra.mkdir()

    roots_json = access_roots_to_json(
        (
            AccessRoot(path=str(downloads), writable=False, source="hitl_grant"),
            AccessRoot(path=str(extra), writable=True, source="path_ask_grant"),
        )
    )

    class _FakeChat:
        session_access_roots = roots_json

    async def _fake_get_chat(_chat_id: str, *, include_trashed: bool = False) -> _FakeChat:
        return _FakeChat()

    captured: dict[str, object] = {}

    async def _fake_update(chat_id: str, updates: dict[str, object]) -> None:
        captured["chat_id"] = chat_id
        captured["updates"] = updates

    monkeypatch.setattr(
        "app.services.chat.chat_service.ChatService.get_chat_metadata",
        _fake_get_chat,
    )
    monkeypatch.setattr(
        "app.services.chat.chat_service.ChatService.update_chat_fields",
        _fake_update,
    )

    updated = await revoke_chat_session_access_root(
        "chat-revoke",
        str(downloads),
        workspace_dir=str(workspace),
    )

    assert len(updated) == 1
    assert updated[0].path == os.path.realpath(str(extra))
    assert captured["chat_id"] == "chat-revoke"
    updates = captured["updates"]
    assert isinstance(updates, dict)
    persisted = updates.get("session_access_roots")
    assert isinstance(persisted, list)
    assert len(persisted) == 1
    assert persisted[0]["path"] == os.path.realpath(str(extra))


@pytest.mark.asyncio
async def test_grant_chat_session_access_root_direct(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    target = tmp_path / "drag-drop-folder"
    target.mkdir()

    class _FakeChat:
        session_access_roots = []

    async def _fake_get_chat(_chat_id: str, *, include_trashed: bool = False) -> _FakeChat:
        return _FakeChat()

    captured: dict[str, object] = {}

    async def _fake_update(chat_id: str, updates: dict[str, object]) -> None:
        captured["chat_id"] = chat_id
        captured["updates"] = updates

    monkeypatch.setattr(
        "app.services.chat.chat_service.ChatService.get_chat_metadata",
        _fake_get_chat,
    )
    monkeypatch.setattr(
        "app.services.chat.chat_service.ChatService.update_chat_fields",
        _fake_update,
    )

    updated = await grant_chat_session_access_root(
        "chat-drag-drop",
        str(target),
        writable=True,
        label="my-folder",
        workspace_dir=str(workspace),
    )

    assert len(updated) == 1
    assert updated[0].path == os.path.realpath(str(target))
    assert updated[0].writable is True
    assert captured["chat_id"] == "chat-drag-drop"
    updates = captured["updates"]
    assert isinstance(updates, dict)
    persisted = updates["session_access_roots"]
    assert isinstance(persisted, list)
    assert len(persisted) == 1
    assert persisted[0]["path"] == os.path.realpath(str(target))
