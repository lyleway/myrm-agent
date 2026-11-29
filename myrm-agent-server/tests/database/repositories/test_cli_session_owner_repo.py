"""Who continues a conversation of an external agent, read from the rows of the chats and kanban tasks that hold its id."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.database.repositories.cli_session_owner_repo import ChatHolder, CliSessionOwnerRepository, SessionHolders
from app.platform_utils import get_session_factory
from tests.support.session_import_kit import create_chat, create_task, unique


async def _holders(agent: str, *session_ids: str) -> SessionHolders:
    async with get_session_factory()() as db:
        return await CliSessionOwnerRepository.holders(db, agent, session_ids)


class TestHolders:
    async def test_a_chat_and_a_task_are_each_found_by_the_conversation_they_continue(self, board_id: str) -> None:
        agent, in_chat, in_task = unique("agent"), unique("a"), unique("b")
        chat_id = await create_chat(agent=agent, cli_session_id=in_chat)
        task_id = await create_task(board_id, agent=agent, cli_session_id=in_task)

        holders = await _holders(agent, in_chat, in_task, unique("none"))

        assert dict(holders.chats) == {in_chat: ChatHolder(chat_id, False)}
        assert dict(holders.tasks) == {in_task: task_id}

    async def test_a_chat_in_the_trash_is_found_and_marked(self) -> None:
        agent, session = unique("agent"), unique("s")
        chat_id = await create_chat(agent=agent, cli_session_id=session, trashed=True)

        assert dict((await _holders(agent, session)).chats) == {session: ChatHolder(chat_id, True)}

    async def test_a_chat_that_is_not_in_the_trash_wins_however_old_it_is(self) -> None:
        agent, session = unique("agent"), unique("s")
        await create_chat(agent=agent, cli_session_id=session, trashed=True, updated_at=datetime.now(UTC) + timedelta(days=1))
        live = await create_chat(agent=agent, cli_session_id=session, updated_at=datetime.now(UTC) - timedelta(days=90))

        assert (await _holders(agent, session)).chats[session] == ChatHolder(live, False)

    async def test_the_most_recently_used_chat_wins_among_chats_alike(self) -> None:
        agent, session = unique("agent"), unique("s")
        await create_chat(agent=agent, cli_session_id=session, updated_at=datetime.now(UTC) - timedelta(days=3))
        recent = await create_chat(agent=agent, cli_session_id=session)

        assert (await _holders(agent, session)).chats[session].chat_id == recent

    async def test_only_the_conversations_asked_for_are_returned(self, board_id: str) -> None:
        agent, wanted, other = unique("agent"), unique("a"), unique("b")
        wanted_chat = await create_chat(agent=agent, cli_session_id=wanted)
        await create_chat(agent=agent, cli_session_id=other)
        wanted_task = await create_task(board_id, agent=agent, cli_session_id=wanted)
        await create_task(board_id, agent=agent, cli_session_id=other)

        holders = await _holders(agent, wanted)

        assert dict(holders.chats) == {wanted: ChatHolder(wanted_chat, False)}
        assert dict(holders.tasks) == {wanted: wanted_task}

    async def test_only_the_agent_asked_for_is_read(self) -> None:
        agent, other, session = unique("agent"), unique("other"), unique("s")
        await create_chat(agent=other, cli_session_id=session)

        holders = await _holders(agent, session)

        assert dict(holders.chats) == {} and dict(holders.tasks) == {}

    async def test_asking_for_nothing_finds_nothing(self) -> None:
        holders = await _holders(unique("agent"))

        assert dict(holders.chats) == {} and dict(holders.tasks) == {}


class TestTrashedById:
    async def test_each_chat_that_exists_says_whether_it_is_in_the_trash(self) -> None:
        live, trashed = await create_chat(), await create_chat(trashed=True)

        async with get_session_factory()() as db:
            found = await CliSessionOwnerRepository.trashed_by_id(db, [live, trashed, unique("missing")])

        assert found == {live: False, trashed: True}

    async def test_no_ids_are_no_query(self) -> None:
        async with get_session_factory()() as db:
            assert await CliSessionOwnerRepository.trashed_by_id(db, []) == {}
