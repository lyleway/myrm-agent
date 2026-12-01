"""Chrome E2E (Lane-C): a real model reads a live page through web_fetch_tool in the WebUI.

The turn is checked from the model's side to the screen: the urls and reason the model sent (as the stored progress step
records them, and the urls as the step card shows them), the citation sources (stored, in the page's store, and as the
chips under the reply), and the reply itself.

- a public page (example.com): whole page in, one numbered source, a chip under the reply that opens it
- a WeChat article: the article's text reaches the model (its author is told in the reply, a fact no address spells), the
  article is the reply's one source; the node is skipped on a network the article cannot be read from
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from myrm_agent_harness.toolkits.web_fetch.engine import FetchEngine

from tests.support.e2e_runtime_guard import E2EResourceLedger
from tests.support.web_fetch_chat_e2e import (
    EXAMPLE_PAGE_PROMPT,
    assert_every_marker_resolves,
    citation_chips,
    panel_text,
    print_turn_evidence,
    read_with_web_fetch,
    step_urls,
)

_WEIXIN_ARTICLE = "https://mp.weixin.qq.com/s/D6PTZsG3DgbEOB11vvQQMA"
# Facts of the article that no address spells: the author, and the words of the title.
_WEIXIN_AUTHOR = "AI开发者日记"
_WEIXIN_TITLE_WORDS = "Harness Agent"
_WEIXIN_PROMPT = (
    f"请务必调用 web_fetch_tool 读取 {_WEIXIN_ARTICLE} ，告诉我这篇文章的作者是谁，并用一句话概括它的主题，"
    "句末用【编号】标注来源。"
)


def _weixin_article_is_readable_from_here() -> bool:
    """Whether the engine reads the article from this network: WeChat serves it, un-gated, to mainland-China networks only."""

    async def read() -> bool:
        engine = FetchEngine()
        try:
            return await engine.crawl(_WEIXIN_ARTICLE, force_refresh=True) is not None
        finally:
            await engine.shutdown()

    return asyncio.run(read())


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

    # The same source reached the page's store as a card numbered 1 whose title is the page's.
    cards = turn.page["sources"]
    assert isinstance(cards, list) and len(cards) == 1, f"expected one source card on the page: {cards!r}"
    card = cards[0]
    assert (card["index"], card["title"]) == (1, "Example Domain"), card
    assert str(card["url"]).startswith("https://example.com"), card

    # Every marker the model wrote matches that card, and the reply shows each one as a chip that opens the page.
    audit = turn.page["citationAudit"]
    print(f"E2E_WEB_FETCH_AUDIT[{turn.chat_id}]: {audit}", flush=True)
    assert isinstance(audit, dict) and audit["unresolved"] == 0, f"the reply's markers do not match the source card: {audit}"
    assert audit["valid"] >= 1, f"the reply cites no source although it was asked to: {audit} reply={turn.reply!r}"
    assert citation_chips(turn.page, [str(card["url"])]), f"no citation chip is shown: links={turn.page['links']!r}"

    # The step card, unfolded, names the page it read.
    panel = str(turn.seen["panel"])
    assert "example.com" in panel, f"the step card does not name the page: {panel[:600]}"


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_web_fetch_live_agent_turn_reads_a_wechat_article(tmp_path: Path, e2e_resource_ledger: E2EResourceLedger) -> None:
    """Lane-C: a real model reads a WeChat article through web_fetch_tool; its answer rests on the article's own text."""
    if not _weixin_article_is_readable_from_here():
        pytest.skip(
            "mp.weixin.qq.com is not readable from this network; it serves the article un-gated to mainland-China networks only"
        )
    turn = read_with_web_fetch(tmp_path, e2e_resource_ledger, "e2ewx", _WEIXIN_PROMPT)
    print_turn_evidence("WEIXIN", turn)

    # The model asked web_fetch_tool for the article, and the call succeeded.
    fetches = [step for step in turn.steps if _WEIXIN_ARTICLE in step_urls(step)]
    assert fetches, (
        f"the model never asked web_fetch_tool for the article: steps={json.dumps(turn.steps, ensure_ascii=False)[:800]}"
    )
    assert any(not step.get("error") for step in fetches), f"no call that named the article succeeded: {fetches}"

    # The article is the reply's one source, stored and shown, under the title the article carries.
    assert [str(source.get("url")) for source in turn.sources] == [_WEIXIN_ARTICLE], turn.sources
    cards = turn.page["sources"]
    assert isinstance(cards, list) and len(cards) == 1, f"expected one source card on the page: {cards!r}"
    assert _WEIXIN_TITLE_WORDS in str(cards[0]["title"]), cards
    audit = assert_every_marker_resolves(turn)
    assert audit["valid"] >= 1, f"the reply cites no source although it was asked to: {audit} reply={turn.reply!r}"

    # The author is told only by the article's own text: the model read it, and the WeChat gate page did not stand in for it.
    assert _WEIXIN_AUTHOR in turn.reply, f"the reply does not give the article's author: {turn.reply!r}"
    assert "环境异常" not in turn.reply, turn.reply
