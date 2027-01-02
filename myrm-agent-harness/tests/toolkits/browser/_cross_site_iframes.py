"""A browser session in a site-isolating Chromium whose pages hold cross-site iframes that answer or spin forever.

[INPUT]
- tests.toolkits.browser._fake_dns::process_dns (POS: resolves the fake public hostnames in this process)
- toolkits.browser.session::BrowserSession, toolkits.browser.pool::GlobalBrowserPool (POS: the session and pool under test)

[OUTPUT]
- iframe_session: async context manager yielding a session and its page, on the host page
- iframe_pool_page: async context manager yielding a pool and a page it handed out, on the host page, that the pool still owns
- iframe_pool_pages: async context manager yielding a pool and one such page on each of its browsers
- load_iframe: add a frame element (iframe, object or embed) and return once its document is committed
- load_iframe_in_closed_root: add an iframe inside a closed shadow root of the host page, same return
- IFRAME_SITES: the fake public hostnames the pages are served under, with their addresses
- FIELD_KINDS: the login field kinds a login page offers (markup, selector, accessible name), by kind name

[POS]
The pages live under fake public hostnames that the test serves itself (``page.route``, no network), and Chromium runs
with site isolation, so a cross-site iframe has a renderer of its own, as in a user's Chrome: an endless script in it
leaves the page itself usable while page-level protocol commands such as a screenshot stop being answered.
"""

from __future__ import annotations

import html
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal, NamedTuple
from urllib.parse import parse_qs, urlsplit

from patchright.async_api import Page, Route

from myrm_agent_harness.toolkits.browser import BrowserSession
from myrm_agent_harness.toolkits.browser.pool import ContextType, GlobalBrowserPool
from tests.toolkits.browser._fake_dns import process_dns

IFRAME_SITES = {
    "main.example": "93.184.216.34",
    "first.example": "93.184.216.35",
    "second.example": "93.184.216.36",
    "sub.main.example": "93.184.216.37",
}
_ROUTED = re.compile(r"^http://(main|first|second|sub\.main)\.example/")
# The page logs into the DOM, the one place its scripts and Patchright's isolated evaluation world share.
_LOG = "document.body.dataset.clicks=(document.body.dataset.clicks||'')+'{name},'"
_PAGES = {
    "/main": f'<button onclick="{_LOG.format(name="host")}">Host action</button>',
    "/ok": f'<button onclick="{_LOG.format(name="ok")}">Press OK</button>',
    "/stuck": "<script>while (true) {}</script>",
    "/old": f'<button onclick="{_LOG.format(name="old")}">Press old</button>',
    "/new": f'<button onclick="{_LOG.format(name="new")}">Press new</button>',
}


class FieldKind(NamedTuple):
    """A login field: its markup, the CSS selector that finds it and its accessible name."""

    markup: str
    selector: str
    name: str


FIELD_KINDS: dict[str, FieldKind] = {
    "password": FieldKind('<input type="password" aria-label="Secret">', 'input[type="password"]', "Secret"),
    "one-time-code": FieldKind(
        '<input autocomplete="one-time-code" aria-label="Code">', 'input[autocomplete="one-time-code"]', "Code"
    ),
    "named-text": FieldKind(
        '<input type="text" name="password" aria-label="Secret">', 'input[name="password"]', "Secret"
    ),
    "new-password": FieldKind(
        '<input type="password" autocomplete="new-password" aria-label="New">',
        'input[autocomplete="new-password"]',
        "New",
    ),
    "text": FieldKind('<input type="text" aria-label="Note">', 'input[type="text"]', "Note"),
}
_SITE_ISOLATION = {"headless": True, "args": ["--no-sandbox", "--disable-dev-shm-usage", "--site-per-process"]}
_HOST_URL = "http://main.example/main"


def _login_markup(kind: str) -> str:
    """A login form of the field kind: the field and its sign-in button."""
    return f"{FIELD_KINDS[kind].markup}<button>Sign in</button>"


def _body(url: str) -> str | None:
    """The document served at *url*. A login page offers the field kind its ``field`` query names, a password by default."""
    parts = urlsplit(url)
    kind = parse_qs(parts.query).get("field", ["password"])[0]
    if parts.path == "/login" and kind in FIELD_KINDS:
        return _login_markup(kind)
    if parts.path == "/nest" and kind in FIELD_KINDS:
        return f'<iframe src="http://second.example/login?field={kind}"></iframe>'
    if parts.path == "/sandbox" and kind in FIELD_KINDS:
        # Without allow-same-origin a sandboxed document has an opaque origin, which reads "null".
        return f'<iframe sandbox="allow-scripts" srcdoc="{html.escape(_login_markup(kind))}"></iframe>'
    if parts.path == "/shadow" and kind in FIELD_KINDS:
        return f'<div><template shadowrootmode="closed">{FIELD_KINDS[kind].markup}</template></div>'
    if parts.path == "/deep" and kind in FIELD_KINDS:
        return (
            '<div><template shadowrootmode="closed"><div><template shadowrootmode="closed">'
            f"{FIELD_KINDS[kind].markup}</template></div></template></div>"
        )
    return _PAGES.get(parts.path)


async def _serve(route: Route) -> None:
    body = _body(route.request.url)
    if body is None:
        await route.fulfill(status=404, body="")
    else:
        await route.fulfill(status=200, content_type="text/html; charset=utf-8", body=body)


@asynccontextmanager
async def iframe_session() -> AsyncIterator[tuple[BrowserSession, Page]]:
    """A session on the host page ``http://main.example/main``, in a Chromium that gives every site its own renderer."""
    pool = GlobalBrowserPool(max_browsers=1, launch_options=_SITE_ISOLATION)
    session = BrowserSession(pool, ContextType.AGENT)
    try:
        with process_dns(IFRAME_SITES):
            await session.new_tab()
            page = session.get_active_page()
            await page.route(_ROUTED, _serve)
            await session.navigate(_HOST_URL)
            yield session, page
    finally:
        await session.close()
        await pool.shutdown()


async def _open_host(page: Page) -> None:
    await page.route(_ROUTED, _serve)
    await page.goto(_HOST_URL)


@asynccontextmanager
async def iframe_pool_page() -> AsyncIterator[tuple[GlobalBrowserPool, Page]]:
    """A page on the host page ``http://main.example/main`` that the pool handed out and has not got back.

    Its holder is gone or busy, as when the application shuts down with sessions open: the pool owns the page and
    closes it with itself.
    """
    pool = GlobalBrowserPool(max_browsers=1, launch_options=_SITE_ISOLATION)
    try:
        with process_dns(IFRAME_SITES):
            page, _ = await pool.acquire_page(ContextType.AGENT)
            await _open_host(page)
            yield pool, page
    finally:
        await pool.shutdown()


@asynccontextmanager
async def iframe_pool_pages(browsers: int) -> AsyncIterator[tuple[GlobalBrowserPool, list[Page]]]:
    """One page on the host page per browser of a pool of ``browsers`` browsers, each handed out and owned by the pool.

    Warmed up first, so that the browsers exist before the pages are handed out, and each page sits on a browser of its
    own: closing the pool closes all of them at once.
    """
    pool = GlobalBrowserPool(max_browsers=browsers, launch_options=_SITE_ISOLATION)
    try:
        with process_dns(IFRAME_SITES):
            await pool.warmup(browsers=browsers, pages_per_context=1)
            pages = [
                (await pool.acquire_page(ContextType.AGENT, context_key="agent_warmup"))[0] for _ in range(browsers)
            ]
            assert len({id(page.context.browser) for page in pages}) == browsers, (
                "the pages do not sit on distinct browsers"
            )
            for page in pages:
                await _open_host(page)
            yield pool, pages
    finally:
        await pool.shutdown()


async def load_iframe(
    page: Page, frame_id: str, url: str, *, tag: Literal["iframe", "object", "embed"] = "iframe"
) -> None:
    """Add a frame element of the given kind and return once its document is committed.

    An object or an embed holds a document of its own as well, from its ``data`` or ``src``.
    """
    async with page.expect_event("framenavigated", lambda frame: frame.url == url, timeout=5_000):
        await page.evaluate(
            "([tag, id, url]) => { const element = document.createElement(tag); element.id = id;"
            " if (tag === 'object') element.data = url; else element.src = url; document.body.appendChild(element); }",
            [tag, frame_id, url],
        )


async def load_iframe_in_closed_root(page: Page, frame_id: str, url: str) -> None:
    """Add an iframe inside a closed shadow root of the host page and return once its document is committed.

    Locators reach into closed roots (measured with patchright 1.64.4), so the frame is masked like any other.
    """
    async with page.expect_event("framenavigated", lambda frame: frame.url == url, timeout=5_000):
        await page.evaluate(
            "([id, url]) => { const host = document.createElement('div'); document.body.appendChild(host);"
            " const root = host.attachShadow({ mode: 'closed' }); const element = document.createElement('iframe');"
            " element.id = id; element.src = url; root.appendChild(element); }",
            [frame_id, url],
        )
