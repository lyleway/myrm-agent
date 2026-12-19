"""Real-Chromium behaviour of starting a recording on a page whose cross-site iframe stops answering.

The page keeps answering ``evaluate``, but the registration of the capture binding (``expose_function``) is not
answered. ``start`` gives up within its budget and leaves the engine free, a second attempt waits for the registration
the first one left running instead of issuing a second one, which the driver refuses, and closing the pool is not held
by the unanswered call. The pages are those of ``_cross_site_iframes``. Run with:
`pytest -m integration tests/toolkits/browser/action_capture/test_capture_engine_stalled_iframe_real_browser.py`.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterator
from unittest.mock import patch

import pytest
from patchright.async_api import Page

from myrm_agent_harness.toolkits.browser.action_capture import (
    ActionCaptureEngine,
    CaptureAttachTimeoutError,
    capture_engine,
)
from myrm_agent_harness.toolkits.browser.action_capture.types import ActionStep, ActionType
from tests.toolkits.browser._browser_available import chromium_available
from tests.toolkits.browser._cross_site_iframes import iframe_session, load_iframe

pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.skipif(not chromium_available(), reason="Chromium not available"),
]

_BUDGET_S = 2.0
# What the call may spend besides its budget, on a machine that is not idle.
_WORK_S = 8.0
_CLOSE_S = 30.0


class _Steps:
    def __init__(self) -> None:
        self.steps: list[ActionStep] = []
        self.arrived = asyncio.Event()

    async def on_step(self, step: ActionStep) -> None:
        self.steps.append(step)
        self.arrived.set()


@pytest.fixture(autouse=True)
def short_budget(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """A budget of a few seconds keeps the tests short; the budget itself is the module constant ``start`` reads."""
    monkeypatch.setattr(capture_engine, "ATTACH_BUDGET_S", _BUDGET_S)
    yield


async def _stall(page: Page) -> None:
    await load_iframe(page, "stuck", "http://first.example/stuck")


async def _start_gives_up(engine: ActionCaptureEngine) -> float:
    started = time.monotonic()
    with pytest.raises(CaptureAttachTimeoutError):
        await engine.start()
    return time.monotonic() - started


async def test_start_gives_up_within_its_budget_and_leaves_the_engine_the_page_and_the_pool_free() -> None:
    async with iframe_session() as (_, page):
        await _stall(page)
        engine = ActionCaptureEngine(page)

        waited_s = await _start_gives_up(engine)

        assert _BUDGET_S - 0.5 < waited_s < _BUDGET_S + _WORK_S
        assert engine.session is None
        # The lock is free: a stop (the router's cleanup) is not held up by the start that gave up.
        assert await asyncio.wait_for(engine.stop(), timeout=1.0) is None
        assert await page.evaluate("1 + 1") == 2
        closing_started = time.monotonic()

    assert time.monotonic() - closing_started < _CLOSE_S


async def test_the_next_start_waits_for_the_registration_the_first_one_left_running() -> None:
    async with iframe_session() as (_, page):
        await _stall(page)
        with patch.object(page, "expose_function", wraps=page.expose_function) as expose:
            await _start_gives_up(ActionCaptureEngine(page))
            await _start_gives_up(ActionCaptureEngine(page))

        assert expose.call_count == 1


async def test_a_registration_answered_late_is_used_by_the_next_start() -> None:
    steps = _Steps()
    async with iframe_session() as (session, page):
        await _stall(page)
        with patch.object(page, "expose_function", wraps=page.expose_function) as expose:
            await _start_gives_up(ActionCaptureEngine(page))

            # A navigation replaces the stuck document, so the page can answer again.
            await session.navigate("http://main.example/ok")
            engine = ActionCaptureEngine(page, capture_screenshots=False)
            engine.add_callback(steps)
            await asyncio.wait_for(engine.start(), timeout=_BUDGET_S + _WORK_S)
        try:
            await page.locator("button").click()
            await asyncio.wait_for(steps.arrived.wait(), timeout=_WORK_S)
        finally:
            await engine.stop()

    assert expose.call_count == 1
    assert [step.action for step in steps.steps] == [ActionType.CLICK]
