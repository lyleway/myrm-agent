"""A chat's workspace identity and directory: the session key mapping, the JIT workspace resolve, bundled template files."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.agent.params import workspace_resolve
from app.services.agent.params.workspace_resolve import (
    chat_id_from_session_id,
    chat_session_id,
    default_chat_workspace_path,
    default_workspaces_root,
    materialize_default_chat_workspace_dir,
    resolve_default_chat_workspace_dir,
)
from app.services.chat.chat_service import ChatService
from app.services.plugins.template_workspace import TEMPLATE_FILES_KEY

_CHAT_ID = "c1"
_WORKSPACE_DIR = "/workspaces/chat_c1"
_PROFILE_RESOLVER = "app.services.agent.profile.profile_resolver.get_agent_profile_resolver"
_WRITE_TEMPLATE_FILES = "app.services.plugins.template_workspace.materialize_template_workspace_files"


@pytest.mark.parametrize("chat_id", ["abc123", "chat_looks-prefixed", "chat_chat_nested"])
def test_a_session_key_maps_back_to_its_chat(chat_id: str) -> None:
    assert chat_id_from_session_id(chat_session_id(chat_id)) == chat_id


def test_a_key_without_the_chat_prefix_is_left_as_it_is() -> None:
    assert chat_id_from_session_id("plain-id") == "plain-id"


@pytest.fixture
def harness_dir(tmp_path: Path) -> Iterator[Path]:
    """Root every real workspace service of the test in a temporary harness directory."""
    settings = SimpleNamespace(database=SimpleNamespace(harness_dir=str(tmp_path)))
    with patch("app.config.settings.get_settings", return_value=settings):
        yield tmp_path


def test_a_chats_workspace_path_is_named_after_its_session_key_under_the_workspaces_root(harness_dir: Path) -> None:
    root = default_workspaces_root()

    assert root.is_relative_to(harness_dir)
    assert default_chat_workspace_path(_CHAT_ID) == root / chat_session_id(_CHAT_ID)


@pytest.mark.parametrize("chat_id", ["../escape", "a/b"])
def test_a_chat_id_that_cannot_name_a_directory_is_rejected(harness_dir: Path, chat_id: str) -> None:
    with pytest.raises(ValueError):
        default_chat_workspace_path(chat_id)


@pytest.mark.asyncio
async def test_resolve_creates_the_directory_that_default_chat_workspace_path_names(harness_dir: Path) -> None:
    with patch.object(workspace_resolve, "_materialize_agent_template_files", new_callable=AsyncMock):
        resolved = await resolve_default_chat_workspace_dir(_CHAT_ID, persist_workspace=False)

    assert resolved is not None
    assert Path(resolved) == default_chat_workspace_path(_CHAT_ID)
    assert Path(resolved).is_dir()


def _workspace_service(directory: str) -> SimpleNamespace:
    return SimpleNamespace(
        get_or_create=AsyncMock(return_value="workspace-record"),
        get_workspace_absolute_path=MagicMock(return_value=directory),
    )


@pytest.mark.asyncio
async def test_resolve_opens_the_workspace_of_the_session_key_and_can_skip_persisting_it() -> None:
    service = _workspace_service(_WORKSPACE_DIR)

    with (
        patch.object(workspace_resolve, "_chat_workspace_service", return_value=service),
        patch.object(ChatService, "update_chat_fields", new_callable=AsyncMock) as update,
        patch.object(workspace_resolve, "_materialize_agent_template_files", new_callable=AsyncMock) as templates,
    ):
        resolved = await resolve_default_chat_workspace_dir(_CHAT_ID, persist_workspace=False)

    assert resolved == _WORKSPACE_DIR
    service.get_or_create.assert_awaited_once_with(session_id=chat_session_id(_CHAT_ID))
    update.assert_not_awaited()
    templates.assert_awaited_once_with(_CHAT_ID, _WORKSPACE_DIR)


@pytest.mark.asyncio
async def test_materialize_resolves_the_workspace_and_persists_it_on_the_chat() -> None:
    service = _workspace_service(_WORKSPACE_DIR)

    with (
        patch.object(workspace_resolve, "_chat_workspace_service", return_value=service),
        patch.object(ChatService, "update_chat_fields", new_callable=AsyncMock) as update,
        patch.object(workspace_resolve, "_materialize_agent_template_files", new_callable=AsyncMock),
    ):
        resolved = await materialize_default_chat_workspace_dir(_CHAT_ID)

    assert resolved == _WORKSPACE_DIR
    update.assert_awaited_once_with(_CHAT_ID, {"workspace_dir": _WORKSPACE_DIR})


@pytest.mark.asyncio
async def test_a_workspace_without_a_directory_gets_no_template_files() -> None:
    with (
        patch.object(workspace_resolve, "_chat_workspace_service", return_value=_workspace_service("")),
        patch.object(workspace_resolve, "_materialize_agent_template_files", new_callable=AsyncMock) as templates,
    ):
        await resolve_default_chat_workspace_dir(_CHAT_ID, persist_workspace=False)

    templates.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_workspace_that_cannot_be_created_resolves_to_none_with_a_warning(caplog: pytest.LogCaptureFixture) -> None:
    with (
        patch.object(workspace_resolve, "_chat_workspace_service", side_effect=OSError("disk full")),
        caplog.at_level(logging.WARNING, logger=workspace_resolve.logger.name),
    ):
        resolved = await resolve_default_chat_workspace_dir(_CHAT_ID, persist_workspace=True)

    assert resolved is None
    assert _CHAT_ID in caplog.text
    assert "disk full" in caplog.text


async def _materialize_templates(chat: SimpleNamespace | None, profile: SimpleNamespace | None) -> MagicMock:
    """Run the template step against a stored chat and its agent profile; return the writer it called (or not)."""
    resolver = SimpleNamespace(resolve=AsyncMock(return_value=profile))
    with (
        patch.object(ChatService, "get_chat_metadata", new_callable=AsyncMock, return_value=chat),
        patch(_PROFILE_RESOLVER, return_value=resolver),
        patch(_WRITE_TEMPLATE_FILES) as write,
    ):
        await workspace_resolve._materialize_agent_template_files(_CHAT_ID, _WORKSPACE_DIR)
    return write


@pytest.mark.asyncio
async def test_the_template_files_of_the_chats_agent_are_written_into_its_workspace() -> None:
    files = {"README.md": "hello"}

    write = await _materialize_templates(
        SimpleNamespace(agent_id="agent-1"), SimpleNamespace(engine_params={TEMPLATE_FILES_KEY: files})
    )

    write.assert_called_once_with(files, _WORKSPACE_DIR)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("chat", "profile"),
    [
        (None, None),
        (SimpleNamespace(agent_id=None), None),
        (SimpleNamespace(agent_id="agent-1"), None),
        (SimpleNamespace(agent_id="agent-1"), SimpleNamespace(engine_params=None)),
        (SimpleNamespace(agent_id="agent-1"), SimpleNamespace(engine_params={"other": 1})),
        (SimpleNamespace(agent_id="agent-1"), SimpleNamespace(engine_params={TEMPLATE_FILES_KEY: ["not", "a", "mapping"]})),
    ],
    ids=["no-chat", "no-agent", "no-profile", "no-engine-params", "no-template-files", "malformed-template-files"],
)
async def test_nothing_is_written_when_the_chat_has_no_usable_template_files(
    chat: SimpleNamespace | None, profile: SimpleNamespace | None
) -> None:
    write = await _materialize_templates(chat, profile)

    write.assert_not_called()


@pytest.mark.asyncio
async def test_a_failing_template_step_is_logged_and_never_raised(caplog: pytest.LogCaptureFixture) -> None:
    with (
        patch.object(ChatService, "get_chat_metadata", new_callable=AsyncMock, side_effect=RuntimeError("db down")),
        caplog.at_level(logging.WARNING, logger=workspace_resolve.logger.name),
    ):
        await workspace_resolve._materialize_agent_template_files(_CHAT_ID, _WORKSPACE_DIR)

    assert "db down" in caplog.text
