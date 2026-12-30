"""Fakes of the Patchright page and pool that the BrowserSession unit tests run against."""

from __future__ import annotations

import base64
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

_MINIMAL_JPEG_B64 = (
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0aHBwg"
    "JC4nICIsIxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/2wBDAQkJCQwLDBgNDRgyIRwhMjIyMjIyMjIyMjIy"
    "MjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjL/wAARCAACAAIDASIAAhEBAxEB"
    "/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQR"
    "BRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpT"
    "VFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLD"
    "xMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAEC"
    "AwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUv"
    "AVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOE"
    "hYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq"
    "8vP09fb3+Pn6/9oADAMBAAIRAxEAPwDi6KKK+ZP3E//Z"
)


_MINIMAL_JPEG_BYTES = base64.b64decode(_MINIMAL_JPEG_B64)


class _FakePage:
    """Minimal mock of Patchright Page for unit tests."""

    def __init__(self) -> None:
        self.url = "about:blank"
        self._title = "Example"
        self._closed = False
        self.video: SimpleNamespace | None = None
        self._a11y_tree_yaml = """- WebArea:
    name: Test
    children:
      - link:
          name: Home
      - textbox:
          name: Query
      - button:
          name: Search
"""
        self.context = MagicMock()
        self.context.cookies = AsyncMock(return_value=[])
        self.context.add_cookies = AsyncMock()
        self.context.storage_state = AsyncMock(return_value={"cookies": [], "origins": []})
        self.route = AsyncMock()
        self.unroute = AsyncMock()
        self.main_frame = MagicMock()
        self.main_frame.parent_frame = None

    async def goto(self, url: str, **kw: object) -> MagicMock:
        self.url = url
        req = MagicMock()
        req.url = url
        req.redirected_from = None
        resp = MagicMock()
        resp.status = 200
        resp.request = req
        return resp

    async def title(self) -> str:
        return self._title

    async def wait_for_load_state(self, state: str = "load", timeout: int = 30000) -> None:
        pass

    async def evaluate(self, expression: str, *args: object, **kw: object) -> object:
        if "localStorage" in expression:
            return "{}"
        if "innerText" in expression or "innertext" in expression.lower():
            return "Example page content"
        if "collectBBoxes" in expression:
            return {}
        return f"result:{expression[:20]}"

    async def screenshot(self, **kw: object) -> bytes:
        return _MINIMAL_JPEG_BYTES

    async def pdf(self, path: str | None = None, **kw: object) -> bytes:
        return b"%PDF-fake"

    async def set_viewport_size(self, size: dict[str, int]) -> None:
        pass

    async def go_back(self, **kw: object) -> None:
        pass

    async def go_forward(self, **kw: object) -> None:
        pass

    def on(self, event: str, handler: object) -> None:
        pass

    @property
    def frames(self) -> list:
        return [self]

    def locator(self, selector: str) -> MagicMock:
        loc = MagicMock()
        loc.aria_snapshot = AsyncMock(return_value=self._a11y_tree_yaml)
        return loc


class _FakePool:
    """Mock GlobalBrowserPool that returns fake pages."""

    def __init__(self) -> None:
        self._pages: list[_FakePage] = [_FakePage()]
        from myrm_agent_harness.toolkits.browser.pool.circuit_breaker import CircuitBreaker
        from myrm_agent_harness.toolkits.browser.pool.config import BrowserPoolConfig
        from myrm_agent_harness.toolkits.browser.pool.throttle import NoThrottle

        self.throttle_strategy = NoThrottle()
        self.circuit_breaker = CircuitBreaker()
        self.config = BrowserPoolConfig()

    async def acquire_page(
        self,
        context_type: object,
        context_key: str | None = None,
        context_kwargs: dict[str, object] | None = None,
        engine_preference: str | None = None,
        launch_mode_preference: str | None = None,
    ) -> tuple[_FakePage, str]:
        page = self._pages.pop()
        if not self._pages:
            self._pages.append(_FakePage())
        return page, context_key or "default"

    async def release_page(self, page: object, context_key: str | None = None) -> None:
        pass
