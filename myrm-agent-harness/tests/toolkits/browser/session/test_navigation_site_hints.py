"""What navigate appends about a site: the experience learned on it and the domain tools that match its URL."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from types import SimpleNamespace
from unittest.mock import patch

from myrm_agent_harness.toolkits.browser.session.browser_session_navigation_mixin import BrowserSessionNavigationMixin

_EXPERIENCE_STORE = "myrm_agent_harness.toolkits.web_fetch.router.get_global_site_experience_store"
_SKILL_STORE = "myrm_agent_harness.toolkits.browser.domain_skills.get_global_domain_skill_store"


def _experience(text: str | None) -> Callable[[], SimpleNamespace]:
    """An experience store that knows ``text`` about every domain (nothing when None)."""
    entry = (
        None
        if text is None
        else SimpleNamespace(
            is_empty=lambda: False,
            format_for_injection=lambda possibly_stale: f"{text} (stale={possibly_stale})",
        )
    )
    return lambda: SimpleNamespace(get=lambda domain, domain_metrics_manager: (entry, False))


def _skills(*manifests: SimpleNamespace) -> Callable[[], SimpleNamespace]:
    return lambda: SimpleNamespace(match=lambda url: list(manifests))


def _manifest(signatures: str, traps: Sequence[str] = ()) -> SimpleNamespace:
    return SimpleNamespace(tool_signatures=lambda: signatures, known_traps=list(traps))


def _hint(url: str = "https://shop.example.com/cart") -> str:
    return BrowserSessionNavigationMixin._get_site_experience_hint(url)


def test_a_url_without_a_host_has_no_hint() -> None:
    assert _hint("not-a-url") == ""


def test_what_was_learned_on_the_site_comes_first_and_is_joined_with_its_domain_tools() -> None:
    with (
        patch(_EXPERIENCE_STORE, _experience("Search box needs a click first")),
        patch(_SKILL_STORE, _skills(_manifest("search(query)", ["login wall", "rate limit"]))),
    ):
        hint = _hint()

    assert hint.split(" | ") == [
        "Search box needs a click first (stale=False)",
        "Available domain tools (use browser_manage_tool action='run_site_tool'): search(query)",
        "Known traps: login wall; rate limit",
    ]


def test_a_manifest_without_tools_or_traps_adds_nothing() -> None:
    with patch(_EXPERIENCE_STORE, _experience(None)), patch(_SKILL_STORE, _skills(_manifest(""))):
        assert _hint() == ""


def test_a_store_that_fails_costs_no_hint_of_the_other() -> None:
    def broken() -> SimpleNamespace:
        raise RuntimeError("store unavailable")

    with patch(_EXPERIENCE_STORE, broken), patch(_SKILL_STORE, _skills(_manifest("", ["login wall"]))):
        assert _hint() == "Known traps: login wall"
