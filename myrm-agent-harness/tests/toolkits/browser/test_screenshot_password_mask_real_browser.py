"""Real-Chromium check that a page screenshot masks the secret fields of every frame the page shows.

The driver resolves a mask only in the document its locator was made for, so a locator of the page alone leaves the
secret fields of every iframe in the image. A field sits in the top document, in a same-origin iframe, in a cross-site
iframe (a renderer of its own) and two cross-site iframes deep; a password input, a one-time-code input and a text input
named like a password are each photographed there, and the image is masked unless the caller asks for an unmasked one.
A frame that goes away while the driver resolves the masks costs a retry, not the image: a detached one is forced with a
stale listing of frames, and the closing of the process of a cross-site frame is met by iframes that come and go under
the captures. The pages are those of ``_cross_site_iframes``. Run with:
`pytest -m integration tests/toolkits/browser/test_screenshot_password_mask_real_browser.py`.
"""

from __future__ import annotations

import asyncio
from io import BytesIO
from unittest.mock import patch

import pytest
from patchright.async_api import Locator, Page
from PIL import Image

from myrm_agent_harness.toolkits.browser import BrowserSession
from myrm_agent_harness.toolkits.browser.utils import page_screenshot
from myrm_agent_harness.toolkits.browser.utils.page_screenshot import REQUESTED_BUDGET_S, capture_page_screenshot
from myrm_agent_harness.toolkits.browser.utils.selectors import PASSWORD_FIELD_SELECTOR
from tests.toolkits.browser._browser_available import chromium_available
from tests.toolkits.browser._cross_site_iframes import FIELD_KINDS, iframe_session, load_iframe
from tests.toolkits.browser._password_mask_pixels import WHITE, colours, mask_share

pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.skipif(not chromium_available(), reason="Chromium not available"),
]

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
# Of the field's box: the overlay of a frame in another process sits off by the border (2 px) of each iframe it is in.
_MASKED_SHARE = 0.75
# Without the page's head masked, about half of the captures of a page with nothing to mask in its top document left
# the field of a cross-site iframe uncovered, so each placement is photographed over and over.
_CAPTURES = 12
_WAIT_S = 5.0
# Where the field sits: the iframe added to the host page (none: the host page is the login page), and how many
# iframes lie between the top document and the field.
_PLACEMENTS = {
    "top_document": (None, 0),
    "same_origin_iframe": ("http://main.example/login", 1),
    "cross_site_iframe": ("http://first.example/login", 1),
    "nested_cross_site_iframes": ("http://first.example/nest", 2),
}
# The field kinds a login shows that the mask must hide: a password, a one-time code and a text field named like one.
_MASKED_KINDS = ("password", "one-time-code", "named-text")
# A cross-site iframe added every 100 ms and the oldest of eight removed, as ads and widgets come and go: a frame goes
# away while a capture that has just listed it resolves its mask, which fails a few captures in a hundred unless the
# exit repeats the call. Statistical by nature; the test with a forced stale listing is the deterministic guard.
_CHURN = """
(url) => {
  const live = [];
  setInterval(() => {
    const frame = document.createElement('iframe');
    frame.src = url;
    document.body.appendChild(frame);
    live.push(frame);
    if (live.length > 8) live.shift().remove();
  }, 100);
}
"""
_CHURN_CAPTURES = 60


async def _show_field(session: BrowserSession, page: Page, url: str | None, depth: int, kind: str) -> Locator:
    selector = FIELD_KINDS[kind].selector
    if url is None:
        await session.navigate(f"http://main.example/login?field={kind}")
        return page.locator(selector)
    await load_iframe(page, "framed", f"{url}?field={kind}")
    scope = page.frame_locator("#framed")
    for _ in range(depth - 1):
        scope = scope.frame_locator("iframe")
    return scope.locator(selector)


async def _field_region(page: Page, box: dict[str, float], *, mask_passwords: bool) -> Image.Image:
    """The part of a capture of the page where the field sits."""
    data = await capture_page_screenshot(page, budget_s=REQUESTED_BUDGET_S, mask_passwords=mask_passwords)
    image = Image.open(BytesIO(data)).convert("RGB")
    scale = image.width / await page.evaluate("window.innerWidth")
    left, top = round(box["x"] * scale), round(box["y"] * scale)
    return image.crop((left, top, left + round(box["width"] * scale), top + round(box["height"] * scale)))


async def _unmasked_region_once_drawn(page: Page, box: dict[str, float]) -> Image.Image:
    """An unmasked capture of the field's place once it shows something.

    A framed document is committed before it is painted, and a capture in between shows nothing of it.
    """
    async with asyncio.timeout(_WAIT_S):
        while True:
            region = await _field_region(page, box, mask_passwords=False)
            if any(colour != WHITE for _, colour in colours(region)):
                return region
            await asyncio.sleep(0.05)


@pytest.mark.parametrize(
    ("placement", "kind"),
    [(placement, kind) for placement in _PLACEMENTS for kind in _MASKED_KINDS],
    ids=[f"{placement}-{kind}" for placement in _PLACEMENTS for kind in _MASKED_KINDS],
)
async def test_a_secret_field_is_masked_wherever_it_sits_unless_asked_not_to(placement: str, kind: str) -> None:
    url, depth = _PLACEMENTS[placement]
    async with iframe_session() as (session, page):
        field = await _show_field(session, page, url, depth, kind)
        box = await field.bounding_box()
        assert box is not None

        assert mask_share(await _unmasked_region_once_drawn(page, box)) == 0
        for _ in range(_CAPTURES):
            await asyncio.sleep(0.1)
            assert mask_share(await _field_region(page, box, mask_passwords=True)) > _MASKED_SHARE


async def test_a_frame_that_detaches_before_the_driver_resolves_its_mask_costs_a_retry_not_the_image() -> None:
    """The race is forced by handing the exit one stale listing of frames, with a frame that is gone in it."""
    async with iframe_session() as (session, page):
        await session.navigate("http://main.example/login")
        await load_iframe(page, "gone", "http://first.example/login")
        gone = next(frame for frame in page.frames if frame.url == "http://first.example/login")
        await page.evaluate("document.getElementById('gone').remove()")
        async with asyncio.timeout(_WAIT_S):
            while not gone.is_detached():
                await asyncio.sleep(0.05)
        fresh_listing = page_screenshot._password_masks
        listings: list[list[Locator]] = []

        async def stale_then_fresh(listed_page: Page) -> list[Locator]:
            listing = await fresh_listing(listed_page)
            if not listings:
                listing = [*listing, gone.locator(PASSWORD_FIELD_SELECTOR)]
            listings.append(listing)
            return listing

        with patch.object(page_screenshot, "_password_masks", stale_then_fresh):
            image = await capture_page_screenshot(page, budget_s=REQUESTED_BUDGET_S)

        assert image.startswith(_PNG_SIGNATURE)
        assert len(listings) == 2
        assert len(listings[1]) == 1


async def test_cross_site_iframes_that_come_and_go_cost_retries_not_images() -> None:
    async with iframe_session() as (session, page):
        await session.navigate("http://main.example/login")
        await page.evaluate(_CHURN, "http://first.example/login")
        await asyncio.sleep(0.5)  # until the first iframes are being removed, so every capture meets the churn

        for _ in range(_CHURN_CAPTURES):
            image = await capture_page_screenshot(page, budget_s=REQUESTED_BUDGET_S)
            assert image.startswith(_PNG_SIGNATURE)
