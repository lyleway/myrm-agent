"""Whether an external agent has been part of a chat's conversation, asked of the chat and the chats it was forked from."""

from __future__ import annotations

from app.database.models.chat import ConversationFork
from app.database.repositories.chat_cli_session_repo import ChatCliSessionRepository
from app.platform_utils import get_session_factory
from tests.support.session_import_kit import create_chat, unique


async def _lineage_holds(chat_id: str, agent: str) -> bool:
    async with get_session_factory()() as db:
        return await ChatCliSessionRepository.lineage_holds(db, chat_id, agent)


async def test_a_chat_holding_a_session_of_the_agent_is_part_of_its_own_lineage() -> None:
    agent = unique("agent")
    chat_id = await create_chat(agent=agent, cli_session_id="cli-1")

    assert await _lineage_holds(chat_id, agent)


async def test_a_fork_has_the_agent_its_parent_talked_to() -> None:
    agent = unique("agent")
    parent = await create_chat(agent=agent, cli_session_id="cli-1")
    fork = await create_chat(fork_of=parent)

    assert await _lineage_holds(fork, agent)


async def test_a_fork_of_a_fork_has_the_agent_its_oldest_ancestor_talked_to() -> None:
    agent = unique("agent")
    root = await create_chat(agent=agent, cli_session_id="cli-1")
    grandchild = await create_chat(fork_of=await create_chat(fork_of=root))

    assert await _lineage_holds(grandchild, agent)


async def test_the_parent_does_not_have_what_only_its_fork_talked_to() -> None:
    agent = unique("agent")
    parent = await create_chat()
    await create_chat(fork_of=parent, agent=agent, cli_session_id="cli-1")

    assert not await _lineage_holds(parent, agent)


async def test_a_sibling_fork_does_not_lend_its_agent() -> None:
    agent = unique("agent")
    root = await create_chat()
    await create_chat(fork_of=root, agent=agent, cli_session_id="cli-1")
    other_fork = await create_chat(fork_of=root)

    assert not await _lineage_holds(other_fork, agent)


async def test_only_the_agent_asked_about_counts() -> None:
    agent, other = unique("agent"), unique("other")
    parent = await create_chat(agent=other, cli_session_id="cli-1")
    fork = await create_chat(fork_of=parent)

    assert not await _lineage_holds(fork, agent)
    assert await _lineage_holds(fork, other)


async def test_a_chat_that_never_talked_to_any_agent_has_none() -> None:
    assert not await _lineage_holds(await create_chat(fork_of=await create_chat()), unique("agent"))


async def test_a_chat_that_does_not_exist_has_none() -> None:
    assert not await _lineage_holds("no-such-chat", unique("agent"))


async def test_a_lineage_that_loops_back_still_answers() -> None:
    agent = unique("agent")
    first = await create_chat()
    second = await create_chat(fork_of=first, agent=agent, cli_session_id="cli-1")
    async with get_session_factory()() as db:
        db.add(ConversationFork(child_chat_id=first, parent_chat_id=second))
        await db.commit()

    assert await _lineage_holds(first, agent)
    assert not await _lineage_holds(first, unique("other"))
