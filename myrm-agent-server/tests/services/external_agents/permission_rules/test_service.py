"""ChatPermissionRules: what a chat's standing rules cover, and that every failure leans toward asking."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from myrm_agent_harness.agent.security.types import SecurityConfig
from myrm_agent_harness.toolkits.acp.types import PermissionRequest

from app.database.models.chat import Chat
from app.platform_utils import get_session_factory
from app.services.external_agents.permission_rules import (
    RULE_TTL_SECONDS,
    ChatPermissionRules,
    PermissionRule,
    PermissionRuleStore,
    RuleCandidate,
)
from tests.support.permission_rule_requests import Tree, command_request, edit_request, make_tree

_NOW = 1_800_000_000.0


class _Clock:
    def __init__(self) -> None:
        self.now = _NOW

    def __call__(self) -> float:
        return self.now


@pytest.fixture(autouse=True)
def _home_elsewhere(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


@pytest.fixture
def tree(tmp_path: Path) -> Tree:
    return make_tree(tmp_path)


@pytest.fixture
def clock() -> _Clock:
    return _Clock()


async def _chat() -> str:
    chat_id = f"rules-service-{uuid.uuid4().hex[:10]}"
    async with get_session_factory()() as db:
        db.add(Chat(id=chat_id, title="rules", updated_at=datetime(2026, 1, 1, tzinfo=UTC)))
        await db.commit()
    return chat_id


def _rules(
    chat_id: str,
    tree: Tree,
    clock: _Clock,
    *,
    folders: list[Path] | None = None,
    config: SecurityConfig | None = None,
    store: PermissionRuleStore | None = None,
) -> ChatPermissionRules:
    held = [tree.workspace] if folders is None else folders
    return ChatPermissionRules(
        chat_id=chat_id,
        workspace=str(tree.workspace),
        roots=lambda: tuple(str(folder) for folder in held),
        security=lambda: config or SecurityConfig(),
        store=store,
        clock=clock,
    )


def _candidate(rules: ChatPermissionRules, request: PermissionRequest) -> RuleCandidate:
    candidate = rules.assess(request)
    assert candidate is not None, "the request should have qualified"
    return candidate


async def test_a_command_the_person_allowed_is_allowed_again_and_nothing_else(tree: Tree, clock: _Clock) -> None:
    rules = _rules(await _chat(), tree, clock)
    await rules.remember("claude", _candidate(rules, command_request("make test")))

    assert await rules.permits("claude", _candidate(rules, command_request("make test")))
    assert not await rules.permits("claude", _candidate(rules, command_request("make lint")))
    assert not await rules.permits("codex", _candidate(rules, command_request("make test", agent="codex")))


async def test_a_command_allowed_does_not_allow_the_longer_command_that_starts_with_it(tree: Tree, clock: _Clock) -> None:
    rules = _rules(await _chat(), tree, clock)
    await rules.remember("claude", _candidate(rules, command_request("git log --oneline")))

    assert not await rules.permits("claude", _candidate(rules, command_request("git log --oneline --output=notes.txt")))
    assert not await rules.permits("claude", _candidate(rules, command_request("git log")))


async def test_a_request_that_differs_only_after_what_a_card_shows_is_another_request(tree: Tree, clock: _Clock) -> None:
    """The rule is judged on the raw request: the tail past the 2,000 characters a card cuts is part of it."""
    rules = _rules(await _chat(), tree, clock)
    await rules.remember("claude", _candidate(rules, command_request("ls", stdin="x" * 3_000 + "A")))

    assert await rules.permits("claude", _candidate(rules, command_request("ls", stdin="x" * 3_000 + "A")))
    assert not await rules.permits("claude", _candidate(rules, command_request("ls", stdin="x" * 3_000 + "B")))


async def test_a_command_allowed_in_one_workspace_is_not_allowed_in_another(tree: Tree, clock: _Clock, tmp_path: Path) -> None:
    chat_id = await _chat()
    here = _rules(chat_id, tree, clock)
    await here.remember("claude", _candidate(here, command_request("make test")))
    elsewhere_tree = make_tree(tmp_path / "other")
    elsewhere = _rules(chat_id, elsewhere_tree, clock)

    assert not await elsewhere.permits("claude", _candidate(elsewhere, command_request("make test")))


async def test_the_rule_is_kept_as_the_person_was_told_of_it(tree: Tree, clock: _Clock) -> None:
    chat_id = await _chat()
    rules = _rules(chat_id, tree, clock)

    await rules.remember("claude", _candidate(rules, command_request("make test")))

    (rule,) = await PermissionRuleStore(clock).live(chat_id)
    assert (rule.agent, rule.kind, rule.label) == ("claude", "execute", "make test")
    assert (rule.created_at, rule.expires_at) == (_NOW, _NOW + RULE_TTL_SECONDS)


async def test_a_rule_covers_nothing_once_it_has_lapsed(tree: Tree, clock: _Clock) -> None:
    rules = _rules(await _chat(), tree, clock)
    candidate = _candidate(rules, command_request("make test"))
    await rules.remember("claude", candidate)

    clock.now = _NOW + RULE_TTL_SECONDS - 1
    assert await rules.permits("claude", candidate)
    clock.now = _NOW + RULE_TTL_SECONDS
    assert not await rules.permits("claude", candidate)


async def test_an_edit_rule_covers_other_files_in_its_folder_and_no_other_folder(tree: Tree, clock: _Clock) -> None:
    folders = [tree.workspace, tree.outside]
    config = SecurityConfig.workspace(allowed_roots=tuple(str(folder) for folder in folders))
    rules = _rules(await _chat(), tree, clock, folders=folders, config=config)
    await rules.remember("claude", _candidate(rules, edit_request(tree.path("src/app.py"))))

    assert await rules.permits("claude", _candidate(rules, edit_request(tree.path("src/new.py"))))
    assert not await rules.permits("claude", _candidate(rules, edit_request(str(tree.outside / "notes.txt"))))
    assert not await rules.permits("codex", _candidate(rules, edit_request(tree.path("src/new.py"), agent="codex")))


async def test_a_rule_for_two_files_in_different_folders_is_not_given_by_allowing_one(tree: Tree, clock: _Clock) -> None:
    folders = [tree.workspace, tree.outside]
    config = SecurityConfig.workspace(allowed_roots=tuple(str(folder) for folder in folders))
    rules = _rules(await _chat(), tree, clock, folders=folders, config=config)
    await rules.remember("claude", _candidate(rules, edit_request(tree.path("src/app.py"))))

    both = _candidate(rules, edit_request(tree.path("src/app.py"), str(tree.outside / "notes.txt")))

    assert not await rules.permits("claude", both)


async def test_a_folder_the_person_took_back_is_not_brought_back_by_the_rule_that_named_it(tree: Tree, clock: _Clock) -> None:
    held = [tree.workspace, tree.outside]
    config = SecurityConfig.workspace(allowed_roots=tuple(str(folder) for folder in held))
    rules = _rules(await _chat(), tree, clock, folders=held, config=config)
    request = edit_request(str(tree.outside / "notes.txt"))
    await rules.remember("claude", _candidate(rules, request))
    assert await rules.permits("claude", _candidate(rules, request))

    held.remove(tree.outside)

    assert rules.assess(request) is None


async def test_the_rules_of_one_chat_do_not_cover_another(tree: Tree, clock: _Clock) -> None:
    mine = _rules(await _chat(), tree, clock)
    theirs = _rules(await _chat(), tree, clock)
    candidate = _candidate(mine, command_request("make test"))

    await mine.remember("claude", candidate)

    assert await mine.permits("claude", candidate)
    assert not await theirs.permits("claude", candidate)


class _BrokenStore(PermissionRuleStore):
    async def live(self, chat_id: str) -> list[PermissionRule]:
        raise RuntimeError("database is locked")

    async def add(self, chat_id: str, rule: PermissionRule) -> None:
        raise RuntimeError("database is locked")


async def test_a_store_that_cannot_be_read_permits_nothing(tree: Tree, clock: _Clock, caplog: pytest.LogCaptureFixture) -> None:
    rules = _rules("chat-1", tree, clock, store=_BrokenStore())

    assert not await rules.permits("claude", _candidate(rules, command_request("make test")))
    assert "external_agent_permission_rules_unreadable" in caplog.text


async def test_a_rule_that_cannot_be_saved_is_lost_without_failing_anything(
    tree: Tree, clock: _Clock, caplog: pytest.LogCaptureFixture
) -> None:
    rules = _rules("chat-1", tree, clock, store=_BrokenStore())

    await rules.remember("claude", _candidate(rules, command_request("make test")))

    assert "external_agent_permission_rule_not_saved" in caplog.text


async def test_a_chat_that_does_not_exist_keeps_no_rule(tree: Tree, clock: _Clock) -> None:
    rules = _rules(f"missing-{uuid.uuid4().hex[:8]}", tree, clock)
    candidate = _candidate(rules, command_request("make test"))

    await rules.remember("claude", candidate)

    assert not await rules.permits("claude", candidate)
