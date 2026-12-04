"""What a fork does besides copying messages: which checkpoint it copies and under which thread, where its workspace comes
from, and what the parent's event log records."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from myrm_agent_harness.agent.event_log.backends.file_backend import FileEventLogBackend
from myrm_agent_harness.agent.event_log.types import EventPayload, StructuredEvent
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import platform_utils
from app.database.models import Chat, ConversationFork
from app.services.chat.chat_service import ChatService
from tests.services.chat.fork_support import fork, isolate_fork, make_parent, title_of

_ACCEPTANCE = "acceptance_verifier"


@pytest.fixture(autouse=True)
def event_log_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    return isolate_fork(tmp_path, monkeypatch)


def _checkpoint(**config: str) -> MagicMock:
    checkpoint = MagicMock()
    checkpoint.checkpoint = {"channel_values": {"messages": []}}
    checkpoint.metadata = {"step": 3}
    checkpoint.config = config
    checkpoint.checkpoint_ns = "ns-7"
    return checkpoint


def _install_checkpointer(monkeypatch: pytest.MonkeyPatch, checkpoint: MagicMock) -> MagicMock:
    checkpointer = MagicMock()
    checkpointer.aget_tuple = AsyncMock(return_value=checkpoint)
    checkpointer.aput = AsyncMock()
    monkeypatch.setattr(platform_utils, "get_checkpointer", lambda: checkpointer)
    return checkpointer


async def _recorded_checkpoint_id(db: AsyncSession, child_id: str) -> str | None:
    stmt = select(ConversationFork.fork_checkpoint_id).where(ConversationFork.child_chat_id == child_id)
    return (await db.execute(stmt)).scalar_one()


@pytest.mark.asyncio
class TestCheckpoint:
    async def test_the_tip_checkpoint_is_copied_under_the_new_thread(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        checkpoint = _checkpoint(checkpoint_id="cp-123")
        checkpointer = _install_checkpointer(monkeypatch, checkpoint)
        parent_id = await make_parent(db_session, ["one", "two"])

        child_id = await fork(db_session, parent_id, 1)

        checkpointer.aget_tuple.assert_awaited_once_with({"configurable": {"thread_id": parent_id}})
        checkpointer.aput.assert_awaited_once_with(
            {"configurable": {"thread_id": child_id}}, checkpoint.checkpoint, {"step": 3}, {}
        )
        assert await _recorded_checkpoint_id(db_session, child_id) == "cp-123"

    async def test_the_namespace_names_the_checkpoint_when_it_has_no_id(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _install_checkpointer(monkeypatch, _checkpoint())
        parent_id = await make_parent(db_session, ["one"])

        child_id = await fork(db_session, parent_id, 0)

        assert await _recorded_checkpoint_id(db_session, child_id) == "ns-7"

    async def test_a_checkpoint_without_metadata_is_copied_with_empty_metadata(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        checkpoint = _checkpoint(checkpoint_id="cp-1")
        checkpoint.metadata = None
        checkpointer = _install_checkpointer(monkeypatch, checkpoint)
        parent_id = await make_parent(db_session, ["one"])

        await fork(db_session, parent_id, 0)

        assert checkpointer.aput.await_args.args[2] == {}

    async def test_a_fork_before_the_last_message_copies_no_checkpoint(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        checkpointer = _install_checkpointer(monkeypatch, _checkpoint(checkpoint_id="cp-123"))
        parent_id = await make_parent(db_session, ["one", "two", "three"])

        child_id = await fork(db_session, parent_id, 1)

        checkpointer.aget_tuple.assert_not_awaited()
        checkpointer.aput.assert_not_awaited()
        assert await _recorded_checkpoint_id(db_session, child_id) is None


async def _workspace_dir(db: AsyncSession, chat_id: str) -> str | None:
    return (await db.execute(select(Chat.workspace_dir).where(Chat.id == chat_id))).scalar_one()


@pytest.mark.asyncio
class TestWorkspace:
    async def test_the_parent_folder_is_used_without_asking_the_resolver(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        asked = AsyncMock()
        monkeypatch.setattr(ChatService, "get_chat_metadata", asked)
        parent_id = await make_parent(db_session, ["one"], workspace_dir="/work/app")

        child_id = await fork(db_session, parent_id, 0)

        assert await _workspace_dir(db_session, child_id) == "/work/app"
        asked.assert_not_awaited()

    async def test_a_parent_without_a_folder_gets_the_one_the_resolver_names(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        parent_dto = object()
        monkeypatch.setattr(ChatService, "get_chat_metadata", AsyncMock(return_value=parent_dto))
        resolver = AsyncMock(return_value="/projects/bound")
        monkeypatch.setattr("app.services.chat.effective_workspace.resolve_effective_chat_workspace", resolver)
        parent_id = await make_parent(db_session, ["one"])

        child_id = await fork(db_session, parent_id, 0)

        assert await _workspace_dir(db_session, child_id) == "/projects/bound"
        resolver.assert_awaited_once_with(parent_dto, jit_fallback=False)

    async def test_a_parent_the_service_cannot_describe_leaves_the_fork_without_a_folder(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(ChatService, "get_chat_metadata", AsyncMock(return_value=None))
        resolver = AsyncMock(return_value="/never")
        monkeypatch.setattr("app.services.chat.effective_workspace.resolve_effective_chat_workspace", resolver)
        parent_id = await make_parent(db_session, ["one"])

        child_id = await fork(db_session, parent_id, 0)

        assert await _workspace_dir(db_session, child_id) is None
        resolver.assert_not_awaited()


async def _fork_points(log_dir: Path, parent_id: str) -> list[StructuredEvent]:
    events = await FileEventLogBackend(log_dir=log_dir, session_id=parent_id).get_events(parent_id)
    return [event for event in events if event.event_type == "fork_point"]


@pytest.mark.asyncio
class TestForkPointEvent:
    async def test_the_fork_is_anchored_in_the_parents_event_log(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, event_log_dir: Path
    ) -> None:
        _install_checkpointer(monkeypatch, _checkpoint(checkpoint_id="cp-123"))
        parent_id = await make_parent(db_session, ["one", "two"])

        child_id = await fork(db_session, parent_id, 1)

        (event,) = await _fork_points(event_log_dir, parent_id)
        assert (event.sequence, event.session_id) == (1, parent_id)
        assert dict(event.data.items()) == {
            "parent_chat_id": parent_id,
            "child_chat_id": child_id,
            "fork_message_index": 1,
            "fork_checkpoint_id": "cp-123",
            "is_acceptance_mode": False,
        }

    async def test_an_acceptance_fork_is_marked_in_the_event(self, db_session: AsyncSession, event_log_dir: Path) -> None:
        parent_id = await make_parent(db_session, ["one"])

        await fork(db_session, parent_id, 0, fork_mode=_ACCEPTANCE)

        (event,) = await _fork_points(event_log_dir, parent_id)
        assert event.data.get("is_acceptance_mode") is True
        assert event.data.get("fork_checkpoint_id") is None

    async def test_the_event_continues_the_sequence_of_the_parents_log(
        self, db_session: AsyncSession, event_log_dir: Path
    ) -> None:
        parent_id = await make_parent(db_session, ["one"])
        earlier = StructuredEvent(
            sequence=7,
            timestamp=1.0,
            event_type="llm_request",
            session_id=parent_id,
            data=EventPayload.model_validate({"note": "earlier"}),
        )
        await FileEventLogBackend(log_dir=event_log_dir, session_id=parent_id).append([earlier])

        await fork(db_session, parent_id, 0)

        (event,) = await _fork_points(event_log_dir, parent_id)
        assert event.sequence == 8

    async def test_a_missing_log_directory_is_not_created_and_does_not_fail_the_fork(
        self, db_session: AsyncSession, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        absent = tmp_path / "absent"
        monkeypatch.setattr("app.config.settings.settings.database.event_log_dir", str(absent))
        parent_id = await make_parent(db_session, ["one"])

        child_id = await fork(db_session, parent_id, 0)

        assert not absent.exists()
        assert await title_of(db_session, child_id) == "Branch: one"

    async def test_a_failing_event_log_does_not_fail_the_fork(
        self, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(FileEventLogBackend, "append", AsyncMock(side_effect=OSError("disk full")))
        parent_id = await make_parent(db_session, ["one"])

        child_id = await fork(db_session, parent_id, 0)

        assert await title_of(db_session, child_id) == "Branch: one"
