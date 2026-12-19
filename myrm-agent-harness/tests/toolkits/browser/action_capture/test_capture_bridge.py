"""The page-scoped binding of the capture script: one registration per page, one receiver, never a second call.

A page accepts a binding name once. The registration is a driver call that a stuck page may not answer, so it is
waited for with a budget and never cancelled (cancelling a driver call waits for the driver's answer again); a later
attempt waits for the same call. Uses a fake page: the real browser behaviour is in
``test_capture_engine_stalled_iframe_real_browser.py``.
"""

from __future__ import annotations

import asyncio
import gc
import weakref
from collections.abc import Awaitable, Callable

import pytest

from myrm_agent_harness.toolkits.browser.action_capture.capture_bridge import (
    CaptureAttachTimeoutError,
    attach_sink,
    detach_sink,
)

_BUDGET_S = 0.05
_SOON_S = 1.0


class _Page:
    """Registers a binding at once, or once ``answer`` is set when ``silent``; records what was asked of it."""

    def __init__(self, *, silent: bool = False) -> None:
        self.silent = silent
        self.answer = asyncio.Event()
        self.calls = 0
        self.cancelled = False
        self.failure: Exception | None = None
        self.binding: Callable[[str], Awaitable[None]] | None = None

    async def expose_function(self, name: str, fn: Callable[[str], Awaitable[None]]) -> None:
        self.calls += 1
        if self.silent:
            try:
                await self.answer.wait()
            except asyncio.CancelledError:
                self.cancelled = True
                raise
        if self.failure is not None:
            failure, self.failure = self.failure, None
            raise failure
        self.binding = fn


class _Sink:
    def __init__(self) -> None:
        self.received: list[str] = []

    async def __call__(self, raw_json: str) -> None:
        self.received.append(raw_json)


async def _emit(page: _Page, raw_json: str) -> None:
    assert page.binding is not None
    await page.binding(raw_json)


async def test_the_binding_is_registered_once_however_many_sinks_attach() -> None:
    page = _Page()

    await attach_sink(page, _Sink(), budget_s=_SOON_S)  # type: ignore[arg-type]
    await attach_sink(page, _Sink(), budget_s=_SOON_S)  # type: ignore[arg-type]

    assert page.calls == 1


async def test_the_sink_attached_last_receives_the_events() -> None:
    page, first, second = _Page(), _Sink(), _Sink()
    await attach_sink(page, first, budget_s=_SOON_S)  # type: ignore[arg-type]
    await attach_sink(page, second, budget_s=_SOON_S)  # type: ignore[arg-type]

    await _emit(page, "event")

    assert first.received == []
    assert second.received == ["event"]


async def test_events_are_dropped_after_the_sink_detached_and_a_replaced_sink_does_not_detach_its_successor() -> None:
    page, first, second = _Page(), _Sink(), _Sink()
    await attach_sink(page, first, budget_s=_SOON_S)  # type: ignore[arg-type]
    await attach_sink(page, second, budget_s=_SOON_S)  # type: ignore[arg-type]

    detach_sink(page, first)  # type: ignore[arg-type]
    await _emit(page, "while the second is attached")
    detach_sink(page, second)  # type: ignore[arg-type]
    await _emit(page, "after both detached")

    assert second.received == ["while the second is attached"]
    assert first.received == []


async def test_an_unanswered_registration_raises_within_the_budget_without_being_cancelled_or_issued_twice() -> None:
    page = _Page(silent=True)

    for _ in range(2):
        with pytest.raises(CaptureAttachTimeoutError):
            await attach_sink(page, _Sink(), budget_s=_BUDGET_S)  # type: ignore[arg-type]

    assert page.calls == 1
    assert not page.cancelled


async def test_the_registration_answered_late_is_used_by_the_next_attach() -> None:
    page, sink = _Page(silent=True), _Sink()
    with pytest.raises(CaptureAttachTimeoutError):
        await attach_sink(page, sink, budget_s=_BUDGET_S)  # type: ignore[arg-type]

    page.answer.set()
    await attach_sink(page, sink, budget_s=_SOON_S)  # type: ignore[arg-type]
    await _emit(page, "event")

    assert page.calls == 1
    assert sink.received == ["event"]


async def test_a_refused_attach_installs_no_receiver() -> None:
    page, refused = _Page(silent=True), _Sink()
    with pytest.raises(CaptureAttachTimeoutError):
        await attach_sink(page, refused, budget_s=_BUDGET_S)  # type: ignore[arg-type]

    page.answer.set()
    await asyncio.sleep(_BUDGET_S)
    await _emit(page, "event")

    assert refused.received == []


async def test_a_registration_that_failed_is_issued_again_by_the_next_attach() -> None:
    page, sink = _Page(), _Sink()
    page.failure = RuntimeError("page closed")

    with pytest.raises(RuntimeError, match="page closed"):
        await attach_sink(page, sink, budget_s=_SOON_S)  # type: ignore[arg-type]
    await attach_sink(page, sink, budget_s=_SOON_S)  # type: ignore[arg-type]

    assert page.calls == 2
    await _emit(page, "event")
    assert sink.received == ["event"]


async def test_a_failure_nobody_waits_for_any_more_is_not_reported_as_never_retrieved() -> None:
    loop = asyncio.get_running_loop()
    reported: list[dict[str, object]] = []
    loop.set_exception_handler(lambda _loop, context: reported.append(context))
    try:
        page = _Page(silent=True)
        with pytest.raises(CaptureAttachTimeoutError):
            await attach_sink(page, _Sink(), budget_s=_BUDGET_S)  # type: ignore[arg-type]

        page.failure = RuntimeError("page closed")
        page.answer.set()
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        gc.collect()
    finally:
        loop.set_exception_handler(None)

    assert reported == []


async def test_the_bridge_does_not_keep_a_closed_page_alive() -> None:
    page = _Page()
    sink = _Sink()
    await attach_sink(page, sink, budget_s=_SOON_S)  # type: ignore[arg-type]
    detach_sink(page, sink)  # type: ignore[arg-type]
    alive = weakref.ref(page)

    del page
    gc.collect()

    assert alive() is None
