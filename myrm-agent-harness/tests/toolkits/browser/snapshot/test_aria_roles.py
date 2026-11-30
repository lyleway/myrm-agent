"""Which nodes a snapshot scope hands refs to: one classification, whatever asks."""

from __future__ import annotations

import pytest

from myrm_agent_harness.toolkits.browser.snapshot.aria_roles import in_scope, is_interactive, node_category


@pytest.mark.parametrize(
    ("role", "attrs", "category"),
    [
        ("button", (), "interactive"),
        ("textbox", (), "interactive"),
        ("option", (), "interactive"),
        ("heading", (), "content"),
        ("cell", (), "content"),
        ("list", (), "structural"),
        ("generic", (), "structural"),
        # A pointer cursor makes any element clickable, whatever role the page gave it.
        ("generic", ("cursor=pointer",), "interactive"),
        ("heading", ("cursor=pointer",), "interactive"),
    ],
)
def test_node_category(role: str, attrs: tuple[str, ...], category: str) -> None:
    assert node_category(role, attrs) == category
    assert is_interactive(role, attrs) is (category == "interactive")


@pytest.mark.parametrize(
    ("scope", "interactive", "content", "structural"),
    [
        ("interactive", True, False, False),
        ("content-only", False, True, False),
        ("content", True, True, False),
        ("full", True, True, True),
        ("unheard-of", True, False, False),
    ],
)
def test_scope_admits_its_categories(scope: str, interactive: bool, content: bool, structural: bool) -> None:
    assert in_scope("button", (), scope) is interactive
    assert in_scope("heading", (), scope) is content
    assert in_scope("list", (), scope) is structural
