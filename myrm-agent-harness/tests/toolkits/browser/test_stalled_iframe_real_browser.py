"""Real-Chromium behaviour of an iframe that stops answering, and of one that navigates to another site in place.

The pages live under fake public hostnames that the test serves itself (``page.route``, no network) and Chromium runs
with site isolation, so a cross-site iframe has a renderer of its own, as in a user's Chrome: an endless script in it
leaves the page itself usable. Run with: `pytest -m integration tests/toolkits/browser/test_stalled_iframe_real_browser.py`.
"""

from __future__ import annotations

import re
import time
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from urllib.parse import urlparse

import pytest
from patchright.async_api import Frame, Page, Route

from myrm_agent_harness.toolkits.browser import BrowserSession
from myrm_agent_harness.toolkits.browser.exceptions import RefNotFoundError
from myrm_agent_harness.toolkits.browser.pool import ContextType, GlobalBrowserPool
from myrm_agent_harness.toolkits.browser.snapshot import RefInfo, aria_acquisition, capture_page_snapshot
from tests.toolkits.browser._browser_available import chromium_available
from tests.toolkits.browser._fake_dns import process_dns

pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.skipif(not chromium_available(), reason="Chromium not available"),
]

_HOSTS = {"main.example": "93.184.216.34", "first.example": "93.184.216.35", "second.example": "93.184.216.36"}
_ROUTED = re.compile(r"^http://(main|first|second)\.example/")
# The page logs into the DOM, the one place its scripts and Patchright's isolated evaluation world share.
_LOG = "document.body.dataset.clicks=(document.body.dataset.clicks||'')+'{name},'"
_PAGES = {
    "/main": f'<button onclick="{_LOG.format(name="host")}">Host action</button>',
    "/ok": f'<button onclick="{_LOG.format(name="ok")}">Press OK</button>',
    "/stuck": "<script>while (true) {}</script>",
    "/old": f'<button onclick="{_LOG.format(name="old")}">Press old</button>',
    "/new": f'<button onclick="{_LOG.format(name="new")}">Press new</button>',
}
_SITE_ISOLATION = {"headless": True, "args": ["--no-sandbox", "--disable-dev-shm-usage", "--site-per-process"]}


async def _serve(route: Route) -> None:
    body = _PAGES.get(urlparse(route.request.url).path)
    if body is None:
        await route.fulfill(status=404, body="")
    else:
        await route.fulfill(status=200, content_type="text/html; charset=utf-8", body=body)


@asynccontextmanager
async def _session() -> AsyncIterator[tuple[BrowserSession, Page]]:
    """A session on the host page, in a Chromium that gives every site its own renderer."""
    pool = GlobalBrowserPool(max_browsers=1, launch_options=_SITE_ISOLATION)
    session = BrowserSession(pool, ContextType.AGENT, auto_dismiss_consent=False)
    try:
        with process_dns(_HOSTS):
            await session.new_tab()
            page = session.get_active_page()
            await page.route(_ROUTED, _serve)
            await session.navigate("http://main.example/main")
            yield session, page
    finally:
        await session.close()
        await pool.shutdown()


async def _load_iframe(page: Page, frame_id: str, url: str) -> None:
    """Add an iframe and return once its document is committed."""
    async with page.expect_event("framenavigated", lambda frame: frame.url == url, timeout=5_000):
        await page.evaluate(
            "([id, url]) => { const frame = document.createElement('iframe'); frame.id = id; frame.src = url;"
            " document.body.appendChild(frame); }",
            [frame_id, url],
        )


def _frame(page: Page, host: str) -> Frame:
    return next(frame for frame in page.frames if urlparse(frame.url).hostname == host)


def _ref(refs: Mapping[str, RefInfo], role: str, name: str) -> str:
    found = [ref for ref, info in refs.items() if info.role == role and info.name == name]
    assert found, f"no {role} {name!r} among {dict(refs)}"
    return found[0]


async def _clicks(frame: Frame) -> str:
    return str(await frame.evaluate("document.body.dataset.clicks || ''"))


async def test_an_iframe_that_stops_answering_holds_the_capture_to_the_deadline_and_no_ref_goes_wrong(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The browser waits for the stuck iframe until its deadline, then returns the rest of the page: the capture costs
    the deadline, not more, and the refs of that text still name their own elements."""
    deadline_s = 3
    monkeypatch.setattr(aria_acquisition, "_SNAPSHOT_TIMEOUT_MS", deadline_s * 1_000)
    async with _session() as (session, page):
        await _load_iframe(page, "stuck", "http://first.example/stuck")
        await _load_iframe(page, "ok", "http://second.example/ok")
        started = time.monotonic()

        result = await session.snapshot(diff=False)

        assert time.monotonic() - started < deadline_s + 4
        await session.interact("click", _ref(result.refs, "button", "Host action"))
        await session.interact("click", _ref(result.refs, "button", "Press OK"))
        assert await _clicks(page.main_frame) == "host,"
        assert await _clicks(_frame(page, "second.example")) == "ok,"


async def test_a_capture_given_its_own_deadline_costs_that_deadline_and_still_returns_the_rest_of_the_page() -> None:
    """The caller's deadline, not the standard one, bounds the wait for the stuck iframe, and the text of the main
    frame comes back when it runs out (the takeover trace reads a page this way)."""
    deadline_s = 2
    async with _session() as (_, page):
        await _load_iframe(page, "stuck", "http://first.example/stuck")
        started = time.monotonic()

        capture = await capture_page_snapshot(
            page,
            scope="interactive",
            compact=True,
            include_iframes=False,
            max_tokens=1500,
            timeout_ms=deadline_s * 1_000,
        )

        assert time.monotonic() - started < deadline_s + 4
        assert "Host action" in capture.tree


async def test_an_iframe_that_navigated_to_another_site_never_receives_the_click_of_an_old_ref() -> None:
    """The ref of an element of the document the iframe left fails loudly, and nothing is clicked in its new document."""
    async with _session() as (session, page):
        await _load_iframe(page, "swap", "http://first.example/old")
        old = _ref((await session.snapshot(diff=False)).refs, "button", "Press old")
        async with page.expect_event("framenavigated", lambda frame: frame.url.endswith("/new"), timeout=5_000):
            await page.evaluate("document.getElementById('swap').src = 'http://second.example/new'")

        with pytest.raises(RefNotFoundError):
            await session.interact("click", old)

        assert await _clicks(_frame(page, "second.example")) == ""
        assert await _clicks(page.main_frame) == ""
