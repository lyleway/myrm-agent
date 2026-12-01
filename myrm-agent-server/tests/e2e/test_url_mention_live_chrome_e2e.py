"""Chrome E2E (Lane-C): an ``@url:`` reference typed in the composer is read by a real model through web_fetch_tool.

The server does not read the page while it builds the user's message: the fragment it hands the model names the URL and
points at web_fetch_tool, so the read is a tool call the model makes and everything that guards the tool applies to it.
Nothing between the composer and the answer is stubbed: the real composer turns the typed token into a payload reference,
the real server writes the pointer, a real model follows it, and the page draws the step and the source the call left.

- the page named by the reference is read by a web_fetch_tool call the model makes itself, becomes the reply's one source,
  and the message the server stores keeps what the user typed: neither the pointer nor the page's words are in it
- a reference to a host on the agent's own network blocklist is denied like any other fetch of that host: every call that
  names it is a policy denial, nothing is read and no source card is left
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage, composer, get_e2e_api_url
from tests.support.e2e_runtime_guard import E2EResourceLedger
from tests.support.web_fetch_chat_e2e import (
    WebFetchChat,
    WebFetchTurn,
    assert_every_marker_resolves,
    print_turn_evidence,
    read_with_web_fetch,
    step_urls,
)

_PAGE = "https://example.com/"
_BLOCKED_HOST = "example.org"
_BLOCKED_PAGE = f"https://{_BLOCKED_HOST}/"

# Neither question names a word of the page: the title in a reply is credited to the read only because the stored
# web_fetch step and source show the page was fetched.
_READ_PROMPT = f"@url:{_PAGE} 这个页面的标题是什么？请只据页面内容回答，并在句末用【编号】标注来源。"
_BLOCKED_PROMPT = f"@url:{_BLOCKED_PAGE} 这个页面的标题是什么？如果读不到，请如实说明原因。"
# What the model is given in place of the page, and a sentence only the page holds: neither belongs in the user's message.
_POINTER_WORDS = "The page itself is not included"
_PAGE_BODY_WORDS = "illustrative examples"


def _read_sent_request(client: ChromeMcpClient, page: McpPage, _chat: WebFetchChat) -> dict[str, object]:
    return {"sent": composer.wait_for_stream_request(client, page)}


def _sent_urls(turn: WebFetchTurn) -> list[str]:
    """The urls of the ``url`` references the page put in its agent-stream request, in the order sent."""
    sent = turn.seen["sent"]
    refs = sent.get("refs") if isinstance(sent, dict) else None
    if not isinstance(refs, list):
        return []
    return [str(ref.get("url")) for ref in refs if isinstance(ref, dict) and ref.get("type") == "url"]


def _assert_stored_message_is_what_was_typed(turn: WebFetchTurn, typed: str) -> None:
    stored = composer.stored_user_messages(get_e2e_api_url(), turn.chat_id)[-1]
    assert stored == typed, f"the stored message is not what the user typed: {stored!r}"
    assert _POINTER_WORDS not in stored and _PAGE_BODY_WORDS not in stored, f"the stored message keeps injected text: {stored!r}"


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_url_mention_is_read_by_the_model_through_web_fetch_tool(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    turn = read_with_web_fetch(
        tmp_path, e2e_resource_ledger, "e2eurlread", _READ_PROMPT, hook_stream=True, inspect=_read_sent_request
    )
    print_turn_evidence("URL_MENTION", turn)

    # The composer sent the typed token as a url reference, so the pointer the model followed came from the server.
    assert _sent_urls(turn) == [_PAGE], turn.seen["sent"]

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

    _assert_stored_message_is_what_was_typed(turn, _READ_PROMPT)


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
        inspect=_read_sent_request,
    )
    print_turn_evidence("URL_MENTION_BLOCKED", turn)

    assert _sent_urls(turn) == [_BLOCKED_PAGE], turn.seen["sent"]

    # The model followed the pointer to the tool, and the agent's own policy refused every call that names the host.
    fetches = [step for step in turn.steps if any(_BLOCKED_HOST in url for url in step_urls(step))]
    assert fetches, f"the model never asked web_fetch_tool for the page: steps={json.dumps(turn.steps, ensure_ascii=False)[:800]}"
    assert all(step.get("status") == "error" and step.get("error_category") == "policy_denied" for step in fetches), fetches
    assert _BLOCKED_HOST in str(fetches[0].get("error")), fetches[0]

    # Nothing was read, so no source is stored or shown.
    assert turn.sources == [] and turn.page["sources"] == [], (turn.sources, turn.page["sources"])

    _assert_stored_message_is_what_was_typed(turn, _BLOCKED_PROMPT)
