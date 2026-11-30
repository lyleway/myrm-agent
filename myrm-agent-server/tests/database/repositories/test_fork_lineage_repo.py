"""The chats a forked chat descends from, read from the fork rows."""

from __future__ import annotations

from app.database.models.chat import ConversationFork
from app.database.repositories.fork_lineage_repo import ForkLineageRepository
from app.platform_utils import get_session_factory
from tests.support.session_import_kit import create_chat


async def _ancestors(chat_id: str) -> list[str]:
    async with get_session_factory()() as db:
        return await ForkLineageRepository.ancestors(db, chat_id)


async def test_a_chat_that_is_no_fork_descends_from_nothing() -> None:
    assert await _ancestors(await create_chat()) == []


async def test_a_chat_that_does_not_exist_descends_from_nothing() -> None:
    assert await _ancestors("no-such-chat") == []


async def test_the_parent_comes_first_and_the_oldest_ancestor_last() -> None:
    root = await create_chat()
    parent = await create_chat(fork_of=root)
    child = await create_chat(fork_of=parent)

    assert await _ancestors(child) == [parent, root]
    assert await _ancestors(parent) == [root]


async def test_a_sibling_is_not_an_ancestor() -> None:
    root = await create_chat()
    first = await create_chat(fork_of=root)
    second = await create_chat(fork_of=root)

    assert await _ancestors(second) == [root]
    assert first not in await _ancestors(second)


async def test_a_lineage_that_loops_back_stops_where_it_started() -> None:
    """Two chats each recorded as the other's fork: the walk must end instead of circling forever."""
    first = await create_chat()
    second = await create_chat(fork_of=first)
    async with get_session_factory()() as db:
        db.add(ConversationFork(child_chat_id=first, parent_chat_id=second))
        await db.commit()

    assert await _ancestors(first) == [second]
    assert await _ancestors(second) == [first]
