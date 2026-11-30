"""Chrome E2E (Lane-C): a real model reads a live page through web_fetch_tool in the WebUI.

The turn is checked from the model's side to the screen: the urls and reason the model sent (as the progress step records
them and as the step card shows them), the citation sources (stored, in the page's store, and as the chips under the
reply), and the reply itself.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.support.e2e_runtime_guard import E2EResourceLedger
from tests.support.web_fetch_chat_e2e import (
    EXAMPLE_PAGE_PROMPT,
    citation_chips,
    panel_text,
    read_with_web_fetch,
    step_urls,
)


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_web_fetch_live_agent_turn_reads_real_page(tmp_path: Path, e2e_resource_ledger: E2EResourceLedger) -> None:
    """Lane-C: real LLM in WebUI reads https://example.com/ through web_fetch_tool, whole page in, sources stored and shown."""
    turn = read_with_web_fetch(
        tmp_path,
        e2e_resource_ledger,
        "e2ewf",
        EXAMPLE_PAGE_PROMPT,
        inspect=lambda client, page, _chat: {"panel": panel_text(client, page)},
    )
    step = turn.steps[0]
    print(f"E2E_WEB_FETCH_STEP[{turn.chat_id}]: {json.dumps(step, ensure_ascii=False)[:600]}", flush=True)
    print(f"E2E_WEB_FETCH_REPLY[{turn.chat_id}]: {turn.reply[:400]}", flush=True)
    assert "example domain" in turn.reply.lower(), f"expected Example Domain in reply, got: {turn.reply!r}"

    # The progress step keeps the call's arguments as the card shows them: one entry per url, and the reason.
    assert step.get("tool_name") == "web_fetch_tool", f"unexpected web_fetch step: {step!r}"
    urls = step_urls(step)
    assert 1 <= len(urls) <= 5, f"web_fetch_tool step lists no 1-5 urls: {step!r}"
    assert any("example.com" in url for url in urls), step
    reason = step.get("reason")
    assert isinstance(reason, str) and reason.strip(), f"web_fetch_tool call recorded no reason: {step!r}"

    source_urls = [str(source.get("url")) for source in turn.sources]
    print(f"E2E_WEB_FETCH_SOURCES[{turn.chat_id}]: {source_urls}", flush=True)
    assert any("example.com" in url for url in source_urls), f"fetched page not stored as a source: {source_urls}"

    # The same source reached the page's store as a web_fetch card numbered 1 whose title is the page's.
    cards = turn.page["sources"]
    assert isinstance(cards, list) and len(cards) == 1, f"expected one source card on the page: {cards!r}"
    card = cards[0]
    assert (card["type"], card["index"], card["title"]) == ("web_fetch", 1, "Example Domain"), card
    assert str(card["url"]).startswith("https://example.com"), card

    # Every marker the model wrote matches that card, and the reply shows each one as a chip that opens the page.
    audit = turn.page["citationAudit"]
    print(f"E2E_WEB_FETCH_AUDIT[{turn.chat_id}]: {audit}", flush=True)
    assert isinstance(audit, dict) and audit["unresolved"] == 0, f"the reply's markers do not match the source card: {audit}"
    assert audit["valid"] >= 1, f"the reply cites no source although it was asked to: {audit} reply={turn.reply!r}"
    assert citation_chips(turn.page, [str(card["url"])]), f"no citation chip is shown: links={turn.page['links']!r}"

    # The step card, unfolded, names the page it read and the reason the model gave.
    panel = str(turn.seen["panel"])
    assert "example.com" in panel, f"the step card does not name the page: {panel[:600]}"
    assert reason.strip()[:30] in panel, f"the step card does not show the reason {reason!r}: {panel[:600]}"
