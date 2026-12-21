"""Real-Chromium behaviour of stopping a recording on a page whose main thread is stuck in a script.

A page that does not run its next task cannot take the capture script: ``page.evaluate`` is queued behind the script it
is stuck in and the driver never answers it. ``stop`` gives up on the injection within its budget and returns the
session instead of holding the recording panel (and the lock that ``start`` and ``pause`` need) for as long as the page
stays stuck; the injection itself is left running, never cancelled. Run with:
`pytest -m integration tests/toolkits/browser/action_capture/test_capture_engine_stuck_page_real_browser.py`.
"""

from __future__ import annotations

import asyncio
import time

import pytest

from myrm_agent_harness.toolkits.browser.action_capture import ActionCaptureEngine, capture_engine
from tests.toolkits.browser._browser_available import chromium_available
from tests.toolkits.browser._cross_site_iframes import iframe_session

pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.skipif(not chromium_available(), reason="Chromium not available"),
]

_BUDGET_S = 2.0
# What the call may spend besides its budget, on a machine that is not idle.
_WORK_S = 8.0
_CLOSE_S = 30.0


async def test_stop_returns_the_session_within_the_budget_while_the_page_stays_stuck(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(capture_engine, "INJECT_BUDGET_S", _BUDGET_S)
    spinning = asyncio.Event()
    async with iframe_session() as (_, page):
        # Patchright delivers no console messages, so the page reports through a binding that it is about to spin.
        await page.expose_function("reportSpinning", lambda: spinning.set())
        engine = ActionCaptureEngine(page, capture_screenshots=False)
        await engine.start()
        await page.evaluate("setTimeout(() => { window.reportSpinning(); while (true) {} }, 0)", isolated_context=False)
        await asyncio.wait_for(spinning.wait(), timeout=_WORK_S)

        started = time.monotonic()
        # Not cancelled on failure: patchright's cancel path would wait for the stuck page again.
        stop = asyncio.ensure_future(engine.stop())
        done, _ = await asyncio.wait({stop}, timeout=_BUDGET_S + _WORK_S)
        waited_s = time.monotonic() - started
        closing_started = time.monotonic()

    assert stop in done, "stop() was held up by the stuck page"
    session = stop.result()
    assert session is not None
    assert session.status == "stopped"
    assert _BUDGET_S - 0.5 < waited_s < _BUDGET_S + _WORK_S
    assert time.monotonic() - closing_started < _CLOSE_S
