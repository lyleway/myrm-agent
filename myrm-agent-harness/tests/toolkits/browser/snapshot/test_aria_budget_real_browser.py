"""Real-Chromium checks of what a token budget keeps of a page the browser describes natively.

[INPUT]
- myrm_agent_harness.toolkits.browser.snapshot.aria_acquisition::capture_page_snapshot

[OUTPUT]
- Regression guards: on a page whose own controls come after a long navigation, a budget keeps those controls (and the
  controls of an open layer) before the navigation and footer, never spends itself on the wrappers the text leaves out,
  and every ref it keeps still resolves in the browser.

[POS]
Integration tests for src/myrm_agent_harness/toolkits/browser/snapshot/aria_budget.py and the budget step of
src/myrm_agent_harness/toolkits/browser/snapshot/aria_renderer.py, run on the native tree: deep wrapper nesting is what
made a budget keep no ref at all on real pages.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator

import pytest
from patchright.async_api import Page

from myrm_agent_harness.toolkits.browser.snapshot.aria_acquisition import PageCapture, capture_page_snapshot
from tests.toolkits.browser._browser_available import chromium_available

pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.skipif(not chromium_available(), reason="Chromium not available"),
]

_MENU = 150
_FOOTER = 80
_MENU_LINKS = "".join(f'<div><a href="#m{n}">Menu {n}</a></div>' for n in range(_MENU))
_FOOTER_LINKS = "".join(f'<a href="#f{n}">Footer {n}</a>' for n in range(_FOOTER))
_STORE = (
    f"<header><nav>{_MENU_LINKS}</nav></header>"
    "<main><h1>Your order</h1>"
    "<button onclick=\"document.title='paid'\">Place order</button>"
    '<button>Save for later</button><a href="#terms">Terms</a></main>'
    f"<footer>{_FOOTER_LINKS}</footer>"
)
_LAYER = (
    '<div role="dialog" aria-modal="true" aria-label="Cookies" '
    'style="position:fixed;left:20%;top:20%;width:60%;height:40%;background:#fff;z-index:99">'
    "<button onclick=\"document.title='accepted'\">Accept all</button><button>Reject all</button>"
    "<button>Manage choices</button></div>"
)


@pytest.fixture
async def page() -> AsyncIterator[Page]:
    from patchright.async_api import async_playwright

    pw = await async_playwright().start()
    browser = await pw.chromium.launch(headless=True)
    try:
        yield await (await browser.new_context(viewport={"width": 1000, "height": 700})).new_page()
    finally:
        await browser.close()
        await pw.stop()


async def _capture(page: Page, body: str, max_tokens: int) -> PageCapture:
    await page.set_content(f"<!DOCTYPE html><html><body>{body}</body></html>")
    return await capture_page_snapshot(page, scope="interactive", compact=True, max_tokens=max_tokens)


def _ref_of(capture: PageCapture, label: str) -> str:
    """The ref a model reads off the line that names `label`."""
    line = next(line for line in capture.tree.splitlines() if f'"{label}"' in line)
    found = re.search(r"\[ref=([^\]]+)\]", line)
    assert found is not None, f"no ref on line: {line!r}"
    return found.group(1)


async def test_a_budget_keeps_the_controls_of_the_page_before_its_navigation_and_footer(page: Page) -> None:
    budget = 300

    capture = await _capture(page, _STORE, budget)

    body, notice = capture.tree.rsplit("\n", 1)
    assert capture.truncated is True
    assert len(body) <= budget * 4
    assert f"max_tokens={budget}" in notice
    for label in ("Place order", "Save for later", "Terms"):
        assert f'"{label}"' in capture.tree
    assert 0 < capture.tree.count('"Menu ') < _MENU
    assert capture.tree.count('"Footer ') < _FOOTER


async def test_a_ref_a_budget_kept_still_acts_in_the_browser(page: Page) -> None:
    capture = await _capture(page, _STORE, 300)

    await page.locator(f"aria-ref={_ref_of(capture, 'Place order')}").click()

    assert await page.title() == "paid"


async def test_a_budget_keeps_the_controls_of_an_open_layer_that_comes_last_in_the_page(page: Page) -> None:
    capture = await _capture(page, _STORE + _LAYER, 120)

    assert capture.truncated is True
    for label in ("Accept all", "Reject all", "Manage choices"):
        assert f'"{label}"' in capture.tree
    await page.locator(f"aria-ref={_ref_of(capture, 'Accept all')}").click()
    assert await page.title() == "accepted"


async def test_what_the_text_leaves_out_does_not_use_up_the_budget(page: Page) -> None:
    wrapped = "<div>" * 60 + "<button>Only control</button>" + "</div>" * 60

    capture = await _capture(page, wrapped, 20)

    assert capture.truncated is False
    assert capture.tree == f'- button "Only control" [ref={_ref_of(capture, "Only control")}]'
