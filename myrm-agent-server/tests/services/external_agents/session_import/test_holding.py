"""Who already holds a conversation of an external agent, against the real chat and kanban task tables."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from myrm_agent_harness.toolkits.acp.types import delegation_session_id

from app.platform_utils import get_session_factory
from app.services.external_agents.session_import.holding import Holding, holdings, imported_chat_id
from tests.support.session_import_kit import create_chat, create_task, unique


async def _holdings(agent: str, *session_ids: str) -> dict[str, Holding]:
    async with get_session_factory()() as db:
        return await holdings(db, agent, list(session_ids))


class TestImportedChatId:
    def test_it_is_the_same_every_time(self) -> None:
        assert imported_chat_id("claude", "abc") == imported_chat_id("claude", "abc")

    def test_it_differs_by_agent_and_by_session(self) -> None:
        ids = {imported_chat_id("claude", "abc"), imported_chat_id("codex", "abc"), imported_chat_id("claude", "abd")}

        assert len(ids) == 3

    def test_a_name_and_an_id_that_run_together_do_not_collide(self) -> None:
        assert imported_chat_id("ab", "c") != imported_chat_id("a", "bc")

    def test_it_is_short_enough_for_every_key_it_becomes_part_of(self) -> None:
        chat_id = imported_chat_id("claude", "x" * 500)

        assert chat_id.startswith("imp_") and len(chat_id) == 28


class TestHoldings:
    async def test_a_chat_that_continues_the_conversation_holds_it(self) -> None:
        agent, session = unique("agent"), unique("session")
        chat_id = await create_chat(agent=agent, cli_session_id=session)

        assert await _holdings(agent, session) == {session: Holding(chat_id, False, True, None)}

    async def test_a_chat_that_was_imported_without_a_record_holds_the_history(self) -> None:
        agent, session = unique("agent"), unique("session")
        chat_id = await create_chat(chat_id=imported_chat_id(agent, session))

        assert await _holdings(agent, session) == {session: Holding(chat_id, False, False, None)}

    async def test_a_chat_in_the_trash_still_holds_it_and_says_so(self) -> None:
        agent, session = unique("agent"), unique("session")
        chat_id = await create_chat(agent=agent, cli_session_id=session, trashed=True)

        assert await _holdings(agent, session) == {session: Holding(chat_id, True, True, None)}

    async def test_a_task_that_continues_it_holds_it(self, board_id: str) -> None:
        agent, session = unique("agent"), unique("session")
        task_id = await create_task(board_id, agent=agent, cli_session_id=session)

        assert await _holdings(agent, session) == {session: Holding(None, False, False, task_id)}

    async def test_a_chat_and_a_task_can_both_hold_it(self, board_id: str) -> None:
        agent, session = unique("agent"), unique("session")
        chat_id = await create_chat(agent=agent, cli_session_id=session)
        task_id = await create_task(board_id, agent=agent, cli_session_id=session)

        assert await _holdings(agent, session) == {session: Holding(chat_id, False, True, task_id)}

    async def test_a_live_chat_is_preferred_over_one_in_the_trash(self) -> None:
        agent, session = unique("agent"), unique("session")
        await create_chat(agent=agent, cli_session_id=session, trashed=True, updated_at=datetime.now(UTC) + timedelta(hours=1))
        live = await create_chat(agent=agent, cli_session_id=session, updated_at=datetime.now(UTC) - timedelta(days=30))

        assert (await _holdings(agent, session))[session].chat_id == live

    async def test_the_most_recent_of_two_live_chats_is_the_holder(self) -> None:
        agent, session = unique("agent"), unique("session")
        await create_chat(agent=agent, cli_session_id=session, updated_at=datetime.now(UTC) - timedelta(days=1))
        recent = await create_chat(agent=agent, cli_session_id=session)

        assert (await _holdings(agent, session))[session].chat_id == recent

    async def test_only_the_asked_conversations_of_the_asked_agent_count(self) -> None:
        agent, other_agent, session, other_session = unique("agent"), unique("agent"), unique("s"), unique("s")
        await create_chat(agent=agent, cli_session_id=session)
        await create_chat(agent=other_agent, cli_session_id=other_session)

        assert set(await _holdings(agent, other_session)) == set()
        assert set(await _holdings(other_agent, session)) == set()
        assert set(await _holdings(agent, session, other_session)) == {session}

    async def test_a_record_of_another_agent_in_the_same_chat_is_not_this_agents(self) -> None:
        agent, other_agent, session = unique("agent"), unique("agent"), unique("session")
        chat_id = unique("chat")
        await create_chat(
            chat_id=chat_id, raw_sessions={delegation_session_id(other_agent, chat_id): {"cli_session_id": session, "cwd": "/w"}}
        )

        assert await _holdings(agent, session) == {}

    @pytest.mark.parametrize("entry", ["not an entry", None, {"cwd": "/w"}, {"cli_session_id": 5, "cwd": "/w"}, {}])
    async def test_an_entry_that_names_no_session_holds_nothing(self, entry: object) -> None:
        agent, session = unique("agent"), unique("session")
        chat_id = unique("chat")
        await create_chat(chat_id=chat_id, raw_sessions={delegation_session_id(agent, chat_id): entry})

        assert await _holdings(agent, session) == {}

    @pytest.mark.parametrize("raw", [None, {}])
    async def test_a_column_with_no_entries_holds_nothing(self, raw: dict[str, object] | None) -> None:
        await create_chat(raw_sessions=raw)

        assert await _holdings(unique("agent"), unique("session")) == {}

    async def test_nothing_asked_holds_nothing(self) -> None:
        assert await _holdings(unique("agent")) == {}
