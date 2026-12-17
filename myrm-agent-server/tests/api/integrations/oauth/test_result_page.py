"""The page the OAuth provider sends the user back to: what it says, what it escapes, what it may run, and that it stays readable."""

from __future__ import annotations

import base64
import hashlib
import html
import re

import pytest

from app.api.integrations.oauth.result_page import OAuthOutcome, oauth_result_response
from tests.support.wcag_contrast import Theme, assert_readable, assert_visible

_THEMES: tuple[Theme, ...] = ("light", "dark")

# What each page says, English then Chinese: its title, then the next step. The guides name the pages by these titles
# and describe these steps, so a rewording here is a rewording there.
_COPY: dict[OAuthOutcome, tuple[str, str, str, str]] = {
    OAuthOutcome.SUCCESS: (
        "Authorization complete",
        "授权已完成",
        "You can close this tab and return to the app.",
        "可以关闭此页面，回到应用继续使用。",
    ),
    OAuthOutcome.DENIED: (
        "Authorization was not completed",
        "授权未完成",
        "Close this tab and try again from the app.",
        "请关闭此页面，回到应用重新授权。",
    ),
    OAuthOutcome.EXPIRED: (
        "This authorization has expired",
        "授权已失效",
        "Close this tab and start again from the app.",
        "请关闭此页面，回到应用重新发起授权。",
    ),
    OAuthOutcome.FAILED: (
        "Couldn't finish connecting",
        "未能完成连接",
        "Close this tab and try again from the app.",
        "请关闭此页面，回到应用重试。",
    ),
    OAuthOutcome.UNREACHABLE: (
        "Couldn't reach the service",
        "无法连接到服务",
        "Check your network, then close this tab and try again from the app.",
        "请检查网络，然后关闭此页面，回到应用重试。",
    ),
}

# What a page would have to ask the browser to load, run on an event, submit or embed: nothing the policy lets through.
_OUTSIDE_REFERENCE = re.compile(
    r"\b(?:src|href|action)\s*=|\bon[a-z]+\s*=|url\(|@import|<(?:link|img|iframe|form|object|embed)\b"
)


def _page(outcome: OAuthOutcome, detail: str | None = None) -> str:
    return bytes(oauth_result_response(outcome, detail=detail).body).decode()


def _visible_text(page: str) -> str:
    without_code = re.sub(r"<(style|script)>.*?</\1>", "", page, flags=re.DOTALL)
    return re.sub(r"<[^>]+>", " ", without_code)


def _spoken(page: str) -> str:
    """The text a reader sees, in reading order, with the spacing between elements collapsed."""
    return " ".join(_visible_text(page).split())


def _detail_markup(page: str) -> str:
    match = re.search(r'<p class="detail">(.*?)</p>', page, flags=re.DOTALL)
    assert match is not None
    return match.group(1)


def _script_hash(page: str) -> str:
    """The CSP hash source of the one script ``page`` carries, computed from the page as the browser reads it."""
    match = re.search(r"<script>(.*?)</script>", page, flags=re.DOTALL)
    assert match is not None
    return "'sha256-" + base64.b64encode(hashlib.sha256(match.group(1).encode()).digest()).decode() + "'"


def _policy(outcome: OAuthOutcome) -> dict[str, str]:
    """The Content-Security-Policy ``outcome``'s page is sent with, directive by directive."""
    header = oauth_result_response(outcome).headers["content-security-policy"]
    return dict(directive.strip().split(" ", 1) for directive in header.split(";"))


@pytest.mark.parametrize(
    ("outcome", "status"),
    [
        (OAuthOutcome.SUCCESS, 200),
        (OAuthOutcome.DENIED, 400),
        (OAuthOutcome.EXPIRED, 400),
        (OAuthOutcome.FAILED, 400),
        (OAuthOutcome.UNREACHABLE, 500),
    ],
)
def test_each_outcome_has_its_status(outcome: OAuthOutcome, status: int) -> None:
    assert oauth_result_response(outcome).status_code == status


@pytest.mark.parametrize("outcome", list(OAuthOutcome))
def test_the_page_says_it_in_english_and_chinese(outcome: OAuthOutcome) -> None:
    page = _page(outcome)
    assert '<html lang="en">' in page
    chinese = re.findall(r'<span lang="zh-Hans">([^<]+)</span>', page)
    assert len(chinese) == 2
    assert all(re.search(r"[\u4e00-\u9fff]", text) for text in chinese)


@pytest.mark.parametrize("outcome", list(OAuthOutcome))
def test_each_page_gives_its_title_then_its_next_step(outcome: OAuthOutcome) -> None:
    title_en, title_zh, step_en, step_zh = _COPY[outcome]
    page = _page(outcome)
    assert f"{title_en} {title_zh} {step_en} {step_zh}" in _spoken(page)
    assert f"<title>{title_en} · {title_zh}</title>" in page, "the tab names the outcome in both languages"


def test_the_providers_words_come_under_the_next_step() -> None:
    words = "Call 555-0100"
    spoken = _spoken(_page(OAuthOutcome.DENIED, detail=words))
    assert spoken.index(_COPY[OAuthOutcome.DENIED][3]) < spoken.index(words)


@pytest.mark.parametrize("outcome", list(OAuthOutcome))
@pytest.mark.parametrize("mechanism", ["HTTP", "token", "OAuth", "exchange", "state", "exception", "traceback"])
def test_the_copy_names_no_mechanism(outcome: OAuthOutcome, mechanism: str) -> None:
    assert mechanism.lower() not in _visible_text(_page(outcome)).lower()


@pytest.mark.parametrize("outcome", list(OAuthOutcome))
def test_the_page_is_sized_for_a_phone_and_kept_out_of_search(outcome: OAuthOutcome) -> None:
    page = _page(outcome)
    assert '<meta name="viewport" content="width=device-width,initial-scale=1"/>' in page
    assert '<meta name="robots" content="noindex, nofollow"/>' in page


def test_the_providers_words_are_shown_as_text() -> None:
    payload = '<img src=x onerror="alert(1)"> & more'
    page = _page(OAuthOutcome.DENIED, detail=payload)
    assert payload not in page
    assert f'<p class="detail">{html.escape(payload)}</p>' in page


@pytest.mark.parametrize(
    ("length", "cut"),
    [(300, False), (301, True), (12_000, True)],
    ids=["at-the-limit", "one-over", "far-over"],
)
def test_the_providers_words_stop_at_300_characters(length: int, cut: bool) -> None:
    shown = html.unescape(_detail_markup(_page(OAuthOutcome.DENIED, detail="a" * length)))
    assert len(shown) == min(length, 300)
    assert shown.endswith("…") is cut


def test_the_cut_is_made_before_escaping() -> None:
    assert _detail_markup(_page(OAuthOutcome.DENIED, detail="<" * 400)) == "&lt;" * 299 + "…"


@pytest.mark.parametrize("detail", [None, ""])
def test_no_explanation_is_drawn_without_providers_words(detail: str | None) -> None:
    assert 'class="detail"' not in _page(OAuthOutcome.DENIED, detail=detail)


@pytest.mark.parametrize("outcome", list(OAuthOutcome))
def test_only_a_completed_authorization_closes_the_tab(outcome: OAuthOutcome) -> None:
    assert ("window.close" in _page(outcome)) is (outcome is OAuthOutcome.SUCCESS)


def test_the_success_page_closes_the_tab_three_seconds_after_it_loads() -> None:
    """Long enough to read that the authorization completed; a tab closed at once would leave the user guessing."""
    match = re.search(r"window\.close\(\)\},(\d+)\)", _page(OAuthOutcome.SUCCESS))
    assert match is not None
    assert int(match.group(1)) == 3_000


@pytest.mark.parametrize("outcome", list(OAuthOutcome))
def test_no_page_is_stored_because_its_address_carries_the_authorization_code(outcome: OAuthOutcome) -> None:
    headers = oauth_result_response(outcome).headers
    assert headers["cache-control"] == "no-store"
    assert headers["x-content-type-options"] == "nosniff"


@pytest.mark.parametrize("outcome", list(OAuthOutcome))
def test_the_policy_lists_no_source_to_load_from_and_refuses_being_framed(outcome: OAuthOutcome) -> None:
    policy = _policy(outcome)
    assert policy["default-src"] == "'none'"
    assert policy["style-src"] == "'unsafe-inline'"
    assert [policy[name] for name in ("base-uri", "form-action", "frame-ancestors")] == ["'none'"] * 3
    assert set(policy) == {"default-src", "style-src", "script-src", "base-uri", "form-action", "frame-ancestors"}


@pytest.mark.parametrize("outcome", list(OAuthOutcome))
def test_the_policy_runs_the_closing_script_by_its_hash_and_nothing_else(outcome: OAuthOutcome) -> None:
    allowed = _policy(outcome)["script-src"]
    assert allowed == _script_hash(_page(OAuthOutcome.SUCCESS))
    assert ("<script" in _page(outcome)) is (outcome is OAuthOutcome.SUCCESS)


@pytest.mark.parametrize("outcome", list(OAuthOutcome))
def test_a_page_asks_for_nothing_the_policy_refuses(outcome: OAuthOutcome) -> None:
    assert _OUTSIDE_REFERENCE.search(_page(outcome)) is None


@pytest.mark.parametrize("outcome", list(OAuthOutcome))
def test_no_colour_is_set_outside_the_stylesheet(outcome: OAuthOutcome) -> None:
    markup = _page(outcome).split("</style>")[1]
    assert not re.search(r"\bstyle\s*=|\.style\.", markup)


@pytest.mark.parametrize("theme", _THEMES)
@pytest.mark.parametrize(
    ("text", "surface"),
    [("body", ".card"), ("p", ".card")],
    ids=["title", "instruction"],
)
def test_text_is_readable_on_its_surface(theme: Theme, text: str, surface: str) -> None:
    assert_readable(_page(OAuthOutcome.SUCCESS), theme, text, surface)


@pytest.mark.parametrize("theme", _THEMES)
@pytest.mark.parametrize("tone", [".ok", ".warn", ".bad"])
def test_the_status_icon_stands_out_from_the_card(theme: Theme, tone: str) -> None:
    assert_visible(_page(OAuthOutcome.SUCCESS), theme, tone, ("color",), ".card")


def test_every_icon_tone_a_page_uses_is_one_the_contrast_checks_read() -> None:
    tones = {m for outcome in OAuthOutcome for m in re.findall(r'<svg class="icon (\w+)"', _page(outcome))}
    assert tones == {"ok", "warn", "bad"}
