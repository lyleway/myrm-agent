"""Real-Chromium checks of which open layer blocks the page, and which controls it leaves out of reach.

[INPUT]
- myrm_agent_harness.toolkits.browser.snapshot.element_detectors::detect_blocking_modal
- myrm_agent_harness.toolkits.browser.snapshot.aria_acquisition::capture_page_snapshot

[OUTPUT]
- Regression guards: a page container that merely overlaps a stray control is never a layer (a skip link under a
  header made every other control of such a page unreachable), a dialog that leaves the page usable is not a layer,
  and a layer that really covers the page blocks exactly the controls outside it.

[POS]
Integration tests for src/myrm_agent_harness/toolkits/browser/snapshot/detector_scripts.py::MODAL_BLOCKING_SCRIPT and
the blocking marks of src/myrm_agent_harness/toolkits/browser/snapshot/aria_acquisition.py.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from patchright.async_api import Page

from myrm_agent_harness.toolkits.browser.snapshot.aria_acquisition import capture_page_snapshot
from myrm_agent_harness.toolkits.browser.snapshot.element_detectors import detect_blocking_modal
from tests.toolkits.browser._browser_available import chromium_available

pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.skipif(not chromium_available(), reason="Chromium not available"),
]

_PAGE_LINKS = "".join(f'<a href="/p{n}">Page {n}</a> ' for n in range(1, 9))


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


async def _load(page: Page, body: str) -> None:
    await page.set_content(f'<!DOCTYPE html><html><body style="margin:0">{body}</body></html>')


async def test_quirks_mode_page_is_not_a_blocking_modal(page: Page) -> None:
    await page.set_content('<h1>Login</h1><input type="text" placeholder="Username"><button>Go</button>')

    assert await detect_blocking_modal(page) is None


async def test_a_container_that_overlaps_one_stray_control_is_not_a_layer(page: Page) -> None:
    """The shape of python.org: the header paints over its skip link, and the rest of the page is out of its way."""
    await _load(
        page,
        '<a href="#main" style="position:absolute;left:10px;top:0;width:40px;height:20px;z-index:0">Skip</a>'
        '<header style="position:relative;z-index:1;height:500px;background:#eee"><a href="/home">Home</a></header>'
        f'<main id="main" style="height:300px">{_PAGE_LINKS}</main>',
    )

    assert await detect_blocking_modal(page) is None
    capture = await capture_page_snapshot(page, scope="interactive")
    assert capture.blocked == {}


async def test_a_dialog_that_leaves_the_page_usable_is_not_a_layer(page: Page) -> None:
    await _load(
        page,
        f"<main>{_PAGE_LINKS}</main>"
        '<div role="dialog" aria-label="Cookies" style="position:fixed;bottom:0;left:0;right:0;height:60px">'
        "<button>Accept</button></div>",
    )

    assert await detect_blocking_modal(page) is None
    assert (await capture_page_snapshot(page, scope="interactive")).blocked == {}


async def test_a_modal_dialog_is_a_layer_and_its_selector_finds_it(page: Page) -> None:
    await _load(
        page,
        f"<main>{_PAGE_LINKS}</main>"
        '<div role="dialog" aria-modal="true" aria-label="Sign in" id="login" '
        'style="position:fixed;top:100px;left:300px;width:400px;height:300px;background:#fff">'
        "<button>Close</button></div>",
    )

    layer = await detect_blocking_modal(page)

    assert layer is not None
    assert layer["role"] == "dialog"
    assert await page.locator(layer["selector"]).count() == 1


async def test_a_dialog_opened_with_show_modal_is_a_layer(page: Page) -> None:
    await _load(
        page,
        f'<main>{_PAGE_LINKS}</main><dialog id="d"><button>OK</button></dialog><script>d.showModal()</script>',
    )

    layer = await detect_blocking_modal(page)

    assert layer is not None
    assert layer["role"] == "dialog"


async def test_an_overlay_over_the_page_blocks_the_controls_outside_it_and_only_those(page: Page) -> None:
    await _load(
        page,
        f"<main>{_PAGE_LINKS}</main>"
        '<div id="wall" style="position:fixed;inset:0;z-index:100;background:rgba(0,0,0,.6)">'
        '<button style="margin:200px">Accept all</button></div>',
    )

    layer = await detect_blocking_modal(page)
    capture = await capture_page_snapshot(page, scope="interactive")

    assert layer is not None
    assert capture.blocked, "the page links behind the overlay are marked blocked"
    assert {info.name for info in capture.blocked.values()} == {f"Page {n}" for n in range(1, 9)}
    assert [info.name for info in capture.refs.values()] == ["Accept all"]
    assert capture.tree.count("[blocked]") == 8


async def test_a_control_behind_the_layer_is_blocked_although_one_inside_has_the_same_name(page: Page) -> None:
    """Two buttons named Close are two elements: the layer is told from the page by identity, never by name."""
    await _load(
        page,
        f"<main>{_PAGE_LINKS}<button>Close</button></main>"
        '<div id="wall" style="position:fixed;inset:0;z-index:100;background:rgba(0,0,0,.6)">'
        '<button style="margin:200px">Close</button></div>',
    )

    capture = await capture_page_snapshot(page, scope="interactive")

    assert [info.name for info in capture.refs.values()] == ["Close"]
    assert "Close" in {info.name for info in capture.blocked.values()}
    assert capture.tree.count("[blocked]") == 9
