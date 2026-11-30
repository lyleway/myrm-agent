"""A page of saved conversations, each marked with the chat or kanban task that already holds it."""

from __future__ import annotations

import pytest
from myrm_agent_harness.api import SessionSourceError, SessionSourceErrorCode

from app.services.external_agents.session_import import (
    SessionImportError,
    SessionImportFailure,
    SessionListing,
    list_agent_sessions,
)
from app.services.external_agents.session_import.holding import imported_chat_id
from tests.support.session_import_kit import (
    FakeSource,
    FolderFakeSource,
    agent_of,
    create_chat,
    create_task,
    summary,
    unique,
)


def _ids(listing: SessionListing) -> list[str]:
    return [listed.summary.session_id for listed in listing.sessions]


class TestThePage:
    async def test_the_page_and_its_cursor_are_the_agents_own(self) -> None:
        names = [unique("s") for _ in range(5)]
        source = FakeSource([summary(name, title=name) for name in names])
        agent = agent_of(source, name=unique("agent"))

        first = await list_agent_sessions(agent, folder=None, limit=2, cursor=None)
        second = await list_agent_sessions(agent, folder=None, limit=2, cursor=first.next_cursor)
        last = await list_agent_sessions(agent, folder=None, limit=2, cursor=second.next_cursor)

        assert [_ids(first), _ids(second), _ids(last)] == [names[:2], names[2:4], names[4:]]
        assert (first.next_cursor, second.next_cursor, last.next_cursor) == ("2", "4", None)
        assert source.listed == [(None, 2, None), (None, 2, "2"), (None, 2, "4")]

    async def test_what_the_source_knows_about_each_conversation_is_kept(self) -> None:
        name = unique("s")
        agent = agent_of(FakeSource([summary(name, title="Fix the build", cwd="/work", updated_at=42.0)]), name=unique("agent"))

        (listed,) = (await list_agent_sessions(agent, folder=None, limit=10, cursor=None)).sessions

        assert (listed.summary.title, listed.summary.cwd, listed.summary.updated_at) == ("Fix the build", "/work", 42.0)

    async def test_an_empty_list_is_an_empty_page(self) -> None:
        listing = await list_agent_sessions(agent_of(FakeSource(), name=unique("agent")), folder=None, limit=10, cursor=None)

        assert listing.sessions == () and listing.next_cursor is None


class TestTheFolder:
    async def test_an_agent_that_answers_per_folder_is_asked_about_the_folder_given(self) -> None:
        mine, other = unique("mine"), unique("other")
        source = FolderFakeSource([summary(mine, cwd="/work/a"), summary(other, cwd="/work/b")])

        listing = await list_agent_sessions(agent_of(source, name=unique("agent")), folder="/work/./a/", limit=10, cursor=None)

        assert _ids(listing) == [mine]
        assert source.listed == [("/work/a", 10, None)]

    async def test_such_an_agent_is_not_asked_without_a_folder(self) -> None:
        source = FolderFakeSource([summary(unique("s"))])

        with pytest.raises(SessionImportError) as caught:
            await list_agent_sessions(agent_of(source, name=unique("agent")), folder=None, limit=10, cursor=None)

        assert caught.value.reason is SessionImportFailure.FOLDER_REQUIRED
        assert source.listed == []

    async def test_a_folder_that_is_no_absolute_path_is_refused_before_the_source_is_asked(self) -> None:
        source = FakeSource()

        with pytest.raises(SessionImportError) as caught:
            await list_agent_sessions(agent_of(source, name=unique("agent")), folder="relative/path", limit=10, cursor=None)

        assert caught.value.reason is SessionImportFailure.INVALID_FOLDER
        assert source.listed == []


class TestWhereEachOneLives:
    async def test_a_conversation_nobody_holds_is_marked_as_such(self) -> None:
        name = unique("s")

        (listed,) = (
            await list_agent_sessions(
                agent_of(FakeSource([summary(name)]), name=unique("agent")), folder=None, limit=5, cursor=None
            )
        ).sessions

        assert (listed.chat_id, listed.task_id) == (None, None)

    async def test_a_chat_that_continues_a_conversation_is_named(self) -> None:
        agent_name, session = unique("agent"), unique("s")
        chat_id = await create_chat(agent=agent_name, cli_session_id=session)

        (listed,) = (
            await list_agent_sessions(
                agent_of(FakeSource([summary(session)]), name=agent_name), folder=None, limit=5, cursor=None
            )
        ).sessions

        assert (listed.chat_id, listed.task_id) == (chat_id, None)

    async def test_a_conversation_already_imported_names_the_chat_that_keeps_its_history(self) -> None:
        agent_name, session = unique("agent"), unique("s")
        chat_id = await create_chat(chat_id=imported_chat_id(agent_name, session))

        (listed,) = (
            await list_agent_sessions(
                agent_of(FakeSource([summary(session)]), name=agent_name), folder=None, limit=5, cursor=None
            )
        ).sessions

        assert listed.chat_id == chat_id

    async def test_a_chat_in_the_trash_is_not_offered_as_the_place_to_open_it(self) -> None:
        agent_name, session = unique("agent"), unique("s")
        await create_chat(agent=agent_name, cli_session_id=session, trashed=True)

        (listed,) = (
            await list_agent_sessions(
                agent_of(FakeSource([summary(session)]), name=agent_name), folder=None, limit=5, cursor=None
            )
        ).sessions

        assert (listed.chat_id, listed.task_id) == (None, None)

    async def test_a_kanban_task_that_continues_a_conversation_is_named(self, board_id: str) -> None:
        agent_name, session = unique("agent"), unique("s")
        task_id = await create_task(board_id, agent=agent_name, cli_session_id=session)

        (listed,) = (
            await list_agent_sessions(
                agent_of(FakeSource([summary(session)]), name=agent_name), folder=None, limit=5, cursor=None
            )
        ).sessions

        assert (listed.chat_id, listed.task_id) == (None, task_id)

    async def test_a_conversation_of_another_agent_with_the_same_id_is_not_held_by_this_one(self) -> None:
        agent_name, other, session = unique("agent"), unique("other"), unique("s")
        await create_chat(agent=other, cli_session_id=session)

        (listed,) = (
            await list_agent_sessions(
                agent_of(FakeSource([summary(session)]), name=agent_name), folder=None, limit=5, cursor=None
            )
        ).sessions

        assert (listed.chat_id, listed.task_id) == (None, None)

    async def test_each_conversation_of_a_page_is_marked_by_its_own_holder(self, board_id: str) -> None:
        agent_name = unique("agent")
        in_chat, in_task, free = unique("a"), unique("b"), unique("c")
        chat_id = await create_chat(agent=agent_name, cli_session_id=in_chat)
        task_id = await create_task(board_id, agent=agent_name, cli_session_id=in_task)

        listing = await list_agent_sessions(
            agent_of(FakeSource([summary(in_chat), summary(free), summary(in_task)]), name=agent_name),
            folder=None,
            limit=10,
            cursor=None,
        )

        assert [(item.summary.session_id, item.chat_id, item.task_id) for item in listing.sessions] == [
            (in_chat, chat_id, None),
            (free, None, None),
            (in_task, None, task_id),
        ]


class TestWhenTheSourceCannotAnswer:
    @pytest.mark.parametrize(
        ("code", "reason"),
        [
            (SessionSourceErrorCode.INVALID_CURSOR, SessionImportFailure.INVALID_CURSOR),
            (SessionSourceErrorCode.UNSUPPORTED, SessionImportFailure.UNSUPPORTED),
            (SessionSourceErrorCode.UNAVAILABLE, SessionImportFailure.SOURCE_UNAVAILABLE),
        ],
    )
    async def test_what_the_source_says_is_told_as_it_is(
        self, code: SessionSourceErrorCode, reason: SessionImportFailure
    ) -> None:
        source = FakeSource(failure=SessionSourceError(code, "the source says no"))

        with pytest.raises(SessionImportError) as caught:
            await list_agent_sessions(agent_of(source, name=unique("agent")), folder=None, limit=5, cursor=None)

        assert caught.value.reason is reason and "the source says no" in str(caught.value)
