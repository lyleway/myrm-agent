"""Failure disclosure: every failure the engine can remember is told to the model, so none is left silent.

A kind in ``FailureKind`` reaches the model through two tables of the delivery plan: the label beside each failed URL
and the guidance that follows the pages. Both are checked against ``FailureKind`` itself, in both directions, so a kind
added to the engine fails here until its disclosure is decided, and an entry that names no kind is caught as well.
"""

from __future__ import annotations

import re
from typing import Literal, get_args, get_origin

import pytest

from myrm_agent_harness.toolkits.web_fetch import FetchEngine, web_fetch_tools
from myrm_agent_harness.toolkits.web_fetch.engine.types import FailureKind
from myrm_agent_harness.toolkits.web_fetch.processing.full_content_delivery import (
    _FAILURE_GUIDANCE,
    _FAILURE_KIND_LABELS,
    FetchedPage,
    all_failed_content,
    plan_full_content,
)
from myrm_agent_harness.toolkits.web_fetch.web_fetch_agent_tools import _fetch_full_content
from tests.toolkits.browser._redirect_servers import page, redirect, serve

# A server error has no advice of its own: the default advice of an all-failed result already fits it.
_WITHOUT_GUIDANCE = frozenset({"error_page"})
_URL = "https://members.example/report"
_GUIDED_KINDS = [kind for kind, _ in _FAILURE_GUIDANCE]


def _kinds(failure_kind: object) -> set[str]:
    """The names a ``Literal``, or a union of literals, allows."""
    if get_origin(failure_kind) is Literal:
        return set(get_args(failure_kind))
    return {kind for member in get_args(failure_kind) for kind in _kinds(member)}


def test_every_failure_kind_has_a_label() -> None:
    assert _kinds(FailureKind) <= set(_FAILURE_KIND_LABELS)


def test_every_failure_kind_that_asks_for_a_different_action_has_guidance() -> None:
    assert _kinds(FailureKind) - _WITHOUT_GUIDANCE <= set(_GUIDED_KINDS)


def test_no_label_or_guidance_names_a_kind_the_engine_cannot_record() -> None:
    kinds = _kinds(FailureKind)

    assert set(_FAILURE_KIND_LABELS) <= kinds
    assert set(_GUIDED_KINDS) <= kinds


@pytest.mark.parametrize("kind", _GUIDED_KINDS)
def test_a_delivery_with_pages_and_an_all_failed_result_tell_a_kind_alike(kind: str) -> None:
    reasons = {_URL: (kind, "a reason that is never shown")}
    guidance = dict(_FAILURE_GUIDANCE)[kind]
    label = f"({_FAILURE_KIND_LABELS[kind]})"

    with_pages = plan_full_content(
        [FetchedPage(url="https://ok.example/a", title="OK", body="text")], [_URL], failure_reasons=reasons
    )
    all_failed = all_failed_content([_URL], failure_reasons=reasons)

    assert guidance in with_pages.failure_notice
    assert guidance in all_failed
    assert label in with_pages.visible_text
    assert label in all_failed


def test_a_sign_in_wall_is_left_to_the_user_without_naming_a_tool() -> None:
    reason = "Redirected to a sign-in page (/login)"

    text = all_failed_content([_URL], failure_reasons={_URL: ("needs_login", reason)})

    assert "(sign-in required)" in text
    assert "tell the user which pages need sign-in" in text
    assert "Do NOT retry" in text
    assert reason not in text
    assert not {"browser", "curl", "terminal"} & set(re.findall(r"[a-z]+", text.lower()))


async def test_a_sign_in_wall_reaches_the_model_through_the_fetch_tool() -> None:
    """A real redirect to ``/login``, read by the tool itself: the model gets the label and the guidance."""
    with serve({"/members": redirect("/login"), "/login": page("Sign in to continue")}) as site:
        url = site.url("/members")
        result = await _fetch_full_content([url], allow_private_networks=True)

    content = str(result["content"])
    assert f"- {url} (sign-in required)" in content
    assert dict(_FAILURE_GUIDANCE)["needs_login"] in content
    assert "Sign in to continue" not in content


async def test_a_sign_in_wall_read_again_through_the_shared_engine_is_named_alike_and_not_visited_twice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every call shares the default engine, which remembers a wall for a while: a model that ignores the advice not to
    retry gets the same label and guidance, and the site is not asked a second time."""
    engine = FetchEngine(allow_private_networks=True)
    monkeypatch.setattr(web_fetch_tools, "crawl_many", engine.crawl_many)
    monkeypatch.setattr(web_fetch_tools, "get_failure_reason", engine.get_failure_reason)
    try:
        with serve({"/members": redirect("/login"), "/login": page("Sign in to continue")}) as site:
            url = site.url("/members")
            first, second = await _fetch_full_content([url]), await _fetch_full_content([url])
            visits = site.paths()
    finally:
        await engine.shutdown()

    for result in (first, second):
        content = str(result["content"])
        assert f"- {url} (sign-in required)" in content
        assert dict(_FAILURE_GUIDANCE)["needs_login"] in content
        assert "Sign in to continue" not in content
    assert visits == ["/members", "/login"]
