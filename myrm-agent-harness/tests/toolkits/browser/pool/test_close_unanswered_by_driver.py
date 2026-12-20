"""A close the driver does not answer ends the pool's wait after its budget, is never cancelled, and shutdown goes on.

Cancelling a patchright call waits for the driver's answer again, so a close cancelled by ``asyncio.wait_for`` holds
its caller exactly as long as the driver stays silent (a page stuck in a script loop can keep it so). The pool waits
for each close for a budget without cancelling it and then goes on to stop the driver, which ends the browser.
"""

from __future__ import annotations

import asyncio
import gc
from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock

import pytest

from myrm_agent_harness.toolkits.browser.pool import GlobalBrowserPool, pool_lifecycle
from myrm_agent_harness.toolkits.browser.pool.browser_launcher import BrowserInstance
from myrm_agent_harness.toolkits.browser.pool.config import BrowserEngine, LaunchMode

_BUDGET_S = 0.05
_SOON_S = 1.0


class _Silent:
    """A driver call nobody answers until ``answer`` is called; records whether the pool cancelled it."""

    def __init__(self) -> None:
        self._answered = asyncio.Event()
        self.started = asyncio.Event()
        self.cancelled = False
        self.finished = False
        self.failure: Exception | None = None

    async def call(self) -> None:
        self.started.set()
        try:
            await self._answered.wait()
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        if self.failure is not None:
            raise self.failure
        self.finished = True

    def answer(self, *, failure: Exception | None = None) -> None:
        self.failure = failure
        self._answered.set()


@pytest.fixture(autouse=True)
def short_budget(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(pool_lifecycle, "_CLOSE_BUDGET_S", _BUDGET_S)
    yield


def _instance(browser_close: _Silent, *contexts: _Silent) -> BrowserInstance:
    browser = MagicMock()
    browser.close = browser_close.call
    instance = BrowserInstance(browser=browser, is_managed=True)
    for index, silent in enumerate(contexts):
        context = MagicMock()
        context.close = silent.call
        instance.contexts[f"context-{index}"] = context
    return instance


async def test_a_close_nobody_answers_returns_and_is_left_running_not_cancelled() -> None:
    browser, context = _Silent(), _Silent()
    instance = _instance(browser, context)

    await asyncio.wait_for(GlobalBrowserPool(max_browsers=1)._close_browser_instance(instance), timeout=_SOON_S)

    assert instance.expected_close
    assert not (browser.cancelled or context.cancelled)
    # A late answer still ends the calls the pool stopped waiting for.
    browser.answer()
    context.answer()
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert browser.finished and context.finished


async def test_the_contexts_of_a_browser_are_closed_together_not_one_budget_after_the_other(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(pool_lifecycle, "_CLOSE_BUDGET_S", 30.0)
    first, second, browser = _Silent(), _Silent(), _Silent()
    closing = asyncio.create_task(
        GlobalBrowserPool(max_browsers=1)._close_browser_instance(_instance(browser, first, second))
    )

    # The second close starts while the first is unanswered, long before the budget of the first is spent.
    await asyncio.wait_for(asyncio.gather(first.started.wait(), second.started.wait()), timeout=_SOON_S)

    for silent in (first, second, browser):
        silent.answer()
    await asyncio.wait_for(closing, timeout=_SOON_S)
    assert first.finished and second.finished and browser.finished


async def test_the_browser_is_closed_only_after_its_contexts_answered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pool_lifecycle, "_CLOSE_BUDGET_S", 30.0)
    context, browser = _Silent(), _Silent()
    closing = asyncio.create_task(
        GlobalBrowserPool(max_browsers=1)._close_browser_instance(_instance(browser, context))
    )

    await asyncio.wait_for(context.started.wait(), timeout=_SOON_S)
    await asyncio.sleep(_BUDGET_S)
    assert not browser.started.is_set()

    context.answer()
    await asyncio.wait_for(browser.started.wait(), timeout=_SOON_S)
    browser.answer()
    await asyncio.wait_for(closing, timeout=_SOON_S)


async def test_shutdown_closes_the_browsers_together_not_one_budget_after_the_other(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(pool_lifecycle, "_CLOSE_BUDGET_S", 30.0)
    contexts = [_Silent() for _ in range(3)]
    browsers = [_Silent() for _ in range(3)]
    pool = GlobalBrowserPool(max_browsers=3)
    pool._browsers.extend(_instance(browser, context) for browser, context in zip(browsers, contexts, strict=True))
    shutting_down = asyncio.create_task(pool.shutdown())

    # The last browser's close starts while the first is unanswered, long before the budget of the first is spent.
    await asyncio.wait_for(asyncio.gather(*(context.started.wait() for context in contexts)), timeout=_SOON_S)

    for context in contexts:
        context.answer()
    await asyncio.wait_for(asyncio.gather(*(browser.started.wait() for browser in browsers)), timeout=_SOON_S)
    for browser in browsers:
        browser.answer()
    await asyncio.wait_for(shutting_down, timeout=_SOON_S)
    assert all(silent.finished for silent in (*contexts, *browsers))
    assert pool._browsers == []


async def test_a_failure_that_arrives_after_the_wait_ended_is_not_reported_as_never_retrieved() -> None:
    loop = asyncio.get_running_loop()
    reported: list[dict[str, object]] = []
    loop.set_exception_handler(lambda _loop, context: reported.append(context))
    try:
        browser = _Silent()
        await GlobalBrowserPool(max_browsers=1)._close_browser_instance(_instance(browser))

        browser.answer(failure=RuntimeError("closed too late"))
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        gc.collect()
    finally:
        loop.set_exception_handler(None)

    assert reported == []


async def test_shutdown_stops_the_driver_after_closes_nobody_answered() -> None:
    pool = GlobalBrowserPool(max_browsers=1)
    launcher = MagicMock()
    launcher.shutdown = AsyncMock()
    pool._launchers[(BrowserEngine.CHROMIUM_PATCHRIGHT, LaunchMode.LAUNCH)] = launcher
    pool._browsers.append(_instance(_Silent(), _Silent()))

    await asyncio.wait_for(pool.shutdown(), timeout=_SOON_S)

    launcher.shutdown.assert_awaited_once()
    assert pool._browsers == []
