"""The standing permission rules of a chat over REST: listed for the person to see, and taken back one at a time or all at once."""

from __future__ import annotations

import hashlib
import time
import uuid
from datetime import UTC, datetime

import httpx
import pytest

from app.database.models.chat import Chat
from app.platform_utils import get_session_factory
from app.services.external_agents.permission_rules import PermissionRule, PermissionRuleStore

_BASE = "/api/v1/external-agents/permission-rules"
_REMOTE = {"x-test-zone": "remote_exposed"}


async def _chat() -> str:
    chat_id = f"rules-api-{uuid.uuid4().hex[:10]}"
    async with get_session_factory()() as db:
        db.add(Chat(id=chat_id, title="rules", updated_at=datetime(2026, 1, 1, tzinfo=UTC)))
        await db.commit()
    return chat_id


def _rule(label: str, *, age: float = 0, lasts: float = 3_600) -> PermissionRule:
    """An allow of the command ``label``, given ``age`` seconds ago for ``lasts`` seconds."""
    given = time.time() - age
    return PermissionRule(
        id=uuid.uuid4().hex,
        agent="claude",
        kind="execute",
        label=label,
        created_at=given,
        expires_at=given + lasts,
        key=hashlib.sha256(label.encode()).hexdigest(),
    )


async def _given(chat_id: str, *rules: PermissionRule) -> None:
    store = PermissionRuleStore()
    for rule in rules:
        await store.add(chat_id, rule)


def _labels(response: httpx.Response) -> list[str]:
    assert response.status_code == 200
    return [rule["label"] for rule in response.json()["rules"]]


async def test_the_rules_standing_are_listed_oldest_first_as_the_person_was_told_of_them(client: httpx.AsyncClient) -> None:
    chat_id = await _chat()
    older, newer = _rule("make test", age=120), _rule("make lint", age=60)
    await _given(chat_id, newer, older)

    response = await client.get(_BASE, params={"chat_id": chat_id})

    assert response.status_code == 200
    assert response.json() == {
        "rules": [
            {
                "id": rule.id,
                "agent": "claude",
                "kind": "execute",
                "label": rule.label,
                "created_at": rule.created_at,
                "expires_at": rule.expires_at,
            }
            for rule in (older, newer)
        ]
    }


async def test_a_rule_that_has_lapsed_is_not_listed(client: httpx.AsyncClient) -> None:
    chat_id = await _chat()
    await _given(chat_id, _rule("make test", age=7_200, lasts=3_600), _rule("make lint"))

    assert _labels(await client.get(_BASE, params={"chat_id": chat_id})) == ["make lint"]


async def test_a_chat_with_no_rules_and_a_chat_that_does_not_exist_both_list_none(client: httpx.AsyncClient) -> None:
    assert _labels(await client.get(_BASE, params={"chat_id": await _chat()})) == []
    assert _labels(await client.get(_BASE, params={"chat_id": "no-such-chat"})) == []


async def test_the_rules_of_one_chat_are_not_listed_under_another(client: httpx.AsyncClient) -> None:
    mine, theirs = await _chat(), await _chat()
    await _given(mine, _rule("make test"))

    assert _labels(await client.get(_BASE, params={"chat_id": theirs})) == []


async def test_taking_one_rule_back_leaves_the_others_and_answers_what_remains(client: httpx.AsyncClient) -> None:
    chat_id = await _chat()
    kept, taken = _rule("make test", age=60), _rule("make lint")
    await _given(chat_id, kept, taken)

    response = await client.delete(f"{_BASE}/{taken.id}", params={"chat_id": chat_id})

    assert _labels(response) == ["make test"]
    assert _labels(await client.get(_BASE, params={"chat_id": chat_id})) == ["make test"]


async def test_taking_a_rule_back_twice_or_one_that_never_was_changes_nothing(client: httpx.AsyncClient) -> None:
    chat_id = await _chat()
    rule = _rule("make test")
    await _given(chat_id, rule)

    await client.delete(f"{_BASE}/{rule.id}", params={"chat_id": chat_id})

    assert _labels(await client.delete(f"{_BASE}/{rule.id}", params={"chat_id": chat_id})) == []
    assert _labels(await client.delete(f"{_BASE}/no-such-rule", params={"chat_id": chat_id})) == []


async def test_a_rule_cannot_be_taken_back_through_another_chat(client: httpx.AsyncClient) -> None:
    mine, theirs = await _chat(), await _chat()
    rule = _rule("make test")
    await _given(mine, rule)

    await client.delete(f"{_BASE}/{rule.id}", params={"chat_id": theirs})

    assert _labels(await client.get(_BASE, params={"chat_id": mine})) == ["make test"]


async def test_every_rule_of_the_chat_is_taken_back_at_once_and_only_of_that_chat(client: httpx.AsyncClient) -> None:
    mine, theirs = await _chat(), await _chat()
    await _given(mine, _rule("make test", age=60), _rule("make lint"))
    await _given(theirs, _rule("make build"))

    assert _labels(await client.delete(_BASE, params={"chat_id": mine})) == []
    assert _labels(await client.delete(_BASE, params={"chat_id": mine})) == []
    assert _labels(await client.get(_BASE, params={"chat_id": theirs})) == ["make build"]


async def test_taking_rules_back_only_tightens_so_a_remote_connection_may_do_it(client: httpx.AsyncClient) -> None:
    chat_id = await _chat()
    await _given(chat_id, _rule("make test"))

    assert _labels(await client.delete(_BASE, params={"chat_id": chat_id}, headers=_REMOTE)) == []


@pytest.mark.parametrize("params", [{}, {"chat_id": ""}], ids=["no chat", "empty chat"])
async def test_a_request_that_names_no_chat_is_refused(client: httpx.AsyncClient, params: dict[str, str]) -> None:
    for send in (
        client.get(_BASE, params=params),
        client.delete(_BASE, params=params),
        client.delete(f"{_BASE}/x", params=params),
    ):
        assert (await send).status_code == 422
