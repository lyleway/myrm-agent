"""Bringing a saved conversation into Myrm: what the chat holds, whether the agent can carry on from it, and what stays out."""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest
from myrm_agent_harness.api import CanonicalTurnRole, SessionSourceError, SessionSourceErrorCode
from myrm_agent_harness.toolkits.acp.types import delegation_session_id
from sqlalchemy import func, select, text

from app.database.models import Chat, Message
from app.platform_utils import get_session_factory
from app.services.chat.chat_service import ChatService
from app.services.chat.conversation_recall_index_service import ConversationRecallIndexService
from app.services.chat.effective_workspace import resolve_effective_chat_workspace
from app.services.external_agents.cli_session_store import ChatCliSessionStore
from app.services.external_agents.session_import import SessionImportError, SessionImportFailure, import_agent_session
from app.services.external_agents.session_import.holding import imported_chat_id
from tests.support.session_import_kit import (
    FakeSource,
    FolderFakeSource,
    agent_of,
    call,
    create_chat,
    create_task,
    parse_result,
    turn,
    unique,
)

USER = CanonicalTurnRole.USER
ASSISTANT = CanonicalTurnRole.ASSISTANT
T0 = datetime(2026, 11, 1, 9, 0, tzinfo=UTC)
KEY = "sk-" + "a1" * 20


def _talk() -> list:
    return [turn(USER, "fix the build"), turn(ASSISTANT, "done"), turn(USER, "thanks")]


def _source(session: str, *, cwd: str | None, title: str = "Fix the build", turns: list | None = None) -> FakeSource:
    return FakeSource(results={session: parse_result(session, turns if turns is not None else _talk(), cwd=cwd, title=title)})


async def _chat(chat_id: str) -> Chat | None:
    async with get_session_factory()() as db:
        return await db.get(Chat, chat_id)


async def _messages(chat_id: str) -> list[Message]:
    async with get_session_factory()() as db:
        rows = await db.execute(select(Message).where(Message.chat_id == chat_id).order_by(Message.created_at, Message.id))
        return list(rows.scalars())


def _utc(moment: datetime) -> datetime:
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment


class TestANewChat:
    async def test_the_conversation_becomes_an_ordinary_chat(self, tmp_path: Path) -> None:
        session, name = unique("session"), unique("agent")
        agent = agent_of(_source(session, cwd=str(tmp_path)), name=name)

        imported = await import_agent_session(agent, session, folder=None)

        assert imported.created is True and imported.continues is True
        assert imported.chat_id == imported_chat_id(name, session)
        chat = await _chat(imported.chat_id)
        assert chat is not None
        assert (chat.title, chat.first_message, chat.last_message) == ("Fix the build", "fix the build", "thanks")
        assert (chat.action_mode, chat.source, chat.is_incognito, chat.deleted_at) == ("agent", "imported_claude", False, None)
        assert chat.workspace_dir == os.path.realpath(tmp_path)

    async def test_the_messages_keep_their_speakers_and_order(self, tmp_path: Path) -> None:
        session = unique("session")
        agent = agent_of(_source(session, cwd=str(tmp_path)), name=unique("agent"))

        imported = await import_agent_session(agent, session, folder=None)

        rows = await _messages(imported.chat_id)
        assert [(row.role, row.content) for row in rows] == [("user", "fix the build"), ("assistant", "done"), ("user", "thanks")]
        assert [row.id for row in rows] == [f"{imported.chat_id}_{index:06d}" for index in range(3)]
        assert {row.sent_timezone for row in rows} == {"UTC"}

    async def test_each_message_is_sent_after_the_one_before_even_when_the_agent_gave_one_time(self, tmp_path: Path) -> None:
        session = unique("session")
        turns = [turn(role, content, at=T0.timestamp()) for role, content in [(USER, "a"), (ASSISTANT, "b"), (USER, "c")]]
        agent = agent_of(_source(session, cwd=str(tmp_path), turns=turns), name=unique("agent"))

        imported = await import_agent_session(agent, session, folder=None)

        sent = [_utc(row.created_at) for row in await _messages(imported.chat_id)]
        assert sent == sorted(set(sent)) and sent[0] == T0
        chat = await _chat(imported.chat_id)
        assert chat is not None and _utc(chat.created_at) == T0

    async def test_the_agent_carries_on_in_the_folder_the_chat_works_in(self, tmp_path: Path) -> None:
        session, name = unique("session"), unique("agent")
        agent = agent_of(_source(session, cwd=str(tmp_path)), name=name)

        imported = await import_agent_session(agent, session, folder=None)

        record = await ChatCliSessionStore(imported.chat_id).load(delegation_session_id(name, imported.chat_id))
        chat_dto = await ChatService.get_chat_metadata(imported.chat_id)
        assert record is not None and chat_dto is not None
        assert record.cli_session_id == session
        assert record.cwd == await resolve_effective_chat_workspace(chat_dto, jit_fallback=False)

    async def test_the_folder_the_conversation_recorded_is_where_the_chat_works(self, tmp_path: Path) -> None:
        recorded, asked = tmp_path / "recorded", tmp_path / "asked"
        recorded.mkdir()
        asked.mkdir()
        session = unique("session")
        agent = agent_of(FolderFakeSource(results={session: parse_result(session, _talk(), cwd=str(recorded))}), name=unique("a"))

        imported = await import_agent_session(agent, session, folder=str(asked))

        chat = await _chat(imported.chat_id)
        assert chat is not None and chat.workspace_dir == os.path.realpath(recorded)

    async def test_the_history_is_kept_without_a_way_to_continue_when_the_folder_is_gone(self, tmp_path: Path) -> None:
        session = unique("session")
        agent = agent_of(_source(session, cwd=str(tmp_path / "gone")), name=unique("agent"))

        imported = await import_agent_session(agent, session, folder=None)

        assert imported.created is True and imported.continues is False
        chat = await _chat(imported.chat_id)
        assert chat is not None and chat.workspace_dir is None and not chat.external_cli_sessions
        assert len(await _messages(imported.chat_id)) == 3

    @pytest.mark.parametrize("folder", [None, "", str(Path.home())])
    async def test_a_folder_that_is_missing_or_too_broad_to_work_in_is_not_recorded(self, folder: str | None) -> None:
        session = unique("session")
        agent = agent_of(_source(session, cwd=folder), name=unique("agent"))

        imported = await import_agent_session(agent, session, folder=None)

        assert imported.continues is False
        chat = await _chat(imported.chat_id)
        assert chat is not None and chat.workspace_dir is None and not chat.external_cli_sessions

    async def test_credentials_in_the_conversation_and_in_its_title_are_not_stored(self, tmp_path: Path) -> None:
        session = unique("session")
        turns = [turn(USER, f"use {KEY}"), turn(ASSISTANT, "ok", calls=[call("Bash", {"command": f"curl -u {KEY}"})])]
        agent = agent_of(_source(session, cwd=str(tmp_path), title=f"deploy with {KEY}", turns=turns), name=unique("agent"))

        imported = await import_agent_session(agent, session, folder=None)

        chat = await _chat(imported.chat_id)
        assert chat is not None
        stored = [chat.title, chat.first_message, chat.last_message, *(row.content for row in await _messages(imported.chat_id))]
        assert KEY not in "\n".join(value or "" for value in stored)
        assert "[REDACTED_API_KEY]" in (chat.title or "")

    @pytest.mark.parametrize(
        ("title", "turns", "expected"),
        [
            ("", [turn(USER, "p" * 80), turn(ASSISTANT, "a")], "p" * 50),
            ("   ", [turn(ASSISTANT, "only an answer")], None),
        ],
    )
    async def test_an_untitled_conversation_is_named_after_its_first_prompt_or_else_its_agent(
        self, title: str, turns: list, expected: str | None
    ) -> None:
        session, name = unique("session"), unique("agent")
        agent = agent_of(_source(session, cwd=None, title=title, turns=turns), name=name)

        imported = await import_agent_session(agent, session, folder=None)

        chat = await _chat(imported.chat_id)
        assert chat is not None and chat.title == (expected or name)

    async def test_the_text_of_the_chat_can_be_recalled(self, tmp_path: Path) -> None:
        session = unique("session")
        phrase = unique("needle")
        agent = agent_of(
            _source(session, cwd=str(tmp_path), turns=[turn(USER, phrase), turn(ASSISTANT, "done")]), name=unique("a")
        )

        imported = await import_agent_session(agent, session, folder=None)

        async with get_session_factory()() as db:
            indexed = (
                await db.execute(
                    text("SELECT searchable_text FROM conversation_recall_documents WHERE chat_id = :chat_id"),
                    {"chat_id": imported.chat_id},
                )
            ).scalar_one()
        assert phrase in indexed

    async def test_a_conversation_with_nothing_to_show_is_refused_and_stores_nothing(self, tmp_path: Path) -> None:
        session, name = unique("session"), unique("agent")
        agent = agent_of(_source(session, cwd=str(tmp_path), turns=[turn(USER, "  "), turn(ASSISTANT, "")]), name=name)

        with pytest.raises(SessionImportError) as caught:
            await import_agent_session(agent, session, folder=None)

        assert caught.value.reason is SessionImportFailure.EMPTY
        assert await _chat(imported_chat_id(name, session)) is None

    async def test_nothing_is_stored_when_the_conversation_cannot_be_indexed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        session, name = unique("session"), unique("agent")
        agent = agent_of(_source(session, cwd=str(tmp_path)), name=name)

        async def fail(*_: object) -> None:
            raise RuntimeError("index is broken")

        monkeypatch.setattr(ConversationRecallIndexService, "rebuild_chat", fail)

        with pytest.raises(RuntimeError, match="index is broken"):
            await import_agent_session(agent, session, folder=None)

        chat_id = imported_chat_id(name, session)
        assert await _chat(chat_id) is None and await _messages(chat_id) == []


class TestAConversationAlreadyHere:
    async def test_importing_it_again_returns_the_same_chat_and_adds_nothing(self, tmp_path: Path) -> None:
        session = unique("session")
        agent = agent_of(_source(session, cwd=str(tmp_path)), name=unique("agent"))
        first = await import_agent_session(agent, session, folder=None)

        again = await import_agent_session(agent, session, folder=None)

        assert (again.chat_id, again.created, again.continues) == (first.chat_id, False, True)
        assert len(await _messages(first.chat_id)) == 3

    async def test_a_history_only_chat_is_returned_as_one_the_agent_cannot_continue(self) -> None:
        session = unique("session")
        agent = agent_of(_source(session, cwd=None), name=unique("agent"))
        first = await import_agent_session(agent, session, folder=None)

        again = await import_agent_session(agent, session, folder=None)

        assert (again.chat_id, again.created, again.continues) == (first.chat_id, False, False)

    async def test_a_chat_that_already_continues_it_is_the_chat_returned(self, tmp_path: Path) -> None:
        session, name = unique("session"), unique("agent")
        holder = await create_chat(agent=name, cli_session_id=session)
        agent = agent_of(_source(session, cwd=str(tmp_path)), name=name)

        imported = await import_agent_session(agent, session, folder=None)

        assert (imported.chat_id, imported.created, imported.continues) == (holder, False, True)
        assert await _chat(imported_chat_id(name, session)) is None

    async def test_a_chat_in_the_trash_is_brought_back(self, tmp_path: Path) -> None:
        session, name = unique("session"), unique("agent")
        trashed = await create_chat(agent=name, cli_session_id=session, trashed=True)
        agent = agent_of(_source(session, cwd=str(tmp_path)), name=name)

        imported = await import_agent_session(agent, session, folder=None)

        assert (imported.chat_id, imported.created) == (trashed, False)
        chat = await _chat(trashed)
        assert chat is not None and chat.deleted_at is None

    async def test_a_conversation_a_kanban_task_continues_is_not_split(self, board_id: str, tmp_path: Path) -> None:
        session, name = unique("session"), unique("agent")
        await create_task(board_id, agent=name, cli_session_id=session)
        agent = agent_of(_source(session, cwd=str(tmp_path)), name=name)

        with pytest.raises(SessionImportError) as caught:
            await import_agent_session(agent, session, folder=None)

        assert caught.value.reason is SessionImportFailure.IN_USE_BY_TASK
        assert await _chat(imported_chat_id(name, session)) is None

    async def test_two_imports_at_once_make_one_chat(self, tmp_path: Path) -> None:
        session, name = unique("session"), unique("agent")
        agent = agent_of(_source(session, cwd=str(tmp_path)), name=name)

        results = await asyncio.gather(*(import_agent_session(agent, session, folder=None) for _ in range(4)))

        assert sorted(imported.created for imported in results) == [False, False, False, True]
        assert len({imported.chat_id for imported in results}) == 1
        async with get_session_factory()() as db:
            count = await db.scalar(select(func.count()).select_from(Message).where(Message.chat_id == results[0].chat_id))
        assert count == 3


class TestWhenTheSourceCannotAnswer:
    @pytest.mark.parametrize(
        ("code", "reason"),
        [
            (SessionSourceErrorCode.NOT_FOUND, SessionImportFailure.SESSION_NOT_FOUND),
            (SessionSourceErrorCode.UNSUPPORTED, SessionImportFailure.UNSUPPORTED),
            (SessionSourceErrorCode.UNAVAILABLE, SessionImportFailure.SOURCE_UNAVAILABLE),
            (SessionSourceErrorCode.TOO_LARGE, SessionImportFailure.TOO_LARGE),
        ],
    )
    async def test_what_the_source_says_is_told_as_it_is(
        self, code: SessionSourceErrorCode, reason: SessionImportFailure
    ) -> None:
        source = FakeSource(failure=SessionSourceError(code, "the source says no"))

        with pytest.raises(SessionImportError) as caught:
            await import_agent_session(agent_of(source, name=unique("agent")), unique("session"), folder=None)

        assert caught.value.reason is reason and "the source says no" in str(caught.value)


class TestTheFolderAskedFor:
    async def test_an_agent_that_answers_per_folder_cannot_be_read_without_one(self, tmp_path: Path) -> None:
        session = unique("session")
        source = FolderFakeSource(results={session: parse_result(session, _talk(), cwd=str(tmp_path))})

        with pytest.raises(SessionImportError) as caught:
            await import_agent_session(agent_of(source, name=unique("agent")), session, folder=None)

        assert caught.value.reason is SessionImportFailure.FOLDER_REQUIRED
        assert source.read == []

    async def test_such_an_agent_is_read_in_the_folder_given(self, tmp_path: Path) -> None:
        session = unique("session")
        source = FolderFakeSource(results={session: parse_result(session, _talk(), cwd=None)})

        imported = await import_agent_session(agent_of(source, name=unique("agent")), session, folder=f"{tmp_path}/./")

        assert source.read == [(session, str(tmp_path))]
        chat = await _chat(imported.chat_id)
        assert chat is not None and chat.workspace_dir == os.path.realpath(tmp_path)
