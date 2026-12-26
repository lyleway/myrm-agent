"""What navigate appends about a site: the domain tools and known traps of the domain skills that match its URL."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from types import SimpleNamespace
from unittest.mock import patch

from myrm_agent_harness.toolkits.browser.session.browser_session_navigation_mixin import BrowserSessionNavigationMixin

_SKILL_STORE = "myrm_agent_harness.toolkits.browser.domain_skills.get_global_domain_skill_store"


def _skills(*manifests: SimpleNamespace) -> Callable[[], SimpleNamespace]:
    return lambda: SimpleNamespace(match=lambda url: list(manifests))


def _manifest(signatures: str, traps: Sequence[str] = ()) -> SimpleNamespace:
    return SimpleNamespace(tool_signatures=lambda: signatures, known_traps=list(traps))


def _hint(url: str = "https://shop.example.com/cart") -> str:
    return BrowserSessionNavigationMixin._get_domain_skill_hint(url)


def test_a_url_without_a_host_has_no_hint() -> None:
    assert _hint("not-a-url") == ""


def test_the_domain_tools_and_known_traps_of_the_matching_skill_are_joined() -> None:
    with patch(_SKILL_STORE, _skills(_manifest("search(query)", ["login wall", "rate limit"]))):
        hint = _hint()

    assert hint.split(" | ") == [
        "Available domain tools (use browser_manage_tool action='run_site_tool'): search(query)",
        "Known traps: login wall; rate limit",
    ]


def test_a_manifest_without_tools_or_traps_adds_nothing() -> None:
    with patch(_SKILL_STORE, _skills(_manifest(""))):
        assert _hint() == ""


def test_a_store_that_fails_yields_no_hint() -> None:
    def broken() -> SimpleNamespace:
        raise RuntimeError("store unavailable")

    with patch(_SKILL_STORE, broken):
        assert _hint() == ""
