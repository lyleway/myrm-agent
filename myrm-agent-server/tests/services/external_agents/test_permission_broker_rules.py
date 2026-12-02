"""The chat's permission broker with standing rules: they answer before anyone is asked, and only a person's yes adds one."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import ParamSpec
from unittest.mock import patch

import pytest
from myrm_agent_harness.agent.security.types import SecurityConfig
from myrm_agent_harness.toolkits.acp.types import PermissionRequest, PermissionVerdict

from app.database.models.approval import ApprovalRecord
from app.services.approvals.external_agent_permission import RULE_GRANTED_KEY, RULE_OFFER_KEY
from app.services.approvals.registry import ApprovalRegistry
from app.services.external_agents.permission_broker import ChatPermissionBroker
from app.services.external_agents.permission_rules import ChatPermissionRules
from tests.support.permission_broker_stack import asked
from tests.support.permission_rule_requests import MemoryRuleStore, Tree, command_request, edit_request, make_tree

pytestmark = pytest.mark.usefixtures("bus")

P = ParamSpec("P")


@pytest.fixture(autouse=True)
def _home_elsewhere(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


@pytest.fixture
def tree(tmp_path: Path) -> Tree:
    return make_tree(tmp_path)


@pytest.fixture
def store() -> MemoryRuleStore:
    return MemoryRuleStore()


def _broker(tree: Tree, store: MemoryRuleStore | None) -> ChatPermissionBroker:
    rules = (
        None
        if store is None
        else ChatPermissionRules(
            chat_id="chat-1",
            workspace=str(tree.workspace),
            roots=lambda: (str(tree.workspace),),
            security=SecurityConfig,
            store=store,
        )
    )
    return ChatPermissionBroker(agent_id="agent-1", chat_id="chat-1", workspace=str(tree.workspace), ttl_seconds=30, rules=rules)


async def _ask(
    broker: ChatPermissionBroker, request: PermissionRequest
) -> tuple[asyncio.Task[PermissionVerdict], ApprovalRecord]:
    decision = asyncio.create_task(broker.decide(request))
    return decision, await asked(decision)


async def _settled(record: ApprovalRecord) -> ApprovalRecord:
    settled = await ApprovalRegistry.get_approval(record.id)
    assert settled is not None
    return settled


def _approved_when_created(create: Callable[P, Awaitable[ApprovalRecord]]) -> Callable[P, Awaitable[ApprovalRecord]]:
    """``create`` with the approval already answered (taking the rule offer) by the time its record is returned."""

    async def create_and_approve(*args: P.args, **kwargs: P.kwargs) -> ApprovalRecord:
        record = await create(*args, **kwargs)
        await ApprovalRegistry.resolve_approval(record.id, "approve", remember=True)
        return record

    return create_and_approve


async def _approve_and_remember(broker: ChatPermissionBroker, request: PermissionRequest) -> PermissionVerdict:
    decision, record = await _ask(broker, request)
    await ApprovalRegistry.resolve_approval(record.id, "approve", remember=True)
    return await asyncio.wait_for(decision, timeout=5)


async def test_a_request_a_standing_rule_covers_is_allowed_without_asking(
    tree: Tree, store: MemoryRuleStore, created: list[ApprovalRecord], caplog: pytest.LogCaptureFixture
) -> None:
    broker = _broker(tree, store)
    assert await _approve_and_remember(broker, command_request("make test")) == PermissionVerdict(allowed=True)
    asked_so_far = len(created)

    with caplog.at_level("INFO"):
        verdict = await asyncio.wait_for(broker.decide(command_request("make test")), timeout=5)

    assert verdict == PermissionVerdict(allowed=True)
    assert len(created) == asked_so_far, "a request the rule covers was asked about"
    assert "external_agent_permission_standing_allow" in caplog.text


async def test_a_codex_command_asked_again_with_another_reason_is_allowed_without_asking(
    tree: Tree, store: MemoryRuleStore, created: list[ApprovalRecord]
) -> None:
    """The shape a real Codex sends (the command as the script alone, its folder, a reason for the person's eyes)."""

    def codex(reason: str) -> PermissionRequest:
        return command_request("make test", agent="codex", tool_name="command_execution", cwd=str(tree.workspace), reason=reason)

    broker = _broker(tree, store)
    assert await _approve_and_remember(broker, codex("run the tests")) == PermissionVerdict(allowed=True)
    asked_so_far = len(created)

    verdict = await asyncio.wait_for(broker.decide(codex("the sandbox refused the first run")), timeout=5)

    assert verdict == PermissionVerdict(allowed=True)
    assert len(created) == asked_so_far, "a request the rule covers was asked about"


async def test_a_request_that_could_be_covered_offers_the_rule_on_its_card(tree: Tree, store: MemoryRuleStore) -> None:
    decision, record = await _ask(_broker(tree, store), command_request("make test"))

    assert record.payload[RULE_OFFER_KEY] == {"kind": "execute", "label": "make test", "ttl_seconds": 8 * 60 * 60}
    await ApprovalRegistry.resolve_approval(record.id, "deny")
    assert await decision == PermissionVerdict(allowed=False)
    assert store.rules == []


async def test_an_edit_offers_the_folders_it_would_be_allowed_in(tree: Tree, store: MemoryRuleStore) -> None:
    decision, record = await _ask(_broker(tree, store), edit_request(tree.path("src/app.py")))

    assert record.payload[RULE_OFFER_KEY] == {"kind": "edit", "label": str(tree.workspace), "ttl_seconds": 8 * 60 * 60}
    await ApprovalRegistry.resolve_approval(record.id, "deny")
    await decision


async def test_taking_the_offer_along_with_the_approval_adds_the_rule(tree: Tree, store: MemoryRuleStore) -> None:
    verdict = await _approve_and_remember(_broker(tree, store), command_request("make test"))

    assert verdict == PermissionVerdict(allowed=True)
    (rule,) = store.rules
    assert (rule.agent, rule.kind, rule.label) == ("claude", "execute", "make test")
    assert rule.expires_at - rule.created_at == 8 * 60 * 60


async def test_approving_without_taking_the_offer_adds_nothing(tree: Tree, store: MemoryRuleStore) -> None:
    decision, record = await _ask(_broker(tree, store), command_request("make test"))

    await ApprovalRegistry.resolve_approval(record.id, "approve")

    assert await asyncio.wait_for(decision, timeout=5) == PermissionVerdict(allowed=True)
    assert store.rules == []


async def test_taking_the_offer_while_refusing_adds_nothing(tree: Tree, store: MemoryRuleStore) -> None:
    decision, record = await _ask(_broker(tree, store), command_request("make test"))

    await ApprovalRegistry.resolve_approval(record.id, "deny", remember=True)

    assert await asyncio.wait_for(decision, timeout=5) == PermissionVerdict(allowed=False)
    assert store.rules == []


async def test_a_request_that_offered_nothing_cannot_be_granted_a_rule(tree: Tree, store: MemoryRuleStore) -> None:
    decision, record = await _ask(_broker(tree, store), command_request("ls; rm -rf build"))
    assert RULE_OFFER_KEY not in record.payload

    await ApprovalRegistry.resolve_approval(record.id, "approve", remember=True)

    assert await asyncio.wait_for(decision, timeout=5) == PermissionVerdict(allowed=True)
    assert store.rules == []
    assert RULE_GRANTED_KEY not in (await _settled(record)).payload


async def test_an_edit_of_the_decision_cannot_grant_a_rule(tree: Tree, store: MemoryRuleStore) -> None:
    decision, record = await _ask(_broker(tree, store), command_request("make test"))

    await ApprovalRegistry.resolve_approval(
        record.id, "approve", edited_payload={RULE_GRANTED_KEY: True, RULE_OFFER_KEY: {"kind": "edit", "label": "/"}}
    )

    assert await asyncio.wait_for(decision, timeout=5) == PermissionVerdict(allowed=True)
    settled = await _settled(record)
    assert RULE_GRANTED_KEY not in settled.payload
    offer = settled.payload[RULE_OFFER_KEY]
    assert isinstance(offer, dict)
    assert offer["kind"] == "execute"
    assert store.rules == []


async def test_a_request_the_card_shows_cut_is_not_offered_a_rule(tree: Tree, store: MemoryRuleStore) -> None:
    """The command is short and plain; the 3,000 characters after it are what nobody would have read."""
    decision, record = await _ask(_broker(tree, store), command_request("ls", stdin="x" * 3_000))
    assert RULE_OFFER_KEY not in record.payload

    await ApprovalRegistry.resolve_approval(record.id, "approve", remember=True)

    await asyncio.wait_for(decision, timeout=5)
    assert store.rules == []


async def test_a_rule_given_for_one_agent_does_not_cover_another(tree: Tree, store: MemoryRuleStore) -> None:
    broker = _broker(tree, store)
    await _approve_and_remember(broker, command_request("make test", agent="claude"))

    decision, record = await _ask(broker, command_request("make test", agent="codex"))

    assert record.status == "PENDING"
    await ApprovalRegistry.resolve_approval(record.id, "deny")
    await decision


async def test_an_edit_rule_covers_other_files_in_the_folder_and_nothing_a_tool_runs(tree: Tree, store: MemoryRuleStore) -> None:
    broker = _broker(tree, store)
    await _approve_and_remember(broker, edit_request(tree.path("src/app.py")))

    other = await asyncio.wait_for(broker.decide(edit_request(tree.path("src/other.py"))), timeout=5)
    assert other == PermissionVerdict(allowed=True)

    for request in (
        edit_request(tree.path(".github/workflows/ci.yml")),
        edit_request(tree.path("src/app.py"), kind="delete"),
        edit_request(tree.path("src/app.py"), kind="move"),
    ):
        decision, record = await _ask(broker, request)
        assert record.status == "PENDING", f"{request.kind} {request.paths} was allowed by a rule"
        await ApprovalRegistry.resolve_approval(record.id, "deny")
        await decision


async def test_a_turn_with_no_rules_asks_every_time_and_offers_none(tree: Tree) -> None:
    """The kanban lane's broker: nobody watches that turn, so nothing there is ever allowed ahead of time."""
    decision, record = await _ask(_broker(tree, None), command_request("make test"))

    assert RULE_OFFER_KEY not in record.payload
    await ApprovalRegistry.resolve_approval(record.id, "approve", remember=True)
    assert await asyncio.wait_for(decision, timeout=5) == PermissionVerdict(allowed=True)
    assert RULE_GRANTED_KEY not in (await _settled(record)).payload


async def test_rules_that_cannot_be_read_cost_a_question_and_not_the_turn(
    tree: Tree, store: MemoryRuleStore, caplog: pytest.LogCaptureFixture
) -> None:
    store.failing = "live"
    decision, record = await _ask(_broker(tree, store), command_request("make test"))

    await ApprovalRegistry.resolve_approval(record.id, "approve")

    assert await asyncio.wait_for(decision, timeout=5) == PermissionVerdict(allowed=True)
    assert "external_agent_permission_rules_unreadable" in caplog.text


async def test_a_rule_that_cannot_be_saved_does_not_fail_the_request_that_was_allowed(
    tree: Tree, store: MemoryRuleStore, caplog: pytest.LogCaptureFixture
) -> None:
    store.failing = "add"

    verdict = await _approve_and_remember(_broker(tree, store), command_request("make test"))

    assert verdict == PermissionVerdict(allowed=True)
    assert "external_agent_permission_rule_not_saved" in caplog.text


async def test_a_request_the_rules_layer_cannot_judge_is_asked_about(
    tree: Tree, store: MemoryRuleStore, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def broken(*args: object, **kwargs: object) -> None:
        raise ValueError("cannot judge")

    monkeypatch.setattr("app.services.external_agents.permission_rules.service.assess", broken)
    decision, record = await _ask(_broker(tree, store), command_request("make test"))

    assert RULE_OFFER_KEY not in record.payload
    await ApprovalRegistry.resolve_approval(record.id, "approve")
    assert await asyncio.wait_for(decision, timeout=5) == PermissionVerdict(allowed=True)
    assert "external_agent_permission_rule_assess_failed" in caplog.text


async def test_an_approval_decided_in_the_announcement_window_still_adds_the_rule(tree: Tree, store: MemoryRuleStore) -> None:
    decided_on_creation = _approved_when_created(ApprovalRegistry.create_approval)

    with patch.object(ApprovalRegistry, "create_approval", decided_on_creation):
        verdict = await asyncio.wait_for(_broker(tree, store).decide(command_request("make test")), timeout=5)

    assert verdict == PermissionVerdict(allowed=True)
    assert len(store.rules) == 1
