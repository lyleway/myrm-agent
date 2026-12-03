"""Page drivers for the Discover tab of the skills settings page, shared by the Chrome E2E tests that open it.

[INPUT]
- tests/support/chrome_mcp_e2e: opening the settings route, the client and page types

[OUTPUT]
- open_skills_settings_read_page: context manager yielding a page on ``/settings/skills`` (no chat attach)
- DISCOVER_TAB_READY_JS: selects the Discover tab and reports when its search box is there
- search_js, results_ready_js, click_install_js, INSTALL_DONE_JS: type a query into the search box, wait for the card of a
  skill, click its Install button, and wait for the installed state

[POS]
The DOM is the product's own: every selector matches both interface languages, and nothing here reaches around the UI
(the callers read the API only to compare or to clean up).
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager

from tests.support.chrome_mcp_e2e import (
    ChromeMcpClient,
    McpPage,
    _warm_ui_parallel_wait_sec,
    dismiss_blocking_modals,
    get_e2e_ui_url,
    open_mcp_page,
    wait_for_react_e2e_bridge,
)


@contextmanager
def open_skills_settings_read_page() -> Iterator[tuple[ChromeMcpClient, McpPage]]:
    """Discover READ lane: DOM-only checks, no chat attachToChat required."""
    ui_url = get_e2e_ui_url().rstrip("/")
    target = f"{ui_url}/settings/skills"
    with open_mcp_page(target, timeout_ms=120_000) as (client, page):
        dismiss_blocking_modals(client, page, recover_url=target)
        wait_for_react_e2e_bridge(
            client,
            page,
            timeout_sec=_warm_ui_parallel_wait_sec(120.0),
            page_url=target,
            require_attach=False,
        )
        yield client, page


DISCOVER_TAB_READY_JS = """(() => {
  const bodyText = document.body?.innerText || '';
  const searchInput = Array.from(document.querySelectorAll('input')).find((el) =>
    /Search skills|搜索技能/i.test(el.getAttribute('placeholder') || ''),
  );
  const discoverTab = Array.from(document.querySelectorAll('[role="tab"]')).find((el) =>
    /Discover|发现/i.test(el.textContent || ''),
  );
  if (discoverTab && discoverTab.getAttribute('aria-selected') !== 'true') {
    discoverTab.click();
  }
  return {
    ready:
      !!searchInput &&
      (/Discover|发现/i.test(bodyText) || !!discoverTab),
    hasSearchInput: !!searchInput,
  };
})()"""


def search_js(query: str) -> str:
    """Type ``query`` into the search box and press Enter (an empty query clears the box)."""
    q = json.dumps(query)
    return f"""(() => {{
  const query = {q};
  const searchInput = Array.from(document.querySelectorAll('input')).find((el) =>
    /Search skills|搜索技能/i.test(el.getAttribute('placeholder') || ''),
  );
  if (!searchInput) {{
    return {{ ok: false, reason: 'missing-search-input' }};
  }}
  const setter = Object.getOwnPropertyDescriptor(
    window.HTMLInputElement.prototype,
    'value',
  )?.set;
  if (!setter) {{
    return {{ ok: false, reason: 'input-setter-missing' }};
  }}
  setter.call(searchInput, query);
  searchInput.dispatchEvent(new Event('input', {{ bubbles: true }}));
  searchInput.dispatchEvent(new Event('change', {{ bubbles: true }}));
  searchInput.dispatchEvent(
    new KeyboardEvent('keydown', {{ key: 'Enter', bubbles: true }}),
  );
  return {{ ok: true, submitted: true, query }};
}})()"""


def results_ready_js(skill_id: str) -> str:
    """Ready once no search is running and a result card names ``skill_id``."""
    sid = json.dumps(skill_id)
    return f"""(() => {{
  const skillId = {sid};
  const searching = !!document.querySelector('input[placeholder*="Search skills"], input[placeholder*="搜索技能"]')
    ?.parentElement?.querySelector('.animate-spin');
  const cards = Array.from(document.querySelectorAll('.rounded-lg.border.bg-card'));
  const target = cards.find((card) => (card.textContent || '').includes(skillId));
  return {{
    ready: !searching && !!target,
    searching: !!searching,
    cardCount: cards.length,
    hasTarget: !!target,
  }};
}})()"""


def click_install_js(skill_id: str) -> str:
    """Click the Install button of the result card that names ``skill_id``."""
    sid = json.dumps(skill_id)
    return f"""(() => {{
  const skillId = {sid};
  const cards = Array.from(document.querySelectorAll('.rounded-lg.border.bg-card'));
  const targetCard = cards.find((card) => (card.textContent || '').includes(skillId));
  if (!targetCard) {{
    return {{ ok: false, reason: 'skill-card-missing', cardCount: cards.length }};
  }}
  const installBtn = Array.from(targetCard.querySelectorAll('button')).find((btn) =>
    /^(Install|安装)$/i.test((btn.textContent || '').trim()),
  );
  if (!installBtn) {{
    return {{ ok: false, reason: 'install-button-missing' }};
  }}
  installBtn.click();
  return {{ ok: true, clicked: true }};
}})()"""


INSTALL_DONE_JS = """(() => {
  const bodyText = document.body?.innerText || '';
  const toastMatch =
    /Installed and enabled|已安装并启用/i.test(bodyText);
  const installedBadge = Array.from(document.querySelectorAll('button')).some((btn) =>
    /^(Installed|已安装)$/i.test((btn.textContent || '').trim()),
  );
  return { ready: toastMatch || installedBadge, toastMatch, installedBadge };
})()"""
