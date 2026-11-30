"""A rule is offered only for what the person was shown whole: the card cuts, masks and escapes, and a rule must not agree to the rest."""

from __future__ import annotations

from pathlib import Path

import pytest
from myrm_agent_harness.agent.security.types import SecurityConfig
from myrm_agent_harness.toolkits.acp.types import PermissionRequest

from app.services.external_agents.permission_broker import permission_payload
from app.services.external_agents.permission_rules.candidate import assess, shown_whole
from tests.support.fake_secrets import github_token
from tests.support.permission_rule_requests import Tree, command_request, edit_request, make_tree


@pytest.fixture(autouse=True)
def _home_elsewhere(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


@pytest.fixture
def tree(tmp_path: Path) -> Tree:
    return make_tree(tmp_path)


def _shown_whole(request: PermissionRequest, tree: Tree) -> bool:
    candidate = assess(request, workspace=str(tree.workspace), roots=(str(tree.workspace),), security=SecurityConfig)
    assert candidate is not None, "the request should have qualified"
    return shown_whole(candidate, request, permission_payload(request, str(tree.workspace)))


def test_a_command_the_card_shows_in_full_is_shown_whole(tree: Tree) -> None:
    assert _shown_whole(command_request("make test", timeout=5000, description="Run the tests"), tree)


def test_a_field_beyond_what_a_card_shows_is_not_shown_whole(tree: Tree) -> None:
    """The command is short, so it qualifies; the 3,000 characters after it never reach the person."""
    assert not _shown_whole(command_request("ls", stdin="x" * 3_000), tree)


def test_a_secret_the_card_masks_is_not_shown_whole(tree: Tree) -> None:
    token = github_token("a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8")

    assert not _shown_whole(command_request("make deploy", env={"GITHUB_TOKEN": token}), tree)


def test_a_character_the_card_escapes_is_not_shown_whole(tree: Tree) -> None:
    assert not _shown_whole(command_request("make test", note="a\u200bb"), tree)


def test_a_path_beyond_the_twentieth_is_not_shown_whole(tree: Tree) -> None:
    many = tuple(tree.path(f"src/m{index}.py") for index in range(21))

    assert _shown_whole(command_request("make test", paths=many[:20]), tree)
    assert not _shown_whole(command_request("make test", paths=many), tree)


def test_a_path_the_card_cuts_is_not_shown_whole(tree: Tree) -> None:
    assert not _shown_whole(command_request("make test", paths=(tree.path("a" * 600),)), tree)


def test_the_files_of_an_edit_the_card_lists_in_full_are_shown_whole_whatever_else_it_cuts(tree: Tree) -> None:
    path = tree.path("src/app.py")
    request = edit_request(path, input={"file_path": path, "content": "c" * 50_000})

    assert _shown_whole(request, tree)


def test_a_file_name_the_card_escapes_is_not_shown_whole(tree: Tree) -> None:
    assert not _shown_whole(edit_request(tree.path("src/na\u200bme.py")), tree)
