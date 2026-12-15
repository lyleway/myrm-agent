"""A bot-verification page that answers HTTP 200 or 202 is blocked, not delivered as the page's content.

"Client Challenge", "Checking your browser" and "Verifying your browser" pages and the Anubis proof-of-work gate
come back as ordinary successes, so no status rule sees them, and their title keeps them out of the untitled-shell
rule. The first three are recognised by a title that names the check over almost no text: a real page, however
short, says more, and a page that merely starts with similar words is not one. Anubis is recognised by the element
that carries its challenge, whatever the text around it.
"""

from __future__ import annotations

from typing import cast
from unittest.mock import MagicMock

import pytest

from myrm_agent_harness.toolkits.web_fetch.engine import FetchEngine
from myrm_agent_harness.toolkits.web_fetch.escalation.context import bind_web_fetch_escalation_context
from myrm_agent_harness.toolkits.web_fetch.escalation.protocols import EscalationFetchResult
from myrm_agent_harness.toolkits.web_fetch.processing.antibot_detector import classify_block, is_blocked
from tests.toolkits.web_fetch._degradation_support import (
    StubProvider,
    http_result,
    make_document,
    stub_fetchers,
)

URL = "http://example.com/page"
NOTICE = "A required part of this site could not load. Enable JavaScript and reload the page to continue."
THIN_REAL_TEXT = "This domain is for use in illustrative examples in documents."
INTERSTITIAL_PREFIX = "Verification interstitial"
ANUBIS_REASON = "Anubis proof-of-work challenge"


def _page(title: str, text: str = NOTICE) -> str:
    return (
        f"<!DOCTYPE html><html><head><title>{title}</title></head>"
        f"<body><script>loadChallenge()</script><p>{text}</p></body></html>"
    )


def _anubis_page(id_attribute: str = 'id="anubis_challenge"') -> str:
    explanation = "This site asks every visitor to complete a short proof-of-work check against automated scraping. "
    return (
        "<!doctype html><html lang='en'><head><title>Making sure you&#39;re not a bot!</title>"
        f'<script {id_attribute} type="application/json">{{"challenge":{{"id":"abc","difficulty":2}}}}</script>'
        f"</head><body><main><h1>Making sure you&#39;re not a bot!</h1><p>{explanation * 15}</p></main></body></html>"
    )


@pytest.mark.parametrize("status", [200, 202])
@pytest.mark.parametrize(
    ("title", "phrase"),
    [
        ("Client Challenge", "client challenge"),
        ("Checking your browser - reCAPTCHA", "checking your browser"),
        ("Verifying your browser | OpenReview", "verifying your browser"),
        ("Client Challenge | JSTOR", "client challenge"),
        ("Checking your browser: please wait", "checking your browser"),
        ("Verifying your browser \u2014 Example", "verifying your browser"),
        ("CLIENT CHALLENGE", "client challenge"),
        ("\n    Client Challenge\n  ", "client challenge"),
        ("Client&nbsp;Challenge", "client challenge"),
        ("Client\u00a0Challenge", "client challenge"),
    ],
)
def test_a_page_titled_like_a_browser_check_is_blocked(title: str, phrase: str, status: int) -> None:
    html = _page(title)

    assert classify_block(status, html) == (
        "blocked",
        f"{INTERSTITIAL_PREFIX} ({phrase}, HTTP {status}, {len(html)} bytes)",
    )


@pytest.mark.parametrize(
    "title",
    ["Verifying your browser extension", "Checking your browser history in Chrome", "Client Challenges of 2026"],
)
def test_a_title_that_only_starts_with_the_words_is_a_document(title: str) -> None:
    assert is_blocked(200, _page(title)) == (False, "")


@pytest.mark.parametrize(("chars", "blocked"), [(300, True), (599, True), (600, False), (3_200, False)])
def test_a_page_with_more_to_read_than_a_notice_is_a_document(chars: int, blocked: bool) -> None:
    assert is_blocked(200, _page("Client Challenge", "x" * chars))[0] is blocked


def test_a_page_past_the_structural_size_cap_is_not_judged_by_its_title() -> None:
    html = _page("Client Challenge").replace("</head>", f"<style>{'a' * 60_000}</style></head>")

    assert is_blocked(200, html) == (False, "")


def test_a_title_inside_the_body_does_not_name_the_page() -> None:
    html = _page("My App").replace("<p>", "<svg><title>Client Challenge</title></svg><p>")

    assert is_blocked(200, html) == (False, "")


@pytest.mark.parametrize(
    "body",
    [
        '{"page": "<title>Client Challenge</title>", "ok": true}',
        '<?xml version="1.0"?><rss version="2.0"><channel><title>Client Challenge</title></channel></rss>',
        '<feed xmlns="http://www.w3.org/2005/Atom"><title>Verifying your browser | Notes</title></feed>',
    ],
    ids=["json", "rss", "atom"],
)
def test_a_data_body_is_not_judged_by_a_title_it_carries(body: str) -> None:
    assert is_blocked(200, body) == (False, "")


@pytest.mark.parametrize("status", [None, 301, 404, 500])
def test_only_a_success_status_makes_a_title_a_verification_page(status: int | None) -> None:
    assert not classify_block(status, _page("Client Challenge"))[1].startswith(INTERSTITIAL_PREFIX)


@pytest.mark.parametrize("title", ["Sign in", "Example Domain"])
def test_a_thin_real_page_is_a_document(title: str) -> None:
    assert is_blocked(200, _page(title, THIN_REAL_TEXT)) == (False, "")


def test_a_near_empty_page_keeps_its_javascript_verdict() -> None:
    html = "<html><head><title>Client Challenge</title></head><body>hi</body></html>"

    assert classify_block(200, html)[0] == "needs_javascript"


@pytest.mark.parametrize("status", [200, 202, 403])
@pytest.mark.parametrize(
    "id_attribute",
    ['id="anubis_challenge"', "id='anubis_challenge'", "id=anubis_challenge"],
    ids=["double-quoted", "single-quoted", "unquoted"],
)
def test_the_anubis_challenge_element_blocks_whatever_the_text_around_it(id_attribute: str, status: int) -> None:
    assert classify_block(status, _anubis_page(id_attribute)) == ("blocked", ANUBIS_REASON)


@pytest.mark.parametrize(
    "body",
    [
        "<pre>&lt;script id=&quot;anubis_challenge&quot; type=&quot;application/json&quot;&gt;</pre>",
        "<p>Anubis is the Greek name of an Egyptian god of the dead.</p>",
    ],
    ids=["escaped-markup", "prose"],
)
def test_a_page_that_only_mentions_anubis_is_a_document(body: str) -> None:
    html = f"<!DOCTYPE html><html><head><title>Anubis</title></head><body>{body}{'<p>Lorem ipsum. </p>' * 80}</body></html>"

    assert is_blocked(200, html) == (False, "")


@pytest.mark.parametrize(
    "html",
    [_page("Client Challenge"), _anubis_page()],
    ids=["titled-check", "anubis"],
)
async def test_a_verification_page_from_l1_is_not_delivered_as_content(html: str) -> None:
    engine = FetchEngine()
    http = stub_fetchers(engine)
    pipeline = cast("MagicMock", engine._pipeline)
    http.fetch.return_value = http_result(html)

    doc, _result = await engine._crawl_with_degradation(URL, allow_escalation=False)

    assert doc is None
    pipeline.aprocess.assert_not_awaited()
    failure = engine.get_failure_reason(URL)
    assert failure is not None
    assert failure[0] == "blocked"
    await engine.shutdown()


async def test_a_verification_page_is_handed_to_the_remote_reader() -> None:
    engine = FetchEngine()
    http = stub_fetchers(engine)
    http.fetch.return_value = http_result(_page("Client Challenge"))
    rescued = EscalationFetchResult(
        url=URL, content="# Real page\n\n" + "Substantive text. " * 40, title="Real page", provider_id="reader"
    )
    reader = StubProvider("reader", rescued)

    with bind_web_fetch_escalation_context(providers=[reader]):
        doc, _result = await engine._crawl_with_degradation(URL, allow_escalation=True)

    assert doc is not None
    assert doc.metadata["escalation_provider"] == "reader"
    reader.fetch_url.assert_awaited_once()
    await engine.shutdown()


async def test_a_thin_real_page_from_l1_is_still_read() -> None:
    engine = FetchEngine()
    http = stub_fetchers(engine)
    cast("MagicMock", engine._pipeline).aprocess.return_value = make_document("example")
    http.fetch.return_value = http_result(_page("Example Domain", THIN_REAL_TEXT))

    doc, _result = await engine._crawl_with_degradation(URL, allow_escalation=False)

    assert doc is not None
    assert doc.page_content == "example"
    await engine.shutdown()
