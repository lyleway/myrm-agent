"""Taking a rule's offer over REST: only a connection the person's own machine vouches for may give a standing allow."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient, Response
from myrm_agent_harness.agent.security.types import SecurityConfig
from myrm_agent_harness.toolkits.acp.types import PermissionVerdict

from app.api.approvals.rule_offer import takes_rule_offer
from app.core.utils.errors import StandardHTTPException
from app.database.models.approval import ApprovalRecord
from app.services.approvals.external_agent_permission import ACTION_TYPE, RULE_GRANTED_KEY, RULE_OFFER_KEY
from app.services.external_agents.permission_broker import ChatPermissionBroker
from app.services.external_agents.permission_rules import ChatPermissionRules
from tests.support.minimal_app import build_minimal_app
from tests.support.permission_broker_stack import asked
from tests.support.permission_rule_requests import MemoryRuleStore, command_request
from tests.support.session_worktree_api import ZoneMiddleware, reason_of

_LOCAL = {"x-test-zone": "local_trusted"}
_REMOTE = {"x-test-zone": "remote_exposed"}
_NO_ZONE = {"x-test-zone": "unknown"}


@pytest.fixture
def app() -> FastAPI:
    app = build_minimal_app("approvals")
    app.add_middleware(ZoneMiddleware)
    return app


@pytest.fixture
def bus() -> Iterator[MagicMock]:
    bus = MagicMock()
    with patch("app.services.approvals.registry.get_event_bus", return_value=bus):
        yield bus


@pytest.fixture(autouse=True)
def _home_elsewhere(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


@pytest.fixture
def store() -> MemoryRuleStore:
    return MemoryRuleStore()


async def _ask_with_offer(tmp_path: Path, store: MemoryRuleStore) -> tuple[asyncio.Task[PermissionVerdict], ApprovalRecord]:
    """A turn waiting on a person's answer, its card offering a standing allow of the command."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    rules = ChatPermissionRules(
        chat_id="chat-door",
        workspace=str(workspace),
        roots=lambda: (str(workspace),),
        security=SecurityConfig,
        store=store,
    )
    broker = ChatPermissionBroker(agent_id="agent-1", chat_id="chat-door", workspace=str(workspace), ttl_seconds=30, rules=rules)
    decision = asyncio.create_task(broker.decide(command_request("make test")))
    record = await asked(decision)
    assert RULE_OFFER_KEY in record.payload, "the card should carry the offer"
    return decision, record


async def _resolve(app: FastAPI, record: ApprovalRecord, body: dict[str, object], headers: dict[str, str]) -> Response:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        return await client.post(f"/api/v1/approvals/{record.id}/resolve", json=body, headers=headers)


@pytest.mark.usefixtures("bus")
class TestTakingTheOffer:
    async def test_a_connection_from_the_persons_own_machine_gives_the_standing_allow(
        self, app: FastAPI, tmp_path: Path, store: MemoryRuleStore
    ) -> None:
        decision, record = await _ask_with_offer(tmp_path, store)

        response = await _resolve(app, record, {"decision": "approve", "allow_always": True}, _LOCAL)

        assert response.status_code == 200
        assert (await asyncio.wait_for(decision, timeout=5)).allowed
        assert [(rule.kind, rule.label) for rule in store.rules] == [("execute", "make test")]

    @pytest.mark.parametrize("headers", [_REMOTE, _NO_ZONE], ids=["remote connection", "connection of unknown origin"])
    async def test_any_other_connection_is_refused_and_the_request_stays_open(
        self, app: FastAPI, tmp_path: Path, store: MemoryRuleStore, headers: dict[str, str]
    ) -> None:
        decision, record = await _ask_with_offer(tmp_path, store)

        response = await _resolve(app, record, {"decision": "approve", "allow_always": True}, headers)

        assert response.status_code == 409
        assert reason_of(response.json()) == "remote"
        assert not decision.done(), "a refused offer must not decide the request"
        assert store.rules == []

        answered = await _resolve(app, record, {"decision": "approve"}, headers)
        assert answered.status_code == 200
        assert (await asyncio.wait_for(decision, timeout=5)).allowed
        assert store.rules == [], "approving once from there never leaves a rule behind"

    async def test_a_plain_approval_from_a_remote_connection_is_not_affected(
        self, app: FastAPI, tmp_path: Path, store: MemoryRuleStore
    ) -> None:
        decision, record = await _ask_with_offer(tmp_path, store)

        response = await _resolve(app, record, {"decision": "approve", "allow_always": False}, _REMOTE)

        assert response.status_code == 200
        assert (await asyncio.wait_for(decision, timeout=5)).allowed
        assert store.rules == []

    async def test_a_refusal_never_leaves_a_rule_whoever_sends_it(
        self, app: FastAPI, tmp_path: Path, store: MemoryRuleStore
    ) -> None:
        decision, record = await _ask_with_offer(tmp_path, store)

        response = await _resolve(app, record, {"decision": "deny", "allow_always": True}, _LOCAL)

        assert response.status_code == 200
        assert not (await asyncio.wait_for(decision, timeout=5)).allowed
        assert store.rules == []

    async def test_an_edited_decision_cannot_say_the_rule_was_granted(
        self, app: FastAPI, tmp_path: Path, store: MemoryRuleStore
    ) -> None:
        decision, record = await _ask_with_offer(tmp_path, store)

        response = await _resolve(
            app,
            record,
            {"decision": "approve", "edited_payload": {RULE_GRANTED_KEY: True, RULE_OFFER_KEY: {"kind": "execute"}}},
            _LOCAL,
        )

        assert response.status_code == 200
        assert (await asyncio.wait_for(decision, timeout=5)).allowed
        assert store.rules == []


def _request(zone: str | None) -> Request:
    return Request({"type": "http", "headers": [], "state": {} if zone is None else {"trust_zone": zone}})


def _record(action_type: str) -> ApprovalRecord:
    return ApprovalRecord(action_type=action_type, payload={RULE_OFFER_KEY: {"kind": "execute"}})


def test_only_taking_the_offer_of_an_agents_permission_request_is_judged_by_where_it_came_from() -> None:
    """One test for the table: each case would otherwise pay the database fixture of this directory."""
    remote = _request("remote_exposed")

    assert not takes_rule_offer(remote, _record("tool_call"), decision="approve", allow_always=True)
    assert not takes_rule_offer(remote, _record(ACTION_TYPE), decision="approve", allow_always=False)
    assert not takes_rule_offer(remote, _record(ACTION_TYPE), decision="deny", allow_always=True)


def test_a_standing_allow_is_given_over_the_persons_own_machine_and_refused_over_any_other_connection() -> None:
    assert takes_rule_offer(_request("local_trusted"), _record(ACTION_TYPE), decision="approve", allow_always=True)

    for zone in ("remote_exposed", "no_such_zone", None):
        with pytest.raises(StandardHTTPException) as refused:
            takes_rule_offer(_request(zone), _record(ACTION_TYPE), decision="approve", allow_always=True)
        assert refused.value.status_code == 409, zone
