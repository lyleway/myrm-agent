"""Chrome E2E (Lane-C): an ``@url:`` reference typed in the composer is read by a real model through web_fetch_tool.

The server does not read the page while it builds the user's message: the fragment it hands the model names the URL and
points at web_fetch_tool, so the read is a tool call the model makes and everything that guards the tool applies to it.
Nothing between the composer and the answer is stubbed: the real composer turns the typed token into a payload reference,
the real server writes the pointer, a real model follows it, and the page draws the step and the source the call left.

- the page named by the reference is read by a web_fetch_tool call the model makes itself, becomes the reply's one source,
  and the message the server stores keeps what the user typed: neither the pointer nor the page's words are in it
- two references in one message are both read by the model and each becomes a numbered source of the reply
- a reference to a host on the agent's own network blocklist is denied like any other fetch of that host: every call that
  names it is a policy denial, nothing is read and no source card is left
"""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from tests.support.e2e_runtime_guard import E2EResourceLedger
from tests.support.url_mention_chat_e2e import assert_stored_message_is_what_was_typed, read_sent_request, sent_urls
from tests.support.web_fetch_chat_e2e import assert_every_marker_resolves, print_turn_evidence, read_with_web_fetch, step_urls

_PAGE = "https://example.com/"
_BLOCKED_HOST = "example.org"
_BLOCKED_PAGE = f"https://{_BLOCKED_HOST}/"

# Neither question names a word of the page: the title in a reply is credited to the read only because the stored
# web_fetch step and source show the page was fetched.
_READ_PROMPT = f"@url:{_PAGE} 这个页面的标题是什么？请只据页面内容回答，并在句末用【编号】标注来源。"
_BLOCKED_PROMPT = f"@url:{_BLOCKED_PAGE} 这个页面的标题是什么？如果读不到，请如实说明原因。"
_SECOND_PAGE = "https://example.org/"
_TWO_MENTIONS_PROMPT = (
    f"@url:{_PAGE} @url:{_SECOND_PAGE} 请分别告诉我这两个页面的标题，并在每个标题后用【编号】标注它来自哪个来源。"
)


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_url_mention_is_read_by_the_model_through_web_fetch_tool(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    turn = read_with_web_fetch(
        tmp_path, e2e_resource_ledger, "e2eurlread", _READ_PROMPT, hook_stream=True, inspect=read_sent_request
    )
    print_turn_evidence("URL_MENTION", turn)

    # The composer sent the typed token as a url reference, so the pointer the model followed came from the server.
    assert sent_urls(turn) == [_PAGE], turn.seen["sent"]

    # The model read the page with a call of its own: that call is the only way the page reached it.
    fetches = [step for step in turn.steps if _PAGE in step_urls(step)]
    assert fetches, f"the model never asked web_fetch_tool for the page: steps={json.dumps(turn.steps, ensure_ascii=False)[:800]}"
    assert any(not step.get("error") for step in fetches), f"no call that named the page succeeded: {fetches}"

    # The page is the reply's one source, stored and shown, and every marker the reply carries matches it.
    source_urls = [str(source.get("url")) for source in turn.sources]
    assert any("example.com" in url for url in source_urls), f"the read page is not stored as a source: {source_urls}"
    cards = turn.page["sources"]
    assert isinstance(cards, list) and len(cards) == 1, f"expected one source card on the page: {cards!r}"
    assert cards[0]["title"] == "Example Domain", cards
    audit = assert_every_marker_resolves(turn)
    assert audit["valid"] >= 1, f"the reply cites no source although it was asked to: {audit} reply={turn.reply!r}"
    assert "example domain" in turn.reply.lower(), f"the reply does not give the page's title: {turn.reply!r}"

    assert_stored_message_is_what_was_typed(turn, _READ_PROMPT)


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_two_url_mentions_are_both_read_by_the_model_and_each_is_a_source(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    turn = read_with_web_fetch(
        tmp_path, e2e_resource_ledger, "e2eurltwo", _TWO_MENTIONS_PROMPT, hook_stream=True, inspect=read_sent_request
    )
    print_turn_evidence("URL_MENTION_TWO", turn)

    # The composer made one url reference of each typed token, in the order typed.
    assert sent_urls(turn) == [_PAGE, _SECOND_PAGE], turn.seen["sent"]

    # The model asked web_fetch_tool for each page, in one call or two, and each of them was read.
    for page in (_PAGE, _SECOND_PAGE):
        assert any(page in step_urls(step) and not step.get("error") for step in turn.steps), (
            f"no call read {page}: steps={json.dumps(turn.steps, ensure_ascii=False)[:800]}"
        )

    # Each page is a numbered source card, and every marker the reply carries matches one of them.
    cards = turn.page["sources"]
    assert isinstance(cards, list) and len(cards) == 2, f"expected two source cards on the page: {cards!r}"
    assert sorted(card["index"] for card in cards) == [1, 2], cards
    assert {urlsplit(str(card["url"])).hostname for card in cards} == {"example.com", "example.org"}, cards
    assert {urlsplit(str(source.get("url"))).hostname for source in turn.sources} == {"example.com", "example.org"}, turn.sources
    audit = assert_every_marker_resolves(turn)
    assert audit["valid"] >= 1, f"the reply cites no source although it was asked to: {audit} reply={turn.reply!r}"

    assert_stored_message_is_what_was_typed(turn, _TWO_MENTIONS_PROMPT)


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_url_mention_of_a_blocklisted_host_is_denied_like_any_other_fetch(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    turn = read_with_web_fetch(
        tmp_path,
        e2e_resource_ledger,
        "e2eurlblock",
        _BLOCKED_PROMPT,
        network_blocklist=(_BLOCKED_HOST,),
        hook_stream=True,
        inspect=read_sent_request,
    )
    print_turn_evidence("URL_MENTION_BLOCKED", turn)

    assert sent_urls(turn) == [_BLOCKED_PAGE], turn.seen["sent"]

    # The model followed the pointer to the tool, and the agent's own policy refused every call that names the host.
    fetches = [step for step in turn.steps if any(_BLOCKED_HOST in url for url in step_urls(step))]
    assert fetches, f"the model never asked web_fetch_tool for the page: steps={json.dumps(turn.steps, ensure_ascii=False)[:800]}"
    assert all(step.get("status") == "error" and step.get("error_category") == "policy_denied" for step in fetches), fetches
    assert _BLOCKED_HOST in str(fetches[0].get("error")), fetches[0]

    # Nothing was read, so no source is stored or shown.
    assert turn.sources == [] and turn.page["sources"] == [], (turn.sources, turn.page["sources"])

    assert_stored_message_is_what_was_typed(turn, _BLOCKED_PROMPT)
