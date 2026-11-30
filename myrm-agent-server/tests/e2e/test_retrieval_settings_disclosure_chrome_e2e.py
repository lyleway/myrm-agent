"""Chrome E2E (Lane-B): the retrieval card on Settings > Models > Default model tells what the providers receive.

Embedding sees queries and stored text; reranking sees the query and recalled memory snippets. Fetched web pages reach
neither model, so the card must not claim they do.
"""

from __future__ import annotations

import re

import pytest

from tests.support.chrome_mcp_e2e import (
    _warm_ui_parallel_wait_sec,
    get_e2e_api_url,
    open_settings_subroute,
    prepare_e2e_ui_session,
    wait_for_state,
)

_DISCLOSURE_STATE_JS = """(() => {
  try {
    const title = Array.from(document.querySelectorAll('h2')).find((el) =>
      /Retrieval Enhancement|检索增强/.test(el.textContent || '')
    );
    if (!title) return { ready: false, reason: 'card_missing', path: location.pathname };
    const isDisclosureHeading = (el) =>
      /^(What is sent to your provider|会发送给提供商的内容)$/.test((el.textContent || '').trim());
    // The card is the nearest ancestor of its title that holds the disclosure; it renders once the settings load.
    let card = title.parentElement;
    let heading = null;
    while (card && !heading) {
      heading = Array.from(card.querySelectorAll('p')).find(isDisclosureHeading) || null;
      if (!heading) card = card.parentElement;
    }
    const notice = heading && heading.parentElement && heading.parentElement.parentElement;
    if (!card || !notice) return { ready: false, reason: 'disclosure_missing' };
    const leaves = Array.from(card.querySelectorAll('*'))
      .filter((el) => el.children.length === 0)
      .map((el) => (el.textContent || '').trim())
      .filter(Boolean);
    const rerankTitleAt = leaves.findIndex((text) => text === 'Reranking' || text === '重排序');
    return {
      ready: true,
      items: Array.from(notice.querySelectorAll('li')).map((li) => (li.textContent || '').trim()),
      rerankDescription: rerankTitleAt >= 0 ? leaves[rerankTitleAt + 1] || '' : null,
      cardText: card.innerText || card.textContent || '',
    };
  } catch (err) {
    return { ready: false, err: String(err) };
  }
})()"""

# What the card said before reranking was limited to memories: fetched pages going to both providers.
_WEB_PAGE_CLAIM = re.compile(r"page reading|web page|网页读取|网页片段|抓取到的网页", re.IGNORECASE)


@pytest.mark.chrome_e2e(
    execution_mode="SHARED",
    access_scope="READ",
    workload="STANDARD",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(300)
def test_retrieval_card_discloses_only_embedding_and_memory_rerank() -> None:
    """The disclosure lists embedding and memory reranking, and no card text mentions fetched web pages."""
    api_url = get_e2e_api_url()
    prepare_e2e_ui_session(api_url)

    # The card sits on the Default model tab; the Models route opens on the providers tab.
    with open_settings_subroute("/settings/models?sub=default") as (client, page):
        state = wait_for_state(
            client,
            page,
            _DISCLOSURE_STATE_JS,
            timeout_sec=_warm_ui_parallel_wait_sec(90.0),
        )

    assert state.get("ready") is True, f"retrieval card disclosure not rendered: {state}"
    items = state.get("items")
    assert isinstance(items, list) and len(items) == 2, f"disclosure must list embedding and reranking only: {items}"
    assert items[0].startswith(("Semantic search", "语义搜索")), items
    assert items[1].startswith(("Reranking", "重排序")), items
    assert any(word in items[1] for word in ("memory", "记忆")), f"rerank disclosure must name memories: {items}"

    description = state.get("rerankDescription")
    assert isinstance(description, str) and any(word in description for word in ("memories", "记忆")), (
        f"rerank row description must speak of memories: {description!r}"
    )

    card_text = state.get("cardText")
    assert isinstance(card_text, str) and card_text, state
    claim = _WEB_PAGE_CLAIM.search(card_text)
    assert claim is None, f"retrieval card mentions fetched web pages ({claim and claim.group(0)!r}): {card_text!r}"
