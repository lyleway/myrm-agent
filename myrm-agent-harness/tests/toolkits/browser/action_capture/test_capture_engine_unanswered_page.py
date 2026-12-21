"""A page that stops answering ``evaluate`` does not hold the engine longer than the injection budget.

The capture script is injected, and its gate set, with ``page.evaluate``; ``start``, ``stop``, ``pause``, ``resume`` and
the re-injection after a navigation all wait for it. A page whose main thread is stuck in a script never answers, and
cancelling a driver call waits for the driver's answer again, so the engine waits for a budget without cancelling the
call and goes on; the page takes the script, and the gate set last, when it answers. Uses a fake page: the stalled
iframe of a real Chromium is in ``test_capture_engine_stalled_iframe_real_browser.py``.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Iterator

import pytest

from myrm_agent_harness.toolkits.browser.action_capture import capture_engine
from myrm_agent_harness.toolkits.browser.action_capture.capture_engine import ActionCaptureEngine

_BUDGET_S = 0.05
_SOON_S = 1.0
_GATE_OPEN = "window.__myrmCaptureActive = true"
_GATE_CLOSED = "window.__myrmCaptureActive = false"


class _Frame:
    url = "http://example.test/"


class _Page:
    """Answers ``evaluate`` at once, or once ``answer`` is called when ``silent``; records the calls in order."""

    url = "http://example.test/"
    main_frame = _Frame()

    def __init__(self, *, silent: bool) -> None:
        self.silent = silent
        self.evaluated: list[str] = []
        self.cancelled = 0
        self._answered = asyncio.Event()
        self.navigation_listener: Callable[[object], Awaitable[None]] | None = None

    async def expose_function(self, name: str, fn: Callable[[str], Awaitable[None]]) -> None:
        pass

    def on(self, event: str, cb: Callable[[object], Awaitable[None]]) -> None:
        self.navigation_listener = cb

    def remove_listener(self, event: str, cb: object) -> None:
        self.navigation_listener = None

    async def evaluate(self, expr: str, *, isolated_context: bool = True) -> None:
        self.evaluated.append(expr)
        if self.silent:
            try:
                await self._answered.wait()
            except asyncio.CancelledError:
                self.cancelled += 1
                raise

    def answer(self) -> None:
        self._answered.set()


@pytest.fixture(autouse=True)
def short_budget(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(capture_engine, "INJECT_BUDGET_S", _BUDGET_S)
    yield


def _engine(page: _Page) -> ActionCaptureEngine:
    return ActionCaptureEngine(page, capture_screenshots=False)  # type: ignore[arg-type]


async def _settle() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


async def test_a_healthy_page_has_taken_the_script_and_the_gate_when_start_returns() -> None:
    page = _Page(silent=False)

    await _engine(page).start()

    assert page.evaluated[-1] == _GATE_OPEN
    assert len(page.evaluated) == 2


async def test_start_and_stop_are_not_held_by_a_page_that_does_not_answer() -> None:
    page = _Page(silent=True)
    engine = _engine(page)

    started = time.monotonic()
    session = await asyncio.wait_for(engine.start(), timeout=_SOON_S)
    stopped = await asyncio.wait_for(engine.stop(), timeout=_SOON_S)

    assert time.monotonic() - started < _SOON_S
    assert stopped is session
    assert session.status == "stopped"
    assert page.navigation_listener is None
    assert page.cancelled == 0


async def test_pause_and_resume_are_not_held_by_a_page_that_does_not_answer() -> None:
    page = _Page(silent=True)
    engine = _engine(page)
    await asyncio.wait_for(engine.start(), timeout=_SOON_S)

    await asyncio.wait_for(engine.pause(), timeout=_SOON_S)
    assert engine.session is not None and engine.session.status == "paused"
    await asyncio.wait_for(engine.resume(), timeout=_SOON_S)
    assert engine.session.status == "recording"
    assert page.cancelled == 0


async def test_the_page_takes_the_script_and_the_gate_set_last_when_it_answers() -> None:
    page = _Page(silent=True)
    engine = _engine(page)
    await asyncio.wait_for(engine.start(), timeout=_SOON_S)
    await asyncio.wait_for(engine.stop(), timeout=_SOON_S)

    page.silent = False
    page.answer()
    await _settle()

    assert page.cancelled == 0
    assert page.evaluated[-1] == _GATE_CLOSED
    assert _GATE_OPEN in page.evaluated


async def test_the_reinjection_after_a_navigation_is_not_held_by_a_page_that_does_not_answer() -> None:
    page = _Page(silent=True)
    engine = _engine(page)
    await asyncio.wait_for(engine.start(), timeout=_SOON_S)
    assert page.navigation_listener is not None

    await asyncio.wait_for(page.navigation_listener(page.main_frame), timeout=_SOON_S)

    assert page.cancelled == 0
    assert engine.session is not None and engine.session.steps[-1].url == page.main_frame.url
