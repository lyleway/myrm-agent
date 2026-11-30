"""The standing rules of a chat reach the broker of its delegated turns, judged by the folders the chat holds right now."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from myrm_agent_harness.agent.security.types import AccessRoot, SecurityConfig
from myrm_agent_harness.core.context_vars import access_grants_var, session_access_roots_var

from app.ai_agents.general_agent.external_agents import ExternalAgentsMixin
from app.services.external_agents.permission_broker import ChatPermissionBroker
from app.services.external_agents.permission_rules import ChatPermissionRules
from tests.support.permission_rule_requests import Tree, edit_request, make_tree


@pytest.fixture(autouse=True)
def _home_elsewhere(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


@pytest.fixture
def tree(tmp_path: Path) -> Tree:
    return make_tree(tmp_path)


def _agent(
    tree: Tree,
    *,
    chat_id: str | None = "chat-1",
    incognito: bool | None = False,
    security: Callable[[], SecurityConfig] | None = SecurityConfig,
) -> ExternalAgentsMixin:
    """An agent as the tests of the mixin build it: only the attributes the broker reads."""
    mixin = ExternalAgentsMixin.__new__(ExternalAgentsMixin)
    mixin.chat_id = chat_id
    mixin.agent_id = "agent-1"
    mixin.declared_allowed_roots = (str(tree.workspace),)
    if incognito is not None:
        mixin.incognito_mode = incognito  # type: ignore[attr-defined]
    if security is not None:
        mixin._merged_security_config = security  # type: ignore[method-assign]
    return mixin


@contextmanager
def chat_holding(*folders: Path) -> Iterator[None]:
    """The grants a chat holds when a turn starts, as the server seeds them before a run."""
    roots = tuple(AccessRoot(path=str(folder), writable=True, source="persisted") for folder in folders)
    grants_token = access_grants_var.set(None)
    roots_token = session_access_roots_var.set(roots)
    try:
        yield
    finally:
        session_access_roots_var.reset(roots_token)
        access_grants_var.reset(grants_token)


def _rules_of(agent: ExternalAgentsMixin) -> ChatPermissionRules | None:
    broker = agent._permission_broker()
    assert isinstance(broker, ChatPermissionBroker)
    return broker.rules


def test_a_chat_with_its_security_configuration_has_rules(tree: Tree) -> None:
    assert isinstance(_rules_of(_agent(tree)), ChatPermissionRules)


@pytest.mark.parametrize("chat_id", [None, ""], ids=["no chat", "empty"])
def test_a_run_with_no_chat_to_keep_rules_on_has_none(tree: Tree, chat_id: str | None) -> None:
    assert _rules_of(_agent(tree, chat_id=chat_id)) is None


def test_an_incognito_chat_has_no_rules_because_it_keeps_nothing(tree: Tree) -> None:
    assert _rules_of(_agent(tree, incognito=True)) is None


def test_an_agent_that_has_no_security_configuration_to_judge_by_has_no_rules(tree: Tree) -> None:
    assert _rules_of(_agent(tree, security=None)) is None


def test_an_agent_without_the_incognito_flag_is_a_chat_that_keeps_things(tree: Tree) -> None:
    assert _rules_of(_agent(tree, incognito=None)) is not None


def test_the_folders_the_chat_holds_when_a_request_comes_are_the_folders_a_rule_can_cover(tree: Tree) -> None:
    rules = _rules_of(_agent(tree))
    assert rules is not None
    request = edit_request(tree.outside / "notes.txt")

    assert rules.assess(request) is None, "a folder nobody granted"
    with chat_holding(tree.outside):
        candidate = rules.assess(request)
        assert candidate is not None
        assert candidate.roots == (str(tree.outside),)
    assert rules.assess(request) is None, "the person took the folder back"


def test_the_workspace_of_the_chat_is_always_one_of_the_folders(tree: Tree) -> None:
    rules = _rules_of(_agent(tree))
    assert rules is not None

    candidate = rules.assess(edit_request(tree.path("src/app.py")))

    assert candidate is not None
    assert candidate.roots == (str(tree.workspace),)
