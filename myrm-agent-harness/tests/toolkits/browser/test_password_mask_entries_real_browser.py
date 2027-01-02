"""Real-Chromium check that every image the browser toolkit hands on hides the password field.

The mask is added in the one exit that photographs a page, so each entry that hands an image on gets it: what goes to the
model (an explicit screenshot, the vision check), to the inspector, to the person asked to take over, and to the recorded
steps. An entry that bypassed that exit would leave the field's pixels in its image, which the exit's own tests cannot
see, so every entry is photographed here at a login field. Run with:
`pytest -m integration tests/toolkits/browser/test_password_mask_entries_real_browser.py`.
"""

from __future__ import annotations

import asyncio
import base64
from collections.abc import Awaitable, Callable
from io import BytesIO
from unittest.mock import AsyncMock, patch

import pytest
from langchain_core.messages import AIMessage
from patchright.async_api import Page
from PIL import Image

from myrm_agent_harness.toolkits.browser import BrowserSession
from myrm_agent_harness.toolkits.browser.action_capture.capture_engine import ActionCaptureEngine
from myrm_agent_harness.toolkits.browser.session.view_update_payload import capture_browser_view_update_data
from myrm_agent_harness.toolkits.browser.session.vision_verifier import VisionVerifier
from myrm_agent_harness.toolkits.browser.tools.takeover import create_takeover_tool
from tests.toolkits.browser._browser_available import chromium_available
from tests.toolkits.browser._cross_site_iframes import iframe_session
from tests.toolkits.browser._password_mask_pixels import mask_share

pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.skipif(not chromium_available(), reason="Chromium not available"),
]

_PASSWORD_FIELD = "input[type=password]"
# A JPEG smears the mask colour by a few levels and blurs the edge of the box.
_JPEG_TOLERANCE = 48
_MASKED_SHARE = 0.6
_WAIT_S = 5.0
_DISPATCH_EVENT = "myrm_agent_harness.utils.event_utils.dispatch_custom_event"

Photograph = Callable[[BrowserSession, Page], Awaitable[bytes]]


async def _explicit_screenshot(session: BrowserSession, page: Page) -> bytes:
    return base64.b64decode(await session.extract_screenshot())


async def _inspector_view(session: BrowserSession, page: Page) -> bytes:
    view = await capture_browser_view_update_data(session)

    assert view["mime_type"] == "image/jpeg"
    return base64.b64decode(str(view["screenshot_base64"]))


async def _vision_check(session: BrowserSession, page: Page) -> bytes:
    """The image the verifier hands to the vision model after an action."""
    llm = AsyncMock()
    llm.ainvoke.return_value = AIMessage(content="SCORE: 5\nREASON: done")

    # The baseline is no image, so the change check cannot read it and the verifier goes on to ask the model.
    await VisionVerifier(llm=llm).verify_action(page, b"baseline", "the sign-in form is shown")

    image_url = llm.ainvoke.await_args.args[0][0].content[1]["image_url"]["url"]
    return base64.b64decode(image_url.partition("base64,")[2])


async def _takeover_request(session: BrowserSession, page: Page) -> bytes:
    tool = create_takeover_tool(session)

    with (
        patch(_DISPATCH_EVENT, new_callable=AsyncMock) as dispatch,
        patch("langgraph.types.interrupt", return_value={"message": "done"}),
    ):
        await tool.ainvoke({"reason": "Enter the code"})

    return base64.b64decode(dispatch.call_args_list[0].args[1]["screenshot_base64"])


async def _recorded_step(session: BrowserSession, page: Page) -> bytes:
    callback = AsyncMock()
    engine = ActionCaptureEngine(page)
    engine.add_callback(callback)
    await engine.start()
    try:
        await page.locator("button").click()
        async with asyncio.timeout(_WAIT_S):
            while not callback.on_step.await_args_list:
                await asyncio.sleep(0.05)
    finally:
        await engine.stop()

    return base64.b64decode(callback.on_step.await_args.args[0].screenshot_b64)


_ENTRIES: dict[str, Photograph] = {
    "explicit_screenshot": _explicit_screenshot,
    "inspector_view": _inspector_view,
    "vision_check": _vision_check,
    "takeover_request": _takeover_request,
    "action_recording": _recorded_step,
}


@pytest.mark.parametrize("photograph", list(_ENTRIES.values()), ids=list(_ENTRIES))
async def test_every_image_leaving_the_toolkit_hides_the_password_field(photograph: Photograph) -> None:
    async with iframe_session() as (session, page):
        await session.navigate("http://main.example/login")
        box = await page.locator(_PASSWORD_FIELD).bounding_box()
        assert box is not None

        image = Image.open(BytesIO(await photograph(session, page))).convert("RGB")

        scale = image.width / await page.evaluate("window.innerWidth")
        left, top = round(box["x"] * scale), round(box["y"] * scale)
        field = image.crop((left, top, left + round(box["width"] * scale), top + round(box["height"] * scale)))
        assert mask_share(field, tolerance=_JPEG_TOLERANCE) > _MASKED_SHARE
