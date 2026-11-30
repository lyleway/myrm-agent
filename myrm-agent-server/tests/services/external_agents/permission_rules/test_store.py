"""PermissionRuleStore against the real chat table: the durable home of the rules a person gave."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import select, update

from app.database.models.chat import Chat
from app.database.repositories.chat_permission_rule_repo import ChatPermissionRuleRepository
from app.platform_utils import get_session_factory
from app.services.external_agents.permission_rules import MAX_RULES, RULE_TTL_SECONDS, PermissionRule, PermissionRuleStore
from app.services.external_agents.permission_rules.model import rule_to_json

_NOW = 1_800_000_000.0
_LONG_AGO = datetime(2026, 1, 1, tzinfo=UTC)


class _Clock:
    def __init__(self) -> None:
        self.now = _NOW

    def __call__(self) -> float:
        return self.now


def _key(index: int) -> str:
    return f"{index:064x}"


def _rule(
    rule_id: str = "r1",
    *,
    agent: str = "claude",
    key: str = _key(1),
    roots: tuple[str, ...] = (),
    created_at: float = _NOW,
    ttl: float = RULE_TTL_SECONDS,
) -> PermissionRule:
    if roots:
        return PermissionRule(rule_id, agent, "edit", ", ".join(roots), created_at, created_at + ttl, roots=roots)
    return PermissionRule(rule_id, agent, "execute", "make test", created_at, created_at + ttl, key=key)


async def _create_chat(*, incognito: bool = False) -> str:
    chat_id = f"rules-{uuid.uuid4().hex[:10]}"
    async with get_session_factory()() as db:
        db.add(Chat(id=chat_id, title="rules", is_incognito=incognito, updated_at=_LONG_AGO))
        await db.commit()
    return chat_id


async def _column(chat_id: str) -> list[dict[str, object]] | None:
    async with get_session_factory()() as db:
        return (await db.execute(select(Chat.external_agent_permission_rules).where(Chat.id == chat_id))).scalar_one()


async def _set_column(chat_id: str, value: object) -> None:
    async with get_session_factory()() as db:
        await db.execute(update(Chat).where(Chat.id == chat_id).values(external_agent_permission_rules=value))
        await db.commit()


async def _updated_at(chat_id: str) -> datetime:
    async with get_session_factory()() as db:
        return (await db.execute(select(Chat.updated_at).where(Chat.id == chat_id))).scalar_one()


@pytest.fixture
def clock() -> _Clock:
    return _Clock()


@pytest.fixture
def store(clock: _Clock) -> PermissionRuleStore:
    return PermissionRuleStore(clock)


async def test_a_rule_added_is_there_for_whoever_reads_next(store: PermissionRuleStore, clock: _Clock) -> None:
    """The server restarted: the store of the next process is a new object over the same chat row."""
    chat_id = await _create_chat()
    rule = _rule()

    await store.add(chat_id, rule)

    assert await PermissionRuleStore(clock).live(chat_id) == [rule]


async def test_a_chat_with_no_rules_has_none(store: PermissionRuleStore) -> None:
    assert await store.live(await _create_chat()) == []


async def test_the_rules_come_back_oldest_first(store: PermissionRuleStore) -> None:
    chat_id = await _create_chat()
    newer, older = _rule("new", key=_key(2), created_at=_NOW + 10), _rule("old", key=_key(1), created_at=_NOW)

    await store.add(chat_id, newer)
    await store.add(chat_id, older)

    assert [rule.id for rule in await store.live(chat_id)] == ["old", "new"]


async def test_a_rule_stands_until_it_lapses(store: PermissionRuleStore, clock: _Clock) -> None:
    chat_id = await _create_chat()
    await store.add(chat_id, _rule(ttl=100))

    clock.now = _NOW + 99
    assert [rule.id for rule in await store.live(chat_id)] == ["r1"]
    clock.now = _NOW + 100
    assert await store.live(chat_id) == []


async def test_the_rules_of_one_chat_are_not_the_rules_of_another(store: PermissionRuleStore) -> None:
    mine, theirs = await _create_chat(), await _create_chat()

    await store.add(mine, _rule())

    assert await store.live(theirs) == []


async def test_asking_again_renews_the_rule_it_repeats(store: PermissionRuleStore) -> None:
    chat_id = await _create_chat()
    await store.add(chat_id, _rule("first"))

    await store.add(chat_id, _rule("second", created_at=_NOW + 60))

    (kept,) = await store.live(chat_id)
    assert (kept.id, kept.created_at) == ("second", _NOW + 60)


async def test_a_rule_for_another_agent_or_another_request_is_not_a_repeat(store: PermissionRuleStore) -> None:
    chat_id = await _create_chat()

    await store.add(chat_id, _rule("a"))
    await store.add(chat_id, _rule("b", agent="codex"))
    await store.add(chat_id, _rule("c", key=_key(2)))

    assert sorted(rule.id for rule in await store.live(chat_id)) == ["a", "b", "c"]


async def test_an_edit_rule_over_the_same_folders_is_a_repeat_whatever_their_order(store: PermissionRuleStore) -> None:
    chat_id = await _create_chat()
    await store.add(chat_id, _rule("a", roots=("/work/one", "/work/two")))

    await store.add(chat_id, _rule("b", roots=("/work/two", "/work/one")))
    await store.add(chat_id, _rule("c", roots=("/work/one",)))

    assert sorted(rule.id for rule in await store.live(chat_id)) == ["b", "c"]


async def test_the_next_write_drops_what_has_lapsed(store: PermissionRuleStore, clock: _Clock) -> None:
    chat_id = await _create_chat()
    await store.add(chat_id, _rule("old", ttl=10))
    clock.now = _NOW + 11

    await store.add(chat_id, _rule("new", key=_key(2), created_at=clock.now))

    assert [entry["id"] for entry in await _column(chat_id) or []] == ["new"]


async def test_a_chat_keeps_the_newest_rules_and_no_more(store: PermissionRuleStore) -> None:
    chat_id = await _create_chat()
    for index in range(MAX_RULES + 3):
        await store.add(chat_id, _rule(f"r{index}", key=_key(index), created_at=_NOW + index))

    kept = [rule.id for rule in await store.live(chat_id)]

    assert len(kept) == MAX_RULES
    assert kept[0] == "r3" and kept[-1] == f"r{MAX_RULES + 2}"


async def test_taking_a_rule_back_leaves_the_others(store: PermissionRuleStore) -> None:
    chat_id = await _create_chat()
    await store.add(chat_id, _rule("a"))
    await store.add(chat_id, _rule("b", key=_key(2)))

    await store.remove(chat_id, "a")

    assert [rule.id for rule in await store.live(chat_id)] == ["b"]


async def test_taking_back_a_rule_that_is_not_there_changes_nothing(store: PermissionRuleStore) -> None:
    chat_id = await _create_chat()
    await store.add(chat_id, _rule("a"))
    before = await _column(chat_id)

    await store.remove(chat_id, "nope")

    assert await _column(chat_id) == before


async def test_taking_every_rule_back_leaves_none(store: PermissionRuleStore) -> None:
    chat_id = await _create_chat()
    await store.add(chat_id, _rule("a"))
    await store.add(chat_id, _rule("b", key=_key(2)))

    await store.clear(chat_id)

    assert await store.live(chat_id) == []


async def test_a_chat_that_does_not_exist_keeps_nothing(store: PermissionRuleStore) -> None:
    chat_id = f"missing-{uuid.uuid4().hex[:10]}"

    await store.add(chat_id, _rule())
    await store.remove(chat_id, "r1")
    await store.clear(chat_id)

    assert await store.live(chat_id) == []


async def test_an_incognito_chat_keeps_nothing(store: PermissionRuleStore) -> None:
    chat_id = await _create_chat(incognito=True)

    await store.add(chat_id, _rule())

    assert await store.live(chat_id) == []
    assert not await _column(chat_id)


async def test_keeping_a_rule_is_not_chat_activity(store: PermissionRuleStore) -> None:
    """The chat list orders by ``updated_at``; bookkeeping must not float a chat to the top."""
    chat_id = await _create_chat()

    await store.add(chat_id, _rule())
    await store.remove(chat_id, "r1")
    await store.clear(chat_id)

    assert await _updated_at(chat_id) == _LONG_AGO.replace(tzinfo=None)


async def test_reading_the_rules_writes_nothing(store: PermissionRuleStore, clock: _Clock) -> None:
    chat_id = await _create_chat()
    await store.add(chat_id, _rule(ttl=10))
    clock.now = _NOW + 11
    before = await _column(chat_id)

    assert await store.live(chat_id) == []

    assert await _column(chat_id) == before


async def test_an_entry_that_does_not_read_back_whole_covers_nothing_and_goes_with_the_next_write(
    store: PermissionRuleStore,
) -> None:
    chat_id = await _create_chat()
    good = _rule("good")
    await _set_column(chat_id, [rule_to_json(good), {"id": "broken", "agent": "claude", "kind": "execute"}, "text", 7])

    assert await store.live(chat_id) == [good]

    await store.add(chat_id, _rule("next", key=_key(2), created_at=_NOW + 1))

    assert [entry["id"] for entry in await _column(chat_id) or []] == ["good", "next"]


@pytest.mark.parametrize("corrupt", [None, {"id": "r1"}, "rules", 7, []], ids=["null", "object", "text", "number", "empty"])
async def test_a_column_that_is_not_a_list_holds_no_rules(store: PermissionRuleStore, corrupt: object) -> None:
    chat_id = await _create_chat()
    await _set_column(chat_id, corrupt)

    assert await store.live(chat_id) == []
    async with get_session_factory()() as db:
        assert await ChatPermissionRuleRepository.get(db, chat_id) == []


async def test_two_rules_added_at_the_same_moment_both_land(store: PermissionRuleStore) -> None:
    chat_id = await _create_chat()

    await asyncio.gather(
        *(store.add(chat_id, _rule(f"r{index}", key=_key(index), created_at=_NOW + index)) for index in range(8))
    )

    assert sorted(rule.id for rule in await store.live(chat_id)) == sorted(f"r{index}" for index in range(8))
