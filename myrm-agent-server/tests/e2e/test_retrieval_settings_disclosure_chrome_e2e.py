"""Chrome E2E (Lane-B): the retrieval card on Settings > Models > Default model tells what the providers receive.

Embedding sees queries and stored text; reranking sees the query and recalled memory snippets. Fetched web pages reach
neither model, so the card must not claim they do, in either app language and on a phone-width screen.
"""

from __future__ import annotations

import json
import re

import pytest

from tests.support.chrome_mcp_e2e import (
    ChromeMcpClient,
    McpPage,
    _warm_ui_parallel_wait_sec,
    get_e2e_api_url,
    get_e2e_ui_url,
    open_settings_subroute,
    prepare_e2e_ui_session,
    reload_mcp_page,
    wait_for_state,
)

_CARD_ROUTE = "/settings/models?sub=default"

# ``doc`` is the document the card is looked up in: the page itself, or the frame that holds it at phone width.
_DISCLOSURE_JS = """((doc) => {
  try {
    const title = Array.from(doc.querySelectorAll('h2')).find((el) =>
      /Retrieval Enhancement|检索增强/.test(el.textContent || '')
    );
    if (!title) return { ready: false, reason: 'card_missing', path: doc.location.pathname };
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
    const view = doc.defaultView;
    // Text whose box leaves the screen sideways: what a phone user would have to scroll to read.
    const outside = Array.from(card.querySelectorAll('*'))
      .filter((el) => el.children.length === 0 && (el.textContent || '').trim())
      .filter((el) => {
        const box = el.getBoundingClientRect();
        return box.width > 0 && (box.right > view.innerWidth + 1 || box.left < -1);
      })
      .map((el) => (el.textContent || '').trim().slice(0, 60));
    return {
      ready: true,
      lang: doc.documentElement.lang,
      viewport: view.innerWidth,
      pageOverflow: doc.documentElement.scrollWidth - view.innerWidth,
      outside,
      items: Array.from(notice.querySelectorAll('li')).map((li) => (li.textContent || '').trim()),
      rerankDescription: rerankTitleAt >= 0 ? leaves[rerankTitleAt + 1] || '' : null,
      cardText: card.innerText || card.textContent || '',
    };
  } catch (err) {
    return { ready: false, err: String(err) };
  }
})"""

_PAGE_DISCLOSURE_JS = f"({_DISCLOSURE_JS})(document)"

_PHONE_FRAME_ID = "retrieval-phone-frame"
_PHONE_DISCLOSURE_JS = f"""(() => {{
  let frame = document.getElementById({json.dumps(_PHONE_FRAME_ID)});
  if (!frame) {{
    frame = document.createElement('iframe');
    frame.id = {json.dumps(_PHONE_FRAME_ID)};
    frame.src = {json.dumps(_CARD_ROUTE)};
    frame.style.cssText = 'position:fixed;top:0;left:0;width:375px;height:812px;border:0;z-index:2147483647;background:#fff';
    document.body.appendChild(frame);
  }}
  const win = frame.contentWindow;
  const doc = win && win.document;
  if (!doc || !win.location.pathname.startsWith('/settings')) return {{ ready: false, reason: 'frame_loading' }};
  return ({_DISCLOSURE_JS})(doc);
}})()"""

# What the card said before reranking was limited to memories: fetched pages going to both providers.
_WEB_PAGE_CLAIM = re.compile(r"page reading|web page|网页读取|网页片段|抓取到的网页", re.IGNORECASE)

# The two rows of the disclosure and the word that names memories in the rerank row, per app language.
_COPY = {
    "en": ("Semantic search", "Reranking", "memor"),
    "zh": ("语义搜索", "重排序", "记忆"),
}


def _set_locale_cookie(client: ChromeMcpClient, page: McpPage, locale: str | None) -> None:
    """Set the language cookie as the picker does; ``None`` removes it."""
    cookie = f"NEXT_LOCALE={locale}; path=/; max-age=31536000" if locale else "NEXT_LOCALE=; path=/; max-age=0"
    client.evaluate(page, f"(() => {{ document.cookie = {json.dumps(cookie)}; return {{ ok: true }}; }})()", timeout_sec=15.0)


def _assert_discloses_only_embedding_and_memory_rerank(state: dict[str, object], language: str) -> None:
    embedding_row, rerank_row, memory_word = _COPY[language]
    assert state.get("ready") is True, f"retrieval card disclosure not rendered: {state}"
    items = state.get("items")
    assert isinstance(items, list) and len(items) == 2, f"disclosure must list embedding and reranking only: {items}"
    assert items[0].startswith(embedding_row) and items[1].startswith(rerank_row), items
    assert memory_word in items[1], f"rerank disclosure must name memories: {items}"

    description = state.get("rerankDescription")
    assert isinstance(description, str) and memory_word in description, (
        f"rerank row description must speak of memories: {description!r}"
    )

    card_text = state.get("cardText")
    assert isinstance(card_text, str) and card_text, state
    claim = _WEB_PAGE_CLAIM.search(card_text)
    assert claim is None, f"retrieval card mentions fetched web pages ({claim and claim.group(0)!r}): {card_text!r}"


@pytest.mark.chrome_e2e(
    execution_mode="SHARED",
    access_scope="READ",
    workload="STANDARD",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(300)
@pytest.mark.parametrize("language", ["en", "zh"])
def test_retrieval_card_discloses_only_embedding_and_memory_rerank(language: str) -> None:
    """The disclosure lists embedding and memory reranking, and no card text mentions fetched web pages, in each app language."""
    prepare_e2e_ui_session(get_e2e_api_url())
    page_url = f"{get_e2e_ui_url().rstrip('/')}{_CARD_ROUTE}"
    timeout_sec = _warm_ui_parallel_wait_sec(90.0)

    # The card sits on the Default model tab; the Models route opens on the providers tab.
    with open_settings_subroute(_CARD_ROUTE) as (client, page):
        state = wait_for_state(client, page, _PAGE_DISCLOSURE_JS, timeout_sec=timeout_sec)
        if state.get("lang") != language:
            # The browser starts in the language its profile asks for; the cookie is how the picker changes it.
            _set_locale_cookie(client, page, language)
            reload_mcp_page(client, page, target_url=page_url, timeout_ms=90_000)
            state = wait_for_state(client, page, _PAGE_DISCLOSURE_JS, timeout_sec=timeout_sec, page_url=page_url)
        _set_locale_cookie(client, page, None)

    assert state.get("lang") == language, f"the page did not open in {language}: {state.get('lang')!r}"
    _assert_discloses_only_embedding_and_memory_rerank(state, language)


@pytest.mark.chrome_e2e(
    execution_mode="SHARED",
    access_scope="READ",
    workload="STANDARD",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(300)
def test_retrieval_card_fits_a_phone_width_screen() -> None:
    """In a 375px frame the card shows the same disclosure, and none of its text sits beyond the screen's edges."""
    prepare_e2e_ui_session(get_e2e_api_url())
    timeout_sec = _warm_ui_parallel_wait_sec(90.0)

    with open_settings_subroute(_CARD_ROUTE) as (client, page):
        # The page itself warms the settings bundle; the frame then loads the same route as a phone-width window.
        wait_for_state(client, page, _PAGE_DISCLOSURE_JS, timeout_sec=timeout_sec)
        state = wait_for_state(client, page, _PHONE_DISCLOSURE_JS, timeout_sec=timeout_sec)

    assert state.get("viewport") == 375, state
    language = "zh" if str(state.get("lang")).startswith("zh") else "en"
    _assert_discloses_only_embedding_and_memory_rerank(state, language)
    overflow = state.get("pageOverflow")
    assert isinstance(overflow, int) and overflow <= 0, f"the page scrolls sideways by {overflow}px: {state}"
    assert state.get("outside") == [], f"card text leaves the screen at 375px: {state.get('outside')}"
