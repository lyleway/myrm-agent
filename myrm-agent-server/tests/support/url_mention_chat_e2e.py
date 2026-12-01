"""Chrome E2E support: what a turn typed with ``@url:`` mentions sent from the composer and what the server stored of it.

[INPUT]
- tests.support.chrome_mcp_e2e (POS: composer helpers, the private backend's API url)
- tests.support.web_fetch_chat_e2e (POS: the turn a chat returns)

[OUTPUT]
- read_sent_request(): the ``inspect`` hook that reads the agent-stream request body the page sent (needs ``hook_stream``)
- sent_urls(): the urls of the ``url`` references that request carried, in the order sent
- assert_stored_message_is_what_was_typed(): the stored user message is the typed text, so neither the pointer the server
  writes for the model nor any page text is in it

[POS]
Shared by tests/e2e/test_url_mention_live_chrome_e2e.py (real model) and tests/e2e/test_url_mention_chrome_e2e.py (scripted
model): both read the same two ends of an ``@url:`` turn, the payload the composer made of the typed token and the message
the server kept.
"""

from __future__ import annotations

from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage, composer, get_e2e_api_url
from tests.support.web_fetch_chat_e2e import WebFetchChat, WebFetchTurn


def read_sent_request(client: ChromeMcpClient, page: McpPage, _chat: WebFetchChat) -> dict[str, object]:
    return {"sent": composer.wait_for_stream_request(client, page)}


def sent_urls(turn: WebFetchTurn) -> list[str]:
    """The urls of the ``url`` references the page put in its agent-stream request, in the order sent."""
    sent = turn.seen["sent"]
    refs = sent.get("refs") if isinstance(sent, dict) else None
    if not isinstance(refs, list):
        return []
    return [str(ref.get("url")) for ref in refs if isinstance(ref, dict) and ref.get("type") == "url"]


def assert_stored_message_is_what_was_typed(turn: WebFetchTurn, typed: str) -> None:
    stored = composer.stored_user_messages(get_e2e_api_url(), turn.chat_id)[-1]
    assert stored == typed, f"the stored message is not what the user typed: {stored!r}"
