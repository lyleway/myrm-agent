"""A scripted page for the page-level capture tests: it answers what the capture asks of a page from the text and the
flags a test gives it, so no browser is involved."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, cast

from myrm_agent_harness.toolkits.browser.snapshot.aria_acquisition import PageCapture, capture_page_snapshot
from myrm_agent_harness.toolkits.browser.snapshot.detector_scripts import HOVER_SURFACE_SCRIPT, MODAL_BLOCKING_SCRIPT

if TYPE_CHECKING:
    from patchright.async_api import Page

LAYER = {"role": "dialog", "coverage": 0.6, "zIndex": 10, "selector": "#cookie-dialog"}
VIEWPORT_SCRIPT = "[scrollX, scrollY, innerWidth, innerHeight]"


class ScriptedLocator:
    def __init__(self, page: ScriptedPage, selector: str) -> None:
        self._page = page
        self._selector = selector

    async def aria_snapshot(self, **kwargs: object) -> str:
        self._page.snapshots.append((self._selector, kwargs))
        if self._selector == LAYER["selector"]:
            if self._page.layer_text is None:
                raise TimeoutError("layer not readable")
            return self._page.layer_text
        if self._page.snapshot_delay_s:
            await asyncio.sleep(self._page.snapshot_delay_s)
        if self._page.snapshot_error is not None:
            raise self._page.snapshot_error
        return self._page.text

    async def evaluate(self, expression: str, arg: str, *, timeout: float) -> bool:
        ref = self._selector.removeprefix("aria-ref=")
        self._page.probed.append(ref)
        if ref in self._page.unprobeable:
            raise TimeoutError("element not reachable")
        return ref in self._page.passwords


class ScriptedContext:
    """The browser context of a scripted page: a plain object, so the filled-secret registry can key it."""


class ScriptedPage:
    """What the capture asks of a page, answered from the script the test gives it."""

    url = "https://example.test/start"

    def __init__(
        self,
        text: str,
        *,
        passwords: frozenset[str] = frozenset(),
        unprobeable: frozenset[str] = frozenset(),
        layer: dict[str, object] | None = None,
        layer_text: str | None = None,
        layer_error: Exception | None = None,
        snapshot_error: Exception | None = None,
        snapshot_delay_s: float = 0.0,
        time_origin: float | Exception = 1700.5,
        viewport_error: Exception | None = None,
    ) -> None:
        self.text = text
        self.context = ScriptedContext()
        self.passwords = passwords
        self.unprobeable = unprobeable
        self.layer = layer
        self.layer_text = layer_text
        self.layer_error = layer_error
        self.snapshot_error = snapshot_error
        self.snapshot_delay_s = snapshot_delay_s
        self.time_origin = time_origin
        self.viewport_error = viewport_error
        self.snapshots: list[tuple[str, dict[str, object]]] = []
        self.probed: list[str] = []
        self.scripts: list[str] = []

    def locator(self, selector: str) -> ScriptedLocator:
        return ScriptedLocator(self, selector)

    async def evaluate(self, expression: str) -> object:
        self.scripts.append(expression)
        if expression == MODAL_BLOCKING_SCRIPT:
            if self.layer_error is not None:
                raise self.layer_error
            return self.layer
        if expression == HOVER_SURFACE_SCRIPT:
            return []
        if expression == "performance.timeOrigin":
            if isinstance(self.time_origin, Exception):
                raise self.time_origin
            return self.time_origin
        if expression == VIEWPORT_SCRIPT:
            if self.viewport_error is not None:
                raise self.viewport_error
            return [0, 40, 1280, 720]
        raise AssertionError(f"unexpected script: {expression}")


async def capture_scripted(
    page: ScriptedPage,
    *,
    scope: str = "content",
    selector: str = "",
    max_depth: int | None = None,
    include_bbox: bool = False,
    include_iframes: bool = True,
    max_tokens: int = 0,
    timeout_ms: int | None = None,
) -> PageCapture:
    return await capture_page_snapshot(
        cast("Page", page),
        scope=scope,
        selector=selector,
        max_depth=max_depth,
        include_bbox=include_bbox,
        include_iframes=include_iframes,
        max_tokens=max_tokens,
        timeout_ms=timeout_ms,
    )
