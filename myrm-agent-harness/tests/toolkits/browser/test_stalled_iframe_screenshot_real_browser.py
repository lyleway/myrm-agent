"""Real-Chromium behaviour of the page screenshot on a page whose cross-site iframe stops answering.

Such a page answers a screenshot only after about 150 s, whatever the call's own timeout says. Every entry that takes a
screenshot gives up within its budget, the next screenshot of that page then fails at once instead of queueing behind the
unanswered one, the page itself keeps answering, and closing the session and the pool is not held by the unanswered call.
Every test has a browser of its own: a stalled page keeps its call in the driver, and a resolver stub of the test only
applies inside the test (``honest_resolver``). The pages are those of ``_cross_site_iframes``. Run with:
`pytest -m integration tests/toolkits/browser/test_stalled_iframe_screenshot_real_browser.py`.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from io import BytesIO
from unittest.mock import AsyncMock, patch

import pytest
from patchright.async_api import Page
from PIL import Image

from myrm_agent_harness.toolkits.browser import BrowserSession
from myrm_agent_harness.toolkits.browser.action_capture.capture_engine import ActionCaptureEngine
from myrm_agent_harness.toolkits.browser.action_capture.types import ActionStep, ActionType
from myrm_agent_harness.toolkits.browser.session.vision_verifier import VisionVerifier
from myrm_agent_harness.toolkits.browser.tools.execute_script import create_execute_script_tool
from myrm_agent_harness.toolkits.browser.tools.takeover import create_takeover_tool
from myrm_agent_harness.toolkits.browser.utils.page_screenshot import (
    ATTACHED_BUDGET_S,
    REQUESTED_BUDGET_S,
    ScreenshotUnavailableError,
    capture_page_screenshot,
)
from tests.toolkits.browser._browser_available import chromium_available
from tests.toolkits.browser._cross_site_iframes import iframe_session, load_iframe

pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.skipif(not chromium_available(), reason="Chromium not available"),
]

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_MASK_COLOUR = (255, 0, 255)
# What an entry may spend besides waiting for the image (a click, a navigation), on a machine that is not idle.
_WORK_S = 8.0
_AT_ONCE_S = 2.0
_RECOVERY_S = 5.0
_CLOSE_S = 30.0


@dataclass(frozen=True, slots=True)
class _Host:
    """The page under test: a host page that still answers, and the means to give it an iframe that spins forever."""

    session: BrowserSession
    page: Page
    host_ref: str

    async def stall(self) -> None:
        await load_iframe(self.page, "stuck", "http://first.example/stuck")

    async def button_centre(self) -> tuple[float, float]:
        """Where the host button is once the iframe has pushed it down the line."""
        box = await self.page.locator("button").bounding_box()
        assert box is not None
        return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


@dataclass(frozen=True, slots=True)
class _Entry:
    budget_s: float
    run: Callable[[_Host], Awaitable[None]]
    # A navigation replaces the stuck document, so the page can be photographed again afterwards.
    ends_stall: bool = False


class _Steps:
    """Collects the recorded steps and signals the first."""

    def __init__(self) -> None:
        self.steps: list[ActionStep] = []
        self.arrived = asyncio.Event()

    async def on_step(self, step: ActionStep) -> None:
        self.steps.append(step)
        self.arrived.set()


async def _photograph_after_the_stall(page: Page) -> bytes:
    """The unanswered call returns once the stuck document is gone; the slot it held is released with it."""
    deadline = time.monotonic() + _RECOVERY_S
    while True:
        try:
            return await capture_page_screenshot(page, budget_s=REQUESTED_BUDGET_S)
        except ScreenshotUnavailableError:
            if time.monotonic() > deadline:
                raise
            await asyncio.sleep(0.1)


async def _host(session: BrowserSession, page: Page) -> _Host:
    """The host page, read for its refs while it still answers."""
    refs = (await session.snapshot(diff=False)).refs
    return _Host(session, page, next(ref for ref, info in refs.items() if info.name == "Host action"))


async def _clicks(page: Page) -> str:
    return str(await page.evaluate("document.body.dataset.clicks || ''"))


async def _extract(host: _Host) -> None:
    await host.stall()

    with pytest.raises(ScreenshotUnavailableError):
        await host.session.extract_screenshot()


async def _extract_retina(host: _Host) -> None:
    await host.stall()

    with pytest.raises(ScreenshotUnavailableError):
        await host.session.extract_screenshot(scale=2.0)

    # The viewport is back at 1x although no image came.
    assert await host.page.evaluate("window.devicePixelRatio") == 1


async def _navigate(host: _Host) -> None:
    await host.stall()

    result = await host.session.navigate("http://main.example/login", verify_goal="the sign-in form is shown")

    assert "Navigated to http://main.example/login" in result


async def _interact(host: _Host) -> None:
    await host.stall()

    await host.session.interact("click", host.host_ref, verify_goal="the host action ran")

    assert await _clicks(host.page) == "host,"


async def _interact_at(host: _Host) -> None:
    await host.stall()
    x, y = await host.button_centre()

    await host.session.interact_at("click", x, y, verify_goal="the host action ran")

    assert await _clicks(host.page) == "host,"


async def _verify(host: _Host) -> None:
    await host.stall()

    verified, reason = await VisionVerifier().verify_action(host.page, b"baseline", "the sign-in form is shown")

    assert not verified
    assert "Could not take new screenshot" in reason


async def _script(host: _Host) -> None:
    await host.stall()
    tool = create_execute_script_tool(host.session)
    run_script = "myrm_agent_harness.toolkits.browser.tools.execute_script.run_script"

    with patch(run_script, AsyncMock(return_value="script ran")):
        result = await tool.ainvoke({"script": "print(1)", "verify_goal": "the form is filled"})

    assert "script ran" in result


async def _record(host: _Host) -> None:
    recorded = _Steps()
    engine = ActionCaptureEngine(host.page)
    engine.add_callback(recorded)
    # A recording starts on a page that answers; the iframe stalls while it runs.
    await engine.start()
    await host.stall()
    try:
        await host.page.locator("button").click()
        await asyncio.wait_for(recorded.arrived.wait(), timeout=ATTACHED_BUDGET_S + _WORK_S)
    finally:
        await engine.stop()

    assert recorded.steps[0].action == ActionType.CLICK
    assert recorded.steps[0].screenshot_b64 is None


async def _take_over(host: _Host) -> None:
    await host.stall()
    tool = create_takeover_tool(host.session)

    with (
        patch("myrm_agent_harness.utils.event_utils.dispatch_custom_event", new_callable=AsyncMock) as dispatch,
        patch("langgraph.types.interrupt", return_value={"message": "done"}),
    ):
        await tool.ainvoke({"reason": "Enter the code"})

    request = dispatch.call_args_list[0].args[1]
    assert request["screenshot_base64"] is None


_ENTRIES = {
    "extract_screenshot": _Entry(REQUESTED_BUDGET_S, _extract),
    "extract_screenshot_retina": _Entry(REQUESTED_BUDGET_S, _extract_retina),
    "navigate_baseline": _Entry(ATTACHED_BUDGET_S, _navigate, ends_stall=True),
    "interact_baseline": _Entry(ATTACHED_BUDGET_S, _interact),
    "interact_at_baseline": _Entry(ATTACHED_BUDGET_S, _interact_at),
    "vision_verifier": _Entry(ATTACHED_BUDGET_S, _verify),
    "execute_script_baseline": _Entry(ATTACHED_BUDGET_S, _script),
    "action_recording": _Entry(ATTACHED_BUDGET_S, _record),
    "takeover_request": _Entry(REQUESTED_BUDGET_S, _take_over),
}


@pytest.mark.parametrize("entry", list(_ENTRIES.values()), ids=list(_ENTRIES))
async def test_each_entry_gives_up_within_its_budget_and_the_next_screenshot_of_the_page_fails_at_once(
    entry: _Entry,
) -> None:
    async with iframe_session() as (session, page):
        host = await _host(session, page)
        started = time.monotonic()

        await entry.run(host)

        waited_s = time.monotonic() - started
        assert entry.budget_s - 0.5 < waited_s < entry.budget_s + _WORK_S
        if entry.ends_stall:
            assert (await _photograph_after_the_stall(page)).startswith(_PNG_SIGNATURE)
        else:
            started = time.monotonic()
            with pytest.raises(ScreenshotUnavailableError):
                await capture_page_screenshot(page, budget_s=REQUESTED_BUDGET_S)
            assert time.monotonic() - started < _AT_ONCE_S
            assert await page.evaluate("1 + 1") == 2
        closing_started = time.monotonic()

    assert time.monotonic() - closing_started < _CLOSE_S


async def test_a_healthy_page_gives_an_image_that_masks_password_fields_unless_asked_not_to() -> None:
    async with iframe_session() as (session, page):
        await session.navigate("http://main.example/login")
        box = await page.locator("input[type=password]").bounding_box()
        assert box is not None

        masked = Image.open(BytesIO(await capture_page_screenshot(page, budget_s=REQUESTED_BUDGET_S))).convert("RGB")
        shown = Image.open(
            BytesIO(await capture_page_screenshot(page, budget_s=REQUESTED_BUDGET_S, mask_passwords=False))
        ).convert("RGB")

        scale = masked.width / await page.evaluate("window.innerWidth")
        centre = (int((box["x"] + box["width"] / 2) * scale), int((box["y"] + box["height"] / 2) * scale))
        assert masked.getpixel(centre) == _MASK_COLOUR
        assert shown.getpixel(centre) != _MASK_COLOUR
