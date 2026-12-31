"""Real-Chromium check that a page screenshot masks the secret fields of every frame the page shows.

The driver resolves a mask only in the document its locator was made for, so a locator of the page alone leaves the
secret fields of every iframe in the image. A field sits in the top document, in a same-origin iframe, in a cross-site
iframe (a renderer of its own) and two cross-site iframes deep; a password input, a one-time-code input and a text input
named like a password are each photographed there, and the image is masked unless the caller asks for an unmasked one.
A frame that goes away while the driver resolves the masks costs a retry, not the image: a detached one is forced with a
stale listing of frames, the closing of the process of a cross-site frame is met by iframes that come and go under the
captures, and the retry still hides the secret fields of the frames that stay. The pages are those of
``_cross_site_iframes``. Run with:
`pytest -m integration tests/toolkits/browser/test_screenshot_password_mask_real_browser.py`.
"""

from __future__ import annotations

import asyncio
import time
from io import BytesIO
from typing import Literal
from unittest.mock import patch

import pytest
from patchright.async_api import FloatRect, Locator, Page
from PIL import Image

from myrm_agent_harness.toolkits.browser import BrowserSession
from myrm_agent_harness.toolkits.browser.utils import page_screenshot
from myrm_agent_harness.toolkits.browser.utils.page_screenshot import (
    REQUESTED_BUDGET_S,
    capture_page_screenshot,
)
from myrm_agent_harness.toolkits.browser.utils.selectors import PASSWORD_FIELD_SELECTOR
from tests.toolkits.browser._browser_available import chromium_available
from tests.toolkits.browser._cross_site_iframes import (
    FIELD_KINDS,
    iframe_session,
    load_iframe,
    load_iframe_in_closed_root,
)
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


async def _shown_field_in_frame(page: Page, url: str, kind: str) -> Locator:
    """The field of the kind in the frame of this URL, once it is shown. A frame locator enters only iframes, so this
    searches the frames. Loading a frame returns at its commit, before the document paints its field."""
    field = next(frame for frame in page.frames if frame.url == url).locator(FIELD_KINDS[kind].selector)
    await field.wait_for()
    return field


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


async def _field_region(page: Page, box: FloatRect, *, mask_passwords: bool) -> Image.Image:
    """The part of a capture of the page where the field sits."""
    data = await capture_page_screenshot(page, budget_s=REQUESTED_BUDGET_S, mask_passwords=mask_passwords)
    return await _region_of(page, data, box)


async def _region_of(page: Page, data: bytes, box: FloatRect) -> Image.Image:
    """The part of an image of the page where the box sits."""
    image = Image.open(BytesIO(data)).convert("RGB")
    scale = image.width / await page.evaluate("window.innerWidth")
    left, top = round(box["x"] * scale), round(box["y"] * scale)
    return image.crop((left, top, left + round(box["width"] * scale), top + round(box["height"] * scale)))


async def _unmasked_region_once_drawn(page: Page, box: FloatRect) -> Image.Image:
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


@pytest.mark.parametrize("tag", ["object", "embed"])
@pytest.mark.parametrize("kind", _MASKED_KINDS)
async def test_a_secret_field_of_a_cross_site_object_or_embed_is_masked(
    tag: Literal["object", "embed"], kind: str
) -> None:
    """An object or embed holds a cross-site document in its own frame: the masks must cover it as an iframe's."""
    url = f"http://first.example/login?field={kind}"
    async with iframe_session() as (_, page):
        await load_iframe(page, "framed", url, tag=tag)
        field = await _shown_field_in_frame(page, url, kind)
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

        def stale_then_fresh(listed_page: Page) -> list[Locator]:
            listing = fresh_listing(listed_page)
            if not listings:
                listing = [*listing, gone.locator(PASSWORD_FIELD_SELECTOR)]
            listings.append(listing)
            return listing

        with patch.object(page_screenshot, "_password_masks", stale_then_fresh):
            image = await capture_page_screenshot(page, budget_s=REQUESTED_BUDGET_S)

        assert image.startswith(_PNG_SIGNATURE)
        assert len(listings) == 1  # the repeat masks the page's own document and lists no frame


@pytest.mark.parametrize("tag", ["iframe", "object", "embed"])
async def test_a_repeat_after_a_frame_went_away_still_masks_the_password_of_a_frame_that_stays(
    tag: Literal["iframe", "object", "embed"],
) -> None:
    """The repeat names no frame, so the box of the element of the frame that stays must hide its field."""
    kept_url = "http://first.example/login?field=password"
    async with iframe_session() as (_, page):
        await load_iframe(page, "gone", "http://first.example/login")
        gone = next(frame for frame in page.frames if frame.url == "http://first.example/login")
        await load_iframe(page, "kept", kept_url, tag=tag)
        await page.evaluate("document.getElementById('gone').remove()")
        async with asyncio.timeout(_WAIT_S):
            while not gone.is_detached():
                await asyncio.sleep(0.05)
        # The field sits below the removed frame in the flow, so it has moved up: measure it after the removal.
        field = await _shown_field_in_frame(page, kept_url, "password")
        box = await field.bounding_box()
        assert box is not None
        assert mask_share(await _unmasked_region_once_drawn(page, box)) == 0
        fresh_listing = page_screenshot._password_masks
        listings: list[list[Locator]] = []

        def stale_then_fresh(listed_page: Page) -> list[Locator]:
            listing = fresh_listing(listed_page)
            if not listings:
                listing = [*listing, gone.locator(PASSWORD_FIELD_SELECTOR)]
            listings.append(listing)
            return listing

        with patch.object(page_screenshot, "_password_masks", stale_then_fresh):
            data = await capture_page_screenshot(page, budget_s=REQUESTED_BUDGET_S)

        assert len(listings) == 1
        assert mask_share(await _region_of(page, data, box)) > _MASKED_SHARE


_CLOSED_ROOT_URL = "http://first.example/login?field=password"
_GONE_URL = "http://first.example/login"
# A password in a closed shadow root of a cross-site frame: one root in the frame, or a root inside another root.
_FRAME_IN_CLOSED_ROOT_URLS = (
    "http://first.example/shadow?field=password",
    "http://first.example/deep?field=password",
)


async def _capture_repeat_after_a_frame_went_away(page: Page) -> bytes:
    """A capture whose first attempt fails on a frame that went away, so the capture takes a repeat."""
    await load_iframe(page, "gone", _GONE_URL)
    gone = next(frame for frame in page.frames if frame.url == _GONE_URL)
    await page.evaluate("document.getElementById('gone').remove()")
    async with asyncio.timeout(_WAIT_S):
        while not gone.is_detached():
            await asyncio.sleep(0.05)
    fresh_listing = page_screenshot._password_masks
    document_masks = page_screenshot._page_document_masks
    repeats: list[Page] = []

    def stale_then_fresh(listed_page: Page) -> list[Locator]:
        return [*fresh_listing(listed_page), gone.locator(PASSWORD_FIELD_SELECTOR)]

    def counted_document_masks(listed_page: Page) -> list[Locator]:
        repeats.append(listed_page)
        return document_masks(listed_page)

    with (
        patch.object(page_screenshot, "_password_masks", stale_then_fresh),
        patch.object(page_screenshot, "_page_document_masks", counted_document_masks),
    ):
        image = await capture_page_screenshot(page, budget_s=REQUESTED_BUDGET_S)
    assert len(repeats) == 1  # the first attempt failed on the frame that went away, so the repeat took the image
    return image


async def _assert_password_masked(page: Page, field: Locator, *, repeat: bool) -> None:
    """The field is masked in a capture of the page: by the first attempt, or by a repeat after a frame went away."""
    box = await field.bounding_box()
    assert box is not None
    assert mask_share(await _unmasked_region_once_drawn(page, box)) == 0
    if repeat:
        data = await _capture_repeat_after_a_frame_went_away(page)
        assert mask_share(await _region_of(page, data, box)) > _MASKED_SHARE
        return
    for _ in range(_CAPTURES):
        await asyncio.sleep(0.1)
        assert mask_share(await _field_region(page, box, mask_passwords=True)) > _MASKED_SHARE


# Locators reach into closed shadow roots (measured with patchright 1.64.4), so these passwords are masked too.
@pytest.mark.parametrize("repeat", [False, True], ids=["first_attempt", "repeat"])
async def test_a_password_in_a_closed_shadow_root_of_the_page_is_masked(repeat: bool) -> None:
    async with iframe_session() as (_, page):
        await page.evaluate(
            "() => { const host = document.createElement('div'); document.body.appendChild(host);"
            " const root = host.attachShadow({ mode: 'closed' });"
            ' root.innerHTML = \'<input type="password" aria-label="Secret">\'; }'
        )
        field = page.locator(PASSWORD_FIELD_SELECTOR)
        await field.wait_for()
        await _assert_password_masked(page, field, repeat=repeat)


@pytest.mark.parametrize("repeat", [False, True], ids=["first_attempt", "repeat"])
async def test_an_iframe_in_a_closed_shadow_root_of_the_page_has_its_password_masked(repeat: bool) -> None:
    async with iframe_session() as (_, page):
        await load_iframe_in_closed_root(page, "closed", _CLOSED_ROOT_URL)
        field = await _shown_field_in_frame(page, _CLOSED_ROOT_URL, "password")
        await _assert_password_masked(page, field, repeat=repeat)


@pytest.mark.parametrize("url", _FRAME_IN_CLOSED_ROOT_URLS, ids=["one_root", "two_roots"])
@pytest.mark.parametrize("repeat", [False, True], ids=["first_attempt", "repeat"])
async def test_a_password_in_a_closed_shadow_root_of_a_cross_site_frame_is_masked(url: str, repeat: bool) -> None:
    async with iframe_session() as (_, page):
        await load_iframe(page, "framed", url)
        field = await _shown_field_in_frame(page, url, "password")
        await _assert_password_masked(page, field, repeat=repeat)


async def test_a_repeat_with_a_frame_in_a_closed_shadow_root_that_holds_no_password_still_gets_its_image() -> None:
    async with iframe_session() as (_, page):
        await load_iframe_in_closed_root(page, "closed", "http://first.example/login?field=text")
        await _shown_field_in_frame(page, "http://first.example/login?field=text", "text")
        assert (await _capture_repeat_after_a_frame_went_away(page)).startswith(_PNG_SIGNATURE)


_LATE_FRAME_URL = "http://first.example/login?field=password"


async def _painted_once(page: Page, box: FloatRect) -> None:
    """Return once an unmasked screenshot shows something in the box: a frame is committed before it paints."""
    async with asyncio.timeout(_WAIT_S):
        while True:
            if any(colour != WHITE for _, colour in colours(await _region_of(page, await page.screenshot(), box))):
                return
            await asyncio.sleep(0.05)


async def test_a_password_frame_mounted_after_the_listing_is_masked_by_the_first_attempt() -> None:
    """The first attempt's listing holds no late frame: the driver resolves the boxes only when it takes the image."""
    async with iframe_session() as (session, page):
        await session.navigate("http://main.example/login")
        listing = page_screenshot._password_masks(page)
        await load_iframe(page, "late", _LATE_FRAME_URL)
        field = await _shown_field_in_frame(page, _LATE_FRAME_URL, "password")
        box = await field.bounding_box()
        assert box is not None
        await _painted_once(page, box)

        image = await page.screenshot(type="png", full_page=False, mask=listing)

        assert mask_share(await _region_of(page, image, box)) > _MASKED_SHARE


async def test_cross_site_iframes_that_come_and_go_cost_retries_not_images() -> None:
    async with iframe_session() as (session, page):
        await session.navigate("http://main.example/login")
        await page.evaluate(_CHURN, "http://first.example/login")
        await asyncio.sleep(0.5)  # until the first iframes are being removed, so every capture meets the churn

        for _ in range(_CHURN_CAPTURES):
            image = await capture_page_screenshot(page, budget_s=REQUESTED_BUDGET_S)
            assert image.startswith(_PNG_SIGNATURE)


# The first attempt's listing outlasts the churn's period, so a frame of it is gone before the driver resolves its mask:
# that attempt fails, and the repeat, which names no frame, gets the image through. The slow listing stands in for a
# loaded runner's, so the outcome does not depend on the machine running the test.
_SLOW_ATTEMPT_S = 0.5
_SLOW_CAPTURES = 10


async def test_cross_site_iframes_that_come_and_go_cost_retries_not_images_when_each_attempt_is_slow() -> None:
    async with iframe_session() as (session, page):
        await session.navigate("http://main.example/login")
        await page.evaluate(_CHURN, "http://first.example/login")
        await asyncio.sleep(0.5)
        resolve_masks = page_screenshot._password_masks

        def slow_masks(listed_page: Page) -> list[Locator]:
            time.sleep(_SLOW_ATTEMPT_S)  # a listing that holds the loop, as a busy process's does
            return resolve_masks(listed_page)

        with patch.object(page_screenshot, "_password_masks", slow_masks):
            for _ in range(_SLOW_CAPTURES):
                image = await capture_page_screenshot(page, budget_s=REQUESTED_BUDGET_S)
                assert image.startswith(_PNG_SIGNATURE)
